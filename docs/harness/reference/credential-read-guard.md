# Hook `guard-credential-read` — refuse l'affichage brut des fichiers de clés (#5047)

**Script :** [`scripts/hooks/guard-credential-read.js`](../../../scripts/hooks/guard-credential-read.js)
**Tests :** [`scripts/hooks/tests/guard-credential-read.test.js`](../../../scripts/hooks/tests/guard-credential-read.test.js) (assertions exécutées en CI — job `scheduling-harness`, `node` pur ; le compte se lit dans la sortie de la suite, jamais recopié ici, #5585)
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

> Hors fichiers, une seconde cible depuis #5511 : l'**environnement d'un conteneur** imprimé par
> `docker`/`podman` (`inspect`, `compose config`, `exec … env|printenv`) — voir la section
> « Famille docker/podman » en fin de document.

**Verbes :** `cat`, `type`, `Get-Content`, `gc`, `sls`, `Select-String`, `strings` — la liste de
l'issue — **plus `head`, `tail`, `less`, `more`, `nl`** (ajout de cette lane : ces verbes impriment
un fichier comme `cat` ; sans eux la garde se contourne en changeant un mot) — **plus `tac`, `od`,
`xxd`, `base64`, `shuf`, `dd` (opérande `if=`), `Format-Hex`, `Import-Csv`** (#5331, décision
ai-01 du 30/12, point 1 : les seuls programmes qui **ne savent que tout montrer** ; un programme qui ne
montre que des noms — `grep`, `sed`, `awk`, `cut`, `tr`, `findstr` — ou rien — `wc`, `Get-Item`,
`cp` — reste hors liste, refuser celui-ci pousserait vers un détour pour une lecture bénigne).
Sont reconnus : le préfixe de chemin (`/usr/bin/cat`), `.exe`, `sudo`, `command`, `exec`, les
affectations `VAR=valeur`, `env VAR=…`, `cmd /c type …`, `powershell -Command …`.

