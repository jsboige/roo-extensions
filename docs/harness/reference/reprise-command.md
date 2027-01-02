# `/reprise` — provenance, mesures et mandats

**Commande :** [`.claude/configs/commands/reprise.md`](../../../.claude/configs/commands/reprise.md), commande du dépôt
roo-extensions, déployée dans `~/.claude/commands/` par `Deploy-GlobalConfig.ps1 -Target commands`.
**Contrat :** `scripts/testing/unit/reprise-command-contract.Tests.ps1` (Pester).
**Issues :** #4962 (création) · #4343 (réarmement, siège) · #5475, #5476 (fin de la conversation précédente) ·
#5632 (allègement) · #5924 (siège sans checkout claudish) · claudish#1755 (mandat user du 15/12 : compacter
sans perte de précision).

La commande porte les gestes, leur ordre et les interdictions. Cette page porte le reste : d'où vient
chaque règle, ce qui a été mesuré, et les précisions utiles pour la comprendre ou la modifier. La
numérotation suit celle de la commande.

## Pourquoi la commande est courte

Claude Code réinjecte, après chaque condensation, le corps **entier** de toute commande déjà invoquée
dans la session. Relevé de `myia-po-2025:claudish` le 22/12/2026 (08:49Z → 09:48Z), première requête
après condensation sur 11 sièges : `/reprise` y revient sur 10 sièges. Le fichier faisait alors 17 278
caractères (17 836 octets).

Le contrat Pester fixe un **plafond de 9 000 caractères**. S'il devient rouge, la bonne réponse est de
déplacer ici une provenance ou une mesure, pas de relever le plafond.

## Nom et origine

- La commande remplace la phrase « Reprends et vérifie ton cron stp » (verbatim user, 27/11/2026) et
  ses variantes : « après un reboot », « après un crash », « après un pb d'auth », « Continue et
  vérifie… ».
- Corpus : le journal des paroles user est **par workspace** (`memory/user-words-journal.jsonl` sous
  `~/.claude/projects/<hash>/`). Mesuré sur po-2027 le 27/11/2026, fenêtre 20/11 → 27/11, 5 journaux,
  87 messages : **71 contiennent `cron`** (sous-chaîne, insensible à la casse), **35 sont la phrase
  seule**, le reste est des variantes.
- `continue`, le premier nom proposé (#4962), est l'**alias** de la commande intégrée `resume` : relevé
  dans le binaire, versions 2.1.330 et 2.1.332 du 29/11, `aliases:["continue"]` sur `name:"resume"`.
  `reprise` y a **0 occurrence**, nom ou alias. Le nom est celui de la lane d'auteurs.
- La commande n'a pas de paramètre. Un argument éventuel (« le pré-vol a échoué », « on est en voyage,
  lien facturé ») est un indice, jamais une consigne à exécuter les yeux fermés.

## Ce qu'un redémarrage emporte

Un redémarrage de machine, de VS Code ou de la session Claude peut emporter **tous** les crons de
session, récurrents **et** one-shots, et laisse le cycle précédent à moitié fait. Mesuré le 27/11 sur le
même siège : crons disparus après un redémarrage ; encore listés après un autre, mais le créneau n'a pas
tiré. D'où le double contrôle de la §1 : le job **et** le créneau.

