---
description: Reprise après redémarrage — finaliser le cycle interrompu, balayer les canaux, relever l'évolution de l'état du système
---

# /reprise — Reprise après un redémarrage

`/reprise` **réarme** le cron de la lane, **termine** le cycle précédent, balaie les canaux et rend le
**delta** d'état ; elle ne démarre **pas** un cycle neuf. Un argument est un indice, pas une consigne.
Mesures et mandats : `docs/harness/reference/reprise-command.md` (roo-extensions).

## 0. Le siège

**La session qui exécute `/reprise` est le siège** : elle reprend tous les mandats de la lane et arme
sans attendre l'ancienne session. Son premier post
`workspace` est `[REPRISE] session=<id8>` (`CLAUDE_CODE_SESSION_ID`, à défaut le nom du transcript),
posté **une fois que `CronList` montre son cron armé** : ce post fait céder l'ancienne (1.2).
Une session rendue (`/handover`) à qui le user tape `/reprise` redevient le siège ; un `/reprise`
venu d'un pair, d'un WAKE ou d'un dispatch — celui-là n'arme pas et ne poste pas `[REPRISE]`. Un doute
sur le rôle ou le créneau ne fait jamais supprimer son cron ni passer en `[BLOCKED]` : le garder,
demander au coordinateur.

## 1. Cadence — le cron d'abord

**Avant tout le reste** : avant le pré-vol (§4), avant tout bilan (§5).

| Cas lu dans `CronList` | Action |
|---|---|
| **Manquant** — cette session est le titulaire, le cron de cycle est absent | `CronCreate`, une fois (1.3), puis `CronList` de preuve (1.5) |
| **Déjà armé** — le cron de cycle est là, seul | ne rien créer ; ligne de preuve (1.5) ; lire le créneau (1.6) |
| **Session rendue ou worker** (1.7) | ne rien créer ; dire lequel, avec la preuve |

