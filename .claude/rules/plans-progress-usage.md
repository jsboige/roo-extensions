# Plans / Progress — usage

**Version :** 1.1.0 (#3674 / ADR 015 ; pilote #3111 clos 30/11)

## Règle courte

Un chantier long crée optionnellement deux artefacts versionnés :

| Fichier | Rôle |
|---|---|
| `.claude/plans/<id>.md` | Plan lisible humainement — phases, checklists, journal de sessions append-only |
| `.claude/progress/<id>.json` | État machine-readable — items, status, checkpoints, statistics ; reprise après redémarrage |

**Optionnel**, pas obligatoire. Les trois critères qui le justifient (au moins un) :

1. **Durée inter-sessions** — le chantier survit à un redémarrage de session.
2. **Reprise automatique** — un script/agent doit pouvoir reprendre là où il s'est arrêté.
3. **Multi-agents coordonnés** — plusieurs agents partagent un état structuré au-delà du dashboard.

**Hors de ces trois cas, ne crée pas de plan/progress.** Project #67 + issue + branche
suffisent. Le défaut est l'**absence**.

## Garde-fous

- **Pas de duplication avec Project #67.** Le plan documente l'**exécution**, pas l'inventaire.
- **`status: "completed"` exige `completed_at` et `metric_after`** (si chantier à métrique).
- **Écritures atomiques** (`.tmp` + `os.replace()`).
- **Pas d'écriture automatique par hook.** L'agent qui accomplit un jalon écrit, personne d'autre.
- **Cross-link avec le registre open-questions #3656** : le plan référence les questions ouvertes via un champ, ne les **porte pas**.

**How to apply :** à chaque jalon macroscopique accompli, **mettre à jour** le progress.json existant, ne pas le réécrire.

Schéma, protocole de reprise, rationale : [plans-progress-schema.md](../../docs/harness/reference/plans-progress-schema.md) · [ADR 015](../../docs/harness/adr/015-plans-progress-convergence-coursia.md)
