# Installation de la veille de purge MSAL - issue #1422, point 3.
#
# Objectif : « le faire partir seul quand la derniere fenetre de VS Code se ferme ».
# Une tache planifiee SANS elevation, dans le contexte de l'utilisateur courant, sonde
# toutes les minutes ; le lanceur refuse d'ecrire tant qu'un processus VS Code vit, et
# se retire lui-meme une fois la purge faite (ou au plafond).
#
#   .\install-msal-purge-watch.ps1 -DryRun      -> construit et affiche la tache, N'ECRIT RIEN
#   .\install-msal-purge-watch.ps1 -Install     -> enregistre la tache
#   .\install-msal-purge-watch.ps1 -Uninstall   -> retire la tache
#
# Discipline UAC (regle flotte) : -DryRun d'abord, sortie postee ; la tache peut etre
# creee par un utilisateur standard, mais si l'enregistrement est refuse, le message le
# dit — ne pas relancer en eleve sans avoir poste le refus.
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Install,
    [switch]$Uninstall,
    [string]$TaskName = 'MsalPurgeWatch',
    [int]$MaxMinutes = 480,
    # Surcharge pour les tests (et seulement eux) : le defaut vient de la table de
    # harden-hidden-tasks, que l'audit d'orphelins de ce depot reconnait.
    [string]$LauncherDir = '',
    [string]$ScriptPath = ''
)

$ErrorActionPreference = 'Stop'

# #5976: the default of -ScriptPath is resolved HERE, not in the parameter block.
# A script that carries [CmdletBinding()] is an ADVANCED script: under Windows
# PowerShell 5.1 its parameters are bound BEFORE the script scope exists, so
# $PSScriptRoot is empty in a default value (measured 30/12 : Join-Path
# refused the empty string, exit 1 -- marshall-scripts-pester red). PowerShell 7
# binds later and was never affected.
if (-not $ScriptPath) { $ScriptPath = Join-Path $PSScriptRoot 'purge-msal.ps1' }

if (@($DryRun, $Install, $Uninstall | Where-Object { $_ }).Count -ne 1) {
    Write-Host "usage: install-msal-purge-watch.ps1 -DryRun | -Install | -Uninstall"
    exit 2
}

# Dossier et nom du lanceur .vbs : la MEME table que harden-hidden-tasks, pour que
# l'audit d'orphelins de ce script reconnaisse le fichier au lieu de le signaler.
# Dot-source AU NIVEAU SCRIPT (pas dans une fonction) : les fonctions du lib doivent
# vivre dans le scope du script, sinon elles meurent avec l'appel qui les a chargees.
$libPath = Join-Path (Join-Path $PSScriptRoot '..\scheduling') 'harden-hidden-tasks.lib.ps1'
$libLoaded = Test-Path $libPath
if ($libLoaded) { . $libPath }
$launcherDirPath = if ($LauncherDir) { $LauncherDir }
                    elseif ($libLoaded) { $script:LaneLauncherDir['roo-extensions'] }
                    else { $null }
function Get-LauncherPath([string]$Name) {
    if (-not $launcherDirPath) { return $null }
    return Join-Path $launcherDirPath ('{0}.vbs' -f ($Name -replace '[\\/:*?"<>|]', '_'))
}

if ($Uninstall) {
    $vbsPath = Get-LauncherPath $TaskName
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $existing) {
        Write-Host "[INFO] tache '$TaskName' absente : rien a retirer"
    } else {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[OK] tache '$TaskName' retiree"
    }
    # Le lanceur suit la tache, meme si la tache avait deja disparu (purge ou
    # -SelfUnregisterTask) : sans ce retrait, le dossier des lanceurs accumule des
    # orphelins a chaque (des)installation.
    if ($vbsPath -and (Test-Path $vbsPath)) {
        Remove-Item -LiteralPath $vbsPath -Force
        Write-Host "[OK] lanceur retire : $vbsPath"
    }
    exit 0
}

if (-not (Test-Path $ScriptPath)) { Write-Host "[ERREUR] lanceur introuvable : $ScriptPath"; exit 1 }

# Pas de -WindowStyle Hidden : il est applique APRES que PowerShell ait alloue et
# montre sa console -- c'est precisement le flash. Voir le routage wscript plus bas.
$argLine = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Watch -SelfUnregisterTask "{1}" -MaxMinutes {2}' -f $ScriptPath, $TaskName, $MaxMinutes

# Chaque construction est nommee : un echec sur un runner CI doit dire LAQUELLE, pas
# rendre un exit 1 muet (mesure : marshall-scripts-pester ne voyait que le code).
function New-Step([string]$what, [scriptblock]$build) {
    try { & $build } catch {
        Write-Host "[ERREUR] $what : $($_.Exception.Message)"
        exit 1
    }
}

