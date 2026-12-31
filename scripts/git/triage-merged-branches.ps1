#Requires -Version 5.1
<#
.SYNOPSIS
    Triage local git branches: classify as in-worktree / backup / merged-ancestor /
    squash-merged / moved / unknown, and (with -Execute) delete only what is proven merged.
    Remote branches: triage-remote-branches.py, next to this file.

.DESCRIPTION
    Addresses the recurring #2638 branch-backlog cleanup need (326+ stale local branches on
    ai-01 alone, tens on each executor). Manual per-branch `gh pr` proofs across coordination
    cycles are not viable; this is the scripted lane.

    Safe-by-construction:
      * DRY-RUN by default (report only, never deletes).
      * -Execute deletes ONLY the "merged-ancestor" set (branch tip is an ancestor of
        the default branch => content is fully preserved there), using `git branch -d`, which
        itself refuses to delete anything not merged into HEAD/upstream. Double safety.
        The default branch is read from origin/HEAD: `master` and `main` both work.
      * Backup-pattern branches (sauvegarde-*, recovery-*, backup-*, clean-*, reconciliation)
        are treated as intentional safety-nets and NEVER touched.
      * A branch checked out in ANY worktree is named and left alone.
      * Squash-merged branches (NOT ancestors, but their tip is IN the head commit of a merged
        PR of that name) are only REPORTED with their PR number by default. Deleting them
        requires -Execute -IncludeSquashMerged -BundleDir <dir>: every tip goes first into one
        bundle, the bundle is verified and its SHAs are compared with the tips that were read,
        and only then `git branch -D` runs (-d would refuse because squash rewrites history).
      * MOVED branches (a merged PR has that name, but the tip is NOT in its head commit) are
        never deleted: they carry commits that no merged PR delivered. The name alone proved
        nothing (#5400, measured 31/12 on four repositories: 5 name matches out of 274).
      * Unknown branches (no ancestor proof, no merged PR) are only reported, never deleted
        (they may hold unpushed work).

    DORMANT tool: intentionally NOT wired into any cron/recurring execution (destructive
    automation stays user-gated per .claude/rules + feedback_process_killing_automation_gate_first).
    Invoke manually, once per repo. Deleted branches remain recoverable via reflog (~90 days).

.PARAMETER RepoPath
    Path to the git repo whose local branches to triage. Default: current directory.
    Run once for the parent repo, once for each submodule (mcps/internal, etc.).

.PARAMETER GhRepo
    owner/repo slug for `gh pr list` (e.g. jsboige/roo-extensions or jsboige/jsboige-mcp-servers).

.PARAMETER Execute
    Actually delete the merged-ancestor set. Without this switch the script only reports.

.PARAMETER IncludeSquashMerged
    With -Execute, ALSO delete branches proven squash-merged via a MERGED PR (git branch -D).
    Requires -BundleDir.

.PARAMETER BundleDir
    Existing directory that receives the bundle and its manifest (name, tip, PR), one pair per
    run. Keep it outside the repository. The bundle leaves out what the default branch holds:
    restore from any clone with `git fetch <bundle> refs/heads/<name>:refs/heads/<name>`.

.PARAMETER BackupPatterns
    Substrings; any branch whose name contains one is treated as a safety-net and skipped.

.EXAMPLE
    ./triage-merged-branches.ps1 -RepoPath d:/roo-extensions -GhRepo jsboige/roo-extensions
    # dry-run report for the parent repo

.EXAMPLE
    ./triage-merged-branches.ps1 -RepoPath d:/roo-extensions/mcps/internal -GhRepo jsboige/jsboige-mcp-servers -Execute
    # delete the ancestor-proven merged set in the submodule

.EXAMPLE
    ./triage-merged-branches.ps1 -RepoPath d:/vllm -GhRepo jsboige/vllm -Execute -IncludeSquashMerged -BundleDir d:/archives/vllm
    # also delete the squash-merged set, once its bundle is verified

.NOTES
    Exit codes: 0 done, 1 refused before any deletion, 2 merged PR list unreadable (nothing can
    be concluded on squash-merged branches; -Execute still removes the ancestor set), 3 at least
    one deletion refused or failed.
#>
[CmdletBinding()]
param(
    [string]$RepoPath = ".",
    [Parameter(Mandatory = $true)][string]$GhRepo,
    [switch]$Execute,
    [switch]$IncludeSquashMerged,
    [string]$BundleDir,
    [string[]]$BackupPatterns = @('sauvegarde', 'recovery', 'backup', 'reconciliation', 'clean-repo', 'clean-main')
)

$ErrorActionPreference = 'Stop'
# Lecture des PR en REST seul (#4150 lot 2, doctrine #4604).
. "$PSScriptRoot\..\common\gh-pull-requests.ps1"

# Resolve absolute repo path up front so the helper closes over the final value.
$RepoPath = (Resolve-Path -LiteralPath $RepoPath).Path
# Tab completion leaves a trailing separator; `"D:\repo\"` would escape its own closing quote.
if ($RepoPath.Length -gt 3) { $RepoPath = $RepoPath.TrimEnd('\', '/') }

function Invoke-Git {
    param([string[]]$GitArgs)
    # A non-zero git exit does NOT throw in PowerShell; callers inspect $LASTEXITCODE.
    # Under 'Stop', Windows PowerShell 5.1 turns one line of native stderr into a terminating error.
    $ErrorActionPreference = 'Continue'
    & git -C $RepoPath @GitArgs 2>&1
}

function Get-GitLines {
    # stdout only: a warning on stderr must never be read as a branch name.
    # git writes ref names in UTF-8: read them as such, or an accented name matches nothing.
    param([string[]]$GitArgs)
    $ErrorActionPreference = 'Continue'
    $previous = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        @(& git -C $RepoPath @GitArgs 2>$null | ForEach-Object { "$_" } | Where-Object { $_ })
    } finally { [Console]::OutputEncoding = $previous }
}

function New-VerifiedBundle {
    # One bundle for the whole batch, verified, its SHAs compared with the tips that were read.
    # Throws on the first doubt: the caller deletes nothing in that case.
    param([Parameter(Mandatory)][object[]]$Items, [Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Base)
    if (Test-Path -LiteralPath $Path) { throw "bundle already exists: $Path" }
    # Refs go through standard input as LF bytes: a pipe from Windows PowerShell adds a CR
    # that git refuses, and a command line stops at 32 767 characters.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'git'
    $psi.Arguments = '-C "{0}" bundle create --quiet "{1}" --stdin' -f $RepoPath, $Path
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    # .NET Framework writes the console encoding's preamble when the pipe opens: under a UTF-8
    # console the first ref would start with a BOM. If this cannot be set, git refuses the list.
    $previous = [Console]::InputEncoding
    try {
        [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
        $proc = [System.Diagnostics.Process]::Start($psi)
    } finally { [Console]::InputEncoding = $previous }
    $lines = @($Items | ForEach-Object { "refs/heads/$($_.Branch)" }) + "^$Base"
    $bytes = [System.Text.UTF8Encoding]::new($false).GetBytes(($lines -join "`n") + "`n")
    $proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
    $proc.StandardInput.Close()
    $proc.WaitForExit()
    if ($proc.ExitCode -ne 0) { throw "git bundle create exit $($proc.ExitCode)" }
    Invoke-Git @('bundle', 'verify', '--quiet', $Path) | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "git bundle verify exit $LASTEXITCODE" }
    $held = New-Object 'System.Collections.Generic.Dictionary[string,string]' ([System.StringComparer]::Ordinal)
    foreach ($line in (Get-GitLines @('bundle', 'list-heads', $Path))) {
        $sha, $ref = $line -split ' ', 2
        $held[$ref] = $sha
    }
    foreach ($item in $Items) {
        $ref = "refs/heads/$($item.Branch)"
        if (-not $held.ContainsKey($ref)) { throw "absent from the bundle: $ref" }
        if ($held[$ref] -ne $item.Tip) { throw "bundle holds $($held[$ref]) for $ref, tip read was $($item.Tip)" }
    }
}

Write-Host "== Branch triage: $RepoPath ($GhRepo) ==" -ForegroundColor Cyan
if ($Execute) { Write-Host "MODE: EXECUTE (deletes merged-ancestor set)" -ForegroundColor Red }
else { Write-Host "MODE: DRY-RUN (no deletions)" -ForegroundColor Yellow }

# 0. Refuse before anything else: -D without a verified copy is what this script must not do.
if ($Execute -and $IncludeSquashMerged) {
    if (-not $BundleDir) {
        Write-Host "[REFUSED] -IncludeSquashMerged needs -BundleDir <existing directory>: nothing was deleted." -ForegroundColor Red
        exit 1
    }
    if (-not (Test-Path -LiteralPath $BundleDir -PathType Container)) {
        Write-Host "[REFUSED] -BundleDir does not exist: $BundleDir. Nothing was deleted." -ForegroundColor Red
        exit 1
    }
    $BundleDir = (Resolve-Path -LiteralPath $BundleDir).Path
}

# 1. Default branch, then fetch it so ancestor checks are accurate.
$defaultRef = Get-GitLines @('symbolic-ref', '--quiet', 'refs/remotes/origin/HEAD') | Select-Object -First 1
if (-not $defaultRef) {
    foreach ($name in 'main', 'master') {
        Invoke-Git @('rev-parse', '--verify', '--quiet', "refs/remotes/origin/$name") | Out-Null
        if ($LASTEXITCODE -eq 0) { $defaultRef = "refs/remotes/origin/$name"; break }
    }
}
if (-not $defaultRef) {
    Write-Host "[REFUSED] no default branch: origin/HEAD, origin/main and origin/master are all absent." -ForegroundColor Red
    exit 1
}
$defaultName = $defaultRef -replace '^refs/remotes/origin/', ''
Write-Host "Fetching origin/$defaultName..." -ForegroundColor DarkGray
Invoke-Git @('fetch', 'origin', $defaultName, '--quiet') | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Warning "fetch of origin/$defaultName failed: the last known tip is used (fewer branches proven, never more)." }

# 2. Enumerate local branches with their tip and the worktree that holds them. A TAB cannot
#    appear in a ref name; the short name comes from lstrip, never from refname:short, which
#    turns ambiguous when a tag has the same name.
$branches = @(Get-GitLines @('for-each-ref', 'refs/heads', '--format=%(refname:lstrip=2)%09%(objectname)%09%(worktreepath)') | ForEach-Object {
        $f = $_ -split "`t"
        [pscustomobject]@{ Branch = $f[0]; Tip = $f[1]; Worktree = "$($f[2])"; Pr = $null }
    } | Where-Object { $_.Branch -notin @('main', 'master') -and $_.Branch -ne $defaultName })
$ancestorNames = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
foreach ($n in (Get-GitLines @('for-each-ref', 'refs/heads', "--merged=$defaultRef", '--format=%(refname:lstrip=2)'))) { [void]$ancestorNames.Add($n) }

# 3. Bulk-fetch merged PR heads once (for squash-merge detection).
Write-Host "Fetching merged PR heads from $GhRepo..." -ForegroundColor DarkGray
$headsByName = @{}
$prListUnreadable = $false
try {
    # REST (#4150 lot 2, doctrine #4604) : l'ancien `--limit 5000` était la plus grosse
    # requête GraphQL de la flotte (un seul tir, mais 5 000 PR). La pagination REST va
    # au bout de l'historique pour 0 point GraphQL.
    $merged = Get-MergedPullRequestHeads -Repo $GhRepo
    if (-not $merged.Ok) { throw $merged.Error }
    $headsByName = $merged.Heads
    Write-Host "  ($($headsByName.Count) distinct merged head refs)" -ForegroundColor DarkGray
} catch {
    $prListUnreadable = $true
    Write-Warning "Could not fetch/parse merged PR list; squash-merge detection disabled. ($_)"
}

# 4. Classify.
$backupRegex = ($BackupPatterns | ForEach-Object { [regex]::Escape($_) }) -join '|'
$held = @(); $backup = @(); $ancestor = @(); $squash = @(); $moved = @(); $unknown = @()

foreach ($b in $branches) {
    if ($b.Worktree) { $held += $b; continue }
    if ($backupRegex -and ($b.Branch -match $backupRegex)) { $backup += $b; continue }
    if ($ancestorNames.Contains($b.Branch)) { $ancestor += $b; continue }
    if (-not $headsByName.ContainsKey($b.Branch)) { $unknown += $b; continue }
    # The name matches a merged PR. The proof is the commit: the tip must be the PR's head, or
    # an ancestor of it. A head commit this clone does not have proves nothing.
    $proof = $null
    foreach ($pr in $headsByName[$b.Branch]) {
        if (-not $pr.HeadSha) { continue }
        if ($pr.HeadSha -eq $b.Tip) { $proof = $pr.Number; break }
        Invoke-Git @('merge-base', '--is-ancestor', $b.Tip, $pr.HeadSha) | Out-Null
        if ($LASTEXITCODE -eq 0) { $proof = $pr.Number; break }
    }
    if ($proof) { $b.Pr = $proof; $squash += $b }
    else { $b.Pr = $headsByName[$b.Branch][0].Number; $moved += $b }
}

# 5. Report.
Write-Host ""
Write-Host "SUMMARY ($($branches.Count) candidate branches, default='$defaultName'):" -ForegroundColor Cyan
Write-Host ("  in a worktree (skip)           : {0}" -f $held.Count)
Write-Host ("  backup / safety-net (skip)     : {0}" -f $backup.Count)
Write-Host ("  merged-ancestor (safe delete)  : {0}" -f $ancestor.Count) -ForegroundColor Green
Write-Host ("  squash-merged (PR-proven)      : {0}" -f $squash.Count) -ForegroundColor Yellow
Write-Host ("  moved since the merge (leave)  : {0}" -f $moved.Count) -ForegroundColor Magenta
Write-Host ("  unknown (leave, inspect)       : {0}" -f $unknown.Count) -ForegroundColor Magenta

if ($held.Count -gt 0) {
    Write-Host "`nBranches checked out in a worktree (never touched here):"
    $held | ForEach-Object { Write-Host "  $($_.Branch)  ($($_.Worktree))" }
}
if ($ancestor.Count -gt 0) {
    Write-Host "`nMerged-ancestor branches (content preserved in origin/$defaultName):" -ForegroundColor Green
    $ancestor | ForEach-Object { Write-Host "  $($_.Branch)" }
}
if ($squash.Count -gt 0) {
    Write-Host "`nSquash-merged branches (tip is in a MERGED PR; needs -IncludeSquashMerged -BundleDir to delete):" -ForegroundColor Yellow
    $squash | ForEach-Object { Write-Host ("  {0}  (PR #{1})" -f $_.Branch, $_.Pr) }
}
if ($moved.Count -gt 0) {
    Write-Host "`nMoved branches (a MERGED PR has this name, but the tip is not in it - never deleted):" -ForegroundColor Magenta
    $moved | ForEach-Object { Write-Host ("  {0}  (PR #{1}, tip {2})" -f $_.Branch, $_.Pr, $_.Tip.Substring(0, 10)) }
}
if ($unknown.Count -gt 0) {
    Write-Host "`nUnknown branches (NO merge proof - never auto-deleted, inspect manually):" -ForegroundColor Magenta
    $unknown | ForEach-Object { Write-Host "  $($_.Branch)" }
}

if (-not $Execute) {
    Write-Host "`nDry-run complete. Re-run with -Execute to delete the $($ancestor.Count) merged-ancestor branch(es)." -ForegroundColor Yellow
    if ($squash.Count -gt 0) { Write-Host "Add -IncludeSquashMerged -BundleDir <dir> to also delete the $($squash.Count) squash-merged branch(es)." -ForegroundColor Yellow }
    if ($prListUnreadable) { exit 2 }
    exit 0
}

# 6. Execute. The bundle comes first: if it cannot be proven, nothing at all is deleted.
if ($IncludeSquashMerged -and $squash.Count -gt 0) {
    $stamp = [DateTimeOffset]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    $stem = Join-Path $BundleDir ("triage-local-{0}-{1}" -f ($GhRepo -replace '[^A-Za-z0-9._-]', '_'), $stamp)
    try {
        New-VerifiedBundle -Items $squash -Path "$stem.bundle" -Base $defaultRef
    } catch {
        Write-Host "[REFUSED] bundle not proven: $($_.Exception.Message). Nothing was deleted." -ForegroundColor Red
        exit 1
    }
    $rows = @("# name`ttip`tproof") +
        @($squash | ForEach-Object { "$($_.Branch)`t$($_.Tip)`tpr#$($_.Pr)" }) +
        @($ancestor | ForEach-Object { "$($_.Branch)`t$($_.Tip)`tin origin/$defaultName" })
    [System.IO.File]::WriteAllText("$stem.tsv", (($rows -join "`n") + "`n"), [System.Text.UTF8Encoding]::new($false))
    Write-Host "`nBundle verified: $stem.bundle" -ForegroundColor Green
}

# Ancestor-proven set with the safe verb (git branch -d refuses unmerged).
$deleted = 0; $failed = 0
foreach ($b in $ancestor) {
    $out = Invoke-Git @('branch', '-d', '--', $b.Branch)
    if ($LASTEXITCODE -eq 0) { Write-Host "  deleted $($b.Branch)" -ForegroundColor Green; $deleted++ }
    else { Write-Host "  FAILED  $($b.Branch) -> $out" -ForegroundColor Red; $failed++ }
}
if ($IncludeSquashMerged) {
    foreach ($item in $squash) {
        $now = Get-GitLines @('rev-parse', '--verify', '--quiet', "refs/heads/$($item.Branch)") | Select-Object -First 1
        if ($now -ne $item.Tip) { Write-Host ("  REFUSED {0} -> the tip moved during the run" -f $item.Branch) -ForegroundColor Red; $failed++; continue }
        $out = Invoke-Git @('branch', '-D', '--', $item.Branch)
        if ($LASTEXITCODE -eq 0) { Write-Host ("  deleted {0} (squash PR #{1})" -f $item.Branch, $item.Pr) -ForegroundColor Green; $deleted++ }
        else { Write-Host ("  FAILED  {0} -> {1}" -f $item.Branch, $out) -ForegroundColor Red; $failed++ }
    }
}
Write-Host "`nDeleted $deleted, failed $failed. Moved ($($moved.Count)), unknown ($($unknown.Count)), backup ($($backup.Count)) and in-worktree ($($held.Count)) left untouched." -ForegroundColor Cyan
Write-Host "Recover any deletion from the bundle, or via reflog (~90d): git reflog / git branch <name> <sha>" -ForegroundColor DarkGray
if ($failed -gt 0) { exit 3 }
if ($prListUnreadable) { exit 2 }
exit 0