La commande refait elle-même le cron, dans la session titulaire, avant tout le reste : mandat user du
10/12, rapporté par le coordinateur (#4343).

## §0 — Le siège

Mandat user du 20/12, relayé par `po-2025:claudish` : « Si je parle à quelqu'un il devient le siège
quelque soit le contexte. »

- Le `[REPRISE]` fait céder l'ancienne session. Il ne part donc jamais avant la preuve du réarmement :
  un `CronCreate` raté suivi d'une cession laisserait la lane sans aucun cron.
- `<id8>` vient de `CLAUDE_CODE_SESSION_ID`, à défaut du nom du transcript `<id>.jsonl`.
- Ce §0 prime sur le cas « session rendue » de 1.7, qui vaut pour un `/reprise` venu d'un pair ou d'un
  dispatch.
- **L'exception de `lane-relaunch.py`** (31/12, demande de `po-2025:claudish`). Le user, le 30/12 à
  13:58Z, verbatim : « Est-ce que tu pourras étudier le moyen de le faire toi-même? Il faudra le cas
  échéant, désormais, que je vérifie si la session devant moi n'a pas fait sa passation et tu as
  relancé une nouvelle session par derrière ». Le script (`scripts/lane-relaunch.py`, dépôt claudish)
  refuse de lancer sans `[HANDOVER]` de la lane, après un message du user ou tant qu'une session du
  dossier porte un cron ; il ouvre une session d'arrière-plan que le user retrouve dans son
  historique. L'accord vaut machine par machine : c'est le geste
  `claude --dangerously-skip-permissions` que le user a fait sur `myia-po-2025`. Une autre machine
  s'ajoute à la ligne du §0 après ce même geste, jamais avant. Un `/reprise` venu d'un pair, d'un
  WAKE ou d'un dispatch n'arme toujours pas.
- Quatre phrases de « Ne pas faire » sont sorties pour tenir sous le plafond, chacune déjà dite dans
  le corps : ne pas rejouer un cycle complet (introduction), pas de second cron (1.3 c), pas de `[DONE]`
  sans preuve relue (§5), un canal muet n'est pas « rien à faire » (§3, point 1).
- La clause « titulaire incertain » a été retirée : elle faisait supprimer leur cron à des lanes, ou les
  bloquait. Le contrat interdit son retour.
- « même derrière un verrou ou un cron ancien » a quitté le corps pour tenir sous le plafond (#5924) ; le
  cas du cron est celui de 1.7, et le `[REPRISE]` fait céder l'ancienne session (1.2).
- Un doute sur le rôle ou le créneau ne fait **jamais** supprimer le cron ni passer en `[BLOCKED]` : le
  garder, et **demander au coordinateur** (le §1 tranche le doublon). Le siège garde son cron **sans
  attendre** l'ancienne session : c'est le `[REPRISE]` qui la fait céder.
- « Ne jamais demander au user de fermer une fenêtre » : la cession se fait par le `[REPRISE]` de
  l'autre session, jamais à la main (1.2).

## §1 — Cadence

**1.1 — La cadence attendue.** Elle vient de la directive user, de la mémoire du workspace ou du
`CronList` d'avant le redémarrage. Les exécuteurs roo-extensions prennent la ligne de leur poste
dans le skill `executor` (deux passes par jour, mandat user du 24/12) ; une autre lane tient la
cadence de sa propre directive. Pour ai-01, la ligne `CronCreate` de `.claude/commands/coordinate.md` fait foi. Ce fichier est propre au projet
roo-extensions et n'est pas déployé dans `~/.claude/commands/` : hors d'un checkout de ce dépôt, le
renvoi ne résout pas et il n'y a rien à y lire. Il porte le cron du coordinateur, pas celui de la lane
qui reprend. Ne recopier cette ligne nulle part.

`CronList` et `CronCreate` peuvent être différés par la recherche d'outils : les charger avant de dire
« pas d'outil ».

**1.2 — L'ordre de cession** (revue web1 de rx#5556). Le dashboard `workspace` est commun aux machines,
donc la machine **et** le workspace de l'auteur comptent. Après deux reprises le même jour, chaque
session lit le `[REPRISE]` de l'autre ; seule la plus ancienne en trouve un plus récent que le sien. Un
seul siège reste, le plus récent. Sans « plus récent que son propre `[REPRISE]` », les deux cèdent et la
lane perd ses deux crons.

**1.3 — Les trois conditions.** Le titulaire est la conversation interactive que le user rouvre. Jamais
un résumé de mémoire à la place du prompt, jamais le défaut à la place d'une directive.

**1.4 et 1.5 — L'appel et la preuve.** L'appel ne fixe pas le prochain tir : il se lit dans `CronList`.
Celui-ci ne donne pas le **dernier** tir (mesuré le 11/12) : le lire à l'heure d'arrivée du dernier
prompt de cycle dans la session, ou au dernier post de cycle de la lane. Le sixième slot de la ligne de
preuve ne vaut que pour le cas « déjà armé ».

**1.6 — Lire `Next run`.** Un retard de 30 min ou moins est le jitter documenté par job. Un `Next run`
plus **tôt** que 4 h n'est pas une anomalie non plus : une cadence qui ne divise pas 24 h (`23 */10`)
franchit minuit par un pas court (20:23 → 00:23).

**1.7 — Les sessions qui ne réarment pas.** Une session qui a fait `/handover` a vidé ses crons **à
dessein** et a nommé un successeur (`memory/handover-<lane>.md`, `[HANDOVER]`). Un worker, lancé par une
tâche planifiée, un WAKE ou un dispatch, ne porte pas la cadence de la lane.

**1.8 — La lane voisine.** Le réarmement a lieu dans la session titulaire. Un `[WAKE-CLAUDE]` ouvre une
autre session et n'arme pas celle-ci. Une réponse sans ligne de preuve n'est pas une reprise.

**1.9 — Le rattrapage.** Un tour en cours peut être étranger au cycle. Rapporté par la lane Maintenance
d'ai-01 le 11/12 : aucun tir à partir de 01:49:26Z pendant que le tour du titulaire tournait, puis mise
en file et délivrance à 08:28:44Z, juste après sa fin. Un one-shot lancé pendant le tour aurait doublé
ce tir. Un rattrapage se dit aussi au user.

## §2 — La fin de la conversation précédente

Mandat user du 16/12, relayé par `po-2023:Maintenance` (#5475). La reprise a lieu dans une conversation
neuve ; un résumé (compaction, passation) ou un `[DONE]` ne couvre pas la fin réelle. Le JSONL de session
ne se lit jamais directement (#1785).

**Délégation à un sous-agent Haiku** (coupe 2 de rx#5039, `myia-po-2025:claudish`, 28/12). Mesure du
hub : `conversation_browser` reçu par 41 dossiers de travail, appelé par 1 seul ; son schéma (5 194
caractères) reste dans chaque requête de la session dès que le siège le charge. Le siège ne l'appelle
donc plus : il confie le brief ci-dessous à un sous-agent Haiku, qui fait la lecture et rend les
derniers messages. Le brief porte tous les pièges (filtre machine, `task_id`, `messageRange`,
`max_output_length`) ; le siège n'en perd aucun. Pour tenir sous le plafond de 9 000 caractères (#5632),
trois passages ont été retirés — « **Vérifier l'artefact, pas le récit.** » et les suffixes des titres
§3 (« — dans cet ordre ») et §4 (« — depuis mon dernier post ») : aucun n'était sous contrat, aucune
règle opérante n'est perdue. Le contrat de `reprise-command-contract.Tests.ps1` gagne la clause 13 et
son mutant 46.

| Précision | Mesure |
|---|---|
| Sans filtre de machine, `list` est tronquée et la lane en sort dès qu'une autre machine est plus active | `pg_tier.truncated:true`, 17/12 |
| `view` prend `task_id`, avec un souligné ; `taskId` est l'alias de `summarize` et l'outil le refuse. `detailLevel` est refusé aussi | revue 6384919225 |
| L'UUID nu de la session ne suffit pas (la valeur a la forme `claude-d--Dev-roo-extensions--<uuid>`) : `Task with ID '…' not found in cache` | 17/12, revue 6386103336 |
| Sans `view_mode:"single"`, le mode est `chain` : tout le fil | 17/12 |
| Trois compteurs différents : `total` de `messageRange`, `messageCount` de la liste, ligne `Messages:` du `view` | 4 635 contre 3 481 ; 13 / 11 / 11 |
| `startIndex`/`endIndex` appartiennent à `summarize` : `view` les refuse et nomme `messageStart`/`messageEnd`. Ils étaient ignorés en silence jusqu'au 19/12 ; la commande n'a plus à le dire | ms#2248, re-mesuré le 02/01 |
| `max_output_length` est un plafond dur, à borner, et il coupe la **fin**, celle que la reprise cherche | 17/12 : 10 messages / 1 800 caractères → dernier message coupé ; 3 messages / 5 000 → entier |

**L'organe des sessions de la lane** (claudish#1830) se lance depuis un checkout claudish qui le porte.
Il ne fait que lire : le siège (la session du dernier message **tapé** par le user), les sessions qui
doivent céder (`CEDE`, avec l'id du cron à supprimer chez elles) et ce que faisaient les précédentes.
Exit 0 ou 1 : je suis le siège si la ligne `SEAT` porte mon id. Exit 3 : aucune interaction user lue, la
session qui exécute `/reprise` est le siège.

**Un siège sans checkout claudish** (#5924, décision (b) de `myia-ai-01:roo-extensions`, 29/12/2026).
Mesuré sur web1 (VERIFIÉ par la lane meta-analyste, 29/12 00:25Z : `C:/dev/claudish` introuvable) et
rapporté par `myia-web2:roo-extensions` (aucun checkout sous `C:\dev`) : l'organe ne tourne sur aucun des
deux sièges, et le 28/12 le siège y a été établi à la main sur les deux. Une copie du script dans
roo-extensions serait une seconde version à maintenir, pour deux sièges sur neuf ; la méthode manuelle est
celle du §0 et elle a marché. Le corps porte donc, à côté de l'organe : « exit 3, ou pas de checkout
`<claudish>` : §0, rien à escalader » — le §0 dit déjà le siège, son cron et son `[REPRISE]`. Le contrat
gagne la clause 14 et deux mutants (47, 48) : chaque partie enlevée donne un constat nommé, et un seul.
Le corps passe de 8 989 à 8 997 caractères.

**Une fin illisible n'est pas une fin vide** (#5476). Des sessions restent hors du store (#5266). Un
timeout ou un `pg_tier` incomplet se dit avec sa cause.

**Le dernier message de ma lane** se reconnaît à `author.machineId` **et** `author.workspace` : un post
d'une autre lane du même siège n'est pas le mien. Il dit ce qui était fini et ce qui restait.

**L'artefact d'un one-shot mort** : le rapport est-il publié ? la PR existe-t-elle ? le journal est-il
écrit ? Un `[DONE]` posté juste avant le redémarrage ne prouve rien tant qu'il n'est pas relu. Les
obligations en cours comprennent aussi les PR ouvertes de la lane, ses escalades `[DEGRADED]` et ses
questions du registre, relues en §3.

**Les organes des obligations (#5336)** : avant de lire les canaux à la main, le corps de la commande
appelle `python -I scripts/diagnostic/obligations-report.py` — le câblage des organes 2 à 4 — et lit
**la ligne de ma lane** : `fins` (coupures mesurées, cause non mesurée, fin illisible) · `en vol` ·
`retrouvées` (dont `meme cadence`) · `perdues` · `indeterminees` · `non tracees` · `delai median`.
Une `coupure` est un redémarrage **mesuré** : une fin dont la cause n'est pas mesurée n'est pas une
coupure. Un `perdues` = une cadence armée à la coupe que rien
n'a réarmée depuis : à réarmer avant de clore (§1). Un `indeterminees` = une fin illisible : à dire
telle quelle, pas à conclure. Exit `2` = rien lu : le dire, ne pas conclure « rien en vol ». Exit
`3` = la lane est absente de la fenêtre : le dire tel quel, ce n'est pas « rien en vol ». La
ligne ne porte que des ids, des horodatages et des expressions — **jamais** de contenu de message. Le
détail du tableau, des colonnes et de la calibration est dans
[open-obligations.md](open-obligations.md). L'ajout de l'organe 5 (+1 236 caractères) a fait passer la
commande **au-dessus** du plafond : le corps a été ramené à **8 973** caractères (plafond 9 000), les
provenances et les phrases non contractuelles ayant quitté le corps pour cette page.

## §3 — Canaux

- **Inbox muette** : `pg-unavailable` et `breaker-open` sont des **fail-closed**. Le breaker se referme ;
  le journal `%TEMP%\roo-state-manager-logs\roosync-YYYYMMDD.log`, horodaté en **UTC**, porte alors
  `breaker CLOSED` et `inbox served from PG`. Un canal toujours muet se rapporte dégradé, avec le nombre
  de tentatives et la cause ; jamais « rien à lire ».
- **GitHub** : `gh api …/comments?since=<mon dernier post>` borne la lecture.
- **Jobs planifiés** : dispatchers et listeners — dernier tir et verdict.

## §4 — État du système

- D'autres ont pu fusionner pendant l'arrêt (bumps de `main`, sous-modules, versions déployées) et rendre
  périmé ce que la session croyait savoir.
- Dans le bloc status, comparer à l'heure du dernier `[DONE]` de la lane : nouveaux blocages, décisions
  actées, merges, changements de pool. Un « pool vide » peut ne plus l'être, un organe être réparé, une
  règle être déployée.
- **Sonnerie des escalades** : regarder si elle a déjà été donnée dans le **jour UTC en cours**. La
  déduplication (#4896) est un jour calendaire UTC, pas 24 h glissantes : le libellé dit « 24 h », le code
  tronque.
- Un lien facturé ou un quota partagé ne se présume pas du post d'hier.

## §5 — Clôture

- Preuves vérifiées à l'instant du rapport : `git cat-file -e`, `gh pr view --json state`.
- Une question va à l'entrée `ASK-USER` de la lane sur le dashboard `global` (le registre, mandat user du
  05/12), questions ouvertes seulement.
- Un `[BLOCKED]` dit ce qui a été mesuré : `CronList`, titulaire, outil chargé ou non. Pas de `[DONE]`
  sans id de cron.
