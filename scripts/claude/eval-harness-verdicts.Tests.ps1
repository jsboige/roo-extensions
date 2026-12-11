# eval-harness-verdicts.Tests.ps1 — garde : un run storm-guardé ne doit pas lire comme PASS.
#
# Régression gardée ici (mesurée le 2026-10-08 sur ai-01) : le backend d'embeddings a rendu
# 500, le storm guard a tiré, chaque scénario a court-circuité au vert, et le wrapper a
# résumé le run « 7 PASS / 0 FAIL » avec exit 0 — un banc qui n'a rien mesuré qui rapporte un
# succès. Les fixtures ci-dessous recréent cette forme de log (marqueurs de fichier vitest +
# marqueur [INCONCLUSIVE] sous son entête de flux).
#
# Exécution : pwsh -NoProfile -File scripts/testing/run-pester-tests.ps1 -Path scripts/claude/eval-harness-verdicts.Tests.ps1

BeforeAll {
    $script:HelperPath = Join-Path $PSScriptRoot 'eval-harness-verdicts.ps1'
    $script:WrapperPath = Join-Path $PSScriptRoot 'run-eval-harness.ps1'
    . $script:HelperPath

    # Les quatre scénarios de la fixture, dans l'ordre du $scenarioMap du wrapper.
    $script:AllFiles = @(
        'roosync-search.eval.test.ts'
        'codebase-search.eval.test.ts'
        'conversation-browser.eval.test.ts'
        'v2-block-granularity.eval.test.ts'
    )

    $script:ScenarioMap = [ordered]@{}
    foreach ($f in $script:AllFiles) { $script:ScenarioMap[$f] = @{ label = $f; tool = '' } }

    # Fabrique de lignes de log AUTO-CONTENUE : ni $script: ni appel croisé entre fonctions
    # définies dans BeforeAll (leur portée ne se résout pas de façon fiable sous Pester).
    # Renvoie un tableau de lignes, à concaténer avec `+=`.
    function New-EvalLogLine {
        param(
            [Parameter(Mandatory)][string]$File,
            [Parameter(Mandatory)][ValidateSet('storm', 'pass', 'fail')][string]$Kind
        )
        $marker = [string][char]0x2713
        switch ($Kind) {
            'storm' {
                @(
                    "stdout | tests/eval-harness/tools/$File > some test > case"
                    '[INCONCLUSIVE] Storm guard active: Qdrant index not healthy (status=degraded). Errors: Erreur OpenAI: 500 500 Internal Server Error'
                    ''
                    " $marker tests/eval-harness/tools/$File (1 test) 500ms"
                )
            }
            'pass' { @(" $marker tests/eval-harness/tools/$File (1 test) 500ms") }
            'fail' { @("FAIL tests/eval-harness/tools/$File (1 test | 1 failed)") }
        }
    }

    function New-StormGuardedLog {
        $reason = '[INCONCLUSIVE] Storm guard active: Qdrant index not healthy (status=degraded). Errors: Erreur OpenAI: 500 500 Internal Server Error'
        $marker = [string][char]0x2713
        $files = @(
            'roosync-search.eval.test.ts'
            'codebase-search.eval.test.ts'
            'conversation-browser.eval.test.ts'
            'v2-block-granularity.eval.test.ts'
        )
        $lines = @()
        foreach ($f in $files) {
            $lines += "stdout | tests/eval-harness/tools/$f > some test > case"
            $lines += $reason
            $lines += ''
            $lines += " $marker tests/eval-harness/tools/$f (1 test) 500ms"
        }
        return , $lines
    }

    function Get-RunSuccess {
        param($Result)
        return Test-EvalHarnessRunSuccess -PassCount $Result.PassCount -FailCount $Result.FailCount `
            -InconclusiveCount $Result.InconclusiveCount -MissingCount $Result.MissingCount
    }
}

Describe 'Get-EvalHarnessScenarioResults — le storm guard ne doit pas lire comme PASS' {

    It 'un run entièrement storm-guardé classe chaque scénario INCONCLUSIVE, aucun PASS' {
        $r = Get-EvalHarnessScenarioResults -LogLines (New-StormGuardedLog) -ScenarioMap $script:ScenarioMap

        $r.PassCount | Should -Be 0
        $r.InconclusiveCount | Should -Be 4
        $r.FailCount | Should -Be 0
        $r.MissingCount | Should -Be 0
        @($r.Scenarios | Where-Object { $_.Verdict -ne 'INCONCLUSIVE' }).Count | Should -Be 0
    }

    It 'un run entièrement storm-guardé n_est PAS un succès' {
        $r = Get-EvalHarnessScenarioResults -LogLines (New-StormGuardedLog) -ScenarioMap $script:ScenarioMap

        Get-RunSuccess -Result $r | Should -BeFalse
    }

    It 'porte la raison du storm guard en détail, pour le résumé dashboard' {
        $r = Get-EvalHarnessScenarioResults -LogLines (New-StormGuardedLog) -ScenarioMap $script:ScenarioMap

        @($r.Scenarios | Where-Object { $_.Verdict -eq 'INCONCLUSIVE' -and $_.Detail -like '*500 Internal Server Error*' }).Count | Should -Be 4
    }

    It 'attribue le marqueur au fichier nommé par l_entête de flux la plus proche (pas à tous)' {
        $lines = @()
        $lines += (New-EvalLogLine -File 'v2-block-granularity.eval.test.ts' -Kind 'storm')
        foreach ($f in @('roosync-search.eval.test.ts', 'codebase-search.eval.test.ts', 'conversation-browser.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.InconclusiveCount | Should -Be 1
        $r.PassCount | Should -Be 3
        @($r.Scenarios | Where-Object { $_.File -eq 'v2-block-granularity.eval.test.ts' }).Verdict | Should -Be 'INCONCLUSIVE'
        @($r.Scenarios | Where-Object { $_.File -eq 'roosync-search.eval.test.ts' }).Verdict | Should -Be 'PASS'
    }

    It 'un storm partiel garde les scénarios sains en PASS et le run en succès' {
        $lines = @()
        $lines += (New-EvalLogLine -File 'v2-block-granularity.eval.test.ts' -Kind 'storm')
        foreach ($f in @('roosync-search.eval.test.ts', 'codebase-search.eval.test.ts', 'conversation-browser.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap
        $r.PassCount | Should -Be 3
        $r.InconclusiveCount | Should -Be 1
        $r.MissingCount | Should -Be 0

        Get-RunSuccess -Result $r | Should -BeTrue
    }

    It 'un FAIL réel reste FAIL (la garde ne masque pas un vrai rouge)' {
        $lines = @()
        $lines += (New-EvalLogLine -File 'codebase-search.eval.test.ts' -Kind 'fail')
        foreach ($f in @('roosync-search.eval.test.ts', 'conversation-browser.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.FailCount | Should -Be 1
        $r.PassCount | Should -Be 3
        $r.InconclusiveCount | Should -Be 0
        @($r.Scenarios | Where-Object { $_.File -eq 'codebase-search.eval.test.ts' }).Verdict | Should -Be 'FAIL'
        Get-RunSuccess -Result $r | Should -BeFalse
    }

    It 'un scénario absent du log est MISSING et fait échouer le run' {
        $lines = @( (New-EvalLogLine -File 'roosync-search.eval.test.ts' -Kind 'pass') )

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.MissingCount | Should -Be 3
        Get-RunSuccess -Result $r | Should -BeFalse
    }

    It 'un timeout fait échouer le run quels que soient les compteurs' {
        Test-EvalHarnessRunSuccess -PassCount 7 -FailCount 0 -InconclusiveCount 0 -MissingCount 0 -TimedOut | Should -BeFalse
    }

    It 'un run entièrement vert est un succès' {
        Test-EvalHarnessRunSuccess -PassCount 7 -FailCount 0 -InconclusiveCount 0 -MissingCount 0 | Should -BeTrue
    }
}

Describe 'Get-EvalHarnessScenarioResults — un verdict de rubric FAIL dans un test vert ne doit pas lire comme PASS' {
    # Régression gardée ici (mesurée 2026-10-24 sur ai-01) : les tests eval golden CALCULENT
    # leurs checks d'exploitabilité et loguent `[<tool>] verdict=FAIL`, mais n'assertent que
    # la présence — vitest imprime donc le marqueur vert. Le classifieur lisait ce marqueur
    # seul et publiait « 7 PASS / 0 FAIL » alors que le log gardé disait
    # `[codebase_search] verdict=FAIL` (snippet 54 < 80) depuis quatre jours.

    It 'verdict=FAIL logué sous un test vert classe le scénario FAIL et fait échouer le run' {
        $marker = [string][char]0x2713
        $lines = @(
            'stdout | tests/eval-harness/tools/codebase-search.eval.test.ts > presence: status=success'
            '[codebase_search] verdict=FAIL latency=13543ms'
            '  [FAIL] results[0].snippet.length >= 80 -> 54'
            ''
            " $marker tests/eval-harness/tools/codebase-search.eval.test.ts (1 test) 13548ms"
        )
        foreach ($f in @('roosync-search.eval.test.ts', 'conversation-browser.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        @($r.Scenarios | Where-Object { $_.File -eq 'codebase-search.eval.test.ts' }).Verdict | Should -Be 'FAIL'
        $r.FailCount | Should -Be 1
        $r.PassCount | Should -Be 3
        Get-RunSuccess -Result $r | Should -BeFalse
    }

    It 'attribue le verdict du tool au fichier de son entête (pas aux autres scénarios)' {
        $marker = [string][char]0x2713
        $lines = @(
            'stdout | tests/eval-harness/tools/v2-block-granularity.eval.test.ts > case'
            '[codebase_search] verdict=FAIL latency=100ms'
            ''
            " $marker tests/eval-harness/tools/v2-block-granularity.eval.test.ts (1 test) 100ms"
        )
        foreach ($f in @('roosync-search.eval.test.ts', 'codebase-search.eval.test.ts', 'conversation-browser.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        @($r.Scenarios | Where-Object { $_.File -eq 'v2-block-granularity.eval.test.ts' }).Verdict | Should -Be 'FAIL'
        @($r.Scenarios | Where-Object { $_.File -eq 'codebase-search.eval.test.ts' }).Verdict | Should -Be 'PASS'
    }

    It 'un verdict=FAIL n_est jamais rétrogradé par un verdict=PASS ultérieur du même fichier' {
        $marker = [string][char]0x2713
        $lines = @(
            'stdout | tests/eval-harness/tools/roosync-search.eval.test.ts > case'
            '[roosync_search] verdict=FAIL latency=100ms'
            '[roosync_search] verdict=PASS latency=200ms'
            ''
            " $marker tests/eval-harness/tools/roosync-search.eval.test.ts (1 test) 200ms"
        )
        foreach ($f in @('codebase-search.eval.test.ts', 'conversation-browser.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        @($r.Scenarios | Where-Object { $_.File -eq 'roosync-search.eval.test.ts' }).Verdict | Should -Be 'FAIL'
    }

    It 'un marqueur tool-level INCONCLUSIVE: (forme non standard) classe INCONCLUSIVE, pas PASS' {
        # Forme réelle du test conversation-browser : checks FAIL (0 conversation) puis
        # déclaration d'environnement par le test lui-même.
        $marker = [string][char]0x2713
        $lines = @(
            'stdout | tests/eval-harness/tools/conversation-browser.eval.test.ts > case'
            '[conversation_browser] verdict=FAIL latency=30000ms'
            '  [FAIL] conversations.length > 0 -> 0'
            '[conversation_browser] INCONCLUSIVE: 0 conversations returned - no local Roo data matching roosync'
            ''
            " $marker tests/eval-harness/tools/conversation-browser.eval.test.ts (1 test) 34002ms"
        )
        foreach ($f in @('roosync-search.eval.test.ts', 'codebase-search.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        @($r.Scenarios | Where-Object { $_.File -eq 'conversation-browser.eval.test.ts' }).Verdict | Should -Be 'INCONCLUSIVE'
        $r.InconclusiveCount | Should -Be 1
        $r.FailCount | Should -Be 0
    }

    It 'un verdict=PASS du tool sur un test vert reste PASS (aucun rouge fabriqué)' {
        $lines = @(
            'stdout | tests/eval-harness/tools/roosync-search.eval.test.ts > case'
            '[roosync_search] verdict=PASS latency=410ms'
            ''
        )
        $lines += (New-EvalLogLine -File 'roosync-search.eval.test.ts' -Kind 'pass')
        foreach ($f in @('codebase-search.eval.test.ts', 'conversation-browser.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.PassCount | Should -Be 4
        Get-RunSuccess -Result $r | Should -BeTrue
    }
}

Describe 'Get-EvalHarnessScenarioResults — annotation des FAIL d_un tir où une sonde a vu un orage' {
    # #2609 step 5(b) : un FAIL mesuré pendant un tir orageux doit porter l'annotation de
    # contamination, pour qu'un rouge contaminé ne se lise pas comme une régression du
    # moteur. La garde classe PAR FICHIER — un scénario frère peut avoir mesuré sous une
    # latence d'orage alors que sa propre sonde n'a pas tiré. Le verdict RESTE FAIL ;
    # seule la lecture change.

    It 'un FAIL dans un tir où la sonde a vu un orage porte l_annotation de contamination' {
        $lines = @()
        $lines += (New-EvalLogLine -File 'v2-block-granularity.eval.test.ts' -Kind 'storm')
        $lines += (New-EvalLogLine -File 'codebase-search.eval.test.ts' -Kind 'fail')
        foreach ($f in @('roosync-search.eval.test.ts', 'conversation-browser.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.StormSeen | Should -BeTrue
        $r.FailCount | Should -Be 1
        $failScenario = @($r.Scenarios | Where-Object { $_.Verdict -eq 'FAIL' })[0]
        $failScenario.File | Should -Be 'codebase-search.eval.test.ts'
        $failScenario.Detail | Should -BeLike '*storm guard fired in this tir*possibly contaminated*'
        # Le verdict reste FAIL : l'annotation ne rétrograde pas le rouge.
        Get-RunSuccess -Result $r | Should -BeFalse
    }

    It 'un FAIL dans un tir SANS orage ne porte pas l_annotation (le rouge reste un vrai rouge)' {
        $lines = @()
        $lines += (New-EvalLogLine -File 'codebase-search.eval.test.ts' -Kind 'fail')
        foreach ($f in @('roosync-search.eval.test.ts', 'conversation-browser.eval.test.ts', 'v2-block-granularity.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $r.StormSeen | Should -BeFalse
        $r.FailCount | Should -Be 1
        @($r.Scenarios | Where-Object { $_.Verdict -eq 'FAIL' })[0].Detail | Should -Not -BeLike '*storm*'
    }

    It 'l_annotation complète un détail FAIL existant au lieu de l_écraser' {
        $marker = [string][char]0x2713
        $lines = @(
            'stdout | tests/eval-harness/tools/codebase-search.eval.test.ts > presence: status=success'
            '[codebase_search] verdict=FAIL latency=13543ms'
            '  [FAIL] results[0].snippet.length >= 80 -> 54'
            ''
        )
        $lines += (New-EvalLogLine -File 'codebase-search.eval.test.ts' -Kind 'fail')
        $lines += (New-EvalLogLine -File 'v2-block-granularity.eval.test.ts' -Kind 'storm')
        foreach ($f in @('roosync-search.eval.test.ts', 'conversation-browser.eval.test.ts')) {
            $lines += (New-EvalLogLine -File $f -Kind 'pass')
        }

        $r = Get-EvalHarnessScenarioResults -LogLines $lines -ScenarioMap $script:ScenarioMap

        $failScenario = @($r.Scenarios | Where-Object { $_.Verdict -eq 'FAIL' })[0]
        $failScenario.Detail | Should -BeLike '*tool rubric verdict=FAIL*'
        $failScenario.Detail | Should -BeLike '*storm guard fired in this tir*'
    }
}

Describe 'câblage du wrapper (statique)' {
    It 'run-eval-harness.ps1 dot-source le classifieur et l_utilise pour le résumé et l_exit' {
        $src = Get-Content -Path $script:WrapperPath -Raw -Encoding UTF8

        $src | Should -Match ([regex]::Escape('. "$PSScriptRoot\eval-harness-verdicts.ps1"'))
        $src | Should -Match 'Get-EvalHarnessScenarioResults'
        $src | Should -Match 'Test-EvalHarnessRunSuccess'
        $src | Should -Match 'INCONCLUSIVE'
    }

    It 'le résumé du wrapper porte la bannière STORM DURING TIR quand des FAIL côtoient un orage' {
        $src = Get-Content -Path $script:WrapperPath -Raw -Encoding UTF8

        $src | Should -Match 'StormSeen'
        $src | Should -Match 'STORM DURING TIR'
    }

    It 'garde le verdict sur disque avant le post, et chaque échec du post laisse une ligne dans guard.log' {
        # #2609, tir du 11/12 : l'append du poster n'est jamais revenu, le kill de 300 s a
        # emporté le verdict entier. Contrôle AST : un nom cité en commentaire ne suffit pas.
        $tokens = $null; $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($script:WrapperPath, [ref]$tokens, [ref]$parseErrors)
        @($parseErrors).Count | Should -Be 0

        $L = 'System.Management.Automation.Language'

        # (1) The verdict write: $body into $bodyFile, unconditional (directly in the try
        # block — no if, loop, function or script block on the way), before the poster starts.
        $calls = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.InvokeMemberExpressionAst] }, $true)
        $bodyWrite = @($calls | Where-Object {
            $_.Member.Value -eq 'WriteAllText' -and $_.Arguments.Count -ge 2 -and
            $_.Arguments[0] -is [System.Management.Automation.Language.VariableExpressionAst] -and
            $_.Arguments[0].VariablePath.UserPath -eq 'bodyFile' })
        $bodyWrite.Count | Should -Be 1
        $bodyWrite = $bodyWrite[0]
        $bodyWrite.Arguments[1] | Should -BeOfType "$L.VariableExpressionAst"
        $bodyWrite.Arguments[1].VariablePath.UserPath | Should -Be 'body'
        $try = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.TryStatementAst] }, $false)
        $try | Should -Not -BeNullOrEmpty
        $p = $bodyWrite.Parent
        while ($p -and $p -ne $try.Body) {
            $blocked = ($p -is [System.Management.Automation.Language.IfStatementAst]) -or
                       ($p -is [System.Management.Automation.Language.LoopStatementAst]) -or
                       ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) -or
                       ($p -is [System.Management.Automation.Language.ScriptBlockExpressionAst])
            $blocked | Should -Be $false -Because "the verdict write must not sit under $($p.GetType().Name) (line $($p.Extent.StartLineNumber))"
            $p = $p.Parent
        }
        $p | Should -Be $try.Body
        $procStart = $calls | Where-Object {
            $_.Member.Value -eq 'Start' -and $_.Expression.Extent.Text -match 'Diagnostics\.Process' } | Select-Object -First 1
        $procStart | Should -Not -BeNullOrEmpty
        $bodyWrite.Extent.StartOffset | Should -BeLessThan $procStart.Extent.StartOffset

        # (2) Write-GuardLog is one Add-Content into $lockDir\guard.log, nothing before it.
        $guardFn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Write-GuardLog' }, $true) | Select-Object -First 1
        $guardFn | Should -Not -BeNullOrEmpty
        $fnStatements = @($guardFn.Body.EndBlock.Statements)
        $fnStatements.Count | Should -Be 1
        $fnCmd = $fnStatements[0].Find({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $false)
        $fnCmd.GetCommandName() | Should -Be 'Add-Content'
        $fnCmd.Extent.Text | Should -Match "\`$lockDir\b\)? *'guard\.log'"
        $lockAssign = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and
            $n.Left -is [System.Management.Automation.Language.VariableExpressionAst] -and $n.Left.VariablePath.UserPath -eq 'lockDir' }, $false)
        $lockAssign | Should -Not -BeNullOrEmpty

        # (3) Each post-stage exit (3, 4, 4) is IMMEDIATELY preceded by a guard line naming the verdict file.
        $postExits = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.ExitStatementAst] -and $n.Pipeline -and $n.Pipeline.Extent.Text -in @('3', '4') }, $true))
        $postExits.Count | Should -Be 3
        foreach ($e in $postExits) {
            $why = "exit $($e.Pipeline.Extent.Text) line $($e.Extent.StartLineNumber)"
            $siblings = @($e.Parent.Statements)
            $i = [array]::IndexOf($siblings, $e)
            $i | Should -BeGreaterThan 0 -Because $why
            $prev = $siblings[$i - 1].Find({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $false)
            $prev.GetCommandName() | Should -Be 'Write-GuardLog' -Because $why
            $prev.Extent.Text | Should -Match '\$bodyFile\b' -Because $why
        }

        # (4) Retention keeps the 7 newest of BOTH the run logs and the verdict bodies.
        $retention = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.ForEachStatementAst] -and
            $n.Condition.Extent.Text -match "'run-\*\.log'" -and $n.Condition.Extent.Text -match "'post-\*\.body\.md'" }, $true)
        $retention | Should -Not -BeNullOrEmpty
        $retention.Body.Extent.Text | Should -Match 'Sort-Object\s+LastWriteTime\s+-Descending\s*\|\s*Select-Object\s+-Skip\s+7\s*\|'
    }
}
