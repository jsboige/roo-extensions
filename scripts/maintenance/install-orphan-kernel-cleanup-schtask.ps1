<#
.SYNOPSIS
    Installs (or removes) the scheduled task 'Cleanup-Orphan-Kernels' (#5085).

.DESCRIPTION
    Wires the orphan-kernel sweep (cleanup-orphan-kernels.ps1) into the seat
    maintenance cycle, next to the hourly 'Cleanup-Orphan-MCP' task that
    already reaps orphaned MCP servers.

    Why a scheduled task and not a fix inside the MCP: the kernels that leak
    are the ones whose LAUNCHER died. The jupyter-papermill MCP server keeps
    its kernels in an IN-PROCESS registry (JupyterManager._kernel_info), so a
    later server instance cannot see -- let alone stop -- a kernel that
    outlived it: cleanup_all_kernels reports 0 while the kernel keeps 1.5 GB
    of commit (po-2023, 2026-12-01: 18 orphans, 93.7 % of the seat commit
    limit). The exact citations are in the header of the sweep script. The
    sweep is a SEAT-level instrument: it reads the process table, never a
    server registry.

    Task shape (same as the live Cleanup-Orphan-MCP measured on ai-01,
    2026-12-04, plus the #3711 fail-loud guards):
      - Action   : wscript.exe //B //Nologo "<launcher>.vbs" -- NEVER
                   "powershell.exe -WindowStyle Hidden", which flashes a
                   console on every run (anti-flash campaign, 03/12).
      - Launcher : a VBS from New-HardenLauncherVbs (harden-hidden-tasks
                   lib), written to the roo-extensions launcher dir so a
                   later hardening pass sees the task as already hardened,
                   and carrying the Err.Number propagation guard (a failed
                   Run surfaces in LastTaskResult, no phantom success).
      - Body     : the repository script itself -- no copy under
                   %ProgramData%\maint-scripts (that staging belongs to the
                   Maintenance lane; writing there from this lane is the
                   cross-lane infra gesture the fleet rules refuse). The
                   installer REFUSES to register from a worktree, whose
                   path dies with the PR: the sweep must be wired from a
                   stable checkout.
      - Trigger  : one -Once trigger repeating every RepeatMinutes minutes,
                   with an INDEFINITE duration (Repetition.Duration = null):
                   under Windows PowerShell 5.1, -RepetitionDuration leaves a
                   1-day default that silently stops the repeat (#967).
      - Principal: current user, Interactive, Limited -- no elevation: the
                   kernels are processes of the current user.
      - Readback : task existence, wscript action and landed repetition are
                   asserted AFTER registration and BEFORE any success line
                   (#3711): a registration that swallowed its error never
                   reports success.

    The scheduled run is EXECUTE mode with a wider MinAgeMinutes than the
    interactive default: an unattended sweep must not race a kernel that is
    still starting.

.PARAMETER DryRun
    Build the whole plan (task, launcher VBS content included) and print it,
    registering and writing NOTHING.

.PARAMETER Install
    Write the launcher and register the task.

.PARAMETER Uninstall
    Back up the task definition to ~\.roo-state-manager\preop-backup, then
    unregister the task and remove the launcher (-DryRun -Uninstall previews).

.PARAMETER TaskName
    Default: Cleanup-Orphan-Kernels

.PARAMETER RepeatMinutes
    Sweep cadence. Default: 60 (matches the MCP orphan cleanup).

.PARAMETER MinAgeMinutes
    Minimum age of a debris kernel before it is stopped. Default: 15.

.PARAMETER Hour
    Hour of the first run. Default: 3.

.PARAMETER Minute
    Minute of the first run. Default: 41 (off the :00 marks other seat
    tasks use).

.PARAMETER LauncherDir
    Override for the hidden-launcher directory (tests only): defaults to the
    roo-extensions entry of the harden-hidden-tasks table
    (C:\ProgramData\claude-hidden-launchers).

.PARAMETER ScriptPath
    Override for the sweep body (tests only): defaults to the script next to
    this installer.

.PARAMETER LogPath
    Sweep log of the scheduled run. Default:
    ~\.roo-state-manager\orphan-kernel-sweep\cleanup-orphan-kernels.log

.EXAMPLE
    .\install-orphan-kernel-cleanup-schtask.ps1 -DryRun
    Print the full plan (launcher VBS included): nothing is written.

.EXAMPLE
    .\install-orphan-kernel-cleanup-schtask.ps1 -Install
    Write the launcher, register the task, read it back, then smoke-test the
    sweep in dry-run.

.EXAMPLE
    .\install-orphan-kernel-cleanup-schtask.ps1 -Uninstall
    Back up the definition, unregister the task, remove the launcher.

.NOTES
    Issue #5085. Sibling task: Cleanup-Orphan-MCP (hourly). The sweep body
    and its own guards: cleanup-orphan-kernels.ps1.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Install,
    [switch]$Uninstall,
    [string]$TaskName = 'Cleanup-Orphan-Kernels',
    [int]$RepeatMinutes = 60,
    [int]$MinAgeMinutes = 15,
    [int]$Hour = 3,
    [int]$Minute = 41,
    [string]$LauncherDir = '',
    [string]$ScriptPath = '',
    [string]$LogPath = (Join-Path $env:USERPROFILE '.roo-state-manager\orphan-kernel-sweep\cleanup-orphan-kernels.log')
)

$ErrorActionPreference = 'Stop'

# The default of $ScriptPath is resolved HERE, not in the param block: under
# Windows PowerShell 5.1, $PSScriptRoot is EMPTY inside a param() default when
# the script declares [CmdletBinding()] and is launched with -File (measured on
# ai-01, 2026-12-04: `Join-Path $PSScriptRoot` in a default raises "cannot bind
# argument to parameter Path because it is an empty string"). The same script
# run through `-Command "& .\script.ps1"` resolves it, so the failure depends
# on the LAUNCH FORM, not on the code.
if (-not $ScriptPath) {
    $ScriptPath = Join-Path $PSScriptRoot 'cleanup-orphan-kernels.ps1'
}

# -DryRun alone previews the install plan; -DryRun -Uninstall previews the
# removal. The two real modes are mutually exclusive, and at least one mode
# must be named: no mode at all is a usage error, never a default gesture.
if (($Install -and $Uninstall) -or (-not $Install -and -not $Uninstall -and -not $DryRun)) {
    Write-Host "usage: install-orphan-kernel-cleanup-schtask.ps1 -DryRun | -Install | [-DryRun] -Uninstall"
    exit 2
}

# Same launcher table as harden-hidden-tasks, so a later hardening pass
# recognizes this launcher instead of flagging it as an orphan, and so the
# dir belongs to THIS lane (roo-extensions), not to maint-scripts.
# Dot-source at SCRIPT scope: the lib functions must outlive this line.
$libPath = Join-Path (Join-Path $PSScriptRoot '..\scheduling') 'harden-hidden-tasks.lib.ps1'
$libLoaded = Test-Path $libPath
if (-not $libLoaded) {
    Write-Host "[ERREUR] helper de lanceur introuvable : $libPath"
    Write-Host "         fail-closed : rien n'est ecrit ni enregistre (un repli sur"
    Write-Host "         powershell.exe direct restaurerait le flash de console)."
    exit 1
}
. $libPath
if (-not $LauncherDir) { $LauncherDir = $script:LaneLauncherDir['roo-extensions'] }
$launcherPath = Join-Path $LauncherDir ('{0}.vbs' -f ($TaskName -replace '[\\/:*?"<>|]', '_'))

$preopDir = Join-Path $env:USERPROFILE '.roo-state-manager\preop-backup'
$currentUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name

# ------------------------------------------------------------------ uninstall

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        $backup = Join-Path $preopDir ("{0}-{1}.xml" -f $TaskName, (Get-Date -Format 'yyyyMMdd-HHmmss'))
        if ($DryRun) {
            Write-Host "[DRY-RUN] sauvegarderait la definition vers : $backup"
            Write-Host "[DRY-RUN] desenregistrerait la tache : $TaskName"
        } else {
            if (-not (Test-Path $preopDir)) { New-Item -ItemType Directory -Path $preopDir -Force | Out-Null }
            Export-ScheduledTask -TaskName $TaskName | Set-Content -Path $backup -Encoding UTF8
            Write-Host "[OK] definition sauvegardee : $backup"
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Host "[OK] tache retiree : $TaskName"
        }
    } else {
        Write-Host "[INFO] tache '$TaskName' absente : rien a retirer"
    }
    # The launcher follows the task even when the task is already gone:
    # leaving it behind accumulates orphan VBS files in the launcher dir.
    if (Test-Path -LiteralPath $launcherPath) {
        if ($DryRun) {
            Write-Host "[DRY-RUN] retirerait le lanceur : $launcherPath"
        } else {
            Remove-Item -LiteralPath $launcherPath -Force
            Write-Host "[OK] lanceur retire : $launcherPath"
        }
    } else {
        Write-Host "[INFO] lanceur absent : $launcherPath"
    }
    if ($DryRun) { Write-Host "[DRY-RUN] aucune mutation executee." }
    exit 0
}

# ---------------------------------------------------------------------- plan

if (-not (Test-Path -LiteralPath $ScriptPath)) {
    Write-Host "[ERREUR] script du sweep introuvable : $ScriptPath"
    exit 1
}

# Worktree refusal: a worktree path dies with its PR (worktree remove), and a
# task pointing at it would fail at every run with nothing but a non-zero
# LastTaskResult. The sweep is wired from a STABLE checkout only.
$scriptFull = [System.IO.Path]::GetFullPath($ScriptPath)
if ($scriptFull -match '(?i)[\\/]\.claude[\\/]worktrees[\\/]') {
    Write-Host "[ERREUR] refuse : $scriptFull est dans un worktree."
    Write-Host "         Un worktree est retire apres le merge de sa PR ; la tache pointerait"
    Write-Host "         vers un chemin mort. Installer depuis un checkout stable (racine du depot)."
    exit 1
}

# No -WindowStyle Hidden anywhere: it applies AFTER PowerShell has allocated
# and shown its console -- that is precisely the flash. The VBS Run(cmd, 0)
# passes SW_HIDE at CreateProcess time, so no console ever exists.
$argLine = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Execute -MinAgeMinutes {1} -LogPath "{2}"' -f `
    $ScriptPath, $MinAgeMinutes, $LogPath

$vbs = New-HardenLauncherVbs -TaskName $TaskName -Execute 'powershell.exe' -Arguments $argLine
$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "{0}"' -f $launcherPath)

$start = (Get-Date).Date.AddHours($Hour).AddMinutes($Minute)
if ($start -le (Get-Date)) { $start = $start.AddDays(1) }
# -Once carries the repetition (the -Daily parameter set rejects the
# repetition parameters under 5.1). Indefinite duration via an explicit null:
# -RepetitionDuration leaves a 1-day default that kills the repeat (#967).
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes $RepeatMinutes)
$trigger.Repetition.Duration = $null

