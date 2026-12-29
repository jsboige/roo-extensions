# Compact identifiers hook (#5520, V1 pilot)

On `PreCompact`, `scripts/hooks/compact-identifiers.js` writes one fixed, short text on stdout. For that event, plain stdout is what Claude Code gives the summarising model as instructions (cap: 10 000 characters per hook). On every other event the hook is silent. Errors are fail-open: a broken hook never blocks a compaction.

The text is the whole treatment. It asks the summary for one section, `Open identifiers`, listing what the open tasks still need: issue and PR numbers with their repository, full commit SHAs, file paths, function names. It gives no other instruction.

## What it tries to fix

On 27 December 2026, on seat `myia-po-2024`, the summary of a cut carried 61.85 % of the identifier units used right after it, against 76.25 % in a control window — 14.40 points fewer. The share re-read afterwards (`p2`) was 17.46 % against 10.68 %, a difference of 6.78 points, CI95 [5.27 ; 7.62], over the pre-registered threshold of 5 points: that is what made V1 worth writing ([protocol](https://github.com/jsboige/roo-extensions/issues/5520#issuecomment-8116878064), then [result](https://github.com/jsboige/roo-extensions/issues/5520#issuecomment-8118216651)). The identifiers still missing after a summary are re-read from the transcript, which costs a request each time. The trial asks whether one fixed request closes part of that gap.

## The trial frame

- **Scope**: one seat, `myia-po-2024`, for the pilot. The hook is wired in that seat's machine settings, so every workspace of the seat receives it. The fleet template (`.claude/configs/settings.template.json`) is not changed until the result is in.
- **Main measure**: `p1` at the cut, share of identifier units carried by the summary, before and after, same instrument, at least 150 eligible cuts in each arm.
- **Guardrail**: the size of the summary in tokens. If it rises by more than 15 %, the trial says so and the hook is unwired.
- **Arms**: the before arm is the frozen corpus measured on 27 December 2026. The after arm is made of the cuts the hook itself logged. A cut that is in neither is in no arm.
- **Rollback**: remove the two hook entries from the seat settings. Nothing else was changed.

The protocol and the readings are on the issue, posted before the first treated cut.

## Log

Each firing appends one line to `~/.claude/compact-identifiers.jsonl`: timestamp, event, session, trigger, working directory, and on `PostCompact` the character count of the summary. It holds metadata and a size, not conversation content. `COMPACT_IDENTIFIERS_LOG` overrides the path (tests only). The `PostCompact` line is the early signal of the guardrail; the token count that decides is read from the transcripts by the trial instrument, on both arms.

`PostCompact` exists since Claude Code 2.1.76. On an older version only the `PreCompact` entry does anything.

## Tests

`node scripts/hooks/tests/compact-identifiers.test.js`: plain text on `PreCompact` for both triggers, silence on every other event and on broken input, the firing log, fail-open. CI runs the suite as its own step.
