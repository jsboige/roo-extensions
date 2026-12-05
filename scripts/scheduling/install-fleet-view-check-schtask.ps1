<#
.SYNOPSIS
    Install or uninstall the scheduled aggregated-fleet-view check (#3833 / #603 case 19).

.DESCRIPTION
    Case 19 ("verification periodique planifiee") was still open on 01/12: the
    per-seat publishers run on a schedule, but nothing ran the AGGREGATED
    readers on a schedule. This installer closes that gap: it registers a
    Windows scheduled task that runs

        python -X utf8 scripts/diagnostic/run-fleet-view-check.py

    which in turn runs BOTH aggregated readers (session-view-fleet.py,
    config-view-fleet.py) in-process and overwrites ONE record file
    (default ~\.roo-state-manager\fleet-view\last-check.json).

    What the record carries, per reader: the seats that are not fresh, the
    machines drifting from the consensus, the keys split with no strict
    majority -- the three exit-1 causes kept distinct. A lane cycle reads the
    record and relays what it finds. Quiet channel by design (#3833): the
    consumer never posts to a dashboard.

    CADENCE : 60 minutes by default. The config snapshots are published
    hourly and the config reader's freshness threshold is 120 min (two
    missed ticks); checking more often than the data is republished adds
    nothing. Measured one-shot cost: two readers over 2 x 9 small JSON
    reads, under one second once the shared folder is warm.

    EXIT CODES, as stored in LastTaskResult: the consumer exits 0 when a
    verdict was recorded (green or attention) and 2 when the instrument
    could not measure (no shared path, unparseable reader output). A late
    or drifting fleet is a FINDING, not a task failure: the task stays
    green while the record says "attention" -- read the record, not just
    the task state.

    Installation SANS elevation (same form as the session-view and
    config-view installers, #3834): Register-ScheduledTask in RunLevel
    Limited under the current user -- no UAC window is raised. The dry-run
    (-WhatIf) is the standard preview before the gesture.

    NO ROSTER GUARD, on purpose: the config-view PUBLISHER writes
    <machine>.json and therefore refuses to install on a seat absent from
    fleet-manifest.json (the fleet reader would never read its file). This
    consumer only READS the shared store and writes a local record under
    the user profile; a seat missing from the manifest does not make its
    check wrong, it makes it report that seat from the manifest's view.
    Adding a guard here would refuse a legitimate installation.

    Interpreter : pythonw.exe in the same directory as python.exe (#4771:
    python.exe opens a conhost window at every tick under LogonType
    Interactive). The script only writes via print() and the record file;
    print() is a no-op when sys.stdout is None under pythonw.

.PARAMETER Uninstall
    Remove the scheduled task instead of creating it.

.PARAMETER IntervalMinutes
    Repetition interval in minutes (default 60).

.PARAMETER SharedPath
    Shared state root. Empty (default) = resolved like the sibling
    installers: ROOSYNC_SHARED_PATH at User level, else GDrive candidates.

.PARAMETER OutPath
    Record file overwritten by every run. Default:
    %USERPROFILE%\.roo-state-manager\fleet-view\last-check.json.

.EXAMPLE
    .\install-fleet-view-check-schtask.ps1 -WhatIf
    # Dry-run : preview complet, rien n'est enregistre.

.EXAMPLE
    .\install-fleet-view-check-schtask.ps1
    # Enregistre la tache horaire (RunLevel Limited, sans elevation).

.EXAMPLE
    .\install-fleet-view-check-schtask.ps1 -Uninstall

.NOTES
    Issue : #3833 (case 19 de #603). Installation par machine, sans
    elevation. Le chemin du script embarque dans la tache est celui du
    checkout d'ou l'installateur est lance -- installer depuis le checkout
    PRINCIPAL de la machine, jamais depuis un worktree jete (le retrait du
    worktree casserait la tache).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Uninstall,
    [int]$IntervalMinutes = 60,
    [string]$SharedPath = '',
    [string]$OutPath = ''
)

$ErrorActionPreference = 'Stop'
Write-Host ("[INFO] PowerShell : {0} ({1})" -f $PSVersionTable.PSVersion, $PSVersionTable.PSEdition)

$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
$diagnosticDir = Join-Path (Split-Path $scriptDir -Parent) 'diagnostic'
$checkScript = Join-Path $diagnosticDir 'run-fleet-view-check.py'
$taskName = 'roo-fleet-view-check'

# ========================================
# UNINSTALL PATH
# ========================================
if ($Uninstall) {
    if ($PSCmdlet.ShouldProcess($taskName, 'Unregister-ScheduledTask')) {
        $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        if ($existing) {
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
            Write-Host "Removed scheduled task: $taskName" -ForegroundColor Green
        } else {
            Write-Host "Task not found: $taskName" -ForegroundColor Yellow
        }
    }
    exit 0
}

# ========================================
# PRE-FLIGHT CHECKS
# ========================================
if (-not (Test-Path -LiteralPath $checkScript)) {
    Write-Host "ERROR: run-fleet-view-check.py not found: $checkScript" -ForegroundColor Red
    exit 1
}
# The consumer loads the readers by path next to itself: a partial checkout
# would install a task that fails at every tick.
foreach ($reader in @('session-view-fleet.py', 'config-view-fleet.py')) {
    $readerPath = Join-Path $diagnosticDir $reader
    if (-not (Test-Path -LiteralPath $readerPath)) {
        Write-Host "ERROR: aggregated reader not found: $readerPath" -ForegroundColor Red
        exit 1
    }
}

if ($IntervalMinutes -lt 1 -or $IntervalMinutes -gt 1440) {
    Write-Host "ERROR: -IntervalMinutes must be 1..1440. Got: $IntervalMinutes" -ForegroundColor Red
    exit 1
}

# python : preflight dur (meme logique que les installateurs freres).
$pythonExe = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonExe) {
    Write-Host "ERROR: python.exe introuvable dans le PATH -- la tache echouerait a chaque tir. Installer python d'abord." -ForegroundColor Red
    exit 1
}
# pythonw.exe (#4771) : python.exe est un executable CONSOLE -- en LogonType
# Interactive, chaque tir ouvrirait une fenetre conhost visible. pythonw.exe
# est du sous-systeme GUI : aucune console n'est creee. Resolu dans le MEME
# repertoire que python.exe (meme interpreteur, memes paquets).
$pythonwExe = Join-Path (Split-Path $pythonExe -Parent) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonwExe)) {
    Write-Host "ERROR: pythonw.exe absent a cote de $pythonExe -- refus : une tache python.exe ouvrirait une console a chaque tir (#4771)." -ForegroundColor Red
    exit 1
}

