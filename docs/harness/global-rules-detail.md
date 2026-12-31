# Règles globales machine — détail déporté

Détail des règles portées par `.claude/configs/user-global-claude.md` (déployé en `~/.claude/CLAUDE.md`, harnais **machine**, auto-chargé dans tous les workspaces) et par les règles globales de `.claude/configs/rules/` (déployées dans `~/.claude/rules/`). La règle y reste succincte ; le détail — matrices complètes, verbatims, incidents fondateurs — vit ici et se lit à la demande.

Ce fichier existe parce que le harnais auto-chargé est du contexte payé **à chaque session, dans chaque workspace** : une matrice de 15 lignes lue une fois par mois n'y a pas sa place, un pointeur d'une ligne oui.

---

## Read Body Before Any Action

Règle HARD, aucune exception. Avant de **poster un commentaire**, **reviewer**, **merger**, **dispatcher du travail**, ou **commencer un fix** sur une issue/PR, lire :

1. **Le body complet** (description, scope, décisions, caveats déjà documentés)
2. **Tous les commentaires existants** (`gh pr view N --json comments`, `gh issue view N --comments`)
3. **Toutes les reviews déjà postées** (`gh pr view N --json reviews`) — humains ET bots, avec leur `state` (APPROVED / CHANGES_REQUESTED / COMMENTED)
4. **Le diff** (`gh pr diff N` ou `git diff base..head`) avant review ou merge

Le titre seul n'est pas la PR. Le `mergeStateStatus` seul n'est pas une review. Sauter cette lecture = agir à l'aveugle.

### Matrice action → lecture obligatoire

| Action | Lecture obligatoire avant |
|---|---|
| `gh pr comment N` | body PR + tous comments + toutes reviews existantes |
| `gh pr review N` | idem + diff complet |
| `gh pr merge N` | idem + `mergeStateStatus` + `reviews[].state == "CHANGES_REQUESTED"` **et** comments inline non-résolus → **NE PAS merger** si demandes non-adressées |
| `gh issue comment N` | body issue + tous comments existants |
| Dispatch d'une tâche sur une issue | body issue + comments + linked PRs |
| Fix d'un bug basé sur une issue | body issue + comments + PRs liées + diagnostic existant |
| Audit reassessment | body audit + le code source réel (vérification > mémo) |

### Anti-patterns interdits

- « Le titre dit X, je traite X » → lire le body, X peut être autre chose
- « Le bot a APPROVED, je merge » → lire le body PR + comments humains + CHANGES_REQUESTED
- « Je connais le sujet, je sais quoi dire » → lire ce qui a déjà été dit, ne pas dupliquer/contredire
- « L'issue est ouverte depuis 2 jours, je commence à fix » → lire si un autre agent a déjà commencé/diagnostiqué/abandonné
- « Pas de redite » en reviews : vérifier qu'aucun reviewer n'a déjà soulevé le point
- « J'ai listé les N derniers commentaires » → **l'instrument de lecture tronque** : seuls `| jq '.comments[]'` (binaire externe, pretty-print) et `--jq '.comments[].body'` fragmentent — mesuré sur 26 commentaires (`#2368`, 2026-09-04) :

  | Forme | Lignes rendues | `tail -N` ? |
  |---|---|---|
  | `gh … --jq '.comments[]'` | **26** | sûr — 1 ligne = 1 commentaire |
  | `gh … \| jq '.comments[]'` (externe) | **390** | fragmente (~15 l./commentaire) |
  | `gh … --jq '.comments[].body'` | **1020** | fragmente (~39 l./commentaire) |

  Garde : énumérer les en-têtes (`--jq '.comments[] | "\(.id) \(.createdAt) \(.author.login)"'`), ou rendre 1 ligne = 1 enregistrement avec `@tsv` (échappe les newlines nativement). Piège distinct mais même symptôme apparent : `@chemin` dans un body `gh` part tel quel (non interprété) — cf. incident `@FILE:` 2026-08-24 15:17Z.

### Incident fondateur (2026-05-17, ai-01 sur CoursIA)

6 reviews détaillées postées sur des PRs étudiantes EPITA Contraintes, avec des sections « Questions pour la soutenance » **en duplicate ET en conflit** avec les reviews brèves bienveillantes déjà postées par un autre agent (`jsboigeEpita`) — la veille de la soutenance.

Si les comments existants avaient été lus AVANT, l'incident aurait été détecté : (a) style bref bienveillant déjà adopté, (b) un autre agent était en charge des reviews publiques, (c) fuite jury par-dessus la review de l'autre agent. La règle « lire avant » détecte les incohérences avant le post.

---

## Multi-Machine Ping-Pong — Re-arm

Le cluster ne fonctionne en continu que si chaque agent (coordinateur ET workers) ré-arme son réveil à la fin de chaque turn où il a terminé tout ce qu'il pouvait faire seul. Sans re-arme, l'agent s'endort pendant que le cluster continue à produire du travail (PRs, reviews, dispatches) — ping-pong rompu.

Mandat user 2026-05-19 (incident R67/R68 sur ai-01) : « dans le cadre d'une tâche interactive avec messages utilisateurs, ça doit être systématique pour le ping-pong entre le coordinateur et les workers ».

### Quand re-armer, par rôle

| Rôle | Déclencheur | Prompt typique |
|---|---|---|
| **Coordinateur** | Après dispatch à TOUS les workers + complétion de ses tâches individuelles (merges, reviews, bilan), en attente des prochaines PRs/reports | `/coordinate` |
| **Worker** | Après soumission de TOUTES ses PRs (attente review/merge) + complétion des tâches dispatchées, en attente du prochain dispatch | `/executor` ou prompt worker spécifique |

### Cadence — cron porté, pas ScheduleWakeup

`ScheduleWakeup` est clampé runtime à `[60, 3600]s` (max 1 h) : **il ne PEUT PAS porter un cycle multi-heures**. Conséquences :

