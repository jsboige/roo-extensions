# Tests unitaires pour les gardes du drainer Vibe-Feeder (review #3518).
# Script sous test : scripts/scheduling/vibe-feeder.ps1
#
# Syntaxe Pester v5 -- execute en CI par le job `unit-pester` (#3216) via
# scripts/testing/run-pester-tests.ps1, sur ubuntu-latest. Assertions
# STATIQUES sur le texte du drainer, comme vibe-worker-noop-guard : le ps1
# cible des chemins Windows (D:\dev\...) et ne s'execute pas sous pwsh Linux.
#
# EXCEPTION : le contexte C3-bis est COMPORTEMENTAL. Il n'execute pas le
# drainer non plus -- il en EXTRAIT les lignes d'eligibilite et les evalue
# contre un depot git jetable. Ces lignes-la ne portent aucun chemin Windows
# (elles ne connaissent que $Grain.worktree / $runtimeDir, que le test pose
# lui-meme), donc elles sont portables sous pwsh Linux.
#
# CE QUE CES TESTS PROUVENT, ET CE QU'ILS NE PROUVENT PAS
# -------------------------------------------------------
# Ils prouvent que chaque garde est TOUJOURS LA, au bon endroit du script --
# c'est une regression, pas une validation. La preuve de COMPORTEMENT a ete
# faite en live sous PowerShell 5.1 Windows (07-08/09) :
#   * dispatch reel -> pickup listener 21 s -> run Mistral -> PR (07/09 23:22Z)
#   * feu naturel   -> NOOP run-in-flight correct (07/09 23:54:49Z)
#   * GDrive coupe  -> success:false detecte, ERROR + exit 1, file NON
#     consommee (08/09 01:04:48Z)
#   * DryRun        -> Read-Queue nouvelle forme + fetch + payload (08/09 01:53Z)
#
# Origine : review ai-01 du 08/09 00:44Z -- "supprimer n'importe laquelle
# (des gardes) laisse les 5 checks verts ; deux gardes statiques auraient rendu
# C1 et C2 immergeables".
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/vibe-feeder-guards.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $feederScript = Join-Path $projectRoot "scripts/scheduling/vibe-feeder.ps1"
    $refreshScript = Join-Path $projectRoot "scripts/scheduling/vibe-refresh-basesha.py"
    $content      = Get-Content $feederScript -Raw
    $refreshContent = Get-Content $refreshScript -Raw
}