# Destination par defaut : resolution identique aux installateurs freres.
if (-not $SharedPath) {
    $SharedPath = [System.Environment]::GetEnvironmentVariable('ROOSYNC_SHARED_PATH', 'User')
    if (-not $SharedPath -or -not (Test-Path -LiteralPath $SharedPath)) {
        $SharedPath = $null
        foreach ($c in @(
            'G:\Mon Drive\Synchronisation\RooSync\.shared-state',
            "$env:USERPROFILE\Google Drive\Mon Drive\Synchronisation\RooSync\.shared-state",
            'D:\Google Drive\Mon Drive\Synchronisation\RooSync\.shared-state'
        )) {
            if ($c -and (Test-Path -LiteralPath $c)) { $SharedPath = $c; break }
        }
    }
    if (-not $SharedPath) {
        Write-Host "ERROR: aucun dossier RooSync .shared-state trouve (ROOSYNC_SHARED_PATH absent du User ou injoignable, candidats GDrive absents) -- refus : passer -SharedPath explicitement apres creation du dossier." -ForegroundColor Red
        exit 1
    }
    Write-Host "[INFO] SharedPath resolu : $SharedPath"
}
if (-not (Test-Path -LiteralPath $SharedPath)) {
    Write-Host "ERROR: -SharedPath injoignable : $SharedPath" -ForegroundColor Red
    exit 1
}

