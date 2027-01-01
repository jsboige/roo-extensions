# Répertoire des Scripts

Ce répertoire centralise tous les scripts PowerShell et JavaScript utilisés pour l'outillage et l'automatisation du projet RooSync.

**Dernière mise à jour :** 2026-12-07 (#5156 : nouveau sous-dossier `security/` — organe de caviardage des traces locales ; décompte recompté firsthand 51→52 (`git ls-tree HEAD:scripts | grep -c '^040000'` : 51 entrées sur main avant le dossier))

---

## Scripts à la racine

| Script | Description |
|--------|-------------|
| `run-tests.ps1` | Exécution des tests Vitest avec options CI |
| `cleanup-orphan-branches.ps1` | Nettoyage des branches orphelines (PR merged/closed) |
| `audit-rules-footprint.ps1` | Audit de l'empreinte des règles .claude/rules/ |
| `sync-roo-alwaysallow.js` | Synchronisation des permissions alwaysAllow Roo |

---

## Sous-répertoires (52)

> **Recompte vérifié firsthand le 2026-11-22** (`git ls-tree HEAD:scripts | grep -c '^040000'` — la méthode `awk` historique comptait aussi les fichiers à la racine de `scripts/`). Item #3319 audit Haiku po-2026 — voir [issue #3319](https://github.com/jsboige/roo-extensions/issues/3319) pour les sources.

### Coordination & Synchronisation

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `roosync/` | 33 | Synchronisation multi-machines RooSync (indexation, storage, config sync) |
| `dashboard-scheduler/` | 13 | Dashboard listener + scheduler (wake-claude, heartbeat, condensation, listener diagnostics, zombie watchdog #3687) |
| `messaging/` | 5 | Communication inter-machines (ventilation, inbox) |
| `gdrive/` | 2 | Intégration Google Drive — purge des artefacts accumulés (#2121) ; **sonde d'inventaire des copies de conflit DriveFS** (grain G2, lecture seule : aucune écriture, aucun rename, aucune suppression) |
| `gdrivefs-watchdog/` | 3 | Watchdog GoogleDriveFS.exe (silent-exit #2875 + hung-process + cooldown #2933) — relance auto quand le process meurt |
| `scheduler/` | 7 | Configuration du scheduler Roo |
| `helpers/` | 1 | Utilitaires de revue (review-dedup-helper) |

### MCP & Services

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `mcp/` | 18 | Gestion et validation des serveurs MCP (build, validate, deploy, env backup/restore, zombie cleanup) |
| `mcp-watchdog/` | 7 | Surveillance et redémarrage automatique des MCP (+ vérificateur de déploiement #3394) |
| `qdrant/` | 6 | Gestion Qdrant (backup, restore, diagnostics) — **gabarit template, pas le producteur servi** du flux snapshot quotidien (producteur réel : `qdrant_snapshot_backup.ps1`, lane `ai-01:qdrant`, keep-3 ; mesuré #3893) |
| `postgres/` | 3 | Sauvegarde Postgres (backup dump, schtask install) |
| `pg/` | 2 | Sonde divergence dashboards GDrive↔PG (#3230/RX14 — read-only, plancher `--expect-files` miroir chaud) ; sonde de latence du store de conversations (#2191 — lectures, écritures en `ROLLBACK`, fraîcheur) |
| `copilot/` | 1 | Configuration VS Code Copilot MCP |
| `deployment/` | 15 | Déploiement des configurations (install-mcps, migrate-roo-to-zoo) |
| `roo-settings/` | 3 | Gestion des paramètres Roo Code |

### Git & Workflow

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `git/` | 4 | Opérations Git (pre-commit hooks, branch triage, gitlink reachability guard #4098, triage des branches distantes par PR #5947) |
| `git-workflow/` | 7 | Workflow Git avancé (submodules, commit, branches) |
| `github/` | 8 | Intégration GitHub (sync-project, set-fields, review-bot, watchguards #3381 D4/D13, claim guard issue #3676) |
| `worktrees/` | 4 | Gestion des worktrees Git (création, cleanup, merge) |
| `hermes-watchdog/` | 4 | Surveillance du bot Hermes (cluster manager) |

### Sécurité

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `security/` | 2 | Caviardage en place des traces locales #5156, #5917, #6011 (`redact-local-traces.py` : dry-run par défaut, `--rehearse` = essai à blanc sur copies, `-Apply` = masque fixe + manifeste, `--backup-dir` = sauvegarde vérifiée avant la première écriture + retablissement, chemin en flux au-delà de 64 Mo = mémoire bornée quel que soit le fichier ; ni suppression ni chiffrement — [détail](../docs/harness/reference/redact-local-traces.md)) et retrait d'un secret des surfaces qui le portent (`secret-trace-workflow.py` : inventaire, délégation, vérification — [détail](../docs/harness/reference/secret-trace-workflow.md)) |

### Claude Code & Agents

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `claude/` | 19 | Scripts PowerShell Claude Code (spawn workers, switch-provider, validation) |
| `claude-md/` | 1 | Génération CLAUDE.md machine-level |
| `memory/` | 3 | Gestion mémoire agents (inject, redistribute, audit d'atteignabilité) |
| `workspace/` | 1 | Amorçage d'un nouveau workspace depuis le gabarit `.claude/configs/workspace-template/` — création seule, refuse d'écraser, `-DryRun` sans écriture (#4873, Epic #3111 candidat 7) |
| `review/` | 4 | Reviews automatisées (PR review, code review) |
| `scheduling/` | 28 | Scripts de planification (copilot dispatcher, schtasks, tool-usage snapshot, garde pré-suppression #4097) |

#### Détail scripts `claude/` (#3460, #3465, #3471)

Descriptions dérivées de l'en-tête `.SYNOPSIS` de chaque script (source de vérité = le fichier lui-même).

| Script | Description |
|--------|-------------|
| `claude/Deploy-GlobalConfig.ps1` | **Supprimé — consolidé** (29/09/2026, #3938) : le canon unique vit dans `.claude/configs/scripts/Deploy-GlobalConfig.ps1` |
| `claude/Deploy-ProviderSwitcher.ps1` | Déploie le Provider Switcher Claude Code dans les paramètres globaux de l'utilisateur (`~/.claude/`) : commande slash, script de bascule et templates de config providers |
| `claude/Switch-MCPConfig.ps1` | Bascule entre différentes configurations MCP pour debugger les doublons d'outils (erreur « Tool names must be unique ») |
| `claude/Switch-Provider.ps1` | Bascule Claude Code entre providers LLM (anthropic, zai, claudish) en mettant à jour le `settings.json` utilisateur |
| `claude/provider-preflight.ps1` | Vérifie la chaîne du provider LLM AVANT le fan-out de sub-agents (#3361) : trace de résolution, health probe, diagnostic actionnable sur 401/402/403 |
| `claude/ensure-build-fresh.ps1` | Reconstruit le build du submodule MCP s'il est obsolète (#2822 STALE-TRAP) — compare mtime `src/` vs `build/`, avec garde de contenu `build-info.json`; `-RequireFresh` rend les skips/échecs bloquants et signale le restart dû par exit 10. #4886 (workspace npm) : avant le rebuild il GARANTIT l'install de `mcps/internal` (comparaison de contenu lockfile ↔ stamp `node_modules/.package-lock.json`, jamais un mtime) et le build de `@vibesync/core`; un `npm ci` nécessaire est REFUSÉ exit 1 tant qu'un hôte RSM vit (`npm ci` vide `node_modules`), et un échec `npm ci`/build core emprunte le chemin de sortie d'un build serveur échoué. #4987 : en cas d'échec, la fin de log citée écarte le cadre npm (`path`/`workspace`/`location`/`command`/`code`) et nomme sur la MÊME ligne le fichier de sortie complète (`outputs/ensure-build-fresh/`, gitignoré) |
| `claude/executor-preflight.ps1` | Pré-vol transactionnel executor : pull parent, matérialisation/vérification du gitlink `mcps/internal`, contrôle du `.env` vivant du RSM avant tout build (absent ou vide → exit 1 `[ENV-MISSING]`, #5218 ; jamais de restauration automatique), garantie d'un build RSM frais avant toute autre phase, puis détection non bloquante des erreurs API OAuth-expired récentes (#3169 option b — WARN visible, le cycle continue) |
| `claude/diagnose-harness.ps1` | Thin wrapper déléguant à `analyze-harness-tokens.ps1` (consolidation #3323, analyse token-footprint canonique) |
| `claude/archive-large-sessions.ps1` | Diagnostic et archivage non destructif des sessions Claude Code volumineuses (#2577) — copie vers un emplacement d'archive avec vérification par comptage d'octets, les sessions source restent intactes sur disque |
| `claude/init-claude-code.ps1` | Initialise les fichiers de configuration spécifiques à la machine à partir des templates, à exécuter après clonage du dépôt ou lors de la configuration d'une nouvelle machine |
| `claude/roosync-statusline.ps1` | Statusline HUD RooSync pour Claude Code — lit les fichiers d'état partagés RooSync (présence, dashboard workspace) et affiche une ligne de statut compacte dans la barre de statut du terminal |
| `claude/skill-trigger-detector.ps1` | Détecteur de triggers de skills pour le hook `UserPromptSubmit` de Claude Code — lit le prompt utilisateur depuis stdin JSON, scanne les fichiers de skills à la recherche de mots-clés déclencheurs (keywords, exact, patterns, context) |
| `claude/test-glm-context.ps1` | Teste la taille réelle de la fenêtre de contexte GLM via l'API configurée en envoyant des prompts de taille croissante avec un code secret, afin de détecter une troncature silencieuse |
| `claude/test-glm-markers.ps1` | Teste la troncature de contexte GLM par marqueurs — place 18 marqueurs uniques à intervalles d'environ 10K tokens sur ~180K tokens puis demande au modèle de les rapporter tous, afin de détecter une troncature silencieuse |
| `claude/analyze-harness-tokens.ps1` | Analyse complète de l'empreinte token du harnais Claude Code (#1026) — cible canonique de l'analyse, que `diagnose-harness.ps1` wrappe : compte chars/tokens par composant (CLAUDE.md global/projet/worktree, rules, docs, settings) et liste les opportunités d'optimisation estimées |
| `claude/worktree-cleanup.ps1` | Nettoyage automatisé des worktrees orphelins, des branches locales périmées et des branches distantes mortes (#856, #1076, gardes suppression submodule #2772/#2123) — famille F3 : exécuté par la schtask `Roo-Worktree-Cleanup` (daily 02:00) et les skills debrief/git-sync |
| `claude/install-worktree-cleanup-scheduled-task.ps1` | Installe (ou retire via `-Remove`) la schtask Windows `Roo-Worktree-Cleanup` (SYSTEM, daily 02:00) qui exécute `worktree-cleanup.ps1 -Force` (#895) — installeur de la famille F3 |
| `claude/run-eval-harness.ps1` | Exécute `npm run eval:harness` (vitest eval-harness, Qdrant/PG réels) dans le checkout MAIN, parse les verdicts par scénario et poste le résumé sur le dashboard workspace via `claude -p` headless (modèle haiku) — jamais de build (#2609) |
| `claude/install-eval-harness-scheduled-task.ps1` | Installe (ou retire via `-Remove`) la schtask `Roo-Eval-Harness-2609` (daily 18:37, utilisateur courant, non élevée) qui exécute `run-eval-harness.ps1` sur le checkout MAIN (#2609 Epic V1) |
| `claude/worktree-cleanup.Tests.ps1` | Suite Pester 5 des garde-fous de sécurité de `worktree-cleanup.ps1` (9 scénarios : branches non poussées/mergées, dossiers orphelins dirty/vides/sans marqueur, worktree sous-module) — s'exécute en process enfant `powershell.exe` 5.1 sur une copie jetable |

#### Stack worker Mistral Vibe (`scheduling/`, #3202)

- `start-vibe-worker.ps1` — worker d'un tick Vibe : lock anti-chevauchement **atomique** (`CreateNew` + `FileShare.None`, #3277 — deux invocations same-seconde → un seul worker, l'autre `exit 75` sans consommer le dispatch), heartbeat (pattern `Write-WorkerHeartbeat`), injection du payload `[WAKE-VIBE]` via la variable d'environnement `VIBE_WAKE_PAYLOAD`, logs horodatés UTC dans `outputs/scheduling/logs/vibe-worker-*.log`.
- `setup-vibe-scheduler.ps1` — install/remove/list/test de la tâche planifiée `Vibe-Worker` (launcher VBS caché, garde d'appropriation via marker `Vibe worker (#3202)`).
- `vibe-acp-driver.py` — client ACP headless pour `vibe-acp.exe` (extension VS Code Mistral) : initialize → session/new → session/prompt ; exit codes 0 `PROMPT_OK`, 2 `INITIALIZE_FAILED`, 3 `SESSION_NEW_FAILED`, 4 `PROMPT_ERROR`, 5 `PROMPT_TIMEOUT`, 6 `BAD_ARGS`/`NO_EXE`, 7 `AGENT_EXITED` (l'agent est mort pendant le prompt : le driver s'arrête aussitôt au lieu d'attendre la fin du budget).
- `vibe-profiles/coursia.json` — profil workspace (workspace, harnessCommand, intervalHours) consommé par le worker via `-ConfigPath`.

### Infrastructure & Système

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `infra/` | 9 | Infrastructure (win-cli timeout guard, ripgrep diagnostic, Docker) |
| `install/` | 1 | Installation initiale |
| `setup/` | 6 | Configuration environnement (Git hooks, auto-login, VS Code) |
| `windows/` | 3 | Spécifique Windows (WSL, startup, Docker) |
| `zoo-scheduler/` | 7 | Migration et gestion du scheduler Zoo Code (globalState migration, health check, inventaire mcp#490) |

### Diagnostic & Monitoring

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `diagnostic/` | 33 | Diagnostic environnement (MCP, GDrive, Qdrant, submodules, tool_use dupliqués #3276, commit charge #2992, commit de la VM WSL #5222, sonde réponse-connue sémantique #4352, dashboards par noms connus #4434, **Phase D : familles G: toujours écrites ?** #4131, **écart d'un arbre npm** — installé ≠ verrouillé ≠ plage déclarée, `vitest` / `@vitest/runner` / lockfile) |
| `monitoring/` | 13 | Monitoring continu (health checks, metrics, alerts) |
| `inventory/` | 6 | Inventaire machines et configurations |

### Validation & Tests

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `testing/` | 27 | Tests unitaires et E2E (Pester, Vitest, Playwright) |
| `validation/` | 13 | Validation fonctionnelle (build, CI, configs, MCP drift, commit citations) |
| `audit/` | 4 | Audit de qualité (rules footprint) |

#### Lancer vitest : la casse de la lettre du lecteur

Sur Windows, `node <lecteur>:/.../vitest.mjs run --root ...` mélange deux casses de la lettre du
lecteur : Node charge le même fichier deux fois, sous deux URL différentes. Deux effets mesurés :

- **Les mocks n'ont aucun effet, sans rien dire** (#6068) : point d'entrée écrit en `d:` **et**
  `--root` donné. La suite tourne sur les vrais modules ; sur ai-01, le 01/01/2027, elle a écrasé
  deux vrais fichiers du clone principal. Depuis jsboige-mcp-servers#2589, la suite du RSM refuse
  de démarrer : « vi.mock has no effect in this run ».
- **« Vitest failed to find the runner »** : point d'entrée en `D:` depuis un dossier courant en
  `d:` (incident po-2023, 24 → 28/11). L'arbre des dépendances peut être parfaitement sain : la
  sonde `diagnostic/check-node-tree-integrity.py` le jugeait `OK`.

**Lancer depuis le dossier du paquet, en chemins relatifs** — `npx vitest run` dans
`mcps/internal/servers/roo-state-manager`, ou `npm --prefix <paquet> run test:run -- <fichiers>`.
Jamais `node .../vitest.mjs` avec un chemin absolu.

### Maintenance & Cleanup

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `maintenance/` | 26 | Maintenance récurrente (cleanup, sync, index repair, idle patrol, MCP stdio zombies, noyaux Jupyter orphelins — recompté `.ps1` le 04/12, #5085) |
| `cleanup/` | 1 | Nettoyage général |
| `backup/` | 1 | Archivage transcripts Claude (TranscriptArchive, schtask `ClaudeTranscriptArchive` 04:41) |
| `_archive/` | 30 | Scripts archivés (référence seulement) |

#### Worktree cleanup — alignement des 3 familles (#3422, 2026-09-04)

Il existe **3 familles fonctionnelles distinctes** de scripts worktree-cleanup, **non** à fusionner
mais à aligner (documentation croisée). Voir `docs/cleanup/CONSOLIDATION-SCRIPTS-SUPERSEDED.md` §2 +
PR #3422.

| Famille | Scripts | Entrée | Callers actifs |
|---|---|---|---|
| **F1 — Scheduled cleanup (chemin critique)** | `maintenance/cleanup-orphan-worktrees.ps1` (+ `maintenance/install-worktree-cleanup-schtask.ps1`) | `-Execute -DaysThreshold 7` | 🔴 `scheduling/start-claude-worker.ps1` + schtask live `MCP-Worktree-Cleanup` (weekly Sunday 03:00, SYSTEM) + `testing/unit/worktree-husk-prevention.Tests.ps1` (CI `unit-pester`) |
| **F2 — PR-workflow cleanup** | `worktrees/cleanup-worktree.ps1` | `-IssueNumber N` (requis) | 🟢 `worktrees/create-worktree.ps1`, `worktrees/submit-pr.ps1` |
| **F3 — Scheduled-task alternatif + skills** | `claude/worktree-cleanup.ps1` (+ `claude/install-worktree-cleanup-scheduled-task.ps1`) | `-Force` / `-WhatIf` / `-StaleDays 30` | 🟢 skills `debrief`/`git-sync`, `.roo/scheduler-workflow-executor.md` + schtask `Roo-Worktree-Cleanup` (daily 02:00, SYSTEM) |
| (archivé) | `_archive/duplicates/cleanup-worktrees.ps1` | — | ⚪ Référence seulement (`worktrees/check-worktrees.ps1`, docs) |

**Pourquoi 3 et pas 1 :** scopes incompatibles (F1 vs F3 : trigger/cadence/flags différents ;
F2 : entrée par IssueNumber). Fusionner F1 avec F3 toucherait le contrat de 3 appelants critiques
(worker + schtask + test unitaire) — risque de régression inacceptable. PR antérieure #2617 (MERGED
2026-06-18) avait déjà consolidé une paire **docs** (`reference/worktree-cleanup*.md`) — périmètre
différent.

**Vérifications croisées par fichier :** chaque script porte désormais un en-tête `.FAMILY` (ou
`# FAMILY:`) renvoyant aux 4 autres scripts actifs.

### Encodage & Format

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `encoding/` | 36 | Correction encodage fichiers (BOM, UTF-8, emoji) |
| `utf8/` | 3 | Conversion UTF-8 spécifique |

### Analyse & Documentation

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `analysis/` | 8 + `memorilla-pilot/` (2) | Analyse de code et métriques (branches, commits, complexity) ; `memorilla-pilot/` : éval #4801 — 15 paires question/réponse-or + exporteur vers le layout parquet Memorilla (bench sur une carte 24 Go libre, sous Linux) |
| `docs/` | 8 | Génération et maintenance de documentation |
| `benchmarks/` | 3 | Benchmarks de performance |
| `common/` | 4 | Utilitaires partagés (extension paths, submodule deletion guards) |

### Autres

| Répertoire | Scripts | Description |
|------------|---------|-------------|
| `jupyter/` | 1 | Intégration Jupyter notebooks |

---

## Références

- Architecture du dépôt : [`docs/architecture/repository-map.md`](../docs/architecture/repository-map.md)
- Guide technique RooSync : [`docs/roosync/GUIDE-TECHNIQUE-v2.3.md`](../docs/roosync/GUIDE-TECHNIQUE-v2.3.md)
- Inventaire des outils MCP : [`.claude/rules/tool-availability.md`](../.claude/rules/tool-availability.md)