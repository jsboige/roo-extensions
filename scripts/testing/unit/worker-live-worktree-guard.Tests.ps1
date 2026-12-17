# Tests unitaires -- gardes #5289 de Remove-NestedSubmoduleWorktrees
#
# Mesure (ai-01, 2026-12-10, worker-20261210-114411.log l.41-42) : le worker a retire
# D:/Production/nbcoder/harness-04778b19 -- worktree detachee propre de mcps/internal,
# parent worktree absent -- pendant qu'un scheduler python tournait DEPUIS cet arbre.
# Un `git status --porcelain` propre ne dit rien de ca ; le retrait en --force a
# detruit le code sous les pieds du processus vivant (premier grain = FileNotFoundError).
# Meme arbre perdu le 07/12 (D:/vllm/.tmp/mcps-sched-2069b).
#
# Les protections, dans les DEUX registres (worktree enregistree dans le depot parent
# comme dans le sous-module) :
#   1. `git worktree lock` (ligne `locked` du porcelain) -- le chemin explicite par
#      lequel un proprietaire protege un arbre de production ;
#   2. avant retrait, refuser un arbre sale, et un arbre reference par la ligne de
#      commande d'un processus vivant (Get-WorktreeLiveProcesses, Win32_Process) ;
#   3. -ReportOnly : nommer dans le journal ce qui serait retire, sans rien toucher ;
#   4. le balayage recursif de <sous-module>/.claude/worktrees epargne tout arbre
#      encore enregistre en dessous ; « encore enregistre » se demande a git au moment
#      du balayage, pas a la comptabilite des boucles (rx#5405 round 2).
#
# Syntaxe Pester v5+. Execute en CI par le job `marshall-scripts-pester` (windows-latest).
# Les assertions statiques portent sur le texte du worker (portables) ; le bloc
# comportemental conduit la VRAIE fonction sur un depot jetable -- Windows seulement,
# le job `unit-pester` (ubuntu) saute ces cas sans executer une assertion (rx#5405
# round 2, point 4 de la review 6355877450).
#
# Usage:
#   pwsh -NoProfile -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/worker-live-worktree-guard.Tests.ps1
#   mutations, sans les cas comportementaux : Invoke-Pester -Path <ce fichier> -TagFilter static

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $workerScript = Join-Path $projectRoot "scripts/scheduling/start-claude-worker.ps1"
    $script:content = Get-Content $workerScript -Raw
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')

    # Fenetre = corps de Remove-NestedSubmoduleWorktrees : un motif ailleurs dans le
    # worker ne doit pas pouvoir faire passer ces tests.
    $fnPos = $script:content.IndexOf('function Remove-NestedSubmoduleWorktrees')
    $script:fnBody = if ($fnPos -ge 0) { $script:content.Substring($fnPos) } else { '' }
    $nextFn = $script:fnBody.IndexOf("`nfunction ", 1)
    if ($nextFn -gt 0) { $script:fnBody = $script:fnBody.Substring(0, $nextFn) }

    # Fonctions sous test, extraites par AST -- le worker de 6 000+ lignes n'est jamais execute.
    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($workerScript, [ref]$tokens, [ref]$parseErrors)
    $script:parseErrorCount = @($parseErrors).Count
    $script:fnText = @{}
    foreach ($fnName in 'Get-WorktreeLiveProcesses', 'Remove-WorktreeReparsePoints', 'Remove-NestedSubmoduleWorktrees') {
        $fnAst = $ast.FindAll({
                param($node)
                $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $fnName
            }, $true) | Select-Object -First 1
        if ($fnAst) { $script:fnText[$fnName] = $fnAst.Extent.Text }
    }
    # La sonde sert telle quelle aux deux cas comportementaux du helper (fin de fichier).
    . ([scriptblock]::Create($script:fnText['Get-WorktreeLiveProcesses']))

    # Fenetre ancoree = un branchement et rien que lui : de son `if` (ancre) a la ligne qui
    # le suit (borne exclue). La fenetre a longueur fixe de la ronde 1 (520 caracteres)
    # debordait sur le branchement voisin : le `continue` de la sonde en echec faisait
    # passer l'assertion du branchement "en usage" (Copilot 4926489057).
    # -After : chercher l'ancre apres une autre ancre, quand deux boucles portent la meme
    # ligne (le mode rapport seul existe dans les deux registres).
    function Get-GuardWindow([string]$From, [string]$Before, [string]$After) {
        $searchFrom = 0
        if ($After) {
            $searchFrom = $script:fnBody.IndexOf($After)
            $searchFrom | Should -BeGreaterThan 0 -Because "ancre de depart absente : $After"
        }
        $start = $script:fnBody.IndexOf($From, $searchFrom)
        $start | Should -BeGreaterThan 0 -Because "ancre absente : $From"
        $end = $script:fnBody.IndexOf($Before, $start + $From.Length)
        $end | Should -BeGreaterThan $start -Because "borne absente apres l'ancre : $Before"
        $script:fnBody.Substring($start, $end - $start)
    }

    # Chaque ancre doit exister, et apres la precedente : c'est l'ordre qui protege.
    function Confirm-InOrder {
        param([string[]]$Anchors)
        $previous = -1
        $previousText = '(debut)'
        foreach ($anchor in $Anchors) {
            $pos = $script:fnBody.IndexOf($anchor)
            $pos | Should -BeGreaterThan $previous -Because "'$anchor' doit exister et venir apres '$previousText'"
            $previous = $pos
            $previousText = $anchor
        }
    }

    # Un `continue` en instruction, sur sa propre ligne : la sortie de boucle du garde.
    function Confirm-ContinueStatement([string]$Window) {
        ($Window -match '(?m)^\s+continue\s*$') | Should -Be $true -Because 'le garde doit sortir de la boucle (continue)'
    }

    # --- Depot jetable : git sans reseau, identite de test, aucun autocrlf ---
    function Invoke-Git([string]$Repo, [string[]]$GitArgs) {
        $ErrorActionPreference = 'Continue'
        $out = & git -C $Repo -c core.autocrlf=false -c user.email=test@example.invalid -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1
        $rc = $LASTEXITCODE
        if ($rc -ne 0) { throw "git -C $Repo $($GitArgs -join ' ') a echoue (rc=$rc) : $($out -join ' ')" }
        return $out
    }

    # Le decor de #2123/#5289 : un depot parent, son sous-module `mcps/internal`, et des
    # worktrees dans les deux registres.
    function New-NestedFixture {
        $root = Join-Path ([System.IO.Path]::GetTempPath()) ("nested-5289-" + [guid]::NewGuid().ToString('N'))
        $src = Join-Path $root 'src'
        $parent = Join-Path $root 'parent'
        New-Item -ItemType Directory -Force $src | Out-Null
        Invoke-Git $src @('init', '-q')
        Set-Content -LiteralPath (Join-Path $src 'file.txt') -Value 'v1'
        Invoke-Git $src @('add', 'file.txt')
        Invoke-Git $src @('commit', '-q', '-m', 'init')

        New-Item -ItemType Directory -Force $parent | Out-Null
        Invoke-Git $parent @('init', '-q')
        Set-Content -LiteralPath (Join-Path $parent 'README.txt') -Value 'parent'
        Invoke-Git $parent @('add', 'README.txt')
        Invoke-Git $parent @('commit', '-q', '-m', 'init')
        # Source locale : git >= 2.38.1 refuse file:// pour un sous-module sans cette config.
        Invoke-Git $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', ($src -replace '\\', '/'), 'mcps/internal')
        $sub = Join-Path $parent 'mcps/internal'

        $paths = [ordered]@{}
        $paths.OrphanClean  = Join-Path $root 'orphan-clean'
        $paths.OrphanLocked = Join-Path $root 'orphan-locked'
        $paths.OrphanDirty  = Join-Path $root 'orphan-dirty'
        foreach ($p in $paths.Values) { Invoke-Git $sub @('worktree', 'add', '--detach', '-q', $p) }
        Invoke-Git $sub @('worktree', 'lock', '--reason', 'production tree (test)', $paths.OrphanLocked)
        Set-Content -LiteralPath (Join-Path $paths.OrphanDirty 'uncommitted.txt') -Value 'work'

        # Enregistrees dans le depot PARENT, imbriquees dans le sous-module : le defaut #2123.
        $container = Join-Path $sub '.claude\worktrees'
        New-Item -ItemType Directory -Force $container | Out-Null
        $paths.NestedClean  = Join-Path $container 'wt-nested-clean'
        $paths.NestedDirty  = Join-Path $container 'wt-nested-dirty'
        $paths.NestedLocked = Join-Path $container 'wt-nested-locked'
        foreach ($p in $paths.NestedClean, $paths.NestedDirty, $paths.NestedLocked) {
            Invoke-Git $parent @('worktree', 'add', '--detach', '-q', $p)
        }
        Invoke-Git $parent @('worktree', 'lock', '--reason', 'production tree (test)', $paths.NestedLocked)
        Set-Content -LiteralPath (Join-Path $paths.NestedDirty 'uncommitted.txt') -Value 'work'

        # Enregistree dans le sous-module, sous le conteneur, parent vivant (#2501) :
        # la boucle la garde -- le balayage du conteneur doit la garder aussi.
        $paths.Kept = Join-Path $container 'wt-kept'
        Invoke-Git $sub @('worktree', 'add', '--detach', '-q', $paths.Kept)

        # Relique non enregistree : la seule chose que le balayage a le droit d'emporter.
        $paths.Leftover = Join-Path $container '_leftover'
        New-Item -ItemType Directory -Force $paths.Leftover | Out-Null
        Set-Content -LiteralPath (Join-Path $paths.Leftover 'junk.txt') -Value 'junk'

        return [ordered]@{ Root = $root; Parent = $parent; Sub = $sub; Container = $container; Paths = $paths }
    }

    # La fonction telle qu'elle est dans le worker, son journal capture, aucune ecriture ailleurs.
    function Invoke-NestedCleanup([string]$RepoRoot, [switch]$ReportOnly) {
        $script:capturedLog = New-Object System.Collections.ArrayList
        function Write-Log { param($Message, $Level) [void]$script:capturedLog.Add("[$Level] $Message") }
        . ([scriptblock]::Create($script:fnText['Get-WorktreeLiveProcesses']))
        . ([scriptblock]::Create($script:fnText['Remove-WorktreeReparsePoints']))
        . ([scriptblock]::Create($script:fnText['Remove-NestedSubmoduleWorktrees']))
        if ($ReportOnly) { return (Remove-NestedSubmoduleWorktrees -RepoRoot $RepoRoot -ReportOnly) }
        return (Remove-NestedSubmoduleWorktrees -RepoRoot $RepoRoot)
    }

    # Liste des worktrees d'un depot, en `/` : la forme que git imprime et que la fonction lit.
    function Get-WorktreePaths([string]$Repo) {
        return @((Invoke-Git $Repo @('worktree', 'list', '--porcelain')) |
            Where-Object { "$_" -match '^worktree\s+(.+)$' } |
            ForEach-Object { $Matches[1] -replace '\\', '/' })
    }

    # #5451 : un index corrompu fait echouer `git status --porcelain` (rc=128) sur l'arbre,
    # alors que `git worktree remove --force` reussit (mesure git 2.56.1, 17/12). Le mutant
    # qui lit l'echec comme "propre" detruit donc vraiment l'arbre : le test comportemental
    # qui exige sa survie rougit.
    function Set-BrokenWorktreeIndex([string]$WorktreePath) {
        $gitFile = Join-Path $WorktreePath '.git'
        $gitdir = ((Get-Content -LiteralPath $gitFile -Raw).Trim() -replace '^gitdir:\s*', '') -replace '/', '\'
        [System.IO.File]::WriteAllText((Join-Path $gitdir 'index'), 'not a git index (#5451 test)')
    }
}

