<#
.SYNOPSIS
    Rend REELLEMENT invisibles les fenetres des taches planifiees (fin du flash conhost).

.DESCRIPTION
    Probleme : une tache planifiee dont le Principal est `Interactive` et dont l'action est
    `powershell.exe` / `pwsh.exe` / `cmd.exe` cree une fenetre console dans la session de
    l'utilisateur. `-WindowStyle Hidden` NE LA SUPPRIME PAS : PowerShell alloue et affiche
    conhost, PUIS applique le style. D'ou le flash d'une fraction de seconde qui vole le focus
    clavier et ampute la frappe en cours. C'est structurel, pas un reglage rate.

    Correctif : router l'action via `wscript.exe` + un script VBS qui appelle
    `WScript.Shell.Run(cmd, 0, True)`. Le style SW_HIDE est alors passe dans le STARTUPINFO au
    moment du CreateProcess : conhost n'est jamais affiche. wscript.exe etant lui-meme un
    binaire du sous-systeme GUI, il n'alloue aucune console non plus.

    Deux patterns deja presents sur ai-01 prouvent les deux voies possibles :
      - `NanoClaw-Watchdog`   : Principal S4U      -> session 0, aucune fenetre (mais perd
                                                     l'acces aux ressources de session, ex. DriveFS)
      - `SystemBlackbox-*`    : wscript.exe + .vbs -> invisible ET reste en session utilisateur
    Ce script applique la SECONDE voie : les taches Claude ecrivent sur le partage GDrive
    (DriveFS est un systeme de fichiers user-mode monte par session), un passage en session 0
    les casserait.

    Un VBS dedie est genere PAR TACHE, avec la ligne de commande en dur. Aucun argument n'est
    passe a wscript : cela elimine tout risque de mauvais echappement des guillemets a la
    frontiere Task Scheduler -> wscript -> pwsh, qui est le piege classique de cette approche.

    L'action d'origine est sauvegardee en JSON a cote du VBS, ce qui rend -Rollback exact.

    PLAFOND D'EXECUTION (#5176) : le script aligne aussi `ExecutionTimeLimit` de
    `Claude-MetaAudit` sur 120 min quand il la trouve plus basse (le script de la tache se
    borne a 110 min). La valeur d'origine est sauvegardee dans `<tache>.limit.json`, aucun
    autre reglage de la tache ne change. Lane `roo-extensions` seulement.

    COROLLAIRE, et c'est un piege : la ligne de commande etant FIGEE dans le VBS, un chemin qui
    bouge apres le durcissement (migration de depot, repointage de tache) laisse un VBS pointant
    dans le vide ALORS QUE l'action de la tache reste parfaitement coherente. Le chemin perime ne
    vit que DANS le VBS : tout audit au niveau des actions de tache est aveugle par construction.
    Le script audite donc les lanceurs deja durcis a chaque passage, et sort en erreur si une
    tache ACTIVE pointe dans le vide. Une cible perimee sur une tache Desactivee est seulement
    signalee -- une tache legacy remplacee est un cas legitime, pas un defaut.

    SECOND COROLLAIRE (#5215) : le meme VBS fige aussi les chemins passes en ARGUMENT
    (`-ArchiveTo`, `-SharedStatePath`, `-TargetRoot`). Un dossier n'a pas d'extension, donc
    l'audit des cibles ne le lisait pas, et un store OBSOLETE encore monte passait pour sain.
    L'audit compare desormais chaque racine `.shared-state` lue a `$env:ROOSYNC_SHARED_PATH` et
    sort en erreur si une tache ACTIVE ecrit dans un AUTRE store. Variable absente => l'audit
    declare la comparaison NON VERIFIEE, jamais verte. Une racine ecrite sous une forme NON
    ABSOLUE (`%ProgramData%\.shared-state`, `..\store\.shared-state`) ne se lit pas dans un
    texte fige : elle est annoncee NON COMPAREE, jamais sautee. L'existence d'un dossier
    d'argument n'est pas jugee : un script peut creer son dossier de sortie a l'execution.

.PARAMETER DryRun
    N'ecrit rien : affiche le plan (taches concernees, action et limite avant/apres).

.PARAMETER Rollback
    Restaure les actions et limites d'origine depuis les sauvegardes JSON.

.PARAMETER TaskName
    Restreint le traitement aux taches nommees (accepte plusieurs valeurs). Par defaut, toutes
    les taches eligibles hors `\Microsoft\` sont traitees.
    Sous `-File`, une liste `-TaskName A,B,C` ou `'A','B','C'` arrive en UNE seule chaine
    (aucun parsing d'expression) : elle est decoupee et dequotee par la normalisation
    post-param. La forme sans quotes reste la plus sure. Sous
    `-Command "& ... -TaskName 'A','B','C'"`, la forme quotee construit un vrai tableau.

.PARAMETER Lane
    Lane qui execute l'outil : `roo-extensions` (defaut) ou `Maintenance`. Determine
    la garde de propriete (les taches du staging d'une AUTRE lane sont exclues par
    defaut -- `maint-scripts\` vu de roo-extensions, `roo-extensions\` vu de
    Maintenance) ET le repertoire de lanceurs par defaut. Le defaut roo-extensions
    est byte-compatible avec le comportement historique (#4118).

.PARAMETER LauncherDir
    Repertoire des VBS generes et des sauvegardes. Defaut selon -Lane :
    C:\ProgramData\claude-hidden-launchers (roo-extensions) ou
    C:\ProgramData\maint-hidden-launchers (Maintenance).

.EXAMPLE
    powershell.exe -ExecutionPolicy Bypass -File scripts\scheduling\harden-hidden-tasks.ps1 -DryRun
    Affiche ce qui serait modifie, sans rien changer -- et audite les lanceurs deja durcis
    (cibles perimees), ce qui en fait le mode de controle a lancer apres une migration de depot.

.EXAMPLE
    powershell.exe -ExecutionPolicy Bypass -File scripts\scheduling\harden-hidden-tasks.ps1
    Applique. Les taches RunLevel=Highest sont ignorees si la session n'est pas elevee
    (elles sont listees en fin de rapport avec la commande a rejouer en admin).

.NOTES
    Idempotent : une tache deja routee via wscript n'est pas re-routee -- mais son lanceur est
    audite (voir le COROLLAIRE du .DESCRIPTION), car « deja durcie » ne veut pas dire « cible
    encore valide ».
    Codes de sortie : 0 = rien a signaler sur une tache ACTIVE ; 1 = une tache ACTIVE pointe
    dans le vide ou ecrit dans un AUTRE store ; 2 = l'audit n'a pas pu tout comparer (racine
    du siege inconnue, ou store ecrit sous une forme non absolue) -- instrument incomplet,
    pas une trouvaille. Le 1 l'emporte quand les deux s'appliquent.
    Issue : gene de frappe signalee par l'utilisateur (flashes ~51/h mesures sur ai-01).
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Rollback,
    [string[]]$TaskName,
    [ValidateSet('roo-extensions', 'Maintenance')]
    [string]$Lane = 'roo-extensions',
    [string]$LauncherDir
)

$ErrorActionPreference = 'Stop'

# `powershell.exe -File` ne fait AUCUN parsing d'expression sur la ligne de commande :
# `-TaskName 'A','B','C'` y arrive comme UNE seule chaine, QUOTES SIMPLES RESIDUELLES
# comprises (mesure 27/09 po-203 : depuis pwsh 7, -File livre `'A','B','C'` verbatim ;
# seul -Command construit un vrai tableau), et `$_.TaskName -in $TaskName` rend alors
# 0 match SILENCIEUX -- le filtre parait vide sans l'etre. Un tableau a UN element
# portant des virgules est la signature exacte de la forme -File : on decoupe, et on
# trimme les quotes residuelles de chaque morceau. Cout assume : un nom de tache
# contenant une virgule devient inexprimable sous -File -- il l'etait deja.
if ($TaskName -and $TaskName.Count -eq 1 -and $TaskName[0].Contains(',')) {
    $TaskName = @($TaskName[0] -split ',' | ForEach-Object { $_.Trim().Trim("'").Trim('"') } | Where-Object { $_ })
}

# Fonctions pures d'eligibilite (sous-systeme console PE) et de garde de propriete
# (defauts A et B, #4118) -- fichier separe pour etre testables sur objets
# synthetiques en Pester, sans toucher une tache reelle.
. (Join-Path $PSScriptRoot 'harden-hidden-tasks.lib.ps1')

# Repertoire de lanceurs par defaut SUIVANT LA LANE : Maintenance range ses lanceurs
# dans son propre repertoire, hors claude-hidden-launchers\ -- le defaut
# roo-extensions est byte-compatible avec le comportement historique.
if (-not $LauncherDir) { $LauncherDir = $script:LaneLauncherDir[$Lane] }

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

function Test-Elevated {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

$isElevated = Test-Elevated
if (-not (Test-Path $LauncherDir)) {
    if (-not $DryRun) { New-Item -ItemType Directory -Path $LauncherDir -Force | Out-Null }
}

# --- Selection des taches ------------------------------------------------------------------
# Eligible = action qui lance un executable du sous-systeme CONSOLE (champ Subsystem
# du header PE, IMAGE_SUBSYSTEM_WINDOWS_CUI=3) + Principal Interactive -- pas une
# liste de 3 noms : `python.exe`, un chemin quote ou un nom nu (`pwsh`) flashent tout
# autant (defaut A, #4118). Repli sur la liste de noms historique quand le PE est
# illisible ou le chemin non resoluble, AVEC rapport des non-resolus. Un Principal
# S4U ou Password tourne en session 0 : aucune fenetre n'atteint le bureau,
# rien a corriger.

$all = Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' }
if ($TaskName) { $all = $all | Where-Object { $_.TaskName -in $TaskName } }
# Un -TaskName fourni qui ne matche RIEN etait silencieux (« Rien a faire » se lit comme
# un etat propre) : le nombre 0 est publie au lieu d'etre confondu avec l'absence de cible.
if ($TaskName -and -not $all) {
    Write-Warning ("Aucune tache planifiee ne matche TaskName [{0}] -- noms exacts attendus" -f ($TaskName -join ', '))
}

# --- Audit des lanceurs deja durcis ---------------------------------------------------------
# Une tache deja routee via `wscript.exe` est « deja durcie » au sens de la FORME. Mais le VBS
# embarque la ligne de commande FIGEE (cf. header) : si le chemin sous-jacent a bouge depuis le
# durcissement (migration de depot, repointage de tache), le VBS garde l'ancien alors que
# l'action de la tache, elle, reste coherente. Le chemin perime ne vit que DANS le VBS -- tout
# audit au niveau des actions de tache est donc aveugle par construction. On le lit ici.
#
# Les DEUX motifs ci-dessous forment une paire indissociable : le premier choisit le fichier a lire
# (la porte), le second y cherche les cibles. Elargir l'un sans l'autre laisse la porte et sa
# verification aveugles ENSEMBLE -- un garde et son controle qui partagent un motif partagent aussi
# son angle mort. Ecritures acceptees : `C:\`, `C:/` (forme JSON) et UNC ; les trois existent dans
# le parc. Le chemin RELATIF est volontairement refuse : il matcherait le commentaire d'en-tete que
# ce script ecrit lui-meme dans chaque .vbs, et ferait sortir l'audit en erreur sur du sain.
$launcherPattern = '(?i)((?:[A-Za-z]:[/\\]|\\\\)[^"]*\.vbs)'
$targetPattern   = '(?i)((?:[A-Za-z]:[/\\]|/[a-z]/)[^"''\r\n]*?\.(?:ps1|py|js|cjs|bat|cmd|exe))'

# Racine du store RooSync que la flotte utilise MAINTENANT (constat #5215). Le motif des
# cibles ne voit que les chemins termines par une EXTENSION de fichier : un dossier de
# store passe en argument (`-ArchiveTo`, `-SharedStatePath`, `-TargetRoot`) lui echappe,
# et un ancien arbre encore monte passe pour sain. On compare donc les racines
# `.shared-state` lues dans chaque lanceur a celle-ci. Source unique = la variable de
# siege : sans elle l'audit DIT qu'il n'a pas pu comparer (jamais un vert muet).
$currentSharedRoot = $env:ROOSYNC_SHARED_PATH

# Population auditée, publiée comme DENOMINATEUR du rapport. Sans lui, « aucune cible perimee » est
# vrai sur ce qui a ete lu et muet sur ce qui ne l'a pas ete : une omission invisible, qui ne se
# distingue en rien d'un audit exhaustif. Un verdict faux se corrige en changeant le verdict ; une
# omission, seulement en affichant la population sur laquelle le verdict porte.
$wsTasks = @($all | Where-Object {
    Test-AlreadyHardenedAction -Action ($_.Actions | Select-Object -First 1)
})
$launchersRead = 0
# Denominateur de l'audit des chemins d'ARGUMENT (constat #5215) : combien de litteraux
# ABSOLUS de store ont ete compares, si la comparaison a pu se faire, et combien de
# mentions n'ont pas PU l'etre. Publies avec le verdict -- « aucun litteral absolu lu »,
# « racine du siege inconnue » et « N racines comparees » sont trois etats distincts, et
# aucun des deux premiers n'est « conforme ».
$rootsAudited = 0
$rootCheckUnverified = $false
# Mentions de store NON COMPAREES (forme non absolue, cf. Get-SharedStateUnresolvedMention) :
# publiees avec le denominateur, et elles aussi font sortir l'audit en 2 -- « non lu par le
# motif » n'est pas « rien a signaler ».
$unresolvedStoreMentions = @()

$staleLaunchers = @(foreach ($t in $all) {
    $action = $t.Actions | Select-Object -First 1
    if (-not $action -or -not $action.Execute) { continue }
    if (-not (Test-AlreadyHardenedAction -Action $action)) { continue }

    $vbsMatch = [regex]::Match([string]$action.Arguments, $launcherPattern)
    if (-not $vbsMatch.Success) {
        # Ne PAS sortir en silence. Une garde en NEGATION eteint le bruit, mais elle transforme
        # « je n'ai pas su lire » en « rien a signaler » : l'audit annoncerait « aucune cible
        # perimee » pour un lanceur qu'il n'a jamais ouvert -- le faux vert exact que ce mode existe
        # pour supprimer. On ne signale que le cas ou un `.vbs` est bien REFERENCE et reste
        # illisible (ex. chemin a variable d'environnement, forme presente dans le parc) : un hote
        # `wscript.exe` lance aussi du `.js`/`.wsf`, qui ne sont pas des artefacts de ce script et
        # ne doivent pas produire un faux rouge.
        if ([string]$action.Arguments -match '(?i)\.vbs\b') {
            [PSCustomObject]@{ Kind = 'stale-target'; Task = $t.TaskName; State = $t.State; Launcher = [string]$action.Arguments; Target = '(chemin de lanceur illisible)' }
        }
        continue
    }
    $vbsPath = $vbsMatch.Groups[1].Value

    if (-not (Test-Path $vbsPath)) {
        [PSCustomObject]@{ Kind = 'stale-target'; Task = $t.TaskName; State = $t.State; Launcher = $vbsPath; Target = '(lanceur introuvable)' }
        continue
    }

    # Un fichier illisible etait jusqu'ici AVORTANT (`$ErrorActionPreference = 'Stop'`) : un seul
    # `.vbs` sous ACL hostile emportait tout l'audit au lieu du seul element concerne. Signale comme
    # les autres cibles illisibles, et on poursuit -- un audit doit rapporter ce qu'il n'a pas pu
    # lire, pas s'interrompre a la premiere porte fermee.
    try { $vbsText = Get-Content $vbsPath -Raw -ErrorAction Stop }
    catch {
        [PSCustomObject]@{ Kind = 'stale-target'; Task = $t.TaskName; State = $t.State; Launcher = $vbsPath; Target = ('(fichier illisible : {0})' -f $_.Exception.Message) }
        continue
    }
    $launchersRead++

    # Chemins d'ARGUMENT (constat #5215) : un lanceur durci fige sa ligne de commande
    # entiere dans le .vbs, arguments compris. Un dossier de store passe en argument n'a
    # pas d'extension, donc le motif des cibles ne le lisait pas -- et un ancien arbre
    # encore monte passait pour sain. On compare chaque racine `.shared-state` lue a la
    # racine du siege. L'existence d'un dossier n'est PAS jugee : un script cree
    # legitimement son dossier de sortie a l'execution (raisonnement en tete du .lib).
    $rootAudit = Get-SharedStateRootDrift -Text $vbsText -CurrentRoot $currentSharedRoot
    if ($rootAudit.Roots.Count -gt 0) { $rootsAudited++ }
    if (-not $rootAudit.Checked -and $rootAudit.Roots.Count -gt 0) { $rootCheckUnverified = $true }
    foreach ($foreignRoot in $rootAudit.Foreign) {
        [PSCustomObject]@{ Kind = 'root-drift'; Task = $t.TaskName; State = $t.State; Launcher = $vbsPath; Target = $foreignRoot }
    }
    # Une mention NON ABSOLUE n'a pas de racine a comparer, que celle du siege soit connue
    # ou non : la comparaison est incomplete dans les deux cas, et l'audit le dit (sortie 2).
    foreach ($unresolvedMention in $rootAudit.Unresolved) {
        $unresolvedStoreMentions += [PSCustomObject]@{ Task = $t.TaskName; State = $t.State; Launcher = $vbsPath; Mention = $unresolvedMention }
    }
    if ($rootAudit.Unresolved.Count -gt 0) { $rootCheckUnverified = $true }

    foreach ($m in [regex]::Matches($vbsText, $targetPattern)) {
        $target = $m.Groups[1].Value.Trim()
        if (-not (Test-Path $target)) {
            [PSCustomObject]@{ Kind = 'stale-target'; Task = $t.TaskName; State = $t.State; Launcher = $vbsPath; Target = $target }
        }
    }
})
# Une tache Desactivee a legitimement un lanceur perime (tache legacy remplacee) : informatif.
# Une tache ACTIVE dont le lanceur pointe dans le vide echoue en silence -- c'est le defaut.
# `$_ -and` est indispensable : `$null | Where-Object { $_.State -ne 'Disabled' }` laisse passer
# le $null, parce que `$null -ne 'Disabled'` est VRAI -- le script sortirait 1 sur une machine
# pourtant propre.
$staleActive = @($staleLaunchers | Where-Object { $_ -and $_.State -ne 'Disabled' })

function Write-LauncherAudit {
    param($Findings, [int]$Examined, [int]$Read, [int]$RootsAudited = 0,
          [bool]$RootUnverified = $false, [string]$CurrentRoot, [object[]]$Unresolved = @())
    # Le DENOMINATEUR est publie avec le verdict, et pas seulement les trouvailles : c'est lui qui
    # rend le silence visible s'il revient. Un silence DECLARE et hors perimetre (hote wscript sur
    # `.js`/`.wsf`) n'est pas un defaut ; c'est l'omission non comptee qui en est un.
    #
    # Meme regle pour les chemins d'argument (constat #5215) : « aucun litteral absolu de
    # racine lu », « racine du siege inconnue », « N racines comparees » et « N mention(s)
    # non absolue(s) » sont quatre etats distincts ; seul « N racines comparees » est une
    # comparaison complete.
    $unread = $Examined - $Read
    Write-Host ("Lanceurs durcis : {0} tache(s) wscript examinee(s), {1} lanceur(s) lu(s){2}." -f `
        $Examined, $Read, $(if ($unread -gt 0) { ", $unread NON LU(S)" } else { '' })) -ForegroundColor $(if ($unread -gt 0) { 'Red' } else { 'DarkGray' })
    if ($RootsAudited -gt 0) {
        if ($RootUnverified) {
            Write-Host ("  Chemins d'argument : NON VERIFIES -- racine du siege inconnue (ROOSYNC_SHARED_PATH absente), {0} litteral(aux) absolu(s) de store lu(s) sans comparaison possible." -f $RootsAudited) -ForegroundColor Red
        } else {
            # Racine du siege MASQUEE (nom de feuille + empreinte) : un audit vert recopie
            # sur un dashboard n'a pas a emporter l'identifiant de l'arbre (revue 08/12).
            Write-Host ("  Chemins d'argument : {0} lanceur(s) portant un LITTERAL ABSOLU de racine .shared-state, comparee(s) a {1}." -f $RootsAudited, (Get-MaskedRootLabel -Path $CurrentRoot)) -ForegroundColor DarkGray
        }
    } else {
        Write-Host "  Chemins d'argument : aucun LITTERAL ABSOLU de racine de store dans les lanceurs lus (rien a comparer)." -ForegroundColor DarkGray
    }
    if (@($Unresolved).Count -gt 0) {
        Write-Host ("  Chemins d'argument : {0} mention(s) de store NON COMPAREE(S) -- forme non absolue, la racine ne se lit pas dans un lanceur fige :" -f @($Unresolved).Count) -ForegroundColor Red
        foreach ($u in $Unresolved) {
            $color = if ($u.State -eq 'Disabled') { 'DarkGray' } else { 'Red' }
            Write-Host ("         [{0}] {1} : {2}" -f $u.State, $u.Task, $u.Mention) -ForegroundColor $color
        }
    }
    # Ce que le motif ne lit PAS, dit avec le denominateur : le marqueur sans dossier parent,
    # indistinguable de la prose d'un commentaire. Le dire une fois par rapport.
    Write-Host "  (Non lu par ce motif : le marqueur `.shared-state` sans dossier parent -- ni lecteur, ni UNC, ni repertoire au-dessus.)" -ForegroundColor DarkGray
    $incomplete = ($RootUnverified -or @($Unresolved).Count -gt 0)
    if (-not $Findings) {
        if ($incomplete) {
            Write-Host "  Aucune cible perimee parmi les lanceurs lus -- comparaison des racines de store INCOMPLETEE (voir plus haut)." -ForegroundColor Yellow
        } else {
            Write-Host "  Aucune cible perimee ni racine de store etrangere parmi les lanceurs lus." -ForegroundColor Green
        }
        return
    }
    Write-Host ""
    Write-Host "=== Lanceurs durcis : cibles perimees / racines etrangeres ===" -ForegroundColor Yellow
    foreach ($f in $Findings) {
        $color = if ($f.State -eq 'Disabled') { 'DarkGray' } else { 'Red' }
        Write-Host ("  [{0}] {1}" -f $f.State, $f.Task) -ForegroundColor $color
        Write-Host ("         lanceur : {0}" -f $f.Launcher) -ForegroundColor DarkGray
        if ($f.Kind -eq 'root-drift') {
            # Pas de Test-Path ici : la derive se juge sur l'IDENTITE de la racine, pas sur
            # son existence -- l'ancien arbre encore monte est justement le cas mesure.
            Write-Host ("         racine  : {0}  (derive : autre store que la racine du siege)" -f $f.Target) -ForegroundColor $color
            continue
        }
        # Le suffixe ne vaut que pour une CIBLE reelle : les cas « lanceur introuvable » et
        # « chemin illisible » portent deja leur propre texte.
        $suffix = if ($f.Target -match '^(?:[A-Za-z]:|\\\\|/)') { '  (introuvable)' } else { '' }
        Write-Host ("         cible   : {0}{1}" -f $f.Target, $suffix) -ForegroundColor $color
    }
    if ($Findings | Where-Object { $_.State -ne 'Disabled' }) {
        Write-Host ""
        if ($Findings | Where-Object { $_.Kind -eq 'root-drift' -and $_.State -ne 'Disabled' }) {
            Write-Host "  Une tache ACTIVE dont l'argument designe un AUTRE store RooSync ecrit hors de la vue de la flotte." -ForegroundColor Red
        }
        if ($Findings | Where-Object { $_.Kind -ne 'root-drift' -and $_.State -ne 'Disabled' }) {
            Write-Host "  Une tache ACTIVE dont le lanceur pointe dans le vide echoue en silence." -ForegroundColor Red
        }
        Write-Host "  Reparer : re-pointer l'argument ou la cible (Set-ScheduledTask), ou re-hardener (-Rollback puis APPLY)." -ForegroundColor Yellow
    }
    if (@($Unresolved | Where-Object { $_.State -ne 'Disabled' }).Count -gt 0) {
        Write-Host ""
        Write-Host "  Une tache ACTIVE porte un store ecrit sous une forme que l'audit ne sait pas comparer : la verifier a la main." -ForegroundColor Yellow
    }
}

