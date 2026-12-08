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

    Repair steps (in order):
      1. Measure task state + local heartbeat → verdict
      2. Check if ROOSYNC_SHARED_PATH env var is set → auto-fix if missing
      3. Check if wrapper script exists → report if missing
      4. Check if pwsh is in PATH → report if missing
      5. ZOMBIE → schtasks /end, stop the orphan inner listener (identity-checked), schtasks /run
      6. DEAD → non-elevated task start (schtasks /run)
      7. If all non-elevated fixes fail → prompt for INTERACTIVE-ONLY install

    Auto-fixes that DO NOT require elevation:
      - Setting ROOSYNC_SHARED_PATH (auto-detect GDrive path)
      - Starting an existing but stopped task
      - Ending a hung wrapper and stopping its orphaned inner listener, then restarting it
        via schtasks /run (measured precedent 2026-08-30; /end alone is NOT enough —
        po-2026 2026-12-07 16:30Z: /end left the child pwsh alive, and every later
        schtasks /run died on the single-instance guard, #3277)

    Does NOT do:
      - Registering a new scheduled task (requires RunLevel Highest / elevation)
      - Modifying task settings (requires elevation)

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
    Override the local heartbeat file. Defaults to <RepoRoot>/.claude/locks/dashboard-listener.heartbeat,
    where RepoRoot is derived from THIS script's location: a copy run from a worktree would
    otherwise measure the worktree's own (empty) locks directory and report ZOMBIE on a healthy seat.

.OUTPUTS
    Returns JSON when -Json is set.
    Post [WARN] to dashboard when MCP available and listener is DEAD, NOT_INSTALLED, or a
    ZOMBIE that could not be repaired.
    Exit codes: 0 (healthy), 1 (non-elevated fix applied), 2 (INTERACTIVE-ONLY needed),
    3 (ZOMBIE detected, nothing done because -DryRun).

.EXAMPLE
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1 -DryRun
    pwsh -ExecutionPolicy Bypass -File scripts\dashboard-scheduler\repair-wake-listener.ps1 -Json

.NOTES
    Related: issue #2576 (web1 listener recurring STALE), #2431 (durability fix),
    wake-claude-routing.md (re-install requires INTERACTIVE-ONLY elevation).
#>

param(
    [switch]$DryRun,
    [switch]$Json,
    [switch]$SkipDashboardAlert,
    [string]$MachineId = "",
    [int]$StaleSeconds = 7200,
    [string]$HeartbeatPath = ""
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

function Select-OrphanListenerProcesses {
    param(
        [object[]]$AllProcesses = @(),
        [string]$WrapperPath = '',
        [int[]]$ExcludeIds = @()
    )
    if (-not $AllProcesses -or $AllProcesses.Count -eq 0) { return @() }
    $liveIds = @($AllProcesses | ForEach-Object { [int]$_.ProcessId })
    $patterns = @('dashboard-listener-wrapper', 'wake-claude-listener')
    if ($WrapperPath) { $patterns += [regex]::Escape((Split-Path $WrapperPath -Leaf)) }
    @($AllProcesses | Where-Object {
        $proc = $_
        if ([int]$proc.ProcessId -in $ExcludeIds) { return $false }
        $cmd = [string]$proc.CommandLine
        if ([string]::IsNullOrEmpty($cmd)) { return $false }
        $named = $false
        foreach ($pattern in $patterns) {
            if ($cmd -match $pattern) { $named = $true; break }
        }
        if (-not $named) { return $false }
        # Only an ORPHAN: its parent is absent from the snapshot (the wrapper was ended).
        # A child whose parent is still alive belongs to a wrapper that is still serving.
        -not ([int]$proc.ParentProcessId -in $liveIds)
    })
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

$localHbPath = if ($HeartbeatPath) { $HeartbeatPath } else { Join-Path $RepoRoot ".claude\locks\dashboard-listener.heartbeat" }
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
$repairOk = $null
if ($verdict -eq "ZOMBIE") {
    if ($DryRun) {
        $actionsTaken += "[DRY-RUN] Would end the hung wrapper (schtasks /end), stop its orphaned inner listener (identity-checked), then schtasks /run"
    } else {
        try {
            schtasks /end /tn "$taskName" 2>&1 | Out-Null
            $actionsTaken += "schtasks /end exit $LASTEXITCODE"
            Start-Sleep -Seconds 2

            $snapshot = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                Select-Object ProcessId, ParentProcessId, CommandLine)
            $excludeIds = @(Get-AncestorIds -AllProcesses $snapshot -StartId $PID)
            $orphans = @(Select-OrphanListenerProcesses -AllProcesses $snapshot -WrapperPath $wrapperScript -ExcludeIds $excludeIds)

            $killFailed = $false
            if ($orphans.Count -eq 0) {
                $actionsTaken += "No orphaned inner listener found after /end"
            }
            foreach ($orphan in $orphans) {
                Stop-Process -Id ([int]$orphan.ProcessId) -Force -ErrorAction SilentlyContinue
                $gone = $false
                for ($i = 0; $i -lt 10 -and -not $gone; $i++) {
                    Start-Sleep -Milliseconds 500
                    $gone = -not (Get-Process -Id ([int]$orphan.ProcessId) -ErrorAction SilentlyContinue)
                }
                if ($gone) {
                    $actionsTaken += "Stopped orphaned inner listener pid $($orphan.ProcessId)"
                } else {
                    $killFailed = $true
                    $actionsTaken += "Orphaned inner listener pid $($orphan.ProcessId) survived Stop-Process"
                }
            }

            if ($killFailed) {
                $actionsTaken += "Not restarting: the single-instance guard would refuse while the previous instance lives"
                $repairOk = $false
            } else {
                schtasks /run /tn "$taskName" 2>&1 | Out-Null
                $runExit = $LASTEXITCODE
                if ($runExit -eq 0) {
                    $actionsTaken += "Restarted wrapper via schtasks /run"
                    $repairOk = $true
                } else {
                    $actionsTaken += "schtasks /run failed (exit $runExit) after the zombie was cleared"
                    $repairOk = $false
                }
            }
        } catch {
            $actionsTaken += "Zombie repair threw: $_"
            $repairOk = $false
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
    needsElevation = $verdict -in @("DEAD", "NOT_INSTALLED")
}

# Exit contract: a ZOMBIE must be visible to the caller (#5192). -DryRun mutates nothing, so it
# reports 3 instead of claiming a repair; a failed repair needs the INTERACTIVE-ONLY path (2).
if ($verdict -eq "ZOMBIE") {
    $exitCode = if ($null -eq $repairOk) { 3 } elseif ($repairOk) { 1 } else { 2 }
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
    } elseif ($verdict -eq "ZOMBIE") {
        Write-Output "Status: **ZOMBIE** — task State=**$taskState** but the local heartbeat is $hbStr (> $StaleSeconds s): the wrapper is hung and the inner listener is dead."
        if ($DryRun) {
            Write-Output "  Dry run: nothing was ended, stopped or restarted."
        } elseif ($repairOk) {
            Write-Output "  Repaired without elevation: wrapper ended, orphaned inner listener stopped, wrapper restarted."
            Write-Output "  The heartbeat refreshes on the listener's next ping (~5 min) — re-run to confirm ALIVE."
        } else {
            Write-Output "  The non-elevated repair did not complete. It requires INTERACTIVE-ONLY intervention:"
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
if (-not $SkipDashboardAlert -and ($verdict -in @("DEAD", "NOT_INSTALLED") -or ($verdict -eq "ZOMBIE" -and $repairOk -ne $true)) -and -not $DryRun) {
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