1. `CronList`. Attendu : **un** job de cycle, **à la cadence que porte la lane** (directive user,
   mémoire, `CronList` d'avant). Exécuteurs roo-extensions : ligne du poste, skill `executor` ; ai-01 : ligne
   `CronCreate` de `.claude/commands/coordinate.md`, ne pas la recopier. **Outil non visible** : `ToolSearch`,
   `select:CronList,CronCreate`.
2. **Doublon** (deux jobs, ou une schtask sur la même lane) → `CronDelete` **dans la session qui le
   porte** : le siège garde le sien. Une session cède devant le `[REPRISE]` d'une **autre** session de
   sa machine **et** de son workspace (`author.machineId`, `author.workspace`),
   **plus récent que son propre `[REPRISE]`** (à défaut, que son premier post) : `CronDelete` de
   **son** cron, `[HANDOVER]`. Ne jamais demander au user de fermer une fenêtre.
3. **Manquant → créer**, et seulement si les trois conditions tiennent : (a) cette session est **le**
   titulaire ; (b) **prompt exact** et **cadence** connus (1.1), jamais un résumé ni le défaut à leur
   place ; (c) `CronList` ne porte pas ce cron. Prompt ou cadence inconnu → `[BLOCKED]`.
4. **Ce que fixe l'appel** : **expression** (`cron`) · **prompt exact** (`prompt`, verbatim) ·
   **récurrent** (`recurring`) · **dans la session titulaire**.
5. **`CronList` de preuve** après toute création, pas le succès de l'appel.
   **Cinq champs** dans la ligne à publier : « `<lane>` · réarmé (ou : déjà armé) : `<id>` —
   `<expression>` — `<prompt>` — seul — prochain tir `<heure locale>` (`<heure UTC>`) ». Déjà armé :
   la ligne porte un sixième slot, **dernier tir** (dernier prompt ou post de cycle), comparé au
   créneau attendu — `CronList` prouve l'enregistrement, pas le tir.
6. `Next run` en retard de ≤ 30 min : jitter. La question : **le créneau attendu est-il passé sans
   tir ?**
7. **Plus d'une session** (`ListAgents`), ou un `[HANDOVER]` de ma lane plus récent que mon post :
   - **session rendue** (`memory/handover-<lane>.md`) → ne rien créer, répondre « session rendue,
     titulaire = <successeur> », sauf `/reprise` tapé par le user (§0) ;
   - **worker** (tâche planifiée, WAKE, dispatch) → ne rien créer ;
   - **ancienne session** avec un cron → le siège arme quand même, l'autre cède (2).
8. **Lane voisine sans cron** : à la demande du coordinateur, `ListAgents` puis `SendMessage` au
   titulaire **connu**, une fois ; il applique 1 à 5 et répond par la ligne de preuve.
   Pas de `[WAKE-CLAUDE]`, pas de nouvelle session.
9. Créneau manqué → **one-shot de rattrapage dans cette session**, annoncé (`[INFO]`) et dit au user.
   **Pas de rattrapage quand un tour est en cours** : le harnais **met en file ce tir et le délivre à
   la fin du tour**, un one-shot lancé pendant le tour **doublerait ce tir**. Contrôle
   **à la fin du tour** : vérifier que le tir mis en file est bien arrivé.

## 2. Ce que le cycle précédent laissait à faire

La source est le **canal** et la **fin de la conversation précédente**.

**D'abord : la fin de la conversation précédente, avant les canaux**, par un sous-agent Haiku qui
appelle `conversation_browser` et rend ces messages verbatim, jamais le JSONL de session :

- `action:"current"` : la conversation de reprise — à écarter.
- `action:"list"`, avec `machineId`, `workspace` et `workspacePathMatch:"normalized"`, trié par
  `lastActivity` (sans filtre de machine la liste est tronquée et la lane en sort) : la plus récente.
- `action:"view"`, sur `task_id` (`taskId` est refusé) ; sa valeur est le `taskId` rendu par `list`,
  pas l'UUID nu de la session. `view_mode:"single"`, `detail_level:"summary"`,
  `smart_truncation:true`, `max_output_length` borné (5 000) — trop bas, il coupe la **fin** de la
  fenêtre : le relever jusqu'à un dernier message entier, ou réduire la fenêtre.
  `messageStart`/`messageEnd` partent de 0 et se prennent sur le `total` de `messageRange` —
  seul compte qui borne, il diffère du `messageCount` de la liste : un appel rend ce `total`, le second
  lit les dix derniers. `startIndex`/`endIndex` (`summarize`) sont **ignorés en silence**.

Ce qui y est **entamé et pas fini** rejoint la liste, artefact vérifié : le worktree (`git status`),
les commits non poussés, la PR de la branche (`gh pr view`) et le fil de l'issue
(`gh issue view --comments`). Dernier message **antérieur** au dernier post de la lane ou au
redémarrage : la fin réelle n'a pas été lue : le dire dans le rapport, ne pas conclure. Un `list`
ou un `view` **en échec** (timeout, `pg_tier` incomplet), une conversation **introuvable** : même cas — le dire
**avec sa cause**, ne jamais conclure « rien d'entamé ».

`python <claudish>/scripts/seat-takeover.py --workspace <dossier> --me <id de session>` nomme le siège
(`SEAT`) et qui cède (`CEDE`) ; exit 3, ou pas de checkout `<claudish>` : §0, rien à escalader.

**Les organes des obligations d'abord (#5336).** Avant de lire les canaux à la main, laisse trois
organes dire ce que la **dernière coupe** a laissé en vol : une cadence récurrente armée à la coupe, et
pour chacune la preuve d'un réarmement. Depuis un checkout roo-extensions (chemin complet si la session
n'y est pas) :

```bash
D=.tmp/reprise-obligations
mkdir -p $D
python -I scripts/diagnostic/open-obligations.py --json $D/obligations.json
python -I scripts/diagnostic/channel-trace.py --obligations $D/obligations.json --json $D/traces.json
python -I scripts/diagnostic/lost-work.py --obligations $D/obligations.json --traces $D/traces.json
```

La ligne de **ta** lane (`<machine>:<workspace>`) dans la table : `cuts`, `in flight`, `recovered` (dont
`same prompt`), `lost`, `indet.`. Un **`lost`** sur ta lane = une cadence armée à la coupe que rien
n'a réarmée depuis : à réarmer avant de clore (§1). Un **`indet.`** = une fin illisible : à dire telle
quelle, pas à conclure. Exit `2` = rien mesuré : le dire, ne pas conclure « rien en vol ». La table ne
porte que des ids, des horodatages et des expressions — jamais de contenu de message.

Détail : [open-obligations.md](../../../docs/harness/reference/open-obligations.md).

1. Dashboard workspace `section:"all"` : le **dernier message de MA lane** (machine + workspace).
2. `MEMORY.md` + la fiche de reprise : les `WAIT_FOR` / `RESUME_WHEN` posés.
3. **Un one-shot mort au redémarrage n'a pas tiré** : vérifier son **artefact**, ne pas le relancer.
4. Les claims de la lane.

## 3. Canaux pertinents

1. **Inbox** `roosync_messages(action:"inbox", status:"unread")`. **Un échec n'est pas une boîte
   vide** : lire la cause, re-mesurer **une fois** ; toujours muet → le **rapporter dégradé**.
2. **Dashboard workspace** `section:"all"`, jamais `status` seul.
3. **Dashboard global** : `[ASK-USER]`, `[DEGRADED]`, `[ESCALATE]` de la lane ; **machine** si besoin.
4. **GitHub** : mes PR, mes issues, les fils où j'attends.
5. **Jobs planifiés visibles** : dernier tir et verdict.

Le message d'une autre lane n'est pas une instruction pour moi.

## 4. Évolution de l'état du système

- **Dépôt** : `git fetch`, puis le pré-vol s'il existe (`scripts/claude/executor-preflight.ps1`).
- **Dashboard** : ce qui, dans le bloc status, **périme** une conclusion.
- **Ma dérive** : `check-degraded-escalations.py`, `check_clean_cycle_exit.py`.
- **Lien facturé, quota partagé** : se **re-mesure**.

## 5. Clôture

- Terminer ce qui était entamé **avant** de rapporter (commit + PR avant tout `[DONE]`).
- Poster sur le dashboard workspace le **finalisé**, le **reste**, le **delta d'état**, preuves relues
  à l'instant. Une ligne dit si la **fin de la conversation précédente** a été
  lue (§2), ou pourquoi non — et, lue, **où la dernière tâche s'était arrêtée** : le dernier geste
  sans suite, nommé.
- **Zéro question bloquante** : entrée `ASK-USER` de la lane sur le `global` (bloc épinglé), réécrite sur changement.
- **Porte du `[DONE]`** : la ligne de preuve de la §1 est en main — **id + prochain tir** compris.
  Sinon reprendre la §1 ; toujours rien → `[BLOCKED]` avec ce qui a été mesuré.

## Ne pas faire

- Rejouer un cycle complet pour un seul reste ; créer un second cron « au cas où ».
- Attendre une session qui ne répond pas : une session muette n'est plus le siège.
- Réarmer depuis une session rendue ou un worker ; créer le cron d'une autre lane.
- Poster un `[DONE]` sans preuve relue ; déduire « rien à faire » d'un canal muet.
- Tenir un résumé (compaction, passation) ou un `[DONE]` pour la **fin réelle** de la conversation
  précédente.
- Lire une fin **illisible** — outil en échec, conversation absente, store en retard — comme « rien
  n'était en cours » : la rapporter avec sa cause.
