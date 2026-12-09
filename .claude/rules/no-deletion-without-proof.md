# No Deletion Without Proof + Surgical Changes

**Version :** 3.2.0 (amincissement #5039) · **Détail (preuves par type, chaînes circulaires #815, incidents) :** [no-deletion-without-proof-detailed.md](../../docs/harness/reference/no-deletion-without-proof-detailed.md)

## Règle 1 — pas de suppression sans preuve

**Aucun fichier ou fonction exportée ne se supprime sans PREUVE de préservation.** « Code mort » est
un label dangereux : le code peut être temporairement débranché, appelé dynamiquement, ou un stub
d'implémentation cible.

## Règle 2 — changements chirurgicaux (#1936)

**Chaque ligne modifiée trace directement à la demande utilisateur** : ni amélioration du code
adjacent, ni refactor au passage, ni fonctionnalité non demandée.

## Répertoires PROTEGES (approbation utilisateur obligatoire)

- `src/services/synthesis/` — pipeline LLM (3 destructions)
- `src/services/narrative/` — stubs = cibles d'IMPLEMENTATION

## Tâches planifiées (schtasks) — la charge utile décide, pas le nom (#4097)

Avant tout `Unregister-ScheduledTask` / `schtasks /delete` sur une tâche `Claude*` :
```powershell
powershell -ExecutionPolicy Bypass -File scripts\scheduling\check_scheduled_task_safe_to_delete.ps1 "<TaskName>"
```
- **`[REFUSED:PROTECTED]`** (exit 1) : lanceur de `harden-hidden-tasks.ps1` — **ne pas supprimer**.
- **`[REFUSED:NO-BACKUP]`** (exit 1) : exiger l'XML pré-op dans `~\.roo-state-manager\preop-backup\`.
- **`[INSTRUMENT]`** (exit 2) : tâche introuvable, lanceur illisible ou incompris — un garde muet ne
  valide rien.
- **`[SAFE]`** (exit 0) : supprimable, mais la suppression reste un geste UAC discipliné (dry-run, règle `uac-dryrun-discipline`).

La liste d'exception est un **prédicat de charge utile** (`roo-extensions\scripts\scheduling\`), pas
une liste de noms.

## Deletion légitime

Fichier créé par erreur, feature abandonnée (documentée), migration avec forwarding 30 jours.
