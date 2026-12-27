# Architecture Agents, Skills & Commands

> **Note relocalisation (2026-05-19)** : Ancien `.claude/rules/agents-architecture.md`. Déplacé hors des rules auto-chargées car descriptif pur (inventaire de ce qui existe) — pas une règle de comportement. Référencé depuis `CLAUDE.md` projet section "Ressources".

**Version:** 2.4.0 (agent local `muse` ; 2.3.0 : agents OpenAI nommés sol/terra/luna #5089 ; 2.2.0 grain-supervisor global #4833 ; 2.1.0 skills et commands recomptés sur l'arbre — 9 et 5 ; 2.0.0 : condensed from audit #556)
**MAJ:** 2026-12-25

## Principe

Deleguer les taches verboses a des subagents. La conversation principale orchestre.

## Subagents

### Projet (`.claude/agents/`)

`github-tracker`, `intercom-handler`, `intercom-compactor`, `sddd-router`, `task-planner`

### Globaux (`~/.claude/agents/`)

`git-sync`, `test-runner`, `code-explorer`, `grain-supervisor` (supervision de grain en arrière-plan, #4833), `sol`, `terra`, `luna` (généralistes OpenAI, #5089 — section suivante), `muse` (généraliste local)

### Agents OpenAI nommés — `sol`, `terra`, `luna` (#5089)

**Suspendus depuis le 28/12/2026** : essai « sous-agents Haiku seulement » (consigne user du 27/12, règle `always-sonnet-subagent` v2.8). Ne pas les appeler tant que le user n'a pas tranché ; ce qui suit décrit leur usage hors essai.

L'outil Agent n'accepte que les alias de rôle (`sonnet`, `haiku`, `opus`, `fable`). La **définition** d'un agent nommé accepte en revanche un id servi par claudish : c'est la voie des crédits d'abonnement OpenAI pour les sous-agents.

| Agent | Modèle épinglé | Classe | Pour | Outils |
|---|---|---|---|---|
| `luna` | `cx@gpt-6-luna` | Haiku | mécanique : inventaire, extraction, reformatage | Read, Grep, Glob, Edit, Bash |
| `terra` | `cx@gpt-6.1-terra` | Sonnet | implémentation, enquête, correctif multi-fichiers | + Write, PowerShell |
| `sol` | `cx@gpt-6.2-sol` | Opus | architecture, cause racine, revue critique | + `codebase_search` |

- **Appeler sans `model`** : le paramètre écrase la définition (règle `always-sonnet-subagent` v2.2). La garde `guard-agent-isolation` le retire quand un parent l'ajoute quand même, ce que fait un parent servi par OpenAI ([détail](agent-isolation-guard.md#agents-épinglés--en-plus-model-retiré-et-note-sèche-5089-g1c)).
- **Brief complet en prompt** (objectif, périmètre, critère de fin) ; l'agent rend `NOT_READY` sinon. Les gestes publics (commit, PR, dashboard) restent à l'appelant.
- **Quota OpenAI épuisé** : relancer la tâche sur `general-purpose` avec `model: "haiku"`.
- **Coût de harnais** : un sous-agent Claude Code porte ~26 500 tokens d'entrée par appel, même sur une tâche triviale (CLAUDE.md, règles, outils). Pour une tâche autonome sans le dépôt (résumé, recherche, revue), sk-agent `call_agent` est plus léger.

Mesuré le 03/12 sur ai-01 (Claude Code 2.1.283), sessions headless jetables : les trois ids sont routés (champ `model` des réponses : `gpt-6.2-sol`, `gpt-6.1-terra`, `gpt-6-luna`), la boucle d'outils fonctionne (Read, Bash, Glob), et un `model: "sonnet"` passé dans l'appel a bien fait tourner l'agent en Sonnet.

### Agent local nommé — `muse`

| Agent | Modèle épinglé | Classe | Pour | Outils |
|---|---|---|---|---|
| `muse` | `vllm-myia@swift-1.5-27b` | Haiku | lire et extraire : faits d'une PR, inventaire, tri, reformatage, petite édition dont la règle est donnée | Read, Grep, Glob, Edit, Bash |

Même voie que les agents OpenAI (définition épinglée, servie par claudish), sur le vLLM de `myia-ai-01` : aucun coût d'abonnement. Demande du user du 24/12, rapportée par `myia-po-2025:claudish`, qui a fait la mesure.

- **Appeler sans `model`**, brief complet, texte seulement (le modèle refuse les images).
- **Quatre appels simultanés au plus par session** : le moteur tient une dizaine de requêtes du hub en même temps, et le rôle haiku de la flotte s'en sert déjà.
- **Non mesuré, donc non recommandé** : écrire du code, rendre un verdict.
- Deux échecs : relancer sur `general-purpose` avec `model: "haiku"`.

Mesuré le 24/12 (Claude Code 2.1.332, une exécution, rapporté par `myia-po-2025:claudish`) : lecture d'une PR de 1 440 lignes ajoutées comparée à git, 8 fichiers sur 8, 14 symboles exportés sur 14, 38 titres de test sur 38, en 4 min 35 s, sans repli payant.

Les quatre agents `mini-*` (tier FrogNano) ne sont pas versionnés ici : leur source est `jsboige/vllm:.claude/agents/`.

### Coordinateur (ai-01)

`roosync-hub` (recoit rapports, envoie instructions), `dispatch-manager` (assignation taches)

### Executants

`roosync-reporter`, `task-worker`

### Workers (`.claude/agents/workers/`)

`code-fixer`, `consolidation-worker`, `doc-updater`, `test-investigator`, `issue-worker`, `config-auditor`, `codebase-researcher`, `script-runner`, `pr-reviewer`, `issue-triager`, `sync-checker`

## Skills (`.claude/skills/`)

| Skill | Declencheur |
|-------|-------------|
| `sync-tour` | "tour de sync", "faire le point" |
| `validate` | Validation apres modifications |
| `git-sync` | Synchronisation Git |
| `github-status` | Progression Project #67 |
| `redistribute-memory` | "redistribue la memoire" |
| `debrief` | `/debrief` |
| `executor` | `/executor`, "mode executor" |
| `memory-inject` | Debut de tache significative (lecons MEMORY.md pertinentes) |
| `pr-review` | `/pr-review`, review de PRs ouvertes quand la lane est idle |

## Commands (`.claude/commands/`)

| Commande | Machine | Usage |
|----------|---------|-------|
| `/coordinate` | ai-01 | Coordination multi-agent |
| `/executor` | Autres | Execution multi-iterations |
| `/switch-provider` | Toutes | Basculer Anthropic/z.ai |
| `/debrief` | Toutes | Analyse session |
| `/team` | Toutes | Pipeline Team (plan → prd → exec → verify → fix) |

## Workflow

1. **Debut** : "tour de sync" → sync-tour (phases 0 a 9)
2. **Pendant** : Agents s'activent selon contexte
3. **Fin** : `/debrief` + commit
