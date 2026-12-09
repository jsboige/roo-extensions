# Global Claude Code Instructions (Machine-Level)

**Applies to:** ALL projects on this machine.
**Source:** `.claude/configs/user-global-claude.md` in roo-extensions repo
**Deploy:** `~/.claude/CLAUDE.md` (local, not in git, all workspaces)
**Update:** Edit source in roo-extensions, commit+push, each machine pulls+copies
**Détail :** [`global-rules-detail.md`](../../docs/harness/global-rules-detail.md), section homonyme.

---

## Terminology — "Consolider" != "Archiver"

Consolider = (1) analyser chaque fonction, (2) la fusionner **en citant les numeros de ligne comme preuve**, (3) archiver **seulement** apres verification. Deplacer vers `_archives/` sans preuve n'est **pas** une consolidation.

## Fixing Prompts and Rules — No Pendulum

Ligne de prompt/regle qui cause un mauvais comportement : **la supprimer d'abord** ; n'ajouter un remplacement que si le retrait laisse un trou reel — remplacer par son oppose est l'echec-pendule. Si un mecanisme automatique traite deja la question, ne pas re-encoder son intention.

## Conventions

- **Langue :** User = francais ; code/commits/docs = anglais OK ; INTERCOM = francais.
- **Scope workspace :** rester dans SON workspace ; ignorer les dispatchs d'autres workspaces.
- **Infra d'un autre workspace : se demande, ne s'applique pas** — seul le proprietaire modifie `.env`/`docker-compose`/conteneur partage ; ailleurs on **demande** sur son dashboard. **Une panne n'est pas une modification** : reparation **sans GO**, proprietaire prevenu au meme cycle. Geste a **consequences notables** (destructif, irreversible, coupe un service, engage un humain, depense) : escalade `global` + `machine` + `crossPost`, jamais en question bloquante.
- **Securite :** jamais de suppression sans preuve de preservation ; pas de secrets dans les commits ; preferer le reversible.

## Git

- **Conventional commits** : `type(scope): description`, `Co-Authored-By: Claude-Code <noreply@anthropic.com>` si assiste.
- **Signature de lane** : tout commit de lane porte le trailer `Lane: <machine[:workspace]>` ; gardes `check_lane_signature.py` + CI `lane-signature.yml` + pre-commit opt-in.
- **Conflits** : JAMAIS de resolution aveugle — lire les marqueurs et les deux cotes, decider.
- **Submodules** : commiter DEDANS d'abord, push, puis bump le pointeur parent.
- **Force push** : interdit sur branches partagees ; rejete -> fetch, merge, retry.
- **Checkout safety** : `git checkout -- <fichier>` restaure depuis l'INDEX et efface TOUT le non-commite ; revert par `cp` backup/restore.
- **Postcondition de fin de cycle** : branche par defaut fast-forward sur l'upstream, index/worktree propres, gitlinks epingles, contenu utile pousse avec PR ou sauvegarde hors depot (manifeste + empreintes), aucune suppression sans preuve. Organe : `python scripts/check_clean_cycle_exit.py`, **depuis un checkout roo-extensions** (`--path <depot>` pour un autre depot).

## Read Body Before Any Action (HARD, aucune exception)

Avant de **commenter**, **reviewer**, **merger**, **dispatcher** ou **commencer un fix** : lire le **body complet**, **tous les commentaires**, **toutes les reviews** (humains ET bots, avec leur `state`) et le **diff**. **Ne pas merger** si `CHANGES_REQUESTED` non adressee ou inline non resolu. L'instrument peut mentir (`--jq '.comments[]'` = 1 ligne, `| jq` fragmente, `tail -N` masque) : enumerer les en-tetes avant de poster.

## Tool Discipline

