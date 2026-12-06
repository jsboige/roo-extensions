# Tests unitaires — verdict de recevabilité d'une issue au vu de ses derniers
# commentaires (#5155, producteur : start-claude-worker.ps1)
#
# Constat : la boucle de commentaires du worker journalisait « éligible » AU
# MOMENT où elle lisait un marqueur ancien, c'est-à-dire AVANT d'avoir lu les
# commentaires suivants. Un [CLAIMED] récent d'une autre lane, ou un [DISPATCH]
# vers une autre machine, écartait alors l'issue quelques lignes plus bas : le
# journal annonçait un dispatch qui n'existait pas (4 lignes relevées dans le
# journal du 05/12).
#
# Le fix (#5155) : le marqueur ancien est journalisé pour ce qu'il est, et le
# verdict « éligible » est écrit UNE fois, après les gates et la prise du claim.
#
# Syntaxe Pester v5 — exécuté en CI par le job `unit-pester` (#3216) via
# scripts/testing/run-pester-tests.ps1.
#
# Usage :
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-dispatch-verdict.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $modulePath = Join-Path $projectRoot "scripts/scheduling/issue-dispatch-verdict.ps1"
    $workerScript = Join-Path $projectRoot "scripts/scheduling/start-claude-worker.ps1"

    . $modulePath
    $script:WorkerContent = Get-Content $workerScript -Raw

    # Ages figés : le module ne parse aucune date (l'appelant calcule l'âge avec
    # ConvertTo-UtcDateTime, piège culture #2958) — les fixtures portent l'âge.
    $script:OldResult = "[RESULT] by claude on myia-po-2025:roo-extensions at 2026-12-01T00:00:00Z"
    $script:FreshClaim = "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-12-06T19:00:00Z"
    $script:OldClaim = "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-12-06T10:00:00Z"
}

Describe "Verdict de recevabilité d'une issue (#5155)" {

    Context "Comportement du module" {

        It "écarte l'issue et ne produit AUCUNE ligne contenant « éligible » : [RESULT] ancien puis [CLAIMED] récent d'une autre lane" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldResult; ageHours = 48 }
                [pscustomobject]@{ body = $script:FreshClaim; ageHours = 1 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false

            $lines = @($v.Notes) + @($v.VerdictLine)
            @($lines | Where-Object { $_ -match 'éligible' }).Count | Should -Be 0
        }

        It "produit toujours une ligne contenant « éligible » : [RESULT] ancien seul" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldResult; ageHours = 48 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $false
            $v.Eligible | Should -Be $true

            $lines = @($v.Notes) + @($v.VerdictLine)
            @($lines | Where-Object { $_ -match 'éligible' }).Count | Should -Be 1
            $v.VerdictLine | Should -Match 'éligible'
            $v.VerdictLine | Should -Match '5155'
        }

        It "journalise le marqueur ancien pour ce qu'il est — jamais « éligible »" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldResult; ageHours = 48 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.Notes.Count | Should -Be 1
            $v.Notes[0] | Should -Match "\[RESULT\] >24h"
            $v.Notes[0] | Should -Match "n'écarte plus l'issue"
            $v.Notes[0] | Should -Not -Match 'éligible'
        }

        It "[CLAIMED] de plus de 6 h : le claimant est présumé mort, l'issue n'est pas écartée" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldClaim; ageHours = 9 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.Eligible | Should -Be $true
            $v.Notes[0] | Should -Match "claimant présumé mort"
            $v.Notes[0] | Should -Not -Match 'éligible'
        }

        It "[CLAIMED] de moins de 6 h : claim actif, l'issue est écartée" {
            $comments = @(
                [pscustomobject]@{ body = $script:FreshClaim; ageHours = 2 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "[RESULT] de moins de 24 h : traitée récemment, l'issue est écartée" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldResult; ageHours = 3 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "âge inconnu : fail-closed — l'issue est écartée, pas « éligible »" {
            $comments = @(
                [pscustomobject]@{ body = $script:OldResult; ageHours = $null }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "[DISPATCH] vers une autre machine : l'issue est écartée" {
            $comments = @(
                [pscustomobject]@{ body = "[DISPATCH] myia-po-2024"; ageHours = 0 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "[DISPATCH] vers cette machine : l'issue reste recevable" {
            $comments = @(
                [pscustomobject]@{ body = "[DISPATCH] myia-web2"; ageHours = 0 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155

            $v.DispatchedToMe | Should -Be $true
            $v.Eligible | Should -Be $true
        }

        It "aucun commentaire : l'issue reste recevable" {
            $v = Get-IssueCommentVerdict -Comments @() -MachineId 'myia-web2' -IssueNumber 5155

            $v.Eligible | Should -Be $true
            $v.Notes.Count | Should -Be 0
        }
    }

    Context "Câblage dans le worker" {

        It "le worker charge le module" {
            $script:WorkerContent | Should -Match "issue-dispatch-verdict\.ps1"
        }

        It "le worker ne journalise plus aucun marqueur « éligible » dans la boucle" {
            $script:WorkerContent | Should -Not -Match 'éligible à re-dispatch'
            $script:WorkerContent | Should -Not -Match 'claimant présumé mort, éligible'
            # Aucun Write-Log du worker ne porte le mot : le verdict vient du module,
            # écrit une seule fois, après la prise du claim.
            ([regex]::Matches($script:WorkerContent, 'Write-Log[^\r\n]*éligib')).Count | Should -Be 0
        }

        It "le verdict est écrit UNE fois, après la prise du claim" {
            $verdictIdx = $script:WorkerContent.IndexOf('$commentVerdict.VerdictLine')
            $claimIdx = $script:WorkerContent.IndexOf('$ClaimSuccess = Claim-GitHubIssue')

            $verdictIdx | Should -BeGreaterThan 0
            $claimIdx | Should -BeGreaterThan 0
            $verdictIdx | Should -BeGreaterThan $claimIdx
            ([regex]::Matches($script:WorkerContent, '\$commentVerdict\.VerdictLine')).Count | Should -Be 1
        }
    }
}
