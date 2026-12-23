<#
.SYNOPSIS
    Synchronizes the executor checkout and guarantees a fresh RSM build before work starts.

.DESCRIPTION
    Runs the parent pull, materializes the mcps/internal gitlink, verifies the submodule identity,
    then invokes the freshly pulled ensure-build-fresh.ps1 in strict mode. Exit 10 means live RSM
    hosts predate the fresh on-disk build, so VS Code must restart before the executor continues.

    Before anything builds, verifies that the live RSM config file (mcps/internal/servers/
    roo-state-manager/.env) is present and non-empty (#5218). Absent or empty, every RSM host
    started from then on has no configuration at all: the pre-flight exits 1 with [ENV-MISSING]
    instead of letting the loss stay silent.

    After the build checks, scans recent local Claude Code traces for real OAuth expiry API
    errors (#3169, user arbitration 2026-08-20 option b). A hit emits a non-blocking warning:
    OAuth expiry silently kills the executor cadence, and the pre-flight is where that signal
    becomes visible.

    -DryRun previews the envelope and writes NOTHING: no tracking ref update, no pull, no
    submodule checkout, no build, no probe, no blockage state. It is the dry run the UAC &
    dry-run rule asks for before acting on a dirty worktree (friction po-2023, 18/12:
    untracked files in mcps/internal). It reads the remote tip (ls-remote) and previews the
    pull and the submodule update against the gitlink that tip declares; exit 1 when the
    remote is unreadable, the target is not fetched locally, a read the preview depends on
    fails, or the checkout would refuse, overwrite or strand local work (untracked,
    ignored or tracked files).
#>
[CmdletBinding()]
param(
    [string]$RepoRoot,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

# #5658: the default root is the clone this file belongs to, never the current directory. A
# session whose directory stayed in a submodule worktree was refused at every cycle, with
# nothing in the cycle able to change it (po-2025, 22-23/12). Run from any directory:
#   powershell.exe -ExecutionPolicy Bypass -File <clone>/scripts/claude/executor-preflight.ps1
if (-not $RepoRoot) {
    $RepoRoot = (& git -C $PSScriptRoot rev-parse --show-toplevel 2>$null)
}
if (-not $RepoRoot -or -not (Test-Path (Join-Path $RepoRoot '.git'))) {
    Write-Error '[executor-preflight] Repository root not found.'
    exit 1
}

function Invoke-GitChecked {
    param([string[]]$Arguments)
    & git -C $RepoRoot @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed with exit $LASTEXITCODE"
    }
}

# git for the -DryRun preview, in the #3731 canonical form: stderr is dropped at the
# cmd.exe layer and only the stdout lines come back. Under Windows PowerShell 5.1 a
# PS-level `2>$null` mints an ErrorRecord from any git stderr line and the file-global
# EAP=Stop turns it into a terminating NativeCommandError -- including the "fatal" of
# cat-file -e on a commit the probe is EXPECTED not to find (measured 18/12: the preview
# left through the catch block, exit 1 with no remedy line). Read-only command lines only;
# the exit code of the call is in $script:DryGitExit.
function Invoke-DryGit {
    param([string]$GitDir, [string]$CommandLine)
    $root = $GitDir.TrimEnd('\')
    $out = @(& cmd /c "git -C ""$root"" $CommandLine 2>nul")
    $script:DryGitExit = $LASTEXITCODE
    return $out
}

# A read whose result feeds a verdict must be able to say "unknown". With git's stderr
# dropped at the cmd.exe layer (Invoke-DryGit), a failed read comes back as an empty list,
# which the preview would read as "nothing to report" (review NanoClaw, 18/12 17:46Z:
# corrupt index -> `status --porcelain` exits 128 -> "0 tracked change(s)", exit 0). Every
# dry-run read goes through here; a non-zero exit stops the preview and names the command.
# The two `cat-file -e` probes keep the raw Invoke-DryGit: "not found" is their expected
# answer and each names its own remedy.
function Read-DryGit {
    param([string]$GitDir, [string]$CommandLine)
    $out = Invoke-DryGit $GitDir $CommandLine
    if ($script:DryGitExit -ne 0) {
        Write-Host ("[executor-preflight][DRY-RUN] git -C {0} {1} failed with exit {2}: what it reads is UNKNOWN, not empty -- the preview drops git's stderr, run that command yourself to read its error. Preview incomplete, exit 1." -f $GitDir, $CommandLine, $script:DryGitExit)
        exit 1
    }
    return $out
}

# Classifies one local path against the tree the checkout would bring: a file of the target
# tree at this path, a directory there, or a file where the target has the path of a
# directory. $Kind names the list in the message ("untracked file", "ignored file",
# "ignored directory"); -Directory for an entry that is itself a directory (a target
# directory at the same path is no collision then). Returns the collision line or $null.
function Get-DryCollision {
    param(
        [string]$Path,
        [System.Collections.Generic.HashSet[string]]$TargetFiles,
        [System.Collections.Generic.HashSet[string]]$TargetDirs,
        [string]$Kind,
        [switch]$Directory
    )
    if ($TargetFiles.Contains($Path)) { return "$Path ($Kind; a file of the target tree has this path)" }
    if (-not $Directory -and $TargetDirs.Contains($Path)) { return "$Path ($Kind; the target tree has a directory at this path)" }
    $parts = $Path.Split('/')
    for ($i = 1; $i -lt $parts.Length; $i++) {
        if ($TargetFiles.Contains(($parts[0..($i - 1)] -join '/'))) { return "$Path ($Kind; a file of the target tree has the path of its directory)" }
    }
    return $null
}

# The one helper line that explains a failed run (#4918): its first [ERROR] line or, when
# there is none, the WARN line of a failed server build. That failure is a WARN in the
# helper (the previous build stays usable; only -RequireFresh turns it into exit 1), and it
# is a failed build step all the same.
function Get-FreshnessHelperLine {
    param([string[]]$HelperOutput)
    $errors = @($HelperOutput | Where-Object { $_ -match '^\[ensure-build-fresh\]\[ERROR\] ' })
    if ($errors.Count -gt 0) { return $errors[0] }
    $buildWarns = @($HelperOutput | Where-Object { $_ -match '^\[ensure-build-fresh\]\[WARN\] ' -and $_ -match 'Build FAILED \(exit \d+\)|Build invocation threw' })
    if ($buildWarns.Count -gt 0) { return $buildWarns[0] }
    return $null
}

# Names what a failed freshness run was, from the helper's own lines (#4918). The helper
# exits 1 for two situations with two different remedies: it REFUSED the workspace install
# because live RSM hosts are there (nothing was built; the hosts have to go first), or a
# step of the build chain failed (workspace install, shared package build, server build).
# A reader told only "exit 1" cannot tell which, and asks for the wrong one.
function Get-FreshnessFailure {
    param([string[]]$HelperOutput)
    $refusals = @($HelperOutput | Where-Object { $_ -match '^\[ensure-build-fresh\]\[ERROR\] ' -and $_ -match 'REFUSED while \d+ RSM host process' })
    if ($refusals.Count -gt 0) { return 'install-refused' }
    if ($null -ne (Get-FreshnessHelperLine -HelperOutput $HelperOutput)) { return 'step-failed' }
    return 'unexplained'
}

# State of the live RSM config file (#5218). The wrapper (mcp-wrapper.cjs:50) and the server
# read mcps/internal/servers/roo-state-manager/.env and nothing else. Same test as the spawn
# guard and the restore helper (present, longer than zero bytes), spelled with -PathType Leaf
# so a directory named .env does not pass, and with Get-Item -Force for the size. Without
# -Force, Get-Item refuses a hidden file ("Could not find item") while Test-Path still sees
# it: a dot-file is hidden by name on Linux (the ubuntu CI runner measured it), and the file
# can carry the attribute on Windows (measured under 5.1 and 7.7, attribute set on purpose).
# Measured, never read: the file holds secrets, so only its state travels.
function Get-LiveMcpEnvState {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return 'absent' }
    if ((Get-Item -LiteralPath $Path -Force).Length -eq 0) { return 'empty' }
    return 'present'
}

# #3605: absorbing-form streak state (machine-local, outside the repo).
. (Join-Path $PSScriptRoot '..\common\executor-blockage-state.ps1')
# Bounded trace scan helper (Test-JsonlTailForPattern) -- see scripts/common.
. (Join-Path $PSScriptRoot '..\common\jsonl-tail-scan.ps1')
# #5484: login expiry read ahead of the stop, one field by name (Get-ClaudeLoginExpiry,
# Format-ClaudeLoginExpiry) and the #5484 message added to the #3169 trace pattern.
. (Join-Path $PSScriptRoot '..\common\claude-login-expiry.ps1')
# #3169: a real API auth error carries isApiErrorMessage":true on the same JSONL
# line as the OAuth message; dashboard quotes of the string do not (measured
# 2026-08-27: 28 raw hits = 26 citations + 2 real errors). Both orders covered.
# #5484 adds the message of the two stops this issue measures. The #3169 base
# stays declared under the same variable name, on its own line: the existing
# suite extracts it there, and New-OAuthExpiryPattern composes it at runtime.
$script:oauthExpiryBasePattern = 'OAuth session expired.*isApiErrorMessage":true|isApiErrorMessage":true.*OAuth session expired'
$script:oauthExpiryPattern = New-OAuthExpiryPattern -BasePattern $script:oauthExpiryBasePattern

function Find-OAuthExpirySignal {
    param([int]$MaxAgeHours = 48)

    $projectsRoot = Join-Path $HOME '.claude\projects'
    if (-not (Test-Path $projectsRoot)) {
        return @()
    }

    $cutoff = (Get-Date).AddHours(-$MaxAgeHours)
    $recentSessions = Get-ChildItem -Path $projectsRoot -Recurse -Filter '*.jsonl' -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $cutoff }

    # Bounded tail scan (measured 2026-11-23, po-2028): streaming every recent
    # trace end to end is unbounded -- 47 files / 5.87 GiB drove the whole
    # pre-flight to ~35-40 min for a warning that never blocks the cycle. The
    # marker is line-level and lives in recent activity, so the tail of each
    # trace answers the same question. EXECUTOR_PREFLIGHT_OAUTH_FULL_SCAN=1
    # restores the whole-file scan.
    $tailBytes = if ($env:EXECUTOR_PREFLIGHT_OAUTH_FULL_SCAN -eq '1') { 0 } else { 8388608 }

    $hits = @()
    foreach ($session in $recentSessions) {
        if (Test-JsonlTailForPattern -Path $session.FullName -Pattern $script:oauthExpiryPattern -MaxBytes $tailBytes) {
            $hits += $session.BaseName
        }
    }
    return $hits
}

# #3605: absorbing-form streak state (machine-local, outside the repo).
. (Join-Path $PSScriptRoot '..\common\executor-blockage-state.ps1')
# Bounded trace scan helper (Test-JsonlTailForPattern) -- see scripts/common.
. (Join-Path $PSScriptRoot '..\common\jsonl-tail-scan.ps1')

try {
    # #3605-incident: `git branch --show-current` returns an empty string for a
    # detached HEAD, which is what a submodule usually has. Calling `.Trim()` on
    # null throws a NullReferenceException with no actionable context. Guard
    # explicitly: a missing current branch means the root is wrong (-RepoRoot
    # names a submodule) or the clone is detached, not that the user is on a
    # non-main branch.
    # Merge stderr at the cmd.exe layer (#3731 class): a PS-level `2>&1` under
    # EAP=Stop (global here) lets PS 5.1 mint ErrorRecords from any git stderr
    # chatter (warnings, config advice) and promote it to a terminating
    # NativeCommandError on a call that succeeded — intermittent by nature.
    # cmd does the merge, PS only sees strings, and cmd propagates git's exit
    # code to $LASTEXITCODE.
    $branchRaw = & cmd /c "git -C ""$RepoRoot"" branch --show-current 2>&1"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not read current branch from $RepoRoot (git exit $LASTEXITCODE): $branchRaw"
    }
    $branch = ($branchRaw | Out-String).Trim()
    if ([string]::IsNullOrEmpty($branch)) {
        throw ("Empty current branch at $RepoRoot — likely a detached HEAD, or " +
               "-RepoRoot names a submodule. Run the pre-flight of the main clone by its " +
               "full path, without -RepoRoot: it works from any directory (#5658).")
    }
    if ($branch -ne 'main') {
        throw "Executor pre-flight must run from main, not '$branch'."
    }

    # #3900: disk gate BEFORE any pull/build write (fleet rule, po-203:Maintenance
    # 27/09 14:21Z: <5% = stop + [WARN]; <15% = clean own artifacts). The check
    # is measure-only and never deletes. Absent script = older checkout: skip
    # silently -- the pull below brings it, the gate arms from the next cycle.
    # Scope (#3900 review, ai-01): measure ONLY the drives this cycle writes to
    # (SystemDrive, RepoRoot, TEMP) -- a nearly-full data drive the worker never
    # touches must not stop the lane (measured F: 3.4% of 7.4 TB on ai-01).
    # -File cannot pass arrays: comma-joined list, split inside the target.
    $diskCheck = Join-Path $RepoRoot 'scripts/infra/check-disk-free.ps1'
    if (Test-Path $diskCheck) {
        $writeDrives = @($env:SystemDrive, (Split-Path -Qualifier $RepoRoot), (Split-Path -Qualifier $env:TEMP)) |
            ForEach-Object { $_.Trim().TrimEnd('\').ToUpper() } | Sort-Object -Unique
        $diskOutput = @(& cmd /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$diskCheck"" -Drive ""$($writeDrives -join ',')"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $diskOutput) { Write-Host $line }
        $diskExit = $LASTEXITCODE
        if ($diskExit -eq 3) {
            Write-Host '[executor-preflight][DISK-BLOCK] A fixed drive is under 5% free - STOP per fleet rule (IISManagement 27/09). Post [WARN] on the workspace dashboard and clean own artifacts; free space before re-running. Nothing to repair on the build side.'
            exit 1
        } elseif ($diskExit -ne 0) {
            Write-Host "[executor-preflight][DISK-WARN] disk check exit $diskExit (a drive under 15%, or measurement failure) - relay [WARN] on the workspace dashboard and clean own artifacts this cycle. Continuing."
        }
    }

    # -DryRun (friction po-2023, 18/12 10:11Z; review po-2023 14:54Z): the UAC & dry-run
    # rule requires a dry run before acting on a dirty worktree, and this script had none.
    # The preview covers the envelope and writes NOTHING: no fetch-tracking update, no pull,
    # no submodule checkout, no build, no probe (probes can post), no blockage state. Only
    # read-only git calls (status, rev-parse, ls-tree, ls-remote, cat-file, rev-list,
    # ls-files, diff, for-each-ref). A precondition that would stop the real run (branch not
    # main, repo root missing, disk block) stops the preview the same way, exit 1; so does
    # what the preview cannot settle -- remote main unreadable, post-pull target not
    # fetched locally, a git read that fails, collision check impossible, or a checkout
    # that would refuse, overwrite or strand local work. A completed preview exits 0.
    if ($DryRun) {
        Write-Host '[executor-preflight][DRY-RUN] Preview only: nothing is written (no pull, no submodule update, no build, no probe, no state file).'

        # 1. Parent checkout state at stake
        $dryParentTop = ((Read-DryGit $RepoRoot 'rev-parse --show-toplevel') -join ' ').Trim()
        # --no-optional-locks on both status reads (review myia-ai-01, 18/12 20:52Z):
        # a plain `status --porcelain` refreshes the index stat data and writes the
        # index back when a tracked file was touched without a change. Measured
        # 18/12 on a throwaway repository (git 2.55.0.windows.5, PowerShell 7 and
        # 5.1): index rewritten by the plain form, untouched by this one.
        $dryParentStatus = @(Read-DryGit $RepoRoot '--no-optional-locks status --porcelain')
        $dryParentTracked = @($dryParentStatus | Where-Object { $_ -notmatch '^\?\?' })
        $dryParentUntracked = @($dryParentStatus | Where-Object { $_ -match '^\?\?' })
        Write-Host ("[executor-preflight][DRY-RUN] parent: {0} tracked change(s), {1} untracked entry(ies)." -f $dryParentTracked.Count, $dryParentUntracked.Count)
        foreach ($line in ($dryParentStatus | Select-Object -First 20)) { Write-Host ("[executor-preflight][DRY-RUN]   parent-entry: " + $line) }
        if ($dryParentStatus.Count -gt 20) { Write-Host ("[executor-preflight][DRY-RUN]   ... " + ($dryParentStatus.Count - 20) + " more parent entries") }

        # 2. What the synchronization would bring (review po-2023, 18/12 14:54Z). The pull
        # fast-forwards main to the REMOTE tip, so that tip -- not HEAD -- declares the
        # gitlink the submodule update targets. ls-remote names the tip and moves no ref.
        # An unreadable remote or a tip that is not in the local repository stops the
        # preview (exit 1): the post-pull state is unknown, not "unchanged".
        $dryRemoteOut = @(& cmd /c "git -C ""$RepoRoot"" ls-remote --exit-code origin refs/heads/main 2>&1" | ForEach-Object { "$_" })
        $dryRemoteExit = $LASTEXITCODE
        # The tip line is looked for anywhere: stderr is merged into $dryRemoteOut.
        $dryTarget = $null
        if ($dryRemoteExit -eq 0) {
            foreach ($line in $dryRemoteOut) {
                if ("$line" -match '^([0-9a-f]{40})\s+refs/heads/main$') { $dryTarget = $Matches[1] }
            }
        }
        if (-not $dryTarget) {
            Write-Host ("[executor-preflight][DRY-RUN] remote main unreadable (git ls-remote exit {0}): {1}" -f $dryRemoteExit, (($dryRemoteOut | Select-Object -First 3) -join ' '))
            Write-Host '[executor-preflight][DRY-RUN] pull outcome UNKNOWN -- the real run would stop on its fetch. Preview incomplete, exit 1.'
            exit 1
        }
        $dryHead = ((Read-DryGit $RepoRoot 'rev-parse HEAD') -join ' ').Trim()
        Write-Host ("[executor-preflight][DRY-RUN] remote main is {0}; local HEAD is {1}." -f $dryTarget, $dryHead)
        Invoke-DryGit $RepoRoot "cat-file -e ""$dryTarget^{commit}""" | Out-Null
        if ($script:DryGitExit -ne 0) {
            Write-Host ("[executor-preflight][DRY-RUN] remote main {0} is not in the local repository: the pull would bring it, and the gitlink it declares for mcps/internal is UNKNOWN here (a dry-run fetches nothing). Remedy: git fetch origin (moves remote-tracking refs only, touches no file), then run the preview again." -f $dryTarget)
            Write-Host '[executor-preflight][DRY-RUN] post-pull target UNKNOWN -- preview incomplete, exit 1.'
            exit 1
        }
        $dryBring = ((Read-DryGit $RepoRoot "rev-list --count $dryHead..$dryTarget") -join ' ').Trim()
        $dryLocalOnly = ((Read-DryGit $RepoRoot "rev-list --count $dryTarget..$dryHead") -join ' ').Trim()
        Write-Host ("[executor-preflight][DRY-RUN] the pull would bring {0} commit(s) to HEAD and leave {1} local-only commit(s) (a pull merges when the local branch has its own commits; --no-rebase)." -f $dryBring, $dryLocalOnly)
        # A preview exits 0 on the rest of its checks; with local-only commits the
        # real run is not the fast-forward that message suggests (review
        # myia-ai-01, 18/12 20:52Z): said here, in so many words.
        if ($dryLocalOnly -match '^[1-9]\d*$') {
            if ($dryBring -match '^[1-9]\d*$') {
                Write-Host ("[executor-preflight][DRY-RUN] main holds {0} commit(s) that origin lacks and lacks {1}: the real run (pull --no-rebase --autostash) would MERGE them into main -- a merge commit on main, or a conflict the pre-flight reports after it. The preview exits on its other checks only." -f $dryLocalOnly, $dryBring)
            } else {
                Write-Host ("[executor-preflight][DRY-RUN] main holds {0} commit(s) that origin lacks and lacks none: the real pull would bring nothing (already up to date)." -f $dryLocalOnly)
            }
        }

        # 3. What submodule materialization would do with mcps/internal, against the gitlink
        # the pull would bring (the tree of $dryTarget, not of HEAD).
        $drySubPath = Join-Path $RepoRoot 'mcps/internal'
        $dryHeadGitlink = ((Read-DryGit $RepoRoot 'ls-tree HEAD mcps/internal') -split '\s+')[2]
        $dryGitlink = ((Read-DryGit $RepoRoot "ls-tree $dryTarget mcps/internal") -split '\s+')[2]
        if ($dryHeadGitlink -ne $dryGitlink) {
            Write-Host ("[executor-preflight][DRY-RUN] mcps/internal gitlink: parent HEAD declares {0}, remote main declares {1} -- the update would check out {1}." -f $dryHeadGitlink, $dryGitlink)
        }
        $drySubTop = $null
        if (Test-Path $drySubPath) { $drySubTop = ((Read-DryGit $drySubPath 'rev-parse --show-toplevel') -join ' ').Trim() }
        if (-not $drySubTop -or $drySubTop -eq $dryParentTop) {
            if ($dryGitlink) {
                Write-Host ("[executor-preflight][DRY-RUN] mcps/internal is not a populated submodule: the update would materialize it at gitlink {0} (declared by remote main)." -f $dryGitlink)
            } else {
                Write-Host '[executor-preflight][DRY-RUN] mcps/internal is not a populated submodule and remote main declares no gitlink for it: the update would do nothing and the real run would stop on the submodule identity check.'
            }
        } else {
            $drySubHead = ((Read-DryGit $drySubPath 'rev-parse HEAD') -join ' ').Trim()
            if ($drySubHead -eq $dryGitlink) {
                Write-Host ("[executor-preflight][DRY-RUN] mcps/internal HEAD {0} already matches the gitlink remote main declares." -f $drySubHead)
            } else {
                Write-Host ("[executor-preflight][DRY-RUN] mcps/internal HEAD {0} differs from that gitlink: the update would check out {1}." -f $drySubHead, $dryGitlink)
            }
            $drySubStatus = @(Read-DryGit $drySubPath '--no-optional-locks status --porcelain')
            $drySubTracked = @($drySubStatus | Where-Object { $_ -notmatch '^\?\?' })
            $drySubUntracked = @($drySubStatus | Where-Object { $_ -match '^\?\?' })
            Write-Host ("[executor-preflight][DRY-RUN] mcps/internal worktree: {0} tracked change(s), {1} untracked entry(ies)." -f $drySubTracked.Count, $drySubUntracked.Count)
            foreach ($line in ($drySubStatus | Select-Object -First 20)) { Write-Host ("[executor-preflight][DRY-RUN]   submodule-entry: " + $line) }
            if ($drySubStatus.Count -gt 20) { Write-Host ("[executor-preflight][DRY-RUN]   ... " + ($drySubStatus.Count - 20) + " more submodule entries") }

            # 3b. Would the checkout touch local work? It needs the target commit locally.
            Invoke-DryGit $drySubPath "cat-file -e ""$dryGitlink^{commit}""" | Out-Null
            if ($script:DryGitExit -ne 0) {
                Write-Host ("[executor-preflight][DRY-RUN] submodule commit {0} is not in the local submodule repository: whether the checkout would overwrite an untracked file is UNKNOWN (the real update fetches that commit first). Remedy: git -C mcps/internal fetch origin, then run the preview again." -f $dryGitlink)
                Write-Host '[executor-preflight][DRY-RUN] collision check UNKNOWN -- preview incomplete, exit 1.'
                exit 1
            }
            $dryTargetFiles = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
            $dryTargetDirs = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
            # core.quotepath=false on every list below: names come raw on both sides, so a
            # non-ASCII path compares equal whatever code page decoded the output.
            foreach ($p in (Read-DryGit $drySubPath "-c core.quotepath=false ls-tree -r --name-only $dryGitlink")) {
                if (-not $p) { continue }
                [void]$dryTargetFiles.Add($p)
                $parts = $p.Split('/')
                for ($i = 1; $i -lt $parts.Length; $i++) { [void]$dryTargetDirs.Add(($parts[0..($i - 1)] -join '/')) }
            }
            $dryCollisions = @()
            $dryIgnoredHits = @()
            foreach ($p in (Read-DryGit $drySubPath '-c core.quotepath=false ls-files --others --exclude-standard')) {
                if (-not $p) { continue }
                $hit = Get-DryCollision -Path $p -TargetFiles $dryTargetFiles -TargetDirs $dryTargetDirs -Kind 'untracked file'
                if ($hit) { $dryCollisions += $hit }
            }
            # Ignored files are outside the --exclude-standard list above, and git does not
            # protect them: a checkout replaces an ignored file or directory that sits at a
            # path of the target tree and stops for none of them (measured git 2.55, four
            # shapes: file at a target file path, file at a target directory path, file
            # under a path the target holds as a file, directory at a target file path; an
            # ignored file beside an incoming file, not at its path, is left alone). Named
            # here, and they stop the preview like the untracked ones do: the real run
            # would not stop (review NanoClaw, 18/12 17:46Z). --directory collapses whole
            # ignored directories (127 042 listed files -> 75 entries and 9.5 s -> 0.4 s on
            # the real submodule); a collapsed directory is listed before its own files
            # (a/ then a/b), so one report per directory, not one per file under it.
            $dryIgnoredDirs = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
            # A collapsed directory that hit nothing and sits where the target tree
            # has a directory: nothing is known yet about the files INSIDE it. The
            # listing gave `sub/` alone, a target directory at the same path is no
            # collision for the directory, and a target file `sub/s.txt` went
            # unseen -- the preview said clean while the checkout replaces the
            # ignored file (point of po-2023 18/12 20:11Z, review myia-ai-01
            # 20:52Z). Only these subtrees are expanded; the --directory speed-up
            # stays everywhere else.
            $dryCollapsed = [System.Collections.Generic.List[string]]::new()
            foreach ($p in (Read-DryGit $drySubPath '-c core.quotepath=false ls-files --others -i --exclude-standard --directory')) {
                if (-not $p) { continue }
                $isDir = $p.EndsWith('/')
                $name = $p.TrimEnd('/')
                $parts = $name.Split('/')
                $under = $false
                for ($i = 1; $i -lt $parts.Length; $i++) {
                    if ($dryIgnoredDirs.Contains(($parts[0..($i - 1)] -join '/'))) { $under = $true; break }
                }
                if ($under) { continue }
                $kind = if ($isDir) { 'ignored directory' } else { 'ignored file' }
                $hit = Get-DryCollision -Path $name -TargetFiles $dryTargetFiles -TargetDirs $dryTargetDirs -Kind $kind -Directory:$isDir
                if ($hit) {
                    $dryIgnoredHits += $hit
                    if ($isDir) { [void]$dryIgnoredDirs.Add($name) }
                } elseif ($isDir -and $dryTargetDirs.Contains($name)) {
                    $dryCollapsed.Add($name)
                }
            }
            foreach ($dir in $dryCollapsed) {
                foreach ($p in (Read-DryGit $drySubPath "-c core.quotepath=false ls-files --others -i --exclude-standard -- ""$dir/""")) {
                    if (-not $p) { continue }
                    $hit = Get-DryCollision -Path $p -TargetFiles $dryTargetFiles -TargetDirs $dryTargetDirs -Kind 'ignored file'
                    if ($hit) { $dryIgnoredHits += $hit }
                }
            }
            $dryRewritten = @(Read-DryGit $drySubPath "-c core.quotepath=false diff --name-only $drySubHead $dryGitlink")
            # diff-index, not diff: `git diff --name-only HEAD` compares the worktree and
            # refreshes the index stat data, writing .git/index back -- measured 18/12 on
            # throwaway repositories (git 2.55.0.windows.5): stale stat data, index
            # rewritten by `diff --name-only HEAD` even under --no-optional-locks;
            # `diff-index --name-only HEAD` leaves it byte-identical and returns the same
            # names on 9 of 10 states (only a staged rename lists both names, a superset).
            foreach ($p in (Read-DryGit $drySubPath '-c core.quotepath=false diff-index --name-only HEAD')) {
                if ($p -and ($dryRewritten -contains $p)) { $dryCollisions += "$p (local tracked change; the checkout rewrites this path)" }
            }
            if ($dryCollisions.Count -gt 0) {
                Write-Host ("[executor-preflight][DRY-RUN] mcps/internal: {0} path(s) the checkout of {1} would refuse -- git does not overwrite them:" -f $dryCollisions.Count, $dryGitlink)
                foreach ($c in ($dryCollisions | Select-Object -First 20)) { Write-Host ("[executor-preflight][DRY-RUN]   collision: " + $c) }
                if ($dryCollisions.Count -gt 20) { Write-Host ("[executor-preflight][DRY-RUN]   ... " + ($dryCollisions.Count - 20) + " more collisions") }
                Write-Host '[executor-preflight][DRY-RUN] the real run would stop on the submodule update with these paths in place -- move or preserve them first. Preview stops here, exit 1.'
                exit 1
            }
            if ($dryIgnoredHits.Count -gt 0) {
                Write-Host ("[executor-preflight][DRY-RUN] mcps/internal: {0} ignored path(s) the checkout of {1} would overwrite or delete without stopping -- git does not protect ignored files:" -f $dryIgnoredHits.Count, $dryGitlink)
                foreach ($c in ($dryIgnoredHits | Select-Object -First 20)) { Write-Host ("[executor-preflight][DRY-RUN]   overwrite: " + $c) }
                if ($dryIgnoredHits.Count -gt 20) { Write-Host ("[executor-preflight][DRY-RUN]   ... " + ($dryIgnoredHits.Count - 20) + " more ignored paths") }
                Write-Host '[executor-preflight][DRY-RUN] the real run would not stop on them: move or preserve them first. Preview stops here, exit 1.'
                exit 1
            }
            if ($drySubHead -ne $dryGitlink) {
                # Commits the submodule HEAD holds beyond the target: the update moves the
                # detached HEAD back; without a ref that contains them, only the reflog
                # keeps them.
                $drySubAhead = ((Read-DryGit $drySubPath "rev-list --count $dryGitlink..$drySubHead") -join ' ').Trim()
                # Every ref that contains the commit, not `branch -r`: a local branch or a
                # tag holds a commit just as a remote branch does, and `branch -r` saw only
                # the last (review NanoClaw, 18/12 17:46Z: a local branch was refused).
                # Output is `<sha> <type>` TAB `<refname>`; for-each-ref prints no symbolic
                # `->` line.
                $drySubHolders = @(Read-DryGit $drySubPath "for-each-ref --contains $drySubHead" | ForEach-Object { ($_ -split "`t")[-1].Trim() })
                if ($drySubAhead -match '^[1-9]\d*$' -and $drySubHolders.Count -eq 0) {
                    Write-Host ("[executor-preflight][DRY-RUN] mcps/internal HEAD holds {0} commit(s) not in the target tree and no ref (branch, tag or remote) contains them: the update moves the detached HEAD back and they would stay reachable only through the reflog. Push or preserve them first. Preview stops here, exit 1." -f $drySubAhead)
                    exit 1
                }
                if ($drySubAhead -match '^[1-9]\d*$') {
                    Write-Host ("[executor-preflight][DRY-RUN] mcps/internal HEAD holds {0} commit(s) not in the target tree; a ref contains them ({1}) -- no work is lost when the update moves HEAD." -f $drySubAhead, $drySubHolders[0])
                }
            }
            Write-Host ("[executor-preflight][DRY-RUN] mcps/internal: no untracked file, no ignored file and no local tracked change collides with the tree of {0}." -f $dryGitlink)
        }

        # 4. What the rest of the envelope would run (presence only, nothing invoked)
        $dryHelper = Join-Path $RepoRoot 'scripts/claude/ensure-build-fresh.ps1'
        Write-Host ("[executor-preflight][DRY-RUN] freshness helper present: {0}; the real run would invoke it in strict mode after synchronization." -f (Test-Path $dryHelper))
        Write-Host '[executor-preflight][DRY-RUN] preview complete; no write performed.'
        exit 0
    }

    # No submodule recursion on the all-branch fetch: with the default
    # on-demand mode, a parent branch whose gitlink was never pushed to the
    # submodule remote makes git fetch that SHA and fail ("upload-pack: not our
    # ref"), which aborted the whole pre-flight. Measured 03/10 on po-2024 and
    # web1, after two old recovery branches were pushed at 01:51Z. The
    # submodule update below fetches the one SHA main actually needs.
    Invoke-GitChecked @('fetch', '--recurse-submodules=no', 'origin')
    Invoke-GitChecked @('pull', 'origin', 'main', '--no-rebase', '--autostash')

    # `--autostash` ne fait PAS echouer le pull quand la remise de la remise
    # conflicte : mesure du 11/09 (git 2.50.1, depot jetable, edit local divergent
    # de l'upstream) -> exit **0**, arbre laisse en `UU`, marqueurs `<<<<<<< Updated
    # upstream` dans les fichiers, `stash@{0}: autostash` residuel. `Invoke-GitChecked`
    # ne lit que `$LASTEXITCODE` : sans cette garde le preflight enchaine et le build
    # tourne sur un arbre porteur de marqueurs de conflit. Les edits ne sont pas
    # perdus — ils sont dans la remise — mais rien ne le SIGNALE.
    # Un arbre simplement sale apres remise reussie est normal (c'est le but
    # d'`--autostash`) : seul un chemin NON FUSIONNE est un STOP.
    $unmerged = @(& git -C $RepoRoot status --porcelain) | Where-Object { $_ -match '^(DD|AU|UD|UA|DU|AA|UU)' }
    if ($unmerged) {
        $residual = @(& git -C $RepoRoot stash list) | Where-Object { $_ -match 'autostash' }
        throw ("Autostash conflict after pull: {0} unmerged path(s) -> {1}. " -f $unmerged.Count, ($unmerged -join '; ')) +
              ("Your edits are safe in the stash ({0} autostash entry/entries); resolve them, then re-run the pre-flight." -f $residual.Count)
    }
    Invoke-GitChecked @('submodule', 'update', '--init', 'mcps/internal')

    $parentTop = (& git -C $RepoRoot rev-parse --show-toplevel).Trim()
    $submodulePath = Join-Path $RepoRoot 'mcps/internal'
    $submoduleTop = (& git -C $submodulePath rev-parse --show-toplevel).Trim()
    if ($LASTEXITCODE -ne 0 -or $submoduleTop -eq $parentTop) {
        throw 'mcps/internal is not a populated submodule; git -C resolved to the parent repository.'
    }

    $gitlink = ((& git -C $RepoRoot ls-tree HEAD mcps/internal) -split '\s+')[2]
    $submoduleHead = (& git -C $submodulePath rev-parse HEAD).Trim()
    if ($gitlink -ne $submoduleHead) {
        throw "mcps/internal HEAD $submoduleHead does not match parent gitlink $gitlink."
    }

    # #5218: the live RSM config file, once the submodule is materialized and BEFORE anything
    # builds. A build can succeed on a seat whose .env is gone (ai-01, 08/12) and say
    # nothing about it; the hosts already running keep their config in memory, so the session
    # looks alive. No auto-restore here: the local backup carries the values and identifiers
    # it held when it was taken, so the lane restores on purpose and reports it.
    $liveMcpEnvState = Get-LiveMcpEnvState -Path (Join-Path $RepoRoot 'mcps/internal/servers/roo-state-manager/.env')
    if ($liveMcpEnvState -ne 'present') {
        throw "[ENV-MISSING] The live RSM config file is ${liveMcpEnvState}: mcps/internal/servers/roo-state-manager/.env. Every RSM host started from now on has no configuration at all, while the hosts already running keep theirs in memory (on ai-01, 08/12, the loss went unseen for 2h45, #5218). No build was attempted. Remedy: run scripts/mcp/restore-mcp-env.ps1, which restores the local off-git backup (%USERPROFILE%\.roo-state-manager\.env), or re-propagate the secrets when no backup exists; then run scripts/claude/executor-preflight.ps1 again."
    }

    $helper = Join-Path $RepoRoot 'scripts/claude/ensure-build-fresh.ps1'
    if (-not (Test-Path $helper)) {
        throw "Freshness helper missing after pull: $helper"
    }

    # Output captured (then re-emitted) so the #3605 discriminant can read the
    # helper's status lines: [REBUILT] presence and the stale-hosts count.
    # Merge stderr at the cmd.exe layer (#3731 class, lot 2): the helper's
    # child (npm) can emit stderr on a successful build, and a PS-level `2>&1`
    # let PS 5.1 wrap it in ErrorRecords — the EAP-relax previously kept here
    # only suppressed the promotion instead of removing the ErrorRecords.
    # With cmd doing the merge, PS only ever sees strings under any EAP, so
    # the relax block is gone; cmd propagates the helper's exit code (incl.
    # the 10 discriminated below) to $LASTEXITCODE.
    $helperOutput = @(& cmd /c "powershell.exe -ExecutionPolicy Bypass -File ""$helper"" -RepoRoot ""$RepoRoot"" -RequireFresh 2>&1" | ForEach-Object { "$_" })
    foreach ($line in $helperOutput) { Write-Host $line }
    $freshExit = $LASTEXITCODE
    if ($freshExit -eq 10) {
        # #3605 (user-approved 2026-09-13): escalate after N=3 repetitions of the
        # ABSORBING form -- live hosts predate a build this run did NOT rebuild.
        # A [REBUILT] run changed the state, so it is a different signature, not
        # a repetition. No kill, no auto-retry: the escalation asks for the
        # interactive restart, the following cycles run short.
        $rebuiltThisRun = [bool](@($helperOutput) | Where-Object { $_ -match '\[ensure-build-fresh\]\[REBUILT\]' })
        $staleCount = 0
        $armLine = @($helperOutput) | Where-Object { $_ -match '\[ensure-build-fresh\]\[ARM\]' -and $_ -match 'predating build/index\.js' } | Select-Object -First 1
        if ($armLine -match '(\d+) predating build/index\.js') { $staleCount = [int]$Matches[1] }
        $signature = Get-BlockageSignature -ProcessPrecedesBuild ($staleCount -gt 0) -StaleCount $staleCount -RebuiltThisRun $rebuiltThisRun
        $blockage = $null
        if ($signature) { $blockage = Update-BlockageState -Signature $signature -StatePath (Get-BlockageStatePath) }
        if ($blockage -and $blockage.Escalate) {
            Write-Host ("[executor-preflight][ESCALATE] Absorbing exit-10 repeated {0} time(s) (signature '{1}'): identical interactive blockage. Post ONE [ASK] to the user (full-quit VS Code restart), then run short cycles -- 1-line report, no Phase-1 collection, no new [ASK] -- until this pre-flight returns 0. No kill, no auto-retry (#3605)." -f $blockage.Streak, $signature) -ForegroundColor Magenta
        } elseif ($blockage -and $blockage.ShortCycle) {
            Write-Host ("[executor-preflight][SHORT-CYCLE] Absorbing exit-10 already escalated (streak {0}, signature '{1}'): 1-line report only, no full re-scan, no new [ASK] (#3605)." -f $blockage.Streak, $signature) -ForegroundColor Yellow
        } else {
            Write-Host '[executor-preflight][RESTART-REQUIRED] Build is fresh on disk, but live RSM hosts predate it. Restart VS Code now; do not continue this executor cycle.' -ForegroundColor Red
        }
        exit 10
    }
    # Any non-10 outcome means the absorbing form is not currently observed: the
    # streak and the short-cycle flag reset with it (#3605).
    Clear-BlockageState -StatePath (Get-BlockageStatePath)
    if ($freshExit -ne 0) {
        # The helper's own words travel with the verdict: a reader of this line alone
        # gets the step, the package at fault and the tail of the failing command.
        $helperError = @(Get-FreshnessHelperLine -HelperOutput $helperOutput)
        $failure = Get-FreshnessFailure -HelperOutput $helperOutput
        if ($failure -eq 'install-refused') {
            # Not a build failure: nothing was built, and no fix to the source will change it.
            throw "[WS-INSTALL-REFUSED] No build was attempted: ensure-build-fresh.ps1 REFUSED the workspace install in mcps/internal, because live RSM hosts are running and 'npm ci' would remove the dependency trees they use (roo-extensions #4918). Remedy: full-quit VS Code on an interactive seat to stop the RSM hosts, run scripts/claude/executor-preflight.ps1 again, or run 'npm ci' in mcps/internal yourself with VS Code closed. Helper said: $($helperError -join ' ')"
        }
        if ($failure -eq 'step-failed') {
            throw "[BUILD-FAILED] A step of the build chain failed (exit $freshExit): the workspace install, the @vibesync/core build or the server build in ensure-build-fresh.ps1. No server vintage was published. Remedy: fix the cause the quoted line names (a failing npm install, a failing build), then run scripts/claude/executor-preflight.ps1 again. Helper said: $($helperError -join ' ')"
        }
        throw "ensure-build-fresh.ps1 could not guarantee freshness (exit $freshExit)."
    }

    # #5484: two stops this issue measures carry ANOTHER message than #3169's, and
    # none was announced — the login expiry date was in the file all along. One
    # field is read, as a date; WARN under 7 days, never blocking, no other field.
    $loginExpiry = Get-ClaudeLoginExpiry
    $loginExpiryLines = Format-ClaudeLoginExpiry -Probe $loginExpiry
    foreach ($line in $loginExpiryLines) {
        if ($line -match '\[LOGIN-EXPIRY\]') { Write-Warning $line } else { Write-Host $line }
    }
    $script:loginExpiryWarned = ($loginExpiry.state -ne 'dated' -or $loginExpiry.daysLeft -lt $script:claudeLoginExpiryWarnDays)

    # #3169 option (b): WARN, never a blocking exit — the executor cycle continues,
    # the silent cadence killer just becomes visible at every pre-flight.
    $oauthExpiredSessions = @(Find-OAuthExpirySignal)
    if ($oauthExpiredSessions.Count -gt 0) {
        $firstSessions = ($oauthExpiredSessions | Select-Object -First 3) -join ', '
        Write-Warning ("[executor-preflight][OAUTH-EXPIRED] {0} local session(s) hit 'OAuth session expired' API errors in the last 48h: {1}. Executor cadence can die silently while the session looks alive — re-auth via /login is INTERACTIVE-ONLY (#3169)." -f $oauthExpiredSessions.Count, $firstSessions)
    }

    # #4340: deny-sans-repli probe (handshake, never flags). Same WARN-never-block
    # posture as #3169 above: a finding means the affected CAPABILITY (notebook
    # editing on a NotebookEdit-deny seat) is impossible and must never be worked
    # around — the cycle itself continues, the standing signal stays visible at
    # every pre-flight until the workspace decides to provision the fallback
    # (per-workspace arbitration 24/10, #4340 point 4 — no blind fleet deploy).
    # Absent script = older checkout: skip silently, the pull above brings it.
    $denyProbe = Join-Path $RepoRoot 'scripts/diagnostic/check-deny-fallback.py'
    if (Test-Path $denyProbe) {
        # Merge stderr at the cmd.exe layer (#3731 class): the probe writes its
        # findings to stdout but python can chatter on stderr on a clean run.
        $probeOutput = @(& cmd /c "python ""$denyProbe"" --workspace ""$RepoRoot"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $probeOutput) { Write-Host $line }
        $probeExit = $LASTEXITCODE
        # #5365: the probe closes its report with [DECIDED] when every finding carries a user decision already recorded for this seat (scripts/diagnostic/deny-fallback-decisions.json). The capability stays BLOCKED and the WARN stays in every pre-flight; only the ask goes — an answered question is never re-asked.
        $decisionRecorded = $false
        foreach ($line in $probeOutput) {
            if ("$line" -match '^\[DECIDED\]') { $decisionRecorded = $true }
        }
        if ($probeExit -eq 2 -and $decisionRecorded) {
            Write-Warning ("[executor-preflight][DENY-FALLBACK] deny-sans-repli finding above: a denied tool's designated fallback does not answer on this seat. The capability is BLOCKED — never work around it (no .ipynb JSON bytesplice, no NotebookEdit). A user decision is already recorded for this seat (#5365): relay [WARN] on the workspace dashboard only — do NOT open a registry [ASK] for it. Provisioning remains a per-workspace user decision (#4340). The cycle continues.")
        } elseif ($probeExit -eq 2) {
            Write-Warning ("[executor-preflight][DENY-FALLBACK] deny-sans-repli finding above: a denied tool's designated fallback does not answer on this seat. The capability is BLOCKED — never work around it (no .ipynb JSON bytesplice, no NotebookEdit). Relay [WARN]+[ASK] on the workspace dashboard; provisioning is a per-workspace user decision (#4340). The cycle continues.")
        } elseif ($probeExit -ne 0) {
            Write-Warning ("[executor-preflight][DENY-FALLBACK] probe instrument error (exit $probeExit) — the deny-fallback state is UNKNOWN this cycle. Relay [WARN] on the workspace dashboard.")
        }
    }

    # #4336: fleet-manifest drift check (read-only, measured 0.117 s median over
    # 5 runs on ai-01). The MCP state a seat carries cannot be read from inside
    # the session it affects: location 3 disables are indexed by the ABSOLUTE
    # workspace path, so a relocated workspace silently re-enables a server
    # (#4195) and nothing in the session says so. Same WARN-never-block posture
    # as #3169/#4340 above — the pre-flight never fails on drift.
    # Absent script = older checkout: skip silently, the pull above brings it.
    $manifestCheck = Join-Path $RepoRoot 'scripts/diagnostic/verify-fleet-manifest.py'
    if (Test-Path $manifestCheck) {
        $manifestOutput = @(& cmd /c "python ""$manifestCheck"" --workspace ""$RepoRoot"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $manifestOutput) { Write-Host $line }
        $manifestExit = $LASTEXITCODE
        if ($manifestExit -eq 2) {
            Write-Warning '[executor-preflight][MANIFEST-DRIFT] live MCP config deviates from .claude/configs/fleet-manifest.json (finding above). Relay [WARN] on the workspace dashboard: a required server missing or disabled means this seat cannot do its job. Repair the config, or record an explicit override in the manifest — never work around a missing required server, and never re-enable a workspace disable blind.'
        } elseif ($manifestExit -ne 0) {
            Write-Warning ("[executor-preflight][MANIFEST-DRIFT] verifier instrument error (exit $manifestExit) — declared-vs-live MCP state is UNKNOWN this cycle. Relay [WARN] on the workspace dashboard.")
        }
    }

    # #2368 volet 2: global-rules deployment check. The rules in
    # .claude/configs/rules/ are the ONLY copy since 09/11 — their project
    # duplicates in .claude/rules/ were removed because a deployed seat loaded
    # the same subject twice per session. That removal leaves one hole: a seat
    # that never ran Deploy-GlobalConfig -Target rules would lose the rule in
    # silence. This probe closes it (and re-flags any duplicate re-introduced).
    # Same WARN-never-block posture as #3169/#4340/#4336: a finding is relayed,
    # the cycle continues.
    # Absent script = older checkout: skip silently, the pull above brings it.
    $rulesCheck = Join-Path $RepoRoot 'scripts/diagnostic/check-global-rules.py'
    if (Test-Path $rulesCheck) {
        $rulesOutput = @(& cmd /c "python ""$rulesCheck"" --repo ""$RepoRoot"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $rulesOutput) { Write-Host $line }
        $rulesExit = $LASTEXITCODE
        if ($rulesExit -eq 2) {
            Write-Warning '[executor-preflight][RULES-DEPLOY] a global rule is missing, stale, or duplicated on this seat (finding above). A rule living in .claude/configs/rules/ is loaded from ~/.claude/rules/ ONLY — an undeployed seat silently loses it, and a copy back in .claude/rules/ loads it twice. Relay [WARN] on the workspace dashboard, then deploy it. The cycle continues.'
        } elseif ($rulesExit -ne 0) {
            Write-Warning ("[executor-preflight][RULES-DEPLOY] probe instrument error (exit $rulesExit) — this seat's global-rule state is UNKNOWN this cycle. Relay [WARN] on the workspace dashboard.")
        }
    }

    # po-2028 crash guard (mandat user 06/11 : chaque crash -> forensic ET garde). The
    # night of 05->06/11 this seat crashed at 07:08 (Kernel-Power 41, power loss / hard
    # hang), auto-rebooted, and the crash went UNNOTICED until the user woke the lane:
    # the cycle never looked at the boot state. This probe reports the most recent
    # UNACKNOWLEDGED unclean shutdown (it survives a clean manual reboot before the
    # next cycle — measured: crash 07:08 -> auto-boot 09:23 -> clean reboot 09:52).
    # Same WARN-never-block posture as #3169/#4340/#4336 above: relayed as a
    # Write-Warning, the cycle continues. The agent relays the [WARN] (forensic) then
    # acknowledges via the probe's -Acknowledge switch; a crash never acknowledged is
    # retried next cycle. No literal status statement is written in this branch (three
    # neighbour tests widen their window to this file's single exit at the end and a
    # status literal in a comment trips their "warns without blocking" guard, #4388 r2).
    # Absent script = older checkout: skip silently, the pull above brings it.
    $crashProbe = Join-Path $RepoRoot 'scripts/diagnostic/check-unclean-boot.ps1'
    if (Test-Path $crashProbe) {
        $crashOutput = @(& cmd /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$crashProbe"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $crashOutput) { Write-Host $line }
        $crashExit = $LASTEXITCODE
        if ($crashExit -eq 2) {
            Write-Warning '[executor-preflight][UNCLEAN-BOOT] this seat crashed before this session and it has not been reported yet (detail above). Relay [WARN] on the workspace dashboard with the forensic, confirm the cron cadence survived, then acknowledge the probe (scripts/diagnostic/check-unclean-boot.ps1 -Acknowledge) - ONLY once the WARN has actually been relayed: a failed relay must not ack, or the crash is silenced and retried never. The cycle continues: a crash is a fact to surface, never a blocker.'
        } elseif ($crashExit -ne 0) {
            Write-Warning ("[executor-preflight][UNCLEAN-BOOT] probe instrument error (exit $crashExit) — crash state is UNKNOWN this cycle. Relay [WARN] on the workspace dashboard.")
        }
    }

    # #4289 grain h-RSM: a seat whose RSM is suffering cannot report it through RSM, so
    # the coordinator reads silence as health (user, 27/10: "quand RSM est en souffrance,
    # tu ne vois rien"). This is the seat's own voice, printed at every pre-flight: host
    # count, max AND total private memory, free RAM, (cloud-only?) and connection-timeout
    # events today, median [dashboard-pg] latency. Same WARN-never-block posture as
    # #3169/#4340/#4336 above: a WARN verdict is relayed as a Write-Warning and the
    # cycle continues. (No literal exit statement is written in this branch on purpose:
    # three neighbour tests widen their window to this file's single exit at the end,
    # and a status literal in a comment trips their "warns without blocking" guard --
    # #4388 review r2, CRITICAL 2. Reworded, not hidden; the guards themselves are
    # left as they are.)
    # #4388 review: on WARN or instrument error the pre-flight posts the line ITSELF,
    # with no agent in the loop -- a relay "through RSM" is a relay through the very
    # component that is suffering, and it depends on an agent reading its own log.
    # Post through the #4385 dashboard CLI (machine escalation surface, WARN-class),
    # WITHOUT a message id: that surface generates its own and rejects the flag, and
    # the daily one-post cadence rides on the machine-local marker documented below.
    # If THAT post fails, the failure is itself the signal: fall back to
    # `gh issue comment 4289`, which depends on neither RSM nor GDrive. An OK seat
    # makes no noise.
    # Absent script = older checkout: skip silently, the pull above brings it.
    $rsmHealth = Join-Path $RepoRoot 'scripts/diagnostic/measure-rsm-health.ps1'
    if (Test-Path $rsmHealth) {
        # Merge stderr at the cmd.exe layer (#3731 class). Since #4388 r2 the health
        # line itself goes to stdout whatever the verdict; the merge stays for the
        # genuine instrument-error text, and a PS-level 2>&1 under EAP=Stop would
        # mint a terminating NativeCommandError from a clean run.
        $rsmHealthOutput = @(& cmd /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""$rsmHealth"" 2>&1" | ForEach-Object { "$_" })
        foreach ($line in $rsmHealthOutput) { Write-Host $line }
        $rsmHealthExit = $LASTEXITCODE
        if ($rsmHealthExit -eq 2) {
            Write-Warning '[executor-preflight][RSM-HEALTH] the [RSM-HEALTH] line above is a WARN: this seat''s RSM is under strain (reasons in the line). The pre-flight posts it below, no agent in the loop. The cycle continues: this never blocks.'
        } elseif ($rsmHealthExit -ne 0) {
            Write-Warning ("[executor-preflight][RSM-HEALTH] instrument error (exit $rsmHealthExit) -- this seat's RSM health is UNKNOWN this cycle. The pre-flight posts that below. The cycle continues.")
        }
        # One post per machine per UTC day. That cadence cannot ride on --message-id:
        # the machine escalation surface is the CLI's DEFAULT mode, which generates its
        # own id and REJECTS the flag ("ERREUR: --message-id exige --dashboard",
        # measured 28/10 by the forced-WARN acceptance -- until then the primary post
        # had silently degraded to a GitHub comment on every run). The marker is
        # machine-local, outside any repo, next to the #3605 streak state.
        $postedMarker = $null
        $dayStamp = $null
        if ($rsmHealthExit -ne 0) {
            $machineId = ($env:COMPUTERNAME).ToLowerInvariant()
            $dayStamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd')
            $postedMarker = Join-Path (Split-Path -Parent (Get-BlockageStatePath)) ('rsm-health-posted-{0}-{1}.marker' -f $machineId, $dayStamp)
        }
        if ($rsmHealthExit -ne 0 -and (Test-Path $postedMarker)) {
            Write-Warning ('[executor-preflight][RSM-HEALTH] a WARN was already posted for this seat today (marker {0}) -- not repeating. The cycle continues.' -f (Split-Path $postedMarker -Leaf))
        }
        if ($rsmHealthExit -ne 0 -and -not (Test-Path $postedMarker)) {
            $kind = if ($rsmHealthExit -eq 2) { 'warn' } else { 'instrument-error' }
            $healthLine = @($rsmHealthOutput | Where-Object { $_ -match '^\[RSM-HEALTH\]' }) | Select-Object -First 1
            if (-not $healthLine) {
                $healthLine = ('[RSM-HEALTH] no line emitted (instrument error, exit {0})' -f $rsmHealthExit)
            }
            $content = ('[WARN] {0} -- RSM-HEALTH {1}, posted by the pre-flight (no agent in the loop): {2}' -f $machineId, $kind, $healthLine)

            $posted = $false
            $delivered = $false
            $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
            $dashboardCli = Join-Path $RepoRoot 'mcps\internal\servers\roo-state-manager\scripts\rsm-dashboard-append.mjs'
            if ($nodeCmd -and (Test-Path $dashboardCli)) {
                & $nodeCmd.Source $dashboardCli --machine $machineId --content $content | Out-Null
                if ($LASTEXITCODE -eq 0) { $posted = $true; $delivered = $true }
            }
            if ($posted) {
                Write-Warning '[executor-preflight][RSM-HEALTH] WARN posted by the pre-flight itself to the machine dashboard. The cycle continues.'
            } else {
                # The dashboard post failing is itself a signal: GitHub depends on
                # neither RSM nor GDrive. #2368 applies to agents; a pre-flight has no
                # interactive identity to guard, gh posts as the machine account.
                Write-Warning '[executor-preflight][RSM-HEALTH] dashboard post failed -- falling back to a comment on issue 4289.'
                $ghCmd = Get-Command gh -ErrorAction SilentlyContinue
                if ($ghCmd) {
                    $bodyFile = Join-Path ([System.IO.Path]::GetTempPath()) ('rsm-health-{0}-{1}.md' -f $machineId, (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmss'))
                    try {
                        [System.IO.File]::WriteAllText($bodyFile, $content, (New-Object System.Text.UTF8Encoding($false)))
                        & $ghCmd.Source issue comment 4289 --repo jsboige/roo-extensions --body-file $bodyFile | Out-Null
                        if ($LASTEXITCODE -eq 0) {
                            $delivered = $true
                            Write-Warning '[executor-preflight][RSM-HEALTH] WARN posted as a fallback comment on issue 4289. The cycle continues.'
                        } else {
                            Write-Warning '[executor-preflight][RSM-HEALTH] gh fallback failed too (exit code above) -- the WARN lives only in this log. The cycle continues.'
                        }
                    } catch {
                        # A failed body-file write or gh call must stay local (review
                        # #4388 r3): reaching the outer catch would turn a WARN into a
                        # blocked cycle. The failure is the signal, posted right here.
                        Write-Warning ('[executor-preflight][RSM-HEALTH] body-file write failed ({0}) -- the WARN lives only in this log. The cycle continues.' -f $_.Exception.Message)
                    } finally {
                        Remove-Item -LiteralPath $bodyFile -ErrorAction SilentlyContinue
                    }
                } else {
                    Write-Warning '[executor-preflight][RSM-HEALTH] gh not found -- the WARN lives only in this log. The cycle continues.'
                }
            }
            # The daily marker is consumed only by a WARN that actually left the seat,
            # on either path: a failed post must not buy the seat a silent day, and an
            # instrument-error post must not either (review #4388 r3) -- an instrument
            # error earlier in the UTC day would otherwise suppress the real WARN that
            # follows it. Instrument-error posts simply repeat until the instrument is
            # fixed: rare by nature, and visible beats deduplicated.
            if ($delivered -and $rsmHealthExit -eq 2) {
                try {
                    $markerDir = Split-Path -Parent $postedMarker
                    if (-not (Test-Path $markerDir)) { New-Item -ItemType Directory -Path $markerDir -Force | Out-Null }
                    [System.IO.File]::WriteAllText($postedMarker, $content, (New-Object System.Text.UTF8Encoding($false)))
                } catch {
                    # Same locality rule as the body-file above (review #4388 r3): a
                    # failed marker write warns and the cycle continues -- the next
                    # cycle will simply post again, which is the correct failure mode.
                    Write-Warning ('[executor-preflight][RSM-HEALTH] marker write failed ({0}) -- the WARN will be posted again next cycle. The cycle continues.' -f $_.Exception.Message)
                }
            }
        }
    }

    Write-Host '[executor-preflight][READY] Parent, submodule, and RSM build are synchronized.' -ForegroundColor Green
    exit 0
} catch {
    if ($DryRun) {
        # The preview writes nothing, the blockage state file included: an exception
        # inside it is reported and exits 1, the state is left as it is.
        Write-Error "[executor-preflight][DRY-RUN] preview aborted (exit 1): $_"
        exit 1
    }
    # A failed pre-flight does not observe the absorbing form either: reset the
    # streak rather than escalate on memory (#3605).
    Clear-BlockageState -StatePath (Get-BlockageStatePath)
    # #3605-incident: when the failing statement throws a non-Exception ErrorRecord
    # (NativeCommandError from the ensure-build-fresh helper, for instance), `$_.Exception`
    # is `$null`. `$_.Exception.Message` then throws another NullReferenceException
    # that masks the original error — the user sees "[BLOCKED] " with no actionable
    # content. `$_.ToString()` is safe in every case (ErrorRecord and Exception
    # both implement it) and includes the CategoryInfo / FullyQualifiedErrorId for
    # native errors.
    $detail = if ($_.Exception) { $_.Exception.Message } else { $_.ToString() }
    if ([string]::IsNullOrWhiteSpace($detail)) { $detail = $_.ToString() }
    Write-Error "[executor-preflight][BLOCKED] $detail"
    exit 1
}