if (-not $OutPath) {
    $OutPath = Join-Path $env:USERPROFILE '.roo-state-manager\fleet-view\last-check.json'
}
# The consumer creates the parent directory; only refuse an impossible path
# (a directory where the file should be).
if (Test-Path -LiteralPath $OutPath -PathType Container) {
    Write-Host "ERROR: -OutPath designe un dossier, pas un fichier : $OutPath" -ForegroundColor Red
    exit 1
}

# ========================================
# BUILD SCHTASK COMPONENTS
# ========================================
# -X utf8 : sortie/entree UTF-8 hors codepage machine (lesson cp1252 #4672).
$checkArgs = "-X utf8 `"$checkScript`" --shared-path `"$SharedPath`" --out `"$OutPath`""

$action = New-ScheduledTaskAction -Execute $pythonwExe -Argument $checkArgs

# Repetition indefinie : Duration nulle EXPLICITEMENT (le Task Scheduler refuse
# [TimeSpan]::MaxValue avec 0x80041318 -- precedent install-session-view-publisher-schtask.ps1).
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
$trigger.Repetition.Duration = $null
$trigger.Repetition.StopAtDurationEnd = $false

# RunLevel Limited : deux lectures dans le dossier partage + une reecriture
# atomique sous le profil de l'utilisateur -- aucune elevation.
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Limited -LogonType Interactive
# Plafond large (5 min) : les lecteurs lisent dans le dossier partage GDrive,
# dont une premiere lecture a froid peut etre lente ; IgnoreNew empeche tout
# chevauchement si un tir traine.
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

$description = "Aggregated fleet-view check (#3833 / #603 case 19): every $IntervalMinutes min, run session-view-fleet.py + config-view-fleet.py and atomically overwrite ONE verdict record. Exit 0 = verdict recorded (green or attention), exit 2 = the instrument could not measure. Quiet channel: nothing is posted to a dashboard."

# ========================================
# PREVIEW (affiche dans tous les cas ; -WhatIf n'enregistre rien)
# ========================================
Write-Host "========== SCHTASK PREVIEW -- $taskName ==========" -ForegroundColor Cyan
Write-Host "TaskName    : $taskName"
Write-Host "Action      : $($action.Execute) $($action.Arguments)"
Write-Host "Trigger     : every $IntervalMinutes min (indefinite, first run +1 min)"
Write-Host "Principal   : $($principal.UserId) (RunLevel: $($principal.RunLevel), LogonType: $($principal.LogonType))"
Write-Host "Settings    : StartWhenAvailable, IgnoreNew, ExecutionTimeLimit 5 min"
Write-Host "SharedPath  : $SharedPath"
Write-Host "Record      : $OutPath (atomic overwrite)"
Write-Host "Description : $description"
Write-Host "=================================================" -ForegroundColor Cyan
Write-Host "To register (sans elevation, RunLevel Limited, precedent #3834) : re-run without -WhatIf"

# ========================================
# REGISTER (sans elevation) -- idempotent : retrait de l'existante d'abord
# ========================================
if ($PSCmdlet.ShouldProcess($taskName, 'Register-ScheduledTask (scheduled aggregated fleet-view check)')) {
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Host "Removed existing task: $taskName" -ForegroundColor Gray
    }
    Register-ScheduledTask -TaskName $taskName `
        -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description $description | Out-Null
    Write-Host "Installed scheduled task: $taskName" -ForegroundColor Green
    Write-Host "  every $IntervalMinutes min -> $($action.Execute) $($action.Arguments)"
    Write-Host "  To run immediately: schtasks /run /tn `"$taskName`""
}