# Taches ecartees par la garde de propriete (cf. la boucle) -- rapportees, jamais silencieuses.
$skippedForeign = @()
# Taches a chemin d'executable NON RESOLU (PE illisible ou chemin introuvable) --
# raporttees elles aussi, jamais sautees en silence (defaut A, #4118).
$unresolved = @()

$plan = foreach ($t in $all) {
    $action = $t.Actions | Select-Object -First 1
    if (-not $action -or -not $action.Execute) { continue }

    $backupPath = Join-Path $LauncherDir ("{0}.orig.json" -f ($t.TaskName -replace '[\\/:*?"<>|]', '_'))

    if ($Rollback) {
        if (Test-Path $backupPath) {
            [PSCustomObject]@{ Task = $t; Action = $action; Backup = $backupPath; Reason = 'rollback' }
        }
        continue
    }

    # Garde de PROPRIETE + eligibilite console, deleguees aux fonctions pures du .lib
    # (defauts A et B, #4118). L'ORDRE est voulu : deja-durcie AVANT propriete (une
    # tache durcie ne doit jamais apparaitre dans « Exclues » -- symptome B2 mesure
    # sur ai-01 : SystemBlackbox-* listees exclues alors que deja routees wscript),
    # propriete suivant LA LANE QUI EXECUTE l'outil (`maint-scripts\` est le staging
    # DE Maintenance sous -Lane Maintenance ; les TROIS champs Execute/Arguments/
    # WorkingDirectory sont testes, mesure 17/09 -- un seul champ rendrait la garde
    # dependante de la forme de la tache voisine), puis sous-systeme console, puis
    # Principal Interactive. `-TaskName <nom>` reste l'opt-in explicite qui
    # contourne la garde.
    $decision = Get-HardenDecision -Task $t -Lane $Lane -TaskNameFilter $TaskName

    if ($decision.Decision -eq 'hardened')        { continue }          # deja durcie
    if ($decision.Decision -eq 'foreign')         { $skippedForeign += $t.TaskName; continue }
    if ($decision.Decision -eq 'no-console') {
        if ($decision.Unresolved) { $unresolved += $t.TaskName }
        continue                                                        # pas de console -> pas de flash
    }
    if ($decision.Decision -eq 'non-interactive') { continue }          # session 0 -> invisible deja

    if ($decision.Unresolved) { $unresolved += $t.TaskName }

    [PSCustomObject]@{ Task = $t; Action = $action; Backup = $backupPath; Reason = 'harden' }
}

