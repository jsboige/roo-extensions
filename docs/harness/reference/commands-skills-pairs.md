# Commands ↔ Skills — allowlist explicite de parité

**Version:** 1.4.0
**Issue :** #3381 (mission D9 — prescription ai-01 03/09, dispatch 05/10) · #4962 (command « configs-only », renommée `/continue` → `/reprise`) · claudish#1439 (`/handover`, seconde command « configs-only »)
**MAJ :** 2026-12-04

---

## Pourquoi ce fichier

Le portage commands → skills n'a **jamais été 1:1** : les skills s'auto-invoquent (matching de
description) et restent appelables par `/nom` ; les fichiers de `commands/` portent les entrées
**uniquement explicites**. Cette asymétrie est structurelle, mais elle n'était écrite nulle part :
toute dérive de parité (command sans raison d'être, skill détaché) était indétectable au recompte.
Ce fichier est l'allowlist — ce qui est apparié, ce qui est orphelin **par intention**, et la
recette de re-vérification.

## État mesuré (2026-10-05, firsthand — 5 commands, 9 skills)

### Paires command ↔ skill (2)

| Command | Skill | Rôle |
|---|---|---|
| `/executor` | `executor` | Session d'exécution autonome (deux passes par jour, heure par poste) |
| `/debrief` | `debrief` | Bilan de session |

**Cas particulier — `/executor` : double porteur (mesuré 16/10).** Les deux fichiers de cette
paire sont des documents substantiels — contrairement à `/debrief`, dont la copie command est un
simple pointeur (« Utilise le skill »). `.claude/commands/executor.md` (né 2026-01-16,
`bd0187c59`, pré-skills : format « Agent Exécutant », phases 1.5/1.6 absentes du skill) reste
**maintenu**, pas un vestige : section picker dans les deux (ADR 016), contrat #3647 épinglé dans
les deux par `scripts/testing/unit/harness-amplification-control.Tests.ps1` (carriers l.9-14), et
des items vivent dans le command seul (ex. AC6 « Scans de dette », `4b1fe93c`). Le SKILL (né
2026-03-28) est le chemin vivant au tir cron (le corps reçu porte
`Base directory: .claude/skills/executor`). Conséquence : une évolution du contrat partagé
(picker, ledger #3647) se pose dans **les deux** fichiers ; le garde Pester exige ses phrases dans
chaque carrier mais ne détecte pas une divergence de contenu, et la recette ci-dessous ne voit que
la présence des deux noms.

### Commands sans skill (3) — INTENTIONNEL

| Command | Pourquoi sans skill |
|---|---|
| `/coordinate` | Session coordinateur ai-01 — invoquée par son cron de session (cadence : ligne canonique de `coordinate.md` § « Wakeup Cycle Cadence »), jamais par auto-trigger (un auto-trigger coordinator serait une régression d'intention) |
| `/switch-provider` | Bascule explicite de provider — geste utilisateur deliberé, aucun contexte à matcher |
| `/team` | Pipeline team-… explicite — l'auto-invocation d'un orchestrateur multi-étapes n'est pas voulue |

**Cas particulier — les deux commands « configs-only » (#4962, puis handover 04/12).** Leur source
vit dans `.claude/configs/commands/` (`reprise.md`, `handover.md`), déployée au niveau user par
`Deploy-GlobalConfig.ps1 -Target commands` (donc présente sur tout siège, y compris sans checkout
du dépôt) : **aucun jumeau dans `.claude/commands/`**. `/reprise` est la première dans ce cas
(renommée le 29/11, #4962) ; `/handover` la seconde (04/12, contenu proposé par
`myia-po-2027:claudish`, claudish#1439 — l'ouverture reste `/reprise`, seule la clôture est
outillée). `debrief` et `switch-provider`, aussi présents dans `configs/commands/`, ont chacun leur
jumeau. Ces deux commands ne comptent ni dans les « 5 commands » ci-dessus ni dans la recette, qui
ne lisent que `.claude/commands/`. Sans skill : reprise explicite après redémarrage et clôture
explicite avant un rendez-vous, rien à auto-invoquer.
**Renommage `/continue` → `/reprise`** : `continue` est l'alias de la commande **intégrée**
`resume` (relevé binaire du 29/11, 2.1.330 et 2.1.332) ; `reprise` : 0 occurrence. La commande
avait été proposée sous le nom `continue` ; le nom est celui de la lane d'auteurs.

### Skills sans command (7) — INTENTIONNEL

| Skill | Vocation |
|---|---|
| `git-sync` | Patrouille/sync — auto-invoquée au contexte git |
| `github-status` | Vue d'état GitHub — auto-invoquée |
| `memory-inject` | Injection mémoire de début de session — auto-invoquée par le Session Pattern |
| `pr-review` | Review de PRs — auto-invoquée en fallback executor (priorité 8) |
| `redistribute-memory` | Maintenance mémoire — auto-invoquée |
| `sync-tour` | Tour de synchronisation flotte — auto-invoquée |
| `validate` | Checklist validation consolidation/refactoring — auto-invoquée au contexte |

Ces skills restent appelables `/nom` (un skill est toujours slash-invocable) ; leur absence de
fichier dans `commands/` signifie seulement qu'aucune entrée **purement explicite** n'est requise.

## Preuve qu'aucune étape de portage n'a été perdue (D9, smoking gun réfuté)

`git log --diff-filter=D --name-only -- .claude/commands/` (main, 05/10) : **un seul** fichier
command supprimé dans l'histoire — `switch-provider.md` (e71b7c3c8, restauré depuis ; présent à
HEAD). Les 7 skills orphelins sont **nés skills** (`--diff-filter=A` sur `.claude/skills/` :
pr-review 25/04, memory-inject 17/04, executor 28/03, debrief 12/02…) — aucun n'est un command
porté incomplètement. L'écart de parité est structurel, pas une régression.

## Recette de re-vérification (à jour à chaque recompte #3321)

```bash
comm -3 <(ls .claude/commands/*.md | sed 's|.*/||;s|\.md||' | sort) \
        <(ls -d .claude/skills/*/ | sed 's|.*/\([^/]*\)/|\1|' | sort)
# lignes préfixées tab = skills-only ; préfixées colon = commands-only
# Toute ligne NON listée ci-dessus = dérive → mise à jour de cet allowlist (ou du code)
```

---

**Règle de maintenance :** toute nouvelle command ou tout nouveau skill met à jour ce fichier
dans la même PR (règle de recompte #3321 étendue à la parité).
