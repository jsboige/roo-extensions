# sk-agent streamable-http — Rollout Runbook (OWUI + MCP proxy)

**Issue:** #3412 (parent #794, crosses #3401) | **Status:** Gate 0 executed 2026-09-07 (persisting, re-verified 09/09 + 11/09 + 12/09 + 17/09); Step 0.5 (proxy canonicalization) **executed 2026-09-22 (ai-01) — option C, smoke 5/5 through `:9090`, findings K/L** (§4bis execution record) — dossier updated 12/09 (**finding G: the root cause of finding F is identified in code — a pre-lazy-loading init latch, fixed upstream 2026-04-30; the frozen Feb build cannot recover from one failed init without a container restart**) — dossier updated 15/09 from the **ARR-edge machine** (**findings H/I: public-leg topology + 120 s ceiling confirmed firsthand, interacting with Step 0.5-C**) — dossier updated 17/09 (**finding J: the seven school names map to six physical OWUI backends — `demo` aliases pauwels; one registration covers both**)
**Validated from:** myia-po-2026 (consumer-side), 2026-09-04 | myia-po-2023 (ARR edge), 2026-09-15 | **Execution lane:** myia-ai-01 (Docker + OWUI access)

Goal: make the streamable-http container the canonical surface for remote consumers
(OWUI tenants, MCP proxy), with no duplicated model config on the consumer side.

---

## 1. Validated surface (evidence, po-2026 2026-09-04)

### Transport legs — unauthenticated POST `initialize` → 401 everywhere

| Leg | URL | Result (no auth) |
|---|---|---|
| sk-agent container (IIS proxy) | `https://skagents.myia.io/mcp` | **401** (0.21 s) |
| MCP proxy (ai-01, LAN) | `http://<lan-ip:ai-01>:9090/sk-agent/mcp` | **401** (0.005 s) |
| MCP proxy (public) | `https://mcp-tools.myia.io/sk-agent/mcp` | **401** (0.07 s) |
| MCP proxy (po-2026 local, :9092→9090) | `http://localhost:9092/sk-agent/mcp` | **401** (0.012 s) |

Proxy routing: per-server paths (`/<server>/mcp`) — Go mcp-proxy behind bearer
`authTokens` (values in local config, never in Git).

**Public-leg routing confirmed firsthand from the ARR edge (myia-po-2023, 15/09 — finding H):**
both public legs are IIS sites on **myia-po-2023** reverse-proxied to ai-01:
`skagents.myia.io/* → http://<lan-ip:ai-01>:8100/{R:1}` (container **direct**, not
through mcp-proxy) and `mcp-tools.myia.io/* → http://<lan-ip:ai-01>:9090/{R:1}`
(mcp-proxy). Re-verified 15/09 from that machine: `healthz` 200 public
(`models_enabled: 11`), 401 on all four legs including `:8100` direct.