Describe "Worker - gardes #5289 : un arbre verrouille, sale ou en cours d'execution survit" -Tag static {

    Context "La fonction ciblee existe et est bien isolee" {

        It "Le worker se parse sans erreur (sinon la fenetre AST est fausse)" {
            $script:parseErrorCount | Should -Be 0
        }

        It "Doit definir Remove-NestedSubmoduleWorktrees" {
            ($script:content -match 'function Remove-NestedSubmoduleWorktrees') | Should -Be $true
        }

        It "Le corps isole doit contenir les deux retraits en --force (sinon la fenetre est fausse)" {
            ($script:fnBody -match 'worktree remove --force ""\$smWtPath""') | Should -Be $true
            ($script:fnBody -match 'worktree remove --force ""\$wtPath""') | Should -Be $true
        }

        It "Doit definir Get-WorktreeLiveProcesses (sonde de processus vivants)" {
            ($script:content -match 'function Get-WorktreeLiveProcesses') | Should -Be $true
        }
    }

    Context "Protection 1 -- git worktree lock, dans le registre du sous-module" {

        It "Doit lire les lignes 'locked' du porcelain du sous-module" {
            ($script:fnBody -match "'\^locked\\b") | Should -Be $true
        }

        It "Doit construire la table des arbres verrouilles" {
            ($script:fnBody -match '\$smLocked\[') | Should -Be $true
        }

        It "Doit sauter un arbre verrouille : le branchement porte son propre continue" {
            $window = Get-GuardWindow -From 'if ($smLocked.ContainsKey($normalizedSmWt))' -Before '$prevPref = $ErrorActionPreference'
            ($window -match 'LOCKED submodule worktree') | Should -Be $true
            ($window -match 'NOT removed') | Should -Be $true
            Confirm-ContinueStatement $window
        }
    }

    Context "Protection 2 -- processus vivant reference par l'arbre, dans le registre du sous-module" {

        It "Doit interroger les processus vivants avant de conclure a l'orphelin" {
            ($script:fnBody -match 'Get-WorktreeLiveProcesses -Path \$smWtPath') | Should -Be $true
            ($script:fnBody -match 'IN USE submodule worktree') | Should -Be $true
        }

        It "Doit sauter l'arbre en usage : le branchement 'en usage' porte son propre continue" {
            # Fenetre = le branchement 'en usage' seul (jusqu'au mode rapport seul) : le
            # `continue` trouve ici ne peut pas etre celui de la sonde en echec.
            $window = Get-GuardWindow -From 'if ($smLiveUsers.Count -gt 0)' -Before 'if ($ReportOnly)'
            ($window -match 'IN USE submodule worktree') | Should -Be $true
            ($window -match 'NOT removed') | Should -Be $true
            ($window -match 'ProcessId -eq -1') | Should -Be $false
            Confirm-ContinueStatement $window
        }

        It "Doit restaurer ErrorActionPreference sur le chemin du saut 'en usage'" {
            $window = Get-GuardWindow -From 'if ($smLiveUsers.Count -gt 0)' -Before 'if ($ReportOnly)'
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
        }

        It "Un echec de la sonde doit bloquer le retrait : le branchement porte son propre continue" {
            $window = Get-GuardWindow -From 'if (@($smLiveUsers | Where-Object { $_.ProcessId -eq -1 }).Count -gt 0)' -Before 'if ($smLiveUsers.Count -gt 0)'
            ($window -match 'NOT removed \(probe failed') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "La sonde est Windows-only et nominative (Win32_Process, exclusion de son propre pid)" {
            ($script:content -match 'Get-CimInstance Win32_Process') | Should -Be $true
            ($script:content -match 'PSEdition -eq ''Desktop''') | Should -Be $true
            ($script:content -match '\$proc\.ProcessId -eq \$PID') | Should -Be $true
        }

        It "Un echec de la sonde rend la sentinelle probe-failed, jamais une liste vide (fail-closed)" {
            ($script:content -match "ProcessId = -1; Name = 'probe-failed'") | Should -Be $true
        }
    }

    Context "L'ordre est ce qui protege -- registre du sous-module" {

        It "Parent vivant (#2501), verrou, salete, sonde, usage, rapport seul, puis seulement le retrait" {
            Confirm-InOrder @(
                'has valid parent'
                'if ($smLocked.ContainsKey($normalizedSmWt))'
                'if ($smWtStatusRc -ne 0)'
                'if ($smWtStatus.Count -gt 0)'
                'Get-WorktreeLiveProcesses -Path $smWtPath'
                'if ($smLiveUsers.Count -gt 0)'
                'WOULD remove -- report only'
                '(parent worktree gone). Removing.'
                'Remove-WorktreeReparsePoints $smWtPath'
                'worktree remove --force ""$smWtPath""'
            )
        }

        It "Le WARN 'Removing' ne doit etre emis qu'APRES tous les gardes" {
            Confirm-InOrder @('Get-WorktreeLiveProcesses -Path $smWtPath', '(parent worktree gone). Removing.')
        }
    }

    Context "Round 2 -- le registre du parent a les memes gardes (rx#5405, review 6355877450 point 2)" {

        It "Doit lire les lignes 'locked' du porcelain du depot parent" {
            ($script:fnBody -match '\$parentLocked\[') | Should -Be $true
            Confirm-InOrder @('$parentPorcelain = @(', '$WorktreeList = @($parentPorcelain', '$parentLocked = @{}')
        }

        It "Un arbre verrouille du parent se lit sur la ligne 'locked' qui suit son chemin" {
            ($script:fnBody -match '(?s)foreach \(\$parentLine in \$parentPorcelain\) \{.*?-match ''\^locked\\b\\s\*\(\.\*\)\$'' -and \$parentCurrent\) \{.*?\$parentLocked\[\(\$parentCurrent -replace ''\\\\'', ''/''\)\] = \$parentReason') | Should -Be $true
        }

        It "La detection d'un worktree imbrique n'annonce pas un retrait" {
            # L'ancienne ligne disait deja '. Removing.' avant toute verification.
            ($script:fnBody -match 'NESTED WORKTREE DETECTED \(#2123\): ''\$wtPath'' inside submodule ''\$smPath''\.') | Should -Be $true
            ($script:fnBody -notmatch '(?m)NESTED WORKTREE DETECTED \(#2123\)[^\r\n]*Removing\.') | Should -Be $true
        }

        It "Doit sauter un worktree imbrique verrouille : le branchement porte son propre continue" {
            $window = Get-GuardWindow -From 'if ($parentLocked.ContainsKey($normalizedWt))' -Before '$prevPref = $ErrorActionPreference'
            ($window -match 'LOCKED nested worktree') | Should -Be $true
            ($window -match 'NOT removed') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Doit sauter un worktree imbrique sale, en restaurant ErrorActionPreference" {
            $window = Get-GuardWindow -From 'if ($wtStatus.Count -gt 0)' -Before '$wtLiveUsers = @('
            ($window -match 'DIRTY nested worktree') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Doit sauter un worktree imbrique quand la sonde echoue (fail-closed)" {
            $window = Get-GuardWindow -From 'if (@($wtLiveUsers | Where-Object { $_.ProcessId -eq -1 }).Count -gt 0)' -Before 'if ($wtLiveUsers.Count -gt 0)'
            ($window -match 'NOT removed \(probe failed') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Doit sauter un worktree imbrique en usage, en restaurant ErrorActionPreference" {
            $window = Get-GuardWindow -From 'if ($wtLiveUsers.Count -gt 0)' -Before 'if ($ReportOnly)'
            ($window -match 'IN USE nested worktree') | Should -Be $true
            ($window -match 'NOT removed') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Doit interroger les processus vivants dans le registre parent aussi" {
            ($script:fnBody -match '\$wtLiveUsers = @\(Get-WorktreeLiveProcesses -Path \$wtPath\)') | Should -Be $true
        }

        It "Detection, verrou, salete, sonde, usage, rapport seul, puis seulement le retrait" {
            Confirm-InOrder @(
                'NESTED WORKTREE DETECTED (#2123)'
                'if ($parentLocked.ContainsKey($normalizedWt))'
                'if ($wtStatusRc -ne 0)'
                'if ($wtStatus.Count -gt 0)'
                'Get-WorktreeLiveProcesses -Path $wtPath'
                'if ($wtLiveUsers.Count -gt 0)'
                'WOULD REMOVE nested worktree'
                'Removing nested worktree (#2123)'
                'Remove-WorktreeReparsePoints $wtPath'
                'worktree remove --force ""$wtPath""'
            )
        }
    }

    Context "Round 2 -- le balayage du conteneur .claude/worktrees du sous-module epargne un arbre encore enregistre" {

        It "Le retrait recursif n'est atteint qu'apres le garde 'encore enregistre' et le mode rapport seul" {
            ($script:fnBody -match '(?s)if \(\$sweepParentRc -ne 0 -or \$sweepSmRc -ne 0\) \{[^}]*NOT cleaned[^}]*\} elseif \(\$keptUnderDir\.Count -gt 0\) \{[^}]*NOT cleaned[^}]*\} elseif \(\$ReportOnly\) \{[^}]*WOULD clean up[^}]*\} elseif \(Remove-WorktreeReparsePoints \$smWtDir\) \{[^}]*Remove-Item -LiteralPath \$smWtDir -Recurse') | Should -Be $true
        }

        It "Les arbres encore enregistres se lisent dans les DEUX registres, redemandes a git apres les boucles" {
            # Mesure (rx#5405 round 2, sonde du 15/12, git 2.56.1) : un `worktree remove
            # --force` qui echoue (fichier tenu ouvert) sort rc=255. Ce que devient alors
            # l'entree du registre, seul git le dit -- pas la comptabilite des boucles.
            ($script:fnBody -match '(?s)\$keptUnderDir = @\(@\(\$sweepParentPorcelain\) \+ @\(\$sweepSmPorcelain\) \|.*?StartsWith\(\$normalizedSmWtDir, \[System\.StringComparison\]::OrdinalIgnoreCase\) -and') | Should -Be $true
            Confirm-InOrder @('worktree remove --force ""$smWtPath""', '$sweepParentPorcelain = @(', '$sweepSmPorcelain = @(', '$keptUnderDir = @(', 'Remove-Item -LiteralPath $smWtDir -Recurse')
        }

        It "En execution, seule la liste de git compte : la comptabilite du rapport sert au rapport seul" {
            ($script:fnBody -match '\(-not \$ReportOnly -or -not \$NamedCandidates\.ContainsKey\(\$_\)\)') | Should -Be $true
        }

        It "Le rapport seul retranche de ce compte les candidats qu'il nomme, et rien d'autre" {
            ([regex]::Matches($script:fnBody, '\$NamedCandidates\[\$\w+\] = \$true')).Count | Should -Be 2
        }

        It "Un echec de liste de worktrees ne se lit pas 'rien d'enregistre' (fail-closed)" {
            ($script:fnBody -match '(?s)git -C ""\$RepoRoot"" worktree list --porcelain 2>&1"\) \|\s*Where-Object \{ \$_ -is \[string\] \}\)\s*\$sweepParentRc = \$LASTEXITCODE') | Should -Be $true
            ($script:fnBody -match '(?s)git --git-dir ""\$smGitDir"" worktree list --porcelain 2>&1"\) \|\s*Where-Object \{ \$_ -is \[string\] \}\)\s*\$sweepSmRc = \$LASTEXITCODE') | Should -Be $true
        }

        It "Le balayage vient apres les deux boucles" {
            Confirm-InOrder @('worktree remove --force ""$smWtPath""', '$smWtDir = Join-Path $fullSmPath', 'Remove-Item -LiteralPath $smWtDir -Recurse')
        }
    }

    Context "Round 2 -- mode rapport seul (#5289, attendu 3)" {

        It "La fonction declare le parametre -ReportOnly" {
            ($script:fnBody -match '(?s)param\(\s*\[string\]\$RepoRoot,.*?\[switch\]\$ReportOnly\s*\)') | Should -Be $true
        }

        It "Le mode rapport seul se termine par un continue, preference restauree, rien de touche (registre du sous-module)" {
            $window = Get-GuardWindow -From 'if ($ReportOnly)' -Before '(parent worktree gone). Removing.' -After 'if ($smLiveUsers.Count -gt 0)'
            ($window -match 'WOULD remove -- report only') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            ($window -match 'Remove-WorktreeReparsePoints') | Should -Be $false
            Confirm-ContinueStatement $window
        }

        It "Le candidat du rapport seul compte comme sorti des registres : sinon le rapport ment sur le balayage" {
            # Mesure (rx#5405 round 2, premier passage de la suite) : sans cette ligne, le
            # candidat restait inscrit 'encore enregistre' et le rapport disait du conteneur
            # 'NOT cleaned' ou l'execution dirait 'Cleaning up'.
            $smWindow = Get-GuardWindow -From 'if ($ReportOnly)' -Before '(parent worktree gone). Removing.' -After 'if ($smLiveUsers.Count -gt 0)'
            $parentWindow = Get-GuardWindow -From 'if ($ReportOnly)' -Before 'Removing nested worktree (#2123)'
            ($smWindow -match '\$NamedCandidates\[\$normalizedSmWt\] = \$true') | Should -Be $true
            ($parentWindow -match '\$NamedCandidates\[\$normalizedWt\] = \$true') | Should -Be $true
        }

        It "Le mode rapport seul se termine par un continue, preference restauree, rien de touche (registre du parent)" {
            $window = Get-GuardWindow -From 'if ($ReportOnly)' -Before 'Removing nested worktree (#2123)'
            ($window -match 'WOULD REMOVE nested worktree') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            ($window -match 'Remove-WorktreeReparsePoints') | Should -Be $false
            Confirm-ContinueStatement $window
        }

        It "L'unique appelant passe le -DryRun du worker : un -DryRun ne retire plus rien" {
            $calls = [regex]::Matches($script:content, 'Remove-NestedSubmoduleWorktrees -RepoRoot[^\r\n]*')
            $calls.Count | Should -Be 1
            $calls[0].Value | Should -Match '-ReportOnly:\$DryRun\s*$'
        }
    }

    Context "Round 3 -- un git status en echec (rc != 0) n'est pas un arbre propre (#5451)" {

        It "Refuse sur rc != 0 dans le registre du parent : WARN nomme, continue, preference restauree" {
            $window = Get-GuardWindow -From 'if ($wtStatusRc -ne 0)' -Before 'if ($wtStatus.Count -gt 0)'
            ($window -match "git status failed for '") | Should -Be $true
            ($window -match '\$wtPath') | Should -Be $true
            ($window -match '\(rc=\$wtStatusRc\) -- NOT removed') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Refuse sur rc != 0 dans le registre du sous-module : WARN nomme, continue, preference restauree" {
            $window = Get-GuardWindow -From 'if ($smWtStatusRc -ne 0)' -Before 'if ($smWtStatus.Count -gt 0)'
            ($window -match "git status failed for '") | Should -Be $true
            ($window -match '\$smWtPath') | Should -Be $true
            ($window -match '\(rc=\$smWtStatusRc\) -- NOT removed') | Should -Be $true
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
            Confirm-ContinueStatement $window
        }

        It "Le chemin sale (rc = 0, sortie non vide) garde sa garde et son message dans les deux registres" {
            $wtDirty = Get-GuardWindow -From 'if ($wtStatus.Count -gt 0)' -Before '$wtLiveUsers = @('
            ($wtDirty -match 'DIRTY nested worktree') | Should -Be $true
            Confirm-ContinueStatement $wtDirty
            $smDirty = Get-GuardWindow -From 'if ($smWtStatus.Count -gt 0)' -Before '# #5289 (2/2)'
            ($smDirty -match 'DIRTY submodule worktree') | Should -Be $true
            Confirm-ContinueStatement $smDirty
        }

        It "Les deux refus rc != 0 viennent avant la sonde de processus et le retrait" {
            Confirm-InOrder @(
                'if ($wtStatusRc -ne 0)'
                'git status failed for ''$wtPath'''
                'if ($wtLiveUsers.Count -gt 0)'
                'Removing nested worktree (#2123)'
                'worktree remove --force ""$wtPath""'
            )
            Confirm-InOrder @(
                'if ($smWtStatusRc -ne 0)'
                'git status failed for ''$smWtPath'''
                'if ($smLiveUsers.Count -gt 0)'
                '(parent worktree gone). Removing.'
                'worktree remove --force ""$smWtPath""'
            )
        }
    }
}

Describe "Worker - gardes #5289 : la fonction sur un depot jetable (Windows seulement)" -Tag behaviour {

    Context "Get-WorktreeLiveProcesses, la sonde" {

        It "Trouve un processus vivant qui reference le chemin, et rien pour un chemin inutilise" {
            # -Skip: est evalue a la decouverte, AVANT BeforeAll : la garde doit vivre ici.
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            $marker = 'C:\wt-5289-marker-' + [guid]::NewGuid().ToString('N')
            $exeName = if ($PSVersionTable.PSEdition -eq 'Desktop') { 'powershell.exe' } else { 'pwsh.exe' }
            $exe = Join-Path $PSHOME $exeName
            $child = Start-Process -FilePath $exe -ArgumentList @(
                '-NoProfile', '-Command', "Start-Sleep -Seconds 30; <# $marker #>"
            ) -WindowStyle Hidden -PassThru
            try {
                $found = @()
                for ($i = 0; $i -lt 10 -and $found.Count -eq 0; $i++) {
                    Start-Sleep -Milliseconds 300
                    $found = @(Get-WorktreeLiveProcesses -Path $marker)
                }
                @($found | Where-Object { $_.ProcessId -eq $child.Id }).Count | Should -Be 1
            }
            finally {
                Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
            }

            $unused = 'C:\wt-5289-unused-' + [guid]::NewGuid().ToString('N')
            @(Get-WorktreeLiveProcesses -Path $unused).Count | Should -Be 0
        }

        It "Un echec de Get-CimInstance rend la sentinelle probe-failed, jamais une liste vide" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            Mock Get-CimInstance { throw 'CIM query failed (rx#5405 test)' }
            $probe = @(Get-WorktreeLiveProcesses -Path 'C:\wt-5289-anything')
            $probe.Count | Should -Be 1
            $probe[0].ProcessId | Should -Be -1
            $probe[0].Name | Should -Be 'probe-failed'
        }
    }

    Context "Remove-NestedSubmoduleWorktrees, les deux registres" {

        It "Retire les deux orphelins propres, garde les six autres, et refuse le balayage du conteneur" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            $f = New-NestedFixture
            try {
                $count = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"

                # Partis : l'orpheline propre du sous-module, l'imbriquee propre du parent.
                (Test-Path -LiteralPath $f.Paths.OrphanClean) | Should -BeFalse
                (Test-Path -LiteralPath $f.Paths.NestedClean) | Should -BeFalse
                $count | Should -Be 2

                # Gardes, chacun pour sa raison, nommee dans le journal.
                foreach ($case in @(
                        @{ Path = $f.Paths.OrphanLocked;  Reason = 'LOCKED submodule worktree' },
                        @{ Path = $f.Paths.OrphanDirty;   Reason = 'DIRTY submodule worktree' },
                        @{ Path = $f.Paths.NestedLocked; Reason = 'LOCKED nested worktree' },
                        @{ Path = $f.Paths.NestedDirty;  Reason = 'DIRTY nested worktree' })) {
                    (Test-Path -LiteralPath $case.Path) | Should -BeTrue -Because $case.Reason
                    ($text | Select-String -Pattern $case.Reason -AllMatches).Matches.Count | Should -BeGreaterThan 0 -Because $case.Reason
                }

                # Le defaut du balayage (Copilot 4926488881) : un arbre garde sous le conteneur
                # y survivait a la boucle et mourait au Remove-Item -Recurse.
                (Test-Path -LiteralPath $f.Paths.Kept) | Should -BeTrue
                (Test-Path -LiteralPath (Join-Path $f.Paths.Kept 'file.txt')) | Should -BeTrue
                (Test-Path -LiteralPath $f.Paths.Leftover) | Should -BeTrue
                ($text | Select-String -Pattern 'Nested worktree directory NOT cleaned.*still registered under it' -AllMatches).Matches.Count | Should -Be 1
                ($text | Select-String -Pattern 'Cleaning up nested worktree directory' -AllMatches).Matches.Count | Should -Be 0

                # Toujours enregistrees : celles qu'on a gardees. Plus enregistrees : les deux parties.
                $subtrees = Get-WorktreePaths $f.Sub
                $subtrees | Should -Contain ($f.Paths.OrphanLocked -replace '\\', '/')
                $subtrees | Should -Contain ($f.Paths.Kept -replace '\\', '/')
                $subtrees | Should -Not -Contain ($f.Paths.OrphanClean -replace '\\', '/')
                $parentTrees = Get-WorktreePaths $f.Parent
                $parentTrees | Should -Contain ($f.Paths.NestedDirty -replace '\\', '/')
                $parentTrees | Should -Not -Contain ($f.Paths.NestedClean -replace '\\', '/')
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Le mode rapport seul nomme les candidats, ne retire rien, et les memmes candidats partent sans lui" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            $f = New-NestedFixture
            try {
                $count = Invoke-NestedCleanup -RepoRoot $f.Parent -ReportOnly
                $text = $script:capturedLog -join "`n"

                $count | Should -Be 0
                foreach ($p in $f.Paths.Values) {
                    (Test-Path -LiteralPath $p) | Should -BeTrue -Because "rapport seul : $p ne doit pas etre touche"
                }
                # Les candidats sont nommes, un par registre.
                ($text | Select-String -Pattern 'ORPHAN SUBMODULE WORKTREE \(#2123\): .*WOULD remove -- report only' -AllMatches).Matches.Count | Should -Be 1
                ($text | Select-String -Pattern 'WOULD REMOVE nested worktree \(#2123\): .*wt-nested-clean' -AllMatches).Matches.Count | Should -Be 1
                # Et rien n'est annonce comme fait (-CaseSensitive : 'NOT removed' n'est pas un retrait).
                ($text | Select-String -CaseSensitive -Pattern '(?m)^\[(WARN|INFO)\] (Removing nested worktree|Removed orphan submodule worktree|Removed nested worktree|Submodule worktree deregistered|Worktree deregistered|Cleaning up nested worktree directory)' -AllMatches).Matches.Count | Should -Be 0
                (Get-WorktreePaths $f.Sub) | Should -Contain ($f.Paths.OrphanClean -replace '\\', '/')
                (Get-WorktreePaths $f.Parent) | Should -Contain ($f.Paths.NestedClean -replace '\\', '/')

                # Temoin : sans le mode rapport seul, les candidats nommes partent.
                $count2 = Invoke-NestedCleanup -RepoRoot $f.Parent
                $count2 | Should -Be 2
                (Test-Path -LiteralPath $f.Paths.OrphanClean) | Should -BeFalse
                (Test-Path -LiteralPath $f.Paths.NestedClean) | Should -BeFalse
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Sans arbre garde sous le conteneur, le balayage emporte la relique -- et seulement en execution" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            $f = New-NestedFixture
            try {
                # Les proprietaires ont vide leur conteneur : plus rien d'enregistre dessous.
                Invoke-Git $f.Parent @('worktree', 'remove', '--force', $f.Paths.NestedDirty)
                Invoke-Git $f.Parent @('worktree', 'unlock', $f.Paths.NestedLocked)
                Invoke-Git $f.Parent @('worktree', 'remove', '--force', $f.Paths.NestedLocked)
                Invoke-Git $f.Sub @('worktree', 'remove', '--force', $f.Paths.Kept)

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent -ReportOnly
                $text = $script:capturedLog -join "`n"
                (Test-Path -LiteralPath $f.Paths.Leftover) | Should -BeTrue
                ($text | Select-String -Pattern 'WOULD clean up nested worktree directory -- report only' -AllMatches).Matches.Count | Should -Be 1

                $count2 = Invoke-NestedCleanup -RepoRoot $f.Parent
                $count | Should -Be 0
                $count2 | Should -Be 3
                (Test-Path -LiteralPath $f.Container) | Should -BeFalse
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Un retrait force qui echoue ne fait pas mentir le balayage : seul git dit ce qui reste enregistre" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'un fichier tenu ouvert bloque la suppression : Windows seulement'
                return
            }
            # Mesure (15/12, git 2.56.1.windows.1) : avec un fichier ignore tenu ouvert, `git
            # status --porcelain` reste vide (l'arbre passe tous les gardes) et `worktree
            # remove --force` sort rc=255 (« failed to delete »). Ce que devient l'entree du
            # registre depend de git : le balayage suit git, il ne suppose aucune des issues.
            $f = New-NestedFixture
            $heldPath = Join-Path $f.Paths.NestedClean 'held-file.txt'
            $handle = $null
            try {
                Invoke-Git $f.Parent @('worktree', 'remove', '--force', $f.Paths.NestedDirty)
                Invoke-Git $f.Parent @('worktree', 'unlock', $f.Paths.NestedLocked)
                Invoke-Git $f.Parent @('worktree', 'remove', '--force', $f.Paths.NestedLocked)
                Invoke-Git $f.Sub @('worktree', 'remove', '--force', $f.Paths.Kept)
                [System.IO.File]::AppendAllText((Join-Path $f.Parent '.git/info/exclude'), "held-file.txt`n")
                [System.IO.File]::WriteAllText($heldPath, 'held')
                @(Invoke-Git $f.Paths.NestedClean @('status', '--porcelain')).Count | Should -Be 0
                $handle = [System.IO.File]::Open($heldPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::None)

                $null = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"
                ($text | Select-String -Pattern 'Worktree deregistered \(directory may remain\)' -AllMatches).Matches.Count | Should -Be 1

                $stillRegistered = (Get-WorktreePaths $f.Parent) -contains ($f.Paths.NestedClean -replace '\\', '/')
                if ($stillRegistered) {
                    # git a garde l'entree : le balayage refuse, et l'arbre enregistre est intact.
                    ($text | Select-String -Pattern 'Nested worktree directory NOT cleaned.*still registered under it' -AllMatches).Matches.Count | Should -Be 1
                    (Test-Path -LiteralPath (Join-Path $f.Paths.NestedClean 'README.txt')) | Should -BeTrue
                    (Test-Path -LiteralPath $f.Paths.Leftover) | Should -BeTrue
                }
                else {
                    # git a sorti l'entree : le dossier est une relique non enregistree, balayee comme avant.
                    ($text | Select-String -Pattern 'Cleaning up nested worktree directory' -AllMatches).Matches.Count | Should -Be 1
                    (Test-Path -LiteralPath $f.Paths.Leftover) | Should -BeFalse
                    (Test-Path -LiteralPath (Join-Path $f.Paths.NestedClean 'README.txt')) | Should -BeFalse
                }
            }
            finally {
                if ($handle) { $handle.Close() }
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Un orphelin propre dont le chemin est dans la ligne de commande d'un processus vivant survit" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            $f = New-NestedFixture
            $live = Join-Path $f.Root 'orphan-live'
            Invoke-Git $f.Sub @('worktree', 'add', '--detach', '-q', $live)
            $exeName = if ($PSVersionTable.PSEdition -eq 'Desktop') { 'powershell.exe' } else { 'pwsh.exe' }
            $child = Start-Process -FilePath (Join-Path $PSHOME $exeName) -ArgumentList @(
                '-NoProfile', '-Command', "Start-Sleep -Seconds 90; <# $live #>"
            ) -WindowStyle Hidden -PassThru
            try {
                $seen = $false
                for ($i = 0; $i -lt 30 -and -not $seen; $i++) {
                    Start-Sleep -Milliseconds 300
                    $seen = @((Get-WorktreeLiveProcesses -Path $live) | Where-Object { $_.ProcessId -eq $child.Id }).Count -gt 0
                }
                $seen | Should -BeTrue -Because 'le temoin vivant doit etre visible de la sonde avant le passage'

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"

                (Test-Path -LiteralPath $live) | Should -BeTrue
                (Test-Path -LiteralPath (Join-Path $live 'file.txt')) | Should -BeTrue
                ($text | Select-String -Pattern 'IN USE submodule worktree' -AllMatches).Matches.Count | Should -Be 1
                (Get-WorktreePaths $f.Sub) | Should -Contain ($live -replace '\\', '/')
                $count | Should -Be 2
            }
            finally {
                Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Un arbre imbrique du parent, propre et en usage par un processus vivant, survit" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            # La meme garde dans le registre du PARENT (review 6355877450, point 2) : cette
            # boucle forcait le retrait d'un arbre imbrique sans aucune verification.
            $f = New-NestedFixture
            $live = Join-Path $f.Container 'wt-nested-live'
            Invoke-Git $f.Parent @('worktree', 'add', '--detach', '-q', $live)
            $exeName = if ($PSVersionTable.PSEdition -eq 'Desktop') { 'powershell.exe' } else { 'pwsh.exe' }
            $child = Start-Process -FilePath (Join-Path $PSHOME $exeName) -ArgumentList @(
                '-NoProfile', '-Command', "Start-Sleep -Seconds 90; <# $live #>"
            ) -WindowStyle Hidden -PassThru
            try {
                $seen = $false
                for ($i = 0; $i -lt 30 -and -not $seen; $i++) {
                    Start-Sleep -Milliseconds 300
                    $seen = @((Get-WorktreeLiveProcesses -Path $live) | Where-Object { $_.ProcessId -eq $child.Id }).Count -gt 0
                }
                $seen | Should -BeTrue -Because 'le temoin vivant doit etre visible de la sonde avant le passage'

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"

                (Test-Path -LiteralPath $live) | Should -BeTrue
                (Test-Path -LiteralPath (Join-Path $live 'README.txt')) | Should -BeTrue
                ($text | Select-String -Pattern 'IN USE nested worktree' -AllMatches).Matches.Count | Should -Be 1
                (Get-WorktreePaths $f.Parent) | Should -Contain ($live -replace '\\', '/')
                $count | Should -Be 2
            }
            finally {
                Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

    Context "Round 3 -- git status en echec : l'arbre survit (#5451)" {

        It "Registre du parent : un worktree imbrique dont git status echoue (rc != 0) survit" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            # #5451 : le garde "sale" etait `rc -eq 0 -and sortie non vide` : un git status
            # en echec (rc != 0) faisait tomber la condition, l'arbre passait pour propre et
            # le retrait --force suivait. Mesure git 2.56.1 (17/12) : index corrompu =>
            # status rc=128, `worktree remove --force` rc=0 -- l'arbre part vraiment.
            # Le mutant qui remet `-eq 0 -and` fait rougir ce test.
            $f = New-NestedFixture
            $rcFail = Join-Path $f.Container 'wt-nested-rcfail'
            try {
                Invoke-Git $f.Parent @('worktree', 'add', '--detach', '-q', $rcFail)
                Set-BrokenWorktreeIndex $rcFail
                & cmd /c "git -C ""$rcFail"" status --porcelain 2>nul"
                $LASTEXITCODE | Should -Not -Be 0 -Because 'le decor du test exige un git status en echec'

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"

                (Test-Path -LiteralPath $rcFail) | Should -BeTrue -Because 'rc != 0 : l arbre doit survivre'
                (Test-Path -LiteralPath (Join-Path $rcFail 'README.txt')) | Should -BeTrue
                ($text | Select-String -Pattern 'git status failed for' -AllMatches).Matches.Count | Should -Be 1
                ($text -match [regex]::Escape(($rcFail -replace '\\', '/'))) | Should -Be $true
                ($text -match '\(rc=\d+\) -- NOT removed') | Should -Be $true
                (Get-WorktreePaths $f.Parent) | Should -Contain ($rcFail -replace '\\', '/')
                # Non-regression #2123 : les candidats propres partent toujours.
                (Test-Path -LiteralPath $f.Paths.NestedClean) | Should -BeFalse
                (Test-Path -LiteralPath $f.Paths.OrphanClean) | Should -BeFalse
                $count | Should -Be 2
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "Registre du sous-module : un orphelin dont git status echoue (rc != 0) survit" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            $f = New-NestedFixture
            $rcFail = Join-Path $f.Root 'orphan-rcfail'
            try {
                Invoke-Git $f.Sub @('worktree', 'add', '--detach', '-q', $rcFail)
                Set-BrokenWorktreeIndex $rcFail
                & cmd /c "git -C ""$rcFail"" status --porcelain 2>nul"
                $LASTEXITCODE | Should -Not -Be 0 -Because 'le decor du test exige un git status en echec'

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent
                $text = $script:capturedLog -join "`n"

                (Test-Path -LiteralPath $rcFail) | Should -BeTrue -Because 'rc != 0 : l arbre doit survivre'
                (Test-Path -LiteralPath (Join-Path $rcFail 'file.txt')) | Should -BeTrue
                ($text | Select-String -Pattern 'git status failed for' -AllMatches).Matches.Count | Should -Be 1
                ($text -match [regex]::Escape(($rcFail -replace '\\', '/'))) | Should -Be $true
                ($text -match '\(rc=\d+\) -- NOT removed') | Should -Be $true
                (Get-WorktreePaths $f.Sub) | Should -Contain ($rcFail -replace '\\', '/')
                (Test-Path -LiteralPath $f.Paths.OrphanClean) | Should -BeFalse
                (Test-Path -LiteralPath $f.Paths.NestedClean) | Should -BeFalse
                $count | Should -Be 2
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }

        It "-ReportOnly nomme l'echec comme les autres refus, dans les deux registres, sans rien toucher" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'la fonction retire de vrais worktrees : Windows seulement'
                return
            }
            $f = New-NestedFixture
            $nestedRcFail = Join-Path $f.Container 'wt-nested-rcfail'
            $orphanRcFail = Join-Path $f.Root 'orphan-rcfail'
            try {
                Invoke-Git $f.Parent @('worktree', 'add', '--detach', '-q', $nestedRcFail)
                Invoke-Git $f.Sub @('worktree', 'add', '--detach', '-q', $orphanRcFail)
                Set-BrokenWorktreeIndex $nestedRcFail
                Set-BrokenWorktreeIndex $orphanRcFail

                $count = Invoke-NestedCleanup -RepoRoot $f.Parent -ReportOnly
                $text = $script:capturedLog -join "`n"

                $count | Should -Be 0
                ($text | Select-String -Pattern 'git status failed for' -AllMatches).Matches.Count | Should -Be 2
                ($text -match [regex]::Escape(($nestedRcFail -replace '\\', '/'))) | Should -Be $true
                ($text -match [regex]::Escape(($orphanRcFail -replace '\\', '/'))) | Should -Be $true
                foreach ($p in @($nestedRcFail, $orphanRcFail, $f.Paths.OrphanClean, $f.Paths.NestedClean)) {
                    (Test-Path -LiteralPath $p) | Should -BeTrue -Because "rapport seul : $p ne doit pas etre touche"
                }
            }
            finally {
                Remove-Item -LiteralPath $f.Root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