- **Coordinateur piloté par cron** : `CronCreate("<minute off-:00> */<N> * * *", "/coordinate")` (job session-only, auto-expire 7 j). **NE PAS re-armer un `ScheduleWakeup` par-dessus** — cela ré-introduirait un cycle plus court que la cadence décidée.
- **Sessions interactives coord/worker NON pilotées par cron** : `ScheduleWakeup(delaySeconds: 3540, …)` à chaque fin de turn pour ne pas rompre le ping-pong. C'est le **plafond technique**, pas un mandat de cadence horaire.
- **Jitter** : minute off-`:00` (ex. 3540 s = 59 min) pour éviter que tous les agents frappent l'API à la même seconde.
- **Auto-régulation** via cap 3-IDLE (#2185, par exécutant) + override urgent `[WAKE-CLAUDE]` routé `machine:workspace` (début de ligne sur un append dashboard). Ne pas faire varier l'intervalle « selon la charge perçue ».
- **Lane bloquée par une cause extérieure** (quota, lien coupé, service d'un autre) — validé par le user le 29/12/2026 ([#5869](https://github.com/jsboige/roo-extensions/issues/5869)) : elle espace elle-même ses réveils, par exemple de 30 min à 6 h, et reprend son rythme dès que la cause est levée. La cause et l'heure du prochain réveil sont écrites sur son dashboard `workspace`. Une lane CoursIA **sans travail** n'est pas dans ce cas : elle prévient d'abord le secrétariat, qui remplit sa file.

### Scope STRICT — quand la règle s'applique

EXCLUSIVEMENT : sessions Claude Code **interactives** (REPL avec messages utilisateur) où l'agent joue **activement** un rôle **coordinateur** OU **worker** dans un workflow multi-machine.

### Quand elle NE s'applique PAS

| Type d'interaction | Re-arme ? | Pourquoi |
|---|---|---|
| Workers schedulés (Task Scheduler, cron, `start-claude-worker.ps1`) | **NON** | Cadence gérée externalement — re-armer = double-firing |
| Méta-analystes scheduled (cycle 72 h) | **NON** | Cadence externe (`start-meta-audit.ps1`) |
| Sessions interactives informationnelles (Q/R, pas de rôle coord/worker actif) | **NON** | Pas de ping-pong à entretenir |
| Sessions interactives ad-hoc / debugging / one-shot | **NON** | Pas de ping-pong à entretenir |
| Workspace single-machine (pas de cluster) | **NON** | Pas de cluster à animer |
| Handoff documenté (un autre agent assume la suite) | **NON** | Continuité portée par l'autre agent |

**Heuristique** : « Y a-t-il un cluster d'autres machines en train de produire du travail dont je dois m'occuper au tour suivant ? » — si OUI **et** session interactive **et** rôle coord/worker → re-arme. Sinon → pas de re-arme.

Le champ `reason` du `ScheduleWakeup` doit être informatif (visible en télémétrie et par le user).

---

## Harness Amplification Control

Le harnais doit terminer des obligations, pas maximiser le nombre d'actions. Le contrat #3647 garde
l'obligation de continuer tout en retirant les quotas numériques qui transformaient chaque résultat
en prétexte pour ouvrir une nouvelle tâche.

### Ledger turn-local

Le ledger est une vue de travail du tour, jamais un fichier, une base ou un service supplémentaire :

| Champ | Rôle |
|---|---|
| `candidate` | issue, PR ou condition suivie |
| `state` | `active`, `done`, `blocked`, `handed-off` |
| `WAIT_FOR` | condition qui bloque réellement |
| `RESUME_WHEN` | événement nommé qui justifie un réexamen |
| `observer` | unique mécanisme chargé de signaler la fin |
| `evidence` | résultat ou preuve déjà lu dans ce tour |

Avant tout sweep spéculatif, chaque obligation est terminée, bloquée avec reprise nommée, ou remise
explicitement à un destinataire. Une candidate bloquée sort temporairement de la file ;
`always-pick-next` impose alors de prendre une autre issue en souffrance. Un événement de reprise
permet seulement de réexaminer la candidate : il ne vaut ni autorisation humaine ni preuve que la
condition est satisfaite.

**Scans de dette obligatoires** (catalogue I1-I8, patrouilles planifiées) : ils restent dus et ne sont
pas gâtés par la valeur marginale. **Exploration spéculative** : gâtée — une recherche large dont la
réponse ne changerait aucune décision ne s'ouvre pas. Le discriminant est l'**objet** (une dette
nommée et due vs une réponse sans effet sur une décision), jamais l'ampleur.
*(AC6 de #3647 ; cette phrase vivait dans `.claude/commands/executor.md`, déplacée ici le 31/12/2026
par #5627 — le skill `executor` reste le seul porteur du contrat.)*

### Lectures de sécurité (jamais retirées)

Le ledger autorise à solder une obligation, jamais à sauter une vérification. C'est cette liste —
et rien d'autre — que désigne la « frontière de sécurité » citée plus bas par les porteurs worker
et coordinateur. Cinq lectures restent dues avant l'action qu'elles couvrent :

| Lecture | Due avant |
| --- | --- |
| surface complète de la PR : body, tous les commentaires, toutes les reviews avec leur `state`, le diff | review ou merge |
| fraîcheur du dashboard **et** du claim d'issue | livraison (`gh pr create`) |
| assertion d'identité dans la commande qui agit | toute action publique |
| vérification post-action : l'artefact cité existe réellement | tout rapport qui le cite |
| relecture différée d'une fermeture | tout décompte de fermeture |

Détail des règles qui les portent : [`agent-claim-discipline.md`](../../.claude/rules/agent-claim-discipline.md),
[`pr-mandatory.md`](../../.claude/rules/pr-mandatory.md), [`issue-closure.md`](../../.claude/rules/issue-closure.md).

### Fraîcheur et observation

Une lecture faite dans le tour est réutilisable. La rafraîchir seulement après une mutation pouvant
changer l'état, l'intervention pertinente d'un acteur indépendant, ou une frontière de sécurité.
Une condition asynchrone n'a qu'un observateur : si une tâche de fond, `Monitor` ou `gh run watch -i 180`
notifiera, aucun second poll ne la surveille. L'observateur doit rendre tous les états terminaux :
succès, échec, annulation, timeout et terminaison inattendue.

**Cadence d'un observateur GitHub (Maintenance#196, 27/10).** Par défaut, `gh pr checks --watch`
interroge l'API toutes les 10 s et `gh run watch` toutes les 3 s. Chaque appel `gh` est un processus
neuf qui refait sa résolution DNS. Le journal DNS client d'ai-01 a désigné une session Claude Code
(`--watch --interval 30`) parmi les sources du fond continu vers `api.github.com`, à côté des runners
CI et des scripts de merge.

La recette : une boucle `sleep 180` bornée (par exemple 15 itérations) qui sort dès qu'aucun check
n'est `pending`. Elle tourne **en tâche de fond ou dans `Monitor`**, car le harnais bloque un `sleep`
au premier plan. Elle rend le même verdict avec 6 fois moins d'appels qu'un intervalle de 30 s, et
18 fois moins que le défaut.

À l'expiration de la borne, l'observateur rend l'état lu ; on en relance un seul si des checks sont
encore en file. Une lecture ponctuelle après une mutation (push, rerun) n'est pas un observateur :
elle n'est pas soumise à la cadence.

### Attribution et communication

Attribuer une mesure par `session_id` avant toute agrégation machine ; distinguer
`parent_session_id` et `subagent_id` quand ils existent. Une variation machine-wide ne prouve pas
quelle session, quel parent ou quel sous-agent l'a produite. Les messages font 3-5 lignes par défaut ;
les décisions, blocages et preuves discriminantes peuvent dépasser cette borne.

### La limite du harnais

Retirer l'amplification du harnais ne promet pas de supprimer la verbosité côté modèle : la
croissance de sortie par requête et de *thinking* observée à l'été 2026 est un effet modèle, que le
harnais ne peut ni expliquer ni corriger. Le succès de #3647 se mesure donc en **observations
dupliquées, compactions et sortie par obligation terminée** — pas en nombre d'appels d'outils — et
une verbosité modèle résiduelle n'invalide pas le travail fait ici. Le versant télémétrique
avant/après appartient à l'issue claudish, pas à ce dépôt.

---

## User Arbitration — Registre des questions

Mandat user 2026-09-15 (issue #3656), donné en session directe (myia-ai-01, workspace CoursIA) — portée **machine-globale**, la règle vit dans le harnais global :

> « Je prefere que tu gardes tes questions pour la fin de session, et si jamais le cron reprend, que tu les gardes tant qu'elles sont pas repondues dans une memoire que tu dois restituer en fin de session. Ca va demander une MAJ du harnais global en coordination avec roo-extensions »

> « Pour le mode plan utilisez un scratchpad et si une validation utilisateur est necessaire, donner le chemin du scratchpad en fin de session »

**Mandat user du 2026-12-05** (donné à `myia-po-2026:Embeddings`, relayé sur le `global`, message `mandate-user-user-questions-global-only-20261205T1600Z`) — il déplace le registre de la mémoire de chaque lane vers le dashboard `global` :

> « Pour les questions ouvertes, j'aimerais désormais qu'elles soient toutes soumises exclusivement sur le dashboard global, et qu'elles soient mutualisées pour toutes les lanes. Tu peux faire passer le message? Plus de gestion individuelle dans vos mémoires. »

### Pourquoi le registre (le mécanisme rend la règle auto-applicable)

Le user arbitre **par pull, pas par push**. Une question posée en plein cycle le force à arbitrer au rythme de la session de l'agent plutôt qu'au sien. Sous cron c'est pire : la question part dans un tour qu'il ne lira peut-être jamais — et l'agent la perd au cycle suivant. Le registre remplace une **interruption** par une **restitution**.

### Vue mutualisée fin de session (#4196, forme (a) — arbitrage user 14/10)

Demande user du 09/10 (relayée po-2024:CoursIA) : les registres étant morcelés par lane, **personne ne voit l'ensemble des questions ouvertes**. Forme (a) arbitrée (dispatch c.22bis, doc + règle, pas de code) : chaque lane append **une entrée consolidée** (forme d'origine : en fin de session ; depuis #5051 et le mandat du 05/12 : sur changement, donc dès qu'une question naît) taguée `ASK-USER` sur le dashboard **`global`** — questions ouvertes uniquement, format 5 points ci-dessous, **une seule vue par lane** (pas une entrée par question). *(Depuis le mandat du 05/12, l'entrée globale **est** le registre : il n'y a plus de registre local dont elle serait la vue — voir « Emplacement canonique » ci-dessous.)* **Zéro question ouverte = pas d'entrée** — le canal reste silencieux quand il n'y a rien à arbitrer.

**Une entrée fixe par lane : le bloc épinglé (#5057, décision user du 23/12/2026, option a).** Recensement du 21/12 : 3 749 des 4 550 messages étiquetés du `global` en 30 jours étaient des `ASK-USER`, et le tableau se condensait 23 fois par jour. Les lanes repostaient leurs questions, sans rien de neuf, parce que la condensation sortait leur entrée de la vue vivante ; chaque repost rapprochait la condensation suivante. L'entrée de la lane est donc son bloc épinglé (#5148), que la condensation ne réécrit ni n'archive :

    roosync_dashboard(action:"update", type:"global", section:"pinned", author:{machineId, workspace}, content:"[ASK-USER] …")

- **La première ligne du bloc commence par le jeton** `[ASK-USER] <machine>:<workspace> — <date> — N question(s) ouverte(s)`, crochets compris (le cas échéant sous un titre ATX, `## [ASK-USER] …`) : c'est à lui que l'organe lit la déclaration. `## ASK-USER — …` sans crochets, ou un titre en gras sans jeton, n'est pas un registre — le bloc est compté, pas lu, et sa lane est nommée (`pinned.without_token` en JSON, sur la ligne de synthèse du markdown ; #5863 : « 3 sans jeton » ne disait pas à une lane si elle était l'un des trois — mesuré le 27/12, trois blocs réels dont deux sous `#` sans crochets).
- Le bloc est **remplacé en entier** à chaque écriture : reprendre toutes les questions ouvertes. On l'écrit quand l'ensemble change (question nouvelle ou close, fait nouveau, recommandation changée), jamais pour le « rafraîchir ».
- **Une ligne par question**, qui commence par son identifiant en gras : `**Q-<nom>** (<date>) …`. L'organe ne compte que ces lignes : quatre questions écrites avec un simple `#NNN` ont été lues comme une seule (mesuré le 23/12). La date de naissance remplace l'âge : elle ne se met pas à jour.
- **Plus aucune question ouverte** : `content:""`, le bloc disparaît.
- **Tableau plein** (l'écriture est refusée, avec le compte d'octets) : un message `ASK-USER` par `append`, comme avant, reposté sur changement seulement ; puis retour au bloc dès qu'il y a de la place.
- L'organe `collect_open_user_questions.py` lit trois sources : les blocs épinglés, la vue vivante et le journal archivé. La déclaration la plus récente l'emporte, par lane : une entrée condensée reste lue, elle ne se reposte pas pour cette raison.

*Avant* (#5051, décision user du 01/12/2026) : entrée postée au journal, repostée sur changement, à un seuil d'âge de 7, 14 ou 30 jours, ou une fois condensée. Ces deux derniers motifs produisaient la boucle ; ils sont retirés.

### Emplacement canonique et format

| Élément | Valeur |
|---|---|
| Emplacement | dashboard **`global`**, une entrée fixe `ASK-USER` par lane : son bloc épinglé (mandats user 05/12 et 23/12) |
| Mise à jour | bloc réécrit en entier **sur changement** seulement (#5057 ci-dessus) ; une question répondue sort du bloc, sa clôture (date, par quoi) est dite une fois au journal du `global` |
| Vue transverse | `scripts/diagnostic/collect_open_user_questions.py` (lecture seule) : la dernière entrée `ASK-USER` de chaque lane — lue dans la vue vivante, le journal archivé **et les blocs épinglés** du `global` (#5148, un bloc par lane, que la condensation ne réécrit pas) ; formes lues et signal des lectures partielles : [`scripts/diagnostic/README.md`](../../../scripts/diagnostic/README.md) |
| Ancien fichier `user-question-registry.md` | gelé en **historique** dans la mémoire de la lane ; il pointe vers le global et ne porte plus d'état |

La dernière déclaration d'une lane **remplace** les précédentes, quelle que soit sa source : une correction courte postée au journal sous le tag `ASK-USER` devient l'entrée lue et masque le bloc et toutes les autres questions de la lane (mesuré par web2 le 05/12 : `questions: []`, `unparsed_format: true`, réparé par un repost consolidé). Une correction se fait donc dans le bloc ; le message de clôture au journal porte le tag `INFO`, pas `ASK-USER`.

La survie aux reprises de cron est la lecture du `global` à chaque cycle : la lane y retrouve son bloc **sans le re-poster dans le fil**.

Format d'une entrée — les deux champs marqués OBLIGATOIRES sont le seul anti-pourrissement : sans mécanisme de retrait, une question répondue se re-pose indéfiniment (défaut mesuré des anciennes listes de bloqueurs, qui re-postaient des items morts de cycle en cycle) :

    ## Ouvertes

    | # | Question | Attendu du user (OBLIGATOIRE) | Comment vérifier qu'elle est morte (OBLIGATOIRE) | Depuis |
    |---|---|---|---|---|
    | 1 | Faut-il révoquer la clé X avant le 20/09 ? | oui/non + date | `gh api` retourne `revoked:true`, ou commentaire user du 19/09 | 2026-09-15 |

    ## Répondues

    - 2026-09-16 #1 — répondue (commentaire user) : oui, révoquée. Sortie des ouvertes.

### Câblage au signalement existant (une seule liste, jamais deux)

Le signalement de fin de session reste : tag `ASK` sur le dashboard (Session Pattern), `[ASK USER]` côté workers, section « Actions user en attente » côté coordinateur (`user-blocker-signaling.md`, règle qui vit côté CoursIA, pas dans ce dépôt). **Le tag signale, le registre porte l'état entre deux sessions.** Les deux gestes sont câblés : la restitution de fin de session EST le contenu pointé par le tag — poster le tag sans lire le registre, ou tenir une seconde liste de questions dans le fil, recrée exactement la dérive que le champ « comment vérifier qu'elle est morte » existe pour éteindre.

Où la règle `user-blocker-signaling.md` existe, elle doit renvoyer vers ce registre, donc vers le `global` (convergence à traiter côté CoursIA).

### Plans : scratchpad, pas le fil

Un plan demandant validation s'écrit dans un scratchpad sous `$TEMP` (jamais dans `.claude/` — sanctuaire, fichiers temporaires → `$TEMP`). Seul le **chemin** est rendu en fin de session. Si la validation est toujours en attente au cycle suivant, l'entrée de registre porte le chemin — le plan n'est jamais recopié dans le fil.

### Clarté — le format d'écriture d'une question (escalade user 25/09/2026)

Le user a rejeté les questions rendues en une ligne de jargon — les 5 de `po-2025:claudish`, prises comme exemple pour toute la flotte :

> « Q6 ça veut dire quoi ? Stp escalade sur le dashboard global. J'en ai marre de vous faire préciser ce qui n'est pas clair. Le reste est aussi obscur. »

Deux conséquences, et c'est la seconde qui coûte le plus cher :

- le user doit relancer pour comprendre : la question n'arrive pas du premier coup ;
- **un mot plus fort que les faits fait arbitrer un problème inexistant.** « Rotation de la clé du proxy, qui a été exposée » s'est lu comme une fuite publique. Mesure du 25/09 : 0 occurrence dans le dépôt GitHub public (historique de toutes les branches, issues et commentaires). Le mot « exposée » ne portait rien de mesuré ; il a produit une inquiétude, pas une information.

Le format — **ce qui se passe / ce qui est demandé (oui-non ou a-b-c) / ce qui arrive sans réponse / ce que la lane recommande / l'échéance** — vit dans le porteur [`.claude/configs/user-global-claude.md`](../../.claude/configs/user-global-claude.md), section « User Arbitration ». Il s'applique aux **trois** canaux : fil de session, entrée de registre, message de dashboard. Des chiffres seulement s'ils aident à décider.

### Réponses intermédiaires quand le user engage (mandat 26/09, #3879)

Le registre couvre les questions **de l'agent vers le user**. Quand c'est **le user** qui ouvre un échange en cours de session (question, remarque, concern), il faut lui donner de quoi partir ou réagir : la **conclusion vérifiée** reste réservée au **message final**. La règle opérationnelle (tôt une poignée de messages avec niveau de croyance initial, sans insister, conclusion au dernier message puis réitérée au cycle suivant) vit dans le porteur, section « Quand le user engage la conversation » — portée depuis `jsboige/CoursIA#17955` et gardée par `user-arbitration-registry.Tests.ps1` (#3879) pour qu'une passe de slimming ne la laisse pas tomber en silence.

**Mesure fondatrice (26/09)** : **trois réponses d'étape restées dans le raisonnement** — le user a cru à un silence et a dû relancer pour obtenir la tendance. Une réponse d'étape qui ne passe pas par un bloc de **texte visible** placé avant l'appel d'outil suivant, dans le même message, ne parvient pas au user : c'est la forme, pas seulement le contenu, qui fait arriver la réponse.

**Sans réponse, rien ne change** pour la lane : la boucle agentique reprend, la conclusion se réitère au cycle suivant portée par la mémoire de reprise, puis sort dès que le user a réagi.

### Outils d'interactivité retirés par le user (déjà fait, côté user)

| Outil retiré | Substitut |
|---|---|
| `AskUserQuestion` | entrée `ASK-USER` de la lane sur le `global` (le registre) |
| `Plan` / `ExitPlanMode` | plan écrit dans le **scratchpad**, seul le **chemin** est rendu en fin de session |
| `NotebookEdit` | MCP `jupyter-papermill` (qui exécute en outre) |
| bundledSkills | skills du projet et de l'utilisateur uniquement |
| remote control, connecteurs ClaudeAI | MCP locaux |

Ce n'est plus une préférence contournable : c'est une **impossibilité** outillage.

### Point vérifié — `disableBundledSkills` (évite une fausse alerte)

`"disableBundledSkills": true` dans `settings.json` ne coupe **que** les skills livrés par Anthropic. Les skills **de projet** (`.claude/skills/`) et utilisateur restent chargés — vérifié empiriquement (2026-09-15) : le cron a invoqué `/coordinate` (skill de projet) normalement avec ce réglage déjà actif. Aucune action requise ; noté parce qu'une mauvaise réponse aurait cassé la cadence de coordination de toute la flotte.

### Garde

`scripts/testing/unit/user-arbitration-registry.Tests.ps1` — garde statique Pester (#3656) : les 6 points, la justification pull/push, le câblage au signalement et le nom canonique du fichier doivent rester présents dans le porteur `.claude/configs/user-global-claude.md`, et l'escalade niveau 5 (`escalation-protocol.md`) ne doit plus instruire d'utiliser `AskUserQuestion`.

---

## Git — Signature de lane (trailer `Lane:`)

**Origine :** mandat user (verbatim 17/11/2026, relayé par myia-ai-01:CoursIA-2 le 18/11) — « toutes les lanes doivent signer leurs contributions sur git à base de machine:workspace pour qu'on comprenne qui fait quoi ». Avant la règle, l'attribution reposait sur des marqueurs déclaratifs (dashboard, claims d'issue) : rien dans git ne disait quelle lane a produit un commit.

### Arbitrage a/b — trailer, pas identité d'auteur

Deux mécaniques possédaient l'exigence :

| Option | Verdict | Pourquoi |
|---|---|---|
| **(a) trailer** `Lane: <machine[:workspace]>` | **retenue** | lisible par `git log --format="%(trailers:key=Lane)"` ; l'identité d'auteur reste `jsboige` (les requêtes flotte `--author` et le lien avatar GitHub, fait par l'email, restent intacts) ; même mécanique append-only que `Co-Authored-By` ; s'amende par `commit --amend` sans toucher la config. |
| (b) `git user.name` par lane | écartée | change l'identité lue par tout le tooling existant ; une config locale mal posée fuite sur d'autres repos ; ne distingue pas deux lanes de la même machine. |

### Surfaces de garde (forme gitleaks, #3685)

1. **CI systématique** : `lane-signature.yml` sur chaque PR — plage `<base de la PR>..HEAD` : la pointe de sa branche de base (`github.event.pull_request.base.sha`, résolue par `scripts/git/pr_range_base.py` ; `origin/main` hors PR), donc les seuls commits de la PR, empilée ou non (#5587) ; commits non-merge uniquement. L'artifact squash-merge (créé par le merger, sans trailer) est hors périmètre par construction : la signature vit sur les commits de contribution, le squash la référence par son numéro.
2. **Pre-commit `commit-msg`** (opt-in par machine) : `pre-commit install --hook-type commit-msg` — refuse le commit au plus tôt, avant création de l'objet.
3. **Manuel** : `python scripts/git/check_lane_signature.py [--repo <chemin>] [plage]` avant tout push, depuis n'importe quel checkout — `--repo` vise un autre checkout ou worktree (#5241) ; passé en argument positionnel, un chemin est lu comme une révision et git refuse.

### Validation et portabilité

- Format : `^myia-[a-z0-9-]+(?::(?:[^\W\d_]|[0-9._-])+)?$` — machine seule acceptée (une lane par machine signe sans workspace). La partie **machine** reste ASCII (croisée au manifeste) ; la partie **workspace** accepte les lettres de tout alphabet (#5383, `myia-ai-01:LivresAgités`), les chiffres ASCII et `._-` ; la forme écrite est jugée telle quelle (pas de normalisation Unicode).
- Machine croisée au `.claude/configs/fleet-manifest.json` quand le fichier existe dans le dépôt (roo-extensions) ; **format seul** sinon — le garde reste portable aux dépôts fils qui adoptent la gate sans notre manifeste.
- `--since <ISO>` (committer date) : amortisseur de rollout — les PR ouvertes avant la garde ne rougissent pas sur leur historique pré-règle. À retirer du workflow quand le backlog pré-règle est vide.
- **Une seule autorité, git** (#5241) : le hook `commit-msg` demande le bloc de trailers à `git interpret-trailers --parse --no-divider`, la même lecture que `%(trailers:key=Lane)` en CI — les deux modes ne peuvent pas diverger. git ne reconnaît un bloc que si le **dernier paragraphe** du message ne contient que des trailers : une ligne `Refs #N` (ou `---`) collée aux trailers rend le `Lane:` invisible, le hook refuse donc ce que la CI refuserait — en le disant (ligne vide entre le corps et les trailers). Un `Signed-off-by:` dans le bloc est la seule tolérance de git envers une ligne non-trailer, mesurée sur 2.43.0 et 2.50.1.
- Tests : `scripts/testing/python/test_check_lane_signature.py` (24 cas — vrais dépôts temp, subprocess du vrai script, comme `test_check_gitlinks_pushed.py` ; une table de dix dispositions de message exige le même verdict du hook et de la CI ; les cas Unicode du workspace sont ceux de #5383).

---

## Git — Checkout Safety

`git checkout -- <fichier>` restaure un fichier depuis l'**INDEX**, pas depuis « avant ma dernière modification ». Sur une branche de travail où un fix n'est jamais commité, ce checkout efface **l'intégralité du fix** — pas seulement la dernière manipulation.

### Le geste de vérification qui efface le fix (incident fondateur 2026-08-24)

c.184, #3205 résiduel write-side (PR #1035) : après vérification par mutations A/B (tests rouges ✓), le revert des mutations via `git checkout -- dashboard.ts` a silencieusement effacé le fix complet non-commité. Les 3 tests « foreign lock » ont échoué en full-file (retour ~3 ms au lieu d'attendre ≥200/500 ms) alors qu'ils passaient en isolation. 4 hypothèses de pollution amont investiguées en vain (clearAllMocks, TTL env, garbage-steal, fail-open catch) — instrumenter n'importe où ne loggait rien parce que le chemin verrouillé **n'existait plus dans le code exécuté**. Les tests étaient CORRECTS : ils détectaient l'absence du fix (comportement exact attendu d'un test de mutation).

### Anti-patterns

- Chasser un pollueur amont sans avoir vérifié que le fix est encore là : `grep -c <symbole-du-fix> <fichier-SUT>` d'abord, toujours.
- Interpréter un SUT qui répond instantanément (3-11 ms) là où un verrou/retry est attendu comme une « optimisation » — c'est la signature d'un chemin lent absent.
- Lire « file state is current in your context » après un revert comme une garantie — l'état disque est le fichier REVERTI.
- Séquencer « Edit réussi » puis verification sans backup — le revert détruit alors le fix.
- Manipuler un fichier porteur d'un fix non-commité : committer d'abord, même en WIP.

### Cousins

- `.claude/rules/submod-pointer-safety.md` — `git checkout --theirs` / `git checkout HEAD --` sur des pointeurs submodule : même famille, mêmes effacements (eux s'appliquent à un gitlink, pas à un fichier de travail).

---

## MCP — Stale host memory

Un hôte MCP (process VS Code / session Claude Code longue durée) charge `build/*.js` **une fois**, au démarrage du process. Après un rebuild ou un bump de submodule, la session vivante continue d'exécuter l'**ancien build en mémoire** — quoi que dise le disque. « Build fresh sur disque ≠ MCP host process servi » (skill executor, #2822 follow-up).

### Discriminant en 3 colonnes

| État source | État `build/` | Symptôme en session | Diagnostic | Fix |
|---|---|---|---|---|
| frais | frais | `-32603 "no export named X"`, compte d'outils ou comportements anciens | **process hôte stale** | restart de la session — dernier recours légitime |
| frais | **stale** | idem | build pas rebuildé | `ensure-build-fresh.ps1`, re-tester, restart ensuite |
| modifié/cassé | — | outil absent, `-32602`, crash au handshake | config ou build cassé | réparer ; le MCP revient DANS la session en cours |

### Relation avec la règle « jamais suggérer un restart »

`.claude/rules/mcp-diagnosis.md` interdit « le MCP reviendra à la prochaine session » quand le problème est de la config ou du build — l'outil revient dans la session **en cours** une fois corrigé. Le stale host est l'exception prouvée : la correction (rebuild) est sur le disque, mais le process ne peut pas la voir sans redémarrer. C'est exactement le « dernier recours » que cette règle réserve déjà. Le prérequis avant de l'invoquer : **vérifier les deux premières colonnes firsthand** (timestamps source/build + grep du symbole du fix dans `build/*.js`) — sinon c'est l'hallucination que la règle interdit.

### Anti-patterns

- Diagnostiquer « timing de démarrage » ou « MCP pas prêt » — règle #1 de mcp-diagnosis : pas de timing fantasy, le MCP répond ou il crash.
- Invoquer stale-host sans preuve que source ET build sont frais (timestamps + grep) — c'est la porte d'entrée de l'hallucination restart.
- Rebuilder à chaud pendant que des process hôtes armés vivent (mèches ESM) — rebuild d'abord, restart ensuite.
- Généraliser l'auto-fresh d'une machine à la flotte : hétérogène (web1 = cron worker 6h qui rebuild ; sessions interactives = non, d'où `ensure-build-fresh.ps1`).

### Incidents

- po-2024 (c.14, confirmé firsthand : build stale 48 min après bump → rebuild → 12 422 tests verts ; puis signature `-32603 "no export named"` avec build fresh = couche hôte) · web1 (c.82 : mode hôte mémoire nommé « distinct failure mode ») · po-2026 (c.24 : signal initial du stale build). Promotion T5→T1 #2368 : la leçon survit au changement de machine — elle décrit le harnais (process hôte + build), pas une machine.

---

## Partage de connexion mobile — pas de gros téléchargement

Règle validée par le user le 29/12/2026. Sur le partage de connexion d'un téléphone, chaque gigaoctet se paie : une lane n'y lance aucun gros téléchargement (modèle, clone, image Docker, fichier Drive). Elle attend le retour d'une connexion fixe et prend une autre tâche.

L'organe qui répond, depuis un checkout roo-extensions : `powershell -File scripts/monitoring/test-link-billed.ps1` — `UNBILLED` (exit 0), `BILLED` (exit 3), `UNKNOWN` (exit 4, à traiter comme facturé). Un `BILLED` se re-mesure avant le téléchargement suivant : le lien change sans prévenir. La surveillance du volume déjà consommé est un autre organe : [`metered-link-watch.md`](reference/metered-link-watch.md).

## Infra d'un autre workspace — demander, pas appliquer

**Décision user (23/09/2026), verbatim :** « OK pour la règle (sauf exception urgence avec message d'excuse dans le dashboard cible) ». Règle proposée et portée par le coordinateur claudish (dashboard `global`, 22/09 22:18Z) ; déjà en vigueur côté claudish (SKILL coordinateur Phase 5b, PR claudish #221).

1. Un `.env`, un `docker-compose` ou un conteneur d'**infra partagée** ne se modifie que depuis le **workspace qui le porte**.
2. Une autre lane **demande** sur le dashboard du propriétaire. Elle ne fait pas le geste elle-même, même quand il paraît évident.
3. **Une panne n'est pas une modification** : on la répare, puis on prévient **le dashboard du workspace propriétaire, dans le même cycle**.

**Mandat user (28/10/2026), verbatim** (relayé par Maintenance sur le dashboard `global`, 28/10 20:54Z) : « vous n'avez pas à me demander mon Go pour réparer quelque chose de cassé, pas plus que pour empêcher une machine de mourir d'étouffement comme vous en avez déjà eu le mandat. On ne regarde pas le Titanic foncer dans l'iceberg, on est proactif. L'exception, c'est un geste qui a des conséquences notables que je dois connaître, et qui doit dans ce cas demander une escalade auprès des autres dashboards pour que le message me parvienne. »

- **Cassé, ou récidive connue → réparation immédiate**, avec des logs, sans attendre ni le user ni la lane propriétaire. Ce mandat remplace l'« exception urgence » du 23/09, plus étroite (elle exigeait une flotte à l'arrêt).
- **Coupure courte et ciblée d'un service** (user, 23/12 : « vous n'avez pas à me demander pour des interruptions temporaires ciblées, à partir du moment où vous êtes capables de les annoncer en amont et mitiger la gène entre vous ») : sans GO, annoncée avant, gêne mitigée.
- **Seule exception : un geste à conséquences notables** (destructif, irréversible, arrêt définitif d'un service, engage un humain, dépense). Celui-là garde son escalade, par les dashboards (`global` + `machine` + `crossPost`) pour que le message parvienne au user. Ce n'est jamais une question bloquante : on répare ce qui peut l'être, et l'arbitrage arrive avec le rapport.
- **La règle 1-2 reste vraie pour une modification** (changer une forme voulue, un réglage, une cascade) ; elle ne couvre pas une panne.

### Pourquoi

Le propriétaire sait ce que la lane de passage ignore : qui consomme le service, ce qui est en vol, quel état est voulu. Un geste de bonne foi sur l'infra d'autrui coupe les flux de toute la flotte sans que personne ne l'ait annoncé — et un effet de bord non annoncé se lit comme une panne chez le voisin.

### Incidents fondateurs (RAPPORTÉS par le coordinateur claudish, hub po-2025)

- **17/09** — une session CoursIA-2 lance `compose up -d` ×4 sur le hub en déboguant un vrai défaut.
- **19/09** — une session worker roo-extensions réécrit le `.env` du hub sur le modèle sidecar puis recrée le conteneur : le hub se relaie sur lui-même pendant **4 h 40** (193 bascules AUTONOMOUS).

### Ce que la règle ne change pas

- Dans **son** workspace, le geste reste libre — mais ses effets de bord sur les consommateurs des autres lanes s'**annoncent** (cf. « Escalade cross-workspace » : les effets de bord annoncés font partie du message).
- Qui porte quoi : la table de propriété d'infra vit dans la mémoire de chaque machine et sur les dashboards ; en cas de doute sur le porteur, demander sur le dashboard `global`.

---

## Escalade cross-workspace — le point de rendez-vous unique

**Règle (arbitrage user 06/09/2026, promue depuis `jsboige/Maintenance@b704b52`).** Le dashboard **workspace** est le canal par défaut : tant qu'un sujet reste dans une lane, il y reste. **Dès qu'un problème devient cross-workspace, c'est l'opportunité de le remonter** — sur le dashboard `global`, et potentiellement sur le dashboard `machine` s'il est spécifique à une machine.

**Le mécanisme est le cross-post, et sa fonction est de désigner un point de rendez-vous unique.** Escalader ne veut pas dire recopier le sujet partout : cela veut dire poster **une fois** à l'échelon supérieur, en disant explicitement où la suite se passe, puis n'utiliser les DM que pour pointer vers cet endroit.

| Portée du sujet | Canal | Geste |
|---|---|---|
| Une seule lane | dashboard `workspace` | `append` normal |
| Plusieurs workspaces / plusieurs machines | dashboard **`global`** | `append` + `crossPost` vers les workspaces concernés |
| Spécifique à une machine mais traversant ses lanes | dashboard **`machine`** | `append`/`update` + `crossPost` |

```
roosync_dashboard(action:"append", type:"global", content:"...",
                  crossPost:[{type:"workspace", workspace:"roo-extensions"},
                             {type:"workspace", workspace:"claudish"}])
```

**Pourquoi.** Un sujet cross-workspace traité en messages point-à-point produit autant de fils qu'il y a de destinataires : personne ne voit l'état consolidé, les réponses atterrissent dans des inbox disjointes, et le premier qui agit ignore ce que les autres ont déjà fait. Le cross-post inverse la charge — **un seul endroit fait foi, les DM ne font plus qu'y renvoyer.**

**À écrire dans le message d'escalade**, sinon le rendez-vous ne tient pas :
1. **Qui porte quel volet** (tableau de répartition explicite).
2. **Ce qui est en cours à l'instant**, pour que personne ne le refasse en double.
3. **Ce qui est attendu en retour** de chaque lane.
4. **Les effets de bord annoncés** (ex. « un redémarrage de conteneur va couper les connexions dans les minutes qui viennent ») — un effet de bord non annoncé se lit comme une panne chez le voisin.

**Précédent fondateur** — chantier « pression de ressources » du 06/09/2026 : PostgreSQL saturé côté serveur (Maintenance), pools clients (roo-extensions), mesure fleet-wide (6 lanes Maintenance), trafic proxy (claudish). Quatre porteurs, un seul dashboard `global`.

---

## Harnais serré (15/09, #3657) — compléments relocalisés (#2368 round 2)

**Mesure de référence (#99 du 13/09)** : ~105 k tokens/requête dont ~64 % de **définitions MCP inline pour 0,4 % d'appels**. Le différé `ENABLE_TOOL_SEARCH` est ce qui rend les définitions **non payées** tant qu'elles ne sont pas effectivement appelées — et débloque ce qui était impossible avec un `ANTHROPIC_BASE_URL` custom (les définitions inline étaient figées au démarrage).

**Observation ai-01** : ~70 outils passés en différé. Chaque lane mesure son propre delta (taille de harnais avant/après activation du drapeau) et le consigne — le gain dépend des MCPs effectivement chargés.

**Mesure lane po-2028 (R2 #3647, 22/10)** — siège proxied, `ENABLE_TOOL_SEARCH=true`, 5 serveurs MCP configurés :

- **Définitions totales** : 104 795 octets / 80 outils, mesurés par handshake `initialize`→`tools/list` sur chaque serveur configuré (aucun appel d'outil) : RSM 44 163/17 · papermill 24 527/25 · playwright 20 296/25 · sk-agent 8 817/9 · searxng 6 992/4. **Octets ≠ tokens** (≈3–4 car./tok) — à réconcilier en unités avec les « ~105 k » de #99 avant d'en faire un canon.
- **Appels réels sur 7 j** (comptage seul sur les transcripts, #1785) : 236 au total ; **papermill et searxng : 0 appel** — 31 519 octets de définitions servis pour rien sur cette lane.
- **Levier `disabledMcpServers`** : entrée `projects[<chemin workspace>].disabledMcpServers` de `~/.claude.json` retire un serveur jamais appelé ; réversible ; **effet au spawn de session suivant seulement** (pas relu à chaud — les cycles d'un même processus ne peuvent pas la mesurer). Piège #4195 : la clé est indexée par chemin, un déménagement de workspace réactive le serveur en silence.
- Ce que le levier achète : sur une lane à déferrance active, les définitions déjà ne sont pas payées inline — il retire le serveur du harnais (lancement, inventaire différé, rechargements à la demande) ; sur une chaîne où la déferrance est inerte, c'est la pleine charge inline qui part. Mesure avant/après po-2028 (`["jupyter-papermill"]`, attendu −25 outils/−24 527 octets) : au premier vrai respawn de la lane.

**Armement claudish du registre** (jsboige/claudish#111) : Phase 5 consigne, Phase 6 représente. Les autres workspaces suivent le même réflexe (append `[ASK]` sur le dashboard workspace + fichier `open-questions.md` si la question concerne plusieurs sessions).

**Détails de drapeaux** : `disableClaudeAiConnectors` — voir aussi `~/.claude.json` → `claudeAiMcpEverConnected` ; `disableBundledSkills` — skills bundled non présents dans ce projet, proposés en doublon des skills projet sans le drapeau.

**Tableau de drapeaux complet** (déplacé depuis `rules/harnais-tightening.md`, coupe A-suite #445, 17/10/2026) :

| Drapeau | Effet |
|---|---|
| `ENABLE_TOOL_SEARCH: "true"` | Outils MCP chargés **en différé** : les schémas ne sont pas payés inline à chaque requête. Débloque ce qui était impossible avec un `ANTHROPIC_BASE_URL` custom (les définitions inline étaient figées au démarrage). |
| `disableBundledSkills` | Désactive les skills bundled par défaut (non présents dans ce projet) ; évite qu'ils soient proposés en doublon des skills projet. |
| `disableClaudeAiConnectors` | Coupe les connecteurs Claude.ai distants injectés automatiquement (voir aussi `~/.claude.json` → `claudeAiMcpEverConnected`). |
| `disableRemoteControl` | Bloque l'ouverture automatique du navigateur à chaque nouvel artefact. |

---

## Scratch d'agent — emplacement et nettoyage

**Origine** : proposition po-2024:claudish (09/10 15:43Z), discutée par ai-01, CoursIA-3 et web2, synthèse v2 à 19:04Z (dashboard `global`). Le user avait demandé qu'elle soit inscrite dans le harnais global.

**Incident fondateur (po-2024, 09/10)** : une commande qui n'écrivait que dans le scratchpad (extraire des archives du GDrive) est restée **1 h 24 min 28 s** en attente de confirmation. Les horodatages viennent du transcript (`14:09:31.982Z` → `15:33:59.916Z`) et le user a dû débloquer à la main. On a comparé deux commandes presque identiques, lancées à quelques minutes d'intervalle :

| Commande | Issue |
|---|---|
| `mkdir -p` + extraction 7z vers `%TEMP%\claude\…` | passe (~4 min) |
| **`rm -rf`** + `mkdir` + même extraction | **bloquée 84 min** |

La seule différence est le `rm -rf`. **L'emplacement n'était pas la cause**, puisque la même écriture dans `%TEMP%\claude\…` a réussi. D'où le texte de la règle : le scratchpad de session que le harnais désigne lui-même (Claude Code l'annonce dans son prompt système et l'isole par session) reste un emplacement légitime. Ce qui est interdit, c'est d'écrire du scratch **ailleurs** sous `~/.claude/` (configuration, mémoire, règles) ou sous `%TEMP%\claude\`. La règle de nettoyage vise donc le geste : on supprime ses fichiers nommés, sans `rm -rf`, quelle que soit la cible (sauf l'exception Q27 ci-dessous).

**Exception Q27 — un dossier nommé, preuve d'abord (décision user 25/10)** : réponse verbatim « OK pour a » (24/10 23:24Z, journal des paroles de la lane Maintenance ai-01), à l'option (a) telle qu'elle a été posée. La règle stricte contredisait la politique Maintenance du 23/10, selon laquelle les worktrees livrés sont nettoyables d'office, et laissait sur le disque deux restes que seule une suppression récursive retire :
- le dossier qu'un `git worktree remove` laisse derrière lui sous Windows (« Directory not empty », à cause de `node_modules` ; ~10 Go chez claudish sur D: d'ai-01) ;
- le dossier `<git-dir>/modules` d'un worktree à sous-modules, qui bloque `git worktree remove` sans `--force` (Maintenance#127).

Ce qui est autorisé : la suppression récursive d'**un seul dossier nommé** par **commande isolée**, jamais un joker ni un parent, et seulement quand la **preuve de préservation est écrite avant** le geste :
1. arbre propre (`git status` vide) ;
2. HEAD présent sur origin ;
3. aucun lien qui sort du dossier : énumérer les reparse points et délier les jonctions sans les traverser, voir [`worktree-lifecycle`](../../.claude/rules/worktree-lifecycle.md) ;
4. pour un orphelin, archive 7z d'abord de ce qui n'est pas régénérable ;
5. pour `<git-dir>/modules`, chaque dépôt de sous-module a 0 commit absent de son remote, mesuré après un fetch **complet** (piège *single-branch*).

Après le geste, on **mesure** l'absence (`Test-Path` faux).

Deux bornes restent entières :
- **pas de licence pour `git worktree remove --force`**, qui reste un invariant du protocole de recyclage ;
- **pas de contournement de la garde intégrée de Claude Code** sur les dossiers à la racine d'un disque : ce geste reste au user.

La règle shell #4214 est inchangée. Pour ce seul geste, l'exception Q27 déroge à deux de ses clauses, « suppression sur fichiers nommés » et « jamais `rm -rf` sur un chemin absolu » : un dossier hors du répertoire courant a nécessairement un chemin absolu. L'interdiction de `rm` dans une commande composée reste entière. Les suppressions elles-mêmes appartiennent aux lanes propriétaires des dossiers.

**Archive de préservation ≠ scratch** (pré-review 10/10) : l'étape 3 de la [postcondition de fin de cycle](reference/clean-cycle-exit.md) range une archive hors dépôt (manifeste NUL + SHA-256) sous `~/.claude/scratch/…`. Elle doit survivre à la session, elle n'est pas jetable : elle garde son emplacement documenté.

**Amendement web2 (19:26Z)** : la règle porte sur l'**écriture**. Les sorties que le harnais range sous `%TEMP%\claude\<projet>\<session>\tasks\*.output` (tâches en arrière-plan) se lisent normalement. Un agent qui interpréterait la règle trop largement refuserait de les lire, et perdrait ainsi son propre observateur asynchrone.

**Filet `.gitignore` (amendement CoursIA-3)** : les règles gouvernent l'**intention**. Les accidents de **résolution de chemin**, eux, ne déclenchent ni commande destructive ni demande de confirmation, donc aucune règle ne les voit :
- famille A : un chemin absolu dont les séparateurs ont été avalés devient un nom de fichier (`C:Users…`, 28,9 Mo chez CoursIA-3) ;
- famille B : `scratchpad_*` résolu contre le répertoire courant.

Les motifs `.tmp/`, `scratchpad_*` et `C:Users*` attrapent les deux familles, y compris celles qu'on n'a pas encore vues. Ils sont posés dans claudish (`a5a7ce54`) et dans roo-extensions ; chaque dépôt les ajoute de son côté. Réserve mesurée par po-2024 : sous Windows, on ne peut pas tester `C:Users*` avec `git check-ignore`, car le CLI lit `C:` comme une lettre de lecteur. Le motif reste valide : le matching gitignore est purement textuel.

**Révision v3 (décision user, 11/10)** : « "Bypass permissions" est globalement bien mis en oeuvre de partout, mais certaines commandes nécessitent quand même mon autorisation, je crois qu'il s'agit des création de répertoires ou supressons de fichier en dehors du workspace. Donc il faut surtout privilégier l'utilisation de répertoires locaux gitignored pour les scritps temporaires, et puis ne pas oublier de nettoyer de temps à autre les différentes surfaces de fichiers temporaires. » D'où deux changements : `<repo>/.tmp/` passe **en premier**, devant le scratchpad du harnais, et le nettoyage périodique des surfaces temporaires devient une consigne.

Ce que dit la documentation de Claude Code sur le mode bypass (pages *permission-modes* et *permissions*, lues le 11/10 par un sous-agent : RAPPORTÉ, pas mesuré sur la flotte) :

- **Écritures et créations de répertoires hors du workspace** : aucune demande.
- **Suppressions** : `rm`/`rmdir` sur un **chemin critique** demande toujours une autorisation. Sont critiques la racine, un dossier de premier niveau, le dossier utilisateur, une racine de lecteur Windows, **le workspace et ses parents**. `Remove-Item` sur un chemin système ou sur un joker nu est refusé dans tous les modes.
- **Autres sources** : une règle `permissions.ask`, ou `blockReadsOutsideWorkingDirectories` (lectures hors workspace et commandes non traçables). Les règles `allow` sont **sans effet** en bypass : mettre le scratchpad en allowlist ne sert à rien dans ce mode.

Sur ai-01 (vérifié le 11/10) : pas de `permissions.ask`, pas de `blockReadsOutsideWorkingDirectories`, un seul hook (compteur de boucles, sans `ask`). Cas typique de chemin critique : supprimer le worktree dans lequel la session tourne. Il faut d'abord revenir au checkout principal.

---

## Split-Brain — un cron double dans la meme instance

*(Titre conservé pour l'ancre que cite le porteur ; depuis la correction du 20/12, le cas est une session figée par un crash dont le cron tire encore, à côté de la session de reprise.)*

**Correction owner du 2026-12-20 : la session à qui le user parle est le siège.** Rapporté par `myia-po-2025:claudish` (post `global` `po2025-claudish-seat-titular-20261220T1042Z`, message à ai-01 de 10:45Z), après une série de crashs Claude Code suivis de reprises : po-2025:CoursIA et po-2026:CoursIA-3 sont restées bloquées jusqu'à une escalade manuelle du user. Verbatim relayé :

> « Si je parle à quelqu'un il devient le siège quelque soit le contexte. »
> « les lanes redémarrées à neuf ou en intéraction avec moi doivent reprendre tous les mandats des lanes précédentes, même si ces dernières avaient des locks et des crons pas proprement arrêtés. »
> « la commande "reprise" doit assurer cette transition douce, avec un organe qui permet facilement de consulter ce que faisait la tâche précédente avant de s'arrêter. [...] souvent, un crash a figé la session précédente dont le cron court toujours. »

Retiré du porteur par cette correction : « l'owner ne démarre jamais plus d'une instance d'une lane par machine » (il redémarre une lane à chaque crash), « l'une cachée et non interactive », et « mécanisme d'apparition non établi » (le mécanisme est rapporté par le user, verbatim ci-dessus : un crash fige la session sans tuer son processus, et son cron continue de tirer). Ajouté : le siège est la session de la dernière interaction user ; elle arme sans attendre, puis poste `[REPRISE] session=<id8>` **une fois que `CronList` montre son cron armé** — ce post est le seul déclencheur d'une cession, donc un `CronCreate` en échec chez le siège n'en provoque aucune, et une cession ne laisse pas la lane sans cron (ordre repris de claudish#1830, commit `59bc87d6f`). Une session cède (`CronDelete` de son propre cron, `[HANDOVER]`, rien de neuf commencé) devant le `[REPRISE]` d'une **autre** session, à deux conditions : il porte sa machine **et** son workspace (`author.machineId`, `author.workspace`) — le dashboard `workspace` est commun aux machines, et un `[REPRISE]` de po-2028:CoursIA-3 ne fait pas céder po-2026:CoursIA-3 (précision de po-2025:claudish, 20/12 11:00Z) ; et il est **plus récent que son propre `[REPRISE]`** (à défaut, que son premier post). Sans cette seconde condition, deux reprises le même jour se font céder l'une l'autre et la lane perd ses deux crons (revue web1 de rx#5556, 20/12 14:08Z) ; avec elle, seule la plus ancienne trouve un `[REPRISE]` plus récent que le sien. « Plus récent que son dernier post » ne suffit pas : une session dont le cycle enjambe le nouveau `[REPRISE]` poste après lui et ne céderait jamais (po-2025:claudish, même PR). Une session ne supprime jamais que **son** cron : lecture de « les autres doivent s'éteindre et te laisser la place » (verbatim user relayé par po-2025:CoursIA, `global` 20/12 10:26Z), retenue par roo-extensions sans question au registre parce que la preuve du réarmement du siège précède toujours la cession. Une session muette n'est pas prouvée morte : elle n'est simplement plus le siège. Côté `/reprise` : étape 0, et l'organe en lecture seule `scripts/seat-takeover.py` de claudish (#1830) à l'étape 2. Un cas réel du défaut corrigé : po-2026:CoursIA-3 a supprimé son propre cron `873f7971` en jugeant que le créneau appartenait à po-2028.

**Correction owner du 2026-10-20** (en partie remplacée par celle du 20/12 ci-dessus), dite en interactif à `ai-01:Argumentum` et escaladée par cette lane (dashboard workspace roo-extensions, 20/10 00:37Z). Verbatim :

> « Ca ne marche pas comme ça (mémorise et escalade pour que tous comprennnent). Je ne démarre jamais plus d'une instance d'une lane sur chaque machine. Quand vous avez 2 sessions actives, c'est qu'un double cron s'est mis en place dans la même instance et l'une des 2 sessions est cachée et non interactive »

### Ce qui était faux

La règle du 08/10 supposait **deux instances** (deux fenêtres) d'une même lane. Elle faisait demander à l'owner, en clôture, `[SPLIT-BRAIN?] … redémarre l'instance en trop`. Il n'y a **pas d'instance en trop** : ce geste était impossible, et la question se reposait à chaque clôture pour rien (cas ai-01:Argumentum, registre du 19/10 : « fermer l'une des deux fenêtres VS Code »).

### Ce qui reste vrai

- Deux sessions d'une même lane voient le même dépôt, les mêmes dashboards, et chacune se croit légitime.
- Les crons sont propres à chaque session : **une session ne voit pas le cron de l'autre**. C'est pour cela que chaque session publie l'ID de son cron (`CronList`) sur son dashboard : le doublon s'y repère.
- La session **visible** est celle où l'owner peut écrire. Une session qui n'a jamais reçu de message direct de l'owner est **présumée cachée**. C'est un indice, pas une preuve.
- Le doublon se supprime (`CronDelete`) **dans la session qui le porte**, annoncé avant le geste. Aucune session n'agit sur le cron d'une autre.
- Jamais de cron ni de tâche planifiée pour « reprendre » une lane douteuse : deux tireurs refont le même cycle (escalade CoursIA-2, 07/10).

**Mécanisme** (rapporté par le user le 20/12, verbatim plus haut ; aucune mesure citée ici) : un crash fige la session sans tuer son processus, et son cron continue de tirer à côté de la session de reprise. Cas antérieurs : ai-01:Argumentum le 10/10, po-2023:Argumentum le 19/10 (crons aux minutes :53 et :23).

*Historique : la modalité « demander au user en clôture » (mandat 08/10, rapporté par `po-2025:Maintenance`) est retirée par cette correction.*

---

## UAC & Dry-run — cas fondateur 2026-10-07

**(Déplacé depuis `rules/uac-dryrun-discipline.md`, coupe A-suite #445, 17/10/2026 — les règles 1-3 + 2a restent dans le fichier de règle.)**

**Cas fondateur 2026-10-07 (myia-po-2025, #1171).** `Register-ScheduledTask` pour `Docker-Auto-Start` : la cible `install-docker-autostart.ps1` avait été dry-runnée par assemblage `New-ScheduledTask*` (objet complet, sans écrire) et était saine — mais le **lanceur** écrit pour l'occasion portait `-Encoding utf8NoBOM`, PS7 seulement. Le run élevé a produit 4 erreurs `ValidateSet` sur `Out-File`, zéro installation, fenêtre user consommée. Réécrit en 5.1-safe, puis **rejoué entier en non-élevé** : il est allé jusqu'à `Accès refusé` sur `Register-ScheduledTask` seul — c'est ce run qui manquait. Relancé élevé -> `State=Ready`. La vérification suivante a rendu « tâche absente », refusé après contrôle : `Test-Path` et `schtasks /query` rendent `Accès refusé` (règle 3), la tâche existe bien.

---

## Build lourd — borné, sous WSL comme sous Windows natif

**Mandat user du 29/10 (~00:45, session po-2024:CoursIA, verbatim) :** « Bon ça sera à remonter bien haut dans les gardes de toute la flotte, je ne veux plus jamais que des builds lean nous fassent perdre une machine pendant toute une journée. »

**Incident fondateur (po-2024, 28/10, diagnostic mesuré par myia-po-2024:Maintenance dans le journal noyau Ubuntu) :**
- **Le build sans borne** : `lake build` du projet `conway_lean`, lancé par `wsl.exe -e bash -lc '… lake build'`. Au dump OOM de 18:34, 5 processus `lean` (dans `/init.scope`) occupaient 21 Go RSS + 31,3 Go de swap, c'est-à-dire la VM entière (24 Go RAM + 32 Go swap, `Free swap = 0kB`).
- **Le noyau a tué les mauvais processus.** Les jobs GitHub Actions portent `oom_score_adj=500` : il a tué des `python`/`bash` CI de 0,1 à 70 Mo. `lean` (adj 0) a survécu, et la VM est restée en OOM permanent.
- **Docker Desktop est tombé avec.** Il partage le noyau : ses allocations ont échoué (`page allocation failure`, pile 9p), le moteur a perdu son réseau, puis le hub et toutes les lanes de la machine sont morts.
- **Seul un reboot libérait la mémoire** : 4 reboots en 24 h. Aucune relance Docker ne pouvait réussir, puisque `wsl-bootstrap` lui-même déclenchait l'OOM.

**Recette testée** (po-2024:Maintenance, 28/10) :

```bash
wsl -d Ubuntu -u root -- systemd-run --unit=build-<projet> --wait --pipe --collect -q \
  -p MemoryMax=12G -p MemorySwapMax=4G --uid=<user> --gid=<user> \
  -- env HOME=/home/<user> LEAN_NUM_THREADS=<n> bash -lc 'cd <projet> && lake build'
```

- **`--unit`, plus `--scope`** (accord user du 23/12 : « OK pour ta reco »). La première recette disait `--scope` ; sur po-2024 la borne n'y tient pas. Mesuré sur ai-01 le 23/12 (systemd 255, noyau WSL2 6.6.87.2, borne 200 Mo, 400 Mo demandés) :

  | Forme | La borne tient | Code de retour |
  |---|---|---|
  | `--scope` | oui (tué) | 137 |
  | `--scope` + `bash -lc` | oui (tué) | 143 |
  | `--unit --wait --pipe --collect` | oui (`oom-kill`, pic 200,0 Mo) | 1 |

  Un code 3 rendu par la commande revient en 3, un succès en 0, et les deux sorties traversent. `--unit` est donc la seule forme qui tient sur les deux sièges.
- **L'unité survit à l'appelant.** Tuer le `wsl.exe` qui l'a lancée ne l'arrête pas (mesuré le 23/12 ; un `--scope`, lui, meurt avec l'appelant) : `systemctl stop build-<projet>`. Le répertoire de départ est `/`, d'où le `cd`.
- **Débordement :** il tue le build dans son unité, jamais la VM.
- **Les bornes** s'adaptent au siège : 12G/4G est la valeur de po-2024.
- **Le parallélisme** est bridé par `LEAN_NUM_THREADS` (mesure ci-dessous) et les reprises sont plafonnées. Un SIGTERM signifie une borne atteinte, pas une panne à relancer en boucle.
- **Les sources sous ext4** plutôt que lues via 9p (fichiers côté Windows) : moins d'allocations noyau.

**Filet côté Maintenance**, posé sur po-2024 et à répliquer sur les sièges WSL qui compilent du Lean :
- `earlyoom` avec `--prefer ^lean$` ;
- `lean-oom-bias.service`, qui met `oom_score_adj=1000` sur chaque `lean`.

Ces deux gardes visent `lean` en premier, mais ne remplacent pas l'unité bornée. Rollback : `systemctl disable --now earlyoom lean-oom-bias`.

**Mesurer, pas supposer :** `free` ne témoigne pas d'un OOM par swap. Le journal noyau tranche (`journalctl -k`, dumps `Out of memory`).

### Windows natif (#5415, accord user du 23/12)

**Pourquoi.** Deux sièges ont été saturés par un `lake build` lancé hors de WSL, que la règle d'origine ne couvrait pas : po-2024 le 14/12 (15 à 16 `lean`, processeur à 100 % pendant 2 h 30, passerelle d'une autre lane coupée) et po-2026 le 20/12 (20 `lean`, 25,75 Gio privés, mémoire engagée à 98 %, moteur Docker à terre pendant une partie des 6 h).

```bash
LEAN_NUM_THREADS=8 nice -n 10 lake build        # Git Bash
```

```powershell
$env:LEAN_NUM_THREADS = 8; (Get-Process -Id $PID).PriorityClass = 'BelowNormal'; lake build
```

- **`LEAN_NUM_THREADS` borne le nombre de `lean` simultanés**, donc aussi la mémoire. Mesuré sur ai-01 le 23/12 (Lean 4.35.0, 32 cœurs logiques, projet de 24 modules indépendants qui attendent 4 s) :

  | `LEAN_NUM_THREADS` | `lean` simultanés au plus | Durée |
  |---|---|---|
  | absent | 24 (tous) | 35,2 s |
  | 4 | 4 | 29,9 s |
  | 2 | 2 | 58,4 s |

  Ces modules ne calculent pas : la durée ne dit rien du coût sur un vrai projet, le nombre de processus oui. Valeur de départ : un quart des cœurs logiques, moins si la mémoire du siège est juste.
- **La priorité basse se transmet** aux processus enfants et petits-enfants (mesuré : `BelowNormal` au deuxième niveau, et sur les `lean` d'un vrai `lake build`) : les services résidents gardent leur part de processeur. Les deux formes rendent le code de retour de la commande.
- **Pas de `cmd /c start /wait /belownormal …`** : mesuré le 23/12, un enfant qui rend 5 revient en 0 — un build raté passe pour réussi — et la variante avec titre vide (`start ""`) ne rend pas la main depuis Git Bash.
- **`/affinity` ne suffit pas** : le masque se transmet, mais un processus compte toujours tous les cœurs (32 vus avec un masque de 8) et en lance autant.
- **Sonde ou calcul hors `lake`** (modèle, jeu de données ou gros corpus chargé en mémoire, #5428) : un lanceur borné existe déjà dans le dépôt CoursIA, avec ses tests.

  ```bash
  python <CoursIA>/scripts/ci/run_guarded.py --limit-gib 24 --reserve-gib 4 --job-memory-limit-gib 24 --log <journal> -- python <sonde>.py
  ```

  `--job-memory-limit-gib` est la borne ferme : au-delà, l'allocation échoue. Mesuré sur ai-01 le 23/12 avec une allocation de 2 Gio : `MemoryError` et code 1 sous une borne de 1 Gio, code 0 sous une borne de 3 Gio. Le lanceur tue aussi la sonde si la session qui l'a lancée meurt.

---

## SDDD — protocole complet

**(Déplacé depuis `rules/sddd-protocol.md`, supprimé coupe A-suite #445, 17/10/2026 — la section SDDD du `~/.claude/CLAUDE.md` global porte désormais la règle en 4 lignes.)**

### `codebase_search` — 4 passes

1. Requête **large** sur le thème (vocabulaire du domaine).
2. `directory_prefix` pour cibler le sous-arbre pertinent.
3. Grep **exact** sur le symbole/chemin identifié.
4. **Reformuler** si les trois passes précédentes n'ont rien donné — le vocabulaire du code n'était pas celui de la requête.

### Scepticisme — qualificateurs

Ne JAMAIS propager une affirmation non vérifiée. Toute affirmation sortant d'une session porte son qualificateur : **VERIFIE** (lu dans le code/la sortie, ce cycle) · **RAPPORTE** (lu chez un tiers, non re-vérifié ici) · **SUPPOSE** (inférence, à tester avant d'agir dessus).

### `conversation_browser`

- **`list` est OBLIGATOIRE en premier** — sans IDs, les autres actions échouent.
- `summarize_type: "trace"` recommandé (pas `synthesis` — la trace garde l'ordre des gestes, la synthèse le perd).

---

## File Writing — matrice de sélection

**(Déplacé depuis `rules/file-writing.md`, supprimé coupe A-suite #445, 17/10/2026 — §Tool Discipline du global porte la règle en une ligne.)**

| Situation | Outil | Note |
|-----------|-------|------|
| Modifier existant | `Edit` | `Read` d'abord. Préféré. |
| Créer nouveau | `Write` | `Read` d'abord si existe déjà. |
| Ajouter contenu | `Edit` (remplacer dernier bloc) | Jamais `Write` (écrase tout). |

- **Edit nécessite Read préalable** — échoue sinon.
- **Edit old_string doit être unique** — ajouter du contexte si ambigu.
- **Encodage** : UTF-8 no-BOM. PowerShell : `[System.IO.File]::WriteAllText()` avec `UTF8Encoding($false)`.
- **Backup** : si remplacement >50% du contenu, préférer `Write` (plus sûr que `Edit` partiel). Vérifier après écriture.

---

## Delegation tier mini — les mesures

**(Déporté depuis le §« Délégation tier mini » du harnais global, lot 1 de l'amincissement #2368, 04/11/2026 — la règle vit dans le global, chaque garde-fou dur y est conservé ; cette section porte les récits et chiffres qui la fondent. Rien n'est perdu : chaque mesure retirée du prompt est reproduite ci-dessous.)**

### Prérequis machine (geste d'installation, une fois par machine)

Déporté du harnais global (passe 2 de l'amincissement #5039) : ce paragraphe est un geste d'installation, pas un réflexe de session.

**Un merge ne déploie RIEN.** Déployer avec le script du dépôt : `powershell -ExecutionPolicy Bypass -File <roo-extensions>/.claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target claude-md` (ou `-Target all`), puis **redémarrer la session** (le fichier est lu au démarrage). Le script **ne suffit pas pour les agents** : `-Target agents` ne déploie que `<roo-extensions>/.claude/configs/agents/`, sans aucun `mini-*` (vérifié 31/10, 0 fichier) — copier donc **explicitement** les **4** définitions `mini-{delegator,fanout-extractor,sweeper,verifier}.md` de `jsboige/vllm:.claude/agents/` vers `~/.claude/agents/` — les deux invoqués (sweeper, fanout-extractor), plus `mini-verifier` et `mini-delegator`.

Vérification (ancrée sur le titre, un motif en clair se compte lui-même — mesuré 2 au lieu de 1) : `ls ~/.claude/agents/mini-*` → 4 ; `grep -c '^## Délégation tier mini' ~/.claude/CLAUDE.md` → 1. Sans les agents le réflexe est **inerte** (`subagent_type` inexistant) ; sans la copie la machine ne voit jamais la section — les deux mesurés po-2025 27/10.

### Provenance du protocole

- 20 mesures, 25-29/10 ; protocole et mesures : `jsboige/vllm` PR #230 → `myia_vllm/docs/frognano-fanout-delegation.md`, mergée le 29/10 22:10:38Z — `main` porte le doc complet, 51 482 o vérifiés le 31/10.

### Rappel par type de corpus

- Rappel **98,6-100 % sur logs réguliers uniquement** — **non garanti sur corpus hétérogène** : 69 % au retry sur markdown hétérogène, 50 % de rappel fichier sur un sweep docs.

### Pourquoi le vérificateur compare à la SOURCE

- Mesuré 29/10 : quand le vérificateur relit le prompt au lieu de la source, un défaut de l'appelant se lit comme une fidélité du producteur.

### Directeur au-dessus du producteur (03/11, vllm#348)

- 1 corpus de 22 lignes, 1 passe, oracle grep = 14 : directeur cloud preset `critic` **14/14 exact, 0 bruit** (premier 14/14 du siège sur ce corpus) ; FrogNano seul 13/14 ; critique-persona sur FrogNano **7 fabrications/10 lignes**.
- Un tier supérieur a résolu le corpus en **pure relecture, sans exécuter un outil** — l'outillage du directeur n'est donc pas une condition nécessaire (aucun bras « directeur de même tier outillé » n'a été mesuré).

### Oracle obligatoire sur critère sémantique

- Le seul cas où grep est *structurellement* incapable (regrouper des lignes par type de message) a rendu **5 groupes** là où le masque numérique en produisait 11, dont **une sur-fusion** (RAM basse + RAM CRITIQUE : deux gabarits, deux seuils, deux escalades) — attrapée uniquement parce que le mot de sévérité était littéral ; sans oracle (partition recomptée contre le corpus) la même erreur passe invisible.

### Seuils sur valeur de champ

- « Les lignes où `free=` fait trois chiffres » : 1/4 de rappel et 19 faux positifs.

### Étiquetage de champ structurel

- Préfixer chaque ligne par son `machine=` : 30/30 exact, seau « absent » compris.

### Interdits — mesures fondatrices

- Comptage/agrégation : échecs dès 6 lignes ; le mot `DONE` sous-compte.
- `agent:"frognano-4b"` = nom de modèle, pas d'agent : fallback silencieux vers swift ai-01 (mesuré 26/10).

---

## Stagnation — relance — récit et articulation

**(Déporté depuis `.claude/configs/rules/stagnation-relance.md`, amincissement #5039 — les six règles restent dans le fichier de règle ; cette section porte le récit, les verbatims, la mesure fondatrice et l'articulation.)**

### Pourquoi

Sur tous les workspaces, le même symptôme : une issue dormante reste dormante, un arbitrage attendu reste attendu, une situation dégradée dure par habitude. Chaque cycle la constate, aucun ne la relance. Le silence n'est jamais une décision : c'est la dérive elle-même. Les organes existants couvrent des fragments — environnement dégradé, questions user, silence inter-agent, mandats à métrique — mais aucun ne charge la lane de **reprendre l'initiative** sur ce qui stagne. C'est le trou que cette règle ferme, coordinateurs en premier.

### Demandes user, verbatim

- 2026-11-16 : « ne pas accepter par indécision une situation dégradée ou une issue qui n'avance plus… tâcher à chaque session de cycle d'identifier les points de relâchement qui mériteraient au contraire une relance ».
- 2026-11-30, ~00:03Z : « C'est ton rôle de faire vivre toutes les issues, escalade au global (tous les workspaces doivent en faire autant) et note le en mémoire. On est en face d'une dérive par inaction là ».

### Ce qui n'est PAS une relance (forme longue)

- Recopier le message précédent à l'identique (règle 3).
- Attendre le prochain cycle « pour voir » — c'est le relâchement même.
- Clore ou marquer `[DONE]` un dossier non résolu pour arrêter de le voir.
- Re-scanner en surface au lieu de planifier la session deep (règle 4).
- Laisser dans le corps d'une issue un critère « attend le user » sans entrée au registre (règle 6).

**Mesure fondatrice (règle 6, escalade `ai-01:claudish` du 30/11) :** l'Epic claudish #641 (synchronisation avec le dépôt amont) demandé par le user le 21/10, le 24/10, le 27/10 et le 29/11 ; son critère « verdict explicite du user », posé le 27/10, n'a **jamais été inscrit au registre** — 34 jours sans représentation, pendant que le travail continuait à côté et que l'amont prenait 1 376 commits d'avance.

### Articulation avec les organes existants

| Situation | Organe existant | Ce que cette règle ajoute |
|---|---|---|
| Mon environnement est cassé | `degraded-escalation.md` (`[DEGRADED]`/`[REPAIRED]`) | la relance des escalades **d'autres lanes** que je peux débloquer |
| Question user ouverte | entrée `ASK-USER` de la lane sur le `global` (le registre) | la **relance au-delà de la représentation** (représenter ≠ relancer) |
| Critère d'issue « attend le user » | entrée `ASK-USER` du `global`, forme fermée | l'**inscription au registre** : hors registre, le critère n'existe pas pour la coordination (règle 6) |
| Lane voisine silencieuse | anti-silence 2×`[IDLE]` (intercom) | la relance des **dossiers** de la voisine, pas seulement son signal de vie |
| Métrique dégradée | mandats-résultat (`outcome-mandates.md`) | couvre ce qui n'a **pas** de métrique (issue, arbitrage, dossier) |

**Plafond :** le sweep est l'acte de la lane elle-même — une lane qui ne balaye pas reste invisible de l'extérieur. La règle 2 rend le sweep obligatoire précisément pour que ce qui stagne ait au moins une trace par cycle : relancé, planifié, ou mis en pause.

---

## Amincissement #5039 — éléments retirés de la couche globale

La couche globale (`user-global-claude.md` + les 5 règles de `.claude/configs/rules/`) est passée de 46 235 à 34 461 caractères (47 217 à 35 142 octets ; contenu `git show` des six fichiers, fins de ligne LF, `bff31b04` contre la tête de #5040). Les règles dures y restent ; ce qui suit en a été retiré parce que c'est du récit, une mesure datée ou une provenance. Chaque puce dit où vivait le passage et, quand il n'existait nulle part ailleurs, le reproduit.

### Depuis `user-global-claude.md`

- **Consolider ≠ Archiver** — provenance retirée : « Session 101 : 8+ scripts perdus ».
- **Signature de lane** — date retirée : « (17/11) ».
- **Tool Discipline** — pointeur vers la « matrice de sélection » retiré (elle vit plus haut dans ce fichier : [File Writing — matrice de sélection](#file-writing--matrice-de-sélection)) ; provenances retirées : « #1340 » (large persisted outputs), « #4243 » (attente d'approbation silencieuse en bypass), « 11/10 » (scratch v3) ; le fichier de règle `rules/shell-composite-discipline.md` porte la même règle que le bullet « Bash composé ».
- **Harnais serré** — section retirée de la couche globale le 30/12 : elle répétait `rules/harnais-tightening.md`, chargé dans les mêmes sessions. Ce qu'elle seule portait : `mode: auto-approve` et `outputStyle: Proactive`. Passe 2 : `rules/harnais-tightening.md` §1 est réduit à un renvoi vers « User Arbitration », §3 tient en une ligne ; le développement des trois conséquences vit dans la règle déployée et plus haut : [Harnais serré (15/09, #3657)](#harnais-serré-1509-3657--compléments-relocalisés-2368-round-2).
- **Harness Amplification Control** — provenances retirées : « 15/09, #3657 », « #3647 » ; développements dans [la section du même nom](#harness-amplification-control).
- **User Arbitration** — provenance retirée : « directive 17/11, #4821 » (item 7, consolidation au global). Les éléments #4196 (vue mutualisée) et 09/10 sont plus haut : [Vue mutualisée fin de session](#vue-mutualisée-fin-de-session-4196-forme-a--arbitrage-user-1410).
- **Réponses intermédiaires** — anti-patterns retirés : « tout garder pour le message final » ; « présenter une croyance initiale comme une conclusion vérifiée ». Détail retiré : la conclusion réitérée est « portée par la mémoire de reprise ».
- **MCP Tools** — section [MCP Tools](#mcp-tools) créée : #2306 et les quatre références (`roosync-tools-guide`, `conversation-browser-detailed`, `user-channel-doctrine`, `intercom-v3-mentions`) y vivent en liens.
- **Session Pattern** — mesure retirée : `verify-fleet-manifest.py` « lecture seule, ~0,15 s, #4336 » ; section [Session Pattern](#session-pattern-tout-workspace) créée.
- **SDDD** — phrase retirée : « `Grep` trouve des chaînes exactes ; `codebase_search` trouve des **concepts** et de la documentation dont on ignore les mots. Les deux, pas l'un ou l'autre. »
- **Délégation tier mini** — mesures retirées (les autres sont dans [les mesures](#delegation-tier-mini--les-mesures)) : « fan-out FrogNano-4B, sortie = citations verbatim » ; « 30 shards = 57 369 tokens de prompt là où `grep WARN` est gratuit » ; « coût parent : ~0 contexte + la validation » ; « classe validée = extraction verbatim (sortie = sous-ensemble exact de l'entrée) » ; « rappel mesuré sur logs réguliers uniquement, non garanti sur corpus hétérogène » ; garde-fous « (25-29/10 et 03/11 — récits, chiffres et protocole) » ; « `(fp8 ou FP8)` » ; « grep de rappel, 1 commande » ; « vérificateur compare à la SOURCE (03/11, vllm#348) » ; « grep y est *structurellement* incapable » ; « étiquetage d'un champ structurel (préfixer chaque ligne par son `machine=`, seau « absent » compris) » ; « comptage/agrégation : échecs dès 6 lignes » ; « `agent:"frognano-4b"` : fallback silencieux, mesuré 26/10 » ; « passage de fichiers (canal fichier HS) » ; prérequis « vérifié 31/10, 0 fichier » et « ancrée sur le titre, un motif en clair se compte lui-même — mesuré 2 au lieu de 1 » ; « le fichier est lu au démarrage » ; « sans la copie la machine ne voit jamais cette section — les deux mesurés po-2025 27/10 » ; « la délégation préserve la fenêtre de l'appelant ».
- **Knowledge Preservation** — « amnesie systemique » (intitulé du mandat 20/10) ; « chaque message humain (tape ou envoye en cours de tour) » ; section [Knowledge Preservation](#knowledge-preservation) créée.
- **Passe 2 (liens vers le détail réduits à un seul pointeur en tête)** — chaque `##` du harnais a désormais ici une section de même titre ou de même mot-clé : sections [Terminology](#terminology--consolider--archiver), [Fixing Prompts and Rules — No Pendulum](#fixing-prompts-and-rules--no-pendulum), [MCP Tools](#mcp-tools), [Session Pattern](#session-pattern-tout-workspace) et [Knowledge Preservation](#knowledge-preservation) créées ; « Harnais serré », « User Arbitration », « Réponses intermédiaires », « Stagnation », « SDDD », « Delegation tier mini », « Ping-Pong », « Split-Brain » se retrouvent par mot-clé ; « Conventions » → [Infra d'un autre workspace](#infra-dun-autre-workspace--demander-pas-appliquer) ; « Read Body Before Any Action » → section de même début de titre ; « Délégation tier mini » → [Delegation tier mini — les mesures](#delegation-tier-mini--les-mesures) ; « Tool Discipline » → section [Tool Discipline](#tool-discipline) créée. Mini, justifications retirées en passe 2 : « un merge ne déploie RIEN » (avec les prérequis, [Prérequis machine](#prérequis-machine-geste-dinstallation-une-fois-par-machine)) ; « (nom de modèle, pas d'agent : fallback silencieux) » ; « (seau « absent » compris) ».
- **Ping-Pong Re-arm** — provenances retirées : « #3722 », « #2185 » ; pointeur retiré vers `reference/wake-claude-listener.md` (durabilité #2431, liveness).
- **Split-Brain** — date retirée du titre : « (correction owner 20/10) » ; récit dans [la section du même nom](#split-brain--un-cron-double-dans-la-meme-instance).

### Depuis `.claude/configs/rules/degraded-escalation.md`

- Le récit « Pourquoi » (01→03/11, 6 LIVE / 0 DEAD, 1,18 s) et le verbatim user du 03/11 vivent dans [`reference/degraded-escalation.md`](reference/degraded-escalation.md) § Incident fondateur.
- Rationales retirées : règle 2 — « Rien à calculer, rien à se rappeler pour l'agent sous pression » ; règle 3 — « L'instruction vit dans le mécanisme, pas dans la mémoire de la lane tombée » ; règle 5 — « review ai-01 15/11 : y lire heure/issue re-scopait 27 réparations déjà fermées » (aussi dans la référence, § portée) ; « l'organe imprime ce qu'un `[REPAIRED]` sans portée a fermé dès qu'il en ferme plus d'un ».
- Verrou #5019 : le paragraphe de mesure (quatre passes simultanées, po-2023 30/11, bail 2 h, `ORGAN_LOCK_DIR`, `--no-lock`/`ORGAN_LOCK=0`, rejeu `--dashboard-file` non verrouillant) vit dans la référence § L'organe.
- Exit `1` : « (Windows, PR #4920) » pour la relecture `HKCU\Environment`.

### Depuis `.claude/configs/rules/stagnation-relance.md`

- Tout le récit, les deux verbatims, la liste longue « Ce qui n'est PAS une relance », la mesure fondatrice (#641) et le tableau d'articulation : [Stagnation — relance — récit et articulation](#stagnation--relance--récit-et-articulation).

### Depuis `.claude/configs/rules/uac-dryrun-discipline.md`

- 2a : « plus de la moitié des UAC flotte, constat user 2026-10-07 » ; exemple PS7-only détaillé — `Out-File -Encoding utf8NoBOM` est PS7 seulement, et en 5.1 l'UTF-8 sans BOM s'écrit `[System.IO.File]::WriteAllText($p,$c,(New-Object System.Text.UTF8Encoding($false)))` (aussi dans [File Writing](#file-writing--matrice-de-sélection)) ; incident dans [UAC & Dry-run — cas fondateur](#uac--dry-run--cas-fondateur-2026-10-07).

### Depuis `.claude/configs/rules/shell-composite-discipline.md` et `harnais-tightening.md`

- Shell : mesure retirée « 2-3 agents gelés/jour en flotte (claudish#474 : 49 attentes ≥ 2 min/jour, médiane 121 s) » ; le taux journalier est dans [`reference/bash-composite-guard.md`](reference/bash-composite-guard.md).
- Harnais serré : « #99 : ~105 k tokens/requête dont ~64 % de définitions MCP inline » (détail plus haut, même section) ; incident po-2027 24/10 « repli jamais provisionné, rien détecté pendant des semaines, fallback interdit normalisé (bytesplice JSON) » — dans [`reference/deny-fallback-probe.md`](reference/deny-fallback-probe.md).

### Passe 2 (2026-12-09) — de 35 911 à 28 511 caractères

Deuxième passe de la même campagne : chaque section a été réduite à sa règle impérative et les formulations épinglées par `scripts/testing/unit/user-arbitration-registry.Tests.ps1` ont été conservées mot pour mot (garde vérifiée). Mesure après les deux réparations : `user-global-claude.md` 19 695 -> 17 253 caractères ; les 6 règles de `.claude/configs/rules/` 16 216 -> 11 258 ; total **35 911 -> 28 511** (cible 24 000 **non tenue**, voir ci-dessous). Plafonds du test d'empreinte abaissés dans le même commit (global 19 962 -> 17 700 o, règles 16 745 -> 11 670 o).

**Réparation 1 — revue indépendante (myia-web2, rx#5248) et job `unit-pester`.** La première tête de la passe mesurait 23 870 caractères, mais neuf clauses impératives avaient quitté le porteur — dont les deux épinglées par `harness-amplification-control.Tests.ps1` (« ne jamais poller » ; `session_id` + `parent/sous-agent`) et la réutilisation des lectures du tour. Restaurées dans une forme aussi courte que possible.

**Réparation 2 — revue du porteur de #5039 (myia-ai-01, 09/12).** Règle de la passe : on retire le récit, les attributions et les justifications, **jamais un impératif, ni une définition vers laquelle la tête renvoie**. Restaurées sur demande : le résultat intermédiaire significatif (mandat user 26/09) ; la condition du réflexe entropie (« et qu'aucun outil déterministe ne fait seul ») et « continuer SA tâche » ; le vérificateur (« compare à la SOURCE (journal ET productions), jamais au prompt », « il reçoit la source ») ; « jamais suggéré d'office » (restart) ; « s'arrête après une ou deux tentatives et rapporte » ; la forme sûre de `gh --jq` ; « JAMAIS `git checkout --` » ; les déclencheurs du « seulement sur changement » ; la liste de preuves Q27 ; « le clone principal » ; « jamais sous `%TEMP%\claude\` » ; et, dans les règles, « au démarrage d'une session » (sonde `check-deny-fallback.py`), « aucune quatrième », « porte la dérive », « (`-ArgumentList` ou wrapper) ». La cible de 24 000 caractères n'était atteignable qu'en supprimant des impératifs : la mesure devient le plafond (précédent #4821 — contenu mandaté par le contrat CI et la revue, pas du gras incidentel).

**Accents (mineur myia-web2).** Le porteur retrouve l'orthographe de `main`, accentuée, sauf les quatre littéraux que `user-arbitration-registry.Tests.ps1` et `harness-amplification-control.Tests.ps1` épinglent sans accents (« aucune question a l'arbitrage user n'est posee en cours de session », « comment verifier qu'elle est morte », « repondues », « 3-5 lignes par defaut ») — `main` les porte ainsi pour la même raison.

**De même nature, restaurés en appliquant la règle au reste du porteur** (présents dans le carrier, donc plus listés comme retirés) : Terminology (« de l'ancien script », « dans la cible ») ; Conventions (« même quand le geste paraît évident », « service partagé ») ; Read Body (« sur une issue/PR ») ; Tool Discipline (« jamais `Write` », « jamais `Read` sur un fichier persisté énorme », « chaque dépôt ignore `.tmp/`, `scratchpad_*`, `C:Users*` ») ; Harnais serré (« via MCP `jupyter-papermill` uniquement ») ; Amplification (« quand disponible ») ; User Arbitration (« le rapport final y renvoie », « entre deux sessions », « `ASK-USER` ») ; Réponses intermédiaires (« la conclusion vérifiée reste pour le message final », « conclusion non vue : réitérée au cycle suivant ») ; Windows (puce PS 5.1, commande WSL complète, « `free` ne témoigne pas d'un OOM par swap ») ; MCP Tools (« pas `synthesis` », `conversation-browser-detailed.md`) ; Escalade cross-workspace (« en disant où la suite se passe », « les DM renvoient vers ce point de rendez-vous ») ; SDDD (« code = vérité », « ne pas refaire ») ; Délégation tier mini (moment du réflexe, « rappel sur logs réguliers seulement », « clore par un grep de rappel indépendant … et énumérer les variantes de casse exactes dans le prompt », « partition recomptée contre le corpus », « étiquetage d'un champ structurel », « texte inline seul », « appels bulk uniquement ») ; Knowledge Preservation (chemin de `memory/user-words-journal.jsonl`, « au-delà de 7 jours ») ; Ping-Pong (« pas par timer adaptatif »).

Ce qui a été retiré du carrier et reproduit ici parce qu'il n'existait nulle part ailleurs :

- **User Arbitration** — rationale de l'item 4 retirée : « sans retrait, une question repondue se re-pose indefiniment ». Les seuils de repostage et les localisations de l'item 7, retirés à la première tête, sont de retour dans le porteur (réparation 2).
- **Réponses intermédiaires** — « conclusion non vue : **réitérée** au cycle suivant, sortie dès que le user a réagi » : retiré à la première tête, restauré dans le porteur (réparation 2).
- **Git** — exemple retiré : `Lane: myia-po-2024:roo-extensions` ; postcondition : « ou sauvegarde hors depot (manifeste + empreintes) » restauré après revue, à côté de l'organe ; « le **clone principal** » restauré (réparation 2).
- **Tool Discipline** — la liste de preuves Q27 (arbre propre, HEAD sur origin, aucun lien sortant, archive 7z du non-régénérable) est reproduite dans [Scratch d'agent](#scratch-dagent--emplacement-et-nettoyage) et de retour dans le porteur (réparation 2). Restaurés après revue : « Sorties du harnais : se lisent normalement ; une archive de preservation n'est pas du scratch », « Nettoyer de temps en temps `.tmp/` + scratchpad + `%TEMP%` » et « jamais le workspace ni un parent ».
- **MCP Tools** — « Config : `~/.claude.json` section `mcpServers.roo-state-manager` » (devient « `~/.claude.json` ») ; « pas `synthesis` » et la référence `conversation-browser-detailed.md`, retirés à la première tête, sont de retour dans le porteur (réparation 2).
- **Délégation tier mini** — noms de presets restaurés dans le carrier après revue (`mini-summarizer`, `mini-repo-scan`, `mini-coder-fix`, `mini-web-research`) ; exemple de variante de casse : « `(fp8 ou FP8)` » ; « `subagent_type` inexistant » remplacé par « inerte ».
- **Multi-Machine Ping-Pong** — rationale retiré : « un sub-agent n'a pas les tools, et un timer cree dans sa session mourrait avec lui » ; idem « les deux tirent au meme cycle ». Restaurés après revue : « il ne cherche pas de substituts » et « un worker planifie garde sa tache, sans cron de session par-dessus ». RooSync inter-machines (`roosync_messages(action:"inbox"|"send")`, choix du canal = échelle Q20) restauré dans la section MCP Tools.
- **Split-Brain** — après la réparation 2, « l'une des deux est cachée et non interactive » et « ne pas inventer de cause » étaient revenus dans le porteur ; la correction owner du 20/12 les retire de nouveau, avec « l'owner ne démarre jamais plus d'une instance » (voir § Split-Brain).

### Depuis les règles (passe 2)

- **degraded-escalation** — « Sortie dégradée commitée comme résultat = l'échec que cette règle existe pour empêcher » ; « sinon chaque cycle normal consacrerait la sortie dégradée qu'il vient de produire » ; « une portée qui ne nomme rien ne ferme rien : l'organe liste les escalades lues (`(ouverte)` / `(closee)`) pour re-cibler » ; « si l'exit `1` persiste, la panne est celle du proxy/hôte (jamais un contournement de siège) » ; « deux passes simultanées, po-2023 30/11, bail 2 h, `ORGAN_LOCK_DIR`, `--no-lock`/`ORGAN_LOCK=0` » (verrou #5019, voir § L'organe).
- **uac-dryrun-discipline** — « Pourquoi » retiré : « la disponibilité user est limitée (6 machines x 4-8 workspaces) ; une fenêtre UAC consommée par un script buggé coûte une demi-journée d'attente » ; exemple 2a : `Out-File -Encoding utf8NoBOM` (PS7 seulement, tue le script 5.1 au parse) ; détail « la rapporter comme échec déclenche une seconde fenêtre UAC pour rien » (résumé). Restaurés après revue : « aucun `Read` ni recherche à ce moment », « documenter ce que l'user fait pendant la fenêtre », « quand c'est possible », « un `-WhatIf` sur la cible ne dispense pas de ce run », « plutôt que le déclarer acquis », « (`-ArgumentList` ou wrapper) » (réparation 2, revue ai-01).
- **stagnation-relance** — formes longues de « Ce qui n'est PAS une relance » : « Attendre le prochain cycle « pour voir » — c'est le relâchement même » ; « Clore ou marquer `[DONE]` un dossier non résolu pour arrêter de le voir ». Restaurés à la réparation 2 (revue ai-01) : « Trois sorties valides par point, aucune quatrième » (règle 2) et « Un coordinateur qui constate sans relancer porte la dérive » (règle 5).
- **always-sonnet-subagent** — récit et incident : voir [Always-Sonnet Sub-Agent — le vecteur d'héritage](#always-sonnet-sub-agent--le-vecteur-dhéritage).
- **harnais-tightening** — restaurés après revue : « chargé en différé, activé au besoin via `~/.claude.json` » et « outputs base64, cell IDs, kernelspecs — piégeux » ; restauré à la réparation 2 (revue ai-01, `reference/deny-fallback-probe.md` renvoie à la règle pour le moment de la sonde) : « au démarrage d'une session ». Câblage canonique du repli notebook : « `.mcp.json` local du workspace (gitignoré) + install editable dans le venv + `{"type":"stdio","command":"<venv-python>","args":["-m","papermill_mcp.main"]}` sans drapeau » — dans [`reference/deny-fallback-probe.md`](reference/deny-fallback-probe.md).

---

## Windows / PowerShell Gotchas

La règle (UTF-8 sans BOM, dates UTC, pièges PS 5.1, build WSL borné) vit dans le harnais global — la puce PS 5.1 et la commande WSL complète, déportées ici à la passe 2, y sont de retour depuis la réparation 2 ; le détail reste répété :

- **PS 5.1** : `Join-Path` n'accepte que 2 arguments (préférer `"$a/b/c"`) ; `[Environment]::TickCount64` est absent et rend `$null` **silencieusement** — durée : `[Diagnostics.Stopwatch]::StartNew()` ; boot : `(Get-CimInstance Win32_OperatingSystem).LastBootUpTime` ; jamais `[Environment]::TickCount` (Int32).
- **`Get-Date -Format u`** rend l'heure **locale** suffixée « Z », pas l'UTC : `[DateTimeOffset]::UtcNow` ou `(Get-Date).ToUniversalTime()`.
- **Fins de ligne** : `core.autocrlf = true` ou `.gitattributes` ; Bash et Docker sont sensibles au CRLF.
- **Build lourd** : la commande WSL et la forme Windows vivent dans le harnais global ; mesures et recettes au § « Build lourd — borné » ci-dessus.

## Always-Sonnet Sub-Agent — le vecteur d'héritage

La règle (tout appel `Agent` passe `model: "haiku"`, ou `muse` sans `model`) vit dans `rules/always-sonnet-subagent.md`, nom de fichier gardé pour ne pas laisser l'ancien déployé à côté du nouveau. Récit :

- Incident 2026-08-10 : 8 sub-agents `claude-opus-5` en 12 s sur `myia-po-2024`, tous routés vers native **par héritage du modèle parent** ; le proxy ne les bloque pas, la règle ferme le vecteur côté client.
- Q-37 a (consigne user du 29/10) : le volume va au rôle haiku ; le motif de l'exception, l'héritage, ne change pas.
- Consigne user du 20/12 (~00:05Z, session `myia-po-2025:claudish`, rapportée verbatim par cette lane) : « Globalement, les lanes sous Sonnet devraient utiliser des sous-agents sous Haiku, c'est le sens des choses ». Le défaut « `sonnet` » est **remplacé** par « le tier sous le parent » (Opus/Fable -> `sonnet`, Sonnet ou Haiku -> `haiku`). Mesure qui l'a motivée (registre du hub, 19/12 18:00-24:00Z) : aucun sous-agent haiku sous un parent Sonnet. Le rôle haiku n'est pas servi par le même fournisseur partout (swift local, Luna, MiniMax selon le siège) : la bascule déplace la charge vers ces fournisseurs, suivie côté hub.
- Sans `model`, le sub-agent hérite du parent : un parent opus le fait fuiter en native Anthropic.
- **Essai « Haiku seul »** — consigne user du 27/12/2026 23:17Z, session `myia-po-2025:claudish`, message relu dans la conversation stockée : « Il faut surtout demander à tout le monde de n'utiliser que des sous-agents Haiku, et on verra ce que ça donne avec Minimax ». Elle remplace la consigne du 20/12 et la voie `sol`/`terra`/`luna` « sans condition ». Mesure par claudish vers le 28/12 23:30Z (volumes, échecs, murs), puis le user décide.
- **Règle d'avant l'essai** (v2.7.0, commit `8a33a25cdc`) : le tier sous le parent (Opus/Fable -> `sonnet`, Sonnet/Haiku -> `haiku`), `haiku` pour le volume, `sol`/`terra`/`luna`/`muse` appelés sans `model` ; `opus`/`fable` à trois conditions (raisonnement natif requis, coût approuvé, justification écrite). Retour : annuler la PR de l'essai, puis redéployer `rules`, `agents` et `settings`.

---

## Terminology — "Consolider" != "Archiver"

La règle (3 étapes : analyser, fusionner en citant les numéros de ligne, archiver après vérification) vit dans le harnais global. Provenance : « Session 101 : 8+ scripts perdus » par un déplacement vers `_archives/` sans preuve de préservation.

## Fixing Prompts and Rules — No Pendulum

La règle vit dans le harnais global (supprimer d'abord, remplacer seulement si le retrait laisse un trou réel, ne pas ré-encoder dans le prompt ce qu'un mécanisme automatique traite déjà). Ce fichier illustre la passe #5039 : rien n'y a été remplacé par son opposé, seuls des récits et des redondances ont été retirés.

## Tool Discipline

La règle vit dans le harnais global (Read avant Edit, tests, build + test, large persisted outputs, scratch d'agent). Détails dans ce fichier : [File Writing — matrice de sélection](#file-writing--matrice-de-sélection) et [Scratch d'agent — emplacement et nettoyage](#scratch-dagent--emplacement-et-nettoyage). Les sorties du harnais (`…\tasks\*.output`) se lisent normalement, une archive de préservation n'est pas du scratch : détails dans la section Scratch.

## MCP Tools

Le harnais global porte la règle (dashboard = canal principal, `conversation_browser`, recherche, RooSync, stale host). Références, autrefois liées section par section :

- [`reference/roosync-tools-guide.md`](reference/roosync-tools-guide.md) — inventaire des outils `roo-state-manager`, paramètres du dashboard, scénarios.
- [`reference/conversation-browser-detailed.md`](reference/conversation-browser-detailed.md).
- [`reference/user-channel-doctrine.md`](reference/user-channel-doctrine.md) — échelle Q20 des canaux (6 niveaux).
- [`reference/intercom-v3-mentions.md`](reference/intercom-v3-mentions.md) — mentions v3, crossPost, worktrees auto-detection.
- Dashboard : ne jamais lire `section:"status"` seul (#2306) — c'est un snapshot qui peut être périmé.
- Stale host : [MCP — Stale host memory](#mcp--stale-host-memory).

### Session Pattern (tout workspace)

Règle dans le harnais global. Mesure retirée : `verify-fleet-manifest.py` est une lecture seule (~0,15 s, #4336). Récit de la durabilité du listener et de sa liveness : [`reference/wake-claude-listener.md`](reference/wake-claude-listener.md) (#2431).

## Knowledge Preservation

Règle dans le harnais global (hiérarchie des fichiers, paroles du user). Références : [`reference/user-words-journal.md`](reference/user-words-journal.md) — hook `user-words-journal`, mandat user 20/10 (« amnésie systémique »), journal des messages humains tapés ou envoyés en cours de tour.

---

## Voir aussi

- [`.claude/configs/user-global-claude.md`](../../.claude/configs/user-global-claude.md) — le harnais global lui-même (règles succinctes)
- [`docs/harness/reference/roosync-tools-guide.md`](reference/roosync-tools-guide.md) — inventaire MCP roo-state-manager
- [`docs/harness/reference/conversation-browser-detailed.md`](reference/conversation-browser-detailed.md) · [`docs/harness/reference/sddd-conversational-grounding.md`](reference/sddd-conversational-grounding.md)
- Côté projet, chaque dépôt porte ses propres règles auto-chargées (`.claude/rules/`) : hygiène du harnais à 3 tiers, discipline coordinateur, re-arm des crons expirés.
