# reprise-command-contract.Tests.ps1
#
# Guard: the /reprise command executes the re-arm of the lane cron -- and
# only from the session that holds the lane, only when the cycle cron is
# missing (#4343, coordinator request of 2026-12-10).
#
# Why: /reprise (2026-11-27, #4962) told the lane to look at CronList and to
# recreate a missing cron, in prose, with no order, no proof and no gate on
# the final [DONE]. /handover (2026-12-04) came after it and empties the
# crons of a session on purpose, so a handed-over session running /reprise
# could re-arm a cron its successor already holds. And CronList itself is a
# deferred tool: a session that cannot see it reports "no tool" instead of
# loading it.
#
# Contract (every clause is a line of .claude/configs/commands/reprise.md):
#   1. Order: section 1 (the cron) comes before the pre-flight (section 4)
#      and before the closing report (section 5), and says so.
#   2. The deferred tools are loaded (ToolSearch, select:CronList,CronCreate).
#   3. Three cases, one action each, as a decision table:
#      - missing: one CronCreate under three conditions, then CronList as
#        the proof;
#      - already armed: nothing is created;
#      - handed-over session (plus worker, duplicate, uncertain holder):
#        nothing is created.
#   4. Five proof fields, and the [DONE] gate: id + next fire, else BLOCKED.
#   5. A neighbouring lane is re-armed by its own holder, reached by
#      ListAgents/SendMessage -- never by a WAKE, never by a new session.
#   Mutant controls prove the scanner sees it when: each of the three cases
#   loses its action, the creation becomes unconditional, the tool loading is
#   dropped, the proof line loses a field, the proof stops being a re-read,
#   the [DONE] gate drops either half, a WAKE is allowed, the order is
#   reversed. An edit that changes nothing is not a mutant: the control
#   fails instead of passing for the original's reasons (first run of this
#   file, 2026-12-11: two controls passed that way). The text before the fix
#   (the 2026-12-10 state) is reported too.
#
# Blind spot, on purpose: this is a contract on the text, not a run of the
# command. It cannot tell whether a live session reads the table the way it
# is written. The three cases were replayed by hand on 2026-12-11 (PR body).
#
# This file is pure ASCII on purpose (Windows PowerShell 5.1 reads a
# BOM-less script as ANSI): accented letters are matched with `.`.
#
# Run:  powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/reprise-command-contract.Tests.ps1

