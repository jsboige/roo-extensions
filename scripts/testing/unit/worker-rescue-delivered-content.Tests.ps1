# Tests unitaires — #5347 : le sauvetage #3944 ne se déclenche plus sur du travail déjà livré par squash
#
# Reset-PhantomSubmodulePointers (#1156 v2 / #3944) décidait par ASCENDANCE : « N commits absents
# de origin/main » => branche worker-rescue/* poussée sur le remote du submodule. Après une fusion
# squash, les commits d'une PR ne sont JAMAIS ancêtres de origin/main : un worktree de Worker resté
# sur la tête d'une PR fusionnée déclenchait donc toujours le sauvetage (42 branches sans revue sur
# jsboige-mcp-servers, mesuré le 12/12 par ai-01). Le lanceur décide désormais par CONTENU :
# fichiers touchés par la tête depuis sa base de fusion, comparés à origin/main au niveau des
# blobs (Get-SubmoduleHeadDeliveryVerdict). Identiques => « déjà livré », rien n'est poussé.
#
# #5386 : la tête d'une PR OUVERTE est déjà sur le distant (branche de travail, refs/pull/<n>/head)
# sans être ni ancêtre de origin/main ni « livrée » par contenu — le sauvetage poussait donc encore
# une branche et posait un verrou « do not re-take » pour du travail en sûreté. Une pointe listée
# par `git ls-remote origin` ne déclenche plus rien (Test-SubmoduleCommitPresentOnRemote) ; un
# ls-remote en échec rend faux et garde le sauvetage (#3944 : ne jamais perdre de travail).
#
# #5386 point 2 : quand le verdict dit Delivered (ou OnRemote), le run ne pousse rien et le saut
# n'existait que dans le journal du Worker. Le rapport du run et le [RESULT] le portent désormais :
# une ligne par saut (chemin du sous-module, pointe, verdict) — $script:SkippedSubmoduleTips.
# Sans elle, le critère 1 de #5347 ne se mesure pas en production.
#
# Deux étages :
# - assertions statiques sur le texte du worker — toutes plateformes (le job `unit-pester` de la
#   CI tourne sous pwsh 7 / ubuntu) ;
# - exécution des VRAIES fonctions du worker (corps extraits du texte, Write-Log remplacé par un
#   capteur) sur des dépôts git jetables du temp système, sans réseau — Windows seulement, car
#   elles passent par `cmd /c` (-Skip:($env:OS -ne 'Windows_NT'), comme les autres suites qui
#   conduisent un vrai instrument Windows).
#
# Contrôle positif : retirer la comparaison de contenu (la tête squash-livrée produit de nouveau
# une branche de sauvetage) doit faire rougir ce fichier — vérifié par mutation sur la branche de
# la PR.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-rescue-delivered-content.Tests.ps1 -PassThru -Output Detailed"

BeforeAll {
    # Pester 6 : un helper defini AU TOP-LEVEL du fichier de test fait echouer le container —
    # le definir ICI, dans le BeforeAll.
    function Get-WorkerFnBody([string]$Content, [string]$Name) {
        $pos = $Content.IndexOf("function $Name")
        if ($pos -lt 0) { return "" }
        $body = $Content.Substring($pos)
        $next = $body.IndexOf("`nfunction ", 1)
        if ($next -gt 0) { $body = $body.Substring(0, $next) }
        return $body
    }

    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $workerScript = Join-Path $projectRoot "scripts/scheduling/start-claude-worker.ps1"
    $script:content = Get-Content $workerScript -Raw

    # Fenetres = corps des fonctions citees : un marqueur ailleurs dans le worker ne doit pas
    # pouvoir faire passer ces tests.
    $script:fnVerdict  = Get-WorkerFnBody -Content $script:content -Name 'Get-SubmoduleHeadDeliveryVerdict'
    $script:fnLocalWork = Get-WorkerFnBody -Content $script:content -Name 'Get-SubmoduleLocalWork'
    $script:fnReset    = Get-WorkerFnBody -Content $script:content -Name 'Reset-PhantomSubmodulePointers'
    $script:fnOnRemote = Get-WorkerFnBody -Content $script:content -Name 'Test-SubmoduleCommitOnRemote'
    $script:fnOnRemoteTip = Get-WorkerFnBody -Content $script:content -Name 'Test-SubmoduleCommitPresentOnRemote'
    $script:fnMark   = Get-WorkerFnBody -Content $script:content -Name 'Mark-TaskAsComplete'
    $script:fnReport = Get-WorkerFnBody -Content $script:content -Name 'Report-Results'

    # Capteurs + chargeur partage (#5519) : les VRAIES fonctions du worker sont
    # definies ICI, au BeforeAll de niveau fichier (portable : la definition ne
    # depend pas de Windows ; seule l'execution des scenarios reste gatee plus bas).
    # Le chargeur echoue ICI si une fonction chargee appelle une fonction du worker
    # ni chargee ni captee : l'ancien chargement nom par nom laissait la
    # CommandNotFoundException avalee par le try/catch de l'appelant (rx#5478 24/2,
    # rx#5465 51/5) -- le cas historique de cette suite est #5386 point 3, ou fnReset
    # lisait l'etat du submodule par un helper absent.
    $script:LogLines = New-Object System.Collections.ArrayList
    function Write-Log {
        param([string]$Message, [string]$Level)
        [void]$script:LogLines.Add([pscustomobject]@{ Level = $Level; Message = $Message })
    }
    function Save-PhantomRescueMarker {
        param($Ref)
        [void]$script:LogLines.Add([pscustomobject]@{ Level = 'MARKER'; Message = 'Save-PhantomRescueMarker' })
    }
    $script:WorkerFns = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -WorkerScriptPath $workerScript -Name @('Get-SubmoduleHeadDeliveryVerdict', 'Get-SubmoduleLocalWork', 'Reset-PhantomSubmodulePointers', 'Test-SubmoduleCommitOnRemote', 'Test-SubmoduleCommitPresentOnRemote')
}

