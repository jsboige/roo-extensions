# user-words-journal — what the user said survives the session

**Script:** [`scripts/hooks/user-words-journal.js`](../../../scripts/hooks/user-words-journal.js)
**Tests:** [`scripts/hooks/tests/user-words-journal.test.js`](../../../scripts/hooks/tests/user-words-journal.test.js) (167 assertions, run in CI, static job)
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
| `Stop`, `PreCompact` (and `SessionEnd` if wired) | **capture**: incremental scan of the transcript from a stored byte offset; every entry marked `origin.kind == "human"` is appended to the journal, verbatim but for a secret-shaped value, masked (#5846) |
| `SessionStart` (`startup`, `resume`, `clear`, `compact`) | **catch-up**, then **recall**: the transcripts of the project folder that lagged behind are caught up first (#5829), then the last 7 days of the journal are injected as `additionalContext` (budget 8000 characters, newest kept, overflow named); a secret-shaped value is masked there too, so an entry written before the mask is covered (#5846) |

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

## Catch-up at session start (#5829)

**The defect it closes.** The capture is bound to the transcript of the running session (`capture()` reads `payload.transcript_path` from `state.offsets[tp]`), and the capture events wired in `settings.template.json` are `Stop` and `PreCompact` — `SessionEnd` is not wired anywhere. A session that ends **during** a turn (window closed, process killed) fires none of them: its offset stays behind, or the state never heard of its transcript, and the user's last words stay in the transcript instead of the journal. Measured on web1 (26/12, metadata only, no message read): on 30 days, **3 of the 4 messages with words** were journalised, the 4th (08/12 00:01:55Z, 325 098 o never captured, 167 entries) was still absent 18 days later, and only a manual `--backfill` would have taken it back.

**The mechanism.** Every `SessionStart` catches up before the recall:

- the candidates are the **transcripts of the same project folder** (the directory of `payload.transcript_path`) **modified within the recall window** (7 days) — whether the state knows them or not;
- **newest first**, under **one byte budget shared by the whole start** (`USER_WORDS_CATCHUP_MAX_BYTES`, 8 MiB; the last pass may overrun by one over-long line, `USER_WORDS_MAX_LINE_BYTES`). A transcript whose offset is already at its size is skipped without being read and without taking the lock, and discarded **before** the cap of `USER_WORDS_CATCHUP_MAX_FILES` (200 lagging transcripts per start): transcripts already read never push an older lag out of the window;
- a lag that does not fit the budget is **resumed at the next start** — the state keeps the offset, nothing is lost;
- **a start is never blocked**: an error, an unusable state or an exhausted budget leaves the recall exactly as it is; the hook still exits 0 and writes only the recall on stdout.

**One writer at a time.** The state is a read-modify-write, so the seen key only decides between two captures that *follow* each other. The catch-up makes two processes read the *same* transcript (a `Stop` on a sister session, and a start that catches it up), and measured over 40 such races **26 wrote the message into the journal twice**. Each capture pass therefore runs under an exclusive lock next to the state file (`<state>.lock`, `USER_WORDS_LOCK_WAIT_MS`, 1 s max): a hook that cannot take it skips that pass — the bytes stay in the transcript and the next event or the next start resumes them. At session start that wait is paid **once**: the catch-up stops at the first lock not taken, whatever the number of transcripts still lagging (the lock is one for the whole state, so every later attempt would wait for the same holder). A holder that died leaves the file behind; it expires after 30 s. A session restarted inside those 30 s pays the one wait and gives up: the words of a session interrupted mid-capture enter the journal at the first start after the lock has expired, not at this one. A filesystem that refuses the lock gets the unlocked behaviour of before. Kill-switch: `USER_WORDS_STATE_LOCK=0`.

**Measured on po-2024 (26/12, metadata only):** 55 transcripts in the project folder, 8 within the window, 291 MB; the readdir+stat scan costs **2 ms**, and the bytes to catch up were 13.9 MB — more than one budget, so they are resumed over the following starts, newest first.

**What it does not do.** `SessionEnd` is not wired (option (a) of #5829): the catch-up makes it unnecessary, and a session that ends cleanly is caught by its own `Stop` anyway.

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

## Secrets are masked (#5846)

**The defect it closes.** The journal copied every human message word for word, with no masking (read on `origin/main` `86720a7c`, 26/12: no occurrence of `redact`, `mask` or `secret` in the hook). A key typed by the user was therefore written once more on the seat's disk, re-injected into every new session of that workspace for 7 days — so copied into as many transcripts — and exposed to any tool that summarises or publishes that context. Measured on ai-01 the same day: a licence receipt pasted as a `<pasted_content>` block (`License Keys:`, then a 32-character key alone on its line) sat in cleartext in a journal, with a recall window open until 30/12. The journal is the tool the user asked for so that **their words** survive; it does not need to keep their secrets.

**What happens.** At both ends — when the entry is written to the journal, and when it is re-injected — a value that has the shape of a secret is replaced by `<secret masqué>`. Only the value: the rest of the message does not change by a character. An entry written before the mask is masked **at recall only**: the journal is never rewritten. [`redact-local-traces.py`](redact-local-traces.md) (#5156) masks **known** values after the fact, from a keyring; the hook has no keyring and runs *before*, so it recognises **shapes**. For a *name* that announces a secret it uses the organ's lists, and the suite parses the organ's source and asserts the parity of `SECRET_LIKE_NAME`, `DEFAULT_SECRET_NAMES`, `URL_SECRET_PARAMS` and `MIN_SECRET_LEN`. Two forms are its own, because a user writes a message, not a configuration file: the keys that carry their own signature, and the sentence that announces a value.

| Form | Taken | Kept as is |
|---|---|---|
| assignment | `NAME=VALUE` (spaces around `=` allowed: pasted YAML, code), NAME saying `KEY`/`TOKEN`/`SECRET`/… or a standard name, VALUE of 8 characters or more | `export`, paired quotes, a `# note`; a value under 8 characters — the organ's rule: too short has too many chances to be a common word |
| prefix | a key that says what it is, wherever it stands: `sk-…`, `ghp_…`, `github_pat_…`, `glpat-…`, `AKIA…`, `xoxb-…`, `AIza…`, `hf_…`, `npm_…`, `GOCSPX-…`, a JWT, a z.ai key, a Telegram bot token | `sk-agent-…` and any name without one long run of letters and digits |
| phrase | « le mot de passe est … », « mdp : … », « password is … », « le mot de passe de la base : … »: the value holds a digit or a symbol. « ce token … », « la clé … »: 16 opaque characters or more | « le mot de passe est obligatoire », « la clé `docs/…` », « le token ws#2023 » |
| label | `Label: VALUE` on the line, with at most a scheme word after it (`Authorization: Bearer eyJ…`); or a key **alone on its line** among the 20 lines that follow a `Label:` left empty. French labels too: `mot de passe`, `mdp`, `jeton`, `clé`, `clé API`. After a password label, any single word of 8 characters; after a key label, a letter and a digit | a label with sentence punctuation, or one followed by a sentence: that is prose; a hyphenated name (`claude-haiku-4-5`), a path, an issue number |
| dsn | the password of `schema://user:password@host` | a URL without a password |
| url-param | `?param=VALUE` with a param evoking a secret (`sig=` included), VALUE of 8 characters or more | `?id=…`, `?page=…` |
| license | `XXXXX-XXXXX-XXXXX-…`: groups of 4-6 alphanumerics, same length, a letter and (a digit or no lowercase); three groups of four need a digit | a UUID (8-4-4-4-12), a date, a worktree name, a digits-only identifier, a chain of lowercase words, `TODO-DONE-WAIT`, `myia-2023-2024-abcd` |
| pem | a `-----BEGIN … PRIVATE KEY-----` block up to its `END`, or the end of a truncated entry | — |

**Why the label reads its last word only.** Replayed over the 3 100 entries of the 16 journals on ai-01 (26/12), the organ's fragments read on a whole label gave **9 false positives**, all French prose: « ce qui se passe: … », « je vois passer des commits comme https: … », « je t'authentifie sur https: … » — `passe`, `passer`, `passation`, `authentifie` hold `PASS` and `AUTH`. The list is written for variable names. With the last word only, a label without sentence punctuation and a value that is not a sentence, the same replay gives **exactly one replacement — the real case — and no false positive**. The nine sentences are witnesses in the suite.

**Words that hold a fragment.** `passe`, `passer`, `passation`, `author`, `authentication`, `keyboard`, `credits` hold a fragment of the organ's list and name no secret: they are taken out of a name before it is read (`INNOCENT_RE`), except `passe` in « mot de passe ». `max_tokens=100000000` is a count, not a token.

**Review of the first version (27/12).** A probe with the sentences a user types found that `clé : sk-ant-…`, `utilise ce token ghp_…`, « le mot de passe est … » and any bare key stayed in cleartext; that « Voici ce qui se passe : problème réseau » lost a word; that the space before a French colon disappeared; and that a 200 KB string without a space cost 7 to 10 s in a `Stop` hook. Each is a witness in the suite. The replay over the same 3 100 entries now gives **three replacements, all three real** (the receipt above, and a bot token pasted twice in October), and no false positive.

**Not covered, on purpose.** A value under 8 characters; a password of several words, or a plain word announced by a sentence (« le mot de passe est framboise »); a key without a known prefix and without a word that announces it; a multi-line value that is not a PEM block. A seat that **knows** the value masks it everywhere with the organ and a keyring.

**Cost** (27/12, ai-01, Node 24): 43 ms for the 3 100 entries of the seat (883 000 characters), so about 14 µs per message; 20 ms at most for 200 KB of adversarial text without a space — every repetition that can restart inside its own run is bounded, and the suite asserts it. At `SessionStart` only the lines the budget keeps are masked. Every path still exits 0.

**Replaying a seat.** The suite requires the hook as a module: `maskSecrets(text, onMatch)` calls `onMatch({form, name, value})` for every replacement, so a seat counts and reads them without printing an opaque value — a length and a short fingerprint are enough to judge one.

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
- **Privacy:** the journal holds the same text as the transcripts it copies, in the same user profile — but for a secret-shaped value, masked (#5846). It is never versioned, posted or sent.