# Plafond d'execution (#5176) : plan SEPARE du durcissement, car une tache deja durcie sort
# de $plan alors que sa limite peut rester sous la borne de son script.
$limitPlan = @(if ($Lane -eq 'roo-extensions') {
    foreach ($t in $all) {
        $limitBackup = Join-Path $LauncherDir ("{0}.limit.json" -f ($t.TaskName -replace '[\\/:*?"<>|]', '_'))
        if ($Rollback) {
            if (Test-Path $limitBackup) {
                $orig = Get-Content $limitBackup -Raw | ConvertFrom-Json
                [PSCustomObject]@{ Task = $t; Backup = $limitBackup; Before = $t.Settings.ExecutionTimeLimit; After = $orig.ExecutionTimeLimit }
            }
            continue
        }
        $raise = Get-TimeLimitRaise -TaskName $t.TaskName -CurrentLimit $t.Settings.ExecutionTimeLimit
        if ($raise) { [PSCustomObject]@{ Task = $t; Backup = $limitBackup; Before = $raise.Before; After = $raise.After } }
    }
})

if ($skippedForeign.Count -gt 0) {
    Write-Host ("Exclues (deployeur d'une autre lane, {0}) : {1}" -f ($script:LaneForeignMarkers[$Lane] -join '" ou '), ($skippedForeign -join ', ')) -ForegroundColor DarkGray
    Write-Host "  Pour les durcir volontairement : relancer avec -TaskName <nom>" -ForegroundColor DarkGray
}

