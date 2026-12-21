# Regles Communication Dashboard (Claude Code)

**Version:** 3.8.0 (amincissement #5039) · **Détail (mentions v3, crossPost, passages retirés) :** [intercom-protocol-detailed.md](../../docs/harness/reference/intercom-protocol-detailed.md)

---

## Canal principal : dashboard `workspace`

**Tout agent DOIT rapporter sur le dashboard `workspace`** (seuls 3 types : `global`, `machine`, `workspace`).

```
roosync_dashboard(action: "append", type: "workspace", tags: ["DONE", "claude-interactive"], content: "...")
roosync_dashboard(action: "read", type: "workspace")
```

Tags : `INFO`, `TASK`, `DONE`, `WARN`, `ERROR`, `ASK`, `REPLY`, `ACK`, `PROPOSAL`. Auto-condensation à
92 % ; l'action `condense` a été retirée du schéma.

### Un `append` qui expire : relire, jamais retenter

**Ne jamais retenter à l'aveugle** (le retry **duplique** sur un canal partagé) : relire
(`section: "intercom"`) — **seule la relecture tranche** — et ne re-poster que si le message est absent ;
**ne rapporter une panne que dans ce cas**. Au-delà de 92 % la condensation tourne **détachée**
(l'appel répond dès que le message est persisté) : mécanisme et mesures dans la doc détaillée.

## Priorité

| Tag | Action |
|-----|--------|
| `[WAKE-CLAUDE]` | IMMEDIAT |
| `[ERROR]` | Haute |
| `[ASK]` | Moyenne |
| `[DONE]` | Normale |

**Anti-Silence :** ne jamais laisser 2 cycles Roo `[IDLE]` consécutifs sans `[PROPOSAL]`.