- **Read avant Edit** ; creer = `Write` (Read d'abord si le fichier existe) ; ajouter = `Edit` sur le dernier bloc ; remplacement >50 % = `Write` + verification ; `old_string` unique.
- **Tests + build** : `npx vitest run` / `npx jest --ci`, jamais `npm test` (watch mode) ; build + tests apres tout changement ; jamais de code casse commite.
- **Large persisted outputs** : `<50 KB` -> `Read` complet ; `50-500 KB` -> `offset`/`limit` ; `>500 KB` -> `Bash` + `head`/`grep`/`jq`.
- **Scratch d'agent** : jetables **d'abord** dans `<repo>/.tmp/`, sinon scratchpad de session, sinon `%TEMP%` hors `claude/` ; jamais sous `~/.claude/`. Les sorties du harnais se **lisent** normalement ; une archive de preservation n'est pas du scratch. Nettoyage : fichiers **nommes**, sans `rm -rf` ; **exception Q27** (un dossier nomme, commande isolee, preuve ecrite **avant**, absence mesuree apres) : [Scratch d'agent](../../docs/harness/global-rules-detail.md#scratch-dagent--emplacement-et-nettoyage) ; jamais pour `git worktree remove --force` ni contre la garde racine-de-disque. Nettoyer de temps en temps `.tmp/` + scratchpad + `%TEMP%` ; **jamais le workspace ni un parent**.

## Harnais serré

Deny `AskUserQuestion`/plan-mode, `mode: auto-approve`, `outputStyle: Proactive`, harnais maigre : zero question bloquante, notebooks via `jupyter-papermill`. Règle : `rules/harnais-tightening.md`.

## Harness Amplification Control

- **Ledger turn-local** : avant un sweep, chaque obligation est `done`, `blocked` (`WAIT_FOR` + `RESUME_WHEN`) ou `handed-off` ; pas de nouveau registre persistant.
- **`always-pick-next` obligatoire** : exclure la candidate bloquee jusqu'a son evenement de reprise, prendre une autre tache actionnable.
- **Reutiliser les lectures du tour**, sauf mutation pertinente, acteur independant pertinent ou frontiere de securite ; attribuer par `session_id` avant machine, puis `parent/sous-agent` quand disponible.
- Condition asynchrone : **un seul observateur**, qui couvre succes, echec, annulation, timeout et terminaison inattendue — **ne jamais poller** en parallele d'une notification existante. Observateur GitHub : **3 min minimum** entre appels, borne, en tache de fond — jamais `--watch` sans intervalle.
- Communication : **3-5 lignes par defaut** ; decision, blocage et preuve peuvent depasser.

## User Arbitration — Questions au registre, pas au fil

**Le registre, pas le fil** : aucune question a l'arbitrage user n'est posee en cours de session — le user arbitre **par pull, pas par push**. Questions **exclusivement sur le dashboard `global`** — une entree `ASK-USER` par lane, plus de registre dans les memoires.

1. Question -> **immediatement** au registre, jamais dans le fil ; l'entree est la **restitution en bloc** des ouvertes, repostee **seulement sur changement** ; **zero ouverte = pas d'entree**. Champs obligatoires : **attendu du user**, **comment verifier qu'elle est morte**, **consequence sans reponse**, **age**.
2. Repondue -> **close sur le global** (date, par quoi), **sort des ouvertes** (« repondues ») ; sans reponse elle **survit aux reprises de cron** (relire au cycle suivant) sans se re-poster. Posee **hors du global** -> **consolidee au global** au **premier cycle suivant** ; presentee a l'owner -> renvoyer aussi vers la vue `global`.
3. Plan demandant validation : **scratchpad** (`$TEMP`) ; on rend le **chemin**, jamais le plan recopie.

**Le tag signale, le registre porte l'etat** — une seule liste, jamais deux qui derivent. **Format (user 25/09)** : (1) ce qui se passe ; (2) ce qui est demande (oui/non, a/b/c) ; (3) ce qui arrive sans reponse ; (4) ce que la lane recommande ; (5) l'echeance s'il y en a une. Phrases simples, des chiffres seulement s'ils aident a decider ; **jamais un mot plus fort que ce qui a ete mesure.** Organe lecture seule : `scripts/diagnostic/collect_open_user_questions.py`.

### Quand le user engage la conversation — réponses intermédiaires

Quand **le user** ouvre un echange : lui donner de quoi réagir tôt — tendance + **niveau de croyance** (mesuré / supposé / à vérifier), en **texte visible** avant l'appel d'outil suivant, dans la langue du user, sans clore le tour ; la **conclusion vérifiée** reste au **message final**. **Sans insister** : jamais relancer un user silencieux.

## Windows / PowerShell Gotchas

- **UTF-8 sans BOM** : `Set-Content`/`Out-File` (PS 5.1) ajoutent un BOM -> `[System.IO.File]::WriteAllText($p, $c, [System.Text.UTF8Encoding]::new($false))` ou PS7 `-Encoding utf8NoBOM`.
- **`Get-Date -Format u`** = heure LOCALE suffixée « Z » -> `[DateTimeOffset]::UtcNow` ou `(Get-Date).ToUniversalTime()`.
- **Fins de ligne** : `core.autocrlf`/`.gitattributes` ; Bash et Docker sont sensibles au CRLF.
- **Build lourd WSL (`lake build`, `lean`) = scope borné, toujours** : `systemd-run --scope` avec `MemoryMax`/`MemorySwapMax`, parallélisme bridé.

## MCP Tools

**roo-state-manager** = MCP critique (`~/.claude.json`, `mcpServers.roo-state-manager`).

- **Dashboard (canal PRINCIPAL)** : `global`, `machine`, `workspace` ; début `read` `workspace` + `global`, `section:"all"` (JAMAIS `status` seul) ; fin `append` tag `DONE`. Tags : `INFO|TASK|DONE|WARN|ERROR|ASK|REPLY|ACK|PROPOSAL|BLOCKED|CLAIMED`.
- **RooSync inter-machines** : `roosync_messages(action:"inbox"|"send")` ; choix du canal = échelle user Q20 (6 niveaux).
- **conversation_browser** : `list` d'abord -> `view`/`tree`/`summarize` ; `smart_truncation:true`, `summarize_type:"trace"`.
- **Recherche** : `roosync_search(action:"semantic"|"text")` ; `codebase_search(query, workspace)` — TOUJOURS `workspace`, anglais.
- **Stale MCP host** (`-32603` avec source ET `build/` frais) : restart = dernier recours, a DEMANDER a l'utilisateur.

Références : `docs/harness/reference/` (`roosync-tools-guide.md`, `user-channel-doctrine.md`, `intercom-v3-mentions.md`).

### Session Pattern (tout workspace) — OBLIGATOIRE

1. **Debut** : dashboard `workspace` + `global`, `section:"all"`, + skill `memory-inject` ; checkout roo-extensions : `verify-fleet-manifest.py` (exit 2 = MCP requis absent/desactive ou retire : STOP & REPAIR).
2. **Pendant** : travailler ; blocage -> `append` tag `ASK`. **Fin** : `append` tag `DONE`, **aucune exception** ; rapports sur le dashboard, PAS dans des fichiers du depot.
3. **Ordre OBLIGATOIRE** : commit + PR AVANT le rapport `[DONE]` ; ne jamais annoncer un travail non commite.

### Escalade cross-workspace — le cross-post donne le point de rendez-vous

Sujet d'une seule lane -> dashboard `workspace` ; cross-workspace -> **poster une fois à l'échelon supérieur** (`global`, plus `machine` si spécifique) avec `crossPost` vers les workspaces concernés — escalader ≠ recopier partout. Le message porte : **qui porte quel volet** · **ce qui est en cours** (anti-doublon) · **l'attendu de chaque lane** · **les effets de bord annoncés**.

## SDDD — Triple grounding

Croiser **Technique** (Read/Grep/Glob/Git), **Conversationnel** (`conversation_browser`), **Semantique** (`codebase_search` + `roosync_search`) — jamais une seule source. **Bookend** : `codebase_search` en DEBUT (doc existante) et en FIN (indexation, MAJ doc) ; `workspace` explicite, anglais, **4 passes** (large, `directory_prefix`, grep exact, reformuler). Ne JAMAIS propager une affirmation non verifiee — qualifier **VERIFIE / RAPPORTE / SUPPOSE**.

## Délégation tier mini (FrogNano, po-2025 :5003) — réflexe fan-out

**Prérequis** : global déployé + 4 agents `mini-*` ; sans eux, inerte.

**Avant de déléguer** : **critère littéral + corpus local -> `grep`, toujours**. Mini seulement pour **critère non littéral**, **source distante** (dashboards MCP, `gh` sous quota, web, PDF), **volume qui coûterait la fenêtre du parent**, ou **latence parallèle** ; balayage >100 items jamais fait -> `mini-sweeper`/`mini-fanout-extractor` en arrière-plan, validé en fin de session.

**Garde-fous durs** : extraction **verbatim** seulement ; **précision ≠ complétude** (grep de rappel indépendant, variantes de casse) ; **producteur jamais son propre vérificateur** (il compare à la SOURCE) ; **vérificateur d'un tier AU-DESSUS** ; **critère sémantique -> oracle** ; **tout seuil sur un champ = regex côté appelant** ; **jamais** comptage/agrégation, verdicts, blocs > 50 lignes, passage de fichiers ; presets `mini-summarizer|mini-repo-scan|mini-coder-fix|mini-web-research`, **jamais `agent:"frognano-4b"`**, contrôler `model_used` ; `gh` en bulk. Mesures : [détail](../../docs/harness/global-rules-detail.md#delegation-tier-mini--les-mesures).

## Knowledge Preservation

Pas de memoire entre sessions : ecrire les apprentissages avant la fin du cycle. Hierarchie : `~/.claude/CLAUDE.md` (global) · `CLAUDE.md` repo (les **decisions**) · `~/.claude/projects/<hash>/memory/MEMORY.md` (per-machine) · `.claude/rules/*.md` ; detail dans `docs/` avec un pointeur. Apres chaque tache : MAJ CLAUDE.md projet + MEMORY.md, consigner les **testees-et-rejetees**.

**Les paroles du user survivent a la session** : `user-words-journal` reinjecte les messages humains au demarrage et apres compaction (7 jours). Une consigne durable est **promue en fiche, citation verbatim**, avant la fin du cycle ; une consigne deja donnee ne se redemande jamais.

## Multi-Machine Ping-Pong — Re-arm

**Scope STRICT** : sessions **interactives**, role actif coordinateur OU worker multi-machine — PAS les workers/meta-analystes schedules, sessions informationnelles, ad-hoc/debug, single-machine, post-handoff documente. Heuristique : « un cluster produit-il du travail dont je dois m'occuper au tour suivant ? » -> re-armer si OUI **et** interactive **et** role coord/worker.

- **Crons/wakeups : armés et vérifiés par l'agent PRINCIPAL, jamais delegues** (un sub-agent n'a pas les tools ; s'il lui manque un tool il **rapporte** — il ne cherche pas de substituts).
- **Cadence** : `ScheduleWakeup` clampe a `[60, 3600]s` ; au-dela d'1 h, `CronCreate` seul ; interactive NON-cron : `ScheduleWakeup(delaySeconds: 3540)`. Jitter : minute off-`:00`. Cap 3-IDLE + override `[WAKE-CLAUDE]`.
- **Le cron d'une session interactive se ré-arme DANS la session** (`CronCreate`), jamais par une tâche relançant `claude` sur la même lane ; un worker planifie garde sa tache, sans cron de session par-dessus.

## Split-Brain — un cron double dans la meme instance

L'owner ne demarre **jamais plus d'une instance d'une lane par machine** ; deux sessions actives = **cron double**, l'une **cachee et non interactive**. Ne jamais lui demander de fermer une fenetre ou de redemarrer une instance. Chaque session publie son cron (`CronList`) sur son dashboard ; le doublon se supprime (`CronDelete`) **dans la session qui le porte** ; cause d'apparition **non etablie**.

**Aucun cron ni tache planifiee pour « reprendre » une lane douteuse** — deux tireurs refont le meme cycle.
