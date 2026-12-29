<#
.SYNOPSIS
    Plafond de stock des arbres de grain Vibe (#5541) -- comportement et cablage.

.DESCRIPTION
    Le feeder borne le NOMBRE d'arbres de grain presents (stock, pas debit) :
    au plafond, aucune creation ; le feeder ne retire rien.

    Ce que ces tests prouvent :
      * le census compte les arbres de grain PRESENTS dont la PR n'est pas
        fusionnee, crees a partir de la date de reference ;
      * au plafond, le census renvoie 'at-cap' ; un grain sous le plafond,
        'ok' (donc une creation) ;
      * les arbres anterieurs a la date de reference ne comptent pas (ils
        relevent du recyclage, pas de ce plafond) ;
      * un registre present mais illisible = plafond AVEUGLE ('blind') ;
      * le feeder branche le plafond AVANT tout `worktree add` ;
      * la liste des grains fusionnes (recyclables, avec preuve) est rendue,
        la plus ancienne d'abord.

    Le census est exerce par `scripts/scheduling/vibe-grain-ceiling.ps1`,
    dot-source par le feeder. Il est BEHAVIORAL : la sonde de date de creation
    est injectable (une date de creation n'est pas forgeable sur disque).

    Usage:
      pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/vibe-feeder-grain-ceiling.Tests.ps1 -Output Detailed"
#>

BeforeAll {
    $script:projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:feederPath  = Join-Path $script:projectRoot 'scripts/scheduling/vibe-feeder.ps1'
    $script:helperPath  = Join-Path $script:projectRoot 'scripts/scheduling/vibe-grain-ceiling.ps1'
    . $script:helperPath
    $script:feeder = Get-Content $script:feederPath -Raw

    # --- fixtures : un registre et des arbres de grain ---
    $script:Root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-cap-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $script:Root -Force | Out-Null

    $script:Trees = @{}
    foreach ($id in @('g-new-1', 'g-new-2', 'g-new-3', 'g-old-1', 'g-merged-1', 'g-merged-2', 'g-absent-1', 'g-undated-1')) {
        $p = Join-Path $script:Root ("wt-" + $id)
        if ($id -ne 'g-absent-1') { New-Item -ItemType Directory -Path $p -Force | Out-Null }
        $script:Trees[$id] = $p
    }

    # Date de creation SIMULEE par arbre : la date de creation d'un repertoire
    # n'est pas forgeable, la sonde est donc injectee.
    $script:Created = @{
        'g-new-1'    = [datetime]'2026-12-29T08:00:00Z'
        'g-new-2'    = [datetime]'2026-12-29T09:00:00Z'
        'g-new-3'    = [datetime]'2026-12-29T10:00:00Z'
        'g-old-1'    = [datetime]'2026-12-20T08:00:00Z'
        'g-merged-1' = [datetime]'2026-12-29T11:00:00Z'
        'g-merged-2' = [datetime]'2026-12-29T12:00:00Z'
        'g-absent-1' = [datetime]'2026-12-29T13:00:00Z'
    }
    $script:Probe = {
        param($path)
        foreach ($k in $script:Created.Keys) {
            if ($script:Trees[$k] -eq $path) { return $script:Created[$k] }
        }
        return [datetime]::MinValue
    }

    function New-LedgerFile {
        param([string]$Name, [object[]]$Grains)
        $obj = [ordered]@{
            _comment = 'fixture'
            epoch    = '2026-12-07T00:00:00Z'
            grains   = [ordered]@{}
        }
        foreach ($g in $Grains) { $obj.grains[$g.id] = $g }
        $path = Join-Path $script:Root $Name
        [System.IO.File]::WriteAllText($path, ($obj | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))
        return $path
    }

    $script:NewGrain = {
        param([string]$Id, [string]$State, [string]$Dispatched)
        [ordered]@{
            id         = $Id
            state      = $State
            dispatched = $Dispatched
            worktree   = $script:Trees[$Id]
            branch     = "wt/$Id"
            base       = ('0' * 40)
        }
    }

    $script:Ref = [datetime]'2026-12-29T00:00:00Z'
}

AfterAll {
    if ($script:Root -and (Test-Path -LiteralPath $script:Root)) {
        Remove-Item -LiteralPath $script:Root -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Describe 'Vibe feeder - plafond de stock des arbres de grain (#5541)' {

    Context 'C1 : le census compte les arbres presents, PR non fusionnee, depuis la date de reference' {

        It 'compte 3 arbres recents et ignore l arbre anterieur a la date de reference' {
            $ledger = New-LedgerFile -Name 'census.json' -Grains @(
                (& $script:NewGrain 'g-new-1'    'HELD'    '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-new-2'    'CHECKPOINT' '2026-12-29T09:05:00Z')
                (& $script:NewGrain 'g-new-3'    'PR_OPEN' '2026-12-29T10:05:00Z')
                (& $script:NewGrain 'g-old-1'    'HELD'    '2026-12-20T08:05:00Z')
                (& $script:NewGrain 'g-absent-1' 'HELD'    '2026-12-29T13:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.State | Should -Be 'ok'
            $census.Count | Should -Be 3      # g-absent-1 n'a pas d'arbre ; g-old-1 est anterieur
        }

        It 'un arbre fusionne ne compte pas au plafond' {
            $ledger = New-LedgerFile -Name 'census-merged.json' -Grains @(
                (& $script:NewGrain 'g-new-1' 'HELD'   '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-merged-1' 'MERGED' '2026-12-29T11:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.Count | Should -Be 1
        }
    }

    Context 'C2 : au plafond, aucune creation ; un grain sous le plafond, une creation' {

        It 'au plafond, le census renvoie at-cap' {
            $ledger = New-LedgerFile -Name 'at-cap.json' -Grains @(
                (& $script:NewGrain 'g-new-1' 'HELD' '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-new-2' 'HELD' '2026-12-29T09:05:00Z')
                (& $script:NewGrain 'g-new-3' 'HELD' '2026-12-29T10:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 3 -CreationProbe $script:Probe
            $census.State | Should -Be 'at-cap'
            $census.Count | Should -Be 3
            $census.Note | Should -Match '3/3'
        }

        It 'un grain sous le plafond renvoie ok (une creation est possible)' {
            $ledger = New-LedgerFile -Name 'below-cap.json' -Grains @(
                (& $script:NewGrain 'g-new-1' 'HELD' '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-new-2' 'HELD' '2026-12-29T09:05:00Z')
                (& $script:NewGrain 'g-new-3' 'HELD' '2026-12-29T10:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 4 -CreationProbe $script:Probe
            $census.State | Should -Be 'ok'
            $census.Count | Should -Be 3
        }
    }

    Context 'C3 : le registre illisible est un plafond AVEUGLE' {

        It 'un registre corrompu renvoie blind' {
            $path = Join-Path $script:Root 'corrupt.json'
            [System.IO.File]::WriteAllText($path, '{ "grains": ', [System.Text.UTF8Encoding]::new($false))
            $census = Get-GrainTreeCensus -LedgerPath $path -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.State | Should -Be 'blind'
        }

        It 'un registre absent ne compte aucun grain (aucun grain enregistre)' {
            $census = Get-GrainTreeCensus -LedgerPath (Join-Path $script:Root 'absent.json') -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.State | Should -Be 'ok'
            $census.Count | Should -Be 0
        }
    }

    Context 'C4 : la liste des grains fusionnes, la plus ancienne d abord' {

        It 'rend les grains fusionnes presents, tries par date de dispatch croissante' {
            $ledger = New-LedgerFile -Name 'merged-list.json' -Grains @(
                (& $script:NewGrain 'g-merged-2' 'MERGED' '2026-12-29T12:05:00Z')
                (& $script:NewGrain 'g-merged-1' 'MERGED' '2026-12-29T11:05:00Z')
                (& $script:NewGrain 'g-new-1'    'HELD'   '2026-12-29T08:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            @($census.Merged).Count | Should -Be 2
            $census.Merged[0].Id | Should -Be 'g-merged-1'
            $census.Merged[1].Id | Should -Be 'g-merged-2'
        }
    }

    Context 'C6 : ce qui REMPLIT le plafond, et la date illisible' {

        It 'rend le compte par etat (l operateur sait ou agir)' {
            $ledger = New-LedgerFile -Name 'by-state.json' -Grains @(
                (& $script:NewGrain 'g-new-1' 'HELD'       '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-new-2' 'CHECKPOINT' '2026-12-29T09:05:00Z')
                (& $script:NewGrain 'g-new-3' 'PR_OPEN'    '2026-12-29T10:05:00Z')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.Count | Should -Be 3
            $census.ByState['HELD'] | Should -Be 1
            $census.ByState['CHECKPOINT'] | Should -Be 1
            $census.ByState['PR_OPEN'] | Should -Be 1
        }

        It 'un arbre PRESENT dont la date est illisible compte au plafond' {
            # g-undated-1 a un repertoire sur le disque mais aucune date de
            # creation connue (la sonde rend MinValue) et aucun dispatch :
            # l'arbre existe, il compte -- sinon le plafond perdrait de vue un
            # arbre reel.
            $ledger = New-LedgerFile -Name 'undated.json' -Grains @(
                (& $script:NewGrain 'g-undated-1' 'HELD' '')
            )
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.Count | Should -Be 1
            $census.Undated | Should -Be 1
        }
    }

    Context 'C5 : le feeder branche le plafond avant toute creation' {

        It 'declare le plafond et sa date de reference en dur' {
            ($script:feeder -match '\[int\]\$MaxGrainTrees = 40') | Should -Be $true
            ($script:feeder -match "\[string\]\`$MaxGrainTreesFrom = '2026-12-29'") | Should -Be $true
            # Une date calculee ("aujourd'hui 00:00Z") remettrait le compte a zero
            # chaque nuit : la reference est une constante.
            ($script:feeder -match 'Get-Date[^)]*MaxGrainTreesFrom') | Should -Be $false
        }

        It 'appelle le plafond AVANT le worktree add' {
            $iGuard = $script:feeder.IndexOf('Test-GrainTreeCeiling -GrainId $Grain.id')
            $iAdd   = $script:feeder.IndexOf('worktree add $wt')
            $iGuard | Should -BeGreaterThan 0
            $iAdd   | Should -BeGreaterThan 0
            $iGuard | Should -BeLessThan $iAdd
        }

        It 'refuse la creation au plafond et rend la liste des grains fusionnes' {
            ($script:feeder -match "plafond de stock : \{0\} grain\(s\) recyclable\(s\) avec preuve") | Should -Be $true
            ($script:feeder -match 'NOOP: plafond de stock atteint') | Should -Be $true
            ($script:feeder -match "\$script:TreeCeiling -eq 'at-cap'") | Should -Be $true
        }

        It 'le feeder refuse de tourner sans le helper du census (fail closed)' {
            ($script:feeder -match "helper introuvable") | Should -Be $true
        }
    }

    Context 'C7 : regle HELD -- branche poussee + arbre propre = recycle comme un fusionne' {

        BeforeAll {
            # Un vrai depot git (origin nue + arbres) pour exercer la sonde par
            # defaut : une branche poussee se lit sur origin, pas sur une fixture.
            $script:GitRoot = Join-Path $script:Root 'held-git'
            New-Item -ItemType Directory -Path $script:GitRoot -Force | Out-Null
            $script:Origin = Join-Path $script:GitRoot 'origin.git'
            $script:Base = Join-Path $script:GitRoot 'base'
            $script:GitOk = $false
            try {
                git init --bare $script:Origin 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) { throw 'bare init' }
                git init $script:Base 2>$null | Out-Null
                git -C $script:Base checkout -b main 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:Base 'README.md'), "base`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:Base add README.md 2>$null | Out-Null
                git -C $script:Base -c user.name=t -c user.email=t@t commit -m 'base' 2>$null | Out-Null
                git -C $script:Base remote add origin $script:Origin 2>$null | Out-Null
                git -C $script:Base push -u origin main 2>$null | Out-Null
                $script:GitOk = ($LASTEXITCODE -eq 0)

                # 1) poussee + propre
                $script:WtClean = Join-Path $script:GitRoot 'wt-clean'
                git -C $script:Base worktree add $script:WtClean -b wt/vibe-g-held-1 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtClean 'a.txt'), "travail`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:WtClean add a.txt 2>$null | Out-Null
                git -C $script:WtClean -c user.name=t -c user.email=t@t commit -m 'grain' 2>$null | Out-Null
                git -C $script:WtClean push -u origin wt/vibe-g-held-1 2>$null | Out-Null

                # 2) poussee puis sale
                $script:WtDirty = Join-Path $script:GitRoot 'wt-dirty'
                git -C $script:Base worktree add $script:WtDirty -b wt/vibe-g-held-2 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtDirty 'b.txt'), "travail`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:WtDirty add b.txt 2>$null | Out-Null
                git -C $script:WtDirty -c user.name=t -c user.email=t@t commit -m 'grain' 2>$null | Out-Null
                git -C $script:WtDirty push -u origin wt/vibe-g-held-2 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtDirty 'b.txt'), "modifie non commite`n", [System.Text.UTF8Encoding]::new($false))

                # 3) jamais poussee
                $script:WtUnpushed = Join-Path $script:GitRoot 'wt-unpushed'
                git -C $script:Base worktree add $script:WtUnpushed -b wt/vibe-g-held-3 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtUnpushed 'c.txt'), "travail`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:WtUnpushed add c.txt 2>$null | Out-Null
                git -C $script:WtUnpushed -c user.name=t -c user.email=t@t commit -m 'grain' 2>$null | Out-Null

                # 4) poussee puis un commit local en plus (origin en retard)
                $script:WtAhead = Join-Path $script:GitRoot 'wt-ahead'
                git -C $script:Base worktree add $script:WtAhead -b wt/vibe-g-held-4 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtAhead 'd.txt'), "travail`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:WtAhead add d.txt 2>$null | Out-Null
                git -C $script:WtAhead -c user.name=t -c user.email=t@t commit -m 'grain' 2>$null | Out-Null
                git -C $script:WtAhead push -u origin wt/vibe-g-held-4 2>$null | Out-Null
                [System.IO.File]::WriteAllText((Join-Path $script:WtAhead 'e.txt'), "pas pousse`n", [System.Text.UTF8Encoding]::new($false))
                git -C $script:WtAhead add e.txt 2>$null | Out-Null
                git -C $script:WtAhead -c user.name=t -c user.email=t@t commit -m 'local' 2>$null | Out-Null
            } catch {
                $script:GitOk = $false
            }
        }

        It 'la sonde par defaut : branche poussee a la tete du HEAD local, arbre propre -> recyclable' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $p = Test-GrainHeldRecyclable -Worktree $script:WtClean -Branch 'wt/vibe-g-held-1'
            $p.Recyclable | Should -Be $true
            $p.RemoteSha | Should -Be $p.LocalSha
            $p.Reason | Should -Match 'branche poussee'
        }

        It 'la sonde par defaut : arbre sale -> pas recyclable' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $p = Test-GrainHeldRecyclable -Worktree $script:WtDirty -Branch 'wt/vibe-g-held-2'
            $p.Recyclable | Should -Be $false
            $p.Reason | Should -Match 'arbre sale'
        }

        It 'la sonde par defaut : branche jamais poussee -> pas recyclable' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $p = Test-GrainHeldRecyclable -Worktree $script:WtUnpushed -Branch 'wt/vibe-g-held-3'
            $p.Recyclable | Should -Be $false
            $p.Reason | Should -Match 'non poussee'
        }

        It 'la sonde par defaut : origin en retard sur le HEAD local -> pas recyclable' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $p = Test-GrainHeldRecyclable -Worktree $script:WtAhead -Branch 'wt/vibe-g-held-4'
            $p.Recyclable | Should -Be $false
            $p.Reason | Should -Match 'travail local non pousse'
        }

        It 'un HELD recycle ne compte pas et entre dans la liste recyclable avec sa preuve' {
            $ledger = New-LedgerFile -Name 'held-recycled.json' -Grains @(
                (& $script:NewGrain 'g-new-1' 'HELD' '2026-12-29T08:05:00Z')
                (& $script:NewGrain 'g-new-2' 'HELD' '2026-12-29T09:05:00Z')
            )
            $probe = {
                param($wt, $branch)
                if ($wt -eq $script:Trees['g-new-1']) {
                    return [pscustomobject]@{ Recyclable = $true; Reason = 'branche poussee abc = HEAD local, arbre propre' }
                }
                return [pscustomobject]@{ Recyclable = $false; Reason = 'branche non poussee' }
            }
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe -HeldProbe $probe
            $census.Count | Should -Be 1
            $census.Held | Should -Be 1
            @($census.Merged).Count | Should -Be 1
            $census.Merged[0].Id | Should -Be 'g-new-1'
            $census.Merged[0].State | Should -Be 'HELD'
            $census.Merged[0].Proof | Should -Match 'branche poussee'
        }

        It 'la sonde HELD n est jamais consultee pour un etat autre que HELD' {
            $ledger = New-LedgerFile -Name 'held-other-state.json' -Grains @(
                (& $script:NewGrain 'g-new-2' 'CHECKPOINT' '2026-12-29T09:05:00Z')
            )
            $probe = { param($wt, $branch) return [pscustomobject]@{ Recyclable = $true; Reason = 'branche poussee abc' } }
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe -HeldProbe $probe
            $census.Count | Should -Be 1
            $census.Held | Should -Be 0
        }

        It 'le census par defaut recycle un HELD dont la branche est poussee et l arbre propre (vrai depot)' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $grain = [ordered]@{
                id         = 'g-held-1'
                state      = 'HELD'
                dispatched = '2026-12-29T08:05:00Z'
                worktree   = $script:WtClean
                branch     = 'wt/vibe-g-held-1'
                base       = ('0' * 40)
            }
            $ledger = New-LedgerFile -Name 'held-real.json' -Grains @($grain)
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.Count | Should -Be 0
            $census.Held | Should -Be 1
            @($census.Merged).Count | Should -Be 1
            $census.Merged[0].Id | Should -Be 'g-held-1'
            $census.Merged[0].State | Should -Be 'HELD'
        }

        It 'le census par defaut compte le HELD qui n est pas pousse (vrai depot)' {
            if (-not $script:GitOk) { Set-ItResult -Skipped -Because 'git indisponible pour la fixture'; return }
            $grain = [ordered]@{
                id         = 'g-held-3'
                state      = 'HELD'
                dispatched = '2026-12-29T08:05:00Z'
                worktree   = $script:WtUnpushed
                branch     = 'wt/vibe-g-held-3'
                base       = ('0' * 40)
            }
            $ledger = New-LedgerFile -Name 'held-real-unpushed.json' -Grains @($grain)
            $census = Get-GrainTreeCensus -LedgerPath $ledger -From $script:Ref -Max 40 -CreationProbe $script:Probe
            $census.Count | Should -Be 1
            $census.Held | Should -Be 0
        }
    }
}
