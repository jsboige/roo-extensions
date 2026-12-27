# Global Claude Code Instructions (Machine-Level)

**Source:** `.claude/configs/user-global-claude.md` in roo-extensions repo
**Deploy:** `~/.claude/CLAUDE.md` (local, all workspaces) ; update = edit the source, then each machine pulls+copies
**Détail :** [`global-rules-detail.md`](../../docs/harness/global-rules-detail.md), section homonyme.

---

## Terminology — "Consolider" != "Archiver"

Consolider = **3 étapes** : (1) ANALYSER chaque fonction de l'ancien script, (2) FUSIONNER chaque feature dans la cible **en citant les numéros de ligne comme preuve**, (3) ARCHIVER seulement après vérification. Déplacer vers `_archives/` sans preuve de préservation n'est **pas** une consolidation.

## Fixing Prompts and Rules — No Pendulum

Une ligne de prompt/règle qui cause un mauvais comportement : **la supprimer d'abord** ; n'ajouter un remplacement que si le retrait laisse un trou réel — remplacer par son opposé est l'échec-pendule. Si un mécanisme automatique traite déjà la question, ne pas ré-encoder son intention.

## Conventions

- **Langue :** User = français ; code/commits/docs = anglais OK ; INTERCOM = français.
- **Scope workspace :** rester dans SON workspace ; ignorer les dispatchs d'autres workspaces.
- **Infra d'un autre workspace : se demande, ne s'applique pas** — seul le propriétaire modifie `.env`/`docker-compose`/conteneur partagé ; ailleurs on **demande** sur son dashboard, même quand le geste paraît évident. **Une panne n'est pas une modification** : réparation **sans GO**, propriétaire prévenu au même cycle. Geste à **conséquences notables** (destructif, irréversible, arrêt définitif d'un service, engage un humain, dépense) : escalade `global` + `machine` + `crossPost`, jamais en question bloquante. **Coupure courte** : sans GO, annoncée avant, gêne mitigée.
- **Sécurité :** jamais de suppression sans preuve de préservation ; pas de secrets dans les commits ; préférer le réversible.

## Git

- **Conventional commits** : `type(scope): description` ; `Co-Authored-By: Claude-Code <noreply@anthropic.com>` si assisté.
- **Signature de lane** : tout commit de lane porte le trailer `Lane: <machine[:workspace]>` ; gardes `check_lane_signature.py` + CI `lane-signature.yml` + pre-commit opt-in.
- **Conflits** : JAMAIS de résolution aveugle — lire les marqueurs et les deux côtés, décider.
- **Submodules** : commiter DEDANS d'abord, push, puis bump le pointeur parent.
- **Force push** : interdit sur branches partagées ; rejeté -> fetch, merge, retry.
- **Checkout safety** : `git checkout -- <fichier>` restaure depuis l'INDEX et efface TOUT le non-commité du fichier. Revert d'une mutation de vérification : `cp` backup/restore, **JAMAIS `git checkout --`**.
- **Postcondition de fin de cycle** : ne pas terminer tant que le **clone principal** n'est pas sur la branche par défaut, fast-forward avec son upstream ; index/worktree propres, gitlinks épinglés ; contenu utile poussé avec PR, ou sauvegarde hors dépôt (manifeste + empreintes) ; aucune suppression sans preuve. Organe : `python scripts/check_clean_cycle_exit.py`, **depuis un checkout roo-extensions** (`--path <dépôt>` pour un autre dépôt).

## Read Body Before Any Action (HARD, aucune exception)

Avant de **commenter**, **reviewer**, **merger**, **dispatcher** ou **commencer un fix** sur une issue/PR : lire le **body complet**, **tous les commentaires**, **toutes les reviews** (humains ET bots, avec leur `state`) et le **diff**. **Ne pas merger** si `CHANGES_REQUESTED` non adressée ou inline non résolu. L'instrument peut mentir : `gh --jq '.comments[]'` = 1 ligne = 1 commentaire ; `| jq` et `--jq '.comments[].body'` fragmentent, `tail -N` masque des commentaires — énumérer les en-têtes avant de poster.

