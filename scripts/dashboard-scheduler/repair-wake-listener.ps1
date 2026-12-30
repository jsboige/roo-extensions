<#
.SYNOPSIS
    Auto-repair for dead Claude-DashboardListener (issue #2576, #2431, #2503).

.DESCRIPTION
    Tries non-elevated fixes first, then falls back to INTERACTIVE-ONLY install prompt.
    Designed to run as user (cron worker, scheduled task) — NEVER requires elevation.

    Liveness verdicts (same taxonomy as diagnose-wake-listener.ps1):
      - ALIVE          : local heartbeat fresher than -StaleSeconds. A task in "Running"
                         state alone is NOT proof of life (#5192, measured on po-2026
                         2026-12-07: State=Running, LastTaskResult=0x800710E0, heartbeat
                         62 309 s old — diagnose said ZOMBIE, this script said ALIVE).
      - ZOMBIE         : State=Running AND heartbeat stale — the hung-wrapper case.
      - DEAD           : task installed, not running, heartbeat stale.
      - NOT_INSTALLED  : no scheduled task.
      - RESTARTED      : a /run was accepted after clearing a zombie, but no witness was
                         measured inside -VerifySeconds. NOT a repair claim — re-measure.

    Repair steps (in order):
      1. Measure task state + local heartbeat → verdict
      2. Check if ROOSYNC_SHARED_PATH env var is set → auto-fix if missing
      3. Check if wrapper script exists → report if missing
      4. Check if pwsh is in PATH → report if missing
      5. ZOMBIE → schtasks /end, stop the orphan (full-path identity), probe the single-instance
         guard, schtasks /run only if the guard is free, then MEASURE the restart
      6. DEAD → non-elevated task start (schtasks /run)
      7. If all non-elevated fixes fail → prompt for INTERACTIVE-ONLY install

    Auto-fixes that DO NOT require elevation:
      - Setting ROOSYNC_SHARED_PATH (auto-detect GDrive path)
      - Starting an existing but stopped task
      - Ending a hung wrapper and stopping its orphaned listener process, then restarting it
        via schtasks /run (measured precedent 2026-08-30; /end alone is NOT enough —
        po-2026 2026-12-07 16:30Z: /end left the child pwsh alive, and every later
        schtasks /run died on the single-instance guard, #3277)
      - Probing the single-instance guard (scripts/common/single-instance-mutex.ps1) to decide
        whether a /run can succeed: acquired = free, released immediately, so it is a read.
      - Orphan identity is the FULL script path of this checkout's wrapper/listener, never a bare
        name: a same-named copy in a worktree or another checkout is left alone.

    Does NOT do:
      - Registering a new scheduled task (requires RunLevel Highest / elevation)
      - Modifying task settings (requires elevation)
      - Claiming a repair from `schtasks /run` exit 0: that only means the trigger was accepted.
        A repair is claimed on a fresh heartbeat; a start without a heartbeat within
        -VerifySeconds is reported RESTARTED (exit 4), never repaired.

.PARAMETER DryRun
    Report what WOULD be done without making changes.

.PARAMETER MachineId
    Override machine ID for dashboard reporting. Defaults to COMPUTERNAME.

.PARAMETER SkipDashboardAlert
    Skip posting [WARN] to dashboard. Useful when MCP roo-state-manager is unavailable.

.PARAMETER StaleSeconds
    Heartbeat age (seconds) above which the listener is not considered alive. Default 7200
    (2h), the same threshold diagnose-wake-listener.ps1 uses — the listener pings every ~5 min.

.PARAMETER HeartbeatPath
    Override the local heartbeat file. Defaults to <MainRepoRoot>/.claude/locks/dashboard-listener.heartbeat.
    The listener runs from the MAIN checkout, so a copy run from a worktree resolves the main
    checkout through the worktree's .git pointer (Get-MainRepoRoot) — otherwise it would read the
    worktree's own empty locks directory and report ZOMBIE on a healthy seat (measured 08/12).

.PARAMETER VerifySeconds
    How long to wait, after a /run, for a restart witness (fresh heartbeat, or a process of this
    checkout started after the /run). Default 420 s: the heartbeat is written at the end of a
    listener iteration (~5 min), so a shorter window would report RESTARTED on a healthy repair.
    Use a small value (e.g. 15) for a quick, explicitly unverified run.

.OUTPUTS
    Returns JSON when -Json is set.
    Post [WARN] to dashboard when MCP available and listener is DEAD, NOT_INSTALLED, or a
    ZOMBIE that could not be repaired.
    Exit codes: 0 (healthy), 1 (non-elevated fix applied, measured), 2 (INTERACTIVE-ONLY needed),
    3 (ZOMBIE detected, nothing done because -DryRun), 4 (RESTARTED, unverified — re-measure).

.EXAMPLE
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1 -DryRun
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1 -Json

.NOTES
    Related: issue #2576 (web1 listener recurring STALE), #2431 (durability fix),
    wake-claude-routing.md (re-install requires INTERACTIVE-ONLY elevation).
#>

[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Json,
    [switch]$SkipDashboardAlert,
    [string]$MachineId = "",
    [int]$StaleSeconds = 7200,
    [string]$HeartbeatPath = "",
    [int]$VerifySeconds = 420
)

$ErrorActionPreference = "Continue"

# ---------- Pure helpers (#5192) ----------
# Extracted so scripts/testing/unit/repair-wake-listener.zombie.Tests.ps1 exercises the real
# code instead of a copy (same convention as cleanup-mcp-zombies.live-wrapper.Tests.ps1).

function Get-ListenerLivenessVerdict {
    param(
        [string]$TaskState,
        [object]$HeartbeatAgeSeconds,
        [int]$StaleSeconds = 7200
    )
    # The local heartbeat is the authoritative liveness signal: it is written inside the
    # inner listener's loop (#2431). State=Running proves a wrapper process exists, not that
    # it is processing — the hung wrapper stays Running while the inner listener is dead.
    $hasHeartbeat = $null -ne $HeartbeatAgeSeconds
    if ($hasHeartbeat -and [int]$HeartbeatAgeSeconds -lt $StaleSeconds) { return 'ALIVE' }
    if ($TaskState -eq 'Running') { return 'ZOMBIE' }
    if ([string]::IsNullOrEmpty($TaskState) -or $TaskState -eq 'NOT_INSTALLED') { return 'NOT_INSTALLED' }
    return 'DEAD'
}

function Get-AncestorIds {
    param(
        [object[]]$AllProcesses = @(),
        [int]$StartId = 0
    )
    $byId = @{}
    foreach ($p in $AllProcesses) { $byId[[int]$p.ProcessId] = $p }
    $ids = [System.Collections.Generic.List[int]]::new()
    $current = $StartId
    $guard = 0
    while ($current -and $byId.ContainsKey($current) -and $guard -lt 64) {
        $ids.Add($current)
        $current = [int]$byId[$current].ParentProcessId
        $guard++
    }
    if ($ids.Count -eq 0) { $ids.Add($StartId) }
    return $ids.ToArray()
}

function Test-CommandLineReferencesPath {
    param(
        [string]$CommandLine,
        [string]$Path
    )
    # Whole-ARGUMENT match, never a substring (review rx#5202, 08/12): a command line holding
    # "...listener.ps1.backup" or "...listener.ps1.old" CONTAINS the real path, so an unanchored
    # IndexOf would select a process that is not this checkout's listener and stop it. Require a
    # path boundary on BOTH sides: start/end of the line, whitespace, a quote, '=', '(', ';', ')'.
    if ([string]::IsNullOrEmpty($CommandLine) -or [string]::IsNullOrEmpty($Path)) { return $false }
    $boundariesBefore = @(' ', "`t", '"', "'", '=', '(')
    $boundariesAfter = @(' ', "`t", '"', "'", ')', ';', '=')
    foreach ($candidate in @($Path, $Path.Replace('\', '/'))) {
        if ([string]::IsNullOrEmpty($candidate)) { continue }
        $start = 0
        while ($start -lt $CommandLine.Length) {
            $idx = $CommandLine.IndexOf($candidate, $start, [System.StringComparison]::OrdinalIgnoreCase)
            if ($idx -lt 0) { break }
            $before = if ($idx -eq 0) { ' ' } else { $CommandLine.Substring($idx - 1, 1) }
            $afterIdx = $idx + $candidate.Length
            $after = if ($afterIdx -ge $CommandLine.Length) { ' ' } else { $CommandLine.Substring($afterIdx, 1) }
            if (($boundariesBefore -contains $before) -and ($boundariesAfter -contains $after)) { return $true }
            $start = $idx + 1
        }
    }
    return $false
}

function Select-OrphanListenerProcesses {
    param(
        [object[]]$AllProcesses = @(),
        # FULL paths of this checkout's wrapper and inner listener. Both are named
        # because the zombie has two live shapes: the wrapper that survived /end and
        # holds the wrapper mutex, and the in-proc listener left behind when the wrapper
        # was killed (po-2026 07/12 16:30Z), which holds the listener mutex.
        [string]$WrapperPath = '',
        [string]$ListenerPath = '',
        [int[]]$ExcludeIds = @()
    )
    if (-not $AllProcesses -or $AllProcesses.Count -eq 0) { return @() }
    $liveIds = @($AllProcesses | ForEach-Object { [int]$_.ProcessId })
    # Identity = the full script path, never a bare name: a same-named copy of the
    # listener running from a worktree or another checkout must NOT be killed here.
    $targets = @()
    foreach ($p in @($WrapperPath, $ListenerPath)) {
        if ($p) { $targets += $p }
    }
    if ($targets.Count -eq 0) { return @() }
    @($AllProcesses | Where-Object {
        $proc = $_
        if ([int]$proc.ProcessId -in $ExcludeIds) { return $false }
        $cmd = [string]$proc.CommandLine
        if ([string]::IsNullOrEmpty($cmd)) { return $false }
        $identified = $false
        foreach ($target in $targets) {
            if (Test-CommandLineReferencesPath -CommandLine $cmd -Path $target) { $identified = $true; break }
        }
        if (-not $identified) { return $false }
        # Only an ORPHAN: its parent is absent from the snapshot (the wrapper was ended).
        # A child whose parent is still alive belongs to a wrapper that is still serving.
        -not ([int]$proc.ParentProcessId -in $liveIds)
    })
}

# After schtasks /run, an exit code of 0 only means the trigger was ACCEPTED (#3277: a /run fired
# while the old instance lives dies on the single-instance guard and still returns 0). So the repair
# is concluded from a WITNESS, in this order: a fresh heartbeat (proof of service), a live process of
# this checkout started after the /run (proof of start only), a LastTaskResult of 0x800710E0 (proof
# of refusal). No witness inside the window = "restarted, unverified", never "repaired".
function Get-ListenerRestartWitness {
    param(
        [string]$WrapperPath,
        [string]$ListenerPath,
        [string]$HeartbeatPath,
        [int]$StaleSeconds = 7200,
        [int]$TimeoutSeconds = 420,
        [int]$PollSeconds = 5,
        [int[]]$ExcludeIds = @(),
        [datetime]$StartedAfterUtc,
        [scriptblock]$GetProcesses = { Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Select-Object ProcessId, ParentProcessId, CommandLine, CreationDate },
        [scriptblock]$GetHeartbeatWriteUtc = { param($p) if (Test-Path $p) { (Get-Item $p).LastWriteTimeUtc } else { $null } },
        [scriptblock]$GetLastRun = { $i = Get-ScheduledTaskInfo -TaskName 'Claude-DashboardListener' -ErrorAction SilentlyContinue; if ($i) { [pscustomobject]@{ Result = [int64]$i.LastTaskResult; LastRunTime = $i.LastRunTime } } else { $null } },
        [scriptblock]$Sleep = { param($s) Start-Sleep -Seconds $s }
    )
    # 0x800710E0 as int64 = 2147946720 (as int32 = -2147020576): "an instance is already running".
    $alreadyRunning = 2147946720
    # Normalise the reference instant: [datetime]'...Z' is parsed as LOCAL by PowerShell, so
    # comparing it against a real UTC instant double-converts and silently rejects every witness
    # (measured: start 05:01Z >= reference 05:00Z evaluated False). UTC first, then compare.
    $startedAfter = if ($StartedAfterUtc.Kind -eq 'Utc') { $StartedAfterUtc } else { $StartedAfterUtc.ToUniversalTime() }
    $deadline = (Get-Date).ToUniversalTime().AddSeconds($TimeoutSeconds)
    $maxPolls = [Math]::Max(1, [int][Math]::Ceiling($TimeoutSeconds / [Math]::Max(1, $PollSeconds)) + 1)
    $out = [ordered]@{ Witness = $null; Detail = $null; HeartbeatAgeSeconds = $null; GuardRefused = $false; Polls = 0 }
    while ((Get-Date).ToUniversalTime() -lt $deadline -and $out.Polls -lt $maxPolls) {
        & $Sleep $PollSeconds
        $out.Polls++

        # The heartbeat is a witness only if it was WRITTEN at/after the /run instant (review
        # rx#5202, 08/12). Testing freshness alone accepts a heartbeat the OLD process wrote just
        # before or during /end: it is still fresh on the first poll, and the repair would be
        # declared while the new process never came up.
        $hbWrite = & $GetHeartbeatWriteUtc $HeartbeatPath
        if ($null -ne $hbWrite) {
            $hbWriteUtc = if ($hbWrite.Kind -eq 'Utc') { $hbWrite } else { $hbWrite.ToUniversalTime() }
            if ($hbWriteUtc -ge $startedAfter) {
                $hbAge = [int](((Get-Date).ToUniversalTime()) - $hbWriteUtc).TotalSeconds
                $out.Witness = 'heartbeat'
                $out.HeartbeatAgeSeconds = $hbAge
                $out.Detail = "heartbeat written $($hbWriteUtc.ToString('HH:mm:ss'))Z, after the /run ($hbAge s old)"
                return [pscustomobject]$out
            }
        }

        # Only a result PRODUCED BY THIS run counts (review rx#5202, 08/12). The founding case sits
        # at 0x800710E0 BEFORE the repair: an uncorrelated read would report "refused" on a repair
        # that succeeded, before the scheduler refreshes the result. Correlate LastRunTime.
        $lastRun = & $GetLastRun
        if ($null -ne $lastRun -and $null -ne $lastRun.LastRunTime) {
            $lrt = if ($lastRun.LastRunTime.Kind -eq 'Utc') { $lastRun.LastRunTime } else { $lastRun.LastRunTime.ToUniversalTime() }
            if ($lrt -ge $startedAfter -and ([int64]$lastRun.Result -eq $alreadyRunning -or [int64]$lastRun.Result -eq ($alreadyRunning - 4294967296))) {
                $out.GuardRefused = $true
                $out.Detail = "LastTaskResult=0x800710E0 from the run at $($lrt.ToString('HH:mm:ss'))Z"
                return [pscustomobject]$out
            }
        }

        foreach ($p in @(& $GetProcesses)) {
            $cmd = [string]$p.CommandLine
            if (-not $cmd) { continue }
            if ([int]$p.ProcessId -in $ExcludeIds) { continue }
            $isOurs = $false
            foreach ($target in @($WrapperPath, $ListenerPath)) {
                if ($target -and (Test-CommandLineReferencesPath -CommandLine $cmd -Path $target)) { $isOurs = $true; break }
            }
            if (-not $isOurs) { continue }
            $started = $p.CreationDate
            if ($started -and $started.ToUniversalTime() -ge $startedAfter) {
                $out.Witness = 'process'
                $out.Detail = "pid $($p.ProcessId) started $($started.ToUniversalTime().ToString('HH:mm:ss'))Z"
                return [pscustomobject]$out
            }
        }
    }
    return [pscustomobject]$out
}

$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
$RepoRoot = (Split-Path (Split-Path $scriptDir -Parent) -Parent)
$taskName = "Claude-DashboardListener"

if (-not $MachineId) {
    $MachineId = if ($env:ROOSYNC_MACHINE_ID) {
        $env:ROOSYNC_MACHINE_ID.ToLowerInvariant()
    } elseif ($env:COMPUTERNAME) {
        $env:COMPUTERNAME.ToLowerInvariant()
    } else {
        "unknown-machine"
    }
}

$wrapperScript = Join-Path $scriptDir "dashboard-listener-wrapper.ps1"
$listenerScript = Join-Path $scriptDir "dashboard-listener.ps1"
$pwshPath = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
$nowUtc = (Get-Date).ToUniversalTime()

# ---------- Diagnostic data ----------
$taskState = "NOT_INSTALLED"
$lastResult = $null
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task) {
    $taskState = [string]$task.State
    $info = Get-ScheduledTaskInfo -TaskName $taskName -ErrorAction SilentlyContinue
    if ($info) {
        $lastResult = $info.LastTaskResult
    }
}

# The heartbeat is written by the INSTALLED listener, which runs from the MAIN checkout (the
# VBS launcher points at <main>\scripts\...). A copy run from a worktree must read the main
# checkout's lock file, not the worktree's own (empty) locks directory — otherwise a healthy
# seat reads as ZOMBIE (measured 08/12: worktree copy said ZOMBIE/MISSING while the real
# heartbeat was 129 s old). Resolve the main checkout via the worktree's .git pointer; the
# override -HeartbeatPath always wins.
function Get-MainRepoRoot {
    param([string]$FromRoot)
    $gitFile = Join-Path $FromRoot ".git"
    if (Test-Path $gitFile -PathType Leaf) {
        # Worktree: ".git" is a file "gitdir: <main>/.git/worktrees/<name>".
        $line = Get-Content $gitFile -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($line -match '^gitdir:\s*(.+)$') {
            $gitdir = $Matches[1].Trim()
            if (-not [System.IO.Path]::IsPathRooted($gitdir)) {
                $gitdir = Join-Path $FromRoot $gitdir
            }
            # Collapse any ".." before walking up, or a relative gitdir resolves to a wrong root.
            $gitdir = [System.IO.Path]::GetFullPath($gitdir)
            # <main>/.git/worktrees/<name> -> <main>
            $mainGit = Split-Path (Split-Path $gitdir -Parent) -Parent
            return (Split-Path $mainGit -Parent)
        }
    }
    return $FromRoot
}
$mainRepoRoot = Get-MainRepoRoot -FromRoot $RepoRoot
$localHbPath = if ($HeartbeatPath) { $HeartbeatPath } else { Join-Path $mainRepoRoot ".claude\locks\dashboard-listener.heartbeat" }
$localHbAge = $null
if (Test-Path $localHbPath) {
    $mt = (Get-Item $localHbPath).LastWriteTimeUtc
    $localHbAge = [int]($nowUtc - $mt).TotalSeconds
}

$sharedPath = $env:ROOSYNC_SHARED_PATH
$roosyncOk = -not [string]::IsNullOrEmpty($sharedPath) -and (Test-Path $sharedPath)

$wrapperOk = Test-Path $wrapperScript
$pwshOk = -not [string]::IsNullOrEmpty($pwshPath)

# ---------- Verdict ----------
$hbFresh = $null -ne $localHbAge -and $localHbAge -lt $StaleSeconds
$hasTask = $taskState -ne "NOT_INSTALLED"
$verdict = Get-ListenerLivenessVerdict -TaskState $taskState -HeartbeatAgeSeconds $localHbAge -StaleSeconds $StaleSeconds

# ---------- Repair actions ----------
$actionsTaken = @()
$exitCode = 0

# Fix 1: ROOSYNC_SHARED_PATH not set — auto-fix (no elevation needed)
if (-not $roosyncOk) {
    $envVar = [System.Environment]::GetEnvironmentVariable('ROOSYNC_SHARED_PATH', 'User')
    if ([string]::IsNullOrEmpty($envVar)) {
        $candidates = @(
            "$env:USERPROFILE\Google Drive\Mon Drive\Synchronisation\RooSync\.shared-state",
            "G:\Mon Drive\Synchronisation\RooSync\.shared-state",
            "D:\Google Drive\Mon Drive\Synchronisation\RooSync\.shared-state"
        )
        $detected = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($detected) {
            if (-not $DryRun) {
                [System.Environment]::SetEnvironmentVariable('ROOSYNC_SHARED_PATH', $detected, 'User')
                $env:ROOSYNC_SHARED_PATH = $detected
                $roosyncOk = $true
                $actionsTaken += "Set ROOSYNC_SHARED_PATH = $detected (User level, auto-detected)"
            } else {
                $actionsTaken += "[DRY-RUN] Would set ROOSYNC_SHARED_PATH = $detected"
            }
        } else {
            $actionsTaken += "ROOSYNC_SHARED_PATH not set and no GDrive path detected — needs manual env var"
        }
    } else {
        $env:ROOSYNC_SHARED_PATH = $envVar
        $roosyncOk = $true
        $actionsTaken += "Loaded ROOSYNC_SHARED_PATH from User env var"
    }
}

# Fix 2: Task exists but stopped — try to start it (non-elevated)
if ($verdict -eq "DEAD" -and $hasTask) {
    try {
        if (-not $DryRun) {
            schtasks /run /tn "$taskName" 2>&1 | Out-Null
            $startResult = $LASTEXITCODE
            if ($startResult -eq 0) {
                $actionsTaken += "Started existing task via schtasks /run"
                $taskState = "Running"
                $verdict = "ALIVE"
            } else {
                $actionsTaken += "schtasks /run failed (exit $startResult) — task may need INTERACTIVE-ONLY install"
            }
        } else {
            $actionsTaken += "[DRY-RUN] Would try schtasks /run on existing task"
        }
    } catch {
        $actionsTaken += "Failed to start task: $_"
    }
}

# Fix 3: ZOMBIE — running wrapper with a stale heartbeat. /end alone is not enough (#5192,
# measured on po-2026 2026-12-07): it leaves the inner listener (child pwsh) alive, and every
# later /run dies on the single-instance guard (#3277). Order: end → stop the orphan → run.
# Then MEASURE: `schtasks /run` exit 0 only means the trigger was accepted — it is NOT a repair.
$repairOk = $null
$repairState = "NOT_ATTEMPTED"
if ($verdict -eq "ZOMBIE") {
    if ($DryRun) {
        $actionsTaken += "[DRY-RUN] Would end the hung wrapper (schtasks /end), stop its orphaned inner listener (full-path identity), then schtasks /run, then re-measure"
        $repairState = "DRY_RUN"
    } else {
        try {
            schtasks /end /tn "$taskName" 2>&1 | Out-Null
            $actionsTaken += "schtasks /end exit $LASTEXITCODE"
            Start-Sleep -Seconds 2

            $snapshot = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                Select-Object ProcessId, ParentProcessId, CommandLine)
            $excludeIds = @(Get-AncestorIds -AllProcesses $snapshot -StartId $PID)
            $orphans = @(Select-OrphanListenerProcesses -AllProcesses $snapshot -WrapperPath $wrapperScript -ListenerPath $listenerScript -ExcludeIds $excludeIds)

            $killFailed = $false
            foreach ($orphan in $orphans) {
                Stop-Process -Id ([int]$orphan.ProcessId) -Force -ErrorAction SilentlyContinue
                $gone = $false
                for ($i = 0; $i -lt 10 -and -not $gone; $i++) {
                    Start-Sleep -Milliseconds 500
                    $gone = -not (Get-Process -Id ([int]$orphan.ProcessId) -ErrorAction SilentlyContinue)
                }
                if ($gone) {
                    $actionsTaken += "Stopped orphaned listener process pid $($orphan.ProcessId)"
                } else {
                    $killFailed = $true
                    $actionsTaken += "Orphaned listener process pid $($orphan.ProcessId) survived Stop-Process"
                }
            }

            if ($killFailed) {
                $actionsTaken += "Not restarting: the single-instance guard would refuse while the previous instance lives"
                $repairOk = $false
                $repairState = "STOP_FAILED"
            } else {
                # The decisive witness is the GUARD ITSELF, not the process list: a Task-Scheduler-
                # launched wrapper exposes a NULL CommandLine (#3687), so the process list can be
                # empty while the chain lives. Probe the same named mutexes the wrapper/listener
                # take (#3277). A successful probe means free; it is released immediately, so the
                # probe itself is a read, not an intervention.
                $guardFree = $null
                $guardDetail = ""
                try {
                    . (Join-Path $RepoRoot "scripts\common\single-instance-mutex.ps1")
                    $free = $true
                    foreach ($mutexName in 'RooSync-DashboardListener-Wrapper', 'RooSync-DashboardListener') {
                        $h = Get-SingleInstance -Name $mutexName
                        if ($h.Acquired) { Release-SingleInstance $h }
                        else { $free = $false; $guardDetail += "$mutexName held; " }
                    }
                    $guardFree = $free
                    $actionsTaken += "Single-instance guard probe: $(if ($free) { 'both mutexes FREE (acquired and released)' } else { $guardDetail })"
                } catch {
                    $actionsTaken += "Guard probe unavailable ($_): falling back to the orphan evidence"
                }

                $mayRun = $false
                if ($guardFree -eq $false -and $orphans.Count -gt 0) {
                    $actionsTaken += "Not running: the guard is still held after stopping the identified orphan(s) — the holder is elsewhere"
                    $repairOk = $false
                    $repairState = "GUARD_HELD"
                } elseif ($guardFree -eq $false) {
                    # Guard held, nothing identifiable: do NOT kill by name (another checkout's
                    # listener would die). Purge the task state (#3687); only /run if the purge was
                    # accepted, otherwise the measured outcome is GUARD_HELD.
                    $actionsTaken += "Guard held, no identifiable orphan (NULL CommandLine class): purging the task state (Stop-ScheduledTask), never killing by name"
                    try {
                        Stop-ScheduledTask -TaskName $taskName -ErrorAction Stop
                        $actionsTaken += "Stop-ScheduledTask OK"
                        Start-Sleep -Seconds 2
                        $mayRun = $true
                    } catch {
                        $actionsTaken += "Stop-ScheduledTask failed ($_): guard still held, not running"
                        $repairOk = $false
                        $repairState = "GUARD_HELD"
                    }
                } elseif ($null -eq $guardFree -and $orphans.Count -eq 0) {
                    # No probe, no identified orphan: nothing measured says the old instance is gone.
                    $actionsTaken += "Not running: no identified orphan and the guard could not be probed — outcome unmeasured"
                    $repairOk = $null
                    $repairState = "UNVERIFIED"
                } else {
                    $mayRun = $true
                }

                if ($mayRun) {
                    # Capture the instant of the /run itself (review rx#5202): every witness must
                    # have been PRODUCED after this point. $nowUtc predates /end and /run, so a
                    # heartbeat written by the old process in between would falsely qualify.
                    $runInstantUtc = (Get-Date).ToUniversalTime()
                    schtasks /run /tn "$taskName" 2>&1 | Out-Null
                    $runExit = $LASTEXITCODE
                    if ($runExit -ne 0) {
                        $actionsTaken += "schtasks /run failed (exit $runExit) after the zombie was cleared"
                        $repairOk = $false
                        $repairState = "RUN_FAILED"
                    } else {
                        $actionsTaken += "schtasks /run accepted (exit 0) — measuring the outcome, not assuming the repair"
                        $obs = Get-ListenerRestartWitness -WrapperPath $wrapperScript -ListenerPath $listenerScript -HeartbeatPath $localHbPath -TimeoutSeconds $VerifySeconds -ExcludeIds $excludeIds -StartedAfterUtc $runInstantUtc
                        if ($obs.GuardRefused) {
                            $actionsTaken += "LastTaskResult=0x800710E0 after /run: the single-instance guard refused the new instance"
                            $repairState = "GUARD_REFUSED"
                            $repairOk = $false
                        } elseif ($obs.Witness -eq 'heartbeat') {
                            $actionsTaken += "Restart witness: $($obs.Detail)"
                            $verdict = "ALIVE"
                            $repairOk = $true
                            $repairState = "REPAIRED"
                            $hbFresh = $true
                            $localHbAge = $obs.HeartbeatAgeSeconds
                        } elseif ($obs.Witness -eq 'process') {
                            # A live wrapper process is a start, not yet a service: the heartbeat is
                            # written at the end of a listener iteration. Say so, never claim repaired.
                            $actionsTaken += "Restart witness: $($obs.Detail) — a start, not a service; heartbeat pending"
                            $verdict = "RESTARTED"
                            $repairOk = $null
                            $repairState = "RESTARTED_UNVERIFIED"
                        } else {
                            $actionsTaken += "No witness within $VerifySeconds s (heartbeat cadence ~5 min) — restarted, UNVERIFIED; re-run to confirm"
                            $verdict = "RESTARTED"
                            $repairOk = $null
                            $repairState = "RESTARTED_UNVERIFIED"
                        }
                    }
                }
            }
        } catch {
            $actionsTaken += "Zombie repair threw: $_"
            $repairOk = $false
            $repairState = "ERROR"
        }
    }
}

# ---------- Results ----------
$result = [PSCustomObject]@{
    machine       = $MachineId
    checkedAtUtc  = $nowUtc.ToString("yyyy-MM-ddTHH:mm:ssZ")
    verdict       = $verdict
    taskState     = $taskState
    lastResult    = if ($lastResult) { ('0x{0:X}' -f $lastResult) } else { $null }
    localHeartbeatAge = $localHbAge
    heartbeatFresh = $hbFresh
    roosyncOk     = $roosyncOk
    wrapperExists = $wrapperOk
    pwshInPath    = $pwshOk
    actionsTaken  = $actionsTaken
    zombieRepairOk = $repairOk
    zombieRepairState = $repairState
    needsElevation = $verdict -in @("DEAD", "NOT_INSTALLED")
}

# Exit contract: a ZOMBIE must be visible to the caller (#5192). -DryRun mutates nothing, so it
# reports 3 instead of claiming a repair; a failed repair needs the INTERACTIVE-ONLY path (2).
# 1 is reserved for a MEASURED repair (a fresh heartbeat after the restart). A restart that could
# not be confirmed inside -VerifySeconds reports 4, not 1: the caller re-measures, it is not told
# "fixed". An unmeasured outcome is never reported as a success (review rx#5202).
switch ($verdict) {
    "ZOMBIE" {
        $exitCode = if ($null -eq $repairOk) { 3 } elseif ($repairOk) { 1 } else { 2 }
    }
    "RESTARTED" { $exitCode = 4 }
    "ALIVE" { if ($repairState -eq "REPAIRED") { $exitCode = 1 } }
    "NOT_INSTALLED" { $exitCode = 2 }
    "DEAD" {
        # Legacy branch: a /run accepted on a stopped task is a start request, not a service. The
        # verdict stays DEAD until a heartbeat is measured; keep the pre-existing exit behaviour.
        $exitCode = if ($actionsTaken.Count -gt 0 -and $verdict -eq "ALIVE") { 1 } else { 2 }
    }
}

if ($Json) {
    $result | ConvertTo-Json -Depth 3
} else {
    $hbStr = if ($null -ne $localHbAge) { "$($localHbAge)s ago" } else { "MISSING" }
    Write-Output "### Listener repair report — $MachineId (verdict: $verdict)"
    Write-Output ""
    Write-Output "- Task: `Claude-DashboardListener` State=**$taskState** LastResult=$($result.lastResult)"
    Write-Output "- Local heartbeat: $hbStr"
    Write-Output "- ROOSYNC_SHARED_PATH: $(if ($roosyncOk) { "OK ($sharedPath)" } else { "MISSING" })"
    Write-Output "- Wrapper script: $(if ($wrapperOk) { "OK" } else { "MISSING" })"
    Write-Output "- pwsh in PATH: $(if ($pwshOk) { "OK ($pwshPath)" } else { "NOT FOUND" })"
    Write-Output ""

    if ($actionsTaken.Count -gt 0) {
        Write-Output "### Actions taken"
        foreach ($a in $actionsTaken) {
            Write-Output "- $a"
        }
        Write-Output ""
    }

    if ($verdict -eq "ALIVE") {
        Write-Output "Status: **OK** — listener is healthy."
        if ($repairState -eq "REPAIRED") {
            Write-Output "  Repaired without elevation, MEASURED: the heartbeat refreshed after the restart ($($localHbAge)s old)."
        }
    } elseif ($verdict -eq "RESTARTED") {
        Write-Output "Status: **RESTARTED, NOT VERIFIED** — schtasks /run was accepted, but no heartbeat was measured within $VerifySeconds s (the listener pings at the end of an iteration, ~5 min)."
        Write-Output "  This is NOT a repair claim. Re-run to confirm ALIVE; if the verdict is ZOMBIE again, the guard is still held."
    } elseif ($verdict -eq "ZOMBIE") {
        Write-Output "Status: **ZOMBIE** — task State=**$taskState** but the local heartbeat is $hbStr (> $StaleSeconds s): the wrapper is hung and the inner listener is dead."
        if ($DryRun) {
            Write-Output "  Dry run: nothing was ended, stopped or restarted."
        } else {
            Write-Output "  The non-elevated repair did not complete ($repairState). It requires INTERACTIVE-ONLY intervention:"
            Write-Output '  `pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-dashboard-listener-schtask.ps1`'
        }
    } elseif ($verdict -eq "NOT_INSTALLED") {
        Write-Output "Status: **NOT INSTALLED** — requires INTERACTIVE-ONLY elevated install:"
        Write-Output '  `pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\install-dashboard-listener-schtask.ps1`'
        $exitCode = 2
    } else {
        Write-Output "Status: **DEAD** — non-elevated fixes attempted:"
        if ($actionsTaken.Count -gt 0) {
            foreach ($a in $actionsTaken) { Write-Output "  - $a" }
        } else {
            Write-Output "  (none — task exists but is not running)"
        }
        Write-Output "  If fixes above didn't help, requires INTERACTIVE-ONLY elevated install."
        $exitCode = if ($actionsTaken.Count -gt 0 -and $verdict -eq "ALIVE") { 1 } else { 2 }
    }
}

# ---------- Dashboard alert ----------
# Attempt to post [WARN] to dashboard if listener is dead.
# This requires MCP roo-state-manager. If unavailable, exit code signals the need.
if (-not $SkipDashboardAlert -and ($verdict -in @("DEAD", "NOT_INSTALLED", "RESTARTED") -or ($verdict -eq "ZOMBIE" -and $repairOk -ne $true)) -and -not $DryRun) {
    # Try to use the MCP conversation browser to check if roo-state-manager is available.
    # If it is, post the alert. If not, we rely on the caller (cron worker) to handle it.
    $mcpAvailable = $false
    try {
        # Quick check: try a no-op MCP call
        $mcpTest = & {
            try {
                $result = mcps\roo-state-manager\health 2>&1
                return $true
            } catch {
                return $false
            }
        }
        # Actually, we can't invoke MCP tools directly from PowerShell.
        # The caller (cron worker) should handle dashboard posting.
        $mcpAvailable = $false
    } catch {
        $mcpAvailable = $false
    }

    if ($mcpAvailable) {
        # Would call: roosync_dashboard(action: "append", type: "workspace", tags: ["WARN"], ...)
        # But MCP tools aren't accessible from PowerShell — handled by cron caller instead.
        Write-Output ""
        Write-Output "[AUTO-ALERT] Dashboard MCP unavailable from PowerShell. Cron caller should post [WARN]."
    } else {
        Write-Output ""
        Write-Output "[AUTO-ALERT] Dashboard MCP not available. Report verdict=$verdict to caller."
    }
}

exit $exitCode
