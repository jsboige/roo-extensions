# Hook `guard-credential-read` — refuse l'affichage brut des fichiers de clés (#5047)

**Script :** [`scripts/hooks/guard-credential-read.js`](../../../scripts/hooks/guard-credential-read.js)
**Tests :** [`scripts/hooks/tests/guard-credential-read.test.js`](../../../scripts/hooks/tests/guard-credential-read.test.js) (289 assertions, exécutées en CI — job `scheduling-harness`, `node` pur)
**Origine :** issue #5047 ; décision user **RX190 du 01/12/2026** (« Ok pour ta reco » sur les six fichiers).

---

## Ce que ça protège

Trois affichages bruts de fichiers de clés en deux jours (deux sur `myia-po-2024`, un sur
`myia-po-2025`), rapportés par `po-2025:claudish`. Un affichage brut n'est pas un incident d'une
ligne : à partir du tour d'outil, **chaque requête suivante porte la valeur** au fournisseur, et
elle entre dans les captures du hub. Les remèdes qui comptaient sur la mémoire de chaque session
ont échoué deux fois sur le même siège en neuf heures.

La garde convertit l'affichage en **refus immédiat et actionnable** : exit 2, motif, et la commande
de projection qui rend les **noms** des clés sans aucune valeur.

## Périmètre — les six fichiers du corps d'issue, rien d'autre

| Cible | Reconnue par |
| --- | --- |
| `<...>/.claude/settings.json` | nom + dossier parent `.claude` |
| `~/.claude.json` | nom seul |
| `<...>/.claudish/config.json` | nom + dossier parent `.claudish` |
| `.env`, `.env.*` | nom seul |
| `credentials.json` | nom seul |

La casse n'importe pas ; le préfixe du chemin non plus (`~`, `$HOME`, `$env:USERPROFILE`,
`/c/Users/...`, `C:\Users\...`). Le canon de déploiement `.claude/configs/settings.template.json`
**n'est pas** une cible (ni `settings.template.json`, ni le parent `.claude`), pas plus que
`.vscode/settings.json` ou `package.json`.

**Outils couverts :** `Read` (le chemin), `Bash` et `PowerShell` (un verbe d'affichage dont la cible
est un opérande de son segment).

**Verbes :** `cat`, `type`, `Get-Content`, `gc`, `sls`, `Select-String`, `strings` — la liste de
l'issue — **plus `head`, `tail`, `less`, `more`, `nl`** (ajout de cette lane : ces verbes impriment
un fichier comme `cat` ; sans eux la garde se contourne en changeant un mot). Sont reconnus : le
préfixe de chemin (`/usr/bin/cat`), `.exe`, `sudo`, `command`, `exec`, les affectations `VAR=valeur`,
`env VAR=…`, `cmd /c type …`, `powershell -Command …`.

## Ce qui passe (contre-épreuve structurante)

Un refus sans discrimination serait un déni total : la suite vérifie aussi les passages.

