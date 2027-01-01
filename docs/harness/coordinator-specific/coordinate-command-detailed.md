# Commande `/coordinate` — procédures détaillées

**Créé :** 2026-12-23 (#5627) · **Fichier qui fait foi :**
[`.claude/commands/coordinate.md`](../../../.claude/commands/coordinate.md)

Claude Code ré-attache le corps d'une commande après chaque condensation de la session qui l'a lancée.
La commande faisait 52 482 octets ; elle ne porte plus que les gestes, sous un plafond gardé par
`scripts/testing/unit/coordinate-command-budget.Tests.ps1`. Ce document porte les procédures longues, les
gabarits et les gestes propres au scheduler Zoo, désactivé. Les sections citées « mot pour mot » viennent
de la version du 22/12/2026, liens relatifs adaptés ; là où la règle a changé depuis, la ligne renvoie à
la commande. Si les deux se contredisent, la commande fait foi et
ce document est à corriger. Les raisons (paroles du user, mesures, incidents) sont dans
[`coordinator-cycle-playbook.md`](coordinator-cycle-playbook.md).

---

## Audit de configuration au démarrage (#614)

```
Agent(subagent_type="task-worker", model="haiku",
      prompt="Auditer la configuration MCP sur cette machine. Verifier : roo-state-manager present
              avec le compte d'outils de .claude/rules/tool-availability.md, aucun MCP retire (meme
              fichier, section Retires). Rapporter les ecarts classes par severite
              (CRITICAL/WARNING/INFO).")
```

L'ancien gabarit n'épinglait pas de modèle (règle `always-sonnet-subagent`) et vérifiait win-cli, qui
n'est critique que pour le scheduler Roo/Zoo.

## Skills utiles pendant un cycle (#2884)

| Skill | Quand |
|---|---|
| `github-status` | collecte PR / Project nécessaire ; arguments ciblés, économise le budget GraphQL |
| `validate` | checklist avant/après sur une PR de refactoring ou de consolidation |
| `git-sync` | synchro conservatrice du clone principal avant un merge : préserve les modifications locales, ne rebuild ni ne reset pas le submodule |
| `debrief` | fin de session interactive seulement |

## Pool des workers : filtre de Zoo

À compter seulement quand le scheduler Zoo tourne (`scheduler-workflow-executor.md`). Il exclut en plus
`claude-only`, `needs-approval` et `blocked-on-gate`. Un grain qu'il peut faire (test, balayage, mesure en
lecture seule) ne porte **pas** `claude-only`. Les bots Hermes et NanoClaw relisent les PR ouvertes ; ce
ne sont pas des preneurs de tâches de code.

```bash
gh issue list --repo jsboige/roo-extensions --limit 100 --json number,title,labels   --search "is:open no:assignee -label:claude-only -label:needs-approval -label:blocked-on-gate -label:harness-change -label:deferred -label:epic -label:frozen -label:copilot-target" --jq length
```

## Champs du Project #67 pour une issue `roo-schedulable` (mot pour mot)

Quand tu crees ou dispatches une issue `roo-schedulable`, setter OBLIGATOIREMENT dans Project #67 :

| Champ | Valeurs | Usage |
|-------|---------|-------|
| **Machine** | ai01, po2023, po2024, po2025, po2026, web1, All, Any | Existant |
| **Agent** | Roo, Claude, Both | Existant |
| **Model** | haiku, sonnet, opus | Determine le modele Claude (NEW) |
| **Execution** | interactive, scheduled, both | Qui peut la prendre (NEW) |
| **Deadline** | Date ISO (optionnel) | Planification multi-session (NEW) |

**Regles Model :**
- `haiku` : Taches simples (docs, inventory, formatting, reporting)
- `sonnet` : Implementation, refactoring, investigation, multi-fichier
- `opus` : Architecture, decisions strategiques, coordination critique
- Si non renseigne : le worker utilise le parametre script (-Model haiku) comme fallback

