# NanoClaw ↔ RooSync Bridge Design

**Issue:** #1319
**Author:** Claude Code (myia-po-2024)
**Date:** 2026-04-11
**Status:** Design Phase

---

## Executive Summary

This document describes the integration layer between NanoClaw agents and the RooSync coordination system.

**Recommended Approach:** Option A - MCP Server Bridge (NanoClaw Skill)

```
NanoClaw Container → MCP Client → roo-state-manager → RooSync Dashboard/Messages
```

---

## Architecture Overview

### Current State

#### NanoClaw (from #1318)
- **Runtime:** Docker container on ai-01
- **State:** SQLite (per-group isolation)
- **SDK:** Claude Agent SDK (Anthropic)
- **Communication:** Polling loop (channels → SQLite → container → response)
- **Customization:** Skills-based (CLAUDE.md per group)

#### RooSync (roo-state-manager MCP)
- **State:** Google Drive shared state
- **Protocol:** MCP (Model Context Protocol)
- **Transport:** Stdio (local)
- **Tools:** 15 tools for coordination, dashboard, conversations
- **Dashboard:** 3 types (global, machine, workspace)

### Integration Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         NanoClaw Container                          │
│  ┌──────────────┐      ┌──────────────────────────────────────┐   │
│  │  CLAUDE.md   │──────│       NanoClaw Core                  │   │
│  │  (Group      │      │  (Claude Agent SDK + Skills)         │   │
│  │   Context)   │      │                                      │   │
│  └──────────────┘      │  ┌────────────────────────────────┐  │   │
│                        │  │  RooSync Skill (NEW)          │  │   │
│                        │  │  - roosync_dashboard()         │  │   │
│                        │  │  - roosync_messages()          │  │   │
│                        │  │  - roosync_inventory()         │  │   │
│                        │  └────────────────────────────────┘  │   │
│                        └──────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    │ MCP Stdio
                                    │ (via volume mount)
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    Host (myia-ai-01)                                │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │  roo-state-manager MCP Server                                │  │
│  │  - 15 tools (dashboard, RooSync, conversations, etc.)       │  │
│  │  - GDrive shared state access                               │  │
│  └──────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    │ GDrive API
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    Google Drive Shared State                        │
│  - Dashboards (global, machine, workspace)                         │
│  - RooSync messages (inbox, sent)                                  │
│  - Heartbeat status                                                │
└─────────────────────────────────────────────────────────────────────┘
```

---

## NanoClaw RooSync Skill Design

### Skill Structure

```
nanoclaw/skills/roosync/
├── SKILL.md              # Skill definition (NanoClaw format)
├── index.ts              # MCP client wrapper (dashboard, messaging, inventory)
└── mcp-config.json       # MCP client configuration
```

> **Note (2026-08-23)** : la structure livrée (#3227) est plate — pas de sous-répertoire
> `tools/` ni `config/`. La registration heartbeat n'existe pas côté MCP : elle est gérée
> par le listener hôte. Le wrapper expose la lecture d'inventaire (`roosync_inventory`).

### SKILL.md Format

```markdown
# RooSync Integration Skill

## Purpose
Enables NanoClaw agents to participate in the RooSync coordination system.

## MCP Tools

### roosync_dashboard
Read/write workspace dashboards for cross-machine coordination.

**Actions:**
- `read`: Read dashboard messages
- `append`: Post a new message with tags
- `write`: Replace status section

**Usage:**
```
roosync_dashboard(action="read", type="workspace")
roosync_dashboard(action="append", type="workspace", tags=["NANOCLAW", "INFO"], content="...")
```

### roosync_messages (send)
Send inter-machine messages to other agents.

**Parameters:**
- `action`: "send" (outbound)
- `to`: Target machine (e.g., "myia-ai-01")
- `subject`: Message subject
- `body`: Message body (markdown)
- `priority`: LOW/MEDIUM/HIGH/URGENT
- `tags`: Optional tags

**Usage:**
```
roosync_messages(action="send", to="myia-ai-01", subject="Task complete", body="...", tags=["NANOCLAW"])
```

