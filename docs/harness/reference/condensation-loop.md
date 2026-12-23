# Condensation loop hook (#5307)

On 23 December 2026 the maintainer decided that a session summarised more than four times per hour should write a handover and stop. The SessionStart hook counts each `compact` event and repeats this instruction after every condensation above the limit. It does not force the session to comply. Manual compactions count too.

A session that hands over deletes its cron, so its lane would stay dark until someone opens a new one. The instruction therefore asks for a `[WAKE-CLAUDE] <machine>:<workspace>` line at the end of the `[HANDOVER]` post: the wake listener starts one fresh session, with its usual cooldown. A session started by a worker or by a wake does not post that line, so two looping sessions cannot relay each other for ever.

The counter is per seat and per session. Its temporary state is in the system temporary directory under `condensation-loop/`. The durable log is `~/.claude/condensation-loop.jsonl`; it contains counts and session metadata, not conversation content.

`CONDENSATION_LOOP_MAX` sets the limit (default 4). Set it to `0` to count without instructing. `CONDENSATION_LOOP_WINDOW_MIN` sets the window in minutes (default 60). `CONDENSATION_LOOP_LOG` overrides the log path. Invalid non-negative integer settings fall back to their defaults. Hook errors are fail-open; an unreadable state file restarts the count at zero.

Tests: `node scripts/hooks/tests/condensation-loop.test.js`. CI runs them through `scripts/testing/python/test_condensation_loop_hook.py`.
