<#
.SYNOPSIS
    Fonctions pures d'eligibilite de harden-hidden-tasks.ps1 (defauts A et B, issue #4118).

.DESCRIPTION
    Extraites du script principal pour etre testables sur des objets d'action
    SYNTHETIQUES (Pester, aucune tache reelle touchee) -- cf. l'acceptation de #4118.

    Defaut A : l'eligibilite etait une comparaison de 3 noms (`powershell.exe`,
    `pwsh.exe`, `cmd.exe`) sur le leaf brut du champ Execute. Trois ratages mesures :
    nom nu sans extension (`pwsh`), chemin quote (leaf termine par `"`), programme
    console hors liste (`python.exe`, `bash.exe`). L'eligibilite veritable est
    « l'action lance un executable du sous-systeme console » (IMAGE_SUBSYSTEM_WINDOWS_CUI
    = 3 du header PE). Chemin non resoluble -> repli sur la liste de noms APRES
    normalisation, et la tache est RAPPORTEE non resolue, jamais sautee en silence.

    Defaut B : la garde de propriete lisait le chemin (`maint-scripts\` = « d'une autre
    lane ») alors que le « proprietaire » depends de la lane qui EXECUTE l'outil :
    sous -Lane Maintenance, `maint-scripts\` est le staging DE Maintenance et les
    taches pointant dans `roo-extensions\` sont les etrangeres.

    PS 5.1 compatible : pas de ternaire, pas d'operateur ?. ; ASCII uniquement
    (le fichier est aussi dot-source par Windows PowerShell 5.1).
#>

# Repli quand le sous-systeme PE ne peut pas etre lu : la liste historique des trois
# hotes console, comparee au leaf NORMALISE puis ramene a son NOM DE BASE. Le nom nu
# sans extension (`pwsh`) est un des trois ratages mesures de #4118 ; compare a une
# liste de noms suffixes `.exe`, il ne correspondait JAMAIS tant que le binaire n'est
# pas installe -- d'ou une suite verte en CI (pwsh present sur le runner) et rouge sur
# un poste de la flotte ou pwsh est absent. `pwsh` et `pwsh.exe` designent le meme
# hote : ils tombent desormais dans le meme seau.
$script:ConsoleHostFallback = @('powershell', 'pwsh', 'cmd')

# Marqueurs de chemin par lane : ce qui est « le staging d'UNE AUTRE lane » vu de -Lane.
# roo-extensions (defaut) exclut maint-scripts\ ; Maintenance exclut roo-extensions\.
$script:LaneForeignMarkers = @{
    'roo-extensions' = @('maint-scripts\')
    'Maintenance'    = @('roo-extensions\')
}

# Repertoire de lanceurs par defaut, par lane.
$script:LaneLauncherDir = @{
    'roo-extensions' = 'C:\ProgramData\claude-hidden-launchers'
    'Maintenance'    = 'C:\ProgramData\maint-hidden-launchers'
}

function Get-NormalizedExecutePath {
    # Execute brut -> forme exploitable : trim espaces ET guillemets d'extremite,
    # puis expansion des variables d'environnement (%SystemRoot%...). Retourne $null
    # si rien d'exploitable subsiste.
    param([string]$Execute)
    if ([string]::IsNullOrWhiteSpace($Execute)) { return $null }
    $s = $Execute.Trim().Trim('"').Trim("'").Trim()
    if (-not $s) { return $null }
    return [System.Environment]::ExpandEnvironmentVariables($s)
}

function Get-NormalizedLeaf {
    # Leaf du chemin NORMALISE (le leaf brut d'un chemin quote se termine par '"' :
    # `Split-Path '"C:\x\python.exe"' -Leaf` rend 'python.exe"' -- ratre par -notin).
    param([string]$Execute)
    $norm = Get-NormalizedExecutePath -Execute $Execute
    if (-not $norm) { return $null }
    return Split-Path $norm -Leaf
}

function Resolve-ExecutePath {
    # Chemin complet de l'executable, ou $null si non resoluble.
    # Absolu -> tel quel (l'existence est jugee par l'appelant via Test-Path, pour
    # distinguer « resolu mais absent » sans lever ici). Nom nu -> PATH via
    # Get-Command -CommandType Application, avec .exe par defaut si sans extension.
    param([string]$Execute)
    $norm = Get-NormalizedExecutePath -Execute $Execute
    if (-not $norm) { return $null }
    # Un caractere illegal dans un chemin (guillemet interne d'une tache citee,
    # forme du defaut C : tete quote + args dans Execute) fait LEVER IsPathRooted
    # comme HasExtension : une entree non resoluble doit rendre $null, pas tuer
    # l'appelant (Get-Command echouerait de toute facon sur cette forme).
    if ($norm.IndexOfAny([System.IO.Path]::GetInvalidPathChars()) -ge 0) { return $null }
    # Chemin absolu Windows (lettre de lecteur) : IsPathRooted ne le reconnait PAS
    # sous un hote POSIX alors que la cible de l'outil EST Windows -- les lanceurs
    # generes visent des chemins Windows quel que soit l'hote qui les genere (CI
    # ubuntu comprise). L'existence reste jugee par l'appelant (Test-Path/TestPath).
    if ($norm -match '^[A-Za-z]:[\\/]') { return $norm }
    if ([System.IO.Path]::IsPathRooted($norm)) { return $norm }
    $cmd = Get-Command $norm -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($cmd) { return $cmd.Source }
    if (-not [System.IO.Path]::HasExtension($norm)) {
        $cmd = Get-Command ($norm + '.exe') -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

function Get-VbsRunCommand {
    # Defaut C (harden-hidden-tasks.ps1, mesure ai-01 26-27/10, lanes vllm/Maintenance) :
    # une tache creee par `schtasks /tr "<commande>"` non quote stocke TOUTE la ligne
    # dans le champ Execute. L'ancien assemblage '"{0}" {1}' -f $Execute, $Arguments
    # fabriquait alors un token unique de bout en bout :
    #     "C:\Program Files\PowerShell\7\pwsh.exe -NoProfile -File D:\x.ps1"
    # CreateProcess (appele par WScript.Shell.Run) prenait la ligne ENTIERE pour le
    # chemin de l'executable -> 0x80070002, tache morte (la garde de propagation la
    # rend desormais VISIBLE : LastTaskResult non nul au lieu d'un succes fantome).
    # L'executable doit etre quote SEUL, les arguments restent hors des guillemets.
    #
    # Regles, dans l'ordre :
    #   1. Execute resout (chemin absolu existant, ou nom nu trouve dans le PATH)
    #        -> '"<chemin resolu>" <arguments>'
    #   2. Execute commence par un guillemet (deja quote par l'auteur de la tache)
    #        -> verbatim + arguments
    #   3. un PREFIXE d'Execute resout (chemin a espaces stocke AVEC ses args) :
    #        on ecarte les premiers mots un a un (plus court prefixe resolu d'abord,
    #        la meme strategie que CreateProcess) jusqu'a un candidat existant
    #        -> '"<prefixe resolu>" <reste d'Execute> <arguments>'
    #   4. rien ne resout
    #        -> Execute + arguments TEL QUEL, sans guillemet ajoute : semantique
    #           d'avant durcissement (CreateProcess essaie les prefixes), et
    #           l'echec eventuel est desormais VISIBLE car le lanceur propage
    #           Err.Number (voir le gabarit VBS du script principal).
    #
    # $TestPath est injectable pour les tests (Pester tourne sous pwsh 7 sur des
    # runners linux : les chemins Windows n'y existent pas, la verite du systeme
    # de fichiers n'est pas ce qui est teste ici).
    param(
        [string]$Execute,
        [string]$Arguments,
        [scriptblock]$TestPath = { param($p) Test-Path -LiteralPath $p -PathType Leaf }
    )
    if ([string]::IsNullOrWhiteSpace($Execute)) { return $null }
    $exe = $Execute.Trim()
    $args = [string]$Arguments
    $resolved = Resolve-ExecutePath -Execute $exe
    if ($resolved -and (& $TestPath $resolved)) {
        if ($args) { return '"{0}" {1}' -f $resolved, $args }
        return '"{0}"' -f $resolved
    }
    if ($exe.StartsWith('"')) {
        if ($args) { return '{0} {1}' -f $exe, $args }
        return $exe
    }
    $norm = Get-NormalizedExecutePath -Execute $exe
    if ($norm -and $norm.Contains(' ')) {
        $tokens = $norm -split ' '
        for ($i = 1; $i -lt $tokens.Count; $i++) {
            $candidate = ($tokens[0..($i - 1)] -join ' ')
            $candResolved = Resolve-ExecutePath -Execute $candidate
            if ($candResolved -and (& $TestPath $candResolved)) {
                $rest = ($tokens[$i..($tokens.Count - 1)] -join ' ')
                $line = '"{0}" {1}' -f $candResolved, $rest
                if ($args) { return '{0} {1}' -f $line, $args }
                return $line
            }
        }
    }
    if ($args) { return '{0} {1}' -f $exe, $args }
    return $exe
}

function Test-ConsoleSubsystem {
    # Lit le champ Subsystem du header PE. $true = console (CUI=3), $false = autre
    # (GUI...), $null = illisible (absent, ACL, pas un PE) -- l'appelant replie sur
    # la liste de noms.
    param([string]$Path)
    if (-not $Path) { return $null }
    try { $fs = [System.IO.File]::OpenRead($Path) } catch { return $null }
    try {
        if ($fs.Length -lt 264) { return $null }
        $buf = New-Object byte[] 264
        if ($fs.Read($buf, 0, 264) -lt 264) { return $null }
        $peOff = [BitConverter]::ToInt32($buf, 0x3C)
        if ($peOff -lt 0 -or ($peOff + 94) -gt $fs.Length) { return $null }
        $fs.Position = $peOff
        $sig = New-Object byte[] 4
        if ($fs.Read($sig, 0, 4) -lt 4) { return $null }
        if ($sig[0] -ne 0x50 -or $sig[1] -ne 0x45) { return $null }   # 'PE'\0\0
        # COFF header = 20 octets ; Subsystem a l'offset 68 de l'Optional Header.
        $fs.Position = $peOff + 4 + 20 + 68
        $sub = New-Object byte[] 2
        if ($fs.Read($sub, 0, 2) -lt 2) { return $null }
        return ([BitConverter]::ToUInt16($sub, 0) -eq 3)
    } finally { $fs.Dispose() }
}

function Get-ConsoleHostName {
    # Nom de base du leaf, pour la comparaison a $script:ConsoleHostFallback :
    # 'PWSh.EXE' et 'pwsh' rendent tous deux 'pwsh'. $null si le leaf est vide.
    param([string]$Leaf)
    if ([string]::IsNullOrWhiteSpace($Leaf)) { return $null }
    $base = $Leaf.Trim()
    if ($base -imatch '\.exe$') { $base = $base.Substring(0, $base.Length - 4) }
    return $base.ToLowerInvariant()
}

function Test-ConsoleExecute {
    # Verdict d'eligibilite "cette action lance-t-elle une console ?" sur le champ
    # Execute seul. Hashtable : Console (bool), Resolved (bool), Method
    # ('subsystem' | 'name-list'), Path, Leaf. Ne leve jamais.
    param([string]$Execute)
    $leaf = Get-NormalizedLeaf -Execute $Execute
    $result = @{ Console = $false; Resolved = $false; Method = $null; Path = $null; Leaf = $leaf }
    $path = Resolve-ExecutePath -Execute $Execute
    if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) {
        $sub = Test-ConsoleSubsystem -Path $path
        if ($null -ne $sub) {
            $result.Path = $path
            $result.Resolved = $true
            $result.Method = 'subsystem'
            $result.Console = $sub
            return $result
        }
    }
    # Non resoluble (ou PE illisible) : repli sur la liste de noms, sur le NOM DE BASE
    # du leaf NORMALISE -- le verdict par liste reste possible, mais Resolved=$false pour
    # que la tache soit RAPPORTEE non resolue plutot que silencieusement classee.
    $result.Method = 'name-list'
    $hostName = Get-ConsoleHostName -Leaf $leaf
    if ($hostName) { $result.Console = ($hostName -in $script:ConsoleHostFallback) }
    return $result
}

function Test-AlreadyHardenedAction {
    # Deja durcie = Execute dont le leaf NORMALISE est wscript.exe (un chemin quote
    # ou a variable d'environnement doit etre reconnu tout autant que la forme nue).
    param($Action)
    if (-not $Action -or -not $Action.Execute) { return $false }
    $leaf = Get-NormalizedLeaf -Execute ([string]$Action.Execute)
    return ($leaf -and $leaf -ieq 'wscript.exe')
}

function Test-ForeignDeployerAction {
    # $true = l'action appartient au staging d'une AUTRE lane que -Lane (les TROIS
    # champs sont testes : Execute, Arguments, WorkingDirectory -- mesure 17/09,
    # un seul champ rendrait la garde dependante de la forme de la tache voisine).
    # Le filtre -TaskName reste l'opt-in explicite qui contourne la garde.
    param($Action, [string]$Lane, [string[]]$TaskNameFilter)
    if (-not $Action -or -not $Action.Execute) { return $false }
    if ($TaskNameFilter) { return $false }
    $markers = $script:LaneForeignMarkers[$Lane]
    if (-not $markers) { $markers = $script:LaneForeignMarkers['roo-extensions'] }
    $ownerFields = '{0} {1} {2}' -f $Action.Execute, $Action.Arguments, $Action.WorkingDirectory
    foreach ($m in $markers) {
        if ($ownerFields -like ('*' + $m + '*')) { return $true }
    }
    return $false
}

function Get-HardenDecision {
    # Decision complete pour UNE tache (objet ScheduledTask reelle OU synthetique de
    # meme forme : .TaskName, .State, .Actions[0]{Execute,Arguments,WorkingDirectory},
    # .Principal{LogonType,RunLevel}). Ordre VOLONTAIRE (issue #4118, symptome B2) :
    # 1. deja durcie AVANT la garde de propriete -- une tache durcie ne doit jamais
    #    apparaitre dans « Exclues » ;
    # 2. garde de propriete (suivant la lane qui execute) ;
    # 3. eligibilite console (sous-systeme PE, repli liste de noms) ;
    # 4. Principal Interactive (S4U/Password = session 0, rien a corriger).
    # Hashtable : Decision ('plan'|'hardened'|'foreign'|'no-console'|'no-action'|
    # 'non-interactive'), Unresolved (bool), Method, Path.
    param($Task, [string]$Lane = 'roo-extensions', [string[]]$TaskNameFilter)
    $action = $Task.Actions | Select-Object -First 1
    if (-not $action -or -not $action.Execute) {
        return @{ Decision = 'no-action'; Unresolved = $false; Method = $null; Path = $null }
    }
    if (Test-AlreadyHardenedAction -Action $action) {
        return @{ Decision = 'hardened'; Unresolved = $false; Method = $null; Path = $null }
    }
    if (Test-ForeignDeployerAction -Action $action -Lane $Lane -TaskNameFilter $TaskNameFilter) {
        return @{ Decision = 'foreign'; Unresolved = $false; Method = $null; Path = $null }
    }
    $console = Test-ConsoleExecute -Execute ([string]$action.Execute)
    if (-not $console.Console) {
        return @{ Decision = 'no-console'; Unresolved = (-not $console.Resolved); Method = $console.Method; Path = $console.Path }
    }
    if ($Task.Principal.LogonType -ne 'Interactive') {
        return @{ Decision = 'non-interactive'; Unresolved = $false; Method = $console.Method; Path = $console.Path }
    }
    return @{ Decision = 'plan'; Unresolved = (-not $console.Resolved); Method = $console.Method; Path = $console.Path }
}

function New-HardenLauncherVbs {
    # Contenu du lanceur VBS genere pour une tache durcie. L'Execute y est TOUJOURS
    # quote (un chemin a espaces non quote fait resoudre 'C:\Program' par CreateProcess,
    # 0x80070002) ; ses guillemets d'extremite residuels sont retires avant, sinon le
    # re-emballage produirait des guillemets doubles vides au parsing CreateProcess.
    # Les guillemets de la commande sont doubles ("" ) pour la syntaxe litterale VBScript.
    #
    # Garde de propagation d'echec (incident vllm 26/10, dispatch ai-01 23:52Z) : sans
    # On Error, un sh.Run qui echoue (cible perimee, chemin introuvable) interrompt le
    # VBS sur son erreur runtime et wscript rend 0 -- le scheduler affiche
    # LastTaskResult=0 et la tache est muette (fstier-prune, traffic-census-hourly :
    # 2 lanceurs morts en silence, dont un pendant 6 jours). Avec la garde,
    # Err.Number remonte au scheduler : l'echec devient VISIBLE (0x80070002 dans
    # LastTaskResult) au lieu d'un succes fantome.
    param(
        [Parameter(Mandatory = $true)] [string]$TaskName,
        [Parameter(Mandatory = $true)] [string]$Execute,
        [string]$Arguments = ''
    )
    # L'assemblage de la ligne de commande est delegue a Get-VbsRunCommand (defaut C) :
    # une Execute qui porte DEJA toute la ligne (`schtasks /tr` non quote) ne doit pas
    # etre re-emballee d'un bloc, sinon CreateProcess prend la ligne entiere pour le
    # chemin de l'executable -> 0x80070002. L'executable est quote seul.
    $origCmd = Get-VbsRunCommand -Execute $Execute -Arguments $Arguments
    if (-not $origCmd) { $origCmd = $Execute }
    $vbsCmdLiteral = $origCmd -replace '"', '""'
    return @"
' Genere par scripts/scheduling/harden-hidden-tasks.ps1 -- NE PAS EDITER A LA MAIN.
' Tache      : $($TaskName)
' Objet      : lancer la commande sans jamais afficher de console.
' Mecanisme  : Run(cmd, 0, True) passe SW_HIDE dans le STARTUPINFO du CreateProcess, donc
'              conhost n'est jamais affiche -- contrairement a `-WindowStyle Hidden`, applique
'              seulement APRES que PowerShell ait alloue et montre sa console (le "flash").
' Fiabilite  : un echec de Run (cible perimee, chemin introuvable) remonte Err.Number au
'              scheduler. Sans cette garde wscript rend 0 : echec silencieux, LastTaskResult
'              menteur (incident vllm 26/10 -- 2 taches muettes, dont une 6 jours).
Option Explicit
Dim sh, rc
On Error Resume Next
Set sh = CreateObject("WScript.Shell")
If Err.Number <> 0 Then WScript.Quit Err.Number
rc = sh.Run("$vbsCmdLiteral", 0, True)
If Err.Number <> 0 Then WScript.Quit Err.Number
WScript.Quit rc
"@
}

# --- Constat #5215 : chemins passes en ARGUMENT ---------------------------------------------
# L'audit des lanceurs durcis cherchait ses cibles par EXTENSION de fichier (.ps1, .exe...).
# Un DOSSIER passe en argument (`-ArchiveTo G:\...\.shared-state\archive`) n'en porte pas :
# le motif des cibles ne le voyait pas, la tache paraissait saine, et la seule trace du
# defaut etait une ecriture dans un arbre que la flotte avait quitte -- invisible tant que
# l'ancien arbre reste monte (mesure web1, #4596, constat c.902).
#
# Ce qui est juge, et ce qui ne l'est pas :
#   - la RACINE du store RooSync (`.shared-state`) est comparee a la racine COURANTE du
#     siege : un litteral qui designe un AUTRE store est une derive, que la cible existe
#     encore ou non (c'est le cas silencieux mesure) ;
#   - l'EXISTENCE d'un dossier d'argument n'est volontairement PAS jugee : un script peut
#     legitimement creer son dossier de sortie a l'execution -- un rouge y serait un faux
#     positif, et un audit qui crie a tort se fait ignorer (meme raisonnement que le
#     denominateur publie de l'audit des cibles).
#
# PS 5.1 compatible (pas de ternaire, pas de ?.) ; ASCII uniquement.

function ConvertTo-RootComparisonForm {
    # Forme comparable d'un litteral de racine : guillemets et espaces d'extremite retires,
    # separateurs unifies en '/', separateur final retire. $null si rien d'exploitable.
    # La comparaison entre deux formes se fait ensuite avec -eq / -ne, insensibles a la
    # casse par defaut en PowerShell (un lecteur Windows n'est pas sensible a la casse).
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    $p = $Path.Trim()
    $p = $p.Trim('"')
    $p = $p.Trim("'")
    $p = $p.Trim()
    if (-not $p) { return $null }
    $p = $p -replace '\\', '/'
    while ($p.Length -gt 1 -and $p.EndsWith('/')) { $p = $p.Substring(0, $p.Length - 1) }
    return $p
}

function Get-SharedStateRootLiteral {
    # Litteraux de racine du store RooSync trouves dans un texte libre (ligne de commande
    # d'une tache, corps d'un lanceur .vbs). Rend un tableau de formes normalisees,
    # dedoublonnees, ordre de rencontre.
    #
    # Le motif s'arrete au marqueur `.shared-state` : `.shared-state\archive\x.log` rend la
    # racine, pas le fichier -- c'est l'ARBRE d'ecriture qui compte. Formes de tete
    # acceptees : lettre de lecteur (`C:\`, `C:/`), UNC (`\\serveur\partage`) et POSIX
    # (`/x/`). Le chemin RELATIF est refuse : `.shared-state` seul matcherait la prose d'un
    # commentaire (meme piege que le motif des cibles).
    #
    # Le litteral retenu est le DERNIER segment racine de chaque capture. La ligne d'un
    # lanceur durci colle l'executable, ses options et sa racine sans separateur fiable
    # (guillemets doubles VBScript) : partir du premier segment fabriquerait
    # « C:\...\pwsh.exe -NoProfile ... G:\...\.shared-state » pour une vraie racine.
    param([string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return @() }
    $pattern = '(?i)(?:[A-Za-z]:[/\\]|\\\\|/[a-z]/)[^"''\r\n]*?\.shared-state'
    $rootStart = '(?i)(?:[A-Za-z]:[/\\]|\\\\|/[a-z]/)'
    $seen = @{}
    $out = New-Object System.Collections.ArrayList
    foreach ($m in [regex]::Matches($Text, $pattern)) {
        $captured = $m.Value
        $tail = $captured
        foreach ($s in [regex]::Matches($captured, $rootStart)) {
            $tail = $captured.Substring($s.Index)
        }
        $norm = ConvertTo-RootComparisonForm -Path $tail
        if (-not $norm) { continue }
        $key = $norm.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        [void]$out.Add($norm)
    }
    # Rendu par ENUMERATION normale : l'astuce `,` (preserver un tableau a un element)
    # emballe aussi le tableau VIDE en un objet unique, et l'appelant compte alors 1
    # racine la ou il n'y en a aucune -- mesuree en Pester le 08/12. Les appelants
    # ecrivent `@(...)` de toute facon.
    return $out.ToArray()
}

function Get-SharedStateRootDrift {
    # Verdict de coherence de racine pour UN texte (ligne de commande ou corps de lanceur).
    # Hashtable : Checked, CurrentRoot, Roots (tous les litteraux trouves), Foreign (ceux
    # qui ne sont PAS la racine courante).
    #
    # Checked = $false quand la racine courante est inconnue (variable de siege absente ou
    # vide) : l'appelant DOIT le dire -- « non verifie » n'est pas « conforme ». Meme regle
    # que le denominateur de l'audit des cibles : une omission invisible se lit comme un
    # audit exhaustif, et un vert muet est exactement le defaut #5215.
    param([string]$Text, [string]$CurrentRoot)
    $roots = @(Get-SharedStateRootLiteral -Text $Text)
    $result = @{ Checked = $false; CurrentRoot = $null; Roots = $roots; Foreign = @() }
    $cur = ConvertTo-RootComparisonForm -Path $CurrentRoot
    if (-not $cur) { return $result }
    $result.Checked = $true
    $result.CurrentRoot = $cur
    $result.Foreign = @($roots | Where-Object { $_ -ne $cur })
    return $result
}
