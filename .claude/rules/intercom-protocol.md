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

### Lecture complète OBLIGATOIRE (#2306)

**NE JAMAIS lire uniquement `section: "status"`** : `section: "all"`, ou au minimum
`section: "intercom", intercomLimit: 20`. Le status est une boussole ; les décisions se prennent sur
les messages intercom récents.

### Statuts : les blocages se datent, la réfutation déclasse (#4082)

Toute ligne de blocage du status porte sa date de dernière vérification
(`Verrou X [verifie 05/10 22:53Z]`). Une réfutation postée en intercom **déclasse** la ligne : la
condensation suivante la retire ou la marque `REFUTE <date>`, jamais recopiée telle quelle. Un blocage non daté, ou antérieur à la
dernière réfutation, n'est pas fiable — vérification firsthand avant d'agir.

### Un `append` qui expire n'est PAS un message perdu — relire, jamais retenter

**Ne jamais retenter à l'aveugle** (le retry **duplique** sur un canal partagé) : relire
(`section: "intercom"`) — **seule la relecture tranche** — et ne re-poster que si le message est absent ;
**ne rapporter une panne que dans ce cas**.
Au-delà de 92 %, la condensation tourne **détachée** : l'appel répond dès que le message est persisté
(**marge, pas un bug**).

## Priorité

| Tag | Action |
|-----|--------|
| `[WAKE-CLAUDE]` | IMMEDIAT |
| `[ERROR]` | Haute |
| `[ASK]` | Moyenne |
| `[DONE]` | Normale |

**Anti-Silence :** ne jamais laisser 2 cycles Roo `[IDLE]` consécutifs sans `[PROPOSAL]`.
