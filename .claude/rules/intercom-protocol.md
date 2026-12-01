# Regles Communication Dashboard (Claude Code)

**Version:** 3.6.0 (blocages de statut datés + déclassement à la réfutation, #4082)
**MAJ:** 2026-10-20

---

## Canal Principal : Dashboard Workspace

**Tout agent DOIT rapporter sur le dashboard `workspace`.**

Seuls 3 types : `global`, `machine`, `workspace`.

### Ecrire / Lire

```
roosync_dashboard(action: "append", type: "workspace", tags: ["DONE", "claude-interactive"], content: "...")
roosync_dashboard(action: "read", type: "workspace")
```

Tags : `INFO`, `TASK`, `DONE`, `WARN`, `ERROR`, `ASK`, `REPLY`, `ACK`, `PROPOSAL`

Auto-condensation preemptive a 92% (~46 KB) — l'action `condense` est retiree du schema, aucune intervention manuelle necessaire.

### Lecture complete OBLIGATOIRE (#2306)

**NE JAMAIS lire uniquement `section: "status"`.** La section status est un snapshot statique qui peut etre perime.

- **OBLIGATOIRE** : `roosync_dashboard(action: "read", type: "workspace", section: "all")` ou au minimum `section: "intercom", intercomLimit: 20`
- Le status est une boussole, pas une verite absolue. Les decisions se prennent sur les messages intercom recents.

### Statuts : les blocages se datent, la refutation declasse (#4082)

1. **Writer** : toute ligne de blocage du bloc status porte sa date de derniere verification — `Verrou X [verifie 05/10 22:53Z]`.
2. **Refutation** : une refutation postee en intercom DECLASSE la ligne — la condensation suivante la retire ou la marque `REFUTE <date>`, jamais recopiee telle quelle.
3. **Reader** : un blocage non date, ou dont la date est anterieure a la derniere refutation, n'est pas fiable — verification firsthand avant d'agir (#2306 etendu aux blocages).

### Un `append` qui expire n'est PAS un message perdu -- relire, jamais retenter

1. **Ne jamais retenter a l'aveugle** -- le retry **duplique** sur un canal que sept machines lisent.
2. **Relire** (`action: "read"`, `section: "intercom"`) : **seule la relecture tranche.**
3. Re-poster **seulement** si la relecture ne trouve pas le message ; ne rapporter une panne que dans ce cas.

Au-delà de 92 %, la passe de condensation tourne **détachée** depuis #4527 : l'appel répond dès que le message est persisté (**marge, pas un bug**) — mesures : [intercom-append-timeout.md](../../docs/harness/reference/intercom-append-timeout.md)

## Priorite

| Tag | Action |
|-----|--------|
| `[WAKE-CLAUDE]` | IMMEDIAT |
| `[ERROR]` | Haute |
| `[ASK]` | Moyenne |
| `[DONE]` | Normale |

**Anti-Silence :** NE JAMAIS laisser 2 cycles Roo `[IDLE]` consecutifs sans `[PROPOSAL]`. Mentions v3, crossPost, dialogue avec Roo : [intercom-v3-mentions.md](../../docs/harness/reference/intercom-v3-mentions.md) · passages retirés : [intercom-protocol-detailed.md](../../docs/harness/reference/intercom-protocol-detailed.md)
