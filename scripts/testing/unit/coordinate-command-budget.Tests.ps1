# coordinate-command-budget.Tests.ps1
#
# Guard (#5627): .claude/commands/coordinate.md stays short, and shortening it
# never drops one of the gates it carries.
#
# Why: Claude Code re-attaches the body of an invoked command after every
# compaction of the session that ran it. The coordinator command was 52482
# bytes and came back whole. The harness was also measured to cut a skill body
# at 20000 characters: past that size the tail is lost without a word, and the
# tail of this file is the merge protocol.
#
# Contract:
#   1. The command holds at most 19500 characters, line endings counted as one.
#   2. The detail page it moved its long procedures to exists and is named.
#   3. The gates listed below are still in the command itself. Other suites
#      already guard the cadence line, the turn exit, the ledger and the
#      issue-picker filter; they are not repeated here.
#
# To add a rule: move narrative to
# docs/harness/coordinator-specific/coordinate-command-detailed.md rather than
# raising the ceiling.
#
# This file is pure ASCII on purpose (Windows PowerShell 5.1 reads a BOM-less
# script as ANSI).
#
# Run:  powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/coordinate-command-budget.Tests.ps1

Describe 'coordinate command budget (#5627)' {

    BeforeAll {
        $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
        $script:detailRel = 'docs/harness/coordinator-specific/coordinate-command-detailed.md'
        $script:ceiling = 19500
        $script:text = [System.IO.File]::ReadAllText((Join-Path $script:repoRoot '.claude/commands/coordinate.md'))

        # Gate name -> literal that carries it.
        $script:gates = [ordered]@{
            'clean exit organ'        = 'python scripts/check_clean_cycle_exit.py'
            'status block organ'      = 'test_cycle_end.py --since-hours 24 --status-block'
            'escalation organ'        = 'python scripts/diagnostic/check-degraded-escalations.py'
            'claim lock'              = 'check_issue_claim.py NNN'
            'delivered PR lookup'     = 'gh pr list --state all'
            'review by another login' = 'gh-as.sh jsboige pr review N'
            'merge on the read head'  = '--match-head-commit'
            'ci is the only lock'     = 'gh pr checks N'
            'forbidden labels'        = '`harness-change`, `critical`, `security`'
            'protected paths'         = 'src/services/synthesis/'
            'workflow red flag'       = '.github/workflows/'
            'rule red flag'           = '.claude/rules/no-deletion-without-proof.md'
            'daily merge cap'         = 'Maximum 24 self-merges'
            'cron re-read'            = 'CronDelete'
        }

        function Get-CoordinateSizeFinding {
            param([string]$Text)
            $size = $Text.Replace("`r`n", "`n").Length
            if ($size -gt $script:ceiling) {
                return "size: $size characters, ceiling $($script:ceiling) - move narrative to $($script:detailRel)"
            }
        }

        function Get-CoordinateMissingGates {
            param([string]$Text)
            $flat = $Text.Replace("`r`n", "`n")
            return @($script:gates.Keys | Where-Object { -not $flat.Contains($script:gates[$_]) })
        }
    }

    It 'stays under its ceiling' {
        Get-CoordinateSizeFinding -Text $script:text | Should -BeNullOrEmpty
    }

    It 'counts characters, not line endings, and reports one character too many' {
        $atCeiling = (('x' * 99) + "`n") * 195
        $atCeiling.Length | Should -Be $script:ceiling
        Get-CoordinateSizeFinding -Text $atCeiling | Should -BeNullOrEmpty
        Get-CoordinateSizeFinding -Text $atCeiling.Replace("`n", "`r`n") | Should -BeNullOrEmpty
        Get-CoordinateSizeFinding -Text ($atCeiling + 'x') | Should -Match '^size: 19501 characters'
    }

    It 'names its detail page, and the page exists' {
        $script:text.Contains($script:detailRel) | Should -BeTrue
        Test-Path -LiteralPath (Join-Path $script:repoRoot $script:detailRel) | Should -BeTrue
    }

    It 'still carries every gate itself' {
        (Get-CoordinateMissingGates -Text $script:text) -join ', ' | Should -BeNullOrEmpty
    }

    It 'MUTANT: a gate moved out of the command is named' {
        foreach ($gate in $script:gates.Keys) {
            $mutant = $script:text.Replace($script:gates[$gate], 'see the detail page')
            $mutant | Should -Not -Be $script:text
            Get-CoordinateMissingGates -Text $mutant | Should -Contain $gate
        }
    }
}
