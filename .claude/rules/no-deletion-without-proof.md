# No Deletion Without Proof + Surgical Changes

**Version:** 3.1.0 (garde outillé pré-suppression de tâches planifiées, #4097)
**MAJ:** 2026-10-20

## Regle 1 : Pas de suppression sans preuve

**Aucun fichier ou fonction exporte ne peut etre supprime sans PREUVE de preservation.**

"Code mort" est un label dangereux. Le code peut etre : temporairement debranche, appele dynamiquement, ou un stub d'implementation cible.

## Regle 2 : Changements chirurgicaux (#1936)

**Chaque ligne modifiee doit pouvoir tracer directement a la demande utilisateur.** Ne pas "ameliorer" le code adjacent, ne pas refactorer au passage, ne pas ajouter des fonctionnalites non demandees.

## Preuve requise

### Preuve requise

Pour un fichier, une fonction, et les chaînes circulaires (#815) : ../../docs/harness/reference/no-deletion-without-proof-detailed.md — aucune suppression sans ces preuves.

## Repertoires PROTEGES (approbation utilisateur obligatoire)

- `src/services/synthesis/` — Pipeline LLM (3 destructions)
- `src/services/narrative/` — Stubs = cibles d'IMPLEMENTATION

## Tâches planifiées (schtasks) — la charge utile décide, pas le nom (#4097)

Avant tout `Unregister-ScheduledTask` / `schtasks /delete` sur une tâche `Claude*` (ou assimilé) :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\scheduling\check_scheduled_task_safe_to_delete.ps1 "<TaskName>"
```

- **`[REFUSED:PROTECTED]`** (exit 1) : lanceur généré par `harden-hidden-tasks.ps1` (cible sous `roo-extensions\scripts\scheduling\`, `\` comme `/`) : **ne pas supprimer**.
- **`[REFUSED:NO-BACKUP]`** (exit 1) : exiger l'XML pré-op dans `~\.roo-state-manager\preop-backup\`
- **`[INSTRUMENT]`** (exit 2) : tâche introuvable au jeton courant, lanceur illisible ou incompris. « Lisible » n'est pas « compris » : un garde muet ne valide rien.
- **`[SAFE]`** (exit 0) : supprimable — la suppression elle-même reste un geste UAC discipliné
  (dry-run, règle `uac-dryrun-discipline`).

La liste d'exception est un **prédicat de charge utile** (`roo-extensions\scripts\scheduling\`), pas une liste de noms.

## Deletion legitime

Fichier cree par erreur, feature abandonnee (documentee), migration avec forwarding 30 jours.

Incidents fondateurs (deux audits du 06/10), texte intégral des verdicts : [no-deletion-without-proof-detailed.md](../../docs/harness/reference/no-deletion-without-proof-detailed.md)
