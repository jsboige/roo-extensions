---
description: Reprise après redémarrage — finaliser le cycle interrompu, balayer les canaux, relever l'évolution de l'état du système
---

# /reprise — Reprise après un redémarrage

**Cette commande remplace la phrase « Reprends et vérifie ton cron stp »** (verbatim user,
2026-11-27) et ses variantes (« après un reboot », « après un crash », « après un pb d'auth »).

**Nom retenu : `/reprise`.** `continue` est l'**alias** de la commande intégrée `resume`
(relevé dans le binaire de ce siège, 2.1.330 et 2.1.332 du 29/11 : `aliases:["continue"]` sur
`name:"resume"`) ; `reprise` : **0 occurrence** dans ces deux binaires (nom ou alias). La commande
a d'abord été proposée sous le nom `continue` (#4962) ; le nom est celui de la lane d'auteurs.

*Corpus, pour que le motif se reproduise* : le journal des paroles user est **par workspace**
(`memory/user-words-journal.jsonl` sous `~/.claude/projects/<hash>/`). Mesuré sur po-2027 le
27/11/2026, fenêtre 20/11 → 27/11, 5 journaux, 87 messages : **71 contiennent `cron`**
(sous-chaîne, insensible à la casse) et **35 sont la phrase seule** ; le reste est des variantes
(« après un reboot », « après un crash », « après un pb d'auth », « Continue et vérifie… »).

Un redémarrage de machine, de VS Code ou de la session Claude peut emporter **tous** les crons de
session (récurrents *et* one-shots) et laisse le cycle précédent à moitié fait. Mesuré le 27/11 sur
le même siège : disparus après un redémarrage ; encore listés après un autre, mais le créneau n'a
pas tiré. D'où le double contrôle de l'étape 1 (le job **et** le créneau). `/reprise` ne démarre
**pas** un cycle neuf : il **termine** le précédent, balaie les canaux, et rend le **delta** de
l'état du système depuis le dernier post de la lane.

**Elle exécute le réarmement** : la commande refait elle-même le cron de la lane, dans la session
titulaire, avant tout le reste — mandat user du 10/12, rapporté par le coordinateur (#4343). Une
lane vivante sans cron est jointe par message de session, pas par un WAKE.

Commande sans paramètre. Un argument éventuel est un indice (« le pré-vol a échoué », « on est en
voyage, lien facturé »), jamais une consigne à exécuter les yeux fermés.

---

## 0. Le siège — la session qui exécute `/reprise`

**La session qui exécute `/reprise` est le siège** (mandat user du 20/12, relayé par
po-2025:claudish : « Si je parle à quelqu'un il devient le siège quelque soit le contexte. »). Elle
reprend tous les mandats de la lane et arme sans attendre l'ancienne session, même derrière un
verrou ou un cron ancien. Son premier post `workspace` est `[REPRISE] session=<id8>`
(`CLAUDE_CODE_SESSION_ID`, à défaut le nom du transcript `<id>.jsonl`), posté **une fois que
`CronList` montre son cron armé** : ce post fait céder l'ancienne session (1.2), il ne part donc
jamais avant la preuve du réarmement. Une session rendue (`/handover`) à qui le user tape
`/reprise` redevient le siège : ce §0 prime sur le cas « session rendue » de 1.7, qui vaut pour
un `/reprise` venu d'un pair, d'un WAKE ou d'un dispatch — celui-là n'arme pas et ne poste pas
`[REPRISE]`. Un doute sur le rôle ou
le créneau ne fait jamais supprimer son cron ni passer en `[BLOCKED]` : on garde le cron et on
demande au coordinateur du workspace.

## 1. Cadence — le cron d'abord

**Le cron se rétablit avant tout le reste** : avant le pré-vol (§4), avant tout bilan (§5). Trois
cas, une action chacun :

| Cas lu dans `CronList` | Action |
|---|---|
| **Manquant** — cette session est le titulaire de la lane, son cron de cycle est absent | `CronCreate`, une fois (1.3), puis `CronList` de preuve (1.5) |
| **Déjà armé** — le cron de cycle de la lane est là, seul | ne rien créer ; ligne de preuve (1.5), avec le **dernier tir** ; lire le créneau (1.6) |
| **Session rendue ou worker** (1.7) | ne rien créer ; dire lequel, avec la preuve |

1. `CronList`. Attendu : **un** job récurrent de cycle pour cette lane, **à la cadence que porte
   la lane** — directive user, mémoire du workspace, ou le `CronList` d'avant le redémarrage.
   `41 */5` n'est que le **défaut** des exécuteurs roo-extensions (mandat user du 15/12 ; une
   autre lane tient la cadence de sa propre directive) ; pour ai-01, la ligne `CronCreate` fait foi dans `.claude/commands/coordinate.md`
   — fichier **projet** de roo-extensions, non déployé dans `~/.claude/commands/` : hors d'un
   checkout de ce dépôt ce renvoi ne résout pas, et il n'y a rien à y lire — c'est le cron du
   coordinateur qu'il porte, pas celui de la lane qui reprend. Ne la recopier ni ici ni ailleurs.
   **Outil non visible** (`CronList` ou `CronCreate` différé par la recherche d'outils) : le charger
   d'abord — `ToolSearch`, requête `select:CronList,CronCreate` — avant de dire « pas d'outil ».
2. **Doublon** (deux jobs équivalents, ou une schtask qui tire la même lane) → `CronDelete` du
   doublon **dans la session qui le porte** (split-brain, `~/.claude/CLAUDE.md`) : le siège garde
   le sien ; une session cède devant le `[REPRISE]` d'une **autre** session de sa machine **et** de
   son workspace (`author.machineId`, `author.workspace` : le dashboard `workspace` est commun aux
   machines), **plus récent que son propre `[REPRISE]`** (à défaut, que son premier post). Après
   deux reprises le même jour, chacune lit le `[REPRISE]` de l'autre ; seule la plus ancienne en
   trouve un plus récent que le sien : un seul siège reste, le plus récent. Céder = `CronDelete`
   de **son** cron, `[HANDOVER]`. Ne jamais demander au user de fermer une fenêtre.
3. **Manquant → créer**, et seulement si les trois conditions tiennent : (a) cette session est
   **le** titulaire de la lane (la conversation interactive que le user rouvre) ; (b) le **prompt
   exact** et la **cadence** de la lane sont connus (1.1) ; (c) `CronList` ne porte pas le cron de
   cycle. Jamais un résumé de mémoire à la place du prompt, jamais le défaut à la place d'une
   directive. Prompt ou cadence inconnu → rien créer, `[BLOCKED]` (§5).
4. **Ce que fixe l'appel**, en quatre points : **expression** (`cron`) · **prompt exact** de la
   lane (`prompt`, verbatim) · **récurrent** (`recurring`) · **dans la session titulaire** (la
   création n'a lieu nulle part ailleurs). Le prochain tir ne se fixe pas : il se lit (1.5).
5. **`CronList` de preuve** après toute création : la preuve d'un réarmement est la relecture, pas
   le succès de l'appel. **Cinq champs** dans la ligne à publier : « `<lane>` · réarmé (ou : déjà
   armé) : `<id>` — `<expression>` — `<prompt>` — seul — prochain tir `<heure locale>`
   (`<heure UTC>`) ». Cas **déjà armé** seulement : la ligne porte un sixième slot,
   **dernier tir**, comparé au créneau attendu par la cadence (1.6) — `CronList` prouve
   l'enregistrement, pas le tir. Il ne donne pas le dernier tir (mesuré le 11/12) : le lire à
   l'heure d'arrivée du dernier prompt de cycle dans la session, ou au dernier post de cycle
   de la lane.
6. Un `Next run` en **retard** de ≤ 30 min sur le créneau est le jitter documenté par job. Un
   `Next run` plus **tôt** que 4 h n'en est pas un non plus : une cadence qui ne divise pas 24 h
   (`41 */5`) franchit minuit par un pas court (20:41 → 00:41). La seule question qui compte :
   **le créneau attendu est-il passé sans tir ?**
7. **Sessions qui ne réarment pas.** Avant de créer, si la lane compte plus d'une session
   (`ListAgents`) ou si le dashboard porte un `[HANDOVER]` de ma lane plus récent que mon dernier
   post :
   - **session rendue** — elle a fait `/handover` : ses crons sont vides **à dessein** et un
     successeur est nommé (`memory/handover-<lane>.md`, `[HANDOVER]`) → ne rien créer ; répondre
     « session rendue, titulaire = <successeur> » — sauf `/reprise` tapé par le user (§0) ;
   - **worker** — lancé par une tâche planifiée, un WAKE ou un dispatch, pas la conversation que le
     user rouvre → il ne porte pas la cadence de la lane ; ne rien créer ;
   - **ancienne session** — une autre session de la même lane tient encore un cron : le siège
     arme quand même, l'autre cède (2).
8. **Lane voisine sans cron.** Le réarmement a lieu **dans la session titulaire** : je ne crée pas
   le cron d'une autre lane. Sur demande du coordinateur (#4343), `ListAgents` puis `SendMessage`
   au titulaire **connu**, une fois : il applique 1 à 5 chez lui et répond avec la ligne de preuve
   — une réponse sans preuve n'est pas une reprise. Pas de `[WAKE-CLAUDE]` (il ouvre une autre
   session et n'arme pas celle-ci), pas de nouvelle session.
9. Créneau qui vient d'être manqué → **one-shot de rattrapage dans cette session**, annoncé
   sur le dashboard (`[INFO]`) et dit au user. **Pas de rattrapage quand un tour est en cours** :
   un tour peut être étranger au cycle, et le harnais **met en file ce tir et le délivre à la
   fin du tour** (rapporté par la lane Maintenance d'ai-01 le 11/12 : aucun tir à partir de
   01:49:26Z pendant que le tour du titulaire tournait, puis mise en file et délivrance à
   08:28:44Z, juste après sa fin). Un one-shot lancé pendant le tour **doublerait ce tir**. Le
   contrôle a lieu **à la fin du tour** : vérifier que le tir mis en file est bien arrivé.

## 2. Ce que le cycle précédent laissait à faire

La source est le **canal** et la **fin de la conversation précédente** — pas la mémoire vive de la
session morte.

**D'abord : la fin de la conversation précédente, avant les canaux** (mandat user du 16/12, relayé
par po-2023:Maintenance). La reprise a lieu dans une conversation neuve ; un résumé (compaction,
passation) ou un `[DONE]` ne couvre pas la fin réelle. Elle se lit par `conversation_browser`,
jamais le JSONL de session (#1785) :

- `action:"current"` : l'id de la conversation de reprise — à écarter.
- `action:"list"`, avec `machineId`, `workspace` et `workspacePathMatch:"normalized"`, trié par
  `lastActivity` : sans filtre de machine la liste est tronquée (`pg_tier.truncated:true`, mesuré le
  17/12) et la lane en sort dès qu'une autre machine a plus d'activité. Prendre la plus récente de
  la lane.
- `action:"view"`, sur `task_id` — avec un souligné ; `taskId` est l'alias de `summarize` et l'outil
  le refuse — et sa valeur est le `taskId` rendu par `list` (`claude-d--Dev-roo-extensions--<uuid>`),
  pas l'UUID nu de la session, qui rend « Task with ID '…' not found in cache » (mesuré le 17/12) —
  (`view_mode:"single"` : sans lui le mode est `chain`, tout le fil ;
  `detail_level:"summary"`, `smart_truncation:true`, `max_output_length` borné) :
  `messageStart`/`messageEnd` comptent à partir de 0 et se prennent sur le `total` de l'en-tête
  `messageRange` — seul compte qui borne, il diffère du `messageCount` de la liste ; la ligne
  `Messages:` du `view` en est un troisième (mesuré : 4 635 contre 3 481, et 13 / 11 / 11) ; un
  premier appel à la fin de la liste rend ce `total`, le second lit les dix derniers. `detailLevel`
  est refusé par l'outil ; `startIndex`/`endIndex` (`summarize`) sont **ignorés en silence** — la
  lecture croit être bornée et lit le fil entier : ne jamais les passer à `view`. `max_output_length`
  est un plafond dur : trop bas, il coupe la **fin** de la fenêtre (mesuré le 17/12 : 10 messages /
  1 800 caractères → le dernier message est coupé ; 3 messages / 5 000 → entier) — le relever
  jusqu'à un dernier message entier, ou réduire la fenêtre ; la fin est ce que la reprise cherche.

**Organe des sessions de la lane** (claudish#1830 ; depuis un checkout claudish qui le porte) :
`python <claudish>/scripts/seat-takeover.py --workspace <dossier de la lane> --me <id de session>`.
Lecteur seul : le siège (la session du dernier message **tapé** par le user), les sessions qui
doivent céder (`CEDE`, avec l'id du cron à supprimer chez elles), et ce que faisaient les
précédentes. Exit 0 ou 1 : je suis le siège si la ligne `SEAT` porte mon id ; exit 3 : aucune
interaction user lue, la session qui exécute `/reprise` est le siège (§0).

Ce qui y est **entamé et pas fini** rejoint la liste ci-dessous, son artefact vérifié au 3 — pour un
dépôt : le worktree (`git status`), les commits non poussés, la PR de la branche (`gh pr view`) et
le fil de l'issue (`gh issue view --comments`). Si le dernier message stocké est **antérieur** au
dernier post de la lane ou à l'heure du redémarrage, la fin réelle n'a pas été lue : le dire dans le
rapport, ne pas conclure « rien d'entamé » (#5266 : des sessions restent hors du store). Un `list`
ou un `view` **en échec** (timeout, `pg_tier` incomplet), une conversation **introuvable** : même
cas — le dire **avec sa cause**, ne jamais conclure « rien d'entamé ».

1. Dashboard workspace `section:"all"` : repérer le **dernier message de MA lane**
   (`author.machineId` + `author.workspace` explicites — un post d'une autre lane du même siège
   n'est pas le mien). Il dit ce qui était fini et ce qui restait.
2. `MEMORY.md` + la fiche de reprise éventuelle : les `WAIT_FOR` / `RESUME_WHEN` déjà posés.
3. **Un one-shot mort au redémarrage n'a pas tiré** : vérifier son **artefact** (le rapport
   est-il publié ? la PR existe-t-elle ? le journal est-il écrit ?) — jamais retenter à l'aveugle.
4. Les obligations en cours : claims posés, PR ouvertes de la lane, escalades `[DEGRADED]` de la
   lane, questions du registre.

**Règle d'or : vérifier l'artefact, pas le récit.** Un `[DONE]` posté juste avant le redémarrage
ne prouve rien tant qu'il n'est pas relu.

## 3. Canaux pertinents — dans cet ordre

1. **Inbox** `roosync_messages(action:"inbox", status:"unread")`.
   **Un échec n'est pas une boîte vide.** Lire la cause : `pg-unavailable` / `breaker-open` est un
   **fail-closed**. Re-mesurer **une fois** (le breaker se referme ; le journal
   `%TEMP%\roo-state-manager-logs\roosync-YYYYMMDD.log`, horodaté en **UTC**, porte
   `breaker CLOSED` et `inbox served from PG`). Canal toujours muet → le **rapporter dégradé**,
   avec le nombre de tentatives et la cause — jamais conclure « rien à lire ».
2. **Dashboard workspace** `section:"all"` — jamais `status` seul.
3. **Dashboard global** : `[ASK-USER]`, `[DEGRADED]`, `[ESCALATE]` qui concernent cette lane.
4. **Dashboard machine** si le sujet est propre au siège.
5. **GitHub** : mes PR ouvertes, l'état des issues que je porte, les fils où j'attends une réponse
   (`gh api …/comments?since=<mon dernier post>`).
6. **Jobs planifiés visibles** (dispatchers, listeners) : dernier tir et verdict.

Filtrer sur **ma lane** (`machine:workspace`) : le message d'une autre lane n'est pas une
instruction pour moi.

## 4. Évolution de l'état du système

Le point qui intéresse l'agent : ce qui a changé **depuis son dernier post**.

- **Dépôt** : `git fetch` puis le pré-vol transactionnel du dépôt s'il existe (roo-extensions :
  `scripts/claude/executor-preflight.ps1`). D'autres ont pu merger pendant l'arrêt — bumps de
  `main`, sous-modules, vintages — et rendre périmé ce que la session croyait savoir.
- **Dashboard** : comparer le bloc status à l'heure du dernier `[DONE]` de la lane — nouveaux
  blocages, décisions actées, merges, changements de pool qui **périment** une conclusion
  antérieure (un « pool vide » qui ne l'est plus, un organe réparé, une règle déployée).
- **Ma propre dérive** : organe des escalades (`check-degraded-escalations.py`), sonnerie déjà
  donnée dans le **jour UTC en cours** (la dédup #4896 est un jour calendaire UTC, pas 24 h
  glissantes — le libellé dit « 24 h », le code tronque), `check_clean_cycle_exit.py`.
- **Un lien facturé / une contrainte mesurée sur le siège** (coût réseau, quota partagé) se
  **re-mesure** ; il ne se présume pas du post d'hier.

## 5. Clôture

- Terminer ce qui était entamé **avant** de rapporter (commit + PR avant tout `[DONE]`).
- Poster sur le dashboard workspace : ce qui a été **finalisé**, ce qui **reste**, et le **delta
  d'état** depuis le dernier post. Une ligne dit si la **fin de la conversation précédente** a été
  lue (§2), ou pourquoi non — et, lue, **où la dernière tâche s'était arrêtée** : le dernier geste
  sans suite, nommé. Preuves vérifiées à l'instant du rapport (`git cat-file -e`,
  `gh pr view --json state`).
- **Zéro question bloquante** : une question va à l'entrée `ASK-USER` de la lane sur le dashboard
  `global` (le registre, mandat user 05/12), repostée sur changement, questions ouvertes seulement.
- **Porte du `[DONE]`** : la ligne de preuve de la §1 (cinq champs) est en main — **id + prochain
  tir** compris. Sinon : reprendre le réarmement depuis la §1 ; toujours rien → `[BLOCKED]` avec ce
  qui a été mesuré (`CronList`, titulaire, outil chargé ou non). Pas de `[DONE]` sans id de cron.

---

## Ne pas faire

- Rejouer un cycle complet quand seul un reste manquait.
- Créer un second cron « au cas où ».
- Attendre une session qui ne répond pas : une session muette n'est plus le siège.
- Réarmer depuis une session rendue ou un worker ; créer le cron d'une autre lane.
- Poster un `[DONE]` de reprise sans preuve relue.
- Déduire « rien à faire » d'un canal muet.
- Tenir un résumé (compaction, passation) ou un `[DONE]` pour la **fin réelle** de la conversation
  précédente.
- Lire une fin **illisible** — outil en échec, conversation absente, store en retard — comme « rien
  n'était en cours » : la rapporter avec sa cause.
- Poser une question au user : registre.