### roosync_messages (inbox)
Read the RooSync inbox.

**Usage:**
```
roosync_messages(action="inbox", status="unread", limit=20)
```

### roosync_inventory
Check cluster liveness / heartbeat status (read-only).

**Usage:**
```
roosync_inventory(type="machines", includeHeartbeats=true)
```

> Heartbeat registration is NOT an MCP call — the host RooSync listener owns it.

## Best Practices

1. Always tag messages with `[NANOCLAW]` for visibility
2. Use workspace dashboard for coordination, not machine dashboard
3. Check heartbeat status before sending critical messages
4. Report task completion with `[DONE]` tags

## Integration Notes

- MCP server runs on host at `stdio:/path/to/roo-state-manager`
- Config mounted at `/nanoclaw/config/mcp-config.json`
- GDrive credentials injected via environment (not in container)
```

---

## MCP Client Configuration

### config/mcp-config.json

```json
{
  "mcpServers": {
    "roo-state-manager": {
      "command": "node",
      "args": [
        "/workspace/mcps/internal/servers/roo-state-manager/dist/index.js"
      ],
      "cwd": "/workspace",
      "env": {
        "ROOSYNC_MACHINE_ID": "nanoclaw-ai-01",
        "ROOSYNC_SHARED_PATH": "/mnt/gdrive/roosync",
        "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/credentials.json"
      }
    }
  }
}
```

**Note #1357 (mise a jour 2026-11-27) — timeout client MCP :** le client MCP nanoclaw porte desormais
un **timeout par serveur, en millisecondes**, dans `container.json` (`mcp_servers.*.timeout`). Le
champ est porte de bout en bout depuis jsboige/nanoclaw#85 (merge 25/11) : `parseMcpServerConfig` /
`sanitizeStoredMcpServers` le conservent, et `declaredToolTimeoutMs`
(`container/agent-runner/src/providers/claude.ts`) le lit en **ms** sans re-multiplier, pour
l'alimenter comme budget du garde-fou d'outil in flight. Valeurs lues par la lane nanoclaw dans
`container_configs.mcp_servers` : `roo-state-manager` **600 000**, `sk-agent` **300 000**.

Historique (conservation volontaire) — l'etat d'avant #85, verifie le 2026-08-11 : `@modelcontextprotocol/sdk`'s
`StdioServerParameters` (esm/client/stdio.d.ts) definissait `command/args/env/stderr/cwd` — **PAS de
champ `timeout`** — et la variable `MCP_TOOL_TIMEOUT_MS` documentee dans `PATCHES.md` n'etait lue par
rien dans le code. Aujourd'hui c'est le champ `timeout` par serveur qui porte la frontiere (le SDK
embarque le lit : « Per-server tool-call timeout in milliseconds. Overrides the MCP_TOOL_TIMEOUT
environment variable ») ; `MCP_TOOL_TIMEOUT_MS` reste sans lecteur et `PATCHES.md` le marque
« nothing reads it » (jsboige/nanoclaw#86). Les autres frontieres, qui restent valables :

1. Le wrapper `getToolTimeoutMs(toolName)` cote roo-state-manager (per-tool : 60s-720s selon
   l'outil — voir `mcps/internal/packages/vibesync-core/src/config/tool-timeouts.ts`, #2267 ; la
   table a quitte `registry.ts`, qui la re-exporte).
2. Le wrapper `withReadTimeout` sur les reads GDrive (mcps/.../utils/with-read-timeout.ts).
3. La watchdog chain (mcp-chain-watchdog.ps1) qui coupe le bridge cote host si 15s E2E echoue.

**Piege d'unite mesur avant le spawn du 25/11 (lane nanoclaw) :** le blob `container_configs`
stockait encore `600` / `300` ecrits **en secondes** avant le correctif ; le nouveau lecteur
interpretant en **ms** aurait retire les deux serveurs sous le plancher de 1000 ms au premier
spawn. Conversion faite avant tout respawn — d'ou le suffixe d'unite explicite dans cette note.

Le champ `timeout` au format `time.Duration` dans TBXark container protege le proxy quand
le backend hang — il reste distinct du champ client ci-dessus (le TBXark est le nombre JSON en
nanosecondes de l'echelle #1357 ; le client nanoclaw est un nombre en ms).

### Docker Volume Mounts

```yaml
volumes:
  # Workspace mount
  - C:/dev/roo-extensions:/workspace

  # MCP server access
  - C:/dev/roo-extensions/mcps/internal/servers/roo-state-manager:/workspace/mcps/internal/servers/roo-state-manager

  # GDrive shared state (read-only for container)
  - G:/roosync:/mnt/gdrive/roosync:ro

  # Credentials (injected at runtime, not in Docker image)
  - ${APPDATA}/gdrive-credentials.json:/tmp/credentials.json:ro
