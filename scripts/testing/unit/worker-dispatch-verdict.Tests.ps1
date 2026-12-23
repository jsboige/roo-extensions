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
# Revue rx#5180, deux corrections couvertes ici : (1) le module porte un BOM
# UTF-8 — Windows PowerShell 5.1 lit sinon le fichier en ANSI et journalise
# « Ã©ligible » ; (2) une exception sur l'issue B ne laisse plus le verdict de
# l'issue A : le vrai Get-GitHubTask est lancé sur des doublures de ses appels.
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

    # Revue rx#5180 : le vrai module est gardé pour être rappelé depuis la doublure
    # qui lève. Get-GitHubTask est chargé du worker par le chargeur partagé des
    # suites worker (Import-WorkerFunctions.ps1, #5519), dans la doublure
    # ci-dessous et après ses stubs — le script entier ne se charge pas en test
    # (journal, ~/.claude.json, appels gh).
    $script:RealGetIssueCommentVerdict = ${function:Get-IssueCommentVerdict}
    $script:ClaimLane = 'myia-web2:roo-extensions'

    $script:NewTestIssue = {
        param([int]$Number)
        [pscustomobject]@{ number = $Number; title = "Issue $Number"; body = ''; assignees = @(); labels = @() }
    }

    # Lance le VRAI Get-GitHubTask sur une liste d'issues, chaque dépendance
    # remplacée par une doublure ; rend les lignes de journal capturées.
    # -ProcessedNumbers : issues que Test-IssueAlreadyProcessed écarte.
    # -ThrowOnNumbers   : issues pour lesquelles le verdict lève.
    $script:InvokeWorkerGetTask = {
        param([object[]]$Issues, [int[]]$ProcessedNumbers = @(), [int[]]$ThrowOnNumbers = @())
        $script:Captured = [System.Collections.Generic.List[string]]::new()
        $script:Issues = $Issues
        $script:Processed = $ProcessedNumbers
        $script:ThrowOn = $ThrowOnNumbers
        $script:Task = $null

        function gh { }  # Get-GitHubTask commence par vérifier que gh existe
        function Write-Log { param($Message, $Level = 'INFO') $script:Captured.Add("$Level|$Message") }
        function Get-IssueSummary {
            param($Repo, $State, [switch]$NoAssignee, $ExcludeLabels, $MaxCount)
            [pscustomobject]@{ Ok = $true; Items = $script:Issues }
        }
        function Get-IssueComments { param($Repo, $Number) [pscustomobject]@{ Ok = $true; Items = @() } }
        function ConvertTo-UtcDateTime { param($Value) $null }
        function Get-IssueCommentVerdict {
            param($Comments, $MachineId, $IssueNumber)
            if ($script:ThrowOn -contains $IssueNumber) { throw "simulated failure on #$IssueNumber" }
            & $script:RealGetIssueCommentVerdict @PSBoundParameters
        }
        function Test-GitHubIssueLock { param($IssueNumber) $false }
        function Test-IssueAlreadyProcessed { param($IssueNumber) $script:Processed -contains $IssueNumber }
        function Get-IssueProjectFields { param($IssueNumber) [pscustomobject]@{ Machine = ''; Execution = 'worker' } }
        function Test-IssueMachineForeign { param($FieldMachine, $MachineId, $Title) $false }
        function Claim-GitHubIssue {
            param($IssueNumber, $AgentType, $MachineId)
            $script:Captured.Add("CLAIM|#$IssueNumber")
            $true
        }
        function Build-GitHubPrompt { param($IssueNumber, $Title, $Body, $OwnClaimLane) 'PROMPT' }

        # Le VRAI Get-GitHubTask, par le chargeur partagé (#5519), une fois toutes
        # ses dépendances remplacées par les doublures ci-dessus : un appelé du
        # worker ni chargé ni doublé fait échouer le chargement en nommant la paire.
        $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name @('Get-GitHubTask')
        $script:Task = Get-GitHubTask -AgentType 'claude' -MachineId 'myia-web2'
        return @($script:Captured)
    }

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

    Context "Encodage du module (revue rx#5180)" {

        It "le module commence par un BOM UTF-8 (EF BB BF)" {
            # Windows PowerShell 5.1 lit un fichier sans BOM en ANSI : la ligne de verdict
            # partait dans le journal en « Ã©ligible » (mesuré sous 5.1.26100).
            $bytes = [System.IO.File]::ReadAllBytes($modulePath)
            $head = ('{0:x2} {1:x2} {2:x2}' -f $bytes[0], $bytes[1], $bytes[2])
            $head | Should -Be 'ef bb bf'
        }
    }

    Context "Verdict du worker quand le check des commentaires lève (revue rx#5180)" {

        It "sans exception : la ligne du module est écrite une fois, après la prise du claim" {
            $captured = & $script:InvokeWorkerGetTask -Issues @((& $script:NewTestIssue -Number 300))
            $hint = $captured -join ' / '

            $script:Task.issueNumber | Should -Be 300 -Because $hint
            $verdictLines = @($captured | Where-Object { $_ -like 'INFO|*Issue #*' })
            $verdictLines.Count | Should -Be 1 -Because $hint
            $verdictLines[0] | Should -Match 'Issue #300 : éligible au dispatch' -Because $hint

            $claimIdx = [array]::IndexOf($captured, 'CLAIM|#300')
            $verdictIdx = [array]::IndexOf($captured, $verdictLines[0])
            $claimIdx | Should -BeGreaterOrEqual 0 -Because $hint
            $verdictIdx | Should -BeGreaterThan $claimIdx -Because $hint
        }

        It "issue A évaluée puis écartée, exception pour l'issue B : la ligne est celle de B, jamais celle de A" {
            $issues = @((& $script:NewTestIssue -Number 100), (& $script:NewTestIssue -Number 200))
            $captured = & $script:InvokeWorkerGetTask -Issues $issues -ProcessedNumbers 100 -ThrowOnNumbers 200
            $hint = $captured -join ' / '

            $script:Task.issueNumber | Should -Be 200 -Because $hint
            @($captured | Where-Object { $_ -match 'erreur check dispatch' }).Count | Should -Be 1 -Because $hint
            $verdictLines = @($captured | Where-Object { $_ -like 'INFO|*Issue #*' })
            $verdictLines.Count | Should -Be 1 -Because $hint
            $verdictLines[0] | Should -Match 'Issue #200' -Because $hint
            $verdictLines[0] | Should -Not -Match 'Issue #100' -Because $hint
        }

        It "exception sur la première issue évaluée : la ligne n'est pas vide et nomme cette issue" {
            $captured = & $script:InvokeWorkerGetTask -Issues @((& $script:NewTestIssue -Number 200)) -ThrowOnNumbers 200
            $hint = $captured -join ' / '

            $script:Task.issueNumber | Should -Be 200 -Because $hint
            $last = [string]$captured[$captured.Count - 1]
            $last | Should -Match 'Issue #200' -Because $hint
        }
    }

    Context "Reprise après arrêt par la limite de temps (#5708)" {

        It "[RESUME] de la lane porteuse : l'issue n'est PAS écartée, la reprise est possible" {
            $comments = @(
                [pscustomobject]@{ body = "[CLAIMED] by claude on myia-web2:roo-extensions at 2026-12-23T20:00:00Z"; ageHours = 2 }
                [pscustomobject]@{ body = "[RESULT] myia-web2:roo-extensions: INTERRUPTED — stopped by the time limit`n`n[RESUME] lane=myia-web2:roo-extensions branch=wt/5708-web2-x"; ageHours = 1 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5708

            $v.DispatchedToOther | Should -Be $false
            $v.Eligible | Should -Be $true
            $v.Notes -join ' ' | Should -Match 'reprise'
        }

        It "[RESUME] d'une AUTRE lane : l'issue reste écartée (la branche est locale à cette lane)" {
            $comments = @(
                [pscustomobject]@{ body = "[CLAIMED] by claude on myia-web2:roo-extensions at 2026-12-23T20:00:00Z"; ageHours = 2 }
                [pscustomobject]@{ body = "[RESULT] myia-web2:roo-extensions: INTERRUPTED — stopped by the time limit`n`n[RESUME] lane=myia-web2:roo-extensions branch=wt/5708-web2-x"; ageHours = 1 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web1' -IssueNumber 5708

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "un claim posé APRÈS le [RESUME] sur la même machine tient : une autre session a pris l'issue" {
            $comments = @(
                [pscustomobject]@{ body = "[CLAIMED] by claude on myia-ai-01:roo-extensions at 2026-12-23T20:00:00Z"; ageHours = 4 }
                [pscustomobject]@{ body = "[RESULT] myia-ai-01:roo-extensions: INTERRUPTED — stopped by the time limit`n`n[RESUME] lane=myia-ai-01:roo-extensions branch=wt/5708-ai-x"; ageHours = 3 }
                [pscustomobject]@{ body = "[CLAIMED] myia-ai-01:roo-extensions -- interactive session takes it"; ageHours = 1 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-ai-01' -IssueNumber 5708

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }

        It "sans [RESUME], le comportement d'avant est inchangé : [RESULT] récent écarte l'issue" {
            $comments = @(
                [pscustomobject]@{ body = "[RESULT] myia-web2:roo-extensions: INTERRUPTED — stopped by the time limit"; ageHours = 1 }
            )

            $v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5708

            $v.DispatchedToOther | Should -Be $true
            $v.Eligible | Should -Be $false
        }
    }
}
