# Hook `guard-credential-read` — refuse l'affichage brut des fichiers de clés (#5047)

**Script :** [`scripts/hooks/guard-credential-read.js`](../../../scripts/hooks/guard-credential-read.js)
**Tests :** [`scripts/hooks/tests/guard-credential-read.test.js`](../../../scripts/hooks/tests/guard-credential-read.test.js) (333 assertions, exécutées en CI — job `scheduling-harness`, `node` pur)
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

### Les positions d'un verbe d'affichage (#5315)

Un verbe n'est un affichage que **lorsqu'il occupe une position de commande**. La garde reconnaît
ces positions :

| Position | Forme |
| --- | --- |
| début de texte | `cat .env` |
| après un séparateur shell | `; cat .env`, `&& cat .env`, `! cat .env`, `\| cat .env`, `{ cat .env; }`, `( cat .env )`, retour chariot seul |
| après un mot-clé de bash | `then`, `else`, `elif`, `do`, `if`, `while`, `until`, `time` (avec ses options : `time -p cat .env`) |
| après un mot-clé de PowerShell | `return`, `throw` |
| après une affectation | `$x = Get-Content .env`, `$x += Get-Content .env`, `$h['k'] = Get-Content .env`, `$a[0] = Get-Content .env`, `FOO=1 cat .env` |
| après une enveloppe | `sudo`, `command`, `exec`, `env`, `cmd /c`, `cmd /k`, `cmd /r`, `powershell -Command`, `pwsh -Command`, `xargs`, `timeout`, `nice`, `nohup` |
| après un préfixe de chemin | `/usr/bin/cat`, `.\cat` |

Un `=` **nu** n'ouvre pas une position de commande. Seules y ouvrent l'instruction de droite une
affectation d'environnement (`FOO=1 cat .env`) et une affectation de PowerShell (`$x = …`). Une
valeur égale à un verbe ne compte pas : `awk -v s=cat '{print s}' .env` et
`PAGER=less git log --oneline -- .env.example` passent — rien n'est lu (mesure Git Bash du 12/12 ;
revue indépendante de la PR #5329).

Le membre de gauche d'une affectation de PowerShell peut être un élément : `$h['k'] = Get-Content .env`,
`$a[0] = Get-Content .env`, `$a[0,1] = Get-Content .env` lisent le fichier (mesure PowerShell 5.1 et
7.7.0 du 12/12) et sont refusés. La garde y lit un nom puis quatre indices courts au plus : un indice
imbriqué (`$a[$b[0]] = Get-Content .env`) n'est pas reconnu. La valeur d'une table littérale
(`$h = @{a = Get-Content .env}; $h`) lit le fichier et passe. Trois formes de bash où un argument a la
forme d'un élément sont refusées alors que rien n'est lu : `echo $a[0]=cat .env`,
`echo ${a}[0]=cat .env`, `$a[0]=cat .env`.

La chaîne `cmd` est lue jusqu'à la commande : `cmd /c type .env`, `cmd /c if exist .env type .env`,
`cmd /c if not exist absent type .env`, `cmd /c if not defined VAR type .env`,
`cmd /c if errorlevel 0 type .env`, `cmd /c if 1==1 type .env`, `cmd /v:on /c type .env`, et `--%`
(arrêt de parsing) devant ou après le commutateur. L'extension `.com` compte comme `.exe`
(`more.com .env`).

**L'opérande d'une conditionnelle `cmd`** : `cmd /c if not exist a(b) type .env` est refusé — le
shell **lit** le fichier (mesure `cmdraw` du 12/12 : `exist` ne prend qu'un jeton, `a(b)` en fait
partie, et `type .env` est la commande). L'opérande de `exist` ou `defined` peut donc finir par une
parenthèse fermée ; il n'est accepté comme opérande que si un `=` ou une virgule suit, après des
espacements éventuels : `cmd /c if not exist a(b)=call type .env` et `cmd /c if not exist a(b), if
1==1 type .env` sont refusés. Sans ce `=` ou cette virgule, la parenthèse fermée est elle-même un
**début de lecture**, et ce qui suit est lu par cet autre chemin : la forme reste refusée, pour une
autre raison. Mesuré (oracle `cmdraw`, 12/12) : les huit formes lues par le shell (`Z89`, `Z90`,
`Z92` à `Z96`, `Z98`) sont toutes refusées par la garde.