Describe "Worker - le verdict par contenu existe et ne decide pas par ascendance (#5347, statique)" {

    Context "Get-SubmoduleHeadDeliveryVerdict : signature et decision" {

        It "Doit definir Get-SubmoduleHeadDeliveryVerdict et isoler son corps" {
            ($script:content -match 'function Get-SubmoduleHeadDeliveryVerdict') | Should -Be $true
            ($script:fnVerdict -match 'function Get-SubmoduleHeadDeliveryVerdict') | Should -Be $true
            ($script:fnVerdict -match '\[string\]\$SubmodulePath') | Should -Be $true
            ($script:fnVerdict -match '\[string\]\$Commit') | Should -Be $true
        }

        It "Doit rendre l'un des trois verdicts Delivered / Unique / Unknown" {
            ($script:fnVerdict -match "return 'Delivered'") | Should -Be $true
            ($script:fnVerdict -match "return 'Unique'") | Should -Be $true
            ($script:fnVerdict -match "return 'Unknown'") | Should -Be $true
        }

        It "Doit partir de la base de fusion (merge-base), jamais de l'ascendance ni d'un compte" {
            ($script:fnVerdict -match 'merge-base \$Commit origin/main') | Should -Be $true
            ($script:fnVerdict -notmatch 'is-ancestor') | Should -Be $true
            ($script:fnVerdict -notmatch 'rev-list') | Should -Be $true
        }

        It "Doit comparer les fichiers touches (base..tete) aux fichiers divergents (tete..origin/main)" {
            ($script:fnVerdict -match 'diff --name-only --no-renames \$Base \$Commit ') | Should -Be $true
            ($script:fnVerdict -match 'diff --name-only --no-renames \$Commit origin/main') | Should -Be $true
        }

        It "Doit couper la detection de renommage : un renommage compte comme son ancien ET son nouveau chemin" {
            ([regex]::Matches($script:fnVerdict, 'diff --name-only --no-renames')).Count | Should -Be 2
        }

        It "Doit forcer core.quotePath=true : aucun chemin ne depend de l'encodage console" {
            ([regex]::Matches($script:fnVerdict, '-c core\.quotePath=true')).Count | Should -Be 2
        }

        It "Ne doit rendre 'Delivered' qu'apres des appels git reussis : le doute rend 'Unknown' (le doute sauvegarde)" {
            # Chaque liste est lue APRES le controle de son code de sortie ; le catch rend Unknown.
            $lastGuard = ($script:fnVerdict -split "return 'Delivered'")[0]
            ([regex]::Matches($lastGuard, '\$LASTEXITCODE -ne 0')).Count | Should -BeGreaterThan 0
            ([regex]::Matches($script:fnVerdict, '\$LASTEXITCODE -ne 0')).Count | Should -Be 3
            ($script:fnVerdict -match "(?s)catch\s*\{[^}]*return 'Unknown'") | Should -Be $true
        }

        It "Ne doit rendre 'Unique' que sur un fichier touche ET different sur origin/main" {
            ($script:fnVerdict -match 'if \(\$Differing -ccontains \$path\) \{ return ''Unique'' \}') | Should -Be $true
        }

        It "Doit rester lisible par PowerShell 5.1 (ni ?? ni ??= dans la fonction)" {
            ($script:fnVerdict -notmatch '\?\?') | Should -Be $true
        }
    }

    Context "Reset-PhantomSubmodulePointers consulte le verdict avant de pousser une branche" {

        It "Doit appeler Get-SubmoduleHeadDeliveryVerdict AVANT la creation de la branche de sauvetage" {
            $verdictPos = $script:fnReset.IndexOf('Get-SubmoduleHeadDeliveryVerdict -SubmodulePath')
            $branchPos  = $script:fnReset.IndexOf('branch -f $RescueBranch')
            $verdictPos | Should -BeGreaterThan 0
            $branchPos | Should -BeGreaterThan $verdictPos
        }

        It "La condition de sauvetage doit exclure le cas deja livre (#5347) et la pointe deja sur le distant (#5386)" {
            ($script:fnReset -match 'if \(\$AheadCount -ne 0 -and -not \$AlreadyDelivered\) \{') | Should -Be $true
            ($script:fnReset -match 'if \(\$AheadCount -ne 0 -and -not \$AlreadyDelivered -and -not \$OnRemote\) \{') | Should -Be $true
        }

        It "Ne doit faire confiance au verdict que sur un compte lisible (> 0) : compte illisible = sauvetage (#3944)" {
            ($script:fnReset -match 'if \(\$AheadCount -gt 0\) \{') | Should -Be $true
            $countPos  = $script:fnReset.IndexOf('if ($AheadCount -gt 0) {')
            $verdictPos = $script:fnReset.IndexOf('Get-SubmoduleHeadDeliveryVerdict -SubmodulePath')
            $verdictPos | Should -BeGreaterThan $countPos
            # Un seul appel, et il est dans cette garde : aucun verdict sur un compte illisible.
            ([regex]::Matches($script:fnReset, 'Get-SubmoduleHeadDeliveryVerdict -SubmodulePath')).Count | Should -Be 1
        }

        It "Doit journaliser « deja livre (contenu present sur origin/main) » dans le cas deja livre, sans message de sauvetage" {
            ($script:fnReset -match 'déjà livré \(contenu présent sur origin/main\)') | Should -Be $true
            $deliveredPos = $script:fnReset.IndexOf('ALREADY DELIVERED (#5347)')
            $pushPos      = $script:fnReset.IndexOf('push origin $RescueBranch')
            $resetPos     = $script:fnReset.IndexOf('reset --hard origin/main')
            $deliveredPos | Should -BeGreaterThan $pushPos
            $deliveredPos | Should -BeLessThan $resetPos
            # La ligne « deja livre » ne pousse rien et ne se retreint pas du bloc de sauvetage.
            $deliveredBlock = $script:fnReset.Substring($deliveredPos)
            $nextReset = $deliveredBlock.IndexOf('reset --hard origin/main')
            if ($nextReset -gt 0) { $deliveredBlock = $deliveredBlock.Substring(0, $nextReset) }
            ($deliveredBlock -notmatch 'RescueBranch') | Should -Be $true
        }

        It "Ne doit changer aucun message du sauvetage reel (#3944)" {
            ($script:fnReset -match 'WORK PRESERVED \(#3944\)') | Should -Be $true
            ($script:fnReset -match 'RESCUE OK \(#3944\)') | Should -Be $true
            ($script:fnReset -match 'REFUSED phantom-pointer revert') | Should -Be $true
            ($script:fnReset -match 'rev-list origin/main\.\.\$NewHead --count') | Should -Be $true
            ($script:fnReset -match 'worker-rescue/\$RescueTaskId-\$\(Get-Date -Format ''yyyyMMdd-HHmmss''\)') | Should -Be $true
        }

        It "Le cas deja livre ne doit pas alimenter RescuedSubmoduleBranches (le verdict du run reste celui d'un pointeur phantom)" {
            $rescuedPos = $script:fnReset.IndexOf('$script:RescuedSubmoduleBranches += [pscustomobject]')
            $rescuedPos | Should -BeGreaterThan 0
            $rescuedPos | Should -BeLessThan ($script:fnReset.IndexOf('ALREADY DELIVERED (#5347)'))
        }
    }

    Context "Test-SubmoduleCommitPresentOnRemote : une pointe deja publiee sur le distant (#5386)" {

        It "Doit definir Test-SubmoduleCommitPresentOnRemote et isoler son corps" {
            ($script:content -match 'function Test-SubmoduleCommitPresentOnRemote') | Should -Be $true
            ($script:fnOnRemoteTip -match 'function Test-SubmoduleCommitPresentOnRemote') | Should -Be $true
            ($script:fnOnRemoteTip -match '\[string\]\$SubmodulePath') | Should -Be $true
            ($script:fnOnRemoteTip -match '\[string\]\$Commit') | Should -Be $true
        }

        It "Doit lire les refs du distant par ls-remote (aucun objet telecharge)" {
            ($script:fnOnRemoteTip -match 'ls-remote origin') | Should -Be $true
            # Aucun `fetch origin` : ls-remote liste les refs sans telecharger d'objet.
            ($script:fnOnRemoteTip -notmatch 'fetch origin') | Should -Be $true
        }

        It "Doit comparer la SHA entiere a la premiere colonne de chaque ligne" {
            ($script:fnOnRemoteTip -match '\^\\s\*\(\[a-f0-9\]\{40\}\)\\s') | Should -Be $true
            ($script:fnOnRemoteTip -match '\$Matches\[1\] -eq \$Wanted') | Should -Be $true
        }

        It "Doit rester fail-safe : tout echec git ou entree malformee rend faux (#3944)" {
            ($script:fnOnRemoteTip -match '\$LASTEXITCODE -ne 0\) \{ return \$false \}') | Should -Be $true
            ($script:fnOnRemoteTip -match '(?s)catch\s*\{[^}]*return \$false') | Should -Be $true
            ($script:fnOnRemoteTip -match 'if \(-not \$Commit -or \$Commit -notmatch .+\{ return \$false \}') | Should -Be $true
        }

        It "Reset-PhantomSubmodulePointers doit consulter le distant AVANT la creation de la branche de sauvetage" {
            $remotePos = $script:fnReset.IndexOf('Test-SubmoduleCommitPresentOnRemote -SubmodulePath')
            $branchPos = $script:fnReset.IndexOf('branch -f $RescueBranch')
            $remotePos | Should -BeGreaterThan 0
            $branchPos | Should -BeGreaterThan $remotePos
            ([regex]::Matches($script:fnReset, 'Test-SubmoduleCommitPresentOnRemote -SubmodulePath')).Count | Should -Be 1
        }

        It "Doit journaliser une ligne dediee, distincte des messages de sauvetage, avant le reset" {
            ($script:fnReset -match 'TIP ALREADY ON REMOTE \(#5386\)') | Should -Be $true
            $onRemotePos = $script:fnReset.IndexOf('TIP ALREADY ON REMOTE (#5386)')
            $pushPos     = $script:fnReset.IndexOf('push origin $RescueBranch')
            $resetPos    = $script:fnReset.IndexOf('reset --hard origin/main')
            $onRemotePos | Should -BeGreaterThan $pushPos
            $onRemotePos | Should -BeLessThan $resetPos
            $block = $script:fnReset.Substring($onRemotePos)
            $nextReset = $block.IndexOf('reset --hard origin/main')
            if ($nextReset -gt 0) { $block = $block.Substring(0, $nextReset) }
            ($block -notmatch 'RescueBranch') | Should -Be $true
        }

        It "Le cas « deja sur le distant » n'alimente pas RescuedSubmoduleBranches" {
            $rescuedPos  = $script:fnReset.IndexOf('$script:RescuedSubmoduleBranches += [pscustomobject]')
            $onRemotePos = $script:fnReset.IndexOf('TIP ALREADY ON REMOTE (#5386)')
            $rescuedPos | Should -BeGreaterThan 0
            $rescuedPos | Should -BeLessThan $onRemotePos
        }

        It "Doit rester lisible par PowerShell 5.1 (ni ?? ni ??= dans la fonction)" {
            ($script:fnOnRemoteTip -notmatch '\?\?') | Should -Be $true
        }
    }

    Context "Perimetre : Test-SubmoduleCommitOnRemote garde sa semantique d'ascendance" {

        It "Test-SubmoduleCommitOnRemote doit rester le test d'ascendance (ses deux autres appelants valident un pointeur destine au parent)" {
            ($script:fnOnRemote -match 'merge-base --is-ancestor \$Commit origin/main') | Should -Be $true
            ([regex]::Matches($script:content, 'if \(-not \(Test-SubmoduleCommitOnRemote -SubmodulePath')).Count | Should -Be 3
        }
    }

    Context "Le saut est nomme dans le rapport du run et dans le [RESULT] (#5386 point 2)" {

        It "Declare la liste des sauts au niveau script, a cote de RescuedSubmoduleBranches" {
            ($script:content -match '\$script:SkippedSubmoduleTips = @\(\)') | Should -Be $true
            $declPos = $script:content.IndexOf('$script:SkippedSubmoduleTips = @()')
            $rescuedDecl = $script:content.IndexOf('$script:RescuedSubmoduleBranches = @()')
            $declPos | Should -BeGreaterThan $rescuedDecl
        }

        It "Alimente la liste dans les DEUX sauts, avec le verdict de chacun (Delivered / OnRemote)" {
            # Forme @(...) + objet : la liste existe aussi quand la fonction est chargee seule
            # par une suite qui n'execute pas le haut du script (les tests du Worker).
            ([regex]::Matches($script:fnReset, '\$script:SkippedSubmoduleTips = @\(\$script:SkippedSubmoduleTips\) \+ \[pscustomobject\]@\{')).Count | Should -Be 2
            $deliveredPos = $script:fnReset.IndexOf('ALREADY DELIVERED (#5347)')
            $deliveredBlock = $script:fnReset.Substring($deliveredPos)
            $nextReset = $deliveredBlock.IndexOf('reset --hard origin/main')
            if ($nextReset -gt 0) { $deliveredBlock = $deliveredBlock.Substring(0, $nextReset) }
            ($deliveredBlock -match "Verdict = 'Delivered'") | Should -Be $true
            $onRemotePos = $script:fnReset.IndexOf('TIP ALREADY ON REMOTE (#5386)')
            $onRemoteBlock = $script:fnReset.Substring($onRemotePos)
            $nextReset = $onRemoteBlock.IndexOf('reset --hard origin/main')
            if ($nextReset -gt 0) { $onRemoteBlock = $onRemoteBlock.Substring(0, $nextReset) }
            ($onRemoteBlock -match "Verdict = 'OnRemote'") | Should -Be $true
        }

        It "Le rapport du run porte le bloc des sauts, entre le sauvetage et les refus" {
            $rescuePos = $script:fnReport.IndexOf('Travail submodule préservé')
            $skipPos = $script:fnReport.IndexOf('Pointe submodule déjà livrée (#5386 point 2)')
            $refusedPos = $script:fnReport.IndexOf('Remise-en-place submodule REFUS')
            $skipPos | Should -BeGreaterThan $rescuePos
            $refusedPos | Should -BeGreaterThan $skipPos
            ($script:fnReport -match '\$script:SkippedSubmoduleTips \| ForEach-Object') | Should -Be $true
        }

        It "Le [RESULT] porte l'annexe [SUBMODULE_SKIPPED], apres [RESCUE_BRANCH] et avant [SUBMODULE_PRESERVED]" {
            $rescuePos = $script:fnMark.IndexOf('[RESCUE_BRANCH] #3944')
            $skipPos = $script:fnMark.IndexOf('[SUBMODULE_SKIPPED] #5386 point 2')
            $appendixPos = $script:fnMark.IndexOf('[SUBMODULE_PRESERVED] #5386 point 3')
            $skipPos | Should -BeGreaterThan $rescuePos
            $appendixPos | Should -BeGreaterThan $skipPos
        }

        It "Rendu du [RESULT] : une ligne par saut, chemin + pointe a 8 + verdict ; rien quand aucun saut" {
            $tokens = $null; $errs = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseInput($script:fnMark, [ref]$tokens, [ref]$errs)
            $skipIf = $ast.FindAll({
                param($node)
                $node -is [System.Management.Automation.Language.IfStatementAst] -and
                    $node.Clauses[0].Item1.Extent.Text -eq '$script:SkippedSubmoduleTips.Count -gt 0'
            }, $true) | Select-Object -First 1
            $skipIf | Should -Not -BeNullOrEmpty

            $Body = '[RESULT] myia-test: PASS — completed (no code changes needed)'
            $script:SkippedSubmoduleTips = @(
                [pscustomobject]@{ Path = 'mcps/internal'; Commit = 'ffb72301928ee5a5db21a16268d3bff7577b2a6b'; Verdict = 'Delivered' }
                [pscustomobject]@{ Path = 'roo-code'; Commit = '7f2c875717b440ec11f09f4b8b31860c6b7de3ec'; Verdict = 'OnRemote' }
            )
            . ([scriptblock]::Create($skipIf.Extent.Text))
            $Body | Should -Match '\[SUBMODULE_SKIPPED\] #5386 point 2'
            $Body | Should -Match '- `mcps/internal` @ ffb72301 — Delivered'
            $Body | Should -Match '- `roo-code` @ 7f2c8757 — OnRemote'
            ([regex]::Matches($Body, '(?m)^- `')).Count | Should -Be 2

            # Aucun saut => aucune annexe (le bloc est conditionnel).
            $Body = '[RESULT] myia-test: PASS — completed (no code changes needed)'
            $script:SkippedSubmoduleTips = @()
            . ([scriptblock]::Create($skipIf.Extent.Text))
            ($Body -match 'SUBMODULE_SKIPPED') | Should -Be $false
        }
    }
}