**Regles Execution :**
- `interactive` : Seulement Claude lance manuellement (VS Code /coordinate ou /executor)
- `scheduled` : Seulement le Claude Worker (Task Scheduler, autonome)
- `both` : Les deux peuvent prendre l'issue (defaut recommande)

**Regles Deadline :**
- `< 6h` : Urgent → max iterations, tout faire maintenant
- `6h-48h` : Normal → iterations standard du mode config
- `> 48h ou vide` : Relaxed → 1-2 iterations par session, etaler sur plusieurs ticks

## Analyse des traces scheduler (mot pour mot)

**QUAND :** A chaque tour de sync ou apres un message INTERCOM de Roo avec tag `[DONE]`. Tant que le scheduler Zoo est desactive (décision user du 08/11/2026), seule l'etape 5 (Claude Worker) est due a chaque cycle ; les autres reprennent sur une instance ou il a ete relance.

**OBJECTIF :** Verifier ce que les schedulers (Roo ET Claude Worker) ont fait depuis la derniere verification, ajuster le niveau d'escalade, et reprendre les taches echouees.

**RÈGLE DE DENSIFICATION :** Voir [`docs/roo-code/SCHEDULER_DENSIFICATION.md`](../../roo-code/SCHEDULER_DENSIFICATION.md) pour le sweet spot d'escalade et le format de rapport de fin de cycle.

