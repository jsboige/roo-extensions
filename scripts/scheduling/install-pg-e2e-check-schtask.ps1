<#
.SYNOPSIS
    Install or uninstall the daily throwaway-PG e2e check (roo-extensions#5274).

.DESCRIPTION
    Registers a Windows scheduled task that runs, once a day,

        pythonw -X utf8 scripts/scheduling/run-pg-e2e-check.py

    which creates an EPHEMERAL PostgreSQL container (throwaway password, bound
    to 127.0.0.1), applies every migration, loads the synthetic conversations
    fixture, runs the three opt-in e2e suites (3 locks + 2 date-window + 5
    pinned = 10 tests), destroys the container, overwrites ONE record
    (<profile>\.roo-state-manager\pg-e2e\last-run.json) and posts ONE
    [INFO]/[WARN] line on the seat's workspace dashboard.

    WHY ON A SEAT WITH DOCKER, NOT ON THE PG HOST. The fleet PG lives on ai-01
    (pg.myia.io). The job as first written (#5274 option (a)) would have landed
    on that host; the measured variant runs on any seat with Docker and the
    image available locally (po-2028: pgvector/pgvector:pg16 and pg17 already
    present), with zero contact with the production store and zero credential
    provisioning. Migrations need no extension (no CREATE EXTENSION anywhere in
    migrations/), so any stock PostgreSQL image would do -- the pinned default
    is the one measured.

    CADENCE : once a day, at -AtTime local (default 06:17, off :00/:30 like the
    other fleet tasks). No -RepetitionInterval is used: the daily trigger is
    registered as a DAILY trigger, so its fire hour follows the seat's clock.

    EXIT CODES, as stored in LastTaskResult and in the record's `exit` field:
    0 green (10/10), 1 red (a real test failure), 2 instrument (nothing was
    measured), 3 reporting (verdict recorded but the dashboard post failed).
    A red or instrument run is a FINDING to relay, not a silent green: the
    record and the dashboard line both say which.

    Installation SANS elevation (same form as the session-view, config-view and
    fleet-view installers, #3834): Register-ScheduledTask in RunLevel Limited
    under the current user -- no UAC window is raised. The dry-run (-WhatIf)
    is the standard preview before the gesture; it builds and prints the task
    objects and writes NOTHING (no VBS, no task).

    Interpreter : pythonw.exe in the same directory as python.exe (#4771:
    python.exe opens a conhost window at every tick under LogonType
    Interactive). The runner only writes via print() and the record file;
    print() is a no-op when sys.stdout is None under pythonw.

    NO ROSTER GUARD, on purpose: the check reads and writes nothing in the
    shared store; it tests a local database and reports on its own dashboard.
    A seat absent from fleet-manifest.json can still run it usefully.

.PARAMETER Uninstall
    Remove the scheduled task instead of creating it.

.PARAMETER AtTime
    Local fire time, HH:mm (default 06:17). Daily trigger.

.PARAMETER Image
    PostgreSQL image to test against (default pgvector/pgvector:pg16). Must be
    present locally on the seat -- the runner never pulls silently.

.PARAMETER OutPath
    Record file overwritten by every run. Default:
    %USERPROFILE%\.roo-state-manager\pg-e2e\last-run.json.

.PARAMETER LauncherDir
    Directory of the generated VBS wrapper (convention harden-hidden-tasks:
    C:\ProgramData\claude-hidden-launchers). The VBS freezes the command line
    and passes SW_HIDE: no console window, and no quoting is re-parsed at the
    Task Scheduler -> wscript boundary (precedent #4327).

.EXAMPLE
    .\install-pg-e2e-check-schtask.ps1 -WhatIf
    # Dry-run : preview complet, rien n'est ecrit.

.EXAMPLE
    .\install-pg-e2e-check-schtask.ps1
    # Enregistre la tache quotidienne (RunLevel Limited, sans elevation).

.EXAMPLE
    .\install-pg-e2e-check-schtask.ps1 -Uninstall

.NOTES
    Issue : #5274. PS 5.1 compatible (pas de ternaire, pas de ??, pas de
    -Encoding utf8NoBOM). Le chemin du script embarque dans la tache est celui
    du checkout d'ou l'installateur est lance -- installer depuis le checkout
    PRINCIPAL de la machine, jamais depuis un worktree jete.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Uninstall,
    [string]$AtTime = '06:17',
    [string]$Image = 'pgvector/pgvector:pg16',
    [string]$OutPath = '',
    [string]$LauncherDir = 'C:\ProgramData\claude-hidden-launchers'
)

$ErrorActionPreference = 'Stop'
Write-Host ("[INFO] PowerShell : {0} ({1})" -f $PSVersionTable.PSVersion, $PSVersionTable.PSEdition)

$scriptDir = Split-Path $MyInvocation.MyCommand.Path -Parent
$checkScript = Join-Path $scriptDir 'run-pg-e2e-check.py'
$taskName = 'roo-pg-e2e-check'
$vbsPath = Join-Path $LauncherDir ($taskName + '.vbs')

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
foreach ($p in @($checkScript, (Join-Path $scriptDir 'fixtures/pg-e2e-conversations.sql'))) {
    if (-not (Test-Path -LiteralPath $p)) {
        Write-Host "ERROR: prerequisite not found: $p" -ForegroundColor Red
        exit 1
    }
}
if ($AtTime -notmatch '^([01][0-9]|2[0-3]):[0-5][0-9]$') {
    Write-Host "ERROR: -AtTime must be HH:mm (24 h). Got: $AtTime" -ForegroundColor Red
    exit 1
}
if (-not $OutPath) {
    $OutPath = Join-Path $env:USERPROFILE '.roo-state-manager\pg-e2e\last-run.json'
}
if (Test-Path -LiteralPath $OutPath -PathType Container) {
    Write-Host "ERROR: -OutPath designe un dossier, pas un fichier : $OutPath" -ForegroundColor Red
    exit 1
}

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

# ========================================
# BUILD SCHTASK COMPONENTS
# ========================================
# -X utf8 : sortie/entree UTF-8 hors codepage machine (lesson cp1252 #4672).
$checkArgs = '-X utf8 "{0}" --image "{1}" --out "{2}"' -f $checkScript, $Image, $OutPath
$cmd = '"{0}" {1}' -f $pythonwExe, $checkArgs
# wscript + VBS = la convention harden-hidden-tasks : Run(cmd, 0, True) passe
# SW_HIDE dans le STARTUPINFO du CreateProcess, conhost n'est jamais affiche.
# La ligne de commande est FIGEE dans le VBS (aucun argument a wscript : pas de
# mauvais echappement de guillemets a la frontiere Task Scheduler -> wscript).
$vbsCmd = $cmd -replace '"', '""'
$vbs = @"
' Genere par install-pg-e2e-check-schtask.ps1 -- NE PAS EDITER A LA MAIN.
' Tache : $taskName (#5274) -- les 3 suites e2e PostgreSQL opt-in, une fois par jour,
' contre un conteneur jetable (identifiants tires au hasard, aucun contact avec pg.myia.io).
' Principe : Run(cmd, 0, True) passe SW_HIDE -> pas de flash conhost (convention harden-hidden-tasks).
' Fiabilite : On Error Resume Next + WScript.Quit Err.Number -> un echec remonte au
'             scheduler au lieu de rendre 0 (classe incident vllm 26/10).
Option Explicit
Dim sh, rc
On Error Resume Next
Set sh = CreateObject("WScript.Shell")
If Err.Number <> 0 Then WScript.Quit Err.Number
rc = sh.Run("$vbsCmd", 0, True)
If Err.Number <> 0 Then WScript.Quit Err.Number
WScript.Quit rc
"@

$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "{0}"' -f $vbsPath)

# Daily trigger at a LOCAL wall-clock time: unlike a -Once + RepetitionInterval
# trigger, the daily form keeps firing at the same local hour (the UTC-instant
# subtlety of #5362 does not shift a daily wall-clock schedule).
$at = [datetime]::ParseExact($AtTime, 'HH:mm', [System.Globalization.CultureInfo]::InvariantCulture)
$trigger = New-ScheduledTaskTrigger -Daily -At $at

# RunLevel Limited : docker (groupe docker-users de l'utilisateur), une
# reecriture atomique sous le profil et un appel HTTPS -- aucune elevation.
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Limited -LogonType Interactive
# Plafond 15 min : image deja locale, PG pret en ~1 s, vitest ~3 s mesures ;
# la marge couvre un premier demarrage Docker Desktop lent. IgnoreNew empeche
# tout chevauchement si un tir traine.
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

$description = "Daily throwaway-PostgreSQL e2e check (#5274): run-pg-e2e-check.py creates an ephemeral PG container (throwaway password, 127.0.0.1 only), applies every migration, loads the synthetic conversations fixture, runs the three opt-in suites (3 locks + 2 date-window + 5 pinned = 10 tests), destroys the container, writes ONE record and posts ONE [INFO]/[WARN] line on the seat's workspace dashboard. Exit 0 green / 1 red / 2 instrument / 3 reporting. Never touches pg.myia.io; no seat .env gains ROOSYNC_E2E_PG_URL."

# ========================================
# PREVIEW (affiche dans tous les cas ; -WhatIf n'ecrit RIEN)
# ========================================
Write-Host "========== SCHTASK PREVIEW -- $taskName ==========" -ForegroundColor Cyan
Write-Host "TaskName    : $taskName"
Write-Host "Action      : $($action.Execute) $($action.Arguments)"
Write-Host "Command     : $cmd"
Write-Host "Trigger     : daily at $AtTime local"
Write-Host "Principal   : $($principal.UserId) (RunLevel: $($principal.RunLevel), LogonType: $($principal.LogonType))"
Write-Host "Settings    : StartWhenAvailable, IgnoreNew, ExecutionTimeLimit 15 min"
Write-Host "Image       : $Image (must exist locally; the runner never pulls)"
Write-Host "Record      : $OutPath (atomic overwrite)"
Write-Host "VBS         : $vbsPath"
Write-Host "Description : $description"
Write-Host "=================================================" -ForegroundColor Cyan
Write-Host "To register (sans elevation, RunLevel Limited, precedent #3834) : re-run without -WhatIf"

# ========================================
# REGISTER (sans elevation) -- idempotent : retrait de l'existante d'abord
# ========================================
if ($PSCmdlet.ShouldProcess($taskName, 'Register-ScheduledTask (daily throwaway-PG e2e check)')) {
    if (-not (Test-Path -LiteralPath $LauncherDir)) {
        New-Item -ItemType Directory -Path $LauncherDir -Force | Out-Null
    }
    # VBS en ASCII/ANSI-safe, sans BOM : wscript parse dans la codepage systeme.
    [System.IO.File]::WriteAllText($vbsPath, $vbs, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "VBS ecrit : $vbsPath" -ForegroundColor Green

    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Host "Removed existing task: $taskName" -ForegroundColor Gray
    }
    Register-ScheduledTask -TaskName $taskName `
        -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description $description | Out-Null
    Write-Host "Installed scheduled task: $taskName" -ForegroundColor Green
    Write-Host "  daily at $AtTime local -> $cmd"
    Write-Host "  To run immediately: schtasks /run /tn `"$taskName`""
}
