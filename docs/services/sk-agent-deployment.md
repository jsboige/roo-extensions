# sk-agent Deployment Guide

**Owner:** roo-extensions workspace
**Issue:** #3410 — counts derived from `sk_agent_config.template.json` (single source of truth)

> **Do not hand-edit counts.** Numbers below are auto-derived by
> `mcps/internal/servers/sk-agent/generate_inventory.py`. If you change the
> template config, regenerate. Drift is detected by `generate_inventory.py --check`
> and asserted by `test_inventory_validation.py`.

## Architecture

```text
                                          +---------------------+
                                          |  sk_agent_config    |
                                          |  .template.json     |
                                          |  (canonical source) |
                                          +----------+----------+
                                                     |
                                +--------------------+--------------------+
                                |                                         |
                          stdio transport                          HTTP transport
                                |                                         |
                       FastMCP server                              Docker container
                       (sk_agent.py)                              (port 8100, HTTPS
                       Python process                              via IIS proxy)
                                |                                         |
        +-----------------------+--------------------+      +--------------+--------------+
        |                       |                    |      |              |              |
   Claude Code             Roo Code             Open WebUI   Claude Code   Open WebUI  LivresAgités
   (stdin/stdout)          (stdio MCP)          (stdio MCP)   (streamable-   (streamable- (RESTE-DIRECT
                                                      +       http)         http)        AI-Engine Pro,
                                                  HTTP                             WP plugin, 88 outils)
                                                  transport
                                                       |
                                                myia-mcp-proxy
                                                (auth 401 <120ms)
```

- **stdio MCP** (Claude Code / Roo Code): direct Python process via venv
- **HTTP container**: Docker on port 8100, reverse proxy `skagents.myia.io` (IIS, HTTPS), served via streamable-http MCP transport
- **Config**: `sk_agent_config.json` (gitignored, bind-mounted into container read-only)
- **Template**: `sk_agent_config.template.json` (git-tracked, placeholders)

## Canonical counts (derived from template config)

Re-derived by `python mcps/internal/servers/sk-agent/generate_inventory.py`.
Verified by `test_inventory_validation.py::test_template_counts_match_expected_baseline`.

