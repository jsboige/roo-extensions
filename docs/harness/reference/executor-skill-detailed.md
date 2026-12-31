# Executeur — corps detaille du skill (deport de #5627)

**Fichier qui fait foi :** [`.claude/skills/executor/SKILL.md`](../../../.claude/skills/executor/SKILL.md) — ce document est l'archive du corps 3.10.6 (avant l'amincissement #5627) et ne suit plus ses mises a jour.

**Source :** corps verbatim du skill `executor` en version **3.10.6** (avant l'amincissement #5627),
deporte depuis `.claude/skills/executor/SKILL.md` pour ramener le chargement du skill sous le
plafond d'attachement de 20 000 caracteres que le harnais applique a la re-attachement apres
compaction (mesure #5627 : 20 369 o attaches pour 37 733 o sur disque ; #5520 fixed-mass).
Les liens markdown relatifs sont re-ancres sur ce dossier ; rien d'autre n'a change.

**Skill aminci (source operatoire) :** [`../../../.claude/skills/executor/SKILL.md`](../../../.claude/skills/executor/SKILL.md)

**Ancienne commande, mot pour mot :** [`executor-command-legacy.md`](executor-command-legacy.md) — l'archive
de la commande `/executor` avant qu'elle ne devienne un simple pointeur (#5627, 31/12/2026). Ce
document et celui-la sont deux archives : le **skill** est le porteur unique du contrat.

**Regle de la passe** (precedent #5039) : on retire du skill le recit, les mesures datees, les
attributions et les rationaux ; jamais un imperatif. Le skill garde la commande, la regle et le
pointeur ; ce document garde tout le contexte.

**Quand le lire :** avant de modifier le skill, avant d'appliquer un signal du pre-vol dont le
skill ne donne que le nom, ou quand une tache touche le picker 3 urnes, le catalogue idle I1-I8,
la cadence de wakeup ou la postcondition Git de fin de cycle.

---

## Corps 3.10.6 — archive verbatim

# Skill: Executor - Session d'Execution RooSync

**Version:** 3.10.6 (Phase 1 : `--limit 100` plafonne la liste — lire le total `search/issues` et les pages REST au-delà, roo-extensions#5568)
**Precedent:** 3.10.5 (aperçu `-DryRun` du pré-vol : lecture seule avant un worktree sale, friction po-2023 18/12, roo-extensions#5504)
**Cree:** 2026-03-28
**MAJ:** 2026-12-20 — historique : la cadence du coordinateur dans [`coordinator-cadence-history.md`](coordinator-cadence-history.md) ; le reste dans `git log -- .claude/skills/executor/SKILL.md`
**Usage:** `/executor`
**Methodologie:** SDDD triple grounding (voir `docs/harness/reference/sddd-conversational-grounding.md`)

---

## Objectif

Executer une session de travail autonome sur les machines executantes : toutes celles de `.claude/configs/fleet-manifest.json` sauf le coordinateur `myia-ai-01` (la liste n'est pas recopiee ici — une copie derive).

**Canal de coordination PRINCIPAL :** Dashboard workspace (`roosync_dashboard`).
**Choix du canal :** échelle user des 6 niveaux (Q20, 04/11) — [`user-channel-doctrine.md`](user-channel-doctrine.md).
**Pas de fichier d'etat local.** La progression est rapportee via le dashboard workspace, pas via un fichier local.

---

## Workflow

### Phase 0 : Pre-flight Check

**Verifier les outils critiques AVANT toute autre action :**

1. MCP roo-state-manager disponible (compte d'outils attendu : `.claude/rules/tool-availability.md`) → Si absent, STOP & REPAIR
2. **[INBOX-GATE] Lecture inbox obligatoire en première action effective** (#3554) :
   - Appeler `roosync_messages(action:"inbox", status:"unread")` **avant toute commande shell, synchronisation git ou parallélisation**.
   - Traiter les HIGH/URGENT adressés à cette machine, puis appeler `roosync_messages(action:"mark_read", message_id:"<id>")` pour chacun effectivement traité.
   - Ne pas scanner `messages/inbox` directement : l'énumération DriveFS peut prendre plusieurs minutes à froid. Le MCP préserve le backend fichier/PG et constitue la source de vérité.
   - Si l'appel inbox échoue, appliquer STOP & REPAIR ; ne pas poursuivre le cycle en prétendant l'inbox vide.
3. **Pré-vol transactionnel obligatoire** (#2822/#3489, incident po-2025 08/09) :
   - Exécuter **une seule commande**, sans séparer le pull du build :
     `powershell.exe -ExecutionPolicy Bypass -File scripts/claude/executor-preflight.ps1`
   - Le script enchaîne `fetch` → `pull origin main` → `submodule update --init mcps/internal` → vérification identité/gitlink → contrôle du `.env` vivant du RSM → `ensure-build-fresh.ps1 -RequireFresh` dans un **nouveau processus** qui charge la version fraîchement tirée.
   - **Worktree sale ou doute sur ce que le pull va toucher** : ajouter `-DryRun` (aperçu lecture seule, aucune écriture : ni `pull`, ni checkout du sous-module, ni build, ni sonde). Il lit le `main` **distant** (`ls-remote`) et rend l'état du parent et de `mcps/internal` (entrées suivies / non suivies / ignorées), ce que le pull apporterait, le gitlink que ce `main` déclare pour `mcps/internal` (pas celui de HEAD), les fichiers non suivis ou modifiés que le checkout refuserait, les fichiers ignorés qu'il remplacerait sans s'arrêter, et la présence du helper. Exit `0` = aperçu complet sans collision ; exit `1` = une précondition arrêterait le vrai run, **ou** l'aperçu ne peut pas trancher (distant illisible, cible pas encore fetchée, commit du sous-module absent localement, commit locaux qu'aucune réf ne contient, toute lecture git en échec — index illisible p. ex. : un état inconnu n'est jamais lu comme vide) — le remède est écrit sur la ligne. Les mêmes préconditions s'appliquent (branche `main` exigée, disque contrôlé).
   - Exit `0` = parent, submodule et build prêts. Exit `1` = pré-vol bloqué (ligne `[executor-preflight][BLOCKED]` : fraîcheur non garantie, ou `[ENV-MISSING]` ci-dessous) : **STOP & REPAIR**, aucune autre phase. Exit `10` = des hôtes RSM vivants précèdent le build frais sur disque (rebuild courant ou dette persistante) : **STOP et restart VS Code immédiatement** ; le cycle ne reprend qu'après le restart, où le même pré-vol doit rendre `0`.
   - **`[ENV-MISSING]` sur exit `1`** (#5218) : le `.env` vivant du RSM (`mcps/internal/servers/roo-state-manager/.env`) est absent ou vide — tout hôte RSM démarré depuis n'a plus de configuration, les hôtes déjà lancés gardent la leur, la session a donc l'air saine. **STOP & REPAIR** : escalade `[DEGRADED]` (règle `degraded-escalation`), `scripts/mcp/restore-mcp-env.ps1` (sauvegarde locale hors-git) ou re-propagation des secrets, puis relancer le pré-vol ; `[REPAIRED]` avec `scope:` quand il rend `0`. Pas de restauration automatique : une sauvegarde réinstalle les valeurs et identifiants qu'elle contient.
   - **Interdit** : exécuter le pull et le helper comme deux étapes indépendantes. C'est ce qui a permis au cycle po-2025 de tirer #3525, poursuivre sans build, puis gaspiller le reboot suivant sur l'ancien binaire.
   - **Deploy-lag nudge (#2591)** : si le pré-vol rend `10`, fusionner au rapport `[INFO]` le gitlink activé ; build frais sur disque ≠ hôte MCP qui le sert en mémoire.
   - **Escalade après N=3 formes absorbantes (#3605, spec user 13/09)** : sur exit `10`, le pré-vol émet une de trois banderoles. `[RESTART-REQUIRED]` (répétitions 1-2) : poster **UN** `[ASK]` user (restart full-quit VS Code) et stopper le cycle. `[ESCALATE]` (3ᵉ répétition de la forme absorbante — hôtes vivants précèdent un build que CE run n'a **pas** rebuildé) : poster **UN seul** `[ASK]`, puis stop — ni kill, ni retry automatique. `[SHORT-CYCLE]` (escalade déjà émise) : rapport **1 ligne** — pas de collecte Phase 1, pas de nouveau `[ASK]`. Dès que le pré-vol rend `0` (signature disparue), les cycles reprennent normalement.
   - **Relay `[OAUTH-EXPIRED]` (#3169 option b)** : un exit `0` peut porter le WARN non bloquant `[executor-preflight][OAUTH-EXPIRED]` (vraies erreurs API OAuth-expired dans les 48h — le discriminateur `isApiErrorMessage` exclut les citations). Le relayer sur le dashboard workspace avec le tag `WARN` (compteur + sessions touchées) : le tueur de cadence silencieux n'est visible qu'une fois relayé. Le cycle continue normalement — jamais de STOP sur ce signal.
   - **Relay `[LOGIN-EXPIRY]` (#5484)** : à chaque pré-vol, `Get-ClaudeLoginExpiry` (`scripts/common/claude-login-expiry.ps1`) lit **un seul champ**, `claudeAiOauth.refreshTokenExpiresAt` de `~/.claude/.credentials.json`, et le rend sous forme de date avec les jours restants (`[LOGIN-DATE]`). Sous 7 jours, déjà dépassée, ou fichier illisible : WARN non bloquant `[LOGIN-EXPIRY]`, à relayer sur le dashboard workspace (date + jours restants) pour que le user lance `/login` avant l'arrêt — la lane ne signe jamais à la place du user. Un siège sans le champ (connexion par clé) imprime « no login date on this seat », jamais « fine ». La sonde de traces reconnaît en plus le message des arrêts du 14/12 et du 17/12 (`this login reached its time limit and cannot be renewed`), avec le même discriminateur `isApiErrorMessage` que #3169. Le cycle continue dans tous les cas.
   - **Relay `[DENY-FALLBACK]` (#4340)** : un exit `0` peut aussi porter le WARN non bloquant `[executor-preflight][DENY-FALLBACK]` (sonde handshake : un outil deny n'a pas de repli répondant sur ce siège). Le relayer sur le dashboard workspace avec le tag `WARN` + une entrée registre `[ASK]` — sauf décision user consignée pour ce siège (#5365 : le WARN le dit, la sonde rend `[DECIDED]`) : relayer le `WARN` seul, sans `[ASK]` ni entrée registre, la question est déjà répondue. Dans les deux cas la capacité touchée (édition notebook si `NotebookEdit` deny) est **BLOQUÉE** — jamais de workaround (bytesplice JSON, `NotebookEdit`). Le provisioning du repli est une décision par workspace (arbitrage user 24/10) ; le cycle continue.
   - **Relay `[MANIFEST-DRIFT]` (#4336)** : un exit `0` peut aussi porter le WARN non bloquant `[executor-preflight][MANIFEST-DRIFT]` (config MCP vivante ≠ manifeste déclaré `.claude/configs/fleet-manifest.json`). Le relayer sur le dashboard workspace avec le tag `WARN` : un `required` absent ou désactivé pour ce workspace = le siège ne peut pas faire son travail. Réparer la config, ou consigner une override explicite dans le manifeste — jamais de contournement, et jamais réactiver un serveur à l'aveugle (l'emplacement 3 est indexé par le chemin du workspace, #4195). Non bloquant, le cycle continue.
   - **Relay `[RULES-DEPLOY]` (#2368 volet 2)** : un exit `0` peut aussi porter le WARN non bloquant `[executor-preflight][RULES-DEPLOY]` (`scripts/diagnostic/check-global-rules.py` : une règle de `.claude/configs/rules/` est absente, périmée ou dupliquée sur ce siège). Le relayer sur le dashboard workspace avec le tag `WARN`, puis déployer : `powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules`. Depuis le 09/11 les règles n'ont **plus de copie projet** : un siège non déployé les perd en silence — la sonde est ce qui rend le trou visible. Non bloquant, le cycle continue.
4. **Win-cli timeout guard** (anti-régression #2333) :
   - `powershell.exe -ExecutionPolicy Bypass -File scripts/infra/harmonize-win-cli-timeouts.ps1`
   - Script idempotent vérifie les 2 niveaux (interne `~/.win-cli-mcp/config.json` + transport `mcp_settings.json`)
   - Ajouter `-Fix` pour corriger automatiquement si `commandTimeout < 600`
   - Poster `[WARN]` sur dashboard si corrections appliquées
6. **Cron re-arm verification — PROVIDER-AWARE** (#2539 ; deux passes par jour, mandat user 2026-12-24 — 5h depuis le 2026-12-15, 4h depuis les 2026-08-15/17 ; **arbitrage user 2026-08-18 : cron INTERACTIF primaire, schtask executor-cron interdite**) :
   - `CronList` — vérifier qu'un job récurrent pour `/executor` existe à la cadence **de VOTRE provider** :
     - **Exécuteurs roo-extensions** : l'expression du poste, table unique de `.claude/skills/executor/SKILL.md` § « Wakeup Cycle Cadence » — deux passes par jour (mandat user 2026-12-24 : la production doit tenir dans les abonnements ; l'AUTO-STOP cap #2185 gère les cycles IDLE, pas de timer adaptatif)
     - **ai-01 (Anthropic, coordinateur)** : cadence et ligne `CronCreate` = **source unique** dans `.claude/commands/coordinate.md` § « Wakeup Cycle Cadence » — jamais recopiées ici (une copie périmée restaure silencieusement l'ancienne cadence). Le coord tire à `:23`, les exécuteurs à `:11` ou `:41` : la minute distincte protège d'un tir groupé sur l'API, **ne pas « corriger » `:23`**.
   - **Le cron doit vivre dans la session INTERACTIVE** (arbitrage user 2026-08-18, revert #3141, relay web1 c.283 : « je préfère un cron avec lequel je peux interagir quand je passe sur la machine… j'ai besoin de trouver la dernière conversation interactive dans VS Code quand je débarque sur la machine »). Les cycles atterrissent dans LA conversation que l'utilisateur rouvre — jamais dans des sessions headless séparées. Le trade-off « pas de cycles si VS Code fermé » est accepté par le user.
   - **Schtask résiduelle à SUPPRIMER — mais ARMER D'ABORD, RETIRER ENSUITE** (le rollout #3141/#3161 est rendu interdit par l'arbitrage). Une schtask executor-cron spawn des sessions headless invisibles/indépendantes de la conversation interactive, donc elle doit partir. **L'ordre n'est pas cosmétique** :
     1. `CronCreate(...)` — armer le cron interactif ;
     2. `CronList` — **vérifier que le job existe réellement** ;
     3. seulement alors `Unregister-ScheduledTask -TaskName "Claude-Executor-Cron" -Confirm:$false`.

     **Si `CronCreate` est indisponible ou échoue → retirer la schtask QUAND MÊME**, et poster `[INFO] cadence absente` pour que le trou soit visible. **Zéro cadence est l'état accepté par le user ; une cadence headless est celle qu'il a interdite** — entre les deux, l'arbitrage a déjà tranché. Ne jamais garder `Claude-Executor-Cron` en vie au motif qu'elle vaudrait mieux que rien.

     *Pourquoi cet ordre (2026-08-19)* : la version précédente disait « Unregister **PUIS** `CronCreate` ». En session **interactive**, un `CronCreate` qui échoue après le retrait laisse la machine sans la cadence interactive qu'elle pouvait avoir — perte évitable, et silencieuse. L'inversion supprime ce cas. En session headless, `CronCreate` n'est pas exposé (constat po-2026 le 19/08) et un cron session-only mourrait de toute façon à l'exit : la machine retire sa schtask et reste sans cadence — **c'est conforme à l'arbitrage, pas un incident**.

     La précondition qui compte n'est pas « suis-je interactive ? » mais **« le cron est-il armé et vérifié ? »**. La garde protège la cadence *atteignable* ; elle ne protège jamais la schtask, dont le retrait est inconditionnel.
   - Si absent à VOTRE cadence → réarmer. **Vérifier la bonne cadence** (la ligne du poste ; `41 6,16`, commun à tous du 24 au 28/12, est périmé) — un re-arm `*/2` à `*/5` résiduel = cadence superseded.
   - **Cleanup stale job (anti-double-fire)** : si un job `/executor` existe à la MAUVAISE cadence (ex: `*/5` résiduel de l'ère 5h, ou `*/4` de l'ère 4h), `CronDelete`-le **AVANT** de `CronCreate` le bon — sinon les deux tirent. `CronList` pour lister les IDs, `CronDelete <id>` sur le stale.
   - Session-only, auto-expire 7j — doit être vérifié/réarmé à chaque session
   - Poster `[INFO]` si réarmé ou schtask retirée (pour traçabilité)
7. **Garde mandats-résultat (outcome mandates — escalade user 16/10, po-2025)** :
   - Un **mandat-résultat** = un RÉSULTAT mesurable confié à la lane (« Mistral Vibe tire ~10 €/j »), pas une tâche. Il vit dans `memory/outcome-mandates.md` de la mémoire per-machine de la lane (indexé dans MEMORY.md) : une entrée par mandat avec **métrique, instrument de mesure, seuil vert, escalade**. Optionnel — une lane sans mandat ne change rien à son cycle.
   - **À CHAQUE cycle** : si le fichier existe, mesurer chaque mandat **avant la sélection de tâche** (Phase 2).
   - Si un mandat est **dégradé** : (1) le cycle se **repriorise sur le mandat avant tout dispatch** ; (2) escalade dashboard à **chaque cycle** tant que dégradé — pas une fois ; (3) fermeture **uniquement sur métrique verte ou stand-down user explicite** — **une réponse d'ASK n'est JAMAIS une fermeture de mandat**.
   - **Incident fondateur (po-2025, 2 mois, 5+ interventions user, dizaines de relances)** : famine Mistral Vibe — régime convenu ~10 €/j, réalité 0,5 €/j puis 0 €/j pendant des jours ; détectée à CHAQUE reprise par le USER, jamais par la lane, parce qu'aucune tâche n'échouait : le harnais traitait des tâches, pas le résultat confié. La garde renverse la charge — c'est la métrique du mandat qui ouvre le cycle, pas le dispatch reçu.

Si un outil critique manque : signaler via dashboard workspace `[CRITICAL]` et STOP.

**Reference :** `.claude/rules/tool-availability.md`

---

### Phase 1 : Collecte + Grounding SDDD (5 min max)

Executer en parallele quand possible :

1. **RooSync inbox (OBLIGATOIRE, EN PREMIER)** : `roosync_messages(action: "inbox", status: "unread")`
2. **Dashboard workspace** : `roosync_dashboard(action: "read", type: "workspace", section: "intercom", intercomLimit: 20)`
3. **GitHub Issues ouvertes** : lire le **total**, puis la liste, et **comparer les deux** :
   `gh api -X GET search/issues -f q="repo:jsboige/roo-extensions is:issue is:open" --jq .total_count` puis `gh issue list --repo jsboige/roo-extensions --state open --limit 100 --json number,title,labels`
   - **PIEGE `--limit` (bug #2509, #5568)** : `gh issue list --limit 15` retourne les **15 issues les PLUS RECENTES**, PAS un echantillon representatif. Si les 15 dernieres sont toutes `needs-approval`/meta, l'agent conclut faussement « pool draine, 0 tache » alors que des dizaines d'issues actionnables existent plus bas dans la liste. **TOUJOURS `--limit 100` — c'est un PLANCHER, pas le backlog** : `--limit 100` ne rend jamais plus de 100 items, or le backlog ouvert a depasse ce plafond (194 le 20/12, #5568 ; 16 actionnables invisibles au-dela des 100). **Nombre rendu < total lu ⇒ liste tronquee** (en pratique : nombre rendu == 100, le plafond) : lire les pages REST suivantes `gh api "repos/jsboige/roo-extensions/issues?state=open&per_page=100&page=N"` (ecarter les items portant `pull_request` ; champs REST `updated_at`, `assignees`) ou passer par le picker 3 urnes (REST pagine). **Nombre rendu == total lu ⇒ liste complete** — rien a lire au-dela. Ne jamais rapporter le nombre rendu comme « issues ouvertes ».
   - **Filtrage actionnable (cote agent, apres recuperation)** : ne retenir que les issues portant un label actionnable — `approved`, `bug`, `investigation` — et **exclure** `needs-approval`, `deferred`, `blocked-on-gate`, `epic`, `frozen` (gel par decision, #3381). Compter ce sous-ensemble filtre, pas la liste brute.
   - **Conclusion « pool draine » INTERDITE** sans avoir verifie le backlog filtre complet (priorites Phase 2 ci-dessous). Un cycle IDLE ne se justifie que si le sous-ensemble actionnable est reellement vide.
4. **PRs ouvertes (ANTI-DOUBLE-CLAIM)** : les DEUX depots (#3407) — `gh pr list --state open --limit 50 --json number,title,headRefName --repo jsboige/roo-extensions` puis idem `--repo jsboige/jsboige-mcp-servers`
5. **Git state** : `git log --oneline -5`
6. **Canal agrege (case 19, #3833)** : si `~/.roo-state-manager/fleet-view/last-check.json` existe, lire son `verdict` (et `readers.*.error`). `attention` → relayer au dashboard `[WARN]` avec les sieges/machines nommes ; `instrument` → `[WARN]` aussi (rien n'a ete mesure). Producteur : `scripts/diagnostic/run-fleet-view-check.py`, tache planifiee `roo-fleet-view-check`. Fichier absent = tache non installee sur ce siege : le dire, ne rien conclure.
7. **Canal e2e PostgreSQL (#5274)** : si `~/.roo-state-manager/pg-e2e/last-run.json` existe, lire `verdict`/`exit`/`started_at`. `red` (exit 1) = au moins un test a ECHOUE sur un vrai PG : relayer `[WARN]` avec les titres d'assertions en echec (record `vitest.failures`) ; `instrument` (exit 2) = rien n'a ete mesure : `[WARN]` aussi ; `reporting` (exit 3) = verdict vert mais post non parti : une ligne `[INFO]`. Un record vieux de plus de 48 h = la tache quotidienne n'a pas tire : le dire, ne rien conclure. Fichier absent = tache non installee sur ce siege : le dire. Producteur : `scripts/scheduling/run-pg-e2e-check.py`, tache planifiee `roo-pg-e2e-check` (installateur `install-pg-e2e-check-schtask.ps1`). **Le producteur poste deja sa propre ligne** `[PG-E2E #5274]` sur le dashboard : la relecture sert a ne pas laisser un rouge sans suite, pas a re-poster un doublon quotidien.

**Resume concis (10 lignes max) :**
```
Machine: {name} | Git: {hash} | MCPs: {OK/KO}
RooSync: {Y non-lus} | Dashboard: {X messages recents}
Issues ouvertes: {Z} | PRs ouvertes: {P} ({branches})
Taches assignees: {liste courte}
```

---

### Phase 2 : Selection de Tache (automatique)

**Algorithme par priorite decroissante :**

1. Instructions directes RooSync du coordinateur
2. Issue GitHub avec Machine={MA_MACHINE} dans Project #67
3. Issue GitHub avec Machine=Any non reclamee
4. Issue GitHub avec TODO detaille sans Machine assignee
5. Bug ouvert reproductible
6. Issue "In Progress" sans activite recente
7. **Catalogue idle tasks** (voir ci-dessous — #1417)
8. **PR review (fallback #1713)** : Lancer `/pr-review` pour reviser les PRs ouvertes en attente

**ANTI-DOUBLE-CLAIM (OBLIGATOIRE avant chaque tache) :**

Avant de travailler sur une issue, verifier qu'aucune PR ouverte ne la couvre deja :

```bash
# Les DEUX depots — une PR submodule vit dans jsboige/jsboige-mcp-servers,
# invisible au check single-repo (trou #3407 : #1091 ouverte 26 h, non vue).
# Frontiere de mot sur le numero : --search GitHub est flou (mesure 05/09 :
# "#34" ramene des PRs sans rapport) et "#109" matche "#1091" sans elle.
for R in jsboige/roo-extensions jsboige/jsboige-mcp-servers; do
  gh pr list --repo "$R" --state open --json number,author,title \
    --jq '.[] | select(.title | test("#<issue-number>([^0-9]|$)"))'
done
```

Si une PR existe deja (dans l'un des deux) → **SKIP l'issue** + rapporter `[INFO] Issue #X deja couverte par PR #Y, skip`.

Cross-checker aussi avec les branches wt/ actives : si une branche `wt/*-{issue-keyword}` existe avec une PR ouverte, ne pas dupliquer.

**Si AUCUNE tache disponible (priorites 1-6)** : Executer les idle tasks ci-dessous puis fallback PR review.

> **Garde-fou anti-faux-drain (#2509)** : avant de declarer « aucune tache disponible », confirmer que le **backlog filtre complet** (total `search/issues` lu et toutes les pages couvertes — pages REST au-dela de `--limit 100` ou picker 3 urnes — + labels actionnables, Phase 1 etape 3) a bien ete examine — pas seulement les 15 issues les plus recentes. Les priorites 3-5 (Machine=Any, TODO detaille, bug reproductible) sont quasi toujours servies par ce backlog. Passer aux idle tasks UNIQUEMENT si ce sous-ensemble est genuinement vide.

#### Picker 3 urnes — option avancee (#3675, ADR 016 ; rework #4103)

Pour les cycles ou le pool est suspecte etire (notamment en executeur isole sans coordinateur frais), preferer le **picker 3 urnes** au bare `gh issue list` :

```bash
# Liste ordonnee de K candidats distincts (defaut --top 5), graine derivee machine+creneau UTC
python scripts/scheduling/pick_idle_grain.py --dry-run --json

# Re-tirage (graine decalee, compat) si le tirage doit etre rejoue
python scripts/scheduling/pick_idle_grain.py --reroll --json
```

Le picker collecte **une fois par depot en REST** (`gh api repos/{repo}/issues`, pagine — le quota
GraphQL flotte n'est plus consomme), scanne **les 2 depots** (anti-double-claim #3407), repartit dans
3 urnes ponderees (`grain` 7 / `umbrella` 2 / `delivered` 1), et rend une **liste ordonnee de K
candidats tires sans remise** (`--top K`, defaut 5) : **parcours la liste jusqu'au premier candidat
sans claim** — libelle rendu : `AUCUN CLAIM (activite non mesuree)`. Le tirage lit les claims, jamais
le dashboard : « sans claim » ne dit rien de l'occupation reelle du grain (#23500). Un candidat
portant un claim etranger actif (ADR 017, peremption 24 h), une etiquette de lane `myia-*` autre que
la tienne, ou **une issue deja portee par une PR ouverte** est ecarte, avec la raison rendue dans la
sortie. Cette derniere exclusion (decision ai-01 du 25/10) lit le **titre** de la
PR et ses **references de fermeture** de corps (`Closes/Fixes/Resolves #N`) — pas une mention nue :
mesure du jour, la forme large ecartait #3962 et #2428 que le bump #4353 cite sans les livrer. Tous
les K pris → elargissement au pool entier ; rien de libre → verdict `ALL_CLAIMED` (exit 0, ni
IDLE_REAL ni ERROR).
Verdict `NO_DRAWABLE_URN` (exit 0) : `--weights` a mis a zero TOUTES les urnes restantes — le pool
n'est ni vide ni sature de claims, il n'est pas tirable ; la sortie JSON rend `zero_weight_urns`
(les urnes a poids nul). Sans ce verdict, une lane lirait « tout est pris » a tort.
`IDLE-REAL` reste declenche UNIQUEMENT si toutes les urnes sont vides ; la sortie `--json` rend
`machine`, `seed`, `slot` (tracabilite du tirage) et `unlabelled_open` (issues prenables sans
etiquette d'urne — le trou visible pour le coordinateur). **Fail-closed :** toute panne gh (exit
non-nul, timeout, JSON invalide — collecte OU verification de claim) rend un verdict `ERROR` avec
**exit 2** — un instrument muet ne declare jamais le pool vide, ni un claim illisible un grain libre ;
reparer gh puis relancer. Toujours pas de filtre machine par flag (ADR 016) : les exclusions lisent
des donnees qui existent (claims, etiquettes), la machine vient de `COMPUTERNAME`. Le pre-claim
`check_issue_claim.py NNN --claim` avant edition reste LA barriere — le picker ne la remplace pas.
Chaque candidat de la sortie porte son champ `repo` : relire le corps avec `gh issue view NNN --repo
<candidate.repo>` — un meme numero existe dans les deux depots avec des corps differents (18/10 :
#92 servi OPEN cote mcp-servers, lu avec le corps ferme « Safari » cote roo-extensions).
**Detail et rationale :** ADR 016.

#### Catalogue Idle Tasks (#1417)

Quand aucune issue GitHub n'est assignable, executer ces taches productives dans l'ordre :

| # | Tâche | Type | Description | Contraintes |
|---|-------|------|-------------|-------------|
| I1 | Worktree/Branch cleanup | ACTIF | Detecter branches `wt/` orphelines >48h (PR merged/closed), nettoyer worktrees | `git worktree list` + `gh pr list` |
| I2 | Submodule drift check | READ-ONLY | Verifier `mcps/internal` vs dernier commit merged upstream. Signaler si >1 commit behind | Rapport dashboard `[WARN]` si drift |
| I3 | Heartbeat health patrol | READ-ONLY | `roosync_inventory(type: "machines")` (presence dashboard, inventory ≥ v4.2.0) — relever les machines dans `unknownMachines` (aucune activite dashboard < 8 h ; absence de signal, pas panne confirmee) | Signaler silencieuses `[WARN]` |
| I4 | Config drift patrol | READ-ONLY | `roosync_compare_config()` entre machines, signaler divergences MCP/modes | Claude only |
| I5 | Doc freshness check | READ-ONLY | Verifier TOUTE la doc — `docs/`, `.claude/rules/`, `.claude/skills/`, `.roo/`, `roo-config/` — chemins references existent encore | Poster `[FRICTION]` si cassé |
| I6 | TODO/FIXME audit | READ-ONLY | Scanner `TODO`, `FIXME`, `HACK` dans le code. Recouper avec issues existantes | Creer issue pour non-trackés |
| I7 | Memory freshness audit | READ-ONLY | Verifier entrées MEMORY.md >30j sans MAJ | Signaler potentiellement obsoletes |
| I8 | Stale build artifacts | ACTIF | Scanner `build/` pour .js/.d.ts sans .ts source | Sous submodule seulement |

**Regle :** Max 2 idle tasks par cycle. Poster resultat sur dashboard (`[DONE]` ou `[INFO]`). Issue staleness patrol INTERDIT sans arbitrage utilisateur (priorite 6 couvre si issue genuinely stale). Fermeture d'issue INTERDITE sans arbitrage utilisateur (voir `.claude/rules/issue-closure.md`).

#### Test de fin de cycle — verifier AVANT de basculer en idle (#3675, ADR 016)

Le vocabulaire d'idle (« backlog draine », « idle honnete ») peut etre contournable par label.
Avant de basculer sur le catalogue I1-I8, executer le **test de fin de cycle** base sur le RESULTAT :

```bash
python scripts/scheduling/test_cycle_end.py --since-hours 24 --json
```

- **PASS + backlog_grain=0** : urne grain REELLEMENT vide (0 issue approved/bug/investigation), I1-I8 legitimes.
- **PASS + prs_delivered_fleet>0** : au moins une PR livree par la flotte dans la fenetre, grain transforme.
- **FAIL** (exit 1) : backlog grain >0 MAIS 0 livraison. **Echec de methode** — reprendre Phase 2 (relire
  le picker, prendre un grain reel), NE PAS basculer en I1-I8.
- **ERROR** (exit 2) : panne instrument gh (fail-closed). Aucun verdict de fond — reparer gh puis relancer.

**Portee FLOTTE assumee :** les PRs comptees sont celles de toute la flotte (l'auteur gh est un
compte partage, le champ Machine vit dans le Project #67). La conformite de TA lane passe par la
discipline `[CLAIMED]`/`[DONE]` dashboard, pas par cet instrument. En cas de divergence avec le
picker, c'est ce test qui fait foi.

Ce test remplace le controle par vocabulaire par un controle par sortie. Il ne supprime pas le cap IDLE 3
(#2185), il le double d'un garde-fou resultat.

**Qui / Type / Contraintes (legende #1417) :** ce catalogue est le **versant Claude** (ce skill `executor` = agent Claude Code). Toutes les taches I1-I8 sont executables par Claude sauf restriction explicite en colonne *Contraintes* (ex. I4 = `Claude only`). Le **versant Roo** equivalent (patrouilles idle du scheduler) vit dans [`.roo/scheduler-workflow-executor.md`](../../../.roo/scheduler-workflow-executor.md) Option 2 — I2 (submodule drift) et I6 (TODO/FIXME) y sont desormais mirror. *Type* = `ACTIF` (modifie l'etat : commit/cleanup) ou `READ-ONLY` (diagnostic + rapport dashboard seulement).

---

### Phase 3 : Execution Autonome

Pour chaque tache selectionnee, executer le cycle complet :

1. **Investigation** : Lire le code, comprendre l'architecture
2. **Implementation** : Ecrire le code, tester incrementalement
3. **Validation** : `npm run build && npx vitest run` (JAMAIS `npm test`)
4. **Commit + PR** : Worktree → commit → PR (regle PR-mandatory)
5. **Rapport** : Dashboard workspace `[DONE]` + commentaire GitHub

**`always-pick-next` reste obligatoire** : si une candidate est bloquee, l'exclure avec `WAIT_FOR` + `RESUME_WHEN`, puis prendre une autre tache actionnable. Le signal de reprise declenche un reexamen ; il n'accorde aucune autorisation.

---

## Coordination

### Canal principal : Dashboard workspace

```javascript
// Rapporter progression
roosync_dashboard(action: "append", type: "workspace", tags: ["DONE", "claude-interactive"], content: "...")

// Rapporter blocage
roosync_dashboard(action: "append", type: "workspace", tags: ["BLOCKED", "claude-interactive"], content: "...")

// Signaler friction
roosync_dashboard(action: "append", type: "workspace", tags: ["FRICTION", "claude-interactive"], content: "...")

// Repondre a un [ASK]/[PROPOSAL]/[REQUEST] — notifie l'expediteur via mentions (#1956)
roosync_dashboard(action: "append", type: "workspace", tags: ["REPLY", "claude-interactive"],
  mentions: [{ messageId: "<id-du-message-original>" }],
  content: "...")

// Accuser reception sans reponse substantielle (ACK seul)
roosync_dashboard(action: "append", type: "workspace", tags: ["ACK", "claude-interactive"],
  mentions: [{ messageId: "<id-du-message-original>" }],
  content: "...")
```

**Regle mentions (#1956 niveau 1) :** Quand tu reponds a un message tagge `[ASK]`/`[PROPOSAL]`/`[REQUEST]` (ou tout message qui attend une reponse), TOUJOURS inclure `mentions: [{ messageId: "..." }]` avec l'id du message original. Cela notifie l'expediteur via RooSync qu'il a une reponse a lire — sans cela, l'expediteur n'a aucun signal et la boucle de coordination se rompt. Detail complet (`userId` vs `messageId` XOR, crossPost, dedup) : [`docs/harness/reference/intercom-v3-mentions.md`](intercom-v3-mentions.md).

### Communication Roo (meme machine)

- Dashboard workspace pour coordination
- Si MCP dashboard indisponible (GDrive offline) : INTERCOM local comme LAST RESORT (DEPRECATED)

---

## Regles Critiques

### Autonomie maximale
- **NE PAS** demander "Que dois-je faire ?"
- **`always-pick-next`** : selectionner une autre tache actionnable lorsqu'une candidate est bloquee ; ne pas retraiter cette candidate avant son `RESUME_WHEN`.
- L'utilisateur intervient pour : arbitrages, decisions irreversibles

### Ledger turn-local et observateur unique (#3647)

- Tenir un **ledger turn-local** : `candidate`, `state`, `WAIT_FOR`, `RESUME_WHEN`, `observer`, `evidence`. Aucun nouveau stockage persistant.
- Avant un sweep speculatif, solder chaque obligation en vol en `done`, `blocked` avec reprise nommee, ou `handed-off` avec destinataire.
- Reutiliser les lectures du tour ; rafraichir seulement apres mutation pertinente, acteur independant pertinent, ou frontiere de securite. La frontiere de securite est enumeree une fois, pour tous les porteurs : `docs/harness/global-rules-detail.md` § « Lectures de securite (jamais retirees) ».
- Une condition asynchrone a **un seul observateur**. Aucun polling parallele si `Monitor`, une tache de fond ou `gh run watch -i 180` notifiera deja ; couvrir `success`, `failure`, `cancelled`, `timeout` et terminaison inattendue.
- Attribuer d'abord par `session_id`, puis machine ; distinguer `parent_session_id` et `subagent_id` quand disponibles. Machine-only ne prouve pas la cause.
- Messages : **3-5 lignes par defaut**, sauf decision, blocage ou preuve qui exige davantage.

### Tests
- `npx vitest run` (JAMAIS `npm test` — bloque en mode watch)
- Build obligatoire apres toute modification TypeScript
- Ne JAMAIS committer du code qui ne passe pas les tests

### Wakeup Cycle Cadence — PROVIDER-AWARE (#2203 ; exécuteurs à deux passes par jour — mandat user 2026-12-24 ; arbitrage user 2026-08-18 : cron INTERACTIF primaire)

**Cadence dépend du provider de la machine** (split initial 2026-07-20 : ai-01 Anthropic cher → ralentir ; executors z.ai moins chers → accélérer. **Du 2026-08-15/17 au 2026-12-15, l'utilisateur avait unifié les exécuteurs à 4h**, machine par machine — supersede le 2h-conditionnel ; **5h depuis le mandat du 2026-12-15, deux passes par jour depuis celui du 2026-12-24**). `ScheduleWakeup` est clampé à `[60, 3600]s` → ne PEUT PAS porter un cycle multi-heures.

**Arbitrage user 2026-08-18 (revert #3141)** : le cron vit dans la **session interactive** — les cycles doivent être retrouvables dans la conversation que l'utilisateur rouvre dans VS Code. La schtask `Claude-Executor-Cron` est **interdite** (sessions headless invisibles et indépendantes) ; une résiduelle du rollout #3141/#3161 se supprime puis se remplace par `CronCreate`. Relay web1 c.283 ; appliqué web1/po-2025/po-2024 le 18/08.

```
# Executors roo-extensions : une expression par poste, table unique dans .claude/skills/executor/SKILL.md
# (§ « Wakeup Cycle Cadence ») — non recopiée ici.

# ai-01 coordinateur (Anthropic) : ligne CronCreate canonique dans .claude/commands/coordinate.md
# (§ « Wakeup Cycle Cadence », source unique — non recopiée ici).
# minute 23 : hors :00/:30 et hors des :11/:41 des exécuteurs — jamais de tir groupé, même si une cadence change.
```

| Machine | Provider | Cadence | Condition |
|---------|----------|---------|-----------|
| ai-01 (coordinateur) | Anthropic | ligne canonique de `coordinate.md` | Source unique : `.claude/commands/coordinate.md` § « Wakeup Cycle Cadence » (décision user datée + verbatim) ; minute `:23` (les exécuteurs sont à `:11` ou `:41`) |
| exécuteurs roo-extensions | hub claudish | **2 passes par jour** | Mandat user 2026-12-24 (5h depuis le 2026-12-15, 4h depuis les 2026-08-15/17) ; heures étalées par poste depuis le 2026-12-28 |

- **Bar de production** : la cadence se mérite par un travail substantiel (fix/PR/review/investigation livrée), PAS par défaut. Si IDLE-storm répété → l'AUTO-STOP cap #2185 gère ; **NE PAS ajuster par timer adaptatif** (l'auto-régulation se fait via AUTO-STOP + WAKE-CLAUDE, pas via timer).
- **Historique** : 3h-uniforme 2026-07-14 → provider split 2026-07-20 (2h-conditionnel exécuteurs) → **4h unifié 2026-08-15/17** (mandates user directs aux 5 machines : po-2024 c.227 + re-confirmation 17/08, po-2023, po-2025, web1 — cron IDs visibles dans les [DONE] dashboard) → brief schtask rollout #3141/#3161 (17-18/08) → **arbitrage user 2026-08-18 : retour au CronCreate interactif**, schtask executor-cron interdite (motif : continuité conversationnelle dans VS Code). **Exécuteurs à 4h du 15/08 au 15/12, puis 5h (mandat user 2026-12-15), puis deux passes par jour (mandat user 2026-12-24, relayé par myia-po-2025:claudish : « faire ajuster les crons en fonction que tu vois »).** **Heures étalées depuis le 2026-12-28** : à `41 6,16`, les huit postes partaient ensemble vers 06:11Z (décalage du harnais compris), dans la plage 06–10Z de la semaine où GLM compte triple et DeepSeek double ; 4 719 requêtes payées à DeepSeek de 06Z à 07Z le 28/12, contre 160 à 230 par heure de 02Z à 06Z (mesure et grille de myia-po-2025:claudish, `claudish-rx-executeurs-heures-20261228T1010Z`). Deux contraintes : aucun départ entre 06Z et 10Z du lundi au vendredi, jamais deux postes à la même minute. Le premier départ (po-2023, 10:41) ne sort de la plage que grâce au décalage du harnais (+30 min, 10:11Z) ; à l'heure d'été (28/03/2027), po-2023 et po-2024 y retombent : revoir leurs deux lignes à ce moment-là. La cadence du coordinateur ai-01 a sa propre chaîne de décisions user (depuis le 03/09) : [`coordinator-cadence-history.md`](coordinator-cadence-history.md). **L'asymétrie coordinateur / exécuteurs est l'état voulu — ne pas « réaligner » l'un sur l'autre dans un sens ni dans l'autre ; la minute (`:23` coord / `:11` ou `:41` exécuteurs) sépare les tirs.**
- **Session-only**, auto-expire 7j. **Phase 0 vérifie** à chaque cycle que le cron est actif à VOTRE cadence provider et le réarme si besoin (#2539).
- **Cap 3-IDLE** (#2185) → exécuteurs : 3 cycles = un jour et demi avant AUTO-STOP.
- **Override urgent : `[WAKE-CLAUDE]`** routé `machine:workspace` (début de ligne, dashboard append). Permet réveil immédiat sans attendre le tick cadence.
- **NE PAS varier** l'intervalle selon « charge perçue » — l'auto-régulation se fait via AUTO-STOP + WAKE-CLAUDE, pas via timer adaptatif.
- **NE PAS** ajouter un `ScheduleWakeup` par-dessus — cela réintroduirait un cycle plus court superseded.

### Inactivity Cap (#2185)
- Après **3 cycles consécutifs** sans tâche exécutée (IDLE au sens : aucune investigation/implémentation/validation commencée) → **arrêter la session** (ne PAS appeler `ScheduleWakeup`)
- Poster `[IDLE] AUTO-STOP` sur le dashboard avec le nombre de cycles
- La session sera relancée par le prochain `[WAKE-CLAUDE]` du coordinateur ou à la réouverture de VS Code par l'utilisateur (plus de schtask executor-cron — arbitrage 2026-08-18)
- **Pourquoi :** Incident web1 (37.1 MB, 2417 lignes JSONL, 16+ cycles inactifs générant des messages redondants)
- Un cycle où une tâche a été ne serait-ce qu'investigée (code lu, commentaire posté) compte comme actif

### Session Hygiene — Restart Cadence (#2532)
- Une session **interactive** executor accumule ~30 KB/cycle (mesuré 10,3 MB / 7110 msgs sur 4 jours) → ralentissements MCP + risque de timeout
- **Redémarrer la session interactive** après **~25 cycles** OU dès que `conversation_browser(action: "current")` rapporte **> 5 MB**
- Workers **schedulés** (`claude -p`) = process frais par tâche → **non concernés**
- La lecture dashboard est déjà bornée `section: "intercom", intercomLimit: 20` — **ne PAS descendre sous 20** (plancher #2306). Le levier est le restart, pas `intercomLimit`

### PR obligatoire
- Tout changement de code passe par worktree → PR → review → merge
- Reference : `.claude/rules/pr-mandatory.md`

### Postcondition Git de fin de cycle (#3776)

Avant l'append `[DONE]` final de la session, executer sur le **clone principal** (pas un worktree) :

```bash
python scripts/check_clean_cycle_exit.py
```

- **`PASS`** : joindre le verdict au `[DONE]`.
- **Non-`PASS`** : traiter chaque signal avant de clore — preservation d'abord (archive + manifeste + SHA-256 hors depot), jamais de suppression sans preuve. Procedure : `docs/harness/reference/clean-cycle-exit.md`.
- **Non applicable** (session sans mutation du depot, lecture seule) : motiver un `[SKIP-CHECK]` explicite dans le `[DONE]`.
- Les worktrees de PR actifs suivent leur propre protocole (`.claude/rules/worktree-lifecycle.md`) — la postcondition ne les force pas sur `main`.

---

## Outils Utilises

- **Read/Write/Edit** : Code et fichiers
- **Bash** : Git, hostname, build, tests
- **roosync_dashboard** : Coordination cross-machine (CANAL PRINCIPAL)
- **roosync_messages** : Messages inter-machines (inbox, send, mark_read, archive)
- **conversation_browser** : Grounding conversationnel SDDD
- **gh** CLI : Issues, PRs, Project #67

---

## Invocation

```bash
# Session executor
/executor
```