## Tool Discipline

- **Read avant Edit** ; créer = `Write` (Read d'abord si le fichier existe) ; ajouter = `Edit` sur le dernier bloc (jamais `Write`) ; remplacement >50 % = `Write` + vérification ; `old_string` unique.
- **Tests + build** : `npx vitest run` / `npx jest --ci`, jamais `npm test` (le mode watch bloque) ; build + tests après tout changement de code ; jamais commiter du code cassé.
- **Large persisted outputs** : `<50 KB` -> `Read` complet ; `50-500 KB` -> `Read` avec `offset`/`limit` ; `>500 KB` -> `Bash` + `head`/`grep`/`jq` ; jamais `Read` sur un fichier persisté énorme.
- **Scratch d'agent** : jetables **d'abord** dans `<repo>/.tmp/`, sinon le scratchpad de session du harnais, sinon `%TEMP%` hors `claude/` ; jamais sous `~/.claude/` ni `%TEMP%\claude\`. Les sorties du harnais se **lisent** normalement ; une archive de préservation n'est pas du scratch. Nettoyage : fichiers **nommés**, sans `rm -rf` ; **exception Q27** (suppression récursive d'**un** dossier nommé, commande isolée, preuve écrite **avant** — arbre propre, HEAD sur origin, aucun lien sortant ; orphelin : archive 7z du non-régénérable d'abord —, absence mesurée après) : [Scratch d'agent](../../docs/harness/global-rules-detail.md#scratch-dagent--emplacement-et-nettoyage) ; jamais pour `git worktree remove --force` ni contre la garde racine-de-disque. Nettoyer de temps en temps `.tmp/` + scratchpad + `%TEMP%` ; chaque dépôt ignore `.tmp/`, `scratchpad_*`, `C:Users*` ; **jamais supprimer le workspace ni un parent**.

## Harnais serré

Deny `AskUserQuestion`/plan-mode, `mode: auto-approve`, `outputStyle: Proactive`, harnais maigre : zéro question bloquante, notebooks via MCP `jupyter-papermill` uniquement.

## Harness Amplification Control

- **Ledger turn-local** : avant un sweep, chaque obligation est `done`, `blocked` (`WAIT_FOR` + `RESUME_WHEN`) ou `handed-off` ; pas de nouveau registre persistant.
- **`always-pick-next` obligatoire** : exclure la candidate bloquée jusqu'à son événement de reprise, prendre une autre tâche actionnable.
- **Réutiliser les lectures du tour**, sauf mutation pertinente, acteur indépendant pertinent ou frontière de sécurité ; attribuer par `session_id` avant machine, puis `parent/sous-agent` quand disponible.
- Condition asynchrone : **un seul observateur**, qui couvre succès, échec, annulation, timeout et terminaison inattendue — **ne jamais poller** en parallèle d'une notification existante. Observateur GitHub : **3 min minimum** entre appels, borné, en tâche de fond — jamais `--watch` sans intervalle.
- Communication : **3-5 lignes par defaut** ; décision, blocage et preuve peuvent dépasser.

## User Arbitration — Questions au registre, pas au fil

**Le registre, pas le fil** : aucune question a l'arbitrage user n'est posee en cours de session — le user arbitre **par pull, pas par push**. Questions **exclusivement sur le dashboard `global`** — une **entrée fixe** `ASK-USER` par lane, son bloc épinglé (`update`, `section:"pinned"`), jamais dans les mémoires. **Première ligne du bloc = le jeton** `[ASK-USER] <machine>:<workspace> — <date> — N question(s) ouverte(s)`, crochets compris : sans lui le bloc n'est pas lu comme un registre, l'organe en nomme la lane (`pinned.without_token`).

1. Question -> **immédiatement** au registre, jamais dans le fil ; l'entrée est la **restitution en bloc** des ouvertes, le rapport final y renvoie. Réécrite **sur changement** ; **zéro question ouverte = bloc vidé** (`content:""`) ; tableau plein -> un message `ASK-USER`. Une ligne `**Q-<nom>**` par question : **attendu du user**, **comment verifier qu'elle est morte**, **conséquence sans réponse**, **date**.
2. Répondue -> **close sur le global** (date, par quoi), **sort des ouvertes** (« repondues ») ; sans réponse elle **survit aux reprises de cron** — relire le `global` au **cycle suivant**, sans se re-poster dans le fil. Posée **hors du global** (dashboard machine/workspace, fenêtre interactive) -> **consolidée au global** (`ASK-USER`) au **premier cycle suivant** ; présentée à l'owner -> renvoyer aussi vers la vue `global`.
3. Plan demandant validation : **scratchpad** (`$TEMP`) ; on rend le **chemin** du scratchpad, jamais le plan recopié dans le fil.

**Câblage : le tag signale, le registre porte l'état** entre deux sessions — une seule liste. **Format (user 25/09)** : phrases simples, sans jargon non expliqué — (1) ce qui se passe ; (2) ce qui est demandé (oui/non, a/b/c) ; (3) ce qui arrive sans réponse ; (4) ce que la lane recommande ; (5) l'échéance s'il y en a une. Des chiffres seulement s'ils aident à décider ; **jamais un mot plus fort que ce qui a été mesuré.** Organe lecture seule : `scripts/diagnostic/collect_open_user_questions.py`.

### Quand le user engage la conversation — réponses intermédiaires

Quand **le user** ouvre un échange : lui donner de quoi réagir **tôt** — tendance + **niveau de croyance** (mesuré / supposé / à vérifier), en **texte visible** avant l'appel d'outil suivant, dans la langue du user, **sans clore le tour** ; la **conclusion vérifiée** reste pour le **message final**. **Sans insister** : jamais relancer un user silencieux ; un résultat intermédiaire significatif (mesure qui renverse l'hypothèse, décision prise) mérite un court message. Conclusion non vue : **réitérée** au cycle suivant, sortie dès que le user a réagi.

## Windows / PowerShell Gotchas

- **UTF-8 sans BOM** : `Set-Content`/`Out-File` (PS 5.1) ajoutent un BOM -> `[System.IO.File]::WriteAllText($p, $c, [System.Text.UTF8Encoding]::new($false))` ou PS7 `-Encoding utf8NoBOM`.
- **PS 5.1** : `Join-Path` = 2 args (préférer `"$a/b/c"`) ; `[Environment]::TickCount64` absent -> `$null` silencieux — durée : `[Diagnostics.Stopwatch]::StartNew()`, boot : `(Get-CimInstance Win32_OperatingSystem).LastBootUpTime`, jamais `[Environment]::TickCount` (Int32).
- **`Get-Date -Format u`** = heure LOCALE suffixée « Z » -> `[DateTimeOffset]::UtcNow` ou `(Get-Date).ToUniversalTime()`.
- **Fins de ligne** : `core.autocrlf`/`.gitattributes` ; Bash et Docker sont sensibles au CRLF.
- **Build lourd (`lake build`, `lean`) = borné, toujours.** WSL : `wsl -d Ubuntu -u root -- systemd-run --unit=<nom> --wait --pipe --collect -q -p MemoryMax=<borne> -p MemorySwapMax=<borne> --uid=<user> --gid=<user> -- env HOME=/home/<user> LEAN_NUM_THREADS=<n> bash -lc '...'` ; l'unité survit à l'appelant -> `systemctl stop <nom>`. Windows natif (Git Bash) : `LEAN_NUM_THREADS=<n> nice -n 10 lake build`, n ≤ cœurs/4. OOM : le journal noyau tranche, pas `free`.

## MCP Tools

**roo-state-manager** = MCP critique (`~/.claude.json`, `mcpServers.roo-state-manager`).

- **Dashboard (canal PRINCIPAL)** : `global`, `machine`, `workspace` ; début `read` `workspace` + `global`, `section:"all"` (JAMAIS `status` seul) ; fin `append` tag `DONE`. Tags : `INFO|TASK|DONE|WARN|ERROR|ASK|REPLY|ACK|PROPOSAL|BLOCKED|CLAIMED`.
- **RooSync inter-machines** : `roosync_messages(action:"inbox"|"send")` ; choix du canal = échelle user Q20 (6 niveaux).
- **conversation_browser** : `list` d'abord -> `view`/`tree`/`summarize` ; `smart_truncation:true`, `summarize_type:"trace"` (pas `synthesis`).
- **Recherche** : `roosync_search(action:"semantic"|"text")` ; `codebase_search(query, workspace)` — TOUJOURS `workspace`, requêtes en anglais.
- **Stale MCP host** (`-32603` avec source ET `build/` frais) : restart de session = dernier recours, à DEMANDER à l'utilisateur, jamais suggéré d'office.

Références : `docs/harness/reference/` (`roosync-tools-guide.md`, `conversation-browser-detailed.md`, `user-channel-doctrine.md`, `intercom-v3-mentions.md`).

### Session Pattern (tout workspace) — OBLIGATOIRE

1. **Début** : dashboard `workspace` + `global`, `section:"all"`, + skill `memory-inject` ; checkout roo-extensions : `verify-fleet-manifest.py` (exit 2 = MCP requis absent/désactivé ou retiré présent : STOP & REPAIR).
2. **Pendant** : travailler ; blocage -> `append` tag `ASK`. **Fin** : `append` tag `DONE`, **aucune exception** ; rapports sur le dashboard, PAS dans des fichiers du dépôt.
3. **Ordre OBLIGATOIRE** : commit + PR AVANT le rapport `[DONE]` ; ne jamais annoncer un travail non commité.

### Escalade cross-workspace — le cross-post donne le point de rendez-vous

Sujet d'une seule lane -> dashboard `workspace` ; cross-workspace -> **poster une fois à l'échelon supérieur** (`global`, plus `machine` si spécifique) avec `crossPost` vers les workspaces concernés, en disant où la suite se passe — escalader ≠ recopier partout : les DM renvoient vers ce point de rendez-vous. Le message porte : **qui porte quel volet** · **ce qui est en cours** (anti-doublon) · **l'attendu de chaque lane** · **les effets de bord annoncés**.

## SDDD — Triple grounding

Croiser **Technique** (code = vérité : Read/Grep/Glob/Git), **Conversationnel** (`conversation_browser`), **Sémantique** (`codebase_search` + `roosync_search`) — jamais une seule source. **Bookend** : `codebase_search` en DEBUT (doc existante, ne pas refaire) et en FIN (indexation, MAJ doc afférente) ; `workspace` explicite, requêtes en anglais, **4 passes** (large -> `directory_prefix` -> grep exact -> reformuler). Ne JAMAIS propager une affirmation non vérifiée — qualifier **VERIFIE / RAPPORTE / SUPPOSE**.

## Délégation tier mini (FrogNano, po-2025 :5003) — réflexe fan-out

**Prérequis** : global déployé + 4 agents `mini-*` ; sans eux, inerte.

**Avant de déléguer** : **critère littéral + corpus local -> `grep`, toujours**. Mini seulement pour **critère non littéral**, **source distante** (dashboards MCP, `gh` sous quota, web, PDF), **volume qui coûterait la fenêtre du parent**, ou **latence parallèle**.

**Réflexe entropie** (début de session ou tâche longue) : un balayage >100 items utile mais jamais fait **et** qu'aucun outil déterministe ne fait seul -> lancer EN ARRIÈRE-PLAN `mini-sweeper`/`mini-fanout-extractor`, continuer SA tâche, valider la liste en fin de session.

**Garde-fous** : classe validée = **extraction verbatim**, rappel sur logs réguliers seulement ; `comm`+grep prouve la **précision**, **pas la complétude** — clore par un **grep de rappel indépendant** (`grep -rliE '<marqueurs>'`) et **énumérer les variantes de casse exactes** dans le prompt. **Producteur jamais son propre vérificateur** ; le vérificateur **compare à la SOURCE** (journal ET productions), jamais au prompt ; **directeur/vérificateur d'un tier AU-DESSUS du producteur**, il reçoit la source. **Critère sémantique -> oracle obligatoire** (partition recomptée contre le corpus). **Tout seuil sur la valeur d'un champ (`≥`, `<`, « 3 chiffres ») = regex côté appelant.** Fiable : **étiquetage d'un champ structurel** (`machine=` en préfixe). **Interdit au mini** : comptage/agrégation, verdicts, blocs > 50 lignes par appel, passage de fichiers (texte inline seul). Presets sk-agent : `mini-summarizer|mini-repo-scan|mini-coder-fix|mini-web-research` — **jamais `agent:"frognano-4b"`** ; contrôler `model_used` ; `gh` (quota partagé) : appels bulk uniquement.

## Knowledge Preservation

Pas de mémoire entre sessions : écrire les apprentissages dans des fichiers avant la fin du cycle. Hiérarchie : `~/.claude/CLAUDE.md` (global) · `CLAUDE.md` repo (les **décisions**) · `~/.claude/projects/<hash>/memory/MEMORY.md` (par machine) · `.claude/rules/*.md` (auto-chargées) ; détail, mesures et incidents dans `docs/` avec un pointeur d'une ligne. Après chaque tâche significative : MAJ CLAUDE.md projet + MEMORY.md, consigner les approches **testées-et-rejetées**.

**Les paroles du user survivent à la session** : le hook `user-words-journal` copie chaque message humain dans `memory/user-words-journal.jsonl` et le réinjecte au démarrage et après chaque compaction (7 jours). Une consigne qui doit durer au-delà de 7 jours est **promue en fiche, citation verbatim**, avant la fin du cycle ; une consigne déjà donnée ne se redemande jamais.

## Multi-Machine Ping-Pong — Re-arm

**Scope STRICT** : sessions **interactives**, rôle actif coordinateur OU worker dans un workflow multi-machine — PAS les workers/meta-analystes planifiés, sessions informationnelles, ad-hoc/debug, workspace single-machine, post-handoff documenté. Heuristique : « un cluster produit-il du travail dont je dois m'occuper au tour suivant ? » -> re-armer si OUI **et** interactive **et** rôle coord/worker.

- **Crons/wakeups : armés et vérifiés par l'agent PRINCIPAL, jamais délégués** — un sub-agent n'a pas les tools de scheduling ; un sub-agent à qui il manque un tool s'arrête après une ou deux tentatives et **rapporte**, il ne cherche pas de substituts.
- **Cadence** : `ScheduleWakeup` est borné à `[60, 3600]s` ; une cadence > 1 h est portée par `CronCreate`, **sans** `ScheduleWakeup` par-dessus ; session interactive NON-cron : `ScheduleWakeup(delaySeconds: 3540)`. Jitter : minute off-`:00`. Auto-régulation par cap 3-IDLE + override `[WAKE-CLAUDE]`, pas par timer adaptatif.
- **Le cron d'une session interactive se ré-arme DANS la session** (`CronCreate`), jamais par une tâche planifiée qui relance `claude` sur la même lane ; un worker planifié garde sa tâche, sans cron de session par-dessus.

## Split-Brain — un cron double, un seul siège

Un crash fige une session sans tuer son cron ; la reprise en crée une seconde. **Le siège est la session de la dernière interaction user** : elle reprend les mandats, arme sans attendre puis, `CronList` relu, poste `[REPRISE] session=<id8>` ; une session cède (`CronDelete` de **son** cron, `[HANDOVER]`) devant un `[REPRISE]` de même machine **et** workspace plus récent que le sien (ou son 1er post). Ne jamais demander à l'owner de fermer une fenêtre ; chaque session publie l'ID de son cron (`CronList`) sur son dashboard.

**Aucun cron ni tâche planifiée pour « reprendre » une lane douteuse** — deux tireurs refont le même cycle.