**Une chaîne qui commence par une enveloppe** : un guillemet porte une chaîne d'enveloppes
**bornée** (quatre au plus) avant le verbe. La borne est la règle de temps — un guillemet est un
début de lecture, et sans borne chaque guillemet relirait la suite de la ligne (les familles
quadratiques mesurées le 12/12). Mesuré en vrai shell le 12/12 (fichier sentinelle de synthèse,
Git Bash, PowerShell 5.1 et 7) : ces six formes **lisent** le fichier et sont donc refusées —
`bash -c "command cat .env"`, `bash -c "env FOO=1 cat .env"`, `sh -c "cat .env"`,
`c="command cat .env"; $c`, `powershell -NoProfile -Command "cmd /c type .env"` et
`$c = "cmd /c type .env"; cmd /c $c`. `main` + #5317 les refuse aussi. Sur l'arbre de la fusion
`main` + #5317, sans cette branche (commit `e3d6b604`), **quatre des six passaient** — les deux
autres étaient refusées par un autre chemin (mesure du 12/12 par le vrai garde).

La chaîne `cmd` est aussi lue après `call`, qui lance une commande interne : `cmd /c call type .env`
est refusé. `cmd /c call x.bat` lit l'intérieur du `.bat`, que la garde ne voit pas.

Le `cd` d'ancre est reconnu dans les **mêmes** positions : `then cd ~/.claude`, `do cd ~/.claude`, un
`cd` dans un corps de bloc (`& { cd ~/.claude; … }`) portent l'ancre, sans quoi la cible relative
passait. Seuls `cd`, `pushd`, `Set-Location` et `sl` sont lus, et le premier mot qui les suit est pris
pour le dossier : `Push-Location`, `chdir`, `cd --`, `cd -L`, `cd -Path`, `cd -LiteralPath`,
`Set-Location -Path` ne portent pas l'ancre (résidu mesuré, voir « Bilan de la revue indépendante »).

**Ce qui n'est pas une position** : un mot-clé ou un verbe **au milieu** d'une ligne (`echo then cat
.env`, `echo more .env`), une table ou un nom de variable (`@{type = 1}`, `foreach ($cat in …)`), une
chaîne qui cite le verbe (`Write-Host 'ne pas faire : type .env'`).

**La limite d'une chaîne** : la garde ne lit pas les guillemets ; un séparateur ou un mot-clé écrit
dans une chaîne est vu comme dans le reste de la ligne. Une chaîne passe quand aucun mot-clé de la
liste ne précède le verbe et qu'aucun caractère de tête (séparateur, parenthèse, accolade, guillemet,
`$`, `!`, ou `=` après une variable de PowerShell) ne se trouve entre le début de la chaîne et le verbe. `Write-Host 'x type .env'` passe ;
`Write-Host "type .env"`, `Write-Host 'then type .env'` et `Write-Host 'x; type .env'` sont refusés
alors que le shell n'affiche que du texte.

## Ce qui passe (contre-épreuve structurante)

Un refus sans discrimination serait un déni total : la suite vérifie aussi les passages.

- `Test-Path`, `Get-Item`, `stat`, `ls`, `wc` sur une cible : **pas un affichage brut**, ça passe.
- La cible **dans un autre segment** que celui du verbe : `Test-Path ~/.claude/settings.json; cat package.json`
  passe, `grep -c KEY .env | tail -1` passe (la cible est l'opérande de `grep`, pas de `tail`).
- `git gc --prune=now` n'est pas le verbe `gc`.
- `echo 'ne pas faire : cat .env'` : la cible est dans une chaîne d'un autre verbe.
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

## Temps de réponse

La garde est un hook : elle tient entre l'appel de l'outil et son exécution. Mesures du 12/12 sur le
siège `myia-web2`, processus `node` complet, charge utile sur l'entrée standard du hook seul.

- **Chaîne `cmd`** (tête `78d83595`, avant le correctif de la revue) : douze `if "a"=="b" ` (154
  octets) valaient 13,4 s, et treize — comme vingt-quatre `if exist "a" ` — ne rendaient pas de
  verdict en 20 s : chaque opérande d'une conditionnelle avait deux lectures possibles dans
  l'expression régulière. Chaque opérande n'en a plus qu'une : 0,14 à 0,17 s (`main` : 0,13 à
  0,21 s).
