# Hook `guard-credential-read` — refuse l'affichage brut des fichiers de clés (#5047)

**Script :** [`scripts/hooks/guard-credential-read.js`](../../../scripts/hooks/guard-credential-read.js)
**Tests :** [`scripts/hooks/tests/guard-credential-read.test.js`](../../../scripts/hooks/tests/guard-credential-read.test.js) (323 assertions, exécutées en CI — job `scheduling-harness`, `node` pur)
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

## Accent grave dans le nom d'une applet (constat web2 14/12, #5417)

Sous **Windows PowerShell 5.1**, l'accent grave est le caractère d'échappement : le caractère qui le
suit est pris littéralement et l'accent grave **disparaît du nom résolu**. Écrit à l'intérieur du nom
d'une applet de lecture, il déguise le verbe pour la garde sans changer la commande pour le shell :
`Get-Cont` + accent grave + `ent <cible>` lance `Get-Content` et **lit** le fichier.

- **Déclencheur** : un `` ` `` suivi d'un caractère autre qu'une fin de ligne, dans le nom de
  l'applet. La passe retire cet accent grave d'échappement (le caractère suivant est conservé) et
  rejoue la détection de verbe. Un `` ` `` suivi d'une fin de ligne est une **continuation**
  (#5287/#5291), pas un échappement de nom : il est laissé en place pour sa passe dédiée.
- **Verbe** : tout verbe de la liste (`Get-Content`, `gc`, `cat`, `Select-String`, …), avec une ou
  plusieurs accents graves dans le nom (`G` + `` ` `` + `et-C` + `` ` `` + `ontent`).
- **Position** : y compris après une enveloppe `powershell -NoProfile -Command '…'` (route `Bash`)
  et après un `Set-Location <dossier ancré>`.
- **Effets assumés** : sous un verbe **déguisé**, une cible qui porte un `` ` `` (`~/.claude.jso`
  suivi de `` ` `` + `n`) est lue sur le texte désaccentué, et refusée alors que PowerShell n'y lit
  rien (`` `n `` est un échappement de fin de ligne). La phrase valait déjà avant #5423 pour un
  verbe déguisé ; elle n'était vraie pour un verbe **intact** qu'après #5423 (section suivante) ;
  la forme tuyau (`Get-ChildIt`em <cible> | Get-Cont`ent`) reste en
  **parité avec la forme intacte** — la cible y est passée par le pipeline, jamais opérande du verbe
  d'affichage, limite structurelle que la forme intacte partage déjà sur `main`. L'accent grave
  **dans le nom de l'applet** n'ouvre aucun trou nouveau ; dans la cible, après un verbe intact, il
  en ouvrait un jusqu'à #5423.

**Mesuré** (14/12, myia-web2, Windows Server 2025, PowerShell 5.1, marqueur synthétique) : 4 formes
lisaient le fichier et passaient la garde (exit 0) sur les quatre têtes en file (`main` `c18c3c4a`,
rx#5413, rx#5308, rx#5391) — `Get-Cont`ent, `G`et-Content, la forme `powershell -Command` quotée
depuis Git Bash, et `Get-ChildIt`em | Get-Cont`ent. Sous PowerShell 7 les mêmes textes sont rejetés
avant toute lecture (l'accent grave + `e` y code le caractère Échap : le nom reste déguisé, commande
inconnue). Le correctif refuse les formes dont la cible est un opérande direct du verbe déguisé.
**Contre-épreuves** (le refus ne devient pas total) : une applet **inconnue** qui porte un accent
grave et ne lit rien (`Get-ChildIt`em <cible>`) reste à 0 ; un verbe déguisé sur un fichier ordinaire
passe ; `Test-Pa`th` n'est pas un verbe d'affichage. **Différentiel** (1 728 commandes : 12 verbes ×
4 suites × 9 cibles/fichiers ordinaires × formes intacte/déguisée × 2 outils, les deux gardes chargées
dans un même processus) : 1 152 verdicts identiques, **0 refus levé**, 576 refus nouveaux — **tous**
de la famille ciblée (verbe déguisé par `` ` `` sur une vraie cible), **aucun refus nouveau étranger**.
**Mutation** : un mutant qui neutralise la passe (`scanBacktickVerbs` → no-op) est tué par les 9
assertions de refus ; le retrait de l'échappement est épinglé en boîte blanche sur
`stripEscapeBackticks` (l'accent grave d'échappement disparaît, la lettre est gardée ; l'accent grave
de continuation reste en place).

## Accent grave dans la CIBLE, verbe intact (constat ai-01 15/12, #5423)

Un verbe **intact** suivi d'une cible échappée par un accent grave — `Get-Content credential` +
`` ` `` + `s.json` — lance `Get-Content credentials.json` et **lit** le fichier. Dans le texte brut,
l'accent grave coupe le jeton de la cible en deux (`credential`, `s.json`) et aucun morceau n'est un
nom de la liste. La passe précédente (#5417) ne rejouait le texte désaccentué que pour un verbe
déguisé : un verbe intact était sauté. Le segment qui suit le verbe est donc lu sur le texte
désaccentué pour **tout** verbe de ce texte, déguisé ou intact.

- **Deuxième retrait** : `stripEscapeBackticks` retire aussi l'**antislash juste devant** un accent
  grave retiré. Depuis Git Bash, entre guillemets doubles, bash retire l'antislash et PowerShell
  reçoit l'accent grave ; sans cette règle le texte désaccentué garde `credential\s.json` et la garde
  sort à 0. La passe ne suit pas l'état des guillemets de bash : entre simples guillemets, le même
  texte est refusé sans rien lire (sur-refus assumé).
- **Mesures** : myia-web2, 15/12, Windows PowerShell 5.1.26100 et PowerShell 7.7.1,
  Git Bash ; marqueurs synthétiques, **aucun vrai nom de cible sur une ligne de commande d'un vrai
  shell** (les formes à vrais noms sont évaluées **en processus** seulement). Le détail est dans le
  bloc de commentaire au-dessus de `stripEscapeBackticks` : ce qui lit, les applets présentes, et les
  formes refusées sans lecture.
- **Sur-refus assumés** (rien n'est lu, la garde refuse quand même), chacun mesuré : une séquence de
  contrôle dont la **lettre** est
  celle du nom (`.e` + `` ` `` + `nv` : la fin de ligne reste dans l'argument) ; un accent grave
  **double** (nom littéral) ; un accent grave entre **simples guillemets** (littéral pour PowerShell
  comme pour bash : outil PowerShell, Bash, et la route Bash → PowerShell) ; un **antislash** devant
  l'accent grave (un autre chemin) ; une **continuation dans le mot** suivie d'un échappement (la fin
  de ligne reste dans l'argument) ; sous Bash, un accent grave **non apparié** (erreur de syntaxe) ;
  **`strings`** (applet absente du moteur sur ce siège). Non mesurés en vrai shell : `less`, `more`
  (pagination) — même classe que l'applet absente déjà acceptée sous #5417.
- **Différentiel caractérisé** (15/12 05:41Z, les deux gardes chargées dans un même processus,
  `scanCommand` ; 2 138 commandes dédoublonnées : génération exhaustive + matrice écrite à la main +
  formes de sondes transposées sur les vrais noms) : **1 832 verdicts identiques, 0 refus levé,
  306 refus ajoutés** — 209 sur des formes qui lisent, 97 sur des formes qui ne lisent rien. Les
  479 formes marquées « lit » sont toutes refusées, **sauf 5** : la famille #5425 (substitution de
  commande vide sous Bash), hors périmètre ici. Les formes **intactes** et celles dont seul le verbe
  porte un accent grave ne changent **jamais** de verdict. Contre `main` : 786 refus ajoutés, dont
  480 viennent de rx#5420 et 306 d'ici.
  Corpus de la **suite du dépôt** (239 commandes distinctes, 269 appels dont 28 sans champ
  `command`) : 211 identiques, 28 ajoutés, 0 levé. Un seul cas gagne un « doute » sans refus : la
  deuxième forme de #5425.
- **Mutation** (15/12 05:36Z) : hook rx#5420 + les tests #5423 → **30 échecs / 323** ; fonction de
  rx#5420 restaurée → 29 échecs ; règle de l'antislash retirée → 4 échecs ; passe coupée → 38 échecs
  (les 9 de rx#5420 + les 29 nouvelles). Hook corrigé : 323 verts.
- **Limite** : #5425 (substitution de commande vide sous Bash) reste ouvert. Aucune commande de
  session réelle n'a été rejouée (interdiction #1785) : toutes les mesures sont synthétiques.

## La zone `cmd.exe` (revue ai-01 12/12 23:46Z, #5331)
`cmd.exe` reconnaît sa commande **interne** `type` même quand l'antislash est collé au mot :
`cmd /c "type\<chemin depuis la racine du lecteur>\sub\.claude.json"` **lit** le fichier depuis
PowerShell 5.1, PowerShell 7 et Git Bash (l'antislash ouvre un chemin depuis la racine du lecteur
du dossier courant). Le nom nu `cmd /c "type\.env"` désigne `<lecteur>:\.env` et ne lit que si ce
fichier y est ; sans guillemets depuis Git Bash, bash retire l'antislash et le `.env` du dossier
est lu. Hors de cmd, `type\.env` ne lit rien (bash : échappement ; PowerShell :
module introuvable). L'antislash **nu** termine donc un verbe là — et **seulement** là — où cmd.exe
est mentionné.

- **Déclencheur** : la commande **mentionne** `cmd`, `cmd.exe` ou `ComSpec`, n'importe où
  (`echo 'type\.env' | cmd` met le verbe *avant* le mot `cmd`). `$env:ComSpec /c` et
  `Start-Process cmd` ne sont pas des têtes `cmd /c` : la zone s'ouvre quand même.
- **Verbe** : `type` seul — le seul de la liste qui soit interne à cmd.exe —, en position de
  commande, **sans** préfixe de chemin (`C:\src\type\a.txt` reste un chemin, sous cmd comme
  ailleurs). Les commandes **externes** gardent l'antislash dans leur nom : `cat\<cible>`,
  `more\<cible>` sont introuvables sous cmd, rien n'est lu.
- **Séparateurs de cmd.exe** : la virgule, le point-virgule et le signe égal y sont des
  **séparateurs d'arguments**, pas des fins de commande — `type\;.env` lit `.env`. Ils découpent les
  jetons du segment du verbe. Le point-virgule n'y ferme le segment que **hors des guillemets de
  l'argument de `cmd` et sans antislash devant** : `cmd /c "type\;.env"`, `cmd /c "type ;.env"` et
  `cmd //c type\;.env` (Git Bash retire l'antislash) lisent et sont refusés ; `cmd /c type a.txt; echo .env`
  et `cmd /c "type\a.txt"; echo .env` passent — le point-virgule est celui du shell extérieur. Le
  tuyau et l'esperluette ferment toujours, même dans l'argument cité (`cmd /c "type a.txt & echo .env"`
  passe).
- **La regarde reste resserrée partout ailleurs** : hors de cmd, l'antislash n'est une fin de verbe
  que devant un blanc.
- **Enveloppe** : `/c`, `/k`, et la forme `//c` de Git Bash (MSYS retire une barre oblique ; cmd.exe
  n'accepte pas `//c` nativement). `cmd /k type .env` et `cmd //c type .env` — lus par le shell,
  passés par `main` — sont refusés depuis cette règle.

**Mesuré** (13/12, ce siège, cmd.exe 10.0.26300, marqueurs synthétiques, Git Bash, PowerShell 5.1
et 7) : `cmd /c "type\<chemin depuis la racine du lecteur>\sub\.claude.json"` — l'écriture du témoin
de la revue, `cmd /c "type\Users\MYIA\.claude.json"` — **lit** depuis les trois shells ; le nom nu
(`cmd /c "type\.env"`, `cmd /c type\.env`) ne lit que si `<lecteur>:\.env` existe ; un antislash
**double** est replié en un seul par Git Bash et lit aussi (sous PowerShell, c'est un chemin UNC :
rien n'est lu). Toutes ces formes sortaient à 0 sur la tête `998219ed` ; le correctif les refuse.
Par l'entrée standard (`echo 'type\.env' | cmd`), rien n'est lu sur ce siège : la zone la refuse
par nom. Hors de cmd, `type\.env` et `Copy-Item "C:\src\type\a.txt" D:\bk\.env` passent toujours
(le levé de #5331 reste acquis). **Oracle en vrai shell** (96 lignes jouées, mêmes octets de
garde) : cible lue et passée — `main` 32, tête `998219ed` 40, correctif **11**, toutes de la
famille de l'issue #5363 ; refus sans lecture (refus par nom, chemin introuvable) — 37, 1, 24.
**Différentiel** (13 824 commandes, les gardes chargées dans un même processus) : `main` →
correctif, 9 684 verdicts identiques, 4 140 refus levés, **aucun refus nouveau** ; tête
`998219ed` → correctif, 13 824 identiques. Aucune des 4 140 lignes levées ne mentionne `cmd` (ce
corpus ne porte pas de préfixe `cmd`). Sur un corpus cmd (29 400 textes d'outil — 10 enveloppes,
12 verbes, 49 suites du verbe, 5 fins — dont 2 940 textes intérieurs joués par cmd.exe) : tête →
correctif, 28 957 identiques, 0 refus levé, 443 refus nouveaux ; cible lue et passée — `main` 919,
tête 1 108, correctif 856, tous de la famille #5363 ou des commandes externes. **Mutation**
(31 mutants de la zone, joués sur une copie) : 30 tués — dont l'index du verbe rejoué dans le
texte brut, par la seule assertion qui l'épingle (ce mutant déplace 1 432 verdicts d'une famille
cmd de 168 168 commandes) — et 1 équivalent, mesuré (0 verdict différent sur 181 992 commandes).

**Non couvert — issue #5363** (mesuré le 13/12, annoncé à la revue) : les séparateurs collés au
verbe **sans** antislash (`type,.env`, `type;.env`, `type=.env`, `type^.env`, `type.env`,
`type+ .env`), un circonflexe **dans le mot du verbe** (`t^ype\<chemin>`, `ty^pe\<chemin>`,
`typ^e\<chemin>` : cmd.exe le retire avant de reconnaître sa commande, et le fichier est lu depuis
PowerShell 5.1, PowerShell 7 et Git Bash) et `cd /d <dossier>` (l'ancre du dossier est perdue)
lisent sous cmd.exe et passent encore sur les trois gardes — les 11 faux négatifs de l'oracle
pour les séparateurs et `cd /d`, le circonflexe mesuré après la revue ; hors de cmd.exe, les
formes de `type` ne lisent rien. De même pour les commandes **externes** quand les outils de Git
sont dans le `PATH` de cmd : le séparateur collé (`cat,.env`, `cat;.env`, `cat=.env`,
`cat^.env`, `cat/.env`, et de même `strings`, `head`, `tail`, `less`, `nl` — `more` pour le seul
circonflexe) lit sous cmd.exe et passe sur les trois gardes — mesuré par cmd.exe sur 2 940
textes, 13/12. Avec un blanc (`strings .env`, `head .env`), ces commandes sont refusées par les
trois gardes ; hors de cmd.exe, non mesuré pour ces commandes.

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
  intactes) — sortie 0, **aucune** ligne au journal. Correctif : l'antislash est dans la **regarde** —
  devant un blanc **seulement** depuis #5331, point suivant —, parité avec le backtick de
  PowerShell qui y était déjà (#5287). Contre-épreuves (mesurées, le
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
- **Composant de chemin nommé comme un verbe** (constat ai-01 12/12 10:02Z, #5331) : le correctif
  ci-dessus avait mis l'antislash **nu** dans la regarde. Un composant d'un chemin Windows porte
  alors le nom d'un verbe — `"C:\src\cat\a.txt"` est lu comme un `cat` suivi de `\` — et la commande
  sortait à **2** dès qu'une cible figurait dans le segment, alors que rien ne l'affiche (mesuré en
  vrai shell le 12/12, PowerShell 5.1 et Git Bash, fichiers factices : `Copy-Item`, `Test-Path`,
  `Get-Content`, `Get-Item`, `ls` et `echo` sur de tels chemins, marqueur jamais imprimé ; ai-01
  rapporte 0 avant #5317, ce siège a mesuré 9 formes à 2 sur `main` = `91648fd9`). La regarde ne
  retient donc l'antislash que **devant un blanc** : une fin de ligne (LF, CRLF, CR isolé) est la
  continuation de bash ; une espace ou une tabulation, c'est **cmd.exe**, qui reconnaît sa commande
  **interne** malgré l'antislash qui termine le mot — `type\ .env` et `cmd /c "type\ .env"`
  **lisent** le fichier (revue ai-01 12/12 16:01Z, puis mesure sur ce siège : marqueur imprimé avec
  une espace, une tabulation, sans guillemets, par `cmd /c` et `cmd //c`). Suivi d'autre chose,
  l'antislash est un échappement (bash) ou un caractère ordinaire (PowerShell : `type\.env` est une
  commande introuvable), jamais une fin de verbe — **sauf dans la zone `cmd.exe`** (§ « La zone
  `cmd.exe` »), où il refait une fin de verbe : cmd.exe reconnaît sa commande interne malgré lui, et
  `type\.env` y désigne un chemin depuis la racine du lecteur. Le
  **backtick** n'est pas restreint de même : en bash il ouvre une substitution de commande, et
  `cat` + backtick + `printf " .env"` + backtick **lit** le fichier quand la sortie commence par une
  espace (mesuré, marqueur imprimé) ; la forme collée `cat` + backtick + `echo .env` + backtick ne
  lit pas (`cat.env`, commande inconnue). **Différentiel** (les deux gardes chargées dans un même
  processus, 13 824 commandes : 6 en-têtes × 12 verbes × 24 suites du verbe × 8 fins) : 9 684
  verdicts identiques, 4 140 refus levés — tous dans la classe visée, un verbe suivi d'un antislash
  qui n'est pas devant un blanc —, **aucun nouveau refus** ; les lignes LF, CRLF, CR isolé, espace
  et tabulation sont identiques (576/576, 300 refus de chaque côté). **Mutation mesurée** (9 mutants,
  tous **tués**) : regarde de la tête `41fb9f5e` (fin de ligne seulement) — par les 6 assertions de
  refus `cmd`, et par elles seules ; antislash nu — par les 10 assertions de passe (les 9 de cette
  famille et celle du verbe collé sous `cmd /c`), et par elles seules ; pas d'antislash ; espace
  seule ; espace ou LF sans tabulation ni CR — par l'assertion CRLF et celle de la tabulation ;
  blanc ou lettre de chemin ; backtick
  restreint comme l'antislash — par la seule assertion de refus du backtick ; antislash suivi de
  n'importe quoi ; LF seule. Hors de ce correctif,
  déjà listé dans #5331 : l'orthographe du verbe (`ca` + antislash + `t .env` lit le fichier en vrai
  bash et passe, même famille que `c\at .env`).
- **Séparateurs collés au verbe interne sous `cmd.exe`** (mesuré 13/12, cmd.exe 10.0.26300, ce
  siège, marqueurs synthétiques) : `type,.env`, `type;.env`, `type=.env`, `type^.env`, `type.env`,
  `type+ .env` **lisent** le fichier sous cmd.exe et **passent** la garde (les trois gardes : exit
  0) ; hors de cmd.exe, rien n'est lu (PowerShell 5.1 et 7, Git Bash : mesuré le même jour). De
  même, `cd /d <dossier>` perd l'ancre du dossier — `cmd /c "cd /d .claude && type settings.json"`
  lit `.claude\settings.json` et passe. **Issue #5363** (mesures et matrice complète) ; voir
  § « La zone `cmd.exe` » pour ce que la zone couvre.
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
