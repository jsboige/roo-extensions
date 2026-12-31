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
#      - handed-over session (plus worker): nothing is created; a duplicate
#        is deleted by the session that is not the seat (see point 10).
#   4. What the call fixes (expression, prompt, recurring, holder session),
#      then the proof line with its five fields (id, expression, prompt,
#      seul, next fire) -- "Cinq champs" names the proof line only -- and the
#      [DONE] gate: id + next fire, else BLOCKED.
#   5. A neighbouring lane is re-armed by its own holder, reached by
#      ListAgents/SendMessage -- never by a WAKE, never by a new session.
#   6. No catch-up while a turn is running, for the measured reason: the
#      harness queues the fire and delivers it when the turn ends, so a
#      one-shot would double it; the check moves to the end of the turn.
#   7. Already armed: the proof line also carries the last fire, compared
#      with the cadence (an optional sixth slot) -- CronList proves
#      registration, not firing.
#   8. The end of the previous conversation is read FIRST, before the
#      channels (#5475, 2026-12-17, user mandate relayed by po-2023:Maintenance):
#      by conversation_browser, never the session JSONL (#1785); the list is
#      filtered by machine and workspace and is truncated without the machine
#      filter, the reprise session ("current") is excluded, the view takes
#      task_id (taskId is the summarize alias), is bounded on the "messageRange"
#      total (the only count that bounds: the list's messageCount and the view's
#      "Messages:" line are two others, measured 4635 vs 3481 and 13/11/11),
#      detailLevel is refused but startIndex/endIndex are IGNORED SILENTLY
#      (review 6384919225), task_id takes the taskId returned by list
#      (prefixed, not the bare session UUID), max_output_length is a hard cap
#      that cuts the END of the window when too low (review 6386103336),
#      a stale store is said in the report instead of
#      concluded as "nothing started", the closing report says whether the
#      previous end was read, and "Ne pas faire" forbids holding a summary or a
#      [DONE] for the real end.
#   9. An unreadable end is reported with its cause, never read as "nothing
#      was in flight": tool failure (list or view), absent conversation and
#      stale store alike (#5476, 2026-12-19 -- what rx#5477 left); "Ne pas
#      faire" forbids that reading; the artifact check names the worktree
#      status, the unpushed commits, the PR of the branch and the issue
#      thread; the closing report names where the last task had stopped.
#  10. Section 0 comes first: the session that runs /reprise is the seat
#      (user mandate 2026-12-20, relayed by po-2025:claudish, #4343). Its
#      first workspace post is "[REPRISE] session=<id8>"; a doubt about the
#      role or the slot never deletes its cron nor turns into [BLOCKED]; a
#      session that does not answer is no longer the seat. The removed
#      "titulaire incertain" clause (it made lanes delete their cron or
#      block) must not come back. The [REPRISE] leaves only once CronList
#      shows the seat cron armed; a handed-over session where the user types
#      /reprise becomes the seat again (section 0 prevails over 1.7), while a
#      /reprise that comes from a peer, a WAKE or a dispatch neither arms nor
#      posts [REPRISE] (web1 review of rx#5556, P3-1).
#  11. Ceding has an order (web1 review of rx#5556): a session cedes only on
#      the [REPRISE] of another session that carries its machine AND its
#      workspace and is newer than its own [REPRISE] (or its first post).
#  12. Size ceiling (#5632, 2026-12-22): 9000 characters, line endings
#      counted as one. Claude Code re-injects the whole body of a command
#      after every compaction of the session that ran it. Provenance,
#      measurements and mandates live in
#      docs/harness/reference/reprise-command.md, which the command names.
#  13. The read of the previous end is delegated to a Haiku sub-agent (rx#5039
#      cut 2, claudish, 2026-12-28): the seat never loads the conversation_browser
#      schema; it hands the brief of section 2 to the sub-agent, which makes
#      the read. A mutant proves the clause goes red without it.
#  14. A seat without a claudish checkout (#5924, 2026-12-29, decision (b) of
#      myia-ai-01): web1 and web2 hold no claudish checkout, so the organ named
#      in section 2 cannot run there. Next to that organ, the command points to
#      section 0: exit 3, or no claudish checkout, the session running /reprise
#      is the seat, nothing to escalate (section 0 already says the seat, its
#      cron and its [REPRISE]; the reference page keeps the wording). Two parts,
#      one mutant each: 'no claudish checkout' sends to section 0, and 'nothing
#      to escalate'.
#   Mutant controls prove the scanner sees it when: each of the three cases
#   loses its action, the creation becomes unconditional, the tool loading is
#   dropped, the proof line loses a field, the proof stops being a re-read,
#   the [DONE] gate drops either half, a WAKE is allowed, the order is
#   reversed, "Cinq champs" goes back to the call item or leaves the proof
#   line, the queued-fire reason loses the ban, a clause or takes the old
#   one back, the last fire leaves the already-armed proof line. An edit that
#   changes nothing is not a mutant: the control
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
#  15. One exception to section 0 (user words of 2026-12-30, relayed by
#      po-2025:claudish, read in the store): the session that claudish
#      scripts/lane-relaunch.py opens after the [HANDOVER] of the lane is
#      the seat -- on myia-po-2025 only. Dropping the script, the
#      [HANDOVER] or the machine widens the exception: each is a finding.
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
            $i0 = $Text.IndexOf('## 0. ')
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
            $s2n = (($Text.Substring($i2, $i4 - $i2)) -replace '\s+', ' ') -replace '\*\*', ''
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
            # A duplicate (an old session still holding a cron) is no longer a
            # session that must not re-arm: the seat arms, the old one cedes.
            foreach ($word in @('/handover', 'worker')) {
                if (-not $s1.Contains($word)) { $findings += "session that must not re-arm is not named: $word" }
            }

            # Point 11: ceding has an order (web1 review of rx#5556). Without
            # "newer than its own [REPRISE]", two resumes on the same day make
            # each other cede and the lane loses both crons.
            if ($s1n -notmatch 'plus r.cent que son propre `\[REPRISE\]` \(. d.faut, que son premier post\)') {
                $findings += 'cede order: a session cedes only on a [REPRISE] of another session newer than its own [REPRISE] (or its first post)'
            }
            if (-not $s1n.Contains('author.machineId') -or -not $s1n.Contains('author.workspace')) {
                $findings += 'cede order: the [REPRISE] that makes a session cede must carry its machine AND its workspace'
            }

            # Point 10: section 0, the seat (user mandate 2026-12-20, #4343).
            if ($i0 -lt 0 -or $i0 -gt $i1) {
                $findings += 'seat: section 0 must exist and come before section 1 -- the session that runs /reprise is the seat'
            } else {
                $s0n = (($Text.Substring($i0, $i1 - $i0)) -replace '\s+', ' ') -replace '\*\*', ''
                if ($s0n -notmatch 'La session qui ex.cute `/reprise` est le si.ge') {
                    $findings += 'seat: section 0 must say that the session that runs /reprise is the seat'
                }
                if (-not $s0n.Contains('[REPRISE] session=<id8>')) {
                    $findings += 'seat: the first workspace post of the seat must be [REPRISE] session=<id8>'
                }
                if ($s0n -notmatch 'ne fait jamais supprimer son cron ni passer en `\[BLOCKED\]`') {
                    $findings += 'seat: a doubt about the role or the slot must never delete the cron nor turn into [BLOCKED]'
                }
                # The [REPRISE] is what makes the old session cede: it must not
                # leave before the seat's cron is proven, or a failed CronCreate
                # plus a cede leaves the lane with no cron.
                if ($s0n -notmatch 'post. une fois que `CronList` montre son cron arm.') {
                    $findings += 'seat: the [REPRISE] is posted only once CronList shows the seat cron armed'
                }
                if ($s0n -notmatch 'Une session rendue \(`/handover`\) . qui le user tape `/reprise` redevient le si.ge') {
                    $findings += 'seat: a handed-over session where the user types /reprise becomes the seat again -- section 0 prevails over 1.7'
                }
                if ($s0n -notmatch 'venu d.un pair, d.un WAKE ou d.un dispatch . celui-l. n.arme pas et ne poste pas `\[REPRISE\]`') {
                    $findings += 'seat: a /reprise from a peer, a WAKE or a dispatch neither arms nor posts [REPRISE]'
                }
                # Point 15: the one exception, with its three limits.
                if ($s0n -notmatch 'Exception \(user, 30/12\), `myia-po-2025` seulement : ouverte par `lane-relaunch\.py` \(claudish\) apr.s le `\[HANDOVER\]` de la lane, la session est le si.ge') {
                    $findings += 'seat: the relaunch exception must name the script, the [HANDOVER] of the lane and the one machine the user agreed for'
                }
            }
            if ($Text -match 'titulaire incertain') {
                $findings += 'seat: the removed "titulaire incertain" clause is back -- it made lanes delete their cron or block'
            }
            if ($npf -notmatch 'une session muette n.est plus le si.ge') {
                $findings += '"Ne pas faire": waiting for a session that does not answer -- a silent session is no longer the seat'
            }

            # Point 4: what the call fixes, then the proof line and the [DONE] gate.
            foreach ($field in @('expression', 'prompt exact', 'r.current', 'session titulaire')) {
                if ($s1n -notmatch $field) { $findings += "call field is not named: $field" }
            }
            if ($s1n -notmatch '`<id>` . `<expression>` . `<prompt>` . seul . prochain tir') {
                $findings += 'proof line: id, expression, prompt, "seul", next fire -- one of the five is missing'
            }
            # "Cinq champs" names the proof line, not the fields the call fixes.
            $mProof = [regex]::Match($s1n, 'CronList` de preuve apr.s toute cr.ation')
            $iCall = $s1n.IndexOf('`recurring`)')
            $iCinq = $s1n.IndexOf('Cinq champs')
            if (-not $mProof.Success -or $iCall -lt 0 -or $iCinq -lt 0) {
                $findings += 'proof fields: the call item (recurring), the proof item (CronList as the proof) and the words "Cinq champs" must all be there'
            }
            elseif ($iCinq -lt $mProof.Index) {
                $findings += 'proof fields: "Cinq champs" names the proof line (id, expression, prompt, seul, prochain tir), not what the call fixes'
            }
            if (-not $mProof.Success) {
                $findings += 'the proof of a re-arm must be a new CronList read, not the success of the call'
            }
            else {
                # Already armed: the proof also carries the last fire -- CronList
                # proves the registration, not the firing.
                $proof = $s1n.Substring($mProof.Index)
                if ($proof -notmatch 'sixi.me slot, dernier tir' -or $proof -notmatch 'CronList` prouve l.enregistrement, pas le tir') {
                    $findings += 'already armed: the proof line must carry the last fire as an optional sixth slot, compared with the cadence -- CronList proves registration, not firing'
                }
            }
            if ($s5n -notmatch 'id \+ prochain tir') {
                $findings += 'DONE gate: the closing report must require the cron id and the next fire before any [DONE]'
            }
            if (-not $s5n.Contains('[BLOCKED]')) {
                $findings += 'DONE gate: no cron id means [BLOCKED], never a [DONE]'
            }
            if (-not $npf.Contains('session rendue') -or $npf -notmatch 'cron d.une autre lane') {
                $findings += '"Ne pas faire": must forbid re-arming from a handed-over session or a worker, and creating the cron of another lane'
            }
            # 1.7 makes the seat arm while an old session still holds a cron;
            # a ban on re-arming "from a duplicate" would read as the opposite.
            if ($npf -match '(?m)^- R.armer depuis[^\r\n]*doublon') {
                $findings += '"Ne pas faire": must not forbid re-arming from a "doublon" -- the seat arms even when an old session still holds a cron (1.7)'
            }

            # Point 5: a neighbouring lane is re-armed by its own holder.
            foreach ($word in @('ListAgents', 'SendMessage', 'titulaire connu')) {
                if (-not $s1n.Contains($word)) { $findings += "the neighbouring lane is not reached from its holder: $word is missing" }
            }
            if ($s1n -notmatch 'Pas de `\[WAKE-CLAUDE\]`' -or $s1n -notmatch 'pas de nouvelle session') {
                $findings += 'a neighbouring lane must be re-armed by message to its holder: no WAKE, no new session'
            }

            # Point 6: no catch-up while a turn is running -- for the measured reason.
            if ($s1n -notmatch 'Pas de rattrapage quand un tour est en cours') {
                $findings += 'catch-up: no one-shot while a turn is running'
            }
            if ($s1n -notmatch 'le harnais met en file ce tir et le d.livre . la fin du tour' -or
                $s1n -notmatch 'one-shot lanc. pendant le tour doublerait ce tir' -or
                $s1n -notmatch 'la fin du tour : v.rifier que le tir mis en file est bien arriv.') {
                $findings += 'catch-up: the reason must be the measured one -- the harness queues the fire and delivers it when the turn ends, so a one-shot would double it; the check is at the end of the turn'
            }
            if ($s1n -match 'ce tour est le cycle') {
                $findings += 'catch-up: "ce tour est le cycle" is not the reason -- a turn may be unrelated to the cycle'
            }

            # Point 8: the end of the previous conversation is read first, by
            # conversation_browser, and a stale store is said, not concluded
            # (#5475, 2026-12-17).
            if ($s2n -notmatch 'fin de la conversation pr.c.dente, avant les canaux') {
                $findings += 'previous end: section 2 must read the end of the previous conversation first, before the channels'
            }
            if ($s2n -notmatch 'La source est le canal et la fin de la conversation pr.c.dente') {
                $findings += 'previous end: the channel is not the only source any more -- the end of the previous conversation is'
            }
            foreach ($word in @('conversation_browser', 'jamais le JSONL de session', 'action:"current"', 'action:"list"', 'workspacePathMatch:"normalized"', 'action:"view"', 'messageRange', 'du `messageCount` de la liste')) {
                if (-not $s2n.Contains($word)) { $findings += "previous end: the read is not specified: $word is missing" }
            }
            # The machine filter has its own clause: "machineId" alone is also
            # met in "author.machineId" further down section 2, so a mutant of
            # the list line alone would otherwise change nothing (review
            # 6384919225, P3).
            if ($s2n -notmatch 'avec `machineId`, `workspace`') {
                $findings += 'previous end: the list must be filtered by machineId, workspace and workspacePathMatch -- the machine filter is what keeps the lane in the list'
            }
            if ($s2n -notmatch 'sans filtre de machine la liste est tronqu.e ') {
                $findings += 'previous end: without the machine filter the list is truncated -- said as measured'
            }
            if ($s2n -notmatch 'sur `task_id`') {
                $findings += 'previous end: view takes task_id -- taskId is the summarize alias and the tool refuses it'
            }
            # Review 6386103336: the value is the prefixed taskId of list, not
            # the bare session UUID (measured: "not found in cache").
            if ($s2n -notmatch 'sa valeur est le `taskId` rendu par `list`') {
                $findings += 'previous end: task_id takes the taskId returned by list (prefixed), not the bare session UUID'
            }
            if ($s2n -notmatch 'pas l.UUID nu de la session') {
                $findings += 'previous end: the bare session UUID is said to be enough for task_id'
            }
            # Review 6386103336: a too-low max_output_length cuts the END of
            # the window -- the symmetric defect of a read that looks bounded.
            if ($s2n -notmatch 'trop bas, il coupe la fin de la fen.tre') {
                $findings += 'previous end: max_output_length is a hard cap that cuts the END of the window when too low'
            }
            if ($s2n -notmatch 'le relever jusqu.+un dernier message entier, ou r.duire la fen.tre') {
                $findings += 'previous end: a cut end is raised to a whole last message, or the window is reduced'
            }
            # Review 6464161516 (PR #5633): four gestures or bans that the
            # shortening had moved to the reference page only.
            if ($s2n -notmatch '`max_output_length` born. \(5 000\)') {
                $findings += 'previous end: view is not told to bound max_output_length -- the served default is 100000 characters'
            }
            if ($s2n -notmatch 'en .chec \(timeout, `pg_tier` incomplet\)') {
                $findings += 'previous end: a partial list (pg_tier) is not named as a failed read'
            }
            if ($s1n -notmatch 'annonc. \(`\[INFO\]`\) et dit au user') {
                $findings += 'catch-up: the one-shot is announced on the dashboard but the user is not told'
            }
            if ($s1n -notmatch 'coordinate\.md`, ne pas la recopier') {
                $findings += 'cadence: the ai-01 CronCreate line is pointed at without the ban on copying it'
            }
            if ($s2n -notmatch 'messageRange` .\s+seul compte qui borne') {
                $findings += 'previous end: the messageRange total is the only count that bounds the view -- the list messageCount and the view "Messages:" line are two others'
            }
            # Measured 2026-12-17 (review 6384919225, P2): detailLevel is
            # refused, startIndex alone raises nothing and the view renders
            # the whole thread. The first version of this command said "the
            # tool rejects them": wrong for startIndex, and the dangerous
            # half -- a bounded-looking read that is not bounded.
            if ($s2n -notmatch 'startIndex`/`endIndex` \(`summarize`\) sont ignor.s en silence') {
                $findings += 'previous end: startIndex/endIndex are IGNORED SILENTLY by view, not rejected -- the read must say so'
            }
            if ($s2n -match 'outil les refuse') {
                $findings += 'previous end: "the tool rejects them" is the measured-wrong sentence -- detailLevel is refused, startIndex is ignored silently'
            }
            if ($s2n -notmatch 'la fin r.elle n.a pas .t. lue : le dire dans le rapport, ne pas conclure') {
                $findings += 'previous end: a store whose end is stale must be said in the report, never concluded as "nothing started"'
            }
            if ($s2n -notmatch 'il diff.re du `messageCount` de la liste') {
                $findings += 'previous end: the view bound must be taken from the messageRange total, which differs from the list messageCount'
            }
            if ($s5n -notmatch 'fin de la conversation pr.c.dente a .t. lue') {
                $findings += 'previous end: the closing report must say whether the previous end was read (section 2)'
            }
            # Cut 2 of rx#5039 (claudish, 2026-12-28): the seat no longer loads
            # the conversation_browser schema -- a Haiku sub-agent makes the read.
            if ($s2n -notmatch 'par un sous-agent Haiku qui appelle `conversation_browser`') {
                $findings += 'previous end: the read is delegated to a Haiku sub-agent, so the seat never loads conversation_browser'
            }
            if ($npf -notmatch 'Tenir un r.sum. .*fin r.elle\*{0,2} de la conversation\s+pr.c.dente') {
                $findings += '"Ne pas faire": a summary (compaction, handover) or a [DONE] must not be held for the real end of the previous conversation'
            }
            # #5476: an unreadable end -- tool failure or absent conversation,
            # not only a stale store -- is said with its cause, never read as
            # "nothing was in flight"; the artifact check names its tools;
            # the closing report names where the last task had stopped.
            if ($s2n -notmatch 'Un `list` ou un `view` en .chec .*?une conversation introuvable : m.me cas . le dire avec sa cause, ne jamais conclure') {
                $findings += 'previous end: a list or view failure, or an absent conversation, must be said with its cause, never concluded as "nothing started"'
            }
            if ($npf -notmatch '(?m)^- Lire une fin \*\*illisible\*\* [^\r\n]*comme . rien\r?\n  n..tait en cours . : la rapporter avec sa cause') {
                $findings += '"Ne pas faire": an unreadable end (tool failure, absent conversation, stale store) must not be read as "nothing was in flight" -- it is reported with its cause'
            }
            if ($s2n -notmatch 'le worktree \(`git status`\), les commits non pouss.s, la PR de la branche \(`gh pr view`\) et le fil de l.issue \(`gh issue view --comments`\)') {
                $findings += 'previous end: the artifact check of what was in flight names the worktree status, the unpushed commits, the PR of the branch and the issue thread'
            }
            if ($s5n -notmatch 'o. la derni.re t.che s..tait arr.t.e : le dernier geste sans suite, nomm.\.') {
                $findings += 'previous end: the closing report must name where the last task had stopped (the last gesture without a follow-up)'
            }

            # Point 14: a seat without a claudish checkout (#5924). The organ
            # named in section 2 needs a claudish checkout; web1 and web2 hold
            # none, so next to that organ the command points to section 0. Each
            # part is a finding of its own: half a pointer is not a seat
            # established.
            $seatParts = @(
                @{ Part = 'pas de checkout `<claudish>` : .0'; Why = 'no claudish checkout sends the seat to section 0' }
                @{ Part = 'rien . escalader'; Why = 'nothing to escalate' }
            )
            $iSeat = 0
            foreach ($seatPart in $seatParts) {
                $iSeat++
                if ($s2n -notmatch $seatPart.Part) {
                    $findings += "seat without claudish ($iSeat/2): $($seatPart.Why) -- a part of the sentence is missing"
                }
            }

            return $findings
        }

        # Point 12: the size of the command, line endings counted as one so a
        # CRLF checkout and an LF one give the same number.
        $script:sizeCeiling = 9000
        function Get-RepriseSizeFinding {
            param([string]$Text)

            $size = $Text.Replace("`r`n", "`n").Length
            if ($size -gt $script:sizeCeiling) {
                return "size: $size characters, ceiling $($script:sizeCeiling) -- move provenance and measurements to docs/harness/reference/reprise-command.md instead of raising the ceiling"
            }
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
        ($findings -join "`n") | Should -Match 'previous end'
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

    It 'the command stays under its size ceiling (it is re-injected after every compaction)' {
        Get-RepriseSizeFinding -Text $script:repoText | Should -BeNullOrEmpty
    }

    It 'the size counts characters, not line endings: a CRLF copy gives the same verdict at the ceiling' {
        $line = ('x' * 99) + "`n"
        $atCeiling = $line * 90
        $atCeiling.Length | Should -Be $script:sizeCeiling
        Get-RepriseSizeFinding -Text $atCeiling | Should -BeNullOrEmpty
        Get-RepriseSizeFinding -Text $atCeiling.Replace("`n", "`r`n") | Should -BeNullOrEmpty
        Get-RepriseSizeFinding -Text ($atCeiling + 'x') | Should -Match '^size: 9001 characters'
    }

    It 'the reference that carries the provenance exists and the command names it' {
        $script:repoText.Contains('docs/harness/reference/reprise-command.md') | Should -BeTrue
        Test-Path (Join-Path $script:repoRoot 'docs/harness/reference/reprise-command.md') | Should -BeTrue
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

    It 'MUTANT S1: section 0 is dropped (the seat rule is gone)' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '## 0. ' -Put '### Le siege '
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'seat: section 0 must exist'
    }

    It 'MUTANT S2: the [REPRISE] tag leaves section 0' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '`[REPRISE] session=<id8>`' -Put 'un message'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'seat: the first workspace post'
    }

    It 'MUTANT S3: the uncertain-holder clause comes back' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^(\| \*\*Session rendue ou worker\*\*)' -Put '| **Session rendue, worker, doublon ou titulaire incertain**'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'titulaire incertain'
    }

    It 'MUTANT S4: a doubt may delete the cron again' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'ne fait jamais supprimer son cron ni passer en' -Put 'peut faire supprimer son cron ou passer en'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'seat: a doubt about the role'
    }

    It 'MUTANT S5: ceding loses its order (newer than its own [REPRISE])' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '\*\*plus r.cent que son propre `\[REPRISE\]`\*\*' -Put 'quel qu il soit'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'cede order: a session cedes only on a \[REPRISE\] of another session newer'
    }

    It 'MUTANT S6: "Ne pas faire" forbids re-arming from a duplicate again' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^- R(.)armer depuis une session rendue ou un worker ;' -Put '- R$1armer depuis une session rendue, un worker ou un doublon ;'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'must not forbid re-arming from a "doublon"'
    }

    It 'MUTANT S7: the [REPRISE] leaves before the seat cron is proven' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'post(.) \*\*une fois que\s+`CronList` montre son cron arm.\*\*' -Put 'post$1 aussit$1t'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'seat: the \[REPRISE\] is posted only once CronList'
    }

    It 'MUTANT S8: a handed-over session stays handed over when the user types /reprise' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'Une session rendue \(`/handover`\) . qui le user tape\s+`/reprise` redevient le si.ge' -Put 'Une session rendue reste rendue'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'section 0 prevails over 1.7'
    }

    It 'MUTANT S9: a /reprise from a WAKE or a dispatch may arm again' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'celui-l. n.arme pas et ne poste pas\s+`\[REPRISE\]`' -Put 'celui-la arme aussi'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'neither arms nor posts \[REPRISE\]'
    }

    It 'MUTANT S10: the relaunch exception loses <what>' -ForEach @(
        @{ what = 'its machine'; find = '`myia-po-2025` seulement'; put = 'toute machine' }
        @{ what = 'the [HANDOVER]'; find = 'apr.s\s+le `\[HANDOVER\]` de la lane, la session'; put = 'la session' }
        @{ what = 'the script'; find = 'ouverte par `lane-relaunch\.py` \(claudish\)'; put = 'ouverte par un pair' }
    ) {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find $find -Put $put
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'the relaunch exception must name'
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

    It 'MUTANT 12: "Cinq champs" goes back to the item of the call' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '4. **Ce que fixe l''appel**' -Put '4. **Cinq champs**'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'Cinq champs" names the proof line'
        $findings | Should -Not -Match 'must all be there'
    }

    It 'MUTANT 13: "Cinq champs" leaves the proof line' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '\*\*Cinq champs\*\* dans la ligne . publier' -Put 'La ligne a publier'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'must all be there'
    }

    It 'MUTANT 14: the ban on a catch-up while a turn is running is dropped' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '**Pas de rattrapage quand un tour est en cours**' -Put '**Rattrapage libre**'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'catch-up: no one-shot while a turn is running'
        $findings | Should -Not -Match 'catch-up: the reason'
    }

    It 'MUTANT 15: the old reason comes back ("ce tour est le cycle")' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'quand un tour est en cours** :' -Put 'quand un tour est en cours** : ce tour est le cycle ;'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'ce tour est le cycle" is not the reason'
        $findings | Should -Not -Match 'catch-up: the reason'
    }

    It 'MUTANT 16: the queued-fire mechanism is dropped' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '**met en file ce tir' -Put '**perdrait ce tir'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'catch-up: the reason'
        $findings | Should -Not -Match 'ce tour est le cycle'
    }

    It 'MUTANT 17: the doubling is no longer stated' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find '**doublerait ce tir**' -Put '**ne changerait rien**'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'catch-up: the reason'
    }

    It 'MUTANT 18: the check at the end of the turn is dropped' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '\*\*. la fin du tour\*\* : v.rifier' -Put '**au tour suivant** : verifier'
        ((Get-RepriseContractFindings -Text $mutant) -join "`n") | Should -Match 'catch-up: the reason'
    }

    It 'MUTANT 19: the last fire leaves the already-armed proof line' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'la ligne porte un sixi.me slot' -Put 'la ligne porte un slot de plus'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'already armed: the proof line must carry the last fire'
        $findings | Should -Not -Match 'case "already armed"'
    }

    It 'MUTANT 20: the previous-end paragraph is dropped (the 2026-12-16 state)' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?s)La source est le \*\*canal\*\* et la \*\*fin de la conversation pr.c.dente\*\*\..*?1\. Dashboard workspace' -Put ('La source est le **canal**, pas la memoire vive de la session morte.' + "`r`n`r`n" + '1. Dashboard workspace')
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: section 2 must read the end'
        $findings | Should -Match 'the read is not specified: conversation_browser'
        $findings | Should -Not -Match 'case "missing"'
        $findings | Should -Not -Match 'previous end: the closing report'
    }

    It 'MUTANT 21: the previous end is read after the channels, not before' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'conversation pr.c.dente, avant les canaux\*\*' -Put 'conversation precedente, apres tous les canaux**'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: section 2 must read the end'
        $findings | Should -Not -Match 'the read is not specified'
    }

    It 'MUTANT 22: the conversation list loses its workspace-path match mode' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'workspacePathMatch:"normalized"' -Put 'workspacePathMatch:"exact"'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'the read is not specified: workspacePathMatch:"normalized"'
        $findings | Should -Not -Match 'previous end: section 2'
    }

    It 'MUTANT 23: the JSONL of the session comes back as the source' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'jamais le JSONL de session' -Put 'ou le JSONL de session'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'the read is not specified: jamais le JSONL de session'
        $findings | Should -Not -Match 'previous end: a store whose end is stale'
    }

    It 'MUTANT 24: a stale store is concluded instead of said' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'le dire dans le\s+rapport, ne pas conclure' -Put 'conclure qu aucune tache etait en cours'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: a store whose end is stale'
        $findings | Should -Not -Match 'the read is not specified'
    }

    It 'MUTANT 25: "Ne pas faire" loses the ban on summary-as-real-end' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^- Tenir un r.sum. \([^\r\n]*\r?\n[^\r\n]*\r?\n' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'a summary \(compaction, handover\)'
        $findings | Should -Not -Match 'previous end: section 2'
    }

    It 'MUTANT 26: the closing report no longer says whether the end was read' {
        # Only the "whether read" clause goes: the clause on where the last
        # task stopped stays. Removing both let the generic assertion pass on
        # the other rule's finding, and the control proved nothing (19/12).
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'Une ligne dit si la \*\*fin de la conversation pr.c.dente\*\* a .t.\r?\n  lue \(..\), ou pourquoi non(?= . et, lue, \*\*o. la derni.re t.che s..tait arr.t.e\*\* : le dernier geste)' -Put 'Une ligne dit seulement ceci'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'the closing report must say whether the previous end was read'
        $findings | Should -Not -Match 'the closing report must name where the last task had stopped'
        $findings | Should -Not -Match '"Ne pas faire"'
    }

    It 'MUTANT 27: the view count is taken from the list, not from messageRange' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'diff.re du `messageCount` de la liste' -Put 'vient du `messageCount` de la liste'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'the view bound must be taken from the messageRange total'
        $findings | Should -Not -Match 'previous end: a store whose end is stale'
    }

    It 'MUTANT 28: the conversation list loses its machine filter' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'avec `machineId`, `workspace`' -Put 'avec `machine`, `workspace`'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: the list must be filtered by machineId'
        $findings | Should -Not -Match 'the read is not specified'
    }

    It 'MUTANT 29: view is called with taskId, the summarize alias' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'sur `task_id` \(`taskId` est refus.\)' -Put 'sur `taskId`'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: view takes task_id'
        $findings | Should -Not -Match 'the read is not specified'
    }

    It 'MUTANT 30: the list without the machine filter is said to be complete' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'la liste est tronqu.e ' -Put 'la liste est entiere '
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: without the machine filter the list is truncated'
        $findings | Should -Not -Match 'the list must be filtered by machineId'
    }

    It 'MUTANT 31: the messageRange total is said to be one count among others' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'seul compte qui borne' -Put 'un compte parmi trois'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'previous end: the messageRange total is the only count that bounds the view'
        $findings | Should -Not -Match 'the view bound must be taken from the messageRange total'
    }

    It 'MUTANT 32: startIndex/endIndex are no longer said to be ignored silently' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'sont \*\*ignor.s en silence\*\*' -Put 'sont sans effet'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'startIndex/endIndex are IGNORED SILENTLY by view'
        $findings | Should -Not -Match 'measured-wrong sentence'
    }

    It 'MUTANT 33: the measured-wrong sentence comes back -- "the tool rejects them"' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '`startIndex`/`endIndex` \(`summarize`\) sont\s+\*\*ignor.s en silence\*\*' -Put '`detailLevel` et `startIndex` appartiennent a `summarize` : l outil les refuse ; `endIndex`'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'the measured-wrong sentence'
        $findings | Should -Match 'startIndex/endIndex are IGNORED SILENTLY by view'
    }

    It 'MUTANT 34: task_id value loses the prefixed taskId of list' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'sa valeur est le `taskId` rendu par `list`,\s+pas l.UUID nu de la session\.' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'task_id takes the taskId returned by list'
        $findings | Should -Not -Match 'previous end: view takes task_id'
    }

    It 'MUTANT 35: the max_output_length cut-end sentence is dropped' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '\s+. trop bas, il coupe[^.]*r.duire la fen.tre\.' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'cuts the END of the window'
        $findings | Should -Match 'raised to a whole last message'
        $findings | Should -Not -Match 'startIndex/endIndex are IGNORED SILENTLY by view'
    }

    It 'MUTANT 36: the unreadable-end sentence is dropped (the rx#5477 state)' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'Un `list`\s+ou un `view` \*\*en .chec\*\*[\s\S]*?rien d.entam. .\.\s*' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'a list or view failure'
        $findings | Should -Not -Match 'a store whose end is stale'
    }

    It 'MUTANT 37: an unreadable end is concluded instead of said with its cause' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find 'le dire\s+\*\*avec sa cause\*\*, ne jamais\s+conclure' -Put 'conclure qu aucune tache n etait en cours'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'a list or view failure'
        $findings | Should -Not -Match 'a store whose end is stale'
    }

    It 'MUTANT 38: "Ne pas faire" loses the ban on reading an unreadable end as empty' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '(?m)^- Lire une fin \*\*illisible\*\*[^\r\n]*\r?\n[^\r\n]*\r?\n' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'an unreadable end \(tool failure'
        $findings | Should -Not -Match 'a summary \(compaction'
    }

    It 'MUTANT 39: the closing report no longer names where the last task stopped' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find '\s+. et, lue, \*\*o. la derni.re t.che s..tait arr.t.e\*\* : le dernier geste\s+sans suite, nomm.\.' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'must name where the last task had stopped'
        $findings | Should -Not -Match 'the closing report must say whether'
    }

    It 'MUTANT 40: the artifact check loses its named artifacts' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find ' : le worktree \(`git status`\),\s+les commits non pouss.s, la PR de la branche \(`gh pr view`\) et\s+le fil de l.issue\s+\(`gh issue view --comments`\)' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'names the worktree status, the unpushed commits, the PR of the branch and the issue thread'
        $findings | Should -Not -Match 'the closing report'
    }

    It 'MUTANT 41: the artifact check loses the issue thread only' {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find ' et\s+le fil de l.issue\s+\(`gh issue view --comments`\)' -Put ''
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'names the worktree status, the unpushed commits, the PR of the branch and the issue thread'
        $findings | Should -Not -Match 'the closing report'
    }

    It 'MUTANT 46: the previous-end read goes back to the seat itself' {
        $mutant = Edit-RepriseText -Text $script:repoText -Find 'par un sous-agent Haiku qui' -Put 'par le siege lui-meme qui'
        $findings = (Get-RepriseContractFindings -Text $mutant) -join "`n"
        $findings | Should -Match 'delegated to a Haiku sub-agent'
        $findings | Should -Not -Match 'previous end: section 2'
    }

    It 'MUTANT <N>: <Clause> leaves the command (review 6464161516)' -ForEach @(
        @{ N = 42; Clause = 'the bound on max_output_length'; Find = '`max_output_length` born. \(5 000\)'; Expected = 'not told to bound max_output_length' }
        @{ N = 43; Clause = 'the partial list'; Find = ', `pg_tier` incomplet'; Expected = 'a partial list \(pg_tier\) is not named' }
        @{ N = 44; Clause = 'telling the user'; Find = ' et dit au user'; Expected = 'the user is not told' }
        @{ N = 45; Clause = 'the ban on copying the ai-01 line'; Find = ', ne pas la recopier'; Expected = 'without the ban on copying it' }
    ) {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find $Find -Put ''
        $findings = @(Get-RepriseContractFindings -Text $mutant)
        $findings.Count | Should -Be 1 -Because ($findings -join '; ')
        $findings[0] | Should -Match $Expected
    }

    It 'MUTANT <N>: a part of the pointer for a seat without claudish leaves the command (#5924)' -ForEach @(
        @{ N = 47; Clause = 'the claudish checkout'; Find = 'pas de checkout `<claudish>`'; Expected = 'seat without claudish \(1/2\)' }
        @{ N = 48; Clause = 'nothing to escalate'; Find = 'rien . escalader'; Expected = 'seat without claudish \(2/2\)' }
    ) {
        $mutant = Edit-RepriseText -Text $script:repoText -UseRegex -Find $Find -Put ''
        $findings = @(Get-RepriseContractFindings -Text $mutant)
        $findings.Count | Should -Be 1 -Because ($findings -join '; ')
        $findings[0] | Should -Match $Expected
    }
}