# Routage par wscript + .vbs, plus jamais powershell.exe direct (campagne anti-flash
# du 03/12, choix (a) de po-2026:Maintenance) :
#   wscript -> WScript.Shell.Run(cmd, 0, True) passe SW_HIDE dans le STARTUPINFO du
#   CreateProcess, donc conhost n'est JAMAIS cree ; a l'inverse -WindowStyle Hidden
#   n'agit qu'apres l'allocation de la console, qui clignote ~100 ms.
# Le contenu du .vbs vient de l'helper deja teste de ce depot : il porte la garde de
# propagation d'echec (un Run qui echoue remonte Err.Number en LastTaskResult au lieu
# d'un succes fantome). Fail-closed : sans l'helper, on n'enregistre RIEN -- un repli
# silencieux sur powershell.exe direct restaurerait le flash qu'on retire.
$vbsPath = Get-LauncherPath $TaskName
if (-not $vbsPath -or -not $libLoaded) { Write-Host "[ERREUR] helper de lanceur introuvable : $libPath"; exit 1 }

$vbs = New-Step 'New-HardenLauncherVbs' {
    New-HardenLauncherVbs -TaskName $TaskName -Execute 'powershell.exe' -Arguments $argLine
}
$action = New-Step 'New-ScheduledTaskAction' {
    New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "{0}"' -f $vbsPath)
}

# Sonde toutes les minutes pendant la fenetre declaree ; sous -Watch, le lanceur
# boucle toutes les 20 s et c'est ExecutionTimeLimit (2 min) qui borne chaque
# instance, donc le cout reste negligeable tant que l'utilisateur travaille.
$start = (Get-Date).AddMinutes(1)
$trigger = New-Step 'New-ScheduledTaskTrigger' {
    New-ScheduledTaskTrigger -Once -At $start `
        -RepetitionInterval (New-TimeSpan -Minutes 1) `
        -RepetitionDuration (New-TimeSpan -Minutes $MaxMinutes)
}

$settings = New-Step 'New-ScheduledTaskSettingsSet' {
    New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
}

if ($DryRun) {
    Write-Host "[DRY-RUN] tache construite, RIEN enregistre."
    Write-Host "  TaskName    : $TaskName"
    Write-Host "  Execute     : wscript.exe"
    Write-Host "  Argument    : $($action.Arguments)"
    Write-Host "  Lanceur     : $vbsPath ($($vbs.Length) car., NON ecrit en dry-run)"
    Write-Host "  Commande    : $argLine"
    Write-Host "  Trigger     : once at $($start.ToString('yyyy-MM-dd HH:mm:ss')), repeat 1 min for $MaxMinutes min"
    Write-Host "  Settings    : battery-ok, catch-up, 1 instance, limite 2 min par sonde"
    Write-Host "  Log         : $(Join-Path $env:USERPROFILE '.roo-state-manager\msal-purge\watch.log')"
    Write-Host "  Effet       : aucune ecriture tant qu'un processus Code vit ; purge une seule fois ensuite."
    exit 0
}

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) { Write-Host "[INFO] tache '$TaskName' deja presente : remplacement (-Force)" }

# Launcher ecrit AVANT l'enregistrement : la tache pointe dessus, un ordre inverse
# laisserait une tache qui a un Run vers un fichier absent entre les deux gestes.
$launcherDir = Split-Path $vbsPath -Parent
if (-not (Test-Path $launcherDir)) { New-Item -ItemType Directory -Path $launcherDir -Force | Out-Null }
# UTF-8 sans BOM : wscript lit l'ASCII pur du gabarit, mais un BOM en tete ferait
# echouer la premiere ligne du script sur certaines versions de cscript/wscript.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($vbsPath, $vbs, $utf8NoBom)

try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Description 'Purge MSAL du jeton mort (#1422) a la fermeture de VS Code' `
        -Force -ErrorAction Stop | Out-Null
} catch {
    Write-Host "[REFUS] enregistrement impossible : $($_.Exception.Message)"
    Write-Host "        (ne pas relancer en eleve sans avoir poste ce refus)"
    # Pas de lanceur orphelin derriere un enregistrement refuse.
    if (Test-Path $vbsPath) { Remove-Item -LiteralPath $vbsPath -Force }
    exit 1
}

# ASCII volontairement : ce fichier est lu par powershell.exe ; sans BOM, un tiret
# cadratin UTF-8 se decode 0x94 = guillemet courbe et FERME la chaine (ParserError
# mesure sur marshall-scripts-pester). Ne pas reintroduire d'em-dash en chaine.
$t = Get-ScheduledTask -TaskName $TaskName
Write-Host "[OK] tache '$TaskName' enregistree - State=$($t.State), prochaine sonde $($start.ToString('HH:mm'))"
Write-Host "[OK] lanceur ecrit : $vbsPath (wscript, aucune console)"
exit 0