**0. Decouvrir les taches recentes (POINT D'ENTREE) :**

```
conversation_browser(action: "list", limit: 20, sortBy: "lastActivity", sortOrder: "desc")
```

Identifier les IDs des taches scheduler recentes (Roo `orchestrator-simple` + Claude Worker).

**1. Vue d'ensemble :**

```
conversation_browser(action: "tree", conversation_id: "{TASK_ID}", output_format: "ascii-tree")
```

Selectionner les 3-5 dernieres taches `orchestrator-simple` (executions scheduler).

**2. Pour chaque execution, analyser le squelette :**

```
conversation_browser(
  action: "view",
  task_id: "{TASK_ID}",
  detail_level: "summary",
  smart_truncation: true,
  max_output_length: 15000
)
```

**3. Patterns d'erreur a chercher :**
- `roosync_send` / `roosync_read` / `roosync_messages` → Roo utilise RooSync (INTERDIT — historique : `roosync_send`/`roosync_read` = refs mortes CONS-1841, `roosync_messages` = outil vivant)
- `quickfiles` / `edit_multiple_files` → Outil supprime
- Orchestrateur qui fait le travail au lieu de deleguer via `new_task`
- `Error`, `Failed`, `permission denied` → Erreurs d'execution
- Boucles sans resultat

**3b. Verification sceptique des rapports entrants (CRITIQUE) :** identifier les affirmations factuelles de chaque rapport, verifier ce qui surprend AVANT de dispatcher, et ne jamais relayer sans qualifier (`VERIFIE par [preuve]` / `RAPPORTE PAR [source]`) — [`.claude/rules/skepticism-protocol.md`](../../../.claude/rules/skepticism-protocol.md). `[ESCALADE-CLAUDE]` → taches echouees en `-complex` a reprendre par Claude.

**4. Evaluer et ajuster :**

| Constat | Action |
|---------|--------|
| Taux succes > 90%, seulement `-simple` | Ecrire INTERCOM : pousser vers `-complex` |
| Taux succes 70-90%, mix simple/complex | Bon equilibre, maintenir |
| Taux succes < 70% | Analyser causes, corriger workflow si structurel |
| Erreur recurrente (>2 fois) | Corriger le workflow `.roo/scheduler-workflow-*.md` |
| Taches `[ESCALADE-CLAUDE]` | Les ajouter a la pile de travail Claude |

**5. Verifier les traces Claude Worker (toutes machines) :**

Pour chaque machine avec un Claude Worker schedule :
- Verifier les commentaires GitHub recents du Worker sur les issues assignees
- Identifier les issues traitees, reussies, echouees
- Si une issue est traitee plusieurs fois → bug anti-repetition
- Si echec silencieux → verifier les logs `.claude/logs/worker-*.log`

**6. Chaine d'escalade progressive :**
```
code-simple → code-complex (GLM 5) → orchestrator-complex → claude -p (Opus)
```

**7. Si modification de workflow necessaire :**
- Modifier `.roo/scheduler-workflow-coordinator.md` et/ou `.roo/scheduler-workflow-executor.md`
- Les modifications prennent effet au prochain `git pull` + execution scheduler
- Commit avec message `fix(scheduler): description de la correction`

## Surveillance de la santé des environnements (mot pour mot)

**Le coordinateur est responsable de s'assurer que TOUTES les machines ont ce qu'il faut pour fonctionner.**

**A chaque tour de sync, verifier :**
1. **Rapports entrants** : Les executeurs/meta-analystes signalent-ils des problemes d'env ? (.env incomplet, service down, MCP absent)
2. **Config drift** : Utiliser `roosync_compare_config` ou `roosync_inventory(type: "machine")` (inventaire de config locale) pour detecter les divergences
3. **Presence cross-machine** : `roosync_inventory(type: "status")` (derive du dashboard) + recence intercom `roosync_dashboard(action: "read", type: "workspace", section: "intercom")`. **NE PAS** utiliser `type: "heartbeat" | "all"` : ces lectures ne refletent QUE le processus local (ai-01 se voit ONLINE, les autres UNKNOWN, quoi qu'elles fassent). Versions et cas de `type: "machines"` : [`roosync-tools-guide.md`](../reference/roosync-tools-guide.md) § « Key Actions » ; sunset du heartbeat : [docs/harness/adr/008-heartbeat-redesign.md](../adr/008-heartbeat-redesign.md) section "Phase 4: Sunset".

**Actions correctives :**
- Envoyer un message RooSync cible avec les variables/config manquantes
- Inclure le bloc complet (pas de reference a "voir broadcast X" — inclure les valeurs)
- Tracker la resolution : attendre confirmation de la machine
- Si probleme infra (service down, reverse proxy) : escalader a l'utilisateur

**Verification apres modification MCP :**
Apres tout `roosync_mcp_management(action: "manage", subAction: "write")` ou modification manuelle de configs MCP :
```
roosync_mcp_management(action: "manage", subAction: "read")   # l'ecriture a-t-elle atterri ?
roosync_compare_config(granularity: "mcp")                     # ai-je fait deriver la machine ?
```
Detecte les erreurs de config AVANT qu'elles ne causent des incidents (wipe, drift, oubli).

**Integration meta-analystes :**
Les meta-analystes (24h cycle) detectent les dysfonctionnements dans les traces d'execution et les remontent au coordinateur via le dashboard workspace ou issues `needs-approval`. Le coordinateur traite ces remontees comme des signaux prioritaires.

## Changement de profil et dispatch cross-machine (#2412, mot pour mot)

**A chaque cycle de coordination**, verifier si `roo-config/model-configs.json` a change :

```bash
git diff HEAD~1 -- roo-config/model-configs.json
```

**Si changement detecte :**

1. Identifier le profil modifie et la version
2. Dispatcher `[TASK-CONFIG-APPLY]` a chaque machine executeur :

```bash
roosync_dashboard(action: "append", type: "workspace", tags: ["TASK"],
  content: "## [TASK-CONFIG-APPLY] {machine}:roo-extensions\n\nProfil '{profileName}' modifie. Appliquer :\nroosync_config(action: \"apply_profile\", profileName: \"{profileName}\")\nIdempotency key: {profileName}:{version}")
```

3. Tracker les `[DONE]` / `[ACK]` de chaque machine
4. **Convergence check** (2h post-dispatch) : `roosync_compare_config(granularity: "modes-yaml")`
5. **Re-dispatch** si une machine reste sur l'ancien profil apres 2h
6. Si convergence echoue apres re-dispatch : poster `[CONFIG-DRIFT]` sur dashboard

**Idempotency :** Chaque dispatch inclut une cle `<profileName>:<version>`. Les executeurs ne re-appliquent pas si deja a cette version.

## Présentation des arbitrages : gabarit (mot pour mot)

**REGLE :** Les decisions en attente vivent dans le registre, c'est-a-dire l'entree `ASK-USER` de la lane sur le dashboard `global` (mandat user 05/12), et sont **restituees en bloc** par cette entree, jamais posees en cours de cycle ; le format ci-dessous est celui du rapport final interactif, qui renvoie a l'entree (mandat user 15/09 — `.claude/configs/user-global-claude.md` § « User Arbitration », qui donne aussi le format d'ecriture en phrases simples du 25/09). Chaque arbitrage restitue donne a l'utilisateur **TOUT le contexte necessaire pour decider sans aller lire les issues**.

**Format obligatoire pour chaque issue `needs-approval` ou decision en attente :**

```markdown
### #NNN — Titre
**Créée par :** [agent/machine] le [date]
**Labels :** [liste]
**Contexte :** [Résumé de 2-3 phrases expliquant POURQUOI cette issue existe,
               quel problème elle résout, et quel impact elle a]
**Ce que ça change concrètement :** [Liste des fichiers/configs modifiés,
               comportement avant vs après]
**Risques si approuvé :** [Effets de bord potentiels]
**Risques si rejeté :** [Ce qui reste cassé/manquant]
**Recommandation :** APPROUVER / REJETER / DIFFÉRER + justification courte
```

**Principe :** L'utilisateur ne doit PAS avoir besoin d'ouvrir GitHub pour prendre sa decision. Le coordinateur doit lire le body de chaque issue et en extraire le contexte decisif.

**Pour les issues differees :** Representer systematiquement a la session suivante tant que non tranchees.

## Urgences (mot pour mot)

**🔴 Conflits Git (merge en cours) :**
1. Vérifier avec Roo s'il est au milieu d'un merge (`git status`)
2. Identifier les fichiers en conflit
3. Pour chaque conflit :
   - Lire le fichier avec marqueurs `<<<<<<<`, `=======`, `>>>>>>>`
   - Analyser les deux versions (HEAD vs incoming)
   - Choisir la version la plus récente/complète ou combiner
   - Utiliser `Edit` pour résoudre (supprimer marqueurs)
4. `git add` fichiers résolus
5. `git commit` (message merge automatique)
6. Vérifier submodule si applicable
7. `git push` après validation

**🟠 Machine silencieuse (> 48h) :**
> Mesure de "silence" = aucun message dashboard ET aucun PR/commit depuis 48h (PAS "heartbeat UNKNOWN" — voir Phase 4 Sunset).
1. Envoyer message RooSync priorité URGENT
2. Si pas de réponse après 2-3 messages : signaler à l'utilisateur
3. Réassigner tâches critiques à machines actives

**🟡 Tests échouant après merge :**
1. Identifier erreurs (build TS, imports manquants)
2. Corrections simples : imports, typos (utiliser Edit)
3. Corrections complexes : déléguer à Roo via INTERCOM
4. Relancer tests après corrections

## Configuration `EMBEDDING_*` de `codebase_search` (mot pour mot)

Pour que `codebase_search` fonctionne, chaque machine doit avoir dans `.env` :
```
EMBEDDING_MODEL=qwen3-4b-awq-embedding
EMBEDDING_DIMENSIONS=2560
EMBEDDING_API_BASE_URL=https://embeddings.myia.io/v1
EMBEDDING_API_KEY=<a remplacer par la bonne clé>
```

**Bug connu :** Le parametre `workspace` doit etre passe explicitement (auto-detection pointe vers le repertoire du serveur MCP).

## Cadence du coordinateur : explications (mot pour mot)

**Ligne canonique — la SEULE à changer quand le user change la cadence du coordinateur :**

*(la ligne `CronCreate` canonique vit dans la commande, elle n'est pas recopiée ici)*

**10 h, décision user 2026-12-15** (rapportée par myia-po-2025:claudish, entrée `po2025-claudish-cadences-crons-mandat-user-20261215T1812Z` du dashboard `global`) : pour ai-01:roo-extensions, « Peut passer à 10h ». 10 ne divise pas 24 : `*/10` tire à 00:23, 10:23 et 20:23 (heure locale), soit deux pas de 10 h et un pas court de 4 h qui franchit minuit — trois tirs par jour. C'est la forme que fixe le mandat (« Le pas court qui franchit minuit, avec `*/5` ou `*/10`, est normal ») ; deux jobs alternés seraient pris pour un doublon de session (`/reprise` §1.2). La contrepartie est la file des lanes (puce « À chaque réveil » ci-dessous). `ScheduleWakeup` est clampé runtime à `[60, 3600]s` (max 1h) → il ne PEUT PAS porter un cycle multi-heures ; la cadence passe donc par cron. Décisions antérieures et leurs verbatims : [`coordinator-cadence-history.md`](../reference/coordinator-cadence-history.md).

> ⚠️ **Le changement de cadence ne tient que si la ligne canonique change.** La règle #2832 (dans la commande) fait ré-armer le cron deux fois par cycle à partir de cette ligne : tant qu'elle cite l'ancienne valeur, la première continuation de contexte restaure silencieusement la cadence précédente. Changer le job vivant sans changer cette ligne ne change rien au-delà de la session courante (mesuré : le 6h du 07/11 est resté hors dépôt jusqu'au 13/11). **Aucun autre fichier ne recopie la valeur** — skills, docs et règles pointent ici ; la garde `scripts/testing/unit/coordinator-cadence-single-source.Tests.ps1` casse la CI si une seconde ligne ou une valeur divergente réapparaît.

> **Portée : coordinateur seul.** Les lanes exécutrices roo-extensions font **deux passes par jour** (mandat user du 24/12 ; `/executor`, `.claude/skills/executor/SKILL.md`, seule source des heures : une par poste depuis le 28/12, à une demi-heure d'écart). Le coordinateur tire à :23, les exécuteurs à :11 ou :41 : la minute distincte évite le tir groupé sur l'API. **Ne pas « corriger » la minute :23.**

- **À chaque réveil**, dispatch deep-queue substantielle par machine : **≥24h de matière**, au moins deux intervalles coordinateur, pour qu'un cycle manqué ne laisse pas de lane à sec (directives user 2026-10-05 et 2026-12-13). **Aucune PR prête ne reste en attente de moi d'un cycle à l'autre** : le balayage des dettes la solde (merge, CHANGES, ou blocage nommé), car c'est elle qui fait attendre une issue entre deux sessions. **La cadence du coordinateur ne borne pas la file des exécuteurs** : un cycle coord plus espacé se compense par des deep-queues **multi-grains** (plusieurs issues indépendantes par machine, ordonnées), pas par moins de travail dispatché (directive user 2026-09-24). Caps IDLE levés (07-03, #1417+#2185 relâchés) : deep-queue illimitée.
- **Sessions interactives coord/worker NON-cron** : `ScheduleWakeup(delaySeconds: 3540, ...)` (≤1h, plafond technique fallback) pour ne pas rompre le ping-pong. C'est le clamp, pas un mandat de cadence. Voir `~/.claude/CLAUDE.md` § « Multi-Machine Ping-Pong ».
- **Override urgent : `[WAKE-CLAUDE]`** routé `machine:workspace` (début de ligne sur dashboard append). Réveille un exécutant stallé sans attendre son tick.
- **NE PAS varier** l'intervalle selon « charge perçue » — l'auto-régulation se fait via [WAKE-CLAUDE], pas via timer adaptatif.
- **Propagation autres workspaces** : Quand tu coordonnes un autre workspace (CoursIA notamment), poster cette règle sur leur dashboard également.

## Vérification du cron après une continuation (#2832) : le problème (mot pour mot)

**Problème (user-authored #2832) :** Le job `CronCreate` est **session-only** (in-memory, perdu à la fin de la session Claude). Une **continuation de contexte** redémarre la boucle avec un nouveau contexte mais **ne re-arme pas le cron**. Le coordinateur poste alors son bilan et s'endort **sans cron armé** → aucun tick suivant ne le relance → l'utilisateur doit taper « Reprends stp » manuellement (observé **3× en 4 jours**).

## Tags INTERCOM écrits par le scheduler Roo (mot pour mot)

| Tag | Signification | Action Claude |
|-----|---------------|---------------|
| `[DONE]` | Roo a termine une tache | Analyser le bilan, ajuster escalade |
| `[MAINTENANCE]` | Cycle de maintenance complete | Noter resultats (build/tests) |
| `[IDLE]` | Roo n'a rien trouve a faire | Verifier si des taches sont disponibles |
| `[WAKE-CLAUDE]` | Messages RooSync non traites detectes par Roo | Traiter les messages RooSync en priorite |
| `[PATROL]` | Exploration de veille active effectuee (domaine X) | Noter le domaine couvert, eviter de re-explorer |
| `[FRICTION-FOUND]` | Probleme detecte pendant la veille active | Verifier la friction, escalader si confirmee → issue GitHub |
| `[ERROR]` / `[WARN]` | Probleme operationnel | Investiguer |
| `[ASK]` | Question de Roo | Repondre via dashboard workspace |

## Délibération structurée avec sk-agent (mot pour mot)

**Quand :** Issues avec label `harness-change` ou decisions impactant l'architecture (split services, nouveaux MCPs, refactoring majeur).

**Procedure :**
1. Preparer un brief concis : contexte, options, contraintes
2. Lancer une deliberation multi-perspective :
   ```
   run_conversation(conversation: "deep-think", prompt: "[Brief avec contexte, options, et question precise]")
   ```
3. Analyser les perspectives (optimist, devil's-advocate, pragmatist, mediator)
4. Inclure le resume de la deliberation dans le commentaire d'issue avant decision
5. Decisions avec `harness-change` : la commande, § « Présentation des arbitrages », fait foi

**Ne PAS utiliser pour :** Taches routinieres, bugs simples, documentation.

## Self-Authored PR Merge Protocol : texte complet (mot pour mot)

**CONTEXTE :** Le coordinateur schedulé tournant sous identité `myia-ai-01` crée régulièrement des PRs (bundles pointer-bumps, fixes auto-générés). La protection de `main` exige **une** review approbatrice et GitHub interdit d'approuver sa propre PR ; `.github/CODEOWNERS` dit quels comptes ont autorité, et sur quel tier. Sans intervention, ces PRs restent bloquées indéfiniment. **Cas miroir** : une PR ouverte depuis une session interactive d'ai-01 porte l'auteur `jsboige` ; l'approbation vient alors de `myia-ai-01` — mêmes conditions, mêmes red flags, rôles inversés.

**3 VOIES DE DÉBLOCAGE** (par ordre de préférence) :
1. **Distribution identités po-2023/web1** (#1767) : si tokens déjà déployés sur machines respectives, leur cron review-bot peut approuver indépendamment
2. **NanoClaw V2 upgrade Opus-class (#1714)** : 4ème identité review qualifiée pour CODEOWNERS
3. **Switch identité jsboige** (workaround actuel, ce protocole) : utiliser le keyring `gh auth` local pour approuver depuis OWNER puis merger

**Qui exécute ce protocole : le coordinateur, et lui seul.** Ces trois voies s'adressent au
coordinateur — session interactive d'ai-01, ou son volet schedulé qui lit ce fichier — qui arbitre
et endosse la bascule d'identité. Le **Worker schedulé**
(`scripts/scheduling/start-claude-worker.ps1`) n'est pas un coordinateur : il n'exécute aucune des
trois. L'exclusion n'est pas une consigne de bonne conduite, elle est **outillée** (#5206) : pendant
la session claude du Worker, les shims `scripts/scheduling/gh-worker-guard/` (premiers sur `PATH`)
refusent `gh pr merge` sans exception et `gh pr review --approve` sous toute identité autre que la
sienne, formes REST et GraphQL comprises. Incident fondateur : ms#2119, 08/12 — le Worker d'ai-01 a
approuvé sa propre PR sous `jsboige` (00:03:54Z) puis l'a fusionnée sous `myia-ai-01` (squash
`14dd6b58`).

**APPLICATION DU SWITCH (vigilance MAXIMALE)** :

**Conditions d'application strictes** (TOUTES doivent être vraies) :
- ✅ PR créée par `myia-ai-01` — ou par `jsboige` dans le cas miroir (vérifier `gh pr view N --json author`)
- ✅ CI entièrement verte (vérifier `gh pr checks N`) — la protection de `main` n'impose aucun check : cette condition est le seul verrou
- ✅ PR ne contient PAS de label `critical`, `security`, ni `harness-change` hors du mandat user du 23/12/2026 (la commande, § « Présentation des arbitrages »)
- ✅ Diff ne contient PAS de secrets, credentials, .env, API keys (audit `gh pr diff N | grep -iE "(api.?key|token|secret|password|BEGIN.*PRIVATE)"`)
- ✅ Diff < 200 LOC OU sk-agent code-review réalisée et acceptable
- ✅ PR n'est pas dans répertoires PROTÉGÉS (`src/services/synthesis/`, `src/services/narrative/`)

**Si UNE condition échoue → STOP, demander user.**

**Workflow technique** :
```bash
# 1. Audit no-complaisance
gh pr view N --repo OWNER/REPO --json author,labels,baseRefName,headRefName,statusCheckRollup
gh pr diff N --repo OWNER/REPO  # lire ENTIÈREMENT, pas juste skim

# 2. Si > 50 LOC de code : review sk-agent (paliers : pr-review-policy.md § « sk-agent Code Review »)
review_pr(repo: "OWNER/REPO", pr_number: N, tier: 1)

# 3. Ecrire le corps de la review dans un fichier ($TEMP/review-N.md), jamais en --body inline :
#    CI (X/X pass), verdict APPROVE, verifications no-complaisance (items concrets, resume de
#    l'audit du diff), et pourquoi une autre identite approuve (auteur = identite du coordinateur).

# 4 et 5, voie normale depuis le 01/01/2027 (#6071) : un seul script, sans clavier. Il lit la tete, les
#    checks, les labels, les issues fermees et les chemins sous plafond, approuve sous l'identite qui n'est
#    pas l'auteur, relit l'approbation, fusionne la tete epinglee et garde le titre et la ligne Lane:.
#    Un controle illisible est un refus. Codes 2 a 10 et interrupteurs : en-tete du script.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/github/pr-review-and-merge.ps1 -PrNumber N \
  -Repo OWNER/REPO -HeadSha <SHA 40 car.> -ReviewFile "$TEMP/review-N.md" [-DryRun] < /dev/null

# --- A la main, seulement si le script est en panne (le dire sur la PR) ---
# 4. Review APPROVE sous l'identite OWNER — bascule, garde et action dans LA MEME commande (#3032)
gh auth switch --user jsboige \
  && [ "$(gh api user --jq .login)" = "jsboige" ] \
  && gh pr review N --repo OWNER/REPO --approve --body-file "$TEMP/review-N.md"

# 5. Merge sous myia-ai-01 — meme forme, sur la tete qui vient d'etre relue
gh auth switch --user myia-ai-01 \
  && [ "$(gh api user --jq .login)" = "myia-ai-01" ] \
  && gh pr merge N --repo OWNER/REPO --squash --delete-branch --match-head-commit <SHA 40 car.>
```

**Cas miroir (auteur `jsboige`)** : l'étape 4 se fait sous `myia-ai-01` (remplacer `jsboige` par `myia-ai-01` aux deux endroits de la commande) ; l'étape 5 ne change pas. Exécutée telle quelle sur une PR de `jsboige`, l'étape 4 tente une auto-approbation, que GitHub refuse.

Une bascule seule sur sa ligne, suivie de l'action sur la suivante, laisse un autre processus changer l'identité entre les deux : [`gh-identity-concurrency.md`](../reference/gh-identity-concurrency.md). Jamais deux de ces blocs en parallèle.

**Forme épinglée par processus** (#5533, équivalente) : `bash scripts/github/gh-as.sh <compte> <gh args…>`, depuis un checkout roo-extensions (`scripts/github/gh-as.ps1 -Account <compte> …` sous PowerShell), lit le jeton stocké du compte, asserte l'identité par `GET /user` et refuse sinon (exit 2 ou 3, rien n'est exécuté), sans réécrire le compte actif du siège pour les autres lanes :
```bash
bash scripts/github/gh-as.sh jsboige pr review N --repo OWNER/REPO --approve --body-file "$TEMP/review-N.md"
bash scripts/github/gh-as.sh myia-ai-01 pr merge N --repo OWNER/REPO --squash --delete-branch --match-head-commit <SHA 40 car.>
```

**RED FLAGS (STOP immédiat)** :
- 🔴 Présence de strings type `sk-`, `ghp_`, `gho_`, `Bearer `, `BEGIN RSA PRIVATE` dans le diff
- 🔴 Modification de `.github/CODEOWNERS`, `.github/workflows/`, branch protection scripts
- 🔴 Modification de `.claude/rules/security.md`, `.claude/rules/no-deletion-without-proof.md`
- 🔴 Suppression de fichiers exportés sans preuve de remplacement

**Audit trail OBLIGATOIRE** :
- Quoi noter, et où : la commande, dernier paragraphe de § « Self-Authored PR Merge Protocol »

**Plafond de fusions : retiré** (user, 23/12/2026 : « Plus de plafond de merges, cette règle est absurde, CoursIA fusionne 100+ PRs par jour et c'est le dépôt le plus sain »). Il n'y a plus de compte par heure ni par jour. Ce qui garde une fusion : la review approbatrice, la CI verte, la tête relue (`--match-head-commit`) et les RED FLAGS ci-dessus.

## Consolidation documentaire (mot pour mot)

**Quand :** Si drift détecté (trop de rapports épars non consolidés)

**Méthode :**
1. Vérifier git log pour identifier les rapports obsolètes (> 2 mois)
2. Pour chaque rapport : son information est-elle dans une doc pérenne (`docs/roosync/ARCHITECTURE_ROOSYNC.md`, `docs/roosync/GUIDE-TECHNIQUE-v2.3.md`, `docs/harness/reference/`) ? Sinon, **fusionner d'abord**, en citant les lignes de destination comme preuve
3. Retirer le rapport du dépôt **seulement après** cette preuve (`.claude/rules/no-deletion-without-proof.md` ; l'historique git le conserve)
4. Mettre à jour `docs/harness/reference/INDEX.md`, commit avec message clair

**Ne pas retirer :** un rapport de moins d'une semaine (attendre la consolidation) ; un rapport qui porte une information unique non consolidée.
