# Limit Windows Update Auto-Reboot
# Issues: #1517, #5350
# Narrows the hours in which Windows Update may restart the machine. It does NOT prevent
# restarts: seats carrying these policy values were restarted anyway (#5350).
# -VerifyOnly reads the current settings, -WhatIf shows the writes; neither needs elevation.

[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$VerifyOnly
)

$auPath = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU"
$uxPath = "HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"

if ($VerifyOnly) {
    Write-Host "=== Current Settings ==="
    if (Test-Path $auPath) {
        Get-ItemProperty $auPath | Select-Object NoAutoRebootWithLoggedOnUsers, AUOptions | Format-List
    } else {
        Write-Host "AU registry path does not exist"
    }
    Get-ItemProperty $uxPath | Select-Object ActiveHoursStart, ActiveHoursEnd | Format-List
    exit 0
}

# Require admin (a dry run writes nothing)
if (-not $WhatIfPreference -and -not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "ERROR: Run as Administrator" -ForegroundColor Red
    exit 1
}

# A dry run prints the same lines as a real run and writes nothing. The cmdlet's own -WhatIf
# is not enough: the registry provider opens the Policies key for writing before asking.
function Set-PolicyValue([string]$Path, [string]$Name, [int]$Value) {
    if ($WhatIfPreference) {
        Write-Host "[DRY-RUN] $Name = $Value"
        return
    }
    Set-ItemProperty -Path $Path -Name $Name -Value $Value -Type DWord -Force
    Write-Host "[OK] $Name = $Value"
}

# Step 1: NoAutoRebootWithLoggedOnUsers
if (-not $WhatIfPreference -and -not (Test-Path $auPath)) {
    New-Item -Path $auPath -Force | Out-Null
}
Set-PolicyValue $auPath "NoAutoRebootWithLoggedOnUsers" 1

# Step 2: AUOptions = 2 (Notify before download)
Set-PolicyValue $auPath "AUOptions" 2

# Step 3: Active Hours 06:00 - 00:00 (18 h, the widest range Windows accepts), so that the
# remaining restart window falls at night instead of 08:00-18:00 (#5350)
$activeStart = 6
$activeEnd = 0
Set-PolicyValue $uxPath "ActiveHoursStart" $activeStart
Set-PolicyValue $uxPath "ActiveHoursEnd" $activeEnd

# Step 4: Disable "Always auto-restart at scheduled time"
Set-PolicyValue $auPath "AlwaysAutoRebootAtScheduledTime" 0

# Verification
Write-Host "`n=== Verification ==="
Get-ItemProperty $auPath | Select-Object NoAutoRebootWithLoggedOnUsers, AUOptions | Format-List
Get-ItemProperty $uxPath | Select-Object ActiveHoursStart, ActiveHoursEnd | Format-List

# Check for reboot scheduled tasks
Write-Host "=== Scheduled reboot tasks ==="
$rebootTasks = schtasks /query /fo CSV 2>$null | ConvertFrom-Csv | Where-Object { $_.TaskName -match "reboot|restart|shutdown" }
if ($rebootTasks) {
    $rebootTasks | Select-Object TaskName, Status | Format-Table -AutoSize
} else {
    Write-Host "None found"
}

# Recent unexpected reboots
Write-Host "`n=== Recent reboots (7 days) ==="
Get-WinEvent -LogName System -MaxEvents 500 -ErrorAction SilentlyContinue |
    Where-Object { $_.Id -in 41, 1074, 6008 } |
    Select-Object TimeCreated, Id, Message |
    Format-Table -AutoSize -Wrap

# The restart window is what the active hours leave out: from their end to their start.
$window = "between {0:00}:00 and {1:00}:00" -f $activeEnd, $activeStart
Write-Host "Done. Windows Update may still restart $(hostname) $window (local time)." -ForegroundColor Yellow
Write-Host "These settings are no guarantee: Get-MachineInventory.ps1 reports the restarts Windows Update actually started (#5350)."
