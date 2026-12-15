# Hook `guard-credential-read` — refuse l'affichage brut des fichiers de clés (#5047)

**Script :** [`scripts/hooks/guard-credential-read.js`](../../../scripts/hooks/guard-credential-read.js)
**Tests :** [`scripts/hooks/tests/guard-credential-read.test.js`](../../../scripts/hooks/tests/guard-credential-read.test.js) (585 assertions, exécutées en CI — job `scheduling-harness`, `node` pur)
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
- **Effets assumés** : quand le **verbe** est déguisé, son opérande est lu sur le texte désaccentué :
  une cible déguisée elle aussi (`~/.clau` + accent grave + `de.json`) y est refusée (sur-refus).
  Quand le verbe est **intact**, la passe ne s'applique pas : un accent grave dans la seule **cible**
  (`Get-Content credential` + accent grave + `s.json`, que PowerShell 5.1 lit) relève de la passe
  principale, qui relit les jetons du segment sur le texte désaccentué (**#5423**, section suivante).
  La forme tuyau (`Get-ChildIt`em <cible> | Get-Cont`ent`) reste en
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
nom de la liste. La passe précédente (#5417) ne rejoue le texte désaccentué que pour un verbe
déguisé : un verbe intact était sauté.

**Remède** (option b de la note du coordinateur du 15/12 sur rx#5426) : dans la passe **principale**,
`tokenLines` (`scanSegment`) relit les **jetons** du segment sur le texte dont les accents graves
d'échappement sont retirés — seulement s'il en reste un. Le retrait des commentaires et celui de `*>`
ont porté sur le texte **brut**, où `` `" `` est un guillemet échappé et `` `$ `` un dollar échappé : la
lecture des guillemets, des commentaires et des flux reste celle de la passe brute, seuls les **noms**
sont recollés. La détection de verbe n'est pas rejouée sur le texte désaccentué, et la passe #5417
garde son filtre (verbe déguisé seulement).

**Première version, abandonnée** (tête `2882165f`) : le segment **entier** était relu sur le texte
désaccentué pour tout verbe, sans contexte — plus de retrait des commentaires ni de `*>`, et les
échappements PowerShell de la passe brute réécrits. Quatre contre-épreuves ajoutées sur `main` par
rx#5308 étaient alors refusées à tort (mesuré par le coordinateur : 4 échecs / 584) : commentaire bash
après une substitution fermée ; `$` échappé puis paire de `$` (sous-expression inerte) ; `$` échappé
puis `$(` invalide ; quote échappée dans une chaîne, puis `*>`. Aucune ne lit un fichier de clés.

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
  deuxième forme de #5425 (sonde en vrai shell du 15/12, nom synthétique : le troisième accent grave
  est non apparié, bash rend une erreur de syntaxe et ne lit rien — le doute reste, il ne coûte rien).
- **Reprise mesurée** (15/12, option b, sur rx#5420 `ecc991d5` et `main` `92838748`) : suite
  **585 assertions vertes**. Les quatre contre-épreuves ci-dessus passent (refusées sur `2882165f` :
  `dotenv` une fois, `glob` trois fois) ; les 28 formes de refus #5423 refusent toujours. Différentiel,
  mêmes corpus, `scanCommand(command, tool)` : contre `ecc991d5`, 1 832 verdicts identiques, **306
  refus ajoutés — tous sur une commande portant un accent grave —, 0 levé** ; contre `main`, 786
  ajoutés, 0 levé ; contre `2882165f`, **0 ajouté, 0 levé** (mêmes verdicts que la première version
  sur les 2 138). Corpus de la suite (239) : 211 identiques, 28 ajoutés, 0 levé.
- **Mutation** (15/12, reprise) : relecture des jetons coupée → **29 échecs / 585** (les 28 formes à
  verbe intact + 1 de boîte blanche) ; filtre `disguised` retiré → **5 échecs / 585** (les quatre
  contre-épreuves de rx#5308 + 1) ; règle de l'antislash retirée → 4 échecs ; hook `ecc991d5` + ces
  tests → 30 échecs. Hook de la PR : 585 verts.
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
- **Un `#` n'y ouvre rien, une duplication de flux n'y ferme rien** (merge de #5339 dans la PR #5308 ;
  mesure 14/12 sur `myia-web2`, cmd.exe 10.0.26100, marqueurs synthétiques) : le retrait du texte des
  commentaires (§ « Ce qui passe ») avait été appliqué dans la zone. Il y lisait un `#` comme un
  commentaire de shell, alors que cmd.exe le prend pour un argument ordinaire : `cmd /c "type a.txt
  # .env"` **lit** `.env` et sortait à 0 sur la tête `65090c05` de la PR — `main` refuse. Lu aussi par
  Git Bash (`cmd //c "…"`, `cmd //c '…'`, `cmd /c "…"` sous `MSYS_NO_PATHCONV=1`) et par
  `powershell -Command "cmd /c '…'"`. Une commande qui **mentionne** cmd garde désormais le texte de
  ses commentaires dans le scan. Effet assumé : `cmd //c echo hi && cat a.txt # see .env` ne lit rien
  (commentaire de bash) et est refusé, comme sur `main`. Même règle pour l'esperluette d'une
  duplication de flux (§ « Duplication de flux puis cible »), désormais appliquée dans la zone :
  `cmd /c "type a.txt 2>&1 .env"` **lit** `.env` et passait sur `main` (`c18c3c4a`) — cmd.exe place la
  redirection parmi les arguments, comme PowerShell (`cmd //c "echo one 2>&1 two"` imprime `one two`).
  Sans guillemets sous Git Bash, `cmd //c type a.txt 2>&1 .env` **lit** aussi : bash applique
  lui-même la duplication et cmd.exe reçoit `type a.txt .env` (`cmd //c echo one two 2>&1 three`
  imprime `one two three`) — la forme passait sur `main` **et** sur la tête. `cmd /c "type a.txt &
  echo .env"` et `cmd /c "type a.txt 2>&1 & echo .env"` passent toujours. **Instrument** : sous Git
  Bash, `/c` nu devient `C:/` pour un programme natif — `cmd /c "…"` n'y lance rien sur ce siège ; la
  forme qui lance est `//c`.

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
    doute le verbe est lu comme nourri, et la garde refuse. Cette carte est calculée **une fois** sur
    toute la commande (une passe linéaire), et non par un regard arrière par verbe.
  - **Opérande dynamique + redirection tous flux** (revue ai-01 du 12/12, item bloquant 1) : retirer le
    `*` de `*>` fait disparaître le refus que le joker apportait. Si l'opérande de la **commande du
    verbe** est dynamique — sous-expression `(…)`, variable `$…`, tableau `@(…)`, bloc `{…}` — le verbe
    lit un ensemble **calculé** : on ne peut pas dire s'il contient une cible, donc la garde refuse en
    dur. `Get-Content (Get-ChildItem) *> journal`, `Get-Content $f *> journal`,
    `Get-Content @(Get-ChildItem) *> journal`, `Get-Content { Get-ChildItem } *> journal` sont refusés
    (ils passaient sur la tête de la PR #5308 ; `main` les refusait, par le joker nu). La règle ne porte
    que sur la redirection **de la commande du verbe** : sans redirection, l'opérande dynamique reste ce
    que `main` avait décidé (`Get-Content $f` passe) ; et la redirection d'une **autre** instruction ne dit
    rien de l'opérande de ce verbe (le repro 7474244979 — un verbe cité dans une chaîne, une redirection
    dans la ligne suivante — passe toujours). Seuls les caractères **de premier niveau** comptent : un `$`
    dans une chaîne n'est pas une variable.
  - **Opérande APRÈS la redirection** (revue web1 du 13/12, item bloquant 1) : sous PowerShell la
    redirection se place parmi les arguments, et ce qui vient **après** elle est encore un opérande —
    `Get-Content *> journal (Get-ChildItem -Force)` lit le dossier entier, `Get-Content *>&1 $f` lit `$f`.
    Seul l'opérande d'**avant** était examiné : ces formes sortaient à 0 sur la tête `87c4db0c` (`main`
    les refusait, par le joker nu). Désormais, dès que la commande du verbe porte une redirection, ce qui
    suit la redirection **hors sa cible** est examiné comme un opérande : le jeton ou le groupe `(…)`
    écrit après `> journal` ou `>> journal`, et tout ce qui suit une duplication `*>&1`, `2>&1`. Une
    cible nommée y est refusée comme tout opérande ; un opérande **dynamique** — sous-expression,
    variable, `@(…)`, splatting `@args` — déclenche le refus en dur, de même qu'un **texte que le scan ne
    sait pas lire** après la redirection (un guillemet typographique, `--%`) : fail closed, des deux
    côtés de la redirection. Un texte inconnu **avant** elle n'a pas besoin de règle : le `>` y est lu
    hors niveau, le `*` de `*>` n'est pas retiré et le refus est celui de `main`. **Mesure 13/12**
    (shells 5.1 et 7.7.1, fixtures synthétiques) : `Get-Content *> journal (…)`, `Get-Content *>&1 (…)`,
    `Get-Content *>&1 $f`, `Get-Content *>> journal $env:TARGET`, `Get-Content -Tail 5 *> journal
    (gci -Force)` lisent — sauf `Get-Content *>&1 @args`, où `@args` était vide dans la fixture
    (paramètre obligatoire absent). Quand `Get-Content` a déjà reçu son chemin, l'opérande d'après la
    redirection est un second argument positionnel : erreur de liaison, **rien lu**
    (`Get-Content foo.txt *> journal (gci -Force)`). Le même texte est le `-Path` de `Select-String`,
    qui **lit** (`Select-String E *> journal (gci -Force)` : le contenu des cibles se retrouve dans le
    journal ; avec un motif auquel aucune ligne ne correspond, rien n'est imprimé). La garde ne connaît
    pas les signatures des commandes : les deux sont refusées — la seconde parce qu'elle lit, la
    première sans coût, le shell l'a déjà refusée.
  - **Un `*>` réel seulement** (mineur 2 de la même revue) : la règle « opérande dynamique + redirection »
    ne s'applique que si le scan a **retiré** un `*`. La forme collée `Get-Content $f*>out.log` n'est pas
    une redirection pour PowerShell : `foo.txt*>out.log` est **un seul argument littéral**, le shell
    cherche un fichier de ce nom et n'en crée aucun (mesuré 13/12, 5.1 et 7.7.1 : aucun `out.log` ; il
    l'est après un guillemet fermant, `Get-Content "foo.txt"*>out.log`, et avec un blanc). Elle sort
    comme sur `main`. Après un guillemet fermant, le `*` n'est pas retiré (voir Limites) : la forme
    reste refusée, et à raison pour `Select-String` — le motif est collé à la redirection et le groupe
    `(gci -Force)` est son `-Path` (lecture mesurée).
  - **Forme `-Param:valeur`** (revue ai-01 du 12/12, item bloquant 2 ; revue web1 du 13/12, item
    bloquant 2) : la valeur du paramètre est un
    chemin, le préfixe ne l'est pas — `-Path:.env`, `-LiteralPath:.env` sont refusés comme `--option=.env`
    l'est. Même garde que pour `--option=` : la valeur doit avoir l'air d'un chemin (`.`, `~`, `/`, `$`,
    ou une racine Windows) ; `-ErrorAction:SilentlyContinue` n'en est pas un. La règle vaut dans
    **toute** commande d'un verbe d'affichage, **avec ou sans redirection `*>`** : sur la tête
    `87c4db0c`, `Get-Content -Path:credentials.json` était refusé et `Get-Content -Path:credentials.json
    *>&1` sortait à 0 (mesure 13/12). Le nom du paramètre n'est pas interprété, sauf pour celui dont la
    valeur n'est **jamais un chemin lu** : `Pattern` (le motif de `Select-String` — sur-refus majeur de
    la revue du 13/12 : `Select-String -Pattern:.env app.log` parcourt le seul `app.log`) et `Exclude`
    (un nom à écarter : mesuré, `Get-Content -Exclude:.env -Path .\*` lit les autres fichiers du dossier,
    pas `.env`). Seuls les noms **entiers** comptent : `-Pa:.env` est `-Path` (refusé) ; une abréviation de
    `Pattern` ou d'`Exclude` (`-Pat:.env`, `-Ex:.env`) est refusée, faute de savoir quel paramètre elle
    nomme. `Filter` et `Include` **choisissent** les fichiers lus : `-Filter:.env`, `-Include:.env` sont
    refusés (`Get-Content -Filter:.env -Path .\*` lit `.env`).
  - **Texte des commentaires** (mineur 1 de la même revue) : sous les deux outils, le texte d'un
    commentaire n'est pas examiné — `cat foo.txt # uses 2>&1, see .env docs` passe (il était refusé : le
    `&` du `2>&1` écrit dans le commentaire fermait le segment du verbe, et `.env` arrivait en opérande ;
    rien n'est lu, mesuré 13/12 en git bash). Un `#` ouvre un commentaire en début de texte ou après un
    blanc, `;`, `|`, `&`, `(`, hors chaîne ; collé à autre chose (une lettre, un `$`, un antislash), il
    n'ouvre rien. Le texte est retiré, jamais la fin de ligne : un `#` qui suit un retour chariot n'est
    pas lu comme un commentaire (mesuré 13/12 : sous bash le fichier qui suit est lu), et la fin de
    ligne d'un commentaire se juge comme les autres — une parenthèse encore ouverte continue
    l'instruction, le refus est conservé. **Sur-refus résiduel, mesuré 14/12** (remarque non bloquante de
    la revue web1) : une **virgule** dans le commentaire désarme la levée du `*>` (la règle virgule lit
    le segment brut, commentaire compris, cf. `stripRedirectSpecs`) — `Get-Content foo.txt *> out.log
    # uses 2>&1, see the docs` reste refusé, alors que la même ligne sans virgule dans le commentaire
    passe (0) ; le `2>&1` du commentaire n'y est pour rien (mesuré). Rien n'est lu : refus sans risque.
  - **Fin de ligne dans une sous-expression** (revue web1 du 14/12, item bloquant) : le refus « opérande
    dynamique » est levé quand le `*>` arrive **après une fin de ligne** — la redirection est alors celle
    d'une autre instruction (le repro 7474244979 ci-dessus). La fin de ligne était cherchée dans le texte
    brut. Or, dans une chaîne entre guillemets doubles, `$(` rouvre du code : `Get-Content "$(gci $f |` +
    fin de ligne + `% Name)" *>&1` portait bien sa redirection, et passait (exit 0 sur la tête
    `4e856327` ; `main` refuse). Lecture mesurée 14/12 (5.1 et 7.7.1, fixtures synthétiques) : cette
    forme, ses variantes `*> out.log`, `*>> out.log`, CRLF, un saut de ligne avant le séparateur, un
    bloc de script dans la sous-expression, une continuation par backtick à la place du saut, `*>&1`
    derrière `-Path:`, et l'alias `cat`. Désormais seule compte une fin de ligne **de premier niveau et
    hors de toute sous-expression `$(` ouverte**. Frères mesurés le même jour, **trous de `main`** (exit 0
    sur `main`, sur la tête et après correctif ; lecture sur 5.1 et 7.7.1) : la même forme avec des
    parenthèses non citées, un `$(` ou un `@(` de premier niveau — #5331.
  - **Commentaire dans une substitution par backtick, `$` échappé, PID** (vérification indépendante du
    14/12, troisième passe — régressions de la branche sous bash, que `main` refusait) : deux mécanismes de
    la pile de guillemets laissaient lire une cible. (1) Le texte d'un commentaire était retiré jusqu'à la
    fin de ligne et **avalait le backtick fermant** d'une substitution : ``cat a`: # x` b .env``,
    ``cat "a`: # x` b" .env``, ``cat a`: # x` .env``, et le `#` écrit dans un `$()` imbriqué —
    ``cat a`echo $(echo # x)` b .env`` (l'échec de l'analyse interne n'arrête pas la commande). Sous bash
    le backtick fermant termine le commentaire : il borne désormais le retrait. (2) `$'` ouvrait une
    chaîne ANSI-C **sans regarder le `$`** ; or `\$'` est un dollar littéral et `$$'` le PID, suivis d'une
    quote simple ordinaire. Le `\'` échappait la quote, la chaîne se fermait au mauvais endroit, et le `#`
    qui suivait avalait la cible : ``cat \$'a\'' # x' y .env``, ``cat $$'a\'' # x' y .env``. **Mesure
    14/12** (ce siège, marqueurs synthétiques) : les 140 cas bash du corpus de cette passe, rejoués dans
    git bash, 87 lisent une cible. Formes que `main` refuse et qui lisent : 58 tolérées par `4e856327`
    et `44d47d91`, 0 après correctif ; refus neufs par rapport à `main` sur ce corpus : 0. Sans lecture,
    et désormais tolérées alors que `main` refusait : 28 (20 que la tête tolérait déjà, 8 qu'elle
    refusait encore — effet de la lecture correcte de `\$'` et `$$'`, par exemple
    ``cat \$'a\'' x' # .env' y .env``). **Instrument** : un `bash -c <chaîne>` lancé depuis Windows perd un
    antislash devant une quote (`$'a\\'` arrive `$'a\'`), et le shell exécute une autre commande que celle
    que la garde a jugée ; la sonde passe la commande par **stdin** (`bash -s`).
  - **Coût du scan** (mesure 12/12) : le segment d'un verbe s'arrête au **verbe suivant**. Sans cette
    borne, une ligne qui enchaîne beaucoup de verbes donnait à chaque verbe tout ce qui suivait — 2 000
    verbes sur 42 Ko : 16 889 ms sur la tête de la PR #5308, et 16 454 ms sur `main` (même forme, que
    `main` laisse passer : la forme quadratique existait déjà sur `main`). La borne ne perd aucun jeton :
    chaque jeton du texte reste dans le segment d'un verbe (le sien, ou celui du verbe suivant). Mesure
    après correctif : 258 ms et 214 ms. **Tête corrigée le 13/12** (mesure de la passe indépendante, `scanCommand` en
    processus, médiane de 3, PowerShell, 42 000 caractères, 2 000 verbes) : sur la forme
    `(cat foo.txt) x` répétée — celle où `main` est quadratique (17 152 ms) — la borne tient :
    27 ms, contre 17,6 ms sur `87c4db0c` et `addc1e24`. Sur la même ligne où chaque verbe porte un
    `*>` (`(Get-Content *> a) x`), 68 ms contre 41 ms sur `addc1e24` et 28 ms sur `87c4db0c` —
    `main` refuse au premier verbe (17 ms), son chiffre n'est pas comparable. Le correctif coûte
    donc ≈ 27 ms sur cette ligne pathologique, pour un absolu de 68 ms. **Suite d'antislashs** (mesure
    14/12, troisième passe) : la classe du préfixe de chemin de `VERB_RE` portait l'antislash à côté de
    son terminateur — deux classes qui se recouvrent dans une alternative répétée, retour arrière
    exponentiel, depuis `87c4db0c`. ``cat "` + 28 antislashs + ``" .env`` : 5 363 ms puis 5 137 ms sur
    `44d47d91` (306 à 364 ms à 24, plus de 20 s à 32 d'après la vérification), 0,1 ms sur `main` comme
    après correctif (2 000 antislashs : 0,7 à 0,8 ms). La langue reconnue est inchangée : tout antislash interne termine un
    groupe, l'ancienne classe décrivait la même langue de façon ambiguë (différentiel sur 100 000
    chaînes aléatoires : 0 différence de portée).
  - **Témoin en shell réel (mesure 13/12)** : 1 373 formes de PowerShell — les formes nommées de la
    revue et un représentant par famille du corpus de 34 690 — jouées dans PowerShell 5.1 et 7.7.1 sur
    des fixtures synthétiques, et 14 formes de bash dans git bash. **Sur ce témoin**, aucune des 107
    formes que `addc1e24` laissait passer alors que `main` refusait (214 lignes-moteur, 2 sautées,
    105 commandes distinctes) ne lit une cible. Ce témoin n'était **pas exhaustif** : la passe
    indépendante du 13/12 a trouvé, hors de lui, 22 formes qui lisaient une cible sous un « passe »
    (6 sous bash, `#` pris pour un commentaire après un blanc échappé ou une désynchronisation `$()` ;
    16 en PowerShell, opérande dynamique entre guillemets après `*>`), et 1 des 107 formes levées
    n'avait pas été jouée (cible de redirection entre guillemets). Le correctif du 13/12 refuse ces
    22 formes (rejouées, exit 2). Les formes qui lisaient une cible sous un « passe » **sur
    `addc1e24`** — des trous déjà présents sur `main` (voir Limites) — sont 33 sur les deux moteurs,
    4 sur le seul 7.7.1, et une forme bash que la vérification compte comme lecture mais que je ne
    reproduis pas : rejouée dans un script bash, le `#` ouvre un commentaire et rien n'est lu
    (mesure 13/12, ce siège). Sur `addc1e24`, 315 refus neufs par moteur, dont 82 lisaient ; sur les
    233 autres, 215 sont des commandes que PowerShell refuse avant d'exécuter. Enfin, 19 commandes du
    témoin (38 observations) ont expiré à 6 s alors que le marqueur était déjà présent dans leur
    propre cible de redirection (`Get-Content * *> out.log` et variantes) : elles comptent comme
    lectures, pas comme non-lectures.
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
  fermant n'est jamais retiré : `"*"` est un joker opérande. Faux positif assumé, forme rare. Mesure
  13/12 (5.1 et 7.7.1) : la redirection y est réelle (`out.log` écrit) ; l'opérande écrit après elle est
  un second argument positionnel pour un `Get-Content` déjà pourvu de son chemin (erreur de liaison,
  rien lu — le refus ne coûte rien), et le `-Path` de `Select-String`, qui **lit**
  (`Select-String 'E|z'*>out.log (gci -Force)` : le contenu des fichiers parcourus se retrouve dans
  `out.log`). La garde ne distinguant pas les commandes, la forme reste refusée.
- **Variables non résolues** : `F=~/.env; cat $F` passe (la garde ne résout pas les variables).
- **Opérande dynamique sans `*>`** (constat 13/12, #5331 — hors du changement `*>`) : sans redirection
  tous flux, un opérande dynamique reste ce que `main` décide, et `main` le passe alors que le shell lit
  le dossier entier : `Get-Content $f`, `Get-Content $env:TARGET`, `Get-Content (Get-ChildItem)`,
  `Get-Content (Get-ChildItem -Force)`, `Get-Content @(Get-ChildItem)`, seuls ou suivis de `2>&1`,
  `2>$null`, `> out.log`, `-Encoding utf8`, `-Tail 5` ; `Get-Content -Tail 5 2>&1 $f` ;
  `Select-String . (gci -Force)`. Lecture mesurée sur 5.1 et 7.7.1 : 32 formes sur les deux moteurs,
  4 autres sur le seul 7.7.1 (`(gci $HOME/.claude)` en opérande, seul ou après `2>&1`, `2>$null`,
  `> out.log`) — sous 5.1 le fichier est lié par son **nom** et lu dans le dossier courant. Décision de
  `main` conservée : la règle du 12/12 ne porte que sur la redirection. Variante mesurée le 13/12
  (seconde passe indépendante, X09) : la même forme dans une commande qui **suit** une redirection
  levée — `$f='.env'` puis `Get-Content *> out.log; Get-Content "$f"` — passe sur la tête alors que
  `main` refusait la ligne (à cause du joker nu de `*>`) ; la seconde commande relève de cette limite,
  pas du levage.
- **Sur-refus mesurés 13/12** (refus sans lecture ; #5331, seconde famille) : `Select-String -Pattern
  .env app.log` à blancs (seul `app.log` est parcouru ; refus de `main`, conservé — la forme collée
  `-Pattern:.env` passe depuis la revue du 13/12) ; `Get-Content -Filter:.env -Path .` (un dossier :
  rien lu) ; `Get-Content *>&1 @args` quand `$args` est vide (paramètre obligatoire absent) ;
  `Get-Content foo.txt *> journal (gci -Force)` et toutes les formes où un second argument positionnel
  suit la redirection d'un `Get-Content` déjà pourvu de son chemin (erreur de liaison, rien lu) ;
  l'abréviation `-Ex:.env`, refusée faute de savoir quel paramètre elle nomme. Les 233 refus neufs sans
  lecture observée (par moteur), lus sur les réponses réelles de 5.1 : 215 sont des commandes que
  PowerShell refuse avant d'exécuter ; les 18 autres réponses ne lisent rien (autre réponse, sans
  sortie, dossier, chemin introuvable).
- **Coût pathologique d'un texte court** (mesuré 13/12 par la passe indépendante, sur `main` comme
  sur la tête corrigée) : un segment de 66 caractères (`x\a\` répété 16 fois après un séparateur) expire
  à 20 s (processus tué) ; 12 répétitions (50 caractères) prennent ≈ 1,6 s. **Mécanisme isolé et corrigé
  le 14/12** : même cause que la suite d'antislashs (voir « Coût du scan »). Mesure 14/12, en processus,
  sur `cat foo.txt; ` suivi de `x\a\` répété : 12 répétitions 251 ms sur `main` et 286 ms sur
  `44d47d91`, 0,3 à 0,5 ms après correctif ; 64 répétitions (269 caractères) 0,1 ms.
- **Séparateur à l'intérieur d'une substitution par backtick** (mesuré 14/12, git bash, marqueurs
  synthétiques ; trous de `main`, hors du changement `*>`) : un `;` ou une fin de ligne écrit **dans** la
  substitution termine l'instruction pour le scan, alors que le shell continue la commande.
  ``cat a`echo x; # y` .env``, ``cat a`: ;# x` b .env`` et ``cat a`: # x`` suivi d'une fin de ligne puis
  de `` ` b .env`` lisent `.env` et passent, sur `main`, sur la tête et après le correctif du 14/12 : la
  carte de premier niveau ne suit pas l'imbrication des backticks. Complément du 14/12 à #5331.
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
  pour les deux outils et n'étend que des segments : elle ne peut pas ouvrir de passe. **Trou résiduel,
  mesuré 13/12** (5.1 et 7.7.1) : la continuation ne porte que sur la ligne qui suit la virgule — une
  **ligne de commentaire** ou une **ligne vide** entre les deux ferme le segment du verbe, et la cible
  de la ligne d'après n'est plus examinée. `Get-Content a.txt,` + fin de ligne + `# note` + fin de
  ligne + `.env`, et la même forme avec une ligne vide à la place du commentaire, **lisent** `.env` et
  passent, sur `main` comme sur la tête corrigée (#5331). **Effets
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