Describe "Vibe feeder - gardes du drainer (review #3518)" {

    Context "C1 : le grain poste est consomme (la file est reecrite apres post)" {

        It "reecrit la file via Write-Queue sur QueuePath" {
            ($content -match 'function Write-Queue') | Should -Be $true
            ($content -match '\[System\.IO\.File\]::WriteAllText\(') | Should -Be $true
            ($content -match '\$QueuePath') | Should -Be $true
        }

        It "retire le grain poste, pas un autre" {
            # La consommation cible $g (le grain du tour courant) -- un filtre
            # sur autre chose (hardcode, dernier element) consommerait mal.
            ($content -match '\$grains \| Where-Object \{ \$_\.id -ne \$g\.id \}') | Should -Be $true
        }

        It "preserve le _comment de la file" {
            ($content -match '\$q\._comment') | Should -Be $true
        }

        It "le spawn local precede la consommation du grain (levier 3, burst 30/09)" {
            # Burst 30/09 : le spawn direct est PRIMAIRE (tag [VIBE-DISPATCH]
            # non routable = le post ne peut plus demarrer de run). La
            # consommation ne doit suivre qu'apres un spawn reussi -- jamais
            # l'inverse (grain consomme avant spawn = grain perdu, bug
            # introduit par le levier 2 puis corrige par le 3).
            # (03/10) Marqueur 'Start-Process @spawnArgs' : l'appel est passe
            # en splat pour rendre -WindowStyle conditionnel (Windows-only,
            # rejete sous pwsh/Linux -- cf. harnais sweep en CI). Meme
            # invariant, meme ordre.
            $iSpawn   = $content.IndexOf('Start-Process @spawnArgs')
            $iConsume = $content.IndexOf('Write-Queue -Queue $outObj', $iSpawn)
            $iSpawn | Should -BeGreaterThan 0
            $iConsume | Should -BeGreaterThan $iSpawn
        }

        It "l'echec de spawn preserve le grain (exit 1 avant consommation)" {
            # Sans worker lance, consommer le grain le perdrait : exit 1
            # AVANT toute ecriture de file, le grain sera re-dispatche au
            # tick suivant.
            $iFail    = $content.IndexOf('if (-not $spawnLaunched) { exit 1 }')
            $iConsume = $content.IndexOf('Write-Queue -Queue $outObj', $iFail)
            $iFail | Should -BeGreaterThan 0
            $iConsume | Should -BeGreaterThan $iFail
        }

        It "la consommation vit dans le bloc du grain, avant le post de visibilite" {
            # Le post est visibilite-ONLY (cap 20 s, jamais fatal) : il ne
            # porte plus la consommation. Celle-ci suit le spawn et precede
            # la construction des arguments de post.
            # (03/10) Marqueur splat, cf. test spawn ci-dessus.
            $iSpawn   = $content.IndexOf('Start-Process @spawnArgs')
            $iConsume = $content.IndexOf('Write-Queue -Queue $outObj', $iSpawn)
            $iPost    = $content.IndexOf('$posted = Invoke-RsmAppend', $iConsume)
            $iConsume | Should -BeGreaterThan $iSpawn
            $iPost | Should -BeGreaterThan $iConsume
        }
    }

    Context "C2 : un fetch precede la garde de fraicheur baseSha" {

        It "contient un fetch origin main" {
            ($content -match 'fetch origin main') | Should -Be $true
        }

        It "le fetch est AVANT le rev-parse origin/main" {
            # Sans cet ordre, la garde compare au ref local tel que le dernier
            # processus l'a laisse -- un merge distant passe inapercu.
            $iFetch = $content.IndexOf('fetch origin main')
            $iRev   = $content.IndexOf('rev-parse origin/main')
            $iFetch | Should -BeGreaterThan 0
            $iRev   | Should -BeGreaterThan $iFetch
        }
    }

    Context "C3 : la fraicheur est recalee dans le tick, sans course cron :44 -> :54" {

        It "tente un recalage avant de declarer baseSha perime" {
            $iRefresh = $content.IndexOf('Update-StaleGrainBase')
            $iSkip = $content.IndexOf('baseSha perime')
            $iRefresh | Should -BeGreaterThan 0
            $iSkip | Should -BeGreaterThan $iRefresh
        }

        It "ne recale qu'un worktree propre sans commit propre au grain" {
            ($content -match 'status --porcelain') | Should -Be $true
            ($content -match 'rev-list --count') | Should -Be $true
            ($content -match 'merge-base --is-ancestor') | Should -Be $true
        }

        It "mesure l'eligibilite par rapport a MAIN, pas a l'ancienne base" {
            # `baseSha..HEAD` compte aussi ce que MAIN a pris depuis : un worktree
            # deja fast-forwarde sur main (crash entre reset et persistance) y
            # paraissait "avec commits" et restait refuse indefiniment.
            ($content -match 'rev-list --count "\$OriginMain\.\.HEAD"') | Should -Be $true
            ($content -match 'rev-list --count "\$\(\$Grain\.baseSha\)\.\.HEAD"') | Should -Be $false
        }

        It "ne juge pas l'eligibilite sur un code retour git perime" {
            # Deux appels git se suivent : le code retour du premier doit etre
            # capture avant que le second ne l'ecrase.
            ($content -match '\$rcDirty = \$LASTEXITCODE') | Should -Be $true
            ($content -match '\$rcDirty -ne 0') | Should -Be $true
        }

        It "persiste le nouveau baseSha dans la file avant le post" {
            $iQueueRefresh = $content.IndexOf('$Grain.baseSha = $OriginMain')
            $iPost = $content.IndexOf('$posted = Invoke-RsmAppend')
            $iQueueRefresh | Should -BeGreaterThan 0
            $iPost | Should -BeGreaterThan $iQueueRefresh
            ($content -match 'Write-Queue') | Should -Be $true
        }
    }

    Context "C3-bis : le predicat d'eligibilite, exerce sur un vrai depot" {

        # Les tests C3 ci-dessus sont des contrats de SOURCE : ils verifient que la
        # bonne expression est ecrite au bon endroit. Ils passeraient encore si
        # l'expression etait juste a la lettre et fausse au sens. Ce contexte-ci
        # extrait les lignes du drainer et les EXECUTE contre un depot jetable --
        # c'est la seule forme qui rougit quand la mesure change de referentiel.

        It "accepte un worktree deja fast-forwarde sur main, refuse un commit propre ou un arbre sale" {
            # $ErrorActionPreference = 'Continue' pendant la plomberie git : sous
            # PowerShell 5.1 la moindre ligne de stderr native devient une erreur
            # TERMINANTE quand la preference vaut 'Stop', et le harnais echoue
            # alors a la place de la garde. Restauree dans le finally.
            $savedEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-elig-" + [guid]::NewGuid().ToString('N').Substring(0,8))
            try {
                New-Item -ItemType Directory -Path $root -Force | Out-Null
                $repo = Join-Path $root 'runtime'
                & git init -q --initial-branch=main $repo
                & git -C $repo config user.email 't@t'
                & git -C $repo config user.name 't'
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'base'
                & git -C $repo add f.txt
                & git -C $repo commit -qm base
                $oldBase = (& git -C $repo rev-parse HEAD).Trim()
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'main-advanced'
                & git -C $repo commit -qam advance
                $mainSha = (& git -C $repo rev-parse HEAD).Trim()

                $lines  = $content -split "`n"
                $lDirty = ($lines | Where-Object { $_ -match '^\s*\$dirty = \(git ' }   | Select-Object -First 1)
                $lRc    = ($lines | Where-Object { $_ -match '^\s*\$rcDirty = ' }       | Select-Object -First 1)
                $lAhead = ($lines | Where-Object { $_ -match '^\s*\$ahead = \(git ' }   | Select-Object -First 1)
                $lIf    = ($lines | Where-Object { $_ -match '^\s*if \(\$dirty -or ' }  | Select-Object -First 1)
                $lDirty | Should -Not -BeNullOrEmpty
                $lRc    | Should -Not -BeNullOrEmpty
                $lAhead | Should -Not -BeNullOrEmpty
                $lIf    | Should -Not -BeNullOrEmpty
                $cond = [regex]::Match($lIf, '^\s*if \((.+)\)\s*\{\s*$').Groups[1].Value
                $cond | Should -Not -BeNullOrEmpty

                $OriginMain = $mainSha
                $Grain = [pscustomobject]@{ worktree = $repo; baseSha = $oldBase }

                # (1) arbre propre, deja sur main, base ANCIENNE dans la file :
                #     c'est l'etat exact laisse par un kill entre le reset --hard et
                #     la persistance du baseSha. Mesure contre l'ancienne base il
                #     paraissait "avec commits" et restait refuse a chaque tick.
                Invoke-Expression $lDirty; Invoke-Expression $lRc; Invoke-Expression $lAhead
                (Invoke-Expression $cond) | Should -Be $false

                # (2) le worktree porte un commit a lui : le refus tient (fail-closed).
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'grain-work'
                & git -C $repo commit -qam grain
                Invoke-Expression $lDirty; Invoke-Expression $lRc; Invoke-Expression $lAhead
                (Invoke-Expression $cond) | Should -Be $true

                # (3) arbre sale sans commit : le refus tient aussi.
                & git -C $repo reset -q --hard $mainSha
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'edit-non-commit'
                Invoke-Expression $lDirty; Invoke-Expression $lRc; Invoke-Expression $lAhead
                (Invoke-Expression $cond) | Should -Be $true
            }
            finally {
                $ErrorActionPreference = $savedEap
                if (Test-Path $root) { Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue }
            }
        }

        It "refuse une base qui n'est pas ancetre de main, et accepte celle qui l'est" {
            $savedEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-anc-" + [guid]::NewGuid().ToString('N').Substring(0,8))
            try {
                New-Item -ItemType Directory -Path $root -Force | Out-Null
                $repo = Join-Path $root 'runtime'
                & git init -q --initial-branch=main $repo
                & git -C $repo config user.email 't@t'
                & git -C $repo config user.name 't'
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'base'
                & git -C $repo add f.txt
                & git -C $repo commit -qm base
                $oldBase = (& git -C $repo rev-parse HEAD).Trim()
                & git -C $repo checkout -q -b side
                Set-Content -Path (Join-Path $repo 'g.txt') -Value 'side'
                & git -C $repo add g.txt
                & git -C $repo commit -qm side
                $sideSha = (& git -C $repo rev-parse HEAD).Trim()
                & git -C $repo checkout -q main
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'main-advanced'
                & git -C $repo commit -qam advance
                $mainSha = (& git -C $repo rev-parse HEAD).Trim()

                $lAnc = ($content -split "`n" | Where-Object { $_ -match 'merge-base --is-ancestor' } | Select-Object -First 1)
                $lAnc | Should -Not -BeNullOrEmpty

                $runtimeDir = $repo
                $OriginMain = $mainSha

                # Base sur une branche laterale : hors de l'ascendance de main.
                $Grain = [pscustomobject]@{ baseSha = $sideSha }
                Invoke-Expression $lAnc
                $LASTEXITCODE | Should -Not -Be 0

                # Controle negatif : la vraie ancienne base EST ancetre -> la garde
                # se tait. Sans ce cas, un git casse ferait passer le cas ci-dessus.
                $Grain = [pscustomobject]@{ baseSha = $oldBase }
                Invoke-Expression $lAnc
                $LASTEXITCODE | Should -Be 0
            }
            finally {
                $ErrorActionPreference = $savedEap
                if (Test-Path $root) { Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue }
            }
        }
    }

    Context "C4 : le refresh ne supprime pas un grain au payload non reconnu" {

        It "utilise targetPath comme contrat structure avant les heuristiques de payload" {
            ($refreshContent -match 'grain\.get\("targetPath"\)') | Should -Be $true
        }

        It "conserve explicitement un grain dont la cible est inconnue" {
            ($refreshContent -match 'cible inconnue conservee') | Should -Be $true
            ($refreshContent -match 'if not target:\s+keep\.append\(grain\)') | Should -Be $true
        }
    }

    Context "W2 : worktree add idempotent si la branche survit au remove" {

        It "teste l'existence de la branche avant le -b" {
            ($content -match 'branch --list \$branch') | Should -Be $true
        }

        It "possede le repli sans -b sur branche existante" {
            # Distinct du createur 'worktree add $wt -b $branch $base' : le
            # repli attache $wt DIRECTEMENT a $branch (adjacents).
            ($content -match 'worktree add \$wt \$branch') | Should -Be $true
        }
    }

    Context "W3 - branche survivante perimee, ids de grain recycles (#4847)" {

        # Mesure 28/11 : 28 grains sur 113 auraient rattache une branche de
        # septembre ou du 23/11. Ce contexte EXECUTE Resolve-GrainBranch, extraite
        # du drainer, contre un depot jetable -- comme C3-bis.

        It "Prepare-Worktree consulte Resolve-GrainBranch avant le rattachement" {
            $iResolve = $content.IndexOf('Resolve-GrainBranch -Branch $branch')
            $iAttach  = $content.IndexOf('worktree add $wt $branch')
            $iResolve | Should -BeGreaterThan 0
            $iAttach  | Should -BeGreaterThan $iResolve
        }

        It "rattache, realigne, archive ou refuse selon ce que porte la branche" {
            $savedEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-stale-" + [guid]::NewGuid().ToString('N').Substring(0,8))
            try {
                New-Item -ItemType Directory -Path $root -Force | Out-Null
                $repo = Join-Path $root 'runtime'
                & git init -q --initial-branch=main $repo
                & git -C $repo config user.email 't@t'
                & git -C $repo config user.name 't'
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'september'
                & git -C $repo add f.txt
                & git -C $repo commit -qm september
                $old = (& git -C $repo rev-parse HEAD).Trim()
                Set-Content -Path (Join-Path $repo 'f.txt') -Value 'fresh-main'
                & git -C $repo commit -qam fresh
                $base = (& git -C $repo rev-parse HEAD).Trim()

                $start = $content.IndexOf('function Resolve-GrainBranch')
                $start | Should -BeGreaterThan 0
                $end = $content.IndexOf("`n}", $start)
                $end | Should -BeGreaterThan $start
                function Write-FeederLog { param($Level, $Text) }
                Invoke-Expression $content.Substring($start, $end - $start + 2)
                $runtimeDir = $repo

                # (1) la branche contient la base : rattachee, tete inchangee.
                & git -C $repo branch fresh $base
                Resolve-GrainBranch -Branch fresh -Base $base -GrainId t1 | Should -Be 'attach'
                (& git -C $repo rev-parse fresh).Trim() | Should -Be $base

                # (2) en retard, sans commit propre : realignee sur la base.
                & git -C $repo branch behind $old
                Resolve-GrainBranch -Branch behind -Base $base -GrainId t2 | Should -Be 'attach'
                (& git -C $repo rev-parse behind).Trim() | Should -Be $base

                # (3) commit propre hors de la base : archivee, aucun commit perdu.
                & git -C $repo checkout -q -b own $old
                Set-Content -Path (Join-Path $repo 'g.txt') -Value 'grain-work'
                & git -C $repo add g.txt
                & git -C $repo commit -qm own
                $ownTip = (& git -C $repo rev-parse HEAD).Trim()
                & git -C $repo checkout -q main
                Resolve-GrainBranch -Branch own -Base $base -GrainId t3 | Should -Be 'create'
                (& git -C $repo branch --list own) | Should -BeNullOrEmpty
                (& git -C $repo rev-parse ("archive/own-" + $ownTip.Substring(0,10))).Trim() | Should -Be $ownTip

                # (4) perimee mais sortie dans un autre worktree : refus, rien ne bouge.
                & git -C $repo branch busy $old
                & git -C $repo worktree add -q (Join-Path $root 'busy') busy
                $r = Resolve-GrainBranch -Branch busy -Base $base -GrainId t4
                [string]::IsNullOrEmpty($r) | Should -Be $true
                (& git -C $repo rev-parse busy).Trim() | Should -Be $old
            }
            finally {
                $ErrorActionPreference = $savedEap
                if (Test-Path $root) { Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue }
            }
        }
    }

    Context "W4 - arbre clairseme sur les dossiers cibles (pression disque D:, 29/11)" {

        # Un arbre complet pese ~1,6 Gio ; le worker ne lit que ses cibles, leurs
        # jumeaux et scripts/. Ce contexte EXECUTE Get-GrainTargetPaths et
        # Set-GrainSparse, extraites du drainer, contre un depot jetable.

        It "Prepare-Worktree clairseme apres chacun des deux worktree add" {
            $start = $content.IndexOf('function Prepare-Worktree')
            $start | Should -BeGreaterThan 0
            $body = $content.Substring($start, $content.IndexOf("`n}", $start) - $start)
            ([regex]::Matches($body, 'Set-GrainSparse -Grain \$Grain -Worktree \$wt')).Count | Should -Be 2
        }

        It "garde cibles, jumeaux et scripts, committe l'arbre entier, retombe sur l'arbre complet" {
            $savedEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-sparse-" + [guid]::NewGuid().ToString('N').Substring(0,8))
            try {
                New-Item -ItemType Directory -Path $root -Force | Out-Null
                $repo = Join-Path $root 'runtime'
                & git init -q --initial-branch=main $repo
                & git -C $repo config user.email 't@t'
                & git -C $repo config user.name 't'
                foreach ($f in @('README.md', 'scripts/notebook_tools/a.py', 'Nb/A/x.ipynb', 'Nb/A/x-Python.ipynb', 'Nb/B/y.ipynb', 'slides/s.md')) {
                    $p = Join-Path $repo $f
                    New-Item -ItemType Directory -Path (Split-Path $p -Parent) -Force | Out-Null
                    Set-Content -Path $p -Value $f
                }
                & git -C $repo add -A
                & git -C $repo commit -qm init

                function Write-FeederLog { param($Level, $Text) }
                foreach ($fn in @('function Get-GrainTargetPaths', 'function Get-FreeGiB', 'function Test-DiskRoom', 'function Set-GrainSparse', 'function Confirm-GrainTargets')) {
                    $start = $content.IndexOf($fn)
                    $start | Should -BeGreaterThan 0
                    $end = $content.IndexOf("`n}", $start)
                    Invoke-Expression $content.Substring($start, $end - $start + 2)
                }

                # Garde d'espace ouverte pour (1)-(4) ; (5) la ferme.
                $MinFreeGiB = 0
                $script:DiskGuard = $null

                # (1) cible lue dans le bloc targetPath, rien apres `worktree:`.
                $wt = Join-Path $root 'g1'
                & git -C $repo worktree add -q $wt -b wt/g1 main
                $payload = "x`ntargetPath:`n- Nb/A/x.ipynb`nworktree: $wt`nbranch: wt/g1`n- Nb/B/y.ipynb"
                Set-GrainSparse -Grain ([pscustomobject]@{ id = 'g1'; payload = $payload }) -Worktree $wt | Should -Be $true
                Test-Path (Join-Path $wt 'Nb/A/x.ipynb') | Should -Be $true
                Test-Path (Join-Path $wt 'Nb/A/x-Python.ipynb') | Should -Be $true
                Test-Path (Join-Path $wt 'scripts/notebook_tools/a.py') | Should -Be $true
                Test-Path (Join-Path $wt 'README.md') | Should -Be $true
                Test-Path (Join-Path $wt 'Nb/B/y.ipynb') | Should -Be $false
                Test-Path (Join-Path $wt 'slides') | Should -Be $false
                (& git -C $wt status --porcelain) | Should -BeNullOrEmpty
                Test-Path (Join-Path $repo 'slides/s.md') | Should -Be $true

                # (2) le commit ne porte que l'edition, l'arbre committe reste entier.
                Set-Content -Path (Join-Path $wt 'Nb/A/x.ipynb') -Value 'edited'
                & git -C $wt add -A
                & git -C $wt commit -qm edit
                (& git -C $wt diff --name-only HEAD~1 HEAD) | Should -Be 'Nb/A/x.ipynb'
                @(& git -C $wt ls-tree -r --name-only HEAD).Count | Should -Be 6

                # (3) sans cible lisible, chemin hors depot ou cible racine absente : arbre complet.
                $i = 0
                foreach ($bad in @("x`nrien", "targetPath:`n- ../A/x.ipynb`nworktree: w", "targetPath:`n- C:/A/x.ipynb`nworktree: w", "targetPath:`n- top.ipynb`nworktree: w")) {
                    $i++
                    $wt2 = Join-Path $root "bad$i"
                    & git -C $repo worktree add -q $wt2 -b "wt/bad$i" main
                    Set-GrainSparse -Grain ([pscustomobject]@{ id = "bad$i"; payload = $bad }) -Worktree $wt2 | Should -Be $true
                    Test-Path (Join-Path $wt2 'slides/s.md') | Should -Be $true
                }

                # (4) cible absente de l'arbre clairseme : clairsemage retire.
                $wt3 = Join-Path $root 'g3'
                & git -C $repo worktree add -q $wt3 -b wt/g3 main
                Set-GrainSparse -Grain ([pscustomobject]@{ id = 'g3'; payload = "targetPath:`n- Nb/C/z.ipynb`nworktree: $wt3" }) -Worktree $wt3 | Should -Be $true
                Test-Path (Join-Path $wt3 'slides/s.md') | Should -Be $true
                (& git -C $wt3 status --porcelain) | Should -BeNullOrEmpty
                $script:DiskGuard | Should -BeNullOrEmpty

                # (5) meme cas sous la garde : le repli sur l'arbre complet est refuse,
                # l'arbre reste clairseme, le grain n'est pas pret ; garde rouverte,
                # le controle du chemin "deja present" retombe sur l'arbre complet.
                $MinFreeGiB = 1e9
                $wt4 = Join-Path $root 'g4'
                & git -C $repo worktree add -q $wt4 -b wt/g4 main
                $g4 = [pscustomobject]@{ id = 'g4'; payload = "targetPath:`n- Nb/C/z.ipynb`nworktree: $wt4" }
                Set-GrainSparse -Grain $g4 -Worktree $wt4 | Should -Be $false
                $script:DiskGuard | Should -Be 'low'
                Test-Path (Join-Path $wt4 'slides/s.md') | Should -Be $false
                (& git -C $wt4 config --get core.sparseCheckout) | Should -Be 'true'
                (& git -C $wt4 status --porcelain) | Should -BeNullOrEmpty
                $MinFreeGiB = 0
                Confirm-GrainTargets -Grain $g4 -Worktree $wt4 | Should -Be $true
                Test-Path (Join-Path $wt4 'slides/s.md') | Should -Be $true
            }
            finally {
                $ErrorActionPreference = $savedEap
                if (Test-Path $root) { Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue }
            }
        }

        It "garde d'espace ok au-dessus du seuil, basse en dessous" {
            function Write-FeederLog { param($Level, $Text) }
            foreach ($fn in @('function Get-FreeGiB', 'function Test-DiskRoom')) {
                $start = $content.IndexOf($fn)
                $start | Should -BeGreaterThan 0
                Invoke-Expression $content.Substring($start, $content.IndexOf("`n}", $start) - $start + 2)
            }
            $tmp = [System.IO.Path]::GetTempPath()
            Get-FreeGiB -Path $tmp | Should -BeGreaterThan 0
            $MinFreeGiB = 0
            Test-DiskRoom -Path $tmp -GrainId 't' | Should -Be 'ok'
            $MinFreeGiB = 1e9
            Test-DiskRoom -Path $tmp -GrainId 't' | Should -Be 'low'
        }

        # Chemins Windows (lettre de lecteur, UNC) : hors Windows, ce sont des noms
        # relatifs resolus sous le repertoire courant, donc un libre lisible. Le
        # feeder ne tourne que sous Windows (tache planifiee, PS 5.1).
        It "garde d'espace aveugle sur un lecteur absent et une racine UNC" -Skip:($env:OS -ne 'Windows_NT') {
            function Write-FeederLog { param($Level, $Text) }
            foreach ($fn in @('function Get-FreeGiB', 'function Test-DiskRoom')) {
                $start = $content.IndexOf($fn)
                $start | Should -BeGreaterThan 0
                Invoke-Expression $content.Substring($start, $content.IndexOf("`n}", $start) - $start + 2)
            }
            # Lecteur absent et racine UNC : libre illisible, jamais ok ni basse.
            $used = @([System.IO.DriveInfo]::GetDrives() | ForEach-Object { $_.Name.Substring(0, 1).ToUpper() })
            $letters = @('Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z' | Where-Object { $used -notcontains $_ })
            $letters.Count | Should -BeGreaterThan 0
            $absent = '{0}:\x\g1' -f $letters[0]
            Get-FreeGiB -Path $absent | Should -BeNullOrEmpty
            Test-DiskRoom -Path $absent -GrainId 't' | Should -Be 'blind'
            Test-DiskRoom -Path '\\no-such-host-w4\share\g1' -GrainId 't' | Should -Be 'blind'
        }

        It "la garde precede la creation, couvre le chemin deja present, et arrete le tick" {
            $start = $content.IndexOf('function Prepare-Worktree')
            $body = $content.Substring($start, $content.IndexOf("`n}", $start) - $start)
            $guard = $body.IndexOf('Test-DiskRoom -Path $wt')
            $guard | Should -BeGreaterThan $body.IndexOf('worktree deja present')
            $guard | Should -BeLessThan $body.IndexOf('git -C $runtimeDir worktree add')
            $body | Should -Match '\$room -ne ''ok''\) \{ \$script:DiskGuard = \$room; return \$false \}'
            $body | Should -Match '(?s)worktree deja present.{0,400}Confirm-GrainTargets -Grain \$Grain -Worktree \$wt'
            # Le repli `sparse-checkout disable` n'est atteint qu'apres la garde.
            $start = $content.IndexOf('function Confirm-GrainTargets')
            $confirm = $content.Substring($start, $content.IndexOf("`n}", $start) - $start)
            $confirm.IndexOf('Test-DiskRoom') | Should -BeGreaterThan 0
            $confirm.IndexOf('Test-DiskRoom') | Should -BeLessThan $confirm.IndexOf('sparse-checkout disable')
            # Boucle principale : aveugle = exit 1, basse = NOOP sans re-mesure.
            $content | Should -Match '(?s)if \(\$script:DiskGuard -eq ''blind''\) \{.{0,300}?exit 1'
            $content | Should -Match '(?s)if \(\$script:DiskGuard -eq ''low''\) \{.{0,300}?exit 0'
        }
    }

    Context "Verdict de post a 3 jambes (durci apres le faux succes 08/09 01:02Z)" {

        It "exige success:true dans le texte de la reponse" {
            # GDrive coupe rend success:false DANS LE TEXTE sans isError --
            # sans cette jambe le drainer croit le post reussi.
            ($content -match "\`"success\`"\s*:\s*true") | Should -Be $true
        }

        It "la recence in-flight se lit sur l'horodatage de ligne, pas le mtime" {
            # Le heartbeat de tick rafraichit le mtime d'un fichier a marqueurs
            # historiques -> faux 'en vol' perpetuel (mesure 08/09 00:57Z). Le
            # tri par LastWriteTime pour CHOISIR le dernier log reste legitime ;
            # c'est sa COMPARAISON au cut qui etait le bug.
            ($content -match 'Parse\(\$Matches\[1\]') | Should -Be $true
            ($content -match 'LastWriteTime\s*-(gt|ge|lt|le)') | Should -Be $false
        }
    }

    Context "Logging resilient aux verrous de lecture (mesure 08/09 03:15Z)" {

        It "l'Add-Content du log est retry-able (-ErrorAction Stop dans un try)" {
            # EAP=Continue avale l'IOException de partage : 3 lignes perdues en
            # direct, un feu entier sans trace. Le Stop local capture l'echec.
            ($content -match 'Add-Content -Path \$logFile -Value \$line -Encoding utf8 -ErrorAction Stop') | Should -Be $true
        }

        It "un fichier de repli recueille la ligne quand le log reste verrouille" {
            ($content -match '\$logFile\.sidecar') | Should -Be $true
        }

        It "deux tentatives avant le repli" {
            ($content -match 'foreach \(\$attempt in 1\.\.2\)') | Should -Be $true
        }
    }

    Context "C5 : le post est visibilite-only, le spawn direct est le dispatch (leviers 2+3, burst 30/09)" {

        # SUPERSEDE la garde relecture du 13/09 : le post n'est plus le
        # mecanisme de dispatch (tag [VIBE-DISPATCH] non routable -- le
        # listener ne le voit pas), donc un timeout de post ne peut plus
        # provoquer ni run double ni repli heurtant un lock. Le spawn local
        # par fichier payload est PRIMAIRE et inconditionnel par grain ; le
        # post, cap 20 s, n'est qu'une trace de visibilite jamais fatale.
        # La relecture Test-WakeDelivered est conservee comme fonction mais
        # retiree du flux (plus aucune decision a porter).

        It "possede une fonction de verification par relecture" {
            ($content -match 'function Test-WakeDelivered') | Should -Be $true
        }

        It "la relecture lit l'intercom du meme dashboard que le post" {
            # Un read sur une autre section/canal ne pourrait jamais y voir
            # le message qui vient d'etre poste.
            ($content -match "section = 'intercom'; intercomLimit = 12") | Should -Be $true
            # #5342 : une lecture markdown sert 8 000 caracteres par defaut. Le
            # marqueur d'un message non servi serait lu comme « non livre ».
            ($content -match "intercomLimit = 12; maxChars = 0") | Should -Be $true
        }

        It "le post est un tag NON ROUTABLE [VIBE-DISPATCH] (visibilite seule)" {
            # Levier 2 (30/09) : le listener ne doit PAS voir ce post comme
            # un wake (cooldown 5 min sinon, double-run possible) -- le
            # spawn direct est le seul dispatch, le post n'est que trace.
            ($content -match 'content = "\[VIBE-DISPATCH\] \$payload"') | Should -Be $true
            ($content -match "tags = @\('INFO', 'vibe-feeder', 'vibe-dispatch'\)") | Should -Be $true
        }

        It "le payload fichier garde le tag [WAKE-VIBE] interne (contrat driver)" {
            # Le driver vibe-acp exige le tag [WAKE-VIBE] dans le payload ;
            # le fichier passe au worker (-MessagePayloadFile) le porte, le
            # post dashboard non.
            ($content -match 'content\s+= "\[WAKE-VIBE\] \$payload"') | Should -Be $true
        }

        It "le post est cap 20 s et jamais fatal" {
            # Visibilite-only : l'echec du post ne doit ni consommer ni
            # bloquer -- le grain est deja en execution par le spawn. Le
            # bloc WARN est ancre sur SA ligne (pas sur un "} else {"
            # anonyme -- le fichier en contient d'autres, plus haut).
            ($content -match 'Invoke-RsmAppend -AppendOptions \$appendArgs -TimeoutSec 20') | Should -Be $true
            $warnBlock = [regex]::Match($content, '(?s)Write-FeederLog -Level ''WARN'' -Text \("post visibilite.*?\r?\n\s*\}').Value
            $warnBlock | Should -Not -BeNullOrEmpty
            ($warnBlock -match 'exit') | Should -Be $false
        }

        It "plus de decision de relecture dans le flux (Test-WakeDelivered non appele)" {
            # Levier 3 : le post ne pouvant plus demarrer de run (tag non
            # routable), la relecture n'a plus de decision a porter. La
            # fonction reste definie (reutilisabilite, regle no-deletion),
            # mais aucune branche du flux ne l'appelle.
            ($content -match 'function Test-WakeDelivered') | Should -Be $true
            ($content -match 'if \(Test-WakeDelivered') | Should -Be $false
            ($content -match '= Test-WakeDelivered') | Should -Be $false
        }
    }

    Context "C6 : eviction feeder-level par discriminant de generation (#3755, reliquat #3643)" {

        # PR #3643 ajoutait l'eviction dans refresh-vibe-queue.py -- mais
        # seulement en passe 2, qui ne s'execute que si la passe 1 a trouve
        # la file vide. Un grain livre etait REPOSTE avant que l'eviction
        # ait la parole (cout : 0,56 $ de NOOP sur g1-genai le 14/09). #3755
        # ajoute une eviction en passe 1 du feeder, cle sur wtHead -- SHA de
        # tete du worktree capturee par l'organe au moment ou le grain est
        # pose en file, comparee au HEAD reel avant chaque repost.

        It "consulte le champ wtHead sur le grain" {
            ($content -match '\$g\.wtHead') | Should -Be $true
        }

        It "compare wtHead au HEAD reel du worktree (pas a origin/main)" {
            # Le discriminant est strictement local : deux lectures git, pas
            # d'appel reseau, pas de Python, pas de gh. C'est precisement ce
            # qui rend la garde operante en passe 1 sans dependre du refresh.
            $evictBlock = [regex]::Match($content, '(?s)if \(\$g\.PSObject\.Properties\[.wtHead.\].*?continue\s*\n').Value
            $evictBlock | Should -Not -BeNullOrEmpty
            ($evictBlock -match '\$currentHead\s+-ne\s+\$g\.wtHead') | Should -Be $true
            ($evictBlock -match 'rev-parse HEAD') | Should -Be $true
        }

        It "reecrit la file avec le grain filtre sur eviction" {
            # L'eviction doit consommer le grain du tour, sinon il reste en
            # tete et le tick suivant le re-poste. Meme contrat que la branche
            # 'poste OK' et 'livre malgre timeout' (C1, C5).
            $evictBlock = [regex]::Match($content, '(?s)if \(\$g\.PSObject\.Properties\[.wtHead.\].*?continue\s*\n').Value
            ($evictBlock -match 'Write-Queue -Queue \$outObj') | Should -Be $true
            ($evictBlock -match 'Where-Object \{ \$_\.id -ne \$g\.id \}') | Should -Be $true
        }

        It "l'eviction est AVANT Update-StaleGrainBase et AVANT le post" {
            # Tout autre ordre rouvre la classe de replay que #3755 ferme :
            # un grain livre passerait par Update-StaleGrainBase (qui ne voit
            # que la baseSha, pas la generation) puis serait poste avant que
            # l'eviction ne parle.
            $iEvict = $content.IndexOf('EVICT ')
            $iStale = $content.IndexOf('Update-StaleGrainBase -Grain $g')
            $iPost  = $content.IndexOf('Invoke-RsmAppend -AppendOptions')
            $iEvict  | Should -BeGreaterThan 0
            $iStale  | Should -BeGreaterThan $iEvict
            $iPost   | Should -BeGreaterThan $iEvict
        }

        It "court-circuite sur grain legacy sans wtHead" {
            # Les grains queues AVANT #3755 n'ont pas de champ wtHead :
            # la garde doit se taire pour eux (laissons l'organe les
            # reecrire au prochain refresh) sans casser le tick.
            ($content -match '\$g\.PSObject\.Properties\[.wtHead.\]') | Should -Be $true
            ($content -match '\$g\.wtHead -and ') | Should -Be $true
        }
    }

    Context "C7 : le post [VIBE-DISPATCH] est gated derriere -PostVisibility, OFF par defaut (review ai-01 08:57Z #3953)" {

        # Incident 30/09 06:08:44Z : ce post a ecrit la tete NUL de
        # workspace-CoursIA (Invoke-RsmAppend lisant une reservation DriveFS
        # non hydratee puis reecrivant le fichier). Le switch reste OFF
        # jusqu'a livraison du correctif RSM (full rewrite depuis PG quand
        # la tete du fichier est illisible/NUL). Re-armement : ajouter
        # -PostVisibility a l'appel schtask du feeder.

        It "le parametre switch existe, sans valeur par defaut (off)" {
            ($content -match '\[switch\]\$PostVisibility') | Should -Be $true
        }

        It "Invoke-RsmAppend n'est appele que sous la garde if (`$PostVisibility)" {
            # L'appel doit vivre DANS le bloc de la garde : sans le switch,
            # aucune execution n'atteint Invoke-RsmAppend.
            $guardBlock = [regex]::Match($content, '(?s)if \(\$PostVisibility\) \{.*?Invoke-RsmAppend -AppendOptions.*?\n\s*\}').Value
            $guardBlock | Should -Not -BeNullOrEmpty
            # L'appel figure exactement une fois, dans la garde (pas d'appel inconditionnel residuel).
            ([regex]::Matches($content, 'Invoke-RsmAppend -AppendOptions')).Count | Should -Be 1
        }

        It "la branche off logue DESACTIVE et ne touche pas au dashboard" {
            $offBlock = [regex]::Match($content, "(?s)\} else \{\s*\r?\n\s*Write-FeederLog[^\r\n]*DESACTIVE[^\r\n]*\r?\n\s*\}").Value
            $offBlock | Should -Not -BeNullOrEmpty
            ($offBlock -match 'Invoke-RsmAppend') | Should -Be $false
        }
    }

    Context "C8 : la consommation apres spawn survit a un autre ecrivain de la file (#4946)" {

        # Write-Queue refuse de publier (QUEUE_CHANGED) si la file a change
        # depuis la lecture. Apres un spawn reussi, le grain doit quand meme
        # quitter la file : le point de consommation relit la nouvelle file
        # et y retire $g.id, au lieu d'ecraser l'autre ecrivain ou de laisser
        # le grain en file pour un second dispatch.

        BeforeAll {
            $iSpawn = $content.IndexOf('Start-Process @spawnArgs')
            $consumeBlock = [regex]::Match($content.Substring($iSpawn), "(?s)try \{\s*Write-Queue -Queue \`$outObj.*?\n        \}\r?\n").Value
        }

        It "le Write-Queue de consommation est enveloppe d'un catch QUEUE_CHANGED" {
            $consumeBlock | Should -Not -BeNullOrEmpty
            $consumeBlock | Should -Match "-notlike 'QUEUE_CHANGED\*'\) \{ throw \}"
        }

        It "le catch relit la file et y retire le grain lance" {
            $consumeBlock | Should -Match '\$fresh = Read-Queue'
            $consumeBlock | Should -Match '@\(\$fresh\.grains\) \| Where-Object \{ \$_\.id -ne \$g\.id \}'
            $consumeBlock | Should -Match '\$queueReread = \$true'
        }

        It "une relecture illisible arrete le tick au lieu de continuer sur la vue perimee" {
            $consumeBlock | Should -Match '(?s)if \(-not \$fresh\) \{.*?exit 1'
        }

        It "apres relecture, le tick s'arrete au dispatch courant" {
            ($content -match 'if \(\$dispatched -ge \$Budget -or \$queueReread\) \{ exit 0 \}') | Should -Be $true
            ($content -match '\$queueReread = \$false\r?\nfor \(\$pass = 1') | Should -Be $true
        }
    }
}