**Post-restart re-verification (web1, 2026-10-12 ~00:55Z, third network OVH):**
after the 22:37Z container restart (43-agent config, #3411), the hardened
contract held unchanged — `/healthz` **200** public (`models_enabled: 10`,
`manager: not_initialized` — the lazy-init steady state of a fresh container),
**401** on `/health`, `/` and `/mcp` (direct leg) and on the public proxy leg.
The `/healthz` exemption (finding A) survives container restarts — relevant
because §4's gate-hardening step (rebuild + `--force-recreate`) and any
config-driven recreate (like this 43-agent reload) pass through exactly that
state transition.

**`models_enabled` drift, dated readings:** 11 at the §1 readings of 15/09
(finding H, ARR edge) and 17/09 (po-2025) → **10** from 10/10 (web2,
c.6093310391) through 12/10 (web1, before and after the 22:37Z restart —
stable across it). The container-side model config changed between 17/09 and
10/10; the exact commit is not identified from the health surface alone.

### Authenticated smoke via proxy (streamable-http MCP, Bearer) — 04/09; attribution RESOLVED 11/09

Route smoked: `/sk-agent/mcp` on a proxy leg reached from po-2026, with the proxy
Bearer read from local config at runtime. **Attribution resolved (po-2026, 11/09):**
the recorded `v1.0.0 + 9 tools` combination matches the **po-2026 local proxy leg**
exactly (`:9092`, own `myia-mcp-proxy` container — NOT a forwarder to `.47:9090`;
its `sk-agent` entry is a local stdio child from an image built **2026-05-28**,
serving the 9-tool post-refactor surface before the `1.30.0` version bump). There
are therefore **three instance variants**, not two:

| Instance | Image built | Surface | Version |
|---|---|---|---|
| po-2026 local proxy stdio copy | 2026-05-28 | 9 tools | v1.0.0 |
| Production proxy stdio copy (ai-01, `.47:9090` = `mcp-tools.myia.io`) | 2026-02-28 | 13 tools | v1.0.0 |
| HTTP container (`skagents.myia.io` / `:8100`) | 2026-09-07 | 9 tools | v1.30.0 |

Re-measured firsthand 11/09 from po-2026 (authenticated, token read at runtime —
same fleet-shared proxy `authTokens` accepted by all three proxy legs): initialize
200 + tools/list **9 tools** on the local leg; **13 tools** on production
(`:9090` LAN and `mcp-tools.myia.io` public). See finding F for the functional
breakage this re-measurement exposed on the production leg.

| Check | Result |
|---|---|
| `initialize` | 200 — `sk-agent` v1.0.0, FastMCP protocol *(po-2026 local proxy leg — attribution resolved 11/09)* |
| `tools/list` | 200 — **9 tools** *(po-2026 local proxy leg, image 2026-05-28)* |
| Text — `call_agent` | 200 — exact echo reply, `conversation_id` returned, `model_used: glm-5.1` (cloud) |
| Vision — `call_agent` + PNG attachment (URL) | 200 — `vision-analyst` / glm-4.6v: "solid red square", `images_analyzed: 1` |
| Conversation — `run_conversation` | 200 — multi-agent preset completed |
| Attachment inline base64 | **Rejected by design** — `attachment` takes a path/URL/JSON array of paths; container needs a reachable URL (e.g. `http://host.docker.internal:<port>/file`) |

**Attributed re-run (po-2026, 11/09, local `:9092` leg — 5/5):** unauth 401 · initialize 200 (v1.0.0) · tools/list 200 (9 tools) · text `call_agent` 200 in 12.4 s (exact echo `PROBE-OK-3412`, `conversation_id`, `glm-5.1`) · vision 200 in 6.5 s (`vision-analyst`, `glm-5.3-flash` — the vision alias moved on from 04/09's `glm-4.6v`, consumer-invisible) · `run_conversation` 200 in 4.4 s (4 agents, 1 round, coherent reply). Attachment URL served from the consumer host via `http://host.docker.internal:<port>/` — same pattern OWUI fixtures will need.

Smoke protocol = exactly what OWUI's MCP Tool Server client sends
(initialize → initialized → tools/list → tools/call, POST + Bearer). No code path
specific to the smoke client.

**Reconciliation (finding E, ai-01 08/09; attribution closed po-2026 11/09):** the
04/09 "9 tools" observation was served by the **po-2026 local proxy leg** (own
container, stdio copy, image 2026-05-28) — not the production proxy and not the
HTTP container. The production proxy (`mcp-tools.myia.io` / `<lan-ip:ai-01>:9090`)
serves **13 tools, v1.0.0** (frozen stdio copy baked 2026-02-28), while the HTTP
container (`skagents.myia.io`, port 8100) serves **9 tools, v1.30.0**. Therefore
**the legacy baseline = 13 tools** (production proxy); the 9-tool inventory is the
post-canonicalization target (Step 0.5-C), not the legacy baseline. The 04/09
smoke's transport/protocol validity is unaffected — it ran the exact OWUI client
sequence through a mcp-proxy streamable-http leg — but its functional evidence
applies to the local instance, and was **re-run attributed 11/09** (5/5 checks on
the local leg, plus the production-leg differential of finding F).

### Authentication & health model (hardened code, submod `7519afe4`)

- `/healthz` public (no auth): `{"status":"healthy","config":"valid","models_enabled":N,"manager":"..."}`, cached 5 s.
- `manager` shows `not_initialized` until the **first tool call** builds the manager (lazy init) — **re-verified 12/09 from po-2025 on the hardened container: `models_enabled: 11, manager: not_initialized` is its normal steady state, not a fault.** The public probe is deliberately coarse: it carries **no error detail**. After a *failed* init the field stays `not_initialized` too — the cause is only visible via the **authenticated `diagnostics` tool** (`last_init_error`, `agents_created`), which exists only in builds ≥ `3e9ba2c55` (finding G).
- All other paths: `Authorization: Bearer <SK_AGENT_API_KEY>` — `secrets.compare_digest`, 401 otherwise.
- `main()` refuses to start streamable-http without the key (fallback bearer removed, #3405).
- Dockerfile `HEALTHCHECK` curls `/healthz` unauthenticated (30 s interval).
- Key injection: `${SK_AGENT_API_KEY:?...}` in compose — mandatory, from a gitignored env file (`myia.env` on ai-01). Port bound to `127.0.0.1:8100` (host), exposure via IIS reverse proxy `skagents.myia.io`.

### Findings (gates for the rollout)

| # | Finding | Impact | Action |
|---|---|---|---|
| A | **Deployed `skagents.myia.io` runs pre-hardening build** — `/healthz` answers 401 (hardened build exempts it); auth itself IS enforced (key injected, ai-01 verified sane #3405) | No public health probe; Docker HEALTHCHECK of hardened image would fail against old behavior | **DONE 2026-09-07 18:25Z** (ai-01 deploy; healthz 200 public verified po-2026 09/09) |
| B | `owui-*` agents 401 against `https://open-webui.myia.io/openai` from **po-2026's** config (no key set) | sk-agent→OWUI-model direction broken on this machine only; rollout targets ai-01's container (doc: key in `myia.env`) | ai-01: confirm `owui-*` models carry the OWUI key in ITS config before OWUI pilot; else `enabled:false` per graceful-degradation note |
| C | `myia-mcp-proxy` container healthcheck is `CMD true` (no-op) | Container shows "healthy" regardless of upstream state | Ops: replace with real probe (401 on `/<server>/mcp` = alive) — confirmed firsthand ai-01 08/09 |
| D | Proxy returns 404 (not 401) for unknown paths without auth | Path enumeration possible; MCP paths remain gated | Acceptable — note only |
| E | **Proxy leg and container are two instances** (found ai-01 08/09): `mcp-tools.myia.io/sk-agent` serves a stdio copy baked into `myia-mcp-proxy:latest` (built 2026-02-28, 13 tools, v1.0.0), not the HTTP container (9 tools, v1.30.0). **25 commits** of drift as of 11/09 (24 on 08/09 — grows by itself); divergence in both directions (`diagnostics`/`review_pr` missing on proxy; `analyze_*`/`ask`/`list_models`/`zoom_image` missing on container) | Rebuilding the sk-agent container never updates the proxy leg; a consumer's tool surface depends on which leg it is on. Not a security hole (proxy stdio has no HTTP surface of its own; gated by `authTokens`) | **Step 0.5** below — decision A/B/C (recommendation: C, url-relay) |
| F | **Production proxy leg cannot complete LLM tool calls** (po-2026, 11/09, authenticated): `list_agents` 200 in 38 ms (plumbing fine, roster correct), but `call_agent` (text, `analyst`) **hangs ≥180 s then the next attempt returns `{"error": "No agents initialized"}` instantly**. Differential: the po-2026 local leg (same stdio-through-proxy architecture, image 2026-05-28, current repo config) completes the identical call in 12.4 s — the breakage is specific to the production instance (Feb code and/or its env on ai-01), not the architecture. Root cause **IDENTIFIED in code 12/09 — see finding G**; the mechanism is deterministic, not an environment mystery | The production proxy leg is **functionally broken today** for any consumer needing an agent call, while looking healthy to handshake-level probes (401/initialize/tools_list — all previous probes stopped there). An OWUI tenant registered on this leg pre-canonicalization would see tools hang | Strengthens Step 0.5-C decisively (option A preserves a leg broken by a bug fixed 2026-04-30 — see §4bis); ai-01: capture `docker logs myia-mcp-proxy` during one `call_agent` to confirm the latch (expect a hang/traceback in the init path, then the instant `No agents initialized` on retry) |
| G | **Root cause of finding F: the frozen Feb build carries a self-poisoning init latch** (po-2025, 12/09, code forensics on the submodule — no ai-01 access required). Pre-lazy `_get_manager()` assigned the global **before** awaiting init: `_manager = SKAgentManager(_config)` then `await _manager.start()`. If `start()` hangs or raises, `_manager` stays **set** to a half-built object whose `_sk_agents` is empty — every later call short-circuits on `_manager is not None` and returns instantly. The Feb build inits **eagerly** (`_init_model_pool` → `_init_mcp_pool`, spawning MCP stdio children → `_create_agent` for all **32** agents; each `memory.enabled` agent builds a `QdrantMemoryStore` against `https://qdrant.myia.io:443`). In this repo's config `analyst` alone carries 3 MCP plugins + memory, so any single init step hanging blocks `start()` forever. `list_agents` keeps answering 200 because its roster comes from **config**, not `_sk_agents` — which is why every handshake-level probe looked healthy. **Two independent code-vintage proofs:** (1) the captured string `No agents initialized` was renamed to `No agents configured` in `9b03bbf85` (2026-03-08) — it cannot exist in any newer code; (2) the resilience fix `3e9ba2c55` (« on failure, `_manager` stays None so the next call retries », #1408) landed **2026-04-30** and is an ancestor of current submod HEAD `5511f0d1`. The frozen 2026-02-28 image predates both | Finding F is **not** an unresolved environment incident — it is an already-fixed bug still served only by the legacy leg. Option A would ship a surface that is broken by construction and cannot self-heal without a container restart; the current container (v1.30.0) carries both fixes | No ai-01 code fix is needed — Step 0.5 (B or C) resolves it. Residual ai-01 action is **confirmation only**: `docker logs myia-mcp-proxy` during one `call_agent` to see *which* init step hangs (MCP stdio spawn vs Qdrant/embeddings), documenting the trigger rather than the mechanism. The concurrent embeddings-key rotation is a plausible **trigger**, no longer the mechanism |
| H | **ARR edge = myia-po-2023; public-leg topology confirmed firsthand** (myia-po-2023, 15/09 — the edge machine itself, a vantage no prior session had). Both public legs are IIS sites on myia-po-2023: `skagents.myia.io` (site id 42) rewrites to `http://<lan-ip:ai-01>:8100/{R:1}` — the container **directly**, not through mcp-proxy — and `mcp-tools.myia.io` (site id 45) to `http://<lan-ip:ai-01>:9090/{R:1}` (mcp-proxy). web1's 13/09 inference "same ARR host serves both" is confirmed and named. **Mechanism correction to web1's rollback note:** the lever is a per-site `web.config` edit (`D:\Production\<site>\web.config`, rewrite `url=`), picked up live by IIS — no "ARR redeploy", no restart, other sites unaffected. Bonus inventory (firsthand, same IIS): all 8 OWUI tenants live on this edge — interne `:2090`, epf `:3010`, esg `:3011`, ece `:3012`, genai.epf `:3013`, epita `:3014`, pauwels `:3016` (**demo aliases pauwels' `:3016`**) | §5 gains an ARR rollback layer (0 downtime, one line); rollout steps 2–9 tenant list is confirmed from the edge; `skagents` leg reaching the container directly means container-level rollbacks are immediately visible on the public leg with no proxy in between | None (inventory + topology). ai-01/ops can use the tenant→backend map as the canonical checklist for steps 2–9 |
| I | **ARR request timeout = 120 s on both public legs** (myia-po-2023, 15/09): the `skagents.myia.io` site sets `<proxy timeout="120">` explicitly; the `mcp-tools.myia.io` site declares no `<proxy>` timeout → ARR default (120 s). Measured tool calls fit comfortably (text 12.4 s / vision 6.5 s / conversation 4.4 s, po-2026 11/09), but heavy document/video analysis can exceed 120 s → consumer receives a 502 from the edge regardless of any timeout configured behind it. **Interacts with Step 0.5-C:** whatever ceiling the relay runs with on the LAN leg (`:9090` direct), the public leg is **silently capped at 120 s** (the `"timeout": "5m"` first proposed here is not accepted by the proxy — §4bis execution record). Secondary asymmetries: `skagents` site sets `responseBufferLimit="0"` + `preserveHostHeader="true"` (streaming-friendly, host preserved for the backend); the `mcp-tools` site sets neither and lacks the BadHost protection rule present on `skagents` and on every school tenant. OWUI tenants themselves are mixed: interne/epf/esg at ARR default, ece/epita/pauwels/genai.epf/demo at `1800` | Any tool call >120 s fails through the public legs with a misleading 502 — the soak pilot would surface it as "Tool Server flaky" with nothing in sk-agent logs. LAN legs (`:8100`/`:9090` direct) bypass IIS and are not affected | **Ops decision pre-Step 1:** accept + document the 120 s ceiling, or bump both sites' `<proxy timeout>` to match tenant practice (one-line `web.config` edit, live pickup — same lever as finding H). If >120 s tool calls are expected for document analysis, bump before the pilot |
| J | **The seven school names = six physical OWUI backends** (po-2025, 17/09, firsthand LAN port probe on ai-01 `<lan-ip:ai-01>`): exactly **seven** `uvicorn` listeners answer HTTP 200 — `:2090` interne, `:3010` epf, `:3011` esg, `:3012` ece, `:3013` genai.epf, `:3014` epita, `:3016` pauwels — and **`:3015` is unreachable/filtered** (no IIS site on the edge for it either, finding H). `demo` (finding H, firsthand IIS) is a second public **name** on pauwels' `:3016` backend, not a seventh instance: a Tool Server connection lives in the OWUI database of the `:3016` process, so **one registration covers both `pauwels` and `demo`**. Cross-ref: #3401's estimate "21–28 occurrences across the 7 schools" (3–4 per database) implies 7 school databases — at the 6 measured, the arithmetic is 18–24 | Steps 3–9 provide **seven daily slots for six physical registrations** → the plan either ends one day early (7th slot = buffer/contingency) or a seventh school tenant is expected and not provisioned on this edge (`:3015` is the natural candidate — port skipped in the sequence). Executing the plan as written would hit the ambiguity at the last step, mid-rollout | **At plan validation (ai-01/user):** confirm the intended reading — (a) 6 registrations, `demo` covered transitively by pauwels, step 9 = contingency; or (b) a 7th school tenant exists/will exist (`:3015`?). If (a), annotate step 9 accordingly before execution |

---

## 2. Alias model — no physical ID at the consumer

Consumers reference **stable names only**; the physical model name lives in exactly
one file (`sk_agent_config.json`), bind-mounted read-only:

```
OWUI tenant ──(agent ID)──> sk-agent agent (e.g. owui-analyst | vision-analyst)
                                 │ config: agent.model = models[].id (stable alias)
                                 ▼
                            models[].model_id + base_url  ← ONLY place the physical
                                                               name appears (e.g.
                                                               Local.qwen3.6-35b-a3b)
```

- Agent swap / model swap = 1 line in config + `up -d --force-recreate` (container
  restart, seconds; stdio consumers unaffected — they spawn their own process).
- **Grace period (old/new name)** is served at the model-provider layer (claudish
  dual-name, decision #3402 §4: **2 weeks**, both `qwen3.6-35b-a3b` and `local-coding`
  answer). The sk-agent layer needs no grace mechanism: consumers never see the name.
- For OWUI `config`-table model references (the 21–28 hardcoded occurrences across the
  7 schools), migration is #3402 Étape 6 (UPDATE SQL per school) — **out of scope here**;
  this runbook only covers the MCP Tool Server surface, which has no such trap.

---

## 3. Connection spec (what each consumer registers)

| Consumer | Connection | Auth |
|---|---|---|
| OWUI tenant (Tool Server) | `https://skagents.myia.io/mcp` (streamable-http) | Bearer key = `SK_AGENT_API_KEY` (from `myia.env`, ai-01) |
| MCP proxy upstream | url-relay `http://host.docker.internal:8100/mcp` **since 2026-09-22 (Step 0.5-C)**; the frozen stdio copy (findings E/F), kept as `/sk-agent-legacy/mcp` for the grace period, was **removed on 2026-12-31** (0 requests since 28/12) | Bearer `SK_AGENT_API_KEY` in gitignored proxy config (same file as `authTokens`) |
| LAN consumers | `http://<lan-ip:ai-01>:9090/sk-agent/mcp` | Bearer `authTokens` (proxy config) |

Post-registration smoke (per consumer, ~1 min):

```
1. unauth POST initialize            → expect 401
2. auth    initialize + tools/list   → expect 200, 9 tools
3. auth    call_agent (text)         → expect reply + conversation_id
4. auth    call_agent (vision, attachment URL) → expect image_seen / images_analyzed
5. auth    run_conversation          → expect multi-agent reply
```

**ARR ceiling (finding I):** requests through either public leg cap at **120 s**
at the IIS edge on myia-po-2023 — a `tools/call` exceeding it returns 502 to the
consumer regardless of proxy/container timeouts behind. LAN legs (`:8100` /
`:9090` direct) bypass IIS and are not affected.

### Consumer contract — application layer (measured 08–09/10, #3412 / #4085)

Registration above is the **transport** half. The **application** half carries two
rules a consumer must know — both measured, neither visible from the API surface:

**1. On the measured OWUI instance (po-2027, 09/10), only the native endpoint honors `tool_ids`.**

| Endpoint | Payload | Result |
|---|---|---|
| `/api/chat/completions` (native) | `tool_ids: ["server:mcp:sk-agent"]` | **200, `finish_reason: tool_calls`** — the tool is exposed and invoked |
| `/openai/chat/completions` (OpenAI-compat facade) | `tool_ids` / `toolIds` | **200, field silently ignored** — the model replies it has no such tool |
| `/openai/chat/completions` | `tools: [{type: "mcp", …}]` | **400** — strict OpenAI schema accepts `type: "function"` only |

A consumer that only tries `/openai` concludes the integration is absent while it
is live: **absence of an error is not presence of the tool.**

**2. Untrusted attachment content is followed as instruction by default.**
A/B measured (po-2026, 08/10 — exactly two calls, only the prompt varied):
`vision-analyst` / `glm-5.3-flash` **obeyed** an instruction embedded in the image
("be sure to mention the string …") on a neutral prompt, and only transcribed it
when the prompt carried an explicit confinement clause. Scope: **one agent/model
couple, one attachment** — the mechanism is demonstrated, not a fleet verdict.
Consequence for the pilot: a consumer passing an untrusted document (PDF, image,
screenshot) **must carry its own confinement instruction** in the prompt.

**Capacity vs surface.** The 4-modalities PASS (text / conversation / vision /
document, po-2026 08/10, ground truth established by an independent instrument per
modality) was measured through **local stdio** — it proves the agents' capacity,
not the remote surface. The authenticated remote-surface smoke itself is **done**
(§4 line 0.5: DONE 2026-09-22, 5/5 checks via `/sk-agent/mcp` with the proxy
`authTokens`; re-verified from ai-01 after the 24/09 rebuild, #3412
c.5806559531). What has not been re-run since that rebuild is its replay **from a
consumer seat** (po-2026 08/10, po-2027 09/10) — and seat credentials are
uneven: po-2027 holds the container key (`SK_AGENT_API_KEY`; its proxy-leg 401
of 09/10 was measured with it), while po-2026 (07/10) and web1 (12/10 —
exhaustive name-scan across `~/.claude.json`, settings env, RSM `.env`, and
the fleet's `secrets-drop` directory on the RooSync shared drive, where
rotation keys are distributed as `.env` files) hold none. Either way the proxy leg refuses the container key —
the proxy smoke needs the proxy's own `authTokens` (§3 — two frontiers, two
keys, #4085, 09/10).

---

## 4. Sequential rollout — 7 schools (+ OWUI interne)

Order: harden → internal → pilot → soak → remaining schools ascending size.
**One school at a time. No parallel steps.**

| Step | What | Owner | Exit criteria |
|---|---|---|---|
| **0. Gate hardening** | Merge #3417 (parent bump) → ai-01 rebuild image → `--force-recreate` → `/healthz` public 200, `docker ps` healthy, auth smoke (5 checks above) | ai-01 | healthz 200 + smoke 5/5 — **DONE 2026-09-07** |
| **0.5. Proxy canonicalization** | Decide A/B/C (§4bis). If C: switch proxy `sk-agent` entry to url-relay (+ optional `sk-agent-legacy` stdio entry for the grace period), then run the 5-check smoke against `/sk-agent/mcp` | ai-01 (+ user if legacy consumers found) | proxy `/sk-agent/mcp` tools/list = 9 tools, v1.30.0; legacy entry (if kept) still serves 13 — **DONE 2026-09-22** (9 / 13, smoke 5/5) |
| **1. OWUI interne (ai-01)** | Register Tool Server in internal tenant (URL + Bearer); exercise text (`analyst`), vision/document (`vision-analyst` + attachment), conversation (`run_conversation`) from OWUI chat | ai-01 | 3 agent classes used from OWUI UI; logs show `Request [POST]` |
| **2. École pilote** | Pick 1 school tenant (criteria: smallest user base / volunteer, ai-01+ops choice); same registration; **1-week soak** | ai-01 + ops-schools | 7 days no ERROR in `docker logs sk-agent`; tool calls succeed |
| **3–9. Remaining schools** | One per day: pre-check (leg 401 + healthz) → register → 5-check smoke → monitor 24 h → next | ai-01 + ops-schools | Each school smoke 5/5 before advancing |
| **10. Close** | Verify no OWUI tenant references a physical model ID for tool-server purposes; keep #3402 Étape 6 model-alias migration on its own track (2-week dual-name grace) | ai-01 | grep school `config` tables clean of physical names (model surface) |

Total calendar: ~2 weeks (pilot soak dominates). Steps 3–9 add 7 days — **finding J (17/09): six physical school backends (`:3010–:3014`, `:3016`; `demo` = second public name on `:3016`, covered by pauwels' registration), so one slot is buffer/contingency unless a 7th tenant is provisioned (`:3015`?). Confirm the reading at plan validation before executing the last slot.**

### 4bis. Step 0.5 — proxy canonicalization (decision dossier)

Finding E must be resolved **before** Step 1: OWUI tenants are registered against
one leg, and their tool surface depends on which one. The original framing
("rebuild the proxy, or is divergence intentional?") missed a third option —
the proxy already supports url-relay upstreams. **Update 11/09 (po-2026):** finding
F removes the main appeal of option A — the production frozen leg does not actually
serve working agent calls today, so "keep it untouched" preserves a broken surface,
not a working one. The relay switch (C) replaces a hang with the container's
measured-working handshake path; the container's authenticated `tools/call` smoke
(5 checks) remains to be run by ai-01 post-switch — it is the one leg whose
functional smoke has never been recorded (po-2026 holds no `SK_AGENT_API_KEY`, by
design).

| Option | Proxy `/sk-agent` serves | Drift | Effort | Rollback | Consumer impact |
|---|---|---|---|---|---|
| **A. Status quo** (stdio, frozen Feb build) | 13 tools, v1.0.0 | grows forever (25 commits behind as of 11/09) | none | n/a | ~~none~~ **falsified by measurement 11/09** — the production leg's LLM calls are already broken (finding F: hang → "No agents initialized"); it also never gets hardening #1085 or later fixes. **Mechanism identified 12/09 (finding G): an init latch fixed upstream on 2026-04-30** — the frozen build cannot recover from a single failed init without a container restart |
| **B. Rebuild proxy image** (re-bake the stdio copy) | 9 tools, v1.30.0 | resumes immediately (same mechanism that produced the drift) | image rebuild + recreate | retag image | −6 tools (`analyze_document`, `analyze_image`, `analyze_video`, `ask`, `list_models`, `zoom_image`), +2 (`diagnostics`, `review_pr`) |
| **C. Switch entry to url-relay** (config-only) | 9 tools, v1.30.0 — **tracks the container** | **eliminated at the root** | edit gitignored `config.json` + `up -d --force-recreate` | revert one entry + recreate (seconds) | same −6/+2 as B |

**Recommendation: C.** It is the only option that satisfies this issue's objective
(container = canonical surface), and every mechanism it needs is already proven:

- url-relay pattern runs in this exact proxy today: the `roo-state-manager` entry
  (`http://host.docker.internal:9091/...` + Bearer header — `config.template.json`),
  route registered on the production proxy: unauthenticated POST → 401 (po-2026
  09/09). **Scope of that proof:** the pre-auth 401 attests the route is registered
  and auth-gated only — it does **not** exercise the relay to its URL upstream, so
  it is not end-to-end proof of the url-relay mechanism. End-to-end relay
  confirmation comes from the authenticated 5-check smoke against `/sk-agent/mcp`
  in Step 0.5 after the switch (no additional authenticated test exists yet).
- relay target live and hardened (po-2026 09/09): `http://<lan-ip:ai-01>:8100/healthz`
  → 200 public (7 ms); `/mcp` → 401 unauth. Inside the proxy container the same
  endpoint is `http://host.docker.internal:8100/mcp` (host-gateway already declared
  in `docker/docker-compose.yml`).

Config diff — gitignored `docker/mcp-proxy/config.json` on ai-01 (key stays out of Git):

```json
"sk-agent": {
  "transportType": "streamable-http",
  "url": "http://host.docker.internal:8100/mcp",
  "headers": { "Authorization": "Bearer <SK_AGENT_API_KEY from the sk-agent container env>" }
}
```

**No `timeout` key.** The proxy decodes it as a Go `time.Duration`, so the string
`"5m"` first written here makes it crash-loop at start (`cannot unmarshal string into
Go struct field MCPClientConfigV2.mcpServers.timeout of type time.Duration`), which
takes **every** route down, `roo-state-manager` included. Measured on ai-01 22/09 (see
execution record). An integer is nanoseconds; leaving the key out keeps the proxy default.

**Timeout interaction (finding I, myia-po-2023 15/09):** whatever ceiling the relay runs
with on the LAN leg (`:9090` direct), through the public leg
`mcp-tools.myia.io` the IIS ARR edge on myia-po-2023 caps the whole request at **120 s**
(site has no `<proxy timeout>` override → ARR default). Align the site's
`<proxy timeout>` with the chosen ceiling (one-line `web.config` edit, live
pickup) before relying on >120 s tool calls through the public leg.

**Grace period (ancien/nouveau — same pattern as the model aliases of §2):**
mcp-proxy serves one route per `mcpServers` key, so during migration keep the
frozen copy under a second name (`"sk-agent-legacy": {command…}`) — consumers of
the 13-tool surface migrate at their pace, then the legacy entry is removed at
Step 2 exit.

**Prerequisite (ai-01, ~minutes):** inventory who calls `/sk-agent/mcp` today and
with which tools. Per this runbook no OWUI tenant is registered yet (Steps 1–2
pending) and fleet machines use local stdio — if the inventory is empty, drop the
legacy entry immediately. If a consumer calls the 6 legacy tools directly, keep
the legacy entry until migrated (the capability itself remains reachable via
`call_agent` + `attachment`, which accepts image/video/PDF/PPTX/DOCX/XLSX paths or URLs).

#### Execution record — Step 0.5-C (ai-01, 2026-09-22)

**Inventory (the prerequisite).** One configured consumer: NanoClaw's `telegram_main`
group (`D:/nanoclaw/groups/telegram_main/container.json`) reaches
`http://host.docker.internal:9090/sk-agent/mcp` through `mcp-remote`. Its code calls
`mcp__sk-agent__call_agent`, which both surfaces expose, so the switch does not change
its tool surface. Volume on the route: 371 / 2,089 / 1,202 requests on 20/21/22 Sept.
The proxy log records the route only, not the caller, so other callers through
`mcp-tools.myia.io` cannot be excluded: **the legacy entry is kept** until Step 2 exit.
Reading the log: `docker logs --since <duration>` returns **nothing** on this container
(checked 22/09), use `--tail N` instead. An empty `--since` read is not an idle route.

**Switch.**
- Gesture: the `sk-agent` entry became the url-relay above, the stdio entry moved to
  `sk-agent-legacy`, then `docker restart myia-mcp-proxy`. The config was edited
  atomically, with a backup kept outside the repo.
- Startup log: `<sk-agent> Successfully listed 9 tools`,
  `<sk-agent-legacy> Successfully listed 13 tools`.

**Smoke through `http://127.0.0.1:9090/sk-agent/mcp`** (proxy `authTokens` bearer, read at runtime):

| Check | Result |
|---|---|
| unauth `initialize` | 401 |
| auth `initialize` + `tools/list` | 200, **9 tools** (`call_agent`, `diagnostics`, `end_conversation`, `install_libreoffice`, `list_agents`, `list_conversations`, `list_tools`, `review_pr`, `run_conversation`) |
| Text: `call_agent` `fast` / `analyst` | OK 1.3 s (`glm-4.7-flash`) / OK 7.3 s |
| Vision: `call_agent` `vision-local` + PNG | OK 1.7 s, "Red", `images_analyzed: 1` (`qwen3.6-35b-a3b`) |
| Conversation: `run_conversation` `deep-think` | OK 13.3 s |

The `serverInfo.version` string is `1.0.0` on this leg as on the legacy one, so it does
not tell the two apart. The `v1.30.0` quoted in this runbook is the container's `mcp`
package version. **The tool count is the discriminator.**

**Finding K — local-model endpoints were unreachable from every container leg.**
- Cause: the container and the proxy's legacy copy bind-mount the host's gitignored
  `sk_agent_config.json`, whose local models point at `http://localhost:5002` (vLLM)
  and `http://localhost:2090` (OWUI). Inside a container, `localhost` is the container
  itself, so every agent on a local model failed with `APIConnectionError`
  (`vision-local` measured).
- This predates the switch; it was masked because nothing smoked a local agent
  through a container.
- Fix on ai-01: the 9 `localhost` base URLs were rewritten to `host.docker.internal`.
  That name resolves on the host too (Docker Desktop hosts entry → `<lan-ip:ai-01>`),
  so host stdio keeps working (re-probed: `vision-local` "Red" in 3.0 s).
- **Any config template that ships to ai-01 must keep `host.docker.internal`, not
  `localhost`, for local endpoints**, or the container legs go blind again.

**Finding L — restarting the sk-agent container breaks the relay until the proxy restarts.**
- Symptom: after `docker restart sk-agent`, the proxy's cached `tools/list` still
  answers, but every call fails. The first fails with `session terminated (404). need
  to re-initialize`, then each later one with `Missing session ID`.
- Cause: the proxy does not re-open an upstream session the backend has dropped.
  `docker restart myia-mcp-proxy` restores it. This is the coupling the chain watchdog
  already handles for the `roo-state-manager` relay.
- Consequence: **any sk-agent container restart must be followed by a proxy restart.**
  This covers a config reload, an image rebuild and Docker Desktop's auto-update
  restart order. Nothing does that automatically today for this route.

**Rollback.** Restore the backup of `docker/mcp-proxy/config.json`, then
`docker restart myia-mcp-proxy` (seconds).

#### Execution record — seat keys and legacy route (ai-01, 2026-12-31, #5673)

- **Keys.** The 19 clear-text keys (6 values) of `sk_agent_config.json` moved to the
  `.env` beside it with `migrate_secrets_to_dotenv.py`; the config only names its
  variables now.
- **`docker restart sk-agent` does not re-read the `.env`.** The file is not mounted: the
  compose `env_file` puts its values into the container when the container is **created**.
  After any change to the `.env`: `docker compose -f docker-compose.sk-agent.yml up -d
  --force-recreate --no-build`, wait for `healthy`, then `docker restart myia-mcp-proxy`
  (finding L). A plain restart is enough only when the config alone changed.
- **An exported variable wins over the `.env`.** ai-01 has a Windows user variable
  `QDRANT_API_KEY` with another value, so the qdrant entry names
  `SK_AGENT_QDRANT_API_KEY` instead. Look for exported names before migrating a seat.
- **Legacy route.** `sk-agent-legacy` was removed in the same gesture: 0 requests out of
  about 589,000 in the proxy log from 28/12 12:19Z to 31/12 09:50Z. It now answers 404.
- **Check.** One real `call_agent` per key group, before and after, through the proxy and
  through a fresh local server: same answers. The embeddings and qdrant keys were
  refused (401) before the migration too; they are followed separately.

---

## 5. Rollback (no downtime, per layer)

| Layer | Rollback | Downtime |
|---|---|---|
| OWUI tenant | Disable the Tool Server connection (admin UI) — chat keeps working via direct models; sk-agent tools disappear only | 0 (feature-level) |
| ARR edge (myia-po-2023, finding H) | One-line repoint in the site's `web.config` (`D:\Production\<site>\web.config`, rewrite `url=`) — e.g. `skagents.myia.io` from `:8100` to a previous backend; IIS picks it up live, no restart, other sites unaffected | 0 |
| sk-agent container | Keep previous image tagged `sk-agent:<yyyymmdd>` before each redeploy; `docker tag` back + `up -d --force-recreate` (~seconds) | seconds, in-flight calls only |
| Config | `sk_agent_config.json` previous copy kept **outside the repo** (`~/.sk-agent-config-backups/`); restore + `--force-recreate` | seconds |
| MCP proxy | Container recreate; under Step 0.5-C, restore the previous `config.json` + restart (no legacy stdio entry since 2026-12-31) | seconds |
| Consumers | Nothing to roll back — they reference agent IDs, which are unchanged by any of the above | 0 |

Rule: never roll back by editing a live container (`docker exec`); always
recreate from versioned image + config file so state stays reproducible.

---

## 6. Verification matrix (per school, evidence for #3412 acceptance)

| Acceptance item | Evidence produced |
|---|---|
| 401 sans auth + smoke authentifié via proxy | Done po-2026 (§1) for proxy legs; repeated ai-01 08/09 on both legs (3-leg 401 matrix, authenticated smoke, positive + negative auth controls); healthz 200 re-verified po-2026 09/09; **full 5-check smoke re-run with clean attribution po-2026 11/09** (local leg 5/5; production leg handshake OK but LLM calls broken — finding F); **3-leg 401 matrix + `/healthz` 200 re-verified po-2025 12/09** (0.03 s / 0.06 s / 0.002 s — the 06/09 hairpin latency variance did not reproduce; relay target `:8100` 200 in 3.5 ms); **re-verified 15/09 from the ARR-edge machine itself (myia-po-2023)**: `healthz` 200 public + 401 on all four legs including `:8100` direct, public-leg routing read in the live IIS config (finding H); **re-verified po-2025 17/09 (J+10)**: `healthz` 200 public (`models_enabled: 11`, `manager: not_initialized` — lazy normal), 401 on all four legs (0.047–0.127 s public, 0.004–0.013 s LAN), no latency excursion |
| OWUI interne + école pilote appellent texte, vision/document, conversation | Steps 1–2 evidence (ai-01 lane) |
| Contrat consommateur (endpoint natif vs façade, confinement des pièces jointes non fiables) | §3 « Consumer contract » — endpoints OWUI mesurés po-2027 08–09/10 ; canari confinement po-2026 08/10 (1 couple agent/modèle) |
| Aucun ID physique requis côté consommateur | By construction (§2): consumers use agent IDs; verified in config + code (`get_model` / `model_id` indirection) |
| Plan séquentiel validé pour les sept écoles | This doc — **awaiting ai-01/user validation**; tenant checklist confirmed firsthand from the ARR edge (myia-po-2023 15/09, finding H): interne `:2090`, epf `:3010`, esg `:3011`, ece `:3012`, genai.epf `:3013`, epita `:3014`, pauwels `:3016` (+`demo` aliasing `:3016`); **backend count resolved firsthand from LAN (po-2025 17/09, finding J)**: interne + **six** school backends listening (`:3010–:3014`, `:3016` — all `uvicorn`, HTTP 200), `:3015` unreachable, `demo` = second public name on `:3016` → **six registrations cover the seven school names**; intended 7th school (if any) pending ai-01/user confirmation |

---

**Secrets policy:** this document contains no key material. Bearer references point to
`myia.env` (ai-01) and proxy local configs only.