| Metric | Count | Notes |
|--------|-------|-------|
| **Models** | 16 | 14 enabled, 2 disabled (`local-vision` and `owui-vision-expert`: the template declares the local vision gap instead of naming a dead model; the roles `local-coding`, `local-fast` and `local-vision` were added in submod #2327 (#3401), and the OWUI entries that kept a preset now go through the hub under `local-coding`). Before that change: 13 (fleet hub 7 incl. `frognano-4b` added in submod #1401 and its thinking twin `frognano-4b-thinking` added in submod #2064 (#4085 — the four spec mini presets run thinking ON; since 03/12 the engine behind the served id `frognano-4b` is SenseNova-Loop-9B-AWQ, alias kept by po-2025:vllm); vLLM direct 2: canonical `swift-1.5-27b` + its no-thinking preset, submod #1421 — the historical `qwen3.6` aliases were retired in submod #1770 (#3401 item 3), their `succeeds` fields keep key inheritance at sync; OWUI 4, the swift entry renamed `owui-swift-1.5-27b` in the same PR; the fifth hub entry is `voltron-harness`, added in submod #2067 — one JSON task per call, the service executes and returns a gate-checked JSON, no free chat; the sixth and seventh hub entries are `mellum-2.1-12b` and its no-thinking twin `mellum-2.1-12b-no-thinking`, the po-2026 seat's long-context second reader, added in submod #2107) — dead entries purged by submod #1197 |
| **Top-level agents** | 49 | Across 7 functional groups (core, deep-search, deep-think, operational, PR-review, surveillance, OWUI) plus the voltron harness presets; core gained the no-thinking `summarizer-local`, `classifier-local`, `formatter-local` in submod #1211; LOT E presets `terminal-analyst`, `coordination-agent` added in submod #1294 (vllm#63); mini presets `mini-coder-fix`, `mini-repo-scan`, `mini-summarizer`, `mini-web-research` and the delegating `swift-delegator` added in submod #1401 (#4107); `pass-resumer` (finalizes an inherited dead pass — scheduler-owned prompt: worktree path, objective, bounded summary, expected deliverable) added in submod #1804 (#4816 volet 2); mini preset `mini-log-triager` (verbatim log-line triage, fan-out shard worker) added in submod #1826 (jsboige/vllm#205); voltron harness presets `voltron-extract`, `voltron-classify`, `voltron-numbers`, `voltron-diff` added in submod #2067 (po-2028); `mellum-reader` (second reader on `mellum-2.1-12b`, no tool MCPs) added in submod #2107 (po-2026) |
| **Inline agents** (conversation-scoped) | 18 | Defined inside `code-review`, `research-debate`, `config-harmonization`, `pr-review-tier1/2/3`, `pool-verify` (submod #2053, vllm#663) |
| **Memory-enabled agents** | 5 | `analyst`, `analyst-glm5`, `researcher`, `guardian-sentinel`, `owui-analyst` |
| **MCP plugins** | 6 | `searxng`, `playwright`, `sk_agent` (self-inclusion), `open_terminal`, `markitdown`, `roo_state_manager` (submod #1294) |
| **Conversations** | 12 | `magentic`: 1, `group_chat`: 5, `sequential`: 6 (`pool-verify` added in submod #2053) |

See `docs/sk-agent/AGENT_INVENTORY.md` for the full per-ID list.

## Transports

sk-agent exposes the same MCP tools over **two transports**. Pick the one that
matches your consumer.

### Transport 1 — stdio MCP (process-local)

The default for **Claude Code**, **Roo Code**, and **Open WebUI** when registered
as a stdio MCP server. No networking involved: the client spawns the Python
process, talks JSON-RPC over stdin/stdout.

| Property | Value |
|----------|-------|
| Protocol | MCP stdio (JSON-RPC over stdin/stdout) |
| Process | `python sk_agent.py` (from the venv) |
| Network | none |
| Auth | none (process-local) |
| Clients | Claude Code, Roo Code, Open WebUI (Tool Server entry) |
| Endpoint | n/a |

#### Consumer: Claude Code (user scope)

```json
// ~/.claude.json → mcpServers.sk-agent
{
  "command": "python",
  "args": ["D:/dev/roo-extensions/mcps/internal/servers/sk-agent/sk_agent.py"],
  "env": {
    "SK_AGENT_CONFIG": "D:/dev/roo-extensions/mcps/internal/servers/sk-agent/sk_agent_config.json"
  }
}
```

> **Default to user scope** (`~/.claude.json`): it keeps the same config
> across all workspaces and avoids double-loading. Project scope
> (`.mcp.json`) is a sanctioned exception for the layouts validated in
> #3411 (per-project wiring such as streamable-http — see Transport 2).

#### Consumer: Roo Code (stdio MCP)

```powershell
# In Roo MCP settings (mcp_settings.json)
{
  "sk-agent": {
    "command": "python",
    "args": ["D:/dev/roo-extensions/mcps/internal/servers/sk-agent/sk_agent.py"],
    "env": { "SK_AGENT_CONFIG": "D:/dev/roo-extensions/mcps/internal/servers/sk-agent/sk_agent_config.json" }
  }
}
```

### Transport 2 — streamable-http MCP (networked)

The default for **shared multi-machine access**. Runs in Docker, exposes the
MCP streamable-http endpoint on port 8100, fronted by IIS at `https://skagents.myia.io/mcp`.
Auth is enforced (`401` on unauthenticated probes — see matrix).

| Property | Value |
|----------|-------|
| Protocol | MCP streamable-http (JSON-RPC over HTTPS POST) |
| Container | `sk-agent` (Docker, port 8100) |
| Reverse proxy | IIS site `skagents.myia.io` → `localhost:8100` |
| Auth | Bearer token `SK_AGENT_API_KEY` (shared secret in `myia.env`) |
| Clients | Claude Code (streamable-http), Open WebUI (Tool Server), LivresAgités (RESTE-DIRECT), myia-mcp-proxy |

#### Consumer: Claude Code (streamable-http)

```json
// .mcp.json (project scope) — only if user-scope stdio not available
{
  "mcpServers": {
    "sk-agent": {
      "type": "streamable-http",
      "url": "https://skagents.myia.io/mcp",
      "headers": {
        "Authorization": "Bearer ${SK_AGENT_API_KEY}"
      }
    }
  }
}
```

#### Consumer: myia-mcp-proxy (gateway)

The `myia-mcp-proxy` container fronts multiple streamable-http MCP servers
(including sk-agent) behind a single auth-bearing endpoint. Probes from
all 7 machines return `401 <120 ms` — auth is enforced.

#### Health check (HTTP)

```bash
# Authenticated — returns the tool list as a 200 response
curl -s -X POST https://skagents.myia.io/mcp \
  -H "Authorization: Bearer $SK_AGENT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

# Unauthenticated — returns 401
curl -i https://skagents.myia.io/mcp
```

## Recipes

> Every recipe below is **stand-alone** — copy/paste, swap API keys,
> run. Recipes are not tied to specific config versions.

### Recipe 1 — Lightweight agent (no tools, fastest responses)

Use case: quick classification, triage, "yes/no" routing. No MCP overhead.

```json
{
  "id": "triage",
  "description": "Fast yes/no classification — no tools, no thinking",
  "model": "swift-1.5-27b-no-thinking",
  "system_prompt": "Reply with one of: YES, NO, MAYBE, NEED_INFO. Be concise.",
  "mcps": [],
  "memory": { "enabled": false }
}
```

Invoke:

```text
call_agent(prompt: "Is this PR a bug fix or a feature?", agent: "triage")
```

### Recipe 2 — Research agent with web search + memory

Use case: investigative queries that benefit from persistence across calls.
Memory collection: `research-memory`.

```json
{
  "id": "researcher",
  "description": "Investigative researcher with web search and memory",
  "model": "glm-5.3",
  "system_prompt": "You are a meticulous investigator. Decompose queries, search each independently, cross-reference sources. Cite URLs.",
  "mcps": ["searxng", "playwright", "markitdown"],
  "memory": { "enabled": true, "collection": "research-memory" }
}
```

### Recipe 3 — Sandboxed coding agent (terminal access)

Use case: run shell commands inside an isolated environment. Uses the
`open_terminal` MCP (mounted volume, restricted scope).

```json
{
  "id": "coder",
  "description": "Agentic coding with terminal access",
  "model": "swift-1.5-27b-no-thinking",
  "system_prompt": "You are an agentic coding assistant. Plan, implement, verify. Use terminal to run commands.",
  "mcps": ["open_terminal", "searxng"],
  "memory": { "enabled": false }
}
```

### Recipe 4 — Custom conversation (à la carte multi-agent)

Use case: a one-off conversation pattern you don't want to keep.
Define inline agents in the conversation itself — no top-level pollution.

```json
{
  "id": "my-custom-review",
  "description": "Two-pass review: optimistic pass, then critical pass",
  "type": "sequential",
  "agents": ["optimistic-reviewer", "critical-reviewer"],
  "max_rounds": 2,
  "inline_agents": [
    {
      "id": "optimistic-reviewer",
      "description": "Looks for strengths first",
      "model": "glm-5.3-flash",
      "system_prompt": "You find strengths. Acknowledge what works."
    },
    {
      "id": "critical-reviewer",
      "description": "Then identifies risks",
      "model": "glm-5.3-flash",
      "system_prompt": "You find flaws, gaps, and risks."
    }
  ]
}
```

Invoke:

```text
run_conversation(prompt: "Review this PR", conversation: "my-custom-review")
```

### Recipe 5 — Switching from stdio to HTTP

If your client supports both, the **migration is config-only**:

| Client | stdio | HTTP (streamable) |
|--------|-------|-------------------|
| Claude Code | `~/.claude.json` mcpServers entry | `.mcp.json` (project) with `type: "streamable-http"` |
| Roo Code | `mcp_settings.json` `command`/`args` | not natively supported (use stdio) |
| Open WebUI | Tool Server (Process) | Tool Server (HTTP) |
| LivresAgités | n/a | AI-Engine Pro plugin (RESTE-DIRECT, not sk-agent) |

There is no behavioural difference: both transports expose the same 9 MCP
tools with the same JSON-RPC schema.

## Operations

### Config Sync (Issue #1416)

**IMPORTANT:** After any `git pull` that updates `sk_agent_config.template.json`, sync the active config with the sync tool:

```powershell
cd mcps\internal\servers\sk-agent
python sync_from_template.py --dry-run   # preview the diff first
python sync_from_template.py             # apply: template structure + local API keys
```

`sync_from_template.py` regenerates `sk_agent_config.json` from the template while injecting the API keys from the existing local config. Local-only agents (absent from the template) are preserved by default — removal is explicit via `--prune-local`, and oracle additions stay behind `--local-additions`. The exit code is non-zero when at least one `api_key` is still a template placeholder: the config IS written, the code just makes the silent degradation detectable. Full semantics: module docstring and `mcps/internal/servers/sk-agent/README-DEPLOYMENT.md`.

Note: `deploy-sk-agent.ps1` has no config-sync switch. Its parameters are `MachineId`, `SkipVenv` and `SkipConfig` (config **creation** on first run only — it never merges template changes into an existing config). The sync path is the Python tool above.

### Build Docker image (HTTP transport)

```bash
cd mcps/internal/servers/sk-agent
docker build -t sk-agent .
```

### Start/restart HTTP container

```bash
cd mcps/internal/servers/sk-agent
docker compose -f docker-compose.sk-agent.yml up -d --force-recreate
```

> **Post-hardening:** after merging #3417 (submod bump for HTTP hardening
> #1085), the container **must** be `--force-recreate`d (not `restart`) so the
> new env-injected bearer key takes effect.

### Config change only (no code change)

```bash
cd mcps/internal/servers/sk-agent
docker compose -f docker-compose.sk-agent.yml up -d --force-recreate
```

### Check logs

```bash
docker logs sk-agent --tail 20
```

### Update venv (stdio mode)

```bash
cd mcps/internal/servers/sk-agent
venv/Scripts/pip install -r requirements.txt
```

After a pull, `diagnostics` says whether this step is due: `dependencies_unmet` lists each library
`requirements.txt` declares that the environment lacks or holds too old (`[]` = nothing to do,
`null` = the file could not be read). Before #5689 a seat without PyMuPDF answered `healthy` and
failed on every PDF.

## Environment

| Variable | Value | Source |
|----------|-------|--------|
| `SK_AGENT_API_KEY` | `<in myia.env, not committed>` | docker-compose / myia.env (HTTP transport only) |
| `SK_AGENT_CONFIG` | `/app/sk_agent_config.json` (container) or local path (stdio) | Dockerfile / MCP client config |
| `SK_AGENT_PORT` | `8100` | Dockerfile default |
| `ZAI_API_KEY` | `<in myia.env, not committed>` | z.ai cloud models |
| `EMBEDDINGS_API_KEY` | `<in myia.env, not committed>` | embeddings.myia.io |
| `OPEN_TERMINAL_API_KEY` | `<in myia.env, not committed>` | open-terminal-mcp sidecar |

## Infrastructure

| Service | URL | Port |
|---------|-----|------|
| HTTP endpoint (HTTPS) | `https://skagents.myia.io/mcp` | 443 (IIS) → 8100 (Docker) |
| LAN HTTP (no TLS) | `http://<lan-ip:ai-01>:8100/mcp` | 8100 (Docker, fleet access) |
| myia-mcp-proxy | `http://<lan-ip:ai-01>:9092` | 9092 (auth-bearing gateway) |
| vLLM mini (OmniCoder) | `https://api.mini.text-generation-webui.myia.io/v1` | 5001 |
| vLLM medium (Qwen3.6 35B) | `https://api.medium.text-generation-webui.myia.io/v1` | 5002 |
| OWUI API | `https://open-webui.myia.io/openai` | 2090 |
| Embeddings | `https://embeddings.myia.io/v1` | — |
| Qdrant | `https://qdrant.myia.io:443` | 6333 |
| SearXNG | `https://search.myia.io` | 8181 |

## OWUI Coordination

OWUI workspace (`D:\Open-WebUI\myia-open-webui\`) maintains:
- 3 custom OWUI models (`expert-analyste`, `redacteur-technique`, `vision-expert`)
- Tool Server registration across OWUI tenants
- Entry in `docker-compose-myia.yaml` (references same container)
- `SK_AGENT_API_KEY` in `myia.env`

**Coordination channel:** RooSync cross-workspace (`myia-ai-01:roo-extensions` ↔ `myia-ai-01:myia-open-webui`)

**Graceful degradation:** If OWUI models are unavailable, set `"enabled": false`
on `owui-expert-analyste`, `owui-redacteur-technique`, `owui-vision-expert`,
`owui-swift-1.5-27b` in config. **The 3 owui-* top-level agents
(`owui-analyst`, `owui-writer`, `owui-vision`) and `coder-local` /
`vision-local-owui` (which, like `owui-vision`, use
`owui-swift-1.5-27b`) become non-functional — that is 5 agents, not 3.** Verify enabled-only counts via
`python mcps/internal/servers/sk-agent/generate_inventory.py --json-out`.

## Related documentation

- `docs/sk-agent/AGENT_INVENTORY.md` — full per-ID agent/model/MCP/conversation list (auto-generated)
- `docs/services/sk-agent-streamable-http-rollout.md` — rollout plan for streamable-http transport (PR #3418)
- `mcps/internal/servers/sk-agent/README.md` — internal API and v2 config schema reference
- `mcps/internal/servers/sk-agent/sk_agent_config.py` — schema definition and validator
- `mcps/internal/servers/sk-agent/generate_inventory.py` — doc generator + drift checker
- `mcps/internal/servers/sk-agent/test_inventory_validation.py` — pytest assertions for inventory/template/README consistency