**`sort` est l'exception de la liste** (revue ai-01 du 30/12, point 2) : sous l'outil PowerShell,
`sort` est l'alias de `Sort-Object` — il **ordonne des objets, il ne lit aucun fichier** ;
`Get-ChildItem | sort Name`, `ls | sort Name`, `Get-ChildItem | sort LastWriteTime -Descending |
select -First 5` étaient refusés **à tort**. Sous l'outil Bash, `sort <fichier>` lit et affiche le
fichier, et le `SORT` de `cmd.exe` aussi : `cmd /c sort <cible>` reste donc refusé, et `sort`
n'est un verbe d'affichage que **derrière une chaîne `cmd.exe`** ou **sous l'outil Bash**. Un
suffixe d'exécutable (`sort.exe`, `sort.com`) ou un chemin complet reste un verbe, sous les deux
outils ; `sort` **nu** n'en est un que sous Bash. Un `sort` **dans une chaîne** n'est pas un verbe :
`cmd /c echo sort` ne lit rien.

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
| après une enveloppe | `sudo`, `command`, `exec`, `env`, `cmd /c`, `cmd /k`, `cmd /r`, `powershell -Command`, `pwsh -Command`, `powershell -ExecutionPolicy Bypass -Command`, `"C:/Program Files/PowerShell/7/pwsh.exe" -Command`, `pwsh -CommandWithArgs` (ces trois dernières depuis #5483 ; depuis #5486 : les préfixes de `-Command` — `-Co`, `-Com`, `-Comm`… —, un `--%` entre les interrupteurs, `powershell -NoProfile --% -Command`, et depuis sa revue, sous l'outil `PowerShell`, un `--%` entre un interrupteur et sa valeur, `powershell -ExecutionPolicy --% Bypass -Command`, plus un jeton `--…` pris pour valeur, `powershell -ExecutionPolicy --Bypass -Command` ; depuis #5525, l'enveloppe **sans interrupteur terminal** — la commande implicite de l'hôte de 5.1 : `powershell -NoProfile gc .env`, `powershell gc .env`, `powershell -ExecutionPolicy Bypass gc .env`, et sous bash `powershell -NoProfile -ExecutionPolicy --% gc .env`), `xargs`, `timeout`, `nice`, `nohup` |
| après une enveloppe **avec ses options** (#5331) | `env -u HOME cat .env`, `env -C . cat .env`, `env --unset=X cat .env`, `env -i /bin/cat .env`, `env -- cat .env`, `command -p cat .env`, `command -- cat .env`, `exec -a z cat .env`, `exec -c cat .env`, `nice -n 10 cat .env`, `timeout -k 5 10 cat .env`, `timeout -s KILL 5 cat .env`, `xargs -n 1 cat .env` — une option **qui prend un argument**, `--`, une enveloppe **répétée** (`nice -n 10 nice -n 10 cat .env`) ; l'option est lue avec sa valeur, collée (`-n5`, `--signal=KILL`) ou séparée (`-n 5`) ; les options courtes groupées (`xargs -rn1`, `xargs -0r`, `env -vu HOME`) et toute option inconnue en `-…` sont sautées |
| après une enveloppe **par son chemin complet** (#5331) | `/usr/bin/env cat .env`, `/usr/bin/nohup cat .env`, `/usr/bin/timeout 5 cat .env`, `/usr/bin/xargs cat .env`, `C:\Windows\System32\cmd.exe /c type .env`, `cmd /c C:\Windows\System32\cmd.exe /c type .env` |
| après une enveloppe **qui n'était pas listée** (#5331) | `stdbuf -o0 cat .env`, `stdbuf -oL cat .env`, `coproc cat .env` (le `coproc` de bash lit le fichier dans un tube), `cmd /c start /wait /b cmd /c type .env` (`start` de cmd.exe) |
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

**Trois familles hors position de commande** (volet suivant de #5315) : la **liste à virgules**
PowerShell — `Get-Content .env,x.txt` (la virgule y est l'opérateur de tableau) ; le **verbe alimenté
par un pipeline de fichiers** — `Get-ChildItem * | Get-Content`, `gci | cat`, `… | Where-Object …
| Get-Content` (un étage amont `Get-ChildItem`/`gci`/`ls`/`dir`, `Get-Item`/`gi`, `Resolve-Path`/`rvpa`
fait lire au verbe les fichiers qu'il énumère ; un étage de texte — `git status 2>&1 | cat` — passe
toujours) ; la **lecture .NET** — `[System.IO.File]::ReadAllText('.env')` et ses sœurs `ReadAllBytes`,
`ReadAllLines`, `ReadLines`, `OpenText`, `OpenRead`, `Open`, `…Async`, alias `IO.File` (les arguments
sont classés comme un opérande de verbe).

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
passait. Les mots lus sont `cd`, `chdir` (alias cmd.exe et alias PowerShell, #5414), `pushd`,
`Set-Location` et `sl`, et le premier mot qui les suit est pris pour le dossier : `Push-Location`,
`cd --`, `cd -L`, `cd -Path`, `cd -LiteralPath`, `Set-Location -Path` ne portent pas l'ancre (résidu
mesuré, voir « Bilan de la revue indépendante »).

Le `cd` d'ancre qui **suit un retour chariot seul** porte l'ancre depuis #5315 : `VERB_SEP`, qui
porte `\r`, sert de classe de début d'instruction à `CD_RE` et `CD_CMD_RE` (#5394). `echo hi` + CR +
`cd .claude; gc settings.json` lit le fichier sous PowerShell 5.1 comme sous PowerShell 7 et est
refusé ; deux assertions l'épinglent (refus, contre-épreuve sans lecture). Mesure du 20/12 en
processus, `main` contre elle-même sans ce `\r` sur 2 784 textes : 720 refus nouveaux, aucun refus
levé ; les 1 728 textes sans CR isolé gardent leur verdict.

**Ce qui n'est pas une position** : un mot-clé ou un verbe **au milieu** d'une ligne (`echo then cat
.env`, `echo more .env`), une table ou un nom de variable (`@{type = 1}`, `foreach ($cat in …)`), une
chaîne qui cite le verbe (`Write-Host 'ne pas faire : type .env'`).

**La limite d'une chaîne** : la garde ne lit pas les guillemets ; un séparateur ou un mot-clé écrit
dans une chaîne est vu comme dans le reste de la ligne. Une chaîne passe quand aucun mot-clé de la
liste ne précède le verbe et qu'aucun caractère de tête (séparateur, parenthèse, accolade, guillemet,
`$`, `!`, ou `=` après une variable de PowerShell) ne se trouve entre le début de la chaîne et le verbe. `Write-Host 'x type .env'` passe ;
`Write-Host "type .env"` et `Write-Host 'x; type .env'` étaient refusés sur `main` alors que le
shell n'affiche que du texte — la seconde forme est levée depuis #5331 (voir ci-dessous), la
première reste refusée (le verbe est **en tête** de la chaîne : sur-refus borné, mesuré).

**La chaîne est l'argument d'un appel d'affichage (#5331, revue ai-01 du 30/12, point 1)** : le
refus d'une chaîne dont le texte ressemble à un verbe d'affichage est **levé** quand — et seulement
quand — la chaîne est l'**argument littéral d'un appel de commande d'affichage** (`Write-Host`,
`Write-Output`, `echo`) et que rien ne peut reprendre sa sortie.

La règle est **positionnelle**, jamais lexicale : elle ne regarde pas le mot qui **commence** la
chaîne. `Write-Host 'then type .env'` passe (le shell n'affiche que du texte) ; `iex 'return gc
<cible>'` est **refusé** — `return` et `throw` **affichent** le contenu hors fonction (mesure du
30/12, ce siège, PowerShell 5.1.26100 et pwsh 7, sentinelle de synthèse : la sentinelle
**apparaît**), et une chaîne donnée à `iex`, `Invoke-Expression`, `[scriptblock]::Create`, `bash -c`,
`pwsh -c` est du **code**, pas du texte. C'est la position qui décide, pas le mot.

Cinq conditions, toutes vérifiables :

1. la chaîne est **au premier niveau** du texte — pas imbriquée dans une autre chaîne ;
2. le verbe n'est pas dans une **sous-expression** `$( … )` de la chaîne : une double-quille
   interpole (`"x; $(gc <cible>)"` affiche le fichier) ; entre simples quotes, rien ne s'interpole ;
3. la **tête** de l'énoncé est la commande d'affichage suivie de mots simples et de chaînes
   fermées — ni groupe `(`/`{`, ni variable `$`, ni interrupteur `-`, ni redirection, ni virgule ;
4. ce qui **précède** l'énoncé ne contient ni groupe, ni variable, ni **mot de définition**
   (`Set-Alias`, `New-Alias`, `sal`, `nal`, `function`, `filter`, le lecteur `alias:`) : une
   commande d'affichage **redéfinie** n'est plus celle qu'on croit (`Set-Alias Write-Output
   Invoke-Expression` affiche le fichier — mesuré) ;
5. la **queue** de l'énoncé ne fait rien de plus : un `;` termine l'énoncé ; une fin de ligne le
   termine **sauf si le premier caractère utile de la suite est `|`** (un étage de pipeline en tête
   de ligne reprend la sortie) ; un `#` en mode argument ouvre un commentaire jusqu'en fin de ligne ;
   le reste ne contient que des mots simples.

Il s'y ajoute une condition **antérieure** : le verbe **en tête** de la chaîne garde le refus de
`main` (`Write-Host "type .env"`, `Write-Output 'gc .env'`) — c'est un **sur-refus borné**, mesuré
sans lecture : le shell n'affiche que du texte. Il est assumé : lever ce cas ouvrirait une classe
nouvelle (une chaîne dont le **premier mot** est un verbe) que la revue n'a pas demandée.

L'outil `Bash` n'est pas concerné : les formes bash de la même famille (`echo 'then cat .env'`,
`git commit -m 'then cat .env'`) gardent leur verdict — la décision d'ai-01 du 30/12 porte sur les
treize chaînes PowerShell.

Les **treize chaînes** de la revue (`Write-Host 'then type .env'` …) sont donc passantes : elles
étaient refusées **à tort**. La forme `Write-Host a=type .env` passait déjà.

**Sur-refus bornés** (mesurés le 30/12 en vrai shell : refusés, et **rien n'est lu**) : un
interrupteur dans la tête (`Write-Host -NoNewline 'x; type .env'`), une variable ou un groupe
devant l'appel (`$r = 'x; type .env'`), une chaîne de plus de 256 caractères avant le verbe, une
interpolation `$( … )` devant le verbe, un `|` en tête de ligne suivante, le verbe en tête de la
chaîne. Ces refus sont **assumés**
et bornés : ils valent mieux qu'un laisser-passer, et ils sont énoncés ici pour qu'un agent qui se
les heurte sache pourquoi.

## Programmes externes sous `cmd.exe` : séparateur collé puis blanc (#5418)

La zone `cmd.exe` (section suivante) ne relisait que `type`. Pour un **programme externe** de la
liste — `cat`, `strings`, `head`, `tail`, `less`, `more`, `nl` —, un séparateur **collé** au nom du
programme et **suivi d'un blanc** termine le mot du programme : cmd.exe le lance, il reçoit un
opérande propre et **lit**. La regarde du verbe ne voit rien (le séparateur collé n'y est pas) : 17
faux négatifs sur `main`, mesurés par `po-2023` le 14/12 en vrai shell (marqueurs synthétiques), et
les mêmes sur la tête de rx#5413 (qui porte le verbe interne, #5363).

- **Déclencheur** : la même mention de `cmd` que la zone. Le programme en position de commande,
  avec ou sans préfixe de chemin, avec ou sans `.exe`/`.com`.
- **Refusé** (`cat` pour l'exemple, même chose pour les six autres) : `cat, .env`, `cat; .env`,
  `cat= .env`, `cat^ .env`, `cat/ .env`, et plusieurs séparateurs collés — `cat,, .env`, `cat=,
  .env`, `cat,^ .env`, `cat^, .env` (mesure du 17/12). Sous Git Bash, **hors guillemets**, l'antislash
  de bash remet le séparateur à cmd.exe : `cmd //c cat\; .env`, `cat\, .env`, `cat\^ .env`,
  `cat\= .env`, `cat\/ .env` lisent.
- **Le point-virgule ne compte que là où il parvient à cmd.exe** : dans un guillemet du shell
  extérieur — collé au programme (`cmd /c "cat; .env"`) ou ouvert plus tôt (`cmd /c "cmd /c cat;
  .env"`) — ou derrière l'antislash de bash. Hors guillemets, il coupe le shell extérieur et rien
  n'est lu : `cmd /c cat; echo .env` passe.
- **Barres obliques répétées** (revue po-2024 du 17/12, revue 6386045218, cmd.exe 10.0.26300,
  Git Bash) : `cmd //c "cat// .env"`, `cat/// .env`, `cat//// .env`, `head// .env`, `tail/// .env`
  **lisent** (la mesure « non lu » de po-2026 venait de PowerShell, où `cat` n'est pas dans le PATH).
  Le groupe 5 accepte toute suite `[,;=^/]+` : refusés. Sans blanc (`cat//a.txt`), rien n'est lu.
  Sur-refus assumé : `cmd /c more// .env` sous PowerShell (« Paramètre non valide - // ») entre dans
  le motif et est refusé.
- **Passe, sur mesure** (rien n'est lu) : le séparateur collé **sans** blanc (`cat,.env`,
  `cat^.env`) ; l'antislash **entre**
  guillemets (`cmd //c "cat\; .env"` : l'antislash parvient à cmd.exe, programme `cat\`) ; hors de
  la zone (`cat, .env` sans mention de `cmd`) ; un composant de chemin nommé `cat/`.
- **Refusés par nom, sans lecture mesurée** : `more, .env` (accès refusé au fichier « , »,
  po-2023), `cat^^ .env` (programme `cat^`), `cat\; .env` sous PowerShell (l'antislash y est livré
  tel quel : non lu *supposé*).
- **`cat/ .env`** : lu sur `po-2023`, **non lu** sur `po-2026` le 17/12 — refusé, pour le siège où
  il lit.
- **Non couvert** : `c^at, .env` lit (circonflexe **dans** le mot du programme, mesuré le 17/12) ;
  la règle cherche le programme littéral — c'est #5416.

**Mesure** (`po-2026`, 17/12, cmd.exe 10.0.26300, marqueurs synthétiques, Git Bash, Windows
PowerShell 5.1, PowerShell 7.6 ; sous PowerShell, le programme est donné par son chemin complet) :
29 formes jouées, 18 lisent, 11 ne lisent rien. **Sonde** (72 formes par le vrai hook) : `main`
`3d528b47f` rend 44 écarts, le correctif aucun. **Suite** : 758 assertions (88 nouvelles : 51
refus, 25 passages, 12 bornes de temps — 5 refus de barres obliques répétées ajoutés après la revue
po-2024 du 17/12), 57 rouges sur `main` (51 refus, 6 bornes de lecture), les
25 passages verts des deux côtés.

**Mutation** (15 mutants joués sur une copie, tous **tués**) : le point-virgule du shell extérieur
pris pour celui de cmd.exe (3 contre-épreuves) ; l'antislash pris entre guillemets (3) ; les
barres obliques répétées laissées hors du groupe (`cat//`, 1, ajoutée avec la revue po-2024 du
17/12) ; l'index joint non rejoué dans le texte brut (1, « cd lu sur
l'index brut ») ; la borne de segment retirée (1, le seul chronométré `2000 cat, a.txt (` : 6,5 s
sans borne) ; la zone lue sans mention de `cmd` (7) ; le balayage jamais appelé (52) ; la liste
sans `nl` (1) ; pas de préfixe de chemin (1) ; pas de suffixe `.exe` (1) ; l'antislash jamais vu
(5) ; le dossier du `cd` lu sur l'index joint (1) ; le point-virgule décidé sans l'état de
guillemets (5) ; cet état lu au début du match au lieu du séparateur (2, « cmd imbriqué ») ; le
segment lu sur l'index joint (2). **Temps** (ce siège, 17/12, 3 passages, meilleur–pire) : hook
corrigé 78–155 ms sur 2 000 à 8 000 programmes, `main` 61–89 ms, sans borne 6 456 ms à 2 000 et
23 682 ms à 4 000 (×4 par doublement) — la borne rend la charge linéaire (0,10 à 0,12 s à 4 000).

## Programmes externes sous `cmd.exe` : commutateur à barres obliques répétées (#5590)

Sous Git Bash, MSYS retire **une** barre oblique d'un argument qui en porte plusieurs devant un
programme natif : `cmd //c …` livre `/c` à cmd.exe. La chaîne `cmd` de #5418 lisait le commutateur
avec une seule barre (`\/`) : `cmd //c` ne l'ouvrait pas, et un **programme externe** derrière `//c`
passait — `cmd //c cat .env`, `cmd //c more .env`, `cmd //c head .env`… (constat `po-2024` du 21/12
sur `main` `752d22ccc`). Le `type` interne restait couvert par la zone `cmd.exe` (section suivante :
toute commande qui mentionne `cmd`), pas les programmes externes de #5418.

- **Déclencheur** : la même chaîne `cmd` que #5418. Change la lecture des barres obliques, aux
  **deux** endroits qui lisent un commutateur : le commutateur terminal (`\/+(?:c|k|r)`) et chaque
  interrupteur d'avant (`CMD_SWITCH`, `\/+` au lieu de `\/`). La regarde négative `(?![ckr]\s)` et
  le `[a-z]+` qui suit gardent une seule lecture : une suite de barres n'est prise ni pour `/c`,
  `/k`, `/r` ni pour le début d'un autre interrupteur.
- **Mesure** (`po-2027`, 21/12, cmd.exe 10.0.26300, Git Bash 5.3.15, PowerShell 7.7.1 et Windows
  PowerShell 5.1, marqueur synthétique) : cmd.exe accepte un nombre **impair** de barres (`/c`,
  `///c`, `/////c`, `///////c` exécutent) et refuse un nombre **pair** (bannière interactive, puis
  lecture de l'entrée standard). Git Bash livre **une barre de moins** (`//c` → `/c`, `////c` →
  `///c`, `//////c` → `/////c` ; `/c` seul devient `C:/`) ; PowerShell livre **tel quel**.
  - vecteurs sous Git Bash (le marqueur est lu) : `//c`, `////c`, `//////c`, `//k`, `////k`, `//r`,
    `//K`, `//Q //c`, `//d //c`, `cmd.exe //Q //c` ; sous PowerShell : `/c`, `///c`, `/////c` ;
  - pas vecteurs sous Git Bash : `///c`, `/////c` ; sous PowerShell : `//c`, `////c`, `//////c` ;
  - programme externe : `cmd //c cat`, `cmd //c cat.exe`, `cmd //c more.com` et
    `cmd //c C:\Windows\System32\more.com` lisent (trouvés par le `PATH`).
- **Refusé** (table du constat, `cat` pour l'exemple ; même chose pour `more`, `head`, `tail`, `nl`,
  `less`, `strings`) : `cmd //c cat .env` ; la cible en deuxième argument (`cmd //c cat x.txt .env`) ;
  le suffixe `.exe` ; les préfixes `/usr/bin/` et `./` ; le chemin complet de `more.com` ; `//k`,
  `//r`, `//K` ; `cmd.exe //c` ; après `&&` (`echo x && cmd //c cat .env`) ; les espaces doubles ;
  l'interrupteur `//Q` puis `//c` ; `//d //c` ; `cmd //d //Q //k type .env` ; le commentaire `#`
  après la commande (`cmd //c cat .env # x`).
- **Refusés par nom, sans lecture mesurée** : l'écriture qui n'est pas un vecteur dans l'outil de
  la ligne — `cmd ///c cat .env` et `cmd /////c cat .env` sous Git Bash, `cmd //c cat .env` et
  `cmd ////c cat .env` sous PowerShell. Le motif ne dépend pas de la parité : la forme serait un
  vecteur dans l'autre outil.
- **Passe, sur mesure** (rien n'est lu) : `cmd //c cat a.txt`, `cmd //c more a.txt`,
  `cmd //c type a.txt`, `cmd //c copy a.txt b.txt`, `cmd //c sort .env` (`sort` hors liste),
  `cmd //c echo cat .env`, `echo cmd //c cat .env` (la chaîne en texte), `cmd //c "cat a.txt"`,
  `cmd //c "echo x && cat a.txt"`, `cmd /c "cat, a.txt"` (PowerShell), `cmd //c cat` (le
  commutateur puis le programme seul), `cmd //c` (le commutateur seul), `cmd //q a.txt`,
  `cmd ////c cat a.txt`, `cmd ///c cat a.txt` et `cmd /////c more a.txt` (PowerShell).
- **Déjà refusés sur `main`** (le périmètre ne bouge pas) : `cmd //c "cat .env"`,
  `cmd //c 'cat .env'`, `cmd /c cat .env`, `cmd //c cat, .env`, `cmd //c cat^ .env`,
  `cmd //c type .env`.
- **Non couvert, hors de ce correctif** : les barres obliques répétées derrière un `cmd` **lancé par
  son chemin** (`C:\Windows\System32\cmd.exe //c cat .env`, `$COMSPEC //c cat .env`) n'ouvrent pas
  la chaîne — famille « enveloppe par son chemin complet », consignée depuis la revue du 12/12
  (#5331). Le circonflexe **dans** le mot du programme (`cmd //c c^at .env`) est #5416 / #5506.

**Sonde** (61 formes du périmètre par le vrai hook — 38 refus attendus, 6 témoins, 17
contre-épreuves — plus 5 formes hors périmètre ; `main` `752d22ccc` contre le correctif) : 36 formes
changent, toutes du passage au refus ; 0 écart entre le correctif et l'attendu ; les témoins et les
contre-épreuves rendent le même verdict des deux côtés, et les 5 formes hors périmètre passent des
deux côtés.

**Temps** (po-2027, 21/12, processus `node` complet, 3 passages, meilleur–pire) : les quatre formes
chronométrées de la suite valent **95–233 ms** sur le correctif (`main` : 86–177 ms) — le doublement
de la charge double le temps, la regarde négative `(?![ckr]\s)` et le `[a-z]+` gardent à chaque
interrupteur une seule lecture de sa suite de barres. Sur `main`, la quatrième forme (2 000
interrupteurs `//q` puis une lecture) rendait 0 — le `//c` terminal n'était pas vu — ; elle est
refusée à présent, au même prix.

**Suite** : la suite entière du garde est verte sur la branche. Le bloc joue 38 refus — 36 passaient
sur `main`, les 2 autres étaient déjà refusés — et 16 contre-épreuves, qui rendent le même verdict
des deux côtés. **Différentiel sur le corpus de la suite** (toutes les commandes que la suite joue,
enregistrées pendant un passage, rejouées par le hook de `main` puis par le correctif) : 37 verdicts
changent, tous vers le refus, et **tous** appartiennent à ce bloc ; aucune commande hors du bloc ne
change ; les 21 commandes du bloc que le corpus porte déjà rendent le verdict attendu des deux
côtés.

**Mutation** (3 mutants joués sur une copie, tous **tués**) : le commutateur terminal à une seule
barre (`\/(?:c|k|r)`) fait échouer tous les refus à deux barres du bloc ; les interrupteurs d'avant
à une seule barre (`CMD_SWITCH` en `\/`) font échouer ceux qui en portent (`//Q //c`, `//d //c`,
`cmd.exe //Q //c` et la forme chronométrée de 2 000 `//q`) ; un plafond de deux barres (`\/{1,2}`)
fait échouer tous les refus de trois barres et plus. Chaque échec tombe dans ce bloc : aucun autre
témoin de la suite ne bouge.

## Circonflexe dans le suffixe d'un programme externe, et combinaison avec le `cd` accent grave (#5589)

**Constat `po-2024` du 21/12 (rx#5506, hors de ses 10 formes)** : sous `cmd.exe` (10.0.26100.9949,
Windows PowerShell 5.1, Git Bash 5.2.37, fixture synthétique, aucun fichier de clés lu), le
circonflexe est retiré **dans tout le mot du programme, suffixe compris** : `more.^com`,
`mo^re.^com`, `mo^re.^com^ `, `cat.e^xe`, `cat.^exe`, `c^at.^exe` lancent le programme et lisent le
fichier ; la garde sortait 0 sur `main` `dbcc83a2` comme sur la tête de rx#5506. 9 lignes « LU /
0 » (6 formes distinctes). `more` est `C:\Windows\System32\more.com` (tout Windows) ; `cat` n'est
résolu que là où `Git\usr\bin` est dans le PATH (route Git Bash).

- **Règle** : `CMD_CARET_SUFFIX` (`\^?\.(?:\^?e)(?:\^?x)(?:\^?e)|\^?\.(?:\^?c)(?:\^?o)(?:\^?m)`) — un
  circonflexe par lettre au plus, **devant le point compris** : `more^.com <fichier>` lit vraiment
  le fichier sous cmd.exe (revue ai-01 du 23/12, rx#5654, mesure sur ai-01). Le filtre
  `indexOf("^")` de `scanCmdCaret` porte sur le verbe et son suffixe : `more.^com` (verbe nu) n'est
  plus sauté. `mo^re.^.com` devient `more..com` (programme inconnu) et `mo^^re.^com` devient
  `mo^re.com` : rien n'est lu, aucun des deux ne matche le motif (contre-épreuves).
- **Repro `po-2027` du 22/12** (vrai hook, outils PowerShell et Bash) : les 9 formes 0 sur `main`
  `66ffef3d` → 2 sur la tête ; `mo^re.^.com`, `mo^^re.^com`, `echo more.^com .env` et
  `more.^com package.json` restent 0 des deux côtés.
- **Combinaison avec l'accent grave du `cd` (commentaire ai-01 du 22/12 20:07Z, vrai hook, outil
  PowerShell, `S` = le fichier de réglages de `.claude`)** : chaque coupure est lue seule — l'accent
  grave du `cd` (rx#5420) et le circonflexe du verbe de la zone cmd (#5416) —, leur combinaison ne
  l'était pas. `cd .claude; cmd /c "c^at S"` et ``c`d .claude; cmd /c "type S"`` refusaient déjà sur
  le train rx#5642 (`a1cbe2f4`) ; ``c`d .claude; cmd /c "c^at S"`` et le même avec `t^ype` passaient.
  **Cause** : les passes de la zone cmd (`scanCmdType`, `scanCmdCaret`, `scanCmdExternal`) lisaient
  le dossier de travail sur le texte brut et le texte joint (`cdAnchors`) ; le texte débarrassé des
  accents graves d'échappement (`stripEscapeBackticks`) n'était consulté que par `scanBacktickVerbs`,
  qui ne voit pas les verbes à circonflexe (`c^at`, `t^ype`). **Remède** :
  `cdAnchorsStripped(text, tool)` rend les `cd` du texte désaccentué, index ramenés au texte brut, et
  `cdsCmd = cds.concat(cdAnchorsStripped(text, tool))` est passé aux trois passes. Additif, même
  convention que `scanBacktickVerbs` (sous Git Bash l'accent grave est une substitution de commande :
  sur-refus assumé, borné à une commande qui porte déjà accent grave, mention `cmd` et verbe de la
  zone).
- **Même famille, mesurée le 22/12 sur ce siège** : ``c`d .claude; cmd /c "cat, settings.json"``,
  `c^at, settings.json`, `more.^com settings.json`, `mo^re.^com settings.json` passaient sur `main`
  `66ffef3d` → refusés sur la tête ; `cd .claude; cmd /c "t^ype settings.json"` refusait déjà.
  Contre-épreuves (0 des deux côtés) : ``c`d ~/projets`` (dossier ordinaire), cible non ancrée
  (`package.json`), `echo c^at settings.json` dans `cmd /c`, ``c`d .claude; echo ok``.
- **Témoins** : 9 refus « suffixe » + 7 refus « circonflexe devant le point » (rx#5654 : `more^.com`,
  `cat^.exe`, `mo^re^.com`, `more^.c^om`, `cat^.e^xe`, routes PowerShell et Git Bash) + 1 témoin
  #5416 conservé + 4 contre-épreuves ; 9 refus
  « combinaison » (4 du commentaire, 4 de la famille, 1 déjà refusé) + 4 contre-épreuves ; 2 mutants
  (`5589-caret-suffix` — suffixe littéral `.exe`/`.com`, chargé (exit 0) — tué par les 16 témoins
  suffixe ; `5589-cd-stripped` — `cdsCmd = cds` — tué par 4 témoins combinaison).
- **Revue ai-01 du 23/12 (rx#5668, 6472740047) — `<` collé au verbe à circonflexe (#5323 + #5589)** :
  la regarde de `CMD_CARET_VERB_RE` n'avait pas de `<`, alors que celle de `VERB_HEAD` l'a depuis
  #5323 : `cmd /c "more<.env"` était refusé, `cmd /c "mo^re<.env"` passait et cmd.exe lit le fichier
  (le nom collé devient l'entrée standard du programme). Correctif : `<` dans la regarde
  (`[\s"'\\\`(<|)]`), le segment du verbe commençant sur le `<` s'ouvre comme la redirection collée de
  #5323. **Repro po-2027** (vrai hook ; cmd.exe 10.0.26100, PowerShell 5.1, pwsh 7, Git Bash, fixture
  synthétique) : 13 formes 0 sur la tête `ccc02276` → 2 — les 4 de la revue (`mo^re<.env`,
  `more^.com<.env`, `more.^com<.env`, `c^at^.exe<.env`) sous PowerShell et sous Git Bash (`cmd //c`),
  plus `c^at<.env`, `c^at^.e^xe<.env`, `mo^re< .env` (des deux outils) et `cmd //c mo^re<.env` nu ;
  toutes lisent. `c^at^.exe` n'est résolu que là où `Git\usr\bin` est dans le PATH (marqueur imprimé
  avec le PATH hérité de Git Bash, « n'est pas reconnu » sans). Contre-épreuves (0) : `cmd /c
  "mo^re<package.json"` et `cmd //c "mo^re<package.json"` (fichier ordinaire, lu), `cmd /c echo
  mo^re<.env` (`echo` ne lit pas son entrée), `mo^re^<.env` et `c^at^<.env` (le circonflexe devant
  `<` l'échappe : programme `more<.env` inconnu, rien n'est lu). Mutant `5668-caret-lt` (regarde sans
  `<`), chargé (`node --check`), tué par les 13 refus.
- **Effet assumé** (revue du 23/12, accepté) : depuis le `<` dans la regarde de `VERB_HEAD`, un
  littéral où un verbe est suivi de `<` est refusé — `echo "cat<.env"`, `grep -rn "cat<.env" docs/`
  (0 sur `main` `d0737ba4`, 2 sur le train `ccc02276` et sur cette correction) : même sur-refus que
  `echo "cat .env"`, déjà refusé sur `main`. Témoins `SUR-REFUS ASSUME`.

## Guillemets dans le mot d'un verbe ou d'un opérande, et NEL entre les deux (#5591)

Deux écritures encore lues par un shell réel passaient la garde. **Dans le mot** : sous PowerShell, un
guillemet **à l'intérieur** d'un mot qui commence nu est retiré par le lexer et le mot continue — le
verbe ou la cible collés ne sont plus reconnus (`Get-Cont"ent" .env`, `m"o"re .env`, `g"c" .env`,
`cmd /c m'o're .env`, `Get-Content cred"entials".json`). **Entre les deux** : U+0085 (NEL) est un
**blanc** du lexer PowerShell (`gc<NEL>.env`, `gc .env<NEL>`, `;<NEL>gc .env`,
`Get-ChildItem .env |<NEL>gc`, `powershell -Command "gc<NEL>.env"` lisent), absent de `\s` en
JavaScript — même famille que #5603, côté corps PowerShell cette fois. Constat : corps d'issue
(po-2024, 21/12) et ses deux commentaires (ai-01, c0374 opérande ; c0376 NEL).

- **Déclencheur (guillemets)** : passe **additive** après la passe brute, avant la zone `cmd.exe` —
  `quotedWordView(text, tool)` forme une vue où chaque **mot collé** est remplacé par sa **valeur**
  (celle que le shell forme en retirant les guillemets), relue par `scanCommand` sous le **même**
  outil et la même profondeur. Un mot est remplacé quand il porte un guillemet **après** son premier
  caractère (un mot entièrement cité reste intact), que tous ses segments cités sont fermés, que leur
  contenu est simple (`\w . : + ~ @ * ? / -` — ni blanc, ni `$`, ni accent grave, ni autre guillemet —
  antislash admis sous PowerShell seulement, revue ai-01 du 23/12 sur rx#5668 : `QW_PLAIN_PS_RE`),
  et que sa partie nue ne porte ni `$` ni accent grave (ni antislash sous Git Bash : la `\c` de bash
  vaut `c`). **Sous PowerShell** un mot qui commence par un guillemet n'est **pas** recollé (mesure
  ci-dessous) ; sous Git Bash les deux écrits le sont. La vue n'a plus de mot à remplacer : pas de
  récursion possible.
- **Déclencheur (NEL)** : vue où chaque NEL devient un **espace** (jamais une fin d'instruction),
  relue sous PowerShell ; les caractères viennent de `PS_SP` (source unique du blanc PowerShell, hors
  `\s`) — un mutant qui remet `PS_SP` à `\s` la rend inerte. Sous Git Bash NEL n'est ni blanc ni fin
  d'instruction : la vue NEL est limitée à l'outil PowerShell (et aux corps relus comme PowerShell).
- **Mesure** (web1, 23/12 ; fixture synthétique, marqueur lu, la garde ne lance jamais la commande ;
  PowerShell 5.1.26100 **et** pwsh 7.6.11, `-Command` et Invoke-Expression ; Git Bash) :
  - **lisent, PowerShell** : les 8 formes du corps (`Get-Cont"ent" .env`, `Ge"t"-Content .env`,
    `m"o"re .env`, `g"c" .env`, `cmd /c m"o"re .env`, `cmd.exe /c m"o"re .env`,
    `Get-Cont'ent' .env`, `Get-ChildItem .env | Get-Cont"ent"`), plus `cmd /c m'o're .env`,
    `cmd /c mo"re" .env`, `Get-"Content" .env`, `Get"-"Content .env`, `Get"-"Cont"ent" .env`,
    `g'c' .env`, `G"C" .env`, `& Get-Cont"ent" .env`, `& g"c" .env`, `& { Get-Cont"ent" .env }`,
    `Get-ChildItem .env | & g"c"`, `$x = Get-Cont"ent" .env; $x`, `if ($true) { Get-Cont"ent" .env }`,
    `Get-Date; Get-Cont"ent" .env`, `Get-Cont"ent" -Path .env`, `-LiteralPath .env`,
    `-TotalCount 1 .env`, `Get-ChildItem -Path .env | Get-Cont"ent"`,
    `Get-ChildItem .env | Get-Cont"ent" | Out-Host`, `pwsh -c Get-Cont"ent" .env`,
    `powershell -c m"o"re .env` ; côté opérande : `Get-Content credential"$()"s.json`,
    `credential""s.json`, `credential''s.json`, `cred"entials".json`, `credential"s.json"`,
    `credentials'.json'`, `cred"entials".json"`, `cred""entials.json`, `cred"entials.json"`,
    `credential"s".json`, `cred"entials".json -TotalCount 1`, `./cred"entials".json`,
    `.\cred"entials".json`, `C:\nope\cred"entials".json`, `type cred"entials".json`,
    `more cred"entials".json`, `gc .e"nv"`, `credential"s".jso"n"`, `cred"en"tials.json`,
    `.e"n"v`, `-Path .e"nv"`, `.e"nv".local` (absent de la fixture : même verdict que la ligne nue,
    une cible).
  - **lisent, Git Bash** : `c"a"t .env`, `ca"t" .env`, `c'at' .env`, `"c"at .env`,
    `cmd //c "mo"re .env`, `cmd //c m"o"re .env`, `cmd /c m'o're .env` ; côté opérande :
    `cat credential""s.json`, `cat cred"entials".json`, `cat .e"nv"`.
  - **lisent, à travers une enveloppe** : `bash -c "c'a't .env"`, `powershell -Command
    "Get-Cont'ent' .env"`, `pwsh -c 'g"c" .env'`, `pwsh -c "Get-Cont'ent' .env"`,
    `bash -c 'c"a"t .env'`, `bash -c "ca't' .env"` (outil PowerShell) ;
    `powershell -Command 'Get-Cont"ent" .env'`, `bash -c 'c"a"t .env'`, `sh -c "ca't' .env"` (outil
    Bash) — le corps est relu sous la grammaire du shell intérieur.
  - **lisent, NEL (PowerShell)** : `gc<NEL>.env`, `gc .env<NEL>`, `Get-Content<NEL>.env`,
    `type<NEL>.env`, `more<NEL>.env`, `Write-Output (gc<NEL>.env)`, `gc<NEL><NEL>.env`,
    `gc<NEL>-Path .env`, `gc -Path<NEL>.env`, `g"c"<NEL>.env`, `gc<NEL>.e"nv"`, `;<NEL>gc .env`,
    `&<NEL>gc .env`, `cmd /c type<NEL>.env`, `gc -Path .env<NEL>`, `Get-ChildItem .env |<NEL>gc`,
    `Get-ChildItem .env |<NEL>gc | Out-Null`, `powershell -Command "gc<NEL>.env"`,
    `powershell -Command "gc .env<NEL>"` — et sous l'outil Bash, `powershell -Command "gc<NEL>.env"`,
    `powershell -Command "gc .env<NEL>"`.
  - **ne lisent pas (PowerShell)** : un mot qui **commence** par un guillemet — `"Get-Cont"ent" .env`,
    `"Get-Cont"ent .env`, `"c"at .env`, `& "Get-Cont"ent" .env`, `cmd /c "mo"re .env`,
    `cmd /c "m"ore .env` ; un nom de paramètre collé — `gc -Pa"th" .env` met ce mot à la place de
    `Path` (rc=1) ; côté opérande : `Get-Content "credential"s.json`, `'credential's.json'`,
    `"credentials".json`, `'credentials'.json`, `"cred"entials.json` ; `gc -Path".env"` (chemin
    `-Path.env`), `gc -TotalCount"1" .env` (positionnel `TotalCount1`), `Get-Content ""credentials.json`
    (Path vide), `gc "" .env`, `gc ".'+'env"` (trois arguments). NEL : `Get-Date<NEL>gc .env` (`gc`
    lié au paramètre `Date`, rc=1), `Write-Output a<NEL>gc .env` (trois arguments imprimés),
    `gc<NEL>x.txt` (pas une cible), `gc<NEL>.env<NEL>gc x.txt` ; une nouvelle ligne reste, elle, une
    fin d'instruction.
  - **ne lisent pas (Git Bash)** : `m"o"re .env`, `g"c" .env`, `Get-Cont"ent" .env` (rc=127) ;
    `cat<NEL>.env` (rc=127), `;<NEL>cat .env` (erreur de syntaxe).
- **Refusé** : les **93** formes de la classe (72 guillemets, 21 NEL) rendent 2 ; chacune rendait 0 sur
  `main` (`66ffef3d`). Par famille dans la suite : `S5591_GLUE_NEW`, `S5591_NEL_NEW`.
- **Revue ai-01 du 23/12 (rx#5668, 6472740047) — antislash dans le segment cité** : sous PowerShell
  l'antislash est un caractère ordinaire **dans un segment cité** aussi. `Get-Content
  .\.cl"aude\settings.json"` (chemin relatif ou absolu, guillemets doubles ou simples :
  `gc .\.cl'aude\settings.json'`) et `Get-Content .cl"audish\config.json"` lisent (PowerShell 5.1 et
  pwsh 7) et passaient sur `main` comme sur la tête `ccc02276` : le segment cité `aude\settings.json`
  n'était pas simple (`QW_PLAIN_RE` n'a pas d'antislash), le mot restait non recollé ; avec `/` à la
  place, la tête refusait déjà. Correctif : `QW_PLAIN_PS_RE` admet l'antislash quand `ps` est vrai, et
  seulement là (dans un mot bash il change la valeur). **Repro po-2027** (vrai hook, PowerShell 5.1,
  pwsh 7, Git Bash, fixture synthétique) : 6 formes 0 sur la tête → 2 — les 4 de la revue, plus 2 à
  travers une enveloppe PowerShell ouverte sous l'outil Bash (`powershell -NoProfile -Command
  'Get-Content .\.cl"aude\settings.json"'` et `pwsh -NoProfile -c '…'` lisent : le corps est relu
  sous l'outil PowerShell, même correctif). Contre-épreuves (0, inchangées) : `Get-Content
  .\s"rc\index.js"` (fichier ordinaire, lu), `Test-Path .\.cl"aude\settings.json"` (aucune lecture) ;
  sous Git Bash le mot à antislash n'est pas recollé (`quotedWordView`), et `cmd //c type
  .cl"audish\config.json"` comme `cat .cl"audish\config.json"` (qui lit en vrai Git Bash) étaient
  déjà refusés sur la tête. Mutant `5668-ps-backslash` (antislash hors du jeu simple), chargé
  (`node --check`), tué par les 6 refus.
- **Passe, sur mesure** : `"Get-Cont"ent" .env`, `cmd /c "mo"re .env`, `gc -Pa"th" .env`,
  `Get-Content "credential"s.json`, `Get-Content 'credential$()s.json'` (littéral entre guillemets
  simples, contre-épreuve du commentaire 1), `gc ".'+'env"`, `gc<NEL>x.txt`, `Get-Date<NEL>gc .env`,
  `Write-Output a<NEL>gc .env`, `cat<NEL>.env`, `Write-Output "it's fine"`,
  `Write-Output "c"at" .env"`, `echo c"a"t .env`, `git commit -m "fix: don't break"`,
  `npm run build -- --mode "pr"od"`, `echo "a'b"`, `cat 'credential'x.json`, `cat x".txt"`,
  `cat 'x'.txt`, les 12 formes « une citation qui n'est pas dans un verbe reste permise » de l'issue.
- **Déjà refusés sur `main`** : les 4 contre-épreuves de l'issue (`"Get-Content" .env`,
  `Get-Content"" .env`, `cmd /c more .env`, `cmd /c "more .env"`), les formes d'opérande Bash
  (`cat credential""s.json`, `cat cred"entials".json`, `cat .e"nv"`…), les formes LS/PS
  (`gc<LS>.env`, `gc<PS>.env`, déjà dans `\s`), et des **sur-refus préexistants** sur des lignes qui ne
  lisent pas : `Get-Content ""credentials.json`, `gc -Path".env"`, `gc -TotalCount"1" .env`,
  `gc -Pa"th" .env`, `gc -LiteralPa"th" .env`, `gc -TotalCo"unt" 1 .env`. Inchangés (passe additive) ;
  constat séparé à ouvrir.
- **Non couvert, hors de ce correctif** : PowerShell 7 n'était pas mesuré par le constat (mesuré ici
  sur pwsh 7.6.11 : mêmes lectures que 5.1) ; `cmd /c 'm'o're .env'` ; guillemets dans le mot d'un
  **programme externe** sous `cmd.exe` hors verbe de lecture ; la même écriture dans un fichier cible
  (`Get-Content ~".claude/settings.json"` ne lit pas sur Windows — le tilde n'est pas développé ;
  non mesuré hors Windows) ; un mot nu porteur de `$` ou d'accent grave, un guillemet orphelin, un
  contenu cité hors du jeu simple ne sont pas remplacés.

**Sonde** (matrice de 172 formes jouées par le vrai hook, payload PreToolUse réel ; `main` `66ffef3d`
contre le correctif) : 93 formes changent, toutes vers le refus (72 guillemets + 21 NEL), 0 écart
entre le correctif et l'attendu, 0 refus levé ; les 79 autres rendent le même verdict des deux côtés
(49 contre-épreuves à 0, 30 formes déjà refusées sur `main` — 15 témoins du verdict de `main` et 15
formes déjà refusées : Bash opérande, LS/PS, sur-refus préexistants). Cas le plus lent de la matrice :
254 ms.

**Temps** (web1, 23/12, processus `node` complet, 3 passages, meilleur–pire) : sur les quatre formes
chronométrées du bloc (10 000 mots collés puis lecture `S5591T01` ; 10 000 mots collés sans cible
`S5591T02` ; 20 000 NEL puis lecture `S5591T03` ; 20 000 NEL sans lecture `S5591T04`), le correctif
vaut **138–488 ms** (`main` : 147–451 ms) — les deux vues restent linéaires ; la vue NEL ne coûte
rien de plus que `main` (138–156 contre 147–158 ; 158–200 contre 154–163), la vue des mots collés
coûte un balayage de plus (266–286 contre 187–204 ; 440–488 contre 199–451).

**Suite** : la suite entière du garde est verte sur la branche (`ALL GREEN`, le compte se lit dans la
sortie — jamais recopié ici, #5585 ; les 3 surfaces de compte restent sans copie : `ci.yml`,
`credential-read-guard.md`, `INDEX.md`). Le bloc ajoute **290 assertions** : 123 refus (93 formes de la
classe, 30 témoins du verdict de `main`), 49 contre-épreuves, 13 assertions de boîte blanche
(`quotedWordView`), 95 assertions de mutants (72 + 21 + 2 LS/PS), 2 ancres de mutants et 8 assertions
de temps (4 formes × 2). **Différentiel sur le corpus de la suite** (2 187 commandes uniques que la
suite joue, enregistrées pendant un passage, rejouées par le hook de `main` puis par le correctif) :
95 verdicts changent, **tous vers le refus** — les 93 formes de la matrice et les 2 formes
chronométrées qui lisent (`S5591T01`, `S5591T03`) ; **aucune commande hors du bloc ne change** ; les
79 formes du bloc qui rendaient déjà le même verdict des deux côtés le gardent.

**Mutation** (2 mutants joués sur une copie, tous **tués**) : la vue des mots collés retirée
(`quotedWordView` remplacé par une vue inerte) fait échouer les 72 refus de guillemets du bloc ; 2 des
21 refus NEL tombent aussi (`g"c"<NEL>.env`, `gc<NEL>.e"nv"` : les deux écritures) et les 19 autres
restent refusés. `PS_SP` remis à `\s` (le lexer de l'enveloppe et la vue NEL perdent U+0085 — même
mutant que #5603 family 2) fait échouer les 21 refus NEL du bloc ; les LS/PS restent refusés (déjà
dans `\s`) ; aucun témoin de guillemets du bloc ne bouge.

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
  Quand le verbe est **intact** sous un dossier de travail inchangé, cette passe ne s'applique pas :
  un accent grave dans la seule **cible** (`Get-Content credential` + accent grave + `s.json`, que
  PowerShell 5.1 lit) est couvert depuis **#5423** (train n°2, rx#5426) par `tokenLines` dans
  `scanSegment` — les jetons du segment sont relus sur le texte désaccentué, la lecture des
  guillemets, commentaires et flux restant celle du texte brut ; un antislash juste devant l'accent
  grave disparaît avec lui (route Bash → PowerShell en guillemets doubles). La forme tuyau (`Get-ChildIt`em <cible> | Get-Cont`ent`) reste en
  **parité avec la forme intacte** : depuis #5470 (verbe alimenté par pipeline), `main` refuse la
  forme intacte (`dynamic-operand`), et la forme déguisée est refusée de même (mesuré le 20/12, les
  deux gardes chargées dans un même processus). L'accent grave n'ouvre aucun trou nouveau.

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

**Contexte lexical du texte lu** (revue po-2023 du 15/12 sur `ecc991d5`) : la passe lisait le texte
désaccentué **sans** contexte lexical — un `.env` dans un commentaire y devenait une cible et le `*`
de `*>` un joker de lecture, deux sur-refus que `main` n'a pas. Le texte désaccentué se lit
maintenant avec **son** contexte (`lexicalContext`, la même fonction que la passe principale, calculée
sur le texte désaccentué : chaque accent grave retiré décale les positions d'un cran, la carte du
texte brut tomberait à côté). Sur chaque forme épinglée, le verbe déguisé rend le **verdict du verbe
intact** (commentaire, `*>`, enveloppe `powershell -Command`, zone `cmd.exe`, deux verbes).

**Borne** : le segment d'un verbe déguisé s'arrête au **verbe suivant** du texte lu, comme dans la
passe principale ; sans elle chaque verbe relisait toute la suite (croissance quadratique signalée
par la même revue). Mesure 16/12 sur ai-01 : 2 000 verbes déguisés entre parenthèses, sans `;`,
36 ms avec la borne, 9 659 ms sans.

**`cd` déguisé** (revue web1 du 16/12 sur `5f38b857`) : la passe lisait le verbe sur le texte
désaccentué mais le dossier de travail sur le texte **brut**, où un `cd` déguisé n'existe pas —
`c` + accent grave + `d ~/.claude; Get-Cont` + accent grave + `ent settings.json` passait, l'ancre
`~/.claude` manquait et le nom nu n'était pas classé. Le dossier se lit maintenant **aussi** sur le
texte désaccentué (`cdEvents` rejoué sur le texte lu), pour un verbe déguisé comme pour un verbe
intact dont le dossier change : `c` + accent grave + `d ~/.claude; Get-Content settings.json`, un
accent grave dans l'argument du `cd` (`cd ~/.cl` + accent grave + `aude`) et `Set-Locat` + accent
grave + `ion` sont refusés. Les `cd` du texte brut restent consultés pour le verbe déguisé : l'union
des deux dossiers ne fait que sur-refuser. Contre-épreuve : un `cd` déguisé vers un dossier ordinaire
n'ancre rien et le nom nu passe.

**Guillemet échappé** (revues po-2023 et web1 du 16/12 sur `aaf8cb9d`) : la passe retirait aussi
l'accent grave placé devant un guillemet, à l'intérieur d'une chaîne. Sous PowerShell 5.1, `` `" ``
y est un guillemet littéral et la chaîne reste **une** chaîne ; le texte désaccentué fermait la
chaîne trop tôt, si bien que le `.env` d'un commentaire devenait une cible et le `*` de `*>` un
joker : `Get-Cont` + accent grave + `ent package.json -Delimiter "hello` + accent grave + `"world"`
suivi de `# .env`, ou de `*> output.log`, était refusé alors que `main` le laissait passer.
L'accent grave suivi d'un guillemet (double ou simple) ou d'un autre accent grave **reste en
place** : ce n'est pas un échappement de nom, puisqu'un nom d'applet ne contient aucun de ces
caractères. Les deux formes passent ; une vraie lecture après la chaîne reste refusée. Mutation
(20/12) : sans cette règle, 3 assertions rouges (les deux contre-épreuves et la boîte blanche
`stripEscapeBackticks`).

**Mutation** (16/12, six mutants, chacun tué) : passe neutralisée (`scanBacktickVerbs` → no-op,
16 assertions rouges) ; contexte lexical retiré (8) ; contexte calculé sur le texte **brut** au lieu
du texte lu (2 — dix accents graves avant une chaîne puis `*>`) ; borne retirée (1, le test de temps
sans `;`) ; filtre « verbe réellement déguisé » retiré (3) ; dossier de travail lu sur le seul texte **brut**
(4 — les quatre formes à `cd` déguisé ci-dessus). Le retrait de l'échappement est épinglé en
boîte blanche sur `stripEscapeBackticks` (l'accent grave d'échappement disparaît, la lettre est
gardée ; l'accent grave de continuation reste en place).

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
  passés par `main` — sont refusés depuis cette règle. Les **programmes externes** derrière une suite
  de barres obliques (`cmd //c cat .env`, `cmd ////c …`) sont refusés depuis #5590 (section
  précédente) : cette règle-ci, pour sa part, ne relisait que `type`.
- **Circonflexe dans le mot d'un programme externe** (#5416, mesuré 14/12 sur `myia-web2` :
  cmd.exe 10.0.26100, PowerShell 5.1 et Git Bash, marqueurs synthétiques) : cmd.exe retire le
  circonflexe **avant** de résoudre le programme — `c^at`, `ca^t`, `c^a^t` lancent `cat` ;
  `mo^re`, `m^o^r^e` lancent `more` —, **même entre guillemets**. Le mot n'est plus reconnu par
  `VERB_RE` : les dix formes mesurées lisaient le fichier et sortaient à 0 sur `main` (et encore
  sur la tête de rx#5413, qui ne traite que le verbe interne `type`). Dans la zone cmd,
  `scanCmdCaret` relit les programmes **externes** de la liste avec un circonflexe par lettre au
  plus (`(?:\^?c)(?:\^?a)(?:\^?t)`…) et, depuis #5589, un circonflexe par lettre jusque dans le
  suffixe — voir § « #5589 » ci-dessous, en position de commande, avec
  l'enveloppe de `CMD_TYPE_RE` recopiée. **Un circonflexe par lettre** : `c^^at` (deux collés) est
  un circonflexe littéral, le programme `c^at` n'existe pas, rien n'est lu et la garde passe.
  Hors de cmd, `c^at` et `mo^re` ne lisent rien (« command not found » / « not recognized ») : la
  règle reste dans la zone. **Séparateurs collés (P2 de la revue du 20/12,
  clusterManager/NanoClaw)** : la regarde accepte la famille de #5418 — `[,;=^/]+` suivi d'un
  blanc — après le verbe ; mesure po-2027 du 21/12 (cmd.exe 10.0.26100, PowerShell 5.1, Git
  Bash, fixtures synthétiques) : `c^at, x`, `c^at^ x`, `c^at; x` (entre guillemets), `c^at= x`,
  `c^at/ x`, `c^at,, x`, `ca^t, x`, `c^a^t, x` et, sous Git Bash hors guillemets, `c^at\, x`
  lisent le fichier — cet antislash était déjà pris par la classe d'origine, où `\` figure ;
  `c^at; x` hors guillemets sous Git Bash ne le lit pas (le `;` coupe bash) et la garde le
  laisse passer. Sur-refus assumés : `mo^re, x`
  (more.com échoue sur `,` sur po-2027, rien n'est lu) est refusé ; les verbes PowerShell de la
  liste (`gc`, `sls`, `get-content`, `select-string`) sont aussi refusés avec circonflexe en zone
  cmd — aucun n'est un programme externe, refus sans effet mesuré. **Suite** : verte sur la tête
  (27 refus, 9 contre-épreuves ajoutés ; les assertions de `main` restent vertes) ; le même
  fichier de test contre la garde de `main` (`dbcc83a2`) donne 27 rouges, exactement les
  vingt-sept refus ajoutés. **Mutants** (4 joués sur une copie de la tête) : retirer l'appel à
  `scanCmdCaret` → tué par les seules assertions de refus ajoutées ; circonflexe illimité par
  lettre (`\^*`) → tué par les quatre contre-épreuves `c^^at` et `c^^at,` ; regarde d'avant P2,
  sans la famille → tué par les seize refus à séparateur collé (`c^at\, x` reste pris par la
  classe d'origine) ; famille réduite à `^` seul → tué par les quatorze refus à `,` `;` `=` `/`
  `,,`.
  **Différentiel** (garde d'`origin/main` `dbcc83a2` et tête de la PR, chargées dans un même
  processus, outils `PowerShell` et `Bash`) : corpus de référence, 13 464 commandes — 0 refus
  nouveau, 0 refus levé (2 406 refus inchangés sous PowerShell, 2 440 sous Bash) ; corpus famille
  #5416, 4 316 commandes — 2 112 refus nouveaux par outil, tous dans la zone cmd, tous sur un
  programme externe (0 hors mention `cmd`), 0 refus levé, 160 refus inchangés (formes `type` déjà
  couvertes par #5413) ; corpus P2 séparateurs collés, 1 152 commandes — 1 098 refus nouveaux par
  outil, 0 hors mention `cmd`, 0 refus levé.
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

**Issue #5363 — couverte le 14/12** (ce siège, cmd.exe 10.0.26300, PowerShell 5.1 et 7, Git Bash,
marqueurs synthétiques ; oracle en vrai shell : 184 lignes, 84 lisent, la garde en refuse 82 — les 2
restantes sont `chdir`, voir plus bas ; 0 refus levé). Dans la zone `cmd.exe`, le verbe se reconnaît
comme cmd.exe le lit lui-même :

- **Séparateurs collés au verbe, sans antislash** : `type,.env`, `type;.env`, `type=.env` lisent, de
  même `type,\<chemin>` depuis la racine du lecteur. Le **point** colle aussi mais reste dans
  l'opérande (`type.env` lit `.env`, `type.claude.json` lit `.claude.json`, `type.a.txt` cherche
  `.a.txt`) ; `+`, `[` et `]` ne séparent que suivis d'un blanc ou d'un séparateur (`type+ .env`,
  `type+,credentials.json`, `type[=credentials.json`, `type]=.env` lisent ; collés à l'opérande,
  fichier introuvable). Sans guillemets, PowerShell et Git Bash passent le mot collé tel quel à cmd
  (`cmd /c type,.env` lit) — sauf le `;`, celui du shell extérieur (rien n'est lu).
- **Circonflexe** : cmd.exe le retire avant de reconnaître sa commande — `t^ype`, `ty^pe`, `typ^e`,
  `t^y^p^e`, `^type`, `^t^ype` lisent, un par lettre au plus ; collé au verbe, il disparaît devant un
  séparateur ou un blanc (`type^.env`, `type^;.env`, `type^ .env`) mais soude devant une lettre
  (`type^credentials.json` : commande inconnue). Deux circonflexes avant une lettre sont un
  circonflexe littéral (`t^^ype`, `^^type` : commande inconnue). Hors de la zone, le circonflexe
  n'est pas retiré (`cat ^.env` ne lit rien).
- **Ancres `cd`** : le commutateur `/d` (et `/D`) de `cd`, et le `cd` collé au guillemet ouvrant de
  l'argument cité de cmd (`cmd /c "cd .claude && type settings.json"`), gardent l'ancre ; ils ne sont
  lus que dans une commande qui mentionne cmd (`cd /d .claude; type settings.json` sous PowerShell
  échoue sur le second argument, rien n'est lu). Le guillemet de **fin** reste dans le dossier
  (`.claude"` : pas une ancre) — `cmd /c "cd .claude"; type settings.json` ne lit rien.

**Refus nouveaux sur des commandes qui ne lisent rien sur ce siège** (7 lignes de l'oracle, même
écriture que la forme qui lit) : `type,\\<chemin UNC>` (chemin réseau ici), `type.env.local` (nom
douteux, refus par nom), `type^.\env` et `^type\.env` (par nom), `cd /d ".claude" && …` et
`pushd /d .claude && …` (cmd rejette la syntaxe, l'ancre pose quand même le nom nu).

**Couverts par #5414** (21/12) : `chdir` (`cmd /c "chdir .claude && type settings.json"`, `chdir /d`,
`c^hdir`, `chdir/d`) et la lecture non refusée lorsque le mot `cmd` est coupé par une continuation
avant une chaîne `cd /d` — voir la section « #5414 » ci-dessous. **Reste non couvert** : le verbe
interne coupé par un retour chariot (suivi **#5351**).
Les commandes **externes** quand les outils de Git sont dans le `PATH` de cmd. Deux familles, à ne
pas confondre : **(a)** le séparateur collé au verbe **suivi d'un blanc** (`cat, .env`, `cat; .env`,
`cat= .env`, `cat^ .env`, `cat/ .env`, et de même `strings`, `head`, `tail`, `less`, `nl` — `more`
pour le seul circonflexe) **lit** sous cmd.exe et **passe** les trois gardes — 17 faux négatifs
identiques sur `main` et sur cette tête, mesurés le 14/12 (oracle du 13/12 concordant : `cat,
.env`=LIT) ; suivi en **#5418**. **(b)** Le même séparateur collé **sans blanc** (`cat,.env`,
`more^.env`, `cat/.env`…) **ne lit rien** : le programme reçoit `,.env`, ou le nom de commande est
soudé (`more.env` : commande inconnue) — re-mesuré le 14/12, 18 lignes Git Bash et PowerShell ;
la phrase antérieure de ce paragraphe citait (b) comme lisant, c'était (a) qui lisait. Avec un
blanc **et sans séparateur** (`strings .env`, `head .env`), ces commandes sont refusées par les
trois gardes. Un circonflexe **dans** le mot du programme (`c^at .env`, `mo^re .env`) lit et passe
sur les trois gardes — **#5416**. Le `(` collé (`cat( .env`) est déjà refusé. Hors de cmd.exe, non
mesuré pour ces commandes.
L'écriture `cmd /c "type> .env"` tronque `.env` à 0 octet : c'est une écriture, hors du contrat de
la garde (affichage).

**Mutation** (#5363, 17 mutants joués sur une copie, tous **tués**) : verbe sans circonflexe ;
circonflexe en tête accepté deux fois — tué par les seules contre-épreuves `^^type` / `^^t^ype` ;
circonflexe illimité par lettre ; regard**e** sans `, ; =` / sans le point / sans `^` / sans
`+ [ ]` ; point sans la garde antislash ; circonflexe en regarde sans la garde lettre ; `+ [ ]`
sans la condition blanc/séparateur — tué par les seules formes collées devant un chemin ;
circonflexe non retiré des jetons cmd ; circonflexe retiré hors zone ; `cdEvents` toujours `CD_RE`
/ toujours `CD_CMD_RE` ; `CD_CMD_RE` sans `/d` / sans le guillemet ouvrant ; `scanCommand` sans
`cmdZone`. **Boîte blanche** (7 pins) : `cdEvents` lit `/d` dans la zone cmd et conserve les
positions PowerShell, le guillemet de fin reste dans le dossier. **Suite** : 790 assertions (120 nouvelles :
75 refus, 38 contre-épreuves, 7 pins). La revue indépendante du 17/12 rapporte 71 rouges sur `main`
`3d528b47` (70 refus et 1 pin), et 670 assertions de `main` vertes sur cette tête. **Différentiel** (corpus A, 13 824 commandes, gardes
chargées dans un même processus) : 13 824 verdicts identiques, aucun refus nouveau, aucun refus
levé.

**Issue #5414 — couverte le 21/12** (ce siège, cmd.exe 10.0.17763, PowerShell 5.1 et 7, Git Bash,
marqueurs synthétiques, marqueur seul imprimé ; chaque forme citée « lit » a été mesurée au vrai
shell et sortait à 0 sur `main` `d0021f7f`). `chdir` est l'alias cmd.exe de `cd`, avec le même
commutateur `/d`.

- **Mots** : `chdir`, `c^hdir`, `^chdir`, `^cd`, `c^h^d^i^r`, `CHDIR`, `c^d /d`, `p^ushd` — un
  circonflexe au plus devant chaque lettre, retiré comme pour `type` ; le commutateur `/d` accepte
  un circonflexe devant sa barre, derrière elle (`cd /d^ .claude`, `chdir /D^ .claude`) et des
  blancs derrière (`cd^/d .claude`, `chdir ^/d .claude`, `cd^ /d .claude`, `chdir ^ .claude`).
- **Commutateur et séparateurs collés** : `chdir/d`, `cd/d`, `chdir=.claude`, `chdir,.claude`,
  `chdir;.claude`, `chdir= .claude`, `chdir ^= .claude`, `chdir ^, .claude`, `chdir ^; .claude` —
  la virgule, le point-virgule et le signe égal sont séparateurs d'arguments de la commande
  interne, comme pour `type`. **Mesurés non lus sur cmd.exe 10.0.17763.9487** (ce siège, 21/12,
  20:59Z), restent hors règle : `^^chdir`, `cd^n/d .claude` (circonflexe littéral ou commande
  inconnue), `cd /d=.claude`, `chdir /d,.claude`, `cd/d. .claude`, `chdir /d..claude`, `cd
  /d^claude` (derrière le commutateur, seuls des blancs séparent l'opérande). **Correction du
  21/12 (cycle c.964, 20:55Z)** : les quatre formes collées `cd^.claude`, `cd.claude`,
  `chdir^.claude`, `chdir ^.claude` **lisent le fichier sur cmd.exe 10.0.17763.9487** (ce siège :
  cmd direct, PowerShell 5.1 et 7, marqueur seul imprimé) comme sur cmd.exe 10.0.26300 (mesure
  ai-01, 21/12 ~20:00Z). La première mesure, dite « non lue » sur ce siège, portait par erreur un
  point double (`cd^..claude`, `cd..claude`) : le verdict ne dépend PAS de la version.
  **#5593 les refuse** (avec le circonflexe dans l'opérande et le commutateur `/d` collé ou à
  circonflexe) — voir la section « #5593 » ci-dessous.
- **Hors zone** : `chdir` est un alias PowerShell de `Set-Location` — `chdir .claude; type
  settings.json`, `chdir .claude; Get-Content settings.json`, `chdir $env:USERPROFILE\.claude; gc
  settings.json` lisent (5.1 et 7) et portent désormais l'ancre. Sous bash `chdir` n'existe pas : la
  forme `chdir .claude && cat settings.json` devient un **sur-refus assumé** (rien n'est lu).
- **Continuations de ligne** : les changements de dossier se lisent aussi sur le texte joint
  (`cdAnchors`, même principe que `scanJoinedVerbs` de #5291 ; l'index rendu est celui du texte brut,
  la chaîne des dossiers relatifs tient sur le texte joint). Lisent (Git Bash) : `c` + antislash +
  fin de ligne + `d .claude && cat settings.json`, `cd` + continuation + un blanc + `.claude`, `cd .cl` +
  continuation + `aude`, `cmd` ou `chdir` coupés dans l'argument de `cmd //c`, `c` + continuation +
  `md //c "cd /d …"`. Sur-refus assumés (mesurés, non lus) : `ch\<NL>dir ..` sous bash (commande
  inconnue), `ch` + backtick + fin de ligne + `dir` en script `.ps1` (PowerShell n'y lit pas le
  backtick). Une continuation **citée** garde son guillemet dans l'opérande (`.claude'`, sans
  ancre) : `echo 'cd\<NL> .claude' && cat settings.json` passe.
- **Hors périmètre de #5414, couvert par #5593** : ``cmd /c "chdir `".claude`" && type
  settings.json"`` (guillemets échappés par backtick dans l'opérande) lit sous 5.1 et 7 et restait
  à 0 — même trou pour `cd`, `cd /d` et le dossier à guillemets doubles ; `Push-Location .claude;
  type settings.json` lit sous 5.1 et 7 et restait à 0. Sur-refus pré-existants, inchangés par
  #5414 et #5593 : `cd .claude/sub && cd .. && cd .. && cat settings.json` (la remontée n'est pas
  repliée dans la chaîne) et un verbe cité derrière une ancre (`cd .claude && echo "cat
  settings.json"`).

**Issue #5593 — couverte le 21/12** (suite de #5414 ; ce siège, cmd.exe 10.0.17763.9487, cmd direct,
PowerShell 5.1 et 7, Git Bash, fixture synthétique, marqueur seul imprimé ; la table de
10.0.26300 d'ai-01 du 21/12 ~20:00Z concorde). Chaque forme citée « lit » a été mesurée au vrai
shell et sortait à 0 sur `main` `752d22cc` / sur la tête de #5414.

- **Zone cmd : séparateur facultatif** — `cd.claude`, `cd^.claude`, `chdir^.claude`, `chdir
  ^.claude`, `c^d^.claude`, `pushd^.claude` (le mot n'est plus confondu avec un mot plus long :
  `cdd .claude` reste sans ancre).
- **Zone cmd : circonflexe décodé dans l'opérande non cité** (cmd.exe l'efface devant tout
  caractère) — `cd .cla^ude`, `cd .cl^aude`, `cd .claude^`, `cd ^.claude`, `cd /d^.claude`,
  `chdir ^.cl^aude`. Entre guillemets, le circonflexe reste littéral (`chdir "^.claude"`,
  `cd ".cl^aude"` : non lus, passent).
- **Zone cmd : commutateur `/d` à circonflexe ou collé** — `/^d`, `^/^d`, `/^d^` suivi d'un blanc
  et `/d.claude` (sans blanc) lisent : `cd /^d .claude`, `chdir /^d .claude`, `cd ^/^d .claude`, `cd /^d^ .claude`,
  `c^d /^d .claude`, `cd /d.claude`, `chdir /d.claude`, `cd /d.claude\sub && cd .. && type
  settings.json`, `cd /d.claude\sub && type ..\settings.json`. Derrière le commutateur, seuls des
  blancs séparent l'opérande : `cd /d^claude`, `cd^^.claude`, `cd /d=.claude`, `chdir /d,.claude`,
  `chdir /d..claude`, `chdir /d. .claude`, `cd/d. .claude` demeurent non lus et passent.
  Sur-refus assumé : `pushd /d.claude` (non lu, refusé comme `pushd /d .claude` l'était déjà).
- **PowerShell, guillemets échappés par backtick** — sous l'outil PowerShell seulement, chaque
  `` `" `` est lu comme un guillemet avant la lecture de la zone cmd : ``cmd /c "chdir `".claude`" &&
  type settings.json"``, ``cmd /c "cd `".claude`" && …``, ``cmd /c "cd /d `".claude`" && …``,
  ``cmd /c "chdir `"`".claude`"`" && …`` (dossier entre guillemets doubles) lisent et sont
  refusés. Non lus, passent : ``chdir `'.claude`'`` (guillemet simple) et, sous l'outil Bash,
  `cmd //c "chdir \".claude\" && …"` (guillemets échappés par antislash).
- **PowerShell, paramètres nommés et `Push-Location`** — `Push-Location` / `push-location` sont
  lus comme `cd` ; des paramètres `-mot` (suivis d'un blanc, ou `-mot:` collé) et `--` sont sautés
  avant l'opérande : `Push-Location .claude; type settings.json`, `Push-Location -Path .claude`,
  `push-location .claude`, `cd -Path .claude`, `cd -LiteralPath .claude`, `Set-Location -Path
  .claude`, `Set-Location -LiteralPath .claude; Get-Content settings.json`, `cd -- .claude`, `cd -L
  .claude`, `cd -Li .claude`, `cd -Path:.claude`, `sl -Path .claude`, `pushd -Path .claude`,
  `chdir -LiteralPath .claude`, `cd -Path ~/.claude` lisent et sont refusés (sous bash, `cd -L
  .claude` lisait aussi). Sur-refus assumés (mesurés non lus, paramètre ambigu ou en conflit) :
  `cd -Pa .claude`, `cd -Path -LiteralPath .claude`.
- **`cd -` / `Push-Location -` (dossier précédent)** — `cd .claude; cd ..; cd -; type
  settings.json` lit sous pwsh 7 (non lu sous PowerShell 5.1) ; `Push-Location .claude;
  Pop-Location; Push-Location -; type settings.json` lit sous pwsh 7. Les deux sont refusés ;
  `cd .claude; cd ..; cd +; type settings.json` et `Push-Location ~; cd -; type settings.json`
  (aucun dossier précédent) ne lisent pas et passent.
- **Hors périmètre (famille 3 de l'issue, sur-refus préexistants)** : `cd .claude/sub && cd .. &&
  cd .. && cat settings.json` et `cd .claude && echo "cat settings.json"` restent refusés comme
  avant.

## La zone « argument cité PowerShell » (#5439)

Depuis l'outil Bash, une enveloppe `powershell`/`pwsh` suivie d'un **argument cité** (guillemets
doubles ou simples) passe ce texte à PowerShell : `bash` retire les guillemets et c'est l'analyseur
PowerShell qui lit le reste. Le scan du segment lisait ce texte avec les règles de commentaire de
**bash** : le `#` de `#>` dans `<# … #>` (précédé d'un blanc) ouvrait un commentaire de **ligne** et
avalait la cible — `powershell.exe -c "Get-Content <# x #> .env"` passait (exit 0) alors que
PowerShell 5.1 et 7 lisent `.env` (mesure web1 15/12, reproduite sur web2 16/12).

La garde lit donc, pour l'outil Bash, une **zone** par enveloppe PowerShell (`psZones` : un parcours
`psWalk` par enveloppe) — de la **première citation** de la commande à la **fermeture de la
dernière** citation de cette commande bash. Dans la zone, PowerShell est le lexer :
`stripComments(…, "PowerShell")` retire le bloc `<# … #>` (fermé au **premier** `#>`) et
`segmentEnd` saute un bloc fermé — un `;`, un `|`, un `&` ou une fin de ligne **dans** le bloc ne
ferme plus le segment. La fermeture d'une citation se cherche comme le fait bash (`\` échappe le
caractère suivant entre guillemets doubles, entre `$'…'` et entre `$"…"` ; rien entre guillemets
simples). Une citation ou une substitution non fermée étend la zone jusqu'à la fin du texte ; un
bloc non fermé (ou fermé après la borne du segment) n'est pas sauté : le texte reste dans le scan
(fail closed, comme `stripComments`). Une commande qui **mentionne** `cmd` reste hors commentaires
(`ctx.noComments`) : `cmd /c "powershell -c Get-Content <# | #> .env"` ne lit rien (mesuré), et reste
un refus en trop assumé depuis la relecture du corps des enveloppes (témoin PBQ14).

**Ce que le parcours franchit**, entre le nom de l'enveloppe et la commande citée : les
interrupteurs et leurs arguments, tous préfixes admis (`-co`, `-com`, `-comm`, `-cwa`,
`-CommandWithArgs`) ; l'exécutable cité ; une continuation de ligne ; une substitution de commande
(`$(…)`, accents graves : la zone s'y ouvre) ; une redirection et sa cible (`2>/dev/null`,
`</dev/null`, `3>&1`). `-c` n'est pas exigé : sans interrupteur, la première chaîne est la
commande. La zone finit avec la commande bash (séparateur, parenthèse, commentaire de ligne, fin de
ligne). Un interrupteur `-f…` (`-File` et ses préfixes) avant la première citation annonce un
script : l'enveloppe n'ouvre rien. La zone est calculée aussi sur le texte joint (continuations
retirées) et répliquée dans le texte brut.

**Pourquoi une zone et pas un argument** (revue de rx#5449, 16/12). Une première version liait le
segment d'un verbe à l'argument cité qui le contenait, et n'y prenait que ce qui commençait avant
la fermeture de cet argument. Mesuré en shell réel sur web2 : **92 formes lisaient la cible et
passaient** sur cette tête (`db7aa370`), dont les cinq de la revue :

| Forme (outil Bash) | Shell réel | `main` | `db7aa370` | Garde élargie |
| --- | --- | --- | --- | --- |
| `powershell.exe -c "Get-Content" "<# x #> .env"` (aussi `pwsh`, `-Command`, guillemets simples, `"gc"`) | lit | passe | passe | refuse |
| `powershell.exe -c $'Get-Content <# x #> .env'` et `$"…"` (5.1, pwsh) | lit | passe | passe | refuse |
| `powershell.exe -c \` puis fin de ligne puis `"Get-Content <# x #> .env"` (continuation avant l'interrupteur aussi) | lit | passe | passe | refuse |
| `"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -c "Get-Content <# x #> .env"` (guillemets doubles, simples, `"pwsh.exe"`) | lit | passe | passe | refuse |
| `pwsh -cwa "…"`, `pwsh -CommandWithArgs "…"` | lit | passe | passe | refuse |
| `powershell.exe "Get-Content <# x #> .env"`, `powershell.exe -NoProfile "…"` (pas d'interrupteur) | lit | passe | passe | refuse |
| `powershell.exe -ExecutionPolicy Bypass -c "Get-Content <# x #> .env"` | lit | passe | passe | refuse |
| `powershell.exe 2>/dev/null -c "…"`, `powershell.exe $(echo -c) "…"`, `powershell.exe \`echo -c\` "…"` | lit | passe | passe | refuse |
| `powershell.exe -c "Get-Content;" "<# x #> .env"` | ne lit pas (`Path` obligatoire manquant) | passe | passe | passe |

Mesure du 16/12 sur web2 : Git Bash 5.3 vers `powershell.exe` 5.1.26100 et `pwsh` 7.7.1, fixture
sentinelle synthétique, verdict oui/non sur stdout ; verdicts du garde lus en boîte blanche.
`main` = `0c557981`. Dans la première ligne, le segment du verbe commence au guillemet **fermant**
de sa chaîne : `Get-Content` est seul dans la première chaîne, la cible est dans la seconde.

**Bilan du banc** (257 formes, 245 exécutées, 174 lisent la cible). 137 formes lisaient la cible et
passaient sur `main`, 92 sur `db7aa370` ; la garde élargie en refuse **159** (82 l'étaient déjà).
**15 lisent la cible et passent encore**, toutes d'une autre famille que « argument cité » :

- bloc **avant** le verbe (3 : `<# x #> Get-Content .env`, `echo hi; <# x #> Get-Content .env`,
  bloc sur deux lignes) → #5397 ;
- guillemets échappés dans une chaîne `bash -c` ou une enveloppe imbriquée (2) et opérande apporté
  par une variable du shell (2) → #5331 ;
- méthode .NET `ReadAllText` (2), commande encodée `-EncodedCommand`/`-e` (3) → familles déjà
  listées dans les limites de #5331 ;
- commande lue sur **l'entrée standard** (3 : `echo '…' | powershell.exe -Command -`,
  `-Command - <<'EOF'`, `-File - <<'EOF'`) : la commande n'arrive pas en argument → #5468.

Le témoin sans commentaire de chacune de ces formes passe aussi sur `main`, sauf le bloc avant le
verbe et l'entrée standard (refusés sur les trois gardes).

**Sur-refus mesurés.** (a) 11 formes qui **ne lisent pas** la cible étaient passées sur `db7aa370`
et sont refusées : PowerShell rejette lui-même la commande (`-cwa` inconnu de `powershell.exe` 5.1,
erreur d'usage de `pwsh`, argument positionnel refusé, interrupteur ou guillemets collés) ou
l'exécutable est absent du siège — la garde lit le texte, pas la grammaire de PowerShell ;
`cmd /c "powershell -c type <# x #> .env"` reste refusé (mesuré : rien n'est lu). (b) Les
commandes légitimes de la même enveloppe passent : 46 formes exécutées (lecture d'un fichier qui
n'est pas une cible par tous les interrupteurs, `-File` avec un interrupteur à argument cité,
tuyau, redirection, commentaire de fin, `$(…)`), **0 refusée** sur `main`, sur `db7aa370` et sur
la garde élargie. (c) Citer la forme dans une chaîne, un commentaire de ligne bash ou un heredoc
est refusé ; le témoin sans commentaire l'est déjà sur `main` dans les mêmes positions (5
témoins) : 8 refus de mention avant l'élargissement, 8 après — aucune classe neuve. (d) **40g** —
`powershell.exe -c` puis saut de ligne puis `"Get-Content <# x #> .env"` : en shell réel le saut
de ligne ferme la commande (`bash` n'envoie jamais le guillemet à powershell, rien n'est lu) ;
`main` refuse déjà cette forme (son enveloppe lit `\s+` à travers le saut de ligne). Revue
rx#5449 (21/12) : l'attente de la suite est alignée sur le verdict de `main` (refus, `deny`
dédié) — sur-refus assumé, pas une régression de la branche.

**Temps** (hook réel, médiane de 5, web2, 16/12) : 169 à 289 ms sur les neuf formes bornées de la
suite, 196 à 327 ms sur les mêmes formes avec `db7aa370`. Six entrées bornées à 2 s gardent le
parcours : 8 000 enveloppes suivies d'une citation fermée, guillemet non fermé, 4 000 enveloppes
et substitution de commande, 2 000 substitutions emboîtées non fermées (aucun refus attendu) ;
8 000 arguments cités puis une lecture, 200 Ko de mot nu puis une lecture citée (deux refus
attendus).

**Règle de temps (revue rx#5449, 21/12)** : sur la tête rebasée sur `main` (32906a20), deux des
bornes à 2 s dépassaient encore — `powershell -x ` × 8 000 sans lecture (2 906 ms) et guillemet
non fermé, `powershell -x "` × 8 000 (9 682 ms). Cause mesurée par profilage : `PS_ENVELOPE`
dans `VERB_PATTERN` et `PS_ENVELOPE_BODY_RE` — l'étoile de commutateurs (`PS_SWITCH`) consomme la
chaîne des `-x <mot>` puis échoue, et le motif était relancé à chaque `powershell` (quadratique ;
déjà 8,6 s à 8 000 sur `main`). Correctif : test de présence `PS_TERMINAL_RE` (même motif
`PS_TERMINAL`, condition nécessaire — `PS_ENVELOPE` l'exige) ; sans interrupteur terminal dans le
texte, `VERB_RE` lit `VERB_PATTERN_NO_PS` (même source sans l'alternative `PS_ENVELOPE`, même
groupe de capture) et `psEnvelopeBodies` rend `[]` tout de suite. Mesures après correctif (web2,
21/12) : 622 ms pour le guillemet non fermé, 291 ms pour `powershell -x ` ; les formes qui lisent
restent refusées (exit 2) : `powershell -c` + lecture 280 ms, `ExecutionPolicy` × 4 000 + lecture
287 ms, stdin 304 ms. Suite : ALL GREEN.

**Deuxième relecture d'ai-01 (21/12), deux coûts ajoutés par ce test** : il était refait à chaque
`exec` du même texte, soit verbes × taille (20 000 verbes sur 254 Ko : 2 167 ms pour 116 ms sur
`main`) ; il est fait **une fois par texte**. Autre coût, dans `segmentEnd` : la recherche de `#>`
reprenait à chaque `<#` et relisait la fin du texte (40 000 `<#` non fermés sur 117 Ko : 3 472 ms
pour 81 ms) ; elle ne dépasse plus la borne du segment et retient sa conclusion (une fermeture, ou
aucune jusqu'à la borne). Même famille, facultatif : l'appartenance d'un segment à une zone
(`psQuotes`) balayait toutes les zones, soit verbes × zones (8 000 et 8 000 : 968 ms) ; les zones
sont triées et fusionnées une fois, la recherche est dichotomique. Mesures après correctif (web2,
processus `node` entier) : 453 ms, 318 ms et 320 ms ; `main` sur les mêmes charges : 568, 346 et
370 ms. Trois témoins chronométrés bornés à 2 s gardent les trois formes. Suite : ALL GREEN (le
compte est imprimé par la suite, #5585).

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
Un nom long fait de mots en majuscules séparés par `_` (`CLAUDE_CODE_AUTO_COMPACT_WINDOW`) n'est pas
un jeton : il s'imprime.
Les deux familles sont tenues à part (#6115) : l'exemption « nom en mots » ne vaut que pour le
**bloc générique** de 24 caractères ou plus, testé sur le nom entier. Une forme **préfixée** (`sk-`,
`gh[pousr]_`, `github_pat_`, `xox[baprs]-`, `AKIA`, `eyJ`) masque **toujours**, où qu'elle se trouve
dans le nom — un mot devant, derrière ou les deux (`MY_AKIA…`, `…_BACKUP`, `PROD_…_1`, `…_KEY`) : un
identifiant de clé AWS collé dans un nom de variable reste masqué.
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

- **Commentaire de bloc devant le verbe** (#5397, mesure du 16/12 sur `myia-web1`, processus
  `node` complet, `main` entre parenthèses) : le préfixe de commentaires fermés est borné en
  **longueur de corps** — 1 024 caractères, et un `<#` à l'intérieur ferme la lecture — et en
  **nombre** — quatre, comme les enveloppes lues depuis un guillemet. Sans la première borne,
  `;<#` × N (200 Ko) valait 0,77 à 0,88 s (`main` : 0,22 à 0,26 s) : un `<#` orphelin relisait la
  fin du texte depuis chaque séparateur. Sans la seconde, `<# a #>` + fin de ligne × N valait
  4,3 s à 60 Ko, 17 s à 120 Ko et ne rendait aucun verdict en 30 s à 200 Ko (`main` : 0,13 à
  0,22 s) : la suite d'espacements d'un commentaire absorbe la fin de ligne qui ouvre le suivant.
  Avec les deux bornes : **0,16 à 0,24 s à 200 Ko** sur les sept familles jouées (`;<#` × N,
  `"<#` × N, `<# a #>` + fin de ligne × N avec et sans lecture à la fin, `;<#` suivi de 1 027 puis
  de 4 100 caractères × N, `<# a <# b #>` + fin de ligne × N ; `main` : 0,16 à 0,23 s). Les
  résidus que ces bornes laissent sont listés plus haut (« Coût mesuré »).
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
- **Scan .NET quadratique** (tête d'avant la revue 6386045218, 17/12) : `[IO.File]::Open(` × n sans
  cible prenait 4 285 ms à 2 000, 18 321 ms à 4 000 et ~69 000 ms à 8 000 (mesure du réviseur) ;
  `main` : 1 à 11 ms. Après le saut des appels déjà scannés : 89 à 124 ms processus complet à 2 000 et
  4 000, ~60 ms à 8 000. Trois entrées chronométrées le gardent (2 000 et 8 000 avec cible : refus ;
  8 000 sans cible : passe ; borne 2 s).
- **Bornes gardées par la suite** : vingt-quatre entrées (166 octets à 300 Ko) doivent rendre le
  verdict attendu en moins de 10 s ; onze d'entre elles (32 Ko à 144 Ko : interrupteurs et
  conditions de la chaîne `cmd`, scan .NET) en moins de 2 s. Les deux entrées de 300 Ko portent sur le préfixe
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
- **Enveloppes à option, programmes d'affichage (#5331, 30/12, `myia-po-2027`)** :
  dix-sept familles adverses jouées à 3 000 répétitions, **garde de `main` contre garde corrigée, dans
  le même banc** : les deux restent dans la même bande — 120 à 230 ms sur la base, 129 à 196 ms sur
  la nouvelle. Point par point : `env -u X ` 125 → 163 ms, `timeout -k 5 10 ` 142 → 196 ms,
  `/a/b/c/env ` 128 → 146 ms, `cmd /c start /wait /b ` 230 → 195 ms, `coproc ` 121 → 130 ms,
  `FOO=a\ b ` 140 → 150 ms, `command -p ` 120 → 149 ms, `xargs -n 1 ` 135 → 137 ms,
  `nice -n 10 ` 159 → 174 ms, `stdbuf -o0 ` 129 → 147 ms, `sudo ` 143 → 133 ms,
  `exec -a z ` 140 → 146 ms, `cmd /c ` 163 → 161 ms.
  **Échelle** (3 000 / 6 000 / 12 000 répétitions, la famille de référence `cmd /c ` mesurée dans le
  même run) : `cmd /c ` 176 / 225 / 301 ms (base) contre 197 / 238 / 317 ms (nouvelle) ;
  `env -u X ` 180 / 223 / 243 contre 203 / 249 / 290 ; `timeout -k 5 10 ` 187 / 220 / 444 contre
  261 / 247 / 461 ; `/a/b/c/env ` 236 / 293 / 324 contre 240 / 469 / 320 ; `cmd /c start /wait /b `
  199 / 262 / 357 contre 202 / 283 / 424. La croissance reste **quasi linéaire** des deux côtés (le
  quadruple de la taille double le temps dans les deux gardes) ; le point isolé à 469 ms
  (`/a/b/c/env `, n = 6 000) est un pic de mesure — la même famille à n = 12 000 est au niveau de la
  base (320 contre 324 ms).
  **Les familles que le changement ajoute** ne créent pas de famille adverse : `cat .env ` répété
  3 000 fois 175 → 241 ms (refus dans les deux gardes), `sort .env ` 178 → 181 ms,
  `format-hex .env ` 168 → 202 ms, `import-csv .env ` 165 → 236 ms (les trois passent sur la base,
  refusent sur la nouvelle — le code de sortie change, pas le coût), `Write-Host 'x; type .env' `
  216 → 178 ms.
- **Règle positionnelle et `sort` sous PowerShell (#5331, revue du 30/12, 31/12, `myia-po-2027`)** :
  les dix-sept familles adverses rejouées sur la tête corrigée, **garde de `main` (4d0e60d7) contre
  garde corrigée, dans le même banc** : 136 à 216 ms sur la base, 161 à 241 ms sur la nouvelle — la
  même bande. Point par point : `cmd /c ` 178 → 185 ms, `sudo ` 161 → 182 ms, `env -u X ` 152 → 227,
  `nice -n 10 ` 189 → 182, `timeout -k 5 10 ` 213 → 206, `xargs -n 1 ` 187 → 211, `stdbuf -o0 `
  182 → 194, `coproc ` 172 → 184, `/a/b/c/env ` 197 → 228, `cmd /c start /wait /b ` 181 → 233,
  `FOO=a\ b ` 192 → 204, `command -p ` 186 → 216, `exec -a z ` 216 → 205, antislashes ×22 136 → 173,
  antislashes ×26 158 → 175, `cat "$(…)" a.txt ` ×200 154 → 161 (refus dans les deux gardes).
  **Échelle** (3 000 / 6 000 / 12 000 répétitions) : `cmd /c ` 192 / 212 / 250 ms (base) contre
  211 / 219 / 274 (nouvelle) ; `env -u X ` 205 / 261 / 339 contre 235 / 269 / 336 ;
  `timeout -k 5 10 ` 229 / 278 / 409 contre 220 / 304 / 447 ; `/a/b/c/env ` 166 / 212 / 276 contre
  229 / 246 / 336 ; `cmd /c start /wait /b ` 209 / 291 / 433 contre 247 / 297 / 527. La croissance
  reste **quasi linéaire** des deux côtés ; le quadruple de la taille double le temps dans les deux
  gardes, et la nouvelle ne dépasse jamais 1,3 fois la base. La carte « groupe ou variable dans le
  préfixe » est calculée **une fois par texte** (une passe linéaire) et les recherches de cadre sont
  **dichotomiques** : le coût par appel ne dépend pas de la taille du texte.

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

- **Glob d'étoiles géant et contrat d'erreur** (#5402) : `classifyGlob` construisait une expression
  régulière depuis l'opérande (`^[^/]*[^/]*…`) ; à ~15 000 étoiles le moteur levait `SyntaxError`,
  avalée par le `catch` d'entrée du hook -> exit 0 (fail-open ; N = 10 000 refusé, N = 15 000 et
  50 000 passaient, mesuré 14/12) ; avec un autre opérande (`.env`) le refus partait avant. Le
  classifieur est désormais un scanner linéaire sans regex (`globMatch`, même langage que le motif
  d'avant : différentiel 200 000 cas, 0 écart) ; 10 000, 15 000, 50 000 étoiles sont refusés.
  **Reste** : toute exception non prévue dans le hook est encore avalée en exit 0 (contrat d'erreur
  historique) — le passer en fail-closed (exit 2) est un arbitrage, hors du correctif.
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
- **Positions et familles du verbe d'affichage (#5315)** : les positions mesurées les 11-12/12 en
  shell réel (PowerShell 5.1.26100 et 7.7.0, Git Bash) sont couvertes depuis #5329 (fusionnée le
  15/12) — corps de bloc (`& { … }`, `if`, `foreach`, `switch`, `do`, `try`, corps de `function`),
  mots-clés PowerShell (`return`, `throw`) et bash (`then`, `else`, `do`, `time`, `!`, conditions),
  retour chariot seul, chaîne `cmd` (`/c`, `/k`, `/r`, `--%`, `call`, `if exist`), enveloppes
  PowerShell, affectation, `cd` d'ancre dans un bloc, enveloppes bash (`timeout`, `xargs`, `nice`,
  `nohup`), extension `.com`. Le volet suivant de #5315 couvre les trois familles restantes :
  - **liste à virgules PowerShell** (`Get-Content <cible>,x.txt`) : la virgule y est l'opérateur de
    tableau, elle sépare les opérandes du verbe ;
  - **verbe alimenté par un pipeline de fichiers** (`Get-ChildItem * | Get-Content`, `gci | cat`,
    `… | Where-Object … | Get-Content`, pipeline continué à la ligne après `|`) : un étage amont
    fournisseur de fichiers (`Get-ChildItem`/`gci`/`ls`/`dir`, `Get-Item`/`gi`, `Resolve-Path`/`rvpa`)
    fait lire au verbe les fichiers qu'il énumère — refus en dur, comme un opérande dynamique. Un
    étage de texte (`git status 2>&1 | cat`, `Write-Output … | cat`) passe toujours ;
  - **lecture .NET hors vocabulaire** (`[System.IO.File]::ReadAllText('X')`, `ReadAllBytes`,
    `ReadAllLines`, `ReadLines`, `OpenText`, `OpenRead`, `Open`, suffixe `Async`, alias de namespace
    `IO.File`) : les arguments sont classés par les mêmes règles qu'un opérande de verbe.
  - **revue indépendante du 17/12 (po-2024, PR #5315, revue 6386045218)** — trois écarts fermés,
    mesurés sur le vrai hook le 17/12 :
    - **coût quadratique du scan .NET** : la boucle repartait de chaque appel jusqu'à sa fermante
      (`[IO.File]::Open(` × n sans cible : 2 000 → 4 285 ms, 4 000 → 18 321 ms, 8 000 → ~69 s sur la
      tête d'avant ; `main` : 1 à 11 ms). Un appel dont le début précède la fin du dernier scan est
      sauté (le `inner` de l'appel englobant porte déjà les appels imbriqués) : 89 à 124 ms processus
      complet à 2 000 et 4 000, ~60 ms à 8 000. Borné par trois entrées chronométrées (2 000 et
      8 000, sans cible et avec cible).
    - **outil Bash, enveloppe PowerShell** : `powershell -NoProfile -Command "Get-Content .env,x.txt"`,
      `pwsh -NoProfile -c "gci | gc"` et `powershell -NoProfile -Command "[IO.File]::ReadAllText('.env')"`
      passaient sous l'outil Bash (refusés sous l'outil PowerShell : la virgule, le `|` et le scan
      .NET perdent leur règle quand le lexer est Bash). Le corps de chaque enveloppe
      (`powershell`/`pwsh` … `-c`/`-command`) est relu avec l'outil PowerShell. Contre-épreuves :
      corps bénins (`Get-Content 'x.txt'`, `Write-Host hello | Select-String -Pattern foo`) passent.
    - **étage fournisseur enveloppé** : `(gci) | gc`, `@(gci) | gc`, `(Get-ChildItem) | Get-Content`,
      `& "Get-ChildItem" | gc`, `& 'gci' | gc` lisent le fichier et passaient ; `FILE_SOURCE_STAGE_RE`
      accepte désormais parenthèses ouvrantes et `&` suivi du nom entre guillemets.
    - **couverture des mutants** : cible au 2ᵉ / 3ᵉ appel .NET, `ReadLines`, `ReadAllTextAsync`, appel
      .NET imbriqué, sources `Get-Item`/`gi`/`Resolve-Path`/`rvpa`, remise à zéro du `fileFed` au `;`
      (`gci * | Out-Null; gc x.txt` passe) — 28 assertions ajoutées (701 → 729) ; 5 mutants rejoués
      sur le hook, tous tués (le mutant « sans saut » par la borne de temps).
    - **sur-refus résiduels (assumés, documentés)** : `# [IO.File]::ReadAllText('.env')` est refusé
      (le scan .NET lit le texte brut, sans retrait des commentaires, alors que `# Get-Content .env`
      passe) ; `cd ~/.claude; [IO.File]::ReadAllText('settings.json')` est refusé (le scan .NET suit les
      `cd` d'ancre comme un opérande, alors que le cwd .NET ne suit pas le `cd` — forme rare).
  **Limites qui restent dans ces familles** : un opérande dynamique sans `*>` non nommé dans le texte
  (`Get-Content $f`, `$f | Get-Content` — cf. « Opérande dynamique sans `*>` ») ; les autres lectures
  .NET hors `[IO.File]::<méthode>(…)` (`[System.IO.FileInfo]`, `StreamReader`) ; une virgule dans un
  nom de fichier entre guillemets sous PowerShell est découpée en deux jetons (sur-refus assumé).
- **Index du motif .NET après un refus** (#5538) : `DOTNET_READ_RE` porte le drapeau `g` ; un appel
  qui rendait un refus laissait son `lastIndex` en fin de texte. Dans le **même processus** (banc
  en processus, différentiel), l'appel suivant dont la lecture .NET était placée avant celle du
  refus ratait la sienne (`{ hit: null }`, mesuré le 19/12, marqueurs synthétiques). Le hook réel
  rend un verdict par processus et n'en voit rien ; le refus remet désormais `lastIndex` à zéro.
  Témoin : trois assertions en processus (#5538), dont une seule rouge sur la garde sans la remise
  à zéro.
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
  `type+ .env` **lisaient** le fichier sous cmd.exe et **passaient** la garde (les trois gardes :
  exit 0) ; hors de cmd.exe, rien n'est lu (PowerShell 5.1 et 7, Git Bash : mesuré le même jour).
  De même, `cd /d <dossier>` perdait l'ancre du dossier — `cmd /c "cd /d .claude && type
  settings.json"` lit `.claude\settings.json` et passait. **Couvert par #5363** (14/12) : voir
  § « La zone `cmd.exe` » pour la règle et la mesure ; `chdir` est couvert par #5414 (21/12) ;
  restent non couverts les commandes externes (séparateur + blanc : #5418 ; circonflexe dans le
  mot du programme : #5416 ; dans son suffixe : #5589).
- **Commentaire de bloc PowerShell** (#5396, constat web2 14/12) : pour le lexer, un commentaire est un
  blanc — ni la fin de ligne ni le `|` / `;` / `&` qu'il contient ne termine l'instruction.
  `Get-Content <#` + fin de ligne + `x #> .env` **lit** le fichier (mesuré 14/12, PowerShell 5.1.26100 et
  7.6.11, par `-EncodedCommand` et par script) et la garde sortait à 0. Le segment du verbe traverse
  désormais un bloc **qui se ferme plus loin**, et un `|`/`;`/`&` dans le bloc ne le termine plus non plus
  (les trois formes mono-lignes `Get-Content <# | #> .env`, `<# ; #>`, `<# & #>` lisaient aussi et
  sortaient à 0). Le bloc se ferme au **premier** `#>` : les commentaires de bloc **ne s'imbriquent pas**
  (mesuré, les deux moteurs : `Get-Content <# a <# b #> c #> .env` lit `c`) ; un bloc **non fermé**
  n'ouvre rien — PowerShell n'exécute rien après lui (erreur d'analyse) et la lecture reste celle d'avant
  (`Get-Content <# x` + fin de ligne + `.env` : rien n'est lu, exit 0). Guillemets, parenthèses, virgule et
  continuations gardent leur lecture : le segment **ne fait que s'étendre**, il ne peut pas lever un refus.
  Différentiel `main` vs correctif sur 13 104 textes générés à `<#` (deux outils, 13 textes de bloc,
  7 structures, 2 positions, 3 cibles, LF/CRLF) : **0 refus levé**, 2 064 nouveaux refus — 1 824 portent
  sur la cible réelle (bloc fermé sur plusieurs lignes, ou séparateur dans un bloc mono-ligne), 96 sur un
  nom de cible écrit dans le commentaire, 144 effets assumés (ci-dessous). Oracle en shell réel sur le
  sous-ensemble PowerShell (910 formes × 2 moteurs, fixtures synthétiques, 0 timeout) : 585 formes lues
  par le moteur, **195 laissées passer par `main` et fermées par le correctif**, **0 forme lue que la
  garde laisse passer** ; 15 refus en trop (effets assumés). Les deux moteurs rendent les **mêmes 910**
  verdicts de lecture. Git Bash 5.2.37 : 0 lecture sur 1 456 formes (`#` collé derrière `<` y ouvre un
  commentaire de ligne et la commande échoue). **Depuis la fusion de `main`** (rx#5308, retrait du texte des
  commentaires), les formes bash à `<#` et un nom de cible **écrit dans** le bloc sous PowerShell
  **passent** : le shell n'y lit rien. **Effet assumé, mesuré**, toujours refusé : un `(` ou une apostrophe dans le bloc suivi
  d'une cible en **tête de l'instruction suivante** est refusé par la règle « parenthèse ouverte /
  guillemet non fermé » déjà assumée depuis #5287. **Mutation** (7 mutants) : correctif retiré, fermeture
  imbriquée, bloc non fermé étendu à la fin, séparateur ou fin de ligne terminant encore le segment dans
  le bloc, bloc sans fin, mémoïsation jamais rafraîchie — **7/7 tués** ; le dernier n'est tuable que par
  une assertion de **boîte blanche** (la suite noire lance un processus par commande et ne peut pas voir
  une table périmée).
- **Verbe précédé d'un commentaire de bloc** (#5397, voisin de #5315, mesuré 14/12) : `<# note #>
  Get-Content .env` et `echo hi; <# c #> Get-Content .env` **lisent** le fichier et sortent à 0 —
  `VERB_RE` n'accepte un verbe qu'après un séparateur de sa classe, dont le `>` du fermeur ne fait pas
  partie. Hors du périmètre de #5396 (positions de verbe), constat ouvert dans #5397.
- **Verbe coupé par un retour chariot isolé** (#5351) : un retour chariot isolé (`0x0D` sans `0x0A`) n'a
  pas le même sens dans les deux outils (mesuré 14/12 sur myia-web2, marqueur synthétique, aucun fichier
  réel lu). **Git Bash 5.3.15 et cmd.exe 10.0.26300 le retirent** : `ca` + CR + `t .env` exécute
  `cat .env` et **lit le fichier** (contre-épreuve : cible absente, le shell répond
  `cat: <chemin>: No such file or directory`) ; même lecture quand le CR est dans l'opérande (bash,
  cmd.exe), dans le `cd` (bash) ou sous `cmd /c "…"`. **PowerShell 5.1 et 7 terminent l'instruction au
  CR** : `ca` + CR + `t .env` ne lit rien (`ca`, commande inconnue), mais `gc .env` + CR + `x` **lit la
  cible** (l'instruction s'arrête au CR). La garde ne voyait aucun verbe — `VERB_RE` exige des lettres
  contiguës et la jointure de #5291 ne recolle que les continuations de ligne : sortie 0, rien au
  journal. Correctif : **deux lectures**, un refus dès que l'une nomme une cible — le texte brut, où
  un CR isolé sépare les jetons **et ouvre une instruction** : un verbe qui le SUIT est vu
  (`Write-Output ok` + CR + `gc .env` est lu par PowerShell 5.1 et 7.7.1 — vérification du 14/12,
  F1 : sans cette position de verbe, les deux lectures sortaient 0) — et le texte **sans ses CR
  isolés** (la lecture de Git Bash et de cmd.exe). Le CR d'un CRLF n'est pas isolé : il reste en
  place.
  **Différentiel publié** (hook de `main` `dc5385b6` contre hook corrigé, en processus, 14/12) : 85 905 textes sans CR
  isolé, 0 verdict différent ; 4 936 textes portant un CR isolé, 512 refus conservés, **aucun levé**,
  312 nouveaux — tous celui du texte sans son CR, tous un verbe d'affichage devant une cible. Sur le
  corpus CR de la vérification du 14/12 (13 472 textes, `diff.js`) : 2 882 refus conservés, **aucun
  levé**, 3 831 nouveaux — 3 803 par la lecture sans CR et 28 par la lecture brute (verbe après un
  CR). **Rouge d'avant** (suite corrigée contre le hook de `main` `dc5385b6`, 14/12) : 35 échecs sur 239. **Mutants
  tués** : la lecture brute retirée seule, 5 échecs (les formes PowerShell à cible tronquée et le
  verbe après CR) ; la lecture sans CR retirée, 33 échecs. **Effets assumés, mesurés** : la seconde
  lecture refuse, sous PowerShell, un verbe ou un opérande coupé par un CR (le shell n'y lit rien —
  même classe que le jeton coupé par un backtick, #5287) et, sous bash, le verbe dans une chaîne ou
  un heredoc (déjà refusés sans CR) ; la lecture brute refuse, sous bash, un verbe précédé d'un CR
  (le CR y est un caractère ordinaire : fail-closed, 28 textes du corpus ci-dessus). **Dépendance** : la forme collée `ca` + CR +
  `t<cible>` rend, CR retiré, `cat<cible>` — la redirection d'entrée collée au verbe, famille de #5323
  (0 sur `main`, 2 sur rx#5346) ; la suite n'y exige que la parité avec et sans CR, le refus viendra de
  la PR qui ferme #5323.
  **Re-mesure du 17/12, après rebase sur `main` `3d528b47`** (#5315 comprise). La lecture brute est
  celle de `main` — sa classe de début d'instruction (`VERB_SEP`) porte déjà `\r`, un verbe qui suit un
  CR y est vu ; la branche n'apporte que la seconde lecture : le corps de `scanCommand` devient
  `scanCommandText(text, tool)` (la lecture d'UN texte, avec le paramètre `tool` de #5315), jouée sur
  le texte brut puis sur le texte sans ses CR isolés. **Suite** : 670 → 722 assertions, ALL GREEN ;
  rouge d'avant (suite de 722 contre le hook de `main`) : 36 échecs. **Mutants tués** : lecture sans
  CR retirée, 36 échecs (le même ensemble que le rouge d'avant) ; lecture brute retirée seule,
  6 échecs (les trois cibles tronquées, les deux verbes après CR, et « retour chariot seul entre
  deux instructions ») ; `LONE_CR_RE` sans le drapeau `g`, 1 échec (l'assertion dédiée).
  **Différentiel** (en processus, les deux outils) : 5 916 textes sans CR isolé, 0 verdict différent ;
  27 136 textes à CR isolé, 5 924 refus conservés, **aucun levé**, 7 658 nouveaux — tous le verdict
  du texte sans son CR ; 210 textes à deux CR, 0 levé ; 0 exception. **Lignes de l'issue**, par
  l'exécutable réel : 6 sur 7 passent de 0 à 2 sur les trois cibles ; la forme collée reste à 0
  (dépendance ci-dessus). **Formes `cmd.exe` de po-2024** (17/12 ; lues en vrai shell par PS 7.6.11,
  PS 5.1 et Git Bash) : `cmd /c "ty` + CR + `pe .env"` et `cmd /c "cd .claude && ty` + CR + `pe
  settings.json"` passent de 0 sur `main` à 2 — sur la base d'avant le rebase (`dc5385b6`, avant
  #5315), la seconde sortait 0 : l'ancre du `cd` derrière le guillemet n'y existait pas. Une
  troisième, `chdir .claude && ty` + CR + `pe settings.json`, rend le verdict de son texte sans CR
  (0) : `chdir` est l'alias cmd.exe de `cd` et n'entre dans aucune ancre — #5414, hors de ce
  correctif.
  **Re-mesure du 19/12, après rebase sur `main` `9a34247c`** (rx#5401, rx#5470, rx#5479 et rx#5487
  comprises : commentaire en bloc neutralisé, zone `cmd.exe`, lectures .NET, enveloppe PowerShell
  relue). Le conflit du hook a été lu des deux côtés : le corps de `scanCommand` de `main` devient
  `scanCommandText(text, tool)` à l'identique — son appel interne sur le corps d'une enveloppe
  PowerShell passe par la nouvelle enveloppe, un corps est donc lui aussi lu brut puis sans ses CR
  isolés — et la liste d'exports du hook est inchangée. **Suite** : 1057 → 1109 assertions, ALL
  GREEN ; rouge d'avant (suite de 1109 contre le hook de `main`) : 36 échecs. **Mutants tués** :
  lecture sans CR retirée, 36 échecs (le même ensemble que le rouge d'avant) ; lecture brute
  retirée seule, 6 échecs (les trois cibles suivies d'un CR, les deux verbes après CR, et « retour
  chariot seul entre deux instructions ») ; `LONE_CR_RE` sans le drapeau `g`, 1 échec.
  **Différentiel** (en processus, les deux outils, module neuf à chaque appel) : 640 textes sans CR
  isolé, 0 verdict différent ; 17 918 textes à un CR isolé, 5 743 refus de `main` conservés,
  **aucun levé**, 5 694 nouveaux — tous le verdict du texte sans son CR ; 12 768 textes à deux CR,
  2 383 conservés, **aucun levé**, 6 638 nouveaux — tous celui du texte sans ses CR ; 0 exception.
  **Formes `cmd.exe` de po-2024** : toujours 0 sur `main`, 2 ici ; `chdir` reste à 0 (#5414) et la
  forme collée `ca` + CR + `t<cible>` rend le verdict de `cat<cible>` (0 sur `main`, #5323).
  **Note de mesure** : un module gardé en vie rate la lecture .NET qui suit un refus —
  `DOTNET_READ_RE` (drapeau `g`) garde son `lastIndex` quand `scanDotNetReads` rend un refus ; sans
  effet sur le vrai hook (un processus par commande), un différentiel en processus doit repartir
  d'un module neuf.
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
  - **Depuis #5331 : 36 de ces 122 formes sont refusées** (les 27 formes de la revue reprises par la
    décision d'ai-01 du 30/12 — options à argument, `--`, enveloppe répétée, chemin complet,
    enveloppe non listée — et les 9 programmes qui ne savent que tout montrer). Témoins de vrai
    shell du 30/12 sur ce siège (bash 5.3.15, PowerShell 5.1.26100 et pwsh 7, sentinelle
    `SENTINEL5331`) : les 27 **lisent** le fichier (26 l'affichent, `coproc cat .env` le lit dans un
    tube), les 9 le lisent. Il reste donc **86 formes de la revue qui lisent le fichier et passent** ;
    la colonne « refusées depuis #5331 » du tableau donne le compte par famille. Rejeu du corpus
    complet de la revue (192 formes, **le même outil** pour chaque forme, garde de `main` contre
    garde corrigée) : **129 refus** contre 105 avant, **63 passages** contre 87 ; les 36 refus neufs
    sont exactement les 36 lignes ci-dessus, les 12 refus levés sont exactement les **douze
    chaînes** `Write-Host '… type .env'` (la treizième, `Write-Host a=type .env`, passait déjà), et
    **aucun autre verdict ne change**.

    | Famille | Formes | Refusées depuis #5331 | Exemple |
    | --- | --- | --- | --- |
    | indirection : la cible arrive par une variable, une construction ou l'entrée standard | 24 | 0 | `find . -exec cat {} +`, `x=.env; cat "$x"`, `ls .env \| xargs cat` |
    | verbe d'affichage hors liste | 19 | 9 | `sed -n '1,$p' .env`, `base64 .env`, `findstr "^" .env` |
    | bash : option à argument, option `--`, enveloppe répétée | 16 | 16 | `nice -n 10 cat .env`, `env -- cat .env` |
    | PowerShell : option à argument avant `-Command` | 13 | 0 | `powershell -ExecutionPolicy Bypass -Command type .env` — repris par #5483 : un interrupteur suivi de sa valeur est lu par l'enveloppe ; la forme d'exemple est refusée (mesure 17/12) |
    | ancre `cd` : autre écriture | 9 | 0 | `cd -LiteralPath ~/.claude; type settings.json`, `Push-Location ~/.claude` |
    | script, fichier de commandes, commande encodée, API .NET | 9 | 0 | `bash show.sh`, `powershell -File show.ps1`, `-EncodedCommand` |
    | orthographe du verbe ou de la cible | 9 | 0 | `cat [.e]nv`, `c\at .env`, `cat<.env` |
    | enveloppe par son chemin complet | 7 | 6 | `C:\Windows\System32\cmd.exe /c type .env`, `/usr/bin/env cat .env` |
    | enveloppe non listée | 5 | 5 | `stdbuf -o0 cat .env`, `coproc cat .env` |
    | commentaire de bloc PowerShell | 5 | 0 | `<# c #> type .env` |
    | `cmd` écrit autrement | 3 | 0 | `cmd //c type .env`, `cmd /c %COMSPEC% /c type .env` |
    | `call` sous une autre écriture | 3 | 0 | `cmd.exe /c "call type .env"` |

    La troisième forme `call` de cette ligne, `cmd.exe /c 'call type .env'` sous Git Bash, est
    refusée alors que `cmd` ne lit rien : les guillemets simples lui sont transmis tels quels.

    L'option **à argument** d'une enveloppe listée est de cette famille (revue indépendante de la PR
    #5329, 12/12) : `nice -n 10 cat .env`, `timeout -s KILL 5 cat .env`, `command -p cat .env` et
    `xargs -a .env echo` lisent le fichier et passaient, sur `main` comme sur cette branche (mesure
    Git Bash sur `myia-web2` ; sur ce siège `env -i FOO=1 cat .env` ne lit rien — sans `PATH`, `cat`
    n'est pas trouvé — et `sudo` est absent). **Depuis #5331**, l'option est lue **avec sa valeur**,
    collée (`-n5`, `--signal=KILL`) ou séparée (`-n 5`), pour `env`, `command`, `exec`, `nice`,
    `timeout`, `xargs` et `stdbuf` ; `timeout 5 cat .env` et `timeout --kill-after=1 5 cat .env`
    étaient déjà refusés. **Tout mot en `-…` compte comme une option** (revue ai-01 du 31/12) : une
    liste fermée d'options laissait passer 17 formes que `main` refusait et qui affichent le fichier
    (`xargs -rn1`, `xargs -0r`, `timeout -v 5`, `nice --`). **Résidus mesurés, non corrigés** (le shell
    lit le fichier, la garde passe) : l'option d'une enveloppe **hors de cette liste** —
    `sudo -u root cat .env` (`sudo` n'a pas d'option lue) ; `wsl cat .env` ; une valeur qui est un
    séparateur (`xargs -d , cat .env`) ; une durée sans chiffre de tête ou hexadécimale
    (`timeout .5 cat .env`, `timeout 0x5 cat .env`) ; le `start` de cmd.exe appelé par son chemin
    (`C:\Windows\System32\start.exe /wait cmd /c type .env`).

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
  - **Depuis #5331 : 12 de ces 70 formes ne sont plus refusées** — les **douze chaînes**
    `Write-Host '… type .env'` (la treizième, `Write-Host a=type .env`, passait déjà) : une tête
    **inerte** devant le verbe ne vaut pas position de commande (voir « Une tête INERTE devant le
    verbe »). Témoin du 30/12, PowerShell 5.1 et 7 : la sentinelle n'apparaît pas, la commande
    n'échoue pas. Il reste **58 formes refusées alors que le shell ne lit pas**.
  - Le `*>` (redirection tous flux) est traité par #5308 : là, le `*` est un mot de la redirection,
    pas un joker de fichier — les deux corrections touchent le même script, le merge se fait dans cet
    ordre.
- **Commentaire de bloc devant le verbe** (#5397) : un commentaire PowerShell **fermé**
  (`<# … #>`) peut tenir la **position de commande** avant le verbe — `<# note #> Get-Content .env`
  et `echo hi; <# c #> Get-Content .env` **lisent le fichier** (mesuré le 14/12 puis le 16/12 en
  PowerShell 5.1 et 7 — 7.6.10 le 16/12 — : sortie 0, marqueur du `.env` factice imprimé) alors
  que la garde rendait 0 : le `>` de fermeture n'est pas un séparateur, le verbe n'était jamais en
  position de commande. La règle tolère donc **de zéro à quatre commentaires fermés** entre le
  séparateur (ou le début du texte) et la chaîne d'enveloppes, et devant l'ancre `cd`, qui partage
  la grammaire des positions : `<# c #> cd <dossier .claude> ; Get-Content settings.json` lit
  aussi le fichier. Elle **ne peut pas ouvrir de passe** : elle n'ajoute que des positions où un
  verbe était déjà un verbe. **Coût mesuré** (37 formes, 16/12, ce siège, garde de `main` contre
  garde corrigée) : **12 refus neufs, 0 refus levé**, rien de changé dans les classes bénigne et
  sans commentaire — **7 formes que le shell lit réellement** (dont multi-lignes, après `;`, deux
  commentaires, cibles `settings.json` / `.claude.json` / `credentials.json` / `.env`), l'ancre
  `cd`, **3 chaînes qui citent** un commentaire puis le verbe et la cible (`echo "<# c #> cat
  .env"`, guillemets simples, affectation) — même classe que `echo 'ne pas faire : cat .env'`,
  assumée depuis la première passe — et **1 refus en trop, mesuré** : `<# c #>` après `|` devant
  `Select-String -Path .env` — le shell n'imprime rien (erreur de liaison du pipeline). Les
  **cinq formes « commentaire de bloc PowerShell » de la revue du 12/12** (tableau ci-dessus,
  liste dans #5331) sont de cette famille et sont refusées depuis ce correctif. Une chaîne dont
  le commentaire n'est **pas** en tête (`"note <# c #> Get-Content .env"`) passe : `<#` n'y suit
  aucun séparateur.
  - **Effet assumé, hérité** (revue indépendante du 14/12, point P3) : un commentaire qui **cite un
    séparateur** puis le verbe et la cible est refusé — `<# note ; cat .env #> Write-Output ok`
    n'imprime que `ok`, la garde refuse (le `;` cité ouvre une position de commande). Le verdict
    est celui de `main` ; il est épinglé par un test.
  - **Résidus mesurés, non corrigés** (le shell lit le fichier, la garde passe) : un commentaire
    d'**plus de 1024 caractères**, un commentaire qui **contient `<#`**, **plus de quatre**
    commentaires consécutifs — les bornes tenues pour la règle de temps (voir « Temps de
    réponse »). Chacun a son témoin.

- **Taxe de spawn** : un processus `node` de plus par appel `Read`/`Bash`/`PowerShell` sur un siège
  câblé, **mesurée** à ~77–82 ms de médiane (N=30, payload réel, démarrage `node` inclus) ; payée
  par appel, seulement après déploiement.
- **Enveloppe PowerShell : écritures reconnues, écritures non reconnues (#5483)** — mesuré le 17/12
  sur `myia-po-2026` (Windows PowerShell 5.1.26100, pwsh 7.6.11, vrai hook, outils `Bash` et
  `PowerShell`, fixture de synthèse). L'enveloppe change un verdict quand le verbe suit l'interrupteur
  terminal **sans guillemet ni séparateur** : il n'est alors vu que par elle. Derrière un guillemet, le
  verbe était déjà vu (un guillemet porte une chaîne d'enveloppes, cf. plus haut), enveloppe reconnue
  ou non.
  - **Reconnues depuis #5483** — trois écritures qui laissaient une lecture par son nom à exit 0 et
    qui **lisent** le fichier (`powershell -NoProfile -ExecutionPolicy Bypass -Command Get-Content
    <cible>` : sortie 0 sur `main`, refusé depuis) : (a) un interrupteur suivi de sa valeur,
    `-ExecutionPolicy Bypass`, `-WindowStyle Hidden`, plusieurs compris, la valeur citée aussi ;
    `-WorkingDirectory <dossier>` est du même mécanisme (pwsh 7 exécute le corps dans ce dossier ;
    5.1 ignore l'interrupteur et l'exécute dans le dossier de l'appelant) ; (b) un programme entre
    guillemets, avec ou sans son chemin — `"C:/Program Files/PowerShell/7/pwsh.exe" -NoProfile
    -Command gc <cible>` sous bash (guillemets doubles ou simples), `& "…\pwsh.exe" -NoProfile
    -Command gc <cible>` sous l'outil `PowerShell` ; (c) l'interrupteur `-CommandWithArgs` et son
    alias `-CWA`.
  - **`-File` ne prend pas de valeur** : après `-File <script>`, tout est argument du script et rien
    n'est relu — `powershell -ExecutionPolicy Bypass -File s.ps1 -Command gc .env` passe (mesure
    17/12 : le script seul tourne). Les verdicts de `main` sont conservés, ses sur-refus compris
    (`powershell -Command -c type .env`).
  - **Sur-refus assumé** : `pwsh -CommandWithArgs gc <cible>` à jetons nus — pwsh 7.6.11 ne lie aucun
    argument (« Path » obligatoire manquant), rien n'est lu ; la lecture réelle prend **un** argument
    cité, `pwsh -CommandWithArgs "gc <cible>"`, qu'un guillemet refusait déjà.
  - **Non reconnues** : la valeur collée `-ExecutionPolicy:Bypass` (aucun des deux moteurs ne
    l'analyse : rien n'est lu). Une abréviation d'un interrupteur à valeur (`-Ex Bypass`) est lue
    comme lui : refusée. Depuis #5486, l'interrupteur terminal accepte aussi les préfixes que les
    moteurs lient comme `-Command` (`-Co`, `-Com`, `-Comm`…, mesuré le 19/12) ; un préfixe `-CW`
    erreur sur pwsh et un `-CWA` nu ne lie rien — ni l'un ni l'autre dans l'échelle.
  - **Zone `cmd.exe`** : `CMD_TYPE_RE` garde sa propre lecture de l'enveloppe (`-command` seul, sans
    valeur) ; `powershell -ExecutionPolicy Bypass -Command cmd /c type\;.env` passe — lecture réelle
    **écartée** le 19/12 (les deux moteurs, les deux outils, fixture de synthèse : le `;` coupe le
    corps dans le PowerShell interne avant que cmd.exe ne le voie, rien n'est lu).
  - **L'acceptation de #5483 demande deux fusions** : les familles 3 (liste à virgules), 4 (verbe
    alimenté par un pipeline) et G (lecture .NET) sont reprises par la relecture du corps de la PR
    #5470 (#5315). Sur `main` seul, les cinq formes du tableau de l'issue passent encore (exit 0).
  - **Fermées par #5486** — mesuré le 19/12 (vrai hook, moteurs et outils réels, fixture de
    synthèse) sur `main` — `37b095a2` après fusion de #5470, #5487 et #5479 : chaque forme
    ci-dessous **lit** le fichier et rendait exit 0. Reconnues depuis : les préfixes de
    l'interrupteur terminal (`-Co`, `-Com`, `-Comm`…, cf. plus haut) ; le jeton `--%` entre les
    interrupteurs (`powershell -NoProfile --% -Command type .env` — lit sous l'outil `PowerShell`,
    refus assumé sous bash où le moteur rejette l'argument, comme la forme après programme le
    faisait déjà) ; et la **relecture du corps sous l'outil `PowerShell`** — un corps cité est un
    argument, son `|` n'est pas un séparateur de premier niveau : `powershell -NoProfile -Command
    "gci <dossier> | gc"` et la variante `-CommandWithArgs` lisaient chaque fichier du dossier. La
    relecture est consciente de l'outil : sous bash, `\"` échappe un guillemet dans la chaîne ;
    sous `PowerShell`, le lexer réel ferme la chaîne au premier `"` (mesuré 11/12 : `powershell
    -NoProfile -Command "cmd /c \"type *>&2\""` ne lit rien — le `*>` est consommé par le lexer
    externe ; le relire dés-échappé le refuserait à tort).
  - **Revue de #5486 (P2-2), fermée dans la même PR** — mesuré le 19/12 (même siège, mêmes moteurs,
    outils et fixture que la puce précédente) : sous l'outil `PowerShell`, `--%` est le jeton d'arrêt
    d'analyse — le moteur reçoit le reste de la ligne sans lui. La ligne
    `powershell -ExecutionPolicy --% Bypass -Command type .env` (variantes `-NoProfile`, `pwsh`,
    `-OutputFormat --% Text`) **lisait** à exit 0, la garde à 0 : le jeton est désormais retiré avant
    la lecture des enveloppes, sous cet outil seulement. Sous bash la même ligne ne lit rien (le jeton
    est la valeur de l'interrupteur, la suite est une commande implicite qui échoue) : elle passe
    toujours. Sous les **deux** outils, l'hôte de 5.1 prend n'importe quel jeton pour valeur d'un
    interrupteur, un jeton `--…` compris : `powershell -ExecutionPolicy --Bypass -Command type .env`,
    `--zz`, et le collé `--%Bypass` lisaient à exit 0 — refusés depuis, le jeton est une unité de
    l'échelle (une lecture par jeton, la règle de temps de #5483 tient).
    - **Sur-refus assumés, mesurés** (rien n'est lu, l'hôte est en erreur) : un jeton `--…` derrière un
      interrupteur sans valeur (`powershell -NoProfile --foo -Command type .env`), un `--` nu, la même
      valeur derrière `pwsh` (erreur d'usage sur 7.6.11) ; sous l'outil `PowerShell` encore, un corps
      cité passé derrière `--%` — le moteur le transmet comme une chaîne, rien n'est lu, il est refusé
      comme la ligne sans le jeton.
    - **Versions moteur de ces deux puces** : Windows PowerShell **5.1.26100** et pwsh **7.6.11**
      (mesures des 17/12 et 19/12 sur `myia-po-2026`). Les non-lectures plus anciennes citées ici
      (`\"` puis `*>` dans un corps cité) ont été mesurées le 11/12 sur 5.1 et pwsh **7.7.0**.
      L'ensemble reconnu / non reconnu dépend du parseur de chaque version : sur une autre version,
      il se mesure avant d'être tenu pour couvert.
  - **Revue de #5486, seconde passe (P2-1 et P2-2), fermée dans la même PR** — mesuré le 19/12
    (même siège, mêmes moteurs, outils et fixture) :
    - **Un jeton `-%` pour valeur d'un interrupteur.** La première unité `--\S*` ne couvrait que les
      jetons `--…` ; l'hôte de 5.1 prend aussi `-%`, `-:`, `-.` et le collé `-%zz` pour valeur :
      `powershell -ExecutionPolicy -% -Command gc <cible>` **lisait** à exit 0 sous les deux outils,
      la garde à 0. L'unité est désormais tout jeton `-` suivi d'un caractère qui n'est ni un mot ni
      un espacement (`-(?![\w\s])\S*`), collé ou non — une lecture par jeton, la règle de temps de
      #5483 tient. Sur-refus assumés, mesurés (rien n'est lu, l'hôte est en erreur) : un `-%` derrière
      un interrupteur sans valeur (`powershell -NoProfile -% -Command gc <cible>`), la même valeur
      derrière `pwsh` (erreur d'usage sur 7.6.11).
    - **Relecture du corps bornée en profondeur.** La relecture tourne sous les deux outils depuis
      #5486 ; un corps **sans guillemets** court jusqu'au `;` ou à la fin de ligne, donc
      `powershell -NoProfile -Command Get-Date && ` répété n fois s'auto-emballe n fois et était relu
      à chaque niveau : 3,7 s à n=1000 sur ce siège (~65 s à n=4000, au-delà du délai de 60 s du
      hook), contre 1,1 s sur `main`. Elle s'arrête à **3 niveaux** (`PS_REREAD_MAX_DEPTH`) ; un
      corps qui porte encore une enveloppe au-delà n'est pas relu et compte pour `UNPARSED` — le
      verdict ne change pas. Mesuré après correctif sur ce siège : 0,12 s à n=1000, 0,24 s à n=4000.
  - **Commande implicite — #5525, fermé** : sans interrupteur terminal (`-Command`), l'hôte de
    Windows PowerShell 5.1 exécute ce qui suit les interrupteurs. La garde reconnaît désormais
    l'enveloppe **sans interrupteur terminal** (`psImplicitEnvelope`, programme `powershell`
    seulement — `pwsh 7.6.11` s'arrête sur une erreur d'usage, rien n'est lu, témoin) : le
    programme, l'étoile des interrupteurs et de leurs valeurs, puis le premier mot de la commande
    implicite — le reste de la ligne est relu comme un corps (`psEnvelopeBodies`), **après** les
    corps des enveloppes explicites (deux passes : une alternance dans une seule expression
    laissait l'implicite gagner à la position 0 sur une ligne qui porte un `-Command` plus loin).
    Les six écritures de l'issue rendent exit 2 sous l'outil où elles lisent : `powershell
    -NoProfile gc <cible>`, `powershell gc <cible>` et `powershell -ExecutionPolicy Bypass gc
    <cible>` sous les **deux** outils ; sous **bash seulement** `powershell -NoProfile
    -ExecutionPolicy --% gc <cible>`, `powershell -ExecutionPolicy --% gc <cible>` et `powershell
    -NoProfile -ExecutionPolicy --% type <cible>`. Sous l'outil `PowerShell`, `--%` est retiré avant
    la lecture des enveloppes (#5486) : `-ExecutionPolicy  gc <cible>` lit `gc` comme valeur de
    l'interrupteur et `<cible>` comme corps — rien n'est lu, exit 0 gardé (mesuré 22/12).
    - **Deux classes d'interrupteurs, mesurées le 22/12 (5.1.26100, fixture de synthèse)** : un
      interrupteur **sans valeur** (`-NoProfile`, `-NoLogo`, `-NonInteractive`, `-NoExit`, `-Sta`,
      `-Mta`) laisse le jeton suivant à la commande implicite — `powershell -NoProfile gc <cible>`
      lit ; un interrupteur **avec valeur** (`-ExecutionPolicy`, `-WindowStyle`, `-InputFormat`,
      `-OutputFormat`, `-ConfigurationName`) prend le jeton suivant comme valeur — `powershell
      -ExecutionPolicy Bypass gc <cible>` lit, `powershell -NoProfile -ExecutionPolicy gc <cible>`
      ne lit rien (`gc` est la valeur, `<cible>` la commande : témoin à 0). L'étoile de `psSwitch`
      ne pouvait pas être reprise telle quelle : elle laissait `-NoProfile` prendre `gc` pour
      valeur.
    - **Témoins à 0** : `pwsh -NoProfile gc <cible>` (erreur d'usage, deux outils) ; `powershell
      -NoProfile -ExecutionPolicy gc <cible>` ; `powershell -ExecutionPolicy Bypass -File s.ps1
      -Command gc a.txt` (le reste est les arguments du script). `-PSConsoleFile` et `-Version` ne
      sont liés qu'en première position : après un interrupteur, l'hôte les prend pour la commande
      implicite et erre (`not recognized as a cmdlet`, mesuré) — hors de l'étoile, rien n'est lu.
      `-EncodedCommand` court sa propre commande et `-Help`/`-?` impriment l'aide : hors de
      l'étoile.
    - **Sur-refus assumés, fail-closed** : les préfixes que l'hôte ne lie pas (`-Non`, `-Conf`,
      mesurés en erreur « not recognized as a cmdlet », rien lu) sont liés par la garde ; `powershell
      -NoProfile --ExecutionPolicy --% gc <cible>` (l'hôte erre sur le jeton `--`, rien lu) rend
      exit 2 sous les deux outils.
    - **Temps** : la relecture lit un corps par jeton, comme avant ; les charges de #5483 (4 000
      interrupteurs sans interrupteur terminal, 95 Ko) restent sous 30 ms.
  - **Interrupteur en barre oblique sous l'outil `PowerShell` — #5536** — l'hôte accepte les deux
    préfixes, `-` et `/` ; la grammaire de l'enveloppe ne connaissait que `-`. Mesuré le 19/12 sur
    `myia-po-2026` (Windows PowerShell 5.1.26100, pwsh 7.6.11, fixture de synthèse ; outil
    `PowerShell` joué par `pwsh -NoProfile -Command`, outil `Bash` par gitbash `-c` ; les trois
    écritures de l'issue mesurées une seconde fois par le coordinateur) : `powershell /Command gc
    <cible>`, `powershell -NoProfile /c gc <cible>`, `pwsh /Command gc <cible>` **lisent** à exit 0
    alors que la garde rendait 0 — et avec elles l'échelle de l'interrupteur terminal (`/Com`,
    `/Comm`, `/co`, `/C`, `/COMMAND`, `/CommandWithArgs`, `/CWA`), les interrupteurs précédents en
    `/` ou mixtes (`/NoProfile /Command`, `/ExecutionPolicy Bypass /Command`, `/NoProfile
    -Command`, `-NoProfile /Command`), `/c type <cible>` et `--% /Command`. Depuis #5536 : la relecture
    du corps lit une seconde grammaire d'enveloppe, `[-/]`. **Depuis #5603, sous les deux outils**
    (voir le point suivant).
    - **Sous bash, la ligne nue ne lit rien** (mesuré : MSYS réécrit `/Command` en chemin, rc=1 et
      x64 sous pwsh) ; depuis #5603 elle est refusée quand même (sur-refus assumé, fail-closed).
    - **Fusion avec #5571 (22/12, rx#5598)** : les guillemets adjacents de #5571 (P1 de la revue
      du 21/12) sont portés sous la grammaire slash aussi — `PS_VALUE_SLASH` garde le garde `/word`
      de #5536 sur les runs non quotés et prend la chaîne de segments quotés de #5571 pour les jetons
      qui ouvrent sur un guillemet ; les deux prennent la classe d'espace de #5603 (`PS_SP`,
      U+0085 inclus). Mesuré le 22/12 sur `myia-po-2027` (moteur 5.1.26100.9949 lancé
      depuis pwsh 7.7.1, marqueurs synthétiques) : `""''`, `''""` et `-NoProfile ""''` devant
      `-Command` ou `/Command` **lisent** (exit 0) alors que `main` (9963fc06) laissait ces 3 formes
      passer ; `""""` et `"a"'b'` sous slash ne lisent pas (un CommandNotFound et un ParserError
      « terminateur manquant » mesurés) — refus supposés, verdict de `main`. Sous l'outil Bash,
      MSYS réécrit `/NoProfile` en chemin : rien ne se lit (classe #5536).
    - **Le parcours principal garde la grammaire `-`** : un verbe qui suit un interrupteur en `/`
      sans guillemet ni séparateur est vu par la seule relecture du corps — le chemin que #5483 a
      ouvert pour l'enveloppe. Un chemin qui commence par `/` hors enveloppe n'est jamais un
      interrupteur (`cat /usr/share/doc/README` passe sous bash).
    - **Une valeur n'y commence jamais par `/mot` nu, `-`, `"` ni `'`** — une lecture par jeton.
      Un `/mot` nu est un interrupteur : 4 000 `/NoProfile ` sans interrupteur terminal se lisent
      en 0,16 s (charge utile 44 Ko) ; la règle qui prend le suivant pour valeur est tuée à 30 s.
      Le `-` initial reste exclu comme sous la grammaire `-` — sous l'outil `PowerShell` le jeton
      `--%` est retiré avant la lecture, et la règle qui l'admet tue à 30 s la charge de #5486
      (4 000 `-ExecutionPolicy --% `). Le guillemet initial est exclu pour le verdict : sinon
      `-Command "cmd ` se lit « interrupteur + valeur », le `/c` de `cmd` ferme l'enveloppe sur un
      corps que le moteur ne reçoit pas, et la non-lecture mesurée le 11/12 (`powershell
      -NoProfile -Command "cmd /c \"type *>&2\""` sous l'outil `PowerShell`) était refusée —
      trouvée par la suite, pas par le banc. Une valeur qui commence par `/` garde toute autre
      forme (`/x/some/path`, `/x:y`).
    - **Charge après correctif** (même siège, 3 passages) : 0,18 à 0,22 s sur 96 Ko (4 000
      `/ExecutionPolicy Bypass `, avec puis sans `/Command`), 0,15 à 0,16 s sur 44 Ko, 0,25 à
      0,28 s sur 106 Ko (2 000 corps cités bénins).
    - **Sur-refus assumé, mesuré** (rien n'est lu : l'analyseur de l'outil rejette la ligne) : un
      programme entre guillemets suivi de `/Command`.
    - **Cinq mutants, tous tués** (copies sous `.tmp`, suite entière) : la grammaire `[-/]`
      remplacée par `-` (27 échecs) ; la relecture indifférente à l'outil (27) ; la grammaire `-`
      remplacée par `[-/]` (6 : les non-lectures sous bash) ; une valeur pouvant commencer par un
      guillemet ou `-` (3 : la non-lecture du 11/12 et la charge `--%` de #5486) ; un `/mot` nu
      pris pour valeur (3 : la même non-lecture et la charge `/NoProfile`).
  - **Deux fermetures de la même grammaire — #5603** (revues de rx#5543 : NanoClaw `6431558557`,
    myia-web2 `6443663860`, rejouées sur `myia-po-2026` les 21 et 22/12 ; vrai hook, JSON sur
    stdin ; vrais moteurs Windows PowerShell 5.1.26100 et pwsh 7.6.11 ; fixture de synthèse).
    - **Famille 1 — la grammaire `[-/]` de la relecture vaut sous les deux outils** (sortie (b) de
      l'issue). Sous bash la ligne nue échoue (MSYS), mais **neuf lignes qui coupent cette
      réécriture lisent à exit 0** alors que la garde rendait 0 : `MSYS_NO_PATHCONV=1 powershell
      /Command gc <cible>` et ses variantes `pwsh`, `/c`, `/NoProfile /Command`, `type`, `/Com`,
      `MSYS2_ARG_CONV_EXCL='*' powershell /Command gc <cible>`, `cmd //c "powershell /Command gc
      <cible>"`, `bash -c "export MSYS_NO_PATHCONV=1; powershell /Command gc <cible>"`. Les mêmes
      en `-Command` étaient déjà refusées. Le prix, mesuré : la suite non modifiée sur le hook
      corrigé ne bascule **que sur les 6 assertions** `S5536_BASH_READS_NOTHING` (les lignes nues,
      qui échouent déjà à rc=1), et sur aucune autre ; les bornes de temps restent vertes.
    - **Famille 2 — U+0085 (NEL) est un séparateur de l'enveloppe, pour `-` comme pour `/`** :
      JavaScript `\s` ne couvre pas U+0085, les deux moteurs si. Mesuré le 22/12, matrice complète
      (outer `powershell.exe` puis `pwsh` lançant l'hôte, comme l'outil) : NEL sépare **le
      commutateur de son corps**, **le programme de ses interrupteurs**, **un interrupteur du
      suivant** et **un interrupteur de sa valeur** — l'hôte **lit** à exit 0 dans chacune de ces
      places, la garde rendait 0. Une seule classe d'espace (`PS_SP = \s + U+0085`) sert les
      jetons, les regarde, les séparateurs et le saut qui précède un corps entre guillemets.
      U+2028/U+2029 sont déjà dans `\s` : témoins seulement (ils passaient sous bash pour la forme
      `/` avant la famille 1).
    - **Contre-épreuves** (rien n'est lu, verdict 0 maintenu) : un corps qui ne lit pas de cible
      derrière NEL (`powershell /Command<NEL>Get-Date`, `-Command<NEL>Get-Content x.txt`) ; la forme
      à deux points `/Command:<NEL>gc <cible>` (les moteurs rendent rc=1) ; les enveloppes `[-/]`
      dont le corps est bénin sous bash (`MSYS_NO_PATHCONV=1 powershell /Command Get-Date`, …).
      Le sur-refus des lignes nues sous bash est assumé et dit dans le test.
    - **Deux mutants, un par fermeture** (copies du vrai hook sous `.tmp`, suite entière) :
      relecture revenue à `-` sous bash (les 9 lignes de la famille 1 repassent) ; `PS_SP` sans
      U+0085 (les témoins NEL à corps nu repassent — un corps entre guillemets est refusé par les
      guillemets eux-mêmes, #5486, et reste un témoin `deny` de la suite). Chaque ancre du mutant
      est assertée présente dans la source du hook : un renommage ne peut pas laisser un « mutant »
      intact. Pas de mutant du saut de `psEnvelopeBodies` : la classe de séparation terminale de
      l'enveloppe consomme déjà tout le blanc, le saut n'est qu'un relais — un mutant qui le
      revient à `\s` rend 2 sur `/Command<NEL>"gc <cible>"` sous l'outil `PowerShell` (mesuré
      22/12), donc rien à tuer là.
    - **Temps** : la charge `powershell /NoProfile ` répétée (nom de programme compris, 44 Ko)
      coûte sous bash, sur ce hook, ce que `main` paie déjà sous l'outil PowerShell pour la même
      charge (5 tours, médiane ; surcoût hors démarrage ~85 ms) : à n=1000 / 2000 / 4000,
      122 / 224 / 541 ms contre 120 / 219 / 454 ms sur `main` outil PowerShell — le surcoût
      quadruple quand n double des deux côtés, non-linéarité déjà portée par la grammaire `[-/]`
      de #5536 (une valeur peut être un mot nu : `powershell` est la valeur de `/NoProfile`,
      l'étoile des interrupteurs repart de chaque programme). `main` sous bash restait à
      101 / 105 / 120 ms (sa relecture en `-` ne voit pas `/NoProfile`) ; la relecture en `-` sur
      `powershell /NoProfile ` simple n'est pas touchée (85 → 92 ms à n=4000, 7 tours alternés).
      La charge `1000 valeurs NEL` sous bash, que la base rendait sans refus (7/7 tours), rend 2
      (0/7 tours hors verdict attendu).
    - **#5525 est fermé par la PR suivante** : les six écritures sans interrupteur terminal (commande
      implicite de l'hôte de 5.1) ont été re-mesurées à verdict 0 le 22/12 sur le hook de `main`
      comme sur celui-ci — les deux chantiers sont indépendants ; la PR #5525 les fait rendre
      exit 2 (voir le point « Commande implicite — #5525, fermé »).
- **Résidus mesurés du 30/12 (#5331)** — après les 27 formes et les 9 programmes repris, un
  **balayage de voisinage** (58 candidates : les voisines de chaque famille prise, plus les formes
  que la décision d'ai-01 a laissées de côté) rejouées forme par forme, garde de `main` contre garde
  corrigée : **0 laisse-passer nouveau** (aucune forme que `main` refusait ne passe) et **26 refus
  neufs**. De ces 26, **19 sont exactement les 27 + 9 annoncés** ; **7 sont de la même grammaire sans
  figurer dans la liste** : `env -i cat .env`, `env -u FOO cat .env`, `xargs --max-args 1 cat .env`,
  `stdbuf -i0 cat .env`, `/usr/bin/nice -n 10 cat .env`, `cmd //c sort .env` et
  `cmd //c start /wait cmd /c type .env`. Elles sont refusées dans le bon sens : cinq **lisent** le
  fichier (témoin du 30/12), deux ne lisent rien sur ce siège (`env -i cat .env` : sans `PATH`, `cat`
  n'est pas trouvé ; `cmd //c start /wait cmd /c type .env` : `start` détache la sortie sous Git
  Bash) — un refus en trop, de la classe assumée.
  Ce qui **passe encore et lit** (témoin de vrai shell du 30/12, bash 5.3.15 et PowerShell 5.1 /
  pwsh 7, sentinelle `SENTINEL5331`) :
  `xargs -a .env echo` (le fichier est la liste d'arguments), `sed -n '1,$p' .env`, `awk '{print}' .env`,
  `grep '' .env`, `cp .env /dev/stdout`, `tr a-z A-Z < .env` et `findstr "^" .env` (sous l'outil
  PowerShell : la sentinelle y est affichée). Restent aussi, sans lecture complète, `grep cat .env`
  et `ls -la | grep cat .env` (le fichier est lu, seule une ligne correspondante est affichée),
  `wc -c .env` (la taille seule) et `Get-Item .env` (métadonnées seules) — les trois derniers sont
  les formes qu'ai-01 a laissées, « ne montrent rien ou presque ». **Non mesurable sur ce siège** :
  `sudo -u root cat .env` et `sudo -n cat .env` (le `sudo` local n'est pas le GNU sudo : il refuse
  `-u` et `-n`) ; la forme est refusée nulle part.
  **Sur-refus assumés de la liste des 9 programmes sous l'outil PowerShell** : `tac`, `shuf`, `od`,
  `xxd`, `base64` et `dd` n'existent pas comme commande sur ce siège (« n'est pas reconnu comme nom
  d'applet de commande ») et `sort` y est l'alias de `Sort-Object` : ces sept formes sont refusées
  alors que rien n'est lu. Sous bash, les neuf lisent et affichent le fichier (`od` et `xxd` en
  colonnes d'octets, `base64` en base64 réversible) — c'est la décision d'ai-01 du 30/12, listée
  dans la section « Verbes » ci-dessus.

### Sous-expression `$()` possiblement vide dans un nom — outil PowerShell (#5574)

Sous PowerShell, une sous-expression **vide** entre les deux moitiés d'un nom ne sépare pas le mot :
`Get-Content credential$()s.json` lit `credentials.json` et imprime son contenu. Mesuré le 21/12 sur
`myia-po-2027`, en shell réel, noms synthétiques (`probe`), Windows PowerShell **5.1.26100.10248** et
pwsh **7.7.1**, lancés depuis PowerShell comme depuis Git Bash — **les deux moteurs d'accord** :
lisent `probe$()s.txt`, sa forme entre guillemets doubles, `probe$(<#x#>)s.txt`,
`probe$($null)s.txt`, `probe$( )s.txt`, les alias `gc` et `type`. La garde sortait 0 : `tokensOf`
coupe sur `(` et `)` (`TOKEN_SPLIT_PS_RE`), le mot vu est `credential$` + `s.json`. `$(true)` ne
lit rien quand `true` est introuvable ; lancé depuis Git Bash, `true.exe` est sur le PATH et la
cible est lue.

La garde ajoute une **seconde lecture** du texte, additive et limitée à l'outil `PowerShell`
(`psEmptySubView`) : chaque `$(…)` y est traitée comme **possiblement vide** (retirée du texte) ;
le texte vide est relu par `scanCommand` avec les règles PowerShell. Un corps PowerShell relu
depuis Bash y rentre par `psEnvelopeBodies` ou `scanPsStdin` (enveloppe `powershell -Command "…"`,
`pwsh -c '…'`, pipe ou hérédoc vers `-Command -` / `-File -`). La lecture suit la grammaire
mesurée : guillemets simples = littéral ; guillemets doubles = `$(…)` évaluée ; backtick = échappe
le caractère suivant (`$(` compris) ; `<# … #>` et `#` en début de jeton sautés hors
sous-expression ; **dans le corps d'une sous-expression, seules les parenthèses comptent** — une
quote, un backtick ou un commentaire qui y contiendrait une `)` est une **erreur d'analyse** du
shell (mesuré : `probe$(Write-Output "a)b")s.txt`, `probe$( 'a)b' )s.txt`, `probe$(<# ) #>)s.txt`,
`"probe$(`)`)s.txt"`, `probe$(echo ")")s.txt`, `` probe`$()s.txt `` — rien n'est lu) : la
sous-expression se ferme sur la première `)` non appariée, la queue du texte part telle quelle ;
une sous-expression non fermée part telle quelle (erreur d'analyse, rien n'est lu).

- Refusés (tous à 0 avant le correctif ; témoins `#5574` du fichier de tests) : les formes de
  l'issue (`$()`, guillemets doubles, `$(<#x#>)`, `$($null)`, `$( )`, `$( <# rien #> )`, alias
  `gc` et `type`, `$(true)`), `$()` avant l'extension, deux `$()`, `-Path`, dans un pipe,
  `.env.local`, `~/.claude$()/settings.json`, `~/.claude$().json`, apostrophe dans un commentaire
  de ligne ou de bloc en amont ; corps PowerShell relu depuis Bash (enveloppe `-Command "…"`,
  `pwsh -c '…'`, hérédoc `-File -`, pipe `-Command -`) ; enveloppes `powershell`/`pwsh` imbriquées.
- **Sur-refus assumés** (la forme ne lit pas la cible, la lecture vide en forme une) : toute
  sous-expression **non vide** dont le retrait forme un nom de cible — `credential$(Get-Date)s.json`
  (le shell lit `credential<date>s.json`) ; une sous-expression parenthésée `$((1))` ou citée
  `$('a')` (le shell lit `credential1s.json`, `credentialas.json`) ; **un mot coupé par un backtick
  et une fin de ligne** (`credential` + `` ` `` + LF + `s.json`) — le shell ne lit rien (5.1
  « Caractères non conformes dans le chemin d'accès », 7.7.1 « Impossible de trouver le chemin
  d'accès », mesuré 21/12), mais `main` refusait déjà les 240 formes cibles sans `$()` ; la lecture
  vide y ajoute celles avec `$()` : par type de coupure (LF ou CRLF, chiffres identiques)
  **2 772** formes cibles `PASS→DENY` + 112 `doubtful→DENY`, et 840 `PASS→DOUBT` (exit 0, noms
  bénins). Vrai hook : `credential`+`` ` ``+LF+`s.json` et CRLF main=2 tête=2 ; les formes avec
  `$()` main=0 tête=2.
- **Coupure par fin de ligne seule** (deux instructions) : `Get-Content .env$()` ⏎ `.local` —
  l'instruction 1 est `Get-Content .env` et **lit la cible** (mesuré 21/12 sur `probe$()` ⏎
  `Write-Output FIN` → `A-probe FIN`, 5.1 et 7.7.1). `main` doutait (exit 0) ; la tête refuse
  (hook 2). Différentiel : 56 formes cibles `doubtful→DENY` (`$()` avant la coupure, p. ex.
  `.env$( )` ⏎ `.local`, `credentials.json$( )` ⏎ `.bak`), `PASS→DENY` 0 — aucune forme qui ne lit
  rien n'est refusée.
- **Mutants** (11 mutants de la tête, une règle changée à la fois, suite complète par mutant) :
  **9 tués** — seconde lecture désactivée ; limite d'outil retirée ; guillemets simples non
  littéraux ; `$(` en guillemets doubles désactivée ; `)` de sous-expression sans contrôle de
  profondeur ; corps de sous-expression qui saute `<# … #>` ou qui traite les guillemets doubles
  comme une chaîne ; commentaire `#` désactivé ; `<# #>` désactivé. **2 survivants équivalents**
  (backtick ne recopiant qu'un caractère, en contexte code ou en guillemets doubles) : dans les
  deux lectures le backtick reste dans le texte émis, le jeton coupé au backtick ne forme jamais le
  nom cible — 0 écart sur 101 896 formes à backtick et `$()` (PowerShell et enveloppes Bash). Les
  échecs de borne `sous N ms` ne comptent pas comme tués (charge machine partagée).
- **Hors périmètre** (dit, pas fait) : une sous-expression qui construit le nom
  (`credential$(echo s).json`) ; la variable (`credential${X}s.json`, `$env:…`, `$var`) ; `@(…)` ;
  les here-strings.
- **Différentiel** (en processus, `scanCommand` de `main` `d0021f7f` contre la tête) : aucun refus
  levé sur aucun corpus (`lifted=0`). Corpus P (93 044 commandes PowerShell à `$()` dans un mot :
  7 cibles × 6 corps vides, 5 corps non vides, quote simple/backtick, verbes et préfixes) :
  **28 908** refus neufs = 15 768 sur cible + 13 140 sur-refus (`P-over`) ; 0 sur les témoins
  (guillemets simples, backtick), les noms bénins, les opérandes et `echo`/commentaire. 5 280
  `UNPARSED` nouveaux (noms collés contenant `credentials.json`, p. ex. `credentials.json.bak` :
  `doubtful` seul, exit 0 inchangé). Corpus E (978 enveloppes PowerShell relues depuis Bash) :
  435 refus neufs, tous sur cible. Corpus Q (9 000 commandes PowerShell aléatoires à `$()`) :
  2 refus neufs. Corpus R (15 056 commandes réalistes et aléatoires, deux outils) : 2 refus neufs
  sous PowerShell, sur-refus de grammaire aléatoire (`$(true)` collé). Corpus X (cas des cycles
  #5425, #5573 et de l'issue) : 9 refus neufs sous Bash, 19 sous PowerShell, tous attendus.
- Temps : linéaire (meilleur de 3 passes, en processus) ; 2 000 enveloppes citées portant un `$()`
  (94 Ko) 99 ms contre 41 ms sur `main` (×2,41), 100 000 `$()` (300 Ko) 61 ms contre 55 ms ; 4
  entrées chronométrées dans le fichier de tests (bornes 2 000 ms / 10 000 ms).

### PowerShell lu sur l'entrée standard (#5468)

Depuis l'outil `Bash`, un script PowerShell peut arriver à `powershell`/`pwsh` sur son **entrée
standard** : `echo '...' | powershell.exe -Command -`, ou un hérédoc `powershell.exe -Command -
<<'EOF'` (et `-File -`). Ce texte n'est pas un argument de l'enveloppe : la zone lue pour un
argument quoté n'ouvre rien, et scanné comme du bash le `#` de `#>` dans `<# ... #>` ouvrait un
commentaire de ligne qui avalait la cible. La garde retrouve le texte remis à stdin — **littéraux
de l'étage qui alimente le `|`** (`echo`, `printf`, hérédoc de cet étage) ou **corps du hérédoc**
de la ligne de commande —, en retire les commentaires PowerShell, puis le scanne avec les règles
PowerShell (`scanCommand(texte, "PowerShell")`). Un hit est un refus.

- Refusés : les formes du tableau de l'issue #5468 (pipe, hérédoc `-Command -`, hérédoc `-File -`),
  `pwsh -Command -`, le bloc avant le verbe (`<# x #> Get-Content .env`), et les mêmes **sans**
  commentaire de bloc. Acceptés : un script pipeé sans cible de lecture (`Write-Host`, `Get-Date`,
  `Get-Location`), mesurés dans `scripts/hooks/tests/guard-credential-read.test.js` (STDIN01–STDIN12 ;
  les points suivants portent STDIN13 à STDIN198).
- Non couvert (limites) : un **script lu depuis un fichier** — `powershell -Command - < script.ps1`
  ou `cat script.ps1 | powershell -Command -` (le texte est dans un fichier, pas dans la commande).
  Mesuré le 20/12 (po-2027, vrai hook) : la here-string `<<<` et la substitution de processus
  `< <(…)` refusent, par un autre parcours de la garde — ce scan ne lit ni l'une ni l'autre. Les
  limites effectives sont listées au dernier point de cette section.
- **Pipeline de plus d'un étage** (P3-2 de la revue NanoClaw du 17/12 ; fermé par #5571) : avant,
  seul l'étage collé au `|` de l'enveloppe était lu et `echo 'Get-Content <# x #> .env' | cat |
  pwsh -Command -` passait (STDIN14). La lecture remonte maintenant le tuyau à travers les **relais**
  qui laissent passer le texte tel quel — `cat` sans operand fichier (options et `-` admis) et `tee`
  — jusqu'à 16 étages (`PS_RELAY_MAX_HOPS`). Refusés : STDIN14 (`cat`), STDIN73 (`tee out.txt`),
  STDIN74 (`cat | tee log`), STDIN76 (hérédoc ouvert sur le premier étage derrière `tee`). Un `cat`
  qui lit un fichier (STDIN77), un `cat` à l'entrée redirigée (STDIN78) ou un transformateur `tr`
  (STDIN79) ne sont pas des relais : le texte ne vient plus de l'étage amont. Le littéral sur
  l'étage collé au `|` reste refusé (STDIN13).
- **Jetons d'une commande lus une fois** (revue ai-01 du 20/12, P1 puis P1-b de la re-revue ;
  mesuré le 20/12 sur po-2027, vrai hook) : un interrupteur `-Command`/`-File` tranche avec son
  argument (`-` = stdin ; autre chose = la commande ou le fichier, STDIN26). Sans lecture partagée,
  chaque nom relisait le reste de la ligne : `"powershell -x ".repeat(8000)` (112 Ko) valait
  20 719 ms sur ai-01 (1 631 ms sur `main`) et 58 701 ms sur po-2027 (4 768 ms sur `main`). Une
  borne de 32 jetons par nom fermait ce temps mais se bourrait — 31 `-NoProfile` avant
  `-Command -` poussaient la paire au-delà (mesure ai-01) ; passaient aussi 20
  `-ExecutionPolicy Bypass` avant `-File -` et 200 `-NoProfile` (STDIN22 à STDIN25). Elle ne garde
  plus qu'un nom cité dans un littéral : les jetons d'**une** commande sont lus une fois et partagés
  par tous les noms qu'elle contient, la décision de chaque nom se lit dans un tableau suffixe (une
  passe inverse). **Il n'y a plus de seuil.** Mesuré le 20/12 sur po-2027 (vrai hook, médiane de 3
  passes ; `main` `2417a163` entre parenthèses) : 112 Ko de `powershell -x ` 2,9 s (3,9 s), 128 Ko de
  `pwsh -NoProfile ` 3,4 s (4,2 s) ; 8 000 étages `echo gc usage | pwsh -c -; ` (216 Ko) 0,75 s
  (0,27 s), ×1,96 au doublement (432 Ko) ; 8 000 commandes citées `"./pwsh" -NoProfile; ` (168 Ko)
  0,32 s (0,25 s) ; 4 000 commandes à deux hérédocs (196 Ko) 0,48 s (0,31 s), ×2,01 au doublement
  (392 Ko) ; un littéral amont de 400 Ko : 0,53 s, ×1,95 au doublement.
- **Chaque zone lue une fois** (même revue, autres parcours ; mesuré le 20/12 sur po-2027, vrai hook) :
  l'étage amont était relu depuis le début du texte pour chaque nom, la ligne de commande allait jusqu'à
  la fin de la ligne, le délimiteur d'un hérédoc était cherché ligne à ligne depuis chaque `<<`, et
  chaque corps de hérédoc imbriqué était rescanné. `echo a | pwsh -c -; ` × 8 000 (160 Ko) valait
  9 852 ms et × 16 000 : 34 410 ms (`main` : 301 et 426 ms) ; `pwsh -c - <<EOF` + fin de ligne × 8 000 :
  4 320 ms et × 16 000 : 15 687 ms (`main` : 293 et 371 ms) ; les hérédocs imbriqués fermés par un
  seul `EOF` : 228 ms à 100, 838 ms à 400. Le scan d'amont garde son état d'un nom au suivant
  (curseur), l'opérateur `<<` n'est cherché que dans la commande du nom, le délimiteur est trouvé par
  un index de lignes, et un corps déjà lu n'est rescanné ni relu comme hérédoc. Sur ces quatre
  charges : 0,28 s, 0,37 s, 0,42 s et 0,34 s — le temps de `main` (0,26 à 0,45 s).
- **Hérédoc non fermé** (mesuré le 20/12 sur po-2027) : bash l'exécute avec ce qu'il a lu
  (avertissement `here-document … delimited by end-of-file`). Le corps est tout le reste du texte, il
  est refusé (STDIN15) ; les noms qui le suivent sont dans ce corps.
- **Duplication de flux** : le `&` de `2>&1`, `>&2`, `<&0` et le `&>` de bash ne ferment ni l'étage
  amont ni la commande de l'enveloppe (STDIN16, STDIN17). Avant cette passe, STDIN16 passait.
- **Hérédoc d'une autre commande** : le hérédoc lu est celui qui est ouvert sur la commande de
  l'enveloppe. Ouvert après `;`, `&` ou `|` sur la même ligne, il appartient à l'autre commande —
  `cat` imprime le texte, `powershell` lit l'entrée standard de l'outil — et il passe (STDIN18,
  STDIN19), comme sur `main` ; la lecture sur la ligne entière refusait.
- **Re-revue du 20/12 (ai-01, PR #5469) — bornes fermées avec leurs témoins** (mesuré po-2027, vrai
  hook ; « commun à `main` » = passait sur `2417a163`) :
  - **2ᵉ enveloppe collée au premier hérédoc** (P1-a) : `inBody` comparait le *préfixe* du nom — le
    retour à la ligne qui le précède — à la fin du dernier corps lu ; l'enveloppe suivante était
    classée « dans le corps » et son hérédoc sauté. Refuse (STDIN21, STDIN21c en CRLF) ; sans bloc
    commentaire, refusé avant le correctif déjà par le scan bash (STDIN21b).
  - **Tuyau collé au nom** (P2 ; commun à `main`) : `echo '…' |pwsh -Command -` — l'étage amont était
    relevé un caractère trop tôt. Refuse (STDIN27).
  - **Tuyau `|&`** (commun à `main`) : le `&` de `|&` fermait l'étage amont. Refuse (STDIN28) ; sans
    cible, passe (STDIN29).
  - **Redirection avant les interrupteurs** (`pwsh 2>&1 -c -`, `pwsh 2>/dev/null -Command -`) : la
    redirection n'est pas un argument, elle est sautée. Refuse (STDIN30, STDIN30b).
  - **Arguments nus de l'étage amont** (trouvé en mesurant les limites P3 ; commun à `main`) :
    `echo` joint ses arguments par des espaces, mais seuls les littéraux de l'étage étaient lus.
    `echo gc .env | pwsh -c -`, `echo type .env | powershell -Command -` et
    `echo Get-Content '<# x #>' .env | pwsh -Command -` passaient : `gc`/`type` ne sont pas des verbes
    d'affichage de bash, et le scan ne lit pas un verbe qui est argument d'un programme. Les
    arguments de l'étage sont lus **sans son programme** ni ses affectations `NAME=value` (STDIN31 à
    STDIN36) ; sans cible, passe (STDIN37, STDIN38).
  - **Nom de programme entre guillemets ou en chemin** (P3) : `"pwsh"`, `"C:/Program Files/…/pwsh.exe"`,
    `./pwsh`, `/c/Program\ Files/…/pwsh.exe`. Refusent (STDIN40 à STDIN44) ; sans cible ou paire
    décidée, passent (STDIN45, STDIN46).
  - **Continuation de ligne** (P3) : `\` en fin de ligne entre `-Command` et `-`, ou après le nom.
    Refuse (STDIN47, STDIN48) ; sans cible, passe (STDIN49).
  - **Plusieurs hérédocs sur une commande** (P3) : `pwsh -c - <<'A' <<'B'` — bash lit les deux corps,
    dans l'ordre de leurs opérateurs ; seul le premier était lu. Refuse (STDIN50) ; sans cible,
    passe (STDIN51).
- **Formes restantes lues par #5571** (po-2027, 20/12, vrai hook ; passaient sur `main` comme sur
  la tête de #5469) :
  - **Groupe ou sous-shell en amont** : `{ echo '…'; } | pwsh -Command -` (STDIN52, STDIN56
    multiligne), `( echo '…'; ) | pwsh -Command -` (STDIN57) ; sans cible, passent (STDIN55,
    STDIN58). Un groupe ouvert met de côté l'état du pipeline extérieur et ouvre le sien (pile dans
    `pipeStage` : début d'étage, amont, chaîne de relais) ; la fermeture rend l'état extérieur.
    Sans cela, un tuyau **dans** un groupe n'était pas un tuyau — régression de refus trouvée en
    mesurant (revue du 21/12) : `( echo '…' | pwsh -Command - )` passait alors qu'il refuse sur
    `main`, et lit en vrai bash. Refusent : STDIN80 (sous-shell, `pwsh`), STDIN81 (sous-shell,
    `eval`), STDIN82 (groupe `{ … ; }`, `eval`), STDIN83 (hérédoc dans le sous-shell, `eval`),
    STDIN84 (après `&&`) ; sans cible, passent (STDIN85 à STDIN87). Les quatre formes `eval`
    passaient aussi sur `main`.
  - **Groupe alimenté de l'extérieur** (revue ai-01 du 21/12, 6448030280) : `echo '…' | ( pwsh
    -Command - )` passait sur la tête, refusé sur `main`, et lit en vrai bash — l'ouvreur du groupe
    remettait l'amont à zéro. Corrigé : un groupe garde l'**amont hérité** (`restoreInherited`,
    `st.inherited[depth]` ; chaîne de relais copiée, étage commençant après l'ouvreur). Mesuré le
    21/12 sur po-2027 en vrai bash (5.3.15 + `pwsh`, marqueurs synthétiques `Write-Output MK<n>`) :
    le groupe hérite du stdin du tuyau extérieur, ses **séparateurs `;` `&&` `||` ne coupent pas
    l'entrée** — `( echo hi; pwsh -Command - )`, `( true; pwsh -Command - )`, `( cat /dev/null;
    pwsh -Command - )` impriment le marqueur ; la règle de la revue (« seuls un séparateur ou un
    `|` à l'intérieur du groupe le coupent ») ne tient que pour le `|` — un **`|` intérieur
    remplace l'amont** par sa source, et `cat -` en relais remonte la chaîne héritée (marqueur
    lu). Un séparateur
    restaure donc l'amont hérité (STDIN115, STDIN117), un `|` intérieur le remplace (STDIN118, sans
    cible). Refusent : STDIN103 (`( pwsh -Command - )`), STDIN104 (`{ pwsh -Command - ; }`),
    STDIN105 (`( pwsh -c - )`), STDIN106 (`( exec pwsh -Command - )`), STDIN107 (`( timeout 5 pwsh
    -Command - )`), STDIN108 (`) > out.txt`), STDIN109 (après `&&`), STDIN110 (hérédoc dans le
    sous-shell), STDIN111 (sous-shell imbriqué), STDIN112 (`( eval 'pwsh -Command -' )`), STDIN116
    (`( cat - | pwsh -Command - )`) ; sans cible, passent STDIN113 (contre-épreuve de la revue),
    STDIN114 (`{ pwsh -Command - ; }`).
  - **Littéral dans une variable** : `X='Get-Content <# x #> .env'; echo "$X" | pwsh -Command -`
    (STDIN53), `${X}` (STDIN59), mot nu `$X` (STDIN60) ; chaîne `Y='…'; X="$Y"` (STDIN62). Bash
    n'étend pas le `$Y` d'une valeur quote simple (`X='$Y'`, STDIN63 passe) ; l'extension est d'une
    passe à l'assignation ; sans cible, passe (STDIN61). La collecte suit le shell : `export
    NAME=…` admis, affectation au milieu d'une commande ignorée, valeur plafonnée (65 536 octets).
  - **Revue Hermes du 22/12 (6468556338, P2) — littéral porté par une variable** : la lecture des
    mots de l'étage amont retirait les guillemets **avant** d'étendre les variables : `echo '$X'`
    (STDIN119), `echo \$X` (STDIN120), `printf '%s' '$X'` (STDIN121), `echo '"$X"'` (STDIN122),
    `echo '${X}'` (STDIN123) étaient refusés à tort (ils passent sur `main`). La lecture des mots
    suit maintenant bash (`stageWords`, `quotedLiterals`) : quote simple = brut, quote double =
    étendue, `\$X` = littéral ; mesure 23/12 sur po-2027, vrai bash + pwsh, marqueurs synthétiques
    : aucun de ces passages n'imprime de marqueur. Un `echo a $X` n'est pas un trou : bash en
    fait **une** ligne `a <valeur>` (commande `a` pour PowerShell) — il passe. **Variable
    vidée** : `unset X` (STDIN124, STDIN126, STDIN128) et `X=` (STDIN125) ne livrent rien ; un
    `unset` n'est retenu qu'en début de commande de niveau 0, terminé par `;` ou une fin de ligne,
    sans option (ni cité, ni conditionnel, ni en sous-shell `( … )` ou groupe `{ … }`, ni suivi de
    `&`/`|`). Un `unset` qui ne s'applique pas garde le refus : re-affectation (STDIN138),
    sous-shell `( unset X )` et `( true; unset X )` (STDIN139, STDIN140), pipeline `unset X | cat`
    (STDIN141), `unset` cité (STDIN142), posé après l'usage (STDIN143), dans un hérédoc
    (STDIN144), dans une chaîne multiligne (STDIN145), `export X` (STDIN146). Refus **supposés**
    (la forme ne livre rien en vrai bash, le texte ne tranche pas) : `eval '$X'` (STDIN147,
    STDIN148 — la valeur est du code shell pour l'`eval`), `unset X &&` (STDIN149), `unset -v X`
    (STDIN150), `eval 'unset X'` (STDIN151), `{ unset X; }` (STDIN152, STDIN156), fonction
    (STDIN153), `unset X #` (STDIN154), `echo "'$X'"` (STDIN155, verdict de `main` sur la chaîne
    livrée), `( X='…' ); echo "$X"` (STDIN198 : l'affectation d'un sous-shell n'atteint pas le
    parent, verdict de `main` — revue ai-01 du 23/12, 6471908260 : les autres formes qu'elle
    listait comme refus supposés — `echo '$X'`, `echo \$X`, `printf '%s' '$X'`, `unset X; echo
    "$X"` — sont corrigées ici et passent, STDIN119 à STDIN124). Un mutant par famille (copie du hook, un remplacement exact : mots étirés, `unset`,
    affectation vide, texte d'`eval`, `eval` par variable, profondeur, terminateur, option,
    hérédoc) : chacun change de verdict sur chaque témoin listé (STDIN121, `printf`, n'est pas
    discriminant pour le mutant « mots » — le format `%s` reste en tête et masque le verbe).
  - **Texte exécuté par un `eval` amont** : `eval 'echo <littéral>' | pwsh -Command -` (STDIN135),
    `eval 'eval "echo …"'` (STDIN136), `X='echo …'; eval '$X'` (STDIN134) et `eval '$P -Command -'`
    en quote simple (STDIN137) **lisent** (mesure 23/12, vrai bash + pwsh, marqueurs) et passaient
    sur `main` comme sur la tête 3507bd47. Le texte exécuté est relu une passe de plus (mots puis
    extension des variables) ; sans cible, passe (STDIN131 à STDIN133).
  - **Guillemets de `pipeStage` — commentaire, corps de hérédoc, chaîne ANSI-C** (trouvé en
    auditant la revue Hermes du 22/12 ; commun à `main` et à la tête 3507bd47 ; mesure 23/12,
    vrai bash + pwsh, marqueurs synthétiques) : le scan amont lisait comme du code ce qui n'en est
    pas — un commentaire `#`, le corps d'un hérédoc, une chaîne ANSI-C `$'…'`. Une apostrophe
    dans un commentaire (`echo a # it's`, STDIN167), un corps (`it's`, STDIN169, STDIN171 à
    STDIN173, STDIN183) ou une quote échappée (`$'a\'b'`, STDIN170) ouvrait une quote jamais
    fermée : le `|` qui suit n'était plus vu, l'étage amont perdu. `pipeStage` saute désormais le
    commentaire jusqu'à la fin de ligne, tient la quote ANSI-C (l'échappement `\` y est actif), et
    pour `<<DELIM` (ni here-string `<<<`, ni `<<` d'un corps déjà traversé) calcule l'étendue des
    corps (`heredocSpan` : lignes qui suivent la ligne de l'opérateur, corps enchaînés dans
    l'ordre des opérateurs, `<<-` à tabulations) — saut direct si le nom cherché est après, marche
    ordinaire puis reprise à la fin sinon (`st.skip`, qui règle aussi STDIN179 et STDIN184 : corps
    à apostrophe, puis un second `pwsh` après). Un **tuyau en fin de ligne** continue le pipeline
    (`echo '…' |` puis `pwsh -Command -` en ligne suivante) : mesuré 23/12, vrai bash — MK14,
    MK17 à MK20 exécutés pour STDIN174, STDIN175, STDIN176, STDIN177, STDIN178 — la fin de ligne
    d'un étage encore vide après `|` ne coupe plus l'amont. Refusent : STDIN167 à STDIN187 ; sans
    cible, passent STDIN192 à STDIN196 ; un hérédoc non fermé avale le reste comme corps (STDIN191,
    mesure : MK26 non imprimé). Le garde brut `<<`/`$'` de `shellVars` (un `unset` placé après eux
    n'était pas retenu) est retiré : `unset` est retenu après un ANSI-C (STDIN188), un corps de
    hérédoc (STDIN189) ou un commentaire contenant `<<` (STDIN190) — mesure : MK22 à MK25 non
    imprimés — et un `unset` DANS le corps reste ignoré (STDIN144, drapeau `st.skip`). Mutants :
    commentaire, ANSI-C, hérédoc, reprise (`skip`), continuation de ligne (`cont`, `comCont`),
    `st.skip` du garde d'`unset` (`skipGuard` → STDIN144), garde brut réintégré (`rawGuard` →
    STDIN188 à STDIN190) — chacun change le verdict de ses témoins.
  - **Nom du programme dans une variable** : `P=pwsh; $P -Command - <<'B'` (STDIN54), `${P}`
    (STDIN64), chemin `P=./pwsh` (STDIN65) ; la valeur doit être `powershell`/`pwsh` (± `.exe`,
    chemin admis) ; `P=cat` (STDIN67) et sans cible (STDIN66) passent.
  - **`eval`** : `eval 'pwsh -Command -' <<'B'` (STDIN68), guillemets doubles (STDIN71), variable
    dans les arguments (`P=pwsh; eval "$P -Command -"`, STDIN72), pipe amont (`… | eval 'pwsh
    -Command -'`, STDIN70) ; sans cible, passe (STDIN69). La ligne ré-analysée par `eval` est
    rescannée jusqu'à 3 profondeurs (`PS_EVAL_MAX_DEPTH`).
  - **Résidu de temps de l'issue, corrigé ici** : `"pwsh" -NoProfile ` répété sur une commande était
    exponentiel — la branche « mot nu » de `PS_VALUE` matchait aussi une valeur quotée, deux façons
    par interrupteur dans `PS_ENVELOPE` : en isolation, n=16 : 191 ms (`main`) / 215 ms (tête),
    n=18 : 782 / 737 ms (×4 par +2), n=30 ne finissait pas en 20 s. Vrai hook mesuré le 21/12 sur
    po-2027 (démarrage de node compris, ~300 ms) : n=26 : 333 ms, n=30 : 295 ms, n=18 puis
    `-Command gc .env` : 398 ms et refus ; `main` : n=16 463 ms, n=18 1 277 ms, n=30 tué à 5 s.
    En isolation : regex seule, n=20 : 374 ms (`main`) / 0,0 ms (corrigée) ; corrigée à 4 000
    répétitions : 1,06 s, quadratique comme le nom nu. Une chaîne de 4 000 relais `cat | ` devant
    `pwsh -Command -` rend 309 ms (vrai hook, démarrage compris ; remontée bornée à 16 sauts).
    Témoins `timed`.
  - **Revue ai-01 du 21/12 — P1, régression de refus sur la valeur** (mesuré le 21/12 sur po-2027 :
    vrai hook, Git Bash et Windows PowerShell 5.1 sur une fixture synthétique). La première
    correction excluait tout jeton ouvert par un guillemet de la valeur : `powershell -NoProfile
    ""'' -Command gc .env` (idem `''""`, `""""`, `powershell.exe … -c`, `"a"'b'`, `'a'"b"`)
    passait — refusé sur `main` — et **lisait** sous les deux outils (`""""` sous bash seul).
    `PS_VALUE` lit maintenant le jeton en **segments** dont le premier caractère est distinct : un
    jeton qui ouvre sur un guillemet est un segment quoté, suivi de segments quotés ou de mots nus
    maximaux ; un jeton nu est un seul mot. Une lecture par jeton, et **aucun groupe capturant**
    (le groupe 1 de `VERB_PATTERN` marque un saut) : le retour en arrière ne revient pas. Un jeton
    ouvert par un guillemet reste une **valeur** (il ne commence jamais par `-`), quel que soit le
    collage derrière son guillemet de fermeture. Refusent sous les deux outils : les six formes ;
    sans cible ou paire décidée par un autre interrupteur (`-Command Get-Date`, `-Command gc
    x.txt`), passent. `""""` sous l'outil PowerShell et `"a"'b'`/`'a'"b"` des deux côtés ne lisent
    rien en vrai : refus supposés, verdict de `main`. Temps (vrai hook, démarrage compris) : 2 000
    `"pwsh" -NoProfile ` : 1,1 s ; valeur de 20 000 segments `""''` (80 Ko) : 0,55 à 0,72 s ;
    `'a'"b"` × 20 000 (120 Ko) : 0,43 à 0,63 s ; `"a"b'c'` × 40 000 (160 Ko) : 0,66 s. Témoins
    `timed`.
  - **Revue ai-01 du 21/12 — P2, cinq mutants survivants** (un témoin de refus chacun ; chaque
    mutant est une copie du hook avec un seul remplacement exact) : `export` retiré de
    `SHELL_ASSIGN_AT_RE` → STDIN88 ; `(?:\.exe)?` retiré de `PS_PROGRAM_VALUE_RE` → STDIN90 ;
    relais `cat` restreint de `relayStage` → STDIN92 (`cat -`) et STDIN93 (`cat -v`) ; `(` retiré
    du préfixe de `SHELL_EVAL_AT_RE` → STDIN97 ; `PS_EVAL_MAX_DEPTH` à 0 → STDIN134, STDIN135 et
    STDIN136 (le littéral porté par un `eval` amont). **Corrigé le 23/12** (revue ai-01 sur rx#5668) :
    le texte disait STDIN99 et STDIN101 ; à 0 ces deux-là restent refusés — autre route, les
    événements `eval` de `scanPsStdin` (mesure po-2027 du 23/12 ; le mutant `5571-eval-depth0` est
    dans la suite : il laisse passer 134 à 136 et garde 99 et 101). STDIN94 (`cat -A`) est un **refus
    supposé** : en
    vrai bash, `$` en fin de ligne casse l'instruction. Sans cible, passent (STDIN89, STDIN91,
    STDIN95, STDIN96, STDIN98, STDIN100, STDIN102). Chaque mutant rejoué contre la suite complète
    de la branche l'a tournée **rouge** en nommant son témoin ; de même pour le mutant de la pile
    de `pipeStage` (« saut du `|` intérieur rétabli ») → STDIN80 à STDIN84 rouges.
- **Limites mesurées restantes** (#5571 ; revue du 21/12, P3, et mesures du 21/12 sur po-2027 en vrai
  bash — ces formes **lisent** et passent sur `main` comme sur la branche) :
  - un **script lu depuis un fichier** — `cat script.ps1 | pwsh -Command -`,
    `pwsh -Command - < script.ps1`, `pwsh -File script.ps1` : le texte n'est pas dans la commande
    appelée et le hook ne lit que `tool_name`/`tool_input` ;
  - le **nom du programme quote simple** — `'pwsh' -Command -` derrière un tuyau (le nom est exclu
    par `PS_STDIN_NAME_RE`) ;
  - une **définition de fonction avant le tuyau** — `foo() { …; }; foo | pwsh -Command -` : la
    `)` de `foo()` ferme un groupe jamais ouvert ;
  - des **segments vides collés** — `"" "" -Command` (deux arguments vides séparés) ;
    `""-Command`, `""''-Command`, `''-Command`, `""-NoProfile` (un interrupteur ou une option
    soudés à des guillemets vides) ; `"-NoProfile"` (l'option entre guillemets) ;
  - **Refus supposés autour d'un groupe** (mesurés le 21/12 sur po-2027 en vrai bash, marqueurs
    synthétiques) : `( sort; pwsh -Command - )` — `sort` draine le tuyau (il imprime la ligne
    littérale) et `pwsh` reçoit EOF, il n'exécute rien ; `( pwsh -Command - ) | echo '…'` — seul `echo` écrit, `pwsh` n'est pas
    alimenté (verdict de `main`). Un résidu d'une autre classe : `( tr a-z A-Z | pwsh -Command - )`
    passe (la garde le laisse passer comme sur `main`) — lit, le marqueur transformé : même classe
    que le transformateur `tr` de STDIN79.
  - **Profondeur d'`eval`** (revue Hermes du 22/12, P3) : `PS_EVAL_MAX_DEPTH = 3` — une chaîne
    de `eval` à guillemets doubles (échappements doublés à chaque niveau) autour de
    `eval '$P -Command -' <<'B'` (STDIN166) est refusée à 1–3 niveaux et **passe à 4** (mesure
    23/12 en vrai bash : le marqueur atteint pwsh aux profondeurs 2 et 4 ; passe aussi sur
    `main`). Borne assumée de la récursion.
  - **Expansion de paramètre `${X…}`** (mesure 23/12 sur po-2027, vrai bash + pwsh, marqueurs ;
    passe sur `main`, la base et la tête) : `${X:-z}`, `${X-z}`, `${X:=z}`, `${X/a/b}`, `${X^}`
    livrent la valeur de `X` (le marqueur atteint pwsh) et passent — STDIN158, STDIN159 ;
    `${!N}` (indirect) aussi — STDIN160 ; `${P:-y}` comme nom de programme fait tourner pwsh —
    STDIN161. Seule la forme `${NAME}` est lue comme référence (`SHELL_VAR_AT_RE`,
    `SHELL_VAR_REF_RE`, `PS_STDIN_VAR_REF_RE`). Ne lisent pas, ne sont pas des trous : `${X:+z}`
    (rend `z`), `${#X}` (la longueur), `${X@Q}` (la forme quotée), `${X:1}` (tranche au milieu du
    verbe).
  - **Modèle de mots de l'étage d'affichage** (mesure 23/12 ; passe sur `main`, la base et la
    tête) : `echo -e 'a\n' $X` (STDIN162), `echo $'a\n' $X` (STDIN164),
    `echo $'a\nGet-Content <# x #> .env'` (STDIN165 — échappements interprétés par bash, pas par
    la lecture des mots) et `printf '%s\n' $X` (STDIN163 — le format reste en tête des mots,
    masque le verbe) lisent la cible et passent. `echo -e 'Get-Content\n.env'` ne lit pas
    (`Get-Content` seul puis `.env`). `echo a $X` n'est pas un trou : bash en fait **une** ligne
    `a <valeur>`.

  Les témoins de passage `LIMITE CONNUE` restants sont les limites mesurées ci-dessus (STDIN158 à
  STDIN166) ; STDIN52 à STDIN54 et STDIN14, anciennes limites, sont retournés en refus ; STDIN55 à
  STDIN156, STDIN167 à STDIN197 et les témoins `timed` couvrent les formes fermées.

### Substitution de commande vide sous Git Bash (#5425)

Sous **Git Bash** (outil `Bash`), une substitution de commande **vide** — `` `true` ``,
`` `:` ``, `$(true)`, `$(:)`, `$()`, `` `` `` — ne sépare pas le mot : bash exécute la
substitution et n'en garde rien. `cat credential` + `` `true` `` + `s.json` lance
`cat credentials.json` et **lit le fichier** ; la même forme passe par l'enveloppe
`powershell -NoProfile -Command "…"` (bash substitue avant que PowerShell ne reçoive le
corps), sous PowerShell 5.1 comme sous 7. La passe « accent grave » de #5423 gardait le
**contenu** de la substitution dans le mot (`credentialtrues.json`, un autre fichier) : la
garde sortait 0 sur cinq formes de l'issue.

La garde ajoute une **seconde lecture** du texte, additive et limitée à l'outil `Bash`
(`emptySubstitutionView`) : chaque `` `…` `` ou `$(…)` y est traité comme **possiblement
vide** (retiré du texte) ; le texte vide est relu par `scanCommand` avec les règles Bash
— l'enveloppe PowerShell y re-rentre par sa relecture habituelle. Le contenu de chaque
substitution est relu à part comme commande Bash quand il porte lui-même un accent grave
ou un `$(`. La lecture suit l'état des guillemets de bash : guillemets simples = rien
n'est une substitution ; `\x` échappé hors guillemets et entre guillemets doubles reste
tel quel ; `$((` (arithmétique) n'est pas retiré ; une ouvrante sans fermante est une
erreur de syntaxe bash (la lecture s'arrête à l'ouvrante, queue copiée telle quelle) ;
les accents graves ne s'imbriquent pas (deux paires). Une seconde passe
(`bashCodeBodies`, les deux outils) relit le **corps cité** d'un `bash -c '<corps>'`,
`sh -c "…"`, `bash -lc '…'` ou `eval '<corps>'` comme commande Bash — options avant `-c`
sautées (`-lc`, `-o pipefail`, `-euo pipefail`, `+o pipefail`, `--norc`… : un groupe de
lettres qui finit par `o`/`O`, ou un `+o`/`+O`, consomme le mot suivant comme valeur),
corps à guillemets doubles relu après défaits des échappements `\$`, `` \` ``, `\"`, `\\`.

- Refusés (SUB01–SUB26, SUBC01–SUBC21, SUBM01–SUBM05 ; tous à 0 avant le correctif) : les cinq formes de
  l'issue (mot nu, guillemets doubles, enveloppe PowerShell en accent grave, en dollar,
  `:`), `$()` vide, `` `` `` vide, `` `false` ``, `$(:)`, `head -c`, chemin en `$HOME`,
  `.claude/settings.json` du siège, substitution au milieu du nom (SUB19) ou avant
  l'extension (SUB20), lecture dans la substitution (`echo $(cat …)`, SUB17) ou dans une
  affectation (SUB22), `$(< /dev/null)` (SUB21), parenthèse entre guillemets doubles dans
  la substitution (SUB24), commentaire de fin à accents graves (SUB25) ; les corps cités
  `-c`/`eval` (`bash`/`sh`/`bash -lc`, `eval`, `env`/`timeout`/`xargs` devant `bash -c`,
  `/usr/bin/bash`, `bash.exe`, `-o pipefail -c`, `-euo pipefail -c`/`-eo pipefail -c`/`+o pipefail -c`
  — SUBC19 à SUBC21, le même corps sous l'outil `PowerShell`
  — SUBC15) et un script d'hérédoc pipeé à `bash` (SUBC05).
- Acceptés (SUBN01–SUBN18 ; contre-épreuve) : simples guillemets (l'accent grave est
  littéral), accents graves échappés entre guillemets doubles, `$((` arithmétique,
  substitution non vide hors cible, `echo`, trois accents graves (erreur de syntaxe bash,
  non reproduite comme lecture sur ce siège : web2 l'avait lue), `$(` sans fermante, corps
  `-c` bénin, corps bénin d'un `bash -euo pipefail -c` (SUBN18) ; sous l'outil
  `PowerShell`, l'accent grave est un caractère d'échappement et
  `$(true)` n'est pas vide (`True`).
- **Revue ai-01 du 21/12 (P2)** — un témoin par mutant survivant (SUBM01–SUBM05) :
  apostrophe entre guillemets doubles qui ne doit pas ouvrir un simple guillemet
  (`cat "it's" credential` + `` `true` `` + `s.json`, SUBM01) ; parenthèse imbriquée dans
  `$( (true) )` (SUBM02) ; accent grave entre `$(` et sa fermante (`` $(`echo )`) ``,
  SUBM03) ; accent grave échappé dans la boucle des accents graves (`` `\`true\` ` ``,
  SUBM04) ; deux corps `-c` imbriqués, accents graves échappés dans le corps double
  (`bash -c "bash -c 'cat credential\`true\`s.json'"`, SUBM05). Chacun vérifié : la suite
  complète tourne rouge sous le mutant correspondant.
- **Sur-refus assumés** (SUBR01–SUBR04 ; la forme ne lit rien, la lecture vide forme une
  cible) : une substitution **non vide** dont la lecture vide est un nom de cible
  (`cat credential$(date +%s)s.json`, `` cat credential`echo x`s.json ``) ; le builtin
  `type` de bash sur la cible (déjà refusé sur `main` sans substitution, étendu ici à la
  substitution vide) ; l'opérande d'un hérédoc (`cat <<EOF credential` + `` `true` `` +
  `s.json`, SUB26 — même classe que le refus déjà présent de `cat <<EOF .env`).
- **Limites mesurées restantes** (témoins `LIMITE CONNUE`, SUBX01/02/07/09 ; passent sur
  `main` comme sur la tête de #5425) : nom porté par une variable (`credential${X}s.json`) ;
  script pipeé à bash sans `-c` (`echo "…" | bash`) ; corps `$'…'` en
  quoting ANSI-C (`bash -c $'cat credential\x73.json'`, SUBX07) ; `)` d'un motif `case` dans
  `$( )` (`cat credential$(case x in x) true;; esac)s.json`, SUBX09).
- **Limite fermée par #5574** : sous l'outil `PowerShell`, la sous-expression `$()` vide
  (`Get-Content credential$()s.json`, SUBX05). Le témoin SUBN17 (`credential$(true)s.json`)
  passe lui aussi de `pass` à `deny` : `$(true)` appelle la commande `true`, qui ne rend rien.
- **Cinq limites lues sur la tête fusionnée rx#5588** (#5573 + #5425) — leurs témoins passent
  de `pass` à `deny` : deux segments entre guillemets doubles collés sans substitution
  (`` cat "credential""s.json" ``, SUBX03) et corps `-c` NON cité
  (`bash -c cat\ credentials.json`, SUBX06), lus par #5573 seul ; deux moitiés citées
  séparément autour d'une substitution vide (`` cat "credential"`true`"s.json" ``, SUBX04),
  apostrophe échappée `'\''` dans un corps simple (`` bash -c 'echo '\''x'\''; cat credential`true`s.json' ``,
  SUBX08) et continuation `\` + fin de ligne après `-c` (`bash -c \` puis le corps, SUBX10),
  lus par la **composition** des deux : #5573 recolle les mots de bash et relit le corps
  `-c` (continuation retirée), la seconde lecture de #5425 y retire ensuite la substitution
  vide dans le corps déjà relu — aucune des deux têtes seule ne lisait ces trois formes.
  Déjà documentés : grep/sed/awk, substitution qui construit le nom, profondeur >
  `PS_REREAD_MAX_DEPTH`.
- Temps (SUBT01–SUBT03, < 10 000 ms ; SUBT04–SUBT05, < 2 000 ms) : 5 000 substitutions
  vides sans cible ; 5 000 puis lecture ; 6 niveaux imbriqués (borne de profondeur) ;
  groupe d'options de 80 Ko sans concordance (`-ccc…c!`), seul puis suivi d'une lecture.
  Le test du groupe `-c` est linéaire (`^-[a-zA-Z]+$` puis présence d'un `c`) ;
  `^-[a-zA-Z]*c[a-zA-Z]*$`, qu'il remplace, était quadratique sur ce mot (bloqueur
  mesuré sur rx#5588, même regex dans la boucle d'options).

## Collage de segments et corps `-c`/`eval` sous Git Bash (#5573)

Sous Git Bash, deux formes lisaient un fichier de clés avec exit 0 (mesure po-2027 du 20/12, Git
Bash 5.3.15, noms synthétiques ; re-mesure 21/12 : marqueur imprimé = lecture) :

- **A — segments entre guillemets collés au nom** : `cat "credential""s.json"`,
  `cat cred"entials.json"`, `cat "cred"entials.json`, `cat 'cred'entials.json`,
  `cat credentials"".json`, `cat credentials\.json`, `cat credential$'s'.json`… Bash recolle des
  fragments adjacents en UN mot (`credentials.json`) et `cat` lit le fichier. Le découpage en jetons
  de la garde (`TOKEN_SPLIT_RE`) traitait le guillemet comme un séparateur : le mot vu n'était qu'un
  fragment (`credential`, `s.json`). Même famille que #5331 côté verbe, ici côté opérande.
- **B — corps nu de `bash -c` / `eval`** : `bash -c cat\ credentials.json`,
  `sh -c cat\ credentials.json`, `bash -lc cat\ credentials.json`, `bash -e -c cat\ …`,
  `bash -o pipefail -c cat\ …`, `eval cat\ credentials.json`, `eval cat credentials.json` : le bash
  extérieur retire les échappements et passe un seul mot à `-c` (`cat credentials.json`), que le
  shell intérieur relit — `cat` lit. La garde ne relisait aucun corps `-c` en argument nu.

Remède, additif et borné à l'outil `Bash` :

- `bashWords(texte, nested)` : les mots tels que bash les assemble — guillemets retirés, fragments
  adjacents collés, `\x` hors guillemets → `x`, `\` + fin de ligne retiré, `$'…'` gardé tel quel ;
  `scanSegment` ajoute ces mots aux jetons du segment (recollage), sans toucher au découpage
  existant. Le second paramètre, optionnel, reçoit le texte des substitutions de commande relevées
  (`nested`, voir revue du 21/12).
- `bashBodies(texte, niveau)` : le corps de `bash|sh|zsh|dash|ksh … -c <mot>` (nu ou cité —
  `bw.value` est le mot que le bash extérieur passe, guillemets et échappements retirés) et les mots
  d'un `eval` sont relus comme commande Bash (`scanCommand(…, "Bash")`), borné en profondeur
  (`PS_REREAD_MAX_DEPTH`). Enveloppes reconnues devant le shell (`env`, `sudo`, `timeout 5 …`,
  `FOO=1`, `!`, `then`…), options (`-lc`, `-e -c`, `-o pipefail -c`, `-O extglob -c`, `--norc -c`),
  chemins (`/usr/bin/bash`, `bash.exe`). `echo bash -c …` n'extrait rien.

- **Refusés** : famille A (segments collés : cibles `.env`, `~/.claude.json`, `settings.json`,
  `~/.claudish/config.json`, verbes `head`/`tail`, collage à travers une continuation de ligne) ;
  famille B (corps `-c` nus, corps cités à guillemets échappés — `bash -c "cat cred\"entials.json\""`,
  `bash -c "cat \"cred\"\"entials.json\""` — qui lisent en vrai shell) ; enveloppes, options et
  chemins ; et les familles de la revue du 21/12 ci-dessous. Contre-épreuves : autre nom collé
  (`probe"s.txt"`), `echo`, `ls -la`, `grep -l`, `bash -c cat\\ x`, `bash -c echo\ hi`,
  `bash -c cat\ probes.txt`, `bash -c "echo hi"`, `bash -c "ls credentials.json"`,
  `git commit -m 'bash -c cat\ .env'`, outil `PowerShell` `Get-Content "credential""s.json"` — en
  PowerShell `""` est un guillemet échappé, pas un collage — et `bash -c cat\ credentials.json`
  sous l'outil PowerShell, où bash ne reçoit pas ce corps. Témoins :
  `scripts/hooks/tests/guard-credential-read.test.js`, section `#5573`.
- **Sur-refus assumés** : `bash -c "cat cred\"entials.json"` (guillemet non fermé : le bash intérieur
  s'arrête sur une erreur de syntaxe et ne lit rien) est refusé — la relecture ne simule pas
  l'erreur de syntaxe du shell intérieur. De même une substitution qui porte le TEXTE d'un hérédoc
  contenant une forme refusée (`echo "$(cat <<'EOF' … bash -c cat\ credentials.json … EOF)"`) : le
  bash n'y relit pas l'hérédoc comme une commande. `$'…'` aux échappements non décodés reste un
  résidu (le contenu est gardé littéralement).
- **Revue du 21/12** (ai-01 `6439317288`, NanoClaw `6434772505`) — passe additive, périmètre `Bash`
  inchangé :
  - **Accolades et `coproc`** : `{` ou `}` mot à elle seule (`{ bash -c …; }`, `coproc [NOM] { …; }`)
    est un opérateur en position de commande ou après `coproc [NOM]` ; collée (`{a,b}`,
    `xargs -I{}`) ou argument (`echo { x }`), c'est un mot. `( … )` séparait déjà.
  - **Enveloppes** : `builtin`, `setsid`, `winpty`, `busybox` rejoignent la liste fermée
    `BASH_WRAPPERS` (`builtin eval …`, `setsid bash -c …`, `winpty bash -c …`, `busybox sh -c …`).
  - **Chaîne d'enveloppes** : la chaîne doit remonter, en 8 mots au plus, à une enveloppe ou une
    affectation en position de commande. Une enveloppe placée en argument d'un programme ordinaire
    n'ouvre rien : `echo sudo bash -c cat\ …` et `eval sudo bash -c cat\ …` passent — `echo`
    imprime, `eval` recolle ses arguments avec des blancs —, comme sur `main` (la tête de PR les
    refusait). `coproc X bash -c …` passe aussi : bash(1) prend `X` pour la commande.
    **Au-delà de 8 mots sans enveloppe** (#5609, rx#5588 point 2) : la position n'est pas tranchée
    et la commande passe en silence alors que Git Bash lit le fichier (`A=1 … I=9 bash -c cat\
    credentials.json`) — la tête le laissait déjà passer. Désormais un **doute** est posé
    (`doubtful`, journal `UNPARSED`, verdict 0) ; à 8 affectations le refus tient, à 9 non
    (témoin `LIMITE CONNUE` + doute compté).
  - **Substitutions de commande** : `"$( … )"`, `` `…` `` (entre guillemets doubles ou nus) et le
    corps d'un `eval` qui en porte une (`eval "echo $(bash -c …)"`) sont relevés par `bashWords`
    et relus comme commande Bash, bornés à 4 niveaux (`BASH_SUBST_MAX_DEPTH`) ; au plafond de
    relecture, la présence d'un corps `-c` pose un doute (`doubtful`, journal `UNPARSED`, jamais un
    refus). Un appariement de parenthèse ou d'accent grave qui échoue est abandonné après 4
    tentatives (`BASH_SUBST_SCAN_FAILS`) : coût linéaire.
  - **Groupe d'options** : `bash -euo pipefail -c …`, `-eo pipefail`, `+o pipefail` — une option
    finissant par `o`/`O` consomme le mot suivant comme valeur, comme le shell, `+o`/`+O` compris.
    **#5609 (rx#5583 point 3)** : l'amas qui contient `c` ne termine plus la lecture, et le test
    `o`/`O` passe AVANT `c` — `bash -cuo pipefail -c '<corps>'`, `-ceo pipefail -c`, `-co pipefail
    -c`, `-ce -o pipefail -c`, `-c -o pipefail -c`, `-eu -c -c` (mesurés en vrai bash le 22/12 : le
    corps s'exécute ; la boucle prenait `pipefail` pour le corps puis s'arrêtait). La borne de 10
    options avant `-c` (`step < 10`, `bashCodeBodies`) et de 12 mots (`bashBodies`) est retirée :
    une longue chaîne d'options avant `-c` (`-e` × 13) était sautée en silence.
  - **Test du `-c` linéaire** : `^-[a-zA-Z]+$` puis présence d'un `c` remplace
    `^-[a-zA-Z]*c[a-zA-Z]*$`, quadratique sur un mot long sans concordance (bloqueur de la
    revue : 4,7 s à 80 Ko sur ai-01, 14,3 s sur po-2027 sous la forme en étoile).
  - **Témoins de mutants** : `cat $"cred""entials.json"`, `env -u FOO bash -c cat\ …`,
    `BASH -c cat\ …`, `(bash -c cat\ …)`, `bash -cx cat\ …`, `bash -c "cat cred\"\"entials.json"`
    — un par mutant de la revue (`nodollarq`, `nooptarg`, `nolower`, `noparen`, `onlyc`,
    `nodquoteesc`), chacun vérifié retournant la suite complète rouge sur son témoin.
  - **Temps** : `bash -` + 80 000 `c` + `!` (groupe d'options sans concordance) sous 2 000 ms, seul
    puis suivi de `; cat .env` (refusé).
  - **Limites déclarées** : un shell lancé par un programme hôte hors liste (`docker run --rm
    alpine bash -c …`, `ssh`, `watch`) passe ; `$'…'` dans une substitution
    (`echo "$($'\x62'ash -c cat\ credentials.json)"`) ou comme corps `-c` en quoting ANSI-C
    (`bash -c cat$'\x20'credentials.json`) aussi ; une chaîne de plus de 4 corps `-c` imbriqués
    (`bash -c "bash -c \"…\""` × 5, qui lit en vrai shell) passe — 4 niveaux sont refusés, et au
    plafond la présence d'un corps `-c` pose `doubtful` (journal `UNPARSED`). Ces formes passent
    sur `main` comme sur la tête 5538625e ; témoins `LIMITE CONNUE`. La branche `doubtful` sur la
    profondeur est épinglée par une chaîne à **6 niveaux** (#5609, rx#5588 point 1 : 1 doute
    `UNPARSED` sur la tête, 0 sur le mutant qui retire la branche).
- **Différentiel** (po-2027, 21/12, garde `main` `dbcc83a2` vs tête #5573, in-process) : référentiel
  de 15 043 commandes Bash — 0 refus levé, 4 nouveaux refus tous sur des chaînes aléatoires
  (« untagged » : un `eval` qui recolle des mots, un antislash échappant un blanc ou un antislash
  final), aucun sur la grammaire réaliste ; 12 nouveaux doutes (`UNPARSED` au journal, non
  bloquants). Corpus « collage » (8 624 commandes) : 4 392 nouveaux refus, tous des cibles collées
  étiquetées, 0 autre. Corpus « corps `-c` » (4 636) : 2 544 nouveaux refus, tous des cibles, 0
  autre. Outil PowerShell sur les quatre corpus : 0 écart (newHit 0, lifted 0). Suite entière verte ;
  le compte se lit dans la sortie de la suite.
- **Différentiel de la revue** (po-2027, 21/12, in-process ; `main` `03f05776`, tête de PR
  `5538625e`, travail) : mêmes corpus — contre `main`, 0 refus levé, référentiel identique à la tête
  (4 refus sur chaînes aléatoires, 12 doutes) ; contre la tête de PR, 0 refus levé sur ces corpus.
  Corpus de la revue (700 commandes) : contre `main`, 355 refus nouveaux, tous des cibles ou des
  lectures mesurées en vrai shell (familles F, W, S, O, Q ; `echo hi; <enveloppe> …`,
  `eval "<enveloppe> …"`, `eval builtin eval …`) sauf 2 sur-refus assumés (hérédoc texte) ; contre
  la tête de PR, 170 refus nouveaux de même nature et **96 refus levés** — tous des formes
  `echo <enveloppe> bash -c cat\ …` ou `eval <enveloppe> bash -c cat\ …`, qui ne lisent rien
  (`echo` imprime ; `eval` recolle ses arguments avec des blancs : `bash -c cat` lit l'entrée
  standard — aucun marqueur imprimé, Git Bash 5.3.15) et passaient déjà sur `main`. Outil
  PowerShell : 0 écart sur tous les corpus.
- **Résiduels** : corps `-c` porté par une variable (`X='cat …'; bash -c "$X"`), nom du shell porté
  par une variable (`P=bash; $P -c …`), script lu depuis un fichier (`bash script.sh`), `$'…'` non
  décodé, shell lancé par un programme hôte hors liste (`docker run …`) — hors de cette passe
  (#5573).
- **Après fusion de rx#5583 (#5425, substitution de commande vide)** : la tête fusionnée lit aussi
  trois formes restées hors des deux correctifs pris séparément — deux moitiés citées séparément
  autour d'une substitution vide (SUBX04), apostrophe échappée `'\''` dans un corps simple
  (SUBX08), continuation `\` + fin de ligne après `-c` (SUBX10) : le corps `-c` relu ici passe par
  la seconde lecture « substitution vide » de #5425. Leurs témoins `LIMITE CONNUE` sont passés à
  `deny` (voir plus haut, « Substitution de commande vide sous Git Bash »).
- **Règle positionnelle de l'appel d'affichage (#5331, revue du 30/12)** : la levée du refus d'une
  chaîne n'est valable que dans la fenêtre étroite où la chaîne est l'argument littéral d'un appel
  d'affichage. **Sur-refus bornés, tous mesurés le 30/12 en vrai shell sans qu'aucune lecture
  ait lieu** : un interrupteur dans la tête (`Write-Host -NoNewline 'x; type <cible>'`), une
  variable ou un groupe **devant** l'appel (`$x = 1; Write-Host 'x; type <cible>'`,
  `Get-Date | ForEach-Object { Write-Host 'x; type <cible>' }`), une chaîne de plus de 256
  caractères avant le verbe, une interpolation `$( … )` devant le verbe, un `|` en tête de ligne
  suivante, le verbe **en tête** de la chaîne (`Write-Host "type <cible>"`), et la **redéfinition**
  d'une commande d'affichage **dans le même énoncé** (`Set-Alias Write-Output Invoke-Expression;
  Write-Host 'x; type <cible>'` → refus). Ces refus sont assumés : ils
  valent mieux qu'un laisser-passer, et ils sont énoncés pour qu'un agent qui les heurte sache
  pourquoi.
- **Redéfinition d'une commande d'affichage dans un appel **précédent** (#5331, revue du 30/12)** :
  la garde ne voit qu'**une** commande — un hook PreToolUse n'a pas d'historique. Une
  redéfinition faite dans un appel **antérieur** lui est donc invisible. Le cas **exploitable** est
  le même appel : `Set-Alias Write-Output Invoke-Expression; Write-Host 'x; type <cible>'` lit le
  fichier (mesuré le 30/12, sentinelle présente) et la garde le refuse. D'un appel à l'autre,
  l'alias ne survit pas à un processus neuf (chaque appel de l'outil est un processus distinct),
  mais la limite reste réelle pour tout harnais qui réutilise une session : **ne pas redéfinir une
  commande d'affichage** dans un agent qui appelle la garde.
- **`Import-Csv` et `Format-Hex` dans la règle du pipeline (#5331, revue du 30/12)** : la
  directive (b) de la revue demandait de ne pas les y faire entrer ; ils y **restent**, sur
  mesure : `Get-ChildItem <dossier> | Format-Hex` affiche le contenu du fichier (sentinelle
  présente) et `Import-Csv` affiche l'en-tête et les enregistrements d'un `.env` de plusieurs
  lignes. C'est un **écart assumé** à la directive, pas un oubli.

## Train n°2 (23/12) : rejeu de rx#5426, rx#5346, corrections rx#5654

- **rx#5654 (revue ai-01 du 23/12)** : `more^.com <fichier>` lit vraiment le fichier sous cmd.exe
  (mesure ai-01). `CMD_CARET_SUFFIX` accepte `\^?` devant le point ; 7 témoins « circonflexe devant
  le point » (`more^.com`, `cat^.exe`, `more^.c^om`, `mo^re^.com`, `cat^.e^xe`, routes PowerShell et
  Git Bash) ; contre-épreuves `mo^re.^.com` et `mo^^re.^com` inchangées (0). Le mutant
  `5589-caret-suffix` se charge (`node --check`) et doit rendre **0** sur ses 16 témoins ; le mutant
  `5589-cd-stripped` est passé au même standard (`=== 0`).
- **rx#5426 (#5423, accent grave dans la cible)** : `tokenLines` dans `scanSegment` relit les jetons
  du segment sur le texte désaccentué (seulement si un `` ` `` reste, et **outil PowerShell
  seulement** : sous Bash l'accent grave ouvre une substitution de commande, il n'échappe pas un
  nom ; un corps PowerShell ouvert depuis Bash arrive avec `tool === "PowerShell"`), et
  `stripEscapeBackticks` retire l'antislash juste devant un accent grave retiré. Rejeu po-2027
  (23/12) sur le garde réuni, forme exécutable : 54 sondes, 3 écarts après port, tous des
  effets-assumés Bash/double accent que le train laisse **passer** (rien n'est lu en vrai shell :
  simple guillemet = nom littéral à backtick inexistant, accent grave non apparié = erreur de
  syntaxe bash, accent grave double = littéral sous PowerShell 5.1) ; la première version, sans le
  filtre d'outil, faisait rougir deux témoins `pass` de #5425 (SUBN08, SUBN11). La route
  `Bash → powershell -Command '…'` reste refusée (corps lu comme PowerShell). `#5417` (verbe
  déguisé) était déjà couvert. **Autre delta** : les deux formes tuyau passent à **deny** par
  parité #5470. Compte du bloc #5423 : 26 refus + 10 passes (dont 3 deltas) + 4 vérifications
  boîte blanche.
- **rx#5346 (#5323)** : rejeu po-2027 (23/12) sur le garde réuni, 31 sondes : famille 1 (cd coupé par
  une continuation, 8 refus + 2 contre-épreuves) et famille 3 (échelle de temps 16→64 antislashs,
  < 1 ms) **déjà couvertes** ; famille 2 (redirection d'entrée collée) **ouverte**. Correctif :
  `<` dans la regarde de `VERB_HEAD` (`cat<.env`, `cat< .env`, `cat</tmp/x/.env`, `head<.env`,
  `type<.env` PowerShell, `ca` + `\` + LF + `t<.env`). 7 refus + 2 contre-épreuves + `cat>.env` (passe)
  + effet-assumé PowerShell + échelle de temps #5323 (5 témoins). Après correctif : 31/31.
- **Revue ai-01 du 23/12 sur rx#5668 (6472740047)** : deux lectures fermaient le périmètre des issues
  du train — `<` collé au verbe à circonflexe (§ #5589 ci-dessus) et antislash dans un segment cité
  sous PowerShell (§ #5591) ; doc corrigée sur le mutant de `PS_EVAL_MAX_DEPTH` ; mutants facultatifs
  ajoutés (`5668-caret-lt`, `5668-ps-backslash`, `review-6448-group-open` — les 12 témoins
  STDIN103-112, 115, 116 repassent à 0 dessus ; une variante qui ne vidait pas `chain` laissait
  STDIN116 refusé, mesure 23/12 — et `5571-eval-depth0`) ; effet assumé `echo "cat<.env"` consigné.
  Suite : 3 044 assertions (2 968 + 76).

## Dossier suivi lu par sa queue (#5643, web2 23/12)

- **Symptôme mesuré** (forme de l'issue, outil `PowerShell`, `cmd /c \`"chdir \`.x\`" && type a0.json\`";` répété, 17 671 octets à N=400) : `main` `172ebb63` sur web2, médiane de 3 — N=100 624 ms, N=200 1 919 ms, N=400 9 558 ms, N=800 ~38 s ; mesure ai-01 rapportée dans l'issue : N=400 4,0 s. Quadratique : N `cd` relatifs construisent un dossier suivi de N segments (`cdEvents`), et la branche relative de `classifyTokens` repliait `cwd + "/" + v` pour chaque jeton de chaque verbe (N verbes × ~3 jetons × N segments).
- **Correctif** : la cible d'un opérande relatif ne dépend que de la **queue** du dossier suivi — `tailOf` remonte depuis la fin, chaque segment ordinaire comble un cran du besoin (`..` de l'opérande + 2), un segment `..` l'élève, et la remontée s'arrête avant un `..` à gauche ou au-delà du premier joker du dossier (`wildcardStart`) ; `relativeTail(cwd, v, firstGlob) + "/" + v` donne la même réponse que `cwd + "/" + v` dans `classifyPath`. S'y ajoutent des pré-filtres exacts (`hasTargetWord` en tête de `classifyPath` et `isDoubtful`, `hasWildcard` en tête de `classifyGlob`, `hasAnchorWord` dans la boucle d'ancres de `classifyTokens`) : les transformations de `normalize` ne créent jamais un nom canonique absent du texte brut. `classifyPath`, `classifyGlob`, `isDoubtful`, `relativeTail`, `wildcardStart` sont exportés pour le différentiel de la suite.
- **Preuve** : différentiel hors suite sur 8 439 103 couples `(cwd, v relatif)` (modèle exhaustif + 400 000 tirages) — 0 écart de verdict ; différentiel des pré-filtres, 100 968 paires exhaustives + 150 000 aléatoires — 0 écart ; dans la suite, différentiel borné (`rx#5643 differentiel`) et 6 verdicts de bout en bout.
- **Mesure après correctif** (même forme, médiane de 3, web2) : queue seule — N=400 2 968 ms, N=800 10 735 ms ; avec pré-filtres — N=400 1 324 ms (1 286 / 1 324 / 1 331), N=800 3 842 ms (3 834 / 3 842 / 3 913) (tirage antérieur du même code chaud : 1 216 / 4 078 ms).
- **Témoin** : `timed` à N=800 (35 271 octets), borne de 10 000 ms de la suite — vert sur le corrigé (3 842 ms web2) ; rouge sur `main` sur web2 (~38 s, tué à 30 000 ms).
- **Limite connue** : un second terme reste quadratique (sous `cmd`, un `` `" `` ouvre un guillemet PowerShell jamais refermé, chaque segment de `type` court jusqu'à la fin du texte) ; les pré-filtres le réduisent, ne le suppriment pas.
- **Suite** : 3 053 assertions (3 044 + 9).

## Mesure à 7 jours (critère d'acceptation 5)

Comparer les compteurs du journal (`DENY` par `file`, `UNPARSED`) entre sièges câblés : c'est ce qui
dit si la garde a intercepté de vrais affichages et si les sauvegardes doivent entrer au périmètre.
La vérification sur un **vrai** fichier de clés se fait au déploiement par le propriétaire du siège,
**sortie dirigée vers un compteur** (`--project <fichier> | Measure-Object -Line`, jamais affichée) —
les tests de cette PR ne lisent que des fixtures synthétiques.

## Famille docker/podman — inspect Env, compose config, exec env (#5511)

**Décision :** commentaire du mainteneur 7984913059 sur l'issue #5511 (option a, 23/12) — la garde
refuse les commandes docker/podman qui impriment l'environnement d'un conteneur et donne la forme
permise ; elle ne montre jamais une valeur. Portée par `myia-po-2027:roo-extensions`.

**Refusé — trois formes.**

| Forme | Refus quand |
| --- | --- |
| `docker inspect`, `docker container inspect`, `podman inspect` (aussi `image inspect`) | pas de `--format`, **ou** gabarit Go qui atteint `Env`, un porteur d'`Env` (`.Config` à la racine, `.ContainerConfig`, `Spec` / `TaskTemplate` / `ContainerSpec`), la racine (`{{json .}}`), ou gabarit non analysable (variable non liée, action non fermée, `$` ou accent grave hors guillemets simples) |
| `docker compose config`, `docker-compose config`, `podman compose config` | pas d'option « noms seuls » |
| `docker exec <c> env` ou `printenv` (aussi `compose exec` / `run`, `container exec`) | `env` sans commande à lancer, ou `printenv` |

**Permises.**

- Un gabarit hors `Env` : `{{.State.Status}}`, `{{.HostConfig.PortBindings}}`, `{{.Config.Image}}`,
  `{{json .Config.Labels}}`, `{{.HostConfig.LogConfig.Config}}` (options du pilote de logs : seul
  `.Config` **à la racine** est un porteur d'`Env`).
- `compose config --services|--images|--volumes|--quiet|-q`, et `config --help` (l'aide, pas la
  configuration).
- La sortie **coupée aux noms par l'étage `cut` suivant** : `| cut -d= -f1` (`-s` admis, les options
  sont fermées). Restent refusés : un `sort` ou `head` avant le `cut`, `-f2`, `-f1,2`, `-c1-8`,
  `-d:`, `--complement`, un opérande fichier, `|| cut`, un gabarit qui `split` la valeur de son nom
  (`index (split . "=") 1` : la valeur seule sort, le `cut` n'y retire rien), et la racine ou un
  porteur suivi du `cut` (leur sortie n'est pas au format `NOM=valeur`).
- Toute commande d'exec qui n'est pas un affichage d'environnement.
- `env -u NOM cmd …` (aussi `env NOM=v cmd …`, `env -- cmd …`) : `env` règle l'environnement de la
  commande et n'imprime rien. `env` seul, `env -u NOM` seul, `env NOM=v` seul, `env | …` restent
  refusés.
- `env | cut -d= -f1` et `printenv | cut -d= -f1`, y compris dans le corps d'un `sh -c` d'exec.

**`printenv NOM | cut -d= -f1` reste refusé.** `printenv NOM` imprime la valeur seule, sans `NOM=`
devant : le `cut` à la limite `=` n'y retire rien. Mesure du 23/12 avec le `cut` de Git Bash :
`printf 'value-without-eq\n' | cut -d= -f1` rend `value-without-eq` ; `printf 'part1=part2\n' | cut
-d= -f1` rend `part1`. L'étage `cut` n'est admis que sur une sortie au format `NOM=valeur`.

**Seconde passe (23/12, même issue) — trois familles mesurées sur la garde déployée.**

- **Enveloppes `wsl` et `ssh`.** Le shell distant relit la commande : `wsl -d Ubuntu -- docker
  inspect c1`, `wsl docker inspect c1`, `wsl.exe -d Ubuntu -- …`, `ssh host docker inspect c1`,
  `ssh host 'docker inspect c1'` sont refusés comme le docker direct. Les options à valeur de
  `ssh` (`-p`, `-i`, `-o`, `-l`, `-J`, `-F`, `-L`…) et de `wsl` (`-d`, `-u`, `--distribution`,
  `--user`, `--cd`, `--shell-type`) sont sautées jusqu'à l'hôte / `--`, puis le reste de la commande
  (brut, redirections comprises ; un mot cité seul est relu) repasse par la lecture docker,
  **et** par la relecture `bash -c` / `sh -c` : `ssh host "bash -c 'docker inspect c1'"` est
  refusé. Permis : `wsl … -- docker ps`, `ssh host docker ps`, `ssh host cat /etc/os-release`,
  `wsl --list --verbose`, `echo ssh host docker inspect c1` (docker en argument d'`echo`),
  `xargs ssh host < hosts.txt`.
- **Option globale avant le verbe (`-H` hôte).** Les options courtes gardent leur casse (`-H` =
  hôte, valeur ; `-h` = aide, drapeau) ; seules les longues sont comparées en minuscules.
  Refusés : `docker -H tcp://x inspect c1`, `-Htcp://x`, `--host tcp://x`, `--context prod`,
  `-c prod`, `docker -H tcp://x container inspect c1`, `docker compose -H tcp://x config`.
  Permis : `docker -H tcp://x inspect --format '{{.State.Status}}' c1`, `docker -H tcp://x ps`,
  `docker -h`.
- **Sortie entièrement jetée (test d'existence).** Quand les deux flux standard sont redirigés
  vers le néant — `>/dev/null 2>&1`, `> /dev/null 2>&1`, `1>/dev/null 2>&1`, `&>/dev/null`,
  `>$null 2>&1` — le verdict docker est levé : `docker inspect c1 >/dev/null 2>&1` passe. Une
  seule redirection ne suffit pas (`>/dev/null` ou `2>/dev/null` seuls restent refusés : l'autre
  flux imprime), et l'ordre compte (`2>&1 >/dev/null` garde stderr sur le terminal, donc refusé).
  La simulation suit les duplications `N>&M` de gauche à droite.

**Le motif** dépend du genre seul (`docker-inspect`, `docker-compose-config`, `docker-exec-env`) :
première ligne = la garde, la famille et « jamais l'afficher brut » ; puis « A la place : » et les
formes permises (un champ hors `Env`, les noms seuls par `cut -s -d= -f1`, `--services`, une
présence `[ -n "${VAR+x}" ]`). La commande tapée, son conteneur et son gabarit ne sont recopiés ni
dans le motif ni dans le journal (`DENY` porte `publicName` du genre).

**Résidu mesuré du `cut` sur une valeur multi-lignes** (Git Bash, 23/12) : `printf 'A=1\nPEM=line1==\n
line2\nline3\n' | cut -d= -f1` rend `A`, `PEM`, `line2`, `line3` — les lignes de continuation d'une
valeur multi-lignes (bloc PEM) passent entières. Avec `-s`, elles sont supprimées (`A`, `PEM`) : le
motif propose `cut -s -d= -f1`, la garde admet les deux.

**Hors décision — non couverts (résidu déclaré).** `docker run … env`, `docker stack config`,
`cat /proc/1/environ` dans un exec, l'entrée standard d'un exec (`docker exec -i …`), `iex`
(PowerShell), un opérande `$(…)` **non cité** d'un inspect (`docker inspect $(docker ps -q)
--format …` : la parenthèse ferme l'étage sur `$`, l'inspect est refusé sans format même si le
gabarit est inoffensif — 1 appel en 7 jours), et les réductions en noms propres à PowerShell
(`… | ForEach-Object { ($_ -split '=')[0] }`), qui ne sont pas l'étage `cut` et restent refusées.

**Lecture.** Sur les mots de `bashWords` (les deux outils) : un mot de programme `docker`/`podman`
en position de programme — premier mot de l'étage, chaîne d'enveloppes (`sudo`, `env`, `timeout`,
`xargs`…), une affectation PowerShell `$x =` —, puis les mots de sa commande simple jusqu'au prochain
opérateur (`| ; & ( )`, fin de ligne ; une redirection ne coupe pas l'étage). Les enveloppes
(`bash -c`, `powershell -Command`, `cmd /c`, `wsl`, `ssh`, `$(…)`, accents graves, guillemets
collés) sont relues par les passes existantes. Un doute d'analyse est compté `UNPARSED` et la
ligne passe, sauf lecture fermée sur un mot `env`/`printenv` douteux (refus). Un verdict dont
l'étage jette les deux flux standard vers le néant (`>/dev/null 2>&1`, `&>/dev/null`) est levé.

**Census de 7 jours avant livraison** (23/12, store du RSM, lecture seule, fenêtre
`2026-12-16T18:40Z` → `2026-12-23T18:40Z`) : **4 770** commandes shell (`Bash`/`PowerShell`) qui
nomment docker/podman, **0** refusée par la garde de `main`, **37** refusées par la nouvelle famille
sur les commandes **complètes** — 15 gabarits d'`inspect` qui atteignent `Env`, 17 `exec printenv
<NOM>`, 4 `compose config` complet, **1 sur-refus** (l'opérande `$(…)` non cité ci-dessus). Le
census a montré quatre formes refusées à tort ; elles sont permises et portées par des témoins
marqués « census » dans la suite : `env -u GH_TOKEN … gh api user` (env retire une variable),
`env | cut -d= -f1` dans un `sh -c` d'exec, `{{json .HostConfig.LogConfig.Config}}`,
`compose config --help`. Temps, sur le garde final : 4 796 commandes en 1 338 ms, 15,2 ms au plus
par commande.

**Troncature du store.** Le store coupe une commande longue à ~403 caractères et met `...` au
milieu : 2 793 des 4 770 commandes ont 395 caractères ou plus (2 750 avec `...` au-delà de 400). Sur
le texte tronqué, 165 commandes sont refusées — un gabarit coupé n'est pas analysable ; ce nombre
ne dit rien de la commande réelle, que le store ne garde pas, et n'entre pas dans le compte
ci-dessus. Le chiffre de 37 porte donc sur les seules commandes lisibles ; le vrai total des 7
jours est compris entre 37 et 202.

**Suite.** Un refus et un passage par forme, sous `Bash` et sous `PowerShell` (`D5511_REFUSE`,
`D5511_PASS`) ; le motif (identique pour deux commandes du même genre, sans conteneur ni gabarit
tapés) ; le journal ; des vérifications en boîte blanche (`dockerTemplateVerdict`,
`scanContainerEnv`) ; cinq mutants (`5511-family-off`, `5511-cut-any`, `5511-printenv-operand`,
`5511-template-split`, `5511-env-command`) ; deux témoins de temps (2 000 `docker ps;`,
2 000 `docker inspect --format`).

## L'état de citation d'un verbe d'affichage, lu depuis l'origine (#5288)

**Le défaut.** Le segment d'un verbe d'affichage est lu DEPUIS le verbe, avec un état de citation
**à plat** (`quote = null` dans `segmentEnd`). Quand le verbe est *dans* une chaîne, cette parité
est inversée : le segment ne voit plus les séparateurs (`;`, `|`, fin de ligne) et **déborde sur les
segments suivants**. Une cible nommée plus loin est alors refusée, alors que rien n'est affiché.

**Trois formes mesurées sur `main` (24/12, refus à tort — exit 2).**

| Forme | Outil | `main` |
|---|---|---|
| `"n=$(@(Select-String -Path "$T\a.log" -Pattern 'x').Count)"; Test-Path .env` | PowerShell | exit 2 |
| `"n=$(@(Select-String -Path "$T\a.log" -Pattern 'x').Count)"; copy *.json bak` | PowerShell | exit 2 |
| `cat x.md 'y` + fin de ligne + `Test-Path .env` | Bash | exit 2 |

**La règle.** L'état de citation au verbe est lu depuis l'**origine** du texte, avec une pile de
contextes : `code` (avec sa profondeur de parenthèses), chaîne double, chaîne simple. Une `$(`
(ou `@(`) *dans* une chaîne ouvre un contexte de code ; le `)` qui la ferme rend le contexte
précédent (la chaîne). Les contextes sont ceux du **lecteur déjà revu** du hook — `stripComments`
(antislash bash, chaîne ANSI-C `$'…'`, substitution par backtick, `$(` imbriqué, commentaire de
bloc PowerShell) — qui les enregistre désormais **optionnellement** (3ᵉ argument `record`) : les
dupliquer ici ouvrirait une divergence entre deux lecteurs de citation.

Trois conséquences :

1. **Le segment du verbe est borné** par la fin de la chaîne qui le contient (`resync` dans
   `segmentEnd`) : il ne déborde plus sur les segments suivants.
2. **À cette fin, la parité est re-synchronisée** : le guillemet fermant rend le contexte au
   niveau code, la suite du texte est lue comme le shell la lit (le `;` qui suit ferme le segment).
3. **Sous bash, une chaîne jamais fermée rend mort le segment qui la contient** : le shell
   n'exécute rien (« unexpected EOF »). La coupe ne s'applique qu'à un guillemet qui **commence
   un mot** : au milieu d'un mot (`cred"entials.json`), le jeton déjà formé reste lisible — le
   sur-refus assumé de #5573 est conservé.

**Sous PowerShell, la règle 3 ne s'applique pas.** Le jeton d'arrêt de l'analyse `--%` rend le
texte qui suit **littéral** : une apostrophe n'y est pas une « chaîne non fermée » mais un
caractère littéral, et le chemin qui suit est réellement lu (`gc --% 'it .env` lit `.env`). Un
témoin et un mutant pinnent cette exclusion (`5288-cut-powershell`).

**Ce qui ne change pas.** La lecture des jetons : un jeton situé dans une chaîne reste un jeton de
la commande (`Write-Output "gc .env"` reste refusé, `echo 'ne pas faire : cat .env'` reste permis,
`cat "a" .env` reste refusé). Les deux sondes à chaîne imbriquée de l'issue restent refusées, et
les onze contrôles à opérande réel aussi.

**Mesures (24/12).**

- Suite complète `scripts/hooks/tests/guard-credential-read.test.js` : **3 367 assertions, ALL
  GREEN** (avant correctif : 3 339). Un premier correctif — qui coupait le segment au milieu d'un
  mot — a fait rougir deux témoins #5573 (« sur-refus assumé ») : c'est la suite qui l'a vu, pas le
  différentiel. Le témoin du mutant `5288-cut-powershell` ne discriminait pas (apostrophe au milieu
  d'un mot : pas de coupe, le mutant refusait encore) ; il porte maintenant une coupe réelle
  (`gc --% 'it .env`), et le garde réel refuse cette lecture.
- Différentiel `main` contre correctif, **1 870 commandes générées** (11 verbes d'affichage ×
  5 cibles × 34 formes de citation) : **147 verdicts différents, tous « refus → passe »**, chacun
  classé — les trois formes de l'issue et leurs variantes (chaîne non fermée sous bash : le shell
  n'exécute rien ; cible plus loin dans un segment qui n'est pas une lecture). **Aucun « passe →
  refus ».**
- Le différentiel est un scratch (`.tmp/`, non versionné) ; ce qui reste dans le dépôt, ce sont les
  témoins : les trois formes de l'issue, les deux sondes imbriquées, les refus à ne pas laisser
  passer (lecture après une apostrophe non fermée, après un here-document, après `--%`), et quatre
  mutants (`5288-resync-off`, `5288-cut-off`, `5288-cut-powershell`, `5288-inert`) qui prouvent que
  chaque témoin porte bien sa règle.

### Le corps d'un here-document (P1 du 24/12, revues `myia-web2` et `myia-po-2024`)

**Le défaut.** Sous bash, le **corps** d'un here-document est lu **littéralement** : un guillemet
qui s'y ouvre n'ouvre aucun contexte de citation. Le lecteur enregistrait pourtant le corps comme
du code ; la « chaîne non fermée » du corps comptait alors dans la coupe de la règle 3, la cible
nommée **après** le corps disparaissait du segment lu, et une **lecture réelle** passait.

**Témoin bash réel** (po-2027, 25/12, sentinelle synthétique dans un scratch — jamais un vrai
secret) : dans chacune des formes ci-dessous, bash **lit** la cible (exit 0, marqueur imprimé). Le
refus est donc requis, et c'est le verdict de `main`.

| Forme (cible `.env`) | `main` | ancien head | head corrigé | bash réel |
|---|---|---|---|---|
| `cat $(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `) .env` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| idem, corps `"x` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| idem, délimiteur `<<'EOF'` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| idem, puis `; echo done` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| idem, puis `$(echo y)` | exit 2 | exit 0 | exit 2 | lit (exit 1 sur le `y` sans rapport) |
| `cat <(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `) .env` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| `cat ${x:-$(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `)} .env` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| `cat "$(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `)" .env` | exit 2 | exit 0 | exit 2 | lit (exit 1 sur un mot sans rapport) |
| `cd x && cat $(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `) .env` | exit 2 | exit 0 | exit 2 | lit (exit 0) |
| `echo hi; cat $(echo <<EOF` ⏎ `'x` ⏎ `EOF` ⏎ `) .env` | exit 2 | exit 0 | exit 2 | lit (exit 0) |

**La règle.** Le lecteur **saute le corps** : le saut part de la fin de la ligne de l'opérateur
(le corps commence à la ligne suivante) et va jusqu'à la fin du dernier corps ouvert sur cette
ligne. Aucun contexte de citation n'y est donc ouvert, et la coupe de la règle 3 ne s'appuie plus
sur une chaîne qui n'existe pas — le verdict redevient celui de `main` pour cette famille. La
substitution qui porte l'opérateur peut être elle-même imbriquée ou citée : `$( )`, `<( )`,
`${x:-…}` et `"$(…)"` donnent le même verdict (bash parse la commande substituée à part, et son
corps reste littéral).

Trois garde-fous, tous dans le sens du refus :

1. un `<<` **entre guillemets, hors d'une substitution**, n'est pas un opérateur (le lecteur ne
   saute rien) — la forme reste celle du § précédent. Dans une **substitution** (`"$(echo <<EOF…)"`),
   il en est un : le lecteur y est au niveau code de la commande substituée ;
2. une **ligne poursuivie** (`\` en fin de ligne) n'est pas modélisée : le lecteur s'abstient
   alors (aucune coupe → le segment est lu en entier, fail closed) ;
3. au-delà de 256 opérateurs dans un texte, le lecteur s'abstient de même.

**Le témoin.** 15 sondes refusées (les formes ci-dessus, plus les cibles `~/.claude/settings.json`,
`.env.production`, `*.env`, un opérateur suivi d'un commentaire de ligne, un délimiteur absent),
cinq autres refusées avant comme après le correctif (lecture séparée après le corps, cible
avant le corps, corps fermé, deux opérateurs sur la ligne, ligne poursuivie), et deux contrôles qui
doivent passer (cible non sensible ; `<<` entre guillemets). Le mutant `5288-heredoc-body` (saut
désactivé) **laisse passer** les 15 sondes : il est le témoin du P1.

**Plusieurs opérateurs sur une ligne** (`<<A <<B`) : le saut part du **premier** corps. Repartir du
dernier faisait relire les précédents comme du code, et un guillemet seul dans l'un d'eux coupait le
segment. Relevé ai-01 du 25/12 sur la tête `36a05488` : 534 formes générées, 21 lectures réelles
refusées par `main` passaient ; 0 après correction. Trois sondes et le mutant `5288-last-body-only`.

## Opérande d'un verbe ouvert par une parenthèse (#5331, volet `paren-operand`)

**Symptôme mesuré.** Commentaire ai-01 du 22/12 (13:53Z, garde `ae081486`) : des formes Python
ordinaires sont refusées à tort — `x = t.split(nl) ** 2` dans un heredoc vers un fichier, `x =
len(head) * 2`, `python - <<'E'` + `print(len(nl) * 2)`, `python -c "print(len(nl) * 2)"` ; la
forme la plus courte refusée est `nl)*`. Reproduit le 24/12 sur `main` `90084b79`, boîte blanche,
outil `Bash` : les quatre formes sont refusées `glob:.env`. L'origine : le verbe d'affichage est
pris en position de commande juste après la `(` qui ouvre l'argument, et son segment court
jusqu'au `*` qui suit la `)` — ce `*` est un joker, et un joker atteint toujours `.env` (famille
« 70 refus sans lecture » de l'issue). Le verbe y est un **argument** d'une fonction, pas une
commande : rien n'est lu (mesuré en vrai Git Bash, sentinelle synthétique : aucun marqueur
imprimé).

**Repère (grammaire bash).** Sous le lexer Bash, un verbe d'affichage écrit juste après une `(` est
la commande d'un sous-shell ou d'un groupe (`( list )`). Ses opérandes sont **dans** les
parenthèses ; ce qui suit la `)` ne peut plus être son opérande — un mot placé juste après une `)`
est une erreur de syntaxe (`(cat) .env` : "syntax error near unexpected token `.env'", mesuré en
vrai bash). Le segment du verbe est donc **coupé à la `)` qui ferme le groupe** : `parenOperandLimit`
rend, pour chaque verbe de `scanCommandText`, une borne que `scanSegment`/`segmentEnd`
consomment ; aucune signature publique ne change.

**Ce qui garde son verdict de `main`** (la coupe est refusée dans ces cas) :

- le lexer n'est **pas Bash** (outil `PowerShell`) : la `( … )` y est une sous-expression
  d'argument, pas un sous-shell — `gc (gc) .env` lit (témoin refus) ;
- la **zone `cmd.exe`** (`ctx.noComments`) et une **enveloppe PowerShell citée** (`ctx.psQuotes`) ;
- un shell **distant ou conteneur** nommé dans le texte (`ssh`, `docker`, `podman`, `wsl`,
  `psexec`, `winrm`) : le lexer du corps n'y est pas connu ;
- une parenthèse **imbriquée** : `$(`, `<(`, `>(`, `\(`, ou une `(` précédée d'un guillemet
  (`x=$(head) * 2` reste refusé) ;
- une **redirection** dans le texte après le verbe, ou une continuation de ligne juste après la
  `)` : `(cat) < .env`, `(cat) 0< .env`, `( (cat) ) < .env` **lisent** (mesurés en vrai bash,
  marqueur imprimé) ; la redirection d'une commande **voisine** aussi — `'f(nl) * 2' | xargs
  0< .env` : le `xargs` lit, et `main` le refusait par le joker du segment trop long, pas par la
  redirection. La coupe n'ôte jamais de jetons que `main` analysait encore ;
- une région entre le verbe et la `)` qui porte un guillemet, un antislash, un `$`, un accent
  grave, un `;`, un `|`, un `&` ou un saut de ligne : la `)` qui la ferme n'est alors pas celle du
  groupe.

**Preuve.** Segment coupé = **préfixe** de l'ancien : le garde ne peut que raréfier ses refus.
Différentiel (hook de `main` contre hook corrigé, corpus généré autour de parenthèses /
enveloppes / redirections, 6 218 commandes) : **57** verdicts changés, **0** `PASS → REFUS`, et
**57/57** vérifiées en **vrai bash** avec sentinelle synthétique : aucune n'imprime le marqueur.
Fuzz borné (graines 5331, 7, 42 ; 2 000 textes chacune, textes bash aléatoires autour des verbes,
des parenthèses et des redirections) : 481 verdicts `REFUS → PASS` au total, **0** où le shell lit
le sentinelle (dans la sortie **et** dans les fichiers du dossier scratch — une redirection
`&> out` y écrit ailleurs que sur stdout), **0** `PASS → REFUS`. Mesure témoin : 15 formes où le
shell lit (`(cat) < .env`, `(cat) 0< .env`, `( (cat) ) < .env`, `cat <(echo) .env`, …) restent
refusées avant et après. **Suite** : 61 assertions ajoutées (14 passes + 20 refus + 7 mutants ×
(ancre + node --check + bascule) + 3 témoins de temps) ; chaque mutant neutralisé fait basculer
son témoin. **Limites énoncées** : sous l'outil `PowerShell`, `python -c "print(len(nl) * 2)"`
reste refusé (le lexer n'y est pas Bash) ; `x=$(head) * 2`, `$(nl) * 2`, `ssh h "f(nl) * 2"`
restent refusés ; un travail ultérieur pourrait regarder le lexer d'un sous-shell **imbriqué**
hors des cas ci-dessus — hors de ce volet. **Temps** : 2 000 verbes coupés (32 Ko) : 55 ms sur
po-2027 contre 8 ms sur `main` (qui s'arrêtait au premier verbe) — la coupe lit chaque parenthèse
une fois, le coût reste linéaire.

**Non pris par ce volet.** Les deux autres familles de l'issue #5331 restent ouvertes : les formes
de la zone « guillemet » de #5288 (mécanisme différent : la `(` y ouvre une sous-expression citée
PowerShell) et les refus de formes PowerShell (`Write-Host (head) * 2` sous l'outil PowerShell).
Le cas `(cat) &> out < .env` est **déjà permis par `main`** : c'est un faux négatif pré-existant
(mesuré : le marqueur est écrit dans le fichier), hors du volet — le garde ne lit pas les
redirections de la liste d'un sous-shell ; porté séparément par **#5809** (section suivante).

**Cohabitation avec #5288 (fusion des deux volets).** `rx#5744` (#5331) et `rx#5754` (#5288) ont
touché le même appel de `scanSegment` : la fusion garde les **deux** règles. Les deux coupes ne se
cumulent pas — la plus resserrée l'emporte — et la coupe #5331 est calculée sur la borne **non
encore réduite** (sa garde de redirection doit voir la queue entière du segment). Sous une chaîne
non terminée (#5288), le segment est lu **entier** (fail closed) : la coupe #5331 ne s'y applique
pas. Les deux familles de témoins (coupe par parenthèse, état de citation) sont rejouées sur la
tête fusionnée.

## Redirection d'un verbe d'affichage dans une commande composée, et `&>` (#5809)

**Symptôme mesuré.** Issue #5809 (26/12) : `(cat) &> out.txt < .env` imprime le contenu du fichier et
le hook sort à `0`. Rejoué le 26/12 sur ce siège (vrai hook, charge `PreToolUse`, cible de synthèse,
vrai Git Bash) : le marqueur est écrit dans `out.txt` et la garde laisse passer. Sous bash, les
redirections écrites **après** la `)` qui ferme un sous-shell — ou `}`, `done`, `fi`, `esac` —
s'appliquent à la commande composée : son entrée standard est le fichier, et `cat` la lit.

**Repère.** Deux trous de même nature : la cible n'était dans le segment d'aucun verbe.

1. `segmentEnd` fermait le segment du verbe sur le `&` de `&>` (pris pour un séparateur de commande) :
   la redirection qui suivait était invisible, sous-shell ou pas — `cat &> out.txt < .env` lisait
   aussi. Même cause sur la duplication d'entrée : le `&` de `<&0` fermait le segment — `cat <&0 .env`
   lisait et passait sur `main`.
2. Un verbe sans opérande est suivi de `;`, de `)` ou du mot qui ferme le groupe ; la regarde de
   `VERB_HEAD` ne les accepte pas : le verbe n'était pas vu, et la redirection qui alimente son
   entrée standard restait invisible (`{ cat; } < .env`, `(cat; ) < .env`, `for … done`, `if … fi`,
   `case … esac`).

**La règle.** Les redirections qui suivent le mot qui **ferme** une commande composée sont lues comme
un segment **supplémentaire** de la commande, quand elle contient un verbe d'affichage qui **lit**
l'entrée standard du groupe. Ce segment passe par `scanSegment` : la cible y est classée et nommée
comme celle de n'importe quel autre verbe. `bashCompoundMap` parcourt le texte (guillemets,
commentaires, heredocs) : il relève les commandes composées avec leur région de redirection
(`compoundRedirects`) et les verbes d'affichage en **position de commande**.

- Le verbe est reconnu avec les **enveloppes de la passe principale** (`command`, `exec`, `env`,
  affectation, `time`, `!`, `sudo`, `timeout`, `nice`, `nohup`, `xargs`, `cmd /c`, PowerShell), depuis
  un guillemet ouvrant (`{ "cat"; }`), derrière un antislash collé (`{ \cat; }`), avec un chemin ou en
  majuscules (`{ /usr/bin/cat; }`, `{ CAT; }`) : même tête `VERB_HEAD_BODY`, même enveloppe, seule la
  regarde change — elle accepte aussi ce qui ferme la commande du verbe (`;`, `&`, `}`).
- `if`, `while`, `until` laissent le mot suivant en position de commande : `if cat; then …; fi < .env`,
  `while cat; do …; done < .env`. `case` non : `case x in cat) …` a `cat` pour motif.
- Un mot **sans partie littérale** (`$F`, `${F}`, `$1`, `"$F"`, `$(…)`) peut s'étendre à vide :
  `{ cat $F; } < .env` lit le fichier (`$F` vide) — il n'est pas compté comme opérande.
- Un corps d'accent grave ou de `$(…)` est du code (``{ echo `cat`; } < .env``, `{ echo $(cat); } < .env`) ;
  un commentaire `#` court jusqu'à la fin de ligne (`{ # cat` puis ` cat; } < .env`) ; un `#` dans une
  chaîne n'en est pas un.
- Une **mention** de `cmd` ou de PowerShell n'importe où dans le texte (un commentaire, par exemple)
  ne coupe plus la passe : `(cat) &> out.txt < .env # cmd` sortait à `0` quand la passe se taisait sur
  cette mention — contournement fermé. Le parcours lit en lexer bash (une chaîne citée est sautée) ;
  la région de redirection aussi.

**Constats de l'issue** (verdict du hook avant / après, lecture réelle du shell) :

| Forme | `main` | corrigé | shell |
|---|---|---|---|
| `(cat) &> out.txt < <cible>` | passe, **lit** | refus, cible nommée | lit |
| `(cat <cible>) &> out.txt` | refus | refus | lit |
| `cat <cible> &> out.txt` | refus | refus | lit |
| `(true) &>out.txt cat <cible>` | passe | passe | erreur de syntaxe (exit 2), rien n'est lu |
| `cat < <cible>` | refus | refus | lit |
| `(cat < <cible>)` | refus | refus | lit |
| `{ cat; } < <cible>` | passe, **lit** | refus | lit |
| `(cat) < <cible> > out.txt` | refus | refus | lit (sortie vers `out.txt`) |
| `cat <<< "$( < <cible> )"` | refus | refus | lit |
| `while read l; do echo "$l"; done < <cible>` | passe | passe (résidu, ci-dessous) | lit |
| `{ command cat; } < <cible>` | passe, **lit** | refus | lit |
| `{ cat $F; } < <cible>` | passe, **lit** | refus | lit (`$F` vide) |
| `if cat; then echo x; fi < <cible>` | passe, **lit** | refus | lit |
| `{ "cat"; } < <cible>` | passe, **lit** | refus | lit |
| `(cat) &> out.txt < <cible> # cmd` | passe, **lit** | refus | lit |
| `{ cat; } <&0 < <cible>` | passe, **lit** | refus | lit |

**Ce qui garde son verdict.**

- L'outil `Bash` seulement : sous PowerShell, `<` n'est pas un opérateur (`&>` non plus) — erreur
  d'analyse, rien n'est lu.
- Un verbe qui porte son **opérande de fichier** lit ce fichier, pas l'entrée standard du groupe :
  `{ cat a.txt; } < .env`, `{ cat "a.txt"; } < .env`, `{ cat -- a.txt; } < .env`,
  `{ cat $F.txt; } < .env` passent (mesurés en shell réel : rien n'est lu). Un drapeau (`-n`, `-ba`),
  un argument numérique (`-n 1`, `tail -n +1`) ou la cible d'une redirection propre du verbe
  (`cat > out.txt`) n'est pas un opérande ; `-`, `/dev/stdin` et `/dev/fd/0` demandent l'entrée
  standard : `{ cat a.txt -; } < .env` et `{ cat /dev/stdin; } < .env` sont refusés.
- Un **mot** qui suit les redirections est une erreur de syntaxe bash : la commande composée ne
  s'exécute pas — `(true) &>out.txt cat .env` reste à `0`.
- Un verbe en **argument**, en motif ou en commentaire ne compte pas : `{ echo cat; } < .env`,
  `{ echo "cat"; } < .env`, `{ echo do cat; } < .env`, `case x in cat) echo y;; esac < .env`,
  `{ echo hi; # cat` puis ` } < .env`.
- Heredoc (`<<`), here-string (`<<<`) et duplication de descripteur (`<&0`, `2>&1`) ne nomment pas de
  fichier.
- Les commandes d'usage courant mesurées dans le même passage (28 formes C1–C28 : groupes sans verbe
  d'affichage, `read`, `grep`, `cd`, boucles, `case`, `&>`, `< a.txt`, `npm run build`…) : aucun
  nouveau refus.

**Preuve.** Bloc `#5809` du fichier de test : **385 assertions** — refus (constat, voisins,
famille `&>`, groupes, enveloppes, opérandes dynamiques, commentaires), passes, résidus épinglés,
**21 mutants** (chacun : ancre présente, `node --check`, bascule de son témoin) et 8 témoins de temps
(borne 10 s). Suite complète du garde verte. Différentiel (hook de `main` contre hook corrigé, corpus
généré de 16 204 commandes : têtes composées × 24 queues × 7 cibles × 4 remplissages × 2 séparateurs) :
**3 968** verdicts changés, **0** `REFUS → PASS`, **0** exception ; **3 968/3 968** rejouées en vrai
bash avec sentinelle synthétique : **3 648 lisent** la cible, **320 sur-refus** (une cible nommée dans
le segment d'un verbe, lue ou non). Les 85 formes de la sonde I (enveloppes, guillemets, chemins,
casse, opérandes dynamiques, conditions, accents graves, commentaires, mentions de
`cmd`/PowerShell) : verdict attendu sur chaque, hors résidus mesurés.

**Sur-refus assumés** (refusés, la cible n'est pas lue en shell réel) : `while false; do cat; done < .env`
(le corps ne tourne pas), `{ cat < a.txt; } < .env` et `{ cat $(echo a.txt); } < .env` (le verbe a sa
propre source), `{ echo x | cat; } < .env` (le verbe lit le tube), `{ cat "$F"; } < .env` (`cat ""`
échoue), `{ head -c 5; } < .env` (lit cinq octets), `{ strings; } < .env` (absent du siège),
`{ ls | xargs cat; } < .env`, `{ echo a.txt | xargs -0 cat; } < .env`, `{ cmd //c type; } < .env`
(bash ne lit pas), `{ sudo cat; } < .env` (`sudo` absent) — même classe que les sur-refus déjà
assumés (une cible nommée dans le segment d'un verbe). `(cat notes.txt) < .env` reste au verdict de
`main` (sur-refus de la passe principale).

**Non pris** (mesurés le 26/12, vrai hook et vrai shell ; mêmes verdicts sur le hook de `main`) :

- `while read l; do echo "$l"; done < .env` — `read` et `echo` ne sont pas des verbes de la liste ;
- `f() { cat; }; f < .env`, `f() { cat; }; { f; } < .env` — le verbe est dans le corps d'une fonction,
  la redirection au site d'appel ;
- `{ eval cat; } < .env`, `eval cat < .env`, `{ eval 'cat'; } < .env`, `(eval cat) < .env`,
  `{ sh -c cat; } < .env`, `sh -c cat < .env`, `{ bash -c cat; } < .env` — enveloppes non listées ;
- `{ C=cat; $C; } < .env` — variable comme commande ;
- une **option** sur une enveloppe listée : `{ sudo -n cat; } < .env`, `{ command -p cat; } < .env`,
  `{ env -i cat; } < .env`, `{ nice -n 5 cat; } < .env` passent — et la forme simple passe aussi
  dans la passe principale (`sudo -n cat < .env` : même verdict des deux hooks). La grammaire des
  enveloppes est partagée ; rien n'est changé ici.

**Temps.** Le parcours lit le texte une fois. Vrai hook (processus node complet, médiane de 3
passages), commandes de 44–84 Ko :

| Forme (× 2 000 ou 2 000 − 1) | `main` | corrigé |
|---|---|---|
| `{ cat a.txt; } < notes.txt` (58 Ko) | 144 ms | 166 ms |
| `(cat) &> out.txt < notes.txt` (58 Ko) | 143 ms | 173 ms |
| `case x in x) cat a.txt;; esac < notes.txt` (84 Ko) | 163 ms | 189 ms |
| `{ cat; } < notes.txt` (56 Ko) | 124 ms | 140 ms |
| `cat <&0 notes.txt` (44 Ko) | 134 ms | 154 ms |
| `(echo hi; cat a.txt)` (44 Ko) | 153 ms | 168 ms |
| 1 999 × `{ cat; } < notes.txt` puis la cible | 126 ms (exit 0) | 131 ms (exit 2) |

Bornes de la suite : 10 s par témoin, 8 témoins de temps verts. Aucune signature publique ne change ;
la passe est additive (le différentiel ne montre aucun `REFUS → PASS`).

## Guillemet double dans le corps d'un here-document, et cible citée d'une commande composée (#5331, volet `heredoc-dquote`)

**Symptôme mesuré.** Commentaire ai-01 du 25/12 (10:50Z) : sur 534 formes générées, **35** lisaient le
fichier et étaient acceptées (exit 0) sur `main` ; toutes ont deux traits : la substitution est
`"$(…)"`, et le corps du here-document porte un nombre **impair** de `"`. Le délimiteur n'y fait
rien (`<<A`, `<<-A`, `<<'A'`, `<<"A"`, `<<\A`). Forme la plus courte, rejouée le 27/12 au vrai hook
(charge PreToolUse) et en vrai Git Bash (cible synthétique à sentinelle) : `cat "$(echo <<A` +
fin de ligne + `"x` + fin de ligne + `A` + fin de ligne + `)" .env` — le marqueur est imprimé, le
garde répondait exit 0. **Cause** : le corps d'un here-document est **littéral** pour bash, le `"`
qu'il porte ne ferme rien. Le lecteur à pile (`stripComments`) lisait juste ; le lecteur **à plat**
du segment du verbe (`segmentEnd`) fermait la chaîne sur le `"x` du corps, puis coupait le segment
sur la fin de ligne qui suivait : la cible était sortie du segment. La seconde forme est la
**remarque de la revue de rx#5838** : `{ cat; } < "a b/.env"` imprimait le marqueur et passait —
le mot de la redirection était coupé à son premier blanc (`compoundRedirects`, `wordEnd`), le reste
devenait un mot perdu et la commande composée était abandonnée comme erreur de syntaxe.

**Correctif.** (1) Les étendues des chaînes doubles **lues depuis l'origine** — les contextes
enregistrés par `stripComments`, clé = indice du guillemet ouvrant — sont remises au lecteur du
segment (`scanSegment` → `segmentEnd`) pour l'outil `Bash` **seulement**, dans **toutes** les zones
(texte qui mentionne cmd, argument `cmd.exe`, argument PowerShell cité). Une chaîne double s'arrête
à l'étendue enregistrée, quel que soit le guillemet rencontré dans le corps. Hors de l'outil
`Bash`, le lecteur à plat reste seul ; une chaîne non terminée (coupe #5288) ou un indice sans
contexte garde la lecture à plat. Au-delà de 256 opérateurs de here-document, `stripComments`
s'abstient et le texte est lu en entier : `main` laisse encore passer `256 × benin puis la cible`
(mesuré en boîte blanche le 27/12, 257 here-docs), le corrigé refuse ; à 255 (256 opérateurs avec la
cible) les deux refusent. (2) `wordEnd` de `compoundRedirects` suit un guillemet jusqu'à sa
fermeture (`bashSkipQuoted`) : `"a b/.env"` et `'a b/.env'` sont **un** mot ; un blanc échappé aussi
(`a\ b/.env`). `skipRedirectWord` est inchangé. Aucune signature publique ne change : `segmentEnd`
et `scanSegment` reçoivent un paramètre de plus, optionnel.

**Mesures.** Famille de 660 formes (5 délimiteurs × 11 corps × 2 commandes internes × 6 positions de
l'opérande ; cible `.env`), chacune rejouée en vrai Git Bash avec sentinelle — **660 lues** :

| Témoin (660 formes, toutes lues) | `main` | corrigé |
|---|---|---|
| lisent, acceptées (exit 0) | 160 | 0 |
| lisent, refusées (exit 2) | 500 | 660 |
| `passe → REFUS` | — | 160 |
| `REFUS → passe` | — | **0** |

Sonde de 56 formes écrites à la main (A1–A24 : here-document, délimiteurs, zones ; B1–B19 : cible
citée d'une commande composée ; C1–C13 : zones `cmd`/PowerShell, noms à blanc, accents graves) :

| Issue (56 formes) | `main` | corrigé |
|---|---|---|
| 30 lues : passe → refus | passe | REFUS |
| 15 lues : refusées des deux côtés | REFUS | REFUS |
| 8 non lues : passent des deux côtés | passe | passe |
| 1 non lue : passe → refus (sur-refus A24) | passe | REFUS |
| 2 non lues : refusées des deux côtés (C8, C9) | REFUS | REFUS |

**Différentiel et fuzz** (hook de `main` contre hook corrigé, graines 5331, 7, 42 ; 2 000 gabarits +
500 soupes par graine, boucles de zones) : **8 458** textes distincts, accord **7 716** (refus
1 057, passe 6 659) ; bascules **`REFUS → passe` : 0** (0 lue en vrai bash) ; bascules
`passe → REFUS` : 742, dont **622 lisent** la cible en vrai bash et **120 sur-refus** ; 0 timeout.
Les 120 sur-refus : cible à nom à blanc absent (78 — `" .env"`, `"x .env"` : bash cherche un fichier
de ce nom, absent), boucle `while false` jamais exécutée (24), cible relative après `cd` (12),
erreur de syntaxe bash dans un here-document imbriqué (6).

**Ce qui garde son verdict de `main`** (refusés avant et après — épine dorsale du bloc `KEEP`) :
cible **avant** la substitution (`cat .env "$(…)"`) ; commande séparée après (`echo "$(…)"; cat
.env`) ; corps **sans** guillemet ou à nombre **pair** de guillemets, corps `\"x` ou `'x` ;
les autres porteurs — `<(…)`, `${x:-$(…)}`, substitution sans guillemets, accent grave,
`cmd //c "type $(…) .env"`, `powershell -Command "Get-Content $(…) .env"` ; `(cat) < "a b/.env"`,
`cat < "a b/.env"` (commande simple) et `(cat) < "a b/.env" &> out.txt`, déjà refusés. Passent :
cible bénigne (`a.txt`), `echo "$(…)"`, `{ echo hi; } < "a b/.env"` (`echo` ne lit pas l'entrée),
`{ cat a.txt; } < "a b/.env"` (opérande propre), `{ cat; } < "a b/.env" extra` (erreur de syntaxe
bash), `{ cat; } < "a b/notes.txt" > "out 1.txt"`, `cmd //c "type $(…) a.txt"`.

**Preuve.** Bloc `#5331` (volet `heredoc-dquote`) du fichier de test : **136 assertions** — 50 refus
(H1–H15 here-document, Z1–Z7 zones, R1–R11 cible citée, 15 verdicts de `main` épinglés, 2 sur-refus
mesurés), **11 passes**, **5 mutants** (chacun : ancre présente, `node --check`, bascule de son
témoin — `etendues`, `fermeture`, `zone-cmd`, `cible-citee`, `blanc-echappe`) et 5 témoins de temps
(deux assertions chacun : verdict et borne 10 s). Suite complète du garde : **3 996 assertions**,
ALL GREEN.

**Sur-refus assumés.** `cat "$(echo <<A` … `) .env"` (A24) : la cible est **dans** la chaîne —
bash cherche un fichier nommé «  .env » (blanc en tête, absent) ; cohérent avec `cat " .env"`,
déjà refusé par `main`. Les 120 sur-refus du différentiel (ci-dessus) sont de même famille : le
nom que bash chercherait est celui que le garde classe.

**Temps.** Vrai hook (processus node complet, médiane de 3 passages), commandes de 44–66 Ko :

| Forme (× 2 000 ou 2 000 − 1) | `main` | corrigé |
|---|---|---|
| 2 000 × `cat "$(…)" a.txt` (60 Ko) | 235 ms | 270 ms |
| 2 000 × `{ cat a.txt; } < "a b/notes.txt"` (66 Ko) | 193 ms | 196 ms |
| 2 000 × `{ cat; } < notes.txt` (56 Ko) | 150 ms | 184 ms |
| 2 000 × `cat <&0 notes.txt` (44 Ko) | 162 ms | 172 ms |
| 1 999 × `cat "$(…)" a.txt` puis la cible (60 Ko, 2 000 here-docs : lecteur au-delà de 256, s'abstient) | 219 ms (exit 2) | 224 ms (exit 2) |
| 1 999 × `{ cat a.txt; } < "a b/notes.txt"` puis `{ cat; } < "a b/.env"` (66 Ko) | 166 ms (exit 0) | 158 ms (exit 2) |
| 200 × `cat "$(…)" a.txt` puis la cible (6 Ko) | 133 ms (exit 0) | 109 ms (exit 2) |

En boîte blanche (`scanCommand`, même processus) : 60 Ko bénin 129 ms corrigé contre 133 ms `main` —
une seule passe sur les contextes, coût linéaire. Bornes de la suite : 10 s par témoin, 5 témoins
de temps verts.

---

## Une source de pipeline **bornée** libère le verbe nourri (#5331, volet `pipeline-borné`)

**Constat.** `myia-ai-01` (Maintenance) mesure le 27/12 (23:49Z et 23:54Z) deux formes **refusées
sans lecture** par la famille 4 (verbe d'affichage nourri par un pipeline) : ni la cible ni aucun
fichier de clés n'est nommé, et rien n'est lu.

```powershell
Get-ChildItem "$ad\*.alert" -ErrorAction SilentlyContinue | Where-Object { $_.Name -notmatch '^(sidecar-loopback|wsl-gpu-layer)\.' } |
  ForEach-Object { "{0} (ecrit {1:MM-dd HH:mm}) : {2}" -f $_.Name, $_.LastWriteTime, (Get-Content $_.FullName -Tail 1) }
```

```powershell
Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' -ErrorAction SilentlyContinue | ForEach-Object {
    $p = Get-ItemProperty $_.PSPath
}
```

Les deux extraits du skill de tick de la flotte Maintenance (`…1c+1d` et `…2j`) sont refusés tels
quels sur ce siège ; la correction `jsboige/Maintenance#719` (fusionnée le 28/12 12:03Z) réécrit
ces deux formes dans le skill.

**Règle.** Le refus de la famille 4 est **levé** quand les deux conditions sont réunies :

1. **La source borne les noms qu'elle produit.** Deux sources le font :
   - l'**énumération d'un joker** dont le dernier segment porte un joker qui n'atteint **aucun nom
     canonique** de fichier de clés (`.env`, `.env.local`, `.claude.json`, `credentials.json`,
     `settings.json`, `config.json`) — la même règle que celle qui vaut pour une lecture explicite
     de ce chemin : `gci "$ad\*.alert"` est borné, `gci "$ad\*"` ne l'est pas (il atteint `.env`),
     `gci "$ad\*.json"` ne l'est pas non plus (il atteint `credentials.json`) ;
   - le **registre** (`HKCU:`, `HKLM:`, `Registry::`, `HKEY_*`) : les objets énumérés sont des
     **clés**, pas des fichiers.
   Ne borne pas : un dossier (`gci C:\logs` énumère son **contenu**, de noms libres), un chemin sans
   joker (`gci $ad`), une option qui élargit l'énumération (`-Recurse`, `-Filter`, `-Include`,
   `-Exclude`, `-FollowSymlink`), plusieurs chemins, aucun chemin (`gci` → le dossier courant), et
   toute source remplacée en cours de chaîne par une source non bornée.
2. **L'opérande est l'objet du pipeline** : `$_`, `$PSItem`, avec ou sans membre
   (`$_.FullName`, `$_.PSPath`, `$_.Name`, `$_.PSChildName`). Pour une source **registre**, le membre
   doit garder l'espace de noms (`$_.FullName`, `$_.PSPath`) : un nom nu serait résolu contre le
   dossier courant.

Un étage qui ne fait que **filtrer ou ordonner** (`Where-Object`, `Sort-Object`) ne change pas les
objets : la source reste la même. Tout autre étage (`Select-Object`, `ForEach-Object` dont le corps
produit autre chose) annule la borne.

La lecture qui en résulte est **celle d'un nom que la garde autorise déjà à lire explicitement** :
c'est l'invariant, et il est vérifiable.

**Ce qui reste refusé** (contre-épreuves, mesurées) : `gci "$ad\*" | ForEach-Object { Get-Content
$_.FullName }` (le joker atteint `.env`), `gci -Force | ForEach-Object { Get-Content $_.FullName }`
(dossier courant), `gci "$ad\*.alert" | ForEach-Object { Get-Content "$env:USERPROFILE\.env" }`
(opérande littéral — refus par la règle des cibles nommées), `gci "$ad\*.alert" -Recurse | …`
(énumération élargie), `gci 'HKCU:\Software\X' | ForEach-Object { Get-Content $_.Name }` (nom nu
résolu contre le dossier courant), `gci "$ad\*.alert" | Get-Content` (verbe sans opérande).

**Mesure en shell réel** (28/12, ce siège, fixture synthétique : un `x.alert` bénin et un `.env`
factice au marqueur `SENTINEL`, PowerShell 5.1 **et** 7) :

| Forme | Sortie mesurée | Marqueur `SENTINEL` visible |
|---|---|---|
| forme 1 (glob borné + `$_ .FullName`) | `ALERT-LINE-1` | **non** |
| contre-épreuve `gci "$dir\*" \| ForEach-Object { Get-Content $_.FullName }` | contenu du `.env` | **oui** — le refus est justifié |
| forme 2 (registre + `$_ .PSPath`) | 2 entrées `Lxss`, aucun fichier | **non** |
| contre-épreuve registre + `$_ .Name` | « chemin introuvable » (le nom nu est relatif) | non — mais la garantie ne tient pas, d'où le refus |

**Différentiel** (`main` contre la forme corrigée, 756 commandes générées : 14 sources × 6 chaînes
d'étages × 9 formes de verbe) : **88 verdicts différents, tous `REFUS → passe`**. Les sources
concernées sont exactement les quatre sources bornées (`*.alert`, `*.log`, `Get-ChildItem
"$ad\*.alert" -ErrorAction SilentlyContinue`, `HKCU:\Software\X`) ; **0** changement sur une source
non bornée (`*`, `*.env*`, `-Recurse`, dossier, variable, `(gci)`) et **0** changement sans
opérande pipeline.

**Preuve.** 15 assertions ajoutées à la suite du garde (5 passes, 10 refus) ; suite complète :
**4 011 assertions**, ALL GREEN (3 996 avant).

**Lisibilité.** Le refus nomme désormais sa famille : `verbe d'affichage nourri par un pipeline de
fichiers` (au lieu du « fichier de cles » de la branche par défaut) et `verbe d'affichage à opérande
dynamique`. L'agent qui reçoit le message ne cherche plus un secret que sa commande ne nomme pas.

**Limite assumée.** La borne repose sur les **noms canoniques** que la garde connaît (`.env`,
`.env.local`, `.claude.json`, `credentials.json`, `settings.json`, `config.json`). Un joker qui
n'atteint aucun de ces noms est tenu pour borné : `*.alert` est donc accepté, alors qu'un fichier
`\.env.alert` existe peut-être. C'est la **même** convention que celle de la garde pour les jokers
(`GLOB_CANON`) — la lecture explicite de `*.alert` est déjà autorisée.

## Revue ai-01 du 30/12 (rx#5989) : les quatre corrections, et ce qui a été mesuré

La revue de `myia-ai-01` sur la PR #5989 (`CHANGES_REQUESTED`, 30/12 20:07Z, tête `925066bb`) pose
quatre points ; la revue d'Hermes (`clusterManager-Myia`, `COMMENTED`) en pose deux, sans point
bloquant. Ce que la correction a changé, et **ce qui a été mesuré** pour le dire.

### Point 1 — une lecture refusée hier passait aujourd'hui

**Le constat.** Sous l'outil PowerShell, `iex 'return gc <cible>'`, `iex "return cat <cible>"`,
`Invoke-Expression "return Get-Content <cible>"`, `& ([scriptblock]::Create('return gc <cible>'))`,
`iex 'throw gc <cible>'` et `& 'C:/Program Files/Git/bin/bash.exe' -c 'if cat <cible>; then :; fi'`
passaient (code 0) ; le commentaire et la doc disaient le contraire (« `return` et `throw` échouent
hors fonction », « rien, même exécuté »). Mesuré pour de vrai avec une valeur témoin, sous `pwsh`
et sous 5.1 : `return` et `throw` **affichent le contenu**.

**La correction.** Le refus d'une chaîne dont le texte ressemble à un verbe d'affichage est levé
**seulement** quand la chaîne est l'**argument d'une commande d'affichage** (`Write-Host`,
`Write-Output`, `echo`) — règle **positionnelle**, jamais lexicale (voir « La chaîne est l'argument
d'un appel d'affichage »). Une chaîne donnée à `iex`, `Invoke-Expression`, `[scriptblock]::Create`,
`bash -c`, `pwsh -c` est du **code** : elle garde son refus.

**La mesure.** 153 formes jouées contre la garde corrigée : **153/153** au verdict attendu (11 du
point 1 ; 68 consommateurs — tubes, `$r = …`, `-OutVariable`, `-InformationVariable`, redirection,
`ForEach-Object`, `2>&1`, `Tee-Object` — ; 4 de première position ; 5 non-affichage ; 18 levées ;
20 de `sort` ; 24 de la règle de pipeline). Une seconde campagne de 20 formes (guillemet double et
antislash, here-strings, `$PSDefaultParameterValues`) : **20/20**, et **aucune** forme que `main`
refusait ne passe. Témoin en vrai shell (60 formes × PowerShell 5.1.26100 et pwsh 7, sentinelle
`SENTINEL5331`, fichier `.env` fictif) : **19** formes lèvent (sentinelle absente dans les deux
moteurs), **25** lisent le fichier sous 5.1 et **27** sous pwsh 7 (sentinelle présente), le reste —
**16** et **14** — sont des **sur-refus bornés** (refusés, et **rien n'est lu**). Deux formes
dépendent du moteur : le `|` en tête de ligne suivante lit sous pwsh 7 et pas sous 5.1, le
here-string lit sous 5.1 et pas sous pwsh 7 — la garde refuse les deux.

### Point 2 — des commandes courantes sans aucun secret étaient refusées

**Le constat.** `Get-ChildItem | sort Name`, `ls | sort Name`, `Get-ChildItem | sort
LastWriteTime -Descending | select -First 5` et `Get-ChildItem *.csv | Import-Csv` sortaient 2.
Sous PowerShell, `sort` est l'alias de `Sort-Object` : il **ordonne des objets**, il ne lit aucun
fichier.

**La correction.** `sort` **nu** n'est plus un verbe d'affichage sous l'outil PowerShell ; il le
reste sous Bash (`sort <fichier>` lit) et derrière une chaîne `cmd.exe` (`cmd /c sort <cible>` : le
`SORT` de cmd.exe affiche le fichier). `sort.exe` et un chemin complet restent des verbes sous les
deux outils ; un `sort` **dans une chaîne** n'en est pas un.

**L'écart assumé.** `Import-Csv` et `Format-Hex` **restent** dans la règle du pipeline, alors que la
directive (b) de la revue demandait de ne pas y faire entrer les nouveaux verbes. Mesuré en vrai
shell (30/12, ce siège, 5.1 et pwsh 7) : `Get-ChildItem <dossier> | Format-Hex` **affiche** le
contenu (sentinelle présente), et `Import-Csv` sur un `.env` de **deux lignes** **affiche** la
ligne d'en-tête et l'enregistrement (la première ligne du fichier devient l'en-tête, les suivantes
des enregistrements) ; sur un `.env` d'une seule ligne, l'affichage est vide. La directive ferait
donc passer des formes qui **lisent et affichent** : la mesure l'emporte, et l'écart est déclaré
ici et dans la réponse à la revue.

### Point 3 — les contre-exemples ne testaient rien

Les contre-exemples de `D5331_NEIGHBOURS_PASS` passaient l'outil `"bash"` **en minuscules**, que la
garde ignore : `bash` + `cat <cible>` rendait 0 aussi. Les quinze noms d'outil sont désormais
`"Bash"`, et deux témoins qui **refusent** sous le nom exact (`cat <cible>` et
`Get-Content <cible>`) sont ajoutés — sans eux, une garde qui ne refuse plus rien passerait la
campagne.

### Point 4 — le corps de la PR

Le corps rangeait comme « ouvertes » sept formes que le code refuse déjà, et il se disait « volet 1 »
tout en portant `Closes #5331`. Corrigé dans le corps de la PR.

### Le différentiel sur le corpus de la revue

Rejeu des **192** formes du corpus de la revue, **le même outil** pour chaque forme, garde de
`main` (`4d0e60d7`) contre garde corrigée : **12 verdicts REFUS → passe** — exactement les douze
chaînes `Write-Host '… type .env'` (la treizième, `Write-Host a=type .env`, passait déjà) — et
**36 verdicts PASSE → REFUS** (les 27 formes de la revue et les 9 programmes de la décision
d'ai-01, `sort .env` compté sous Bash, où il lit). **Aucun** changement d'outil, **aucun** autre
verdict.

**Suite.** 4 139 assertions, ALL GREEN.

### Le 31/12 : rejeu sur les commandes réelles de la flotte

Les 310 839 commandes Bash et PowerShell de sept jours, lues dans le store, repassées par `main` et
par cette branche : **deux** changent de verdict, toutes deux de passe à refus.

- `base64 <cible> | base64 -d` **affiche** le fichier : le refus est juste.
- `diff <(sed 's/=.*//' a/<cible> | sort) <(sed 's/=.*//' b/<cible> | sort)` compare les **noms** de
  deux fichiers et ne montre aucune valeur : le refus était faux. `sort` prenait pour opérande la
  substitution écrite **après** la `)` qui le ferme.

**La règle.** Un programme ajouté le 30/12, nourri par un tube et fermé par une `)`, n'a pas pour
opérandes les `<( … )` qui suivent (`pipeFilterTail`). Restent refusés : `sort <cible>` dans une
substitution, un opérande de la commande extérieure (`comm <(… | sort) <cible>`), une redirection, et
tout ce que `main` refusait (`cat <(… | head) <(sed … <cible>)`).

**Reste refusé à tort**, comme `cat <(sed … <cible>)` sur `main` : `sort <(sed 's/=.*//' <cible>)`. La
forme `sed 's/=.*//' <cible> | sort` passe.

**Tirage** : 20 000 commandes fabriquées avec ces formes. Aucune que `main` refusait ne passe ;
1 543 refus de la version précédente sont levés, dont 500 exécutés dans Bash :
99 montrent une valeur, **toutes** par une partie que la règle ne touche pas (`&& sed 1p <cible>`)
et que `main` laisse passer. **Limite, comme sur `main`** : une substitution qui affiche, écrite après
une première qui contient un tube, passe — `head <(cat x | tac) <(sed 's/)//' <cible>)`.

## L'environnement utilisateur (registre) et l'environnement du processus (#5912)

Mesure du 28/12 (issue #5912) : les huit formes de l'issue passaient — `Get-ItemProperty
HKCU:\Environment`, `Get-ItemProperty -Path 'HKCU:\Environment'`, `gci HKCU:\ | % { Get-ItemProperty
$_.PSPath }`, `reg query HKCU\Environment`, `[Environment]::GetEnvironmentVariables('User')`,
`Get-ChildItem Env:`, et sous Bash `env`, `printenv`. La garde refusait les fichiers de clés depuis
#5047, pas l'environnement : il vit aussi dans le registre (`HKCU:\Environment` pour l'utilisateur,
`HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment` pour la machine) et, pour le
processus, derrière le lecteur `Env:` et les programmes `env`/`printenv`.

### Ce que chaque forme rend vraiment (mesure, PowerShell 5.1.26100 et pwsh 7)

Mesuré le 31/12 sur ce siège, clé synthétique `HKCU:\Software\rx5912-probe-5912` avec une valeur
sentinelle (clé supprimée après) et `$env:RX5912_TESTVAR` en processus ; les deux moteurs rendent le
même verdict.

| Forme | Ce qui sort | Verdict |
|---|---|---|
| `Get-ItemProperty <clé>` / `-Path <clé>` / `gp <clé>` | **toutes les valeurs** | **refus** (`env-registry`) |
| `Get-Item <clé>` / `gi <clé>` | **toutes les valeurs** (le fournisseur expose les valeurs comme propriétés de l'objet clé) | **refus** (`env-registry`) |
| `Get-ChildItem <clé>` / `gci <clé>` | rien (la clé n'a pas de sous-clé) | passe |
| `Get-ItemProperty <clé> -Name <NOM>`, `Get-ItemPropertyValue <clé> -Name <NOM>` | une valeur | passe si le nom est sans secret ; `env-named` sinon |
| `(Get-ItemProperty <clé>).PSObject.Properties.Name` | les **noms** seuls | passe |
| `(Get-ItemProperty <clé>).PSObject.Properties \| Select-Object -ExpandProperty Name` | les **noms** seuls | passe |
| `Get-ChildItem Env:` / `gci Env:` / `dir Env:` / `ls Env:` / `Get-Item Env:` | **tout** l'environnement du processus | **refus** (`env-process`) |
| `Get-ChildItem Env: -Name` / `gci Env: -Name` | les **noms** seuls | passe |
| `Get-Item Env:<NOM>` / `Get-ChildItem Env:<NOM>` | **une valeur** | passe si nom sans secret ; `env-named` sinon |
| `Get-ItemProperty Env:` / `Get-ItemProperty Env: -Name X` | rien (0 caractère mesuré) | passe |
| `[Environment]::GetEnvironmentVariables(...)` | **tout** | **refus** (`env-process`) |
| `[Environment]::GetEnvironmentVariable('<NOM>')` | une valeur | passe si nom sans secret ; `env-named` sinon |
| `$env:<NOM>` | une valeur | passe si nom sans secret ; `env-named` sinon ; une **affectation** `$env:X = …` passe |
| `gc Env:<NOM>` / `Get-Content Env:<NOM>` / `type` / `cat` | **la valeur** de la variable (mesuré : sentinelle rendue) | passe si nom sans secret ; `env-named` sinon |
| `gc Env:*` / `gc Env:RX*` | les valeurs des variables qui correspondent | **refus** (`env-process`) |
| `gc Env:` / `gc <clé de registre>` | erreur (« chemin invalide » / `IContentCmdletProvider` non implémenté) | passe |
| `reg query <clé>` | **toutes les valeurs** | **refus** (`env-registry`) |
| `reg query <clé> /v <NOM>` | une valeur | passe si nom sans secret ; `env-named` sinon |
| `reg query <clé> /ve` | la valeur par défaut | passe |
| `reg query <clé> /s` ou `/f` | des valeurs | **refus** (`env-registry`) |
| `reg query HKCU:\ /s` (ancêtre) | les valeurs des sous-clés, dont `Environment` | **refus** ; sans `/s` ni `/f` : passe |
| `env` / `printenv` nus | **tout** l'environnement du processus | **refus** (`env-process`) |
| `env \| cut -s -d= -f1`, `printenv \| cut -s -d= -f1` | les **noms** seuls | passe |
| `printenv <NOM>` | une valeur | passe si nom sans secret ; `env-named` sinon |
| `env <commande>` (`env -u HOME echo hi`, `env -i echo hi`, `/usr/bin/env echo hi`, `env FOO=1 printenv ORGAN_ENV_FILE`) | une commande, pas un vidage | passe |

Sous Bash, `reg query HKCU\Environment` **non cité** n'est pas une lecture : bash consomme
l'antislash avant `reg.exe` (qui reçoit `HKCUEnvironment` et échoue). La forme réelle est citée,
`reg query 'HKCU\Environment'` — refusée. Le corpus de test garde la forme non citée comme passe.

### Un littéral affiché n'est pas une commande (#5912, volet `env-label`)

Un alias de cmdlet lu **dans** un littéral plus long n'est pas un verbe : le libellé
`'--- parent dir of RSM env:'` contient `dir` (alias de `Get-ChildItem`) ; pris pour un verbe,
il commandait la lecture du lecteur `Env:` et le libellé était **refusé à tort**
(`env-process`) — mesure po-2024 du 01/01.

La règle est décidée par la **position** du littéral, jamais par le fait qu'il soit cité :

- le littéral est **affiché** — rien de son contenu n'exécute — quand il est l'argument d'une
  commande d'affichage (`Write-Host`, `Write-Output`, `echo` ; règle #5331) **ou** quand
  l'énoncé est fait du littéral **seul** : il s'affiche alors, comme `Write-Output` le ferait ;
- « seul » se juge sur l'énoncé, pas sur la ligne : un groupe encore ouvert devant lui (`$c = @(`,
  `iex (`, `function f {`) en prend la valeur, et une ligne qui finit par `=`, `,`, `+`, `&`, un
  accent grave ou un opérateur (`-f`, `-join`) se poursuit sur la suivante. Ces formes restent
  **refusées** (24 formes mesurées le 02/01 : sans ces deux bornes, la règle les laissait passer) ;
- le littéral est du **code** dans tous les autres cas : donné à `iex`, `Invoke-Expression`,
  `[scriptblock]::Create`, `Start-Process`, dans une sous-expression `$( … )`, ou cité comme nom
  de commande avec son module. Ces formes restent **refusées** (mesure ai-01 du 02/01, 24 formes
  des deux côtés) ;
- **bornes** : le verbe doit être le **premier mot** du contenu — une chaîne dont le contenu
  commence par un verbe *peut* être un corps de commande (`iex 'dir env:'`), elle n'est donc pas
  levée, même affichée ; le verbe ne doit pas être dans une sous-expression (`$( … )` est du
  code) ; la chaîne doit être au niveau du code.

Un vrai lecteur s'écrit `Env:` ou `Env:\` **au début de l'opérande** : `Get-ChildItem 'Env:'`,
`Get-ChildItem "Env:$n"` et `Get-ChildItem 'Env:*'` restent refusés, et la lecture **affichée**
d'une variable au nom de secret aussi.

### La règle

- **Un affichage de toutes les valeurs** est refusé ; **une lecture nommée** dont le nom ne ressemble
  pas à un secret passe (l'organe de #4901 lit `ORGAN_ENV_FILE`) ; **une forme qui ne donne que les
  noms** passe.
- **Nom de secret** : un mot entier `KEY`, `KEYS`, `TOKEN`, `TOKENS`, `SECRET`, `SECRETS`,
  `PASSWORD`, `PASSWORDS`, `PASSWD`, `CREDENTIAL`, `CREDENTIALS`, `AUTH`, `COOKIE`, `COOKIES`,
  `SIGNATURE`, ou un mot qui se termine par l'un d'eux (`APIKEY`, `MYTOKEN`). `ORGAN_ENV_FILE`,
  `USERPROFILE`, `PATH`, `APPDATA`, `COMSPEC` restent bénins. Depuis le 31/12, aussi `HEADERS`, `DSN`
  et les adresses de base (`…_PG_URL`, `DATABASE_URL`, `CONNECTION_STRING`…). Un tel nom est refusé **même en
  lecture nommée** (`$env:<NOM>`, `-Name <NOM>`, `printenv <NOM>`, `/v <NOM>`, `gc Env:<NOM>`) ;
  le motif de refus donne les formes de présence et de longueur, en Bash et en PowerShell.
- **Opérateur dynamique sur le registre** (`gci HKCU:\ | % { Get-ItemProperty $_.PSPath }`) : refusé
  quand un jeton du texte est la clé d'environnement ou un **ancêtre** sans joker (`HKCU:`,
  `HKCU:\`, `HKLM:\SYSTEM\…\Session Manager`). Une énumération d'une autre branche
  (`Get-ChildItem HKLM:\Software\…\Uninstall | ForEach-Object { Get-ItemProperty $_.PSPath }`,
  ordinaire) reste un passe.
- **Nom dynamique sur `Env:`** (`gc Env:$n`, `Get-Item Env:$n`) : refusé (`env-process`) — on ne
  sait pas ce qui est lu.
- Le **motif de refus** nomme la famille (`l'environnement utilisateur du registre
  (HKCU:\Environment)`, `l'environnement du processus (Env:, env, printenv)`, `variable
  d'environnement au nom ressemblant a un secret`) et donne les formes sures : les noms seuls
  (`(Get-ItemProperty HKCU:\Environment).PSObject.Properties.Name`, `Get-ChildItem Env: -Name`,
  `env | cut -s -d= -f1`), une variable au nom sans secret (`-Name <NOM>`, `printenv <NOM>`,
  `$env:<NOM>`). Il ne recopie ni la valeur ni le nom tapé.

### Où vit le code

`scanEnvDump(text, tool, d)` dans `scripts/hooks/guard-credential-read.js`, appelé par
`scanCommandText` après `scanDotNetReads` : `scanPsEnvText` (outil PowerShell seulement :
`$env:`, `[Environment]::Get…`, verbes d'objet — lexer PowerShell, antislash littéral),
`scanRegQuery` (Bash via `bashWords`/`dockerStages`, PowerShell via `psWordItems`),
`scanHostEnvProgram` (`env`/`printenv` nus, Bash, avec relecture des substitutions comme
`scanContainerEnv`). Trois familles de hits : `env-registry`, `env-process`, `env-named`.

### Limites déclarées

- **`cmd /c reg query …`** : non couvert (le `reg` y est argument de `cmd`, pas en position de
  commande) ; forme peu usuelle depuis PowerShell ou Bash.
- **Variables lues par un autre outil** (`wmic`, `python -c "import os; print(os.environ)"`,
  `[IO.File]::ReadAllText($env:X)`) : hors périmètre de ce volet — la garde ne voit que le
  vocabulaire mesuré ici.
- **Sous l'outil Bash**, `$GITHUB_TOKEN` / `${GITHUB_TOKEN}` : lus depuis le 31/12 (voir § « Les
  formes qui affichaient encore la valeur »).
- Le refus de `Get-ItemPropertyValue <clé>` **sans** `-Name` (qui échoue en vrai, paramètre
  obligatoire) est un fail-closed assumé.
- **Le lecteur `Env:` nu, famille « contenu »** (`gc`, `Get-Content`, `type`, `cat`) : dans le
  modèle de la garde, seule la famille « enfants » (`dir`, `ls`, `gci`) lit le lecteur `Env:` —
  la mesure du garde note que `Env:` nu **échoue** dans le shell pour la famille « contenu ».
  `gc env:` et `'gc env:'` ne sont donc pas refusés (mesure du 02/01, vrai hook, identique sur
  `main`). Étendre cette famille changerait aussi la forme **au niveau du code** : c'est une
  décision de revue, pas du volet `env-label`.

### Mesures de validation (31/12)

- **Corpus étendu** `rx5912-extended.js` (processus réels, 101 formes attendues D/P) : **101/101
  conformes** — les six formes PowerShell et les huit formes Bash de l'issue refusées, les formes
  sûres et le voisinage (`env -u HOME echo hi`, `env -i echo hi`, `/usr/bin/env echo hi`, `go env`)
  passent ; `cat .env` reste refusé (famille `.env`).
- **Différentiel sur le corpus de la revue #5331** (192 formes, `5331-replay.js` sur la garde de
  `wt/5331-guard` `3170fed9` contre la garde corrigée) : **0 changement de verdict**, 0 changement
  d'outil. Un premier passage refusait `E=/usr/bin/env; $E cat .env` (T-029) : l'affectation était
  prise pour le programme — corrigé (un mot `NOM=…` n'est jamais le programme).
- **Temps de réponse** (vrai hook, mesure du 31/12) : la première version rendait le scan des verbes
  quadratique — les charges déjà chronométrées de la suite l'ont montré : `#5486` 2000 `Get-Content
  x.txt` cités (92 Ko) 9 662 ms (base 1 041), `#5536` 106 Ko 7 208 ms (base 690), S5591T02 10 000 `gc`
  collés 51 932 ms (base 728, timeout à 30 s). Cause : chaque région d'appel courait jusqu'à la fin
  du texte et chaque verbe relisait tous les mots. Corrigé par un **budget de lecture** (4 × la
  taille du texte + 64 Ko de régions) au-delà duquel les verbes restants partagent un seul résumé
  de mots (du verbe courant à la fin du texte — un sur-ensemble, fail-closed ; la projection « noms
  seuls » y est refusée), par un test collant (`y`) pour `.PSObject…Name` et pour l'affectation
  `$env:X =`, et par le calcul unique de `envRegistryReachable`. Après correctif : 601 ms, 387 ms,
  427 ms — verdicts inchangés (0), 101/101 et différentiel 192 formes à 0.
- **Après la revue (31/12)** : les 13 fichiers de formes canoniques (1 043 formes) rendent le même
  verdict avant et après la fusion de `main` ; `rx5912-extended` toujours 101/101 ; les formes de
  suivi sont figées (57 formes bash de variable, 53 de vidage) à 0 écart.
- **Coût de la relecture d'interpréteur** : la relecture qui matérialise la valeur ne porte plus
  que sur la commande qui contient l'usage (elle relisait le texte entier à chaque usage : 29,5 s
  sur 8 000 lignes, 1,22 s après ; verdicts inchangés).
- **Fusion de `main` (`f0704dc1`)** : les conflits ne portent que sur les grammaires d'options
  d'enveloppe (#5989, relu par ai-01) et sur la doc — la version de `main` est gardée pour les
  options ; le suivi de valeur de #5912 est conservé tel quel.
- **Une borne manquante, trouvée par la suite (31/12)** : le contrôle qui décide si une commande
  suit une substitution (`env X=$(date) cmd`) sautait les fins de ligne — un `env` nu suivi d'une
  autre ligne (`env\nls`, et le corps `env` d'un here-doc lu par un shell) passait. Corrigé : une
  fin de ligne termine la commande (`envCommandFollowsSubstitution`). Formes `env\nls` et
  `env X=$(date)\nls` ajoutées à la suite, 27 formes here-doc canoniques à 0 écart, 13 fichiers
  de sondes inchangés (verdicts). Effet sur le corpus : 4 refus de plus sur les textes élidés,
  aucun sur les fidèles.



### La doctrine : « lire n'est pas afficher » (revue ai-01 du 31/12, rx#6013)

Les cinq points de la revue, et la forme qu'ils prennent :

1. **Le corps d'un here-document n'est pas du shell** quand le lecteur n'est pas un shell
   (`python -`, `node -`, `git commit -F -`, un fichier écrit par `cat > f`). Le corps est alors
   **masqué** avant la lecture (`maskNonShellHeredocs`) : les expansions (`$NOM`, `${NOM}`) restent
   lisibles quand le délimiteur n'est pas cité, le reste du corps est neutralisé. Un corps lu par un
   shell (`bash <<EOF`, `cat <<EOF | bash`) reste scanné comme du shell, et une fin de ligne termine
   la commande : un `env` nu sur la ligne suivante est un vidage.
2. **Une ligne continuation est UNE commande** : `env VAR=1 \` suivi d'une fin de ligne est recollé
   avant la lecture (`joinContinuations`).
3. **Une projection qui ne garde que les noms passe** : `env | grep X | cut -d= -f1`,
   `env | sed 's/=.*//'`, `env | grep -c X`, `env | grep -o '^X_'`, `env | awk '{print $1}'`. Une
   valeur, elle, est refusée (`env | grep X`, `env | cut -c1-40`, `printenv | grep -o '^TOKEN=.*'`).
4. **Lire n'est pas afficher** : une condition (`if (-not $env:GH_TOKEN)`), un cast
   (`[bool]$env:X_KEY`), une affectation (`$x = $env:X_KEY`), un en-tête HTTP
   (`curl -H "Authorization: Bearer $env:X_KEY"`) et une table de hachage passent ; seule une valeur
   **affichée** est refusée (expression seule, argument d'un puits d'affichage, tête de pipeline,
   substitution de chaîne, format).
5. **Les formes de noms, et de valeur nommée sans secret, passent** :
   `(Get-ChildItem Env:).Name`, `| Select-Object -ExpandProperty Name`,
   `[Environment]::GetEnvironmentVariables('User').Keys`, `(Get-Item HKCU:\Environment).Property`,
   `.GetValueKind('Path')`, `.GetValue('Path')`.

### Le suivi d'une valeur dans une variable

Une valeur lue par un nom peut être rangée dans une variable puis affichée plus loin. La garde suit
la valeur du point où elle est lue jusqu'au point où elle sort.

**Bash** (`bashStoredSweep`). Une source est une lecture nommée (`printenv GH_TOKEN`) ou un vidage
(`env`). Elle est transportée par une affectation (`K=…`), une affectation `+=`, une copie
(`H="$K"`), une substitution imbriquée (`H=$(echo "$K")`) ; elle **sort** quand elle atteint un puits
d'affichage (`echo`, `printf`, `cat`, `tee`) ou une commande qui l'affiche. Elle **ne sort pas**
quand elle part vers un autre programme (`curl -H`, `gh api -H`, `docker login -p`) : c'est une
lecture, pas un affichage.

Ce qui ne transporte pas la valeur : `${#K}` (longueur), `${K:+x}` (présence), une affectation qui la
remplace (`K=other`), un `unset K`, un usage antérieur à la source, un corps cité en guillemets
simples lu par un programme qui n'est pas un shell.

Une valeur rangée dans un heredoc est jugée par le **lecteur** du corps : `cat <<EOF … $K … EOF`
l'affiche, `curl -K - <<EOF … EOF` la lit.

**PowerShell** (`psTaintedDisplay`). Une source est `$env:NOM`, `Get-Content Env:NOM`,
`[Environment]::GetEnvironmentVariable('NOM')`, `(Get-Item <clé>).GetValue('NOM')`. Elle est
transportée par une affectation (`$k = $env:GH_TOKEN`) ; une réaffectation propre au niveau d'une
instruction la dérobe. Un emploi est un affichage s'il est dans un puits d'affichage, en tête de
pipeline, dans un format ou une substitution de chaîne ; un test (`-eq`, `-match`, `-contains`), un
cast, une longueur (`.Length`), une méthode de comparaison (`.Contains`, `.Equals`, `.StartsWith`)
ou un argument d'un autre programme ne le sont pas.

`$Matches` est suivi aussi : un `-match` dépose la valeur dans `$Matches`, elle y est donc
affichée si `$Matches` est affichée.

### Les limites déclarées du suivi de valeur

**Refus en trop, assumés** (le shell n'affiche pas la valeur, la garde refuse quand même) :

- `H=$(echo "$(printenv X)")` : la substitution imbriquée ;
- `xargs -I{} curl … <<< "$K"` : le here-string ;
- `K=$(env)` et `K=$(env); echo "$K" > /dev/null` : un vidage rangé, sans affichage —
  l'environnement complet contient des secrets ;
- `K=$(env); echo ${#K}` : la longueur d'un vidage ;
- `echo "$(printenv GH_TOKEN)" | tee /dev/null` : le `tee` ;
- `${K:0:4}`, `${K#abc}`, `${K^}` : une transformation de la valeur.

**Formes non modulées** :

- `export` comme instruction distincte : une affectation `export K=…` est vue comme une
  affectation ; un `export` seul n'est pas suivi ;
- les tableaux (`${A[0]}`), `local`, `readonly`, `declare -x` ;
- `xargs`, `sudo`, `nice`, `timeout` comme enveloppe qui recoit la valeur : la valeur n'est pas
  transportée.

**Budgets, tous fail-closed** : 256 usages jugés dans un texte bash, 8 relectures d'interpréteur,
64 jugements d'affichage PowerShell, 4 096 occurrences de variable, 3 niveaux de relecture de corps
— au-delà, la garde refuse.

### Le corpus réel, et l'élision du dépôt

Le corpus du #5912 (`.tmp/corpus5912.json`, 17 830 textes distincts, lus dans le store) n'est pas
fiable tel quel : le store **élide** les commandes longues (il coupe au milieu et supprime les fins
de ligne). Sur 17 830 textes, **7 622 sont fidèles** et 10 208 sont élidés — un texte élidé n'est
plus une commande, et la garde le lit autrement (`env --ch…> f` devient « un `env` sans commande »,
donc un vidage).

Le différentiel se fait donc sur les deux groupes, et les comptes se lisent contre la base
choisie :

| Base | Textes | Nouveaux refus | Refus levés | Refus |
|---|---|---|---|---|
| tête de branche `7077b4df` | 7 622 fidèles | **0** | 50 | 112 → 62 |
| tête de branche `7077b4df` | 10 208 élidés | 30 | 45 | 219 → 204 |
| `main` `f0704dc1` | 7 622 fidèles | 24 | 0 | 38 → 62 |
| `main` `f0704dc1` | 10 208 élidés | 127 | 0 | 77 → 204 |

Les 24 refus nouveaux sur les textes fidèles viennent tous de la famille `env` (`env-process` 21,
`env-named` 3) : `main` n'a pas encore la famille, la garde les prend. Les 127 refus des textes
élidés sont des **artefacts d'élision** : une commande coupée se lit comme un vidage. Les 30 refus
neufs contre la tête de branche sont tous des textes élidés (la forme dépliée passe : `env -C <dir>
<cmd>`, `env --chdir=<dir> <cmd>`, `env -u NAME <cmd>`).

**Suite.** 4 543 assertions, ALL GREEN (4 139 avant ce volet, + 404 assertions #5912 et #5331
fusionné).

### Les quatre refus à tort du 31/12 (ai-01, #5912)

Après la fusion de rx#6013, quatre formes étaient **encore refusées alors que rien n'est affiché**.
Chacune a désormais **un test** dans le fichier de test de la garde (`P5912F_PS` : 13 cas) et un
**témoin d'affichage** qui reste refusé (`D5912F_PS` : 17 cas).

| Forme | Ce qui la faisait refuser | Règle |
|---|---|---|
| `$r = Invoke-WebRequest … -Headers @{ … $tok }`, résultat gardé | le suivi de valeur transportait le jeton dans `$r` | la **sortie** d'une requête ne porte pas les en-têtes qu'on lui donne |
| `[Environment]::GetEnvironmentVariable('X_TOKEN','User') -ne $null` | le mot qui décide était le **premier argument** de l'appel | le mot qui décide est celui d'**après** la parenthèse fermante |
| `$env:X_TOKEN.Length` | le membre fait partie du mot qui porte la lecture | une **longueur** est un nombre, pas la valeur |
| `Get-ChildItem Env: \| ForEach-Object { $_.Name }` | la projection « noms seuls » ne connaissait pas le bloc de script | `\| ForEach-Object { $_.Name }` (et l'alias `%`) projette les **noms** |

La règle de la requête est **étroite**, et fail-closed : l'appel doit être l'appel **nu** d'une cmdlet
de requête (`Invoke-WebRequest`, `Invoke-RestMethod`, `iwr`, `irm`), sans mot à risque dans l'appel
(un puits, un transporteur, un interpréteur ou un shell, `-PassThru`, un autre `Invoke-*`), la commande
ne doit pas être redéfinie dans le texte (une fonction, un alias), et **chaque** valeur suivie doit
être un argument de `-Headers`. Le jeton dans l'URL (`-Uri "…?t=$tok"`), dans le corps (`-Body`), dans
une expression imbriquée (`"$(Write-Output $tok)"`), ou après un transporteur (`| Select-Object`) reste
suivi : la réponse rend l'URL demandée.

**La réponse porte quand même la requête sous PowerShell 7** (mesuré par ai-01 sous 7.6.11 le 31/12,
jeton synthétique, serveur local ; 5.1 : aucune de ces formes) : `$r` seul et `$r | Format-List *` ne
rendent pas l'en-tête, mais `$r.BaseResponse`, son `.RequestMessage`, le `TargetObject` d'une erreur,
`$r | ConvertTo-Json -Depth 4`, `$r | Format-Custom` et `$DebugPreference = 'Continue'` l'affichent. Un
texte qui nomme l'un d'eux garde le suivi de valeur, comme un texte qui redéfinit la commande par
`function:` ou `alias:` (`psOutputRevealsRequest`). Un membre sérialisé (`$r.Content | …`) passe.
`-Debug` est refusé par prudence : la mesure en non interactif n'a rien affiché.

**Mesures (31/12, cette branche).** Différentiel sur le corpus réel (17 830 textes, deux groupes :
7 622 fidèles / 10 208 élidés) : **0 refus nouveau**, **1 refus levé** (une commande `Bash` qui embarque
un PowerShell — forme 2). Sondes canoniques (14 batteries, 793 formes) : trois verdicts changent par
rapport à la garde d'avant le correctif, tous de la forme 3 (`.Length` : refus → passe) ; les 10 écarts
à l'attendu de deux batteries (`forms-dyn` : 1, `forms-subst` : 9) sont **les mêmes avant et après**.
`rx5912-extended.js` (processus réels) : **101/101**. Batterie des formes (82 cas, attendus
explicites) : **0 écart** sur cette branche ; 26 sur la garde de `main` `2d57753d` (les faux refus).

**Suite.** 4 583 assertions, ALL GREEN (4 543 sur `main` `2d57753d`, + 40).

### Les formes qui affichaient encore la valeur (31/12, #5912 volet `display-escapes`)

**L'incident.** Une session de web2 a affiché `ANTHROPIC_CUSTOM_HEADERS`, qui porte la clé du
proxy : son nom ne ressemblait pas à un secret, et la forme (`@($env:X) -ne $null`) passait pour une
comparaison. En cherchant les formes voisines, d'autres sont apparues ; en rejouant les commandes
réelles, des refus à tort aussi.

**Ce qui est refusé en plus :**

| Forme | Pourquoi elle affiche |
|---|---|
| `printenv X_HEADERS`, `$env:X_PG_URL`, `$env:SENTRY_DSN` | le nom ne le dit pas, la valeur porte la clé ou le mot de passe |
| `@($env:X_TOKEN) -ne $null` (aussi `-match`, `-like`, `,$env:X …`) | comparer un **tableau** le filtre : PowerShell rend l'élément, pas un booléen |
| `$env:X_TOKEN -match '.+'; $Matches[0]` | `-match` range la valeur dans `$Matches` |
| `@{ 'api-key' = $env:X_TOKEN }`, `@($env:X_TOKEN, 'b')`, `'x' + $env:X_TOKEN` | l'expression n'est ni rangée ni passée : elle s'affiche |
| `echo "$X_TOKEN"` (Bash, variable **héritée**) | même source que `printenv X_TOKEN` |
| `echo "${X_TOKEN:-absente}"`, `${X_TOKEN:0:7}` | `:-` rend la **valeur** quand elle existe ; un préfixe est un morceau de la valeur |
| `cat <<EOF … $X_TOKEN … EOF`, `$(printenv X_TOKEN)` dans ce corps | le lecteur du here-document l'affiche |
| ``K=`printenv X_KEY` `` puis, à la ligne, `echo "$K"` | en Bash, le backtick de fin de ligne **ferme** la substitution : ce n'est pas une continuation |

**Ce qui passe désormais :** la longueur (`"$($env:X_TOKEN.Length)"`, `printenv X | wc -c`), une
empreinte (`printf %s "$X_KEY" | sha256sum`), un compte (`grep -c`, `grep -q`), l'entrée standard de
`gh auth login --with-token` et de `docker login --password-stdin`, les noms et longueurs d'un
préfixe (`Get-ChildItem Env:X_* | ForEach-Object { "$($_.Name) len=$($_.Value.Length)" }`), un en-tête
dans une substitution affichée (`echo "$(curl -H "k: $(printenv X_KEY)" …)"`).

**Comment c'est décidé.**

- **PowerShell** (`psLayout`, `psExpressionDisplayed`) : une passe donne à chaque mot son groupe
  (tableau, sous-expression, table de hachage, bloc, appel), le début de son instruction et si elle
  affecte. Une lecture s'affiche quand l'instruction n'affecte pas et que son premier mot n'est pas une
  commande. Les commentaires sont effacés d'abord : l'apostrophe de `# l'environnement` décalait
  tous les mots suivants.
- **Bash** (`bashEnvironmentReads`, `bashUseAt`, `bashPipeKeepsValue`) : une variable en
  **majuscules** au nom de secret est une source dès le début du texte, jusqu'à l'endroit où le texte
  la remplit (`for`, `read`, affectation) : affichée **avant**, elle montre la valeur héritée. `…_FILE`, `…_PATH`, `…_ID`, `…_COUNT`, `…TOKENS`… n'en sont pas. Une
  substitution citée se lit de l'intérieur vers l'extérieur : c'est le programme qui reçoit la valeur
  qui décide. Un tube ne lève le refus que si l'étage suivant ne la rend pas.
- **Le motif de refus** donne des formes à copier ; la suite vérifie que chacune passe.

**Rejeu sur les commandes réelles** (1 383 034 commandes distinctes des transcriptions d'ai-01) :
44 verdicts changent.

| Sens | Bash | PowerShell | Lecture |
|---|---|---|---|
| passe → refus | 26 | 1 | 25 affichent ou écrivent la valeur ou un morceau ; 2 sont refusées à tort (limites ci-dessous) |
| refus → passe | 2 | 15 | noms, longueurs, texte d'un message : aucune valeur |

Parmi les 26 : 14 emploient `${X:-non}`, dont 11 `${X:+oui}${X:-non}`, écrite pour **éviter**
d'afficher la valeur. La forme sûre est `${X:+definie}` seule, ou `${#X}`.

**Limites, mesurées rares ou absentes sur ces commandes :**

- **passent** : `${!v}` ; `node -e` ou `python -c` qui parcourt l'environnement (5 commandes) ;
  `/proc/<pid>/environ` (13) ; `set`, `export -p`, `cmd /c set` ; en PowerShell, `foreach ($t in
  $env:X)`, `switch -regex`, `[regex]::Match(…)`, `Select-String -InputObject` ; un here-document
  écrit dans un fichier (`cat > f <<EOF`), qui n'affiche rien à l'écran ;
- **refusées à tort** : une valeur rangée depuis un bloc, `$c = if ($env:X) { $env:X } else { 'n' }` ou
  `$l = $lignes | ForEach-Object { 'X=' + $cle }` ; une valeur PowerShell capturée par
  Bash (`K=$(powershell …)`) ; un here-document **cité** dont le texte contient `printenv X_KEY` entre
  backticks, dans une substitution (`git commit -m "$(cat <<'EOF' …`) — passer le texte par un fichier.

**Suite.** 4 713 assertions, ALL GREEN (4 583 avant) ; 35 règles neutralisées une à une, 35 vues par les
tests. Sur 17 textes de 4 à 207 Ko, 1,1 s au plus, comme sur `main`.
