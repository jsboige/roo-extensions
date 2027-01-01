# codebase_search probe — testing the tool the way a seat uses it

**Instrument:** `scripts/diagnostic/probe-codebase-search.py` · **Cases:** `scripts/diagnostic/codebase-search-probe-cases.json` · **Tests:** `scripts/testing/python/test_probe_codebase_search.py` · **Related:** #4879 (classified deadline), #4880 (content-match bounded probe + cache)

## Why

A seat reported a `codebase_search` call on CoursIA taking more than 50 s. The existing tests could not answer whether the problem was the transport, the relevance or the latency. All of them call the handler as a function with mocked Qdrant and embeddings. None of them goes through the MCP interface a seat actually uses. This probe fills that gap without load-testing production: each case makes one call, and the cases run one after the other.

## Inventory of existing tests and their blind spots

| Test | What it proves | Runs in CI | Blind spot |
|---|---|---|---|
| `src/tools/search/__tests__/search-codebase.tool.test.ts` | response shape, re-ranking, resolution diagnostics | yes | mocked backends; no MCP transport |
| `src/tools/search/__tests__/content-match-resolution-cache.test.ts` | #4880: bounded candidate probe, resolution cache | yes | mocked Qdrant; no real collection |
| `src/tools/search/__tests__/search-codebase.deadline.test.ts` | #4879: a stalled backend yields a classified deadline answer naming the phase | yes | mocked stall; says nothing about real latency |
| `src/tools/search/__tests__/search-live.integration.test.ts` | real services | **no** (excluded, `vitest.config.ci.ts`) | not run anywhere on a schedule |
| `scripts/diagnostic/probe-semantic-known-answer.py` | known-answer relevance through MCP | no (needs services) | it targets `roosync_search`, not `codebase_search` |

Blind spots common to all of them:
1. No test went through `initialize` → `tools/call` for `codebase_search`.
2. No known-answer relevance check ran on a real collection.
3. A successful call carries **no per-phase timing**. The phase is only reported when the deadline cuts the call (`buildDeadlineResponse`).
4. The tool reports the freshness of the served collection (`collection_writer`, `liveness_ratio`), but nothing acted on it. Since #6074 (01/01/2027) the tool acts on it: a hash-matched collection no writer refreshes is left for the live collection of the same repository (`content_match.left_frozen_collection`), and the answer says `corpus_frozen: true` when there is none.

## What the probe does

The probe starts a fresh roo-state-manager child over stdio, from the same entry as a session host. It reuses `McpChild` from the known-answer probe. Then it sends `initialize`, and one `tools/call codebase_search` per case. Each case is scored on three separate axes:

- **transport**: a JSON-RPC answer came back before the client timeout (90 s, above the 50 s server deadline);
- **relevance**: the expected repo-relative path is in the top 5. This applies only to known-answer cases that got a successful answer; otherwise relevance is `null` (not judged);
- **latency**: the wall time stayed within the case budget.

A classified deadline answer (`qdrant_backend_slow` plus the phase) counts as transport OK and latency failed, and it never produces a relevance verdict. Every row also carries the resolution facts: collection, how it was resolved, writer status, liveness, unprobed candidates and served build. With them, a slow backend can be told apart from a stale or wrong collection. Snippets are never printed.

```bash
python scripts/diagnostic/probe-codebase-search.py                       # all cases
python scripts/diagnostic/probe-codebase-search.py --only known-answer-roo-extensions
python scripts/diagnostic/probe-codebase-search.py --workspace-for real-workspace-coursia=D:/dev/CoursIA
```

Exit codes: `0` every case that ran passed; `1` a case failed; `2` instrument failure (the child would not start or initialize, the cases file is invalid, or no case ran: an unknown `--only` id, or every workspace absent). A case whose workspace does not exist on the seat is reported `skipped`.

## Thresholds and why

| Case | Budget | Why |
|---|---|---|
| known answer, roo-extensions | **20 s** | Measured on ai-01: 4.0 s warm (03/12), 11.9 s on the first call of a fresh child (04/12). 20 s covers the cold start and stays well below the 50 s server deadline, so a deadline answer always fails the case. **Per seat:** an independent review measured 39.8 s on the first call on web1 (04/12, right answer, healthy collection), so there the case fails on latency alone. Give such a seat its own budget with a copy of the cases file (`--cases`). |
| real workspace (CoursIA) | **50 s** | The server deadline (`CODEBASE_SEARCH_DEADLINE_MS`, default 50 000). The user-visible failure is a call cut at the deadline: anything that answers before it is within service. |
| relevance | **top 5** | Same criterion as the known-answer probe of `roosync_search` (`MAX_RESULTS = 5`). |

## Slow backend, off production

Case 3 (a slow backend with a bounded delay) is covered by `search-codebase.deadline.test.ts`. That test stalls the mocked Qdrant and embedder and uses a short deadline. It runs in CI and puts no load on any service.

## Where CI comes in

- **Scoring logic:** unit-tested in CI. The `scheduling-harness` job runs `unittest discover -s scripts/testing/python`.
- **Slow backend:** the vitest deadline test runs in CI (see above).
- **Live probe:** it needs real Qdrant and embeddings, so it runs **on a seat**, by hand or from a pre-flight, and **never in CI**. Wiring it into the executor pre-flight is a possible next step; it is not part of this change.

## Measured, 04/12 on ai-01

| Case | Transport | Relevance | Latency | Collection |
|---|---|---|---|---|
| known-answer-roo-extensions | OK | rank 1 | 11.9 s / 20 s | resolved by content-match, writer claimed, liveness 0.92 |
| real-workspace-coursia | OK | not judged | 2.95 s / 50 s | resolved by content-match, **writer-less, liveness 0.48** |

What this tells us about the CoursIA report: on this seat, today, the latency is within budget. What remains is the freshness of the CoursIA collection. It has no writer, and about half of its sampled paths no longer exist. Relevance cannot be judged until it is re-indexed by a writer.

## Not covered yet

- **Per-phase timing on a successful call** needs a roo-state-manager change: expose the phase durations in the success payload.
- A **known answer for CoursIA** makes sense only once its collection has a writer again.
