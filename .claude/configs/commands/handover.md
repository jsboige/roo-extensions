---
description: Clôt proprement la tâche courante de la lane avant un rendez-vous de handover — écrit la passation, ferme le cron de la session, rend la main. L'ouverture reste /reprise.
---

# /handover — Clôture avant un rendez-vous de handover

**L'ouverture reste `/reprise`** : cette commande ne fait que la **clôture**, elle ne démarre
rien. Contenu proposé par `myia-po-2027:claudish` (mesures et doc : claudish#1439), déployée au
niveau user comme `/reprise` (`Deploy-GlobalConfig.ps1 -Target commands`).

## Étapes

1. **Ledger turn-local** : chaque obligation est `done`, `blocked` (avec sa condition de reprise
   `WAIT_FOR`/`RESUME_WHEN`) ou `handed-off` explicitement — aucune obligation sans état.
2. **Commit + push de tout ce qui est utile** (postcondition de fin de cycle : branche par défaut,
   fast-forward avec son upstream, index et worktree propres, gitlinks épinglés) — rien ne se perd.
3. **Écrire la passation** dans `memory/handover-<lane>.md`, **écrasée à chaque clôture** : grain
   en cours, PR en attente (sha + état de la review), décisions ouvertes, cadence du cron, ce qu'il
   reste à faire dans l'ordre. Ajouter son pointeur dans `MEMORY.md`.
4. **Poster `[HANDOVER]`** sur le dashboard `workspace` : grain en cours, PR en attente, décisions
   ouvertes, cadence du cron.
5. **`CronList`** (énumérer les ids), puis **`CronDelete` de TOUS les jobs de cette session**.
6. **Preuve** : `CronList` vide.
7. **Rendre la main** : une phrase au mainteneur ; on reprendra avec `/reprise`.

Ne pas poser de question bloquante : une question va au registre des questions user.