$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -MultipleInstances IgnoreNew

$taskDescription = "Hourly sweep of Jupyter kernels whose owner process is gone (issue #5085). Runs cleanup-orphan-kernels.ps1 -Execute -MinAgeMinutes $MinAgeMinutes."

if ($DryRun) {
    Write-Host "[DRY-RUN] plan complet, RIEN ecrit ni enregistre."
    Write-Host "  TaskName  : $TaskName"
    Write-Host "  Body      : $ScriptPath"
    Write-Host "  Log       : $LogPath"
    Write-Host "  Lanceur   : $launcherPath (contenu ci-dessous, NON ecrit en dry-run)"
    Write-Host "  Commande  : powershell.exe $argLine"
    Write-Host "  Action    : wscript.exe $($action.Arguments)"
    Write-Host "  Trigger   : once at $($start.ToString('yyyy-MM-dd HH:mm')), then every $RepeatMinutes min (indefinite)"
    Write-Host "  Principal : $currentUser (Interactive, Limited -- aucune elevation)"
    Write-Host "  Settings  : battery-ok, catch-up, IgnoreNew, limite 10 min"
    Write-Host ""
    Write-Host "--- launcher VBS ($($vbs.Length) car.) ---"
    Write-Host $vbs
    Write-Host "--- fin du VBS ---"
    Write-Host ""
    Write-Host "Pour installer : re-executer avec -Install depuis un checkout stable."
    exit 0
}

