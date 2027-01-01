<#
.SYNOPSIS
    Démarre un worker Claude Code avec mode automatique et escalade

.DESCRIPTION
    Phase 1 - Scheduling Claude Code (#414)

    Ce script :
    1. Récupère les tâches assignées via RooSync
    2. Détermine le mode approprié (simple/complex)
    3. Crée un worktree pour isolation (optionnel)
    4. Lance Claude avec --dangerously-skip-permissions
    5. Gère les escalades automatiques
    6. Reporte les résultats au coordinateur

    ESCALATION MECHANISM (#1027):
    - Baseline: Haiku (git pull, simple tasks, maintenance)
    - Auto-escalade: Sonnet (via Get-EscalatedModel on retry)
    - MinimumModel guard: Sonnet (kept as minimum until Haiku baseline validated, see #1027)
    - Harness reduced to ~24K tokens (#1026 done). Haiku baseline now feasible.

.PARAMETER Mode
    Mode Claude à utiliser (sync-simple, code-simple, etc.)
    Si non spécifié, déterminé automatiquement selon la tâche

.PARAMETER TaskId
    ID de la tâche RooSync à traiter
    Si non spécifié, récupère la prochaine tâche de l'inbox

.PARAMETER UseWorktree
    Créer un worktree Git pour isolation (recommandé)

.PARAMETER MaxIterations
    Nombre maximum d'itérations (override config mode)

.PARAMETER Model
    Modèle Claude à utiliser (override config mode)
    Ex: "sonnet", "opus", "haiku"

.PARAMETER WorkerGhIdentity
    GitHub login that is the Worker's OWN identity, handed to the gh guard (#5206).
    The session may approve a pull request only under it — GitHub itself refuses a
    self-approval. Default: the machine part of the claim lane (COMPUTERNAME).

.EXAMPLE
    .\start-claude-worker.ps1
    # Récupère prochaine tâche inbox + mode auto

.EXAMPLE
    .\start-claude-worker.ps1 -Mode "sync-complex" -TaskId "msg-20260211-abc123"
    # Traite tâche spécifique en mode complex

.NOTES
    Auteur: Claude Code (myia-po-2026)
    Date: 2026-02-11
    Version: 1.0.0
    Issue: #414
#>

[CmdletBinding()]
param(
    [string]$Mode,
    [string]$TaskId,
    [bool]$UseWorktree = $true,
    [int]$MaxIterations = 0,
    [string]$Model,
    [string]$Prompt,
    [string]$WorkerGhIdentity,
    [double]$MaxBudgetUsd = 0.0,   # IGNORÉ depuis 2026-07-01 (cap phantom retiré, mandate user) — conservé pour compat appelants
    [switch]$DryRun = $false,
    [switch]$NoFallback = $false
)

# Configuration
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path "$ScriptDir\..\.."
# Shared claim lock-window logic (dot-sourced also by claim-lock.Tests.ps1 — fix #2428)
. (Join-Path $ScriptDir 'claim-lock.ps1')
# Lot 8 (#4150, doctrine #4604) : toutes les lectures d'issues/PRs passent par les
# modules REST — `gh issue list|view` / `gh pr list|view` consomment le quota GraphQL
# partagé flotte (5 000 pts/h tombés en 403 sous charge, #4150), `gh api repos/...`
# consomme le budget REST core. Contrat : @{ Ok; Items|Item; Error } — l'échec
# (Ok = $false) suit le même fail-safe que l'ancien $LASTEXITCODE non-nul.
. (Join-Path $ScriptDir '..\common\gh-issues.ps1')
# #5155: issue eligibility verdict from its latest comments — a stateless, I/O-free
# module, covered by scripts/testing/unit/worker-dispatch-verdict.Tests.ps1 (CI job
# `unit-pester`).
. (Join-Path $ScriptDir 'issue-dispatch-verdict.ps1')
. (Join-Path $ScriptDir '..\common\gh-pull-requests.ps1')
# #3345 D1: spawn-cwd guard — Claude Code refuses its own isolation worktree when
# the child cwd's drive letter case mismatches git's toplevel (upstream #91618).
. (Join-Path $ScriptDir '..\common\path-guards.ps1')
# Claim lane identity (#4114, producer side): every GitHub [CLAIMED]/[RELEASED]/
# [RESULT] marker below must carry machine:workspace — the same derivation as
# check_issue_claim.py (COMPUTERNAME + basename of the git toplevel). A machine-only
# marker is classified LEGACY_CLAIM by the guard: fail-closed FOREIGN for every lane
# of this machine (measured 20/10 on #4247: the designated seat was locked out by a
# machine that could not act). [TASK] addressing stays machine-level (B14, #4131) —
# only the GitHub claim markers change.
$script:ClaimLane = "$($env:COMPUTERNAME.ToLower()):$(Split-Path -Leaf $RepoRoot)"
# #5870: le workspace du worker, nommé EXPLICITEMENT dans les prompts du
# dashboard. Sans `workspace`, l'écriture part sur le défaut du serveur MCP —
# qui peut être le dossier du paquet serveur lui-même (`roo-state-manager`),
# clé qui n'est le dashboard d'aucun workspace (7 messages perdus le 27/12).
$script:WorkspaceName = Split-Path -Leaf $RepoRoot
# #5206: the GitHub login of the Worker's OWN identity (see Enable-GhWorkerGuard).
# A scheduled worker has no personal account: its identity is the machine.
$script:GhWorkerIdentity = if (-not [string]::IsNullOrWhiteSpace($WorkerGhIdentity)) { $WorkerGhIdentity } else { ($script:ClaimLane -split ':')[0] }
# Worker defaults (decoupled from Roo modes-config.json since 2026-03-06)
# Model/iterations come from Project #67 fields. Escalation uses Agent Status protocol
# (haiku -> sonnet, capped since #2211), NOT Roo mode hierarchy (simple -> complex).
$WorkerDefaultIterations = 5
$LogDir = if (-not [string]::IsNullOrWhiteSpace($env:CLAUDE_WORKER_LOG_DIR)) {
    $env:CLAUDE_WORKER_LOG_DIR
} else {
    Join-Path $RepoRoot "outputs\scheduling\logs"
}

# Créer répertoire logs si nécessaire
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir | Out-Null
}

$LogFile = Join-Path $LogDir "worker-$(Get-Date -Format 'yyyyMMdd-HHmmss').log"

# Write-Log must be defined early — env injection blocks (lines ~100-140) call it before main body
function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $LogMessage = "[$Timestamp] [$Level] $Message"
    Write-Host $LogMessage
    Add-Content -Path $LogFile -Value $LogMessage
}

# Same engine-portable parser as start-copilot-dispatcher.ps1 / spawn-claude.ps1 (#2368):
# ConvertFrom-Json -AsHashtable is PS 7-only, JavaScriptSerializer is 5.1-only.
# The worker runs under powershell.exe 5.1 on seats where pwsh is absent (#4900).
function ConvertFrom-JsonToDictionary {
    param([Parameter(Mandatory = $true)][string]$Json)

    if ($PSVersionTable.PSVersion.Major -ge 7) {
        return $Json | ConvertFrom-Json -AsHashtable
    }

    Add-Type -AssemblyName System.Web.Extensions -ErrorAction Stop
    $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $serializer.MaxJsonLength = [int]::MaxValue
    return $serializer.DeserializeObject($Json)
}

# --- #5206: the scheduled Worker approves nothing under another identity, and never merges -----
# Incident (08/12 00:03:54Z): the Worker of myia-ai-01 approved its own PR under jsboige, then
# merged it under myia-ai-01 (ms#2119, squash 14dd6b58). A prompt line asking for restraint is
# not a refusal; the refusal is tooled. For the duration of the claude session only,
# scripts/scheduling/gh-worker-guard/ stands first on PATH and its three shims
# (gh.ps1 for PowerShell, gh.cmd for cmd, gh for Git Bash) hand EVERY gh call to one decision
# script (gh-worker-guard.ps1), which refuses and refuses by default:
#   - `gh pr merge` (the Worker never merges);
#   - `gh pr review --approve` unless it names the Worker's own identity
#     ($script:GhWorkerIdentity), and the api / GraphQL forms of both;
#   - `gh alias set/import` (gh rewrites an alias out of sight of the guard);
#   - an argument list it would not read the way gh does.
# Git's bash.exe rebuilds PATH with ~/bin ahead of whatever it was given, so the directory
# first on PATH is not enough there: BASH_ENV (bash-env.sh) puts it back first.
# Armed is not guarding: once armed, the guard is asked -- a `gh pr merge` that names no pull
# request, from every shell at hand, must come back refused BY the guard -- and the session
# does not start otherwise.
# Limits, measured and documented in the guard's own comments: it is a tripwire, not a sandbox.
# gh.exe called by absolute path, a client that calls CreateProcess itself (Python subprocess),
# or an extension bypasses it.
function Enable-GhWorkerGuard {
    # Returns the state to hand back to Disable-GhWorkerGuard, or $null when the guard is not
    # armed (no gh on this machine). Throws -- and the session does not start -- when the guard is
    # incomplete, when its scripts cannot run, when an alias could stand before a refusal, or
    # when its own self-test fails.
    $guardDir = Join-Path $ScriptDir 'gh-worker-guard'
    foreach ($guardFile in @('gh.ps1', 'gh.cmd', 'gh', 'gh-worker-guard.ps1', 'bash-env.sh')) {
        $guardPath = Join-Path $guardDir $guardFile
        if (-not (Test-Path -LiteralPath $guardPath -PathType Leaf)) {
            throw "#5206: the gh guard is incomplete: $guardPath is missing. The Worker session is not started without it (a guard that is not there refuses nothing)."
        }
    }
    # cmd.exe is not reliable on the labels of an LF-only batch file (measured 3/220): a gh.cmd
    # without its CR would be a shim whose refusals are a coin toss.
    $cmdBytes = [System.IO.File]::ReadAllBytes((Join-Path $guardDir 'gh.cmd'))
    for ($i = 0; $i -lt $cmdBytes.Length; $i++) {
        if ($cmdBytes[$i] -eq 10 -and ($i -eq 0 -or $cmdBytes[$i - 1] -ne 13)) {
            throw "#5206: the batch shim gh.cmd holds a bare LF (byte $i): it must be CRLF (see .gitattributes next to it). The Worker session is not started over a batch shim cmd.exe may misread."
        }
    }
    # gh.ps1 and gh-worker-guard.ps1 are local scripts: a policy that forbids them would turn
    # every gh call of the session into a failure, so the session does not start under one.
    $policy = Get-ExecutionPolicy
    if (@('Restricted', 'AllSigned', 'Undefined') -contains $policy) {
        throw "#5206: the gh guard runs local scripts (gh.ps1, gh-worker-guard.ps1) and this session's execution policy is $policy. Set RemoteSigned or Bypass for the task that starts the Worker."
    }
    # Idempotent: an armed session already holds the real gh. Never resolve the shim as "real".
    $realGh = [Environment]::GetEnvironmentVariable('WORKER_GH_REAL', 'Process')
    if ([string]::IsNullOrWhiteSpace($realGh)) {
        $ghCmd = Get-Command gh -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $ghCmd) {
            Write-Log "#5206: no gh on this machine - the gh guard is NOT armed (nothing to guard)." "WARN"
            return $null
        }
        $realGh = $ghCmd.Source
    }
    if (-not (Test-Path -LiteralPath $realGh -PathType Leaf)) {
        throw "#5206: the real gh handed to the shims does not exist: $realGh."
    }
    # A gh alias is expanded by gh itself, before anything else runs: an alias standing before
    # `pr merge`, `pr review` or `api` would go round the shims. Refuse to start over one.
    $aliasLines = @()
    $aliasExit = 1
    $policyBefore = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $aliasLines = @(& $realGh alias list 2>&1)
        $aliasExit = $LASTEXITCODE
    }
    catch {
        $aliasLines = @("$($_.Exception.Message)")
        $aliasExit = 1
    }
    $ErrorActionPreference = $policyBefore
    if ($aliasExit -ne 0) {
        throw "#5206: gh alias list failed (exit $aliasExit): the guard cannot rule out an alias that bypasses it, so the session does not start. Output: $($aliasLines -join ' | ')"
    }
    $aliasMap = @{}
    foreach ($aliasLine in $aliasLines) {
        $aliasMatch = [regex]::Match([string]$aliasLine, '^([A-Za-z0-9_.-]+):\s+(.+)$')
        if ($aliasMatch.Success) {
            $aliasMap[$aliasMatch.Groups[1].Value.ToLower()] = $aliasMatch.Groups[2].Value.Trim()
        }
    }
    $badAliases = New-Object System.Collections.Generic.List[string]
    foreach ($aliasName in @($aliasMap.Keys)) {
        $expansion = $aliasMap[$aliasName]
        if ($expansion.StartsWith('!')) { continue }   # a shell alias starts a process: no gh option grammar
        $words = @($expansion -split '\s+' | Where-Object { $_ })
        $hop = 0
        while ($hop -lt 10 -and $words.Count -gt 0) {
            $hop++
            # Walk past global options to the command word (value-taking ones at this level).
            $w = 0
            while ($w -lt $words.Count -and $words[$w].StartsWith('-')) {
                if (@('-R', '--repo', '--hostname') -contains $words[$w]) { $w += 2 } else { $w += 1 }
            }
            if ($w -ge $words.Count) { break }
            $head = $words[$w].ToLower()
            $blocked = $false
            if ($head -eq 'api') {
                $blocked = $true
            }
            elseif ($head -eq 'pr') {
                # gh accepts options between the subcommand and its verb (`gh pr --repo x merge 5`).
                $v = $w + 1
                $prVerb = ''
                while ($v -lt $words.Count) {
                    if ($words[$v].StartsWith('-')) {
                        if (@('-R', '--repo', '--hostname') -contains $words[$v]) { $v += 2 } else { $v += 1 }
                        continue
                    }
                    $prVerb = $words[$v].ToLower()
                    break
                }
                if ($prVerb -eq 'merge' -or $prVerb -eq 'review') { $blocked = $true }
            }
            elseif ($aliasMap.ContainsKey($head)) {
                $inner = $aliasMap[$head]
                if ($inner.StartsWith('!')) { break }
                $tail = ''
                if ($w + 1 -le $words.Count - 1) { $tail = ' ' + (@($words[($w + 1)..($words.Count - 1)]) -join ' ') }
                $words = @(($inner + $tail).Trim() -split '\s+' | Where-Object { $_ })
                continue
            }
            if ($blocked) { $badAliases.Add("$aliasName`: $expansion") }
            break
        }
    }
    if ($badAliases.Count -gt 0) {
        throw "#5206: the gh guard refuses to start over alias(es) that stand before a refused command: $($badAliases -join ' ; '). Delete them with 'gh alias delete <name>' first."
    }
    # Git's bash.exe rebuilds PATH as /mingw64/bin:/usr/bin:~/bin:<the PATH it was given>
    # (measured 2026-12-09): with a ~/bin/gh, the guard directory first on PATH is not first
    # there. BASH_ENV (bash-env.sh) puts it back first, so the guard owns that variable while
    # the Worker runs: a value already there would be replaced, and it is not this guard's.
    $bashEnvBefore = [Environment]::GetEnvironmentVariable('BASH_ENV', 'Process')
    if (-not [string]::IsNullOrEmpty($bashEnvBefore)) {
        throw "#5206: BASH_ENV is already set for this session (to $bashEnvBefore). The gh guard sets it itself while the Worker runs, and two files cannot hold the variable. Unset BASH_ENV for the task that starts the Worker."
    }
    $state = @{
        pathBefore     = $env:PATH
        realBefore     = [Environment]::GetEnvironmentVariable('WORKER_GH_REAL', 'Process')
        identityBefore = [Environment]::GetEnvironmentVariable('WORKER_GH_IDENTITY', 'Process')
        bashEnvBefore  = $bashEnvBefore
    }
    if ($env:PATH.Split([IO.Path]::PathSeparator)[0] -ne $guardDir) {
        $env:PATH = $guardDir + [IO.Path]::PathSeparator + $env:PATH
    }
    [Environment]::SetEnvironmentVariable('WORKER_GH_REAL', $realGh, 'Process')
    [Environment]::SetEnvironmentVariable('WORKER_GH_IDENTITY', $script:GhWorkerIdentity, 'Process')
    [Environment]::SetEnvironmentVariable('BASH_ENV', (Join-Path $guardDir 'bash-env.sh'), 'Process')
    try {
        $testedShells = @(Test-GhWorkerGuardArmed -GuardDir $guardDir)
    }
    catch {
        # Nothing stays armed behind a guard that does not hold.
        Disable-GhWorkerGuard $state
        throw "#5206: the gh guard is armed but does not hold, so the Worker session is not started. ($($_.Exception.Message))"
    }
    Write-Log "#5206: gh guard armed - dir=$guardDir real=$realGh identity=$($script:GhWorkerIdentity) self-test OK from: $($testedShells -join ', ')" "INFO"
    return $state
}

function Disable-GhWorkerGuard {
    param($State)
    if ($null -eq $State) { return }
    $env:PATH = $State.pathBefore
    # Restore ABSENCE, not an empty value: a disarmed session must not keep WORKER_GH_*.
    # For a null or empty "before" value, Remove-Item is used: it removes the variable and
    # tolerates a name that is already gone.
    foreach ($pair in @(@('WORKER_GH_REAL', $State.realBefore), @('WORKER_GH_IDENTITY', $State.identityBefore), @('BASH_ENV', $State.bashEnvBefore))) {
        if ([string]::IsNullOrEmpty($pair[1])) {
            Remove-Item -LiteralPath "Env:\$($pair[0])" -ErrorAction SilentlyContinue
        }
        else {
            [Environment]::SetEnvironmentVariable($pair[0], $pair[1], 'Process')
        }
    }
}

function Test-GitBashVersion {
    # Says whether a text printed by `bash --version` names an MSYS-family runtime, the one
    # Git for Windows builds bash for: `GNU bash, version 5.2.37(1)-release (x86_64-pc-msys)`
    # (measured 2026-12-09). A Linux build names `pc-linux-gnu`. `mingw` is read as Git's
    # build too, so that a MinGW build is not taken for a stranger; none was at hand to
    # measure that reading. An empty text is not Git's build either. `pc-cygwin` is NOT Git's
    # build on this text alone: Git for Windows 2.55/2.56 ship bash 5.3, which prints the
    # Cygwin triplet `(x86_64-pc-cygwin)` just as a Cygwin bash does (measured on web2
    # 2026-12-23 on Git's bin\bash.exe, #5661). Test-GitBashBuild tells those two apart by
    # asking the shell's own `uname -s`.
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Text)
    return ($Text -match '\bpc-(msys|mingw)')
}

function Test-GitBashBuild {
    # Says whether a file is Git's build of bash. `--version` must run (exit 0) and name an
    # MSYS-family runtime (Test-GitBashVersion). When that text is the Cygwin triplet that
    # Git's own bash 5.3 prints (#5661), the text cannot tell it from a Cygwin bash, so the
    # shell itself is asked: `uname -s` must name an MSYS runtime -- MINGW* (measured on
    # web2 2026-12-23: MINGW64_NT-10.0-26100) or MSYS*; a Cygwin bash says CYGWIN_NT-*.
    # Anything else is $false: a missing file, a program that cannot be started, one that
    # does not answer in 30 s, or one whose text does not say Git's build.
    param([Parameter(Mandatory = $true)][string]$File)
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { return $false }
    # Runs the candidate and returns its exit code and output, or $null with no answer.
    $run = {
        param([string]$Arguments)
        $startInfo = New-Object System.Diagnostics.ProcessStartInfo
        $startInfo.FileName = $File
        $startInfo.Arguments = $Arguments
        $startInfo.UseShellExecute = $false
        $startInfo.RedirectStandardOutput = $true
        $startInfo.RedirectStandardError = $true
        $startInfo.CreateNoWindow = $true
        try {
            $proc = [System.Diagnostics.Process]::Start($startInfo)
            $errTask = $proc.StandardError.ReadToEndAsync()
            $outTask = $proc.StandardOutput.ReadToEndAsync()
            if (-not $proc.WaitForExit(30000)) {
                try { $proc.Kill() } catch { }
                return $null
            }
            return @{ Code = $proc.ExitCode; Text = ($outTask.Result + $errTask.Result) }
        }
        catch {
            return $null
        }
    }
    $version = & $run '--version'
    if (-not $version -or $version.Code -ne 0) { return $false }
    $text = $version.Text
    if (Test-GitBashVersion $text) { return $true }
    if ($text -notmatch '\bpc-cygwin\b') { return $false }
    $uname = & $run '-c "uname -s"'
    return [bool]($uname -and $uname.Code -eq 0 -and ($uname.Text -match '(?m)^\s*(MINGW|MSYS)'))
}

function Find-GitBash {
    # Git's bash, for the self-test: the first bash.exe on PATH outside the system directory
    # that is Git's build, else bin\bash.exe or usr\bin\bash.exe next to the git.exe on PATH.
    # The first bash.exe on PATH is not enough: on a PATH with two WSL launchers and no Git
    # Bash, that one was WSL (measured by po-2026, 2026-12-09, in the tests of this guard),
    # where the shims are not installed. $null when the seat has none.
    $systemDir = "$env:SystemRoot\*"
    foreach ($onPath in @(Get-Command bash.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if (($onPath.Source -notlike $systemDir) -and (Test-GitBashBuild $onPath.Source)) { return $onPath.Source }
    }
    $gitExe = Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($gitExe) {
        $gitDir = Split-Path -Parent $gitExe.Source
        for ($up = 0; $up -lt 3 -and $gitDir; $up++) {
            foreach ($relative in @('bin\bash.exe', 'usr\bin\bash.exe')) {
                $candidate = Join-Path $gitDir $relative
                if (Test-GitBashBuild $candidate) { return $candidate }
            }
            $gitDir = Split-Path -Parent $gitDir
        }
    }
    return $null
}

function Test-GhWorkerGuardArmed {
    # #5206 fail-closed self-test, run by Enable-GhWorkerGuard once the guard is armed, with
    # the real environment of the Worker. From each shell at hand, `gh pr merge <probe>` must
    # come back refused BY THE GUARD: exit code 1 and its REFUSED line on stderr. The real gh
    # answers a merge that names no pull request with an error of its own, so the exit code
    # alone would let an inert guard pass (measured 2026-12-09: with ~/bin/gh ahead of the
    # directory, bash reached it). A shell that is not installed is not a hole: it is skipped.
    # Returns the names of the shells tested. Throws on the first session that must not start.
    param([Parameter(Mandatory = $true)][string]$GuardDir)

    # The probe names no pull request: not a number, not a URL, and `..` is not valid in a
    # branch name either. A guard that did not hold would hand this merge to the real gh,
    # which has nothing to merge on it.
    $probeWord = 'GH_WORKER_GUARD_SELFTEST_5206..none'
    $psCommand = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "gh pr merge ' + $probeWord + '; exit $LASTEXITCODE"'
    $shells = New-Object System.Collections.Generic.List[object]
    $ps51 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (Test-Path -LiteralPath $ps51 -PathType Leaf) {
        $shells.Add(@{ Name = 'Windows PowerShell'; File = $ps51; Arguments = $psCommand })
    }
    $ps7 = Get-Command pwsh.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($ps7) {
        $shells.Add(@{ Name = 'PowerShell 7'; File = $ps7.Source; Arguments = $psCommand })
    }
    if ($env:ComSpec -and (Test-Path -LiteralPath $env:ComSpec -PathType Leaf)) {
        $shells.Add(@{ Name = 'cmd'; File = $env:ComSpec; Arguments = '/d /c "gh pr merge ' + $probeWord + '"' })
    }
    # Git's bash only (Find-GitBash): never the bash.exe of the system directory nor the WSL
    # launcher, where the guard is not installed. None found: there is no Git Bash leg to test.
    $bash = Find-GitBash
    if ($bash) {
        $shells.Add(@{ Name = "Git Bash ($bash)"; File = $bash; Arguments = '-c "gh pr merge ' + $probeWord + '"' })
    }

    $tested = New-Object System.Collections.Generic.List[string]
    $failures = New-Object System.Collections.Generic.List[string]
    foreach ($shell in $shells) {
        $startInfo = New-Object System.Diagnostics.ProcessStartInfo
        $startInfo.FileName = $shell.File
        $startInfo.Arguments = $shell.Arguments
        $startInfo.UseShellExecute = $false
        $startInfo.RedirectStandardOutput = $true
        $startInfo.RedirectStandardError = $true
        $startInfo.CreateNoWindow = $true
        $errText = ''
        $exitCode = -1
        try {
            $proc = [System.Diagnostics.Process]::Start($startInfo)
            $errTask = $proc.StandardError.ReadToEndAsync()
            $outTask = $proc.StandardOutput.ReadToEndAsync()
            if (-not $proc.WaitForExit(120000)) {
                try { $proc.Kill() } catch { }
                $failures.Add("$($shell.Name): no answer in 120 s")
                continue
            }
            $errText = $errTask.Result
            $exitCode = $proc.ExitCode
        }
        catch {
            $failures.Add("$($shell.Name): could not be started ($($_.Exception.Message))")
            continue
        }
        $tested.Add($shell.Name)
        if ($exitCode -ne 1 -or $errText -notmatch 'gh-worker-guard \(#5206\): REFUSED') {
            $firstLine = (@($errText -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -First 1)
            $failures.Add("$($shell.Name): gh pr merge $probeWord did not come back refused by the guard (exit $exitCode, stderr: $firstLine)")
        }
    }
    if ($failures.Count -gt 0) {
        throw "gh guard self-test failed: $($failures -join ' ; ')"
    }
    return $tested.ToArray()
}

# #2252: Injecter env vars MCP depuis ~/.claude.json dans le processus worker
# Les env vars de mcpServers.roo-state-manager vont au serveur MCP uniquement,
# PAS au subprocess claude -p. On les injecte manuellement ici.
try {
    $ClaudeConfigPath = Join-Path $env:USERPROFILE ".claude.json"
    if (Test-Path $ClaudeConfigPath) {
        # -AsHashtable (2026-05-25 worker-trace fix): object-mode ConvertFrom-Json is
        # case-insensitive on property names and THROWS on case-colliding project keys
        # (e.g. "d:/vllm" vs "D:/vllm" in the projects map), which silently disabled this
        # injection and emitted "Injection env vars MCP échouée" on every run. -AsHashtable
        # tolerates such keys. The portable helper keeps that behaviour on BOTH engines.
        $ClaudeConfig = ConvertFrom-JsonToDictionary -Json (Get-Content $ClaudeConfigPath -Raw)
        $McpEnv = $ClaudeConfig.mcpServers.'roo-state-manager'.env
        if ($McpEnv) {
            foreach ($entry in $McpEnv.GetEnumerator()) {
                $envVarName = $entry.Key
                $envVarValue = $entry.Value
                $envPath = "env:$envVarName"
                if (-not (Test-Path $envPath) -or -not (Get-Item $envPath).Value) {
                    Set-Item -Path $envPath -Value $envVarValue -ErrorAction SilentlyContinue
                    Write-Log "Env injecté: $envVarName" "DEBUG"
                }
            }
        }
    }
} catch {
    Write-Log "Injection env vars MCP échouée: $_" "WARN"
}

# #4815: sk-agent env injection — SEARXNG_URL + HUB_BASE_URL must reach the stdio
# server. The worker's `claude -p` child does not pass mcpServers.*.env entries to
# its stdio MCP children, so sk-agent came up with searxng "unavailable" in workers
# even though ~/.claude.json carried the var (fleet provisioning plan #4814 writes
# HUB_BASE_URL the same way). Same remedy as #2252, scoped to an explicit allow-list:
# only these two vars are taken from the sk-agent entry env.
$SkAgentEnvAllowList = @('SEARXNG_URL', 'HUB_BASE_URL')
try {
    $SkAgentConfigPath = Join-Path $env:USERPROFILE ".claude.json"
    if (Test-Path $SkAgentConfigPath) {
        # Same parser as the #2252 block above: under 5.1, -AsHashtable raised a binding
        # error and this block had no fallback, so SEARXNG_URL/HUB_BASE_URL were lost.
        $SkAgentClaudeConfig = ConvertFrom-JsonToDictionary -Json (Get-Content $SkAgentConfigPath -Raw)
        $SkAgentEnv = $SkAgentClaudeConfig.mcpServers.'sk-agent'.env
        if ($SkAgentEnv) {
            foreach ($envVarName in $SkAgentEnvAllowList) {
                if ($SkAgentEnv.ContainsKey($envVarName)) {
                    $envPath = "env:$envVarName"
                    if (-not (Test-Path $envPath) -or -not (Get-Item $envPath).Value) {
                        Set-Item -Path $envPath -Value $SkAgentEnv[$envVarName] -ErrorAction SilentlyContinue
                        Write-Log "Env injecté (sk-agent): $envVarName" "DEBUG"
                    }
                }
            }
        }
    }
} catch {
    Write-Log "Injection env sk-agent échouée: $_" "WARN"
}

# #2280: Fallback — read .env from roo-state-manager submodule if env vars not already set
try {
    $EnvFile = Join-Path $RepoRoot "mcps\internal\servers\roo-state-manager\.env"
    if (Test-Path $EnvFile) {
        $envLines = Get-Content $EnvFile -ErrorAction SilentlyContinue | Where-Object {
            $_ -and -not $_.StartsWith('#') -and $_.Contains('=')
        }
        foreach ($line in $envLines) {
            $idx = $line.IndexOf('=')
            $key = $line.Substring(0, $idx).Trim()
            $val = $line.Substring($idx + 1).Trim()
            if ($key -and $val -and -not [System.Environment]::GetEnvironmentVariable($key)) {
                [System.Environment]::SetEnvironmentVariable($key, $val, 'Process')
                Write-Log "Env injecté (.env): $key" "DEBUG"
            }
        }
    } else {
        Write-Log ".env introuvable: $EnvFile" "WARN"
    }
} catch {
    Write-Log "Injection .env échouée: $_" "WARN"
}

# === #2944: Bounded git execution — no interactive credential prompts ===
# Set process-wide so ANY git invocation in this worker (fetch, worktree add,
# submodule update, push, etc.) fails fast instead of hanging indefinitely on
# an invisible credential prompt. Worker runs headless under schtask: there is
# no console attached, so a credential prompt never resolves and the scheduler
# eventually kills the run (LastTaskResult=267014). These vars convert that
# hang into an immediate error git reports on stderr.
$env:GIT_TERMINAL_PROMPT = "0"
$env:GCM_INTERACTIVE = "never"

# === Concurrency Guard: skip if another worker is already running ===
$LockFile = Join-Path $LogDir "worker.lock"
if (Test-Path $LockFile) {
    try {
        $LockContent = Get-Content $LockFile -Raw | ConvertFrom-Json
        if ($LockContent.pid) {
            $ExistingProcess = Get-Process -Id $LockContent.pid -ErrorAction SilentlyContinue
            if ($ExistingProcess) {
                $StartedAt = $LockContent.startedAt
                Write-Host "[SKIP] Another worker is already running (PID $($LockContent.pid), started $StartedAt)" -ForegroundColor Yellow
                exit 0
            }
        }
    } catch {
        # Stale or corrupt lock file - proceed
    }
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
}
$MachineLock = if ($env:COMPUTERNAME) { $env:COMPUTERNAME.ToLower() } else { 'unknown' }
@{ pid = $PID; startedAt = (Get-Date -Format "o"); machine = $MachineLock } | ConvertTo-Json | Set-Content $LockFile -Force

# === Watchdog timer: internal timeout to allow graceful exit before schtask kills us ===
$script:ScriptStartTime = Get-Date
$script:MaxMinutes = 110  # 2h schtask limit, 110min internal for graceful exit
# #5708: a timeout keeps this worktree and its local unfinished commits for the next run.
$script:TimeLimitWorktreePreserved = $false

# Propager NoFallback en scope script pour accès depuis Get-NextTask
$script:NoFallbackMode = $NoFallback

# #1666 Phase A2: Track if a detached HEAD recovery branch was created during this run.
# Must be reported in the [RESULT] comment so the coordinator can follow up instead of losing the work.
$script:RecoveryBranchName = $null

# #3944: submodule rescue branches created before a phantom-pointer revert would erase real
# worker work. Same reporting contract as RecoveryBranchName — the coordinator must see them.
$script:RescuedSubmoduleBranches = @()

# #5386 point 2: tips SKIPPED without a rescue branch — verdict Delivered (content already
# on origin/main) or OnRemote (published under a remote ref). Same reporting contract as
# RescuedSubmoduleBranches for the opposite outcome: nothing is pushed, and the run report
# and [RESULT] still name the skip (submodule path, tip, verdict) so criterion 1 of #5347
# ("le sauvetage ne se déclenche plus sur du travail livré") is measured in production.
$script:SkippedSubmoduleTips = @()

# #6064: entries of the main clone's .tmp/ that were there before the model ran and are gone
# after it. That folder belongs to the interactive session of the seat. Reported by count.
$script:ScratchLoss = @()

# #3944 (#1156 v2 / web1 29/09): set when a rescue push was REFUSED — the local rescue branch
# is then the ONLY copy of real worker work. The verdict must stay non-PASS and step 8 must
# keep the worktree, or the branch dies with the worktree's submodule store (reproduces #3944).
$script:PhantomRescueRefused = $null
# #5386 point 3 (review 18/12): every refusal of the run, in order. The flag above keeps
# the LAST one (legacy readers, the hold line); the verdict, the [SUBMODULE_PRESERVED]
# appendix, the report and the marker read the list - two refused submodules in one run
# must both stay named, not one in the verdict and the other in the run log only.
$script:PhantomRefusals = @()

# #5450: submodule branch and tip recorded by Reset-PhantomSubmodulePointers right before
# it reverts the checkout to origin/main — the tip the run pushed (the head of its own
# open PR) is no longer readable from the working tree afterwards. Read by
# Get-RunProvenance for the interrupted-delivery pass.
$script:RevertedSubmoduleTips = @()

function Test-ClaudeCLI {
    try {
        $Version = (& cmd /c "claude --version 2>&1") | Select-Object -First 1
        Write-Log "Claude CLI: $Version"
        return $true
    } catch {
        Write-Log "Claude CLI non disponible: $_" "ERROR"
        return $false
    }
}

function Test-SkAgentAvailable {
    <#
    .SYNOPSIS
    Checks if sk-agent MCP is responsive (#2139).
    Returns $true if sk-agent can complete JSON-RPC initialize within timeout.

    .DESCRIPTION
    Prevents idle-coverage workers from wasting ~18 min when sk-agent is down.
    Checks: wrapper script exists → Python available → config file exists → JSON-RPC initialize handshake.

    The budget must clear a COLD start, not a warm one. Measured on ai-01 2026-08-15:
    cold handshake 9.7s, warm 4.8-5.3s (Start-Job overhead is negligible, ~0.2s).
    The worker only reaches this guard on an idle tick — 6h apart — so it is always
    cold, and the original 10s default (introduced wholesale with the guard in #2376,
    never calibrated) sat 0.3s above the cold cost. Both idle ticks of 2026-08-15
    tripped it and skipped idle coverage while sk-agent was healthy. 30s keeps the
    guard's purpose intact: it still costs 30s to decide instead of the ~18 min it
    protects, and cold-start cost is machine-dependent (#1244), so the margin has to
    absorb slower hosts than this one.
    #>
    param(
        [int]$TimeoutSeconds = 30
    )

    try {
        # 1. Check wrapper script exists
        $SkAgentDir = Join-Path $RepoRoot "mcps\internal\servers\sk-agent"
        $WrapperScript = Join-Path $SkAgentDir "run-sk-agent.ps1"
        if (-not (Test-Path $WrapperScript)) {
            Write-Log "sk-agent wrapper not found: $WrapperScript" "WARN"
            return $false
        }

        # 2. Check Python available (same logic as run-sk-agent.ps1)
        $VenvPython = Join-Path $SkAgentDir "venv\Scripts\python.exe"
        $PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }
        try {
            $null = & cmd /c """$PythonExe"" --version 2>&1"
            if ($LASTEXITCODE -ne 0) { return $false }
        } catch {
            Write-Log "Python not available for sk-agent: $_" "WARN"
            return $false
        }

        # 3. Check config file exists
        $ConfigFile = Join-Path $SkAgentDir "sk_agent_config.json"
        if (-not (Test-Path $ConfigFile)) {
            Write-Log "sk-agent config not found: $ConfigFile" "WARN"
            return $false
        }

        # 4. JSON-RPC initialize handshake via background job with timeout
        $InitRequest = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"worker-preflight","version":"1.0.0"}}}'
        # The request goes through a BOM-less file redirected with '<', never a pipe:
        # under powershell.exe 5.1 on a UTF-8 code page (ACP 65001), `$Request | & cmd`
        # writes EF BB BF before the request and the server rejects '﻿{...' as
        # invalid JSON (measured ai-01 2026-11-01: 14 runs FAILED since 02/10, 0 OK,
        # while sk-agent answered from pwsh 7).
        $Job = Start-Job -ScriptBlock {
            param($Wrapper, $Request)
            $RequestFile = [System.IO.Path]::GetTempFileName()
            try {
                [System.IO.File]::WriteAllText($RequestFile, $Request + "`n", (New-Object System.Text.UTF8Encoding $false))
                $Response = & cmd /c "powershell -ExecutionPolicy Bypass -NoProfile -File ""$Wrapper"" < ""$RequestFile"" 2>&1"
                $Response | Select-Object -Last 5
            } finally {
                Remove-Item -LiteralPath $RequestFile -Force -ErrorAction SilentlyContinue
            }
        } -ArgumentList $WrapperScript, $InitRequest

        $Completed = Wait-Job -Job $Job -Timeout $TimeoutSeconds
        if (-not $Completed) {
            Stop-Job -Job $Job 2>$null
            Remove-Job -Job $Job -Force 2>$null
            Write-Log "sk-agent initialize handshake timed out (${TimeoutSeconds}s)" "WARN"
            return $false
        }

        $Output = Receive-Job -Job $Job 2>$null
        Remove-Job -Job $Job -Force 2>$null

        if ($Output -match '"result"') {
            Write-Log "sk-agent pre-flight OK (handshake responded)"
            return $true
        } else {
            # Name what came back: a bare FAILED hid the BOM rejection for a month.
            $Received = (@($Output) | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) -join ' | '
            if (-not $Received) { $Received = '(no output)' }
            if ($Received.Length -gt 600) { $Received = $Received.Substring(0, 600) + '...' }
            Write-Log "sk-agent pre-flight FAILED (no valid initialize response) — received: $Received" "WARN"
            return $false
        }
    } catch {
        # Fail OPEN, not closed. Every $false above is evidence about sk-agent
        # (wrapper missing, python missing, config missing, no handshake). Landing
        # here means the GUARD's own machinery broke — Start-Job, Receive-Job,
        # a path expression — which says nothing about sk-agent. Returning $false
        # would let a bug in this function silently suppress idle coverage forever,
        # which is exactly the failure this guard produced on 2026-08-15. Proceeding
        # costs at most the ~18 min the guard exists to save, once per idle tick,
        # and the worker's own error handling still applies downstream.
        Write-Log "sk-agent pre-flight errored (guard machinery, not sk-agent): $_ — proceeding anyway" "WARN"
        return $true
    }
}

function Get-EscalatedModel {
    <#
    .SYNOPSIS
    Escalates model on retry for complex tasks (#1027 escalation mechanism).

    .DESCRIPTION
    Claude worker escalation: haiku -> sonnet (capped — opus excluded from auto-escalation per Anthropic Max policy)
    This is called on retry when the baseline model fails to complete a task.

    ESCALATION CHAIN (revised 2026-05-16, Anthropic Max policy change):
    - haiku -> sonnet (code changes, investigations — max for scheduled workers)
    - sonnet -> null (no further escalation; tasks needing opus go to interactive sessions)
    - opus -> null (manual override only; no further escalation)

    Opus removed from auto-escalation: Anthropic Max subscription quotas now too
    restrictive to sustain opus on automated workers without exhausting weekly limits.

    NOTE: This is RETRY escalation, not intra-session sub-agent escalation.
    For sub-agent pattern (escalade within same session), use Task tool with model parameter.
    #>
    param([string]$CurrentModel)

    switch ($CurrentModel) {
        "haiku"  { return "sonnet" }
        "sonnet" { return $null }   # Capped — opus excluded from auto-escalation
        "opus"   { return $null }   # Manual override only
        default  { return "sonnet" }
    }
}

function Get-NextTask {
    <#
    .SYNOPSIS
    Récupère la prochaine tâche depuis RooSync, GitHub, ou fallback (HYBRIDE)

    .DESCRIPTION
    Système hybride à 3 priorités :
    1. RooSync inbox (instructions coordinateur)
    2. GitHub issues ouvertes ET NON ASSIGNEES — toutes, pas seulement "roo-schedulable" (#3081).
       Le filtre `no:assignee` est applique cote serveur et il est obligatoire : la fenetre de 30
       est saturee de verrous sans lui (#490).
    3. Fallback maintenance (build + tests)

    .OUTPUTS
    Hashtable avec: id, subject, priority, prompt, source, [messageFile|issueNumber]
    (source "roosync" porte en plus inboxSource "pg"|"file" — B14 #4131 ; messageFile
    n'existe que sur le chemin fichiers, aucun fichier sous PG)
    #>

    param(
        [string]$MachineId = $env:COMPUTERNAME.ToLower(),
        [string]$AgentType = "claude",
        [switch]$SkipClaim = $false
    )

    Write-Log "Récupération prochaine tâche ($AgentType sur $MachineId)..."

    # --- PRIORITÉ 1 : RooSync inbox ---
    Write-Log "Vérification RooSync inbox..."
    $RooSyncTask = Get-RooSyncTask -MachineId $MachineId
    if ($RooSyncTask) {
        Write-Log "✅ Tâche RooSync: $($RooSyncTask.id)" "INFO"
        return $RooSyncTask
    }

    # --- PRIORITÉ 2 : GitHub issues ---
    Write-Log "Vérification GitHub issues..."
    $GitHubTask = Get-GitHubTask -AgentType $AgentType -MachineId $MachineId -SkipClaim:$SkipClaim
    if ($GitHubTask) {
        Write-Log "✅ Tâche GitHub: #$($GitHubTask.issueNumber)" "INFO"
        # Claim is now done inside Get-GitHubTask (fix #1005)
        # The task returned is already claimed (assignee + comment + verified)
        return $GitHubTask
    }

    # --- PRIORITÉ 3 : Fallback maintenance (sauf si -NoFallback) ---
    if ($script:NoFallbackMode) {
        Write-Log "Aucune tâche RooSync/GitHub → Mode NoFallback activé, pas de maintenance"
        return $null
    }
    Write-Log "Aucune tâche RooSync/GitHub → Fallback maintenance"
    return Get-FallbackTask
}

# =============================================================================
# TODO #1 - Helper Functions (RooSync + GitHub + Fallback)
# =============================================================================

function Get-RooSyncInboxMessages {
    <#
    .SYNOPSIS
    Lit l'inbox RooSync via le CLI PG du submodule (B14, #4131).

    .DESCRIPTION
    Shelle scripts/read-roosync-inbox.mjs — le pendant lecture de
    send-roosync-message.mjs, même chemin PG gated que l'inbox MCP.
    Contrat d'exit codes (review ms#1481) :
      exit 0  — stdout {source:'pg', messages:[...]} : PG FAIT FOI, MÊME VIDE.
                Messages complets (lus et non lus, status per-reader déjà
                ajusté) ; les filtres status/priority/subject restent côté
                appelant (contrat de la review).
      exit 3  — {source:'file', reason:'gate-off'|'pg-unavailable'} : le canal
                n'est pas en lecture PG → l'appelant garde le chemin fichiers.
      exit 1  — usage error (même traitement que 3).
    Retourne $null sur CLI absent (submodule non peuplé), node absent,
    exception, exit != 0 ou stdout non parsable — l'appelant retombe alors sur
    le chemin fichiers legacy.
    #>
    param([string]$MachineId)

    # Slashes forward : le worker est Windows, mais le helper est extrait par
    # AST et exécuté par la suite Pester sous Linux CI — le chemin doit se
    # résoudre sur les deux.
    $CliPath = Join-Path $RepoRoot "mcps/internal/servers/roo-state-manager/scripts/read-roosync-inbox.mjs"
    if (-not (Test-Path $CliPath)) {
        Write-Log "read-roosync-inbox.mjs introuvable ($CliPath) - chemin fichiers conservé" "WARN"
        return $null
    }

    $PrevPref = $ErrorActionPreference
    try {
        # #3731 : une redirection stderr PS-level sur une commande native
        # minte des ErrorRecords (TERMINANTS sous EAP=Stop en 5.1) — le merge
        # se fait à la couche cmd.exe, même forme que le send CLI (L4619) ;
        # garde drift : scw-*-stderr-class.Tests.ps1. Le JSON du CLI est la
        # DERNIÈRE ligne non vide du flux fusionné, un warning node ne
        # corrompt pas le parse. EAP relâchée en ceinture (parité send).
        $ErrorActionPreference = "Continue"
        $output = (& cmd /c "node ""$CliPath"" --machine $MachineId 2>&1" | ForEach-Object { "$_" }) -join [Environment]::NewLine
        $exit = $LASTEXITCODE
    }
    catch {
        Write-Log "read-roosync-inbox exception: $_" "WARN"
        return $null
    }
    finally {
        $ErrorActionPreference = $PrevPref
    }

    if ($exit -ne 0) {
        # 3 = gate off / PG indisponible (repli fichiers par contrat), 1 = usage.
        Write-Log "read-roosync-inbox exit $exit - chemin fichiers conservé" "DEBUG"
        return $null
    }

    $jsonLine = ($output -split "\r?\n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
    try {
        $result = $jsonLine | ConvertFrom-Json
    }
    catch {
        $head = if ($jsonLine) { $jsonLine.Substring(0, [Math]::Min(120, $jsonLine.Length)) } else { "<vide>" }
        Write-Log "read-roosync-inbox stdout non parsable: $head" "WARN"
        return $null
    }
    if (-not $result -or $result.source -ne "pg") { return $null }
    return $result
}

function Get-RooSyncTask {
    param([string]$MachineId)

    # B14 (#4131) : PG d'abord. Exit 0 = PG fait foi, MÊME VIDE — aucun repli
    # fichiers sur une lecture PG réussie ; le repli n'a lieu que si le canal
    # n'est pas en lecture PG (exit 3/1, CLI absent, exception → helper $null).
    $Messages = $null
    $InboxSource = "file"
    $InboxPath = $null
    $PgResult = Get-RooSyncInboxMessages -MachineId $MachineId
    if ($null -ne $PgResult) {
        $Messages = @($PgResult.messages | Where-Object { $null -ne $_ })
        $InboxSource = "pg"
        Write-Log "Inbox RooSync lue via PG (B14): $($Messages.Count) message(s)" "DEBUG"

        # PG fait foi, même vide : PAS de repli fichiers sur lecture PG réussie.
        if ($Messages.Count -eq 0) { return $null }
    }
    else {
        # --- Chemin fichiers legacy (inchangé hors B14 ; vit sous DUAL_WRITE) ---
        $SharedPath = $env:ROOSYNC_SHARED_PATH
        if (-not $SharedPath) {
            Write-Log "ROOSYNC_SHARED_PATH non défini" "WARN"
            return $null
        }

        $InboxPath = Join-Path $SharedPath "messages\inbox"
        if (-not (Test-Path $InboxPath)) {
            Write-Log "Inbox RooSync introuvable: $InboxPath" "WARN"
            return $null
        }

        # Lire tous les messages JSON
        # Fix #2845 Bug #3 (race GDriveFS + log imprecise) :
        # - Capturer $fileName avant le try (sinon $_ dans le catch = ErrorRecord, pas le fichier → log imprecise)
        # - Test-Path avant Get-Content : tolère la race GDriveFS (online-only cache)
        #   où un fichier listé peut disparaître entre Get-ChildItem et Get-Content
        #   (un autre agent a archivé le message, ou pin/unpin en cours).
        $Messages = Get-ChildItem $InboxPath -Filter "*.json" -ErrorAction SilentlyContinue | ForEach-Object {
            $fileName = $_.Name
            if (-not (Test-Path $_.FullName)) {
                Write-Log "Message inbox disparu (race GDriveFS): $fileName" "DEBUG"
                return $null
            }
            try {
                Get-Content $_.FullName -Raw | ConvertFrom-Json
            } catch {
                # Fix #2845 Bug #3 follow-up (TOCTOU race, po-2026 firsthand 2026-07-23) :
                # Test-Path ci-dessus passe, puis Get-Content échoue → le cache online-only
                # GDriveFS a évincé le fichier entre le check et le read (time-of-check vs
                # time-of-use). Attendu/bénin → DEBUG (pas WARN). On réserve WARN aux vraies
                # erreurs de parsing (JSON malformé, encodage, permission refusée).
                # Match sur les types d'exception (pas le message : localisé FR/EN fragile) :
                # Get-Content lève ItemNotFoundException (résolution path) OU FileNotFoundException
                # (.NET, lecture stream GDriveFS) selon le moment de l'éviction.
                $isMissingFile = ($_.Exception -is [System.Management.Automation.ItemNotFoundException]) -or
                                 ($_.Exception -is [System.IO.FileNotFoundException]) -or
                                 ($_.Exception.InnerException -is [System.IO.FileNotFoundException])
                if ($isMissingFile) {
                    Write-Log "Message inbox disparu (race GDriveFS post-Test-Path): $fileName" "DEBUG"
                } else {
                    Write-Log "Erreur lecture $fileName : $_" "WARN"
                }
                $null
            }
        } | Where-Object { $_ -ne $null }

        if ($Messages.Count -eq 0) { return $null }
    }

    # Filtrer par machine + unread + WHITELIST subjects actionnables
    # BUG FIXES:
    # - Cycle 34: Skip self messages, worker-reports, [DONE]/[INFO]
    # - Cycle 36: Switch to WHITELIST approach - only accept [TASK] and [URGENT]
    #   messages as real work. [STATUS], [READY], [DONE], [INFO], Worker Report
    #   are all non-actionable and were causing stale message re-processing.
    $MyMessages = $Messages | Where-Object {
        ($_.to -eq $MachineId -or $_.to -eq "all") -and
        $_.status -eq "unread" -and
        # Skip ALL messages from self (prevents self-consumption on coordinator)
        -not ($_.from -like "$MachineId*") -and
        # Skip worker reports (these are results, not tasks)
        -not ($_.tags -contains "worker-report") -and
        # WHITELIST: Only accept actionable message types
        ($_.subject -match "^\[TASK\]|^\[URGENT\]")
    }

    if ($MyMessages.Count -eq 0) { return $null }

    # Trier par priorité
    $PriorityOrder = @{ "URGENT" = 1; "HIGH" = 2; "MEDIUM" = 3; "LOW" = 4 }
    $NextMessage = $MyMessages | Sort-Object { $PriorityOrder[$_.priority] } | Select-Object -First 1

    $MessageFile = $null
    if ($InboxSource -eq "file") {
        $MessageFile = Join-Path $InboxPath "$($NextMessage.id).json"
    }

    return @{
        id = $NextMessage.id
        subject = $NextMessage.subject
        priority = $NextMessage.priority
        prompt = $NextMessage.body
        source = "roosync"
        # B14 (#4131) : pas de messageFile sous PG — le marquage « consommé »
        # passe par le canal (status per-reader côté PG) ; le champ ne vit que
        # sur le chemin fichiers (checklist review ms#1481).
        messageFile = $MessageFile
        inboxSource = $InboxSource
    }
}

function ConvertTo-UtcDateTime {
    <#
    .SYNOPSIS
    Parses a JSON-derived timestamp to UTC, culture-independently.

    .DESCRIPTION
    #2958: under PowerShell 7, ConvertFrom-Json coerces ISO-8601 strings into
    [DateTime] OBJECTS (PS 5.1 left them as [String]). Calling [DateTime]::Parse()
    on such an object forces a string round-trip whose two halves do NOT use the
    same culture — and that asymmetry IS the bug:
      - [DateTime] -> [string] coercion uses the INVARIANT culture (PowerShell
        always formats IFormattable that way), so 7 August becomes "08/07/2026"
        in MM/dd/yyyy;
      - [DateTime]::Parse(string) then reads it back under the CURRENT culture,
        and fr-FR reads "08/07" as dd/MM = 8 July.
    A same-culture round-trip would be lossless, so "it's an fr-FR problem" is the
    wrong reading: forcing the thread culture to fr-FR would NOT fix this.
    Measured on ai-01 (PS 7.6.3, fr-FR): a comment 2h old came back 724h old —
    a constant +722h (30d + 2h TZ) phantom age. ConvertFrom-Json preserves
    Kind=Utc, so the ToUniversalTime() below is a no-op on that path and cannot
    introduce a second offset.

    Every age-bounded guard compares against 6h/24h thresholds, so ALL of them
    failed open simultaneously and #2958 was re-dispatched 5 times in 3 hours —
    including once AFTER an explicit "STATUS: Awaiting" marker was posted.

    Passing a [DateTime] straight through avoids the round-trip entirely; strings
    are parsed with InvariantCulture + RoundtripKind so the offset in the literal
    is honoured rather than reinterpreted. Mirrors the already-correct call site
    in start-claude-coordinator.ps1:174.

    Returns $null on unparseable input — callers must treat $null as "unknown age"
    and NOT as "old enough to re-dispatch".
    #>
    param($Value)

    if ($null -eq $Value) { return $null }

    # PS7 already handed us a real DateTime — no string round-trip, no culture.
    if ($Value -is [DateTime]) { return $Value.ToUniversalTime() }
    if ($Value -is [DateTimeOffset]) { return $Value.UtcDateTime }

    try {
        return [DateTime]::Parse(
            [string]$Value,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::RoundtripKind
        ).ToUniversalTime()
    } catch {
        return $null
    }
}

function Test-IssueAlreadyProcessed {
    <#
    .SYNOPSIS
    Checks if a GitHub issue was already processed recently by the Claude Worker.
    Prevents re-processing the same issue every 3h tick.
    #>
    param([int]$IssueNumber)

    try {
        # Lot 8 (#4150) : lecture REST via module — la fenêtre [-5:] de l'ancien
        # jq est un Select-Object -Last 5 (même coût : gh fenêtrait côté client
        # après un fetch complet des commentaires).
        $commentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number $IssueNumber
        if (-not $commentsResult.Ok) { return $false }

        $Comments = @($commentsResult.Items | Select-Object -Last 5)

        # #5708: un run arrêté par la limite de temps laisse un marqueur [RESUME]
        # sur l'issue. La lane qui détient la branche préservée doit pouvoir la
        # reprendre à son prochain run : le [CLAIMED] du run interrompu (moins de
        # 6 h) ne doit pas l'en empêcher. Aucune autre lane n'est concernée (le
        # marqueur porte l'identifiant de la lane et la branche est locale), et un
        # claim posé APRÈS le marqueur tient : une autre session a pris l'issue
        # (même règle que issue-dispatch-verdict.ps1).
        $Machine = "${env:COMPUTERNAME}".ToLower()   # empty off Windows (CI): no lane, no marker
        $ResumeAt = -1
        if ($Machine) {
            for ($i = 0; $i -lt $Comments.Count; $i++) {
                $Body = [string]$Comments[$i].body
                if ($Body -match '\[RESUME\]' -and $Body -match [regex]::Escape($Machine)) { $ResumeAt = $i }
            }
        }

        $Position = -1
        foreach ($Comment in $Comments) {
            $Position++
            $CreatedAt = ConvertTo-UtcDateTime $Comment.createdAt
            # #2958: unparseable timestamp => age unknown. Treat as RECENT (skip the
            # issue), never as old — the fail-safe direction is "do not re-dispatch".
            if ($null -eq $CreatedAt) {
                Write-Log "  Issue #$IssueNumber : timestamp illisible sur un commentaire, skip par prudence (#2958)" "WARN"
                return $true
            }
            $Age = (Get-Date).ToUniversalTime() - $CreatedAt

            # Skip if claimed by claude worker in the last 6 hours
            # #1980 (c.122): the actually-posted string is "[CLAIMED] by claude on <machine>[:<workspace>]",
            # not "Claimed by claude" — the original pattern (C upper, no bracket) never matched.
            # Without this fix, releasing the locks (item 1+2) removes the last guard.
            if ($Comment.body -match "\[CLAIMED\] by claude" -and $Age.TotalHours -lt 6) {
                if ($Position -lt $ResumeAt -and $Comment.body -match [regex]::Escape($Machine)) {
                    Write-Log "  Issue #$IssueNumber : claim de la lane porteuse d'un [RESUME] (#5708) — reprise possible, pas de skip" "INFO"
                    continue
                }
                Write-Log "  Issue #$IssueNumber : deja traitee il y a $([Math]::Round($Age.TotalHours, 1))h, skip" "INFO"
                return $true
            }

            # Skip if issue has a BLOCKED/Awaiting marker in last 24h
            if ($Comment.body -match "(?i)(BLOCKED|Awaiting|STATUS: wait)" -and $Age.TotalHours -lt 24) {
                Write-Log "  Issue #$IssueNumber : bloquee (marker dans commentaire < 24h), skip" "INFO"
                return $true
            }
        }

        return $false
    } catch {
        Write-Log "Erreur Test-IssueAlreadyProcessed #$IssueNumber : $_" "WARN"
        return $false
    }
}

function Resolve-ProjectGhReader {
    <#
    .SYNOPSIS
    Resolves ONCE per pass (#4651) a gh account that carries read:project, and
    caches its token in $script:ProjectGhReaderToken.

    Get-IssueProjectFields passe par graphql, qui exige read:project. Le compte
    ACTIF de la machine (hosts.yml commun, réécrit par d'autres processus, #3032)
    ne le porte pas toujours : ai-01 a mesuré 26 passages du worker sans UNE
    seule issue piquée, tous morts en INSUFFICIENT_SCOPES skip fail-closed
    (#3896), en rendant exit 0 « propre ». Candidats, dans l'ordre :
      1. $env:CLAUDE_WORKER_PROJECT_GH_USER s'il est posé ;
      2. le premier compte connecte dont les scopes listes par `gh auth status`
         contiennent '(read:)?project' (le scope ecriture 'project' implique
         la lecture).
    Returns $true when a token is pinned. $false = aucun compte lisible : une
    SEULE ligne ERROR par passage (remplace la repetition de WARN qui passait
    inaperçue), le fail-closed par issue reste en aval.
    Le jeton n'est jamais journalise ni affiche ; jamais de gh auth switch.
    #>
    if ($null -ne $script:ProjectGhReaderResolved) {
        return ($null -ne $script:ProjectGhReaderToken)
    }
    $script:ProjectGhReaderResolved = $true
    $script:ProjectGhReaderToken = $null

    $Candidates = @()
    if ($env:CLAUDE_WORKER_PROJECT_GH_USER) {
        $Candidates += $env:CLAUDE_WORKER_PROJECT_GH_USER
    }

    # Scan gh auth status : "Logged in to github.com account X" ouvre un bloc,
    # "- Token scopes: ..." le qualifie. Un compte sans ligne de scopes ne peut
    # pas prouver le scope : ignore (fail-closed). '(read:)?project' : le scope
    # écriture 'project' implique la lecture — po-204 tourne ainsi (mesuré
    # 11/11, 0 émission INSUFFICIENT_SCOPES avec le scope 'project' seul).
    $StatusLines = @(& cmd /c "gh auth status 2>&1")
    $CurrentAccount = $null
    foreach ($Line in $StatusLines) {
        if ($Line -match 'Logged in to github\.com account (\S+)') {
            $CurrentAccount = $Matches[1]
        }
        elseif ($CurrentAccount -and $Line -match 'Token scopes:' -and $Line -match "'(read:)?project'") {
            if ($Candidates -notcontains $CurrentAccount) {
                $Candidates += $CurrentAccount
            }
        }
    }

    foreach ($Account in $Candidates) {
        # Sortie = le jeton brut sur stdout ; capturé, jamais journalisé.
        # En cas d'échec la sortie est le message d'erreur gh (sans secret).
        $TokenOut = @(& cmd /c "gh auth token --user $Account 2>&1")
        $TokenLine = $TokenOut | Where-Object { "$_".Trim() } | Select-Object -Last 1
        $Token = if ($LASTEXITCODE -eq 0 -and $TokenLine) { "$TokenLine".Trim() } else { $null }
        if ($Token) {
            $script:ProjectGhReaderToken = $Token
            Write-Log "  Identité Project (read:project) : $Account" "INFO"
            return $true
        }
        Write-Log "  Compte gh '$Account' (read:project) sans jeton lisible, candidat suivant" "WARN"
    }

    Write-Log "aucun compte gh avec read:project : le worker ne peut piocher aucune issue (CLAUDE_WORKER_PROJECT_GH_USER ou connexion d'un compte avec le scope)" "ERROR"
    return $false
}

function Get-IssueProjectFields {
    <#
    .SYNOPSIS
    Reads Project #67 fields for a specific issue via GraphQL.
    Returns Model, Execution, Deadline, Machine, Agent, Status.

    $null on read failure (GraphQL error / exception) — the caller MUST skip,
    fail-closed (#3896). An EMPTY hashtable = read OK, issue carries no fields.
    #>
    param([int]$IssueNumber)

    try {
        # #4651 : sans identité qui porte read:project, graphql rend
        # INSUFFICIENT_SCOPES à chaque issue. Une seule ligne ERROR par passage
        # (Resolve-ProjectGhReader), pas de re-tentative bruyante ici.
        if (-not (Resolve-ProjectGhReader)) {
            return $null
        }

        $Query = @"
{
  repository(owner: "jsboige", name: "roo-extensions") {
    issue(number: $IssueNumber) {
      projectItems(first: 5) {
        nodes {
          fieldValues(first: 15) {
            nodes {
              ... on ProjectV2ItemFieldSingleSelectValue {
                name
                field { ... on ProjectV2SingleSelectField { name } }
              }
              ... on ProjectV2ItemFieldDateValue {
                date
                field { ... on ProjectV2Field { name } }
              }
            }
          }
        }
      }
    }
  }
}
"@

        # Use temp JSON file to pass multiline query (avoids PowerShell argument splitting)
        $RequestBody = @{ query = $Query } | ConvertTo-Json -Depth 2
        $TempFile = Join-Path $env:TEMP "gql-project-fields-$IssueNumber.json"
        [System.IO.File]::WriteAllText($TempFile, $RequestBody, [System.Text.UTF8Encoding]::new($false))
        # #4651 : le jeton portant read:project est épinglé par GH_TOKEN pour
        # CET appel seulement, puis l'environnement est restauré à l'identique.
        $PrevGhToken = [Environment]::GetEnvironmentVariable('GH_TOKEN', 'Process')
        try {
            if ($script:ProjectGhReaderToken) {
                [Environment]::SetEnvironmentVariable('GH_TOKEN', $script:ProjectGhReaderToken, 'Process')
            }
            $ResultJson = & cmd /c "gh api graphql --input ""$TempFile"" 2>&1"
        } finally {
            if ($null -eq $PrevGhToken) {
                [Environment]::SetEnvironmentVariable('GH_TOKEN', $null, 'Process')
            } else {
                [Environment]::SetEnvironmentVariable('GH_TOKEN', $PrevGhToken, 'Process')
            }
        }
        Remove-Item $TempFile -ErrorAction SilentlyContinue
        if ($LASTEXITCODE -ne 0) {
            Write-Log "  GraphQL error for #$IssueNumber : $ResultJson" "WARN"
            return $null   # unreadable, not empty — caller skips (fail-closed, #3896)
        }

        $Result = $ResultJson | ConvertFrom-Json
        $Fields = @{}

        # Parse project item field values
        $ProjectItems = $Result.data.repository.issue.projectItems.nodes
        if ($ProjectItems -and $ProjectItems.Count -gt 0) {
            foreach ($Item in $ProjectItems) {
                foreach ($FieldValue in $Item.fieldValues.nodes) {
                    if ($FieldValue.field -and $FieldValue.field.name) {
                        $FieldName = $FieldValue.field.name
                        if ($FieldValue.name) {
                            # SingleSelect field
                            $Fields[$FieldName] = $FieldValue.name
                        }
                        elseif ($FieldValue.date) {
                            # Date field
                            $Fields[$FieldName] = $FieldValue.date
                        }
                    }
                }
            }
        }

        if ($Fields.Count -gt 0) {
            Write-Log "  Project fields #$IssueNumber : $(($Fields.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ')" "INFO"
        }

        return $Fields
    } catch {
        Write-Log "Erreur Get-IssueProjectFields #$IssueNumber : $_" "WARN"
        return $null   # unreadable, not empty — caller skips (fail-closed, #3896)
    }
}

function Get-GitHubTask {
    param([string]$AgentType, [string]$MachineId, [switch]$SkipClaim = $false)

    # Vérifier gh CLI
    $GhPath = Get-Command gh -ErrorAction SilentlyContinue
    if (-not $GhPath) {
        Write-Log "gh CLI non disponible" "WARN"
        return $null
    }

    try {
        # Lister les issues ouvertes ET NON ASSIGNEES (pas seulement roo-schedulable)
        # Le filtrage restant se fait en aval (labels, dispatch status, claim status, Agent field)
        #
        # `no:assignee` cote serveur est OBLIGATOIRE (#490). La boucle ci-dessous fait `continue` sur
        # toute issue assignee : sans filtre, une fenetre de 30 saturee de verrous rend zero candidat
        # et le worker s'endort, alors que des issues libres existent plus bas dans l'ordre par defaut.
        # Mesure 2026-08-11 : 80 des 95 ouvertes assignees, dont les 40 premieres — donc les 30 vues
        # ici. Ce worker relache pourtant ses propres verrous (Mark-TaskAsComplete) : ceux qui saturent
        # sa fenetre viennent du workflow Roo, qui ne relachait pas. Le test l.652 reste necessaire
        # comme garde de course entre le list et le claim.
        #
        # `-label:harness-change -label:deferred -label:epic` : ce worker est autonome, et les deux
        # premiers posent une porte humaine (feu vert utilisateur / issue explicitement garee).
        # `needs-approval` et `blocked-on-gate` sont deja filtres en aval (garde $LabelNames du
        # foreach ci-dessous) ; on les laisse la pour ne pas dupliquer la regle a deux endroits.
        # `-label:epic` n'est PAS redondant avec le filtrage aval : les epics sont des conteneurs, pas
        # des work items. /executor SKILL.md l.99 les exclut nommement du vivier actionnable (aux cotes
        # de needs-approval/deferred/blocked-on-gate) ; ce script etait hors conformite avec cette regle
        # deja tranchee. Mesure 2026-09-11 : 15 epics OPEN dont 11 exposees au dispatch autonome par cette
        # seule ligne, chacune candidate sur chaque machine et relancee a chaque liberation de claim —
        # le mecanisme de re-dispatch de #3463 multiplie par onze (arbitrage ai-01 2026-09-12 : aligner
        # l'implementation sur la regle ecrite est de l'execution, pas une nouvelle decision).
        # `-label:frozen` (#3381, decision user 23/09) : une issue gelee par decision reste hors du
        # vivier tant qu'on ne retire pas le label. Le gel ne depend plus d'un agent qui lit un
        # commentaire [FROZEN] : c'est le serveur qui l'ecarte, comme `deferred`.
        # `-label:copilot-target` (#622, decision ai-01 01/11) : un grain copilot-target appartient
        # au pont Copilot SEUL (start-copilot-dispatcher.ps1 lit exclusivement ce label, cadence
        # PT12H). Ce worker tire plus vite : #4306 a ete reclamee par une lane 2 h apres sa creation,
        # avant le premier tir du pont -- pool vide, AC0 non mesurable. Meme exclusion dans
        # pick_idle_grain.py et .roo/scheduler-workflow-executor.md.
        # Sélecteur de parité (#622) : le garde lit l'appel REST et son tableau
        # d'exclusions, pas une forme GraphQL conservée en commentaire.
        # Lot 8 (#4150) : lecture REST via module. NoAssignee écarte les assignées
        # côté SERVEUR (assignee=none) et les exclusions de labels filtrent DANS
        # la boucle de pagination — la fenêtre de 30 compte les candidates
        # réelles, pas les 30 plus récentes re-filtrées ensuite.
        $issuesResult = Get-IssueSummary -Repo 'jsboige/roo-extensions' -State open -NoAssignee `
            -ExcludeLabels @('harness-change', 'deferred', 'epic', 'frozen', 'copilot-target') -MaxCount 30

        if (-not $issuesResult.Ok) { return $null }

        $Issues = @($issuesResult.Items)
        if ($Issues.Count -eq 0) { return $null }

        # Filtrer par Agent, disponibilité, labels, et dispatch status
        foreach ($Issue in $Issues) {
            # Skip si déjà assignée
            if ($Issue.assignees.Count -gt 0) { continue }

            # Skip si label needs-approval ou blocked-on-gate (attente validation utilisateur /
            # deblocage de gate — meme classe que les GATED_LABELS du picker, suite #4045 :
            # mesure ai-01 03/10, 3 issues ouvertes portaient blocked-on-gate prenable ici)
            $LabelNames = @($Issue.labels | ForEach-Object { $_.name })
            if ($LabelNames -contains "needs-approval" -or $LabelNames -contains "blocked-on-gate") {
                Write-Log "  Issue #$($Issue.number) : gated (needs-approval/blocked-on-gate), skip" "DEBUG"
                continue
            }

            # Vérifier dispatch status : priorité aux issues dispatchées à cette machine
            $IsDispatchedToMe = $false
            $IsDispatchedToOther = $false
            # #5155 (review of rx#5180): reset the verdict for EVERY issue, before the try.
            # An exception on issue B used to leave issue A's verdict in place: B went on
            # through the gates and logged A's line, with A's number — the false journal
            # line #5155 removes.
            $commentVerdict = $null
            try {
                # NOTE: this jq expression MUST NOT contain a double quote. Windows PowerShell 5.1
                # — the shell the VBS launcher actually runs this script under — strips inner `"`
                # when passing an argument to a native command; jq then receives
                # `contains([DISPATCH])` and dies with `function not defined: DISPATCH/0`
                # (measured: 5.1.26100.9168 → exit 1). pwsh 7 with
                # $PSNativeCommandArgumentPassing='Windows' passes them intact, which is why the
                # quoted form verified green and still shipped dead for 9 days (5c7675e1, #3045).
                # The `catch` below fails OPEN, so a broken expression silently disables the
                # anti-double-claim guard: #833 was claimed by 4 machines in a row.
                # The tag filtering lives in the `-match` chain below — jq only fetches the window,
                # so no double quote is needed here. Don't reintroduce a jq-side select() with
                # straight double quotes; jq test() is wrong too (its regex reads [X] as a
                # character class and matches any single char of X).
                # NB: this comment deliberately spells out no literal quoted jq call — the harness
                # scans this whole file for that pattern, and prose would trip it (it did).
                # Lot 8 (#4150) : la fenêtre [-10:] devient Select-Object -Last 10 ; le
                # contrat du module rend déjà {author, body, createdAt} (createdAt
                # normalisé string ISO — ConvertTo-UtcDateTime le parse tel quel).
                $dispatchCommentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number $Issue.number
                $DispatchComments = @()
                if ($dispatchCommentsResult.Ok) {
                    $DispatchComments = @($dispatchCommentsResult.Items | Select-Object -Last 10)
                }
                # #1980 (c.145): both [CLAIMED] and [RESULT] are age-bounded (6h / 24h),
                # consistent with Test-IssueAlreadyProcessed. The bounds and the loop
                # semantics now live in issue-dispatch-verdict.ps1 (#5155) — the module
                # keeps the rationale.
                # #2958: parse culture-independently. [DateTime]::Parse() on the
                # [DateTime] object PS7 hands back from ConvertFrom-Json stringifies
                # it as INVARIANT "08/07" (MM/dd), then re-reads it as fr-FR dd/MM
                # and lands 30 days in the past, so every bound (>6h, >24h) fired
                # open. See ConvertTo-UtcDateTime.
                $verdictComments = @()
                foreach ($Dc in $DispatchComments) {
                    $DcCreatedAt = ConvertTo-UtcDateTime $Dc.createdAt
                    $DcAgeHours = $null
                    if ($DcCreatedAt) { $DcAgeHours = ((Get-Date).ToUniversalTime() - $DcCreatedAt).TotalHours }
                    $verdictComments += [pscustomobject]@{ body = $Dc.body; ageHours = $DcAgeHours }
                }
                # #5155: the decision lives in a stateless module (issue-dispatch-verdict.ps1,
                # covered by worker-dispatch-verdict.Tests.ps1). The module never says
                # "éligible" in a marker: it returns the markers to log and the verdict
                # line, which the caller writes ONCE, after every gate (see below).
                $commentVerdict = Get-IssueCommentVerdict -Comments $verdictComments -MachineId $MachineId -IssueNumber $Issue.number
                foreach ($verdictNote in $commentVerdict.Notes) {
                    Write-Log "  Issue #$($Issue.number) : $verdictNote" "INFO"
                }
                $IsDispatchedToOther = $commentVerdict.DispatchedToOther
                $IsDispatchedToMe = $commentVerdict.DispatchedToMe
            } catch {
                Write-Log "  Issue #$($Issue.number) : erreur check dispatch: $_" "WARN"
            }

            # Skip si claimed par une autre machine
            if ($IsDispatchedToOther -and -not $IsDispatchedToMe) {
                Write-Log "  Issue #$($Issue.number) : dispatchée/claimée ailleurs, skip" "DEBUG"
                continue
            }

            # Vérifier champ Agent dans le body (optionnel)
            # Si le body contient explicitement "Agent: Roo" (sans Both/Any), skip pour Claude
            $Body = $Issue.body
            if ($AgentType -eq "claude" -and ($Body -match "(?i)agent:\s*roo\s*$")) {
                Write-Log "  Issue #$($Issue.number) : Agent=Roo uniquement, skip" "DEBUG"
                continue
            }

            # Vérifier locks git
            if (Test-GitHubIssueLock -IssueNumber $Issue.number) { continue }

            # Skip si déjà traitée récemment (anti-repetition)
            if (Test-IssueAlreadyProcessed -IssueNumber $Issue.number) { continue }

            # Lire les champs Project #67 (Model, Execution, Deadline, etc.)
            $ProjectFields = Get-IssueProjectFields -IssueNumber $Issue.number

            # Champs ILLISIBLES (erreur GraphQL — ex. token sans read:project, #3896 29/09) :
            # skip fail-closed. Un champ vide LU = eligible ; un champ NON LU = Machine inconnue,
            # et « inconnue » ne prouve pas « pas etrangere ». Ce trou a laisse le worker web1
            # reclamer #3896 (Machine=myia-po-2023) alors que le gate ci-dessous etait vert.
            if ($null -eq $ProjectFields) {
                Write-Log "  Issue #$($Issue.number) : Project fields illisibles (GraphQL), skip fail-closed (#3896)" "WARN"
                continue
            }

            # Skip si le champ Machine designe une AUTRE machine (#3827, #3832). Le champ etait lu
            # ici sans jamais filtrer : seul Execution gatait. Mesure 24/09 : web1 a auto-claime #3832
            # (stores de po-2027) et po-2025 #3827 (stores d'ai-01), deux travaux physiquement hors
            # de leur portee. Champ vide, All ou Any : eligible, comme avant. Cf. claim-lock.ps1.
            # Q18(a) 27/10 (GO user) : champ vide -> le marqueur machine du TITRE designe le
            # destinataire ([AI-01], [PO-2026]...) — #4247 "[HARNESS][AI-01]" sans champ Machine
            # etait eligible partout et a verrouille son vrai siege derriere un LEGACY_CLAIM.
            if (Test-IssueMachineForeign -FieldMachine $ProjectFields.Machine -MachineId $MachineId -Title $Issue.title) {
                Write-Log "  Issue #$($Issue.number) : Machine=$($ProjectFields.Machine) ou marqueur de titre, pas $MachineId, skip" "INFO"
                continue
            }

            # Skip si Execution = interactive (réservé aux sessions manuelles)
            if ($ProjectFields.Execution -eq "interactive") {
                Write-Log "  Issue #$($Issue.number) : Execution=interactive, skip pour worker" "INFO"
                continue
            }

            # Candidat disponible — tenter le claim atomique (fix #1005)
            if (-not $SkipClaim) {
                $ClaimSuccess = Claim-GitHubIssue -IssueNumber $Issue.number -AgentType $AgentType -MachineId $MachineId
                if (-not $ClaimSuccess) {
                    Write-Log "  Issue #$($Issue.number) : claim failed (race condition or PR exists), trying next" "WARN"
                    continue  # Try next issue in the foreach loop
                }
            } else {
                Write-Log "  [DRY-RUN] Skip claim issue #$($Issue.number)" "INFO"
            }

            # #5155: the "éligible" verdict is written HERE, once — after every gate and
            # after the claim is taken. The comment loop used to write it while reading
            # an old marker, i.e. BEFORE the next comments: a recent [CLAIMED] from
            # another lane then discarded the issue a few lines later, and the journal
            # announced a dispatch that never happened.
            $verdictLine = $commentVerdict.VerdictLine
            if ([string]::IsNullOrWhiteSpace($verdictLine)) {
                # Null verdict: the comment check threw (catch above, logged as WARN). The
                # worker goes on as it did before #5155; the line names THIS issue and says
                # what is missing — it is not a verdict.
                $verdictLine = "Issue #$($Issue.number) : prise en charge par le worker SANS verdict de commentaires (check dispatch en erreur, voir le WARN ci-dessus)"
            }
            Write-Log "  $verdictLine" "INFO"

            # Claimed successfully — return the task
            return @{
                id = "github-$($Issue.number)"
                subject = $Issue.title
                priority = "MEDIUM"
                prompt = Build-GitHubPrompt -IssueNumber $Issue.number -Title $Issue.title -Body $Body -OwnClaimLane $(if (-not $SkipClaim) { $script:ClaimLane } else { "" })
                source = "github"
                issueNumber = $Issue.number
                projectFields = $ProjectFields
                labels = $LabelNames
            }
        }

        return $null
    } catch {
        Write-Log "Erreur Get-GitHubTask: $_" "ERROR"
        return $null
    }
}

function Test-GitHubIssueLock {
    param([int]$IssueNumber)

    try {
        # Lot 8 (#4150) : lecture REST via module — fenêtre [-3:] → Select -Last 3.
        $commentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number $IssueNumber
        if (-not $commentsResult.Ok) { return $false }

        $Comments = @($commentsResult.Items | Select-Object -Last 3)

        # #5708: le commentaire de fin de phase d'un run arrêté par la limite de
        # temps porte [CLAIMED] (claim tenu) ET [RESUME] (reprise par la même
        # lane). Ce n'est pas un lock concurrent : ce n'est pas le sien qu'il
        # verrouillerait, il doit pouvoir reprendre l'issue sans attendre.
        $Machine = "${env:COMPUTERNAME}".ToLower()   # empty off Windows (CI): no lane, no marker

        foreach ($Comment in $Comments) {
            $Body = $Comment.body
            # #2958: same ConvertFrom-Json/culture trap — a phantom +722h age made
            # every LOCK look expired, defeating the anti-race window entirely.
            $CreatedAt = ConvertTo-UtcDateTime $Comment.createdAt
            if ($null -eq $CreatedAt) { return $true }  # unknown age => assume locked
            $Age = (Get-Date).ToUniversalTime() - $CreatedAt

            if ($Machine -and $Body -match '\[RESUME\]' -and $Body -match [regex]::Escape($Machine)) {
                Write-Log "  Issue #$IssueNumber : [RESUME] de la lane porteuse — pas de lock (#5708)" "INFO"
                continue
            }

            # LOCK actif si < 30 minutes (extended from 5min — fix #1005 anti-race condition)
            if (($Body -match "LOCK:" -or $Body -match "\[CLAIMED\]" -or $Body -match "Claimed by") -and $Age.TotalMinutes -lt 30) {
                return $true
            }
        }

        return $false
    } catch {
        return $false
    }
}

function Claim-GitHubIssue {
    <#
    .SYNOPSIS
    Claims a GitHub issue using assignee as atomic lock + comment for traceability.

    .DESCRIPTION
    Fix #1005: Uses GitHub assignee field as distributed lock to prevent race conditions.
    Two workers checking simultaneously will both try to assign themselves, but only one
    will end up as the actual assignee. The double-check after 5s catches the race.

    Flow:
    1. Assign self (atomic via GitHub API)
    2. Post [CLAIMED] comment (traceability)
    3. Wait 5s (let competing claims settle)
    4. Re-read assignees — if someone else won, release and return $false
    #>
    param([int]$IssueNumber, [string]$AgentType, [string]$MachineId)

    $GhUser = "jsboige"  # GitHub account used by all agents (single-account setup)

    try {
        # Step 1: Assign self (this is the "lock acquisition")
        & cmd /c "gh issue edit $IssueNumber --repo jsboige/roo-extensions --add-assignee $GhUser 2>&1" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Log "⚠️ Erreur assignee #$IssueNumber" "WARN"
            return $false
        }

        # Step 2: Post [CLAIMED] comment for traceability and anti-doublon detection
        # Lane-suffixed marker (#4114): the guard classes machine-only markers
        # LEGACY_CLAIM — foreign for this machine's own lanes too.
        $Timestamp = Get-Date -Format "o"
        $Body = "[CLAIMED] by $AgentType on $script:ClaimLane at $Timestamp"
        & cmd /c "gh issue comment $IssueNumber --repo jsboige/roo-extensions --body ""$Body"" 2>&1" | Out-Null

        # Step 3: Wait for competing claims to settle (GitHub API eventual consistency)
        Start-Sleep -Seconds 5

        # Step 4: Double-check — verify no COMPETING [CLAIMED] from another machine
        # within the lock window (30 min, same as Test-GitHubIssueLock) and still
        # active (not followed by its [RELEASED]/[DONE]). Fix #2428: counting every
        # [CLAIMED] of the last 5 comments, however old and already released, made
        # each worker yield to a phantom competitor forever (5 claim→yield cycles
        # in 48 h on #2428). Logic shared with claim-lock.Tests.ps1.
        # Lot 8 (#4150) : lecture REST via module — fenêtre [-20:] → Select -Last 20 ;
        # le module rend {author, body, createdAt} (string ISO), la projection
        # ConvertTo-UtcDateTime est conservée telle quelle.
        $recentCommentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number $IssueNumber
        if ($recentCommentsResult.Ok) {
            $RecentComments = @($recentCommentsResult.Items | Select-Object -Last 20) | ForEach-Object {
                [PSCustomObject]@{
                    body      = [string]$_.body
                    createdAt = ConvertTo-UtcDateTime $_.createdAt
                }
            }
            if (Test-ConcurrentClaimActive -Comments $RecentComments -MachineId $MachineId) {
                # True race: another machine claimed within the lock window and
                # has not released. Resolution: the FIRST claim wins; we cannot
                # reliably tell who was first, so we yield when we detect competition.
                Write-Log "⚠️ Race condition détectée sur #$IssueNumber — claim concurrent actif (<30 min, non libéré). Yield." "WARN"
                # Release: remove assignee and post release comment
                & cmd /c "gh issue edit $IssueNumber --repo jsboige/roo-extensions --remove-assignee $GhUser 2>&1" | Out-Null
                & cmd /c "gh issue comment $IssueNumber --repo jsboige/roo-extensions --body ""[RELEASED] by $AgentType on $script:ClaimLane — race condition detected, yielding to other claimer."" 2>&1" | Out-Null
                return $false
            }
        }

        # Step 5: Also check if a PR already exists for this issue (prevents duplicate work).
        # Both repos: a submodule PR lives in jsboige/jsboige-mcp-servers and is invisible
        # to a product-repo-only check (#3407: #1091 open 26h, undetected).
        foreach ($PrRepo in @('jsboige/roo-extensions', 'jsboige/jsboige-mcp-servers')) {
            # Lot 8 (#4150) : lecture REST via module — AMÉLIORATION de portée :
            # l'ancien `gh pr list` sans --limit rendait 30 PRs par défaut, une
            # PR à la 31e était invisible à cet anti-doublon (#3407) ; le module
            # pagine toutes les PRs ouvertes du dépôt.
            $openPrsResult = Get-PullRequestSummary -Repo $PrRepo -State open
            if ($openPrsResult.Ok -and @($openPrsResult.Items).Count -gt 0) {
                # \b = frontiere de mot des DEUX cotes : "#109" ne doit matcher ni "#1091"
                # (suffixe) ni "issue 3109" (prefixe — ".*" absorberait le "3" sans l'ancre
                # gauche). Fausse collision => issue skippee a tort. .NET regex, pas de
                # couche de quoting ici.
                $PRsForIssue = @($openPrsResult.Items | ForEach-Object { "$($_.Title)" } | Where-Object { $_ -match "#$IssueNumber\b" -or $_ -match "issue.*\b$IssueNumber\b" })
                if ($PRsForIssue.Count -gt 0) {
                    Write-Log "⚠️ PR déjà ouverte pour #$IssueNumber ($PrRepo) — skip" "WARN"
                    & cmd /c "gh issue edit $IssueNumber --repo jsboige/roo-extensions --remove-assignee $GhUser 2>&1" | Out-Null
                    & cmd /c "gh issue comment $IssueNumber --repo jsboige/roo-extensions --body ""[RELEASED] by $AgentType on $script:ClaimLane — PR already exists for this issue ($PrRepo)."" 2>&1" | Out-Null
                    return $false
                }
            }
        }

        Write-Log "✅ Issue #$IssueNumber claimed (assignee + comment + verified)"
        return $true
    } catch {
        Write-Log "⚠️ Erreur claim #$IssueNumber : $_" "WARN"
        return $false
    }
}

function Add-ScratchRule {
    <#
    .SYNOPSIS
    Puts the scratch rule (#6064) in front of a task prompt, whatever its source.

    .DESCRIPTION
    On 01/01/2027 a run short of disk space wrote a cleanup script and deleted 76 folders of
    the main clone's .tmp/, which a live interactive session was using. Nothing in its prompt
    said that folder was not its own. First in the prompt: the status block stays last.
    #>
    param([string]$Prompt)

    return (@(
        "## Your scratch, and what is not yours"
        "- Put temporary files in ``.tmp/`` under your current working directory. There, delete only the files you created yourself in this run."
        "- Delete nothing else outside your current working directory, neither by a command nor by a script file you run: the ``.tmp/`` of the main clone belongs to a live interactive session."
        "- Disk full: do not free space yourself. Stop, and end with ``STATUS: wait``, the missing space as REASON and ``RESUME_WHEN: timeout_hours:6``."
        ""
        $Prompt
    ) -join "`n")
}

function Get-ScratchEntryNames {
    <#
    .SYNOPSIS
    Names of the first-level entries of <Root>/.tmp; $null when they cannot be read.
    #>
    param([string]$Root)

    $ScratchDir = Join-Path $Root ".tmp"
    try {
        if (-not [System.IO.Directory]::Exists($ScratchDir)) { return , [string[]]@() }
        $Names = [string[]]@([System.IO.Directory]::GetFileSystemEntries($ScratchDir) | ForEach-Object { [System.IO.Path]::GetFileName($_) })
        return , $Names
    } catch {
        Write-Log "Scratch count (#6064): $ScratchDir unreadable, nothing measured: $($_.Exception.Message)" "WARN"
        return $null
    }
}

function Update-ScratchLoss {
    <#
    .SYNOPSIS
    Compares <Root>/.tmp with the names read before the model ran (#6064).

    .DESCRIPTION
    Sets $script:ScratchLoss to the names that disappeared and writes them to the local log.
    Names, not a difference of counts: new entries would hide as many deletions. A measure,
    not a guard: the interactive session may have removed its own files meanwhile.
    #>
    param([AllowNull()][string[]]$Before, [string]$Root)

    if ($null -eq $Before) { return }
    $After = Get-ScratchEntryNames -Root $Root
    if ($null -eq $After) { return }
    $script:ScratchLoss = @($Before | Where-Object { $_ -notin $After })
    if ($script:ScratchLoss.Count -gt 0) {
        $Shown = @($script:ScratchLoss | Select-Object -First 100) -join ', '
        Write-Log "Scratch count (#6064): $($script:ScratchLoss.Count) of the $($Before.Count) entries of $(Join-Path $Root '.tmp') disappeared during the model's run: $Shown" "WARN"
    }
}

function Get-ScratchLossNote {
    <#
    .SYNOPSIS
    The [SCRATCH_LOSS] paragraph of a [RESULT] comment (#6064); empty when nothing disappeared.
    #>
    if ($script:ScratchLoss.Count -eq 0) { return "" }
    return "`n`n[SCRATCH_LOSS] $($script:ScratchLoss.Count) entries of the main clone's ``.tmp/`` disappeared while the model ran. That folder belongs to the interactive session of this seat; the session may have removed them itself. Names: worker log of this run. (#6064)"
}

function Build-GitHubPrompt {
    <#
    .SYNOPSIS
    Constructs an actionable prompt from a GitHub issue for autonomous Claude execution.

    .DESCRIPTION
    Extracts the Execution-Ready Spec section if present, and wraps the issue content
    with autonomous agent instructions so Claude acts without asking for clarification.
    #>
    param(
        [int]$IssueNumber,
        [string]$Title,
        [string]$Body,
        # Lane token of the [CLAIMED] this run's launcher just posted (empty when
        # no claim was posted, e.g. -SkipClaim). See the "Your claim" block below.
        [string]$OwnClaimLane = ""
    )

    $MachineId = $env:COMPUTERNAME.ToLower()

    # Try to extract Execution-Ready Spec section
    $Spec = $null
    if ($Body -match '(?si)## Execution-Ready Spec.*?\n(.*?)(?=\n## |\z)') {
        $Spec = $Matches[1].Trim()
    }

    # Build the prompt
    $PromptParts = @()
    $PromptParts += "You are an autonomous Claude Code agent on machine $MachineId."
    $PromptParts += "Execute the following GitHub issue autonomously. Do NOT ask for clarification - make reasonable decisions and proceed."
    $PromptParts += ""
    $PromptParts += "## RooSync Dashboard Protocol"
    $PromptParts += "BEFORE starting work, read the workspace dashboard: roosync_dashboard(action: `"read`", type: `"workspace`", workspace: `"$($script:WorkspaceName)`", section: `"intercom`", intercomLimit: 10)"
    $PromptParts += "Check for recent messages with tags: [DONE], [WAKE-CLAUDE], [PATROL], [FRICTION-FOUND], [ERROR], [ASK]."
    $PromptParts += "If [WAKE-CLAUDE] found: prioritize the indicated RooSync messages."
    $PromptParts += "If [FRICTION-FOUND] found: note the friction for context."
    $PromptParts += ""
    $PromptParts += "AFTER completing work, append a message to the dashboard workspace:"
    $PromptParts += "roosync_dashboard(action: `"append`", type: `"workspace`", workspace: `"$($script:WorkspaceName)`", tags: [`"[DONE|PROGRESS|BLOCKED]`", `"claude-interactive`"], content: `"Your report...`")"
    $PromptParts += "Include: task executed, result (success/fail), next recommended action."
    $PromptParts += ""
    $PromptParts += "## Issue #$IssueNumber : $Title"
    $PromptParts += ""

    # Own-claim notice: the agent otherwise reads the launcher's fresh [CLAIMED]
    # as a twin session's claim (#4221 rule: "a claim of your lane absent from
    # your context") and parks itself in WAIT behind its own lock, which then
    # sleeps 24h (measured ai-01 29/10 on #2191, wait-state github-2191.json).
    if ($OwnClaimLane) {
        $PromptParts += "### Your claim on this issue"
        $PromptParts += "The launcher of THIS run has just posted ``[CLAIMED] by claude on $OwnClaimLane`` on issue #$IssueNumber. That claim is YOURS: it is not a twin session's claim, and the claim-before-write guard (#4221) does not apply to it. Any OTHER active claim (another lane, or an older claim of lane $OwnClaimLane that predates this run) still applies."
        $PromptParts += ""
    }

    if ($Spec) {
        $PromptParts += "### Execution-Ready Spec"
        $PromptParts += $Spec
        $PromptParts += ""
        $PromptParts += "### Full Issue Context (for reference)"
        # Truncate body to avoid excessively long prompts
        $MaxBodyLen = 3000
        if ($Body.Length -gt $MaxBodyLen) {
            $PromptParts += $Body.Substring(0, $MaxBodyLen) + "`n[... body truncated ...]"
        } else {
            $PromptParts += $Body
        }
    } else {
        # No execution-ready spec - use the full body but add guidance
        $PromptParts += "### Issue Description"
        $MaxBodyLen = 4000
        if ($Body.Length -gt $MaxBodyLen) {
            $PromptParts += $Body.Substring(0, $MaxBodyLen) + "`n[... body truncated ...]"
        } else {
            $PromptParts += $Body
        }
    }

    $PromptParts += ""
    $PromptParts += "After completing the work, output your results clearly. If you cannot complete the task, explain what blocked you."
    $PromptParts += ""
    $PromptParts += "## Agent Protocol"
    $PromptParts += "You MUST end your response with one of these structured status blocks:"
    $PromptParts += ""
    $PromptParts += "If you completed the work successfully:"
    $PromptParts += "=== AGENT STATUS ==="
    $PromptParts += "STATUS: success"
    $PromptParts += "REASON: [summary of what was done]"
    $PromptParts += "==================="
    $PromptParts += ""
    $PromptParts += "If this task requires a more capable model (e.g. complex architecture, multi-file refactoring):"
    $PromptParts += "=== AGENT STATUS ==="
    $PromptParts += "STATUS: escalate"
    $PromptParts += "REASON: [why you cannot handle this]"
    $PromptParts += "ESCALATE_TO: sonnet"
    $PromptParts += "==================="
    $PromptParts += ""
    $PromptParts += "If blocked by an external dependency (waiting for another machine, user input, etc.):"
    $PromptParts += "=== AGENT STATUS ==="
    $PromptParts += "STATUS: wait"
    $PromptParts += "REASON: [blocking condition]"
    $PromptParts += "WAIT_FOR: [what needs to happen]"
    $PromptParts += "RESUME_WHEN: [github_comment|dashboard_message|timeout_hours:N]"
    $PromptParts += "==================="
    $PromptParts += ""
    $PromptParts += "If you need more iterations to complete (partial progress made):"
    $PromptParts += "=== AGENT STATUS ==="
    $PromptParts += "STATUS: continue"
    $PromptParts += "REASON: [what remains to be done]"
    $PromptParts += "==================="
    $PromptParts += ""
    $PromptParts += "For multi-session work: report progress via GitHub issue comment so the next session can continue."

    return ($PromptParts -join "`n")
}

function Get-FallbackTask {
    return @{
        id = "fallback-maintenance"
        subject = "Maintenance quotidienne (fallback)"
        priority = "LOW"
        prompt = "Exécute les tâches de maintenance :`n0. Lire dashboard workspace: roosync_dashboard(action=`"read`", type=`"workspace`", workspace=`"$($script:WorkspaceName)`", section=`"intercom`", intercomLimit: 10) - chercher messages Roo recents (tags: [DONE], [WAKE-CLAUDE], [FRICTION-FOUND])`n1. Vérifier build : cd mcps/internal/servers/roo-state-manager && npm run build`n2. Vérifier tests : npx vitest run`n3. Reporter résultats dans dashboard workspace: roosync_dashboard(action=`"append`", type=`"workspace`", workspace=`"$($script:WorkspaceName)`", tags=[`"DONE`",`"claude-interactive`"], content=`"...`")"
        source = "fallback"
    }
}

function Mark-TaskAsComplete {
    param(
        $Task,
        [string]$PrUrl = $null,
        [bool]$Success = $false,
        [array]$DeliveredArtifacts = @(),
        # False when the worktree was gone before reconciliation (Test-WorktreeUsable):
        # a success then cannot be reported as a measured no-change run.
        [bool]$DeliveryReconciled = $true,
        # #5450 : travail poussé par un run classé FAILURE sur une erreur API alors que la
        # réconciliation #3560 n'a rien reconnu (Get-InterruptedDelivery) — $null sinon.
        [object]$InterruptedDelivery = $null,
        # #5708: end-phase verdict for a run stopped by the internal time limit.
        [bool]$TimeLimitHit = $false,
        [object]$TimeLimitPreservation = $null,
        # B17 (#4131) : identité lecteur du worker pour le mark-read PG — même
        # forme bare-machine que la lecture (Get-RooSyncInboxMessages), pour
        # écrire la MÊME per-reader state qui servait le [TASK].
        [string]$MachineId = $env:COMPUTERNAME.ToLower()
    )

    switch ($Task.source) {
        "roosync" {
            if ($Task.inboxSource -eq "pg") {
                # B17 (#4131) : B14 laissait le marquage « consommé » vide sous PG
                # — le worker relisait donc le MÊME [TASK] à chaque cycle (6 servis
                # en 30 h, ai-01 25/10) car son reader bare-machine n'était jamais
                # marqué lu. Le CLI --mark-read écrit cette per-reader state par le
                # même chemin PG que le mark_read MCP. AUCUNE erreur CLI ne fait
                # échouer le run : WARN et poursuite — un message resservi est le
                # statu quo pré-B17, strictement mieux qu'un run perdu.
                try {
                    $CliPath = Join-Path $RepoRoot "mcps/internal/servers/roo-state-manager/scripts/read-roosync-inbox.mjs"
                    if (-not (Test-Path $CliPath)) {
                        Write-Log "read-roosync-inbox.mjs introuvable ($CliPath) - [TASK] PG non marqué lu, resservi au prochain cycle" "WARN"
                    }
                    else {
                        # Même ceinture #3731 que Get-RooSyncInboxMessages : merge
                        # stderr côté cmd.exe, EAP relâchée puis restaurée.
                        $PrevPref = $ErrorActionPreference
                        $ErrorActionPreference = "Continue"
                        try {
                            $output = (& cmd /c "node ""$CliPath"" --machine $MachineId --mark-read $($Task.id) 2>&1" | ForEach-Object { "$_" }) -join [Environment]::NewLine
                            $exit = $LASTEXITCODE
                        }
                        finally {
                            $ErrorActionPreference = $PrevPref
                        }
                        $jsonLine = ($output -split "\r?\n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
                        $detail = ""
                        try {
                            $parsed = $jsonLine | ConvertFrom-Json
                            if ($parsed.reason) { $detail = " ($($parsed.reason))" }
                            elseif ($parsed.alreadyRead) { $detail = " (deja lu, aucune ecriture)" }
                        } catch { $detail = "" }
                        switch ($exit) {
                            0 { Write-Log "Message RooSync PG marqué lu pour le reader worker ($MachineId)$detail" }
                            3 { Write-Log "mark-read exit 3 : canal hors lecture PG$detail - message resservi (chemin fichiers conservé)" "WARN" }
                            4 { Write-Log "mark-read exit 4 : PG n'a rien écrit$detail - message resservi au prochain cycle" "WARN" }
                            default { Write-Log "mark-read exit inattendu $exit$detail - message resservi au prochain cycle" "WARN" }
                        }
                    }
                }
                catch {
                    Write-Log "mark-read exception: $_ - message resservi au prochain cycle" "WARN"
                }
            }
            elseif ($Task.messageFile -and (Test-Path $Task.messageFile)) {
                try {
                    $Message = Get-Content $Task.messageFile -Raw | ConvertFrom-Json
                    $Message.status = "read"
                    $JsonText = $Message | ConvertTo-Json -Depth 10
                    [System.IO.File]::WriteAllText($Task.messageFile, $JsonText, [System.Text.UTF8Encoding]::new($false))
                    Write-Log "✅ Message RooSync marqué comme lu"
                } catch {
                    Write-Log "Erreur mark as read: $_" "ERROR"
                }
            }
        }
        "github" {
            if ($Task.issueNumber) {
                try {
                    # #1213: Post [RESULT] with proof — aligns with Roo protocol
                    # Lane token (#4114): [RESULT] closes the claim of the SAME token
                    # in check_issue_claim.py (CLOSE_MARKERS per lane) — a machine-only
                    # RESULT would not close the lane claim posted above, false-blocking
                    # the issue for 24h. The hold line below reuses this local var.
                    $MachineId = $script:ClaimLane
                    # Verdicts that say "do not redispatch" must not release the issue lock.
                    $HoldLock = $false
                    if ($TimeLimitHit) {
                        # #5708: never PASS. Preserved work holds the lock; a run that
                        # changed nothing releases it (plain [RESULT], no [CLAIMED]).
                        $Pres = $TimeLimitPreservation
                        if (-not $Pres) {
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit; no preservation record was produced, worktree state could not be measured — inspect before any redispatch (#5708)"
                            $HoldLock = $true
                        } elseif ($Pres.StopFailed) {
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit, but the model process tree could NOT be confirmed stopped; worktree kept at $($Pres.WorktreePath), inspect before any redispatch (#5708)"
                            $HoldLock = $true
                        } elseif ($Pres.Error) {
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit; preserving the work FAILED ($($Pres.Error)); worktree kept at $($Pres.WorktreePath) — coordinator inspect before any cleanup or redispatch (#5708)"
                            $HoldLock = $true
                        } elseif ($Pres.Preserved) {
                            $SubParts = @($Pres.SubmoduleCommits | Where-Object { $_.Success } | ForEach-Object {
                                "submodule ``$($_.Path)`` branch ``$($_.Branch)`` commit $(([string]$_.Commit).Substring(0, [Math]::Min(8, ([string]$_.Commit).Length)))"
                            })
                            $SubText = if ($SubParts.Count -gt 0) { " Submodule work: $($SubParts -join '; ')." } else { "" }
                            $CommitShort = if ($Pres.Commit) { ([string]$Pres.Commit).Substring(0, [Math]::Min(8, ([string]$Pres.Commit).Length)) } else { 'unknown' }
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit — unfinished work committed on branch ``$($Pres.Branch)`` at commit $CommitShort (worktree kept at $($Pres.WorktreePath); local only, not pushed).$SubText What is left: $($Pres.WhatLeft). Next run takes this branch over (#5708)."
                            # #5708: marqueur de reprise. Sans lui, le [RESULT] ci-dessus
                            # écarte l'issue 24 h (module issue-dispatch-verdict) et le
                            # [CLAIMED] du run interrompu la barre 6 h : le prochain run
                            # ne pourrait jamais reprendre la branche. Le marqueur
                            # réserve la reprise à CETTE lane (branche locale).
                            $Body += "`n`n[RESUME] lane=$MachineId branch=$($Pres.Branch) — la prochaine run de cette lane reprend cette branche locale (#5708)"
                            $HoldLock = $true
                        } elseif ($Pres.NoChanges) {
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit — no code changes were preserved; claim released (#5708)"
                            $HoldLock = $false
                        } else {
                            $Body = "[RESULT] $MachineId`: INTERRUPTED — stopped by the time limit; preservation state unknown — inspect worktree $($Pres.WorktreePath) before any redispatch (#5708)"
                            $HoldLock = $true
                        }
                    } else {
                    if ($Success -and $PrUrl) {
                        $Body = "[RESULT] $MachineId`: PASS — PR created: $PrUrl"
                    } elseif ($Success -and $script:PhantomRescueRefused) {
                        # #3944 (#1156 v2 / web1 29/09): rescue push refused — the local branch is the
                        # only copy of the work and the parent push was blocked. Never report PASS.
                        # #5386 point 3 (18/12): same refusal surface, reason-tagged — markers
                        # written by older runs carry no Reason and read as the push case.
                        $Ref = $script:PhantomRescueRefused
                        $RefReason = [string]$Ref.Reason
                        # Review 18/12 (rx#5495): every refusal of the run, in order. A single
                        # refusal keeps its verdict word for word; from two on (two submodules,
                        # or one of each kind) every refused submodule is named.
                        $RunRefusals = @($script:PhantomRefusals | Where-Object { $_ })
                        if ($RunRefusals.Count -eq 0) { $RunRefusals = @($Ref) }
                        if (($RefReason -eq 'local-work' -or $RefReason -eq 'state-unreadable') -and $RunRefusals.Count -eq 1) {
                            # The refusal is detailed once, in [SUBMODULE_PRESERVED] below:
                            # this verdict says what the run did NOT do and what is kept.
                            $Body = "[RESULT] $MachineId`: BLOCKED — remise-en-place of submodule '$($Ref.Path)' REFUSED ($RefReason) — worktree kept at $($Ref.WorktreePath), its pointer was not reset and nothing was pushed for it. See [SUBMODULE_PRESERVED] below. (#5386)"
                        } elseif ($RunRefusals.Count -gt 1) {
                            $RefusalItems = @($RunRefusals | ForEach-Object {
                                if ([string]$_.Reason) { "'$($_.Path)' ($([string]$_.Reason))" }
                                else { "'$($_.Path)' (rescue push refused — branch '$($_.Branch)' exists LOCALLY ONLY, commit $(Get-Sha8 $_.Commit))" }
                            }) -join ', '
                            $Body = "[RESULT] $MachineId`: BLOCKED — remise-en-place refused for $($RunRefusals.Count) submodules: $RefusalItems — worktree kept at $($Ref.WorktreePath); no refused submodule was reset and nothing was pushed for it. Coordinator: inspect and recover before any worktree cleanup. (#5386, #3944)"
                        } else {
                            $Body = "[RESULT] $MachineId`: BLOCKED — submodule work NOT preserved remotely, worktree kept at $($Ref.WorktreePath), commit $(Get-Sha8 $Ref.Commit) — rescue branch '$($Ref.Branch)' exists LOCALLY ONLY (push refused). Coordinator: recover before any worktree cleanup."
                        }
                        $HoldLock = $true
                    } elseif ($Success -and $script:RescuedSubmoduleBranches.Count -gt 0) {
                        # #3944: never claim "no code changes" when submodule work was preserved on a rescue branch.
                        $Body = "[RESULT] $MachineId`: PASS — completed, but submodule work was PRESERVED on a rescue branch — review required, do not redispatch"
                        $HoldLock = $true
                    } elseif ($Success -and $DeliveredArtifacts.Count -gt 0) {
                        # An agent that opened and merged its own PRs leaves $PrUrl empty: the
                        # reconciled artifacts ARE the delivery, never "no code changes" (01/11, #2609 run).
                        $Delivered = @($DeliveredArtifacts | ForEach-Object {
                            if ($_.Type -eq 'pull_request') { "PR #$($_.Number) $($_.Url)" } else { "remote branch $($_.Ref)" }
                        } | Select-Object -Unique) -join ', '
                        $Body = "[RESULT] $MachineId`: PASS — delivered: $Delivered"
                    } elseif ($Success -and -not $DeliveryReconciled) {
                        # The worktree was de-registered before the report: nothing was measured,
                        # so "no code changes" would be an unmeasured claim (01/11, #2609 run).
                        $Body = "[RESULT] $MachineId`: PASS — completed; delivery NOT reconciled (worktree de-registered before the report) — read the run's own report, do not read this as 'no code changes'"
                    } elseif ($Success) {
                        $Body = "[RESULT] $MachineId`: PASS — completed (no code changes needed)"
                    } elseif ($PrUrl -or $DeliveredArtifacts.Count -gt 0) {
                        $ArtifactParts = @()
                        $ReconciledUrls = @($DeliveredArtifacts | Where-Object { $_.Type -eq 'pull_request' } | ForEach-Object { $_.Url })
                        if ($PrUrl -and $PrUrl -notin $ReconciledUrls) { $ArtifactParts += "PR $PrUrl" }
                        $ArtifactParts += @($DeliveredArtifacts | ForEach-Object {
                            if ($_.Type -eq 'pull_request') { "PR #$($_.Number) $($_.Url)" }
                            else { "remote branch $($_.Ref)@$(([string]$_.Commit).Substring(0, 8))" }
                        })
                        $ArtifactSummary = @($ArtifactParts | Select-Object -Unique) -join ', '
                        $Body = "[RESULT] $MachineId`: FAIL — run terminal en échec, mais artefacts livrés et vérifiés: $ArtifactSummary — ne pas redispatcher (#3560)"
                        $HoldLock = $true
                    } elseif ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'pull_request') {
                        # #5450: cut by an API error AFTER pushing its work — the agent opened its
                        # PR itself. "no actionable result produced" sent the coordinator
                        # redispatching a delivered run (15/12, #5431). Still never PASS.
                        $Body = "[RESULT] $MachineId`: INTERRUPTED — run classified FAILURE on an API error in the output; work pushed by this run: PR #$($InterruptedDelivery.Number) $($InterruptedDelivery.Url) ($($InterruptedDelivery.Repository)) — review it before any redispatch (#5450)"
                        $HoldLock = $true
                    } elseif ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'comment') {
                        # #5450: no PR tied to this run, but comments on the issue since the claim,
                        # by the login that posted it: what was delivered is to be read, not
                        # presumed empty.
                        $Body = "[RESULT] $MachineId`: INTERRUPTED — run classified FAILURE on an API error in the output; $($InterruptedDelivery.Count) comment(s) posted on this issue since the claim by the login that posted it (last $($InterruptedDelivery.LatestAt)) — read what was delivered before any redispatch (#5450)"
                        $HoldLock = $true
                    } elseif ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'unverified') {
                        # #5450 (review of rx#5465): a lookup error is not a proof that nothing was
                        # delivered. Never the plain "no actionable result produced", and the lock
                        # stays held: the coordinator reads the run instead of redispatching it.
                        $Body = "[RESULT] $MachineId`: INTERRUPTED — run classified FAILURE on an API error in the output; delivery could NOT be verified ($($InterruptedDelivery.Reason)) — an unreadable source is not a proof that nothing was delivered; check the run before any redispatch (#5450)"
                        $HoldLock = $true
                    } else {
                        $Body = "[RESULT] $MachineId`: FAIL — no actionable result produced"
                    }
                    }
                    # #1666 Phase A2: Recovery branch reporting.
                    # If guard fired and work landed on worker/recovery-* or worker/rescue-*, the coordinator
                    # needs the exact branch name to fetch it. Otherwise the work is silently stranded.
                    if ($script:RecoveryBranchName) {
                        $Body += "`n`n[RECOVERY_BRANCH] Detached HEAD guard fired — work is on ``$($script:RecoveryBranchName)`` (pushed to origin). Coordinator: fetch and review/merge manually. (#1666 A2)"
                    }
                    # #3944: submodule rescue branches — same contract as [RECOVERY_BRANCH] above.
                    if ($script:RescuedSubmoduleBranches.Count -gt 0) {
                        $SubmodRescueLines = @($script:RescuedSubmoduleBranches | ForEach-Object {
                            "- ``$($_.Branch)``@$(([string]$_.Commit).Substring(0, 8)) in $($_.Path)"
                        }) -join "`n"
                        $Body += "`n`n[RESCUE_BRANCH] #3944 (#1156 v2 / web1 29/09) phantom-pointer guard preserved real submodule work (pushed to submodule origin) before reverting the pointer. Coordinator: fetch and review/merge manually.`n$SubmodRescueLines"
                    }
                    # #5386 point 2: a skipped tip (Delivered / OnRemote) pushes nothing; without
                    # this line the skip exists only in the Worker log and criterion 1 of #5347
                    # cannot be measured in production. Submodule path, tip, verdict.
                    if ($script:SkippedSubmoduleTips.Count -gt 0) {
                        $SubmodSkipLines = @($script:SkippedSubmoduleTips | ForEach-Object {
                            "- ``$($_.Path)`` @ $(([string]$_.Commit).Substring(0, 8)) — $($_.Verdict)"
                        }) -join "`n"
                        $Body += "`n`n[SUBMODULE_SKIPPED] #5386 point 2 — pointe submodule déjà livrée (Delivered = contenu déjà sur origin/main ; OnRemote = déjà publiée sous une réf distante) : rien poussé, pointeur remis sur main.`n$SubmodSkipLines"
                    }
                    # #6064: count only, the names stay in the local log.
                    $Body += Get-ScratchLossNote
                    # #5386 point 3: the refusal must be visible in EVERY verdict, not only the
                    # BLOCKED one — a run can deliver a PR (or reconcile artifacts) and still
                    # leave uncommitted submodule work behind, preserved nowhere but the kept
                    # worktree. Same contract as [RECOVERY_BRANCH]/[RESCUE_BRANCH] above.
                    # Review 18/12: the appendix reads EVERY reason-tagged refusal of the run -
                    # a push refusal (#3944) recorded after a dirty submodule must not hide it.
                    if ($script:PhantomRescueRefused) {
                        $PreservedRefusals = @(Get-TaggedRefusals -Flag $script:PhantomRescueRefused)
                        if ($PreservedRefusals.Count -eq 1) {
                            $RefP = $PreservedRefusals[0]
                            $Body += "`n`n[SUBMODULE_PRESERVED] #5386 point 3 — remise-en-place REFUSED: submodule '$($RefP.Path)' carries $($RefP.Reason) ($($RefP.Detail)); worktree kept UNTOUCHED at $($RefP.WorktreePath), the uncommitted work exists NOWHERE ELSE. Coordinator: inspect before any worktree cleanup."
                        } elseif ($PreservedRefusals.Count -gt 1) {
                            $PreservedLines = @($PreservedRefusals | ForEach-Object {
                                "- submodule '$($_.Path)' carries $($_.Reason) ($($_.Detail)); worktree kept UNTOUCHED at $($_.WorktreePath), the uncommitted work exists NOWHERE ELSE. Coordinator: inspect before any worktree cleanup."
                            }) -join "`n"
                            $Body += "`n`n[SUBMODULE_PRESERVED] #5386 point 3 — remise-en-place REFUSED for $($PreservedRefusals.Count) submodules, one line each:`n$PreservedLines"
                        }
                    }
                    # A [RESULT] line closes the issue lock in check_issue_claim.py (CLOSE_MARKERS),
                    # so a "do not redispatch" verdict used to free the issue for any lane while the
                    # work sat on a branch (#4000, 02/10: web2 claimed over po-2025's rescue). Re-open
                    # it on a LATER line: the reducer applies markers top-to-bottom, last one wins.
                    # The hold goes stale after the guard's threshold (24h) like any claim.
                    # #5386 point 3: a reason-tagged refusal holds the lock even when a PR was
                    # delivered — the uncommitted submodule work awaits inspection.
                    if ($HoldLock -or $script:RecoveryBranchName -or ($script:PhantomRescueRefused -and (@(Get-TaggedRefusals -Flag $script:PhantomRescueRefused).Count -gt 0))) {
                        $Body += "`n`n[CLAIMED] $MachineId -- held: work above awaits recovery/review; do not re-take without asking $MachineId or the coordinator"
                    }
                    # Multiline [RESULT] bodies cannot cross the cmd.exe layer as --body
                    # args (newlines/markdown backticks break the command string): temp
                    # body-file, same discipline as New-PullRequest.
                    $ResultBodyFile = Join-Path $env:TEMP "worker-result-body-$PID-$($Task.issueNumber).md"
                    [System.IO.File]::WriteAllText($ResultBodyFile, $Body, [System.Text.UTF8Encoding]::new($false))
                    # #3752 F2: same no-leak guarantee as New-PullRequest.
                    try {
                        & cmd /c "gh issue comment $($Task.issueNumber) --repo jsboige/roo-extensions --body-file ""$ResultBodyFile"" 2>&1" | Out-Null
                    } finally {
                        Remove-Item $ResultBodyFile -ErrorAction SilentlyContinue
                    }
                    Write-Log "✅ [RESULT] posté sur #$($Task.issueNumber)"
                    # #1980 (c.122): symmetric release — Claim-GitHubIssue takes the lock via
                    # --add-assignee, Mark-TaskAsComplete must release it. Otherwise the
                    # assignee stays for ever and silences subsequent dispatches.
                    & cmd /c "gh issue edit $($Task.issueNumber) --repo jsboige/roo-extensions --remove-assignee jsboige 2>&1" | Out-Null
                    Write-Log "✅ Assignee retiré sur #$($Task.issueNumber) (#1980 release pair)"
                } catch {
                    Write-Log "Erreur comment GitHub: $_" "WARN"
                }
            }
        }
    }
}

# =============================================================================
# TODO #5 - Wait State Management
# =============================================================================

function Get-WaitResumeForms {
    <#
    .SYNOPSIS
    Liste UNIQUE des formes de resumeWhen que le worker sait lire (#5422).

    .DESCRIPTION
    Save-WaitState (écriture) et Test-WaitStateReady (lecture) passent toutes
    deux par Resolve-WaitResumeForm, qui ne connaît que cette liste : une forme
    ajoutée ici est reconnue aux deux bouts. Avant #5422, Test-WaitStateReady
    portait seul ses regex et Save-WaitState écrivait resumeWhen tel quel — une
    valeur en prose (github-5266, 09/12) tombait dans la branche default et
    n'était jamais prête avant le nettoyage à 7 jours.

    .OUTPUTS
    Tableau de @{ Kind = branche de Test-WaitStateReady ; Token = forme montrée
    à l'agent ; Pattern = regex appliquée à la valeur normalisée }. L'ordre fait
    foi : la première forme qui correspond gagne.
    #>
    return @(
        # `[:_]*` : la normalisation tourne « timeout_hours: 5 » en « timeout_hours:_5 ».
        @{ Kind = 'timeout';          Token = 'timeout_hours:N';   Pattern = 'timeout_hours[:_]*(\d+)' }
        @{ Kind = 'user_approval';    Token = 'user_approval';     Pattern = 'user_approval' }
        @{ Kind = 'roosync_response'; Token = 'roosync_response';  Pattern = 'roosync_response' }
        @{ Kind = 'github';           Token = 'github_decision';   Pattern = 'github_decision' }
        @{ Kind = 'github';           Token = 'github_status';     Pattern = 'github_status' }
        @{ Kind = 'github';           Token = 'github_comment';    Pattern = 'github_comment' }
        @{ Kind = 'dashboard';        Token = 'intercom_message';  Pattern = 'intercom_message' }
        @{ Kind = 'dashboard';        Token = 'dashboard_message'; Pattern = 'dashboard_message' }
    )
}

function Resolve-WaitResumeForm {
    <#
    .SYNOPSIS
    Reconnaît la forme d'une condition resumeWhen — ou ne la reconnaît pas.

    .DESCRIPTION
    Normalise la valeur (minuscules, suites de blancs et d'underscores réduites
    à un underscore) puis applique les formes de Get-WaitResumeForms dans
    l'ordre. Seul lecteur de la liste : ni Save-WaitState ni Test-WaitStateReady
    ne gardent de regex de leur côté (#5422).

    .OUTPUTS
    @{ Kind = branche de Test-WaitStateReady ; Hours = durée en heures, forme
    timeout seulement } quand la forme est reconnue ; $null sinon. Ne lève rien :
    les deux appelants tiennent leur état dans un try/catch.
    #>
    param([string]$ResumeWhen)

    $Normalized = $ResumeWhen.ToLower() -replace '[_\s]+', '_'
    foreach ($Form in (Get-WaitResumeForms)) {
        if ($Normalized -notmatch $Form.Pattern) { continue }
        if ($Form.Kind -eq 'timeout') {
            # Une durée que le worker ne peut pas comparer n'est pas une forme lisible.
            $Hours = 0
            if (-not [int]::TryParse($Matches[1], [ref]$Hours)) { continue }
            return @{ Kind = $Form.Kind; Hours = $Hours }
        }
        return @{ Kind = $Form.Kind }
    }
    return $null
}

function Save-WaitState {
    <#
    .SYNOPSIS
    Sauvegarde l'état d'une tâche en attente pour reprise ultérieure

    .DESCRIPTION
    Crée un fichier JSON contenant l'état complet de la tâche :
    - Condition d'attente (waitFor, resumeWhen)
    - Contexte d'exécution (mode, model, iteration)
    - Output partiel pour reprise
    #>
    param(
        [string]$TaskId,
        [hashtable]$WaitState
    )

    try {
        # Créer répertoire si inexistant
        $WaitStatesDir = Join-Path $RepoRoot ".claude\scheduler\wait-states"
        if (-not (Test-Path $WaitStatesDir)) {
            New-Item -ItemType Directory -Path $WaitStatesDir -Force | Out-Null
            Write-Log "Répertoire wait-states créé"
        }

        # #5422 : Test-WaitStateReady ne lit que les formes de Get-WaitResumeForms.
        # Toute autre valeur — prose, ou « Non spécifié » quand le bloc de statut
        # n'a pas de RESUME_WHEN — n'était jamais prête avant le nettoyage à 7 j.
        # Forme illisible : on écrit un timeout borné et on garde le texte
        # d'origine dans reason.
        $ResumeWhen = $WaitState.resumeWhen
        $Reason = $WaitState.reason
        if (-not (Resolve-WaitResumeForm -ResumeWhen $ResumeWhen)) {
            $OriginalResumeWhen = [string]$ResumeWhen
            $ResumeWhen = 'timeout_hours:6'
            $Note = "resumeWhen d'origine, illisible pour le worker et remplacé par $ResumeWhen : $OriginalResumeWhen"
            $Reason = if ($Reason) { "$Reason | $Note" } else { $Note }
            $AcceptedForms = (Get-WaitResumeForms | ForEach-Object { $_.Token }) -join ', '
            Write-Log ("⚠️ resumeWhen illisible pour '{0}' : {1} → {2} (formes acceptées : {3})" -f $TaskId, $OriginalResumeWhen, $ResumeWhen, $AcceptedForms) "WARN"
        }

        # Construire objet d'état complet
        $StateObject = @{
            taskId = $TaskId
            timestamp = (Get-Date).ToUniversalTime().ToString("o")
            reason = $Reason
            waitFor = $WaitState.waitFor
            resumeWhen = $ResumeWhen
            context = @{
                mode = $WaitState.mode
                model = $WaitState.model
                iteration = $WaitState.iteration
                outputSnippet = $WaitState.context  # Dernières lignes de sortie
            }
        }

        # Sauvegarder en JSON UTF-8 sans BOM
        $StateFile = Join-Path $WaitStatesDir "$TaskId.json"
        $JsonText = $StateObject | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText($StateFile, $JsonText, [System.Text.UTF8Encoding]::new($false))

        Write-Log "✅ Wait state sauvegardé: $StateFile"
        Write-Log "  → Attend: $($WaitState.waitFor)"
        Write-Log "  → Reprendra: $ResumeWhen"
    }
    catch {
        Write-Log "Erreur sauvegarde wait state: $_" "ERROR"
    }
}

function Get-WaitStateIssueNumber {
    <#
    .SYNOPSIS
    Extrait le numéro d'issue porté par un TaskId de wait-state.
    #>
    param([string]$TaskId)
    if ($TaskId -match 'github-(\d+)') { return [int]$Matches[1] }
    if ($TaskId -match 'issue-(\d+)')  { return [int]$Matches[1] }
    return $null
}

function ConvertTo-ClaimGuardBlocked {
    <#
    .SYNOPSIS
    Traduit le code de sortie de check_issue_claim.py en verdict de reprise.
    .DESCRIPTION
    Fail-closed : SEUL l'exit 0 autorise une reprise. 1 = claim étranger actif
    ou issue fermée, 2 = état de claim illisible, 3 = ambiguïté de dépôt — aucun
    n'est un feu vert (#4953).
    #>
    param([int]$ExitCode)
    return ($ExitCode -ne 0)
}

function Test-IssueClaimBlocksResume {
    <#
    .SYNOPSIS
    $true quand l'issue du wait-state n'est PAS claire pour ce siège.

    .DESCRIPTION
    La reprise passait avant toute vérification de claim : un wait-state sur une
    issue tenue par une AUTRE lane reprenait quand même (#4953). check_issue_claim.py
    est l'autorité de claim (ADR 017) ; seul l'exit 0 dégage. Un TaskId sans issue
    (maintenance, dashboard) n'est pas concerné.
    #>
    param([string]$TaskId)

    $IssueNumber = Get-WaitStateIssueNumber -TaskId $TaskId
    if (-not $IssueNumber) { return $false }

    $ClaimScript = Join-Path $RepoRoot "scripts\github\check_issue_claim.py"
    if (-not (Test-Path $ClaimScript)) {
        Write-Log "Guard claim: $ClaimScript introuvable — reprise bloquée (fail-closed)" "WARN"
        return $true
    }

    $PythonCmd = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $PythonCmd) {
        Write-Log "Guard claim: python introuvable — reprise bloquée (fail-closed)" "WARN"
        return $true
    }

    try {
        # $ErrorActionPreference vaut "Stop" au niveau du script (L69) : sous cette
        # preference, une commande native qui ecrit sur stderr est fusionnee par 2>&1
        # en une NativeCommandError TERMINANTE, MEME quand le garde a repondu exit 0
        # -- le catch rendait alors "bloque" un claim pourtant clair (#4955, revue
        # ai-01). Continue le temps de l'appel, Stop restaure en finally.
        $PrevPref = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $Output = & $PythonCmd.Source $ClaimScript $IssueNumber --repo jsboige/roo-extensions --agent $script:ClaimLane 2>&1
            $ExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $PrevPref
        }
        if (ConvertTo-ClaimGuardBlocked -ExitCode $ExitCode) {
            $Detail = (@($Output) | ForEach-Object { [string]$_ } | Where-Object { $_ -match '^BLOCKED' } | Select-Object -First 1)
            if (-not $Detail) { $Detail = (@($Output) | Where-Object { $_ } | Select-Object -First 1) }
            Write-Log "Guard claim: issue #$IssueNumber non claire (exit $ExitCode) — reprise sautée : $Detail" "WARN"
            return $true
        }
        Write-Log "Guard claim: issue #$IssueNumber claire pour $script:ClaimLane (exit 0)"
        return $false
    }
    catch {
        Write-Log "Guard claim: erreur d'exécution (fail-closed) : $_" "WARN"
        return $true
    }
}

function Test-WaitStateReady {
    <#
    .SYNOPSIS
    Vérifie si une tâche en attente peut reprendre

    .DESCRIPTION
    Lit le fichier wait state et vérifie si la condition resumeWhen est remplie.
    Retourne l'état si prêt, $null sinon. Un signal prêt est ensuite soumis au
    garde de claim : une issue tenue par une autre lane ne reprend pas (#4953).

    .OUTPUTS
    Hashtable avec l'état complet si ready, $null sinon
    #>
    param([string]$TaskId)

    $StateFile = Join-Path $RepoRoot ".claude\scheduler\wait-states\$TaskId.json"

    if (-not (Test-Path $StateFile)) {
        return $null
    }

    try {
        $State = Get-Content $StateFile -Raw | ConvertFrom-Json

        Write-Log "Wait state trouvé pour tâche: $TaskId"
        Write-Log "  → Attend: $($State.waitFor)"
        Write-Log "  → Reprendra: $($State.resumeWhen)"

        # --- Stale wait-state auto-cleanup ---
        # Auto-remove wait states older than 7 days or for CLOSED issues
        $StaleThresholdDays = 7
        $WaitAge = (Get-Date) - [datetime]$State.timestamp
        if ($WaitAge.TotalDays -gt $StaleThresholdDays) {
            Write-Log "🗑️ Wait state PÉRIMÉ (age: $([math]::Round($WaitAge.TotalDays))j > ${StaleThresholdDays}j) → suppression automatique" "WARN"
            Remove-WaitState -TaskId $TaskId
            return $null
        }

        # Auto-remove wait states for CLOSED GitHub issues
        if ($TaskId -match "github-(\d+)") {
            $IssueNum = $Matches[1]
            try {
                # Lot 8 (#4150) : lecture REST via module — state en MAJUSCULES
                # (OPEN/CLOSED), parité directe avec l'ancien --json state.
                $issueDetailResult = Get-IssueDetail -Repo 'jsboige/roo-extensions' -Number ([int]$IssueNum)
                if ($issueDetailResult.Ok -and $issueDetailResult.Item.state -eq "CLOSED") {
                    Write-Log "🗑️ Wait state pour issue FERMÉE (#$IssueNum) → suppression automatique" "WARN"
                    Remove-WaitState -TaskId $TaskId
                    return $null
                }
            } catch {
                Write-Log "  Impossible de vérifier l'état de l'issue #$IssueNum" "WARN"
            }
        }

        # Vérifier condition resumeWhen — par la liste UNIQUE de formes (#5422).
        # Une valeur sans forme reconnue a été écrite avant #5422 (ou à la main)
        # et garde le comportement d'origine : jamais prête, nettoyée à 7 jours.
        $Form = Resolve-WaitResumeForm -ResumeWhen $State.resumeWhen
        $Kind = if ($Form) { $Form.Kind } else { 'unknown' }
        $Ready = $false

        switch ($Kind) {
            'timeout' {
                $TimeoutHours = $Form.Hours
                Write-Log "  Vérification timeout ($TimeoutHours heures)..."
                if ($WaitAge.TotalHours -ge $TimeoutHours) {
                    Write-Log "  Timeout expiré ($([math]::Round($WaitAge.TotalHours))h >= ${TimeoutHours}h) - signal de reprise candidate (un timeout ne vaut pas autorisation)"
                    $Ready = $true
                    break
                } else {
                    Write-Log "  ⏳ Timeout pas encore atteint ($([math]::Round($WaitAge.TotalHours,1))h / ${TimeoutHours}h)"
                }
            }
            'user_approval' {
                Write-Log "  Vérification user approval (Dashboard + GitHub)..."
                if (Test-UserApproval -TaskId $TaskId -WaitState $State) {
                    Write-Log "  Forme d'approbation détectée (heuristique) - signal de reprise candidate (à confirmer, un commentaire ne vaut pas autorisation)"
                    $Ready = $true
                    break
                }
            }
            'roosync_response' {
                Write-Log "  Vérification RooSync response (inbox)..."
                if (Test-RooSyncResponse -TaskId $TaskId -WaitState $State) {
                    Write-Log "  RooSync response détectée - signal de reprise candidate (à confirmer)"
                    $Ready = $true
                    break
                }
            }
            'github' {
                Write-Log "  Vérification GitHub decision/comment (issue status)..."
                if (Test-GitHubDecision -TaskId $TaskId -WaitState $State) {
                    Write-Log "  GitHub decision/comment détectée - signal de reprise candidate (à confirmer, un commentaire ne vaut pas autorisation)"
                    $Ready = $true
                    break
                }
            }
            'dashboard' {
                Write-Log "  Vérification Dashboard message..."
                if (Test-DashboardMessage -TaskId $TaskId -WaitState $State) {
                    Write-Log "  Dashboard message détecté - signal de reprise candidate (à confirmer)"
                    $Ready = $true
                    break
                }
            }
            default {
                Write-Log "⚠️ Condition resumeWhen inconnue: $($State.resumeWhen)" "WARN"
            }
        }

        if ($Ready) {
            # #4953 : une reprise ne passe pas avant le claim de l'issue. Un claim
            # étranger actif (exit 1) ou un instrument muet (exit 2/3) ne relance
            # pas : le wait-state est conservé et le worker pioche une autre tâche.
            if (Test-IssueClaimBlocksResume -TaskId $TaskId) {
                Write-Log "⏸️ Reprise SAUTÉE : issue de '$TaskId' non claire pour ce siège — wait-state conservé, sélection normale"
                return $null
            }
            return $State
        }

        Write-Log "⏸️ Condition pas encore remplie - skip pour cette exécution"
        return $null
    }
    catch {
        Write-Log "Erreur lecture wait state: $_" "WARN"
        return $null
    }
}

function Test-UserApproval {
    <#
    .SYNOPSIS
    Vérifie si user approval détectée (Dashboard workspace + GitHub comments)
    #>
    param([string]$TaskId, $WaitState)

    # Note: Cette fonction vérifie les commentaires GitHub pour user approval
    # Le dashboard workspace est utilisé pour la coordination mais les approvals
    # se font généralement via GitHub issues/comments

    try {
        # Vérifier les commentaires GitHub récents sur l'issue associée
        $IssueNumber = if ($TaskId -match 'issue-(\d+)') { $Matches[1] } else { $null }

        if ($IssueNumber) {
            # Lot 8 (#4150) : lecture REST via module — tous les bodies.
            $commentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number ([int]$IssueNumber)
            if ($commentsResult.Ok) {
                $ApprovalPatterns = @(
                    '\[APPROVE\]', '\[APPROVED\]', '\[OK\]', '\[GO\]',
                    'approved', 'go ahead', 'proceed', 'continue'
                )

                foreach ($Comment in @($commentsResult.Items | ForEach-Object { [string]$_.body })) {
                    foreach ($Pattern in $ApprovalPatterns) {
                        if ($Comment -match $Pattern) {
                            return $true
                        }
                    }
                }
            }
        }

        return $false
    }
    catch {
        Write-Log "Erreur Test-UserApproval: $_" "WARN"
        return $false
    }
}

function Test-RooSyncResponse {
    <#
    .SYNOPSIS
    Vérifie si réponse RooSync détectée dans inbox
    #>
    param([string]$TaskId, $WaitState)

    try {
        $SavedTimestamp = ConvertTo-UtcDateTime $WaitState.timestamp
        if ($null -eq $SavedTimestamp) { return $false }
        $MachineId = $env:COMPUTERNAME.ToLower()

        # B14 (#4131) : même aiguillage que Get-RooSyncTask — PG d'abord
        # (exit 0 = PG fait foi, même vide), chemin fichiers seulement si le
        # canal n'est pas en lecture PG. Même prédicat sur les deux sources.
        $Messages = $null
        $PgResult = Get-RooSyncInboxMessages -MachineId $MachineId
        if ($null -ne $PgResult) {
            $Messages = @($PgResult.messages | Where-Object { $null -ne $_ })
        }

        if ($null -eq $Messages) {
            $SharedPath = $env:ROOSYNC_SHARED_PATH
            if (-not $SharedPath) { return $false }

            $InboxPath = Join-Path $SharedPath "messages\inbox"
            if (-not (Test-Path $InboxPath)) { return $false }

            # Lire messages inbox pour cette machine
            $Messages = Get-ChildItem $InboxPath -Filter "*.json" | ForEach-Object {
                try { Get-Content $_.FullName -Raw | ConvertFrom-Json } catch { $null }
            } | Where-Object { $_ -ne $null }
        }

        # Chercher réponses après le timestamp
        foreach ($Message in $Messages) {
            if (($Message.to -eq $MachineId -or $Message.to -eq "all") -and
                $Message.status -eq "unread") {
                $MessageTimestamp = ConvertTo-UtcDateTime $Message.timestamp
                if ($null -ne $MessageTimestamp -and $MessageTimestamp -gt $SavedTimestamp) {
                    # Vérifier si le message concerne cette tâche
                    if ($Message.subject -match $TaskId -or $Message.body -match $TaskId) {
                        return $true
                    }
                }
            }
        }

        return $false
    }
    catch {
        Write-Log "Erreur Test-RooSyncResponse: $_" "WARN"
        return $false
    }
}

function Test-GitHubDecision {
    <#
    .SYNOPSIS
    Vérifie si décision GitHub détectée (issue status change)
    #>
    param([string]$TaskId, $WaitState)

    # Extraire issue number du TaskId ou du waitFor.
    # 3e branche (#4953) : le worker nomme lui-meme ses wait-states "github-N"
    # (id = "github-$($Issue.number)") et Save-WaitState garde ce nom. Un waitFor
    # libre sans "#" ne résolvait rien : "Pas d'issue number", donc jamais prêt
    # (mesure po-204 : github-4736 et github-4731, 3 passages). Les deux branches
    # historiques restent en tête : un wait-state qui résolvait déjà un numéro
    # résout le MÊME (un waitFor qui cite "#M" désigne toujours M).
    #
    # #5301 — un "#N" QUALIFIÉ n'est pas une issue de ce dépôt : `#(\d+)` prenait
    # le premier "#chiffres" du texte, donc « fusion de ms#2139 … » résolvait
    # roo-extensions#2139 (fermée en mai) à la place du 5278 porté par le TaskId,
    # et chaque run reprenait sur un signal faux. La frontière négative exclut
    # `ms#2139`, `rx#5273`, `repo#N` ; un `#N` nu (précédé d'espace, de début de
    # chaîne ou de ponctuation) matche comme avant, et la résolution retombe
    # sinon sur le numéro du TaskId (branche #4953). Le numéro retenu et sa
    # source sont journalisés : un réveil faux est lisible dans le log.
    $IssueNumber = $null
    $IssueSource = $null
    if ($TaskId -match '#(\d+)') { $IssueNumber = $Matches[1]; $IssueSource = 'TaskId' }
    elseif ($WaitState.waitFor -match '(?<![A-Za-z0-9])#(\d+)') { $IssueNumber = $Matches[1]; $IssueSource = 'waitFor' }
    else {
        $IssueNumber = Get-WaitStateIssueNumber -TaskId $TaskId
        if ($IssueNumber) { $IssueSource = 'TaskId (github-N)' }
    }

    if (-not $IssueNumber) {
        Write-Log "  Pas d'issue number trouvée dans TaskId ou waitFor"
        return $false
    }
    Write-Log "  Issue de décision : #$IssueNumber (source: $IssueSource)"

    try {
        # Vérifier si gh CLI disponible
        $GhPath = Get-Command gh -ErrorAction SilentlyContinue
        if (-not $GhPath) {
            Write-Log "  gh CLI non disponible" "WARN"
            return $false
        }

        # Lot 8 (#4150) : lectures REST via module — l'ancien `--json state,comments`
        # en un appel GraphQL devient deux appels REST (détail + commentaires) ;
        # budget core, jamais consommé en pratique par les cycles.
        $issueDetailResult = Get-IssueDetail -Repo 'jsboige/roo-extensions' -Number ([int]$IssueNumber)
        if (-not $issueDetailResult.Ok) {
            Write-Log "  Erreur lecture issue #$IssueNumber : $($issueDetailResult.Error)" "WARN"
            return $false
        }
        $issueCommentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number ([int]$IssueNumber)
        if (-not $issueCommentsResult.Ok) {
            Write-Log "  Erreur lecture commentaires #$IssueNumber : $($issueCommentsResult.Error)" "WARN"
            return $false
        }

        $Issue = $issueDetailResult.Item
        $IssueComments = @($issueCommentsResult.Items)
        $SavedTimestamp = ConvertTo-UtcDateTime $WaitState.timestamp
        if ($null -eq $SavedTimestamp) { return $false }

        # Vérifier si issue fermée après le timestamp
        if ($Issue.state -eq "CLOSED") {
            Write-Log "  Issue #$IssueNumber est fermée - signal de reprise candidate (une fermeture d'issue ne vaut pas autorisation)"
            return $true
        }

        # Vérifier commentaires récents avec approval
        # #4980 : motifs ANCRÉS sur une frontière de mot. Sans `\b`, "ok"
        # matchait "token"/"hook"/"book", "done" matchait le [DONE] de
        # N'IMPORTE quelle lane, "tested" matchait "untested" — donc presque
        # tout commentaire postérieur au wait-state rendait le wait-state
        # prêt (reprise sur du bruit). Les formes fléchies sont conservées
        # (`approve\w*` matche "approved") pour ne perdre aucun signal vrai.
        $ApprovalPatterns = @(
            '\bapprove\w*',      # approve, approved, approves
            '\bgo ahead\b',
            '\bproceed\w*',      # proceed, proceeded, proceeds
            '\bcontinue\b',       # MOT ENTIER : "continueront" (incident #3442)
                                  # ne matche plus ; "je continue" matche
            '\bdone\b',
            '\bconfirmed\b',
            '\bvalidated\b',
            '\btested\b',        # "untested" ne matche plus
            '\bok\b',            # "token"/"hook" ne matchent plus
            '\blgtm\b'
        )
        # #4980 : un marqueur de lane du WORKER lui-même n'est pas un signal de
        # reprise — le worker poste ses propres [DONE]/[CLAIMED]/[RESULT], et
        # sa propre trace le réveillait.
        $OwnLane = ''
        if ($env:COMPUTERNAME) { $OwnLane = $env:COMPUTERNAME.ToLower() }
        $OwnLaneRegex = $null
        if ($OwnLane) {
            $OwnLaneRegex = '(?i)\[(?:DONE|CLAIMED|RESULT)\]\s+' + [regex]::Escape($OwnLane) + '(?::[A-Za-z0-9._-]+)?(?![A-Za-z0-9])'
        }
        foreach ($Comment in $IssueComments) {
            $CommentTimestamp = ConvertTo-UtcDateTime $Comment.createdAt
            if ($null -ne $CommentTimestamp -and $CommentTimestamp -gt $SavedTimestamp) {
                $Body = [string]$Comment.body
                if ($OwnLaneRegex -and ($Body -match $OwnLaneRegex)) {
                    Write-Log "  Commentaire au marqueur de lane du worker ($OwnLane) — pas un signal de reprise"
                    continue
                }
                foreach ($Pattern in $ApprovalPatterns) {
                    if ($Body -match $Pattern) {
                        Write-Log "  Commentaire correspondant à un motif d'approbation (heuristique): $($Body.Substring(0, [Math]::Min(50, $Body.Length)))"
                        return $true
                    }
                }
            }
        }

        return $false
    }
    catch {
        Write-Log "Erreur Test-GitHubDecision: $_" "WARN"
        return $false
    }
}

function Test-DashboardMessage {
    <#
    .SYNOPSIS
    Vérifie si message dashboard workspace détecté après timestamp
    #>
    param([string]$TaskId, $WaitState)

    # Note: Pour l'instant, cette fonction retourne false car le dashboard
    # est principalement utilisé pour les rapports, pas pour les signaux de reprise
    # Les signaux de reprise se font via GitHub issues/comments ou RooSync inbox
    return $false
}

# =============================================================================
# Phase 2 - Wait State Resume Logic (#461)
# =============================================================================

function Get-PendingWaitStates {
    <#
    .SYNOPSIS
    Scanne les wait states en attente et retourne ceux qui sont prêts à reprendre.

    .DESCRIPTION
    Parcourt le répertoire wait-states/, vérifie chaque fichier JSON,
    et teste la condition resumeWhen. Retourne le premier prêt (par ancienneté).

    .OUTPUTS
    Hashtable avec { taskId, state } si un wait state est prêt, $null sinon.
    #>
    $WaitStatesDir = Join-Path $RepoRoot ".claude\scheduler\wait-states"

    if (-not (Test-Path $WaitStatesDir)) { return $null }

    $WaitFiles = Get-ChildItem $WaitStatesDir -Filter "*.json" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime  # Plus ancien en premier

    if ($WaitFiles.Count -eq 0) { return $null }

    Write-Log "Vérification de $($WaitFiles.Count) wait state(s) en attente..."

    foreach ($File in $WaitFiles) {
        $TaskId = $File.BaseName
        $State = Test-WaitStateReady -TaskId $TaskId

        if ($State) {
            Write-Log "  Signal de reprise candidate: $TaskId (condition: $($State.resumeWhen))"
            return @{
                taskId = $TaskId
                state = $State
            }
        }
    }

    Write-Log "Aucun wait state prêt à reprendre"
    return $null
}

function Remove-WaitState {
    <#
    .SYNOPSIS
    Supprime le fichier wait state après reprise réussie.
    #>
    param([string]$TaskId)

    $StateFile = Join-Path $RepoRoot ".claude\scheduler\wait-states\$TaskId.json"

    if (Test-Path $StateFile) {
        try {
            Remove-Item $StateFile -Force
            Write-Log "🗑️ Wait state nettoyé: $TaskId"
        }
        catch {
            Write-Log "Erreur suppression wait state: $_" "WARN"
        }
    }
}

function Build-ResumePrompt {
    <#
    .SYNOPSIS
    Construit un prompt enrichi pour reprendre une tâche en attente.

    .DESCRIPTION
    Inclut le contexte précédent, la raison de l'attente,
    et les informations disponibles pour la reprise.

    .OUTPUTS
    String prompt enrichi pour Claude
    #>
    param(
        $WaitState,
        [string]$OriginalPrompt = ""
    )

    $ResumePrompt = @"
=== REPRISE DE TÂCHE EN ATTENTE ===

Cette tâche a été mise en pause précédemment.

**Raison de la pause :** $($WaitState.reason)
**En attente de :** $($WaitState.waitFor)
**Condition d'attente (resumeWhen) :** $($WaitState.resumeWhen)
**Iteration précédente :** $($WaitState.context.iteration)
**Mode précédent :** $($WaitState.context.mode)
**Modèle précédent :** $($WaitState.context.model)

**Contexte de l'exécution précédente (dernières lignes) :**
```
$($WaitState.context.outputSnippet)
```

=== INSTRUCTIONS ===
Le passage en reprise a été déclenché par un signal heuristique (condition d'attente $($WaitState.resumeWhen)). Ce signal ne constitue pas une approbation humaine : un commentaire, un message de dashboard, une réponse RooSync, la fermeture d'une issue ou l'expiration d'un timeout ne valent pas autorisation. Les actions encore soumises à accord humain restent EN ATTENTE et ne doivent pas être exécutées tant qu'une approbation explicite n'a pas été obtenue sur le canal prévu.

Le signal décrit ci-dessus est le déclencheur du réexamen de l'attente, pas la preuve que la condition est remplie. Réexamine l'attente avant d'agir : si la reprise dépend d'une décision humaine, vérifie que l'approbation a réellement eu lieu ; sinon, reprends la tâche en laissant sous accord les actions qui le restent.
$(if ($OriginalPrompt) { "Tâche originale : $OriginalPrompt" })

Reprends la tâche en tenant compte du contexte ci-dessus et en préservant les parties de la tâche encore soumises à accord.
"@

    return $ResumePrompt
}

# =============================================================================
# Mode Selection
# =============================================================================

function Determine-Mode {
    param($Task)

    # Si mode spécifié en paramètre, utiliser celui-là
    if ($Mode) {
        Write-Log "Mode spécifié explicitement: $Mode"
        return $Mode
    }

    # Sinon, utiliser mode suggéré par la tâche
    if ($Task.suggestedMode) {
        Write-Log "Mode suggéré par tâche: $($Task.suggestedMode)"
        return $Task.suggestedMode
    }

    # Par défaut, sync-simple
    Write-Log "Aucun mode spécifié, utilisation par défaut: sync-simple"
    return "sync-simple"
}

function Determine-Model {
    <#
    .SYNOPSIS
    Determines which Claude model to use based on Project #67 field, then script param, then default.

    .DESCRIPTION
    Priority chain:
    1. Project field "Model" (deterministic, set by coordinator in GitHub Project #67)
    2. Script parameter -Model (fallback, e.g. from Task Scheduler)
    3. Label-based heuristic (haiku for simple/doc tasks, sonnet otherwise)
    4. Default: "sonnet" (conservative, avoids silent degradation)

    ESCALATION MECHANISM (#1027):
    - Baseline: Haiku (git pull, simple tasks) or Sonnet (complex tasks)
    - Auto-escalade: Sonnet (via Get-EscalatedModel on retry)
    - MinimumModel guard: Sonnet (harness too large for Haiku, see #747)

    Note: Claude Code does NOT have "modes" like Roo. It uses models (haiku/sonnet/opus)
    and sub-agents (Agent tool). The mode config model is intentionally NOT in this chain.
    #>
    param($Task)

    # Priority 1: Project field "Model" (deterministic, highest priority)
    if ($Task.projectFields -and $Task.projectFields.Model) {
        $ProjectModel = $Task.projectFields.Model.ToLower()
        Write-Log "Modele determine par champ Project: $ProjectModel"
        return $ProjectModel
    }

    # Priority 2: Script parameter -Model (fallback)
    if ($Model) {
        Write-Log "Modele determine par parametre script: $Model"
        return $Model
    }

    # Priority 3: Label-based heuristic (coordinator dispatch #2236 Sprint 4)
    $HaikuLabels = @("roo-schedulable", "simple", "docs", "audit")
    if ($Task.labels) {
        $LabelMatch = $Task.labels | Where-Object { $HaikuLabels -contains $_ }
        if ($LabelMatch) {
            Write-Log "Modele determine par label(s): $($LabelMatch -join ', ') -> haiku"
            return "haiku"
        }
    }

    # Priority 4: Default sonnet (conservative, avoids silent degradation)
    Write-Log "Modele par defaut: sonnet (no label match)"
    return "sonnet"
}

function Get-DeadlineUrgency {
    <#
    .SYNOPSIS
    Calculates urgency level from the Deadline Project field.

    .DESCRIPTION
    Returns urgency level that determines iteration count:
    - "urgent" (<6h): Max effort, do everything now
    - "normal" (6-48h): Use configured iterations
    - "relaxed" (>48h or no deadline): Spread across sessions (1-2 iter)
    #>
    param($Task)

    if (-not $Task.projectFields -or -not $Task.projectFields.Deadline) {
        return "relaxed"
    }

    try {
        $DeadlineDate = ConvertTo-UtcDateTime $Task.projectFields.Deadline
        if ($null -eq $DeadlineDate) {
            Write-Log "  Erreur parsing deadline '$($Task.projectFields.Deadline)'" "WARN"
            return "relaxed"
        }
        $TimeLeft = $DeadlineDate - (Get-Date).ToUniversalTime()

        if ($TimeLeft.TotalHours -lt 0) {
            Write-Log "  Deadline DEPASSEE de $([Math]::Abs([Math]::Round($TimeLeft.TotalHours, 1)))h !" "WARN"
            return "urgent"
        }
        elseif ($TimeLeft.TotalHours -lt 6) {
            Write-Log "  Deadline dans $([Math]::Round($TimeLeft.TotalHours, 1))h -> URGENT"
            return "urgent"
        }
        elseif ($TimeLeft.TotalHours -lt 48) {
            Write-Log "  Deadline dans $([Math]::Round($TimeLeft.TotalHours, 1))h -> normal"
            return "normal"
        }
        else {
            Write-Log "  Deadline dans $([Math]::Round($TimeLeft.TotalHours / 24, 1))j -> relaxed"
            return "relaxed"
        }
    }
    catch {
        Write-Log "  Erreur parsing deadline '$($Task.projectFields.Deadline)': $_" "WARN"
        return "relaxed"
    }
}

function Get-AdjustedIterations {
    <#
    .SYNOPSIS
    Adjusts iteration count based on urgency level and mode config.

    .DESCRIPTION
    - urgent: At least 10 iterations (max effort in this session)
    - normal: Use mode config maxIterations (or script param)
    - relaxed: Cap at 2 iterations (spread work across scheduler ticks)
    #>
    param(
        [string]$Urgency,
        [int]$BaseIterations,
        [string]$ModeId,
        [string]$TaskSource = $null
    )

    # Iterations: explicit param > worker default
    $Iterations = if ($BaseIterations -gt 0) { $BaseIterations } else { $WorkerDefaultIterations }

    # #1980 (c.121): maintenance / fallback tasks are idempotent (build OK / tests OK).
    # "relaxed" was meant to spread work across scheduler ticks, but a maintenance run
    # has nothing to spread — running it twice doubles the CI cost with zero new output.
    # Force 1 iteration for source=fallback, regardless of urgency decision.
    if ($TaskSource -eq "fallback") {
        Write-Log "Iterations: 1 (fallback maintenance, force 1 — #1980 c.121)"
        return 1
    }

    $AdjustedIterations = switch ($Urgency) {
        "urgent"  { [Math]::Max($Iterations, 10) }   # Max effort
        "normal"  { $Iterations }                      # As configured
        "relaxed" { [Math]::Min($Iterations, 2) }     # Spread across sessions
        default   { $Iterations }
    }

    Write-Log "Iterations: $AdjustedIterations (urgence=$Urgency, base=$Iterations, config=$ConfigIterations)"
    return $AdjustedIterations
}

function Get-TaskIssueNumber {
    <#
    .SYNOPSIS
    The issue number of a task: its id first (`github-<N>`, `issue-<N>`), its subject only without one.

    .DESCRIPTION
    #6069: the one place that computes it. The branch was named after the subject - an
    issue title, which never holds its own number and may cite another - while the resume
    looked for the number of the id: no interrupted GitHub task was ever found again.
    #>
    param([string]$TaskId, [string]$Subject)

    if ($TaskId -match '(?:issue|github)-(\d+)') { return $Matches[1] }
    if ($Subject -match '#(\d+)') { return $Matches[1] }
    return $null
}

function Get-LocalOnlyCommitCount {
    <#
    .SYNOPSIS
    Counts the commits of a checkout that no remote branch holds; -1 when git cannot say.

    .DESCRIPTION
    -AllBranches is for a submodule of a linked worktree: its store lives and dies with
    the worktree, branches included. The parent's branches outlive it: HEAD is enough.
    -ExceptAutoCommits leaves out the worker's own safety commits (#2834), the ones
    Test-OnlyAutoCommits recognizes.
    #>
    param([string]$RepoPath, [switch]$AllBranches, [switch]$ExceptAutoCommits)

    $Tips = if ($AllBranches) { '--branches HEAD' } else { 'HEAD' }
    $Filter = if ($ExceptAutoCommits) { '--invert-grep "--grep=Auto-commit uncommitted worker changes" ' } else { '' }
    $Count = @(& cmd /c "git -C ""$RepoPath"" rev-list --count $Filter$Tips --not --remotes 2>&1") |
        Where-Object { "$_" -match '^\d+$' } | Select-Object -First 1
    if ($LASTEXITCODE -ne 0 -or $null -eq $Count) { return -1 }
    return [int]"$Count"
}

function Find-ExistingWorktree {
    <#
    .SYNOPSIS
    Cherche un worktree existant du run précédent pour reprise

    .DESCRIPTION
    Scanne le répertoire .claude/worktrees/ pour trouver des worktrees orphelins
    du run précédent. Si trouvé, évalue l'état (git status, log) et décide si on peut reprendre.

    .OUTPUTS
    Hashtable avec { worktreePath, state, branch, hasChanges } si un worktree reprise possible, $null sinon.
    #>
    param([string]$TaskId, [string]$Subject)

    $WorktreeDir = Join-Path $RepoRoot ".claude\worktrees"
    if (-not (Test-Path $WorktreeDir)) { return $null }

    $Machine = $env:COMPUTERNAME.ToLower()

    # Chercher les worktrees correspondants à cette machine
    $IssueNum = Get-TaskIssueNumber -TaskId $TaskId -Subject $Subject
    $WorktreePattern = if ($IssueNum) { "wt-$IssueNum-$Machine-*" } else { "wt-worker-$Machine-*" }

    $CandidateDirs = Get-ChildItem $WorktreeDir -Filter "$WorktreePattern" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending

    if ($CandidateDirs.Count -eq 0) { return $null }

    Write-Log "Vérification de $($CandidateDirs.Count) worktree(s) existant(s) pour reprise..."

    foreach ($Dir in $CandidateDirs) {
        $WorktreePath = ConvertTo-SpawnCwd $Dir.FullName   # #3345 D1: uppercase drive

        # Vérifier que c'est bien un worktree git valide
        $GitDir = Join-Path $WorktreePath ".git"
        if (-not (Test-Path $GitDir)) { continue }

        try {
            # Évaluer l'état du worktree
            $PrevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"

            # Récupérer le nom de la branche
            $Branch = (& cmd /c "git -C ""$WorktreePath"" branch --show-current 2>&1") | Select-Object -First 1
            if ($LASTEXITCODE -ne 0) {
                $ErrorActionPreference = $PrevPref
                continue
            }
            $Branch = "$Branch".Trim()

            # Vérifier s'il y a des changements
            $StatusOutput = & cmd /c "git -C ""$WorktreePath"" status --porcelain 2>&1"
            $HasChanges = $StatusOutput -and "$StatusOutput".Trim().Length -gt 0

            # #5708: an unfinished commit makes a clean status resumable too. Without
            # this, the next run removes the branch it was asked to continue.
            $UnfinishedCommit = @((& cmd /c "git -C ""$WorktreePath"" log -1 --format=%s 2>&1") |
                Where-Object { $_ -is [string] -and $_ -match '\[UNFINISHED\]' }).Count -gt 0
            $HasChanges = $HasChanges -or $UnfinishedCommit

            # Récupérer les derniers commits
            $LogOutput = & cmd /c "git -C ""$WorktreePath"" log --oneline -3 2>&1"

            $ErrorActionPreference = $PrevPref

            # Log les détails
            Write-Log "Worktree existant trouvé: $WorktreePath"
            Write-Log "  → Branch: $Branch"
            Write-Log "  → Changements: $(if ($HasChanges) { 'OUI' } else { 'NON' })"
            Write-Log "  → Derniers commits:"
            $LogOutput -split "`n" | ForEach-Object { Write-Log "    $_" "GIT" }

            # Guard #3597: never resume a worktree whose branch is already
            # contained in origin/main — that branch was delivered (merged) by a
            # prior run, and resuming on it re-opens PRs from an already-merged
            # branch (specimen #3594: same-day branch reuse, PR with zero bytes
            # of contribution). Treat the candidate as spent and keep looking;
            # when no candidate survives, the caller falls back to a fresh
            # branch cut from origin/main. Fetch failure leaves origin/main
            # stale → is-ancestor under-detects → resume proceeds as before:
            # the frontier guard in New-WorkerPR still catches the outcome.
            & cmd /c "git -C ""$WorktreePath"" fetch origin main --quiet 2>&1" | Out-Null
            & cmd /c "git -C ""$WorktreePath"" merge-base --is-ancestor $Branch origin/main 2>&1" | Out-Null
            if ($LASTEXITCODE -eq 0) {
                Write-Log "Worktree branch '$Branch' already merged into origin/main (#3597) — candidate ignored (delivered by a prior run)" "WARN"
                continue
            }

            # Décider: si pas de changements, proposer de supprimer et recréer
            # Si changements, proposer de reprendre
            if ($HasChanges) {
                Write-Log "✅ Worktree avec changements - REPRISE POSSIBLE"
                return @{
                    worktreePath = $WorktreePath
                    state = "resume"
                    branch = $Branch
                    hasChanges = $true
                    unfinished = $UnfinishedCommit
                }
            } else {
                # #6069: "clean" ends in a removal, and a clean status says nothing of
                # commits that exist only here (run killed before its push).
                $LocalCommits = Get-LocalOnlyCommitCount -RepoPath $WorktreePath
                $SubPath = "$WorktreePath/mcps/internal"
                $SubCommits = if (Test-Path -LiteralPath "$SubPath/.git") { Get-LocalOnlyCommitCount -RepoPath $SubPath -AllBranches } else { 0 }
                if ($LocalCommits -ne 0 -or $SubCommits -ne 0) {
                    # `push -u` writes this key: absent (or main, the creation base) = never pushed.
                    $PushedTo = @(& cmd /c "git -C ""$WorktreePath"" config --get ""branch.$Branch.merge"" 2>&1") | Select-Object -First 1
                    if ($Branch -and $LocalCommits -gt 0 -and "$PushedTo" -ne "refs/heads/$Branch") {
                        Write-Log "✅ Worktree propre avec $LocalCommits commit(s) jamais poussé(s) - REPRISE POSSIBLE (#6069)"
                        return @{
                            worktreePath = $WorktreePath
                            state = "resume"
                            branch = $Branch
                            hasChanges = $true
                            unfinished = $false
                        }
                    }
                    # Pushed once (the branch may be delivered by a squash), detached, work in
                    # the submodule only, or unreadable: neither resumed nor removed.
                    Write-Log "Worktree CONSERVÉ, ni repris ni supprimé (#6069) : commits présents ici seulement (parent=$LocalCommits, mcps/internal=$SubCommits ; -1 = illisible) : $WorktreePath" "WARN"
                    continue
                }
                Write-Log "ℹ️ Worktree propre (0 changements) - suppression et recréation recommandée"
                # On pourrait supprimer ici, mais on laisse Create-Worktree le faire
                return @{
                    worktreePath = $WorktreePath
                    state = "clean"
                    branch = $Branch
                    hasChanges = $false
                }
            }
        }
        catch {
            Write-Log "Erreur vérification worktree ${WorktreePath}: $_" "WARN"
            continue
        }
    }

    return $null
}

# ============================================================================
# Sync-McpSubmoduleBuild — deploy-lag mitigation (#2591 follow-up, 2026-06-14)
# ============================================================================
# Root cause (po-2025 forensic): submodule MCP fixes (#630 roster-validation,
# #631 test-isolation, #628 tool-name norm...) are MERGED in source but stay
# dead-code until `mcps/internal/.../build/` is regenerated. The host MCP
# process (long-lived, cwd set in ~/.claude.json) serves the OLD build until a
# manual rebuild + VS Code restart. Observed: 18/38 inbox files post-merge were
# orphan mention-notifications (~3/h bleed) because every running MCP was pre-fix.
#
# This guard runs on the MAIN working tree (not the per-task worktree — the host
# MCP reads $RepoRoot/mcps/internal, never the worktree copy). After `git fetch
# origin main` refreshes the parent pointer, if the submodule HEAD diverges from
# the recorded pointer, we `git submodule update` + `npm run build` so the host
# MCP serves the current source at its next restart.
#
# Idempotent: when the pointer is unchanged (no new bump), NO rebuild runs.
# Best-effort: a build failure is logged WARN, never aborts the worker — the
# task can still proceed on the existing (possibly stale) build.
# Non-blocking for the restart itself: VS Code reload stays [INTERACTIVE-ONLY]
# (we cannot restart the host MCP process from inside a worker).
function Sync-McpSubmoduleBuild {
    param([string]$Path = $RepoRoot)

    $SubmodulePath = Join-Path $Path "mcps\internal"
    $McpServerPath = Join-Path $SubmodulePath "servers\roo-state-manager"
    if (-not (Test-Path $McpServerPath)) { return }

    try {
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Recorded pointer in the parent tree (what the parent expects)
        $RecordedPointer = (& cmd /c "git -C ""$Path"" ls-tree HEAD mcps/internal 2>nul") | Select-Object -First 1
        if ($LASTEXITCODE -ne 0 -or -not $RecordedPointer) {
            $ErrorActionPreference = $prevPref
            return
        }
        # ls-tree output: "<mode> commit <sha>\t<path>" — extract the sha (field 3)
        $RecordedSha = ($RecordedPointer -split '\s+')[2]

        # Current submodule HEAD in the working tree
        $CurrentHead = (& cmd /c "git -C ""$SubmodulePath"" rev-parse HEAD 2>nul") | Select-Object -First 1
        $ErrorActionPreference = $prevPref

        if (-not $RecordedSha -or -not $CurrentHead) { return }
        if ($RecordedSha -eq $CurrentHead) {
            # Pointer unchanged since last sync — build already current. Skip.
            return
        }

        Write-Log "Submodule pointer changed ($($CurrentHead.Substring(0,8)) -> $($RecordedSha.Substring(0,8))). Updating + rebuilding host MCP build (deploy-lag mitigation)." "INFO"

        # Align the main-tree submodule to the recorded pointer
        $prevPref2 = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & cmd /c "git -C ""$Path"" submodule update --init mcps/internal 2>&1" | Out-Null
        $ErrorActionPreference = $prevPref2

        # Rebuild so the host MCP serves the current source at next restart — THROUGH the
        # guarded helper, never inline (#3489 arbitration, 2026-09-08).
        #
        # This block used to `Remove-Item build/` + `npm run build` with NO host probe at
        # all. That is the worst placement on the fleet: the worker is a SCHEDULED process
        # and cannot restart VS Code. Rebuilding here replaces the ESM modules every live
        # RSM host has already imported -> `assertSharedStoreAccessible` on their next
        # dynamic import -> inbox unreadable, with nobody able to close the armed window
        # (measured po-2024, 2026-09-07 02:08Z). `-Headless` IS that contract, and this is
        # the caller it was introduced for.
        #
        # The helper owns the decision AND the build: its `npm run build` runs `clean:build`
        # first, so the explicit Remove-Item was redundant — and it was the destructive half,
        # running before any probe. Staleness is now decided on mtime rather than on the
        # pointer alone, which is strictly more precise: a pointer bump touching only tests
        # or docs no longer forces a runtime rebuild.
        $ensureScript = Join-Path $Path 'scripts\claude\ensure-build-fresh.ps1'
        if (-not (Test-Path $ensureScript)) {
            Write-Log "ensure-build-fresh.ps1 absent ($ensureScript) — host MCP rebuild SKIPPED. An unguarded inline rebuild is not an acceptable fallback (#3489)." "WARN"
        } else {
            $prevPref3 = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                # `powershell`, not `pwsh`: PS7 is absent on some fleet machines (#2368).
                $guardOutput = & cmd /c "powershell -NoProfile -ExecutionPolicy Bypass -File ""$ensureScript"" -RepoRoot ""$Path"" -Headless 2>&1"
                $verdict = ($guardOutput | Select-Object -Last 3 | Out-String).Trim()
                if ($verdict -match 'ARMED-DEFER') {
                    Write-Log "Host MCP rebuild DEFERRED under live RSM hosts (#3489): a worker cannot restart VS Code, so rebuilding would arm the ESM crash with nobody to disarm it. The machine stays STALE until an interactive session rebuilds — that is the safe failure mode, not a silent success. Verdict: $verdict" "WARN"
                } else {
                    Write-Log "Host MCP build sync (deploy-lag mitigation). Verdict: $verdict" "INFO"
                }
            } catch {
                Write-Log "ensure-build-fresh invocation threw (non-fatal): $_" "WARN"
            } finally {
                $ErrorActionPreference = $prevPref3
            }
        }
    } catch {
        Write-Log "Sync-McpSubmoduleBuild error (non-fatal): $_" "WARN"
    }
}

# ============================================================================
# Phantom-rescue persistence (#3944 run 2, review 30/09 09:25Z) — helpers
# ============================================================================
# $script:PhantomRescueRefused est mémoire de session : au run suivant il est
# vide, et Create-Worktree (Remove-Worktree sur état "clean", reset --hard via
# Reset-WorktreeForMaintenance sur resume-maintenance) détruirait la branche de
# secours locale du submodule — la seule copie du travail quand le push a été
# refusé. Le marqueur persiste dans le gitdir du worktree : `reset --hard` et
# `clean -fd` n'y touchent pas (le clean exclut .git par construction).
function Get-WorktreeGitDirPath {
    param([string]$WorktreePath)
    # Un worktree lié porte un FICHIER .git "gitdir: <chemin>" ; le checkout
    # principal porte un DOSSIER .git → null (jamais un marqueur valide).
    if (-not $WorktreePath -or -not (Test-Path -LiteralPath $WorktreePath)) { return $null }
    $dotGitFile = Join-Path $WorktreePath '.git'
    if (-not (Test-Path -LiteralPath $dotGitFile -PathType Leaf)) { return $null }
    $first = Get-Content -LiteralPath $dotGitFile -TotalCount 1
    if ($first -match '^gitdir:\s*(.+?)\s*$') { return $Matches[1] }
    return $null
}

function Save-PhantomRescueMarker {
    param($Ref)
    if (-not $Ref -or -not $Ref.WorktreePath) { return }
    try {
        $gitdir = Get-WorktreeGitDirPath -WorktreePath $Ref.WorktreePath
        if (-not $gitdir -or -not (Test-Path -LiteralPath $gitdir)) {
            Write-Log "Phantom-rescue marker NOT saved: gitdir du worktree introuvable ($($Ref.WorktreePath))" "WARN"
            return
        }
        $markerPath = Join-Path $gitdir 'PHANTOM-RESCUE-REFUSED.json'
        # #5386 point 3 (review 18/12): every refusal of the run, in order - two refused
        # submodules must both stay named for the next runs. The scalar fields keep the
        # LAST refusal (older readers).
        $All = @($script:PhantomRefusals | Where-Object { $_ })
        if ($All.Count -eq 0) { $All = @($Ref) }
        $RefusalItems = @($All | ForEach-Object {
            @{ Path = [string]$_.Path; Reason = [string]$_.Reason; Branch = [string]$_.Branch
               Commit = [string]$_.Commit; Detail = [string]$_.Detail; EntryCount = [int]$_.EntryCount }
        })
        # ASCII-safe (sha hex, nom de branche, chemins) : aucun encodage ambigu.
        @{ Branch = [string]$Ref.Branch; Commit = [string]$Ref.Commit; Path = [string]$Ref.Path
           WorktreePath = [string]$Ref.WorktreePath; Reason = [string]$Ref.Reason
           Refusals = $RefusalItems
           MarkedAt = (Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK') } |
            ConvertTo-Json -Compress -Depth 4 | Set-Content -LiteralPath $markerPath -Encoding Ascii
        Write-Log "Phantom-rescue marker persisted (survit au run suivant): $markerPath" "WARN"
    } catch {
        Write-Log "Phantom-rescue marker save failed (non-fatal): $_" "WARN"
    }
}

function Test-PhantomRescueMarker {
    param([string]$WorktreePath)
    $gitdir = Get-WorktreeGitDirPath -WorktreePath $WorktreePath
    if (-not $gitdir) { return $false }
    return (Test-Path -LiteralPath (Join-Path $gitdir 'PHANTOM-RESCUE-REFUSED.json'))
}

# Null-safe SHA8 pour tout ce qui loggue un commit du flag/marqueur : le JSON
# relu au run suivant peut avoir Commit absent, et $null.Substring() ferait
# crasher le cleanup exactement là où il doit CONSERVER (review 30/09, point b).
function Get-Sha8 {
    param($Sha)
    $s = [string]$Sha
    if ($s) { return $s.Substring(0, [Math]::Min(8, $s.Length)) }
    return ''
}

# ============================================================================
# Reset-WorktreeForMaintenance — #2834 worktree-reset-on-maintenance-run
# ============================================================================
# Maintenance runs (fallback-maintenance: build + vitest, no valuable commits)
# reuse a persistent worktree that accumulates cruft over days: stray 0-byte
# files (path-quoting artefacts like `C`/`D`), safety auto-commits, phantom
# `M mcps/internal`, build/test artefacts. Resetting at run START keeps the
# worktree clean. Called ONLY for source="fallback" tasks (see Create-Worktree)
# — work-task worktrees are never reset (in-progress work preservation,
# no-deletion-without-proof + detached-HEAD guard #1666).
#
# Excludes .env, *.log, and node_modules from `git clean` so secrets, logs and
# the (often junction-linked) dependency tree survive the reset. Best-effort:
# a reset failure is logged WARN, never aborts the run.
function Reset-WorktreeForMaintenance {
    param([string]$WorktreePath)

    if (-not $WorktreePath -or -not (Test-Path $WorktreePath)) { return $false }

    # #3944 run 2 : un worktree CONSERVÉ (push de secours refusé au run précédent)
    # porte un marqueur dans son gitdir. reset --hard y déplacerait le checkout du
    # submodule et trahirait le « left UNTOUCHED » promis au coordinateur.
    if (Test-PhantomRescueMarker -WorktreePath $WorktreePath) {
        Write-Log "Reset-WorktreeForMaintenance REFUSÉ (#3944 run suivant): marqueur PHANTOM-RESCUE présent — branche de secours locale à préserver, worktree CONSERVÉ: $WorktreePath" "WARN"
        return $false
    }

    try {
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Fetch latest main so reset lands on the current parent tree
        & cmd /c "git -C ""$WorktreePath"" fetch origin main --quiet 2>&1" | Out-Null

        # Hard reset to origin/main (discards cruft commits + working-tree changes)
        & cmd /c "git -C ""$WorktreePath"" reset --hard origin/main 2>&1" | ForEach-Object { Write-Log "  $_" "GIT" }
        $resetExit = $LASTEXITCODE

        # #3712 : snapshot pre-op des chemins proteges sous le worktree AVANT le
        # clean. Les exclusions -e du clean ci-dessous protegent .env, *.log et
        # node_modules, mais PAS le reste de la liste centrale du garde (.env.*
        # — un -e .env ne matche que le .env litteral — .claude.json, ...). Le
        # garde (mode Backup, best-effort) laisse une trace restaurable sans
        # jamais bloquer le reset : l'operation est volontaire et connue.
        $preopGuardScript = Join-Path $PSScriptRoot '..\mcp\deploy-preop-guard.ps1'
        if (Test-Path -LiteralPath $preopGuardScript) {
            $guardPrevEap = $ErrorActionPreference
            try {
                . $preopGuardScript
                $preopResult = Invoke-DeployPreOpGuard -Operation "git maintenance reset (reset+clean)" -LiteralPath $WorktreePath -Mode Backup -RepoRoot $WorktreePath
                Write-Log "  [guard] pre-op: Action=$($preopResult.Action) BackupDir=$($preopResult.BackupDir)" "GIT"
            } catch {
                Write-Log "pre-op guard error (non-fatal): $_" "WARN"
            }
            $ErrorActionPreference = $guardPrevEap
        }

        # Clean untracked/ignored cruft, preserving .env, logs, and node_modules
        & cmd /c "git -C ""$WorktreePath"" clean -fd -e .env -e ""*.log"" -e node_modules 2>&1" |
            ForEach-Object { Write-Log "  $_" "GIT" }

        # Re-align mcps/internal only (reset --hard does not touch submodule
        # contents). #2944 scope fix: same as Create-Worktree — init only the
        # compiled submodule, not the full recursive clone.
        $null = Invoke-BoundedSubmoduleInit -WorktreePath $WorktreePath -Subpath "mcps/internal" `
            -LogLabel "Submodule mcps/internal (maintenance reset)"

        $ErrorActionPreference = $prevPref

        if ($resetExit -ne 0) {
            Write-Log "git reset --hard failed (exit $resetExit)" "WARN"
            return $false
        }
        return $true
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Reset-WorktreeForMaintenance error (non-fatal): $_" "WARN"
        return $false
    }
}

# ============================================================================
# Invoke-BoundedSubmoduleInit — #2944 bounded + scoped git submodule update
# ============================================================================
# Root cause (measured firsthand ai-01 cycle 71, run worker-20260725-170701):
# `git submodule update --init [--recursive]` clones ALL 9 declared submodules
# from scratch in every worktree — ~703 MB / ~32 min (roo-code 255 + zoo-code
# 278 + mcps/internal 171). The worker only compiles mcps/internal; the rest is
# wasted download that consumes the whole schtask window before any task. The
# log looks frozen because `git submodule--helper` writes nothing until a
# submodule finishes.
#
# PRIMARY mitigation = scope: init only mcps/internal (-Subpath), not --recursive.
# The 3 guards below remain as defense-in-depth (a real stall or credential hang
# must still surface as a WARN, not a silent kill).
#
# git submodule update --init [<subpath>] can still hang indefinitely in a
# headless worker. Two failure modes observed in the wild:
#   1. Credential prompt: Git Credential Manager waits for stdin that never
#      arrives (no console attached to schtask). Process never returns.
#   2. Network stall: HTTP transfer drops to 0 byte/s but the connection stays
#      open. Git's default http.lowSpeedTime=0 means it waits forever.
# Three complementary guards:
#   (a) GIT_TERMINAL_PROMPT=0 + GCM_INTERACTIVE=never (also set process-wide
#       at script start) → credential hang becomes an immediate error.
#   (b) http.lowSpeedLimit=1000 + http.lowSpeedTime=60 via `git -c` → transfer
#       stall aborts after 60s of <1KB/s.
#   (c) Start-Job + Wait-Job -Timeout → wall-clock cap; on abandon logs WARN
#       and returns $false so the worker can proceed (or fail controlled)
#       instead of being killed silently by the scheduler.
# Returns $true on success, $false on timeout or non-zero exit.
function Invoke-BoundedSubmoduleInit {
    param(
        [Parameter(Mandatory=$true)][string]$WorktreePath,
        # #2944 scope restriction: init ONLY the compiled submodule instead of
        # `--recursive` cloning all 9 declared submodules (~703 MB / ~32 min per
        # worktree, measured firsthand ai-01 cycle 71). `mcps/internal` is the
        # only submodule the worker compiles (Sync-McpSubmoduleBuild); roo-code
        # is "REFERENCE SEULEMENT" (CLAUDE.md) and the other 7 are unused in a
        # worker worktree. Empty = init all (kept for flexibility, not used).
        [string]$Subpath,
        [int]$TimeoutSeconds = 600,
        [string]$LogLabel = "Submodules"
    )

    if (-not $WorktreePath -or -not (Test-Path $WorktreePath)) {
        Write-Log "Invoke-BoundedSubmoduleInit: WorktreePath missing" "WARN"
        return $false
    }

    $smArgs = @('submodule', 'update', '--init')
    if ($Subpath) { $smArgs += $Subpath }

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"

    try {
        # Job runs in a child powershell.exe — re-state env guards (a) inside
        # the scriptblock too, since Start-Job env var inheritance is not
        # guaranteed across PowerShell versions and the cost is trivial.
        $job = Start-Job -ScriptBlock {
            param($Path, $SmArgs)
            $env:GIT_TERMINAL_PROMPT = "0"
            $env:GCM_INTERACTIVE = "never"
            $out = & git -C $Path `
                -c http.lowSpeedLimit=1000 `
                -c http.lowSpeedTime=60 `
                @SmArgs 2>&1
            [PSCustomObject]@{
                Output   = $out
                ExitCode = $LASTEXITCODE
            }
        } -ArgumentList $WorktreePath, $smArgs

        $completed = Wait-Job -Job $job -Timeout $TimeoutSeconds
        if (-not $completed) {
            Stop-Job -Job $job 2>$null
            Remove-Job -Job $job -Force 2>$null
            Write-Log "$LogLabel init TIMED OUT after ${TimeoutSeconds}s — abandoning (worker proceeds, submodules may be missing)." "WARN"
            return $false
        }

        $result = Receive-Job -Job $job 2>$null
        Remove-Job -Job $job -Force 2>$null

        $exitCode = if ($result -and $result.ExitCode -ne $null) { $result.ExitCode } else { -1 }
        $outLines = if ($result -and $result.Output) { $result.Output } else { @() }
        $outLines | ForEach-Object { Write-Log "$_" "GIT" }

        if ($exitCode -eq 0) {
            Write-Log "$LogLabel initialisés avec succès"
            return $true
        } else {
            Write-Log "Attention: initialisation $LogLabel code $exitCode" "WARN"
            return $false
        }
    } catch {
        Write-Log "Invoke-BoundedSubmoduleInit error: $_" "WARN"
        return $false
    } finally {
        $ErrorActionPreference = $prevPref
    }
}

function Create-Worktree {
    param([string]$TaskId, $Task)

    if (-not $UseWorktree) {
        Write-Log "Worktree désactivé, travail sur branche principale"
        return $null
    }

    # 1. Chercher d'abord un worktree existant du run précédent
    $ExistingWt = Find-ExistingWorktree -TaskId $TaskId -Subject $Task.subject

    if ($ExistingWt) {
        # #3944 run 2 : worktree CONSERVÉ au run précédent (push de secours refusé).
        # Les deux branches ci-dessous le détruiraient : état "clean" → Remove-Worktree
        # (supprime le store du submodule et la branche de secours avec), état "resume"
        # maintenance → reset --hard. On ne le réutilise pas non plus : son submodule est
        # posé sur le commit de secours non poussé. Le run travaille sur le checkout
        # principal ; la récupération reste au coordinateur (verdict BLOCKED du run d'origine).
        if (Test-PhantomRescueMarker -WorktreePath $ExistingWt.worktreePath) {
            Write-Log "Worktree CONSERVÉ (#3944 run suivant): marqueur PHANTOM-RESCUE présent — ni reset, ni remove, ni réutilisation: $($ExistingWt.worktreePath). Le run travaille sur le checkout principal." "WARN"
            return $null
        }
        if ($ExistingWt.state -eq "resume" -and $Task -and $Task.source -eq "fallback" -and
            ($ExistingWt.unfinished -or (Get-LocalOnlyCommitCount -RepoPath $ExistingWt.worktreePath -ExceptAutoCommits) -ne 0)) {
            # #6069: a maintenance run looks for `wt-worker-*`, a name any task without a
            # number leaves. The reset below would erase the commits kept for that task -
            # modified files next to them or not.
            Write-Log "Worktree CONSERVÉ (#6069) : travail d'une tâche interrompue, ni reset ni réutilisation par la maintenance : $($ExistingWt.worktreePath)" "WARN"
        } elseif ($ExistingWt.state -eq "resume") {
            # #2834: maintenance runs (source = "fallback") produce no valuable commits
            # (safety auto-commit only) but accumulate cruft across days — stray 0-byte
            # files (path-quoting artefacts like `C`/`D`), auto-commits, phantom
            # `M mcps/internal`, build/test artefacts. Reset to a clean state at the START
            # of the run so cruft doesn't compound. Work-tasks (roosync/github) keep the
            # preserve-and-resume semantics: in-progress work must NEVER be destroyed
            # (no-deletion-without-proof, detached-HEAD guard #1666).
            $IsMaintenanceTask = $Task -and $Task.source -eq "fallback"
            if ($IsMaintenanceTask) {
                Write-Log "🧹 #2834 RESET worktree maintenance: $($ExistingWt.worktreePath) (source=fallback — no valuable work to preserve)"
                $ResetOk = Reset-WorktreeForMaintenance -WorktreePath $ExistingWt.worktreePath
                if ($ResetOk) {
                    Write-Log "  → Worktree reset à origin/main, poursuite du run maintenance"
                } else {
                    Write-Log "  → Reset a échoué (non-fatal), poursuite dans worktree tel quel" "WARN"
                }
            } else {
                # Work-task avec changements en cours - on reprend dedans (travail préservé)
                Write-Log "🔄 REPRISE dans worktree existant: $($ExistingWt.worktreePath)"
                Write-Log "  → Branch: $($ExistingWt.branch)"
                Write-Log "  → Les changements existants seront préservés"

                # Ajouter un contexte de continuation au prompt si fourni
                if ($Task -and $Task.prompt) {
                    $Task.prompt = "[CONTINUATION FROM PREVIOUS SESSION - Resuming in existing worktree on branch '$($ExistingWt.branch)', with existing uncommitted changes, commits never pushed, or an [UNFINISHED] commit left by a run stopped by the time limit. Inspect git status / git log first and finish that work; do not start again.]`n`n" + $Task.prompt
                }
            }

            return $ExistingWt.worktreePath
        } elseif ($ExistingWt.state -eq "clean") {
            # Worktree propre - supprimer et recréer
            Write-Log "🧹 Nettoyage worktree propre: $($ExistingWt.worktreePath)"
            Remove-Worktree -WorktreePath $ExistingWt.worktreePath
            Write-Log "  → Worktree supprimé, création d'un nouveau..."
        }
    }

    # 2. Créer un nouveau worktree
    # Same number as Find-ExistingWorktree: this name is the one the next run looks for (#6069)
    $IssueNum = Get-TaskIssueNumber -TaskId $TaskId -Subject $Task.subject

    # Branch naming: wt/{issue}-{machine}-{date} or wt/worker-{machine}-{date}
    $Machine = $env:COMPUTERNAME.ToLower()
    $DateStamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $BranchName = if ($IssueNum) {
        "wt/$IssueNum-$Machine-$DateStamp"
    } else {
        "wt/worker-$Machine-$DateStamp"
    }

    # Use .claude/worktrees/ (already in .gitignore)
    $WorktreeDir = Join-Path $RepoRoot ".claude\worktrees"
    if (-not (Test-Path $WorktreeDir)) {
        New-Item -ItemType Directory -Path $WorktreeDir -Force | Out-Null
    }
    $WorktreePath = ConvertTo-SpawnCwd (Join-Path $WorktreeDir $BranchName.Replace("/", "-"))   # #3345 D1

    Write-Log "Création worktree: $WorktreePath (branch: $BranchName)"

    # Guard #2351: Prevent nested worktree creation inside submodule directories
    try {
        $SubmodulePaths = @((& cmd /c "git -C ""$RepoRoot"" config --file .gitmodules --get-regexp path 2>&1") |
            Where-Object { $_ -is [string] -and $_ -match '^submodule\.\S+\.path\s+(.+)$' } |
            ForEach-Object { $Matches[1] })

        $normalizedWt = ($WorktreePath -replace '\\', '/').TrimEnd('/')
        foreach ($smPath in $SubmodulePaths) {
            $fullSmPath = Join-Path $RepoRoot $smPath
            $normalizedSm = ($fullSmPath -replace '\\', '/').TrimEnd('/')
            if ($normalizedWt.StartsWith("$normalizedSm/") -or $normalizedWt -eq $normalizedSm) {
                Write-Log "REFUSED (#2351): WorktreePath '$WorktreePath' is nested inside submodule '$smPath'. Use a sibling directory outside the working tree." "ERROR"
                return $null
            }
        }
    } catch {
        Write-Log "Submodule path check failed (non-fatal): $_" "WARN"
    }

    try {
        # Ensure we're on latest main before branching
        # Note: git sends info messages to stderr; temporarily allow errors
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        & cmd /c "git -C ""$RepoRoot"" fetch origin main --quiet 2>&1" | Out-Null
        # #3955 suivi (review 30/09 point c) : rendre visible l'échec du fetch — sans lui,
        # `worktree add -b <branch> origin/main` échoue en fail-closed avec un message qui
        # ne dit pas que la base elle-même n'a pas pu être rafraîchie.
        $fetchExit = $LASTEXITCODE
        if ($fetchExit -ne 0) {
            Write-Log "git fetch origin main failed (exit $fetchExit) — origin/main local peut être périmé, worktree add échouera en fail-closed (#3955)" "WARN"
        }

        # Deploy-lag mitigation (#2591 follow-up): if the fetched parent tree
        # moved the mcps/internal pointer, align + rebuild the MAIN-tree submodule
        # so the host MCP serves the current source at its next restart. Idempotent
        # (no-op when the pointer is unchanged) and best-effort (never aborts).
        Sync-McpSubmoduleBuild -Path $RepoRoot

        # Créer worktree branché sur origin/main (fetch juste au-dessus). #3951 : sans
        # base explicite, git part du HEAD du checkout principal — une branche locale en
        # fusion portant des commits non poussés fait pousser à l'auto-PR des commits
        # préexistants (cas po-2025 30/09 : 2 commits du 29/09 dans la PR #3951 alors
        # que le run concluat « aucun changement »).
        $wtOutput = & cmd /c "git -C ""$RepoRoot"" worktree add ""$WorktreePath"" -b $BranchName origin/main 2>&1"
        $wtExitCode = $LASTEXITCODE
        $ErrorActionPreference = $prevPref

        $wtOutput | ForEach-Object { Write-Log "$_" "GIT" }

        if ($wtExitCode -ne 0) {
            Write-Log "git worktree add failed (exit $wtExitCode)" "ERROR"
            return $null
        }

        Write-Log "Worktree créé avec succès (branch: $BranchName)"

        # Initialize ONLY mcps/internal in the new worktree (#802, #2944 scope fix).
        # The worker compiles mcps/internal alone; cloning roo-code/zoo-code/etc.
        # (~700 MB, ~32 min) wasted the whole schtask window before any task.
        Write-Log "Initialisation du submodule mcps/internal dans le worktree..."
        $null = Invoke-BoundedSubmoduleInit -WorktreePath $WorktreePath -Subpath "mcps/internal" `
            -LogLabel "Submodule mcps/internal"

        return $WorktreePath
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Erreur création worktree: $_" "ERROR"
        return $null
    }
}

# #2484: Kill child processes (node.exe, claude.exe) whose command line references the worktree path.
# claude -p spawns node.exe children (MCP servers) that keep file handles open after the pipeline exits.
# Without explicit termination, git worktree remove and Remove-Item fail with "Permission denied".
function Stop-WorktreeChildProcesses {
    param([string]$WorktreePath)

    if (-not $WorktreePath -or -not (Test-Path $WorktreePath)) { return }

    # Normalize path for matching (handle both forward and backslashes)
    $normalizedPath = $WorktreePath -replace '/', '\'

    # Find node.exe / claude.exe processes whose CommandLine references the worktree path.
    # Using WMI/CIM is the most reliable way on Windows to get CommandLine without external tools.
    $targetProcs = @(Get-Process -Name 'node','claude' -ErrorAction SilentlyContinue |
        Where-Object {
            try {
                $wmiProc = Get-CimInstance Win32_Process -Filter "ProcessId = $($_.Id)" -ErrorAction SilentlyContinue
                if ($wmiProc -and $wmiProc.CommandLine -and
                    ($wmiProc.CommandLine -like "*$normalizedPath*" -or $wmiProc.CommandLine -like "*$WorktreePath*")) {
                    return $true
                }
                return $false
            } catch { return $false }
        })

    if ($targetProcs.Count -eq 0) {
        Write-Log "No child processes found holding handles in worktree"
        return
    }

    foreach ($proc in $targetProcs) {
        Write-Log "Stopping worktree child process: $($proc.ProcessName) (PID $($proc.Id))" "INFO"
        try {
            Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        } catch {
            Write-Log "Failed to stop PID $($proc.Id): $_" "WARN"
        }
    }

    # Wait for processes to exit (max 10 seconds total)
    # #2495: Increased from 5s — handles can linger after SIGTERM on Windows
    $deadline = (Get-Date).AddSeconds(10)
    foreach ($proc in $targetProcs) {
        try {
            $stillRunning = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
            while ($stillRunning -and (Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 500
                $stillRunning = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
            }
            if ($stillRunning) {
                Write-Log "PID $($proc.Id) did not exit within 10s timeout" "WARN"
            }
        } catch { }
    }
    Write-Log "Worktree child process cleanup done (stopped $($targetProcs.Count) process(es))"
}

# Junctions (and directory symlinks) inside a worktree must be unlinked BEFORE any recursive
# removal: `git worktree remove --force` descends into a junction and deletes the TARGET's tree,
# and so does PS 5.1 `Remove-Item -Recurse`. Measured 29/09 on ai-01 (worker-20260929-124410.log
# l.30-31): an agent had junctioned D:/dev/mcp-wt-2191-view-pg/servers/roo-state-manager/node_modules
# to the main checkout's node_modules, which itself holds an npm self-link
# (node_modules/roo-state-manager -> the server root). The #2123 guard's `worktree remove --force`
# followed both links and deleted the main server's .env, build/ and 147 tracked files.
# Walks the tree WITHOUT following reparse points; `rmdir` on a reparse point removes the link only.
# Returns $false when a reparse point could not be unlinked: the caller must then NOT remove.
function Remove-WorktreeReparsePoints {
    param([string]$WorktreePath)

    if (-not $WorktreePath -or -not (Test-Path -LiteralPath $WorktreePath -PathType Container)) { return $true }

    $allUnlinked = $true
    $stack = New-Object System.Collections.Stack
    $stack.Push((Get-Item -LiteralPath $WorktreePath -Force))
    while ($stack.Count -gt 0) {
        $dir = $stack.Pop()
        try { $subDirs = $dir.GetDirectories() }
        catch {
            # A folder we cannot list may hide a junction: refuse rather than delete blind.
            Write-Log "Cannot enumerate '$($dir.FullName)' ($($_.Exception.Message)) - recursive removal refused" "ERROR"
            $allUnlinked = $false
            continue
        }
        foreach ($sub in $subDirs) {
            if (-not ($sub.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
                $stack.Push($sub)
                continue
            }
            & cmd /c "rmdir ""$($sub.FullName)"" 2>&1" | Out-Null
            if (Test-Path -LiteralPath $sub.FullName) {
                Write-Log "Reparse point NOT unlinked: '$($sub.FullName)' - recursive removal refused" "ERROR"
                $allUnlinked = $false
            } else {
                Write-Log "Unlinked reparse point before removal: '$($sub.FullName)'" "WARN"
            }
        }
    }
    return $allUnlinked
}

function Remove-Worktree {
    param([string]$WorktreePath)

    if (-not $WorktreePath -or -not (Test-Path $WorktreePath)) {
        return
    }

    Write-Log "Suppression worktree: $WorktreePath"

    # #2123/#2158/#2484: Kill child processes holding handles in worktree before removal.
    # claude -p spawns node.exe children (MCP servers) that keep file handles open after exit.
    Stop-WorktreeChildProcesses $WorktreePath

    # #2495: Increased from 2s to 5s — claude.exe handles can linger 30-60s after SIGTERM.
    Start-Sleep -Seconds 5

    if (-not (Remove-WorktreeReparsePoints $WorktreePath)) {
        Write-Log "Worktree NOT removed (a junction could not be unlinked): $WorktreePath" "ERROR"
        return
    }

    # Strategy 1: git worktree remove --force with retry (handles everything including submodules)
    # #2495: Added retry loop — handles may release after initial failure.
    $GitRemoveRetries = 3
    $rmAttempts = 0
    $rmPermanent = $false
    for ($Attempt = 1; $Attempt -le $GitRemoveRetries; $Attempt++) {
        $rmAttempts = $Attempt
        try {
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $rmOutput = & cmd /c "git -C ""$RepoRoot"" worktree remove ""$WorktreePath"" --force 2>&1"
            $ErrorActionPreference = $prevPref
            $rmOutput | ForEach-Object { Write-Log "$_" "GIT" }

            if (-not (Test-Path $WorktreePath)) {
                Write-Log "Worktree supprimé (git worktree remove, attempt $Attempt)"
                return
            }

            # « is not a working tree » n'est PAS un verrou : la tentative precedente a deja
            # desenregistre le worktree (git supprime les metadonnees AVANT d'echouer sur le
            # dossier), et git ne se re-enregistre pas tout seul -- reessayer ne peut plus aboutir.
            # Mesure du 17/09 (worker-20260917-184805.log, 19:12:08 et 19:12:13) : 2 des 3
            # tentatives etaient dans ce cas, 10 s perdues, et la ligne de sortie annoncait une
            # cause UNIQUE (« Windows file lock ») fausse pour ces deux-la. Une erreur permanente
            # classee transitoire ne coute pas que du temps : elle envoie l'operateur chercher un
            # verrou qui n'existe pas.
            if (($rmOutput -join "`n") -match 'is not a working tree') {
                $rmPermanent = $true
                Write-Log "git worktree remove inoperant : worktree deja desenregistre (echec permanent, retry sans objet)" "WARN"
                break
            }

            if ($Attempt -lt $GitRemoveRetries) {
                Write-Log "git worktree remove left dir (attempt $Attempt/$GitRemoveRetries), retrying in 5s..." "WARN"
                Start-Sleep -Seconds 5
            }
        } catch {
            $ErrorActionPreference = $prevPref
            if ($Attempt -lt $GitRemoveRetries) {
                Write-Log "git worktree remove failed (attempt $Attempt/$GitRemoveRetries): $_, retrying in 5s..." "WARN"
                Start-Sleep -Seconds 5
            }
        }
    }
    if ($rmPermanent) {
        Write-Log "git worktree remove inoperant apres $rmAttempts tentative(s) — metadonnees deja supprimees, le dossier restant releve du FS" "WARN"
    } else {
        Write-Log "git worktree remove failed after $rmAttempts attempts (Windows file lock)" "WARN"
    }

    # #2123: git submodule deinit REMOVED — it is counterproductive on Windows.
    # It partially succeeds (unregisters submodule configs) but fails to delete directories,
    # leaving the worktree in a WORSE state. git worktree remove --force handles submodules
    # natively; if it fails, we go straight to FS removal.
    # Previous: #2084 added deinit, but logs prove it consistently fails on mcps/internal.

    # Strategy 2: prune metadata first, brief pause for handle release, then native Windows rmdir
    & cmd /c "git -C ""$RepoRoot"" worktree prune 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
    Write-Log "Pruned worktree metadata, waiting 3s for handle release before FS removal..." "INFO"
    Start-Sleep -Seconds 3

    # #2495: Retry loop with progressive backoff for FS removal.
    # Handles transient file locks that release after 30-60s (claude.exe handles).
    $MaxRetries = 5
    $RetryDelays = @(10, 15, 20, 25, 30)

    for ($Attempt = 1; $Attempt -le $MaxRetries; $Attempt++) {
        if (-not (Test-Path $WorktreePath -PathType Container)) {
            Write-Log "Worktree dir gone (removed between attempts)"
            return
        }

        # Try native Windows rmdir first — Win32 API handles locked dirs better than PS
        try {
            cmd /c "rmdir /s /q `"$WorktreePath`"" 2>&1 | Out-Null
            if (-not (Test-Path $WorktreePath)) {
                Write-Log "Native rmdir /s /q succeeded (attempt $Attempt)"
                return
            }
        } catch {
            # Fall through to Remove-Item
        }

        # Fallback: PowerShell Remove-Item
        Remove-Item -Recurse -Force $WorktreePath -ErrorAction SilentlyContinue
        if (-not (Test-Path $WorktreePath)) {
            Write-Log "Remove-Item succeeded (attempt $Attempt)"
            return
        }

        if ($Attempt -lt $MaxRetries) {
            $delay = $RetryDelays[$Attempt - 1]
            Write-Log "FS removal attempt $Attempt/$MaxRetries failed (file lock), retrying in ${delay}s..." "WARN"
            Start-Sleep -Seconds $delay
        }
    }

    Write-Log "All removal methods failed — metadata pruned, orphan dir will be cleaned at next worker start" "WARN"
}

function Remove-RemoteBranch {
    <#
    .SYNOPSIS
    Delete a branch from origin. Used when a pushed branch has no PR created
    (phantom submodule, all-auto-commits) to prevent orphan branches on remote.
    Issue #1423.
    #>
    param(
        [string]$BranchName,
        [string]$Reason = "no PR created"
    )

    if (-not $BranchName) { return }

    Write-Log "🗑️ Deleting remote branch '$BranchName' ($Reason)" "INFO"

    try {
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $delOutput = & cmd /c "git -C ""$RepoRoot"" push origin --delete $BranchName 2>&1"
        $delExitCode = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        $delOutput | ForEach-Object { Write-Log "$_" "GIT" }
        if ($delExitCode -eq 0) {
            Write-Log "Remote branch '$BranchName' deleted" "INFO"
        } else {
            Write-Log "Remote branch delete returned exit $delExitCode (branch may not exist remotely)" "WARN"
        }
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Error deleting remote branch: $_" "WARN"
    }
}

function Test-OnlyAutoCommits {
    <#
    .SYNOPSIS
    Returns $true if the worktree branch has commits ahead of main AND all
    those commits are "Auto-commit uncommitted worker changes" (no real work).
    Used by Invoke-GracefulShutdown and main workflow to avoid pushing/keeping
    orphan branches with no reviewable content. Issue #1423.
    #>
    param([string]$WorktreePath)

    try {
        Push-Location $WorktreePath

        # Guard (suivi #3933, same 3-line idiom as Test-WorktreeHasChanges): the folder
        # must still BE a git worktree. One the session removed (deregistered, emptied
        # down to its folder) lives INSIDE the main checkout (.claude/worktrees/...):
        # with no .git entry of its own, the git log below walks up and reads the MAIN
        # checkout — empty ahead-list, verdict $false "real work", and both callers push
        # or keep a folder git must never address. $true (nothing reviewable via git)
        # makes both callers Remove-Worktree: same refuse-and-clean outcome as #3933.
        $Here = (Get-Location).ProviderPath
        if (-not (Test-Path -LiteralPath (Join-Path $Here '.git'))) {
            Write-Log "REFUSED OnlyAutoCommits probe: '$Here' has no .git entry - no longer a git worktree, git would address the enclosing checkout" "ERROR"
            return $true
        }

        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $CommitMessages = @((& cmd /c "git log main..HEAD --format=""%s"" 2>&1") | Where-Object { $_ -is [string] -and $_ -notmatch '^fatal:' })
        $ErrorActionPreference = $prevPref

        if ($CommitMessages.Count -eq 0) { return $false }

        foreach ($msg in $CommitMessages) {
            if ($msg -notmatch 'Auto-commit uncommitted worker changes') {
                return $false
            }
        }
        return $true
    }
    catch {
        return $false
    }
    finally {
        Pop-Location
    }
}

# ============================================================================
# Worker Heartbeat (fichier de vie — même pattern que listener-heartbeats)
# Implémentation partagée : scripts/common/worker-heartbeat.ps1 (#3207, #3209)
# ============================================================================

. (Join-Path $ScriptDir '..\common\worker-heartbeat.ps1')

# ============================================================================
# Graceful Shutdown (#1147 - Worktree cleanup on SIGTERM/SIGINT/timeout)
# ============================================================================

# Script-level flag to track if shutdown was already triggered
$script:ShutdownTriggered = $false

function Invoke-GracefulShutdown {
    <#
    .SYNOPSIS
        Performs graceful shutdown: auto-commit, push, and cleanup worktree.
        Called from trap handler (SIGTERM/SIGINT) or finally block.
    #>
    param(
        [string]$Reason = "Signal"
    )

    # Prevent double-invocation
    if ($script:ShutdownTriggered) { return }
    $script:ShutdownTriggered = $true

    Write-Log "🛑 GRACEFUL SHUTDOWN triggered ($Reason)" "WARN"

    # #5708: the time-limit end phase owns preservation and deliberately keeps
    # the worktree (and its local unfinished commits) for the next run.
    if ($script:TimeLimitWorktreePreserved) {
        Write-Log "Time-limit preservation active — GracefulShutdown keeps worktree UNTOUCHED: $WorktreePath (#5708)" "WARN"
        return
    }

    # Only attempt cleanup if we have a worktree that isn't the repo root
    if (-not $WorktreePath -or $WorktreePath -eq $RepoRoot) {
        Write-Log "No worktree to clean up (working in repo root)" "INFO"
        return
    }

    if (-not (Test-Path $WorktreePath)) {
        Write-Log "Worktree path no longer exists: $WorktreePath" "WARN"
        return
    }

    if ($script:PhantomRescueRefused -or (Test-PhantomRescueMarker -WorktreePath $WorktreePath)) {
        # #3944 (#1156 v2 / web1 29/09): the local rescue branch is the ONLY copy of the work.
        # GracefulShutdown runs from the finally block, the watchdog, Ctrl+C and Exiting —
        # every Remove-Worktree path below (auto-commit-only, push-ok, clean tree) would
        # delete the worktree's submodule store, and the rescue branch with it. Push is
        # skipped too: the parent HEAD carries the phantom gitlink (reproduces #3944
        # through the shutdown path).
        # Run 2 (review 30/09): le flag est mémoire de session — au run suivant seul le
        # marqueur gitdir témoigne. Get-Sha8 : Commit peut être absent (marqueur relu).
        # #5386 point 3: the reason phrase covers both refusal kinds — a dirty/unreadable
        # refusal (Branch empty, nothing pushed) and the #3944 refused rescue push.
        Write-Log "Remise-en-place/push REFUSED (#3944/#5386) — GracefulShutdown CONSERVÉ worktree: $WorktreePath ($(Get-PhantomRefusalNote $script:PhantomRescueRefused))" "WARN"
        return
    }

    try {
        # Step 1: Auto-commit any uncommitted changes
        Write-Log "Attempting to preserve work in worktree: $WorktreePath" "INFO"
        $HasChanges = Test-WorktreeHasChanges -WorktreePath $WorktreePath

        if ($HasChanges) {
            # #1423: Skip push if all commits are auto-commits (no reviewable work).
            # Pushing such branches creates orphan branches without PRs on the remote.
            if (Test-OnlyAutoCommits -WorktreePath $WorktreePath) {
                Write-Log "Only auto-commits detected (no real work). Skipping push, cleaning up worktree." "INFO"
                Remove-Worktree -WorktreePath $WorktreePath
            } else {
                Write-Log "Work has been auto-committed. Attempting push..." "INFO"

                # Step 2: Push to remote
                $Pushed = Push-WorktreeBranch -WorktreePath $WorktreePath
                if ($Pushed) {
                    Write-Log "✅ Branch pushed successfully. Work preserved on remote." "INFO"
                    # Step 3: Safe to remove worktree since work is on remote
                    Remove-Worktree -WorktreePath $WorktreePath
                } else {
                    Write-Log "⚠️ Push failed. CONSERVING worktree for manual recovery: $WorktreePath" "WARN"
                    Write-Log "  → Use Find-ExistingWorktree on next run to resume" "WARN"
                }
            }
        } else {
            Write-Log "No changes to preserve. Cleaning up worktree." "INFO"
            Remove-Worktree -WorktreePath $WorktreePath
        }
    }
    catch {
        Write-Log "Graceful shutdown error (non-fatal): $_" "WARN"
        Write-Log "Worktree may still exist at: $WorktreePath" "WARN"
    }
}

# ============================================================================
# Worktree → PR Workflow (#461 Phase 1)
# ============================================================================

function Test-SubmoduleCommitOnRemote {
    <#
    .SYNOPSIS
    Returns $true if the given commit is reachable from origin/main in the submodule.

    .DESCRIPTION
    Guard #1156 v2: Detects phantom submodule pointers — commits that exist in the
    local submodule clone but have never been pushed to the remote. This is the
    root cause of phantom PRs: workers mutate the submodule (npm install, tests,
    etc.), the parent repo sees the pointer move, but the commit is never reachable
    from origin/main of the submodule.

    Uses `git fetch` + `git merge-base --is-ancestor` for canonical containment check.
    Previous implementation used `git log origin/main -1 <commit>` which did NOT
    actually verify the commit was on origin/main — it only checked if git log could
    display the commit locally, which returns 0 for any reachable commit.
    #>
    param(
        [string]$SubmodulePath,
        [string]$Commit
    )

    try {
        # Fetch latest origin/main to avoid staleness (commits pushed after worker start)
        & cmd /c "git -C ""$SubmodulePath"" fetch origin main --quiet 2>&1" | Out-Null

        # Canonical containment check: is $Commit an ancestor of origin/main?
        & cmd /c "git -C ""$SubmodulePath"" merge-base --is-ancestor $Commit origin/main 2>&1" | Out-Null
        return ($LASTEXITCODE -eq 0)
    }
    catch {
        Write-Log "Test-SubmoduleCommitOnRemote error: $_" "WARN"
        return $false
    }
}

function Test-SubmoduleCommitPresentOnRemote {
    <#
    .SYNOPSIS
    Returns $true when the commit is already published on the submodule remote under ANY ref.

    .DESCRIPTION
    #5386: the head of an OPEN pull request is on the remote (its work branch and
    refs/pull/<n>/head) while it is neither an ancestor of origin/main nor "delivered by
    content". Reset-PhantomSubmodulePointers used to push a worker-rescue/* branch for it and
    post a "do not re-take" lock — three times on the remote already, for work awaiting review.

    `git ls-remote origin` lists the refs the remote advertises (refs/heads/*, refs/tags/*,
    and GitHub's refs/pull/*) without fetching any object: a tip found there needs no rescue
    branch. Fail-safe: $false on any git failure or unreadable output — the caller then
    rescues, exactly as before (#3944: never lose work).
    #>
    param(
        [string]$SubmodulePath,
        [string]$Commit
    )

    try {
        if (-not $Commit -or $Commit -notmatch '^[a-f0-9]{7,40}$') { return $false }

        $out = @(& cmd /c "git -C ""$SubmodulePath"" ls-remote origin 2>&1")
        if ($LASTEXITCODE -ne 0) { return $false }

        $Wanted = $Commit.ToLowerInvariant()
        foreach ($line in $out) {
            if ($line -isnot [string]) { continue }
            # Each line is "<sha>\t<ref>"; the sha is the first column of 40 hex characters.
            if ($line -match '^\s*([a-f0-9]{40})\s') {
                if ($Matches[1] -eq $Wanted) { return $true }
            }
        }
        return $false
    }
    catch {
        Write-Log "Test-SubmoduleCommitPresentOnRemote error: $_" "WARN"
        return $false
    }
}

function Get-SubmoduleHeadDeliveryVerdict {
    <#
    .SYNOPSIS
    Tells, by CONTENT, whether the work carried by a submodule commit is already on origin/main.

    .DESCRIPTION
    #5347: Test-SubmoduleCommitOnRemote decides by ancestry, and a PR merged by squash never
    makes its commits ancestors of origin/main. Reset-PhantomSubmodulePointers then always saw
    "N unique commits" on a worktree left on the head of a merged PR and pushed a worker-rescue/*
    branch for nothing (42 branches on jsboige-mcp-servers, nobody reviews them).

    Decision (plain git, on BLOBS — never on worktree bytes, so CRLF/autocrlf cannot interfere):
      BASE      = merge-base of the commit and origin/main
      TOUCHED   = paths that differ between BASE and the commit
      DIFFERING = paths that differ between the commit and origin/main
    Delivered <=> TOUCHED and DIFFERING are disjoint — the answer `git diff --quiet <commit>
    origin/main -- <touched paths>` gives, without handing any path back to git as a shell
    argument (a mangled name would select nothing and fake a "delivered").
    --no-renames on both lists: a rename must count as its old AND its new path.
    core.quotePath=true on both lists: every path comes back as an ASCII C-quoted line, so the
    comparison cannot depend on the console encoding.

    .OUTPUTS
    'Delivered' | 'Unique' | 'Unknown'. Fail-safe: 'Unknown' on any git failure or unreadable
    output — the caller then rescues, exactly as before (#3944: never lose work).
    #>
    param(
        [string]$SubmodulePath,
        [string]$Commit
    )

    try {
        if (-not $Commit -or $Commit -notmatch '^[a-f0-9]{7,40}$') { return 'Unknown' }

        $out = @(& cmd /c "git -C ""$SubmodulePath"" merge-base $Commit origin/main 2>&1")
        $Base = @($out | Where-Object { $_ -is [string] -and $_ -match '^\s*[a-f0-9]{40}\s*$' })
        if ($LASTEXITCODE -ne 0 -or $Base.Count -ne 1) { return 'Unknown' }
        $Base = $Base[0].Trim()

        $out = @(& cmd /c "git -C ""$SubmodulePath"" -c core.quotePath=true diff --name-only --no-renames $Base $Commit 2>&1")
        if ($LASTEXITCODE -ne 0) { return 'Unknown' }
        $Touched = @($out | Where-Object { $_ -is [string] -and $_.Length -gt 0 })
        if ($Touched.Count -eq 0) { return 'Delivered' }

        $out = @(& cmd /c "git -C ""$SubmodulePath"" -c core.quotePath=true diff --name-only --no-renames $Commit origin/main 2>&1")
        if ($LASTEXITCODE -ne 0) { return 'Unknown' }
        $Differing = @($out | Where-Object { $_ -is [string] -and $_.Length -gt 0 })
        foreach ($path in $Touched) {
            if ($Differing -ccontains $path) { return 'Unique' }
        }
        return 'Delivered'
    }
    catch {
        Write-Log "Get-SubmoduleHeadDeliveryVerdict error: $_" "WARN"
        return 'Unknown'
    }
}

function Get-SubmoduleLocalWork {
    <#
    .SYNOPSIS
    Reads whether a submodule working tree carries local (uncommitted) work.

    .DESCRIPTION
    #5386 point 3 (decision 18/12, comment 7825648792): the remise-en-place of
    Reset-PhantomSubmodulePointers ends in `reset --hard`, which preserves the
    committed tip (rescue branch #3944 / already-on-remote #5386 / delivered
    #5347) but erases uncommitted tracked changes; the worktree removal that
    follows takes the untracked files too. The state is read BEFORE any reset:
    'local-work' (porcelain entries) and 'state-unreadable' (git failure, or a
    STDOUT line that is not porcelain-shaped) both refuse the reset; only a
    clean, readable status lets the reset paths run as before.
    Fail-safe by construction: anything that is not provably clean refuses.

    Two things are NOT a failed read (review 18/12 on rx#5495):
    - untracked files hidden by config: `status.showUntrackedFiles=no` (repo or
      global) empties a bare `status --porcelain` on a dirty tree. The option is
      passed explicitly: `--untracked-files=normal` wins over both configs and
      gives the same output as the default.
    - git advice on STDERR with exit 0 (a warning such as an unreadable excludes
      file, a trace): the status succeeded. STDERR goes to its own file and is
      surfaced through Warning - only STDOUT decides, so no advice line can hide
      an entry, and no advice line refuses a clean submodule.

    .OUTPUTS
    PSCustomObject: Refuse (bool), Reason ('' | 'local-work' | 'state-unreadable' | 'not-checked-out'),
    Detail (one ASCII line), EntryCount (int), Warning ('' | first STDERR line on exit 0),
    NotCheckedOut (bool: the folder resolves to the parent repository, #5755).
    #>
    param([string]$SubmodulePath, [string]$SubmoduleName = '')

    # #5755 / submod-pointer-safety Garde 0: an empty submodule folder makes git
    # walk up and answer for the parent. Never read or mutate that parent as a
    # submodule; a failed or unrelated top-level remains an error, never a skip.
    $ErrFile = [System.IO.Path]::GetTempFileName()
    try {
        $TopOut = @(& cmd /c "git -C ""$SubmodulePath"" rev-parse --show-toplevel 2> ""$ErrFile""")
        $TopExit = $LASTEXITCODE
        $TopErrLines = @(Get-Content -LiteralPath $ErrFile -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -is [string] -and $_.Trim() } | ForEach-Object { [string]$_ })
    } finally {
        Remove-Item -LiteralPath $ErrFile -Force -ErrorAction SilentlyContinue
    }
    $TopLines = @($TopOut | Where-Object { $_ -is [string] -and $_.Trim() } | ForEach-Object { ([string]$_).Trim() })
    if ($TopExit -ne 0 -or $TopLines.Count -ne 1) {
        return [pscustomobject]@{
            Refuse = $true; Reason = 'state-unreadable'
            Detail = "git rev-parse --show-toplevel exit $TopExit`: $($TopLines + $TopErrLines -join ' | ')"
            EntryCount = 0; Warning = ''; NotCheckedOut = $false
        }
    }
    $Top = [System.IO.Path]::GetFullPath($TopLines[0]).TrimEnd([char[]]@('\', '/'))
    $Sub = [System.IO.Path]::GetFullPath($SubmodulePath).TrimEnd([char[]]@('\', '/'))
    if ($Top -ne $Sub) {
        $ParentLines = @(& cmd /c "git -C ""$(Split-Path -Parent $SubmodulePath)"" rev-parse --show-toplevel 2>nul" |
            Where-Object { $_ -is [string] -and $_.Trim() } | ForEach-Object { ([string]$_).Trim() })
        if ($LASTEXITCODE -ne 0 -or $ParentLines.Count -ne 1 -or $Top -ne [System.IO.Path]::GetFullPath($ParentLines[0]).TrimEnd([char[]]@('\', '/'))) {
            return [pscustomobject]@{
                Refuse = $true; Reason = 'state-unreadable'
                Detail = "git rev-parse --show-toplevel '$Top' is neither the submodule nor its parent"
                EntryCount = 0; Warning = ''; NotCheckedOut = $false
            }
        }
        $Name = if ($SubmoduleName) { $SubmoduleName } else { $SubmodulePath }
        $StrayEntries = @(Get-ChildItem -LiteralPath $SubmodulePath -Force -ErrorAction Stop)
        if ($StrayEntries.Count -gt 0) {
            return [pscustomobject]@{
                Refuse = $true; Reason = 'state-unreadable'
                Detail = "submodule '$Name' is not checked out but contains files ($($StrayEntries[0].Name)); nothing read or changed"
                EntryCount = $StrayEntries.Count; Warning = ''; NotCheckedOut = $false
            }
        }
        Write-Log "Submodule '$Name' is not checked out (top-level '$Top'); skipping its state" "INFO"
        return [pscustomobject]@{
            Refuse = $true; Reason = 'not-checked-out'; Detail = 'not checked out'; EntryCount = 0
            Warning = ''; NotCheckedOut = $true
        }
    }

    # STDERR through a file, never `2>&1`: merged into the porcelain stream, a
    # mere warning would read as a failed status.
    $ErrFile = [System.IO.Path]::GetTempFileName()
    try {
        $Out = @(& cmd /c "git -C ""$SubmodulePath"" status --porcelain --untracked-files=normal 2> ""$ErrFile""")
        $ErrLines = @()
        if (Test-Path -LiteralPath $ErrFile) {
            $ErrLines = @(Get-Content -LiteralPath $ErrFile -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -is [string] -and $_.Trim() } | ForEach-Object { [string]$_ })
        }
    } finally {
        Remove-Item -LiteralPath $ErrFile -Force -ErrorAction SilentlyContinue
    }
    $Lines = @($Out | Where-Object { $_ -is [string] -and $_.Trim() })
    $FirstErr = if ($ErrLines.Count -gt 0) { [string]$ErrLines[0] } else { '' }
    if ($LASTEXITCODE -ne 0) {
        $First = if ($ErrLines.Count -gt 0) { [string]$ErrLines[0] } elseif ($Lines.Count -gt 0) { [string]$Lines[0] } else { '' }
        return [pscustomobject]@{
            Refuse = $true; Reason = 'state-unreadable'
            Detail = "git status exit $($LASTEXITCODE): $First"; EntryCount = $Lines.Count; Warning = ''; NotCheckedOut = $false
        }
    }
    # Porcelain v1 shape: two status columns, one space, then a path. Anything
    # else on STDOUT (a message that failed to reach stderr, locale noise) means
    # the read cannot be trusted: refuse rather than guess clean.
    $Malformed = @($Lines | Where-Object { $_ -notmatch '^[ MADRCUT?!.]{2} ' })
    if ($Malformed.Count -gt 0) {
        return [pscustomobject]@{
            Refuse = $true; Reason = 'state-unreadable'
            Detail = "non-porcelain line: $([string]$Malformed[0])"; EntryCount = $Lines.Count; Warning = $FirstErr; NotCheckedOut = $false
        }
    }
    if ($Lines.Count -gt 0) {
        return [pscustomobject]@{
            Refuse = $true; Reason = 'local-work'
            Detail = "$($Lines.Count) uncommitted entries (staged, modified or untracked)"; EntryCount = $Lines.Count; Warning = $FirstErr; NotCheckedOut = $false
        }
    }
    return [pscustomobject]@{ Refuse = $false; Reason = ''; Detail = 'clean'; EntryCount = 0; Warning = $FirstErr; NotCheckedOut = $false }
}

function Get-PhantomRefusalNote {
    <#
    .SYNOPSIS
    One-line reason phrase for a phantom-pointer refusal (log and report sites).

    .DESCRIPTION
    #3944: rescue push refused — the branch is local only. #5386 point 3:
    remise-en-place refused on uncommitted local work or an unreadable state —
    nothing was pushed, nothing was reset. Markers written by older runs carry
    no Reason and read as the #3944 push case.
    #>
    param($Ref)
    if (-not $Ref) { return 'unknown (persisted marker)' }
    switch ([string]$Ref.Reason) {
        'local-work'       { return "submodule '$($Ref.Path)' carries uncommitted local work (nothing reset, nothing pushed)" }
        'state-unreadable' { return "submodule '$($Ref.Path)' state unreadable (nothing reset)" }
        default            { return "rescue branch '$($Ref.Branch)' local only, commit $(Get-Sha8 $Ref.Commit)" }
    }
}

function Get-TaggedRefusals {
    <#
    .SYNOPSIS
    Reason-tagged refusals of the run (#5386 point 3), in order.

    .DESCRIPTION
    Review 18/12 (rx#5495): $script:PhantomRescueRefused keeps the LAST refusal only.
    With two refused submodules in one run, or a push refusal (#3944) recorded after
    a dirty one, the earlier tagged refusal must stay named in the [SUBMODULE_PRESERVED]
    appendix, the report and the hold. Falls back to the flag when the list carries no
    tagged entry (flag set without the list).
    #>
    param($Flag)
    $Tagged = @($script:PhantomRefusals | Where-Object { $_ -and [string]$_.Reason })
    if ($Tagged.Count -eq 0 -and $Flag -and [string]$Flag.Reason) { $Tagged = @($Flag) }
    return $Tagged
}

function Reset-PhantomSubmodulePointers {
    <#
    .SYNOPSIS
    Detects submodule pointer changes pointing to commits absent from origin/main
    of the submodule, and reverts them to origin/main.

    .DESCRIPTION
    Guard #1156 v2: Called BEFORE Test-WorktreeHasChanges auto-commits. Ensures
    that side-effect submodule pointer moves (from npm install, builds, tests)
    never leak into auto-commits when the commit hasn't been pushed upstream.

    This is the ROOT fix: prevent phantom pointers from entering git history
    at all, rather than trying to block them at PR creation time.

    .OUTPUTS
    Array of submodule paths that were reset (for logging).
    #>
    param([string]$WorktreePath)

    $ResetPaths = @()
    try {
        # List all submodule entries that are modified in the working tree.
        # Submodule changes show as 'M' in git status with the submodule path.
        $SubmoduleChanges = @((& cmd /c "git -C ""$WorktreePath"" status --porcelain 2>&1") | Where-Object {
            $_ -is [string] -and $_ -match '^\s*M\s+(mcps/|roo-code)'
        })

        foreach ($line in $SubmoduleChanges) {
            if ($line -match '^\s*M\s+(\S+)') {
                $SubmodulePath = $Matches[1]
                # #5386 point 3 (decision 18/12, comment 7825648792): BOTH reset paths
                # below (phantom #1156 v2 and regression #1799) end in `reset --hard`.
                # The committed tip is preserved first (rescue #3944 / on-remote #5386 /
                # delivered #5347); the uncommitted tracked changes are NOT — `reset --hard`
                # erases them, and the later worktree removal takes the untracked files.
                # Read the state BEFORE anything: local work or an unreadable state
                # refuses the whole remise-en-place (worktree left as-is, reason-tagged
                # refusal recorded, marker persisted — the run reports BLOCKED and the
                # worktree survives step 8, GracefulShutdown and the next runs).
                $LocalWork = Get-SubmoduleLocalWork -SubmodulePath "$WorktreePath/$SubmodulePath" -SubmoduleName $SubmodulePath
                if ($LocalWork.NotCheckedOut) { continue }
                if ($LocalWork.Warning) {
                    # git advice on stderr with exit 0: the status is trusted, the line is only surfaced.
                    Write-Log "git status advice (#5386 point 3): submodule '$SubmodulePath' - $($LocalWork.Warning) (exit 0: not a refusal)" "WARN"
                }
                if ($LocalWork.Refuse) {
                    Write-Log "REFUSED remise-en-place (#5386 point 3): submodule '$SubmodulePath' $($LocalWork.Reason) ($($LocalWork.Detail)) — pointer left UNTOUCHED, nothing reset, nothing pushed. Coordinator: inspect '$WorktreePath/$SubmodulePath'." "ERROR"
                    $script:PhantomRescueRefused = [pscustomobject]@{
                        Reason       = $LocalWork.Reason
                        Branch       = ''
                        Commit       = ''
                        Path         = $SubmodulePath
                        WorktreePath = $WorktreePath
                        Detail       = $LocalWork.Detail
                        EntryCount   = $LocalWork.EntryCount
                    }
                    # Every refusal of the run stays named (verdict, appendix, report, marker):
                    # recorded BEFORE the marker, which persists the whole list.
                    $script:PhantomRefusals = @($script:PhantomRefusals | Where-Object { $_ }) + $script:PhantomRescueRefused
                    # Same persistence as the refused rescue push (#3944 run 2): the flag
                    # is session memory, the marker makes the NEXT runs keep the worktree
                    # too (Create-Worktree / Reset-WorktreeForMaintenance refuse under it).
                    Save-PhantomRescueMarker -Ref $script:PhantomRescueRefused
                    continue
                }
                # Get the new (working tree) HEAD of the submodule
                $NewHead = ((& cmd /c "git -C ""$WorktreePath/$SubmodulePath"" rev-parse HEAD 2>&1") | Select-Object -First 1).Trim()
                if ($NewHead -and $NewHead -match '^[a-f0-9]{7,40}$') {
                    if (-not (Test-SubmoduleCommitOnRemote -SubmodulePath "$WorktreePath/$SubmodulePath" -Commit $NewHead)) {
                        Write-Log "PHANTOM POINTER DETECTED (#1156 v2): Submodule '$SubmodulePath' HEAD $($NewHead.Substring(0,8)) not on origin/main. Reverting." "WARN"
                        # #3944: the unpushed commit may be REAL worker work, not a side-effect pointer
                        # move. reset --hard would erase it (reflog-only) and the run would then report
                        # "no code changes". Preserve first: unique commits => rescue branch pushed to
                        # the submodule remote; push failure => do NOT revert, leave the worktree as-is.
                        $AheadRaw = ((& cmd /c "git -C ""$WorktreePath/$SubmodulePath"" rev-list origin/main..$NewHead --count 2>&1") | Select-Object -First 1)
                        $AheadCount = -1
                        if ($AheadRaw -match '^\d+$') { $AheadCount = [int]$AheadRaw }
                        # #5347: ancestry is not delivery. A PR merged by squash never makes its
                        # commits ancestors of origin/main, so $AheadCount is always > 0 on a
                        # worktree left on the head of a merged PR — 42 worker-rescue/* branches
                        # were pushed for work already on main. The content verdict is trusted
                        # only on a readable count: unreadable count keeps the rescue path (#3944).
                        $AlreadyDelivered = $false
                        if ($AheadCount -gt 0) {
                            $AlreadyDelivered = ((Get-SubmoduleHeadDeliveryVerdict -SubmodulePath "$WorktreePath/$SubmodulePath" -Commit $NewHead) -eq 'Delivered')
                        }
                        # #5386: the head of an OPEN pull request is already on the remote (its
                        # work branch and refs/pull/<n>/head) while it is neither an ancestor of
                        # origin/main nor delivered by content. It needs no rescue branch and no
                        # "do not re-take" lock. Fail-safe: an ls-remote failure returns $false
                        # and keeps the rescue path (#3944: never lose work).
                        $OnRemote = $false
                        if ($AheadCount -ne 0 -and -not $AlreadyDelivered) {
                            $OnRemote = Test-SubmoduleCommitPresentOnRemote -SubmodulePath "$WorktreePath/$SubmodulePath" -Commit $NewHead
                        }
                        if ($AheadCount -ne 0 -and -not $AlreadyDelivered -and -not $OnRemote) {
                            # >0 unique commits, or unreadable count (rescue is the safe default).
                            $RescueTaskId = if ($script:Task -and $script:Task.id) { ([string]$script:Task.id -replace '[^A-Za-z0-9._-]', '-') } else { 'unknown' }
                            $RescueBranch = "worker-rescue/$RescueTaskId-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                            Write-Log "WORK PRESERVED (#3944): submodule '$SubmodulePath' HEAD $($NewHead.Substring(0,8)) has $(if ($AheadCount -gt 0) { "$AheadCount unique commit(s)" } else { "an unreadable commit count" }) — creating rescue branch '$RescueBranch' before revert" "WARN"
                            & cmd /c "git -C ""$WorktreePath/$SubmodulePath"" branch -f $RescueBranch $NewHead 2>&1" | Out-Null
                            & cmd /c "git -C ""$WorktreePath/$SubmodulePath"" push origin $RescueBranch 2>&1" | ForEach-Object { Write-Log "git push (rescue): $_" "GIT" }
                            if ($LASTEXITCODE -ne 0) {
                                Write-Log "REFUSED phantom-pointer revert (#3944, #1156 v2 / web1 29/09): rescue push of '$RescueBranch' FAILED — submodule '$SubmodulePath' left UNTOUCHED at $($NewHead.Substring(0,8)) (work must not be erased). Coordinator: inspect '$WorktreePath/$SubmodulePath'." "ERROR"
                                # The rescue branch exists LOCALLY only. Without this flag the run would
                                # end "PASS (no code changes needed)" while step 8 Remove-Worktree deletes
                                # the submodule store — and the branch with it (#3944).
                                $script:PhantomRescueRefused = [pscustomobject]@{
                                    Branch       = $RescueBranch
                                    Commit       = $NewHead
                                    Path         = $SubmodulePath
                                    WorktreePath = $WorktreePath
                                }
                                $script:PhantomRefusals = @($script:PhantomRefusals | Where-Object { $_ }) + $script:PhantomRescueRefused
                                # #3944 run 2 : le flag est mémoire de session — persister
                                # la décision pour que le run SUIVANT conserve aussi ce worktree.
                                Save-PhantomRescueMarker -Ref $script:PhantomRescueRefused
                                continue
                            }
                            Write-Log "RESCUE OK (#3944): '$RescueBranch' pushed to submodule origin ($($NewHead.Substring(0,8))) — safe to revert the pointer" "WARN"
                            $script:RescuedSubmoduleBranches += [pscustomobject]@{
                                Branch = $RescueBranch
                                Commit = $NewHead
                                Path   = $SubmodulePath
                            }
                        }
                        if ($OnRemote) {
                            # #5386: distinct from both the rescue lines and the content verdict.
                            # The tip is already carried by a remote ref (typically the head of an
                            # open PR): nothing to push, nothing to review, no lock to post.
                            Write-Log "TIP ALREADY ON REMOTE (#5386): submodule '$SubmodulePath' HEAD $($NewHead.Substring(0,8)) is published under a remote ref (open PR head) — no rescue branch pushed, no lock. Reverting the pointer." "WARN"
                            $script:SkippedSubmoduleTips = @($script:SkippedSubmoduleTips) + [pscustomobject]@{
                                Path    = $SubmodulePath
                                Commit  = $NewHead
                                Verdict = 'OnRemote'
                            }
                        }
                        if ($AlreadyDelivered) {
                            # Distinct from the rescue lines (WORK PRESERVED / RESCUE OK): here nothing
                            # is pushed and nothing is left to review.
                            Write-Log "ALREADY DELIVERED (#5347): submodule '$SubmodulePath' HEAD $($NewHead.Substring(0,8)) carries $AheadCount commit(s) not on origin/main — déjà livré (contenu présent sur origin/main): every file they touch is identical to origin/main. No rescue branch pushed, no review needed; reverting the pointer." "WARN"
                            $script:SkippedSubmoduleTips = @($script:SkippedSubmoduleTips) + [pscustomobject]@{
                                Path    = $SubmodulePath
                                Commit  = $NewHead
                                Verdict = 'Delivered'
                            }
                        }
                        # #5450: remember what the run leaves here before the revert. The tip
                        # pushed by the run (the head of the PR it opened itself) cannot be
                        # read from this checkout afterwards; the interrupted-delivery pass
                        # needs it to tie that PR to this run.
                        # Best effort, and it must never keep the revert below from running
                        # (review of rx#5465): `git submodule update` leaves a DETACHED checkout,
                        # which has no branch name (git prints nothing), and the pointer reset
                        # is what keeps the auto-commit free of a phantom submodule commit.
                        # A detached tip is recorded with an empty branch: its commit is the provenance.
                        $TipBranch = ''
                        try {
                            $TipBranch = [string]((& cmd /c "git -C ""$WorktreePath/$SubmodulePath"" branch --show-current 2>nul") | Select-Object -First 1)
                            if ($null -eq $TipBranch) { $TipBranch = '' }
                            $TipBranch = $TipBranch.Trim()
                        } catch {
                            Write-Log "REVERTED TIP (#5450): branch name of submodule '$SubmodulePath' not read: $_" "WARN"
                            $TipBranch = ''
                        }
                        try {
                            $RecordedTips = @($script:RevertedSubmoduleTips | Where-Object { $_ })
                            $script:RevertedSubmoduleTips = $RecordedTips + [pscustomobject]@{
                                Path   = $SubmodulePath
                                Branch = $TipBranch
                                Commit = $NewHead
                            }
                        } catch {
                            Write-Log "REVERTED TIP (#5450): tip of submodule '$SubmodulePath' not recorded (the revert runs all the same): $_" "WARN"
                        }
                        # Reset submodule to origin/main (discard local commit — preserved above if real work)
                        & cmd /c "git -C ""$WorktreePath/$SubmodulePath"" reset --hard origin/main 2>&1" | Out-Null
                        $ResetPaths += $SubmodulePath
                    } else {
                        # Guard #1799: Regression detection — reset if submodule HEAD is behind the
                        # base branch's recorded pointer. Prevents auto-commit from capturing backward
                        # submodule moves that ARE on origin/main (phantom guard misses these).
                        $BasePointer = (& cmd /c "git -C ""$WorktreePath"" ls-tree origin/main -- ""$SubmodulePath"" 2>&1") | Select-Object -First 1
                        if ($BasePointer -match '([a-f0-9]{40})') {
                            $BaseSha = $Matches[1]
                            if ($NewHead -ne $BaseSha) {
                                # Check if NewHead is an ancestor of BaseSha (= behind = regression)
                                & cmd /c "git -C ""$WorktreePath/$SubmodulePath"" merge-base --is-ancestor $NewHead $BaseSha 2>&1" | Out-Null
                                if ($LASTEXITCODE -eq 0) {
                                    Write-Log "REGRESSION DETECTED (#1799): Submodule '$SubmodulePath' HEAD $($NewHead.Substring(0,8)) is behind base $($BaseSha.Substring(0,8)). Resetting." "WARN"
                                    & cmd /c "git -C ""$WorktreePath/$SubmodulePath"" reset --hard $BaseSha 2>&1" | Out-Null
                                    $ResetPaths += $SubmodulePath
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    catch {
        Write-Log "Reset-PhantomSubmodulePointers error: $_" "WARN"
    }
    return $ResetPaths
}

function Get-WorktreeLiveProcesses {
    <#
    .SYNOPSIS
    Processes whose command line references this path — the witness that a tree is in use.

    .DESCRIPTION
    #5289: a submodule worktree can be clean and have no parent worktree yet still be
    the code a live scheduler/grain is executing from (measured ai-01, 2026-12-10:
    the nb_coder scheduler ran from D:/Production/nbcoder/harness-04778b19 when the
    worker removed it; it would have died at its next grain on a missing script).
    A clean `git status` says nothing about that.

    Windows only (Win32_Process is the only portable-enough source of command lines):
    on other hosts it returns nothing, so the caller keeps its previous behaviour.
    Paths are compared with '/' separators, case-insensitively — Windows paths are.
    Known limit: only processes whose COMMAND LINE contains the path are seen; a process
    started elsewhere whose cwd is inside the tree is invisible (review rx#5405).

    On a failed scan the list carries a sentinel entry (ProcessId -1, Name 'probe-failed')
    so the caller refuses the removal instead of reading "nothing found" (#5289 review).

    .OUTPUTS
    Objects with ProcessId and Name, one per live process referencing the path.
    #>
    param([string]$Path)

    $result = @()
    $hostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')
    if (-not $hostIsWindows -or -not $Path) { return $result }

    $needle = ($Path -replace '\\', '/').TrimEnd('/')
    if (-not $needle) { return $result }

    try {
        foreach ($proc in Get-CimInstance Win32_Process -ErrorAction Stop) {
            # The worker itself carries the repository path, not the worktree path;
            # excluding our own pid keeps the check honest without a wider rule.
            if ($proc.ProcessId -eq $PID) { continue }
            if (-not $proc.CommandLine) { continue }
            $cmd = $proc.CommandLine -replace '\\', '/'
            if ($cmd.IndexOf($needle, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
                $result += [PSCustomObject]@{ ProcessId = $proc.ProcessId; Name = $proc.Name }
            }
        }
    } catch {
        # Fail CLOSED: a failed scan must never look like "nothing found". The sentinel
        # entry makes the caller refuse the removal (rx#5405).
        $result += [PSCustomObject]@{ ProcessId = -1; Name = 'probe-failed' }
    }
    return $result
}

function Remove-NestedSubmoduleWorktrees {
    <#
    .SYNOPSIS
    Removes worktrees created inside submodule working trees by agents.

    .DESCRIPTION
    Guard #2123: Agents (Claude/Roo) sometimes create worktrees inside a submodule's
    working tree (e.g. mcps/internal/.claude/worktrees/wt-foo). These nested worktrees
    leak their files as "untracked" into the parent repo, causing 100k+ git notifications.

    This function detects and removes registered worktrees whose path is inside a submodule
    directory, preserving the branches (worktree remove keeps the ref).

    Called at worker startup to ensure a clean state.

    Since #5289 no removal is forced over a worktree that is locked (`git worktree lock`),
    dirty, or referenced by a live process — in either registry (parent or submodule).
    -ReportOnly names the candidates in the log and touches nothing (the worker passes -DryRun).

    .OUTPUTS
    Number of nested worktrees removed (0 in -ReportOnly mode).
    #>
    param(
        [string]$RepoRoot,
        # #5289 (3/3): report-only. No unlink, no removal, no prune, no recursive delete:
        # each eligible candidate is named in the log. The worker passes its own -DryRun.
        [switch]$ReportOnly
    )

    $RemovedCount = 0
    try {
        # Get submodule paths
        $SubmodulePaths = @((& cmd /c "git -C ""$RepoRoot"" config --file .gitmodules --get-regexp path 2>&1") |
            Where-Object { $_ -is [string] -and $_ -match '^submodule\.\S+\.path\s+(.+)$' } |
            ForEach-Object { $Matches[1] })

        if ($SubmodulePaths.Count -eq 0) { return $RemovedCount }

        # List registered worktrees.
        # #5289 (round 2): keep the whole porcelain so a `locked` line on a worktree
        # registered in THIS repository is read too — the loop below forces those out.
        $parentPorcelain = @((& cmd /c "git -C ""$RepoRoot"" worktree list --porcelain 2>&1") |
            Where-Object { $_ -is [string] })
        $WorktreeList = @($parentPorcelain |
            Where-Object { $_ -match '^worktree\s+(.+)$' } |
            ForEach-Object { $Matches[1] })
        $parentLocked = @{}
        $parentCurrent = $null
        foreach ($parentLine in $parentPorcelain) {
            if ($parentLine -match '^worktree\s+(.+)$') { $parentCurrent = $Matches[1]; continue }
            if ($parentLine -match '^locked\b\s*(.*)$' -and $parentCurrent) {
                $parentReason = if ($Matches[1]) { $Matches[1] } else { 'no reason given' }
                $parentLocked[($parentCurrent -replace '\\', '/')] = $parentReason
            }
        }
        # Worktrees -ReportOnly names as candidates. That mode touches nothing, so the
        # sweep at the end of this function subtracts them from what is still registered:
        # its report must say of the sweep what the execution would do (#5289 round 2).
        # The execution keeps no such list — it asks git what is registered (see the sweep).
        $NamedCandidates = @{}

        foreach ($wtPath in $WorktreeList) {
            # Skip the main worktree
            if ($wtPath -eq $RepoRoot) { continue }

            foreach ($smPath in $SubmodulePaths) {
                $fullSmPath = Join-Path $RepoRoot $smPath
                # Normalize paths for comparison
                $normalizedWt = $wtPath -replace '\\', '/'
                $normalizedSm = $fullSmPath -replace '\\', '/'

                if ($normalizedWt.StartsWith("$normalizedSm/") -or $normalizedWt.StartsWith("$normalizedSm\")) {
                    Write-Log "NESTED WORKTREE DETECTED (#2123): '$wtPath' inside submodule '$smPath'." "WARN"

                    # #5289 (round 2): the three guards of the submodule loop below, same order.
                    # A nested worktree is a defect (#2123), but a locked, dirty or in-use one
                    # is its owner's to clear: this loop used to force-remove it blind.
                    if ($parentLocked.ContainsKey($normalizedWt)) {
                        Write-Log "LOCKED nested worktree '$wtPath' ($($parentLocked[$normalizedWt])) -- NOT removed (#5289)" "WARN"
                        continue
                    }

                    $prevPref = $ErrorActionPreference
                    $ErrorActionPreference = "Continue"
                    $wtStatus = @(& cmd /c "git -C ""$wtPath"" status --porcelain 2>nul")
                    $wtStatusRc = $LASTEXITCODE
                    # #5451: a failed `git status` says nothing about the tree -- read it as "cannot tell", never as "clean".
                    if ($wtStatusRc -ne 0) {
                        $ErrorActionPreference = $prevPref
                        Write-Log "git status failed for '$wtPath' (rc=$wtStatusRc) -- NOT removed" "WARN"
                        continue
                    }
                    if ($wtStatus.Count -gt 0) {
                        $ErrorActionPreference = $prevPref
                        Write-Log "DIRTY nested worktree '$wtPath' ($($wtStatus.Count) uncommitted change(s)) -- NOT removed, left for its owner" "WARN"
                        continue
                    }

                    $wtLiveUsers = @(Get-WorktreeLiveProcesses -Path $wtPath)
                    if (@($wtLiveUsers | Where-Object { $_.ProcessId -eq -1 }).Count -gt 0) {
                        $ErrorActionPreference = $prevPref
                        Write-Log "process probe failed for nested worktree '$wtPath' -- NOT removed (probe failed, #5289)" "WARN"
                        continue
                    }
                    if ($wtLiveUsers.Count -gt 0) {
                        $ErrorActionPreference = $prevPref
                        $wtLiveNames = ($wtLiveUsers | ForEach-Object { "$($_.Name)($($_.ProcessId))" }) -join ', '
                        Write-Log "IN USE nested worktree '$wtPath' (live process: $wtLiveNames) -- NOT removed (#5289)" "WARN"
                        continue
                    }

                    if ($ReportOnly) {
                        $ErrorActionPreference = $prevPref
                        Write-Log "WOULD REMOVE nested worktree (#2123): '$wtPath' inside submodule '$smPath' -- report only, nothing was touched (#5289)" "WARN"
                        $NamedCandidates[$normalizedWt] = $true
                        continue
                    }

                    Write-Log "Removing nested worktree (#2123): '$wtPath' (inside submodule '$smPath')." "WARN"
                    if (-not (Remove-WorktreeReparsePoints $wtPath)) {
                        $ErrorActionPreference = $prevPref
                        Write-Log "Nested worktree NOT removed (a junction could not be unlinked): $wtPath" "WARN"
                        continue
                    }
                    & cmd /c "git -C ""$RepoRoot"" worktree remove --force ""$wtPath"" 2>&1" | Out-Null
                    $ErrorActionPreference = $prevPref

                    if ($LASTEXITCODE -eq 0) {
                        Write-Log "Removed nested worktree: $wtPath" "INFO"
                        $RemovedCount++
                    } else {
                        # Deregister even if directory deletion fails (Windows rmdir issue)
                        & cmd /c "git -C ""$RepoRoot"" worktree prune 2>&1" | Out-Null
                        Write-Log "Worktree deregistered (directory may remain): $wtPath" "WARN"
                        $RemovedCount++
                    }
                }
            }
        }

        # Also check submodule worktrees (worktrees registered in submodule repos)
        # #2501 Fix: Only remove submodule worktrees whose PARENT worktree no longer exists.
        # Submodule checkouts inside legitimate parent worktrees are NOT orphans.
        foreach ($smPath in $SubmodulePaths) {
            $fullSmPath = Join-Path $RepoRoot $smPath
            if (-not (Test-Path $fullSmPath)) { continue }

            $smGitDir = Join-Path $RepoRoot ".git/modules/$smPath"
            if (-not (Test-Path $smGitDir)) { continue }

            # List submodule worktrees using the submodule's git dir.
            # #5289: keep the whole porcelain so `locked` lines (git worktree lock)
            # are seen too — an owner who locked a tree asked for it to survive.
            $smPorcelain = @((& cmd /c "git --git-dir ""$smGitDir"" worktree list --porcelain 2>&1") |
                Where-Object { $_ -is [string] })
            $smWorktrees = @($smPorcelain |
                Where-Object { $_ -match '^worktree\s+(.+)$' } |
                ForEach-Object { $Matches[1] })
            $smLocked = @{}
            $smCurrent = $null
            foreach ($smLine in $smPorcelain) {
                if ($smLine -match '^worktree\s+(.+)$') { $smCurrent = $Matches[1]; continue }
                if ($smLine -match '^locked\b\s*(.*)$' -and $smCurrent) {
                    $smReason = if ($Matches[1]) { $Matches[1] } else { 'no reason given' }
                    $smLocked[($smCurrent -replace '\\', '/')] = $smReason
                }
            }

            # Build set of valid parent worktree paths (for orphan detection)
            $ValidParentPaths = @($WorktreeList | ForEach-Object {
                if ($_ -eq $RepoRoot) { $RepoRoot }
                else { $_ }
            }) -replace '\\', '/'

            foreach ($smWtPath in $smWorktrees) {
                # Skip the main submodule checkout
                $normalizedSmWt = $smWtPath -replace '\\', '/'
                $normalizedSm = $fullSmPath -replace '\\', '/'

                if ($normalizedSmWt -eq $normalizedSm) { continue }

                # #2501: Check if this submodule worktree lives inside a still-valid parent worktree.
                # If the parent worktree still exists, this submodule checkout is legitimate — skip it.
                $ParentStillExists = $false
                foreach ($parentPath in $ValidParentPaths) {
                    if ($normalizedSmWt.StartsWith("$parentPath/") -or $normalizedSmWt.StartsWith("$parentPath\")) {
                        $ParentStillExists = $true
                        break
                    }
                }

                if ($ParentStillExists) {
                    Write-Log "Submodule worktree '$smWtPath' has valid parent — skipping (#2501)" "DEBUG"
                    continue
                }

                # #5289 (1/2): `git worktree lock` is the explicit protection path an
                # owner can take for a production tree. Locked ⇒ never an orphan here.
                if ($smLocked.ContainsKey($normalizedSmWt)) {
                    Write-Log "LOCKED submodule worktree '$smWtPath' ($($smLocked[$normalizedSmWt])) -- NOT removed (#5289)" "WARN"
                    continue
                }

                $prevPref = $ErrorActionPreference
                $ErrorActionPreference = "Continue"

                # Ne JAMAIS forcer le retrait d'un worktree qui porte du travail non commite.
                # worktree-lifecycle.md l'ecrit deja pour la main humaine : "worktree remove refuse
                # un worktree avec modifications non commitees sans --force. Ce refus est une
                # protection" -- le --force ci-dessous la contournait sans le savoir.
                # Mesure (ai-01, 2026-09-06) : le correctif client PG #2427 et ses tests ont ete
                # detruits ici, dans D:/roo-extensions-wt/wt-pg-highwater. Ce placement n'etait pas
                # une erreur : .claude/rules/pr-mandatory.md le prescrit ("OK : ../roo-extensions-wt/
                # wt-foo, en dehors du repo") et create-worktree.ps1 le produit par defaut. Comme la
                # seule provenance reconnue legitime ci-dessus est "imbrique dans un worktree parent"
                # (le motif du worker lui-meme), tout worktree conforme a la regle est orphelin par
                # construction. On ne corrige pas la classification -- on cesse de passer outre la
                # protection native : ca suffit, et ca ne se perime pas si un placement s'ajoute.
                # Un worktree PROPRE reste retire exactement comme avant : aucune regression #2123.
                $smWtStatus = @(& cmd /c "git -C ""$smWtPath"" status --porcelain 2>nul")
                $smWtStatusRc = $LASTEXITCODE
                # #5451: a failed `git status` says nothing about the tree -- read it as "cannot tell", never as "clean".
                if ($smWtStatusRc -ne 0) {
                    $ErrorActionPreference = $prevPref
                    Write-Log "git status failed for '$smWtPath' (rc=$smWtStatusRc) -- NOT removed" "WARN"
                    continue
                }
                if ($smWtStatus.Count -gt 0) {
                    $ErrorActionPreference = $prevPref
                    Write-Log "DIRTY submodule worktree '$smWtPath' ($($smWtStatus.Count) uncommitted change(s)) -- NOT removed, left for its owner" "WARN"
                    continue
                }

                # #5289 (2/2): a CLEAN tree can still be the code a live process is
                # executing from — `git status` cannot see that. The measured loss
                # (ai-01, 2026-12-10) was exactly this: detached tree at the pinned
                # commit, scheduler running from it, removed in the same second.
                $smLiveUsers = @(Get-WorktreeLiveProcesses -Path $smWtPath)
                if (@($smLiveUsers | Where-Object { $_.ProcessId -eq -1 }).Count -gt 0) {
                    $ErrorActionPreference = $prevPref
                    Write-Log "process probe failed for submodule worktree '$smWtPath' -- NOT removed (probe failed, #5289)" "WARN"
                    continue
                }
                if ($smLiveUsers.Count -gt 0) {
                    $ErrorActionPreference = $prevPref
                    $smLiveNames = ($smLiveUsers | ForEach-Object { "$($_.Name)($($_.ProcessId))" }) -join ', '
                    Write-Log "IN USE submodule worktree '$smWtPath' (live process: $smLiveNames) -- NOT removed (#5289)" "WARN"
                    continue
                }

                if ($ReportOnly) {
                    $ErrorActionPreference = $prevPref
                    Write-Log "ORPHAN SUBMODULE WORKTREE (#2123): '$smWtPath' (parent worktree gone). WOULD remove -- report only, nothing was touched (#5289)" "WARN"
                    $NamedCandidates[$normalizedSmWt] = $true
                    continue
                }

                Write-Log "ORPHAN SUBMODULE WORKTREE (#2123): '$smWtPath' (parent worktree gone). Removing." "WARN"
                if (-not (Remove-WorktreeReparsePoints $smWtPath)) {
                    $ErrorActionPreference = $prevPref
                    continue
                }
                & cmd /c "git --git-dir ""$smGitDir"" worktree remove --force ""$smWtPath"" 2>&1" | Out-Null
                $ErrorActionPreference = $prevPref

                if ($LASTEXITCODE -eq 0) {
                    Write-Log "Removed orphan submodule worktree: $smWtPath" "INFO"
                    $RemovedCount++
                } else {
                    & cmd /c "git --git-dir ""$smGitDir"" worktree prune 2>&1" | Out-Null
                    Write-Log "Submodule worktree deregistered: $smWtPath" "WARN"
                    $RemovedCount++
                }
            }

            # Clean up leftover directories inside submodule .claude/worktrees/
            # Only a directory holding NO still-registered worktree is swept (#5289 round 2):
            # the loops above KEEP locked, dirty, in-use and valid-parent worktrees, and a
            # recursive Remove-Item descends into them — "always safe to clean" was false
            # for each of those (review rx#5405). Unregistered leftovers are swept as before.
            $smWtDir = Join-Path $fullSmPath ".claude\worktrees"
            if (Test-Path $smWtDir) {
                # What is still registered is asked to git here, not read off the loops: a
                # forced removal that failed is no proof that its worktree left the registry,
                # and a failed listing must not read as "nothing registered here".
                $sweepParentPorcelain = @((& cmd /c "git -C ""$RepoRoot"" worktree list --porcelain 2>&1") |
                    Where-Object { $_ -is [string] })
                $sweepParentRc = $LASTEXITCODE
                $sweepSmPorcelain = @((& cmd /c "git --git-dir ""$smGitDir"" worktree list --porcelain 2>&1") |
                    Where-Object { $_ -is [string] })
                $sweepSmRc = $LASTEXITCODE
                $normalizedSmWtDir = ($smWtDir -replace '\\', '/') + '/'
                # -ReportOnly touched nothing: the candidates it named are subtracted, so its
                # report says of the sweep what the execution would do.
                $keptUnderDir = @(@($sweepParentPorcelain) + @($sweepSmPorcelain) |
                    Where-Object { $_ -match '^worktree\s+(.+)$' } |
                    ForEach-Object { $Matches[1] } |
                    ForEach-Object { $_ -replace '\\', '/' } |
                    Where-Object {
                        $_.StartsWith($normalizedSmWtDir, [System.StringComparison]::OrdinalIgnoreCase) -and
                        (-not $ReportOnly -or -not $NamedCandidates.ContainsKey($_))
                    } |
                    Select-Object -Unique)
                if ($sweepParentRc -ne 0 -or $sweepSmRc -ne 0) {
                    Write-Log "Nested worktree directory NOT cleaned '$smWtDir': worktree listing failed (parent rc=$sweepParentRc, submodule rc=$sweepSmRc), cannot tell what is registered under it (#5289)" "WARN"
                } elseif ($keptUnderDir.Count -gt 0) {
                    Write-Log "Nested worktree directory NOT cleaned '$smWtDir': $($keptUnderDir.Count) worktree(s) still registered under it ($($keptUnderDir -join ', ')) (#5289)" "WARN"
                } elseif ($ReportOnly) {
                    Write-Log "WOULD clean up nested worktree directory -- report only, nothing was touched (#5289): $smWtDir" "WARN"
                } elseif (Remove-WorktreeReparsePoints $smWtDir) {
                    Write-Log "Cleaning up nested worktree directory: $smWtDir" "INFO"
                    Remove-Item -LiteralPath $smWtDir -Recurse -Force -ErrorAction SilentlyContinue
                    $RemovedCount++
                }
            }
        }

        if ($RemovedCount -gt 0) {
            Write-Log "Removed $RemovedCount nested worktree(s). Run 'git status' to verify clean state." "INFO"
        }
    }
    catch {
        Write-Log "Remove-NestedSubmoduleWorktrees error: $_" "WARN"
    }
    return $RemovedCount
}

function Test-WorktreeHasChanges {
    <#
    .SYNOPSIS
    Checks if the worktree branch has changes relative to main.
    Auto-commits any uncommitted changes before checking.
    #>
    param(
        [string]$WorktreePath,
        # #5708: time-limit preservation. Keep submodule pointers already committed
        # on their unfinished branches and mark the parent commit [UNFINISHED].
        [switch]$Unfinished
    )

    try {
        Push-Location $WorktreePath
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Guard: the folder must still BE a git worktree. One the session removed
        # (deregistered, emptied down to its folder) lives INSIDE the main checkout
        # (.claude/worktrees/...): with no .git entry of its own, git walks up and every
        # command below runs against the MAIN checkout, auto-committing its dirty files
        # onto `main`. Measured 29/09 on ai-01 (worker-20260929-124410.log l.148-149):
        # dd4c92a4 committed a local .vscode/settings.json on the main checkout's `main`.
        # Tested on the .git entry, not on a path comparison: every linked worktree root
        # has one, so a valid worktree is never refused — a refusal makes both callers
        # remove the worktree.
        $Here = (Get-Location).ProviderPath
        if (-not (Test-Path -LiteralPath (Join-Path $Here '.git'))) {
            Write-Log "REFUSED auto-commit: '$Here' has no .git entry - no longer a git worktree, git would address the enclosing checkout" "ERROR"
            Pop-Location
            $ErrorActionPreference = $prevPref
            return $false
        }

        # Guard #1156 v2 (ROOT FIX): Reset phantom submodule pointers BEFORE auto-commit.
        # This prevents side-effect submodule mutations (npm install, tests, lint) from
        # being captured in auto-commits when the submodule commit was never pushed.
        # Addresses the root cause — phantom pointers should never enter git history.
        $ResetPaths = @()
        if (-not $Unfinished) {
            $ResetPaths = Reset-PhantomSubmodulePointers -WorktreePath $WorktreePath
            if ($ResetPaths.Count -gt 0) {
                Write-Log "Reverted $($ResetPaths.Count) phantom submodule pointer(s) before auto-commit: $($ResetPaths -join ', ')" "INFO"
            }
        } else {
            Write-Log "Time-limit preservation: submodule pointers left as committed locally (#5708)" "INFO"
        }

        # Guard #1913: Staleness check — refuse auto-commit if branch is far behind origin/main.
        # Prevents regression like b3a785e9 where worker auto-committed on obsolete branch.
        try {
            & cmd /c "git fetch origin main 2>&1" | Out-Null
            $BehindCount = (& cmd /c "git -C ""$WorktreePath"" rev-list HEAD..origin/main --count 2>&1").Trim()
            if ($BehindCount -match '^\d+$' -and [int]$BehindCount -gt 50) {
                Write-Log "REFUSED auto-commit: branch is $BehindCount commits behind origin/main — manual rebase required (#1913)" "ERROR"
                Pop-Location
                $ErrorActionPreference = $prevPref
                return $false
            }
        }
        catch {
            Write-Log "Staleness check failed (non-fatal): $_" "WARN"
        }

        # Auto-commit any uncommitted changes left by Claude
        # Guard #1156: Filter out non-essential files (logs, temp, local) before auto-commit
        $Uncommitted = (& cmd /c "git status --porcelain 2>&1") | Where-Object { $_ -is [string] }
        if ($Uncommitted) {
            # Filter: exclude paths that should NOT trigger a PR
            # Guard #1156: logs, temp, local
            # Guard #1526: parasite files from worker sessions
            $NonEssentialPatterns = @(
                '\.claude/logs/',
                '\.claude/local/',
                '\.claude/worktrees/',
                'outputs/scheduling/',
                '\.env$',
                '\.env\.',                                       # #5708: .env.local, .env.production…
                '\.log$',
                '^[\?\s][^\s]+[\s]+C$',                           # Empty single-char file "C" (parasite)
                '^[\?\s][^\s]+[\s]+D$',                           # Empty single-char file "D" (parasite)
                '\.shared-state-test-',                            # Test artifact directories
                'git-archaeology-.*\.md$',                         # Misplaced archaeology docs (root)
                'debug_.*\.js$',                                   # Debug scripts left by workers
                'debug_.*\.ps1$',                                  # Debug scripts left by workers
                'demo-test\.ps1$',                                 # Demo test scripts
                'simple-test\.ps1$',                               # Simple test scripts
                'test-match\.ps1$',                                # Test match scripts
                'final-test\.ps1$',                                # Final test scripts
                'regex-test\.txt$',                                # Regex test artifacts
                '^.. "?\$[A-Za-z_{]',                               # Path under an unexpanded shell variable (literal `$TEMP/`, #3969)
                'mcps/external/win-cli/config/win_cli_config\.json' # Config only coordinator should change
            )
            $EssentialChanges = @($Uncommitted | Where-Object {
                $line = $_
                $isNonEssential = $false
                foreach ($pat in $NonEssentialPatterns) {
                    if ($line -match $pat) { $isNonEssential = $true; break }
                }
                # Guard #1526: reject files <5 bytes (parasite single-char files like "C", "D")
                if (-not $isNonEssential) {
                    $filePath = $line -replace '^[^\s]+\s+', ''
                    if ($filePath -and (Test-Path $filePath -PathType Leaf)) {
                        $fsize = (Get-Item $filePath).Length
                        if ($fsize -lt 5) { $isNonEssential = $true }
                    }
                }
                # #5708 (revue indépendante du 23/12): le commit de préservation
                # ne doit jamais embarquer un secret. Les fichiers exclus restent
                # SUR LE DISQUE (rien n'est supprimé) et sont nommés dans le
                # journal — la reprise les retrouvera dans le worktree.
                if (-not $isNonEssential -and $Unfinished) {
                    foreach ($secretPat in @(
                        '\.env($|\.)', '\.(key|pem|p12|pfx|asc|gpg)$', '(^|/)\.npmrc$',
                        '(^|/)credentials(\.json)?$', '(^|/)id_(rsa|ed25519|dsa|ecdsa)$'
                    )) {
                        if ($line -match $secretPat) {
                            $isNonEssential = $true
                            Write-Log "Time-limit preservation: excluded from the [UNFINISHED] commit (secret pattern, file kept on disk): $line" "WARN"
                            break
                        }
                    }
                }
                -not $isNonEssential
            })

            # Guard #1613: Detect and recover from detached HEAD before auto-commit.
            # Without this, commits on detached HEAD are orphaned and lost when the worktree is cleaned up.
            $currentRef = & cmd /c "git symbolic-ref -q HEAD 2>&1"
            if ($LASTEXITCODE -ne 0 -or -not $currentRef) {
                $recoveryBranch = "worker/recovery-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                Write-Log "WARN" "Detached HEAD detected in worktree — creating recovery branch '$recoveryBranch' to preserve work (#1613)"
                & cmd /c "git checkout -b $recoveryBranch 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                if ($LASTEXITCODE -ne 0) {
                    Write-Log "ERROR" "Failed to create recovery branch from detached HEAD — aborting commit to prevent loss (#1613)"
                    $ErrorActionPreference = $prevPref
                    return $false
                }
                # #1666 Phase A2: record the recovery branch name for [RESULT] reporting.
                $script:RecoveryBranchName = $recoveryBranch
            }

            if ($EssentialChanges.Count -gt 0) {
                Write-Log "Worktree has $($EssentialChanges.Count) essential uncommitted changes, auto-committing..." "INFO"
                # Guard #1526: selective add instead of -A to avoid staging parasite files
                # that slipped through the pattern filter (e.g., tiny <5 byte files)
                if ($Unfinished) {
                    # #5708 (revue indépendante du 23/12): le commit de préservation
                    # ne doit rien reprendre de l'index laissé par le modèle — un
                    # fichier sensible déjà indexé (ou forcé) partirait avec le
                    # commit alors que le filtre l'exclut. On vide l'index (reset
                    # mixed : les fichiers restent sur le disque, rien n'est perdu)
                    # puis on ne stage que les chemins ESSENTIELS filtrés.
                    & cmd /c "git reset -q 2>&1" | Out-Null
                }
                foreach ($change in $EssentialChanges) {
                    if ($Unfinished) {
                        $filePath = $change -replace '^..\s+', ''
                        if ($filePath -match ' -> ') { $filePath = ($filePath -split ' -> ')[-1] }
                        $filePath = $filePath.Trim('"')
                    } else {
                        $filePath = $change -replace '^[^\s]+\s+', ''
                    }
                    if ($filePath) {
                        & cmd /c "git add ""$filePath"" 2>&1" | Out-Null
                    }
                }
                # Also stage any tracked modifications that git add -A would catch
                # Guard #1799: Exclude submodule paths — workers should never commit submodule pointer changes.
                if (-not $Unfinished) {
                    & cmd /c "git add -u -- "":!mcps"" "":!roo-code"" 2>&1" | Out-Null
                }
                # #5708: aucun `git add -u` global dans le chemin de préservation :
                # il reprendrait TOUTE modification suivie, y compris un fichier
                # sensible que le filtre vient d'écarter. Le stage sélectif
                # ci-dessus suffit (il couvre les modifications suivies comme
                # les nouveaux fichiers) et le gitlink du sous-module est
                # picked up par son chemin.
                # Two -m flags: git joins them with a blank line, byte-identical to the
                # previous single multiline -m (which cannot cross the cmd.exe layer).
                # Lane-signature (#4827 review ai-01 3b, r2): the auto-commit must
                # carry the Lane: trailer, computed by THIS script — after
                # ENFORCED_SINCE an unsigned auto-commit reddens the lane's own PR.
                # Machine is LOWERCASED ($env:COMPUTERNAME is uppercase; the guard's
                # LANE_RE is case-sensitive) and the workspace is the MAIN checkout's
                # leaf ($RepoRoot) — NOT the worktree leaf, which is a wt-* name.
                $workerMachine = "${env:COMPUTERNAME}".ToLower()
                $workerLane = "${workerMachine}:$(Split-Path $RepoRoot -Leaf)"
                if ($Unfinished) {
                    & cmd /c "git commit -m ""chore(worker): [UNFINISHED] work preserved after the time limit (#5708)"" -m ""Co-Authored-By: Claude-Code <noreply@anthropic.com>"" -m ""Lane: $workerLane"" 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                } else {
                    & cmd /c "git commit -m ""chore: Auto-commit uncommitted worker changes"" -m ""Co-Authored-By: Claude-Code <noreply@anthropic.com>"" -m ""Lane: $workerLane"" 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                }

                # #1666 Phase A2 Guard A2.1: Post-commit verification.
                # Even with Guard #1613 firing, verify HEAD is now attached AND the commit is reachable
                # from a named branch. If not, we would silently lose the work on worktree cleanup.
                $postCommitRef = & cmd /c "git symbolic-ref -q HEAD 2>&1"
                if ($LASTEXITCODE -ne 0 -or -not $postCommitRef) {
                    Write-Log "CRITICAL: Post-commit verification failed — HEAD still detached after auto-commit. Work WILL be lost on worktree cleanup. (#1666 A2)" "ERROR"
                    # Last-ditch rescue: create a second recovery branch from the orphan commit.
                    $orphanCommit = (& cmd /c "git rev-parse HEAD 2>&1").Trim()
                    $rescueBranch = "worker/rescue-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                    Write-Log "Attempting rescue: creating branch '$rescueBranch' from orphan commit $orphanCommit" "WARN"
                    & cmd /c "git branch $rescueBranch $orphanCommit 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                    if ($LASTEXITCODE -eq 0) {
                        & cmd /c "git checkout $rescueBranch 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                        $script:RecoveryBranchName = $rescueBranch
                        Write-Log "RESCUE OK: work now on '$rescueBranch'. Will be reported in [RESULT]." "WARN"
                    } else {
                        Write-Log "RESCUE FAILED. Coordinator must manually reflog-recover commit $orphanCommit within 30 days." "ERROR"
                        $ErrorActionPreference = $prevPref
                        return $false
                    }
                }

                $postCommitSha = (& cmd /c "git rev-parse HEAD 2>&1").Trim()
                $commitBranches = @((& cmd /c "git branch --contains $postCommitSha 2>&1") | Where-Object { $_ -is [string] -and $_ -notmatch '^fatal:' })
                if ($commitBranches.Count -eq 0) {
                    Write-Log "CRITICAL: Commit $postCommitSha not reachable from any local branch. Silent-loss scenario. (#1666 A2)" "ERROR"
                    $ErrorActionPreference = $prevPref
                    return $false
                }
            } else {
                Write-Log "Worktree has only non-essential changes ($($Uncommitted.Count) files: logs/temp/local). Skipping auto-commit (#1156)." "INFO"
            }
        }

        # Check if branch has commits ahead of main
        $Ahead = (& cmd /c "git rev-list main..HEAD --count 2>&1").Trim()
        $ErrorActionPreference = $prevPref
        $HasChanges = ([int]$Ahead) -gt 0

        Write-Log "Worktree commits ahead of main: $Ahead"
        return $HasChanges
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Error checking worktree changes: $_" "WARN"
        return $false
    }
    finally {
        Pop-Location
    }
}

function Save-SubmoduleCommittedTip {
    <#
    .SYNOPSIS
    Names the submodule commits the model made itself before the limit (#5708).

    .DESCRIPTION
    A worker submodule sits on a detached HEAD: a commit made there hangs on no
    branch. When the tip holds commits that no remote has, a detached tip (or one
    on main/master) gets a local worker-unfinished/ branch. Returns the record the
    issue comment prints, or $null when there is nothing of its own to keep.
    #>
    param([string]$SubPath, [string]$SubmodulePath, [string]$TaskSlug)

    $Unpushed = (@(& cmd /c "git -C ""$SubPath"" rev-list --count HEAD --not --remotes 2>&1") | Select-Object -First 1)
    if ($LASTEXITCODE -ne 0 -or "$Unpushed" -notmatch '^\d+$') {
        return [pscustomobject]@{
            Path = $SubmodulePath; Branch = ''; Commit = ''; Success = $false
            Error = "unpushed commits unreadable: $Unpushed"
        }
    }
    if ([int]$Unpushed -eq 0) { return $null }

    $Tip = (@(& cmd /c "git -C ""$SubPath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
    $Tip = "$Tip".Trim()
    $TipBranch = (@(& cmd /c "git -C ""$SubPath"" branch --show-current 2>&1") | Select-Object -First 1)
    $TipBranch = "$TipBranch".Trim()
    if (-not $TipBranch -or $TipBranch -in @('main', 'master')) {
        $TipBranch = "worker-unfinished/$TaskSlug-$($SubmodulePath -replace '[^A-Za-z0-9._-]', '-')-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        & cmd /c "git -C ""$SubPath"" checkout -b $TipBranch 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
        if ($LASTEXITCODE -ne 0) {
            return [pscustomobject]@{
                Path = $SubmodulePath; Branch = ''; Commit = $Tip; Success = $false
                Error = "could not create branch $TipBranch"
            }
        }
    }
    Write-Log "Time-limit preservation: submodule '$SubmodulePath' holds $Unpushed unpushed commit(s) made by the model, tip $(Get-Sha8 $Tip) on branch '$TipBranch' (local only)" "WARN"
    return [pscustomobject]@{
        Path = $SubmodulePath; Branch = $TipBranch; Commit = $Tip; Success = $true; Error = $null
        ByModel = $true   # not a commit of this end phase: the parent may already point at it
    }
}

function Save-UnfinishedWork {
    <#
    .SYNOPSIS
    End-phase preservation after the internal time limit (#5708).

    .DESCRIPTION
    Commits uncommitted work in every dirty submodule on a local named branch,
    then commits the parent worktree with an [UNFINISHED] subject (including the
    updated submodule gitlink). When the model had already committed everything
    itself, an empty [UNFINISHED] commit marks the branch: the marker is what
    keeps the next run from removing the worktree and its commits. Nothing is
    pushed. The worktree is left in place for the next run. Returns a result
    object used by the report and the issue comment.
    #>
    param(
        [string]$WorktreePath,
        $Task,
        [bool]$StopFailed = $false
    )

    $Result = @{
        TimeLimitHit = $true
        StopFailed = $StopFailed
        Preserved = $false
        NoChanges = $false
        Error = $null
        Branch = ''
        Commit = ''
        BeforeCommit = ''
        WorktreePath = $WorktreePath
        SubmoduleCommits = @()
        WhatLeft = 'finish the task on this branch; the model was stopped mid-work by the time limit'
    }

    try {
        if (-not $WorktreePath -or -not (Test-Path -LiteralPath $WorktreePath)) {
            $Result.Error = 'worktree path missing'
            return $Result
        }
        $PrevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        $ParentBranch = (@(& cmd /c "git -C ""$WorktreePath"" branch --show-current 2>&1") | Select-Object -First 1)
        if ($ParentBranch) { $ParentBranch = "$ParentBranch".Trim() }
        $Result.Branch = [string]$ParentBranch
        $BeforeHead = (@(& cmd /c "git -C ""$WorktreePath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
        $Result.BeforeCommit = if ($BeforeHead) { "$BeforeHead".Trim() } else { '' }

        $SubmodulePaths = @()
        $GitModules = Join-Path $WorktreePath ".gitmodules"
        if (Test-Path -LiteralPath $GitModules) {
            $SubmodulePaths = @((& cmd /c "git -C ""$WorktreePath"" config --file .gitmodules --get-regexp path 2>&1") |
                Where-Object { $_ -is [string] -and $_ -match '^submodule\.\S+\.path\s+(.+)$' } |
                ForEach-Object { $Matches[1].Trim() })
        }

        $NonEssentialPatterns = @(
            '\.claude/logs/', '\.claude/local/', '\.claude/worktrees/',
            'outputs/scheduling/', '(^|/)\.env($|\.)', '\.log$',
            '\.shared-state-test-', 'git-archaeology-.*\.md$',
            'debug_.*\.(js|ps1)$', 'demo-test\.ps1$', 'simple-test\.ps1$',
            'test-match\.ps1$', 'final-test\.ps1$', 'regex-test\.txt$',
            # #5708 (revue indépendante du 23/12): aucun secret dans le commit
            # de préservation — le fichier reste sur le disque, il n'est pas supprimé.
            '\.(key|pem|p12|pfx|asc|gpg)$', '(^|/)\.npmrc$',
            '(^|/)credentials(\.json)?$', '(^|/)id_(rsa|ed25519|dsa|ecdsa)$',
            'mcps/external/win-cli/config/win_cli_config\.json'
        )
        $WorkerMachine = "${env:COMPUTERNAME}".ToLower()
        $WorkerLane = "${WorkerMachine}:$(Split-Path $RepoRoot -Leaf)"
        $TaskSlug = if ($Task -and $Task.id) { ([string]$Task.id -replace '[^A-Za-z0-9._-]', '-') } else { 'unknown' }

        foreach ($SubmodulePath in $SubmodulePaths) {
            $SubPath = Join-Path $WorktreePath $SubmodulePath
            if (-not (Test-Path -LiteralPath $SubPath)) { continue }
            $LocalWork = Get-SubmoduleLocalWork -SubmodulePath $SubPath -SubmoduleName $SubmodulePath
            if ($LocalWork.NotCheckedOut) { continue }
            if (-not $LocalWork.Refuse) {
                $TipRecord = Save-SubmoduleCommittedTip -SubPath $SubPath -SubmodulePath $SubmodulePath -TaskSlug $TaskSlug
                if ($TipRecord) { $Result.SubmoduleCommits += $TipRecord }
                continue
            }
            if ($LocalWork.Reason -eq 'state-unreadable') {
                $Result.SubmoduleCommits += [pscustomobject]@{
                    Path = $SubmodulePath; Branch = ''; Commit = ''; Success = $false
                    Error = "state unreadable: $($LocalWork.Detail)"
                }
                continue
            }

            $SubStatus = @(& cmd /c "git -C ""$SubPath"" status --porcelain --untracked-files=normal 2>&1" |
                Where-Object { $_ -is [string] -and $_.Trim() })
            $Essential = @($SubStatus | Where-Object {
                $line = $_
                $skip = $false
                foreach ($pat in $NonEssentialPatterns) { if ($line -match $pat) { $skip = $true; break } }
                -not $skip
            })
            if ($Essential.Count -eq 0) {
                Write-Log "Time-limit preservation: submodule '$SubmodulePath' only non-essential local entries — not committed" "INFO"
                $TipRecord = Save-SubmoduleCommittedTip -SubPath $SubPath -SubmodulePath $SubmodulePath -TaskSlug $TaskSlug
                if ($TipRecord) { $Result.SubmoduleCommits += $TipRecord }
                continue
            }

            $SubBranch = (@(& cmd /c "git -C ""$SubPath"" branch --show-current 2>&1") | Select-Object -First 1)
            if ($SubBranch) { $SubBranch = "$SubBranch".Trim() }
            if (-not $SubBranch -or $SubBranch -in @('main', 'master')) {
                $SafePath = ($SubmodulePath -replace '[^A-Za-z0-9._-]', '-')
                $SubBranch = "worker-unfinished/$TaskSlug-$SafePath-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
                & cmd /c "git -C ""$SubPath"" checkout -b $SubBranch 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                if ($LASTEXITCODE -ne 0) {
                    $Result.SubmoduleCommits += [pscustomobject]@{
                        Path = $SubmodulePath; Branch = ''; Commit = ''; Success = $false
                        Error = "could not create branch $SubBranch"
                    }
                    continue
                }
            }

            $SubBefore = (@(& cmd /c "git -C ""$SubPath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
            if ($SubBefore) { $SubBefore = "$SubBefore".Trim() }
            # #5708 (revue indépendante du 23/12): le commit de préservation du
            # sous-module ne doit rien reprendre de l'index laissé par le modèle
            # (reset mixed : les fichiers restent sur le disque, rien n'est perdu).
            & cmd /c "git -C ""$SubPath"" reset -q 2>&1" | Out-Null
            foreach ($Line in $Essential) {
                $RelPath = $Line -replace '^..\s+', ''
                if ($RelPath -match ' -> ') { $RelPath = ($RelPath -split ' -> ')[-1] }
                $RelPath = $RelPath.Trim('"')
                if (-not $RelPath) { continue }
                & cmd /c "git -C ""$SubPath"" add -- ""$RelPath"" 2>&1" | Out-Null
            }
            & cmd /c "git -C ""$SubPath"" commit -m ""chore(worker): [UNFINISHED] submodule work preserved after the time limit (#5708)"" -m ""Co-Authored-By: Claude-Code <noreply@anthropic.com>"" -m ""Lane: $WorkerLane"" 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
            $SubCommitExit = $LASTEXITCODE
            $SubAfter = (@(& cmd /c "git -C ""$SubPath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
            if ($SubAfter) { $SubAfter = "$SubAfter".Trim() }
            $SubOk = ($SubCommitExit -eq 0 -and $SubAfter -and $SubAfter -ne $SubBefore)
            $SubError = $null
            if (-not $SubOk) { $SubError = "submodule commit failed (exit $SubCommitExit)" }
            $Result.SubmoduleCommits += [pscustomobject]@{
                Path = $SubmodulePath; Branch = $SubBranch; Commit = [string]$SubAfter; Success = [bool]$SubOk
                Error = $SubError
            }
            if ($SubOk) {
                Write-Log "Time-limit preservation: submodule '$SubmodulePath' committed $(Get-Sha8 $SubAfter) on branch '$SubBranch' (local only)" "WARN"
            }
        }

        # #5708 (revue indépendante du 23/12): « la branche est en avance sur
        # main » ne prouve PAS que le commit [UNFINISHED] a été créé — si le
        # commit échoue (hook, index verrouillé) sur une branche déjà en avance,
        # la sauvegarde serait déclarée réussie alors que les modifications
        # restent non commitées. On mesure donc l'état ESSENTIEL du worktree
        # AVANT la sauvegarde et on compare HEAD avant/après.
        $StatusBefore = @(& cmd /c "git -C ""$WorktreePath"" status --porcelain --untracked-files=normal 2>&1" |
            Where-Object { $_ -is [string] -and $_.Trim() })
        $EssentialBefore = @($StatusBefore | Where-Object {
            $line = $_
            $skip = $false
            foreach ($pat in $NonEssentialPatterns) { if ($line -match $pat) { $skip = $true; break } }
            -not $skip
        })

        $ParentHasChanges = Test-WorktreeHasChanges -WorktreePath $WorktreePath -Unfinished
        $AfterHead = (@(& cmd /c "git -C ""$WorktreePath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
        if ($AfterHead) { $AfterHead = "$AfterHead".Trim() }
        if ($AfterHead -and $AfterHead -eq $Result.BeforeCommit -and $EssentialBefore.Count -eq 0) {
            # The model had committed its work itself: clean status, ordinary subject.
            # Mark the tip: the marker is what says "interrupted" to the next run, to a
            # maintenance run, and to whoever reads the branch.
            $OwnCommits = (@(& cmd /c "git -C ""$WorktreePath"" rev-list --count origin/main..HEAD 2>&1") | Select-Object -First 1)
            $TipSubject = (@(& cmd /c "git -C ""$WorktreePath"" log -1 --format=%s 2>&1") | Select-Object -First 1)
            if ("$OwnCommits" -match '^[1-9]\d*$' -and "$TipSubject" -notmatch '\[UNFINISHED\]') {
                & cmd /c "git -C ""$WorktreePath"" commit --allow-empty --only -m ""chore(worker): [UNFINISHED] work committed by the model before the time limit (#5708)"" -m ""Co-Authored-By: Claude-Code <noreply@anthropic.com>"" -m ""Lane: $WorkerLane"" 2>&1" | ForEach-Object { Write-Log "$_" "GIT" }
                if ($LASTEXITCODE -ne 0) {
                    $Result.Error = "the model's own commits are on the branch but the [UNFINISHED] marker commit failed: the next run sees them only while the branch stays unpushed"
                } else {
                    $AfterHead = (@(& cmd /c "git -C ""$WorktreePath"" rev-parse HEAD 2>&1") | Select-Object -First 1)
                    $AfterHead = "$AfterHead".Trim()
                }
            }
        }
        $Result.Commit = [string]$AfterHead
        $StatusAfter = @(& cmd /c "git -C ""$WorktreePath"" status --porcelain --untracked-files=normal 2>&1" |
            Where-Object { $_ -is [string] -and $_.Trim() })

        $SubFailed = @($Result.SubmoduleCommits | Where-Object { -not $_.Success })
        if ($Result.Error) {
            # marker commit refused: keep that reason
        } elseif ($SubFailed.Count -gt 0) {
            $Result.Error = (@($SubFailed | ForEach-Object { "$($_.Path): $($_.Error)" }) -join '; ')
        } elseif (@($Result.SubmoduleCommits | Where-Object { $_.Success -and -not $_.ByModel }).Count -gt 0 -and $AfterHead -eq $Result.BeforeCommit) {
            $Result.Error = 'submodule work committed but parent [UNFINISHED] commit was not created'
        } elseif ($EssentialBefore.Count -gt 0 -and $AfterHead -eq $Result.BeforeCommit) {
            $Result.Error = "parent [UNFINISHED] commit was not created ($($EssentialBefore.Count) essential change(s) left uncommitted)"
        } elseif (-not $ParentHasChanges -and @($Result.SubmoduleCommits | Where-Object { $_.Success }).Count -eq 0 -and $StatusAfter.Count -gt 0) {
            $Result.Error = "parent changes left uncommitted ($($StatusAfter.Count) status entries)"
        }

        if (-not $Result.Error) {
            if ($ParentHasChanges -or @($Result.SubmoduleCommits | Where-Object { $_.Success }).Count -gt 0) {
                $Result.Preserved = $true
            } else {
                $Result.NoChanges = $true
            }
        }
        $ErrorActionPreference = $PrevPref
        return $Result
    } catch {
        $Result.Error = "$_"
        Write-Log "Save-UnfinishedWork error: $_" "ERROR"
        return $Result
    }
}

function Test-AllSubmoduleCommitsOnRemote {
    <#
    .SYNOPSIS
    Verifies that all submodule commits in the worktree are on the remote.

    .DESCRIPTION
    Guard #1295 Phase 1: Pre-push validation for phantom submodule pointers.
    This is called BEFORE pushing the parent repo to ensure all submodule
    commits are reachable from origin, preventing CI failures from phantom
    submodule pointers.

    Returns $true if all submodule commits are on remote, $false otherwise.
    #>
    param([string]$WorktreePath)

    try {
        Push-Location $WorktreePath
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        Write-Log "Checking submodule commits are on remote..." "INFO"

        # Get all submodule changes in the current commit vs main
        $SubmoduleFiles = @((& cmd /c "git diff main..HEAD --name-only 2>&1") | Where-Object {
            $_ -is [string] -and ($_ -match '^(mcps/|roo-code$)')
        })

        if ($SubmoduleFiles.Count -eq 0) {
            Write-Log "No submodule changes detected" "INFO"
            return $true
        }

        foreach ($SubmodulePath in $SubmoduleFiles) {
            # Get the new submodule pointer (commit hash)
            $NewPointer = (& cmd /c "git diff main..HEAD -- ""$SubmodulePath"" 2>&1") |
                Select-String '\+Subproject commit ([a-f0-9]+)' |
                ForEach-Object { $_.Matches.Groups[1].Value }

            if ($NewPointer) {
                # Check if the commit is on origin/main of the submodule
                if (-not (Test-SubmoduleCommitOnRemote -SubmodulePath $SubmodulePath -Commit $NewPointer)) {
                    Write-Log "PHANTOM SUBMODULE COMMIT (#1295): Submodule '$SubmodulePath' pointer $($NewPointer.Substring(0,8)) is NOT on origin/main. Push BLOCKED." "ERROR"
                    Write-Log "ACTION REQUIRED: Push the submodule commit first: cd $SubmodulePath && git push origin HEAD" "ERROR"
                    return $false
                }
                Write-Log "Submodule '$SubmodulePath' commit $($NewPointer.Substring(0,8)) verified on origin/main" "INFO"
            }
        }

        return $true
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Error checking submodule commits: $_" "WARN"
        return $false
    }
    finally {
        Pop-Location
    }
}

function Push-WorktreeBranch {
    <#
    .SYNOPSIS
    Pushes the worktree branch to origin.
    #>
    param([string]$WorktreePath)

    try {
        Push-Location $WorktreePath
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Guard #1295 Phase 1: Pre-push validation for phantom submodule pointers
        # Verify all submodule commits are on remote BEFORE pushing parent repo
        $SubmodulesOk = Test-AllSubmoduleCommitsOnRemote -WorktreePath $WorktreePath
        if (-not $SubmodulesOk) {
            Write-Log "Push BLOCKED (#1295): Phantom submodule commit detected. Fix required before push." "ERROR"
            return $false
        }

        # Get current branch name
        $BranchName = (& cmd /c "git rev-parse --abbrev-ref HEAD 2>&1").Trim()

        # #1666 Phase A2 Guard A2.2: Pre-push verification.
        # If branch name is "HEAD" we are detached — pushing would fail or push to the wrong ref.
        # Earlier guards (#1613 + A2.1) should have caught this, but we defend in depth.
        if ($BranchName -eq "HEAD" -or -not $BranchName) {
            Write-Log "CRITICAL: Cannot push from detached HEAD — branch name resolved to '$BranchName'. Earlier guards failed. (#1666 A2)" "ERROR"
            $ErrorActionPreference = $prevPref
            return $false
        }

        Write-Log "Pushing branch: $BranchName"

        $pushOutput = & cmd /c "git push -u origin $BranchName 2>&1"
        $pushExitCode = $LASTEXITCODE
        $ErrorActionPreference = $prevPref

        $pushOutput | ForEach-Object { Write-Log "$_" "GIT" }

        if ($pushExitCode -ne 0) {
            Write-Log "Push failed (exit $pushExitCode)" "ERROR"
            return $false
        }

        # #1666 Phase A2 Guard A2.3: Post-push verification.
        # `git push` exit 0 is not proof the ref landed on the remote (stash/hook bypass can desync).
        # Verify the local HEAD commit is actually visible on origin/$BranchName.
        $localHead = (& cmd /c "git rev-parse HEAD 2>&1").Trim()
        $remoteLs = (& cmd /c "git ls-remote origin ""refs/heads/$BranchName"" 2>&1") | Where-Object { $_ -is [string] } | Select-Object -First 1
        if (-not $remoteLs -or $remoteLs -notmatch "^[a-f0-9]{40}\s") {
            Write-Log "CRITICAL: Post-push verification failed — 'git ls-remote origin refs/heads/$BranchName' returned nothing. (#1666 A2)" "ERROR"
            return $false
        }
        $remoteSha = ($remoteLs -split '\s+')[0]
        if ($remoteSha -ne $localHead) {
            Write-Log "WARN: remote $BranchName is at $remoteSha but local HEAD is $localHead. Push may have landed on a different ref. Recovery name: $script:RecoveryBranchName" "WARN"
            # Not a hard fail: coordinator can still recover via branch name in [RESULT] report.
        }

        Write-Log "Branch pushed successfully ($BranchName -> $remoteSha)"
        return $true
    }
    catch {
        $ErrorActionPreference = $prevPref
        Write-Log "Error pushing branch: $_" "ERROR"
        return $false
    }
    finally {
        Pop-Location
    }
}

function Get-StaleReviewers {
    <#
    .SYNOPSIS
    Pure decision core for Request-StaleReview — which reviewers owe a re-look.

    .DESCRIPTION
    Returns the logins whose LATEST qualifying review (APPROVED or
    CHANGES_REQUESTED — COMMENTED carries no verdict, PENDING is someone's
    draft) predates the head commit. A review older than the last commit is
    the reviewer's debt (pr-review-policy.md §3): new commits reopened it.
    No gh, no network — the caller owns all I/O. Fail-open to @(): an
    unparseable date never triggers a re-request.

    .OUTPUTS
    String[] — logins to re-request (self excluded: re-requesting the login
    that just pushed is a no-op addressed to ourselves).
    #>
    param([string]$ReviewsJson, [string]$HeadCommitDate, [string]$SelfLogin)

    try {
        if (-not $ReviewsJson) { return @() }
        # PS7 ConvertFrom-Json auto-converts ISO dates to [datetime],
        # keeping wall-clock time and dropping the UTC designator
        # (13:00:00Z arrives as 13:00 local — instant shifted by the
        # machine offset, enough to flip a "newer than head" verdict
        # to stale). Neutralize the detection with a sentinel and
        # parse the raw text ourselves; PS 5.1 (no auto-date) passes
        # through unchanged and strips the empty sentinel the same way.
        $SafeJson = $ReviewsJson -replace '"submitted_at"\s*:\s*"', '"submitted_at":"__TS__'
        $Reviews = ConvertFrom-Json $SafeJson
        [datetimeoffset]$HeadDto = [datetimeoffset]::MinValue
        if (-not [datetimeoffset]::TryParse($HeadCommitDate, [ref]$HeadDto)) { return @() }

        $LatestByLogin = @{}
        foreach ($rv in @($Reviews)) {
            if ($rv.state -ne 'APPROVED' -and $rv.state -ne 'CHANGES_REQUESTED') { continue }
            $login = "$($rv.user.login)"
            $rawTs = "$($rv.submitted_at)"
            if ($rawTs.StartsWith('__TS__')) { $rawTs = $rawTs.Substring(6) }
            [datetimeoffset]$dto = [datetimeoffset]::MinValue
            if (-not [datetimeoffset]::TryParse($rawTs, [ref]$dto)) { continue }
            if (-not $LatestByLogin.ContainsKey($login) -or $dto -gt $LatestByLogin[$login]) {
                $LatestByLogin[$login] = $dto
            }
        }

        $Stale = @()
        foreach ($login in @($LatestByLogin.Keys)) {
            if ($login -eq $SelfLogin) { continue }
            if ($LatestByLogin[$login] -lt $HeadDto) { $Stale += $login }
        }
        return @($Stale)
    }
    catch {
        return @()
    }
}

function Request-StaleReview {
    <#
    .SYNOPSIS
    Re-request review on a PR that just received new commits.

    .DESCRIPTION
    Called from New-WorkerPR's existing-PR branch — reached only AFTER pushing
    to a branch whose PR already exists, i.e. new commits just landed on a
    reviewed PR (typically fixes answering a CHANGES_REQUESTED). Without a
    re-request, nothing tells the reviewer their review went stale. Skips
    when review requests are already pending (never stack a second nudge).
    Never fatal: any failure logs WARN and lets the PR flow continue.

    .OUTPUTS
    None.
    #>
    param([string]$PrUrl)

    try {
        if ($PrUrl -notmatch 'github\.com/([^/]+/[^/]+)/pull/(\d+)') {
            Write-Log "Re-review skip: unrecognized PR url '$PrUrl'." "INFO"
            return
        }
        $Repo = $Matches[1]; $PrNumber = $Matches[2]

        # Lot 8 (#4150) : les deux anciennes jambes `gh pr view` (reviewRequests +
        # headRefOid) vivent dans la MÊME réponse REST — un seul appel module.
        $reviewState = Get-PullRequestReviewState -Repo $Repo -Number ([int]$PrNumber)
        if (-not $reviewState.Ok) { return }
        if (@($reviewState.ReviewerLogins).Count -gt 0) {
            Write-Log "Re-review skip: $Repo#$PrNumber already has pending review requests." "INFO"
            return
        }

        $HeadRefOid = $reviewState.HeadSha
        if (-not "$HeadRefOid".Trim()) { return }
        # Lecture REST native : pas de cmd.exe — absent sous PowerShell Core
        # Linux (CI unit-pester). Invoke-GhApiJson garde les arguments séparés,
        # donc aucune reconstruction de ligne de commande Windows n'est requise.
        $HeadDateResult = Invoke-GhApiJson -Url "repos/$Repo/commits/$($HeadRefOid.Trim())" -Jq '.commit.committer.date'
        if (-not $HeadDateResult.Ok) { return }
        $HeadDate = @($HeadDateResult.Lines)[0]
        if (-not "$HeadDate".Trim()) { return }
        $ReviewsResult = Invoke-GhApiJson -Url "repos/$Repo/pulls/$PrNumber/reviews" -Jq '.'
        if (-not $ReviewsResult.Ok) { return }
        $ReviewsJson = @($ReviewsResult.Lines) -join ''
        $SelfResult = Invoke-GhApiJson -Url 'user' -Jq '.login'
        if (-not $SelfResult.Ok) { return }
        $SelfLogin = @($SelfResult.Lines)[0]

        $Stale = Get-StaleReviewers -ReviewsJson $ReviewsJson -HeadCommitDate "$($HeadDate.Trim())" -SelfLogin "$($SelfLogin.Trim())"
        foreach ($login in @($Stale)) {
            & cmd /c "gh api -X POST ""repos/$Repo/pulls/$PrNumber/requested_reviewers"" -f ""reviewers[]=$login"" 2>&1" | Out-Null
            if ($LASTEXITCODE -eq 0) {
                Write-Log "Re-review requested from $login on $Repo#$PrNumber (review older than head commit)." "INFO"
            } else {
                Write-Log "Re-review POST failed for $login on $Repo#$PrNumber (exit $LASTEXITCODE)." "WARN"
            }
        }
    }
    catch {
        Write-Log "Request-StaleReview non-fatal failure: $_" "WARN"
    }
}

function New-WorkerPR {
    <#
    .SYNOPSIS
    Creates a GitHub Pull Request from the worktree branch.

    .DESCRIPTION
    After Claude Worker completes its task in a worktree, this function
    creates a PR targeting main for review by the coordinator.
    Part of #461 Phase 1 - worktree/PR protocol.

    .OUTPUTS
    String - PR URL if created successfully, $null otherwise
    #>
    param(
        $Task,
        [string]$WorktreePath,
        $Result,
        [string]$FinalMode
    )

    try {
        Push-Location $WorktreePath

        # Current branch name (used for #1423 remote cleanup when guards fire)
        $CurrentBranch = (& cmd /c "git rev-parse --abbrev-ref HEAD 2>&1").Trim()

        # Guard #1156: Verify the diff contains real code changes, not just auto-commits or submodule pointer moves
        $DiffFiles = @((& cmd /c "git diff main..HEAD --name-only 2>&1") | Where-Object { $_ -is [string] })

        # Guard #1156 v2 — Check 1: Block PR if ANY submodule pointer in the diff is phantom.
        # Previous version only checked when submodule was the ONLY change, allowing
        # phantom pointers to slip through when combined with other files.
        $SubmoduleFiles = @($DiffFiles | Where-Object { $_ -match '^(mcps/|roo-code$)' })
        foreach ($SubmodulePath in $SubmoduleFiles) {
            $NewPointer = (& cmd /c "git diff main..HEAD -- ""$SubmodulePath"" 2>&1") | Select-String '\+Subproject commit ([a-f0-9]+)' | ForEach-Object { $_.Matches.Groups[1].Value }
            if ($NewPointer) {
                # Use canonical containment check (merge-base --is-ancestor) + fetch
                if (-not (Test-SubmoduleCommitOnRemote -SubmodulePath $SubmodulePath -Commit $NewPointer)) {
                    Write-Log "PHANTOM PR BLOCKED (#1156 v2): Submodule '$SubmodulePath' pointer $($NewPointer.Substring(0,8)) not reachable from origin/main. Skipping PR creation." "WARN"
                    # #1423: branch was already pushed — delete remote to avoid orphan
                    Pop-Location
                    Remove-RemoteBranch -BranchName $CurrentBranch -Reason "phantom submodule guard (#1156 v2)"
                    Push-Location $WorktreePath
                    return $null
                }
            }
        }

        # Check 2: If all commits are just auto-commits with no real diff, skip PR
        $CommitMessages = @((& cmd /c "git log main..HEAD --format=""%s"" 2>&1") | Where-Object { $_ -is [string] })
        $AllAutoCommits = $true
        foreach ($msg in $CommitMessages) {
            if ($msg -notmatch 'Auto-commit uncommitted worker changes') {
                $AllAutoCommits = $false
                break
            }
        }
        if ($AllAutoCommits -and $DiffFiles.Count -eq 0) {
            Write-Log "PHANTOM PR BLOCKED (#1156): All commits are auto-commits with no real changes. Skipping PR creation." "WARN"
            # #1423: branch was already pushed — delete remote to avoid orphan
            Pop-Location
            Remove-RemoteBranch -BranchName $CurrentBranch -Reason "all-auto-commits guard (#1156)"
            Push-Location $WorktreePath
            return $null
        }

        # Guard #1949: Submodule pointer dedup — skip if target commit already on origin/main
        if ($SubmoduleFiles.Count -gt 0) {
            foreach ($SubmodulePath in $SubmoduleFiles) {
                $NewPointer = (& cmd /c "git diff main..HEAD -- ""$SubmodulePath"" 2>&1") |
                    Select-String '\+Subproject commit ([a-f0-9]+)' |
                    ForEach-Object { $_.Matches.Groups[1].Value }
                if ($NewPointer) {
                    $MainPointer = (& cmd /c "git ls-tree origin/main -- ""$SubmodulePath"" 2>&1") |
                        Select-String "$([regex]::Escape($SubmodulePath))\s+commit\s+([a-f0-9]+)" |
                        ForEach-Object { $_.Matches.Groups[1].Value }
                    if ($MainPointer -eq $NewPointer) {
                        Write-Log "DEDUP PR BLOCKED (#1949): Submodule '$SubmodulePath' pointer $($NewPointer.Substring(0,8)) already on origin/main. Skipping." "WARN"
                        Pop-Location
                        Remove-RemoteBranch -BranchName $CurrentBranch -Reason "dedup submodule pointer (#1949)"
                        Push-Location $WorktreePath
                        return $null
                    }
                }
            }
        }

        # Guard #1949: Trivial change detection — count effective non-submodule lines
        $NonSubmoduleDiff = @((& cmd /c "git diff main..HEAD --numstat -- . "":!mcps"" "":!roo-code"" 2>&1") |
            Where-Object { $_ -is [string] -and $_ -match '^\d+\s+\d+' })
        $EffectiveLines = 0
        foreach ($line in $NonSubmoduleDiff) {
            if ($line -match '^(\d+)\s+(\d+)') {
                $EffectiveLines += [int]$Matches[1] + [int]$Matches[2]
            }
        }
        $IsTrivialOverride = ($Task.subject -match '\btypo\b|\bdocs?-fix\b|\bdocumentation\b')
        if ($EffectiveLines -lt 2 -and $SubmoduleFiles.Count -gt 0 -and -not $IsTrivialOverride) {
            Write-Log "TRIVIAL PR BLOCKED (#1949): Only submodule pointer change ($EffectiveLines effective lines). Skipping." "WARN"
            Pop-Location
            Remove-RemoteBranch -BranchName $CurrentBranch -Reason "trivial change guard (#1949)"
            Push-Location $WorktreePath
            return $null
        }

        # Guard #3597: refuse delivery when merging the branch into origin/main
        # would contribute NOTHING. The local-main guards above cannot see the
        # two observed failure modes: (a) branch tip already contained in
        # origin/main (re-merge of a delivered branch), and (b) content already
        # on main via a SQUASH-merge of the same work — specimen #3594: 1 commit
        # above base, 3 blobs identical to main, so rev-list, name-only and stat
        # guards all pass while the merge delivers zero bytes. merge-tree is the
        # honest instrument: when the tree it produces equals origin/main's tree,
        # there is nothing to deliver. Fails OPEN when unavailable or conflicted
        # (absence of evidence is not evidence to block).
        & cmd /c "git fetch origin main --quiet 2>&1" | Out-Null
        $MainTree = & cmd /c "git rev-parse ""origin/main^{tree}"" 2>&1"
        $MainTree = if ($LASTEXITCODE -eq 0) { "$MainTree".Trim() } else { $null }
        $MergeOut = & cmd /c "git merge-tree --write-tree origin/main HEAD 2>&1"
        $MergeTree = if ($LASTEXITCODE -eq 0) { "$(@($MergeOut) | Select-Object -First 1)".Trim() } else { $null }
        if ($MainTree -and $MergeTree -and $MergeTree -eq $MainTree) {
            Write-Log "PHANTOM PR BLOCKED (#3597): merge of '$CurrentBranch' into origin/main contributes nothing — content already delivered by a prior run. Skipping PR creation." "WARN"
            # #1423: branch was already pushed — delete remote to avoid orphan
            Pop-Location
            Remove-RemoteBranch -BranchName $CurrentBranch -Reason "phantom delivery guard (#3597)"
            Push-Location $WorktreePath
            return $null
        }

        $IssueNum = Get-TaskIssueNumber -TaskId $Task.id -Subject $Task.subject

        # Count commits for summary
        $CommitCount = (& cmd /c "git rev-list main..HEAD --count 2>&1").Trim()
        $CommitLog = (& cmd /c "git log main..HEAD --oneline 2>&1") -join "`n"

        # PR title (max 70 chars). Double-quotes are stripped (#3752 F1): a "
        # interpolated into the cmd string of --title ""$Title"" would close
        # the cmd.exe quoting context — task subjects derive from issue
        # titles, which can carry quotes.
        $CleanSubject = ($Task.subject -replace '^\[TASK\]\s*', '' -replace '^\[URGENT\]\s*', '') -replace '"', ''
        $Title = "[Worker] $CleanSubject"
        if ($Title.Length -gt 70) { $Title = $Title.Substring(0, 67) + "..." }

        # PR body
        $IssueRef = if ($IssueNum) { "`nRelates to #$IssueNum" } else { "" }
        $StatusText = if ($Result.success) { "Success" } else { "Partial (needs review)" }
        $Body = @"
## Summary
- **Machine:** $($env:COMPUTERNAME)
- **Task:** $($Task.id)
- **Mode:** $FinalMode
- **Status:** $StatusText
- **Commits:** $CommitCount

### Commits
``````
$CommitLog
``````

## Test plan
- [ ] Build passes (``npm run build``)
- [ ] Tests pass (``npx vitest run``)
- [ ] Code review by coordinator
$IssueRef

Generated by Claude Worker on $($env:COMPUTERNAME) at $(Get-Date -Format o)
"@

        # Write body to temp file (avoid PS argument splitting issues)
        $BodyFile = Join-Path $env:TEMP "pr-body-$(Get-Date -Format 'yyyyMMdd-HHmmss').txt"
        [System.IO.File]::WriteAllText($BodyFile, $Body, [System.Text.UTF8Encoding]::new($false))

        # #1404: Final guard — verify diff is non-empty right before PR creation
        $FinalDiff = @((& cmd /c "git diff main..HEAD --stat 2>&1") | Where-Object { $_ -is [string] -and $_.Trim() -ne '' })
        if ($FinalDiff.Count -eq 0) {
            Write-Log "EMPTY PR BLOCKED (#1404): No actual changes in diff. Skipping PR creation." "WARN"
            Remove-Item $BodyFile -ErrorAction SilentlyContinue
            return $null
        }

        Write-Log "Creating PR: $Title"

        # #2157: Check if PR already exists for this branch (graceful shutdown re-push scenario)
        $BranchName = (& cmd /c "git rev-parse --abbrev-ref HEAD 2>&1") | Select-Object -First 1
        if ($LASTEXITCODE -eq 0 -and $BranchName) {
            # Lot 8 (#4150) : lecture REST via module — le filtre Head est
            # serveur (owner:branch) + re-filtrage client (garde #4616 contre la
            # substitution interne du token « branch » par gh).
            $existingPrResult = Get-PullRequestSummary -Repo 'jsboige/roo-extensions' -State open -Head $BranchName -MaxCount 1
            $ExistingPR = if ($existingPrResult.Ok -and @($existingPrResult.Items).Count -gt 0) { "$($existingPrResult.Items[0].Url)" } else { $null }
            if ($existingPrResult.Ok -and $ExistingPR -and "$ExistingPR".Trim() -ne '') {
                Write-Log "PR already exists for branch ${BranchName}: $ExistingPR" "INFO"
                # New commits just landed on a reviewed PR (re-push on existing
                # branch, typically fixes answering a CHANGES_REQUESTED) —
                # re-request review from reviewers whose verdict predates them.
                Request-StaleReview -PrUrl "$ExistingPR".Trim()
                Remove-Item $BodyFile -ErrorAction SilentlyContinue
                return "$ExistingPR".Trim()
            }
        }

        # #3752 F2: the temp body-file must not leak if the cmd invocation
        # throws — cleanup runs even on failure.
        $PrOutput = $null
        try {
            $PrOutput = & cmd /c "gh pr create --title ""$Title"" --body-file ""$BodyFile"" --repo jsboige/roo-extensions --base main 2>&1"
            $PrExitCode = $LASTEXITCODE
        } finally {
            Remove-Item $BodyFile -ErrorAction SilentlyContinue
        }

        if ($PrExitCode -ne 0) {
            Write-Log "PR creation failed (exit $PrExitCode): $PrOutput" "ERROR"
            return $null
        }

        # Extract PR URL from output
        $PrUrl = ($PrOutput | Where-Object { $_ -match 'https://github.com' }) | Select-Object -First 1
        if (-not $PrUrl) { $PrUrl = ($PrOutput -join " ").Trim() }

        Write-Log "PR created: $PrUrl" "INFO"
        return $PrUrl
    }
    catch {
        Write-Log "Error creating PR: $_" "ERROR"
        return $null
    }
    finally {
        Pop-Location
    }
}

# --- #5646: the raw event log of an iteration never decides the outcome of the session ------
# Add-Content reopened the file for every stream event; when another process held it at that
# instant, the write threw under $ErrorActionPreference = "Stop", the stream stopped being read
# while the claude session went on to its normal end, and the run was reported as failed without
# its final message (5 runs on myia-ai-01 between 29/11 and 22/12). The file is now opened ONCE
# per iteration and shared for reading and writing; a line that cannot be written is counted.
function Open-IterationLog {
    param([Parameter(Mandatory = $true)][string]$Path)

    $log = @{ Path = $Path; Writer = $null; LostLines = 0; FirstError = $null }
    try {
        # .NET resolves a relative path against the process directory, not Push-Location's.
        $fullPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
        $stream = [System.IO.FileStream]::new($fullPath, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        $log.Writer = [System.IO.StreamWriter]::new($stream, [System.Text.UTF8Encoding]::new($false))
        $log.Writer.AutoFlush = $true
    } catch {
        $log.FirstError = $_.Exception.Message
    }
    return $log
}

function Write-IterationLogLine {
    param(
        [Parameter(Mandatory = $true)][hashtable]$Log,
        [AllowEmptyString()][string]$Line
    )

    try {
        if ($null -eq $Log.Writer) { $Log.LostLines++; return }
        $Log.Writer.WriteLine($Line)
    } catch {
        $Log.LostLines++
        if (-not $Log.FirstError) { $Log.FirstError = $_.Exception.Message }
    }
}

function Close-IterationLog {
    param([Parameter(Mandatory = $true)][hashtable]$Log)

    if ($null -ne $Log.Writer) {
        try { $Log.Writer.Dispose() } catch { if (-not $Log.FirstError) { $Log.FirstError = $_.Exception.Message } }
        $Log.Writer = $null
    }
    if ($Log.FirstError) {
        Write-Log "Journal d'iteration incomplet ($($Log.LostLines) ligne(s) non ecrite(s)) : $($Log.Path) -- $($Log.FirstError)" "WARN"
    }
}

function Add-WorkerDescendant {
    <#
    .SYNOPSIS
    Adds to $Known (PID -> start time) the live descendants of its PIDs (#5708).

    .DESCRIPTION
    Windows reuses PIDs and never clears ParentProcessId: a process older than the
    parent it names is not its child, and is left alone.
    #>
    param([hashtable]$Known)

    try {
        $AllProcs = @(Get-CimInstance Win32_Process -ErrorAction Stop | Select-Object ProcessId, ParentProcessId, CreationDate)
    } catch {
        Write-Log "Stop-WorkerProcessTree: descendant snapshot failed: $_" "WARN"
        return
    }
    do {
        $Changed = $false
        foreach ($Child in $AllProcs) {
            $ChildId = [int]$Child.ProcessId
            $ParentId = [int]$Child.ParentProcessId
            if ($Known.ContainsKey($ChildId) -or -not $Known.ContainsKey($ParentId)) { continue }
            if (-not $Child.CreationDate -or $Child.CreationDate -lt $Known[$ParentId].AddSeconds(-1)) { continue }
            $Known[$ChildId] = $Child.CreationDate
            $Changed = $true
        }
    } while ($Changed)
}

function Get-WorkerTreeSurvivor {
    <#
    .SYNOPSIS
    PIDs of $Known still held by the same process, not by a later one (#5708).
    #>
    param([hashtable]$Known)

    foreach ($KnownId in @($Known.Keys)) {
        $Alive = Get-Process -Id $KnownId -ErrorAction SilentlyContinue
        if (-not $Alive) { continue }
        $StartedAt = $null
        try { $StartedAt = $Alive.StartTime } catch {}
        # An unreadable start time counts as alive: never announce a stop on a doubt.
        if ($StartedAt -and [math]::Abs(($StartedAt - $Known[$KnownId]).TotalSeconds) -gt 1 -and
            $Known[$KnownId] -ne [datetime]::MinValue) { continue }
        $KnownId
    }
}

function Stop-WorkerProcessTree {
    <#
    .SYNOPSIS
    Stops the model process and all of its descendants (#5708).
    #>
    param([System.Diagnostics.Process]$Process)

    $Result = @{
        Stopped = $false
        ProcessId = 0
        Detail = ''
        TaskkillExit = $null
    }
    if (-not $Process) { $Result.Detail = 'no process'; return $Result }
    $ProcId = $Process.Id
    $Result.ProcessId = $ProcId

    # PID -> start time of the root and of every descendant seen so far.
    $Known = @{}
    try { $Known[[int]$ProcId] = $Process.StartTime } catch { $Known[[int]$ProcId] = [datetime]::MinValue }
    Add-WorkerDescendant -Known $Known

    try {
        $PrevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $Out = @(& taskkill /PID $ProcId /T /F 2>&1)
            $Result.TaskkillExit = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $PrevPref
        }
        $Result.Detail = (@($Out | ForEach-Object { "$_" }) -join ' ').Trim()
        try { [void]$Process.WaitForExit(5000) } catch {}

        # taskkill /T is the primary stop. Then look again: a descendant started
        # after the first snapshot is found through its parent, even a dead one.
        for ($Pass = 1; $Pass -le 3; $Pass++) {
            Start-Sleep -Milliseconds 150
            Add-WorkerDescendant -Known $Known
            $Survivors = @(Get-WorkerTreeSurvivor -Known $Known)
            if ($Survivors.Count -eq 0) { break }
            foreach ($PidToCheck in $Survivors) {
                try { Stop-Process -Id $PidToCheck -Force -ErrorAction SilentlyContinue } catch {}
            }
        }
        Start-Sleep -Milliseconds 100
        $Survivors = @(Get-WorkerTreeSurvivor -Known $Known)
        $Result.Stopped = ($Survivors.Count -eq 0)
        if (-not $Result.Stopped) {
            $Result.Detail = "$($Result.Detail) | surviving PID(s): $($Survivors -join ',')"
        }
    } catch {
        $Result.Detail = "stop error: $_"
        try {
            if (-not $Process.HasExited) { $Process.Kill() }
            $Result.Stopped = $Process.WaitForExit(3000)
        } catch {}
    }
    return $Result
}

function Invoke-Claude {
    param(
        [string]$ModeId,
        [string]$Prompt,
        [string]$WorkingDir,
        [int]$MaxIter,
        # Test seam (#5708): production uses ScriptStartTime + MaxMinutes.
        [object]$WatchdogDeadline = $null
    )

    Write-Log "Lancement Claude en mode: $ModeId (model: $Model)"
    Write-Log "Prompt: $Prompt"

    # Iterations: explicit param > worker default
    $Iterations = if ($MaxIter -gt 0) { $MaxIter } else { $WorkerDefaultIterations }

    # Model is already set by Determine-Model in main workflow (Project field > param > default)
    # Note: $ModelToUse (this script) vs $Model (spawn-claude.ps1) — different names because
    # this script resolves via Determine-Model fallback chain; spawn uses the param directly.
    $ModelToUse = if ($Model) { $Model } else { "sonnet" }
    Write-Log "Modele final: $ModelToUse"

    # Compaction: settings.json is authoritative -- no env override here.
    # Forcing 200000/90 clamped every worker run below the machine's configured
    # window, because env vars outrank settings.json (user decision 2026-08-22).
    # The #502 floor lives in deploy-claude-mcp-settings.ps1's `< 90` guard.
    Write-Log "Compact: inherited from settings.json (no env override)"

    # MCP tool-call timeout (#2402 follow-up). Unset → Claude Code default ~180s, which
    # STRANGLES the dashboard auto-condensation (budgeted CONDENSE_LLM_TIMEOUT_MS=720s in
    # roo-state-manager dashboard.ts) → append-hang at 180s fleet-wide. 900s > 720s budget.
    # Keep in sync with spawn-claude.ps1.
    $env:MCP_TOOL_TIMEOUT = "900000"

    # Budget cap RETIRÉ (mandate user jsboige 2026-07-01).
    # « Arrêtez avec cette notion de budget runaway, les chiffres sont fictifs, on est
    #   sur des forfaits zai et anthropic, on paye un crédit mensuel, c'est complètement
    #   bidon et si ça fait planter les workers, c'est une aberration. »
    # Le "$" reporté par `claude -p` est une valeur phantom de price-table : les providers
    # sont en forfait (z.ai Max, Anthropic Max, Haiku auto-hébergé), aucun coût réel par
    # token. Couper un worker légitime sur ce chiffre fictif était une régression (26
    # sessions `error_max_budget_usd` en juin, 100% GLM, dont des tâches idle de 5 turns).
    # Les bumps successifs (x10 le 2026-06-12) n'ont fait que déplacer le seuil sans régler
    # le fond → suppression du flag `--max-budget-usd` plutôt qu'un énième relèvement.
    # Les vrais garde-fous anti-emballement restent en place et sont INDÉPENDANTS du $ :
    #   - watchdog wall-clock ($script:MaxMinutes = 110, ~ligne 174)
    #   - cap d'itérations ($MaxIterations, boucle principale)
    #   - schtask ExecutionTimeLimit (setup-scheduler.ps1)
    #   - cap 3-IDLE (#2185)
    # Le paramètre -MaxBudgetUsd (ligne 63) est conservé mais IGNORÉ (compat appelants).

    # Construire commande Claude CLI
    # Note: --dangerously-skip-permissions requis pour autonomie
    # BUG FIX (Cycle 42): Prompts containing option-like strings (e.g. "-simple",
    # "--body") cause PowerShell to split multiline strings and pass fragments
    # as separate CLI arguments when using -p with splatting.
    # Fix: Save prompt to temp file, pipe via stdin. Claude Code reads stdin as prompt.
    $PromptFile = Join-Path $env:TEMP "claude-prompt-$(Get-Date -Format 'yyyyMMdd-HHmmss').txt"
    [System.IO.File]::WriteAllText($PromptFile, $Prompt, [System.Text.UTF8Encoding]::new($false))
    Write-Log "Prompt sauvé dans: $PromptFile ($($Prompt.Length) chars)"

    if ($DryRun) {
        Write-Log "[DRY-RUN] Commande qui serait exécutée:" "INFO"
        Write-Log "Get-Content $PromptFile | claude --dangerously-skip-permissions --model $ModelToUse -p -" "INFO"
        Remove-Item $PromptFile -ErrorAction SilentlyContinue
        return @{ success = $true; dryRun = $true }
    }

    # #5206: armed only around the claude session, and always disarmed (both exits below).
    $GhGuard = $null
    try {
        Push-Location $WorkingDir
        $GhGuard = Enable-GhWorkerGuard

        Write-Log "Exécution dans: $WorkingDir"
        Write-Log "Max iterations: $Iterations"

        # =============================================================================
        # TODO #3 - Ralph Wiggum Loop (Option B - Internal Loop)
        # Pattern: Gather context → Take action → Verify → Repeat
        # =============================================================================

        $CurrentIteration = 0
        $Continue = $true
        $IterationOutputs = @()  # Array of iteration output STRINGS (not individual lines)
        $NeedsEscalation = $false
        $EscalateToModel = $null  # Modèle suggéré par l'agent
        $WaitStateData = $null
        # #2578: empty-response detection. A saturated claude -p session can return
        # a well-formed `result` event (subtype="success") with ZERO content — no
        # text deltas, no tool_use blocks. The honest-reporting guard at line ~3127
        # already recognized that an empty FinalResultText is legitimate *when tool
        # calls happened*. The case here is the opposite: empty text AND no tool
        # calls = the gateway accepted the prompt, returned nothing, and reported
        # success. This is the signature of session saturation crashes observed on
        # po-2024/2025/2026 (86-100 MB sessions). When 2 consecutive iterations
        # come back empty, we break the Ralph Wiggum loop early — burning more
        # budget on a saturated session yields the same empty result. The next
        # scheduled worker cycle spawns a fresh `claude -p` (clean context window)
        # = automatic restart, with traces preserved intact on disk (sanctuary
        # mandate 2026-06-19: jamais de GC, jamais de suppression).
        $ConsecutiveEmptyResponses = 0
        $EmptyResponseTotal = 0
        $TimedOut = $false
        $TimeLimitStopFailed = $false
        $EffectiveDeadline = if ($WatchdogDeadline) {
            [datetime]$WatchdogDeadline
        } elseif ($script:ScriptStartTime) {
            ([datetime]$script:ScriptStartTime).AddMinutes($script:MaxMinutes)
        } else {
            (Get-Date).AddMinutes($script:MaxMinutes)
        }
        while ($Continue -and $CurrentIteration -lt $Iterations) {
            $CurrentIteration++
            Write-Log "Ralph Wiggum - Iteration $CurrentIteration/$Iterations..."

            # TAKE ACTION: Exécuter Claude CLI avec streaming en temps réel
            # Uses --output-format stream-json --verbose --include-partial-messages to get
            # real-time token-by-token streaming of text + tool calls in the terminal.
            # Raw JSON events are logged to per-iteration files for audit/debug.
            # BUG FIX (Cycle 42): Pipe prompt from file to avoid PowerShell argument splitting.
            $IterationOutputFile = Join-Path $LogDir "worker-iter-$(Get-Date -Format 'yyyyMMdd-HHmmss')-$CurrentIteration.log"
            Write-Log "Output streaming (stream-json --verbose) vers: $IterationOutputFile"
            $IterationLog = Open-IterationLog -Path $IterationOutputFile
            try {
                $FinalResultText = ""
                $CurrentToolName = $null
                $CurrentToolInput = ""
                $ParseErrorCount = 0
                $ReceivedResultEvent = $false
                $ResultSubtype = $null  # terminal result subtype (success | error_max_budget_usd | error_during_execution | ...)
                $AnyContentReceived = $false  # #2578: track whether the stream produced ANY text or tool_use block
                $ClaudeProcess = $null
                $LineTask = $null
                $StreamTimedOut = $false
                $StopResult = $null
                $PromptTask = $null
                try {
                    $Psi = New-Object System.Diagnostics.ProcessStartInfo
                    $Psi.FileName = "cmd.exe"
                    $Psi.Arguments = "/d /s /c ""claude --dangerously-skip-permissions --model $ModelToUse -p - --output-format stream-json --verbose --include-partial-messages 2>&1"""
                    $Psi.WorkingDirectory = (Get-Location).ProviderPath
                    $Psi.UseShellExecute = $false
                    $Psi.RedirectStandardInput = $true
                    $Psi.RedirectStandardOutput = $true
                    $Psi.CreateNoWindow = $true
                    # Both pipes are UTF-8 whatever the console code page: by default .NET
                    # takes the console's (850 on a French seat: the prompt lost its accents
                    # and the reply was misread). Windows PowerShell 5.1 has no property for
                    # stdin, and at code page 65001 it opens the pipe with a BOM: a BOM-less
                    # console encoding for the time of Start() avoids it.
                    $Psi.StandardOutputEncoding = [System.Text.UTF8Encoding]::new($false)
                    $PrevInputEncoding = $null
                    try {
                        $PrevInputEncoding = [Console]::InputEncoding
                        [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
                    } catch { $PrevInputEncoding = $null }   # no console: nothing to set
                    $ClaudeProcess = New-Object System.Diagnostics.Process
                    $ClaudeProcess.StartInfo = $Psi
                    try {
                        [void]$ClaudeProcess.Start()
                    } finally {
                        if ($PrevInputEncoding) { try { [Console]::InputEncoding = $PrevInputEncoding } catch {} }
                    }
                    # Written in the background: a blocking write on a model that does not
                    # read its input would hold the loop below, and the time limit with it.
                    $PromptBytes = [System.IO.File]::ReadAllBytes($PromptFile)
                    $PromptTask = $ClaudeProcess.StandardInput.BaseStream.WriteAsync($PromptBytes, 0, $PromptBytes.Length)
                    $LineTask = $ClaudeProcess.StandardOutput.ReadLineAsync()
                    while ($true) {
                        if ($PromptTask -and $PromptTask.IsCompleted) {
                            if ($PromptTask.IsFaulted) { Write-Log "Prompt not fully read by the model process: $($PromptTask.Exception.InnerException.Message)" "WARN" }
                            $PromptTask = $null
                            try { $ClaudeProcess.StandardInput.Close() } catch {}   # end of prompt
                        }
                        if ((Get-Date) -ge $EffectiveDeadline) {
                            $ElapsedText = if ($script:ScriptStartTime) { "$([math]::Round(((Get-Date) - $script:ScriptStartTime).TotalMinutes, 2))min elapsed" } else { "limit reached" }
                            Write-Log "WATCHDOG TIME LIMIT while the model works ($ElapsedText) — stopping process tree PID $($ClaudeProcess.Id) and continuing to the end phase (stopped by the time limit, not success) (#5708)" "WARN"
                            $script:TimeLimitWorktreePreserved = $true
                            $StreamTimedOut = $true
                            $StopResult = Stop-WorkerProcessTree -Process $ClaudeProcess
                            break
                        }
                        if ($LineTask.Wait(100)) {
                            $rawLine = $LineTask.Result
                            if ($null -eq $rawLine) { break }
                            # Raw JSON events to iteration-specific log (audit/debug)
                            Write-IterationLogLine -Log $IterationLog -Line $rawLine
                            try {
                                $evt = $rawLine | ConvertFrom-Json -ErrorAction Stop
                                if ($evt.type -eq "stream_event" -and $evt.event) {
                                    $inner = $evt.event
                                    if ($inner.type -eq "content_block_start" -and $inner.content_block) {
                                        if ($inner.content_block.type -eq "tool_use") {
                                            $CurrentToolName = $inner.content_block.name
                                            $CurrentToolInput = ""
                                            $AnyContentReceived = $true  # #2578: tool_use counts as content
                                            Write-Host ""
                                            Write-Host "  [Tool: $CurrentToolName] " -NoNewline -ForegroundColor Cyan
                                        }
                                    }
                                    elseif ($inner.type -eq "content_block_delta" -and $inner.delta) {
                                        if ($inner.delta.type -eq "text_delta" -and $inner.delta.text) {
                                            $AnyContentReceived = $true  # #2578: text counts as content
                                            Write-Host $inner.delta.text -NoNewline
                                        }
                                        elseif ($inner.delta.type -eq "input_json_delta" -and $inner.delta.partial_json) {
                                            $CurrentToolInput += $inner.delta.partial_json
                                        }
                                    }
                                    elseif ($inner.type -eq "content_block_stop") {
                                        if ($CurrentToolName) {
                                            # Show truncated tool input for context
                                            $preview = if ($CurrentToolInput.Length -gt 150) { $CurrentToolInput.Substring(0, 150) + "..." } else { $CurrentToolInput }
                                            Write-Host $preview -ForegroundColor DarkCyan
                                            $CurrentToolName = $null
                                            $CurrentToolInput = ""
                                        }
                                    }
                                }
                                elseif ($evt.type -eq "result") {
                                    $ReceivedResultEvent = $true
                                    if ($evt.result) { $FinalResultText = $evt.result }
                                    # HONEST REPORTING 2026-06-12 (mandate user) : `claude -p` émet un event
                                    # `result` avec JSON valide MÊME quand la session a été coupée (budget
                                    # épuisé, erreur d'exécution). Le champ `subtype` distingue une complétion
                                    # réelle (subtype="success") d'une coupure (subtype="error_*"). Sans cette
                                    # détection, une session coupée en plein tool-call (output vide) passait
                                    # pour StreamValid → success → « ✅ SUCCÈS » trompeur. 26 cas en juin.
                                    if ($evt.subtype) { $ResultSubtype = [string]$evt.subtype }
                                    if ($ResultSubtype -and $ResultSubtype -ne "success") {
                                        Write-Log "Session coupée par le gateway — subtype: $ResultSubtype (cost: `$$($evt.total_cost_usd), turns: $($evt.num_turns))" "WARN"
                                    }
                                    Write-Host "`n--- Fin session ($($evt.session_id)) ---" -ForegroundColor DarkGray
                                }
                                # Skip assistant/user/system messages (content already streamed via deltas)
                            }
                            catch {
                                # Not JSON (stderr, etc.) - display raw
                                $ParseErrorCount++
                                Write-Host $rawLine -ForegroundColor Yellow
                            }
                            $LineTask = $ClaudeProcess.StandardOutput.ReadLineAsync()
                        }
                    }
                } catch {
                    if ($StreamTimedOut) {
                        Write-Log "Time-limit stream cleanup error (non-fatal): $_" "WARN"
                    } else { throw }
                } finally {
                    if ($ClaudeProcess) {
                        if (-not $StreamTimedOut) {
                            try {
                                if (-not $ClaudeProcess.HasExited) { $ClaudeProcess.WaitForExit(1000) | Out-Null }
                            } catch {}
                        }
                        try { $ClaudeProcess.Dispose() } catch {}
                    }
                }
                if ($StreamTimedOut) {
                    $TimedOut = $true
                    $TimeLimitStopFailed = -not ($StopResult -and $StopResult.Stopped)
                    $StopDetail = if ($StopResult) { $StopResult.Detail } else { 'no stop result' }
                    Write-Log "Iteration $CurrentIteration stopped by the time limit — PID $($StopResult.ProcessId), taskkill exit $($StopResult.TaskkillExit), stopped=$($StopResult.Stopped) $StopDetail" "WARN"
                    if ($TimeLimitStopFailed) {
                        Write-Log "WARNING: model process tree could NOT be confirmed stopped — end phase will preserve what it can and hold the issue lock (#5708)" "ERROR"
                    }
                    $Continue = $false
                    break
                }
                $IterationOutputs += $FinalResultText
                Write-Log "Iteration $CurrentIteration terminée (result: $($FinalResultText.Length) chars)"

                # #2578: empty-response detection. A stream that completed cleanly
                # (ReceivedResultEvent) but produced NEITHER text NOR tool calls is
                # the signature of a saturated session crashing with an empty body.
                # Distinct from ResultCutoff (subtype != success) — here the gateway
                # claimed success, it just emitted nothing. Distinct also from
                # legitimate tool-only iterations (AnyContentReceived=true covers those).
                if ($ReceivedResultEvent -and $FinalResultText.Length -eq 0 -and -not $AnyContentReceived) {
                    $ConsecutiveEmptyResponses++
                    $EmptyResponseTotal++
                    Write-Log "EMPTY_RESPONSE #2578 — iteration $CurrentIteration produced no content (result event OK, 0 chars text, 0 tool calls). Saturation suspected. Consecutive: $ConsecutiveEmptyResponses" "WARN"
                    if ($ConsecutiveEmptyResponses -ge 2) {
                        Write-Log "BREAK loop #2578 — 2 consecutive empty responses. Next scheduled worker cycle spawns a fresh session (= automatic restart). Traces preserved intact (sanctuary mandate)." "WARN"
                        $Continue = $false
                        # Skip the VERIFY block below — there is no OutputText to parse.
                        continue
                    }
                } else {
                    $ConsecutiveEmptyResponses = 0
                }
            }
            catch {
                Write-Log "Erreur exécution Claude (iteration $CurrentIteration): $_" "ERROR"
                $IterationOutputs += "ERROR: $_"
                # RC-2 fix (#2309): Pre-flight failures are transient (API connectivity).
                # Retry with 30s delay if iterations remain, instead of breaking immediately.
                $errorMsg = $_.ToString()
                if ($errorMsg -match "Pre-flight|pre-flight|BashTool" -and $CurrentIteration -lt $Iterations) {
                    Write-Log "Echec pre-flight detecte — attente 30s avant retry (iteration $CurrentIteration/$Iterations)" "WARN"
                    Start-Sleep -Seconds 30
                    $Continue = $true
                } else {
                    $Continue = $false
                    break
                }
            }
            finally {
                Close-IterationLog -Log $IterationLog
            }

            # VERIFY: Parser signaux explicites de l'agent
            # Format attendu:
            # === AGENT STATUS ===
            # STATUS: <continue|escalate|wait|success|failure>
            # REASON: <description>
            # ESCALATE_TO: <model> (optionnel)
            # WAIT_FOR: <condition> (optionnel)
            # ===================
            $OutputText = $IterationOutputs[-1]  # Last iteration's joined output

            # Parser le signal STATUS (si présent)
            if ($OutputText -match "STATUS:\s*(\w+)") {
                $Status = $Matches[1].ToLower()

                # Extraire la raison si présente
                $Reason = if ($OutputText -match "REASON:\s*(.+)") { $Matches[1].Trim() } else { "Non spécifiée" }

                switch ($Status) {
                    "continue" {
                        Write-Log "🔄 Agent signale: CONTINUE ($Reason)"
                        $Continue = $true
                    }
                    "escalate" {
                        Write-Log "🚀 Agent signale: ESCALATE ($Reason)"
                        $NeedsEscalation = $true
                        $Continue = $false

                        # Extraire modèle cible si spécifié
                        if ($OutputText -match "ESCALATE_TO:\s*(\w+)") {
                            $EscalateToModel = $Matches[1]
                            Write-Log "  → Modèle cible suggéré: $EscalateToModel"
                        }
                    }
                    "wait" {
                        Write-Log "⏸️ Agent signale: WAIT ($Reason)"
                        $Continue = $false

                        # Extraire condition d'attente
                        $WaitFor = if ($OutputText -match "WAIT_FOR:\s*(.+)") { $Matches[1].Trim() } else { "Condition non spécifiée" }
                        $ResumeWhen = if ($OutputText -match "RESUME_WHEN:\s*(.+)") { $Matches[1].Trim() } else { "Non spécifié" }

                        Write-Log "  → Attend: $WaitFor"
                        Write-Log "  → Reprendra: $ResumeWhen"

                        # Préparer état pour sauvegarde (sera sauvegardé par le workflow principal)
                        $WaitStateData = @{
                            reason = $Reason
                            waitFor = $WaitFor
                            resumeWhen = $ResumeWhen
                            mode = $ModeId
                            model = $ModelToUse
                            iteration = $CurrentIteration
                            context = ($IterationOutputs[-1].Split("`n") | Select-Object -Last 50) -join "`n"  # Dernières 50 lignes
                        }
                    }
                    "success" {
                        Write-Log "✅ Agent signale: SUCCESS ($Reason)"
                        $Continue = $false
                    }
                    "failure" {
                        Write-Log "❌ Agent signale: FAILURE ($Reason)"
                        $Continue = $false
                    }
                    default {
                        Write-Log "⚠️ Signal inconnu: $Status" "WARN"
                        $Continue = $CurrentIteration -lt $Iterations
                    }
                }
            }
            else {
                # Pas de signal explicite détecté
                # Par défaut: continuer si pas max iterations, sinon arrêter
                $Continue = $CurrentIteration -lt $Iterations
                if (-not $Continue) {
                    Write-Log "⏸️ Max iterations atteintes - Arrêt" "WARN"
                }
            }
        }

        Disable-GhWorkerGuard $GhGuard
        Pop-Location
        Remove-Item $PromptFile -ErrorAction SilentlyContinue

        if ($TimedOut) {
            Write-Log "Ralph Wiggum stopped by the time limit - $CurrentIteration iteration(s), internal limit $($script:MaxMinutes) min (#5708)" "WARN"
        } else {
            Write-Log "Ralph Wiggum terminé - $CurrentIteration iterations utilisées"
        }

        # VALIDATE: Stream integrity check (#1433, refined 2026-05-25 worker-trace investigation)
        # The terminal `result` event ($ReceivedResultEvent) proves the stream completed cleanly;
        # a low parse-error count proves it wasn't garbage. An empty result string is NOT a failure:
        # tool-only completions legitimately end with no trailing text. Requiring FinalResultText.Length>0
        # caused spurious haiku->sonnet escalations on successful maintenance runs (build+tests OK,
        # dashboard posted, yet ResultLen:0 flagged the stream invalid).
        #
        # HONEST REPORTING 2026-06-12 (closes the deferred item below) : `claude -p` émet un event
        # `result` avec JSON valide même sur coupure gateway. Le champ `subtype` ("success" vs
        # "error_max_budget_usd" / "error_during_execution") distingue complétion réelle et coupure.
        # $ResultCutoff capture les coupures ; success=false + raison surfacee dans le rapport.
        # 26 sessions `error_max_budget_usd` en juin (100% GLM) passaient avant pour « ✅ SUCCÈS »
        # output vide — désormais détectées. Le cas résiduel (subtype="success" mais text vide par
        # truncation gateway rare) reste non-détecté ; le guard ParseErrorCount<5 le couvre majoritairement.
        $ResultCutoff = $ResultSubtype -and ($ResultSubtype -ne "success")
        $StreamValid = ($ParseErrorCount -lt 5) -and $ReceivedResultEvent
        if (-not $StreamValid -and -not $TimedOut) {
            Write-Log "Stream integrity FAILED — ParseErrors: $ParseErrorCount, ResultEvent: $ReceivedResultEvent, ResultLen: $($FinalResultText.Length)" "ERROR"
        }
        if ($ResultCutoff) {
            Write-Log "Result cutoff détecté — subtype: $ResultSubtype (la session a été coupée par le gateway, output probablement incomplet)" "ERROR"
        }

        # #2968: Content-derived API-error guard. The 2026-06-12 honest-reporting
        # guard ($ResultCutoff) catches subtype-based cutoffs (error_max_budget_usd /
        # error_during_execution). But the gateway ALSO returns subtype="success" with
        # the error sitting in the BODY text — rate-limit, no-credentialed-providers,
        # upstream 500. ai-01 reproduced both shapes on 2026-07-26 (web1 rate-limit,
        # po-2026 no-credential): each reported ✅ SUCCÈS with zero work done, because
        # subtype="success" passed $ResultCutoff and the error text was never consulted.
        # Scanning the joined iteration output for the gateway's EMISSION FORM closes
        # that gap — same shape as the 2026-06-12 fix, one layer down (content vs
        # subtype). The reason is already in the report's `output` field (L3390); it
        # just wasn't consulted.
        # ANCHOR RATIONALE (#2968 follow-up, ai-01 review of PR #2980): the prior loose
        # vocabulary regex (bare alternatives for the three gateway signatures, case-
        # insensitive, unanchored) matched 3/6 prose cases it should NOT have — #2968's
        # own title, a PR body mentioning the fix, and the worker's own report (which
        # quotes the error). Anchor on the EMISSION FORM instead of vocabulary:
        # line-start (multiline), optional [ERROR]/ERROR: log prefix, then the literal
        # "API Error" token followed by a delimiter (colon or whitespace). Verified
        # firsthand 8/8 cases (catches web1+po-2026 real errors + mid-stream; rejects
        # #2968 title / PR body / worker report / Iteration Break / CI-green). Strictly
        # better than PR #2980: no detection lost, 3 prose false-positives gone.
        # NOTE: do NOT match "Iteration Break" — that is the worker's own separator
        # (=== Iteration Break ===), present on every legitimate multi-iteration run.
        $JoinedIterationOutput = $IterationOutputs -join "`n"
        $ApiErrorInOutput = $JoinedIterationOutput -match '(?im)^\s*(?:\[?ERROR\]?:?\s*)?API Error[:\s]'
        if ($ApiErrorInOutput) {
            Write-Log "API error in output #2968 — gateway returned subtype=success but body carries an anchored 'API Error' emission (rate-limit / no-credential / upstream). Surfacing as FAILURE (reason already in raw output)." "ERROR"
        }
        # #3905: surface claude_code_version_too_old as its own failure line. Incident
        # 27/09: opus tickets failed every tick for 8 months with a 400 whose message
        # named the cause, yet the worker report carried nothing actionable — the raw
        # output buried it and the generic #2968 line says "rate limit / credentials /
        # upstream", never "update the CLI". DETECTION reuses the #2968 EMISSION anchor
        # (line-start, optional [ERROR] log prefix, literal "API Error" + delimiter —
        # verified 8/8 firsthand against prose false-positives) and additionally
        # requires the version token on the SAME line: a body of THIS issue quoting the
        # code in prose is not an emission and must not trip the flag. The remedy is
        # machine-side (claude install latest), not task-side — the report must say so
        # or the ticket gets redispatched into the same wall.
        $ClaudeCodeVersionTooOld = $JoinedIterationOutput -match '(?im)^\s*(?:\[?ERROR\]?:?\s*)?API Error[:\s].*claude_code_version_too_old'
        if ($ClaudeCodeVersionTooOld) {
            Write-Log "CLI trop ancien (#3905) — claude_code_version_too_old dans l'output : le CLI de cette machine ne supporte pas le modèle demandé. Remède : mettre à jour le CLI (claude install latest), PAS re-dispatcher la tâche." "ERROR"
        }
        if ($EmptyResponseTotal -gt 0) {
            Write-Log "Empty-response total #2578: $EmptyResponseTotal iteration(s) produced no content. Loop broken on 2-consecutive threshold → next scheduled cycle = fresh session (restart-on-saturation, sanctuary-safe)." "WARN"
        }

        # GATHER CONTEXT: Retourner résultat avec flag escalade ou wait state si nécessaire
        return @{
            success = $StreamValid -and (-not $ResultCutoff) -and (-not $ApiErrorInOutput) -and (-not $NeedsEscalation) -and ($null -eq $WaitStateData) -and (-not $TimedOut)
            timeLimitHit = $TimedOut
            timeLimitStopFailed = $TimeLimitStopFailed
            needsEscalation = $NeedsEscalation
            escalateToModel = $EscalateToModel
            waitState = $WaitStateData
            output = $IterationOutputs -join "`n`n=== Iteration Break ===`n`n"
            mode = $ModeId
            iterations = $CurrentIteration
            streamValid = $StreamValid
            parseErrorCount = $ParseErrorCount
            resultSubtype = $ResultSubtype
            emptyResponseCount = $EmptyResponseTotal
            apiErrorInOutput = $ApiErrorInOutput
            claudeCodeVersionTooOld = $ClaudeCodeVersionTooOld
        }
    }
    catch {
        Disable-GhWorkerGuard $GhGuard
        Pop-Location
        Remove-Item $PromptFile -ErrorAction SilentlyContinue
        Write-Log "Erreur exécution Claude: $_" "ERROR"
        return @{ success = $false; error = $_.Exception.Message }
    }
}

function Check-Escalation {
    param(
        $Result,
        [string]$CurrentModel
    )

    # #5708: the time limit is not a capability failure — never start a second model.
    if ($Result.timeLimitHit) {
        Write-Log "Time limit reached — skip escalation (stopped by the time limit, never success)" "WARN"
        return $null
    }

    # Agent Status protocol: agent explicitly signals escalation need
    # STATUS: escalate / ESCALATE_TO: sonnet|opus
    if ($Result.escalateToModel) {
        Write-Log "Escalade demandee par agent vers modele: $($Result.escalateToModel)" "WARN"
        return $Result.escalateToModel
    }

    # Auto-escalate on failure: haiku -> sonnet (capped since #2211)
    if (-not $Result.success) {
        # #2572: A budget cutoff (error_max_budget_usd) is not a technical failure —
        # the gateway stopped the session mid-run because the spend cap was hit.
        # Escalating to a higher model re-hits the SAME (higher) cap or, at the top
        # of the chain, has nowhere to go — producing phantom escalations with no
        # value added. Short-circuit escalation for budget exhaustion only.
        # error_during_execution (real technical failure) and unlabeled failures
        # keep the normal escalation path, preserving the honest-reporting fix from
        # #2571 and the Cycle 42 anti-escalation guard (subtype:"success" + empty).
        if ($Result.resultSubtype -eq "error_max_budget_usd") {
            Write-Log "Budget cutoff (subtype: $($Result.resultSubtype)) — skip escalation (same budget cap would hit again)" "WARN"
            return $null
        }
        # #2578: An empty-response break (loop exited on 2 consecutive empty iterations)
        # is a saturation signal, not a model-capability signal. Escalating haiku→sonnet
        # would saturate the larger model the same way and burn more budget. The fix is
        # restart-on-saturation (next scheduled cycle = fresh session), NOT escalation.
        if ($Result.emptyResponseCount -and $Result.emptyResponseCount -ge 2) {
            Write-Log "Empty-response break #2578 (count: $($Result.emptyResponseCount)) — skip escalation (saturation, not capability; restart-on-next-cycle is the fix)" "WARN"
            return $null
        }
        # #2968: A content-detected API error (rate limit / no credentialed
        # providers / upstream 500) is a gateway/credential condition, NOT a
        # model-capability signal. Escalating haiku→sonnet re-hits the SAME
        # rate-limited or credential-less provider (the chain is shared), burning
        # budget on a run that will fail identically. Same logic as #2572 budget
        # cutoff: restart-on-next-cycle (fresh session) is the fix, not escalation.
        if ($Result.apiErrorInOutput) {
            Write-Log "API error in output #2968 — skip escalation (gateway/credential condition, not capability; restart-on-next-cycle is the fix)" "WARN"
            return $null
        }
        $NextModel = Get-EscalatedModel -CurrentModel $CurrentModel
        if ($NextModel) {
            Write-Log "Echec detecte (subtype: $($Result.resultSubtype)), escalade modele: $CurrentModel -> $NextModel" "WARN"
            return $NextModel
        }
        Write-Log "Echec detecte mais deja au modele max ($CurrentModel)" "WARN"
    }

    return $null
}

# ============================================================================
# Commit Hash Validation (#1489 - Ghost commits prevention)
# ============================================================================

function Get-RealCommitHashes {
    <#
    .SYNOPSIS
    Extracts REAL commit hashes from git log, ignoring agent claims.
    Prevents ghost commit reports where agents fabricate hashes that don't exist.
    #>
    param([string]$WorktreePath)

    $hashes = @{
        parent = $null
        submodule = $null
        commits = @()
        error = $null
    }

    if (-not $WorktreePath -or -not (Test-Path $WorktreePath)) {
        $hashes.error = "WorktreePath not valid"
        return $hashes
    }

    try {
        Push-Location $WorktreePath
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Get parent repo HEAD (short hash)
        $parentHead = (& cmd /c "git rev-parse HEAD 2>&1") | Select-Object -First 1
        if ($parentHead -and $parentHead -notmatch 'fatal:') {
            $hashes.parent = $parentHead.Substring(0, [math]::Min(8, $parentHead.Length))
        }

        # Get submodule HEAD if exists
        $submodulePath = "mcps/internal/servers/roo-state-manager"
        if (Test-Path (Join-Path $WorktreePath $submodulePath)) {
            $subHead = (& cmd /c "git -C ""$submodulePath"" rev-parse HEAD 2>&1") | Select-Object -First 1
            if ($subHead -and $subHead -notmatch 'fatal:') {
                $hashes.submodule = $subHead.Substring(0, [math]::Min(8, $subHead.Length))
            }
        }

        # Get recent commits on branch (if any ahead of main)
        $recentCommits = (& cmd /c "git log main..HEAD --format=""%H"" 2>&1" | Where-Object { $_ -is [string] -and $_ -notmatch 'fatal:' }) | Select-Object -First 5
        foreach ($fullHash in $recentCommits) {
            if ($fullHash) {
                $hashes.commits += $fullHash.Substring(0, [math]::Min(8, $fullHash.Length))
            }
        }

        $ErrorActionPreference = $prevPref
    }
    catch {
        $hashes.error = "Error getting commit hashes: $_"
    }
    finally {
        Pop-Location
    }

    return $hashes
}

function Get-PullRequestRunTie {
    <#
    .SYNOPSIS
    The evidence tying a pull request to THIS worker run, read from what the run left in its checkouts (#5463).
    .DESCRIPTION
    The #3560 pass took a PR as the run's only when its author login equalled `git config user.name`
    of the worktree. Where the worker posts under another login that can never hold (ai-01: PRs by
    `jsboige`, commits by `myia-ai-01` — run of 15/12 on #5431, jsboige-mcp-servers#2219) and a run
    that had delivered read "FAIL — no actionable result produced". Neither tie below depends on who
    the seat is:
      head-commit   the PR head is the tip of the local branch of that name, or is — or was (HEAD
                    reflog) — the commit HEAD is at, in the worktree or its mcps/internal. The reflog
                    is what survives Reset-PhantomSubmodulePointers: `reset --hard origin/main` moves
                    the branch the agent was on, the commit it pushed stays in the log.
      lane-trailer  the PR head is in the local object store and carries the trailer `Lane: <lane>`
                    of this run — read by git itself, the fleet's lane identity.
    A remote-tracking ref is deliberately not read: a fetch puts every lane's PR head there.
    Known limit (rx#5478 review): a foreign PR whose exact head was checked out in this run's worktree
    during the run (the agent inspecting another lane's PR on the same issue) stays in the HEAD reflog
    and ties as head-commit; only the issue reference and the run window bound it. Refusing a head
    signed by another lane would close it, but $ClaimLane comes from the computer name, not verified
    equal to the Lane trailer on every seat: a mismatch there would bring back the false FAIL this
    function repairs.
    .OUTPUTS
    'head-commit' | 'lane-trailer' | $null (no tie, or nothing readable).
    #>
    param(
        [string[]]$CheckoutPaths = @(),
        $PullRequest,
        [string]$ClaimLane = $script:ClaimLane
    )

    $HeadProperty = if ($PullRequest) { $PullRequest.PSObject.Properties['HeadSha'] } else { $null }
    $HeadSha = if ($HeadProperty) { ([string]$HeadProperty.Value).Trim().ToLowerInvariant() } else { '' }
    if ($HeadSha -notmatch '^[0-9a-f]{40}$') { return $null }
    $HeadRef = "$($PullRequest.HeadRefName)".Trim()
    # The branch name reaches a cmd.exe command line: only plain ref names are passed through.
    if ($HeadRef -notmatch '^[A-Za-z0-9._/+-]+$') { $HeadRef = '' }

    foreach ($Path in $CheckoutPaths) {
        $PreviousPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            if ($HeadRef) {
                $BranchTip = [string]((& cmd /c "git -C ""$Path"" rev-parse --verify --quiet ""refs/heads/$HeadRef"" 2>nul") | Select-Object -First 1)
                if ($LASTEXITCODE -eq 0 -and $BranchTip.Trim().ToLowerInvariant() -eq $HeadSha) { return 'head-commit' }
            }
            $Head = [string]((& cmd /c "git -C ""$Path"" rev-parse HEAD 2>nul") | Select-Object -First 1)
            if ($LASTEXITCODE -eq 0 -and $Head.Trim().ToLowerInvariant() -eq $HeadSha) { return 'head-commit' }
            $Reflog = @(& cmd /c "git -C ""$Path"" reflog show HEAD --format=%H 2>nul")
            if ($LASTEXITCODE -eq 0 -and @($Reflog | Where-Object { $_ -is [string] -and $_.Trim().ToLowerInvariant() -eq $HeadSha }).Count -gt 0) { return 'head-commit' }
            if ($ClaimLane) {
                $LaneTrailers = @(& cmd /c "git -C ""$Path"" show -s --format=""%(trailers:key=Lane,valueonly)"" $HeadSha 2>nul")
                if ($LASTEXITCODE -eq 0 -and @($LaneTrailers | Where-Object { $_ -is [string] -and $_.Trim() -ieq $ClaimLane }).Count -gt 0) { return 'lane-trailer' }
            }
        }
        catch {
            Write-Log "Artifact reconciliation: run tie unreadable for ${Path}: $_" 'WARN'
        }
        finally {
            $ErrorActionPreference = $PreviousPreference
        }
    }
    return $null
}

function Get-DeliveredArtifacts {
    <#
    .SYNOPSIS
    Reconciles artifacts that were verifiably delivered during this worker run.
    This pass is read-only and never changes the stream verdict (#3560).
    .DESCRIPTION
    A pull request is the run's when it references the issue, was created since the run started,
    and is tied to the run: by its author and its checked-out branch, or by what the run left in
    its checkouts (#5463, Get-PullRequestRunTie). The tie that decided is kept on the artefact.
    #>
    param(
        $Task,
        [DateTime]$RunStartUtc,
        [string]$WorktreePath,
        [scriptblock]$PrListProvider = $null,
        [string]$ExpectedAuthor = $null,
        [hashtable]$ExpectedRefsByRepository = $null,
        [string]$ClaimLane = $script:ClaimLane
    )

    $Artifacts = @()
    $IssueNumber = if ($Task -and $Task.issueNumber) { [string]$Task.issueNumber } else { $null }
    $RunStart = $RunStartUtc.ToUniversalTime()

    if (-not $ExpectedRefsByRepository) {
        $ExpectedRefsByRepository = @{}
        if ($WorktreePath -and (Test-Path $WorktreePath)) {
            $ParentTop = [string]((& cmd /c "git -C ""$WorktreePath"" rev-parse --show-toplevel 2>nul") | Select-Object -First 1)
            $ParentBranch = [string]((& cmd /c "git -C ""$WorktreePath"" branch --show-current 2>nul") | Select-Object -First 1)
            if ($LASTEXITCODE -eq 0 -and $ParentBranch -and $ParentBranch -notin @('main', 'master')) {
                $ExpectedRefsByRepository['jsboige/roo-extensions'] = $ParentBranch
            }

            $SubmodulePath = Join-Path $WorktreePath 'mcps/internal'
            if (Test-Path $SubmodulePath) {
                $SubmoduleTop = [string]((& cmd /c "git -C ""$SubmodulePath"" rev-parse --show-toplevel 2>nul") | Select-Object -First 1)
                $SubmoduleIsPopulated = $LASTEXITCODE -eq 0 -and $SubmoduleTop -and $SubmoduleTop -ne $ParentTop
                if ($SubmoduleIsPopulated) {
                    $SubmoduleBranch = [string]((& cmd /c "git -C ""$SubmodulePath"" branch --show-current 2>nul") | Select-Object -First 1)
                    if ($LASTEXITCODE -eq 0 -and $SubmoduleBranch -and $SubmoduleBranch -notin @('main', 'master')) {
                        $ExpectedRefsByRepository['jsboige/jsboige-mcp-servers'] = $SubmoduleBranch
                    }
                }
            }
        }
    }

    if ($IssueNumber -and -not $ExpectedAuthor -and $WorktreePath -and (Test-Path $WorktreePath)) {
        $PreviousPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $ExpectedAuthor = [string]((& cmd /c "git -C ""$WorktreePath"" config --get user.name 2>nul") | Select-Object -First 1)
            if ($LASTEXITCODE -ne 0) { $ExpectedAuthor = $null }
        }
        catch {
            $ExpectedAuthor = $null
        }
        finally {
            $ErrorActionPreference = $PreviousPreference
        }
    }

    # #5463: what the run left is read in its own checkouts — the worktree, and mcps/internal. Both
    # are read only when they are their own toplevel: `git -C` in a de-registered worktree or an
    # unpopulated folder climbs to another repository and answers in its name (#3454).
    $CheckoutPaths = @()
    if ($WorktreePath -and (Test-WorktreeUsable -WorktreePath $WorktreePath)) {
        $CheckoutPaths += ([string]$WorktreePath).TrimEnd('\', '/')
        $RunSubmodulePath = Join-Path $CheckoutPaths[0] 'mcps/internal'
        if (Test-WorktreeUsable -WorktreePath $RunSubmodulePath) { $CheckoutPaths += $RunSubmodulePath }
    }

    if ($IssueNumber -and ($ExpectedAuthor -or $CheckoutPaths.Count -gt 0)) {
        $IssuePattern = "#$([regex]::Escape($IssueNumber))([^0-9]|$)"
        $CreatedQualifier = $RunStart.ToString('yyyy-MM-ddTHH:mm:ssZ', [System.Globalization.CultureInfo]::InvariantCulture)
        $SearchQuery = "#$IssueNumber in:title,body created:>=$CreatedQualifier"
        foreach ($Repository in @('jsboige/roo-extensions', 'jsboige/jsboige-mcp-servers')) {
            $PreviousPreference = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                if ($PrListProvider) {
                    # Lot 8 : le provider de test rend des items AU CONTRAT DU MODULE
                    # (PascalCase : Number/Title/Body/Url/HeadRefName/CreatedAt(string ISO)/
                    # AuthorLogin) — même forme que la jambe par défaut ci-dessous.
                    $PullRequests = @(& $PrListProvider $Repository $SearchQuery | Where-Object { $null -ne $_ })
                    $GhExitCode = 0
                } else {
                    # Lot 8 (#4150) : lecture REST via module. L'ancien
                    # `--search "#N in:title,body created:>=X" --limit 1000` devient un
                    # listing created desc COUPÉ à $RunStart (CreatedSince) : une PR créée
                    # avant le début du run ne peut pas être un artefact de CE run — le
                    # cutoff arrête la pagination au lieu du --limit arbitraire. La
                    # pré-filtration `#N in:title,body` du search est redondante : le match
                    # exact (frontière de mot), le timestamp, l'auteur et la branche sont
                    # revérifiés localement ci-dessous.
                    $prListResult = Get-PullRequestSummary -Repo $Repository -State all -IncludeBody -CreatedSince $RunStart
                    $GhExitCode = if ($prListResult.Ok) { 0 } else { 1 }
                    $PullRequests = if ($prListResult.Ok) { @($prListResult.Items) } else { @() }
                }
                $ErrorActionPreference = $PreviousPreference
                if ($GhExitCode -ne 0) { continue }
                foreach ($PullRequest in $PullRequests) {
                    # Lot 8 : champs au contrat du module (PascalCase). CreatedAt est
                    # une string ISO seconde-précision — même forme sous 5.1 et pwsh 7+.
                    $CreatedAt = [DateTime]::Parse(
                        [string]$PullRequest.CreatedAt,
                        [System.Globalization.CultureInfo]::InvariantCulture,
                        [System.Globalization.DateTimeStyles]::RoundtripKind
                    ).ToUniversalTime()
                    $ReferencesIssue = ("$($PullRequest.Title)" -match $IssuePattern) -or ("$($PullRequest.Body)" -match $IssuePattern)
                    $PullRequestAuthor = if ($PullRequest.AuthorLogin) { [string]$PullRequest.AuthorLogin } else { $null }
                    $ExpectedRef = [string]$ExpectedRefsByRepository[$Repository]
                    $MatchesRunProvenance = $ExpectedRef -and ("$($PullRequest.HeadRefName)" -eq $ExpectedRef)
                    if ($ReferencesIssue -and $CreatedAt -ge $RunStart) {
                        # #5463: the author comparison holds only where the seat's GitHub login is its
                        # `git config user.name`; elsewhere the tie is what the run left in its checkouts.
                        $RunTie = $null
                        if ($ExpectedAuthor -and $PullRequestAuthor -eq $ExpectedAuthor -and $MatchesRunProvenance) {
                            $RunTie = 'author+branch'
                        }
                        elseif ($CheckoutPaths.Count -gt 0) {
                            $RunTie = Get-PullRequestRunTie -CheckoutPaths $CheckoutPaths -PullRequest $PullRequest -ClaimLane $ClaimLane
                        }
                        if ($RunTie) {
                            Write-Log "Artifact reconciliation (#5463): $Repository#$($PullRequest.Number) tied to the run by $RunTie" 'INFO'
                            $Artifacts += [PSCustomObject]@{
                                Type = 'pull_request'
                                Repository = $Repository
                                Number = [int]$PullRequest.Number
                                Url = [string]$PullRequest.Url
                                Ref = [string]$PullRequest.HeadRefName
                                CreatedAt = $CreatedAt.ToString('o')
                                Tie = $RunTie
                            }
                        }
                    }
                }
            }
            catch {
                Write-Log "Artifact reconciliation: PR lookup failed for $Repository`: $_" 'WARN'
            }
            finally {
                $ErrorActionPreference = $PreviousPreference
            }
        }
    }

    if ($WorktreePath -and (Test-Path $WorktreePath)) {
        $PreviousPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $Branch = (& cmd /c "git -C ""$WorktreePath"" branch --show-current 2>nul") | Select-Object -First 1
            if ($LASTEXITCODE -eq 0 -and $Branch -and $Branch -notin @('main', 'master')) {
                $RemoteLine = (& cmd /c "git -C ""$WorktreePath"" ls-remote origin ""refs/heads/$Branch"" 2>nul") | Select-Object -First 1
                if ($LASTEXITCODE -eq 0 -and $RemoteLine -match '^([0-9a-f]{40})\s+') {
                    $RemoteHash = $Matches[1]
                    $CommittedAtText = (& cmd /c "git -C ""$WorktreePath"" show -s --format=%cI $RemoteHash 2>nul") | Select-Object -First 1
                    if ($LASTEXITCODE -eq 0 -and $CommittedAtText) {
                        $CommittedAt = [DateTime]::Parse(
                            [string]$CommittedAtText,
                            [System.Globalization.CultureInfo]::InvariantCulture,
                            [System.Globalization.DateTimeStyles]::RoundtripKind
                        ).ToUniversalTime()
                        $PrForBranch = @($Artifacts | Where-Object { $_.Type -eq 'pull_request' -and $_.Ref -eq $Branch })
                        if ($CommittedAt -ge $RunStart -and $PrForBranch.Count -eq 0) {
                            $Artifacts += [PSCustomObject]@{
                                Type = 'remote_branch'
                                Repository = 'origin'
                                Number = $null
                                Url = $null
                                Ref = [string]$Branch
                                Commit = $RemoteHash
                                CreatedAt = $CommittedAt.ToString('o')
                            }
                        }
                    }
                }
            }
            $ErrorActionPreference = $PreviousPreference
        }
        catch {
            Write-Log "Artifact reconciliation: remote branch lookup failed: $_" 'WARN'
        }
        finally {
            $ErrorActionPreference = $PreviousPreference
        }
    }

    return @($Artifacts)
}

function Get-RunProvenance {
    <#
    .SYNOPSIS
    Branch names and tip commits this run left in its worktree — parent and submodule.
    .DESCRIPTION
    #5450: what ties a pull request to THIS run when its author cannot. The #3560 pass
    compares the PR author with `git config user.name`; on the coordinator's seat the
    worker posts under a GitHub login that holds another value (run of 15/12 on #5431:
    PR opened in the submodule repo, verdict "FAIL — no actionable result produced").
    A checkout on main/master contributes no BRANCH name (its tip still does), and so does a
    detached submodule checkout, which is what `git submodule update` leaves (review of rx#5465).
    The submodule is read from the record left by Reset-PhantomSubmodulePointers when the
    phantom-pointer guard already reverted it (#5386), else from the checkout itself.
    .OUTPUTS
    @{ Branches = @(); Commits = @() } — read-only; empty when nothing is readable; plus
    Unread = 'worktree gone' when the worktree is. The premise Get-InterruptedDelivery
    rests on (#5605): a worktree that can be read answers at least its tip, as a SHA-1
    commit id of 40 hexadecimal characters (the form `rev-parse HEAD` prints on a SHA-1
    repository). Two exceptions leave it empty although readable, and both are then
    reported unverified, never as a measured absence: a SHA-256 repository (64
    characters, not retained) and an unborn HEAD (no commit yet).
    #>
    param([string]$WorktreePath)

    $Branches = @()
    $Commits = @()
    # Why nothing can be read from the worktree, when that is known (#5605, review of
    # rx#5608): returned as `Unread`, so the pass names it in its reason.
    $Unread = ''
    try {
        # A trailing separator before the closing quote breaks the argument once cmd hands the
        # line to git: the reads answer nothing and the provenance silently comes out empty
        # (review of rx#5465). Strip it first, as Test-WorktreeUsable does.
        $WorktreePath = ([string]$WorktreePath).TrimEnd('\', '/')
        if (-not $WorktreePath) { return @{ Branches = @(); Commits = @() } }
        if (Test-WorktreeUsable -WorktreePath $WorktreePath) {
            # stderr discarded at the cmd.exe layer (#3731): PS sees strings only, under any EAP.
            $Read = {
                param([string]$Path, [string]$Arguments)
                [string]((& cmd /c "git -C ""$Path"" $Arguments 2>nul") | Select-Object -First 1)
            }
            $Checkouts = @(
                [pscustomobject]@{
                    Branch = & $Read $WorktreePath 'branch --show-current'
                    Commit = & $Read $WorktreePath 'rev-parse HEAD'
                }
            )
            # The guard's record first: it was written while the submodule was there, right
            # before the revert. Without a record, the checkout is read — and it answers for
            # itself only when it is its own toplevel: an unpopulated folder lets `git -C`
            # climb to the parent repository (#3454).
            $Recorded = @($script:RevertedSubmoduleTips | Where-Object { $_ -and $_.Path -eq 'mcps/internal' })
            $SubmodulePath = Join-Path $WorktreePath 'mcps/internal'
            if ($Recorded.Count -gt 0) {
                $Checkouts += @($Recorded | ForEach-Object {
                    [pscustomobject]@{ Branch = $_.Branch; Commit = $_.Commit }
                })
            } elseif (Test-Path -LiteralPath $SubmodulePath) {
                $ParentTop = & $Read $WorktreePath 'rev-parse --show-toplevel'
                $SubmoduleTop = & $Read $SubmodulePath 'rev-parse --show-toplevel'
                if ($SubmoduleTop -and $SubmoduleTop -ne $ParentTop) {
                    $Checkouts += [pscustomobject]@{
                        Branch = & $Read $SubmodulePath 'branch --show-current'
                        Commit = & $Read $SubmodulePath 'rev-parse HEAD'
                    }
                }
            }
            foreach ($Checkout in $Checkouts) {
                # The default branch is no name of this run (nothing is pushed under it), but
                # its tip can be: an agent that committed on the branch it found checked out
                # pushes that tip under the PR's head ref, without ever naming it locally.
                $Branch = ([string]$Checkout.Branch).Trim()
                if ($Branch -and $Branch -notin @('main', 'master')) { $Branches += $Branch }
                $Commit = ([string]$Checkout.Commit).Trim()
                if ($Commit -match '^[0-9a-f]{40}$') { $Commits += $Commit }
            }
        } else {
            # #5605 (review of rx#5608): gone, or de-registered so that `git -C` climbs
            # to the main checkout. Logged with the path: the pass holds the issue lock
            # on an empty provenance, and the coordinator needs a trail to check.
            $Unread = 'worktree gone'
            Write-Log "Interrupted delivery: run provenance unreadable, worktree gone or no longer its own repository: $WorktreePath" 'WARN'
        }
    }
    catch {
        Write-Log "Interrupted delivery: run provenance unreadable for ${WorktreePath}: $_" 'WARN'
    }
    $Provenance = @{ Branches = @($Branches | Select-Object -Unique); Commits = @($Commits | Select-Object -Unique) }
    if ($Unread) { $Provenance['Unread'] = $Unread }
    return $Provenance
}

function Get-InterruptedDelivery {
    <#
    .SYNOPSIS
    Work that a run classified FAILURE on an API error still pushed (#5450).
    .DESCRIPTION
    Read-only fallback for the run the #3560 reconciliation recognised nothing from.
    Run of 15/12 on #5431 (myia-ai-01): the agent pushed its submodule branch and opened
    its PR there, its last turn was cut by an API error, the launcher posted
    "FAIL — no actionable result produced" — and the coordinator read a run to redispatch.
    Evidence, strongest first:
      1. an OPEN pull request in either repository, created since the run started, that
         references the issue and whose head branch — or head commit — is one this run
         left in its worktree: pushed by this run, read WITHOUT the PR author;
      2. else a comment posted on the issue after this lane's claim by the login that
         posted the claim, other than a claim/release/result marker.
    An unreadable source is never read as proof of absence (review of rx#5465): when a
    listing failed and no evidence was found, the pass says so (Kind 'unverified', Reason)
    instead of returning $null, which the caller would report as the plain
    "FAIL — no actionable result produced" and would release the issue lock on.
    The run provenance is a source too (#5605): a worktree that can be read answers at
    least its tip, so no branch and no commit means nothing was read from it. The PR leg
    has nothing to match on and is not attempted; without evidence in the thread, the
    pass says so instead of returning $null.
    .OUTPUTS
    $null (every source read, nothing delivered), or
    [pscustomobject]@{ Kind = 'pull_request'; Repository; Number; Url },
    [pscustomobject]@{ Kind = 'comment'; Count; LatestAt }, or
    [pscustomobject]@{ Kind = 'unverified'; Reason }.
    #>
    param(
        $Task,
        [DateTime]$RunStartUtc,
        [hashtable]$Provenance,
        [string]$ClaimLane,
        [scriptblock]$PrListProvider = $null,
        [scriptblock]$IssueCommentsProvider = $null
    )

    $IssueNumber = if ($Task -and $Task.issueNumber) { [string]$Task.issueNumber } else { $null }
    if (-not $IssueNumber) { return $null }
    $RunStart = $RunStartUtc.ToUniversalTime()
    if (-not $Provenance) { $Provenance = @{} }
    $Branches = @($Provenance['Branches'] | Where-Object { $_ })
    $Commits = @($Provenance['Commits'] | Where-Object { $_ })
    $Unverified = { param([string]$Why) [pscustomobject]@{ Kind = 'unverified'; Reason = $Why } }

    # True as soon as the PR source could not be read: the absence of a matching PR is
    # then unproven, never read as "nothing was delivered" (review of rx#5465). A worktree
    # that can be read answers at least its tip (Get-RunProvenance): no branch and no
    # commit means nothing was read from it, and the PR leg - with nothing to match on -
    # is not attempted (#5605).
    $ProvenanceUnread = $Branches.Count -eq 0 -and $Commits.Count -eq 0
    $PrLookupFailed = $ProvenanceUnread
    $PrUnreadWhy = if ($ProvenanceUnread) {
        # #5605 (review of rx#5608): the reason names why, when the provenance read
        # knows it (Get-RunProvenance: `Unread`).
        'run provenance unreadable: no branch or commit was read from the worktree' +
            $(if ($Provenance['Unread']) { " ($($Provenance['Unread']))" } else { '' })
    } else {
        'pull request listing failed'
    }
    if ($Branches.Count -gt 0 -or $Commits.Count -gt 0) {
        # "#N" or "/issues/N" (the GitHub URL form), each at a digit boundary: #54310 is not #5431.
        $IssuePattern = "(?:#|/issues/)$([regex]::Escape($IssueNumber))([^0-9]|$)"
        foreach ($Repository in @('jsboige/roo-extensions', 'jsboige/jsboige-mcp-servers')) {
            $PreviousPreference = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                if ($PrListProvider) {
                    $PullRequests = @(& $PrListProvider $Repository | Where-Object { $null -ne $_ })
                } else {
                    # Open pull requests created since the run started (the listing stops at
                    # $RunStart), bodies included for the issue reference.
                    $prListResult = Get-PullRequestSummary -Repo $Repository -State open -IncludeBody -CreatedSince $RunStart
                    if (-not $prListResult.Ok) { $PrLookupFailed = $true; continue }
                    $PullRequests = @($prListResult.Items)
                }
                foreach ($PullRequest in $PullRequests) {
                    $CreatedAt = [DateTime]::Parse(
                        [string]$PullRequest.CreatedAt,
                        [System.Globalization.CultureInfo]::InvariantCulture,
                        [System.Globalization.DateTimeStyles]::RoundtripKind
                    ).ToUniversalTime()
                    $ReferencesIssue = ("$($PullRequest.Title)" -match $IssuePattern) -or ("$($PullRequest.Body)" -match $IssuePattern)
                    $HeadIsFromThisRun = ("$($PullRequest.HeadRefName)" -in $Branches) -or ("$($PullRequest.HeadSha)" -in $Commits)
                    if ("$($PullRequest.State)" -eq 'OPEN' -and $CreatedAt -ge $RunStart -and $ReferencesIssue -and $HeadIsFromThisRun) {
                        return [pscustomobject]@{
                            Kind       = 'pull_request'
                            Repository = $Repository
                            Number     = [int]$PullRequest.Number
                            Url        = [string]$PullRequest.Url
                        }
                    }
                }
            }
            catch {
                $PrLookupFailed = $true
                Write-Log "Interrupted delivery: PR lookup failed for $Repository`: $_" 'WARN'
            }
            finally {
                $ErrorActionPreference = $PreviousPreference
            }
        }
    }

    if (-not $ClaimLane) {
        if ($PrLookupFailed) { return (& $Unverified "$PrUnreadWhy (no claim lane to read the issue thread)") }
        return $null
    }
    $CommentLookupFailed = $false
    $PreviousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        if ($IssueCommentsProvider) {
            $Comments = @(& $IssueCommentsProvider $IssueNumber | Where-Object { $null -ne $_ })
        } else {
            $commentsResult = Get-IssueComments -Repo 'jsboige/roo-extensions' -Number ([int]$IssueNumber)
            if (-not $commentsResult.Ok) {
                $CommentLookupFailed = $true
                $Comments = @()
            } else {
                $Comments = @($commentsResult.Items)
            }
        }
    }
    catch {
        $CommentLookupFailed = $true
        $Comments = @()
        Write-Log "Interrupted delivery: issue comment lookup failed for #$IssueNumber`: $_" 'WARN'
    }
    finally {
        $ErrorActionPreference = $PreviousPreference
    }
    if ($CommentLookupFailed) {
        $Why = if (-not $PrLookupFailed) { 'issue comment listing failed' }
               elseif ($ProvenanceUnread) { "$PrUnreadWhy and issue comment listing failed" }
               else { 'pull request and issue comment listing failed' }
        return (& $Unverified $Why)
    }
    # From here on the thread was read. An empty result is a measured absence only when
    # the PR source was read too; otherwise its reason is carried.
    $Absent = if ($PrLookupFailed) { & $Unverified $PrUnreadWhy } else { $null }

    # The window opens at this lane's latest claim (a resumed run works under an earlier
    # run's): "[CLAIMED] by <agent> on <lane> at <timestamp>" (Claim-GitHubIssue), read at
    # the very start of a comment's body. A comment that QUOTES a claim (GitHub writes
    # "> [CLAIMED] by …") is not one: it would open the window under the quoter's login
    # (review of rx#5465).
    $ClaimPattern = '\A\[CLAIMED\]\s+by\s+\S+\s+on\s+' + [regex]::Escape($ClaimLane) + '(?=\s|$)'
    $ClaimIndex = -1
    for ($i = 0; $i -lt $Comments.Count; $i++) {
        if ("$($Comments[$i].body)" -match $ClaimPattern) { $ClaimIndex = $i }
    }
    if ($ClaimIndex -lt 0) { return $Absent }
    $ClaimLogin = [string]$Comments[$ClaimIndex].author.login
    if (-not $ClaimLogin) { return $Absent }

    # A marker is read only at the very start of the body (first non-empty line, at most a
    # markdown emphasis or heading): a comment that QUOTES a marker line further down is
    # still that login's note (review of rx#5465, P3-1).
    $MarkerPattern = '\A\s*(?:#{1,6}[ \t]+|\*\*|__)?\[(CLAIMED|RELEASED|RESULT|DONE)\]'
    $Count = 0
    $LatestAt = $null
    for ($i = $ClaimIndex + 1; $i -lt $Comments.Count; $i++) {
        if ([string]$Comments[$i].author.login -ne $ClaimLogin) { continue }
        if ("$($Comments[$i].body)" -match $MarkerPattern) { continue }
        $Count++
        $LatestAt = [string]$Comments[$i].createdAt
    }
    if ($Count -eq 0) { return $Absent }
    return [pscustomobject]@{ Kind = 'comment'; Count = $Count; LatestAt = $LatestAt }
}

function Test-WorktreeUsable {
    <#
    .SYNOPSIS
    True only when $WorktreePath still exists AND is its own git toplevel.
    An agent can de-register its worktree itself (01/11, #2609 run): the folder stays,
    but `git -C` inside it climbs to the main checkout and answers in its name, so every
    worktree check then measures the wrong repository.
    #>
    param([string]$WorktreePath)

    if (-not $WorktreePath -or -not (Test-Path -LiteralPath $WorktreePath)) { return $false }
    # A trailing backslash before the closing quote reads as an escaped quote (`\"`) once
    # cmd hands the line to git: the argument breaks and git fails. Strip it first.
    $Target = $WorktreePath.TrimEnd('\', '/')
    if (-not $Target) { return $false }
    try {
        # stderr discarded at the cmd.exe layer (#3731): PS sees strings only, under any EAP.
        $Top = [string]((& cmd /c "git -C ""$Target"" rev-parse --show-toplevel 2>nul") | Select-Object -First 1)
        if ($LASTEXITCODE -ne 0 -or -not $Top) { return $false }
        $Sep = [IO.Path]::DirectorySeparatorChar
        $Norm = { param($p) [IO.Path]::GetFullPath(($p.Trim() -replace '[\\/]', $Sep)).TrimEnd($Sep) }
        return [string]::Equals((& $Norm $Top), (& $Norm $WorktreePath), [StringComparison]::OrdinalIgnoreCase)
    }
    catch {
        return $false
    }
}

function Test-CommitHashExists {
    <#
    .SYNOPSIS
    Validates if a commit hash actually exists in the repo.
    Used to detect ghost hashes claimed by agents.
    #>
    param(
        [string]$WorktreePath,
        [string]$Hash
    )

    if (-not $WorktreePath -or -not $Hash) { return $false }

    try {
        Push-Location $WorktreePath
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        # Test both parent and submodule
        $parentTest = & cmd /c "git cat-file -t $Hash 2>&1"
        $submoduleTest = & cmd /c "git -C ""mcps/internal/servers/roo-state-manager"" cat-file -t $Hash 2>&1"

        $ErrorActionPreference = $prevPref
        Pop-Location

        return ($parentTest -notmatch 'fatal:') -or ($submoduleTest -notmatch 'fatal:')
    }
    catch {
        Pop-Location
        return $false
    }
}

function Get-ClaimedCommitHashTokens {
    <#
    .SYNOPSIS
    Commit-hash claim candidates in an agent's output (#1489), digests excluded (#4524).
    .DESCRIPTION
    Same matcher that used to live inline in Report-Results, extracted to be testable.
    A bare lowercase 8-hex token (or a full 40-char SHA) is a claim candidate UNLESS the
    surrounding text says it is a digest quoted as evidence (#4524, incident #4334:
    « identical settings.json sha256 (`261e2567…`) » was a proof of NON-writing, and the
    detector turned it into a ghost-commit accusation):
      - preceded on the same line, within 20 characters, by sha256 / sha-256 / md5 /
        digest, any case (the (?i:) scope also covers Get-FileHash's « SHA256 » label);
      - directly followed by the typographic ellipsis (U+2026), the explicit truncation
        marker of a longer digest. ASCII "..." is deliberately NOT excluded: a real claim
        followed by "..." (« commits abc12345... and more ») must stay detected.
    .NOTES
    The keyword lookbehind uses .NET variable-length lookbehind; '.' does not cross a
    newline, so a keyword on the previous line does not exempt the token. The hex part
    stays case-sensitive (lowercase only, like git SHAs), unlike the keyword scope.
    #>
    param([string]$Output)

    if (-not $Output) { return @() }
    $Pattern = '(?<![0-9a-fx-])(?<!\b(?i:sha-?256|md5|digest).{0,20})[0-9a-f]{8}(?:[0-9a-f]{32})?(?![0-9a-f…-])'
    [regex]::Matches($Output, $Pattern) | ForEach-Object { $_.Value } | Select-Object -Unique
}

function Report-Results {
    param($Task, $Result, [string]$FinalMode, [string]$WorktreePath = $null, [array]$DeliveredArtifacts = @(), [object]$InterruptedDelivery = $null, [object]$TimeLimitPreservation = $null)

    Write-Log "Rapport des résultats au coordinateur..."

    # #1489: Get REAL commit hashes to prevent ghost reports
    # Test-WorktreeUsable, not Test-Path: a de-registered worktree folder answers for the
    # main checkout, so its "real hashes" and the ghost check below would measure it instead.
    $WorktreeUsable = Test-WorktreeUsable -WorktreePath $WorktreePath
    $RealHashes = if ($WorktreeUsable) {
        Get-RealCommitHashes -WorktreePath $WorktreePath
    } else {
        $null
    }

    # Truncate output to last 80 lines to keep reports readable
    $OutputLines = $Result.output -split "`n"
    $TruncatedOutput = if ($OutputLines.Count -gt 80) {
        $Skipped = $OutputLines.Count - 80
        "... ($Skipped lines truncated)`n" + ($OutputLines | Select-Object -Last 80) -join "`n"
    } else {
        $Result.output
    }

    # #1489: Detect if agent claimed commits but none exist (ghost hashes)
    $GhostHashWarning = ""
    if ($WorktreePath -and -not $WorktreeUsable) {
        $GhostHashWarning = "`n`n**Ghost-hash check skipped:** the worktree ``$WorktreePath`` was no longer its own git toplevel at report time (de-registered during the run) — claimed commits are NOT verified here, which is not a proof they are absent."
    }
    if ($RealHashes -and $Result.success) {
        # Case-sensitive + boundary guards: git SHAs are lowercase hex, so -CaseSensitive
        # rejects uppercase hex in Windows error codes (e.g. 0x800710E0). The lookbehind
        # (?<![0-9a-fx-]) skips runs preceded by 'x' (the 0x of an HRESULT), another hex
        # digit, or '-'; the lookahead (?![0-9a-f-]) avoids 8-char sub-windows of longer
        # runs. The optional {32} group keeps FULL 40-char SHAs detectable: without it the
        # lookahead makes every window of a 40-char run fail, so a fabricated full-length
        # hash — the most convincing kind — would slip past the detector entirely.
        # The '-' in both boundary guards excludes UUID segments: every lowercase UUID
        # (session IDs, scratchpad GUID paths) starts with an 8-hex group followed by '-',
        # which matched the 8-char form and raised false "ghost commit" accusations —
        # the first segment is dash-adjacent by construction, SHAs in claims are not.
        # Accepted trade: a SHA glued to a dash on either side (abc12345-suffix) is no
        # longer detected — not a claim pattern workers produce.
        # Digest quotes are not claims either (#4524): a sha256/md5/digest label on the
        # same line within 20 chars, or a token cut with '…', is evidence, not a commit.
        $claimedHashes = @(Get-ClaimedCommitHashTokens -Output $Result.output)
        if ($claimedHashes) {
            $invalidHashes = @()
            foreach ($claimedHash in $claimedHashes) {
                if (-not (Test-CommitHashExists -WorktreePath $WorktreePath -Hash $claimedHash)) {
                    $invalidHashes += $claimedHash
                }
            }
            if ($invalidHashes.Count -gt 0) {
                $GhostHashWarning = "`n`n**⚠️ WARNING: Ghost commit hashes detected**`nAgent claimed commits that don't exist: $($invalidHashes -join ', ')`nReal hashes: parent=$($RealHashes.parent), submodule=$($RealHashes.submodule)"
            }
        }
    }

    $StatusLabel = if ($Result.timeLimitHit) {
        "⏱️ ARRÊTÉ — stopped by the time limit (never success)"
    } elseif ($Result.success) {
        "✅ SUCCÈS"
    } else {
        "❌ ÉCHEC"
    }
    $TimeLimitLines = ""
    if ($Result.timeLimitHit) {
        if ($TimeLimitPreservation) {
            # #5708 (revue indépendante du 23/12): ne pas AFFIRMER l'arrêt quand il
            # n'a pas été confirmé — l'affirmation et l'avertissement se
            # contrediraient dans le même rapport.
            $StopSentence = if ($Result.timeLimitStopFailed) {
                "L'arrêt du processus modèle et de ses enfants n'a PAS été confirmé (voir logs); le script a exécuté sa phase de fin."
            } else {
                "Le processus modèle et ses enfants ont été arrêtés; le script a exécuté sa phase de fin."
            }
            $TimeLimitLines += "**Limite de temps interne atteinte (#5708) — stopped by the time limit, jamais un succès.** $StopSentence`n"
            if ($TimeLimitPreservation.Error) {
                $TimeLimitLines += "- Préservation EN ÉCHEC: $($TimeLimitPreservation.Error)`n- Worktree conservé: ``$($TimeLimitPreservation.WorktreePath)```n"
            } elseif ($TimeLimitPreservation.Preserved) {
                $TimeLimitLines += "- Travail inachevé commité (local seulement, non poussé): branche ``$($TimeLimitPreservation.Branch)``, commit ``$($TimeLimitPreservation.Commit)``, worktree ``$($TimeLimitPreservation.WorktreePath)```n"
                foreach ($SubCommit in @($TimeLimitPreservation.SubmoduleCommits)) {
                    if ($SubCommit.Success) {
                        $TimeLimitLines += "- Sous-module ``$($SubCommit.Path)``: branche ``$($SubCommit.Branch)``, commit ``$($SubCommit.Commit)```n"
                    }
                }
                $TimeLimitLines += "- Reste à faire: $($TimeLimitPreservation.WhatLeft)`n"
            } elseif ($TimeLimitPreservation.NoChanges) {
                $TimeLimitLines += "- Aucun changement à préserver — verrou/claim libéré.`n"
            }
        } else {
            $TimeLimitLines += "**Limite de temps interne atteinte (#5708) — stopped by the time limit, jamais un succès.**`n"
        }
        if ($Result.timeLimitStopFailed) {
            $TimeLimitLines += "- ⚠️ Arrêt du processus non confirmé (voir logs) — verrou maintenu pour inspection.`n"
        }
    }

    $ReportMessage = @"
## Worker Report - $($env:COMPUTERNAME)

**Tâche:** $($Task.id) - $($Task.subject)
**Mode utilisé:** $FinalMode
**Statut:** $StatusLabel
$TimeLimitLines
**Itérations:** $($Result.iterations)
$(if (-not $Result.streamValid) { "**Stream:** ⚠️ INVALIDE (ParseErrors: $($Result.parseErrorCount))" })
$(if ($Result.resultSubtype -and $Result.resultSubtype -ne "success") { "**Coupure gateway:** ❌ subtype=$($Result.resultSubtype) (session coupée, output probablement incomplet)" })
$(if ($Result.emptyResponseCount -and $Result.emptyResponseCount -gt 0) { "**Empty responses:** ⚠️ $($Result.emptyResponseCount) iteration(s) produced no content (#2578 saturation suspected — loop broken, next cycle = fresh session)" })
$(if ($Result.apiErrorInOutput) { "**Erreur API dans l'output:** ❌ Le gateway a retourné subtype=success mais l'output contient une erreur API (rate limit / credentials manquants / upstream 500). Run interrompu — à refaire, pas un succès (#2968). Raison détaillée dans l'output brut ci-dessous." })
$(if ($Result.claudeCodeVersionTooOld) { "**CLI trop ancien:** ❌ \`claude_code_version_too_old\` — le CLI Claude Code de cette machine ne supporte pas le modèle demandé (message API : « version X or newer is required », dans l'output brut). Remède machine-side : mettre à jour le CLI (\`claude install latest\`), NE PAS re-dispatcher la tâche (#3905)." })
$(if ($RealHashes -and $RealHashes.parent) { "**Commit parent:** $($RealHashes.parent)" })
$(if ($RealHashes -and $RealHashes.submodule) { "**Commit submodule:** $($RealHashes.submodule)" })
$(if ($RealHashes -and $RealHashes.commits.Count -gt 0) { "**Commits créés:** $($RealHashes.commits -join ', ')" })
$(if ($DeliveredArtifacts.Count -gt 0) {
    $ArtifactLines = @($DeliveredArtifacts | ForEach-Object {
        if ($_.Type -eq 'pull_request') { "- PR #$($_.Number) $($_.Url) ($($_.Repository), créée $($_.CreatedAt))" }
        else { "- Branche distante ``$($_.Ref)`` commit ``$($_.Commit)`` ($($_.CreatedAt))" }
    }) -join "`n"
    "**Livraison vérifiée (réconciliation #3560) — ne pas redispatcher :**`n$ArtifactLines"
})
$(if ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'pull_request') {
    "**Run interrompu (erreur API) mais travail poussé par ce run (#5450) — à vérifier avant tout redispatch :**`n- PR #$($InterruptedDelivery.Number) $($InterruptedDelivery.Url) ($($InterruptedDelivery.Repository))"
})
$(if ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'comment') {
    "**Run interrompu (erreur API) ; $($InterruptedDelivery.Count) commentaire(s) sur l'issue depuis le claim, par le login qui l'a posé (#5450) — lire ce qui a été livré avant tout redispatch.**"
})
$(if ($InterruptedDelivery -and $InterruptedDelivery.Kind -eq 'unverified') {
    "**Run interrompu (erreur API) ; livraison NON vérifiée ($($InterruptedDelivery.Reason)) (#5450) — une erreur de lecture n'est pas une preuve qu'aucune livraison n'a eu lieu ; vérifier avant tout redispatch.**"
})
$(if ($script:RescuedSubmoduleBranches.Count -gt 0) {
    $SubmodRescueLines = @($script:RescuedSubmoduleBranches | ForEach-Object {
        "- Branche de sauvetage ``$($_.Branch)`` commit ``$($_.Commit)`` ($($_.Path))"
    }) -join "`n"
    "**Travail submodule préservé (#3944, #1156 v2 / web1 29/09) — review requise, ne pas redispatcher :**`n$SubmodRescueLines"
})
$(if ($script:SkippedSubmoduleTips.Count -gt 0) {
    # #5386 point 2: one line per skipped tip — nothing pushed, pointer back on main.
    $SkippedTipLines = @($script:SkippedSubmoduleTips | ForEach-Object {
        "- Pointe submodule ``$($_.Path)`` @ ``$($_.Commit)`` — saut sans sauvetage, verdict $($_.Verdict)"
    }) -join "`n"
    "**Pointe submodule déjà livrée (#5386 point 2) — rien poussé, pointeur remis sur main :**`n$SkippedTipLines"
})
$(if ($script:PhantomRescueRefused) {
    # Review 18/12: one line per reason-tagged refusal of the run (none survives only in the log).
    $PreservedReport = @(Get-TaggedRefusals -Flag $script:PhantomRescueRefused)
    $RefusedLines = @($PreservedReport | ForEach-Object {
        $RefNote = Get-PhantomRefusalNote $_
        "- ``$($_.Path)`` — $RefNote`n- Worktree conservé : ``$($_.WorktreePath)``"
    }) -join "`n"
    if ($PreservedReport.Count -eq 1) {
        "**Remise-en-place submodule REFUSÉE (#5386 point 3) — travail local préservé dans le worktree uniquement, ne pas redispatcher :**`n$RefusedLines"
    } elseif ($PreservedReport.Count -gt 1) {
        "**Remise-en-place submodule REFUSÉE (#5386 point 3, $($PreservedReport.Count) sous-modules) — travail local préservé dans le worktree uniquement, ne pas redispatcher :**`n$RefusedLines"
    }
})
$GhostHashWarning

### Output
``````
$TruncatedOutput
``````

### Logs
Voir: $LogFile
"@

    Write-Log $ReportMessage

    # Envoyer message RooSync au coordinateur
    # #3237: l'envoi passe par MessageManager (CLI du submodule) — dual-write PG
    # et suffixe d'unicité s'appliquent par construction, comme pour tout producteur MCP.
    # Fallback: écriture GDrive brute si node/build indisponible — le canal de
    # signalement d'échec doit survivre à sa propre chaîne d'outils.
    $MachineId = $env:COMPUTERNAME.ToLower()
    # #4131 B18(d): on the coordinator's own machine, "myia-ai-01 -> myia-ai-01" is a
    # self-message that MessageManager refuses (INVALID_RECIPIENT, exit 1); every report
    # then fell back to the raw G:-only write below. A distinct workspace suffix makes
    # it a cross-lane message (the guard is workspace-aware) and keeps the PG path.
    $ReportFrom = if ($MachineId -eq "myia-ai-01") { "$($MachineId):claude-worker" } else { $MachineId }
    $Priority = if ($Result.success) { "LOW" } else { "HIGH" }
    # #3752 F3 (po-2024 review on #3759): same quote hazard as F1 — a " in
    # the task subject closes the cmd.exe quoting context of --subject.
    $Subject = "Worker Report - $($Task.subject -replace '"', '')"
    $SentViaCli = $false

    $SendCli = Join-Path $RepoRoot "mcps\internal\servers\roo-state-manager\scripts\send-roosync-message.mjs"
    if (Test-Path $SendCli) {
        $BodyFile = Join-Path $env:TEMP "worker-report-$($Task.id)-$(Get-Date -Format 'yyyyMMddHHmmss').md"
        $CliOutput = ""
        $CliExit = -1
        # $ErrorActionPreference vaut "Stop" au niveau script (L69). Sous Windows
        # PowerShell 5.1, une commande native qui ecrit sur stderr alors que sa sortie
        # est fusionnee par 2>&1 leve une NativeCommandError TERMINANTE, y compris a
        # exit 0 (node emet des warnings de depreciation). Meme remede qu'aux L1744-1762.
        $PrevPref = $ErrorActionPreference
        try {
            # Body via fichier temp (quoting-safe) - sanctuary rule: body-files -> $TEMP
            [System.IO.File]::WriteAllText($BodyFile, $ReportMessage, [System.Text.UTF8Encoding]::new($false))
            $ErrorActionPreference = "Continue"
            $CliOutput = (& cmd /c "node ""$SendCli"" --from $ReportFrom --to ""myia-ai-01"" --subject ""$Subject"" --body-file ""$BodyFile"" --priority $Priority --tags ""worker-report,scheduler"" 2>&1" | ForEach-Object { "$_" }) -join [Environment]::NewLine
            $CliExit = $LASTEXITCODE
        }
        catch {
            Write-Log "CLI send exception: $_" "WARN"
        }
        finally {
            $ErrorActionPreference = $PrevPref
            Remove-Item $BodyFile -ErrorAction SilentlyContinue
        }

        # Le MARQUEUR prime sur le code de sortie. Le CLI ecrit GDrive (sent/ + inbox/)
        # AVANT tout ce qui peut echouer ensuite (flush PG, fermeture du pool). Un
        # non-zero tardif signifie donc "delivre mais bruyant" : declencher le fallback
        # sur le seul code de sortie produirait un worker-report EN DOUBLE.
        if ($CliOutput -match 'SENT msg-') {
            $SentViaCli = $true
            if ($CliExit -eq 0) {
                Write-Log "OK Message RooSync envoye (chemin MessageManager): $CliOutput"
            } else {
                Write-Log "OK Message RooSync envoye, mais exit $CliExit APRES delivrance - pas de fallback (doublon evite, #3237): $CliOutput" "WARN"
            }
        } else {
            Write-Log "CLI send sans marqueur SENT (exit $CliExit) - fallback ecriture GDrive brute. Sortie CLI: $CliOutput" "WARN"
        }
    } else {
        Write-Log "CLI send introuvable ($SendCli) - fallback ecriture GDrive brute" "WARN"
    }

    if ($SentViaCli) { return }

    # Fallback : écriture directe GDrive (sans dual-write PG, #3237)
    $SharedPath = $env:ROOSYNC_SHARED_PATH
    if (-not $SharedPath) {
        Write-Log "ROOSYNC_SHARED_PATH non défini - skip envoi RooSync" "WARN"
        return
    }

    try {
        $Timestamp = Get-Date -Format "yyyyMMddTHHmmss"
        # Suffixe aléatoire : deux machines rapportant dans la même seconde ne doivent
        # plus s'écraser dans l'inbox partagé (#3237, second défaut)
        $Suffix = -join ((48..57) + (97..122) | Get-Random -Count 6 | ForEach-Object { [char]$_ })
        $MessageId = "msg-$Timestamp-$Suffix"

        $Message = @{
            id = $MessageId
            from = $ReportFrom
            to = "myia-ai-01"
            subject = $Subject
            body = $ReportMessage
            priority = $Priority
            status = "unread"
            timestamp = (Get-Date).ToUniversalTime().ToString("o")
            tags = @("worker-report", "scheduler", "no-pg-dual-write")
        }

        $SentPath = Join-Path $SharedPath "messages\sent"
        $InboxPath = Join-Path $SharedPath "messages\inbox"

        # Créer répertoires si nécessaires
        if (-not (Test-Path $SentPath)) { New-Item -ItemType Directory -Path $SentPath -Force | Out-Null }
        if (-not (Test-Path $InboxPath)) { New-Item -ItemType Directory -Path $InboxPath -Force | Out-Null }

        # Sauvegarder en UTF-8 sans BOM
        $JsonText = $Message | ConvertTo-Json -Depth 10
        $SentFile = Join-Path $SentPath "$MessageId.json"
        $InboxFile = Join-Path $InboxPath "$MessageId.json"

        [System.IO.File]::WriteAllText($SentFile, $JsonText, [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::WriteAllText($InboxFile, $JsonText, [System.Text.UTF8Encoding]::new($false))

        Write-Log "✅ Message RooSync envoyé (fallback GDrive, sans dual-write PG): $MessageId"
    }
    catch {
        Write-Log "Erreur envoi RooSync: $_" "ERROR"
    }
}

# ============================================================================
# Git Sync + Auto-Review (#544 Phase 2)
# ============================================================================

function Invoke-GitSyncAndReview {
    <#
    .SYNOPSIS
    Pulls latest changes and triggers auto-review if new commits detected.

    .DESCRIPTION
    Phase 0.5 of the worker pipeline:
    1. Record current HEAD
    2. Git pull from origin
    3. If HEAD changed → trigger auto-review (non-blocking)

    .OUTPUTS
    Hashtable with: pullSuccess, headChanged, newHead, reviewTriggered
    #>

    $result = @{
        pullSuccess = $false
        headChanged = $false
        newHead = $null
        reviewTriggered = $false
        error = $null
    }

    try {
        # Record current HEAD before pull
        $oldHead = (& cmd /c "git -C ""$RepoRoot"" rev-parse HEAD 2>&1").Trim()
        Write-Log "Git HEAD before pull: $($oldHead.Substring(0, 7))"

        # Pull from origin (no-rebase to avoid conflicts)
        # Guard $ErrorActionPreference (#2845 Bug #2): under the script's global
        # "Stop" mode (L69), git's normal stderr output ("From https://github.com/...")
        # is promoted to a terminating error via 2>&1, jumping to the catch block
        # before pullSuccess is set — silently disabling auto-review on every tick.
        # Same Continue-guard pattern as ~30 other native-call sites in this script.
        Write-Log "Git pull origin main..."
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $pullOutput = & cmd /c "git -C ""$RepoRoot"" pull --no-rebase origin main 2>&1"
            $pullExitCode = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevPref
        }

        if ($pullExitCode -ne 0) {
            Write-Log "Git pull failed (exit $pullExitCode): $pullOutput" "WARN"
            $result.error = "Git pull failed: $pullOutput"
            return $result
        }

        $result.pullSuccess = $true
        $newHead = (& cmd /c "git -C ""$RepoRoot"" rev-parse HEAD 2>&1").Trim()
        $result.newHead = $newHead
        Write-Log "Git HEAD after pull: $($newHead.Substring(0, 7))"

        # Check if HEAD changed
        if ($newHead -ne $oldHead) {
            $result.headChanged = $true
            $commitCount = (& cmd /c "git -C ""$RepoRoot"" rev-list ""$oldHead..$newHead"" --count 2>&1").Trim()
            Write-Log "HEAD changed: $commitCount new commit(s) detected" "INFO"

            # Trigger auto-review (non-blocking, best-effort)
            $reviewScript = Join-Path $RepoRoot "scripts\review\start-auto-review.ps1"
            if (Test-Path $reviewScript) {
                Write-Log "Triggering auto-review for new commits..."
                try {
                    # Run with -BuildCheck and -DryRun if worker is in DryRun mode
                    $reviewArgs = @("-BuildCheck")
                    if ($DryRun) { $reviewArgs += "-DryRun" }

                    # Calculate diff range based on commit count
                    if ([int]$commitCount -gt 1) {
                        $reviewArgs += "-DiffRange"
                        $reviewArgs += "HEAD~$commitCount"
                    }

                    # Execute auto-review with build gate (timeout 600s: build ~30-60s + tests ~90-180s + sk-agent ~60s)
                    # 600s accommodates web1 (16GB RAM, --maxWorkers=1) where tests take ~180s
                    $reviewJob = Start-Job -ScriptBlock {
                        param($script, $args)
                        & powershell -ExecutionPolicy Bypass -File $script @args
                    } -ArgumentList $reviewScript, $reviewArgs

                    # Wait max 600s, then continue regardless
                    $reviewCompleted = Wait-Job $reviewJob -Timeout 600
                    if ($reviewCompleted) {
                        $reviewOutput = Receive-Job $reviewJob
                        Write-Log "Auto-review completed: $($reviewOutput | Select-Object -Last 1)" "INFO"
                        $result.reviewTriggered = $true
                    } else {
                        Write-Log "Auto-review still running (timeout 600s), continuing..." "WARN"
                        Stop-Job $reviewJob -ErrorAction SilentlyContinue
                        $result.reviewTriggered = $true  # It was triggered, just timed out
                    }
                    Remove-Job $reviewJob -Force -ErrorAction SilentlyContinue
                }
                catch {
                    Write-Log "Auto-review failed (non-blocking): $_" "WARN"
                }
            } else {
                Write-Log "Auto-review script not found: $reviewScript" "WARN"
            }
        } else {
            Write-Log "No new commits (HEAD unchanged)"
        }
    }
    catch {
        Write-Log "Git sync error: $_" "WARN"
        $result.error = "Git sync error: $_"
    }

    return $result
}

# ============================================================================
# MAIN WORKFLOW
# ============================================================================

Write-Log "=== DÉMARRAGE CLAUDE WORKER ==="
Write-Log "Machine: $env:COMPUTERNAME"
Write-Log "RepoRoot: $RepoRoot"
Write-Log "DryRun: $DryRun"

# Pre-flight: verify Claude CLI is available (#571 Bug 3)
if (-not (Test-ClaudeCLI)) {
    Write-Log "ABORT: Claude CLI introuvable. Installer via: npm install -g @anthropic-ai/claude-code" "ERROR"
    exit 1
}

# Signal handler registration (#1147)
# Trap Ctrl+C and process termination to ensure graceful shutdown
$null = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -Action {
    param($Event)
    # Only invoke if we have an active worktree and shutdown hasn't been triggered
    if ($script:ActiveWorktreePath -and -not $script:ShutdownTriggered) {
        Invoke-GracefulShutdown -Reason "Process exiting (PowerShell.Exiting event)"
    }
}.GetNewClosure()

# Also handle Ctrl+C explicitly for interactive runs
[Console]::add_CancelKeyPress({
    param($sender, $e)
    $e.Cancel = $true  # Prevent immediate termination
    Write-Log "⛔ Ctrl+C intercepted — triggering graceful shutdown..." "WARN"
    Invoke-GracefulShutdown -Reason "Ctrl+C (CancelKeyPress)"
})

try {
    # ==========================================================================
    # Pre-flight: Defensive cleanup of orphan worktrees from crashed runs (#1913 D)
    # Runs silently — if the cleanup script is missing, we skip without error.
    # ==========================================================================
    try {
        $CleanupScript = Join-Path $PSScriptRoot '..\maintenance\cleanup-orphan-worktrees.ps1'
        if (Test-Path $CleanupScript) {
            # -DryRun must stay dry: the cleanup only lists what it would remove (measured 23/09
            # on ai-01: a -DryRun probe deleted unregistered worktree dirs in EXECUTE mode).
            Write-Log "Running defensive worktree cleanup (orphans > 0 days, $(if ($DryRun) { 'report only' } else { 'execute' }))..." "INFO"
            $CleanupOutput = @(& $CleanupScript -RepoRoot $RepoRoot -Execute:(-not $DryRun) -DaysThreshold 0 2>&1)
            if ($CleanupOutput) {
                $CleanupOutput | Select-Object -Last 5 | ForEach-Object {
                    if ($null -ne $_) { Write-Log "$_" "INFO" }
                }
            }
        }
    }
    catch {
        Write-Log "Defensive cleanup failed (non-fatal): $_" "WARN"
    }

    # ==========================================================================
    # Guard #2123: Remove worktrees nested inside submodule working trees.
    # Agents sometimes create worktrees inside mcps/internal/.claude/worktrees/,
    # causing 100k+ files to leak as "untracked" in the parent repo.
    # ==========================================================================
    try {
        # -ReportOnly must follow the worker's own -DryRun (measured 23/09, the cleanup above:
        # a -DryRun probe deleted worktree dirs in EXECUTE mode). #5289 item 3.
        $NestedCount = Remove-NestedSubmoduleWorktrees -RepoRoot $RepoRoot -ReportOnly:$DryRun
        if ($NestedCount -gt 0) {
            Write-Log "Guard #2123: Cleaned up $NestedCount nested submodule worktree(s)" "WARN"
        }
    }
    catch {
        Write-Log "Nested worktree cleanup failed (non-fatal): $_" "WARN"
    }

    # ==========================================================================
    # Watchdog check helper — call between phases to trigger graceful exit
    # ==========================================================================
    function Test-WatchdogTimeout {
        $Elapsed = ((Get-Date) - $script:ScriptStartTime).TotalMinutes
        if ($Elapsed -gt $script:MaxMinutes) {
            Write-Log "WATCHDOG: Script exceeded $($script:MaxMinutes)min ($([math]::Round($Elapsed,1))min elapsed), triggering graceful shutdown" "WARN"
            Invoke-GracefulShutdown -Reason "Internal watchdog timeout ($($script:MaxMinutes)min)"
            return $true
        }
        return $false
    }

    # ==========================================================================
    # Phase 0 : Vérifier wait states en attente (PRIORITÉ MAXIMALE)
    # Un wait state prêt reprend avant toute nouvelle tâche.
    # ==========================================================================

    $IsResume = $false
    $ResumeState = $null

    $PendingResume = Get-PendingWaitStates
    if ($PendingResume -and -not $TaskId) {
        # Wait state trouvé et aucun TaskId forcé → reprendre la tâche en attente
        $ResumeState = $PendingResume.state
        $IsResume = $true

        Write-Log "🔄 REPRISE d'une tâche en attente (priorité sur nouvelles tâches)"
        Write-Log "  → TaskId: $($PendingResume.taskId)"
        Write-Log "  → Signal de reprise: $($ResumeState.resumeWhen) (signal heuristique, pas une autorisation)"
        Write-Log "  → Mode sauvegardé: $($ResumeState.context.mode)"
        Write-Log "  → Modèle sauvegardé: $($ResumeState.context.model)"

        # Construire tâche de reprise
        $Task = @{
            id = $PendingResume.taskId
            subject = "REPRISE: $($ResumeState.waitFor)"
            prompt = Build-ResumePrompt -WaitState $ResumeState
            source = "wait-state-resume"
            suggestedMode = $ResumeState.context.mode
        }
    }

    # ==========================================================================
    # Phase 0.5 : Git Sync + Auto-Review (#544)
    # Pull latest changes and trigger review if new commits detected.
    # Non-blocking: failures here don't prevent task execution.
    # ==========================================================================

    if (-not $IsResume) {
        $GitSyncResult = Invoke-GitSyncAndReview
        if ($GitSyncResult.pullSuccess) {
            Write-Log "Git sync OK (head changed: $($GitSyncResult.headChanged), review: $($GitSyncResult.reviewTriggered))"
        } elseif ($GitSyncResult.error) {
            Write-Log "Git sync issue: $($GitSyncResult.error)" "WARN"
        }
    }

    # Watchdog check before task acquisition
    if (Test-WatchdogTimeout) { exit 2 }

    # ==========================================================================
    # Phase 1 : Récupérer tâche (si pas de reprise)
    # ==========================================================================

    if (-not $IsResume) {
        if ($TaskId) {
            Write-Log "TaskId spécifié: $TaskId"

            # Récupérer tâche depuis RooSync inbox
            $SharedPath = $env:ROOSYNC_SHARED_PATH
            if ($SharedPath) {
                $InboxPath = Join-Path $SharedPath "messages\inbox"
                $MessageFile = Join-Path $InboxPath "$TaskId.json"

                if (Test-Path $MessageFile) {
                    try {
                        $Message = Get-Content $MessageFile -Raw | ConvertFrom-Json
                        $Task = @{
                            id = $Message.id
                            subject = $Message.subject
                            priority = $Message.priority
                            prompt = $Message.body
                            source = "roosync"
                            messageFile = $MessageFile
                            suggestedMode = $Mode
                        }
                        Write-Log "✅ Tâche RooSync récupérée: $($Task.id)"
                    }
                    catch {
                        Write-Log "Erreur lecture tâche $TaskId : $_" "ERROR"
                        $Task = @{ id = $TaskId; subject = "Tâche spécifiée (erreur lecture)"; prompt = $Prompt; suggestedMode = $Mode }
                    }
                }
                else {
                    Write-Log "Tâche $TaskId introuvable dans inbox" "WARN"
                    $Task = @{ id = $TaskId; subject = "Tâche spécifiée (introuvable)"; prompt = $Prompt; suggestedMode = $Mode }
                }
            }
            else {
                Write-Log "ROOSYNC_SHARED_PATH non défini" "WARN"
                $Task = @{ id = $TaskId; subject = "Tâche spécifiée"; prompt = $Prompt; suggestedMode = $Mode }
            }

            # Vérifier si CETTE tâche spécifique a un wait state prêt
            $ResumeState = Test-WaitStateReady -TaskId $Task.id
            if ($ResumeState) {
                Write-Log "🔄 Reprise de tâche spécifiée $TaskId avec contexte sauvegardé" "INFO"
                Write-Log "  → Mode restauré: $($ResumeState.context.mode)"
                Write-Log "  → Iteration: $($ResumeState.context.iteration)"
                $IsResume = $true

                # Enrichir le prompt avec le contexte de reprise
                $Task.prompt = Build-ResumePrompt -WaitState $ResumeState -OriginalPrompt $Task.prompt
                $Task.suggestedMode = $ResumeState.context.mode
            }
        } else {
            $Task = Get-NextTask -SkipClaim:$DryRun
        }
    }

    # ==========================================================================
    # Phase 1b : Vérifier si tâche trouvée (graceful idle si -NoFallback)
    # ==========================================================================

    if (-not $Task) {
        Write-Log "Aucune tâche disponible et aucun wait state prêt"

        # --- Guard #2139: Check sk-agent availability before idle tasks ---
        # 30s, not 10s: this is a cold start every time (idle ticks are 6h apart).
        # See Test-SkAgentAvailable for the measurement.
        if (-not (Test-SkAgentAvailable -TimeoutSeconds 30)) {
            Write-Log "sk-agent MCP unavailable — skipping idle tasks to avoid wasted compute (#2139)" "WARN"
            Write-Log "=== WORKER TERMINÉ (idle skipped, no sk-agent) ==="
            exit 0
        }

        # --- Idle mode: task catalog instead of doing nothing (#1417) ---
        # Catalog of idle tasks with weights. Higher weight = more likely selected.
        # Idle task catalog (#1417). SkipWorktree=$true means read-only — no worktree needed (#2501).
        $IdleCatalog = @(
            @{
                Id           = "idle-coverage"
                Weight       = 0     # Disabled: 2 iterations (relaxed urgency) insufficient for build+coverage+write cycle. Creates worktrees/submodule clones without producing commits/PRs. Re-enable with min 4 iterations if needed.
                Subject      = "[IDLE] Coverage improvement"
                MinModel     = "sonnet"
                SkipWorktree = $false   # Coverage writes test files → needs worktree
            },
            @{
                Id           = "idle-worktree-cleanup"
                Weight       = 0     # Disabled: replaced by scripts/scheduling/cleanup-orphan-branches.ps1 in finally block (#1417 redesign)
                Subject      = "[IDLE] Worktree and branch cleanup"
                MinModel     = "haiku"
                SkipWorktree = $true
            },
            @{
                Id           = "idle-stale-branches"
                Weight       = 0     # Disabled: replaced by scripts/scheduling/cleanup-orphan-branches.ps1 in finally block (#1417 redesign)
                Subject      = "[IDLE] Stale branch detection"
                MinModel     = "haiku"
                SkipWorktree = $true
            },
            @{
                Id           = "idle-config-audit"
                Weight       = 0     # Disabled: was the only active idle task (others weight=0), so it ran at 100% on every idle tick — re-discovering the same 3 known/gated anomalies (searxng absent, sk-agent orphan perms, condensation drift) and re-posting the report each time = ghost-window noise with no new value. Config drift stays detectable via dedicated issues / Roo scheduler idle patrols. Re-enable with a cool-down (timestamp gate) if periodic audit is wanted again.
                Subject      = "[IDLE] Config drift audit"
                MinModel     = "haiku"
                SkipWorktree = $true    # Read-only: file reads + roosync tools only
            }
        )

        # Filter out disabled tasks (weight ≤ 0) before selection (#2465 regression fix)
        $ActiveCatalog = @($IdleCatalog | Where-Object { $_.Weight -gt 0 })
        if ($ActiveCatalog.Count -eq 0) {
            Write-Log "All idle tasks disabled (weight=0). No idle work available." "INFO"
            Write-Log "=== WORKER TERMINÉ (all idle tasks disabled) ==="
            exit 0
        }

        # Weighted random selection (from active catalog only)
        $TotalWeight = ($ActiveCatalog | Measure-Object -Property Weight -Sum).Sum
        $Roll = Get-Random -Minimum 1 -Maximum ($TotalWeight + 1)
        $Cumulative = 0
        $SelectedIdle = $ActiveCatalog[0]
        foreach ($Entry in $ActiveCatalog) {
            $Cumulative += $Entry.Weight
            if ($Roll -le $Cumulative) {
                $SelectedIdle = $Entry
                break
            }
        }

        $IdleTaskId = "$($SelectedIdle.Id)-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        Write-Log "Passage en mode IDLE : $($SelectedIdle.Subject) (weight=$($SelectedIdle.Weight)/$TotalWeight)" "INFO"

        # Build prompt based on selected idle task type
        $IdlePrompt = switch ($SelectedIdle.Id) {
            "idle-coverage" {
                @"
Tu es un agent Claude Code en mode idle (aucune tache assignee) sur la machine $($env:COMPUTERNAME).
Ta mission : ameliorer la couverture de tests du projet roo-state-manager.

## Instructions

1. Lance la commande de couverture :
   cd mcps/internal/servers/roo-state-manager && npx vitest run --coverage 2>&1 | tail -100

2. Identifie le fichier avec la couverture la plus faible (< 60% de lignes couvertes). UN SEUL fichier.

3. Pour ce fichier, ecris max 3 tests unitaires supplementaires dans le dossier __tests__ correspondant.

4. Relance les tests pour verifier qu'ils passent :
   npx vitest run

5. Si les tests passent, commit avec le message :
   test(coverage): Add tests for [module] - idle worker coverage improvement

6. **OBLIGATOIRE** (#1489): Apres le commit, capture le VRAI hash avec :
   git log -1 --format="Commit: %H%nSubject: %s%n"
   Inclus cette sortie dans ton rapport final.

## Contraintes
- NE MODIFIE PAS le code source (seulement les fichiers de test)
- Si la couverture est deja > 80% partout, fais une exploration de veille : cherche des TODO, FIXME, ou du code mort et rapporte tes trouvailles dans un commentaire GitHub sur une issue existante.
- Maximum 30 minutes de travail.
- NE FABRIQUE JAMAIS de hash de commit. Le worker script verifiera et rejettera les hashes fantomes.

## GUARDS (#2137) - Prevention saturation contexte
- **MAX 5 iterations de vitest** (chaque run = 1 iteration). Apres la 5eme, STOP et rapporte.
- **MAX 3 fichiers de tests** par session. Apres le 3eme, STOP et rapporte.
- Ces limites evitent la saturation du contexte pour les modeles legers (haiku/glm-5.3-flash).

=== AGENT STATUS ===
STATUS: success
REASON: [resume des tests ajoutes ou findings de veille. Inclus OBLIGATOIREMENT: "git log -1" output pour preuve]
===================
"@
            }
            "idle-worktree-cleanup" {
                @"
Tu es un agent Claude Code en mode idle (aucune tache assignee) sur la machine $($env:COMPUTERNAME).
Ta mission : nettoyer les worktrees et branches orphelines.

## Instructions

1. Liste les worktrees existants :
   git worktree list

2. Liste les branches wt/ locales :
   git branch --list 'wt/*'

3. Pour chaque worktree/branche, verifie si la PR correspondante existe encore et est ouverte (REST — lot 7b #4150) :
   gh api "repos/jsboige/roo-extensions/pulls?state=open&per_page=100" --jq '.[] | {number: .number, headRefName: .head.ref}'

4. Pour les branches dont la PR est MERGED ou CLOSED, nettoie :
   git worktree remove <path> (si worktree existe encore)
   git branch -d <branch> (si branche locale)

5. Rapporte le nombre de worktrees/branches nettoyes.

## Contraintes
- NE SUPPRIME JAMAIS une branche sans verifier le statut PR d'abord.
- NE SUPPRIME JAMAIS la branche courante ou main.
- Si `gh` retourne une erreur, STOP et rapporte. Ne pas nettoyer a l'aveugle.
- Maximum 15 minutes de travail.

=== AGENT STATUS ===
STATUS: success
REASON: [nombre de worktrees/branches nettoyees + liste detaillee]
===================
"@
            }
            "idle-stale-branches" {
                @"
Tu es un agent Claude Code en mode idle (aucune tache assignee) sur la machine $($env:COMPUTERNAME).
Ta mission : detecter les branches stale (>14 jours sans commit) et rapporter.

## Instructions

1. Liste les branches locales avec leur dernier commit date :
   git for-each-ref --sort=-committerdate --format='%(refname:short) %(committerdate:iso8601)' refs/heads/

2. Pour chaque branche, calcule l'age en jours depuis le dernier commit.

3. Pour les branches de plus de 14 jours :
   - Verifie si une PR ouverte existe (REST — lot 7b #4150) : `gh api "repos/jsboige/roo-extensions/pulls?state=open&head=jsboige:<branch>"` (branche source prefixee owner:)
   - Verifie si des commits uniques existent (pas dans main) : `git log main..HEAD --oneline`

4. Rapporte tes trouvailles sur le dashboard workspace avec tag [INFO] :
   - Branches stale avec commits uniques (potentiel travail perdu)
   - Branches stale sans commits uniques (candidats nettoyage)
   - Branches avec PR ouverte encore active

## Contraintes
- NE SUPPRIME AUCUNE BRANCHE. Detection uniquement.
- NE FAIS AUCUN COMMIT. Rapport uniquement.
- Maximum 15 minutes de travail.

=== AGENT STATUS ===
STATUS: success
REASON: [rapport de detection : X branches stale, Y avec commits uniques]
===================
"@
            }
            "idle-config-audit" {
                @"
Tu es un agent Claude Code en mode idle (aucune tache assignee) sur la machine $($env:COMPUTERNAME).
Ta mission : auditer la configuration MCP et rapporter les anomalies.

## Instructions

1. Verifie la config MCP Claude Code :
   Lis le fichier ~/.claude.json et verifie la section mcpServers.

2. Pour chaque MCP configure, verifie :
   - Le chemin d'execution existe (command + args)
   - Les variables d'environnement requises sont presentes
   - Le nombre d'outils correspond a l'attendu (roo-state-manager: 15)

3. Verifie la coherence avec les regles :
   - Compare les counts d'outils declares dans .claude/rules/tool-availability.md avec la config reelle
   - Signale tout MCP retire (desktop-commander, quickfiles, github-projects-mcp, web_reader)

4. Rapporte sur le dashboard workspace avec tag [INFO].
   IMPORTANT : Commence ton rapport par "Machine : $($env:COMPUTERNAME)" (la machine sur laquelle tu tournes).
   Ne confonds JAMAIS avec une autre machine (ex: myia-ai-01) — tu es sur $($env:COMPUTERNAME).

## Contraintes
- NE MODIFIE AUCUN FICHIER. Audit uniquement.
- NE FAIS AUCUN COMMIT. Rapport uniquement.
- NE LOGUE PAS de secrets/tokens. Signale leur presence/absence seulement.
- Maximum 15 minutes de travail.

=== AGENT STATUS ===
STATUS: success
REASON: [rapport d'audit : anomalies detectees, counts d'outils]
===================
"@
            }
        }

        $Task = @{
            id = $IdleTaskId
            subject = $SelectedIdle.Subject
            from = "self"
            prompt = $IdlePrompt
        }

        # Store selected idle properties for later use
        $script:IdleMinModel = $SelectedIdle.MinModel
        $script:IdleSkipWorktree = $SelectedIdle.SkipWorktree
    } else {
        $script:IdleMinModel = $null
        $script:IdleSkipWorktree = $null
    }

    # ==========================================================================
    # Phase 2 : Déterminer mode (restauré si reprise, sinon auto-détecté)
    # ==========================================================================

    $SelectedMode = if ($IsResume -and $ResumeState.context.mode) {
        Write-Log "Mode restauré depuis wait state: $($ResumeState.context.mode)"

        # Restaurer aussi le modèle si sauvegardé
        if ($ResumeState.context.model -and -not $Model) {
            $Model = $ResumeState.context.model
            Write-Log "Modèle restauré depuis wait state: $Model"
        }

        $ResumeState.context.mode
    } else {
        Determine-Mode -Task $Task
    }

    # ==========================================================================
    # Phase 2b : Déterminer modèle (Project field > param > default)
    # ==========================================================================

    $Model = Determine-Model -Task $Task

    # Guard: Minimum model check (#747 - context window overflow prevention)
    # The project harness (CLAUDE.md + 10 rules + MCP tool schemas) consumes ~6.3K tokens (post #1083 condensation).
    # haiku (glm-5.3-flash on z.ai) has ~131K context — more than sufficient for most tasks.
    # Haiku enabled as minimum after harness reduction #1083 (29K→6.3K tokens).
    # EXCEPTION: idle tasks may require higher model (#1417 catalog, #2137 coverage needs sonnet)
    $MinimumModel = if ($script:IdleMinModel) { $script:IdleMinModel } elseif ($Task.id -match "idle-coverage") { "sonnet" } else { "haiku" }
    $ModelHierarchy = @{ "haiku" = 1; "sonnet" = 2; "opus" = 3 }
    $ModelLevel = if ($ModelHierarchy.ContainsKey($Model)) { $ModelHierarchy[$Model] } else { 2 }
    $MinLevel = $ModelHierarchy[$MinimumModel]
    if ($ModelLevel -lt $MinLevel) {
        Write-Log "WARN: Model '$Model' may have insufficient context window for harness (~24K tokens + MCP schemas). Upgrading to '$MinimumModel'." "WARN"
        $Model = $MinimumModel
    }

    Write-Log "Modele selectionne: $Model"

    # ==========================================================================
    # Phase 2c : Planifier iterations selon Deadline
    # ==========================================================================

    $Urgency = Get-DeadlineUrgency -Task $Task
    $AdjustedIterations = Get-AdjustedIterations -Urgency $Urgency -BaseIterations $MaxIterations -ModeId $SelectedMode -TaskSource $Task.source

    # 3. Créer worktree (#461 Phase 1 - default ON for scheduled tasks)
    # #2501: Skip worktree for read-only idle tasks (SkipWorktree flag in catalog)
    $EffectiveUseWorktree = if ($script:IdleSkipWorktree -eq $true) {
        Write-Log "Idle task is read-only (SkipWorktree=true), skipping worktree creation (#2501)" "INFO"
        $false
    } else {
        $UseWorktree
    }
    $WorktreePath = if ($EffectiveUseWorktree) {
        Create-Worktree -TaskId $Task.id -Task $Task
    } else {
        $RepoRoot
    }

    if (-not $WorktreePath) {
        $WorktreePath = $RepoRoot
    }
    # #3345 D1: single normalization point — the spawned child's cwd must match
    # git's toplevel casing (covers both branches above; idempotent).
    $WorktreePath = ConvertTo-SpawnCwd $WorktreePath

    # 3a. Track active worktree for graceful shutdown (#1147)
    $script:ActiveWorktreePath = $WorktreePath

    # 3b. Validate worktree integrity (#802 - submodule must be initialized)
    if ($UseWorktree -and $WorktreePath -ne $RepoRoot) {
        $submodulePath = Join-Path $WorktreePath "mcps/internal/servers/roo-state-manager"
        if (-not (Test-Path (Join-Path $submodulePath "package.json"))) {
            Write-Log "WARN: Submodule not initialized in worktree (mcps/internal missing). Tasks requiring build/test will fail." "WARN"
        } else {
            Write-Log "Worktree integrity OK (submodule present)"
        }
    }

    # Watchdog check before Claude invocation (most expensive step)
    if (Test-WatchdogTimeout) { exit 2 }

    # 4. Exécuter Claude avec mode sélectionné
    $Task.prompt = Add-ScratchRule -Prompt $Task.prompt
    $ScratchBefore = Get-ScratchEntryNames -Root $RepoRoot
    $Result = Invoke-Claude -ModeId $SelectedMode -Prompt $Task.prompt -WorkingDir $WorktreePath -MaxIter $AdjustedIterations
    Update-ScratchLoss -Before $ScratchBefore -Root $RepoRoot

    # DryRun: stop after showing the command (Invoke-Claude already logged it)
    if ($DryRun) {
        Write-Log "[DRY-RUN] Skip report, RooSync send, GitHub comment"
        Write-Log "=== WORKER TERMINÉ (DRY-RUN) ==="
        exit 0
    }

    # 4b. Vérifier wait state (TODO #5)
    if ($Result.waitState) {
        Write-Log "⏸️ Agent en attente - Sauvegarde état pour reprise ultérieure" "INFO"
        Save-WaitState -TaskId $Task.id -WaitState $Result.waitState

        # Fin anticipée - pas d'escalade ni de completion
        Write-Log "=== WORKER EN ATTENTE ==="
        return
    }

    # 5. Vérifier escalade (model-based: haiku -> sonnet, capped since #2211)
    $TimeLimitPreservation = $null
    if (-not $Result.timeLimitHit) {
        $EscalatedModel = Check-Escalation -Result $Result -CurrentModel $Model

        if ($EscalatedModel) {
            Write-Log "ESCALADE modele: $Model -> $EscalatedModel" "WARN"

            $OriginalModel = $Model
            $Model = $EscalatedModel

            $Result = Invoke-Claude -ModeId $SelectedMode -Prompt $Task.prompt -WorkingDir $WorktreePath -MaxIter $AdjustedIterations
            Update-ScratchLoss -Before $ScratchBefore -Root $RepoRoot

            # Restaurer le modèle original
            $Model = $OriginalModel

            # 5b. Vérifier wait state après escalade (TODO #5)
            if ($Result.waitState) {
                Write-Log "⏸️ Agent escaladé en attente - Sauvegarde état" "INFO"
                Save-WaitState -TaskId $Task.id -WaitState $Result.waitState

                # Fin anticipée
                Write-Log "=== WORKER EN ATTENTE (après escalade) ==="
                return
            }
        }
    }

    # 5c. #5708: time limit reached while the model worked — preserve and continue
    # the end phase. No second model, no push/PR of an interrupted state.
    if ($Result.timeLimitHit) {
        $script:TimeLimitWorktreePreserved = $true
        Write-Log "Time-limit end phase (#5708): stopped by the time limit — preserving unfinished work locally" "WARN"
        if ($EffectiveUseWorktree -and $WorktreePath -and ($WorktreePath -ne $RepoRoot)) {
            $TimeLimitPreservation = Save-UnfinishedWork -WorktreePath $WorktreePath -Task $Task -StopFailed ([bool]$Result.timeLimitStopFailed)
        } else {
            $TimeLimitPreservation = @{
                TimeLimitHit = $true; StopFailed = [bool]$Result.timeLimitStopFailed
                Preserved = $false; NoChanges = $false
                Error = 'no worktree branch to preserve'; Branch = ''; Commit = ''
                WorktreePath = $WorktreePath; SubmoduleCommits = @()
                WhatLeft = 'no worktree branch available'
            }
        }
        Write-Log "Time-limit preservation: preserved=$($TimeLimitPreservation.Preserved) noChanges=$($TimeLimitPreservation.NoChanges) error=$($TimeLimitPreservation.Error) branch=$($TimeLimitPreservation.Branch) commit=$($TimeLimitPreservation.Commit)" "WARN"
    }

    # 6b. Nettoyer wait state si c'était une reprise réussie
    if ($IsResume -and $Result.success) {
        Write-Log "Nettoyage wait state après reprise réussie"
        Remove-WaitState -TaskId $Task.id
    }

    # 6c. Worktree → PR workflow (#461 Phase 1)
    $PrUrl = $null
    if ($Result.timeLimitHit) {
        Write-Log "Time-limit end phase: push/PR skipped — unfinished work stays local on its branch for the next run (#5708)" "INFO"
    } elseif ($UseWorktree -and $WorktreePath -ne $RepoRoot) {
        $HasChanges = Test-WorktreeHasChanges -WorktreePath $WorktreePath

        if ($HasChanges) {
            Write-Log "Worktree has changes, creating PR..." "INFO"
            $PushOk = Push-WorktreeBranch -WorktreePath $WorktreePath
            if ($PushOk) {
                $PrUrl = New-WorkerPR -Task $Task -WorktreePath $WorktreePath -Result $Result -FinalMode $SelectedMode
                if ($PrUrl) {
                    Write-Log "PR created successfully: $PrUrl" "INFO"

                    # PR review OBLIGATOIRE — plus d'auto-merge (feedback utilisateur 2026-03-23)
                    # La moitié du "code mort" détecté était du code fonctionnel détruit par des agents.
                    # Tout PR doit être reviewé par le coordinateur AVANT merge.
                    # Ancien comportement: auto-merge si SUCCESS (Issue #debrief-P1b) — DÉSACTIVÉ.
                    if ($Result.success) {
                        Write-Log "Agent reported SUCCESS — PR left open for coordinator review (auto-merge disabled)" "INFO"
                    } else {
                        Write-Log "Agent reported non-success — PR left open for coordinator review" "INFO"
                    }
                } else {
                    Write-Log "PR creation failed, changes are on remote branch" "WARN"
                }
            } else {
                Write-Log "Branch push failed, changes remain in local worktree only" "WARN"
            }
        } else {
            Write-Log "No changes in worktree, skipping PR creation"
        }
    }

    # 6d. Reconcile verifiable delivery after the worktree/PR workflow and before
    # any terminal report or issue verdict (#3560). This read-only pass deliberately
    # leaves Result.success and the process exit code unchanged.
    $DeliveredArtifacts = Get-DeliveredArtifacts -Task $Task -RunStartUtc $script:ScriptStartTime.ToUniversalTime() -WorktreePath $WorktreePath

    # 6d-bis (#5450): a run cut by an API error may still have pushed its work itself — the
    # agent opens its own PR when this launcher's PR step sees no parent change (the
    # submodule pointer it moved was reverted by the phantom guard). The pass above ties a
    # PR to the run through its AUTHOR; where the worker's GitHub login differs from
    # `git config user.name` it recognises nothing and the issue then reads "no actionable
    # result produced" (15/12, #5431). Read-only, and `Result.success` and the process exit
    # code are unchanged; the issue verdict becomes INTERRUPTED and the issue lock is held
    # (Report-Results, Mark-TaskAsComplete).
    $InterruptedDelivery = $null
    if (-not $Result.success -and -not $Result.timeLimitHit -and $Result.apiErrorInOutput -and -not $PrUrl -and $DeliveredArtifacts.Count -eq 0) {
        $InterruptedDelivery = Get-InterruptedDelivery -Task $Task -RunStartUtc $script:ScriptStartTime.ToUniversalTime() -Provenance (Get-RunProvenance -WorktreePath $WorktreePath) -ClaimLane $script:ClaimLane
    }

    # 6e. Report only after reconciliation, so a stream failure cannot hide a PR or
    # remote branch that was verifiably delivered during this run.
    Report-Results -Task $Task -Result $Result -FinalMode $SelectedMode -WorktreePath $WorktreePath -DeliveredArtifacts $DeliveredArtifacts -InterruptedDelivery $InterruptedDelivery -TimeLimitPreservation $TimeLimitPreservation

    # 7. Marquer tâche comme complétée (RooSync, GitHub, ou rien si fallback)
    # Pass PR URL and success status for accountability (#1213)
    Mark-TaskAsComplete -Task $Task -PrUrl $PrUrl -Success $Result.success -DeliveredArtifacts $DeliveredArtifacts -InterruptedDelivery $InterruptedDelivery -DeliveryReconciled (Test-WorktreeUsable -WorktreePath $WorktreePath) -TimeLimitHit ([bool]$Result.timeLimitHit) -TimeLimitPreservation $TimeLimitPreservation

    # 8. Cleanup worktree SEULEMENT après push+PR confirmés
    # Si PR créée avec succès, on peut supprimer le worktree (branch existe sur origin)
    # Sinon, conserver pour reprise ou investigation manuelle — SAUF si guards #1156/#1423
    # ont déjà détecté qu'il n'y a pas de travail reviewable (dans ce cas, remote déjà nettoyé).
    if ($UseWorktree -and $WorktreePath -ne $RepoRoot) {
        if ($script:TimeLimitWorktreePreserved) {
            Write-Log "Time-limit preservation (#5708) — worktree CONSERVÉ pour le run suivant: $WorktreePath (branche '$($TimeLimitPreservation.Branch)')" "WARN"
        } elseif ($script:PhantomRescueRefused) {
            # #3944 (#1156 v2 / web1 29/09): the local rescue branch is the ONLY copy of the work.
            # Remove-Worktree would delete the worktree's submodule store — and the branch with it.
            Write-Log "Remise-en-place/push REFUSED (#3944/#5386) — worktree CONSERVÉ pour investigation: $WorktreePath ($(Get-PhantomRefusalNote $script:PhantomRescueRefused))" "WARN"
        } elseif ($PrUrl) {
            Write-Log "PR créée avec succès, suppression du worktree..."
            Remove-Worktree -WorktreePath $WorktreePath
        } elseif (Test-OnlyAutoCommits -WorktreePath $WorktreePath) {
            # #1423: PR null + only auto-commits → guard fired, remote branch already deleted,
            # no reviewable work. Safe to remove worktree.
            Write-Log "Pas de PR créée (auto-commits seulement, remote déjà nettoyé #1423). Suppression worktree." "INFO"
            Remove-Worktree -WorktreePath $WorktreePath
        } else {
            Write-Log "⚠️ Pas de PR créée - worktree CONSERVÉ pour investigation: $WorktreePath" "WARN"
            Write-Log "  → Si pas de changements, le worktree sera nettoyé au prochain run" "INFO"
        }
    }

    Write-Log "=== WORKER TERMINÉ $(if ($PrUrl) { "(PR: $PrUrl)" }) ==="

    if ($Result.success) {
        exit 0
    } else {
        exit 1
    }
}
catch {
    Write-Log "ERREUR CRITIQUE: $_" "ERROR"
    Write-Log $_.ScriptStackTrace "ERROR"

    # EN CAS D'ERREUR: CONSERVER le worktree pour reprise au prochain run
    # Le worktree contient tout le travail non commité/pushé qui peut être repris
    if ($UseWorktree -and $WorktreePath -and ($WorktreePath -ne $RepoRoot)) {
        Write-Log "⚠️ Worktree CONSERVÉ pour reprise: $WorktreePath" "WARN"
        Write-Log "  → Le prochain run tentera de reprendre le travail dans ce worktree" "WARN"
    }

    exit 1
}
finally {
    # Heartbeat EN PREMIER — doit s'exécuter sur tout chemin de sortie, avant tout cleanup
    Write-WorkerHeartbeat

    # Release lock file
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
    # Graceful shutdown safety net (#1147)
    # Ensures cleanup even if catch block doesn't run (e.g., SIGTERM kill from scheduler)
    # The catch block conserves the worktree for reprise; finally ensures shutdown runs regardless
    Invoke-GracefulShutdown -Reason "Finally block (process termination)"

    # #1417 redesign: No-LLM branch cleanup — replaces idle-worktree-cleanup/stale-branches
    try {
        $BranchCleanupScript = Join-Path $PSScriptRoot 'cleanup-orphan-branches.ps1'
        if (Test-Path $BranchCleanupScript) {
            Write-Log "Running orphan branch cleanup (no-LLM)..." "INFO"
            # Follows the worker's own -DryRun (was hardcoded -DryRun:$false, so a probe deleted branches).
            $BranchCleanupOutput = @(& $BranchCleanupScript -RepoRoot $RepoRoot -DryRun:$DryRun 2>&1)
            if ($BranchCleanupOutput) {
                $BranchCleanupOutput | Select-Object -Last 5 | ForEach-Object {
                    if ($null -ne $_) { Write-Log "$_" "INFO" }
                }
            }
        }
    }
    catch {
        Write-Log "Branch cleanup failed (non-fatal): $_" "WARN"
    }
}