Describe 'reprise command - the re-arm is executed, from the holder session only' {

    BeforeAll {
        $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
        $script:reprisePath = Join-Path $script:repoRoot '.claude/configs/commands/reprise.md'

        # Returns the findings of the contract above (empty = the text holds it).
        # Works on the text it is given, so the mutant controls can feed it
        # edited copies. Line endings do not matter: wrapped clauses are
        # compared with their whitespace folded.
        function Get-RepriseContractFindings {
            param([string]$Text)

            $findings = @()
            $i1 = $Text.IndexOf('## 1. ')
            $i2 = $Text.IndexOf('## 2. ')
            $i4 = $Text.IndexOf('## 4. ')
            $i5 = $Text.IndexOf('## 5. ')
            $inpf = $Text.IndexOf('## Ne pas faire')
            if ($i1 -lt 0 -or $i2 -lt 0 -or $i4 -lt 0 -or $i5 -lt 0 -or $inpf -lt 0 -or
                -not ($i1 -lt $i2 -and $i2 -lt $i4 -and $i4 -lt $i5 -and $i5 -lt $inpf)) {
                return @('sections 1, 4 and 5 are missing or out of order: the cron must come before the pre-flight and before the closing report')
            }
            $s1 = $Text.Substring($i1, $i2 - $i1)
            # Whitespace folded and bold markers dropped: a clause split by a
            # line wrap or by ** reads the same as when it is written plain.
            $s1n = ($s1 -replace '\s+', ' ') -replace '\*\*', ''
            $s5n = (($Text.Substring($i5, $inpf - $i5)) -replace '\s+', ' ') -replace '\*\*', ''
            $npf = $Text.Substring($inpf)

            # Point 1: the order, said in so many words.
            if ($s1n -notmatch 'avant le pr.-vol \(.4\)' -or $s1n -notmatch 'avant tout bilan \(.5\)') {
                $findings += 'order: section 1 must say that the cron comes back before the pre-flight and before the closing report'
            }

            # Point 2: the deferred tools are loaded.
            if (-not $s1n.Contains('ToolSearch') -or -not $s1n.Contains('select:CronList,CronCreate')) {
                $findings += 'deferred tools: a session that cannot see CronList must load it (ToolSearch, select:CronList,CronCreate) before saying "no tool"'
            }

            # Point 3: the three cases.
            if ($s1 -notmatch '(?m)^\| \*\*Manquant\*\*[^\r\n]*\| `CronCreate`, une fois[^\r\n]*CronList` de preuve') {
                $findings += 'case "missing": the decision table must create the cron once, then read CronList as the proof'
            }
            if ($s1 -notmatch '(?m)^\| \*\*D.j. arm.\*\*[^\r\n]*\| ne rien cr.er') {
                $findings += 'case "already armed": the decision table must create nothing'
            }
            if ($s1 -notmatch '(?m)^\| \*\*Session rendue[^\r\n]*\| ne rien cr.er') {
                $findings += 'case "handed over": a handed-over session must create nothing'
            }
            if (-not $s1n.Contains('seulement si les trois conditions')) {
                $findings += 'the creation is unconditional: it must hold only under the three conditions (holder session, known prompt and cadence, cron absent)'
            }
            foreach ($word in @('/handover', 'worker', 'doublon', 'titulaire incertain')) {
                if (-not $s1.Contains($word)) { $findings += "session that must not re-arm is not named: $word" }
            }

            # Point 4: the proof and the [DONE] gate.
            foreach ($field in @('Cinq champs', 'expression', 'prompt exact', 'r.current', 'session titulaire', 'prochain tir')) {
                if ($s1n -notmatch $field) { $findings += "proof field is not named: $field" }
            }
            if ($s1n -notmatch '`<id>` . `<expression>` . `<prompt>` . seul . prochain tir') {
                $findings += 'proof line: id, expression, prompt, "seul", next fire -- one of the five is missing'
            }
            if ($s1n -notmatch 'CronList` de preuve apr.s toute cr.ation') {
                $findings += 'the proof of a re-arm must be a new CronList read, not the success of the call'
            }
            if ($s5n -notmatch 'id \+ prochain tir') {
                $findings += 'DONE gate: the closing report must require the cron id and the next fire before any [DONE]'
            }
            if (-not $s5n.Contains('[BLOCKED]')) {
                $findings += 'DONE gate: no cron id means [BLOCKED], never a [DONE]'
            }
            if (-not $npf.Contains('session rendue') -or $npf -notmatch 'cron d.une autre lane') {
                $findings += '"Ne pas faire": must forbid re-arming from a handed-over session, a worker or a duplicate, and creating the cron of another lane'
            }

            # Point 5: a neighbouring lane is re-armed by its own holder.
            foreach ($word in @('ListAgents', 'SendMessage', 'titulaire connu')) {
                if (-not $s1n.Contains($word)) { $findings += "the neighbouring lane is not reached from its holder: $word is missing" }
            }
            if ($s1n -notmatch 'Pas de `\[WAKE-CLAUDE\]`' -or $s1n -notmatch 'pas de nouvelle session') {
                $findings += 'a neighbouring lane must be re-armed by message to its holder: no WAKE, no new session'
            }

            return $findings
        }

        # One edit of the command, for a mutant control. Refuses an edit that
        # changes nothing: a "mutant" equal to the original would pass or
        # fail for the original's reasons, and the control would prove
        # nothing. -Find is a regex with -UseRegex, a literal otherwise.
        function Edit-RepriseText {
            param([string]$Text, [string]$Find, [string]$Put, [switch]$UseRegex)

            $edited = if ($UseRegex) { [regex]::Replace($Text, $Find, $Put) } else { $Text.Replace($Find, $Put) }
            if ($edited -ceq $Text) { throw "the edit changed nothing, so this is not a mutant: $Find" }
            return $edited
        }

        # Real repo content.
        $script:repoText = [System.IO.File]::ReadAllText($script:reprisePath)

        # Fixture: the command as it stood on main before the fix
        # (2026-12-10) -- five numbered items of prose, no table, no gate.
        $script:before = @(
            "# /reprise`n`n## 1. Cadence`n`n1. `CronList`. Attendu : un job.`n"
            "2. **Absent** -> le recrer avec le **prompt verbatim** du cycle.`n"
            "3. **Doublon** -> `CronDelete`.`n`n## 2. Reste`n`n## 3. Canaux`n`n## 4. Etat`n`n- Dep`t`n`n"
            "## 5. Clture`n`n- `CronList` une dernire fois.`n`n## Ne pas faire`n`n- Rejouer.`n"
        ) -join ''
    }

    It 'the scan is not mute: it reads the command of the repo' {
        $script:repoText.Length | Should -BeGreaterThan 3000
        $script:repoText.Contains('/reprise') | Should -BeTrue
    }

    It 'the text before the fix is reported on every point of the contract' {
        $findings = Get-RepriseContractFindings -Text $script:before
        @($findings).Count | Should -BeGreaterThan 6
        ($findings -join "`n") | Should -Match 'case "missing"'
        ($findings -join "`n") | Should -Match 'case "already armed"'
        ($findings -join "`n") | Should -Match 'case "handed over"'
        ($findings -join "`n") | Should -Match 'deferred tools'
        ($findings -join "`n") | Should -Match 'DONE gate'
    }

    It 'the command of the repo holds the contract (each finding names the clause)' {
        $findings = Get-RepriseContractFindings -Text $script:repoText
        # The finding list IS the failure message.
        ($findings -join "`n") | Should -BeNullOrEmpty
    }

    It 'line endings do not change the verdict: a CRLF copy of the command is reported the same' {
        $crlf = $script:repoText.Replace("`r`n", "`n").Replace("`n", "`r`n")
        ((Get-RepriseContractFindings -Text $crlf) -join "`n") | Should -BeNullOrEmpty
    }

    It 'the mutant helper refuses an edit that changes nothing' {
        { Edit-RepriseText -Text $script:repoText -Find 'select:CronList,CronCreate' -Put 'select:CronList,CronCreate' } | Should -Throw '*changed nothing*'
    }

    It 'MUTANT 1: the missing case loses its action (nothing is created)' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^(\| \*\*Manquant\*\*[^\r\n]*\| ).*?(\r?\n)' -Put '$1ne rien creer$2'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'case "missing"'
        $findings | Should -Not -Match 'case "already armed"'
    }

    It 'MUTANT 2: the already armed case creates a cron' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^(\| \*\*D.j. arm.\*\*[^\r\n]*\| ).*?(\r?\n)' -Put '$1`CronCreate`$2'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'case "already armed"'
        $findings | Should -Not -Match 'case "missing"'
    }

    It 'MUTANT 3: the handed-over row is dropped' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^\| \*\*Session rendue[^\r\n]*\r?\n' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'case "handed over"'
        $findings | Should -Not -Match 'case "missing"'
    }

    It 'MUTANT 4: the creation becomes unconditional' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find ', et seulement si les trois conditions tiennent' -Put ''
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'the creation is unconditional'
    }

    It 'MUTANT 5: the deferred tools are no longer loaded' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'select:CronList,CronCreate' -Put 'CronList'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'deferred tools'
    }

    It 'MUTANT 6: the proof line loses the next fire' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find ' seul . prochain tir' -Put ' seul'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'proof line'
    }

    It 'MUTANT 7: the proof stops being a re-read' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'CronList` de preuve\*{0,2} apr.s toute cr.ation' -Put 'le succ.s de l.appel apr.s toute cr.ation'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'new CronList read'
    }

    It 'MUTANT 8: the [DONE] gate drops the id and the next fire' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'id \+ prochain\s+tir' -Put 'id'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'DONE gate: the closing report must require'
    }

    It 'MUTANT 9: the [DONE] gate drops BLOCKED' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '`[BLOCKED]` avec ce' -Put 'avec ce'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'DONE gate: no cron id means \[BLOCKED\]'
        $findings | Should -Not -Match 'DONE gate: the closing report'
    }

    It 'MUTANT 10: a WAKE is allowed for a neighbouring lane' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'Pas de `[WAKE-CLAUDE]`' -Put '`[WAKE-CLAUDE]` admis'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'no WAKE, no new session'
    }

    It 'MUTANT 11: the order is reversed (the cron after the pre-flight)' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'avant le pr.-vol \(.4\), avant tout bilan \(.5\)' -Put 'apres tout le reste'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'order: section 1'
    }
}