# ------------------------------------------------------------------- install

# Launcher written BEFORE the registration: the task points at it, so the
# reverse order would leave a task running into an absent file.
try {
    if (-not (Test-Path -LiteralPath $LauncherDir)) {
        New-Item -ItemType Directory -Path $LauncherDir -Force -ErrorAction Stop | Out-Null
    }
    # UTF-8 sans BOM: a BOM would break the first VBS line on some hosts.
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($launcherPath, $vbs, $utf8NoBom)
} catch {
    Write-Host "[ERREUR] ecriture du lanceur impossible : $($_.Exception.Message)"
    Write-Host "         rien n'est enregistre."
    exit 1
}

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if (-not (Test-Path $preopDir)) { New-Item -ItemType Directory -Path $preopDir -Force | Out-Null }
    $backup = Join-Path $preopDir ("{0}-{1}.xml" -f $TaskName, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Export-ScheduledTask -TaskName $TaskName | Set-Content -Path $backup -Encoding UTF8
    Write-Host "[OK] definition precedente sauvegardee : $backup"
}

try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Description $taskDescription `
        -Force -ErrorAction Stop | Out-Null
} catch {
    Write-Host "[REFUS] enregistrement impossible : $($_.Exception.Message)"
    Write-Host "        (tache creee pour l'utilisateur courant, sans elevation : si le refus"
    Write-Host "         persiste, le poster AVANT de tenter autre chose)"
    # No orphan launcher behind a refused registration.
    if (Test-Path -LiteralPath $launcherPath) { Remove-Item -LiteralPath $launcherPath -Force }
    exit 1
}

# ------------------------------------------------------------------ readback

function Get-TaskRepetitionTotalMinutes {
    # ISO 8601 duration (PT60M, PT1H, P1DT2H...) -> total minutes, or null
    # when unparseable. The scheduler normalizes across units, so the guard
    # compares minutes, not literal strings.
    param([string]$IsoDuration)
    if (-not $IsoDuration) { return $null }
    if ($IsoDuration -notmatch '^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:([0-9]+(?:\.[0-9]+)?)S)?)?$') { return $null }
    $total = 0.0
    if ($Matches[1]) { $total += 1440.0 * [double]$Matches[1] }
    if ($Matches[2]) { $total += 60.0 * [double]$Matches[2] }
    if ($Matches[3]) { $total += [double]$Matches[3] }
    if ($Matches[4]) { $total += [double]$Matches[4] / 60.0 }
    return $total
}

# #3711 fail-loud readback: every assertion runs BEFORE any success line.
$registered = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $registered) {
    Write-Host "[ERREUR] (#3711) la tache '$TaskName' est ABSENTE apres l'enregistrement : echec silencieux, succes NON rapporte."
    exit 1
}
$regAction = $registered.Actions | Select-Object -First 1
$regExecute = [string]$regAction.Execute
if (-not $regExecute -or -not ($regExecute -ilike '*wscript.exe')) {
    Write-Host "[ERREUR] (#3711) l'action enregistree n'est pas wscript.exe : $regExecute"
    exit 1
}
if (-not (Test-Path -LiteralPath $launcherPath)) {
    Write-Host "[ERREUR] (#3711) le lanceur est absent apres l'ecriture : $launcherPath"
    exit 1
}
$repetitions = @($registered.Triggers | Where-Object { $_.Repetition -and $_.Repetition.Interval })
$landed = @($repetitions | Where-Object {
    $actual = Get-TaskRepetitionTotalMinutes $_.Repetition.Interval
    ($null -ne $actual) -and ([Math]::Abs($actual - $RepeatMinutes) -lt 0.5) -and (-not $_.Repetition.Duration)
})
if ($landed.Count -eq 0) {
    $observed = if ($repetitions.Count) {
        ($repetitions | ForEach-Object { "Interval=$($_.Repetition.Interval) Duration=$($_.Repetition.Duration)" }) -join '; '
    } else {
        'aucun trigger de repetition'
    }
    Write-Host "[ERREUR] (#3711) la repetition toutes les $RepeatMinutes min n'a PAS atterri (duree indefinie attendue). Observe : $observed"
    exit 1
}

Write-Host "[OK] tache '$TaskName' enregistree - State=$($registered.State)"
Write-Host "[OK] lanceur ecrit : $launcherPath (wscript, aucune console)"
Write-Host "[OK] repetition verifiee sur la tache enregistree : toutes les $RepeatMinutes min, duree indefinie"
Write-Host "[OK] premier passage : $($start.ToString('yyyy-MM-dd HH:mm'))"

# Smoke test of the body, in DRY-RUN mode (nothing is stopped): the sweep
# reports its verdict and the seat commit charge right now.
Write-Host ""
Write-Host "Smoke test du corps (dry-run, rien n'est stoppe) :"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ScriptPath -MinAgeMinutes $MinAgeMinutes
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERREUR] smoke test du sweep en echec (exit $LASTEXITCODE) : verifier le corps avant de compter sur la tache."
    exit 1
}
Write-Host ""
Write-Host "Declencher un passage immediat : Start-ScheduledTask -TaskName '$TaskName'"
exit 0
