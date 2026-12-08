<#
.SYNOPSIS
    Installe la scheduled task 'MCP-Stdio-Zombie-Cleanup' (utilisateur courant, daily 03:15).

.DESCRIPTION
    Runs `scripts/mcp/cleanup-mcp-zombies.ps1 -Mode Stdio -Execute -MinAgeHours 18` automatically
    to prevent MCP stdio zombie accumulation (#2675) — the "phantom terminal
    windows" + locked orphan worktrees symptom on Windows.

    Script path: the consolidated `scripts/mcp/cleanup-mcp-zombies.ps1` (which absorbed
    `cleanup-mcp-stdio-zombies.ps1` in #3323). The archived script no longer exists, so the
    old default stopped the installer on `Script not found` (#5153).

    Dry-run FIRST (UAC & dry-run discipline): `-WhatIf` prints every mutation it would make
    (task removal, registration, action/argument) and writes nothing. Neither
    `New-ScheduledTask*` nor `Get-ScheduledTask` needs elevation when combined with -WhatIf.

    Cadence rationale (po-2024 c.92, 2026-06-24): zombie accumulation is SLOW
    (days, not hours — 0 spawned in 2h after a cleanup). A daily run is
    proportional; hourly would be overkill.

    - Account: current interactive user (the MCP stdio processes are spawned in
      the user's session context, so killing them from the same session avoids
      cross-session SeDebugPrivilege complications).
    - RunLevel: Highest (Stop-Process -Force on other processes in the session).
    - Trigger: Daily at 03:15 (configurable).
    - Execution time limit: 10 minutes.
    - Restart on failure: 3 attempts every 5 minutes.

.PARAMETER TaskName
    Default: MCP-Stdio-Zombie-Cleanup

.PARAMETER ScriptPath
    Default: <repo>\scripts\mcp\cleanup-mcp-zombies.ps1 (the consolidated script, #3323/#5153).

.PARAMETER MinAgeHours
    Minimum process age to consider killing. Default: 18. Honoured by `-Mode Stdio` (#5153).

.PARAMETER Hour
    Hour of the daily run. Default: 3 (03:15 — off-hours, after the worktree
    cleanup at 03:00, so a locked worktree can be removed right after).

.EXAMPLE
    # Dry-run: show what would be installed, touch nothing (required before the real run)
    .\install-mcp-zombie-cleanup-schtask.ps1 -WhatIf

.EXAMPLE
    # Run as the interactive user (elevation optional; Highest run level set in principal)
    .\install-mcp-zombie-cleanup-schtask.ps1
#>

[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$TaskName    = 'MCP-Stdio-Zombie-Cleanup',
    [string]$ScriptPath,
    [int]$MinAgeHours    = 18,
    [int]$Hour           = 3,
    [int]$Minute         = 15
)

$ErrorActionPreference = 'Stop'

# $PSScriptRoot is empty while parameter defaults are bound (measured on PowerShell 5.1,
# #5153: Join-Path threw "chaîne vide" before the script could run), so the default is
# resolved here instead of in the param block.
if (-not $ScriptPath) {
    $ScriptPath = Join-Path $PSScriptRoot '..\mcp\cleanup-mcp-zombies.ps1'
}

$ScriptPath = [System.IO.Path]::GetFullPath($ScriptPath)

if (-not (Test-Path $ScriptPath)) {
    Write-Error "Script not found: $ScriptPath"
    exit 1
}

# Current interactive user (MCP stdio procs live in this session)
$currentUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$cleanupArgs = "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -File `"$ScriptPath`" -Mode Stdio -Execute -MinAgeHours $MinAgeHours"
Write-Host "=== Install scheduled task: $TaskName ==="
Write-Host "User:   $currentUser"
Write-Host "Script: $ScriptPath"
Write-Host "Cadence: Daily at $($Hour.ToString('00')):$($Minute.ToString('00'))"
Write-Host "Args:   -Mode Stdio -Execute -MinAgeHours $MinAgeHours"

# Remove existing
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Unregister existing scheduled task')) {
        Write-Host "Removing existing task..."
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
}

# Action: run the consolidated cleanup script in Stdio mode with -Execute
$action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument $cleanupArgs `
    -WorkingDirectory (Split-Path $ScriptPath -Parent)

# Trigger: daily at specified time
$trigger = New-ScheduledTaskTrigger -Daily -At "$($Hour.ToString('00')):$($Minute.ToString('00'))"

# Principal: current user, highest run level (same session as the MCP processes)
$principal = New-ScheduledTaskPrincipal `
    -UserId $currentUser `
    -LogonType Interactive `
    -RunLevel Highest

# Settings
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -WakeToRun `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -RestartCount 3 `
    -MultipleInstances IgnoreNew

$task = New-ScheduledTask `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $settings `
    -Description "Daily cleanup of orphan MCP stdio zombie processes (node/cmd spawned via npx that outlived their VS Code host) — #2675. Runs cleanup-mcp-zombies.ps1 -Mode Stdio -Execute -MinAgeHours $MinAgeHours."

if ($PSCmdlet.ShouldProcess($TaskName, "Register scheduled task: $cleanupArgs")) {
    Register-ScheduledTask -TaskName $TaskName -InputObject $task | Out-Null
    Write-Host "=== Task installed ==="

    $t = Get-ScheduledTask -TaskName $TaskName
    Write-Host "State: $($t.State)"
    Write-Host "Triggers:"
    $t.Triggers | ForEach-Object {
        Write-Host ("  - {0} StartBoundary={1}" -f $_.CimClass.CimClassName, $_.StartBoundary)
    }
} else {
    Write-Host "=== DRY RUN (-WhatIf): nothing registered ==="
    Write-Host "Would run:  powershell.exe $cleanupArgs"
    Write-Host "Trigger:    Daily at $($Hour.ToString('00')):$($Minute.ToString('00'))"
}

Write-Host ""
Write-Host "To test immediately (dry-run first to preview):"
Write-Host "  pwsh -ExecutionPolicy Bypass -File `"$ScriptPath`" -Mode Stdio -MinAgeHours $MinAgeHours  # dry-run"
Write-Host "  Start-ScheduledTask -TaskName '$TaskName'          # execute (kills zombies > ${MinAgeHours}h)"