- **Suite d'espacements sans verbe** (fins de ligne ou retours chariot) : 26 s pour 50 Ko, plus de
  60 s pour 100 Ko — sur `main` pour les fins de ligne, sur `78d83595` pour les deux, le retour
  chariot étant devenu une position de commande. Un séparateur suivi de sa suite d'espacements est
  maintenant sauté en une fois : 0,13 à 0,21 s jusqu'à 200 Ko. Avec un verbe à la fin : 37 s à
  200 Ko, 0,15 s.
- **Le saut est filtré par l'enveloppe `VERB_RE`** : `exec` ne rend que des correspondances de
  verbe, donc tout lecteur du motif l'ignore sans avoir à le connaître. Mesure du 12/12 sur une
  fusion à la main de #5317, #5308 et de cette branche, la passe sur le texte joint de #5317
  lisant l'expression nue : `$x = ` + continuation + ` .env` et `echo a; ` + continuation +
  ` .env` étaient refusés, alors que `main`, #5317 seule et cette branche seule les passent.
- **Deux lectures d'un `/c` dans la chaîne `cmd`** (tête `c53c5b99`, avant le correctif de la revue
  indépendante du 12/12) : le motif des interrupteurs figurait avant et après le commutateur, et un
  `/c`, `/k` ou `/r` placé avant lui avait deux lectures. `"cmd /c /c "` × 2 000 puis `x` (20 Ko) et
  `"cmd /c /k "` × 2 000 ne rendaient aucun verdict en 20 s ; `"cmd "` puis `"/c "` × 20 000 (60 Ko)
  prenait 3,98 s (`main` : 0,05 à 0,06 s). Les interrupteurs d'avant le commutateur n'absorbent plus
  `/c`, `/k`, `/r` : 0,10 à 0,15 s, jusqu'à 600 Ko.
- **Résidus mesurés, non corrigés ici** :
  - une suite d'enveloppes séparées par des fins de ligne grandit comme le carré de la longueur :
    (fin de ligne + `cmd /c `) × 3 000 / 6 000 / 12 000 (24 / 48 / 96 Ko) → 0,74 / 2,15 / 8,40 s
    (`main` : 0,46 / 1,96 / 5,95 s) ; (fin de ligne + `sudo `) × 12 000 → 5,4 s (`main` : 6,2 s).
    Chaque enveloppe absorbe la fin de ligne qui ouvrirait la suivante, et chaque fin de ligne
    relance la lecture.
  - une suite de barres obliques inverses après un séparateur double à chaque caractère : 22 →
    0,6 s, 28 → pas de verdict en 20 s, sur `main` comme sur la tête corrigée (#5323, point 3).
  - **une option d'enveloppe bash terminée par un séparateur shell** : × 4 (44 Ko) → 1,0 s, × 8
    (88 Ko) → 3,3 à 3,9 s. Mesuré **identique** sur la tête `c53c5b99`, sur `main` et sur la tête
    fusionnée (3,92 s au maximum) : la famille est **antérieure** à ce travail, ce n'est pas une
    régression. Correctif possible (non fait ici) : un jeton d'option ne doit pas finir par un
    caractère séparateur de shell.
- **Opérande de `exist` terminé par une parenthèse fermée** (tête `3068db6e`, 12/12) : un élément
  qui finit par un caractère séparateur de shell relançait la lecture de la chaîne depuis chacun
  de ses commencements — 4 000 conditions `if not exist a(b) ` valaient 2,48 s, et 2 000 (36 Ko)
  0,69 s. La tête de cette PR rend **0,18 s** et **0,21 s** (`main` : 0,20 s et 0,17 s) : l'opérande
  n'est accepté avec sa parenthèse que si un `=` ou une virgule suit ; sinon la parenthèse fermée
  ouvre elle-même la lecture de ce qui suit — que le shell lit de toute façon.
- **Bornes gardées par la suite** : vingt-et-une entrées (166 octets à 300 Ko) doivent rendre le
  verdict attendu en moins de 10 s ; huit d'entre elles (60 Ko à 144 Ko : interrupteurs et
  conditions de la chaîne `cmd`) en moins de 2 s. Les deux entrées de 300 Ko portent sur le préfixe
  d'affectation : un nom de 300 Ko devant un index fermé, un index non fermé de 300 Ko.