- `Test-Path`, `Get-Item`, `stat`, `ls`, `wc` sur une cible : **pas un affichage brut**, ça passe.
- La cible **dans un autre segment** que celui du verbe : `Test-Path ~/.claude/settings.json; cat package.json`
  passe, `grep -c KEY .env | tail -1` passe (la cible est l'opérande de `grep`, pas de `tail`).
- `git gc --prune=now` n'est pas le verbe `gc`.
- `echo 'ne pas faire : cat .env'` : la cible est dans une chaîne d'un autre verbe.
- Un joker **nu collé à `>`** (`*> journal`, PowerShell : tous les flux) est le spécificateur du flux
  redirigé, pas un opérande : `Get-Content foo.txt *> bar.log` passe, sans ligne au journal (constat
  po-2026 du 07/12). **Outil ET grammaire** : la règle vaut là, et seulement là, où **PowerShell est
  le lexer**. Sous bash, `*>` n'est pas un opérateur : le `*` reste un joker opérande, qui atteint
  `credentials.json` — `cat foo.txt *> bar.log` et `cat *>&1` restent refusés, comme avant. Sous
  l'outil PowerShell, elle vaut quand le `*>` est de **premier niveau** ; son état est calculé **depuis
  le début de la commande** (chaînes, commentaires, sous-expressions), jamais depuis le verbe.
  - **Refusés** (mesure 11/12, shells 5.1 et 7.7.0 : le dossier entier était lu) : `*>` dans une
    chaîne confiée à un autre interprète — `cmd /c "type *>&2"`, `bash -c 'cat *>&1'`,
    `"$(bash -c "cat *>&1")"`, une variable ou une here-string passée à `cmd /c`, `Start-Process
    -ArgumentList`, après `--%` (arrêt d'analyse) ; `*>` de premier niveau mais **liste à virgules**
    (`Get-Content .env,x.txt *> journal` : la cible est lue quand même) ou **verbe alimenté par un
    pipeline** (`Get-ChildItem * | Get-Content *> journal` : ce qu'il lit n'est pas dans son segment ;
    le pipeline compte aussi quand la fin de ligne le continue — `Get-ChildItem * |` puis le verbe à
    la ligne : le dossier entier est lu, journal de 7,9 Mo en moins d'une minute sur les deux shells).
  - **Invariant** (revue indépendante et passe du coordinateur, 11/12) : un `*` n'est retiré que si,
    pour le lexer de PowerShell (mesuré sur l'analyseur 5.1 et 7.7.0), il ouvre une redirection sur
    une chaîne qui s'analyse sans erreur. Le scan suit le lexer, pas la grammaire : blanc du lexer,
    `#` en début de jeton seulement, `${nom}` lu jusqu'au premier `}`, suite de `$` devant `(`. Tout
    ce qu'il ne sait pas lire coupe le retrait pour la suite — un `#` dont le rôle dépend du mode de
    l'analyseur (après `=`, `>`, `)`, `}`…), un guillemet typographique (U+2018 à U+201F, qui ferme
    une chaîne ouverte par une quote ASCII), `--%`, une here-string, un `<#`. **Refusés** alors que le
    premier état de cette modification les laissait passer : `cmd /c “echo hi & type *>&2”`,
    `cmd /c "a$$(: & type *>&2"`, `$x =# "` puis `cmd /c "echo hi & type *>&2"`, un blanc échappé
    entre le verbe et `*>&2`.
  - **Verbe nourri par un pipeline** : le regard arrière ne s'arrête qu'au premier caractère lisible
    qui ne soit pas un blanc — une ligne de commentaire, une ligne vide ou une fin de ligne échappée
    par un backtick, entre le `|` et le verbe, ne ferme pas le pipeline (LF comme CRLF). Dans le
    doute le verbe est lu comme nourri, et la garde refuse.
  - **Passe** (mesure 11/12 : rien n'est lu, PowerShell consomme le `*>` devant une commande native) :
    `cmd /c type *>&2`, `cmd /c "type" *>&2`, `cmd /c type foo.txt *> journal` ; de même
    `Get-Content foo.txt *> journal` à la suite d'une instruction fermée à la ligne précédente
    (un pipeline dans un commentaire, une table de hachage close).
  - Sous PowerShell restent aussi refusés : `Get-Content *`, `Get-Content * > journal`,
    `Get-Content "*"` (un joker entre guillemets est développé quand même), `Get-Content .env*>journal`,
    `Get-Content .env *> journal`.
  - **Duplication de flux puis cible** (revue indépendante du 12/12) : `*>&1` comme `2>&1` portent le `&` sur
    lequel le segment du verbe se fermait — la cible qui suivait la duplication n'était jamais examinée.
    `Get-Content *>&1 .env` passait sur la tête `1cb327fe` (refusé sur `main`, par le joker nu `*` que sa
    lecture garde) ; `cat 2>&1 .env` et `cat >&1 .env` passent aussi sur `main`. Le shell réel lit le fichier
    et l'écrit sur la sortie (mesure 12/12, PowerShell 5.1 et 7.7.0, Git Bash). Le segment du verbe ne se
    ferme plus sur le `&` d'une redirection : refusés sur les deux outils — `*>&N` puis cible, `2>&1` puis
    cible. Restent refusés alors que le shell ne lit pas (refus de `main` conservé) : `Get-Content *>&2 .env`,
    `Get-Content *>&1 --% .env`.
- Une **sauvegarde** (`settings.json.bak-*`, `.env~`, `.claude.json.backup`) n'est pas l'une des six
  cibles : ça passe, compté `UNPARSED` (limite connue, voir plus bas).
- `CREDENTIAL_READ_GUARD=0` : rollback, la garde est inactive.

## Le motif ne recopie jamais le chemin tapé

Un nom de fichier peut lui-même porter une valeur : `.env.<JETON>` est une cible légitime
(`.env.*`), et le suffixe est alors le secret. Le motif de refus et le journal n'impriment donc que
le **type public** du fichier (`.env`, `.env.*`, `.claude.json`, `.claude/settings.json`,
`.claudish/config.json`, `credentials.json`, `joker`), jamais le nom réel, jamais le dossier.

La commande proposée est :

```text
node "<repo>/scripts/hooks/guard-credential-read.js" --project "<chemin du fichier>"
```

Le chemin est à compléter par l'agent, qui l'a déjà sous les yeux. `~` est compris par le script
lui-même, hors shell, en bash comme en PowerShell.

## La projection : des noms, jamais une valeur

Le même script s'exécute hors hook : `--project <fichier>`. Contrat de sortie, hostile par défaut :

| Contenu | Sortie |
| --- | --- |
| JSON valide | chemins de clés (`env.API_KEY`, `mcpServers.<nom>.env.TOKEN`) ; un tableau rend un compte ; le sous-arbre racine `projects` de `~/.claude.json` rend un compte (ses clés sont des chemins) |
| JSON non parsable | **exit 1, rien sur stdout** — pas de repli par expression régulière (une regex sur du texte brut capture un fragment de valeur : un commentaire `// "X":` ou une quote échappée) |
| Fichier `CLE=...` | noms de variables identifiants seulement (`export` toléré) ; un bloc multi-lignes (guillemet non fermé) est sauté |
| Nom libre, forme de jeton, >64 caractères, `=` dans le nom | compté « non imprimable », **jamais affiché** |
| Octet NUL, fichier >16 Mo (`CREDENTIAL_READ_PROJECT_MAX_BYTES`), absent | exit 1, message sans contenu |

Dernier filet : toute ligne de sortie qui porterait une forme de jeton (`sk-…`, `gh[pousr]_…`,
`github_pat_…`, `xox…`, `AKIA…`, `eyJ…`, hex ou base64 ≥24 car.) est retirée avant impression.
Le compte final (`# N nom(s), M non imprimable(s), aucune valeur affichee`) est imprimé à chaque
fois ; la borne `PROJECTION_LINES` (400) est signalée quand elle tronque.

## Fail-open et journal

- **Fail-open** : payload illisible, outil hors périmètre, `tool_input` absent, erreur interne →
  exit 0. Un hook cassé ne coupe jamais l'outil.
- **Doute de parse** : commande laissée passer, comptée `UNPARSED` (une ligne, sans le texte de la
  commande).
- **Journal** : `~/.claude/credential-read-guard.jsonl` (`CREDENTIAL_READ_LOG` pour le déplacer),
  une ligne par refus (`event`, `tool`, `file` = type public, `seat`, `ts`), rotation `.1` à 5 Mo.
  Un journal muet ne change jamais le verdict.

## Câblage

```text
.claude/configs/settings.template.json   (canon ; ENSURE-add only, #4258)
  hooks.PreToolUse :
    matcher : "Read|Bash|PowerShell"
    command : node "<<repo>>/scripts/hooks/guard-credential-read.js"
```

Déploiement par siège : `Deploy-GlobalConfig.ps1` (dédoublonne par signature de commande ; le filtre
nominatif de `deploy-global-config.Tests.ps1` porte le nom du hook). **Une entrée par siège.**
Le déploiement sur un siège et son redémarrage restent la décision du propriétaire : une PR ne
déploie rien.

## Limites connues (à ne pas découvrir sur un incident)

- **Sauvegardes hors périmètre** : `settings.json.bak-20261019` porte les mêmes valeurs et passe.
  C'est une décision de première passe (six noms exacts) ; le compteur `UNPARSED` sert à mesurer
  combien de fois ça arrive avant d'étendre.
- **`Grep` dédié et `grep <cible>`** : non couverts (le motif de recherche, pas un affichage brut de
  fichier) — chemin de fuite réel, consigné mesuré, pas masqué.
- **Verbe cité dans une chaîne, parité de guillemets (mesuré 10/12, #5288)** : l'état de guillemets est
  lu depuis le verbe ; une sous-expression PowerShell citée (`"n=$(@(Select-String …).Count)"`) inverse
  la parité et le segment déborde sur les suivants : une cible nommée exactement, ou un joker
  **opérande**, dans un segment tiers est refusé à tort (`… ; Test-Path .env`). Seul le joker nu de
  `*>` (outil PowerShell) n'est plus lu comme un opérande — et depuis la revue du 11/12, l'état de ce
  joker est calculé depuis le **début** de la commande, pas depuis le verbe ; la parité des segments
  voisins elle-même n'est pas corrigée.
- **Verbe non précédé d'un séparateur reconnu** (mesuré 11/12, shells PowerShell 5.1 et 7.7.0, hors du
  changement `*>` — identique avant et après) : la garde reconnaît un verbe qui suit un séparateur
  (`;`, `|`, `&`, une fin de ligne, `(`). Un verbe écrit juste après une **accolade ouvrante** ou un
  `then`/`do` **passe**, et le fichier est lu : `& { Get-Content <cible> }`,
  `if ($true) { Get-Content <cible> }`, `foreach ($f in 'a') { gc <cible> }`, le corps d'une
  `function`, `$(Get-Content <cible>)`. Passent aussi, sans redirection : `cmd --% /c type <cible>`,
  la liste à virgules `Get-Content <cible>,x.txt`, le verbe alimenté par un pipeline
  `Get-ChildItem * | Get-Content`. Formes bash de la même famille (`{ cat <cible>; }`,
  `if true; then cat <cible>; fi`, `for …; do cat <cible>; done`) : lecture mesurée en shell réel
  (Git Bash, 11/12). Inventaire complémentaire (retour chariot seul, `return`/`throw`, `cmd` avec
  `/k` `/r` `call` `if exist`, `more.com`) : #5315. À traiter dans un volet distinct.
- **Retrait coupé dans le doute** : après une construction que le scan ne sait pas lire (un `#` après
  `=`, `>`, `)` ou `}`, un guillemet typographique, `--%`), un `*>` de premier niveau plus loin garde
  la lecture d'avant cette modification (refusé). Effet assumé : le refus est celui que la garde
  opposait déjà.
- **Opérande entre guillemets collé à `*>`** : `Get-Content "x"*>journal` reste refusé sous PowerShell,
  alors que l'analyseur y lit l'opérande `"x"` puis la redirection. Un `*` précédé d'un guillemet
  fermant n'est jamais retiré : `"*"` est un joker opérande. Faux positif assumé, forme rare.
- **Variables non résolues** : `F=~/.env; cat $F` passe (la garde ne résout pas les variables).
- **Scripts et encodages** : un `.ps1` qui lit le fichier, `base64`, UTF-16, `python -c` : hors
  périmètre.
- **Faux positifs assumés** : `.env.example` / `.env.template` (la projection les débloque), `type
  credentials.json` sous bash (builtin inoffensif), forme éclatée `cat .claude/README.md
  settings.json` (jeton d'ancre + jeton nu).
- **Continuation de ligne** (#5287) : hors guillemets, une fin de ligne précédée d'un antislash (bash)
  ou d'un backtick (PowerShell) ne ferme pas le segment du verbe — `cat` + antislash + fin de ligne +
  `.env`, et `Get-Content` + backtick + fin de ligne + `.env`, sont refusés (ils sortaient à 0, sans
  ligne au journal). LF comme CRLF. Sous PowerShell, une **virgule en fin de ligne** ou une
  **parenthèse encore ouverte** continuent aussi l'instruction, sans caractère de continuation :
  `Get-Content a.txt,` + fin de ligne + `.env`, `Get-Content (` + fin de ligne + `.env` + fin de ligne +
  `)` sont refusés de la même façon (mesuré : le fichier de la ligne suivante était lu). La règle vaut
  pour les deux outils et n'étend que des segments : elle ne peut pas ouvrir de passe. **Effets
  assumés, mesurés** (PowerShell 5.1 et 7, Git Bash, 10/12) — la règle refuse des formes que le shell
  ne lit pas : sous PowerShell, un chemin qui finit par un antislash en fin de ligne (deux
  instructions), un backtick collé au nom du verbe (commande non reconnue), un backtick après un
  argument (liaison du paramètre en échec), un jeton coupé par un backtick (le shell ne colle pas) ;
  sous bash, un commentaire qui suit une continuation, un backtick en fin de ligne (substitution de
  commande), une virgule en fin de ligne (deux commandes). **Résidu mesuré** : un verbe coupé par la
  continuation (`ca` + antislash + fin de ligne + `t .env`) n'est pas vu.
- **Chemins avec segments** (revue ai-01 03/12) : `.` et `..` internes sont repliés **avant** la
  découpe — `~/.claude/./settings.json` et `~/.claude/x/../settings.json` sont refusés. Un `cd
  <dossier ancré> && cat <nom nu>` reporte le **dossier** du `cd` sur le segment du verbe (forme la
  plus plausible pour un agent qui se place dans `~/.claude` avant de lire), et un opérande relatif
  (`./settings.json`, `../settings.json`) est résolu **contre ce dossier** (revue Hermes 03/12
  22:49Z : ces deux formes sortaient à 0, le produit des deux correctifs tombant entre les deux).
  Seul le **dernier** `cd` précédant le verbe compte : `cd ~/.claude && cd /tmp && cat settings.json`
  passe (le fichier réellement lu n'est pas une cible), `cd /tmp && cd ~/.claude && cat
  settings.json` refuse. Un argument de `cd` **relatif** est résolu contre le dossier du `cd`
  précédent, comme le fait le shell : `cd ~/.claude/sub && cd .. && cat settings.json` lit
  `~/.claude/settings.json` et refuse (revue ai-01 04/12 08:02Z : la remontée laissait `..` sans
  ancre, et la commande passait sans être comptée). Hors périmètre volontaire :
  `~/.claude/x/./settings.json` se replie sur `~/.claude/x/settings.json`, un **autre** fichier — il
  passe, refuser tout `settings.json` sous `.claude` serait du deny-wide.
- **Taxe de spawn** : un processus `node` de plus par appel `Read`/`Bash`/`PowerShell` sur un siège
  câblé, **mesurée** à ~77–82 ms de médiane (N=30, payload réel, démarrage `node` inclus) ; payée
  par appel, seulement après déploiement.

## Mesure à 7 jours (critère d'acceptation 5)

Comparer les compteurs du journal (`DENY` par `file`, `UNPARSED`) entre sièges câblés : c'est ce qui
dit si la garde a intercepté de vrais affichages et si les sauvegardes doivent entrer au périmètre.
La vérification sur un **vrai** fichier de clés se fait au déploiement par le propriétaire du siège,
**sortie dirigée vers un compteur** (`--project <fichier> | Measure-Object -Line`, jamais affichée) —
les tests de cette PR ne lisent que des fixtures synthétiques.
