# Documentation On-Demand — Index

**Chemin :** `docs/harness/reference/` — Ces documents ne sont PAS auto-charges. Les consulter quand le sujet est pertinent.

## Protocoles et Processus

| Document | Essentiel | Chemin |
|----------|-----------|--------|
| **Condensation** | `settings.json` de la machine **fait foi** — aucun script ne surcharge la fenêtre. Seul invariant : `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE >= 90` (jamais 50%, boucle #502). Le mandat universel 200k est **supersedé** (bug, 2026-08-22) | `condensation-thresholds.md` |
| **Checklists GitHub** | Ne JAMAIS fermer une issue avec tableau vide | `github-checklists.md` |
| **Feedback/Friction** | Signaler via Dashboard `[FRICTION]` + RooSync. Canonique = `.claude/rules/friction-protocol.md` (slim) | `friction-protocol-detailed.md` |
| **Scepticisme (détaillé)** | Élaboration de `.claude/rules/skepticism-protocol.md` (seule autorité) : déclencheurs par catégorie, 3 niveaux de vérification, règles anti-propagation par rôle, 5 anti-patterns documentés. La règle ne cite pas ce fichier : le budget d'octets des règles auto-chargées est saturé (`scripts/testing/unit/rules-footprint-budget.Tests.ps1`), la découverte passe par cet index (#2877) | `skepticism-protocol-detailed.md` |
| **Escalade** | 5 niveaux (outils → sub-agent → sk-agent → SDDD → utilisateur) | `escalation-protocol.md` |
| **Canaux de communication (doctrine user, 04/11)** | Échelle des **6 niveaux**, du plus instantané au plus contraignant : messages CC (« whatsapp ») → RooSync (« emails ») → dashboards → issues git (**si critique : réécrire le body**) → docs + règles du harnais → CI (« passage obligatoire »). On ne monte d'un niveau que si le précédent a échoué | `user-channel-doctrine.md` |
| **Sessions cloud hors flotte** | Session d'agent hébergée hors des machines `myia-*` : elle ne voit ni dashboard ni MCP et écrit sous `jsboige`. **Issue-cadre** écrite par le parrain avant le premier geste, première ligne « Hors flotte — … », partition publiée avant d'agir, **verrou posé par le parrain** (un `[CLAIMED]` sans machine `myia-*` bloque tout le monde sans péremption — sonde du 13/11), ni merge ni push sur `main`, un seul plafond de PRs ouvertes par dépôt. Vaut avec ou sans session cloud : le même cadre se donne à des lanes de la flotte | `off-fleet-cloud-sessions.md` |
| **Environnement dégradé (#4517)** | Escalade **immédiate** (pas de workaround), échéance `posté + 2 cycles` dérivée par le mécanisme, `[REPAIRED]` seul ferme (un `[DONE]` non), sonnerie `ASK-USER` sur le global. Organe `check-degraded-escalations.py`, exit 0/3/2/1/4 (`4` = une autre passe du siège tient le verrou, rien mesuré) ; plafond : ne voit que les escalades **postées** | `degraded-escalation.md` |
| **SDDD Grounding** | Triple grounding (semantique + conversationnel + technique) | `sddd-conversational-grounding.md` |
| **Delegation** | Deleguer aux sub-agents si autonome, parallelisable | `delegation.md` |
| **Grain Supervisor (#4833)** | Agent global `grain-supervisor` : invocation Claude Code en arrière-plan, mapping difficulté→modèles sk-agent réellement exposés, worktree/claims, vérificateur distinct, PR sans merge et bilan tokens/murs ; preuve E2E payante séparée | `grain-supervisor.md` |
| **sk-agent usage (volet D #4085)** | Quel agent pour quoi, transports stdio vs conteneur `:8100` (agents disque = stdio seulement), routage modèles LAN/public (23/42 agents hub = morts hors LAN), limites mesurées (attachments, `ok:true`, budgets mini) | `sk-agent-usage-guide.md` |
| **Harness Reduction** | Plan de reduction du harnais (audit tokens, strategie) | `harness-reduction-plan.md` |
| **Pi Agent Comparative Study** | Pi / pi-subagents / devstack vs RooSync — adaptation opportunities (#2416) | `pi-agent-comparative-study.md` |
| **SDDD Grounding (detailed)** | Actions `conversation_browser`, `detailLevel`, filtres `roosync_search`, multi-pass, substituts JSONL, workflow complet | `sddd-grounding-detailed.md` |
| **API Error Handling** | Circuit breaker agent (max 5 retries) ; les deux 429 ne se traitent pas pareil (Fair Usage = breaker immediat, le retry aggrave, #3170) ; 400/401/403 = corriger, jamais retry | `api-error-handling.md` |
| **Wake-Claude listener** | Chaine de spawn, durabilite #2431 (kill 72h + heartbeat menteur), liveness 5 min / seuil 2h, re-install elevee `[INTERACTIVE-ONLY]`, detection fleet #2928 | `wake-claude-listener.md` |
| **Submod pointer safety (procedure)** | Incident `67514ec1`, procedure `cat-file -e` apres fetch, anti-patterns, pattern PR submod→parent | `submod-pointer-safety-procedure.md` |
| **conversation_browser (detailed)** | detailLevel complet, summarize_type, anti-patterns | `conversation-browser-detailed.md` |
| **Friction Protocol (detailed)** | Quand/comment signaler, traitement, criteres approbation | `friction-protocol-detailed.md` |
| **Agent Claim Discipline (detailed)** | Incident classes, worker guards (detached HEAD), sanctions | `agent-claim-discipline-detailed.md` |
| **Tool Availability (detailed)** | Config win-cli canonique, sk-agent, STOP & REPAIR complet, drift searxng (#2224), table 3 emplacements #3137, MCP remote, retires | `tool-availability-detailed.md` |
| **Commands ↔ Skills (allowlist)** | Parité commands/skills #3381 D9 : paires, orphelins intentionnels, preuve non-perte de portage, recette comm | `commands-skills-pairs.md` |
| **Issue Closure (detailed)** | Grille marqueurs, test bash, audit /coordinate, historique versions | `issue-closure-detailed.md` |
| **Bloc d'état d'issue (13/11)** | Bloc daté en tête du corps, entre `<!-- etat:debut -->` et `<!-- etat:fin -->` : Fait / Reste à faire (critère de fin + siège) / Bloqué par / Pour reprendre. Aucune case à cocher dedans, rien de privé, énoncé d'origine inchangé dessous. Outil `scripts/github/apply_issue_state_block.py`, exit 0/1 | `issue-state-block.md` |
| **INTERCOM v3 Mentions** | Mentions structurees, crossPost, messageId v3, worktrees auto-detection | `intercom-v3-mentions.md` |
| **PR Trivial Merge Policy** | Patterns eligibles, diff constraints, procedure, garde-fous (#1582) | `pr-trivial-merge-policy.md` |
| **MCP Diagnosis (procedure)** | Healthcheck, architecture chain, diagnostic par couche (procedure complete) | `mcp-diagnosis-procedure.md` |
| **Restart-on-Saturation (#2578)** | Empty-response detection + auto-restart worker. Traces SANCTUARY (no GC, no delete) | `restart-on-saturation.md` |
| **Context Explosion (#2577)** | Diagnostic, non-destructive archive, dedup detection for large sessions | `context-explosion-runbook.md` |
| **Unified Store Ops (#2957)** | Séquence fermeture AC : env-gate dual-write, backfill CLI (dry-run→live), catchup SQL casse, requêtes vérification, rollout flotte | `unified-store-ops-runbook.md` |
| **Team Pipeline Guide (#1853)** | Stages team-plan → team-prd → team-exec → team-verify → team-fix pour taches complexes — detail, schema, usage | `team-pipeline-guide.md` |
| **Plans / Progress — schéma (#3674, ADR 015)** | Schéma de `.claude/plans/<id>.md` et `.claude/progress/<id>.json` pour un chantier long, structure, anti-patterns, protocole de reprise. Usage **optionnel** : la règle `.claude/rules/plans-progress-usage.md` dit quand | `plans-progress-schema.md` |
| **Claude Transcript Archiving (#3294)** | Runbook archivage transcripts Claude Code (schtask ClaudeTranscriptArchive, quotidienne 04:41 — origine : perte de donnees ai-01) | `claude-transcript-archiving.md` |
| **Zoo Migration Runbook (#2379)** | Migration Roo Code → Zoo Code (#2379/#2381/#2678) — pilote po-2025, profils par machine, MCPs et modes | `zoo-migration-runbook.md` |
| **Block-placeholder hook (#3367)** | Garde PreToolUse anti envoi-first (Tier 1) — script canonique + câblage settings par groupe | `block-placeholder-hook.md` |
| **Hook echo-loop-counter (#3724)** | Disjoncteur des boucles de `tool_use` identiques par session : journalise à `ECHO_LOOP_THRESHOLD` (défaut 5), refuse l'appel (exit 2) à `ECHO_LOOP_BREAK_THRESHOLD` (défaut 60, `0` = comptage seul) ; attribue chaque série au modèle servi. Décision user 11/10 : on bloque | `echo-loop-counter.md` |
| **PDF read guard (#3579)** | Borne les lectures PDF multimodales — 3 budgets distincts (tokens / bytes sérialisés / résultat atomique), procédure text-first, interception PreToolUse VÉRIFIÉE par test reproductible, arbitrage flotte, fenêtre route Sol MESURÉE (900-925k, 12/09) | `pdf-read-guard.md` |
| **Bash composite guard (#4243)** | Refuse (exit 2 + réécriture) les Bash composées `cd`+`rm` qui gèlent la lane en attente d'approbation silencieuse (2-3 agents/jour) — deny-wide sur la conjunction, fail-open, rollback `BASH_COMPOSITE_GUARD=0` ; avertit sans bloquer (exit 0, `additionalContext`) quand un organe est redirigé dans `tail`/`head` ; 47 assertions CI | `bash-composite-guard.md` |
| **Agent isolation guard (#4934)** | Retire (réécriture `updatedInput` + remède « crée ton worktree » dans le brief) `isolation: "worktree"` ou `"remote"` sur `Agent` depuis une session sous lecteur en minuscule (`d:\`) — le client y refuse le worktree après l'avoir créé (184 refus/7 j sur ai-01) ; **tout** `subagent_type` (#5089 G1d), agents épinglés `sol`/`terra`/`luna` : `model` retiré en plus (#5089 G1c) ; le refus reste en rollback `AGENT_ISOLATION_REWRITE=0`, `AGENT_ISOLATION_GUARD=0` coupe tout ; fail-open, 44 assertions CI | `agent-isolation-guard.md` |
| **Credential read guard (#5047)** | Refuse (exit 2 + projection) `Read` et les verbes d'affichage (`cat`, `Get-Content`, `head`…) sur six fichiers de clés (`.claude/settings.json`, `~/.claude.json`, `.claudish/config.json`, `.env`, `.env.*`, `credentials.json`) ; `--project` n'imprime que les **noms** de clés (clé hostile, JSON cassé, bloc multi-lignes, NUL : aucune valeur) ; motif et journal sans chemin ni suffixe réel ; fail-open, rollback `CREDENTIAL_READ_GUARD=0`, `*>` levé seulement là où PowerShell est le lexer, zone `cmd.exe` (#5339) où un `#` est un argument et une duplication de flux n'est pas un séparateur ; dans cette zone, séparateurs collés au verbe, circonflexe du verbe, `cd /d` et `cd` derrière le guillemet d'ouverture de cmd (#5363), enveloppe PowerShell lue derrière un interrupteur suivi de sa valeur, un programme entre guillemets et `-CommandWithArgs` — les arguments d'un `-File` ne sont jamais un corps (#5483) ; liste à virgules, verbe alimenté par pipeline, lectures .NET (scan linéaire), enveloppe `powershell`/`pwsh` relue avec le lexer PowerShell même sous l'outil Bash, étage fournisseur `(gci) | gc` (#5315), 1057 assertions CI | `credential-read-guard.md` |
| **Claudish cascade sync (#4427)** | `roosync_claudish_cascade` — **PROPOSÉ, NON CÂBLÉ** (contrat + instrument livrés, outil MCP absent : inventaire d'outils inchangé) ; quatre surfaces INTENDED/WRITTEN/RUNNING/CONSUMER (un `.env` correct + conteneur périmé = `needs-recreate`, pas drift ; RUNNING = env **reçu**, CONSUMER = `[Failover] configured=` du parseur, **accepté** — un consommateur muet donne `non-covered`, jamais `aligned`), couverture missing/empty/stale/invalid = non couvert, fraîcheur **fail-closed** (horodatage illisible ou date future = `invalid`), validation alignée sur le parseur réel (longueur positionnelle y compris RESET, date de reset illisible, DIRECTION en ligne + bloc, exclusion couvrant tout un rôle), allow-list sans aucun credential/port/upstream, déploiement laissé à l'exécuteur propriétaire | `claudish-cascade-sync.md` |
| **User words journal (mandat user 20/10)** | Hook Stop/PreCompact → copie verbatim de chaque message humain (tapé ET envoyé en cours de tour, `origin.kind=human`) dans `memory/user-words-journal.jsonl` ; SessionStart (y compris après compaction) → réinjecte 7 jours ; backfill à l'installation ; fail-open, 22 assertions CI ; le journal n'est pas la mémoire (promotion en fiche verbatim) | `user-words-journal.md` |
| **Secret withdrawal procedure (#3584)** | Retrait d'un secret publié sur un dashboard — inventaire des copies (vivant, PG, archives, Qdrant, transit LLM), fenêtres, action `scrub`, rotation | `secret-withdrawal-procedure.md` |
| **Caviardage des traces locales (#5156)** | `scripts/security/redact-local-traces.py` — dry-run par défaut (occurrences par fichier + empreintes, aucune écriture), `-Apply` = masque fixe `[REDACTED:<nom>]` par écriture atomique + manifeste + relecture à 0 occurrence ; ni suppression ni chiffrement (décision user 06/12) ; valeur jamais sur la ligne de commande (trousseau ou environnement) ; refuse en le disant binaire, fichier suivi par git, fichier de clés vivant, lien ; exit 0/1/2/3/4 | `redact-local-traces.md` |
| **Hook log-tool-start (#4214 v3a+3b)** | Horodatage PreToolUse du début d'exécution des outils shell — exit 0 toujours, rotation 5 Mo ; **volet 3b livré** : `--hook-log` du scanner `scan-approval-waits.py` joint (session, tool, commande brute) et scinde chaque écart `pre_exec_s`/`exec_s` (étiquette approval\|exec) ; contrôle positif exigé avant toute conclusion ; pilote web1 (taxe spawn 100-300 ms à mesurer avant extension) | `tool-start-hook.md` |
| **Détecteur de sessions gelées (#4243 v3)** | Live vs forensique : `detect-approval-stalls.py` signale les sessions dont le dernier `tool_use` shell n'a **jamais** de `tool_result` (attente d'approbation silencieuse — incidents 1 h / 16 h mesurés) avec âge ≥ N min ; fenêtre mtime 7 j, adjudication optionnelle `--hook-log` (waiting vs executing), sidechains orphelines retirées en `abandoned` (nit #4245 — le parent a écrit après, la queue lisait « live » des jours), réducteur de secrets partagé avec `scan-approval-waits.py`, exit 0/1/2 pour scheduler ; **attendu 3 livré** : `--dashboard` poste une note WARN idempotente (bucket 15 min) sur le dashboard de la lane via le chemin JSON-RPC des bots — best-effort, n'altère pas l'exit code, activation planifiée au coordinateur | `scripts/diagnostic/README.md` § detect-approval-stalls |
| **Sonde deny-sans-repli (#4340)** | Incident po-2027 : repli `jupyter-papermill` jamais provisionné sous `NotebookEdit` deny, indétecté des semaines. `check-deny-fallback.py` vérifie par **handshake** (initialize → tools/list — les drapeaux `disabled:true` sont inert sur siège Claude Code, mesure po-2025 24/10) que le repli de chaque outil deny répond ; statuts INERT/OK/DENY-WITHOUT-FALLBACK/DISABLED-SEAT/DEAF, exit 0/1/2 ; câblée au pré-vol executor en WARN-never-block (posture #3169, relay skill+command) ; câblage canonique UNIQUE `.mcp.json`+editable+`-m papermill_mcp.main` sans drapeau ; provisioning = décision par workspace | `deny-fallback-probe.md` |
| **Quota GraphQL / instrument REST (#3623)** | Le REST `GET /rate_limit` rend **un bucket frais pour l'ensemble des ressources** (`graphql` ET `core`, `used=0` même après consommation avérée) — `reset` roulant = now+3600, **découplé** de la fenêtre ancrée GraphQL, sans recalage à la frontière. Le repli REST fonctionne mais **n'a pas d'indicateur de charge**. Contournements REST + `GH_TOKEN` explicite, routage par token ; harnais schedulés in-repo audités 17/09 : 8 scripts, 0 pinçage d'identité — fix = chantier scopé (hazard propagation `GH_TOKEN` → garde #3032) | `github-rate-limit-instrument.md` |
| **`append` dashboard qui expire** | Mesures du timeout d'`append` : WRITE-FIRST puis condensation attendue, 45,3 s dont 42,3 s de condensation (99,4 % = bloc `## Status`), A/B ~75×, 3 expirés / 1 écrit (02/07). Conduite canonique = `.claude/rules/intercom-protocol.md` (slim) | `intercom-append-timeout.md` |
| **Garde-fous workflow PR** | Incidents et workflows pas à pas déportés de `pr-mandatory.md` : worktrees imbriqués (#2123, 136k untracked), pointer-bump prématuré (#1799), detached HEAD (#1666 A2), `--body-file` (#2864), économie d'identité APPROVE (#2368) | `pr-workflow-guards.md` |
| **Worktree lifecycle (detailed)** | Narratif déporté de `worktree-lifecycle.md` (claudish#445) : révisions, coût des 4 vagues de purge (~300 worktrees, travail jamais livré), mécanique squash-merge (`-d` ≠ preuve), 151 `wt/worker-*` (#2638), incident jonction po-203 c.525 (144 fichiers, recette) | `worktree-lifecycle-detailed.md` |
| **CLAUDE.md (detailed)** | Passages déportés de `CLAUDE.md` (rx#5039) : tableau des canaux, hiérarchie de config, arbre du dépôt et pipeline des modes Roo | `claude-md-detail.md` |
| **CI Guardrails (detailed)** | Passages déportés de `ci-guardrails.md` (rx#5039) : validation directe dans le submodule | `ci-guardrails-detailed.md` |
| **INTERCOM / Dashboard (detailed)** | Passages déportés de `intercom-protocol.md` (rx#5039) : blocages de statut datés (#4082), append expiré, fichier INTERCOM local | `intercom-protocol-detailed.md` |
| **No Deletion (detailed)** | Passages déportés de `no-deletion-without-proof.md` (rx#5039) : preuves par type de suppression, chaînes circulaires (#815) | `no-deletion-without-proof-detailed.md` |
| **Security (detailed)** | Passages déportés de `security.md` (rx#5039) : secrets, pre-commit, secret scanning, permissions | `security-detailed.md` |
| **Shell Fallback (detailed)** | Passages déportés de `shell-fallback.md` (rx#5039) : pwsh absent, Roo scheduler, patterns à risque | `shell-fallback-detailed.md` |
| **Validation (detailed)** | Passages déportés de `validation.md` (rx#5039) : checklist de validation et anti-code spéculatif (#1936) | `validation-detailed.md` |
| **Clean Cycle Exit (#3776)** | Postcondition Git de fin de cycle : clone principal sur la branche par défaut, fast-forward avec l'upstream, index/worktree propres, submodules aux gitlinks. Organe non mutant `scripts/check_clean_cycle_exit.py` (seul effet : rafraîchir la ref de suivi amont ; `--no-fetch` pour s'en passer) + workflow de remédiation (préservation prouvée avant toute mutation). Distinction avec #3147 (stashes existants) | `clean-cycle-exit.md` |
| **Patterns claw-code (#1320)** | State machine `AgentLifecycleState` (action `roosync_diagnose lifecycle`), recovery-before-escalation (action `recovery`), mock parity harness (fs mémoire diffé contre fs réel — CI sans GDrive). Statut pattern par pattern + suivis non adoptés | `claw-code-patterns.md` |
| **Bidirectional Trigger** | ⚠️ DEPRECATED — remplace par `.claude/rules/wake-claude-routing.md` (#1955). Historique du trigger bidirectionnel Roo↔Claude | `bidirectional-trigger.md` |
| **Checklist fiabilité harnais (par machine)** | Référentiel **corrigé** : 18 outils roo-state-manager (le « 34 » du corps de #1069 est périmé), carte des retraits→fusions, 8 items machine (RAM, tâches, heartbeat, cron, gh, git, claim, surface), format de rapport. Reliquat #1069 → #2307 | `per-machine-harness-reliability-checklist.md` |
| **Copilot CLI — le tir borné** | Recette mesurée (CLI 1.0.117, 04/12) : permissions `kind(argument)` avec `deny` prioritaire, `--max-ai-credits` + `--usage-output-file` (`totalNanoAiu`/1e9), workdir **hors de tout dépôt git**, worktree partiel (sparse `scripts docs tests`) pour livrer, gardes CoursIA (`check-links` non rejouable en checkout partiel, plancher DWELL 120 min), et le fait que le résumé de Copilot n'est **pas** une preuve — relecture assertion par assertion obligatoire | `copilot-bounded-grain.md` |

## Quality & CI

| Document | Essentiel | Chemin |
|----------|-----------|--------|
| **Test Success Rates** | 99.8% (ai-01), 99.6% (autres). Toujours `npx vitest run`. Tronquer output scheduler. | `test-success-rates.md` |
| **Worktree Cleanup** | Script cleanup orphelins + branches stale. Lifecycle complet (v2.0 — v1.0 archivée) | `worktree-cleanup.md` |
| **g6 — borne de passe d'indexation (#4352)** | La borne est **dérivée du paceur** (`Δrequests × 60 000 / EMBEDDING_OPS_PER_MINUTE × 1,5`), pas une horloge plate : la « passe de 10 min » mesurait 109 requêtes × 6 s, c.-à-d. le débit décidé. Vivacité du tick jugée séparément (EMB-METRICS tombe pendant la passe). Instrument `scripts/diagnostic/g6-pass-bound.py` (fail-closed : fenêtre non fermée / reset de compteur = exit 2) | `g6-pass-bound.md` |
| **Sonde codebase_search (#4879)** | Teste `codebase_search` par l'interface MCP d'un siège (initialize → tools/call, enfant RSM frais) et note séparément **transport / pertinence / latence**. Cas connu roo-extensions (top 5, 20 s) + workspace réel (50 s = délai serveur) ; diagnostic de résolution (écrivain, liveness) sans extraits ; jamais en CI ni en charge. Le backend lent hors prod reste couvert par `search-codebase.deadline.test.ts` (CI). `scripts/diagnostic/probe-codebase-search.py` | `codebase-search-probe.md` |
| **MCP stdio zombie cleanup** | Kill node/cmd zombies spawnés via `npx` qui ont survécu à leur hôte VS Code (#2675 — fenêtres fantômes + worktrees lockés). Dry-run default, protect live host ancestors (Code.exe + claude.exe). `scripts/maintenance/cleanup-mcp-stdio-zombies.ps1` + `install-mcp-zombie-cleanup-schtask.ps1` (daily 03:15). ⚠️ Install schtask **deferred on GO user** — ancestry walk is a no-op on broken-chain spawn patterns (residual risk, see #2676 c.N+14 thread); structural follow-up (config-derived whitelist F1+F2 / Job Object wrapper) gated post-slowdown. | — |
| **Orphan kernel sweep (#5085)** | Noyaux Jupyter qui survivent à la mort de leur **propriétaire** (le serveur MCP garde ses noyaux dans un registre EN MÉMOIRE : `cleanup_all_kernels` rend 0 sur un noyau hérité). Détection par propriétaire et NON par parent immédiat — la mémoire qui reste est souvent portée par un petit-fils (dotnet.exe → dotnet-interactive.exe, relais evcxr → worker evcxr) dont le parent est vivant. Allowlist stricte (evcxr_jupyter, dotnet-interactive, ipykernel_launcher ; WSL hors périmètre), dry-run par défaut, re-vérification du PID avant arrêt. `scripts/maintenance/cleanup-orphan-kernels.ps1` + `install-orphan-kernel-cleanup-schtask.ps1` (horaire, RunLevel Limited, sans élévation, lanceur wscript anti-flash, refus d'un corps en worktree). Mesuré ai-01 04/12 (contrôle de bout en bout) : 1 faux noyau orphelin arrêté, 1 faux noyau à propriétaire vivant conservé, 1 vrai `dotnet-interactive` à propriétaire papermill mort récolté, 2 noyaux .NET en service intacts — commit 285,13 → 284,78 Go / 383,52 (74,3 %) | `orphan-kernel-sweep.md` |

## Coordination & Scheduler

| Document | Essentiel | Chemin |
|----------|-----------|--------|
| **Scheduler system** | 10 modes (5 familles x 2 niveaux). Orchestrateurs = 0 outils | `scheduler-system.md` |
| **Scheduler densification** | Seuil : 1 echec en -simple → escalade IMMEDIATE vers -complex | `scheduler-densification.md` |
| **Scheduler model defaults** | Worker (`start-claude-worker.ps1`) priority chain : Project field → -Model → labels → sonnet | `scheduler-model-defaults.md` |
| **Pipeline du feeder Vibe** | La chaîne en cinq étapes (`Vibe-Feeder.vbs` → `vibe-feeder.ps1` → file `feeder-queue.json` → `start-vibe-worker.ps1` → `vibe-acp-driver.py`) lue dans le code : paramètres et défauts, gardes de refus (espace disque, `QUEUE_CHANGED`, cooldown), `exit 75` du lock, codes de sortie du pilote, jetons de log. Page produite par un tir Copilot borné, vérifiée affirmation par affirmation contre `scripts/scheduling/` | `vibe-feeder-pipeline.md` |
| **Coordinator protocol** | Cycle 6-12h sur ai-01 | `../coordinator-specific/scheduled-coordinator.md` |
| **Cadence du coordinateur (historique)** | Chaîne datée des décisions user sur le cron `/coordinate` d'ai-01, avec verbatims. L'expression cron **courante** n'y est pas : source unique = ligne canonique de `.claude/commands/coordinate.md` § « Wakeup Cycle Cadence », gardée par `coordinator-cadence-single-source.Tests.ps1` | `coordinator-cadence-history.md` |
| **Meta-analysis** | Cycle 72h. Triple grounding. Lecture seule | `meta-analysis.md` |
| **PR review policy** | Agents → PR → Review coordinateur → Merge | `../coordinator-specific/pr-review-policy.md` |
| **Meta-analyste (rule)** | Rule slim (role, 7 analyses productives, HARD REJECT). Loaded par `start-meta-audit.ps1` | `../coordinator-specific/meta-analyst-rule.md` |
| **Meta-analyste (detailed)** | Workflow etapes 0-5, MCP snippets, HARD REJECT, differences Roo | `../coordinator-specific/meta-analyst-detailed.md` |
| **Cycle du coordinateur (playbook)** | Ce qui justifie les règles de `.claude/commands/coordinate.md` : provenance, paroles du user, mesures, incidents fondateurs (balayage des dettes, chef d'équipe, sortie de tour, self-merge). Ne prescrit rien de plus que la commande | `../coordinator-specific/coordinator-cycle-playbook.md` |
| **Agents inventory** | 20 subagents + 9 skills + 5 commands (Claude Code) | `agents-inventory.md` |
| **Bots directory** | Hermes (po-2026) + NanoClaw (ai-01), cron coverage 4×/hour, wake-on-demand | `bots-directory.md` |
| **conversation_browser (guide+detail)** | Point d'entree `list`, actions, detailLevel, summarize_type, anti-patterns | `conversation-browser-detailed.md` |
| **RooSync coordinator tools** | health_view, inventory, compare_config, dashboard — params, output, scenarios | `roosync-tools-guide.md` |
| **INTERCOM deprecation (#1818)** | Deprecation du fichier INTERCOM local — dashboard workspace = canal principal, timeline, fallbacks | `intercom-deprecation.md` |

## Reference Technique

| Document | Essentiel | Chemin |
|----------|-----------|--------|
| **GitHub CLI** | `gh` CLI, scope `project` requis. IDs fields Project #67 | `github-cli.md` |
| **`gh` multi-processus (#3032)** | `hosts.yml` est machine-globale, `gh` n'a pas de modele de concurrence → garde d'identite DANS la commande agissante. Pistes de controle ecartees | `gh-identity-concurrency.md` |
| **Project #67 automation** | Workflow `sync-project.yml`, secret `PROJECT_TOKEN` + scopes, reconciliation manuelle, Field IDs, widget orphelines | `project-67-automation.md` |
| **Incidents** | Lecons cles : cross-machine check, STOP & REPAIR, CI avant push | `incident-history.md` |
| **roo-schedulable** | Seulement taches subalternes | `roo-schedulable-criteria.md` |
| **Bash fallback** | Outils natifs > MCP win-cli > degradation gracieuse | `bash-fallback.md` |
| **MCP discoverability** | Tests decouverte en 3 phases | `mcp-discoverability.md` |
| **Multiplicité du cache squelette (#3661)** | Chaque client MCP `roo-state-manager` porte son propre cache squelette (~3,2 Go par hôte au pic mesuré). Trois axes, trois gestes : prewarm **OFF par défaut** (ms#1536), élection machine-locale de Worker A, accès lazy (à l'étude). L'acceptance se lit sur les lignes `event=boot` (`ROO_INSTRUMENT_BOOT=1`), jamais sur un total mémoire brut | `skeleton-cache-multiplicity.md` |
| **MCP surface & profils (#2224)** | Empreinte canonique (53 outils / ~16,4k tok, 2026-09-22), matrice flotte des deltas par lane (7 lanes, 09-2026), trajectoire, matrice d'usage, pacte d'extension (différé #3657 > profils-retrait rejetés) | `mcp-profiles.md` |
| **Stub Detection** | CI gate pour stub exports | `stub-detection.md` |
| **Web1 contraintes** | 16GB RAM, `--maxWorkers=1`, GDrive path different | `../machine-specific/myia-web1-constraints.md` |
| **VPS-4 2027 provisioning** | Runbook migration web1 → VPS-4 (Épic #3188, Phase 0) : extracteur web1, IIS/ARR/runtimes/certs, bindings par domaine, fenêtre ACME, inventaire IP po-2023 | `../machine-specific/vps4-2027-provisioning-runbook.md` |
| **Backup lane po-2023 (Maintenance#126)** | Inventaire des données hors-git du siège po-2023:roo-extensions, canaux qualifiés, tests de restauration datés (PASS 20/10), plan P1-P4 | `../machine-specific/myia-po-2023-backup-plan.md` |
| **Sauvegarde hors-git po-2025** | 8 familles mesurées, canaux T1 local / T2 `Backups-Cloud` (doctrine 7z), **5** tests de restauration datés PASS (dont un **depuis la copie hors-machine**, un `.env` RSM restauré en bac à sable, et les 6 lanceurs ProgramData), trou `.env` RSM mesuré puis réparé, écarts F2/F3/automatisation nommés — Maintenance#126 | `../machine-specific/myia-po-2025-backup-plan.md` |
| **Backup hors-git po-2027 (#126)** | Inventaire 10 familles, `.env` RSM périmé 06/10 réparé (4/4 identiques), 2 tests de restauration datés 20/10, recettes R1-R4, 2 constats pilote (déclencheur non branché, mémoire de lane = 0 canal) | `../machine-specific/myia-po-2027-backup-plan.md` |
| **WSL/Docker Cascade** | Protocol investigation #1379 (myia-ai-01) | `wsl-docker-cascade-protocol.md` |
| **Resource containment study (#3156)** | Étude dev containers vs CLI : RSM = poste dominant (33×~1,1 GB), mount G:/Docker ÉCHEC (depth ≥4 vide), A NO-GO ai-01, leviers natifs (sessions idle, cap heap, Job Objects) | `../reports/resource-containment-study-2026-08-18.md` |
| **Inventaire gates CoursIA (#3673)** | 162 workflows classés par famille, verdicts porter/adapter/ignorer ; réalisé : secret-scan gitleaks + parité pre-commit, schedule CI main-vert (anti time-bomb), drift-scan doc↔arbre | `../reports/coursia-gates-inventory-2026-09-16.md` |
| **Exploration Memorilla (#4801)** | Pilote mémoire latente (snap-stanford) vs recall RooSync : verdict VRAM révisé au code (une 4090 24 Go suffit au chemin d'évaluation, non mesuré), graine éval 15 paires + baseline mesurée (hit@1 20 %, 60 % rien d'utilisable), exporteur parquet Memorilla, protocole bench sur carte 24 Go libre, gate user tranchée (pas de location), enseignements distillation-à-la-lecture | `../reports/memorilla-exploration-2026-11-16.md` |
| **Postmortem Template** | Structured template + investigation workflow for multi-agent incidents | `postmortem-template.md` |
| **Redistribute-Memory V2** | 5 tiers, 6 antipatterns, dry-run par defaut. Issue #2223 | `redistribute-memory-skill.md` |
| **Findability decisions historiques (#1819)** | Retrouvabilite des decisions historiques — ou chercher, ancrages, index | `findability-historical-decisions.md` |
| **GitHub reviewer bot (feasibility)** | Etude de faisabilite d'un bot reviewer GitHub (#1184, PRELIMINARY — non deploye) | `github-reviewer-bot-feasibility.md` |
| **MCP proxy architecture** | Architecture du MCP proxy mcp-tools.myia.io (decision 2026-04-13, migration en cours) | `mcp-proxy-architecture.md` |
| **MCP proxy host (#1354)** | Hebergement du MCP proxy sur ai-01 — deploiement, config, operations | `mcp-proxy-host.md` |
| **Tool usage telemetry (#1863)** | Telemetrie usage des outils (Phase D) — `tool_usage_stats`, snapshots hebdo, `trend_report` | `tool-usage-telemetry.md` |
| **Leçons archivées (#2368)** | 11 leçons longues (wire schema statique, cycle de vie cache, mocks vitest, runner-régime CI, process flotte) — ventilées T5→T4 depuis la mémoire po-2023 | `lessons-archive.md` |
| **Boucle d'index `ws-*` (#4736 P4)** | Runbook de la boucle post-commit : clés d'armement, préfixe hashé → collection servie, `ws_refresh_status`, SLO dérivé (`announced_delay_s` vs `last_refresh_ms`), pièges (périmètre markdown, bail hôte, content-match) | `ws-index-refresh.md` |

## Leçons de terrain

> 150 leçons : 138 sorties de la mémoire locale du coordinateur ai-01 le 2026-11-13, chacune relue
> contre sa fiche d'origine, 11 tirées de la session du coordinateur du même jour, vérifiées contre
> l'arbre, et 1 de la session du 18/12/2026 (#5491). Une leçon = la situation qui doit la rappeler, la
> règle, le cas mesuré. À lire **avant** le geste que le titre du volet nomme.

| Document | À lire avant de | Chemin |
|----------|-----------------|--------|
| **Mesurer et prouver** (32) | conclure d'un résultat vide, d'un zéro, d'un chiffre ou d'une sonde qui passe | `field-lessons-measurement.md` |
| **Relire, fermer, tester** (23) | approuver une PR, tenir une dette, fermer une issue, citer « N tests verts » comme preuve | `field-lessons-review-tests.md` |
| **GitHub, gh et la CI** (21) | retenter une action `gh`, lire un quota, attendre une file Actions, écrire dans le corps d'une issue ou d'une PR | `field-lessons-github-ci.md` |
| **Dashboards, messagerie, Drive et moniteurs** (17) | conclure qu'un message est sans réponse, qu'un dashboard est perdu, qu'une alerte appelle une correction | `field-lessons-store-dashboard.md` |
| **PowerShell, shells et Windows** (24) | écrire un script pour plusieurs machines, croire un code de retour, auditer une panne Windows | `field-lessons-shell-windows.md` |
| **Coordination de la flotte** (33) | dispatcher ou relancer une lane, tenir un claim, porter une question au user, déclarer un outil nominal, harmoniser un réglage sur la flotte | `field-lessons-coordination.md` |

## Snapshots & Audits dates

> Documents figes a une date donnee — utiles comme reference historique, NON maintenus a jour.

| Document | Essentiel | Chemin |
|----------|-----------|--------|
| **Rules footprint (2026-05-19)** | Snapshot empreinte des `.claude/rules/` (#1606) | `rules-footprint.md` |
| **demo-roo-code inventory** | Inventaire demo-roo-code/ + Matrice de Decision (2026-07-21) | `demo-roo-code-inventory-2026-07-21.md` |
| **Doc audit** | Audit de la documentation (2026-07-21) | `doc-audit-2026-07-21.md` |
| **Doc broken links** | Audit des liens casses dans docs/ (2026-07-21) | `doc-broken-links-2026-07-21.md` |
| **mcps/external README coherence** | Coherence des READMEs mcps/external (2026-07-21) | `mcps-external-readme-coherence-2026-07-21.md` |
| **mcps/internal README freshness** | Fraicheur du README mcps/internal — W8 (2026-07-21) | `mcps-internal-readme-freshness-2026-07-21.md` |
| **roo-code investigations inventory** | Inventaire des investigations roo-code/ — W6 #2883 (2026-07-21) | `roo-code-investigations-inventory-2026-07-21.md` |
| **Rules/skills invocation audit** | Audit invocation rules & skills (2026-07-21) | `rules-skills-invocation-audit-2026-07-21.md` |
| **Superseded-by-closed-issues audit** | Audit des docs marquees superseded par issues fermees — W2 #2879 (2026-07-21) | `superseded-by-closed-issues-audit-2026-07-21.md` |
