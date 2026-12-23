# user-words-journal — what the user said survives the session

**Script:** [`scripts/hooks/user-words-journal.js`](../../../scripts/hooks/user-words-journal.js)
**Tests:** [`scripts/hooks/tests/user-words-journal.test.js`](../../../scripts/hooks/tests/user-words-journal.test.js) (53 assertions, run in CI, static job)
**Origin:** user, 20/10/2026.
- « si tu n'as pris aucune note de tout ce que je t'ai dit entre hier et aujourd'hui, c'est comme si je pissais dans un violon car tu auras tout oublié demain »
- « un resserrage de harnais pour lutter non pas seulement contre l'entropie, mais aussi sur l'amnésie systémique »

## The failure it closes

- Agent memory records what the agent **did**: cycles, merges, decisions. It does not record what the user **said**.
- Within a session, every compaction summary is written by the agent itself, so a directive it under-weighted disappears without a trace.
- Across sessions, nothing re-reads a transcript.

Measured on ai-01, 18-20/10, one coordinator session: 13 compactions, 16 human messages, 7 of them sent mid-turn. The prose rule written for the same failure on 02/10 did not prevent it.

## Mechanism

| Event | Role |
|---|---|
| `Stop`, `PreCompact` (and `SessionEnd` if wired) | **capture**: incremental scan of the transcript from a stored byte offset; every entry marked `origin.kind == "human"` is appended verbatim to the journal |
| `SessionStart` (`startup`, `resume`, `clear`, `compact`) | **recall**: last 7 days of the journal, chronological, injected as `additionalContext` (budget 8000 characters, newest kept, overflow named) |

Two transcript shapes carry human words. Both were measured on 20/10, Claude Code 2.1.301:
- `type:"user"` with `origin.kind:"human"` is a typed prompt;
- `type:"attachment"` with `attachment.type:"queued_command"` and `attachment.origin.kind:"human"` is a message sent **mid-turn**. That is the founding case, so a capture that misses it misses the point.

Never captured, because they carry no human origin:
- cron-fired prompts;
- task notifications (`origin.kind:"task-notification"`);
- skill bodies (`isMeta`);
- compaction summaries;
- tool results.

A typed slash command is kept as `/cmd args` only when it has arguments.

**Files** sit in the workspace's own memory directory, `<dir of transcript_path>/memory/`:
- `user-words-journal.jsonl`: one line per message, `{ts, session_id, key, text}`;
- `user-words-journal.state.json`: byte offset per transcript, plus the last 2000 seen keys used for dedup;
- `user-words-journal.done.json`: marks of one-off instructions already executed, `{<key>: {date, session, proof}}` (#5516, optional — absent means no mark).

## One-off instructions already executed (#5516)

Measured on web2 (15/12): a one-off request (« faire la passation ») was executed, then re-injected as an active instruction in every new session for 7 days — to lane sessions and to read-only meta-analyst sessions alike. The editor tag `<ide_opened_file>` glued to the user's word was re-injected whole.

**Editor tags.** `<ide_…>` blocks (paired, self-closing, or lone) are stripped from the **re-injected** text only; the journal keeps the full text. A message that was only editor context says nothing and is not re-injected.

**Explicit mark.** The lane that executed the instruction marks its entry — nothing is marked by deduction, nothing is erased:

```bash
node <repo>/scripts/hooks/user-words-journal.js --mark-done <key> \
  --journal "%USERPROFILE%\.claude\projects\<hash>\memory\user-words-journal.jsonl" \
  --date YYYY-MM-DD --session <session id> --proof "<PR | message id | command>"
```

- `<key>` must exist in the journal (the entry's `key`); `--date` is `YYYY-MM-DD`; `--session` and `--proof` are required. A second mark of the same key is refused; exit 1 on any refusal, with the reason on stderr.
- The recall re-injects a marked entry under « déjà fait le <date> », one line, in its own section (`Already done … do NOT replay them`), instead of presenting it as an instruction to apply. When every entry is marked, the header says no instruction is left to apply.
- The user mandate stands: the user's word stays in the journal, is never deleted and stays visible in the recall — only its status changes from "to apply" to "already done, do not replay".
- Marks file override for tests: `USER_WORDS_DONE` (default: journal path with `.jsonl` → `.done.json`).

**Cost** (measured on a 33 MB transcript): first scan 0.2 s, incremental scans about 0.1 s. Every hook path exits 0, so it never blocks a turn or a session.

## Compaction counter (#1997 step 2)

`PreCompact` fires once per compaction, so the same hook also appends one line per `PreCompact` to `compactions.jsonl`, next to the journal:

- fields: `{ts, session_id, machine, trigger}` (`trigger` = `auto` or `manual`, as the payload reports it). No transcript content is written.
- before it, nothing in the repo counted compactions, and reading transcripts by hand is excluded (#1785).
- the count is written before the capture, in its own `try`: a failed capture does not lose the count, and the reverse.
- kill-switch: `USER_WORDS_COMPACTION_COUNTER=0`. Test override: `USER_WORDS_COMPACTIONS`.
- coverage: a seat counts only where the hook is wired on `PreCompact`, and only from its deployment on. A seat without the hook reads as zero, not as "no compaction".

Figure per day and machine, from the memory directory:

```bash
python -c "import json,collections,sys; c=collections.Counter((d['ts'][:10],d['machine']) for d in map(json.loads,open(sys.argv[1],encoding='utf-8'))); [print(k[0],k[1],v) for k,v in sorted(c.items())]" compactions.jsonl
```

## Installation

1. `settings.template.json` carries the three entries. `Deploy-GlobalConfig.ps1` adds them, resolving `<<repo>>` to the main checkout.
   - Signatures are scoped per event since this change: before it, a command already wired on `Stop` counted as present on `PreCompact` and `SessionStart` too, so it was never added there.
2. Backfill once, so the first recall is not empty:
   `node <repo>/scripts/hooks/user-words-journal.js --backfill "%USERPROFILE%\.claude\projects\<hash>" 7`
3. Effect: hooks added to `settings.json` are read when a session starts, not live. A running session picks them up at its next start or resume.

## Rules that go with it

- **The journal is not memory.** It drops out of recall after 7 days. A directive that must last longer is promoted into a memory fiche with the verbatim quote before the end of the cycle.
- **A directive already given is never asked again.** The recall header says so to the model.
- **Privacy:** the journal holds the same text as the transcripts it copies, in the same user profile. It is never versioned, posted or sent.
