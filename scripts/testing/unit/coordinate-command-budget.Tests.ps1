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

        # Gate name -> pattern that carries it, whole clause rather than a word: an
        # independent reader deleted most of these sentences and a one-word pin did
        # not see it. Matched on the text with every run of blanks folded to one
        # space. "." stands for an accented letter, to keep this file ASCII.
        $script:gates = [ordered]@{
            'stop and repair'         = 'STOP & REPAIR\*\* : roo-state-manager pr.sent en session'
            'inbox never skipped'     = 'status: "unread"\)` . ne jamais la sauter'
            'claim lock'              = 'check_issue_claim\.py NNN`, puis `--claim "intention"`\)'
            'delivered PR lookup'     = 'chercher d''abord une PR d.j. livr.e dans les deux d.p.ts \(`gh pr list --state all`'
            'harness mandate'         = 'tranche seule \(GO, label, merge\) la \*\*r.paration d''un d.faut mesur.\*\* et la \*\*mise . jour de ce qui est p.rim.\*\*'
            'harness gate'            = 'Une r.gle nouvelle, ou ce qui change une de ses consignes, reste bloqu. jusqu''. sa validation\*\* : ni GO, ni label retir., ni merge sans elle'
            'no rollback for form'    = '\*\*Jamais annuler une solution pour un vice de forme\*\*'
            'clean exit organ'        = 'python scripts/check_clean_cycle_exit\.py` sur le \*\*clone principal\*\*'
            'status block organ'      = 'python scripts/scheduling/test_cycle_end\.py --since-hours 24 --status-block`'
            'escalation organ'        = 'python scripts/diagnostic/check-degraded-escalations\.py`\. Exit `2`'
            'escalation exit 1'       = '`1` . r.parer l''instrument, ne rien conclure'
            'escalation exit 4'       = '`4` . une autre passe du si.ge tient le verrou : rien n''a .t. mesur.'
            'no close on empty box'   = '\*\*jamais fermer une issue dont une case est vide\*\*'
            'cron read twice'         = '`CronList` . DEUX moments de chaque cycle\*\* : au d.but, et . la fin \*\*avant le bilan'
            'cron at another pace'    = '`CronDelete` d''abord, puis `CronCreate`'
            'tier gate'               = 'Un si.ge GLM ne merge que les PR \*\*triviales\*\*'
            'coordinator only'        = '\*\*Seul le coordinateur l''ex.cute\*\*'
            'worker guard'            = 'gh-worker-guard/` en emp.che le Worker planifi.'
            'all conditions or stop'  = '\*\*Toutes requises, sinon STOP et demander au user'
            'ci is the only lock'     = 'CI enti.rement verte \(`gh pr checks N`, seul verrou r.el\)'
            'forbidden labels'        = 'pas de label `critical`, `security`, ni `harness-change` hors du mandat ci-dessus'
            'diff read in full'       = 'diff lu \*\*en entier\*\*, sans secret'
            'size or review'          = 'diff < 200 LOC, ou review sk-agent faite et acceptable'
            'protected paths'         = 'hors `src/services/synthesis/` et `src/services/narrative/`'
            'review by another login' = 'l''identit. qui n''est pas l''auteur approuve'
            'mirror case'             = 'une PR de `jsboige` \(session interactive d''ai-01\), sous `myia-ai-01`'
            'merge on the read head'  = 'pr-review-and-merge\.ps1 -PrNumber N .* -HeadSha <SHA 40 car\.> -ReviewFile'
            'unreadable is a refusal' = 'tout check illisible est un refus'
            'one block at a time'     = 'Jamais deux de ces blocs en parall.le'
            'secret red flag'         = '\*\*RED FLAGS \(STOP imm.diat\)\*\* : `sk-`, `ghp_`, `gho_`, `Bearer `, `BEGIN RSA PRIVATE`'
            'workflow red flag'       = '`\.github/CODEOWNERS`, `\.github/workflows/`, protection de branche'
            'rule red flag'           = '`\.claude/rules/security\.md`, `\.claude/rules/no-deletion-without-proof\.md`'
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
            $flat = $Text -replace '\s+', ' '
            return @($script:gates.Keys | Where-Object { $flat -cnotmatch $script:gates[$_] })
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

    It 'MUTANT: a gate dropped from one place is named, nothing else hides it' {
        $flat = $script:text -replace '\s+', ' '
        foreach ($gate in $script:gates.Keys) {
            $first = [regex]::Match($flat, $script:gates[$gate])
            $mutant = $flat.Remove($first.Index, $first.Length)
            (Get-CoordinateMissingGates -Text $mutant) -join ', ' | Should -Match ([regex]::Escape($gate))
        }
    }
}