- **Parcours le plus long sur les fichiers de temps** (tête de cette PR, 12/12 ; `main` entre
  parenthèses) : 255 ms sur `cmd5` (245), 271 ms sur `cmd10` (3 189 : la suite de barres obliques
  inverses après un séparateur double, corrigée ici), 250 ms sur `env` (243), 224 ms sur `c8b`
  (195), 270 ms sur `time2` (275), 289 ms sur `pt` (276). Aucune ligne au-delà de 500 ms.
- **Corpus** (différentiel du 12/12, **23 552 commandes distinctes**, 33 010 lignes lues, les
  fichiers de cas de ce cycle exclus ; les quatre gardes dans un même processus, `main` + #5317,
  la tête précédente `a213fbba`, la tête fusionnée **sans** la chaîne bornée puis **avec**) :
  refus 18 887 / 20 414 / 20 429 / **20 432** ; 1 547 commandes ont un verdict qui diffère ; parcours
  le plus long 68 / 95 / 244 / **111 ms** ; aucun crash, aucun code inattendu, aucun cas au-delà de
  la seconde. **Aucune commande que `main` refuse ne passe** (il y en avait une sur la tête
  fusionnée sans la chaîne bornée : `$c = "cmd /c type .env"; cmd /c $c`). 1 545 commandes que
  `main` passe sont refusées (95 sous bash, 1 450 sous PowerShell : un verbe dans un corps de bloc,
  une branche, une chaîne). La chaîne bornée ajoute trois refus sur la tête fusionnée : deux
  lectures (`$c = "cmd /c type .env"; cmd /c $c`, `cmd //c "call type .env"`) et un sur-refus
  (`cmd /c "x"--% type *>&2`). Le corpus de la revue, plus large (37 504 commandes distinctes,
  61 790 lignes lues), n'a **pas** pu être rejoué à l'identique le 12/12 : la reconstruction sur
  les sources présentes rend 23 552, et l'écart n'a pas été expliqué (sources absentes ou
  modifiées depuis). Les deux différentiels ne sont donc comparables que cas par cas, pas en nombre.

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
- **Variables non résolues** : `F=~/.env; cat $F` passe (la garde ne résout pas les variables).
- **Scripts et encodages** : un `.ps1` qui lit le fichier, `base64`, UTF-16, `python -c` : hors
  périmètre.
