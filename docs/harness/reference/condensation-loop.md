# Condensation loop hook (#5307)

On 23 December 2026 the maintainer decided that a session summarised more than four times per hour should write a handover and stop. The SessionStart hook counts each `compact` event and repeats this instruction after every condensation above the limit. It does not force the session to comply. Manual compactions count too.

A session that hands over deletes its cron, so its lane would stay dark until someone opens a new one. The instruction therefore asks for a `[WAKE-CLAUDE] <machine>:<workspace>` line at the end of the `[HANDOVER]` post: the wake listener starts one fresh session, with its usual cooldown. That session does one turn and ends: it clears urgent work, it does not hold the lane or its cron (measured on ai-01 on 23 December 2026: two wake sessions, about 2 and 45 minutes). The lane is back when an interactive session runs `/reprise`. A session started by a worker or by a wake does not post that line, so two looping sessions cannot relay each other for ever.

The counter is per seat and per session. Its temporary state is in the system temporary directory under `condensation-loop/`. The durable log is `~/.claude/condensation-loop.jsonl`; it contains counts and session metadata, not conversation content.

`CONDENSATION_LOOP_MAX` sets the limit (default 4). Set it to `0` to count without instructing. `CONDENSATION_LOOP_WINDOW_MIN` sets the window in minutes (default 60). `CONDENSATION_LOOP_LOG` overrides the log path. Invalid non-negative integer settings fall back to their defaults. Hook errors are fail-open; an unreadable state file restarts the count at zero.

## Why a session loops, and what a lane can do about it

Measured on ai-01 on 23 December 2026 (13 sessions, [#5307](https://github.com/jsboige/roo-extensions/issues/5307#issuecomment-7994320600)): the six sessions the guard stopped restarted after each summary with 94,000 to 147,000 tokens already in a window of about 267,000, then filled the rest in 5 to 15 minutes. Two things set that pace.

- **The floor**, loaded again after every summary: instructions (`CLAUDE.md`, rules, `MEMORY.md`), the full text of each command already run, the schema of each tool fetched with `ToolSearch`, and the summary itself. Keep the text of a command run by cron short, with its details in a reference page; a command above 60,000 characters is attached twice on ai-01 ([#5627](https://github.com/jsboige/roo-extensions/issues/5627)). Fetch only the tools in use.
- **The refill**, mostly `Bash` output (51 to 76 % in those six sessions). Send a long output to a file and read the useful lines.

Tests: `node scripts/hooks/tests/condensation-loop.test.js`. CI runs them through `scripts/testing/python/test_condensation_loop_hook.py`.
