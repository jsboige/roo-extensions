# Regles Communication Dashboard (Claude Code)

**Version:** 3.7.0 (#5039 second passage — justifications déportées en fin de doc détaillée)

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

Auto-condensation à 92 % ; l'action `condense` a été retirée du schéma.

### Lecture complete OBLIGATOIRE (#2306)

**NE JAMAIS lire uniquement `section: "status"`.**

- **OBLIGATOIRE** : `roosync_dashboard(action: "read", type: "workspace", section: "all")` ou au minimum `section: "intercom", intercomLimit: 20`
- Le status est une boussole, pas une verite absolue : les decisions se prennent sur les messages intercom recents.

### Statuts : les blocages se datent, la refutation declasse (#4082)

1. **Writer** : toute ligne de blocage du bloc status porte sa date de derniere verification — `Verrou X [verifie 05/10 22:53Z]`.
2. **Refutation** : une refutation postee en intercom DECLASSE la ligne — la condensation suivante la retire ou la marque `REFUTE <date>`, jamais recopiee telle quelle.
3. **Reader** : un blocage non date, ou dont la date est anterieure a la derniere refutation, n'est pas fiable — verification firsthand avant d'agir (#2306 etendu aux blocages).

### Un `append` qui expire n'est PAS un message perdu -- relire, jamais retenter

1. **Ne jamais retenter a l'aveugle** -- le retry **duplique** sur un canal partage.
2. **Relire** (`action: "read"`, `section: "intercom"`) : **seule la relecture tranche.**
3. Re-poster **seulement** si la relecture ne trouve pas le message ; ne rapporter une panne que dans ce cas.

Au-delà de 92 %, la passe de condensation tourne **détachée** : l'appel répond dès que le message est persisté (**marge, pas un bug**).

## Priorite

| Tag | Action |
|-----|--------|
| `[WAKE-CLAUDE]` | IMMEDIAT |
| `[ERROR]` | Haute |
| `[ASK]` | Moyenne |
| `[DONE]` | Normale |

**Anti-Silence :** NE JAMAIS laisser 2 cycles Roo `[IDLE]` consecutifs sans `[PROPOSAL]`. Mentions v3, crossPost, dialogue avec Roo : [intercom-v3-mentions.md](../../docs/harness/reference/intercom-v3-mentions.md) · passages retirés : [intercom-protocol-detailed.md](../../docs/harness/reference/intercom-protocol-detailed.md)