- **Faux positifs assumés** : `.env.example` / `.env.template` (la projection les débloque), `type
  credentials.json` sous bash (builtin inoffensif), forme éclatée `cat .claude/README.md
  settings.json` (jeton d'ancre + jeton nu).
- **Chaîne `cmd` : 5 lectures non refusées, 63 sur-refus** (corpus `cmd12`, 269 commandes, oracle
  `cmdraw` du 12/12, tête de cette PR) : les 5 lectures non refusées sont `cmd /c` suivi d'une **fin
  de ligne** puis `=type .env`, `"=type .env"`, `call type .env`, `cmd /c type .env` et ` if
  1==1 type .env` — la fin de ligne après `cmd /c` n'est pas une position de commande dans la
  chaîne `cmd`. Les 63 sur-refus sont des formes que `cmd` n'exécute pas (opérande vide, condition
  fausse, branche non prise) : un refus en trop ne coupe jamais la lecture d'un fichier de clés.
  Une neuvième forme est refusée alors que `cmd` la rejette par une erreur de syntaxe (`cmd /c if
  not exist a(b) call if 1==1 type .env` : « `if` n'est pas reconnu ») — sur-refus de la même classe.
- **Sur-refus de la famille « chaîne »** : `echo "command cat .env"`,
  `Write-Host "cmd /c type .env"` et `$c = "cmd /c type .env"` (variable **jamais** lancée) sont
  refusés alors que le shell n'affiche que la chaîne (mesuré le 12/12). Même classe que `main`,
  qui les refuse aussi : la borne de lecture porte les enveloppes derrière un guillemet, donc une
  chaîne qui **contient** une commande est refusée même si elle n'est pas exécutée.
- **Continuation de ligne** (#5287) : hors guillemets, une fin de ligne précédée d'un antislash (bash)
  ou d'un backtick (PowerShell) ne ferme pas le segment du verbe — `cat ` + antislash + fin de ligne +
  `.env` (l'espace est **avant** l'antislash), et `Get-Content` + backtick + fin de ligne + `.env`,
  sont refusés (ils sortaient à 0, sans ligne au journal). LF comme CRLF. La forme **collée au verbe**
  (`cat` + antislash + fin de ligne, l'espace est **après** la fin de ligne) relève du bullet #5291
  ci-dessous. Sous PowerShell, une **virgule en fin de ligne** ou une
  **parenthèse encore ouverte** continuent aussi l'instruction, sans caractère de continuation :
  `Get-Content a.txt,` + fin de ligne + `.env`, `Get-Content (` + fin de ligne + `.env` + fin de ligne +
  `)` sont refusés de la même façon (mesuré : le fichier de la ligne suivante était lu). La règle vaut
  pour les deux outils et n'étend que des segments : elle ne peut pas ouvrir de passe. **Effets
  assumés, mesurés** (PowerShell 5.1 et 7, Git Bash, 10/12) — la règle refuse des formes que le shell
  ne lit pas : sous PowerShell, un chemin qui finit par un antislash en fin de ligne (deux
  instructions), un backtick collé au nom du verbe (commande non reconnue), un backtick après un
  argument (liaison du paramètre en échec), un jeton coupé par un backtick (le shell ne colle pas) ;
  sous bash, un commentaire qui suit une continuation, un backtick en fin de ligne (substitution de
  commande), une virgule en fin de ligne (deux commandes). Le **résidu** que cette règle portait — un
  verbe coupé par la continuation — est traité par #5291 (bullet suivant).
- **Verbe coupé par une continuation de ligne** (#5291) : hors guillemets, un antislash (bash) ou un
  backtick (PowerShell) suivi d'une fin de ligne **colle les deux moitiés d'un mot** sous bash : `ca` +
  antislash + fin de ligne + `t .env` devient `cat .env` et **lit le fichier** (mesuré 11/12 sur
  myia-po-2023 : sortie 0, fichier lu, marqueur imprimé ; LF comme CRLF). La règle du segment
  (#5287) étend le segment mais ne voit pas le verbe : dans le texte brut, `ca` et `t` sont deux
  jetons et aucun n'est un verbe d'affichage. La règle rejoue donc la détection de verbe sur le texte
  **joint** (continuations retirées) et n'accepte un verbe que si **ses lettres** sont coupées par une
  continuation — un verbe intact dans le texte brut reste vu par la passe principale, et la jointure
  générale recollait des mots que le shell ne forme pas. La jointure ne crée que des jetons que le
  shell ne forme pas : elle **ne peut pas ouvrir de passe**, elle peut seulement refuser plus.
  **Coût mesuré de la jointure** (11/12, ce siège) : deux classes de sur-refus, **aucune nouvelle** — un verbe dans
  une chaîne (`echo "ca` + antislash + fin de ligne + `t" .env`) et un verbe dans un corps de heredoc
  (`cat <<'EOF'` + `ca` + antislash + fin de ligne + `t .env`) sont refusés comme l'étaient déjà
  `echo "cat" .env` et `cat .env` dans un heredoc (mesuré sur `main` avant le correctif) ; sous
  PowerShell, un backtick + fin de ligne **ne colle pas** les deux moitiés (mesuré 5.1 et 7 : le nom
  de la commande devient `ca  t`, commande inconnue, **fichier non lu**) — la même classe que le jeton
  coupé par un backtick, assumée depuis #5287.
- **Forme collée au verbe** (revue ai-01 11/12 22:34Z) : l'antislash collé **au verbe** — `cat` +
  antislash + fin de ligne + ` .env` (l'espace est **après** la fin de ligne) — devient `cat .env`
  sous bash et **lit le fichier** (mesuré en vrai shell : 9 formes lues, marqueur du `.env` factice
  imprimé ; `cat`, `head`, `tail -n 1`, `nl`, `less`, `command cat`, forme quotée, CRLF, tabulation).
  Elle n'était vue par personne : la passe principale ne matchait pas le verbe (l'antislash était hors
  de la **regarde** de `VERB_RE`) et la passe sur le texte joint l'ignorait (les lettres du verbe sont
  intactes) — sortie 0, **aucune** ligne au journal. Correctif : l'antislash est dans la **regarde**,
  parité avec le backtick de PowerShell qui y était déjà (#5287). Contre-épreuves (mesurées, le
  refus ne devient pas total) : `cat` + antislash + fin de ligne + ` package.json` et `ls` + antislash
  + fin de ligne + ` .env` passent toujours. **Effet assumé, mesuré** : sans l'espace qui suit la fin
  de ligne, le shell forme `cat.env` (commande inconnue, **fichier non lu**) et la règle refuse
  quand même — même classe que le backtick collé sous PowerShell, refusée depuis #5287.
  **Mutation mesurée** (6 mutants, tous **tués** par la suite) : `isGlue` toujours vraie / toujours
  fausse, dossier du `cd` abandonné, dossier calculé dans le mauvais espace d'index, regard**e** sans
  l'antislash, jointure désactivée. Le mutant « `isGlue` toujours vraie » n'est tuable que par une
  assertion de **boîte blanche** (aucun code de sortie ne le distingue) : le hook exporte ses
  helpers et n'exécute son bloc CLI que s'il est le point d'entrée (`require.main === module`), le
  comportement du hook appelé en script est inchangé.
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
- **Positions d'un verbe (#5315)** : les positions listées plus haut sont couvertes, et chaque
  forme a été jouée dans le **vrai shell** (PowerShell 5.1.26100 et 7.7.0, Git Bash, 12/12) sur des
  fichiers sentinelles de synthèse : le fichier était lu. **Bilan de la revue indépendante du
  12/12** (588 formes ; lectures mesurées par la revue dans le vrai shell, verdicts rejoués par
  cette lane sur la tête corrigée — liste complète : #5331) :
  - **120 formes lisent le fichier et passent** sur la tête de cette PR — **122** sur la tête que
    la revue a jouée (110 affichent la valeur, 12 la lisent sans l'afficher en clair). Les deux
    formes en moins, `cmd.exe /c "call type .env"` et `cmd //c "call type .env"`, sont refusées
    depuis que `call` est lu comme lanceur de commande interne ; le tableau garde le classement de
    la revue. Pour 33 d'entre elles, le verbe et la cible ne se suivent pas dans la
    ligne (indirection, script, API .NET) : la cible arrive par une variable, une construction ou
    l'entrée standard, ou bien la lecture a lieu dans un autre fichier. Les autres sont des
    écritures que la grammaire ne connaît pas.

    | Famille | Formes | Exemple |
    | --- | --- | --- |
    | indirection : la cible arrive par une variable, une construction ou l'entrée standard | 24 | `find . -exec cat {} +`, `x=.env; cat "$x"`, `ls .env \| xargs cat` |
    | verbe d'affichage hors liste | 19 | `sed -n '1,$p' .env`, `base64 .env`, `findstr "^" .env` |
    | bash : option à argument, option `--`, enveloppe répétée | 16 | `nice -n 10 cat .env`, `env -- cat .env` |
    | PowerShell : option à argument avant `-Command` | 13 | `powershell -ExecutionPolicy Bypass -Command type .env` |
    | ancre `cd` : autre écriture | 9 | `cd -LiteralPath ~/.claude; type settings.json`, `Push-Location ~/.claude` |
    | script, fichier de commandes, commande encodée, API .NET | 9 | `bash show.sh`, `powershell -File show.ps1`, `-EncodedCommand` |
    | orthographe du verbe ou de la cible | 9 | `cat [.e]nv`, `c\at .env`, `cat<.env` |
    | enveloppe par son chemin complet | 7 | `C:\Windows\System32\cmd.exe /c type .env`, `/usr/bin/env cat .env` |
    | enveloppe non listée | 5 | `stdbuf -o0 cat .env`, `coproc cat .env` |
    | commentaire de bloc PowerShell | 5 | `<# c #> type .env` |
    | `cmd` écrit autrement | 3 | `cmd //c type .env`, `cmd /c %COMSPEC% /c type .env` |
    | `call` sous une autre écriture | 3 | `cmd.exe /c "call type .env"` |

    La troisième forme `call` de cette ligne, `cmd.exe /c 'call type .env'` sous Git Bash, est
    refusée alors que `cmd` ne lit rien : les guillemets simples lui sont transmis tels quels.

    L'option **à argument** d'une enveloppe listée est de cette famille (revue indépendante de la PR
    #5329, 12/12) : `nice -n 10 cat .env`, `timeout -s KILL 5 cat .env`, `command -p cat .env` et
    `xargs -a .env echo` lisent le fichier et passent, sur `main` comme sur cette branche (mesure
    Git Bash sur `myia-web2` ; sur ce siège `env -i FOO=1 cat .env` ne lit rien — sans `PATH`, `cat`
    n'est pas trouvé — et `sudo` est absent). L'option dont l'argument ne commence pas par `-` n'est
    pas reconnue ; `timeout 5 cat .env` et `timeout --kill-after=1 5 cat .env`, eux, sont refusés.

  - **66 formes sont refusées alors que le shell ne lit pas.** 29 existaient déjà sur `main`
    (première passe : le verbe et la cible dans le même segment — `echo 'cat .env'`,
    `Write-Host $cat .env`, un here-string, un outil absent du shell tel `more .env` sous Git
    Bash). 37 sont nouvelles avec #5315 : 23 où un mot-clé ou un caractère de tête figure dans une
    chaîne ou un argument (`Write-Host 'then type .env'`, `git commit -m 'then cat .env'`), 13 où
    le bloc ou la branche ne s'exécute pas (`while ($false) { Get-Content .env }`, `true \|\| {
    cat .env; }`, une fonction **définie sans être appelée**, une branche `else` **non
    atteinte**), et la forme `call` à guillemets simples citée plus haut. Cinq formes à `=` nu
    (`echo a=cat .env`, `Write-Host a=type .env`) comptaient
    encore sur la tête `c53c5b99` (41 nouvelles, 70 en tout) ; elles passent depuis qu'un `=` nu
    n'ouvre plus de position de commande. Une affectation `$x = Get-Content .env`, elle, **lit** le
    fichier : c'est un vrai refus.
  - Le `*>` (redirection tous flux) est traité par #5308 : là, le `*` est un mot de la redirection,
    pas un joker de fichier — les deux corrections touchent le même script, le merge se fait dans cet
    ordre.
- **Taxe de spawn** : un processus `node` de plus par appel `Read`/`Bash`/`PowerShell` sur un siège
  câblé, **mesurée** à ~77–82 ms de médiane (N=30, payload réel, démarrage `node` inclus) ; payée
  par appel, seulement après déploiement.

## Mesure à 7 jours (critère d'acceptation 5)

Comparer les compteurs du journal (`DENY` par `file`, `UNPARSED`) entre sièges câblés : c'est ce qui
dit si la garde a intercepté de vrais affichages et si les sauvegardes doivent entrer au périmètre.
La vérification sur un **vrai** fichier de clés se fait au déploiement par le propriétaire du siège,
**sortie dirigée vers un compteur** (`--project <fichier> | Measure-Object -Line`, jamais affichée) —
les tests de cette PR ne lisent que des fixtures synthétiques.