```

---

## Implementation Steps

### Phase 1: Infrastructure (PREREQUISITE from #1318)
- [x] Docker Desktop on ai-01 (#1171)
- [ ] Fork qwibitai/nanoclaw into jsboige org
- [ ] Set up Docker Compose on ai-01
- [ ] Configure z.ai endpoint for Claude Agent SDK

### Phase 2: MCP Integration (this issue)
- [ ] Create `nanoclaw/skills/roosync/` directory structure
- [ ] Implement SKILL.md with tool definitions
- [ ] Create MCP client wrapper (`index.ts`)
- [ ] Implement dashboard operations (`tools/dashboard.ts`)
- [ ] Implement messaging (`tools/messaging.ts`)
- [x] Implement inventory read (liveness check) — delivered flat in `index.ts` (#3227), no `tools/heartbeat.ts`
- [ ] Add unit tests for MCP client wrapper

### Phase 3: Docker Configuration
- [ ] Update Docker Compose with volume mounts
- [ ] Configure environment variables
- [ ] Set up credentials injection (separate from image)

### Phase 4: Testing
- [ ] Test dashboard read/write from container
- [ ] Test bidirectional messaging
- [ ] Test inventory read (`roosync_inventory`)
- [ ] Verify GDrive credentials isolation

### Phase 5: Documentation
- [ ] Update CLAUDE.md with RooSync cluster context
- [ ] Document NanoClaw-specific patterns
- [ ] Create troubleshooting guide

---

## Acceptance Criteria

1. ✅ NanoClaw agent can post to RooSync workspace dashboard
2. ✅ NanoClaw agent can read RooSync inbox messages
3. ✅ Dashboard messages from NanoClaw are tagged `[NANOCLAW]`
4. ✅ Cluster liveness visible in `roosync_inventory` status
5. ✅ GDrive credentials never stored in container/image

---

## Security Considerations

### Zero-Trust Credentials
- GDrive credentials mounted at runtime (not baked into image)
- Credentials file read-only within container
- Credentials injected via host volume mount

### Isolation
- Container has no access to host filesystem except explicit mounts
- GDrive shared state mounted read-only (`:ro` flag)
- MCP communication via stdio (no network exposure)

### Audit Trail
- All dashboard messages tagged with `[NANOCLAW]`
- Heartbeat includes container metadata (image version, start time)
- RooSync messages include machine ID `nanoclaw-ai-01`

---

## Alternative Options (Rejected)

### Option B: Direct GDrive Access
**Rejected:** Bypasses MCP validation layer, requires Google SDK in container

### Option C: Webhook/API Bridge
**Rejected:** More infrastructure, additional attack surface

---

## References

- Issue #1318: Deploy NanoClaw v1 on ai-01
- Issue #1073: Claw ecosystem comparison
- Issue #921: OpenClaw deployment study
- RooSync Technical Guide: `docs/roosync/GUIDE-TECHNIQUE-v2.3.md`
- roo-state-manager: `mcps/internal/servers/roo-state-manager/`

---

**Next Steps:**
1. Complete #1318 (NanoClaw deployment) first
2. Create PR with RooSync skill implementation
3. Test in Docker environment on ai-01
4. Document lessons learned

**Status:** Design complete, awaiting NanoClaw deployment (#1318)