if ($unresolved.Count -gt 0) {
    Write-Host ("Chemins d'executable non resolus (eligibilite jugee sur la liste de noms) : {0}" -f ($unresolved -join ', ')) -ForegroundColor DarkYellow
    Write-Host "  Sous-systeme PE illisible ou chemin introuvable : verifier ces taches a la main." -ForegroundColor DarkGray
}

if (-not $plan -and -not $limitPlan) {
    Write-Host "Rien a faire : aucune tache eligible." -ForegroundColor Green
    Write-LauncherAudit -Findings $staleLaunchers -Examined $wsTasks.Count -Read $launchersRead `
        -RootsAudited $rootsAudited -RootUnverified $rootCheckUnverified -CurrentRoot $currentSharedRoot `
        -Unresolved $unresolvedStoreMentions
    # 1 = une trouvaille sur une tache ACTIVE ; 2 = comparaison incomplete (instrument), et 1
    # l'emporte quand les deux s'appliquent.
    if ($staleActive.Count -gt 0) { exit 1 }
    if ($rootCheckUnverified) { exit 2 }
    return
}

# --- Application ---------------------------------------------------------------------------
$done = @(); $needElevation = @(); $failed = @()

foreach ($item in $plan) {
    $t = $item.Task
    $a = $item.Action
    $needsAdmin = ($t.Principal.RunLevel -eq 'Highest')

    if ($needsAdmin -and -not $isElevated) {
        $needElevation += $t.TaskName
        continue
    }

    if ($Rollback) {
        $orig = Get-Content $item.Backup -Raw | ConvertFrom-Json
        # Splat : -WorkingDirectory omis quand null/vide (equivalent du ternaire PS7,
        # inexistant en PS 5.1 — le fichier doit rester parsable par les deux moteurs).
        $actionSplat = @{ Execute = $orig.Execute; Argument = $orig.Arguments }
        if (-not [string]::IsNullOrWhiteSpace($orig.WorkingDirectory)) {
            $actionSplat.WorkingDirectory = $orig.WorkingDirectory
        }
        $newAction = New-ScheduledTaskAction @actionSplat
        if ($DryRun) {
            Write-Host ("[DRY] rollback {0} -> {1} {2}" -f $t.TaskName, $orig.Execute, $orig.Arguments)
        } else {
            Set-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Action $newAction | Out-Null
            Remove-Item $item.Backup -Force
            $done += $t.TaskName
        }
        continue
    }

    $safeName = $t.TaskName -replace '[\\/:*?"<>|]', '_'
    $vbsPath  = Join-Path $LauncherDir ("{0}.vbs" -f $safeName)

    # VBS auto-suffisant : la commande est en dur, wscript ne recoit aucun argument.
    # Construction (Execute systematiquement quote, guillemets doubles pour la syntaxe
    # litterale VBScript) et garde de propagation d'echec : New-HardenLauncherVbs dans
    # le .lib, executee reellement dans harden-hidden-tasks.Tests.ps1 (incident vllm
    # 26/10 : lanceurs muets avec LastTaskResult=0 sur cible perimee).
    $vbs = New-HardenLauncherVbs -TaskName $t.TaskName -Execute $a.Execute -Arguments $a.Arguments

    if ($DryRun) {
        Write-Host ("[DRY] {0}" -f $t.TaskName) -ForegroundColor Cyan
        Write-Host ("       avant : {0} {1}" -f $a.Execute, $a.Arguments) -ForegroundColor DarkGray
        Write-Host ("       apres : wscript.exe //B //Nologo `"{0}`"" -f $vbsPath) -ForegroundColor DarkGray
        continue
    }

    try {
        # Sauvegarde AVANT modification (rollback exact).
        if (-not (Test-Path $item.Backup)) {
            $backupJson = @{ Execute = $a.Execute; Arguments = $a.Arguments; WorkingDirectory = $a.WorkingDirectory } |
                ConvertTo-Json
            Write-Utf8NoBom -Path $item.Backup -Content $backupJson
        }
        Write-Utf8NoBom -Path $vbsPath -Content $vbs

        $newAction = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('//B //Nologo "{0}"' -f $vbsPath)
        Set-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Action $newAction | Out-Null
        $done += $t.TaskName
    } catch {
        # `RunLevel=Highest` n'est PAS le seul verrou : une tache `Limited` creee par un
        # processus eleve porte une ACL qui refuse l'ecriture a l'utilisateur courant
        # (constate sur ai-01 : Verify-Qdrant-Mount, Postgres-Dump-Daily...). Le seul test
        # fiable est la tentative elle-meme -- on classe donc a posteriori.
        if ($_.Exception.Message -match 'Acc.s refus|Access is denied|UnauthorizedAccess') {
            $needElevation += $t.TaskName
        } else {
            $failed += ("{0} : {1}" -f $t.TaskName, $_.Exception.Message)
        }
    }
}

foreach ($item in $limitPlan) {
    $t = $item.Task
    if ($t.Principal.RunLevel -eq 'Highest' -and -not $isElevated) {
        $needElevation += $t.TaskName
        continue
    }
    if ($DryRun) {
        Write-Host ("[DRY] {0} (limite d'execution)" -f $t.TaskName) -ForegroundColor Cyan
        Write-Host ("       avant : ExecutionTimeLimit {0}" -f $item.Before) -ForegroundColor DarkGray
        Write-Host ("       apres : ExecutionTimeLimit {0}" -f $item.After) -ForegroundColor DarkGray
        continue
    }
    try {
        if (-not $Rollback -and -not (Test-Path $item.Backup)) {
            Write-Utf8NoBom -Path $item.Backup -Content (@{ ExecutionTimeLimit = $item.Before } | ConvertTo-Json)
        }
        # Seul ExecutionTimeLimit change : l'objet Settings lu sur la tache est rendu tel quel.
        $settings = $t.Settings
        $settings.ExecutionTimeLimit = $item.After
        Set-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Settings $settings | Out-Null
        if ($Rollback) { Remove-Item $item.Backup -Force }
        $done += ("{0} (ExecutionTimeLimit {1} -> {2})" -f $t.TaskName, $item.Before, $item.After)
    } catch {
        if ($_.Exception.Message -match 'Acc.s refus|Access is denied|UnauthorizedAccess') {
            $needElevation += $t.TaskName
        } else {
            $failed += ("{0} : {1}" -f $t.TaskName, $_.Exception.Message)
        }
    }
}

# --- Rapport -------------------------------------------------------------------------------
Write-Host ""
Write-Host "=== harden-hidden-tasks ===" -ForegroundColor Cyan
Write-Host ("Machine    : {0}" -f $env:COMPUTERNAME)
Write-Host ("Mode       : {0}" -f $(if ($Rollback) { 'ROLLBACK' } elseif ($DryRun) { 'DRY-RUN' } else { 'APPLY' }))
Write-Host ("Elevation  : {0}" -f $(if ($isElevated) { 'oui' } else { 'non' }))
Write-Host ("Traitees   : {0}" -f $done.Count)
if ($done)   { $done | ForEach-Object { Write-Host ("  OK   {0}" -f $_) -ForegroundColor Green } }
if ($failed) { $failed | ForEach-Object { Write-Host ("  FAIL {0}" -f $_) -ForegroundColor Red } }

if ($needElevation) {
    Write-Host ""
    Write-Host "Taches RunLevel=Highest -- necessitent une session elevee :" -ForegroundColor Yellow
    $needElevation | Select-Object -Unique | ForEach-Object { Write-Host ("  - {0}" -f $_) -ForegroundColor Yellow }
    Write-Host ""
    Write-Host "  Rejouer dans un terminal ADMIN :" -ForegroundColor Yellow
    Write-Host ("  powershell.exe -ExecutionPolicy Bypass -File `"{0}`"" -f $PSCommandPath) -ForegroundColor Yellow
}

Write-LauncherAudit -Findings $staleLaunchers -Examined $wsTasks.Count -Read $launchersRead `
    -RootsAudited $rootsAudited -RootUnverified $rootCheckUnverified -CurrentRoot $currentSharedRoot `
    -Unresolved $unresolvedStoreMentions

if ($failed -or $staleActive.Count -gt 0) { exit 1 }
if ($rootCheckUnverified) { exit 2 }