Describe "Worker - verdict par contenu : les VRAIES fonctions du worker sur des depots jetables (#5347)" -Skip:($env:OS -ne 'Windows_NT') {

    BeforeAll {
        # Les VRAIES fonctions du worker sont chargees au BeforeAll de niveau fichier
        # par Import-WorkerFunctions (#5519), Write-Log et Save-PhantomRescueMarker y
        # etant remplaces par des capteurs AVANT le chargeur (le marqueur de la
        # branche refusee n'est pas atteint ici). #5386 point 3 : fnReset lit l'etat
        # du submodule par Get-SubmoduleLocalWork avant tout reset -- le chargeur
        # garantit desormais qu'il est charge (l'ancien mode cassait en silence
        # sinon : la CommandNotFoundException etait avalee par le catch de la
        # fonction et AUCUN reset ne s'executait).

        # Depots hermetiques : ni hooks globaux, ni autocrlf / signature herites de la machine.
        $script:Sandbox = Join-Path ([System.IO.Path]::GetTempPath()) "g5347-rescue-delivered-$([guid]::NewGuid().Guid.Substring(0,8))"
        New-Item -ItemType Directory -Path $script:Sandbox -Force | Out-Null
        $script:EmptyGitConfig = Join-Path $script:Sandbox 'empty.gitconfig'
        [System.IO.File]::WriteAllText($script:EmptyGitConfig, '')
        $script:prevCfgGlobal   = $env:GIT_CONFIG_GLOBAL
        $script:prevCfgNoSystem = $env:GIT_CONFIG_NOSYSTEM
        $env:GIT_CONFIG_GLOBAL   = $script:EmptyGitConfig
        $env:GIT_CONFIG_NOSYSTEM = '1'

        function Invoke-GitRaw([string]$Repo, [string[]]$GitArgs) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $out  = @(& git -C $Repo -c user.email=test@example.com -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1 | ForEach-Object { "$_" })
                $code = $LASTEXITCODE
            } finally { $ErrorActionPreference = $prevEap }
            return [pscustomobject]@{ Code = $code; Out = $out }
        }

        function Invoke-Git([string]$Repo, [string[]]$GitArgs) {
            $r = Invoke-GitRaw $Repo $GitArgs
            if ($r.Code -ne 0) {
                throw "git -C '$Repo' $($GitArgs -join ' ') => exit $($r.Code) : $($r.Out -join ' | ')"
            }
            return $r.Out
        }

        function Set-RepoText([string]$Repo, [string]$RelativePath, [string]$Text) {
            $full = Join-Path $Repo $RelativePath
            $dir  = Split-Path -Parent $full
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($full, $Text, (New-Object System.Text.UTF8Encoding($false)))
        }

        function Set-RepoBytes([string]$Repo, [string]$RelativePath, [byte[]]$Bytes) {
            $full = Join-Path $Repo $RelativePath
            $dir  = Split-Path -Parent $full
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllBytes($full, $Bytes)
        }

        # -Delete => le fichier est supprime (git rm). Rend le SHA complet du commit.
        # `git add --all` (jamais le chemin en pathspec) : un nom globe (« [v1] ») ne se laisse pas adder.
        function Add-Commit([string]$Repo, [string]$RelativePath, [string]$Text, [string]$Message, [switch]$Delete) {
            if ($Delete) {
                Invoke-Git $Repo @('rm', '--quiet', '--', $RelativePath) | Out-Null
            } else {
                Set-RepoText $Repo $RelativePath $Text
                Invoke-Git $Repo @('add', '--all') | Out-Null
            }
            Invoke-Git $Repo @('commit', '--quiet', '-m', $Message) | Out-Null
            return (@(Invoke-Git $Repo @('rev-parse', 'HEAD'))[-1]).Trim()
        }

        # <Sandbox>/<Nom>/origin : son main est l'origin/main a comparer ; <Sandbox>/<Nom>/local : le clone.
        function New-RepoPair([string]$Name) {
            $origin = Join-Path (Join-Path $script:Sandbox $Name) 'origin'
            $local  = Join-Path (Join-Path $script:Sandbox $Name) 'local'
            New-Item -ItemType Directory -Path $origin -Force | Out-Null
            Invoke-Git $origin @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $origin 'base.txt' "base`n"
            Invoke-Git $origin @('add', '--all') | Out-Null
            Invoke-Git $origin @('commit', '--quiet', '-m', 'base') | Out-Null
            Invoke-Git $origin @('clone', '--quiet', $origin, $local) | Out-Null
            return [pscustomobject]@{ Origin = $origin; Local = $local }
        }

        # Fusion squash REELLE de <local>:<Branche> dans le main de origin, puis fetch dans local.
        function Publish-Squash($Pair, [string]$Branch, [string]$Message) {
            Invoke-Git $Pair.Origin @('fetch', '--quiet', $Pair.Local, "refs/heads/$Branch") | Out-Null
            Invoke-Git $Pair.Origin @('merge', '--squash', 'FETCH_HEAD') | Out-Null
            Invoke-Git $Pair.Origin @('commit', '--quiet', '-m', $Message) | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            return (@(Invoke-Git $Pair.Origin @('rev-parse', 'HEAD'))[-1]).Trim()
        }

        function Get-Verdict($Pair, [string]$Head) {
            return (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath $Pair.Local -Commit $Head)
        }

        # <Sandbox>/<Nom>/remote.git : l'origin du submodule (bare) ; seed : clone de travail pour y
        # livrer ; parent : depot parent dont le submodule est en mcps/internal (le chemin que
        # Reset-PhantomSubmodulePointers filtre).
        function New-WorkerFixture([string]$Name) {
            $root   = Join-Path $script:Sandbox $Name
            $remote = Join-Path $root 'remote.git'
            $seed   = Join-Path $root 'seed'
            $parent = Join-Path $root 'parent'
            New-Item -ItemType Directory -Path $remote, $seed, $parent -Force | Out-Null
            Invoke-Git $remote @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git $seed @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $seed 'base.txt' "base`n"
            Invoke-Git $seed @('add', '--all') | Out-Null
            Invoke-Git $seed @('commit', '--quiet', '-m', 'base') | Out-Null
            Invoke-Git $seed @('remote', 'add', 'origin', $remote) | Out-Null
            Invoke-Git $seed @('push', '--quiet', 'origin', 'main') | Out-Null
            Invoke-Git $parent @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $parent 'README.txt' "parent`n"
            Invoke-Git $parent @('add', '--all') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'parent base') | Out-Null
            Invoke-Git $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '--quiet', '--name', 'internal', $remote, 'mcps/internal') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'add submodule') | Out-Null
            return [pscustomobject]@{ Remote = $remote; Seed = $seed; Parent = $parent; Sub = (Join-Path $parent 'mcps/internal') }
        }

        function Get-Messages {
            return @($script:LogLines | ForEach-Object { $_.Message })
        }
    }

    AfterAll {
        $env:GIT_CONFIG_GLOBAL   = $script:prevCfgGlobal
        $env:GIT_CONFIG_NOSYSTEM = $script:prevCfgNoSystem
        if ($script:Sandbox -and (Test-Path -LiteralPath $script:Sandbox)) {
            Remove-Item -LiteralPath $script:Sandbox -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    Context "Get-SubmoduleHeadDeliveryVerdict - table de verite" {

        It "Tete squash-livree (vraie fusion --squash) => Delivered, alors qu'elle n'est pas ancetre de origin/main" {
            $Pair = New-RepoPair 'v01-squash'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Add-Commit $Pair.Local 'src/a.txt' "a`n" 'feature 1' | Out-Null
            $head = Add-Commit $Pair.Local 'src/b.txt' "b`n" 'feature 2'
            $main = Publish-Squash $Pair 'feature' 'feature (#1)'
            # Controle du contexte : la tete n'est pas ancetre, le compte de commits uniques est > 0.
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
            $isAncestor = ((Invoke-GitRaw $Pair.Local @('merge-base', '--is-ancestor', $head, 'origin/main')).Code -eq 0)
            $isAncestor | Should -Be $false
            $countResult = Invoke-GitRaw $Pair.Local @('rev-list', 'origin/main..', $head, '--count')
            ([int]($countResult.Out[-1])) | Should -Be 2
            $head | Should -Not -Be $main
        }

        It "Tete squash-livree, puis main a avance sur d'autres fichiers => Delivered (seuls les fichiers touches comptent)" {
            $Pair = New-RepoPair 'v02-squash-main-moved'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Add-Commit $Pair.Local 'src/a.txt' "a`n" 'feature 1' | Out-Null
            $head = Add-Commit $Pair.Local 'src/b.txt' "b`n" 'feature 2'
            Publish-Squash $Pair 'feature' 'feature (#1)' | Out-Null
            Add-Commit $Pair.Origin 'unrelated-1.txt' "x`n" 'main moves on' | Out-Null
            Add-Commit $Pair.Origin 'unrelated-2.txt' "y`n" 'main moves again' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "Commit reellement unique => Unique" {
            $Pair = New-RepoPair 'v03-unique'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'src/unique.txt' "only here`n" 'unique work'
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Fichier livre puis modifie sur main => Unique (diverge : ce n'est PAS une preuve de travail perdu)" {
            $Pair = New-RepoPair 'v04-delivered-then-modified'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'src/a.txt' "a`n" 'feature'
            Publish-Squash $Pair 'feature' 'feature (#1)' | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
            Add-Commit $Pair.Origin 'src/a.txt' "a`nchanged on main`n" 'main modifies it later' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Fichier touche par la tete puis supprime sur main => Unique" {
            $Pair = New-RepoPair 'v05-deleted-on-main'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'base.txt' "base modified`n" 'touch base'
            Add-Commit $Pair.Origin 'base.txt' '' 'main deletes it' -Delete | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Fichier supprime par la tete, conserve sur main => Unique ; suppression aussi faite sur main => Delivered" {
            $Pair = New-RepoPair 'v06-deleted-by-head'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'base.txt' '' 'delete base' -Delete
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
            Publish-Squash $Pair 'feature' 'delete base (#1)' | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "Fichier binaire : octets identiques => Delivered ; un octet different => Unique" {
            $Pair = New-RepoPair 'v07-binary'
            $bytes = [byte[]](0, 1, 2, 3, 254, 255, 10, 13, 0, 0, 42)
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Set-RepoBytes $Pair.Local 'img.bin' $bytes
            Invoke-Git $Pair.Local @('add', '--', 'img.bin') | Out-Null
            Invoke-Git $Pair.Local @('commit', '--quiet', '-m', 'binary') | Out-Null
            $head = (@(Invoke-Git $Pair.Local @('rev-parse', 'HEAD'))[-1]).Trim()
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
            Publish-Squash $Pair 'feature' 'binary (#1)' | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
            $other = [byte[]](0, 1, 2, 3, 254, 255, 10, 13, 0, 0, 43)
            Set-RepoBytes $Pair.Origin 'img.bin' $other
            Invoke-Git $Pair.Origin @('add', '--', 'img.bin') | Out-Null
            Invoke-Git $Pair.Origin @('commit', '--quiet', '-m', 'main rewrites the binary') | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Renommage livre sur main => Delivered ; renommage non livre (main garde l'ancien nom) => Unique" {
            $Pair = New-RepoPair 'v08-rename'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Invoke-Git $Pair.Local @('mv', 'base.txt', 'renamed.txt') | Out-Null
            Invoke-Git $Pair.Local @('commit', '--quiet', '-m', 'rename base') | Out-Null
            $head = (@(Invoke-Git $Pair.Local @('rev-parse', 'HEAD'))[-1]).Trim()
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
            Publish-Squash $Pair 'feature' 'rename base (#1)' | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "Aucun fichier touche depuis la base de fusion (commit vide) => Delivered" {
            $Pair = New-RepoPair 'v09-empty'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Invoke-Git $Pair.Local @('commit', '--quiet', '--allow-empty', '-m', 'empty commit') | Out-Null
            $head = (@(Invoke-Git $Pair.Local @('rev-parse', 'HEAD'))[-1]).Trim()
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "Tete ancetre de origin/main => Delivered (aucun sauvetage, comme aujourd'hui)" {
            $Pair = New-RepoPair 'v10-ancestor'
            Add-Commit $Pair.Origin 'later.txt' "later`n" 'main moves' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            $ancestor = (@(Invoke-Git $Pair.Local @('rev-parse', 'origin/main~1'))[-1]).Trim()
            (Get-Verdict $Pair $ancestor) | Should -Be 'Delivered'
        }

        It "CRLF / autocrlf : la comparaison porte sur les blobs, jamais sur les octets du worktree" {
            # autocrlf=true : la branche ecrit CRLF, main ecrit LF ; les octets du worktree
            # different, les blobs sont identiques.
            $Pair = New-RepoPair 'v11-autocrlf'
            Invoke-Git $Pair.Local @('config', 'core.autocrlf', 'true') | Out-Null
            Invoke-Git $Pair.Origin @('config', 'core.autocrlf', 'true') | Out-Null
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'doc.txt' "ligne 1`r`nligne 2`r`n" 'crlf on branch'
            Add-Commit $Pair.Origin 'doc.txt' "ligne 1`nligne 2`n" 'lf on main' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            $branchBlob = (@(Invoke-Git $Pair.Local @('rev-parse', "${head}:doc.txt"))[-1]).Trim()
            $mainBlob   = (@(Invoke-Git $Pair.Local @('rev-parse', 'origin/main:doc.txt'))[-1]).Trim()
            $branchBlob | Should -Be $mainBlob
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
            # Un worktree sali APRES le commit ne change pas le verdict (comparaison des commits).
            Set-RepoText $Pair.Local 'doc.txt' "worktree dirtied after the commit`n"
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "CRLF sans autocrlf : deux blobs differents => Unique (meme texte, octets differents)" {
            $Pair = New-RepoPair 'v12-crlf-no-autocrlf'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'doc.txt' "ligne 1`r`nligne 2`r`n" 'crlf on branch'
            Add-Commit $Pair.Origin 'doc.txt' "ligne 1`nligne 2`n" 'lf on main' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Pointeur de sous-module (gitlink) : identique => Delivered ; different => Unique" {
            $Pair = New-RepoPair 'v13-gitlink'
            $shaA = '1' * 40
            $shaB = '2' * 40
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Invoke-Git $Pair.Local @('update-index', '--add', '--cacheinfo', "160000,$shaA,vendor/lib") | Out-Null
            Invoke-Git $Pair.Local @('commit', '--quiet', '-m', 'bump gitlink') | Out-Null
            $head = (@(Invoke-Git $Pair.Local @('rev-parse', 'HEAD'))[-1]).Trim()
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
            Invoke-Git $Pair.Origin @('update-index', '--add', '--cacheinfo', "160000,$shaA,vendor/lib") | Out-Null
            Invoke-Git $Pair.Origin @('commit', '--quiet', '-m', 'bump gitlink (#1)') | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
            Invoke-Git $Pair.Origin @('update-index', '--cacheinfo', "160000,$shaB,vendor/lib") | Out-Null
            Invoke-Git $Pair.Origin @('commit', '--quiet', '-m', 'main bumps it again') | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
        }

        It "Nom de fichier accentue, avec espaces et crochets => Delivered quand il est livre, Unique sinon" {
            $Pair = New-RepoPair 'v14-weird-name'
            $name = "docs/rapport [v1] é été.txt"
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local $name "contenu`n" 'accented file'
            (Get-Verdict $Pair $head) | Should -Be 'Unique'
            Add-Commit $Pair.Origin $name "contenu`n" 'same file delivered on main' | Out-Null
            Invoke-Git $Pair.Local @('fetch', '--quiet', 'origin') | Out-Null
            (Get-Verdict $Pair $head) | Should -Be 'Delivered'
        }

        It "Appel git en echec => Unknown (le doute sauvegarde) : commit inconnu, depot absent, ref absent, entree malformee" {
            $Pair = New-RepoPair 'v15-git-failure'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Pair.Local 'src/a.txt' "a`n" 'feature'

            (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath $Pair.Local -Commit ('a' * 40)) | Should -Be 'Unknown'
            (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath (Join-Path $script:Sandbox 'no-such-repository') -Commit $head) | Should -Be 'Unknown'
            (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath $Pair.Local -Commit 'not-a-sha') | Should -Be 'Unknown'
            (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath $Pair.Local -Commit '') | Should -Be 'Unknown'

            # Depot sans remote : origin/main n'existe pas.
            $lonely = Join-Path (Join-Path $script:Sandbox 'v15-git-failure') 'lonely'
            New-Item -ItemType Directory -Path $lonely -Force | Out-Null
            Invoke-Git $lonely @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $lonely 'x.txt' "x`n"
            Invoke-Git $lonely @('add', '--all') | Out-Null
            Invoke-Git $lonely @('commit', '--quiet', '-m', 'x') | Out-Null
            $lonelyHead = (@(Invoke-Git $lonely @('rev-parse', 'HEAD'))[-1]).Trim()
            (Get-SubmoduleHeadDeliveryVerdict -SubmodulePath $lonely -Commit $lonelyHead) | Should -Be 'Unknown'
        }

        It "Parite avec la commande prescrite par l'issue : git diff --quiet tete origin/main -- fichiers touches depuis la base de fusion" {
            # Sur des chemins ASCII, le verdict vaut exactement le code de sortie de la commande
            # que l'issue prescrit (0 = Delivered).
            $Pair = New-RepoPair 'v16-parity'
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $delivered = Add-Commit $Pair.Local 'src/a.txt' "a`n" 'delivered later'
            Publish-Squash $Pair 'feature' 'src a (#1)' | Out-Null
            Invoke-Git $Pair.Local @('switch', '--quiet', '-c', 'feature2', 'origin/main') | Out-Null
            $unique = Add-Commit $Pair.Local 'src/z.txt' "z`n" 'never delivered'

            foreach ($head in @($delivered, $unique)) {
                $base  = (@(Invoke-Git $Pair.Local @('merge-base', $head, 'origin/main'))[-1]).Trim()
                $files = @(Invoke-Git $Pair.Local @('diff', '--name-only', '--no-renames', $base, $head))
                $expectedCode = (Invoke-GitRaw $Pair.Local (@('diff', '--quiet', $head, 'origin/main', '--') + $files)).Code
                $verdict = Get-Verdict $Pair $head
                if ($expectedCode -eq 0) { $verdict | Should -Be 'Delivered' } else { $verdict | Should -Be 'Unique' }
            }
        }
    }

    Context "Reset-PhantomSubmodulePointers - bout en bout, avec push vers l'origin local du submodule" {

        BeforeEach {
            $script:LogLines.Clear()
            $script:RescuedSubmoduleBranches = @()
            $script:SkippedSubmoduleTips = @()
            $script:Task = [pscustomobject]@{ id = 'github-9999' }
        }

        It "Tete squash-livree => aucune branche worker-rescue/*, « deja livre » journalise, pointeur revenu a celui de main (criterium 1-a)" {
            $Fx  = New-WorkerFixture 'e2e-01-delivered'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Add-Commit $Sub 'src/a.txt' "a`n" 'feature 1' | Out-Null
            $head = Add-Commit $Sub 'src/b.txt' "b`n" 'feature 2'
            # La PR est fusionnee par squash sur le main du remote (le vrai geste de la CI).
            Invoke-Git $Fx.Seed @('fetch', '--quiet', $Sub, 'feature') | Out-Null
            Invoke-Git $Fx.Seed @('merge', '--squash', 'FETCH_HEAD') | Out-Null
            Invoke-Git $Fx.Seed @('commit', '--quiet', '-m', 'feature (#1)') | Out-Null
            Invoke-Git $Fx.Seed @('push', '--quiet', 'origin', 'main') | Out-Null
            $main = (@(Invoke-Git $Fx.Seed @('rev-parse', 'HEAD'))[-1]).Trim()
            $head | Should -Not -Be $main

            # Le parent voit bien son pointeur bouger.
            $status = @(Invoke-Git $Fx.Parent @('status', '--porcelain')) -join "`n"
            ($status -match 'M mcps/internal') | Should -Be $true

            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

            $resetPaths | Should -Contain 'mcps/internal'
            @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname)', 'refs/heads/worker-rescue')) | Should -BeNullOrEmpty
            @(Invoke-Git $Sub @('for-each-ref', '--format=%(refname)', 'refs/heads/worker-rescue')) | Should -BeNullOrEmpty
            $script:RescuedSubmoduleBranches.Count | Should -Be 0
            # #5386 point 2 : le saut est consigne pour le rapport (chemin, pointe, verdict)
            $script:SkippedSubmoduleTips.Count | Should -Be 1
            $script:SkippedSubmoduleTips[0].Path | Should -Be 'mcps/internal'
            $script:SkippedSubmoduleTips[0].Commit | Should -Be $head
            $script:SkippedSubmoduleTips[0].Verdict | Should -Be 'Delivered'

            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'déjà livré \(contenu présent sur origin/main\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'ALREADY DELIVERED \(#5347\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'WORK PRESERVED|RESCUE OK|git push \(rescue\)|REFUSED phantom-pointer revert' })).Count | Should -Be 0
            (@($messages | Where-Object { $_ -match 'PHANTOM POINTER DETECTED' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'Reset-PhantomSubmodulePointers error' })).Count | Should -Be 0
            (@($messages | Where-Object { $_ -match 'carries 2 commit\(s\) not on origin/main' })).Count | Should -Be 1

            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
        }

        It "Commit reellement unique => la branche worker-rescue/* est poussee comme aujourd'hui (#3944 preserve, criterium 1-b)" {
            $Fx  = New-WorkerFixture 'e2e-02-unique'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Sub 'src/unique.txt' "only here`n" 'unique work'
            Add-Commit $Fx.Seed 'other.txt' "x`n" 'main moves on' | Out-Null
            Invoke-Git $Fx.Seed @('push', '--quiet', 'origin', 'main') | Out-Null
            $main = (@(Invoke-Git $Fx.Seed @('rev-parse', 'HEAD'))[-1]).Trim()

            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

            $resetPaths | Should -Contain 'mcps/internal'
            $remoteRescue = @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads/worker-rescue'))
            $remoteRescue.Count | Should -Be 1
            $remoteRescue[0] | Should -Match "^refs/heads/worker-rescue/github-9999-\d{8}-\d{6} $head$"
            $script:RescuedSubmoduleBranches.Count | Should -Be 1
            $script:RescuedSubmoduleBranches[0].Commit | Should -Be $head
            $script:RescuedSubmoduleBranches[0].Path | Should -Be 'mcps/internal'
            $script:SkippedSubmoduleTips.Count | Should -Be 0

            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'WORK PRESERVED \(#3944\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'RESCUE OK \(#3944\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'déjà livré \(contenu présent sur origin/main\)|ALREADY DELIVERED' })).Count | Should -Be 0
            (@($messages | Where-Object { $_ -match 'REFUSED phantom-pointer revert|MARKER' })).Count | Should -Be 0
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
        }

        It "Fichiers livres par squash PUIS un commit unique par-dessus => la branche de sauvetage est poussee (le travail non livre n'est jamais abandonne)" {
            $Fx  = New-WorkerFixture 'e2e-03-mixed'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            Add-Commit $Sub 'src/a.txt' "a`n" 'feature 1' | Out-Null
            Add-Commit $Sub 'src/b.txt' "b`n" 'feature 2' | Out-Null
            Invoke-Git $Fx.Seed @('fetch', '--quiet', $Sub, 'feature') | Out-Null
            Invoke-Git $Fx.Seed @('merge', '--squash', 'FETCH_HEAD') | Out-Null
            Invoke-Git $Fx.Seed @('commit', '--quiet', '-m', 'feature (#1)') | Out-Null
            Invoke-Git $Fx.Seed @('push', '--quiet', 'origin', 'main') | Out-Null
            $head = Add-Commit $Sub 'src/c.txt' "c`n" 'feature 3, not in the merged PR'
            $main = (@(Invoke-Git $Fx.Seed @('rev-parse', 'HEAD'))[-1]).Trim()

            @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent) | Should -Contain 'mcps/internal'

            $remoteRescue = @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads/worker-rescue'))
            $remoteRescue.Count | Should -Be 1
            $remoteRescue[0] | Should -Match " $head$"
            $script:RescuedSubmoduleBranches.Count | Should -Be 1
            $script:SkippedSubmoduleTips.Count | Should -Be 0
            (@(Get-Messages | Where-Object { $_ -match 'déjà livré \(contenu présent sur origin/main\)' })).Count | Should -Be 0
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
        }

        It "Tete d'une PR OUVERTE (branche poussee, non fusionnee) => aucune branche worker-rescue/* ni verrou, pointeur revenu a main (#5386)" {
            $Fx  = New-WorkerFixture 'e2e-04-open-pr-branch'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Sub 'src/open.txt' "open`n" 'work of an open PR'
            # La PR n'est PAS fusionnee : sa branche est seulement poussee sur le distant.
            Invoke-Git $Sub @('push', '--quiet', 'origin', 'refs/heads/feature') | Out-Null
            $main = (@(Invoke-Git $Sub @('rev-parse', 'origin/main'))[-1]).Trim()
            $head | Should -Not -Be $main

            (@(Invoke-Git $Fx.Parent @('status', '--porcelain')) -join "`n") | Should -Match 'M mcps/internal'

            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

            $resetPaths | Should -Contain 'mcps/internal'
            @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname)', 'refs/heads/worker-rescue')) | Should -BeNullOrEmpty
            $script:RescuedSubmoduleBranches.Count | Should -Be 0
            # #5386 point 2 : le saut est consigne pour le rapport (chemin, pointe, verdict)
            $script:SkippedSubmoduleTips.Count | Should -Be 1
            $script:SkippedSubmoduleTips[0].Path | Should -Be 'mcps/internal'
            $script:SkippedSubmoduleTips[0].Commit | Should -Be $head
            $script:SkippedSubmoduleTips[0].Verdict | Should -Be 'OnRemote'

            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'TIP ALREADY ON REMOTE \(#5386\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'WORK PRESERVED|RESCUE OK|git push \(rescue\)|REFUSED phantom-pointer revert|MARKER' })).Count | Should -Be 0
            (@($messages | Where-Object { $_ -match 'déjà livré \(contenu présent sur origin/main\)|ALREADY DELIVERED' })).Count | Should -Be 0
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
        }

        It "Tete publiee uniquement sous refs/pull/9/head => idem (le distant n'expose pas que des branches)" {
            $Fx  = New-WorkerFixture 'e2e-05-pull-ref'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Sub 'src/pr.txt' "pr`n" 'PR head, no work branch pushed'
            Invoke-Git $Sub @('push', '--quiet', 'origin', ("{0}:refs/pull/9/head" -f $head)) | Out-Null
            $main = (@(Invoke-Git $Sub @('rev-parse', 'origin/main'))[-1]).Trim()

            @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent) | Should -Contain 'mcps/internal'

            @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname)', 'refs/heads/worker-rescue')) | Should -BeNullOrEmpty
            @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname)', 'refs/pull')) | Should -Contain 'refs/pull/9/head'
            $script:RescuedSubmoduleBranches.Count | Should -Be 0
            $script:SkippedSubmoduleTips.Count | Should -Be 1
            $script:SkippedSubmoduleTips[0].Commit | Should -Be $head
            $script:SkippedSubmoduleTips[0].Verdict | Should -Be 'OnRemote'
            (@(Get-Messages | Where-Object { $_ -match 'TIP ALREADY ON REMOTE \(#5386\)' })).Count | Should -Be 1
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $main
        }

        It "Distant injoignable => ls-remote echoue, le sauvetage reste la voie sure (#3944 preserve)" {
            $Fx  = New-WorkerFixture 'e2e-06-remote-gone'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('switch', '--quiet', '-c', 'feature', 'origin/main') | Out-Null
            $head = Add-Commit $Sub 'src/lost.txt' "lost`n" 'work that must not be lost'
            Remove-Item -LiteralPath $Fx.Remote -Recurse -Force

            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Parent)

            $resetPaths | Should -Not -Contain 'mcps/internal'
            $script:RescuedSubmoduleBranches.Count | Should -Be 0
            $script:SkippedSubmoduleTips.Count | Should -Be 0
            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'REFUSED phantom-pointer revert' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'WORK PRESERVED \(#3944\)' })).Count | Should -Be 1
            (@($messages | Where-Object { $_ -match 'TIP ALREADY ON REMOTE \(#5386\)' })).Count | Should -Be 0
            ((@(Invoke-Git $Sub @('rev-parse', 'HEAD'))[-1]).Trim()) | Should -Be $head
        }
    }
}
