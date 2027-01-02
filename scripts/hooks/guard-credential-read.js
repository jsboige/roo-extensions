#!/usr/bin/env node
// guard-credential-read — garde PreToolUse contre l'affichage brut des fichiers de cles (#5047)
//
// Origine : trois affichages bruts de fichiers de cles en deux jours (po-2024 x2,
// po-2025), RAPPORTE par po-2025:claudish. A partir du tour d'outil, chaque
// requete suivante portait la valeur au fournisseur et aux captures du hub.
// Decision user RX190 (01/12) : une garde cote client sur les six fichiers du
// corps d'issue — les remedes qui comptaient sur la memoire de chaque session
// ont echoue deux fois sur le meme siege en neuf heures.
//
// Cibles (noms exacts, toute casse) :
//   <...>/.claude/settings.json   ~/.claude.json   <...>/.claudish/config.json
//   .env   .env.*   credentials.json
// Rien d'autre en premiere passe (decision RX190).
//
// Contrat (modeles : guard-pdf-read #3579, guard-bash-composite #4243) :
//   - stdin   : le payload JSON du PreToolUse (tool_name / tool_input)
//   - stdout  : rien
//   - stderr  : le motif du refus + la commande de projection
//   - exit 2  : REFUS — `Read` d'une cible ; ou `Bash`/`PowerShell` dont un
//               verbe d'affichage a une cible parmi les operandes de son segment
//   - exit 0  : laisser passer — y compris sur doute de parse (FAIL-OPEN : la
//               commande est comptee UNPARSED, son texte n'est jamais journalise)
//
// Outil ET grammaire : `*>` n'est l'operateur de redirection des flux que la
// ou PowerShell est le lexer. Sous bash il ne l'est jamais : `cat *>&1` lit
// le joker du dossier courant vers un flux affiche et reste refuse. Sous
// l'outil PowerShell il ne l'est pas non plus dans une chaine confiee a un
// autre interprete -- `bash -c 'cat *>&1'`, `cmd /c "type *>&2"`, `"$(bash -c
// "cat *>&1")"` -- : le `*` y est un joker, `>` la redirection, et le dossier
// entier est lu (revue independante du 11/12, vrais shells 5.1 et 7.7.0).
// L'etat ne se devine pas dans le segment du verbe : il se calcule du debut
// de la commande (cf. topLevelMap).
//
// Projection (le meme script, hors hook) : des NOMS, jamais une valeur.
//   node guard-credential-read.js --project ~/.claude/settings.json
//   node guard-credential-read.js --project .env
//
// Cable (detail : docs/harness/reference/credential-read-guard.md) :
//   settings.template.json -> hooks.PreToolUse -> matcher "Read|Bash|PowerShell"
//
// Rollback : CREDENTIAL_READ_GUARD=0 desactive la garde (env, defaut actif).

"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");

const LOG_PATH =
  process.env.CREDENTIAL_READ_LOG ||
  path.join(os.homedir(), ".claude", "credential-read-guard.jsonl");
const LOG_MAX_BYTES = 5 * 1024 * 1024;

// Fichiers ancores a leur dossier parent : le nom seul ne suffit pas
// (`config.json` et `settings.json` sont partout).
const ANCHORED = { "settings.json": ".claude", "config.json": ".claudish" };
// Noms canoniques qu'un joker (`*`, `?`) peut atteindre hors dossier ancre.
const GLOB_CANON = [".env", ".env.local", ".claude.json", "credentials.json"];

// --- Positions d'un verbe d'affichage (#5315) ---------------------------------
//
// Le verbe d'affichage n'est vu que s'il est precede d'un separateur reconnu.
// Hors de ces positions, son segment n'etait pas scanse et la cible passait.
// Mesures du 11/12 et du 12/12 (PowerShell 5.1.26100 et 7.7.0, Git Bash, fichier
// sentinelle de synthèse) : 29 formes lisaient le fichier la ou la garde
// rendait exit 0 — corps de bloc `{ … }`, mot-cle de bash `then`, retour
// chariot seul, affectation `$x = …`, chaine `cmd /c call …`.
// Avant la fusion de #5308 (tete de branche du 12/12, suite a 333 assertions),
// 82 d'entre elles etaient rouges sur la garde de `main` + #5317 (mesure du
// 12/12) : 76 refus simples, les deux entrees de 200 Ko de fins de ligne
// (4 lignes : verdict et borne, ETIMEDOUT sur `main`), et l'entree « 300 Ko de
// nom, index ferme » (2 lignes, exit 0). Sur la tete de fusion (#5308
// comprise), la suite compte 670 assertions, toutes vertes.
//
// La regle vaut pour les deux outils (elle n'ouvre aucune passe : une forme
// qu'un shell ne lit pas est refusee quand meme — effets assumes, documentes).

// Le LEAD : un separateur shell, ou le debut du texte. `{`, `}`, `)` et le retour
// chariot seul ouvrent une instruction dans les shells mesures ; `!` est la
// negation de bash (`! cat X` lit le fichier).
const VERB_SEP = "|;&(){}\\r\\n`\"'$!";

// Les memes, sans le guillemet : depuis un guillemet, la tete du verbe est lue
// seule ou precedee d'au plus quatre enveloppes (VERB_PATTERN, branche 2). Un
// guillemet ferme une chaine ou en ouvre une, il ne precede pas une commande ;
// la sous-commande de `cmd /c` et celle qui suit `--%` sont lues depuis
// l'enveloppe qui les precede. La borne est la regle de temps : sans elle,
// chaque guillemet relisait la suite de la ligne (familles quadratiques).
const VERB_SEP_NOQUOTE = "|;&(){}\\r\\n`'$!";

// Le `=` d'une affectation de PowerShell ouvre une instruction a droite : le
// membre de droite est une commande (`$x = Get-Content X` lit le fichier). Un `=`
// NU n'en ouvre pas. Il etait dans VERB_SEP, et une valeur egale a un verbe
// ouvrait une position de commande : `awk -v s=cat '{print s}' .env` et
// `PAGER=less git log --oneline -- .env.example` etaient refuses sans que rien
// ne soit joue (revue independante du 12/12 ; `main` les passe). Seul un `=`
// precede d'une variable de PowerShell est retenu (`$x`, `$env:FOO`, `${x}`), y
// compris derriere un operateur arithmetique (`$x += Get-Content X`).
// Le membre de gauche peut etre un element : `$h['k'] = Get-Content X`, `$a[0] = X`,
// `$a[0,1] = X` lisent et affichent le fichier (PowerShell 5.1 et 7.7.0, 12/12). Sans
// cette lecture de l'index, retirer le `=` nu les faisait passer, comme sur `main`.
// Chaque index est court, sans crochet ni fin de ligne : une lecture sans ambiguite.
const PS_ASSIGN =
  "(?<=\\$(?:\\{[\\w:.]+\\}|[\\w:.]+)(?:\\[[^\\[\\]\\r\\n]{0,64}\\]){0,4}\\s*[-+*/%]*\\s*=)";

// Un mot-cle qui introduit une commande : bash (`then`, `else`, `elif`, `do`,
// `time`, `if`, `while`, `until`) et PowerShell (`return`, `throw`). Il est
// reconnu EN POSITION DE COMMANDE (apres un separateur), pas au milieu d'une
// ligne : `echo then cat .env` reste un passage. Ses options le suivent :
// `time -p cat .env` lit le fichier.
const VERB_KEYWORD = "(?:then|else|elif|do|time|if|while|until|return|throw)";

// Une affectation d'environnement (`FOO=1`) precedant la commande.
// #5331 (T-040) : la valeur peut porter un blanc ECHAPPE -- `FOO=a\ b cat
// .env` : la valeur est `a b`, un seul mot, et la commande est `cat` (mesure
// du 30/12 sur ce siege, bash 5.3.15, sentinelle synthetique : affichee). La
// suite `a\` puis `b` etait lue comme valeur `a\` suivie du mot `b`, et le
// verbe n'etait pas en position de commande. Chaque unite de la valeur se lit
// par son premier caractere -- un antislash et le caractere qui le suit, ou
// un caractere autre qu'un antislash et qu'un blanc -- : une lecture unique
// (regle de temps).
const VERB_ASSIGN = "\\w+=(?:\\\\[\\s\\S]|[^\\\\\\s])*\\s+";

// La chaine `cmd` : `--%` (arret de parsing de PowerShell), les interrupteurs
// (`/d`, `/v:on`), le commutateur d'execution (`/c`, `/k`, `/r`), puis ce que
// cmd.exe saute avant la sous-commande (`=`, `,`, espacements) ou la
// sous-commande entre guillemets (`cmd /c "if 1==1 type X"`). Le point-virgule
// separe aussi deux commandes pour cmd.exe (`cmd /c ;type X`,
// `if not exist a;call type X`, `cmd /c ";type X"` affichent X) : il est un
// separateur shell, ce qui le suit est relu depuis lui.
//
// Les prefixes de la sous-commande sont des enveloppes a part entiere
// (CMD_PREFIX, dans VERB_ENVELOPE) : la conditionnelle
// `if [/i] [not] exist|defined|errorlevel|<a>==<b>|<a> EQU <b>`, `call` et
// `--%`. cmd.exe les lit derriere `cmd /c` comme apres un point-virgule ou un
// guillemet (mesure cmd.exe du 12/12 : `cmd /c ; if 1==1 type X`,
// `cmd /c call ;call type X`, `cmd /c "if 1==1 X"`, `cmd /c "call type X"`
// affichent X). Ils sont reconnus en position de commande quel que soit le
// shell : bash et PowerShell refusent une telle ligne avant de l'executer, la
// garde refuse donc une commande en echec.
// `call` lance aussi une commande interne : `cmd /c call type X` affiche X.
// `cmd /c call x.bat` lit l'interieur du .bat, invisible pour la garde.
//
// Operande. cmd.exe le coupe au premier `=`, `,` ou `;` et a un espacement
// (mesure cmd.exe du 12/12, ligne de commande brute : `if not exist a=b type X`
// rend `'b' is not recognized`, la commande etant `b` ; `if not exist a==b call
// type X` ne lit rien). Une partie entre guillemets y reste entiere
// (`if not exist "a"b type X`, `a"b"`, `a"x=y"` affichent X), de meme
// les `=`, `,`, `;` de tete (`if not exist =a type X`, `,,a ,call type X`
// affichent X). Trois sortes de morceaux, exclusives par leur premier
// caractere : une chaine fermee (CMD_QPART), un guillemet sans fermant suivi de
// la fin du mot (CMD_ODD : cmd.exe repond alors erreur de syntaxe quand il est
// l'operande de gauche d'une comparaison — mesure du 12/12 : `cmd /c if not
// a"=="b type X` rend `type was unexpected at this time.`, rien n'est lu, la
// garde passe la forme ; il est refuse quand il est un operande de `exist`
// ou le second operande, que cmd.exe lit), un caractere du mot (CMD_PCHAR),
// qui n'est jamais un caractere separateur de shell. Un mot a une seule
// lecture.
// Une operande entre parentheses (`if not exist a(b) type X` affiche X) n'est
// pas lue comme telle : le verbe y suit une parenthese fermante, la regle
// generale le refuse (regle de temps, « La fin »).
//
// Comparaison. cmd.exe coupe le premier operande au PREMIER `==` (mesure :
// `if not a==b==c type X` affiche X). Le second operande est le reste du mot
// quand il est colle a l'operateur (`if not a==b==c==a==b type X`,
// `if not a =="b"x type X`, `if not "a"=="b"==c type X` affichent X) ; apres un
// espacement il s'arrete sur `=`, `,`, `;`, et la suite est la commande
// (`if not a == b==type X`, `if not a== b==call type X`,
// `if not a EQU b==call type X` affichent X ; `if not a == b==c type X` rend
// `'c' is not recognized`). Quatre formes, exclusives par la presence d'un
// espacement de chaque cote de l'operateur. Les mots de comparaison (`EQU`,
// `NEQ`, `LSS`, `LEQ`, `GTR`, `GEQ`), l'option `/i` et `errorlevel -1` lisent
// de meme (mesure cmd.exe du 12/12).
// La tete 78d83595 lisait `\"a\"` par deux branches de l'operande : douze
// `if \"a\"==\"b\" ` valaient 13 s et treize n'en finissaient pas (mesure du
// 12/12 ; `main` : 0,13 a 0,21 s). Un etat intermediaire de cette tete, jamais
// pousse, laissait le second operande traverser `==` ou s'y arreter, et
// l'operande de `exist` contenir `=` : vingt-quatre `if exist a==b==c `
// (418 octets), `if a==b==c==d==e ` (418) ou `if a==b==c==if ` (370) n'avaient
// pas de verdict en 20 s (mesure du 12/12).
//
// Interrupteurs d'AVANT le commutateur : tous sauf `/c`, `/k` et `/r` eux-memes.
// Un seul motif, place des deux cotes du commutateur, donnait deux lectures a
// chaque `/c`, `/k` ou `/r` situe avant lui — pris par la premiere etoile, ou lu
// comme le commutateur — et l'etoile d'apres absorbait les suivants :
// `"cmd /c /c "` x 2000 puis `x` (20 Ko) ne rendait aucun verdict en 20 s, et
// `"cmd "` puis `"/c "` x 20000 (60 Ko) prenait 3,98 s, contre 0,06 s sur
// `main` (revue independante du 12/12). Avant le commutateur, `/c` n'est jamais
// un interrupteur. Le langage reconnu est le meme, seul le temps change.
// #5590 : la barre oblique REPETEE est celle du commutateur lui-meme. Sous Git
// Bash, MSYS retire une barre a un programme natif : `cmd //c` livre `/c` a
// cmd.exe, et `/c` seul devient un chemin. Lu avec une barre, `//c` n'ouvrait
// pas la chaine `cmd` : `cmd //c cat .env` passait (constat po-2024 du 21/12).
// Mesure du 21/12 (po-2027, cmd.exe 10.0.26300, marqueur synthetique) : cmd.exe
// accepte un nombre IMPAIR de barres (`/c`, `///c`, `/////c`) et refuse un
// nombre pair ; Git Bash livre une barre de moins (vecteurs : nombre pair),
// PowerShell livre tel quel (vecteurs : nombre impair). Toute suite de barres
// est donc lue comme le commutateur, dans les deux outils : l'ecriture qui
// n'est pas un vecteur dans un outil y est refusee PAR NOM (cmd.exe affiche sa
// banniere et lit stdin). Une suite n'a qu'une lecture : l'etoile d'avant ne
// prend ni `/c`, `/k`, `/r` (regarde negative) ni une 2e barre (`[a-z]+`).
const CMD_SWITCH = "(?:\\/+(?![ckr]\\s)[a-z]+(?::\\w+)?\\s+)*";
// Interrupteurs d'APRES le commutateur : tous, suivis d'espacements sans fin
// de ligne.
const CMD_SWITCH_AFTER = "(?:\\/[a-z]+(?::\\w+)?[^\\S\\r\\n]+)*";
// REGLE DE TEMPS. Un separateur shell (VERB_SEP) est un debut de lecture : ce
// qui le suit est relu depuis lui — prefixe, enveloppe ou verbe — donc rien
// n'y est perdu. Mais un element de chaine ne peut ni commencer ni finir par
// un tel caractere : la chaine serait reparcourue depuis chacun d'eux, N
// elements valant N parcours.
// - Le debut : la fin de ligne n'est pas un separateur de cmd (CMD_SEP), les
//   espacements d'une chaine `cmd` ne traversent pas une fin de ligne, une
//   chaine fermee d'un operande ne contient pas de separateur shell
//   (CMD_QPART), et le guillemet qui ouvre la sous-commande est toujours
//   ouvert : depuis un guillemet, la lecture est bornee — au plus quatre
//   enveloppes puis la tete du verbe (VERB_PATTERN, branche 2) — donc la
//   sous-commande n'est lue qu'un nombre borne de fois. Un etat intermediaire
//   de cette tete, jamais pousse, laissait libres : `cmd /c`, guillemet colle,
//   x 8000 (56 Ko) 2,8 s et `cmd /c`, point-virgule, x 8000 (80 Ko) 4,9 s,
//   pour 0,16 s et 0,19 s sur `main` (mesure du 12/12).
// - La fin : un operande ne contient aucun caractere separateur de shell hors
//   guillemets (CMD_PCHAR, CMD_ODD, CMD_REST), et depuis un guillemet la
//   lecture est bornee (au plus quatre enveloppes puis la tete du verbe,
//   VERB_PATTERN). Le point-virgule
//   separe deux commandes pour cmd.exe : il est un debut de lecture du shell,
//   pas un separateur de cmd. Un etat intermediaire de cette tete, jamais
//   pousse, laissait un operande finir par un guillemet ou une parenthese et
//   prenait le point-virgule dans CMD_SEP : `if "a"=="b" ` x 8000 (96 Ko)
//   5,3 s, `if (a)==(a) ` x 8000 (96 Ko) 5,1 s, une chaine `cmd /c ;` x 8000
//   (72 Ko) 4,0 s, pour 0,17 a 0,25 s sur `main` (mesure du 12/12). Voir
//   « Temps de reponse » dans la doc.
// Espacements sans fin de ligne.
const CMD_WS = "[^\\S\\r\\n]+";
// Un caractere que cmd.exe saute avant une commande, derriere une
// conditionnelle, `call` ou `--%` : un espacement sans fin de ligne, `=` ou
// `,` (mesure cmd.exe du 12/12 : `cmd /c =type X`, `if 1==1 =type X`,
// `call =type X` affichent X). Chaque iteration de CMD_SEP consomme exactement
// un caractere : une suite a une seule lecture. `(?:espacements|[=,])+` en
// donnait 2^n pour n espacements des que la suite echouait (`cmd /c`, 22
// espacements, `zzz` : 1,6 s ; 26 : aucun verdict en 20 s ; `main` : 0,13 s —
// mesure du 12/12 sur un etat intermediaire de cette tete, jamais pousse).
const CMD_SEP_CHAR = "(?:[^\\S\\r\\n]|[=,])";
const CMD_SEP = CMD_SEP_CHAR + "+";
// Les delimiteurs seuls, sans espacement, entre `if`, `not`, `/i` et la
// condition. Un espacement y est deja pris par le CMD_WS qui precede : le
// repartir entre les deux donnerait deux lectures d'une meme suite.
const CMD_DELIM = "[=,;]*";
// Les morceaux d'un operande (voir le commentaire d'introduction).
// Chaine fermee, sans separateur shell ni fin de ligne (regle de temps
// ci-dessus). Residu : un chemin entre guillemets qui en contient un
// (`C:\Program Files (x86)\x`) n'est pas lu comme operande.
const CMD_QPART = "\"[^" + VERB_SEP + "]*\"";
// Guillemet sans fermant avant le prochain separateur shell, puis la fin du
// mot. La fin du mot est ancree : le morceau a une seule lecture.
const CMD_ODD =
  "\"(?![^" + VERB_SEP + "]*\")[^\\s=,;" + VERB_SEP + "]*(?![^\\s=,;" + VERB_SEP + "])";
// Un caractere du mot : ni espacement, ni `=`, `,`, `;`, ni guillemet, ni
// aucun caractere separateur de shell — ni `&` ni `|`, qui separent deux
// commandes pour cmd.exe (regle de temps ci-dessus).
const CMD_PCHAR = "[^\\s=,;" + VERB_SEP + "]";
// Premier operande d'une comparaison : un `=` isole peut s'y trouver, jamais
// `==` (cmd.exe coupe au premier `==`). Il ne commence pas par `=` : ceux de
// tete sont pris par CMD_DELIM.
const CMD_LCHAR = "(?:=(?!=)|" + CMD_PCHAR + ")";
const CMD_FIRST = "(?:" + CMD_QPART + "|" + CMD_ODD + "|" + CMD_PCHAR + ")";
const CMD_OPERAND = CMD_FIRST + "+";
const CMD_OPERAND_LEFT = CMD_FIRST + "(?:" + CMD_QPART + "|" + CMD_ODD + "|" + CMD_LCHAR + ")*";
// Second operande colle a l'operateur : le reste du mot, jusqu'a un espacement,
// une virgule ou un point-virgule. Ancree de meme. Il garde ses guillemets et
// ses `=`, aucun autre caractere separateur de shell.
const CMD_REST =
  "[^\\s,;" + VERB_SEP_NOQUOTE + "]+(?![^\\s,;" + VERB_SEP_NOQUOTE + "])";
// #5331 (decision ai-01 du 30/12) : le prefixe de chemin d'une ENVELOPPE
// nommee (`/usr/bin/env`, `C:\Windows\System32\cmd.exe`). C'est la suite de
// morceaux du verbe (VERB_HEAD_BODY) : sa classe ne contient pas la barre
// oblique inverse, un texte n'a donc qu'un decoupage (regle de temps).
const ENV_PATH = String.raw`(?:[\w.:+~-]*[\\/])*`;
const CMD_OP = "(?:==|(?:EQU|NEQ|LSS|LEQ|GTR|GEQ)(?![\\w]))";
// Le separateur qui suit `exist` ou `defined` : les memes caracteres que
// CMD_SEP, plus le point-virgule (mesure cmdraw du 12/12 : `if not exist ;a
// type X` lit X, le `;a` y valant l'operande `a`). Seule cette position
// l'accepte : au niveau de la chaine, le point-virgule est un debut de lecture
// du shell (regle de temps ci-dessus), et c'est ce qui a coute le temps.
const CMD_COND_SEP = "(?:[^\\S\\r\\n]|[=,;])+";
// L'operande de `exist` ou `defined` peut finir par une parenthese fermee, et
// ne l'est que si un `=` ou une virgule suit (mesure cmdraw du 12/12 : `if not
// exist a(b), call type X` lit X). Sans ce delimiteur, la parenthese fermee est
// elle-meme un debut de lecture : ce qui suit y est lu, et l'element n'a pas a
// l'etre depuis plus tot. Le relire depuis chacun relancait la lecture de la
// chaine a chaque condition (regle de temps, « La fin » : 2000 `if not exist
// a(b) ` (36 Ko) valaient 0,69 s et 4000 2,48 s, pour 0,20 s sur `main` et
// 0,18 s sur cette tete). Groupe borne :
// chaque debut de lecture ne parcourt que la suite du mot, 64 caracteres au
// plus.
const CMD_COND_OPERAND =
  CMD_OPERAND + "(?:" + "\\([^()\\r\\n]{0,64}\\)" + "(?=[^\\S\\r\\n]*[=,])" + ")?";
// Les quatre formes de comparaison : un espacement ou non de chaque cote de
// l'operateur. Colle a l'operateur, le second operande est le reste du mot
// (CMD_REST) ; suivi d'un espacement, il est un mot de la forme CMD_OPERAND.
const CMD_COND =
  "if" + CMD_WS + "(?:/i" + CMD_WS + ")?(?:not" + CMD_WS + ")?" + CMD_DELIM +
  "(?:(?:exist|defined)" + CMD_COND_SEP + CMD_COND_OPERAND +
  "|errorlevel" + CMD_WS + "-?\\d+" +
  "|" + CMD_OPERAND_LEFT + "(?:" + CMD_OP + CMD_REST +
  "|" + CMD_OP + CMD_WS + CMD_OPERAND +
  "|" + CMD_WS + CMD_OP + CMD_REST +
  "|" + CMD_WS + CMD_OP + CMD_WS + CMD_OPERAND + "))";
// Debut de la sous-commande : un guillemet ouvrant, puis ce que cmd.exe saute
// (mesure cmd.exe du 12/12 : `cmd /c "type X"`, `cmd /c"type X"`,
// `cmd /c "=type X"`, `cmd /c "  =type X"` affichent X). Deux branches
// exclusives : la sous-commande ne commence PAS par `=` ou `,` — des
// espacements facultatifs ; ou elle commence par `=` ou `,` — la suite des
// caracteres que cmd.exe saute. Le guillemet est toujours ouvert (regle de
// temps, « Le debut »).
const CMD_QUOTED =
  "\"(?:(?![=,])(?:" + CMD_SEP + ")?|[=,]" + CMD_SEP_CHAR + "*)";
// Les prefixes de la sous-commande (voir le commentaire d'introduction) : la
// conditionnelle, `call`, `--%`. Derriere `--%`, PowerShell s'arrete et le
// reste va a cmd.exe : la sous-commande peut etre entre guillemets
// (`cmd /c --% "if 1==1 type X"` affiche X, mesure du 12/12). Ce guillemet est
// lu ici, depuis l'enveloppe qui le precede — depuis lui-meme, la lecture est
// bornee (regle de temps). Il ouvre la sous-commande comme celui de `cmd /c`
// (CMD_QUOTED).
const CMD_PREFIX =
  "(?:" + CMD_COND + CMD_SEP + "|call" + CMD_SEP + "|--%" + CMD_SEP + "(?:" + CMD_QUOTED + ")?)";
// Derriere le commutateur : la sous-commande entre guillemets, collee ou
// precedee d'espacements, ou des delimiteurs seuls (mesure cmd.exe du 12/12 :
// `cmd /c = "type X"` n'affiche rien : apres un delimetre, cmd.exe ne retire pas
// les guillemets). Les interrupteurs ne sont lus que sans guillemet : derriere
// lui, cmd.exe ne reconnait pas un interrupteur (`cmd /c "/q if 1==1 type X"`
// rend `'/q' is not recognized`, mesure du 12/12).
const CMD_CHAIN =
  ENV_PATH + "cmd(?:\\.exe)?\\s+(?:--%\\s+)?" + CMD_SWITCH + "\\/+(?:c|k|r)(?![\\w])" +
  "(?:" + CMD_WS + CMD_QUOTED + "|" + CMD_QUOTED + "|" + CMD_SEP + CMD_SWITCH_AFTER + ")";
// #5331 (C2-024) : `start` de cmd.exe est une enveloppe -- `cmd /c start
// /wait /b cmd /c type .env` affiche le fichier (mesure du 30/12, PowerShell
// 5.1 et 7, sentinelle synthetique). Le titre entre guillemets est
// optionnel, les commutateurs sont `/x`, `/D` prend un chemin. Les
// espacements sont CMD_WS (sans fin de ligne) et le chemin est CMD_REST, un
// mot ancre (regle de temps).
const CMD_START =
  "start\\s+(?:\"[^\"\\r\\n]*\"" + CMD_WS + ")?" +
  "(?:" +
  "\\/+[dD]" + CMD_WS + CMD_REST + CMD_WS +
  "|\\/+[a-zA-Z]+(?![\\w-])" + CMD_WS +
  ")*";

// A PowerShell envelope: `powershell`, `pwsh`, `-c`, `-command`, `--%`.
//
// #5483 — three writings the envelope did not read (measured 17/12 on this
// seat, Windows PowerShell 5.1.26100 and pwsh 7.6.11, real hook, Bash and
// PowerShell tools, synthetic fixture). The body was not re-read, and a read
// by name was left at exit 0 where the recognized envelope denies:
//   (a) a switch followed by its value: `powershell -NoProfile
//       -ExecutionPolicy Bypass -Command gc <target>` — the forms of the
//       « option a argument avant -Command » family (12/12 review).
//       `-WorkingDirectory <dir>` is the same mechanism (pwsh 7 runs the body
//       in that directory; 5.1 ignores the switch and runs in the caller's).
//   (b) a quoted program: `"C:/Program Files/PowerShell/7/pwsh.exe" -NoProfile
//       -Command gc <target>` (single quotes under bash too; under the
//       PowerShell tool, behind the call operator `&`).
//   (c) the `-CommandWithArgs` switch (alias `-CWA`, pwsh 7.4+). With bare
//       tokens pwsh 7.6.11 binds no argument (« Path » missing): nothing is
//       read, and the refusal is an assumed over-refusal — the body sits at
//       the same place as under `-Command`. Its real reading takes ONE quoted
//       argument, `pwsh -CommandWithArgs "gc <target>"`, which a quote
//       already denied.
//
// Not recognized (measured, documented): the attached value
// `-ExecutionPolicy:Bypass` (neither engine parses it: nothing is read) and
// the cmd.exe zone (CMD_TYPE_RE), which keeps its own narrower reading of the
// envelope. Since #5486 the terminal switch also accepts the prefixes the
// engines bind as `-Command` (`-Co`, `-Com`, `-Comm`…); a `-CW` prefix and a
// bare `-CWA` bind nothing on pwsh and stay out of the ladder.
// Closed, constat #5525: without the terminal switch the host of 5.1 runs an
// implicit command — `powershell -NoProfile gc <target>`, `powershell gc
// <target>` and `powershell -ExecutionPolicy Bypass gc <target>` read under
// both tools (measured 19/12 and 22/12), and under bash `powershell -NoProfile
// -ExecutionPolicy --% gc <target>` also reads. The implicit variant below is
// the envelope WITHOUT a terminal switch: the program of Windows PowerShell
// only (`pwsh -NoProfile gc <target>` is a usage error on 7.6.11, nothing
// read), a star of switches in TWO classes — without a value, with a value
// (`psImplicitSwitch`, below) — then the first word of the implicit command:
// the rest of the line is the body, re-read by psEnvelopeBodies (after the
// explicit bodies: two passes, see PS_BODY_EXPLICIT_RE). Under the
// PowerShell tool `--%` is deleted before the
// envelopes are read (#5486): `-ExecutionPolicy --% gc <target>` reads `gc`
// as the VALUE of the switch and leaves `<target>` as the body — nothing is
// read there, exit 0 kept (measured 22/12).
//
// RULE OF TIME. Each element has ONE reading: a value is a quoted string or a
// token that does not start with `-`, so `-NoProfile -Command` is never read
// as « switch + value »; the quoted program ends at the first closing quote;
// the alternatives are told apart by their first characters. Dropping the
// value of a switch fails at once (the value is never a switch), so the star
// of switches is not re-read from every separator.
//
// `-File` (its unambiguous prefixes included) is a switch WITHOUT a value:
// after `-File <script>` everything is the script's arguments, never a body
// to re-read (measured 17/12: `powershell -ExecutionPolicy Bypass -File
// s.ps1 -Command gc a.txt` runs the script and reads nothing). A `-File`
// taking a value would have made that line a denial.
//
// The verdicts of `main` are kept: the switches it read without a value are
// still read without one, `-c` and `-command` included (`powershell -Command
// -c type .env` is denied as before).

// #5603: the space of the envelope's grammar is JavaScript `\s` PLUS U+0085
// (NEL), for `-` as for `/`. Measured 22/12 on this seat through the REAL
// engines (outer powershell.exe 5.1.26100 and pwsh 7.6.11 launching the host,
// synthetic fixture): NEL separates the switch from its body, the program
// from its switches, a switch from the next one and a switch from its value —
// the host READ at exit 0 in every one of those places while the guard stayed
// at 0, because `\s` excludes U+0085. ONE class for the whole grammar: the
// tokens, the lookaheads, the separators and the skip of psEnvelopeBodies, so
// a writing is never read two ways. U+2028/U+2029 (LS/PS) are in `\s`
// already: witnesses only. `VERB_SEP` keeps `\s`: under bash NEL is neither
// a separator nor a statement end, and this grammar is local to the envelope.
const PS_SP = "\\s\\u0085";
const PS_SP_PLUS = "[" + PS_SP + "]+";
const PS_TOKEN = "[^" + PS_SP + "]*";

// The `-File` family, every unambiguous prefix included. `p` is the switch
// prefix: `-` in the main scan under both tools, `[-/]` in the re-read of the
// body (#5536, #5603).
const psFileSwitch = (p) => p + "(?:f|fi|fil|file)(?![\\w])";
// The value of a switch: a quoted string, or a token that does not start with
// `-` — never a switch, never the terminal switch. The bare-token branch
// excludes a leading quote (#5571): with `[^\s-]` it also matched a quoted
// value, so `"pwsh" -NoProfile ` repeated on one command had two ways per
// switch to take the next `"pwsh"` as a value — exponential backtracking in
// PS_ENVELOPE (n=18: 782 ms on po-2027, 20/12; n=30 did not finish in 20 s).
// A token that OPENS with a quote is still a value, whatever is glued behind
// its closing quote (review of 21/12, P1): `""''`, `''""`, `""""` and
// `"a"'b'` are ONE argument for bash, an empty one for PowerShell 5.1, which
// then runs the `-Command` behind it (measured 21/12, this seat, both tools);
// the branch without quotes left them at exit 0 (they are denied on `main`).
// The token is read as a chain of segments told apart by their FIRST
// character: a quoted segment ends at ITS closing quote, an unquoted run is
// maximal (the look ahead refuses a shorter run: the next character would be
// read again). One reading per token — no capture group either (the envelope
// is embedded in VERB_PATTERN, whose group 1 marks a skip) — so no branch
// can be replayed and the backtracking does not come back.
const PS_QUOTED = "\"[^\"\\r\\n]*\"|'[^'\\r\\n]*'";
const PS_VALUE =
  "(?:(?:" + PS_QUOTED + ")(?:" + PS_QUOTED + "|[^" + PS_SP + "\"']+(?![^" + PS_SP + "\"']))*|[^" + PS_SP + "\"'-][^" + PS_SP + "]*)";
// #5536: in the `[-/]` grammar a bare `/word` token is a switch, never a value
// — one reading per token, so the star of the switches stays linear (measured
// 19/12: 4 000 `/NoProfile ` with no terminal switch, 155 ms; a rule that
// takes the next switch for a value is killed at 30 s by the suite). A value
// that starts with `/` keeps any other shape (`/x/some/path`, `/x:y`) and
// stays a value, as under the `-` grammar. An unquoted value never starts
// with a quote either (measured 19/12, the suite's `cmd /c \"type *>&2\"`
// behind -Command): otherwise `-Command "cmd ` read as a switch and its
// value, `cmd`'s own `/c` closed the envelope on a body the engine never
// receives, and the re-read denied a form that reads nothing. The leading `-`
// stays excluded, as under the `-` grammar: a switch is never the value of
// the one before it — under the PowerShell tool the stop token is deleted
// first, and the suite's load of 4 000 `-ExecutionPolicy --% ` is killed at
// 30 s by a rule that allows it.
// Merge with #5571 (22/12): the quoted-segment chain of PS_VALUE is kept
// HERE too — a token that opens with a quote is a value whatever is glued
// behind its closing quote, under the slash grammar as under the dash one —
// and #5536's `/word` switch guard is carried on the UNQUOTED run only, so a
// quoted segment never trips it. Both halves stay one-reading-per-token; the
// space class is #5603's `PS_SP` (U+0085 included), as in `PS_VALUE`.
const PS_VALUE_SLASH =
  "(?:(?:" + PS_QUOTED + ")(?:" + PS_QUOTED + "|(?!/\\w+(?:[" + PS_SP + "]|$))[^" + PS_SP + "\"']+(?![^" + PS_SP + "\"']))*" +
  "|(?!/\\w+(?:[" + PS_SP + "]|$))[^" + PS_SP + "\"'-][^" + PS_SP + "]*)";
// The switches before the terminal one. A `-File` prefix takes no value. A
// `--%` between them (#5486, measured 19/12 on this seat: `powershell
// -NoProfile --% -Command type <target>` READS under the PowerShell tool —
// the stop-parsing token hands the rest verbatim to the engine; under bash
// the engine rejects the argument, the same assumed over-refusal the form
// after the program already carries) never carries a value: the unit is the
// token and its spacing.
//
// #5486, review of 19/12 (P2-2): the unit is every token that starts with
// `-` followed by a character that is neither a word character nor
// whitespace (`-(?![\w\s])\S*`), glued or not. Measured 19/12 on this seat
// (5.1.26100, pwsh 7.6.11, real engines, synthetic fixture), both tools:
// `powershell -ExecutionPolicy --Bypass -Command type <target>` READS at
// exit 0 — the host of 5.1 takes any token as the value of a switch, a `--`
// token included, where the guard read neither a value (a value never starts
// with `-`) nor a switch (`-\w`). `--%Bypass` is the same reading. Second
// pass of the same review: a first unit `--\S*` only covered `--…` tokens;
// the host takes `-%`, `-:`, `-.` and the glued `-%zz` the same way —
// `powershell -ExecutionPolicy -% -Command gc <target>` READS at exit 0
// under both tools while that unit left the guard at 0. The token stays one
// unit (never a value): its second character tells it apart from a switch,
// so the star keeps ONE reading. Assumed over-refusals, measured (nothing is
// read, the host errors): a `--` token behind a switch without a value
// (`powershell -NoProfile --foo -Command type <target>`), a bare `--`, a `-%`
// token behind a switch that takes no value (`powershell -NoProfile -%
// -Command gc <target>`), and the same value behind `pwsh` (usage error on
// 7.6.11).
// Two tokens `--% <value>` are NOT that reading: under bash the token is the
// value and what follows is an implicit command (`powershell -ExecutionPolicy
// --% Bypass -Command type <target>` errors on `Bypass`, nothing is read);
// under the PowerShell tool it is the stop-parsing token, read by
// `psEnvelopeBodies`.
const psSwitch = (p, value) =>
  "(?:" + p + "(?!(?:f|fi|fil|file)(?![\\w]))\\w+(?:" + PS_SP_PLUS + "(?!--)(?:" + value + "))?" + PS_SP_PLUS + "|" +
  psFileSwitch(p) +
  PS_SP_PLUS + "|-(?![\\w\\s])" + PS_TOKEN + PS_SP_PLUS + ")*";
// The program: bare (the pattern is not anchored, a full path without a
// space already carries it) or quoted, with or without its path.
const PS_PROGRAM =
  "(?:\"[^\"\\r\\n]*(?:powershell|pwsh)(?:\\.exe)?\"|'[^'\\r\\n]*(?:powershell|pwsh)(?:\\.exe)?'|(?:powershell|pwsh)(?:\\.exe)?)";
// The terminal switch: `-Command`, `-c`, `-CommandWithArgs`, `-CWA` — and the
// prefixes the engines bind as `-Command` (#5486, measured 19/12 on this
// seat: `-Co`, `-Com` and `-Comm` READ on Windows PowerShell 5.1.26100; `-Com`
// and `-Comm` read on pwsh 7.6.11. A `-CW` prefix errors on pwsh and a bare
// `-CWA` binds no argument: neither is added — the existing `-CWA` entry
// keeps its assumed over-refusal).
const psTerminal = (p) =>
  p + "(?:commandwithargs|command|com(?:m(?:a(?:n(?:d)?)?)?)?|co|cwa|c)(?![\\w])";
const psEnvelope = (p, value) =>
  PS_PROGRAM + PS_SP_PLUS + "(?:--%" + PS_SP_PLUS + ")?" + psSwitch(p, value) + psTerminal(p) + PS_SP_PLUS;
// #5536 (measured 19/12 on this seat, same engines, tools and fixture): under
// the PowerShell tool the host binds a switch written with a SLASH —
// `powershell /Command type <target>`, `powershell -NoProfile /c gc <target>`
// and `pwsh /Command gc <target>` READ at exit 0, so do the prefixes `/Com`
// and `/co`, the switches before the terminal one (`/NoProfile /Command`,
// `/ExecutionPolicy Bypass /Command`, `/NoProfile -Command`, `-NoProfile
// /Command`) and `--% /Command` — while the guard stayed at 0: its grammar
// knew the prefix `-` alone. Under bash MSYS rewrites `/Command` into a path,
// the engine errors, nothing is read (rc=1): the reading is the PowerShell
// tool's. The grammar is built from the switch prefix, twice: `-` under both
// tools, `[-/]` under the PowerShell tool only. The verdicts of the `-`
// grammar are kept there: a `/word` token read as the value of a switch
// before (`-WorkingDirectory /x -Command type <target>`) is a switch now,
// the envelope is recognized either way. Assumed over-refusal, measured
// (nothing is read, the tool's own parser rejects the line): a quoted
// program followed by `/Command`.
const PS_GRAMMARS = {
  dash: { envelope: psEnvelope("-", PS_VALUE) },
  slash: { envelope: psEnvelope("[-/]", PS_VALUE_SLASH) },
};
// #5525: the envelope WITHOUT a terminal switch — the implicit command of the
// host of Windows PowerShell 5.1 (`powershell -NoProfile gc <target>` runs
// `gc <target>`). pwsh 7.6.11 stops on a usage error for the same line
// (`pwsh -NoProfile gc <target>`: nothing read, witness), so the program is
// the host of 5.1 only. The body starts at the first word the star did not
// consume (`psEnvelopeBodies` reads the rest of the line, or the quoted
// string, from there). Under the PowerShell tool `--%` is deleted before the
// envelopes are read (#5486): `powershell -NoProfile -ExecutionPolicy --% gc
// <target>` becomes `… -ExecutionPolicy  gc <target>`, `gc` is the value of
// the switch and `<target>` is the body — nothing is read (measured), exit 0
// kept. Under bash `--%` is kept, the star stops on it and `gc <target>` is
// the body — denied.
const PS_PROGRAM_IMPLICIT =
  "(?:\"[^\"\\r\\n]*powershell(?:\\.exe)?\"|'[^'\\r\\n]*powershell(?:\\.exe)?'|powershell(?:\\.exe)?)";
// The switches the host of 5.1 binds before its implicit command, in TWO
// classes, because it reads the token that follows a switch differently in
// each (measured 22/12 on this seat, 5.1.26100, synthetic fixture): a switch
// WITHOUT a value (`-NoProfile`, `-NoLogo`, `-NonInteractive`, `-NoExit`,
// `-Sta`, `-Mta`) leaves the next token to the implicit command —
// `powershell -NoProfile gc <target>` runs `gc <target>`; a switch WITH a
// value (`-ExecutionPolicy`, `-WindowStyle`, `-InputFormat`, `-OutputFormat`,
// `-ConfigurationName`) takes the next token as its value —
// `powershell -ExecutionPolicy Bypass gc <target>` runs `gc <target>`, while
// `powershell -NoProfile -ExecutionPolicy gc <target>` reads nothing (`gc` is
// the value, `<target>` the command: witness). The star of `psSwitch` could
// not be reused as is: it lets ANY switch take the next token as a value,
// which would eat `gc` in `powershell -NoProfile gc <target>` (measured: that
// line read while this star left the guard at 0). The prefixes the host binds
// are in the ladder (`-NoP`, `-NoLo`, `-NoEx`, `-Ex`, `-Exec`, `-W`, `-I`,
// `-O`… measured); `-Non` and `-Conf` are not bound by the host (the token
// becomes the implicit command, which errors, nothing read) and ARE bound
// here — assumed over-refusal, fail-closed. `-PSConsoleFile` and `-Version`
// are bound at the first position only: after a switch the host treats the
// token as the implicit command (`-NoProfile -PSConsoleFile …` errors « not
// recognized as a cmdlet », measured) — they stay out of the star, the body
// starts on the token and reads nothing. `-EncodedCommand` runs its own
// command (the host errors on anything after it, measured) — out of the
// star. `-Help` / `-?` print the help, nothing is read — out of the star.
// `-File` keeps its own meaning (`psFileSwitch`, no value): after
// `-File <script>` the rest is the script's arguments, never a body
// (witness `powershell -ExecutionPolicy Bypass -File s.ps1 -Command gc
// <target>` passes: body `s.ps1 -Command gc <target>`, no verb in command
// position). A `--…` token keeps its unit (`-(?![\w\s])\S*`, #5486): the
// host of 5.1 takes it as the value of a switch in front of it
// (`powershell -ExecutionPolicy --% gc <target>` under bash reads `gc
// <target>` once the token is consumed as the value).
// A ladder of prefixes of `w`: "noprofile" ->
// n(?:o(?:p(?:r(?:o(?:f(?:i(?:l(?:e)?)?)?)?)?)?)? — one reading per token.
const psLadder = (w) => {
  let s = w[w.length - 1] + "?";
  for (let i = w.length - 2; i >= 0; i--) s = w[i] + "(?:" + s + ")?";
  return s;
};
const PS_IMPLICIT_NO_VALUE = ["noprofile", "nologo", "noexit", "noninteractive", "sta", "mta"]
  .map(psLadder)
  .join("|");
const PS_IMPLICIT_VALUE = ["executionpolicy", "windowstyle", "inputformat", "outputformat", "configurationname"]
  .map(psLadder)
  .join("|");
const psImplicitSwitch = (p, value) =>
  "(?:" +
  p + "(?:" + PS_IMPLICIT_NO_VALUE + ")(?![\\w])" + PS_SP_PLUS + "|" +
  p + "(?:" + PS_IMPLICIT_VALUE + ")(?![\\w])(?:" + PS_SP_PLUS + "(?!--)(?:" + value + "))?" + PS_SP_PLUS + "|" +
  psFileSwitch(p) + PS_SP_PLUS + "|" +
  "-(?![\\w\\s])" + PS_TOKEN + PS_SP_PLUS + ")*";
const psImplicitEnvelope = (p, value) => PS_PROGRAM_IMPLICIT + PS_SP_PLUS + psImplicitSwitch(p, value);

// #5331 (decision ai-01 du 30/12) : les enveloppes bash.
//
// La liste est ouverte : une enveloppe non listee est un residu mesure (voir la
// doc). Les formes reprises ici sont celles que la revue a mesure comme
// LECTURES du fichier dans un vrai shell (temoins du 30/12 sur ce siege, bash
// 5.3.15, sentinelle synthetique) :
//
//   - une OPTION QUI PREND UN ARGUMENT : `env -u HOME cat .env`,
//     `env -C . cat .env`, `env --unset=X cat .env`, `command -p cat .env`,
//     `exec -a z cat .env`, `nice -n 10 cat .env`, `timeout -k 5 10 cat .env`,
//     `timeout -s KILL 5 cat .env`, `xargs -n 1 cat .env` ;
//   - `--` : `env -- cat .env`, `command -- cat .env` ;
//   - une ENVELOPPE REPETEE : `nice -n 10 nice -n 10 cat .env` ;
//   - une enveloppe par son CHEMIN COMPLET : `/usr/bin/env cat .env`,
//     `/usr/bin/nohup cat .env`, `/usr/bin/timeout 5 cat .env`,
//     `/usr/bin/xargs cat .env` ;
//   - une enveloppe NON LISTEE : `stdbuf -o0 cat .env`, `coproc cat .env`.
//
// REGLE DE TEMPS. Chaque element de chaine se lit par son premier caractere
// et ne peut ni commencer ni finir par un separateur de shell (cf. « REGLE DE
// TEMPS » sur CMD_WS) : les espacements d'un element sont CMD_WS (sans fin de
// ligne -- dans bash une fin de ligne separe deux commandes, une option n'a
// alors pas de valeur) et la valeur d'une option est CMD_REST, un mot ancre.
// Le prefixe de chemin d'une enveloppe est ENV_PATH (plus haut, avec les
// morceaux de la chaine `cmd`).
// Un antislash echappe ne vaut pas espace : `FOO=a\ b cat .env` (VERB_ASSIGN).
// La valeur d'une option SEPAREE de son option (`-n 5`) : un mot.
const OPT_VALUE = CMD_REST;
// Les verbes d'affichage. La liste sert deux fois : au verbe lui-meme
// (VERB_HEAD_BODY) et a la lecture des options `-I`/`-i` et `-E`/`-e`.
const DISPLAY_NAMES =
  "cat|type|gc|sls|strings|get-content|select-string|head|tail|less|more|nl" +
  "|tac|od|xxd|base64|sort|shuf|dd|format-hex|import-csv";
// Une liste d'options (revue ai-01 du 31/12, rx#5989). `main` sautait TOUT mot
// en `-…` devant la commande de `xargs`, `timeout`, `nice` et `nohup`. Une
// liste fermee d'options en laisse passer (`xargs -rn1`, `xargs -0r`,
// `timeout -v 5`, `nice --` : 17 formes que `main` refusait et qui affichent le
// fichier). La lecture est donc : tout mot en `-…` est une option ; elle prend
// AUSSI le mot suivant quand elle attend une valeur (`taking`) :
//   - un groupe d'options courtes sans valeur (`flags`) fini par une option a
//     valeur (`valued`) : `-n 5`, `-rn 1`, `-iu HOME`. Une valeur collee
//     (`-n5`, `-rn1`, `-uHOME`) reste dans le mot ;
//   - une option longue a valeur (`longValued`), sans `=` ;
//   - `extra` : les lettres ou la casse decide (voir `xargs`).
// Une valeur ne commence pas par `-` (`nice -n -5` : deux mots en `-…`).
// REGLE DE TEMPS : les deux lectures d'un mot s'excluent (la seconde porte la
// negation de la premiere), un texte n'a donc qu'un decoupage.
const optionList = (flags, valued, longValued, extra) => {
  const taking =
    "(?:-(?:" + (flags ? "[" + flags + "]*" : "") + "[" + valued + "]|-(?:" + longValued + "))" +
    CMD_WS + "(?!-)" + OPT_VALUE + CMD_WS + (extra ? "|" + extra : "") + ")";
  return "(?:" + taking + "|(?!" + taking + ")-\\S+" + CMD_WS + "|-" + CMD_WS + ")*";
};
// `env` : `-S` n'attend pas de valeur ici, son argument EST la commande
// (`env -S cat .env` affiche le fichier). `-` seul vaut `-i`.
const ENV_OPTS = optionList("i0v", "uCa", "unset|chdir|argv0");
// `command` : `-p` (PATH par defaut) et `--` ; `-v`/`-V` n'en prennent pas
// (ils affichent le chemin d'un programme, ils ne l'executent pas).
const COMMAND_OPTS =
  "(?:(?:-[p](?![\\w-])|--(?![\\w-]))" + CMD_WS + ")*";
// `exec` : `-c` (environnement vide), `-l` (shell de connexion), `-a` (nom du
// programme, valeur). Il n'a pas d'option longue.
const EXEC_OPTS = optionList("cl", "a", "(?!)");
const NICE_OPTS = optionList("", "n", "adjustment");
// `timeout` : la duree suit les options.
const TIMEOUT_OPTS = optionList("fpv", "ks", "kill-after|signal");
// `xargs` : la garde lit sans la casse, or `-P`, `-L`, `-I` et `-E` prennent
// une valeur alors que `-p`, `-l`, `-i` et `-e` n'en prennent pas. C'est la
// valeur qui tranche : un nombre pour `-P` et `-L` ; pour `-I` et `-E`, un mot
// qui n'est ni un verbe d'affichage ni une enveloppe (`xargs -i cat .env` lit,
// `xargs -I X cat .env` aussi).
const XARGS_OPTS = optionList(
  "0rtxop",
  "nsda",
  "max-args|max-procs|max-chars|delimiter|arg-file|process-slot-var",
  "-[0rtxop]*[pl]" + CMD_WS + "\\d+" + CMD_WS +
    "|-[0rtxop]*[ie]" + CMD_WS + "(?!-)(?!" + ENV_PATH + "(?:" + DISPLAY_NAMES +
    "|env|xargs|timeout|nice|nohup|stdbuf|sudo|command|exec|cmd|powershell|pwsh)(?![\\w-]))" +
    OPT_VALUE + CMD_WS
);
// `stdbuf` : le mode est colle (`-o0`, `-oL`) ou separe (`-o L`).
const STDBUF_OPTS = optionList("", "ioe", "input|output|error");

// Une enveloppe bash qui prend la commande en dernier argument. La liste est
// ouverte : une enveloppe non listee est un residu mesure (voir la doc).
const BASH_ENVELOPE =
  "(?:" +
  ENV_PATH + "sudo\\s+" +
  "|command\\s+" + COMMAND_OPTS +
  "|exec\\s+" + EXEC_OPTS +
  "|" + ENV_PATH + "env\\s+" + ENV_OPTS +
  "|" + ENV_PATH + "xargs\\s+" + XARGS_OPTS +
  "|" + ENV_PATH + "timeout\\s+" + TIMEOUT_OPTS + "\\d+(?:\\.\\d+)?[smhd]?\\s+" +
  "|" + ENV_PATH + "nice\\s+" + NICE_OPTS +
  "|" + ENV_PATH + "nohup\\s+(?:-\\S+\\s+)*" +
  "|" + ENV_PATH + "stdbuf\\s+" + STDBUF_OPTS +
  "|coproc\\s+" +
  ")";

// Une enveloppe : un programme qui lance la commande. `env` est suivi de ses
// affectations par la chaine elle-meme (pas de quantification imbriquee : une
// commande `env A=1 A=1 …` ne doit pas faire exploser le backtracking).
// Le parcours principal garde la grammaire `-` sous les deux outils (#5536) :
// la grammaire `[-/]` ne sert qu'a la relecture du corps, elle seule la lit.
const VERB_ENVELOPE =
  "(?:" +
  VERB_ASSIGN +
  "|" + CMD_CHAIN +
  "|" + CMD_PREFIX +
  "|" + CMD_START +
  "|" + PS_GRAMMARS.dash.envelope +
  "|" + BASH_ENVELOPE + ")";
// Regle de temps (revue rx#5449, 21/12) : un texte sans aucun interrupteur
// terminal ne peut ouvrir aucune enveloppe PowerShell — le motif de l'enveloppe
// (`PS_GRAMMARS.dash.envelope`) l'exige. Le test de presence est une condition
// NECESSAIRE : construit sur le motif de l'interrupteur terminal lui-meme
// (`psTerminal`, prefixe de la grammaire), il ne peut pas manquer une forme que
// l'enveloppe accepterait. Il eteint deux lectures quadratiques mesurees sur
// `main` (`powershell -x ` et `powershell -x "` repetes : l'etoile de
// commutateurs consomme la chaine des `-x <mot>` puis echoue, et le motif etait
// relance a chaque `powershell` — 8,6 s a 8000 sur `main`, 9,7 s sur la tete
// rebasee). Le parcours principal garde la grammaire `-` sous les deux outils
// (#5536) : c'est son interrupteur terminal qui est teste ici.
const PS_TERMINAL_RE = new RegExp(psTerminal("-"), "i");
// La meme pour la grammaire `[-/]`, que la relecture du corps emploie sous
// l'outil PowerShell (#5536) : son interrupteur terminal lit aussi `/Command`,
// que celui de la grammaire `-` ne voit pas — tester celui-la sur un texte
// qui ne porte que la forme `/` laisserait passer l'enveloppe sans la relire.
const PS_SLASH_TERMINAL_RE = new RegExp(psTerminal("[-/]"), "i");
// L'enveloppe sans l'alternative PowerShell, pour un texte qui ne porte aucun
// interrupteur terminal : l'alternative ne peut pas y matcher, la retirer ne
// change aucun verdict (meme groupe de capture, meme ordre).
const VERB_ENVELOPE_NO_PS =
  "(?:" +
  VERB_ASSIGN +
  "|" + CMD_CHAIN +
  "|" + CMD_PREFIX +
  "|" + CMD_START +
  "|" + BASH_ENVELOPE + ")";

// Verbe d'affichage en position de commande : debut, apres un separateur shell,
// apres une enveloppe (sudo, env, cmd, powershell) ou un mot-cle, ou un prefixe
// de chemin (/usr/bin/, .\), avec ou sans .exe/.com. head/tail/less/more/nl
// sont ajoutes a la liste de l'issue : ils impriment un fichier comme cat, sans
// eux la garde se contourne en changeant un mot (signale dans la PR).
// La derniere branche est un SAUT, pas un verbe (groupe 1 defini) : un
// separateur suivi de sa suite d'espacements, quand aucun verbe ne suit. Sans
// elle, l'essai echoue apres avoir parcouru la suite et le moteur recommence a
// chaque fin de ligne DANS la suite : 50 Ko de fins de ligne sans verbe
// valaient 26 s et 100 Ko plus de 60 s (mesure du 12/12, `main` et tete
// 78d83595). Le saut consomme la suite en une fois : 0,13 a 0,21 s jusqu'a
// 200 Ko. Le saut est filtre par l'enveloppe `VERB_RE` ci-dessous.
// Residu mesure, non corrige : les prefixes d'enveloppe separes par des fins
// de ligne restent quadratiques (leur `\s+` absorbe la fin de ligne qui
// ouvrirait le suivant). Voir la doc, section « Temps de réponse » de
// `credential-read-guard.md`.
//
// Le prefixe de chemin est une suite de morceaux qui finissent chacun par une
// barre (`/usr/bin/`, `.\`), et sa classe ne contient PAS la barre oblique
// inverse : un texte n'a qu'un decoupage. Avec elle dans la classe
// (`[\w.:+~\\-]*[\\/]`, toutes les tetes jusqu'ici et `main`), une suite de n
// barres obliques inverses en avait 2^(n-1) des que le verbe ne suivait pas :
// 22 valaient 0,87 s et 24 3,3 s sur `main` (mesure du 12/12 ; 0,15 s a
// present). Meme langage reconnu, seul le temps change.
// La tete du verbe : un mot-cle optionnel, un prefixe de chemin, puis le
// verbe. Elle se lit seule (depuis un guillemet) ou precedee d'une chaine
// d'enveloppes (apres un separateur shell, une affectation PowerShell ou un
// `$(`).
//
// L'ANTISLASH DE CONTINUATION colle au verbe compte comme un separateur : sous
// bash, `cat` + antislash + fin de ligne + ` <cible>` devient `cat <cible>` et
// LIT le fichier (mesure 11/12, ce siege : 9 formes lues en vrai shell -- `cat`,
// `head`, `tail -n 1`, `nl`, `less`, `command cat`, la forme quotee, CRLF et
// tabulation ; la forme #5287 a, elle, un ESPACE devant l'antislash).
// Sans l'antislash dans la regarde ci-dessous, la passe principale ne voyait
// pas le verbe (il etait suivi de l'antislash, hors du jeu de caracteres) et
// la passe sur le texte joint le sautait (verbe intact). L'antislash est donc
// dans la regarde ; l'espace qui suit la fin de ligne reste ce qui fait la
// difference entre `cat <cible>` (lu) et `cat<cible>` (commande inexistante).
// Le `<` COLLE (#5323, rx#5346) : `cat<cible` et `cat< cible` sont un verbe
// suivi d'une redirection d'entree -- sous bash, `cat<.env` lit le fichier
// (le nom devient son entree standard) ; la redirection collee n'etait pas
// dans la regarde, le verbe n'etait donc pas vu et la cible passait (mesure
// 12/12 sur ce siege : exit 0 pour `cat<.env`, `cat< .env`, `cat</tmp/x/.env`).
// Effet assume : sous PowerShell, `<` est un operateur reserve (erreur de
// syntaxe, rien n'est lu) -- la garde refuse la forme quand meme (rx#5346).
// #5331 (decision ai-01 du 30/12, point 1) : la liste s'allonge des SEULS
// programmes qui ne savent que TOUT montrer -- `tac`, `od`, `xxd`, `base64`,
// `sort`, `shuf`, `dd` (operande `if=`), `Format-Hex`, `Import-Csv`. Un programme
// qui ne montre que les NOMS des reglages (`grep`, `sed`, `awk`, `cut`, `tr`,
// `findstr`) et un programme qui ne montre rien (`wc`, `Get-Item`, `cp`) restent
// hors liste : les refuser pousserait vers un detour pour une lecture benigne.
// `dd` ne lit que son operande `if=` : le jeton `if=<cible>` porte la variante
// `<cible>` (cf. `variants`), donc `dd if=<cible>` est lu comme les autres
// verbes d'affichage.
const VERB_HEAD_BODY =
  String.raw`(?:${VERB_KEYWORD}\s+(?:-\S+\s+)*)?(?:[\w.:+~-]*[\\/])*(?:${DISPLAY_NAMES})(?:\.exe|\.com)?`;
const VERB_HEAD = String.raw`${VERB_HEAD_BODY}(?=[\s"'\`(<|)]|\\\s|$)`;
// #5809 : dans une commande composee, le verbe peut n'avoir aucun operande
// (`{ cat; } < .env` -- le `;` suit le verbe, la regarde de `VERB_HEAD` ne
// l'accepte pas) : la passe composee construit sa propre expression sur
// `VERB_HEAD_BODY` (COMPOUND_VERB_AT_RE, plus bas), avec une regarde etendue.
// Un commentaire de bloc PowerShell FERME (`<# ... #>`) peut tenir la position
// de commande avant le verbe : `<# note #> Get-Content .env` et
// `echo hi; <# c #> Get-Content .env` lisent le fichier (mesure 14/12, 5.1 et 7)
// alors que la garde rendait 0 (#5397 -- le `>` de fermeture n'est pas un
// separateur). Le prefixe tolere donc de zero a quatre commentaires fermes
// entre le separateur (ou le debut du texte) et la chaine d'enveloppes.
// Le prefixe est BORNE, comme le reste de la passe (regle de temps, « La fin »).
// - Corps TEMPERE : ni `#>` ni `<#` a l'interieur, 1024 caracteres au plus. Un
//   `<#` a l'interieur ferme la lecture : chaque debut de lecture ne parcourt
//   que la suite jusqu'au `<#` suivant, et deux lectures ne se recouvrent pas.
//   Sans cela, un `<#` orphelin relisait la fin du texte DEPUIS CHAQUE
//   separateur (`;<#` x N, 200 Ko : 0,77 a 0,88 s sur la premiere forme de ce
//   port ; `main` : 0,22 a 0,26 s ; avec : 0,24 s).
// - 4 commentaires au plus : un commentaire finit par sa suite d'espacements,
//   qui absorbe la fin de ligne -- separateur -- qui ouvrirait le suivant. Une
//   suite non bornee relisait la fin du texte depuis chaque fin de ligne
//   (`<# a #>` + fin de ligne, x N : 4,3 s a 60 Ko, 17 s a 120 Ko, aucun
//   verdict en 30 s a 200 Ko ; avec la borne : 0,14 a 0,21 s ; `main` : 0,13 a
//   0,22 s).
// Mesure du 16/12 sur ce siege, processus `node` complet. Avec les deux bornes,
// les familles mesurees tiennent le temps de `main` (0,16 a 0,24 s a 200 Ko).
// Residus mesures, non corriges : un commentaire de plus de 1024 caracteres, un
// commentaire qui contient `<#`, plus de quatre commentaires consecutifs.
// Voir la doc.
const BLOCK_COMMENT = String.raw`(?:<#(?:(?!#>|<#)[\s\S]){0,1024}#>\s*){0,4}`;
function verbPatternSource(envelope) {
  return (
  // branche 1 : un separateur shell (sans le guillemet), le debut du texte, une
  // affectation de PowerShell ou un `$(`, puis une chaine d'enveloppes et la
  // tete du verbe.
  String.raw`(?:^|[${VERB_SEP_NOQUOTE}]|\$\(|${PS_ASSIGN})\s*(?:&\s*)?${BLOCK_COMMENT}(?:${envelope})*${VERB_HEAD}` +
  // branche 2 : un guillemet, puis une chaine d'enveloppes BORNEE (4 au plus),
  // puis la tete du verbe. La chaine est bornee parce qu'un guillemet est un
  // debut de lecture : sans la borne, chaque guillemet relirait la suite de la
  // ligne jusqu'a son bout (regle de temps, « La fin » — les familles
  // quadratiques mesurees le 12/12).
  // Elle ne l'est pas au point de ne plus rien lire derriere un guillemet : une
  // chaine lancee qui commence par une enveloppe LIT le fichier (mesure en vrai
  // shell, 12/12 : `bash -c "command cat X"`, `bash -c "env FOO=1 cat X"`,
  // `sh -c "cat X"`, `c="command cat X"; $c`,
  // `powershell -NoProfile -Command "cmd /c type X"` (5.1 et 7), et
  // `$c = "cmd /c type X"; cmd /c $c` : les six lisent le fichier). Mesure du
  // 12/12 par le vrai garde : sur l'arbre de la fusion `main` + #5317, sans
  // cette branche, quatre des six passaient (les deux autres etaient refusees
  // par un autre chemin) ; `main` + #5317 les refuse toutes les six.
  // Le nombre d'enveloppes est borne, la lecture depuis un guillemet est donc
  // bornee elle aussi : les familles mesurees restent sous 0,3 s (12/12).
  String.raw`|"\s*(?:${envelope}){0,4}${BLOCK_COMMENT}${VERB_HEAD}` +
  // branche de saut : voir le commentaire au-dessus (String.raw : `\s` reste `\s`)
  String.raw`|([${VERB_SEP}]\s*)`
  );
}
const VERB_PATTERN = new RegExp(verbPatternSource(VERB_ENVELOPE), "gi");
// Regle de temps (revue rx#5449, 21/12) : un texte sans interrupteur terminal
// (cf. PS_TERMINAL_RE) est lu sans l'alternative PS_ENVELOPE, qui ne peut pas y
// matcher ; meme source, meme groupe de capture (branches 1 et 2).
const VERB_PATTERN_NO_PS = new RegExp(verbPatternSource(VERB_ENVELOPE_NO_PS), "gi");

// --- #5331, revue ai-01 12/12 23:46Z : la ZONE cmd.exe ------------------------
//
// La regarde resserree ci-dessus a rouvert une lecture. cmd.exe reconnait sa
// commande INTERNE malgre l'antislash colle au mot, et l'antislash ouvre un
// chemin depuis la RACINE du lecteur du dossier courant :
// `cmd /c "type\<chemin>\sub\.claude.json"` LIT le fichier depuis PowerShell
// 5.1, depuis PowerShell 7 et depuis Git Bash (mesure 13/12, ce siege : marqueur
// imprime ; meme lecture sur ai-01, revue du 12/12). Le nom nu `type\.env`
// designe `<lecteur>:\.env` : lu seulement si ce fichier y est -- et depuis
// Git Bash sans guillemets, bash mange l'antislash, cmd recoit `type.env` et
// lit le `.env` du dossier. Un antislash DOUBLE est replie en un seul par Git
// Bash et lit aussi (sous PowerShell, c'est un chemin UNC : rien n'est lu).
// Ces formes refusaient sur main (antislash nu dans la regarde) et sortaient a
// 0 sur la tete 998219ed de la PR. Hors de cmd, `type\<cible>` ne lit rien --
// bash : echappement ; PowerShell : commande introuvable -- et l'antislash nu
// refusait a tort les chemins dont un composant s'appelle `cat` ou `type`. La
// regarde ne peut donc pas etre la meme partout.
//
// Regle : une commande qui MENTIONNE cmd (le mot `cmd`, `cmd.exe` ou `ComSpec`,
// N'IMPORTE OU : `echo 'type\.env' | cmd` met le verbe AVANT le mot cmd -- la
// zone la refuse par nom, cette entree standard n'a rien lu sur ce siege ;
// `$env:ComSpec /c` et `Start-Process cmd` ne sont pas une tete `cmd /c`) ouvre
// une zone cmd : un `type` en position de commande, suivi de la regarde de
// main, est un verbe. Trois limites, mesurees (13/12, ce siege, cmd.exe de
// Windows 11) :
//   - PAS de prefixe de chemin : `C:\src\type\a.txt` reste un chemin, sous cmd
//     comme ailleurs ;
//   - `type` SEULEMENT : c'est le seul verbe de la liste interne a cmd.exe. Les
//     commandes externes (`more`, `strings`) gardent l'antislash dans leur nom
//     (`more\<cible>` : chemin introuvable, rien n'est lu) ;
//   - l'antislash SEUL : colle a `type`, il ouvre un chemin depuis la racine du
//     lecteur du dossier courant (`type\Users\MYIA\.claude.json`) -- et il est
//     suivi de n'importe quoi : la virgule, le point-virgule et le signe egal
//     colles a l'antislash (`type\;.env`) lisent aussi, d'ou les separateurs
//     propres a la zone (TOKEN_SPLIT_CMD_RE) et un point-virgule qui n'y ferme
//     le segment qu'hors des guillemets de cmd (segmentEnd).
// Hors de la regle, mesure le meme jour et toujours NON couvert -- issue 5363
// pour les commandes EXTERNES : a separateur colle, `cat,.env` et `more^.env`
// passent le separateur au programme (`,.env` : fichier introuvable, rien n'est
// lu -- mesure 14/12, ce siege, marqueur synthetique).
//
// #5363, mesure 14/12 (ce siege, cmd.exe 10.0.26300, PowerShell 5.1 et 7, Git
// Bash, marqueur synthetique) : dans la zone, le verbe se reconnait comme
// cmd.exe le lit lui-meme.
//   - le CIRCONFLEXE est son caractere d'echappement : retire du mot du verbe
//     AVANT la reconnaissance (`t^ype .env`, `ty^pe`, `typ^e`, `t^y^p^e` et
//     `^type .env`, `^t^ype .env` LISENT le fichier ; `t^^ype`, `^^type` et
//     `^^t^ype` ont un circonflexe litteral, commande inconnue) ;
//   - SEPARE COLLE AU VERBE, un point-virgule, une virgule ou un signe egal est
//     un separateur d'arguments (`type;.env`, `type,.env`, `type=.env`, et
//     `type,\<chemin>` depuis la racine du lecteur : LUS) ; le point colle l'est
//     aussi, mais il RESTE dans l'operande (`type.env` lit `.env`,
//     `type.claude.json` lit `.claude.json` ; `type.a.txt` cherche `.a.txt` ;
//     `type.\dev\x` est un chemin, pas le verbe) ;
//   - le circonflexe colle au verbe disparait devant un separateur ou un blanc
//     (`type^.env`, `type^;.env`, `type^ .env` : LUS) ; devant une lettre il
//     SOUDE (`type^credentials.json` : commande inconnue) ;
//   - `+`, `[` et `]` ne separent que suivis d'un blanc ou d'un separateur
//     (`type+ .env`, `type[ .env`, `type] .env`, `type+,credentials.json`,
//     `type[=credentials.json`, `type]=.env` : LUS ; colles a l'operande,
//     fichier introuvable).
// Sans guillemets, PowerShell et Git Bash passent le mot colle tel quel a
// cmd.exe (`cmd /c type,.env` LIT) -- sauf le point-virgule, qui est celui du
// shell exterieur et le separe (rien n'est lu : segmentEnd le garde).
// Le verbe garde ainsi jusqu'a un circonflexe par lettre ; il n'est reconnu
// qu'en position de commande, `type` SEULEMENT. Le circonflexe en tete du mot
// compte pour la premiere lettre (`^t^ype` lit) : deux circonflexes avant une
// lettre sont un circonflexe litteral, jamais un verbe (`^^type` ne lit rien).
// La regarde reste resserree partout ailleurs. La zone est relue sur le texte
// JOINT : `c` + antislash + fin de ligne + `md /c "type\.env"` forme `cmd`.
const CMD_MENTION_RE = /(?:^|[^\w.])(?:cmd(?:\.exe)?|comspec)(?![\w])/i;
const CMD_TYPE_RE = new RegExp(
  String.raw`(?:^|[|;&(\n\`"'$]|\$\()\s*(?:&\s*)?(?:(?:sudo|command|exec)\s+|env\s+(?:\w+=\S*\s+)*|\w+=\S*\s+|cmd(?:\.exe)?\s+(?:\/+[a-z]\s+)*\/+[ck]\s+|powershell(?:\.exe)?\s+(?:-\w+\s+)*-command\s+)*((?:\^?t)(?:\^?y)(?:\^?p)(?:\^?e)(?:\.exe)?)(?=[\s"'\\\`(|),;=]|\.(?![\\/])|\^(?![\w^])|[+\[\]](?=[\s,;=])|$)`,
  "gi"
);
// #5418 : la zone cmd.exe, pour les programmes EXTERNES de la liste. Un
// SEPARATEUR COLLE au nom du programme et suivi d'un blanc termine le mot du
// programme pour cmd.exe : le programme recoit un operande propre et LIT
// (`cat, .env`, `cat; .env`, `cat= .env`, `cat^ .env`, `cat/ .env`). La regarde
// de VERB_HEAD ne voit pas ce verbe (le separateur colle n'y est pas) et la
// zone ne relisait que `type` : 17 faux negatifs sur `main`, mesure po-2023 du
// 14/12 en vrai shell (marqueurs synthetiques), reproduits sur le hook.
// Re-mesure po-2026 du 17/12, meme methode, cmd.exe 10.0.26300 :
//   lus      `cat,, x`, `cat=, x`, `cat,^ x`, `cat^, x` ; sous Git Bash hors
//            guillemets `cat\; x`, `cat\, x`, `cat\^ x`, `cat\= x`, `cat\/ x`
//            (l'antislash est celui de bash : cmd.exe recoit le separateur) ;
//            `cmd /c "cmd /c cat; x"` (point-virgule entre les guillemets d'un
//            cmd imbrique) ; `c^at, x` -- circonflexe DANS le mot du programme,
//            #5416 : hors de cette regle, qui cherche le programme litteral.
//   non lus  `cat^^ x` (`cat^`), `cat\; x` et `cat\/ x` ENTRE guillemets
//            (l'antislash parvient a cmd.exe : programme `cat\`), `cat; x` HORS
//            guillemets (le point-virgule coupe le shell exterieur, bash comme
//            PowerShell). `cat/ x` : lu sur po-2023, non lu sur po-2026.
//   Revue po-2024 du 17/12 (revue 6386045218, cmd.exe 10.0.26300, Git Bash) :
//   les BARRES OBLIQUES repetees lisent -- `cmd //c "cat// .env"`,
//   `cat/// .env`, `cat//// .env`, `head// .env`, `tail/// .env` impriment la
//   sentinelle (la mesure « non lu » de po-2026 venait de PowerShell, ou `cat`
//   n'est pas dans le PATH). Le groupe 5 accepte donc toute suite de
//   separateurs `[,;=^/]+` et non plus une barre seule. Sans blanc
//   (`cat//a.txt`) rien n'est lu : hors regle. Sur-refus assume :
//   `cmd /c more// .env` sous PowerShell (« Parametre non valide - // ») entre
//   dans le motif et est refuse.
//   Refuses quand meme, par nom (commandes invalides) : `cat^^ x`, `more, x`
//   (acces refuse au fichier `,`, mesure po-2023), `cat\; x` sous PowerShell
//   (l'antislash y est livre tel quel : non lu SUPPOSE, non mesure).
// Sans le blanc (`cat,.env`, `cat^.env`), le separateur reste dans l'operande
// et RIEN n'est lu (mesures 13/12 et 14/12) : hors regle.
// Groupes : 1 = prefixe de chemin du programme, 2 = programme, 3 = `.exe` /
// `.com`, 4 = antislash d'echappement du shell, 5 = separateur et blancs.
// L'enveloppe est celle de CMD_TYPE_RE, recopiee a dessein : cette expression
// n'est pas modifiee ici, pour laisser rx#5413 (qui la reecrit) fusionner sans
// conflit.
const CMD_EXT_HEAD = String.raw`(?:^|[|;&(\n\`"'$]|\$\()\s*(?:&\s*)?(?:(?:sudo|command|exec)\s+|env\s+(?:\w+=\S*\s+)*|\w+=\S*\s+|cmd(?:\.exe)?\s+(?:\/+[a-z]\s+)*\/+[ck]\s+|powershell(?:\.exe)?\s+(?:-\w+\s+)*-command\s+)*`;
const CMD_EXT_RE = new RegExp(
  CMD_EXT_HEAD +
    "(" +
    String.raw`(?:[\w.:+~-]*[\\/])*` +
    ")" +
    "((?:cat|strings|head|tail|less|more|nl))" +
    "((?:\\.exe|\\.com)?)" +
    "(\\\\)?([,;=^/]+\\s+)",
  "gi"
);

// #5416 : le circonflexe DANS le mot d'un programme EXTERNE de la liste, dans la
// zone cmd.exe. cmd.exe retire le circonflexe avant de resoudre le programme
// (`c^at` = `cat`, `mo^re` = `more`, meme entre guillemets) ; le mot n'est plus
// reconnu par VERB_RE et la garde sortait 0. Un circonflexe par lettre au plus :
// `c^^at` (deux colles) est un circonlexe litteral, le programme `c^at` n'existe
// pas et rien n'est lu -- ces formes ne matchent pas ce motif.
// Le prefixe (position de commande + enveloppes) est copie de CMD_TYPE_RE
// (#5363 l'a reecrite pour `type` ; cette regle ne la touche pas). Le verbe
// interne `type` reste a #5363 ; ce motif ne porte que les programmes externes.
// Nom distinct de `CMD_CARET_RE` (le retrait du circonflexe des jetons, #5363).
// La regarde accepte la famille de separateurs colles de #5418 (`[,;=^/]+`
// suivi d'un blanc). L'antislash de bash colle (`c^at\, x`, Git Bash hors
// guillemets) etait deja accepte par la classe d'origine, ou `\` figure.
// Mesure po-2027 du 21/12 (cmd.exe 10.0.26100, PowerShell 5.1, Git Bash,
// fixtures synthetiques) -- `c^at, x`, `c^at^ x`, `c^at; x` (entre guillemets),
// `c^at= x`, `c^at/ x`, `c^at,, x` et, sous Git Bash hors guillemets,
// `c^at\, x` lisent le fichier.
// Sur-refus assumes : le `;` n'est pas conditionne au guillemet du shell
// exterieur (CONTRAIREMENT a CMD_EXT_RE, qui lit ce guillemet) et `mo^re, x`
// est refuse alors que more.com echoue sur `,` sur ce siege. `c^^at, x` ne lit
// rien (programme `c^at`) et ne matche pas ce motif.
// #5589 (rx#5506) : cmd.exe retire le circonflexe dans TOUT le mot du
// programme, SUFFIXE compris (`more.^com`, `mo^re.^com`, `mo^re.^com^ `,
// `cat.e^xe`, `cat.^exe`, `c^at.^exe`) -- mesure po-2024 du 21/12, cmd.exe
// 10.0.26100, routes PowerShell et Git Bash : le fichier est lu, la garde
// sortait 0 (le suffixe etait litteral dans ce motif et le verbe nu saute par
// le filtre `indexOf("^")` ci-dessous). Le circonflexe peut aussi preceder le
// point : `more^.com` lit vraiment le fichier sous cmd.exe (mesure ai-01 du
// 23/12, rx#5654). Un circonflexe par lettre au plus, devant le point compris :
// `mo^re.^.com` devient `more..com` (programme inconnu) et `mo^^re.^com`
// devient `mo^re.com` -- ni l'un ni l'autre ne lit, et aucun ne matche ce motif.
const CMD_CARET_SUFFIX = String.raw`\^?\.(?:\^?e)(?:\^?x)(?:\^?e)|\^?\.(?:\^?c)(?:\^?o)(?:\^?m)`;
const CMD_CARET_VERBS = ["cat", "gc", "sls", "strings", "get-content", "select-string", "head", "tail", "less", "more", "nl"];
const CMD_CARET_VERB =
  "(?:" +
  CMD_CARET_VERBS.map((v) =>
    Array.from(v)
      .map((ch) => "\\^?" + ch)
      .join("")
  ).join("|") +
  ")(?:" + CMD_CARET_SUFFIX + ")?";
// Revue ai-01 du 23/12 (rx#5668, 6472740047) : la regarde du verbe a
// circonflexe n'avait pas de `<`, alors que celle de `VERB_HEAD` l'a (#5323,
// rx#5346). `cmd /c "mo^re<.env"`, `more^.com<.env`, `more.^com<.env` et
// `c^at^.exe<.env` lisaient le fichier (cmd.exe : le nom colle devient l'entree
// standard du programme) et la garde sortait 0, alors que `cmd /c "more<.env"`
// etait refuse. Mesure ai-01 du 23/12, repro po-2027 le meme jour (cmd.exe
// 10.0.26100, PowerShell 5.1, pwsh 7, Git Bash, fixture synthetique) : ces
// 4 formes LU / 0, 13 refus avec les variantes de la suite ; `c^at^.exe` ne
// lit que la ou `Git\usr\bin` est dans le PATH. Le segment du verbe commence
// sur le `<` : scanSegment l'ouvre comme la redirection collee de #5323.
const CMD_CARET_VERB_RE = new RegExp(
  String.raw`(?:^|[|;&(\n\`"'$]|\$\()\s*(?:&\s*)?(?:(?:sudo|command|exec)\s+|env\s+(?:\w+=\S*\s+)*|\w+=\S*\s+|cmd(?:\.exe)?\s+(?:\/+[a-z]\s+)*\/+[ck]\s+|powershell(?:\.exe)?\s+(?:-\w+\s+)*-command\s+)*(${CMD_CARET_VERB})(?=[\s"'\\\`(<|)]|[,;=^/]+\s+|$)`,
  "gi"
);

// `VERB_RE` n'est pas l'expression mais son enveloppe : `exec` ne rend QUE les
// correspondances de verbe. Une correspondance de saut est consommee et passee.
// Ainsi tout lecteur du motif ignore le saut sans avoir a le connaitre : un
// lecteur qui prendrait un saut pour un verbe lirait comme son operande le
// segment qui suit la suite d'espacements. Mesure du 12/12 sur l'arbre ou la
// passe sur le texte joint (#5317) lisait l'expression nue : `$x = ` +
// continuation + ` .env` et `echo a; ` + continuation + ` .env` etaient refuses,
// alors que `main`, #5317 seule et cette branche seule les passent.
// Meme contrat qu'une expression globale : `lastIndex` se lit et s'ecrit, et
// un echec de `exec` le remet a zero.
let verbLastIndex = 0;
// Regle de temps (revue rx#5449, 21/12) : le test d'interrupteur terminal relit
// tout le texte. `exec` est rappele pour chaque correspondance du MEME texte
// (20 000 verbes sur 254 Ko : 2 167 ms sur ai-01, 116 ms sur `main`) : le test
// est fait une fois par texte, retenu avec le texte qui l'a produit.
let verbTestedText = null;
let verbHasTerminal = false;
const VERB_RE = {
  exec(text) {
    // Regle de temps (revue rx#5449, 21/12) : sans interrupteur terminal dans
    // le texte, PS_ENVELOPE ne peut matcher nulle part (cf. PS_TERMINAL_RE).
    if (text !== verbTestedText) {
      verbTestedText = text;
      verbHasTerminal = PS_TERMINAL_RE.test(text);
    }
    const re = verbHasTerminal ? VERB_PATTERN : VERB_PATTERN_NO_PS;
    re.lastIndex = verbLastIndex;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m[1] === undefined) {
        verbLastIndex = re.lastIndex;
        return m;
      }
    }
    verbLastIndex = 0;
    return null;
  },
  get lastIndex() {
    return verbLastIndex;
  },
  set lastIndex(value) {
    verbLastIndex = value;
  },
};

// Decoupe en jetons : espaces, operateurs shell et guillemets. Un chemin quote
// ("$HOME/.claude/settings.json") sort en un seul jeton.
const TOKEN_SPLIT_RE = /[\s|;&<>()"'`]+/;
// Zone cmd.exe (#5331) : la virgule, le point-virgule et le signe egal y sont
// des SEPARATEURS D'ARGUMENTS de la commande interne, pas des fins de commande
// -- `type\;.env` lit `.env`. Ils decoupent donc les jetons du segment du
// verbe. Le point n'y decoupe rien (#5363) : colle au verbe, il RESTE dans
// l'operande (`type.env` lit `.env`, `type.a.txt` cherche `.a.txt`).
const TOKEN_SPLIT_CMD_RE = /[\s|;&<>()"'`=,]+/;
// Outil PowerShell (#5315, famille 3) : la VIRGULE y est l'operateur de
// tableau — `Get-Content .env,x.txt` passe au verbe les DEUX chemins, et le
// fichier est lu. Elle separe donc les jetons comme en zone cmd.exe, hors
// de cette zone (`cmd` a deja TOKEN_SPLIT_CMD_RE). Un chemin qui contiendrait
// une virgule entre guillemets est lu comme deux jetons : sur-refus assume.
const TOKEN_SPLIT_PS_RE = /[\s|;&<>()"'`,]+/;

// Forme collee `-Param:valeur` (PowerShell). Deux parametres portent une
// valeur que le verbe ne lit PAS comme un chemin : `pattern` (un motif
// recherche) et `exclude` (un nom a ecarter) — cf. variants.
const PARAM_COLON_RE = /^-([A-Za-z][A-Za-z0-9-]*):/;
const NON_PATH_PARAM_RE = /^(pattern|exclude)$/i;

// Volet `pattern-glob` (#5912, mesure myia-web1 du 31/12) : la valeur d'un
// MOTIF n'est pas un operande de chemin. Le parametre `-Pattern`
// (Select-String) et l'operande de droite des operateurs `-match` /
// `-replace` portent une expression reguliere, pas un nom de fichier.
// Sous PowerShell, le decoupage en jetons coupe une chaine citee a ses `<`
// et `>` (separateurs de redirection) : le motif `<title>.*</title>` devient
// `title`, `.*`, `/title` -- et le fragment `.*` est un joker qui atteint
// `.env` (mesure web1 : `Select-String -Path '…\appcmd.exe' -Pattern
// '<title>.*</title>'` etait refuse a tort). Le texte d'un motif est retire
// du segment AVANT le decoupage : cf. psWithoutPatternValues.
const PS_PATTERN_PARAM_RE = /(?:^|[\s|;&(<{])-(pattern)(?![A-Za-z0-9-])/gi;
const PS_PATTERN_OP_RE =
  /(?:^|[\s|;&(<{])-(notmatch|imatch|cmatch|ireplace|creplace|match|replace)(?![A-Za-z0-9-])/gi;

// `*>` : sous PowerShell, le `*` est le SPECIFICATEUR du flux redirige (tous les
// flux), pas un operande. Sous bash, `*>` n'est PAS un operateur : le lexer
// donne le mot `*` — un joker qui atteint `credentials.json` — puis la
// redirection `>…`. La regle ne vaut donc QUE pour l'outil PowerShell, et la
// ou PowerShell est le lexer.
// Mesure du parsing PowerShell (5.1 et 7.7.0, 11/12) : `*` colle a `>` et en
// debut de jeton, c'est TOUJOURS l'operateur de redirection (`cat *>` : aucun
// argument) ; `*1>`, `.e*>`, `?*>` et `` `*` `` restent des operandes.
const SPEC_START_RE = /[\s|;&)]$/;

// Blancs du lexer PowerShell (mesure sur l'analyseur 5.1 et 7.7.0, 11/12) :
// ceux de JavaScript `\s`, sans U+FEFF, plus U+0085.
const PS_SPACE_CLASS = "\\t\\n\\v\\f\\r \\u0085\\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000";
const PS_SPACE_RE = new RegExp("[" + PS_SPACE_CLASS + "]");

// Un `#` ouvre un commentaire A COUP SUR quand il commence un jeton : en tete
// du texte, ou apres un blanc top-level, `;`, `|`, `&`, `(`, `{` ou `,`.
// Apres autre chose (une lettre, `$`, `=`, `>`, `)`, `}`, une quote fermante,
// `${x}`...), l'analyseur PowerShell ouvre un commentaire dans certains
// contextes et lit le `#` comme faisant partie du jeton dans d'autres : le
// scan ne tranche pas, la suite du texte est INCONNUE.
const COMMENT_BEFORE_RE = new RegExp("[" + PS_SPACE_CLASS + ";|&({,]");

// Debut de commentaire certain dans les DEUX shells (stripComments) : un `#` en
// tete du texte, ou apres un espace, une tabulation, une fin de ligne, `;`,
// `|`, `&` ou `(`. Ni retour chariot (un blanc pour PowerShell, une lettre
// pour bash : `cat x` + CR + `# note` + espace + `.env` lit `.env` sous bash),
// ni `)` ni `{` : le scan ne retire que ce dont les deux shells conviennent.
const COMMENT_START_RE = /^[ \t\n;|&(]$/;

// Ou PowerShell est-il le lexer ? Rend, pour chaque caractere de la commande,
// vrai s'il est lu hors de toute chaine, de tout commentaire et de tout jeton
// que le scan sait borner. Le scan suit le LEXEUR de PowerShell (mesure sur
// l'analyseur 5.1 et 7.7.0, 11/12), pas sa grammaire :
//   - l'antislash n'echappe rien ; le backtick echappe le caractere suivant,
//     une fin de ligne incluse ;
//   - `''` (entre simples) et `""` (entre doubles) echappent une quote ;
//   - `$(` dans une chaine double rouvre une expression, avec ses propres
//     chaines et ses parentheses : `$$` est la VARIABLE AUTOMATIQUE (le
//     dernier jeton de la ligne precedente), donc une paire de `$` est
//     litterale (`$$(`), et une suite IMPAIRE de `$` non echappes laisse le
//     dernier `$` rouvrir l'expression (`$$$(`). Un `$` ECHAPPE par un
//     backtick est litteral et ne participe PAS a la paire : ``a`$$(…)``
//     reexecute la sous-expression, ``a`$$$(…)`` non (mesure 5.1 et 7.7.0,
//     12/12) ;
//   - `${nom}` est un seul jeton, lu jusqu'au PREMIER `}` ;
//   - `#` en debut de jeton : commentaire jusqu'au premier `\r` ou `\n`.
// Toute construction que ce scan ne sait pas lire rend la suite INCONNUE :
// plus rien n'y est retire.
//   - un guillemet typographique (U+2018 a U+201F), MEME dans une chaine : il
//     ferme une chaine ouverte par une quote ASCII, ou ouvre un jeton ;
//   - un `#` dont le role depend du mode de l'analyseur (voir ci-dessus) ;
//   - `${` sans `}`, ou suivi d'autre chose qu'un nom ;
//   - chaine multiligne `@'` ou `@"`, commentaire de bloc `<#`, arret
//     d'analyse `--%`, backtick suivi d'un guillemet double hors chaine.
// Pourquoi couper large : un `*>` que ce scan lit hors chaine alors que
// PowerShell le lit DANS une chaine serait retire a tort, et un `*` ecrit
// dans une chaine est un joker que le fournisseur de fichiers developpe. Un
// `*>` tenu a tort pour du texte n'est juste pas retire (lecture de `main`).
function topLevelMap(text) {
  const n = text.length;
  const top = new Array(n);
  // Carte parallele (mesure 14/12, revue web1 6323559684) : `sub[i]` vaut 1
  // quand le caractere i est lu dans une sous-expression `$(` encore OUVERTE
  // (une frame `paren` est sur la pile). Un `|`, un `;` ou une fin de ligne y
  // sont top-level — du code — sans etre une fin d'instruction.
  const sub = new Array(n);
  let parens = 0; // frames `paren` ouvertes
  const stack = [];
  let unknown = false;
  // Index du premier caractere INCONNU (-1 s'il n'y en a pas) : tout ce qui
  // suit est lu hors niveau, sans qu'on sache pourquoi — ni chaine, ni
  // commentaire, ni echappement. La regle fail-closed d'un segment redirige
  // (cf. isDynamicAfterRedirect) en a besoin : hors niveau ne dit pas « rien
  // a executer ».
  let unknownFrom = -1;
  let i = 0;
  // La carte rend { top, sub, unknownFrom } : `top[i]` dit si le caractere i
  // est top-level (lu par PowerShell comme du code).
  const giveUp = () => {
    if (unknownFrom === -1) unknownFrom = i;
    unknown = true;
  };
  // Nombre de `$` NON echappes dans la suite en cours, modulo 2 : 0 = la suite
  // est paire (`$$` = variable automatique, litteral), 1 = la suite est
  // impaire (le dernier `$` peut rouvrir une sous-expression).
  let dollars = 0;
  // `${` en position i : un seul jeton, ferme au PREMIER `}`. Rend l'index de
  // ce `}` quand le contenu est un nom de variable, -1 sinon.
  const bracedEnd = (at) => {
    const close = text.indexOf("}", at + 2);
    return close === -1 || !/^[\p{L}\p{Nd}_.:]+$/u.test(text.slice(at + 2, close)) ? -1 : close;
  };
  while (i < n) {
    if (unknown) {
      top[i] = false;
      i += 1;
      continue;
    }
    const c = text[i];
    const prev = i ? text[i - 1] : "";
    const frame = stack[stack.length - 1];
    if (parens > 0) sub[i] = 1;
    if (c >= "‘" && c <= "‟") {
      giveUp();
      continue;
    }
    if (c === "$" && text[i + 1] === "{" && !(frame && frame.q === "'")) {
      const close = bracedEnd(i);
      if (close === -1) {
        giveUp();
        continue;
      }
      for (let k = i; k <= close; k++) top[k] = false;
      dollars = 0;
      i = close + 1;
      continue;
    }
    if (frame && frame.q) {
      top[i] = false;
      if (c === "`" && frame.q === '"') {
        if (i + 1 < n) top[i + 1] = false;
        // Le caractere echappe est litteral : un `$` echappe casse la suite
        // de `$` (il ne forme pas une paire avec le suivant).
        dollars = 0;
        i += 2;
        continue;
      }
      if (c === "$" && frame.q === '"') {
        // Suite de `$` non echappes : `$$` est la variable automatique, donc
        // une paire est litterale ; seule une suite IMPAIRE laisse le dernier
        // `$` rouvrir une sous-expression.
        if (dollars % 2 === 0) {
          if (text[i + 1] === "(") {
            stack.push({ paren: 1 });
            parens += 1;
            dollars = 0;
            i += 2;
            continue;
          }
          if (text[i + 1] === "$") {
            dollars = 1;
            i += 1;
            continue;
          }
        }
        dollars = 0;
      }
      if (c === frame.q) {
        if (text[i + 1] === c) i += 2;
        else {
          stack.pop();
          dollars = 0;
          i += 1;
        }
      } else i += 1;
      continue;
    }
    top[i] = true;
    if (c === "'" || c === '"') {
      if (text[i + 1] === c) {
        if (i + 1 < n) top[i + 1] = true;
        i += 2;
      } else {
        stack.push({ q: c });
        dollars = 0;
        i += 1;
      }
      continue;
    }
    if (c === "`") {
      if (text[i + 1] === '"') {
        giveUp();
        continue;
      }
      // Le caractere echappe est hors du texte lisible ; une fin de ligne CRLF
      // echappee compte pour UN caractere (ses deux morceaux).
      const step = text[i + 1] === "\r" && text[i + 2] === "\n" ? 3 : 2;
      for (let k = i + 1; k < Math.min(i + step, n); k++) top[k] = false;
      i += step;
      continue;
    }
    if (c === "@" && (text[i + 1] === "'" || text[i + 1] === '"')) {
      giveUp();
      continue;
    }
    if (c === "<" && text[i + 1] === "#") {
      giveUp();
      continue;
    }
    if (c === "#") {
      if (prev !== "" && (top[i - 1] !== true || !COMMENT_BEFORE_RE.test(prev))) {
        giveUp();
        continue;
      }
      let end = i;
      while (end < n && text[end] !== "\n" && text[end] !== "\r") end += 1;
      for (let k = i; k < end; k++) top[k] = false;
      i = end;
      continue;
    }
    if (c === "-" && text.startsWith("--%", i)) {
      giveUp();
      continue;
    }
    if (frame && frame.paren) {
      if (c === "(") frame.paren += 1;
      else if (c === ")" && --frame.paren === 0) {
        stack.pop();
        parens -= 1;
      }
    }
    i += 1;
  }
  return { top, sub, unknownFrom };
}

// Le verbe est-il nourri par un pipeline ? Un `|` hors guillemets, dans la
// meme instruction, donne au verbe ce que le segment precedent produirait :
// `Get-ChildItem * | Get-Content *> journal` lit tout le dossier, et le joker
// n'est pas dans le segment du verbe. La garde ne suit pas les pipelines : ce
// segment garde la lecture de `main`. L'instruction se ferme sur `;`, et sur
// une fin de ligne qui ne continue rien : `|`, `{`, `(`, `,` ou `=` en fin de
// ligne la laissent ouverte (`Get-ChildItem * |` puis le verbe a la ligne).
// Un caractere hors chaine (commentaire, ligne vide, fin de ligne echappee par
// un backtick) entre le `|` et le verbe ne ferme pas le pipeline (mesure 5.1
// et 7.7.0, 11/12). Dans le doute le verbe est lu comme nourri, et la garde
// refuse.
// Le verbe matche commence souvent par le `|` lui-meme (`ls | cat`) : la carte
// ci-dessous vaut donc au `|` comme au verbe.
// MESURE 12/12 : le regard arriere etait O(texte) PAR VERBE — 2 000 verbes sur
// 42 Ko donnaient 9 187 ms sur la tete, 70 ms sur `main` (la suite de tests,
// elle, ne le voyait pas : elle n'a jamais eu 2 000 verbes). La carte est des
//ormais calculee UNE FOIS sur toute la commande, en une passe lineaire.
const CONTINUES_LINE_RE = /[|{(,=]/;
// #5315, famille 4 : un verbe d'affichage NOURRI PAR UN PIPELINE lit les
// fichiers que l'etage amont produit quand cet etage est un fournisseur de
// fichiers PowerShell (`Get-ChildItem * | Get-Content` lit tout le dossier,
// `gci | cat` aussi : `cat`/`type`/`gc` sont ses alias). Un etage de texte
// (`git status 2>&1 | cat`) ne donne que des chaines au verbe — deja la
// lecture de `main`, assertion verte de la suite. L'etage amont est reconnu a
// sa tete de commande ; le drapeau suit la chaine de pipes jusqu'au verbe.
// `$x = Get-ChildItem * | Get-Content` : l'affectation fait partie de l'etage.
// Revue 6386045218 (P3, 17/12) : un etage fournisseur ENVELOPPE lit aussi --
// `(gci) | gc`, `@(gci) | gc`, `& "Get-ChildItem" | gc` impriment le fichier en
// shell reel (5.1 et 7.6) et passaient. La tete de l'etage peut etre precede
// d'une parenthese (ouvrante, eventuellement apres `@`) et le nom entre
// guillemets derriere `&`.
const FILE_SOURCE_STAGE_RE =
  /^\s*(?:(?:\$[\w:{}.]+\s*=\s*))?(?:[(@]\s*)*(?:&\s*["']?)?(?:(?:[\w.-]+[\\/])?)(?:get-childitem|gci|ls|dir|get-item|gi|resolve-path|rvpa)(?![A-Za-z0-9_-])/i;
function pipeFeedMap(text, top) {
  const n = text.length;
  const fed = new Array(n);
  const fileFed = new Array(n);
  const srcStage = new Array(n); // l'etage fournisseur qui borne l'enumeration courante
  let open = false; // un `|` top-level est ouvert ?
  let hasFileSource = false; // un etage amont de l'instruction est un fournisseur de fichiers ?
  let safeSrc = null; // l'etage fournisseur dont l'enumeration est bornee (source)
  let depth = 0; // profondeur de bloc `{}` : un `|` dans un bloc casse la chaine
  let stageStart = 0; // debut de l'etage courant (apres le dernier `|` ou la fin d'instruction)
  let lastSig = ""; // dernier caractere top-level significant (ni blanc ni hors-chaine)
  for (let i = 0; i < n; i++) {
    if (!top[i]) {
      // hors chaine ou en commentaire : l'etat du pipeline ne change pas, et
      // ce caractere n'est pas significant.
      fed[i] = open;
      fileFed[i] = open && hasFileSource;
      srcStage[i] = open ? safeSrc : null;
      continue;
    }
    const c = text[i];
    if (c === "\n" || c === "\r") {
      // une fin de ligne qui ne continue rien ferme l'instruction
      if (!CONTINUES_LINE_RE.test(lastSig)) {
        open = false;
        hasFileSource = false;
        safeSrc = null;
        stageStart = i + 1;
      }
      fed[i] = open;
      fileFed[i] = open && hasFileSource;
      srcStage[i] = open ? safeSrc : null;
      continue;
    }
    if (c === ";") {
      open = false;
      hasFileSource = false;
      safeSrc = null;
      lastSig = c;
      stageStart = i + 1;
      fed[i] = open;
      fileFed[i] = false;
      srcStage[i] = null;
      continue;
    }
    if (c === "|") {
      const stageText = text.slice(stageStart, i);
      const inBlock = depth > 0;
      if (FILE_SOURCE_STAGE_RE.test(stageText)) {
        hasFileSource = true;
        // l'etage qui enumere devient la source : c'est lui qui borne les noms
        // produits ; dans un bloc, le fragment n'est pas lisible -> source nulle
        safeSrc = inBlock ? null : stageText;
      } else if (inBlock || !TRANSPARENT_STAGE_RE.test(stageText)) {
        // un etage qui ne fait que filtrer ou ordonner garde la source ; tout
        // autre etage peut produire n'importe quoi : la source n'est plus bornee
        safeSrc = null;
      }
      open = true;
      lastSig = c;
      stageStart = i + 1;
      fed[i] = true;
      fileFed[i] = hasFileSource;
      srcStage[i] = safeSrc;
      continue;
    }
    if (c === "{") {
      depth += 1;
    } else if (c === "}") {
      depth -= 1;
      if (depth < 0) depth = 0;
    }
    if (PS_SPACE_RE.test(c)) {
      fed[i] = open;
      fileFed[i] = open && hasFileSource;
      srcStage[i] = open ? safeSrc : null;
      continue;
    }
    lastSig = c;
    fed[i] = open;
    fileFed[i] = open && hasFileSource;
    srcStage[i] = open ? safeSrc : null;
  }
  return { fed, fileFed, srcStage };
}

// --- #5331 : une source de pipeline BORNE ---------------------------------------
//
// La famille 4 refuse tout verbe d'affichage nourri par un pipeline dont un
// etage amont enumere des fichiers : le verbe sans operande lit ce que l'etage
// enumere. Le refus est mesure et sans lecture (ai-01, 27/12 : deux extraits du
// skill de tick de la flotte Maintenance refuses sur ce siege, la cible etant
// `$_.FullName` d'un glob `*.alert` ou `$_.PSPath` d'une cle de registre).
//
// Deux sources sont PROUVABLEMENT exemptes de fichier de cles :
//
//   - l'ENUMERATION d'un joker qui n'atteint aucun nom canonique de fichier de
//     cles (`*.alert`) : les noms produits sont ceux du joker, et le garde
//     autorise deja a lire explicitement un chemin que ce joker borne ;
//   - le REGISTRE (`HKCU:\...`) : les objets enumeres sont des CLES, pas des
//     fichiers ; le chemin lu doit garder l'espace de noms (`$_.FullName`,
//     `$_.PSPath`) pour ne pas pouvoir nommer un fichier.
//
// L'operande doit etre l'objet du pipeline (`$_`, `$PSItem`, avec ou sans
// membre) : la lecture porte alors sur ce que la source a produit, rien
// d'autre. Tout le reste -- dossier, `*`, `-Recurse`, operande litteral,
// source non bornee -- reste refuse comme avant.

// Un chemin de registre : les objets enumeres sont des cles, pas des fichiers.
const REGISTRY_PATH_RE =
  /^(?:Microsoft\.PowerShell\.Core\\)?(?:Registry::|HK(?:CU|LM|CR|U|CC|PD|BC):|HKEY_[A-Z_]+)/i;
// Un etage qui ne fait que FILTRER ou ORDONNER les objets qu'il recoit ne les
// change pas : la source du pipeline reste la meme.
const TRANSPARENT_STAGE_RE =
  /^\s*(?:(?:\$[\w:{}.]+\s*=\s*))?(?:[(@]\s*)*(?:&\s*["']?)?(?:(?:[\w.-]+[\\/])?)(?:where-object|where|sort-object|sort)(?![A-Za-z0-9_-])/i;
// Les options qui portent une valeur : leur valeur n'est pas un chemin.
const STAGE_VALUE_OPTS = new Set([
  "path", "literalpath", "filter", "include", "exclude", "depth", "maxdepth", "mindepth",
  "tail", "head", "totalcount", "encoding", "delimiter", "first", "last", "skip",
  "readcount", "credential", "erroraction", "warningaction", "informationaction",
  "progressaction", "errorvariable", "warningvariable", "informationvariable",
  "outvariable", "pipelinevariable", "buffer",
]);
// Les options qui ELARGISSENT l'enumeration : les noms produits ne sont plus
// ceux du joker (`-Recurse` descend dans les sous-dossiers, `-Filter` et
// `-Include` re-selectionnent, `-FollowSymlink` sort du dossier nomme).
const STAGE_WIDENING_OPTS = new Set([
  "recurse", "depth", "maxdepth", "mindepth", "filter", "include", "exclude",
  "followsymlink", "attributes",
]);
// L'objet du pipeline : `$_` ou `$PSItem`, avec ou sans membre.
const PIPELINE_ITEM_RE = /^\$(?:_|PSItem)(?:\.(FullName|PSPath|Name|PSChildName))?$/i;

// Le chemin que l'etage fournisseur nomme, et la nature de sa source :
// `{ path, registry }`, ou null quand la source n'est pas bornable (pas de
// chemin, plusieurs chemins, une option qui elargit l'enumeration).
function stageSourcePath(stageText) {
  const m = FILE_SOURCE_STAGE_RE.exec(stageText);
  if (!m) return null;
  const toks = tokensOf(stageText.slice(m[0].length), false, true);
  let path = null;
  for (let i = 0; i < toks.length; i++) {
    const t = toks[i];
    if (t.charAt(0) === "-") {
      const colon = t.indexOf(":");
      const name = (colon === -1 ? t : t.slice(0, colon)).replace(/^-+/, "").toLowerCase();
      if (STAGE_WIDENING_OPTS.has(name)) return null;
      if (colon !== -1) {
        // forme `-Path:valeur` : la valeur est collee a l'option
        if (name === "path") {
          const val = t.slice(colon + 1);
          if (!val) return null;
          if (path !== null) return null;
          path = val;
        }
        continue;
      }
      if (STAGE_VALUE_OPTS.has(name)) i += 1;
      continue;
    }
    if (path !== null) return null; // plusieurs chemins : la borne ne tient plus
    path = t;
  }
  if (path === null) return null; // aucun chemin : l'etage enumere le dossier courant
  return { path: path, registry: REGISTRY_PATH_RE.test(path) };
}

// La source borne-t-elle les noms qu'elle produit ?
function sourceIsBounded(src, cwd, anchors) {
  if (src.registry) return true;
  // le nom produit est celui du dernier segment : il doit etre borne par un
  // joker. Sans joker, l'etage enumere le CONTENU d'un dossier : les noms sont
  // libres (`Get-ChildItem C:\dir`).
  const base = splitPath(normalize(src.path)).base;
  if (!hasWildcard(base)) return false;
  // le joker ne doit atteindre aucun nom canonique de fichier de cles : c'est
  // la meme regle que celle qui vaut pour une lecture explicite de ce chemin.
  if (classifyTokens([src.path], cwd, anchors)) return false;
  return true;
}

// #5331 (revue ai-01 du 30/12, point 2) : les verbes ajoutes le 30/12 et la
// regle « liste de fichiers en pipeline ».
//
//   - Les six PROGRAMMES EXTERNES (`tac`, `od`, `xxd`, `base64`, `shuf`, `dd`)
//     n'entrent pas dans la regle : un programme externe ne recoit du pipeline
//     que des chaines sur son entree standard -- des NOMS de fichiers, jamais
//     leur contenu (`Get-ChildItem | tac` imprime les noms a l'envers).
//   - `Import-Csv` prend ses chemins DU pipeline, par nom de propriete : sans
//     operande (`Get-ChildItem *.csv | Import-Csv`, refuser etait un
//     sur-refus). Il lit bien les fichiers enumeres, la regle s'applique donc a
//     lui -- sans exiger l'operande `$_`, qui n'est pas sa forme d'usage. La
//     source doit rester BORNEE : `Get-ChildItem | Import-Csv` (tout le dossier
//     courant) AFFICHE le fichier (mesure du 30/12, ce siege, pwsh 7).
//   - `Format-Hex` prend lui aussi ses chemins du pipeline et AFFICHE le
//     contenu (`Get-ChildItem | Format-Hex`, mesure du 30/12, 5.1 et 7) : il
//     reste dans la regle comme `Get-Content`, operande `$_` exigee.
const PIPELINE_FED_IGNORED_RE = /^(?:tac|od|xxd|base64|shuf|dd)$/;

// Le verbe lit-il l'objet du pipeline, et la source est-elle bornee ?
// `operandOptional` : le verbe prend ses chemins du pipeline par nom de
// propriete -- l'operande `$_` est admis mais non exigee (`Import-Csv`).
function pipelineReadAllowed(ctx, verbIndex, tokens, cwd, anchors, operandOptional) {
  if (!ctx || !ctx.srcStage) return false;
  const srcText = ctx.srcStage[verbIndex];
  if (!srcText) return false;
  const src = stageSourcePath(srcText);
  if (!src) return false;
  // l'operande : l'objet du pipeline, et lui seul
  let item = null;
  for (const tok of tokens) {
    const m = PIPELINE_ITEM_RE.exec(tok);
    if (m) {
      item = m[1] ? m[1].toLowerCase() : "";
      break;
    }
  }
  if (item === null && !operandOptional) return false;
  if (src.registry) {
    if (item === null) return true;
    // une cle de registre : le chemin lu doit garder l'espace de noms, sinon
    // le nom nu serait resolu contre le dossier courant
    return item === "fullname" || item === "pspath";
  }
  if (!sourceIsBounded(src, cwd, anchors)) return false;
  return true;
}

// Retire le `*` d'une redirection tous flux (`*>`, `*>>`, `*>&1`), dans le
// segment qui commence a `from` du texte. Cinq conditions, toutes
// necessaires : le `*` COMMENCE un jeton (precede d'un blanc, d'un separateur
// ou de `)`) et est colle a `>` ; PowerShell est le lexer a cet endroit --
// le `*`, le `>` et le caractere qui precede sont top-level
// (`top[from + i]`) ; le verbe n'est pas nourri par un pipeline ; le segment
// ne porte aucune VIRGULE -- `Get-Content .env,x.txt *> journal` lit les deux
// fichiers, et la virgule n'est pas un separateur de jetons. Entre guillemets
// (`"*"`), un joker est developpe par le fournisseur de fichiers quand meme.
// Scan lineaire, sans backtracking : la regle ne peut qu'ENLEVER un jeton
// joker, jamais en ajouter un.
function stripRedirectSpecs(segment, from, top, text) {
  let out = "";
  let stars = 0;
  let at = -1;
  for (let i = 0; i < segment.length; i++) {
    const c = segment[i];
    const before = i ? segment[i - 1] : text[from - 1] || "";
    if (
      c === "*" &&
      segment[i + 1] === ">" &&
      top[from + i] === true &&
      top[from + i - 1] !== false &&
      top[from + i + 1] !== false &&
      SPEC_START_RE.test(before)
    ) {
      if (stars === 0) at = i;
      stars += 1;
      continue;
    }
    out += c;
  }
  return { seg: out, stars, at };
}

// Index du premier `>` top-level de la commande du verbe, avant tout
// separateur d'instruction top-level (fin de ligne, `;`, `|`, `&`) ; -1 s'il
// n'y en a pas.
function redirectIndex(segment, from, top) {
  for (let i = 0; i < segment.length; i++) {
    if (!top[from + i]) continue;
    const c = segment[i];
    if (c === "\n" || c === "\r" || c === ";" || c === "|" || c === "&") return -1;
    if (c === ">") return i;
  }
  return -1;
}

// La partie operande d'un segment, et la redirection qui l'accompagne : le
// texte qui suit le verbe, jusqu'au premier separateur d'instruction
// top-level (fin de ligne, `;`, `|`, `&`) — et, si la commande du verbe en
// porte une, jusqu'au premier `>` top-level.
// `null` si la commande du verbe ne porte AUCUNE redirection : le `*>` d'une
// AUTRE instruction ne dit rien de l'operande de ce verbe (repro 7474244979 :
// un verbe cite dans une chaine, une redirection dans la ligne suivante).
// Seuls les caracteres TOP-LEVEL sont retenus : un `$` dans une chaine n'est
// pas une variable, un `(` dans une chaine n'est pas une sous-expression.
function operandPart(segment, from, top) {
  const gt = redirectIndex(segment, from, top);
  return gt === -1 ? null : segment.slice(0, gt);
}

// Y a-t-il, dans le segment AVANT l'index `limit`, une fin de ligne qui soit
// une VRAIE fin d'instruction : top-niveau ET hors de toute sous-expression
// `$(` encore ouverte ? Dans une chaine entre guillemets doubles, `$(` rouvre
// du code : le `|`, le `;` et la fin de ligne qui suivent sont top-level sans
// pour autant finir l'instruction (mesure 14/12, revue web1 6323559684 :
// `Get-Content "$(gci $f |` + fin de ligne + `% Name)" *>&1` lisait le fichier
// en exit 0, la ou `main` refusait). `sub[i]` (cf. topLevelMap) dit si la
// fin de ligne est dans une sous-expression ouverte.
function instructionEndBefore(segment, from, limit, top, sub) {
  for (let k = 0; k < limit; k++) {
    const c = segment[k];
    if (c !== "\n" && c !== "\r") continue;
    if (top[from + k] === true && !(sub && sub[from + k])) return true;
  }
  return false;
}

// Ce qui suit la redirection, hors sa CIBLE. Sous PowerShell la redirection
// se place parmi les arguments, et ce qui vient APRES elle est encore un
// operande du verbe : `Get-Content *> journal (Get-ChildItem)` lit le dossier,
// `Get-Content *>&1 $f` lit `$f`. La cible d'une redirection vers un fichier
// (`*> journal`, `2> erreurs.log`) est ECRITE, jamais lue : un jeton, saute.
// Une duplication de flux (`*>&1`, `2>&1`) n'a pas de cible a sauter — le
// numero est la cible, et ce qui suit est un operande.
function afterRedirect(segment, gt, from, top) {
  const n = segment.length;
  const at = (k) => top[from + k] === true;
  const space = (c) => PS_SPACE_RE.test(c);
  const stop = (c) => space(c) || c === ";" || c === "|" || c === "&" || c === "<" || c === ">";
  let i = gt + 1;
  if (i < n && segment[i] === ">" && at(i)) i += 1; // ajout
  if (i < n && segment[i] === "&" && at(i)) {
    // duplication de flux : le numero est la cible
    i += 1;
    while (i < n && at(i) && segment[i] >= "0" && segment[i] <= "9") i += 1;
    return segment.slice(i);
  }
  while (i < n && at(i) && space(segment[i])) i += 1;
  if (i < n && at(i) && segment[i] === "(") {
    // une sous-expression : le groupe parenthese
    let depth = 0;
    for (; i < n; i++) {
      if (!at(i)) continue;
      if (segment[i] === "(") depth += 1;
      else if (segment[i] === ")" && --depth === 0) {
        i += 1;
        break;
      }
    }
    return segment.slice(i);
  }
  // un jeton : des caracteres top-level (un mot, une variable, `@(...)`) et
  // ce qui est hors niveau (chaine, `${...}`), jusqu'au prochain blanc ou
  // separateur top-level.
  for (; i < n; i++) {
    if (at(i) && stop(segment[i])) break;
  }
  return segment.slice(i);
}

// Un operande DYNAMIQUE : une sous-expression `(...)`, une variable `$...`,
// un tableau `@(...)`, un bloc de script `{...}`. Sa valeur n'est pas lisible
// dans le texte : le verbe lit un ensemble CALCULE. Seuls les caracteres
// top-level comptent (cf. operandPart) — PLUS un `$` dans une chaine DOUBLE :
// PowerShell y developpe la variable, et `Get-Content *>&1 "$f"` lit `$f`
// (mesure 13/12, verification independante, familles R/X : 16 formes). Une
// chaine SIMPLE est litterale (`'$f'` ne lit rien) et un commentaire — hors
// niveau dans la carte — reste muet.
function isDynamicOperand(segment, from, top) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < segment.length; i++) {
    const c = segment[i];
    if (inSingle) {
      if (c === "'") inSingle = false;
      continue;
    }
    if (inDouble) {
      if (c === "`") {
        i += 1;
        continue;
      }
      if (c === '"') {
        inDouble = false;
        continue;
      }
      if (c === "$") return true;
      continue;
    }
    if (top[from + i] !== true) continue;
    if (c === "`") {
      i += 1;
      continue;
    }
    if (c === "'") {
      inSingle = true;
      continue;
    }
    if (c === '"') {
      inDouble = true;
      continue;
    }
    if (c === "(" || c === "$" || c === "@" || c === "{") return true;
  }
  return false;
}

// La commande du verbe porte une redirection ET ce qui suit la redirection
// (hors cible) est un operande DYNAMIQUE, ou un texte que topLevelMap ne sait
// pas lire. Dans les deux cas le verbe lit un ensemble qu'on ne peut pas
// nommer dans le texte : on refuse (fail closed). Mesure 13/12 (revue web1
// 6318973663, BLOQUANT 1) : l'operande d'AVANT la redirection etait seul
// examine, et `Get-Content *> journal (Get-ChildItem -Force)` sortait a
// exit 0 la ou `main` sortait a exit 2. Un texte inconnu AVANT la redirection
// n'a pas besoin de cette regle : le `>` y est lu hors niveau, `operandPart`
// rend `null` et le `*` de `*>` n'est pas retire (lecture de `main`).
// Une redirection `*>` suivie d'une expression entre parentheses non citee
// (`Get-Content *> out.log(gci -Force)`) : le shell lie le groupe comme un
// ARGUMENT du verbe, pas comme la cible. Mesure 13/12 (verification
// independante, R11) : PowerShell 5.1 ecrit le contenu du dossier dans
// `out.log` (UTF-16LE, sentinelles de `.env` et `credentials.json`), pwsh
// 7.7.1 aussi ; `main` refusait la forme. Une cible de redirection ne porte pas
// de groupe non cite : refus.
function hasUnquotedGroupStart(s) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (inSingle) {
      if (c === "'") inSingle = false;
      continue;
    }
    if (inDouble) {
      if (c === "`") {
        i += 1;
        continue;
      }
      if (c === '"') inDouble = false;
      continue;
    }
    if (c === "'") {
      inSingle = true;
      continue;
    }
    if (c === '"') {
      inDouble = true;
      continue;
    }
    if (c === "(" || c === "{" || c === "@") return true;
  }
  return false;
}

function isDynamicAfterRedirect(raw, from, ctx) {
  const gt = redirectIndex(raw, from, ctx.top);
  if (gt === -1) return false;
  const after = afterRedirect(raw, gt, from, ctx.top);
  // Le texte d'un commentaire n'est pas lu par le shell : `Get-Content a *>
  // out.log # (gci -Force)` reste un passage (assertion de la suite). Le
  // groupe se cherche donc hors commentaires — depuis le `>`, CIBLE COMPRISE :
  // dans `Get-Content *> out.log(gci -Force)` le groupe est colle au jeton de
  // la cible, et `afterRedirect` arrete ce jeton au blanc suivant.
  if (hasUnquotedGroupStart(stripComments(raw.slice(gt), "PowerShell"))) return true;
  if (ctx.unknownFrom >= from + gt + 1 && ctx.unknownFrom < from + raw.length) return true;
  return isDynamicOperand(after, from + raw.length - after.length, ctx.top);
}

// --- Chemins -----------------------------------------------------------------

function normalize(raw) {
  const t = String(raw == null ? "" : raw)
    .trim()
    .replace(/^`+/, "") // echappement PowerShell d'un espace dans un chemin
    .replace(/\\/g, "/")
    .replace(/,+$/, "")
    .trim();
  // Segments `.` et `..` internes : `~/.claude/./settings.json` et
  // `~/.claude/x/../settings.json` se resolvent sur la cible et passaient en
  // exit 0 (revue Hermes 04:15Z puis ai-01 08:05Z, tete b3a09fe0). Replier
  // AVANT la decoupe. `~` n'est PAS resolu : le shell ne le resout pas dans le
  // texte de commande, et path.posix.normalize le laisse tel quel — seule la
  // partie relative est repliee.
  if (t.indexOf("/.") === -1) return t;
  const n = path.posix.normalize(t);
  return n === "." ? t : n;
}

function splitPath(t) {
  const idx = t.lastIndexOf("/");
  const rest = idx === -1 ? "" : t.slice(0, idx);
  const jdx = rest.lastIndexOf("/");
  return {
    base: idx === -1 ? t : t.slice(idx + 1),
    segs: t.toLowerCase().split("/"),
    parent: jdx === -1 ? rest : rest.slice(jdx + 1),
  };
}

function kindOf(base) {
  if (base === ".claude.json") return "claude-json";
  if (base === "credentials.json") return "credentials";
  if (base === ".env" || base.indexOf(".env.") === 0) return "dotenv";
  return ANCHORED[base] === ".claude" ? "claude-settings" : ANCHORED[base] === ".claudish" ? "claudish-config" : null;
}

// Un chemin -> la cible qu'il nomme, ou null. Seuls les deux derniers segments
// comptent : la cible se reconnait a son nom et a son dossier parent, quel que
// soit le prefixe (~, $HOME, $env:USERPROFILE, /c/Users/..., C:\Users\...).
//
// #5643 : pre-filtres exacts des fonctions appelees par jeton sur un segment
// long. Aucun ne change un verdict : chaque transformation de `normalize`
// (trim, retrait des backticks de tete et des virgules de fin, `\` -> `/`, repli
// des segments `.`/`..`) retire ou recopie des caracteres sans en inserer ; un
// nom canonique absent du texte brut ne peut donc pas apparaitre apres
// `normalize`. Le differentiel compare chaque fonction pre-filtree a sa version
// de reference sur le modele exhaustif.
function hasTargetWord(raw) {
  const s = String(raw == null ? "" : raw).toLowerCase().replace(/\\/g, "/");
  return s.indexOf("claude.json") !== -1 || s.indexOf("credentials.json") !== -1 || s.indexOf(".env") !== -1 ||
    s.indexOf("settings.json") !== -1 || s.indexOf("config.json") !== -1;
}
function hasAnchorWord(raw) {
  const s = String(raw == null ? "" : raw).toLowerCase();
  return s.indexOf(".claude") !== -1 || s.indexOf(".claudish") !== -1;
}
function hasWildcard(raw) {
  const s = String(raw == null ? "" : raw);
  return s.indexOf("*") !== -1 || s.indexOf("?") !== -1;
}
function classifyPath(raw) {
  if (!hasTargetWord(raw)) return null;
  const t = normalize(raw);
  if (!t || /[*?]/.test(t)) return null;
  const parts = splitPath(t);
  const base = parts.base.toLowerCase();
  const kind = kindOf(base);
  if (!kind) return null;
  const anchor = ANCHORED[base];
  if (anchor && parts.parent.toLowerCase() !== anchor) return null;
  return { kind, name: base, typed: String(raw == null ? "" : raw) };
}

function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// Joker contre un nom canonique, sans expression reguliere (#5402) : un
// operande de 15 000 etoiles faisait lever `SyntaxError: Invalid regular
// expression` a `new RegExp("^[^/]*[^/]*…")`, avalee par le `catch` d'entree du
// hook -> exit 0 (fail-open). Le scanners lineaire a deux pointeurs ne compile
// rien : `*` avale zero a plusieurs caracteres, `?` en avale un, le reste est
// compare sans la casse (les `\` sont deja normalises en `/` par `normalize`).
// Les runs d'etoiles se sautent d'un coup, donc un motif de N etoiles coute
// O(N + |nom|) — le nom canonique fait moins de 20 caracteres.
function globMatch(pattern, name) {
  const pat = String(pattern).toLowerCase();
  const str = String(name).toLowerCase();
  let p = 0;
  let s = 0;
  let star = -1;
  let mark = 0;
  while (s < str.length) {
    if (p < pat.length && pat[p] === "*") {
      // avaler toute la suite d'etoiles : `***` == `*`
      while (p < pat.length && pat[p] === "*") p += 1;
      star = p;
      mark = s;
      continue;
    }
    if (p < pat.length && (pat[p] === "?" || pat[p] === str[s])) {
      p += 1;
      s += 1;
      continue;
    }
    if (star !== -1) {
      p = star;
      mark += 1;
      s = mark;
      continue;
    }
    return false;
  }
  while (p < pat.length && pat[p] === "*") p += 1;
  return p === pat.length;
}

// Un joker est une cible s'il peut atteindre un nom canonique dans son dossier.
// Conservateur : `cat *.json` est refuse aussi bien que `cat .env*` — un faux
// positif coute une reecriture, un faux negatif coute une cle dans les captures.
function classifyGlob(raw, anchors) {
  if (!hasWildcard(raw)) return null;
  const t = normalize(raw);
  if (!/[*?]/.test(t)) return null;
  const parts = splitPath(t);
  const dirSegs = parts.segs.slice(0, -1);
  const canon = GLOB_CANON.slice();
  if (dirSegs.includes(".claude") || anchors.has(".claude")) canon.push("settings.json");
  if (dirSegs.includes(".claudish") || anchors.has(".claudish")) canon.push("config.json");
  for (const name of canon) {
    if (globMatch(parts.base, name)) return { kind: "glob", name, typed: String(raw || "") };
  }
  return null;
}

// Jeton qui ressemble a une cible sans etre une cible nommee exactement
// (`.env~`, `.claude.json.backup`, `.claude/settings.json.bak-...`) : doute de
// parse — laisse passer, compte. Une sauvegarde n'est PAS une des six cibles.
function isDoubtful(raw, anchors) {
  if (!hasTargetWord(raw)) return false;
  const t = normalize(raw);
  if (!t || /[*?]/.test(t)) return false;
  const parts = splitPath(t);
  const base = parts.base;
  if (base.indexOf(".env") === 0 || base.indexOf("claude.json") !== -1 || base.indexOf("credentials.json") !== -1) return true;
  if ((anchors.has(".claude") || parts.segs.includes(".claude")) && base.indexOf("settings.json") !== -1) return true;
  return (anchors.has(".claudish") || parts.segs.includes(".claudish")) && base.indexOf("config.json") !== -1;
}

// --- Commandes ---------------------------------------------------------------

// Fin du segment d'un verbe : premier separateur shell hors guillemets. Un
// chemin qui apparait AVANT le verbe, ou dans un autre segment, est l'operande
// d'une autre commande (`Test-Path X; cat Y`, `grep -c K .env | tail -1`).
//
// Continuation de ligne (#5287) : hors guillemets, une fin de ligne precedee
// d'un `\` (bash) ou d'un backtick (PowerShell) ne ferme pas le segment.
// `cat` + `\` + fin de ligne + `.env`, et `Get-Content` + backtick + fin de
// ligne + `.env`, lisaient le fichier en exit 0 (deux temoins web2, 10/12,
// reproduits en shell reel). La regle vaut pour les deux outils : elle
// n'etend que des segments, donc n'ouvre aucune passe. Les formes que le shell
// ne lit pas sont refusees quand meme (effets assumes, doc, limites connues).
const CONTINUATION_CHARS = "\\`";
// Un antislash seul dans une classe echappe le caractere qui suit : la classe
// est construite avec l'echappement de `escapeRegExp`, pas par concatenation.
const CONTINUATION_RE = new RegExp("[" + escapeRegExp(CONTINUATION_CHARS) + "]\\r?\\n", "g");

// Expression incomplete (#5287, mesure 10/12) : sous PowerShell, une virgule en
// fin de ligne ou une parenthese encore ouverte continuent aussi l'instruction,
// sans caractere de continuation. `Get-Content a.txt,` + fin de ligne + `.env`,
// et `Get-Content (` + fin de ligne + `.env` + fin de ligne + `)`, lisaient le
// fichier en exit 0. Meme remede, meme garantie : le segment ne fait que
// s'etendre. Sous bash une virgule ne continue rien (deux commandes, refusees
// a tort -- effet assume).
// Commentaire de bloc PowerShell (#5396, constat web2 14/12) : pour le lexer, un
// commentaire est un blanc. La fin de ligne -- ou le `|`, `;`, `&` -- qu'il
// contient ne termine donc pas l'instruction : `Get-Content <#` + fin de ligne +
// `x #> .env` LIT le fichier (mesure 14/12 sur ce siege, PowerShell 5.1.26100
// et 7.6.11, commande passee par -EncodedCommand et par script). Le segment du
// verbe se fermait a cette fin de ligne, et la cible n'etait plus l'operande
// d'aucun verbe : exit 0.
//
// Regle : a l'interieur d'un bloc qui se FERME plus loin dans le texte, ni une
// fin de ligne ni un separateur ne termine le segment. Tout le reste de la
// lecture (guillemets, parentheses, virgule, continuations) est inchange : le
// segment ne fait que s'etendre, il ne peut pas ouvrir de passe. Le bloc se
// ferme au PREMIER `#>` : les commentaires de bloc ne s'imbriquent pas (mesure
// 14/12, les deux moteurs : `Get-Content <# a <# b #> c #> .env` lit `c`).
// Un bloc qui ne se ferme pas n'ouvre rien : PowerShell n'execute rien apres
// lui (erreur d'analyse, mesure 14/12), la lecture est celle d'avant
// (`Get-Content <# x` + fin de ligne + `.env` : rien n'est lu, exit 0).
// Sous bash, `#` colle derriere `<` ouvre un commentaire de ligne et la
// commande echoue (mesure 14/12, Git Bash 5.2.37) : refus en trop assumes.
//
// Pour chaque position d'un texte, l'index du premier `#>` a partir de cette
// position (-1 s'il n'y en a pas) : une passe arriere, UNE fois par texte, a la
// premiere rencontre d'un `<#` -- un texte sans bloc ne paie rien.
let BLOCK_MEMO = { text: null, next: null };
function blockClosers(text) {
  if (BLOCK_MEMO.text !== text) {
    const n = text.length;
    const next = new Int32Array(n + 1).fill(-1);
    for (let p = n - 2; p >= 0; p--) next[p] = text[p] === "#" && text[p + 1] === ">" ? p : next[p + 1];
    BLOCK_MEMO = { text, next };
  }
  return BLOCK_MEMO.next;
}

// `cmd` (zone cmd.exe) : le point-virgule n'y ferme le segment que s'il est au
// DEHORS des guillemets de l'argument de cmd ET sans antislash devant. Entre ces
// guillemets, ou echappe par bash, il est a cmd.exe -- separateur d'arguments
// de la commande interne -- et la cible est lue (`type\;.env`). Ailleurs il
// ferme toujours. `quote0` : le guillemet qui ouvrait l'argument du verbe, deja
// consomme par la regle de la zone (null sinon).
// `strings` (#5331, outil Bash seulement) : pour chaque guillemet double qui
// OUvre une chaine, le contexte enregistre depuis l'origine par le lecteur a
// pile (`stripComments`, cle = indice de l'ouvrante). Une chaine double est alors
// lue sur l'etendue enregistree et non jusqu'au guillemet suivant.
function segmentEnd(command, from, limit, cmd, quote0, psBlock, resync, bash, strings) {
  let quote = quote0 || null;
  let inOpener = quote !== null; // dans le guillemet qui ouvrait l'argument de cmd
  let parens = 0; // parentheses ouvertes hors guillemets depuis le verbe
  const stop = limit === undefined ? command.length : Math.min(limit, command.length);
  let psClose = -2; // cf. #5439 ci-dessous : -2 rien mesure, -1 aucune fermeture jusqu'a stop
  let blockEnd = -1; // fin (exclue) du commentaire de bloc ouvert
  for (let i = from; i < stop; i++) {
    const c = command[i];
    // #5288 : fin de la chaine qui CONTENAIT le verbe (contextes enregistres
    // par stripComments, cf. la section #5288 ci-dessous). Le guillemet
    // fermant rend le contexte au niveau code : la suite du texte est lue
    // comme le shell la lit (le `;` qui suit FERME le segment). Sans cette
    // re-synchronisation, le segment du verbe deborde sur les segments
    // suivants et refuse une cible qui n'est pas lue.
    if (resync !== undefined && resync !== null && resync >= 0 && i === resync) {
      quote = null;
      inOpener = false;
      parens = 0;
      blockEnd = -1;
      continue;
    }
    // Dans le guillemet qui ouvrait l'argument de cmd : il se ferme au
    // guillemet suivant, `|` et `&` y separent encore deux commandes de
    // cmd.exe (`"type a.txt & echo .env"`), sauf le `&` d'une redirection de
    // flux, qui reste a la meme commande (`"type a.txt 2>&1 .env"` lit le
    // fichier : mesure 14/12 sur ce siege, cmd.exe 10.0.26100).
    if (inOpener) {
      if (c === "|" || (c === "&" && command[i - 1] !== ">")) return i;
      if (c === quote) {
        quote = null;
        inOpener = false;
      }
      continue;
    }
    // #5439 : dans l'argument cite d'une enveloppe PowerShell (psBlock), un
    // commentaire de BLOC `<# ... #>` est du texte mort pour PowerShell : un
    // `;`, un `|`, un `&` ou une fin de ligne qui s'y trouve ne ferme donc pas
    // le segment — `Get-Content <# ; #> .env` et la forme sur deux lignes
    // lisent `.env` (mesure shell reel, 5.1 et 7). Bloc non ferme (ou ferme
    // apres la borne) : rien n'est saute, le texte reste dans le scan (fail
    // closed, comme stripComments).
    // Regle de temps (revue rx#5449, 21/12) : `psClose` retient la premiere
    // fermeture `#>` trouvee (-1 : aucune jusqu'a `stop`). Un `<#` suivant la
    // reutilise ; la recherche ne depasse pas `stop` (une fermeture a la borne
    // ou au-dela ne fait rien sauter) et chaque recherche soit parcourt une
    // plage neuve, soit conclut pour de bon : le cout reste lineaire (40 000
    // `<#` non fermes : 3 472 ms sur ai-01, 81 ms sur `main`).
    if (psBlock && quote === null && c === "<" && command[i + 1] === "#") {
      if (psClose !== -1 && psClose < i + 2) {
        const off = command.slice(i + 2, stop).indexOf("#>");
        psClose = off === -1 ? -1 : i + 2 + off;
      }
      if (psClose !== -1) {
        i = psClose + 1;
        continue;
      }
    }
    if (quote === "'") {
      if (c === "'") {
        if (command[i + 1] === "'") {
          i += 1; // '' dans une chaine PowerShell
          continue;
        }
        quote = null;
      }
      continue;
    }
    if (quote === '"') {
      if (c === "\\" || c === "`") {
        i += 1; // \" (bash), `" (PowerShell)
        continue;
      }
      if (c === '"') quote = null;
      continue;
    }
    if (c === "'" || c === '"') {
      // #5331 : fin de chaine double LUE DEPUIS L'ORIGINE. La lecture a plat
      // s'arretait au premier guillemet venu ; dans le corps d'un heredoc ouvert
      // dans un `"$(…)"`, bash lit ce guillemet litteralement -- il ne ferme
      // rien. `cat "$(echo <<A` + fin de ligne + `"x` + fin de ligne + `A` +
      // fin de ligne + `)" .env` : le lecteur a plat fermait la chaine sur le
      // `"x` et coupait le segment sur la fin de ligne qui suivait ; la cible
      // sortait du segment (mesure 27/12, 160 formes, bash reel : le fichier
      // est lu). Le lecteur a pile saute le corps (cf. stripComments) : son
      // etendue est la bonne. Sans contexte enregistre a cet indice, ou chaine
      // non terminee (coupe #5288 de l'appelant), lecture a plat inchangee.
      // `strings` n'est remis que sous l'outil Bash (cf. scanSegment).
      const frame = strings && c === '"' ? strings.get(i) : null;
      if (frame && frame.closed) {
        i = frame.end;
        continue;
      }
      quote = c;
      continue;
    }
    // `<#` hors guillemets, hors d'un bloc deja ouvert : le bloc va jusqu'au premier `#>` qui suit.
    if (c === "<" && command[i + 1] === "#" && i >= blockEnd) {
      const close = blockClosers(command)[i + 2];
      if (close !== -1) blockEnd = close + 2;
    }
    if (c === "(") parens += 1;
    else if (c === ")" && parens > 0) parens -= 1;
    // Dans le bloc : ni la fin de ligne ni un separateur ne terminent le segment.
    if (i < blockEnd) continue;
    if (c === "\n") {
      // `\` ou backtick juste avant la fin de ligne (CRLF compris) : la ligne continue.
      const k = command[i - 1] === "\r" ? i - 2 : i - 1;
      if (k >= 0 && CONTINUATION_CHARS.indexOf(command[k]) !== -1) continue;
      // Expression incomplete : virgule en fin de ligne, ou parenthese ouverte.
      if ((k >= 0 && command[k] === ",") || parens > 0) continue;
      return i;
    }
    if (c === "|") return i;
    if (c === ";" && (!cmd || !escapedByBackslash(command, i))) return i;
    // `&` d'une redirection de flux (`2>&1`, `*>&1`, `1>&2`) : operateur de la
    // meme commande, pas un separateur. Ferme sur lui, le segment s'arretait a
    // `*>&1` et la cible qui suivait n'etait jamais examinee : `Get-Content *>&1
    // .env` passait (exit 0) alors que le shell reel lit le fichier (mesure
    // 5.1 et 7.7.0, 12/12 ; revue independante du 12/12). Sous bash, `cat 2>&1
    // .env` et `cat >&1 .env` lisaient de meme, et passaient aussi. Dans les
    // trois shells un `>` suivi de `&` est une redirection ; ne ferme que sur
    // le `&` OPERATEUR (appel, arriere-plan) : celui que ne precede pas `>`.
    // #5809 : sous le lexer Bash, un `&` suivi d'un `>` est aussi une
    // REDIRECTION (`&>`, `&>>` : sortie et erreur dans le fichier). Ferme sur
    // lui, le segment s'arretait avant elle : `cat &> out.txt < .env` lisait
    // le fichier et la garde sortait a 0 (mesure 26/12, vrai hook, cible
    // synthetique). `&&` garde son `&` OPERATEUR (le second), donc le segment
    // se ferme toujours sur lui. Hors du lexer Bash (`cmd.exe`, PowerShell),
    // `&>` n'est pas un operateur : le `&` y reste un separateur.
    // #5809 (suite, mesure 26/12 en shell reel) : sous bash, le `&` d'une
    // duplication d'ENTREE (`<&0`) est du meme operateur -- `cat <&0 .env`
    // lit le fichier (operande du verbe), et `{ cat; } <&0 < .env` aussi (la
    // redirection d'entree qui suit la remplace). Sous cmd.exe et PowerShell
    // `<&` n'est pas un operateur : le `&` y reste un separateur.
    if (
      c === "&" &&
      command[i - 1] !== ">" &&
      !(bash && command[i - 1] === "<") &&
      !(bash && command[i + 1] === ">")
    ) {
      return i;
    }
  }
  return stop;
}

// --- #5288 : l'etat de citation d'un verbe, lu depuis l'ORIGINE -------------
//
// Constat mesure (issue #5288, 24/12) : le segment d'un verbe d'affichage est
// lu DEPUIS le verbe, avec un etat de citation a plat (nulle). Quand le verbe
// est dans une chaine, la parite est inversee : le segment deborde sur les
// segments suivants et une cible nommee plus loin est refusee alors que rien
// n'est affiche. Trois formes mesurees sur `main` (exit 2 a tort) :
//
//   "n=$(@(Select-String -Path "$T\a.log" -Pattern 'x').Count)"; Test-Path .env
//   "n=$(@(Select-String -Path "$T\a.log" -Pattern 'x').Count)"; copy *.json bak
//   cat x.md 'y` + fin de ligne + `Test-Path .env` (Bash)
//
// Regle : l'etat de citation au verbe est lu depuis l'origine du texte, avec
// une PILE de contextes -- `code` (avec sa profondeur de parentheses),
// chaine double, chaine simple. Une `$(` (ou `@(`) DANS une chaine ouvre un
// contexte de code ; le `)` qui la ferme rend le contexte precedent (la
// chaine). Trois consequences :
//
//   - le segment du verbe est BORNE par la fin de la chaine qui le contient
//     (`resync` dans segmentEnd) : il ne peut plus deborder sur les segments
//     suivants ;
//   - a cette fin, la parite est RE-SYNCRONISEE (le guillemet fermant rend le
//     contexte au niveau code) : la suite du texte est lue comme le shell la
//     lit ;
//   - sous bash, une chaine NON TERMINEE rend mort le segment qui la contient :
//     le shell ne l'execute pas (« unexpected EOF »), donc rien n'est lu.
//
// Ce qui n'est PAS change : la lecture des jetons. Un jeton situe dans une
// chaine reste un jeton de la commande (les controles de la suite etablissent
// que `Write-Output "gc .env"` est refuse sur `main` : il le reste).
//
// Les contextes sont ceux de `stripComments` — le LECTEUR deja revu et
// eprouve du hook (antislash bash, chaine ANSI-C `$'…'`, substitution par
// backtick, `$(` imbrique, commentaire de bloc PowerShell). Les DUPLIQUER
// ici ouvrirait une divergence : `stripComments` les enregistre donc
// OPTIONNELLEMENT (3e argument `record`). Un contexte de chaine y porte
// { kind, start, end, closed } : `end` = index du caractere qui le ferme,
// `closed = false` si le texte finit avant.

// La chaine la plus interne encore ouverte (null si le verbe est au niveau
// code). Les contextes sont empiles dans l'ordre de leur ouverture : la
// chaine qui contient le verbe est la derniere rencontree en remontant.
function enclosingString(open) {
  return open.length ? open[open.length - 1] : null;
}

// #5331 (decision ai-01 du 30/12, point 3) : le verbe DANS UNE CHAINE.
//
// Les 13 chaines `Write-Host '… type .env'` de la revue du 12/12 (section 2)
// sont refusees alors que le shell ne lit rien : `Write-Host 'then type .env'`,
// `Write-Host "if type .env"`, ... `Write-Host "a!type .env"`. La cause est
// double : le mot-cle (`then`, `if`, ...) fait ouvrir une position de commande
// DANS la chaine, et la cible `.env` qui suit est lue comme l'operande du
// faux verbe (mesure 30/12 sur ce siege : `Write-Host 'then type foo.txt'`
// passe, la meme chaine sur `.env` sort a 2).
//
// Regle : sous l'outil PowerShell, la chaine citee est UN ARGUMENT LITTERAL
// d'une COMMANDE D'AFFICHAGE (`Write-Host`, `Write-Output`, `echo`) -- rien
// de son contenu ne s'execute. La levee est donc decidee par la POSITION de
// la chaine, jamais par le mot qui la commence.
//
// Revision ai-01 du 30/12 (rx#5989, point 1) : la regle precedente levait sur
// le MOT DE TETE (`then`, `if`, `return`, ...). Ce mot n'est pas une
// garantie : executees, les chaines `return gc <cible>` (par `iex` comme par
// `[scriptblock]::Create`) et, sous bash, `if cat <cible>; then :; fi`,
// `while`, `until`, `time` AFFICHENT le fichier (mesure du 30/12 sur ce
// siege, PowerShell 5.1.26100 et pwsh 7, sentinelle synthetique). La regle
// porte donc sur la position, et le mot de tete ne suffit plus.
//
// La chaine n'est lue que si TOUTES ces conditions sont reunies :
//   1. l'outil est PowerShell (famille #5288 : sous bash, une chaine reste
//      du code) ;
//   2. le verbe est du TEXTE de la chaine : il n'est pas le PREMIER mot du
//      contenu (une chaine dont le contenu commence par un verbe peut etre un
//      corps de commande : `bash -c "cat X"`, `cmd /c $c` ; c'est une borne de
//      PERIMETRE, `Write-Output 'cat .env'` reste refuse, comme sur `main`),
//      et il n'est pas dans une SOUS-EXPRESSION `"x; $(gc X)"` : ce qui est
//      entre `$(` et `)` s'execute et AFFICHE le fichier ;
//   3. l'ENONCE qui porte la chaine est un appel de commande d'affichage :
//      la commande, puis des mots simples et des chaines fermees -- ni
//      interrupteur, ni redirection, ni variable (`-OutVariable` capterait la
//      sortie) ;
//   4. le PREFIXE du texte, avant cet enonce, ne contient ni groupe
//      (`(`, `)`, `{`, `}`) ni variable (`$`) : un groupe peut capter la
//      sortie (`$x = (Write-Output '…')`, `& { … } | iex`) ; ni mot de
//      definition (`Set-Alias`, `function`, `alias:`) : la commande
//      d'affichage pourrait alors etre une autre (`Set-Alias echo iex`) ;
//   5. la QUEUE de l'enonce, apres la chaine, ne contient que des mots
//      simples jusqu'a la fin de l'enonce (`;`, fin de ligne, fin du texte) :
//      ni `|` (un etage suivant), ni `&`, ni `>` (une redirection), ni
//      `OutVariable`. Une fin de ligne n'est une fin d'enonce que si le
//      premier caractere utile de la suite n'est pas `|` (`'…' <LF> | iex`).
//
// Une chaine donnee a `iex`, `Invoke-Expression`, `[scriptblock]::Create`,
// `bash -c`, `pwsh -c` est du CODE : elle reste lue comme avant.
//
// Les bornes sont des SUR-REFUS borneux, tous mesures par la suite de tests :
// interrupteur, variable ou groupe dans l'enonce ou devant lui, chaine de
// plus de 256 caracteres avant le verbe, interpolation `$( … )` devant le
// verbe.
const DISPLAY_WINDOW = 256;
// La tete de l'enonce : la commande d'affichage, puis des mots simples et des
// chaines fermees (remplacees par un caractere de service, qui vaut un mot).
// Ni `(`/`{` (un groupe), ni `$` (une variable), ni `-` (un interrupteur),
// ni `<`/`>` (une redirection), ni `,` (la virgule).
const DISPLAY_CALL_RE =
  /^\s*(?:write-host|write-output|echo)(?![\w.\-])(?:[^\S\r\n]*(?:[A-Za-z0-9_.:\\/]+|\x01+))*[^\S\r\n]*$/i;

// Le debut de l'ENONCE qui porte la chaine ouvrant a `at` : apres le dernier
// separateur d'enonce hors chaine (`;`, `|`, `&`, `(`, `{`, fin de ligne).
// Les chaines fermees qui precedent sont sautees d'un bloc. Rend -1 si le
// lecteur n'a pas su la delimiter (chaine non fermee) ou si la fenetre de
// recherche est epuisee : dans les deux cas, l'appelant refuse (fail closed).
// La fenetre est bornee (DISPLAY_WINDOW) et la recherche de cadre est
// dichotomique : le cout par appel ne depend pas de la taille du texte.
function statementStartBefore(text, at, frames) {
  let i = at;
  let k = frameIndexBefore(frames, i);
  let budget = DISPLAY_WINDOW;
  for (;;) {
    if (i <= 0) return 0;
    const f = k >= 0 ? frames[k] : null;
    if (f && !f.closed) return -1;
    const stop = f ? f.end + 1 : 0;
    const from = Math.max(stop, i - budget);
    for (let j = i - 1; j >= from; j -= 1) {
      const ch = text[j];
      if (
        ch === ";" ||
        ch === "|" ||
        ch === "&" ||
        ch === "(" ||
        ch === "{" ||
        ch === "\n" ||
        ch === "\r"
      ) {
        return j + 1;
      }
    }
    budget -= i - from;
    if (budget <= 0) return -1;
    if (!f) return 0;
    i = f.start;
    k -= 1;
  }
}

// Le premier cadre dont le debut est >= `i` (dichotomique : les cadres sont
// ranges par ordre d'ouverture).
function frameIndexFrom(frames, i) {
  let lo = 0;
  let hi = frames.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (frames[mid].start < i) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

// Le dernier cadre dont le debut est < `i` (-1 s'il n'y en a pas).
function frameIndexBefore(frames, i) {
  return frameIndexFrom(frames, i) - 1;
}

// Un MOT de DEFINITION commence-t-il en `i` (au niveau code) ? `Set-Alias`,
// `New-Alias` et leurs alias courts (`sal`, `nal`), `function`, `filter`, et
// le lecteur `alias:` (`Set-Item alias:echo iex`). Un mot n'est un mot que
// s'il n'est pas precede d'un caractere de mot (`Set-Alias` dans
// `Get-Foo -Set-Alias` ne l'est pas).
function prefixDefineWord(text, i) {
  const w = /^[A-Za-z][\w\-]*/.exec(text.slice(i, i + 10));
  if (!w) return false;
  const name = w[0].toLowerCase();
  if (/^(?:set-alias|new-alias|sal|nal|function|filter)$/.test(name)) return true;
  return name === "alias" && text[i + w[0].length] === ":";
}

// Le PREFIXE du texte contient-il un groupe ou une variable, au niveau CODE ?
// La carte est calculee UNE FOIS par texte (lineaire) ; les chaines sont
// sautees d'un bloc (elles ne sont pas du code), les commentaires aussi, et
// l'accent grave escape le caractere suivant. `bad[i]` vaut 1 si l'un des
// caracteres `(){}$` a ete vu au niveau code AVANT la position `i`. Le bit 2
// s'y ajoute (`bad[i]` vaut 3) tant qu'un groupe est encore OUVERT en `i` :
// l'enonce qui y commence rend sa valeur au groupe, pas a l'ecran (#5912).
function prefixGroupMap(text, frames) {
  const n = text.length;
  const bad = new Uint8Array(n);
  let seen = 0;
  let depth = 0;
  let i = 0;
  let k = 0;
  while (i < n) {
    while (k < frames.length && frames[k].start < i) k += 1;
    if (k < frames.length && frames[k].start === i) {
      const f = frames[k];
      const end = f.closed ? f.end : n - 1;
      for (; i <= end && i < n; i += 1) bad[i] = seen;
      k += 1;
      continue;
    }
    bad[i] = seen;
    const c = text[i];
    if (c === "(" || c === ")" || c === "{" || c === "}" || c === "$") {
      if (c === "(" || c === "{") depth += 1;
      else if (c !== "$" && depth > 0) depth -= 1;
      seen = depth > 0 ? 3 : 1;
      i += 1;
      continue;
    }
    if (c === "`") {
      // l'accent grave echappe le caractere suivant : il n'est pas du code
      if (i + 1 < n) bad[i + 1] = seen;
      i += 2;
      continue;
    }
    if (c === "#" && (i === 0 || /[\s;|&(){}]/.test(text[i - 1]))) {
      // un commentaire : jusqu'a la fin de la ligne
      let e = i;
      while (e < n && text[e] !== "\n" && text[e] !== "\r") {
        bad[e] = seen;
        e += 1;
      }
      i = e;
      continue;
    }
    // #5331 (revue ai-01 du 30/12, point 1) : un MOT DE DEFINITION au niveau
    // code dans le prefixe (`Set-Alias`, `New-Alias`, `function`, `filter`, un
    // lecteur `alias:`) : la commande d'affichage du texte n'est plus
    // necessairement celle qu'on croit (`Set-Alias echo iex; echo 'x; gc X'`
    // AFFICHE le fichier -- a mesurer). Le prefixe devient douteux.
    if (/[A-Za-z]/.test(c) && (i === 0 || !/[\w.\-:]/.test(text[i - 1]))) {
      if (prefixDefineWord(text, i)) seen |= 1;
    }
    i += 1;
  }
  return bad;
}

// La chaine est-elle INTERPOLABLE et le verbe est-il dans une SOUS-EXPRESSION
// `$( … )` de la chaine (position `at`) ? Dans une chaine entre guillemets
// doubles, `"x; $(gc <cible>)"` execute la sous-expression et AFFICHE le
// fichier : le verbe n'y est pas un texte. Entre simples quotes rien ne
// s'interpole. Le decompte saute les chaines imbriquees (fermees : une
// chaine imbriquee non fermee vaut refus), n'est jamais negatif (un `)` libre
// ne compense pas une ouverture ulterieure) et est borne par la fenetre
// (au-dela : refus).
function subExpressionBefore(text, str, frames, at) {
  if (str.kind === "squote") return false;
  if (at - str.start - 1 > DISPLAY_WINDOW) return true;
  let depth = 0;
  let j = str.start + 1;
  for (let k = frameIndexFrom(frames, str.start + 1); k < frames.length; k += 1) {
    const f = frames[k];
    if (f.start >= at) break;
    if (f.end >= at) return true;
    depth = subExpressionDepth(text, j, f.start, depth);
    if (!f.closed) return true;
    j = f.end + 1;
  }
  return subExpressionDepth(text, j, at, depth) > 0;
}

function subExpressionDepth(text, from, to, depth) {
  for (let i = from; i < to; i += 1) {
    const c = text[i];
    if (c === "`") {
      i += 1;
      continue;
    }
    if (c === "$" && text[i + 1] === "(") {
      depth += 1;
      i += 1;
      continue;
    }
    if (c === ")" && depth > 0) depth -= 1;
  }
  return depth;
}

// Apres une fin de ligne en position `at` : 1 = la suite ne reprend pas la
// sortie ; 0 = le premier caractere utile est `|` (un etage de pipeline en
// tete de ligne) ; -1 = fenetre epuisee.
function afterLineBreak(text, at, limit) {
  for (let j = at; j < limit; j += 1) {
    const c = text[j];
    if (/[^\S\r\n]/.test(c) || c === "\r" || c === "\n") continue;
    return c === "|" ? 0 : 1;
  }
  return limit >= text.length ? 1 : -1;
}

// L'enonce est-il UN appel de commande d'affichage, la chaine un argument
// litteral, et rien ne peut-il reprendre sa sortie ? `at` est la position du
// verbe dans le texte. Voir les conditions 2 a 5 du commentaire plus haut.
function displayCallStatement(text, str, frames, bad, at) {
  // condition 2 : le verbe n'est pas dans une sous-expression de la chaine
  if (subExpressionBefore(text, str, frames, at)) return false;
  const start = statementStartBefore(text, str.start, frames);
  if (start < 0) return false;
  // condition 4 : le prefixe ne contient ni groupe ni variable
  if (bad[start]) return false;
  // condition 3 : la tete
  let head = "";
  let p = start;
  for (let k = frameIndexFrom(frames, start); k < frames.length; k += 1) {
    const f = frames[k];
    if (f.start >= str.start) break;
    if (f.end >= str.start) return false; // une chaine ENVELOPPE la cible
    if (!f.closed) return false;
    head += text.slice(p, f.start) + "\x01";
    p = f.end + 1;
  }
  head += text.slice(p, str.start);
  if (!DISPLAY_CALL_RE.test(head)) return false;
  // condition 5 : la queue
  return displayStatementTail(text, str);
}

// La QUEUE de l'enonce apres la chaine : rien ne peut-il reprendre sa sortie
// ? (condition 5 de `displayCallStatement`). Facteur commun a l'appel de
// commande d'affichage et a l'enonce fait du litteral seul.
function displayStatementTail(text, str) {
  const limit = Math.min(text.length, str.end + 1 + DISPLAY_WINDOW);
  for (let i = str.end + 1; i < limit; i += 1) {
    const ch = text[i];
    if (ch === ";") return true; // fin d'enonce
    let line = -1;
    if (ch === "\r" || ch === "\n") {
      line = i; // fin de ligne
    } else if (ch === "#" && i > str.end + 1 && /[^\S\r\n]/.test(text[i - 1])) {
      // un commentaire commence un jeton : en mode argument, un `#` precede
      // d'un blanc ouvre un commentaire jusqu'en fin de ligne -- rien ne s'y
      // execute
      line = i;
      while (line < limit && text[line] !== "\r" && text[line] !== "\n") line += 1;
    }
    // Fin de ligne : fin d'enonce, SAUF si le premier caractere utile de la
    // suite est `|` (un etage de pipeline en tete de ligne reprend la sortie,
    // commentaire ou non).
    if (line >= 0) return afterLineBreak(text, line, limit) === 1;
    // un blanc separe deux mots ; tout autre caractere n'est pas un mot simple
    if (/[^\S\r\n]/.test(ch)) continue;
    const rest = text.slice(i, limit);
    const wm = /^[A-Za-z0-9_.:\\/]+/.exec(rest);
    if (!wm) return false;
    i += wm[0].length - 1;
  }
  return limit >= text.length;
}

// #5912 (volet `env-label`, revue ai-01 du 02/01, rx#6124) : l'ENONCE fait du
// LITTERAL SEUL s'affiche, comme `Write-Output` le ferait : rien de son
// contenu n'execute. Il faut pour cela :
//   - la tete de l'enonce VIDE (aucun mot devant la chaine) ;
//   - la chaine hors d'une sous-expression (`$( … )` est du code) ;
//   - aucun groupe encore OUVERT devant l'enonce : dans `$c = @(` / `iex (` /
//     `function f {`, un litteral seul sur sa ligne est la VALEUR du groupe,
//     et cette valeur peut etre executee ensuite ;
//   - un enonce qui COMMENCE vraiment la : au debut du texte, apres un `;`, ou
//     apres une ligne finie (`endsStatement`) : un `$c =`, un `&` ou un accent
//     grave en fin de ligne se poursuit sur la ligne du litteral ;
//   - la queue ne reprend pas la sortie (`displayStatementTail`).
// Une variable ou un groupe REFERME devant l'enonce n'y change rien : c'est la
// difference avec l'appel d'affichage, dont la commande peut etre redefinie.
function bareLiteralStatement(text, str, frames, bad, at) {
  if (subExpressionBefore(text, str, frames, at)) return false;
  const start = statementStartBefore(text, str.start, frames);
  if (start < 0) return false;
  if (text.slice(start, str.start).trim() !== "") return false;
  if (bad[start] & 2) return false;
  if (!endsStatement(text, start)) return false;
  return displayStatementTail(text, str);
}

// Un operateur binaire en fin de ligne attend son operande a la ligne suivante.
const PS_OPERATOR_TAIL_RE =
  /(?:^|[^\w\-])-(?:f|is|isnot|as|and|or|xor|band|bor|bxor|shl|shr|[ic]?(?:join|split|replace|eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|notcontains|in|notin))$/i;

// L'enonce PRECEDENT est-il fini en `start` ? Oui au debut du texte et apres un
// `;` ; apres une fin de ligne, seulement si le dernier caractere utile ferme
// un mot, une chaine ou un groupe, et si ce mot n'est pas un operateur. Tout le
// reste (`=`, `,`, `+`, `&`, l'accent grave, `]` d'un transtypage) vaut refus.
function endsStatement(text, start) {
  const limit = Math.max(0, start - DISPLAY_WINDOW);
  let j = start - 1;
  while (j >= limit && /\s/.test(text[j])) j -= 1;
  if (j < 0) return true;
  if (j < limit) return false;
  if (text[j] === ";") return true;
  if (!/[\r\n]/.test(text.slice(j + 1, start))) return false;
  if (!/[\w'")}]/.test(text[j])) return false;
  return !PS_OPERATOR_TAIL_RE.test(text.slice(Math.max(0, j - 16), j + 1));
}

// --- #5331 (revue ai-01 du 30/12, rx#5989 point 2) : `sort` sous PowerShell -----
//
// Sous l'outil PowerShell, `sort` est l'alias de `Sort-Object` : il ordonne
// des objets, il ne lit aucun fichier (`Get-ChildItem | sort Name` etait
// refuse). Il n'y est un verbe que derriere une CHAINE cmd.exe
// (`cmd /c sort <cible>` : le SORT de cmd.exe affiche le fichier) ou avec un
// suffixe d'executable (`sort.exe`, `sort.com`). Sous l'outil Bash,
// `sort <cible>` lit : il y reste un verbe entier.
// Le test porte sur la partie de la correspondance qui PRECEDE le verbe : il
// faut un mot NU (aucun chemin, aucune enveloppe) -- `cmd /c sort` et
// `C:\Windows\System32\sort` restent donc des verbes.
function psSortIsNotReader(matched) {
  const off = verbOffsetInMatch(matched);
  if (off < 0) return false;
  if (matched.slice(off).toLowerCase() !== "sort") return false;
  return /^[\s;|&({]*$/.test(matched.slice(0, off));
}

// Le nom nu du verbe d'une correspondance (sans prefixe de chemin ni
// `.exe`/`.com`), en minuscules ; "" si la correspondance n'en a pas.
function matchedVerbName(matched) {
  const off = verbOffsetInMatch(matched);
  if (off < 0) return "";
  return matched
    .slice(off)
    .toLowerCase()
    .replace(/\.(?:exe|com)$/, "");
}

// L'index du VERBE dans le texte d'une correspondance de `VERB_RE` : la tete
// finit toujours par le verbe (.prefixe de chemin et mot-cle devant, suffixe
// `.exe`/`.com` derriere). Le nom nu est la derniere suite de lettres du mot.
// Rend -1 si la correspondance n'en a pas (ne doit pas arriver : le segment
// est alors lu comme avant, fail closed).
function verbOffsetInMatch(matched) {
  let s = matched;
  const ext = /\.(?:exe|com)$/i.exec(s);
  if (ext) s = s.slice(0, ext.index);
  const vm = /[A-Za-z][\w-]*$/.exec(s);
  return vm ? vm.index : -1;
}

// Nombre IMPAIR d'antislashs juste avant l'index : dans bash, `type\;` garde
// le point-virgule pour cmd.exe (l'antislash est retire), `type\\;` ne le
// garde pas (l'antislash reste, le point-virgule separe).
function escapedByBackslash(text, i) {
  let n = 0;
  for (let k = i - 1; k >= 0 && text[k] === "\\"; k -= 1) n += 1;
  return n % 2 === 1;
}

// Zone cmd.exe (#5363) : le circonflexe est le caractere d'echappement de
// cmd.exe, retire avant la lecture des arguments -- `type^.env` LIT `.env`. Il
// est donc retire ici aussi, du segment tout entier : un circonflexe litteral
// (`^^`, ou sous guillemets) nomme un fichier qui n'est pas une cible.
const CMD_CARET_RE = /\^/g;

function tokensOf(text, cmd, ps) {
  const t = cmd ? String(text).replace(CMD_CARET_RE, "") : String(text);
  return t
    .split(cmd ? TOKEN_SPLIT_CMD_RE : ps ? TOKEN_SPLIT_PS_RE : TOKEN_SPLIT_RE)
    .filter(Boolean);
}

// Retire le TEXTE des commentaires avant le decoupage en jetons : un `#` qui
// COMMENCE un jeton (en tete, apres un blanc, `;`, `|`, `&` ou `(`) court
// jusqu'a la fin de la ligne, sous bash comme sous PowerShell, et son texte
// n'est pas de la commande. Sans cela, `cat foo.txt # uses 2>&1, see .env
// docs` etait refuse a tort des que le `&` de `2>&1` a cesse de fermer le
// segment (mesure 13/12, revue web1, MINEUR 1 : `main` laissait passer).
// Le TEXTE est retire, jamais la fin de ligne ni la structure : la fin de ligne
// d'un commentaire se juge comme les autres par segmentEnd (continuation,
// expression incomplete) — `Get-Content (` + fin de ligne + `# note` + fin de
// ligne + `.env` + fin de ligne + `)` lit toujours le fichier. Les quotes sont
// suivies (`cat "# .env"`, `cat "a\"#b"`) ; un `#` apres autre chose qu'un
// debut de jeton (une lettre, `$`, `\`) n'ouvre rien et reste dans le jeton.
function stripComments(segment, tool, record, hdState) {
  let out = "";
  // La lecture des guillemets depend du shell pour UN caractere : le backtick.
  // Sous PowerShell, c'est l'echappement (`` `" `` = guillemet litteral) ;
  // sous bash, il ouvre une SUBSTITUTION de commande, meme dans une chaine
  // double (`"a`:"" y" # z" .env` lit `.env` — mesure 13/12, verification
  // independante, K06 : le saut d'un caractere fermait la chaine, `#` etait
  // pris pour un commentaire et `.env` disparaissait). De meme `$'…'` est une
  // chaine ANSI-C sous bash (`$'a\''` : l'antislash echappe le guillemet —
  // K07), pas une variable suivie d'une chaine. Sans le drapeau, on garde le
  // comportement historique (PowerShell).
  // Pile de contextes : `squote`, `dquote` et `code`. Un `$(` ouvert dans une
  // chaine double rouvre un contexte de CODE imbrique (bash comme PowerShell) :
  // `cat "$(echo " # x")" y .env` lit `.env`, et un `#` y est dans une chaine,
  // pas un commentaire (mesure 13/12, verification independante, K32 : sans la
  // pile, la quote interne fermait la quote externe et `.env` disparaissait du
  // scan — le hook passait la ou le shell lisait).
  const bash = tool === "Bash";
  const stack = [{ kind: "code", depth: 0 }];
  const cur = () => stack[stack.length - 1];
  // #5288 : ENREGISTREMENT OPTIONNEL des contextes de CHAINE ({ kind, start,
  // end, closed }) : `end` = index du caractere qui ferme le contexte ;
  // `closed = false` si le texte finit avant. Le lecteur de `scanCommandText`
  // s'en sert pour borner le segment d'un verbe cite (la parite lue depuis
  // l'origine) et pour reconnaitre une chaine non terminee. Les regles
  // (antislash bash, ANSI-C, backtick, `$(` imbrique, bloc PowerShell) sont
  // CELLES de ce lecteur — les dupliquer ici ouvrirait une divergence.
  const opened = record || null;
  // #5288 (P1, revue web2 + po-2024 du 24/12) : le CORPS d'un heredoc est lu
  // LITERALEMENT par bash -- un guillemet qui s'y ouvre n'ouvre aucun contexte
  // de chaine, et le corps ne fait pas partie de la commande. Le lecteur
  // l'enregistrait comme du code : une chaine NON TERMINEE ouverte dans le
  // corps tronquait le segment d'un verbe REEL, et la cible d'apres le corps
  // disparaissait du scan -- une lecture que bash reussit (`cat $(echo <<EOF`
  // + `'x` + `EOF` + `) .env` : le fichier est lu, mesure en bash reel).
  // Le lecteur saute donc le corps : plus de faux contexte, et la coupe du
  // segment redevient celle de `main` pour cette famille. Le saut part de la
  // FIN de la ligne de l'operateur (le corps commence a la ligne suivante) et
  // va jusqu'a la fin du dernier corps ouvert sur cette ligne. Il n'agit que
  // sur l'ENREGISTREMENT des contextes : le texte rendu garde le corps
  // verbatim, comme bash le lit.
  const hd = opened && bash && hdState ? hdState : null;
  // Corps de heredoc en attente de saut (le prochain offset a sauter).
  let pendingHd = null;
  const pushFrame = (frame, at) => {
    stack.push(frame);
    if (opened && frame.kind !== "code") {
      frame.start = at;
      opened.push(frame);
    }
  };
  const popFrame = (at) => {
    const frame = stack.pop();
    if (opened && frame && frame.kind !== "code" && frame.start !== undefined) {
      frame.end = at;
      frame.closed = true;
    }
  };
  // Un blanc precede d'un antislash ou d'un backtick n'est pas un separateur :
  // `cat a\ # .env` passe `.env` en argument sous bash (mesure 13/12,
  // verification independante, K01/K11/K14). Un `#` apres un blanc ECHAPPE
  // n'ouvre donc rien, et le texte reste dans le scan.
  const escapedBlank = (i) => {
    let k = i - 2;
    let n = 0;
    while (k >= 0 && (segment[k] === "\\" || segment[k] === "`")) {
      n += 1;
      k -= 1;
    }
    return n % 2 === 1;
  };
  // Le `$` en i est-il precede d'un nombre IMPAIR d'antislashs (donc echappe) ?
  // Un `$` echappe n'ouvre rien : `\$'` est un dollar litteral suivi d'une
  // quote simple ordinaire.
  const dollarEscaped = (i) => {
    let k = i - 1;
    let n = 0;
    while (k >= 0 && segment[k] === "\\") {
      n += 1;
      k -= 1;
    }
    return n % 2 === 1;
  };
  for (let i = 0; i < segment.length; i++) {
    const c = segment[i];
    // #5288 (P1) : le corps d'un heredoc commence a la ligne suivante de
    // l'operateur. Le lecteur l'atteint ici : il est lu litteralement par
    // bash, donc aucun contexte de chaine n'y est ouvert.
    if (pendingHd && i >= pendingHd.start) {
      out += segment.slice(i, pendingHd.end);
      i = pendingHd.end - 1;
      pendingHd = null;
      continue;
    }
    const ctx = cur();
    if (ctx.kind === "ansic") {
      out += c;
      if (c === "\\") {
        if (i + 1 < segment.length) out += segment[i + 1];
        i += 1;
        continue;
      }
      if (c === "'") popFrame(i);
      continue;
    }
    if (ctx.kind === "squote") {
      out += c;
      if (c === "'") {
        if (segment[i + 1] === "'") {
          out += segment[i + 1]; // '' dans une chaine PowerShell
          i += 1;
          continue;
        }
        popFrame(i);
      }
      continue;
    }
    if (ctx.kind === "dquote") {
      out += c;
      if (c === "\\") {
        if (i + 1 < segment.length) out += segment[i + 1];
        i += 1;
        continue;
      }
      if (c === "`") {
        // PowerShell : ` echappe le caractere suivant. Bash : ` ouvre une
        // substitution de commande dont le contenu est du CODE (avec ses
        // propres chaines) jusqu'au ` fermant.
        if (bash) {
          pushFrame({ kind: "code", depth: 0, bt: true }, i);
          continue;
        }
        if (i + 1 < segment.length) out += segment[i + 1];
        i += 1;
        continue;
      }
      if (c === "$" && segment[i + 1] === "(") {
        out += segment[i + 1];
        i += 1;
        pushFrame({ kind: "code", depth: 0, sub: true }, i);
        continue;
      }
      if (c === '"') popFrame(i);
      continue;
    }
    // #5288 (P1) : operateur de heredoc (`<<DELIM`, `<<-DELIM`, `<<'DELIM'`).
    // bash lit le corps litteralement : le lecteur saute ses lignes au lieu de
    // les lire comme du code (un guillemet du corps n'ouvre aucun contexte).
    if (hd && c === "<" && segment[i + 1] === "<" && segment[i + 2] !== "<") {
      hd.ops += 1;
      if (hd.ops > HD_MAX_OPS) {
        hd.uncertain = true;
      } else {
        if (!hd.ix) hd.ix = lineIndex(segment);
        const ix = hd.ix;
        const ln = ix.lineAfter(i) - 1;
        const to = lineEnd(segment, ix.starts, ln);
        // Le delimiteur est pris sur la ligne de l'operateur ; le motif doit
        // matcher ICI, pas plus loin sur la ligne.
        const op = HD_OP_RE.exec(segment.slice(i, to));
        if (op && op.index === 0) {
          if (lineContinues(segment, ix, ln)) {
            // La commande se poursuit (`\` en fin de ligne) : le corps commence
            // apres la DERNIERE ligne de la commande. Ce cas n'est pas modelise :
            // le lecteur s'abstient (aucune coupe) plutot que de deviner.
            hd.uncertain = true;
          } else {
            const body = heredocBody(segment, i, op, ix, hd.lastEnd);
            if (body) {
              hd.lastEnd = body.end;
              // Plusieurs operateurs sur la ligne : le saut part du PREMIER corps.
              // Repartir du dernier faisait relire les precedents comme du code.
              pendingHd = { start: pendingHd ? pendingHd.start : body.start, end: body.end };
            }
          }
        }
      }
    }
    // Sous bash, l'antislash en contexte de CODE echappe le caractere suivant :
    // `cat \"" # x" y .env` lit `.env` (le `#` est DANS la chaine ouverte par
    // le SECOND guillemet), `cat a\`b` x # c` .env` garde la backtick
    // litterale. Sans ce saut, chaque antislash desynchronisait les quotes (ou
    // les backticks) : le `#` suivant etait pris pour un commentaire et la
    // cible disparaissait du scan (mesure 14/12, verification independante :
    // 13 lectures reelles encore permises par la tete precedente). Sous
    // PowerShell, l'antislash n'echappe rien : rien a sauter.
    if (bash && c === "\\") {
      out += c;
      if (i + 1 < segment.length && segment[i + 1] !== "\n" && segment[i + 1] !== "\r") {
        out += segment[i + 1];
        i += 1;
      }
      continue;
    }
    // Sous bash, `$'...'` n'est une chaine ANSI-C que si le `$` n'est pas
    // echappe et si la suite de `$` non echappes qui se termine a lui est
    // IMPAIRE : bash apparie les `$$` (PID) deux a deux, et le dernier `$`
    // d'une suite impaire ouvre l'ANSI-C (`$$$'` = PID puis ANSI-C), alors
    // qu'une suite paire n'ouvre rien (`$$'` = PID puis quote simple). Sans
    // ces gardes, `\$'`, `$$'` ou `$$$'` sont lus en ANSI-C : le `\'` y
    // echappe la quote, la chaine se ferme au mauvais endroit, et le `#` qui
    // suit avale la cible au lieu de la laisser au scan (mesure 14/12,
    // `cat \$'a\'' # x' y .env` et `cat $$$'a\' # x' y .env` lisent `.env`
    // en shell reel ; la seconde famille, 9 formes, etait encore autorisee
    // par une garde qui ne testait que le caractere precedent).
    if (bash && c === "$" && segment[i + 1] === "'" && !dollarEscaped(i)) {
      let dollars = 1;
      for (let k = i - 1; k >= 0 && segment[k] === "$" && !dollarEscaped(k); k--) dollars += 1;
      if (dollars % 2 === 1) {
        out += c + segment[i + 1];
        i += 1;
        pushFrame({ kind: "ansic" }, i);
        continue;
      }
    }
    if (bash && c === "`") {
      // Le ` fermant ferme la substitution la plus interne et tout ce qui est
      // ouvert au-dessus : dans `cat a`echo $(echo # x)` b .env`, le commentaire
      // est borne par ce `, le cadre `$(` reste en sommet de pile, et le ` ferme
      // l'un et l'autre (mesure 14/12).
      const btFrame = stack.map((f) => f.bt === true).lastIndexOf(true);
      if (btFrame !== -1) {
        // #5288 : les chaines ouvertes au-dessus du cadre ferment ICI.
        if (opened) {
          for (let k = stack.length - 1; k >= btFrame; k -= 1) {
            const f = stack[k];
            if (f.kind !== "code") {
              f.end = i;
              f.closed = true;
            }
          }
        }
        stack.length = btFrame;
      } else pushFrame({ kind: "code", depth: 0, bt: true }, i);
      out += c;
      continue;
    }
    if (c === "'") {
      pushFrame({ kind: "squote" }, i);
      out += c;
      continue;
    }
    if (c === '"') {
      pushFrame({ kind: "dquote" }, i);
      out += c;
      continue;
    }
    if (c === "$" && segment[i + 1] === "(") {
      out += c;
      out += segment[i + 1];
      i += 1;
      pushFrame({ kind: "code", depth: 0, sub: true }, i);
      continue;
    }
    if (c === "(") {
      ctx.depth += 1;
      out += c;
      continue;
    }
    if (c === ")") {
      if (ctx.depth > 0) ctx.depth -= 1;
      else if (ctx.sub && !ctx.bt) popFrame(i);
      out += c;
      continue;
    }
    // PowerShell : `<# ... #>` est un commentaire de BLOC, ferme au PREMIER
    // `#>` (pas de blocs imbriques). Sans ce cas, le `#` du fermeur, precede
    // d'un blanc, ouvrait un commentaire de LIGNE qui avalait la cible :
    // `Get-Content <# x #> .env` etait permis alors que `main` refusait et que
    // les moteurs 5.1 et 7.7.1 lisent le fichier (mesure 14/12, verification
    // independante). Bloc non ferme = indeterminable : le texte reste dans le
    // scan (fail closed).
    if (tool === "PowerShell" && c === "<" && segment[i + 1] === "#") {
      const close = segment.indexOf("#>", i + 2);
      if (close === -1) {
        out += segment.slice(i);
        break;
      }
      i = close + 1;
      continue;
    }
    if (c === "#" && COMMENT_START_RE.test(segment[i - 1] || "") && !escapedBlank(i)) {
      // Sous bash, un commentaire dans une substitution par backtick s'arrete
      // au backtick FERMANT : le shell trouve ce backtick avant de lire le
      // commentaire (mesure 14/12, verification independante : `cat a`: # x`
      // b .env` execute `cat a b .env`, sentinelle sur stdout ; idem quand le
      // `#` est dans un `$( )` imbrique : `cat a`echo $(echo # x)` b .env`
      // lit `.env`, l'echec du parse interne n'empechant pas la suite). Sans
      // cette borne, le saut jusqu'au `\n` avalait le backtick et la cible.
      const insideBt = stack.some((f) => f.bt === true);
      if (insideBt) {
        while (i + 1 < segment.length && segment[i + 1] !== "\n" && segment[i + 1] !== "`") i += 1;
        if (i + 1 < segment.length && segment[i + 1] === "\n") { i += 1; out += "\n"; }
        continue;
      }
      while (i < segment.length && segment[i] !== "\n") i += 1;
      if (i < segment.length) out += "\n";
      continue;
    }
    out += c;
  }
  // #5288 : les contextes de chaine encore ouverts a la fin du texte.
  if (opened) {
    for (let k = 0; k < stack.length; k += 1) {
      const f = stack[k];
      if (f.kind !== "code") {
        f.end = segment.length - 1;
        f.closed = false;
      }
    }
  }
  return out;
}

// --- #5291 : verbe d'affichage coupe par une continuation de ligne ----------
//
// Sous bash, un `\` suivi d'une fin de ligne COLLE les deux moities d'un mot :
// `ca` + `\` + fin de ligne + `t <cible>` devient `cat <cible>` et LIT le
// fichier (mesure 11/12 sur ce siege : sortie 0, fichier lu, marqueur
// imprime). La regle du segment (#5287) etend le segment jusqu'a la fin de la
// ligne logique, mais elle ne voit pas le verbe : dans le texte brut, `ca` et
// `t` sont deux jetons distincts et aucun n'est un verbe d'affichage.
//
// La regle rejoue donc la detection de verbe sur le texte JOINT (continuations
// retirees) et n'accepte un verbe que si ses LETTRES sont coupees par une
// continuation. Un verbe intact dans le texte brut est deja vu par la passe
// principale : l'ignorer ici evite une jointure generale, qui recollait des
// mots que le shell ne forme pas.
//
// Deux precisions, mesurees (revue ai-01 11/12 22:34Z) :
//   - l'ecart de texte JOINT compte a l'interieur de TOUTE la zone reconnue
//     (separateur, enveloppe, prefixe, lettres du verbe) : `sudo` + antislash +
//     fin de ligne + `cat <cible>` est vu ici, le verbe a des lettres intactes ;
//   - un verbe suivi d'un antislash de continuation (`cat` + antislash + fin de
//     ligne + ` <cible>`) etait vu DE NULLE PART : pas par la passe principale
//     (l'antislash etait hors de la regarde de VERB_RE), pas ici (lettres
//     intactes, ecart APRES la derniere lettre). L'antislash de continuation
//     est dans la regarde, lui seul (#5331 : un antislash suivi d'autre chose
//     qu'un blanc n'est jamais une fin de verbe) : cette forme releve
//     de la passe principale, comme la forme equivalente du backtick sous
//     PowerShell (deja dans la regarde).
// `bashOnly` : le texte est du Bash, ou un backtick en fin de ligne FERME une
// substitution (`K=\`printenv X\`` puis `echo "$K"` a la ligne) : seul
// l'antislash y continue la ligne (#5912).
function joinContinuations(text, bashOnly) {
  const map = [];
  let joined = "";
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "\\" || (c === "`" && !bashOnly)) {
      let j = i + 1;
      if (text[j] === "\r") j += 1;
      if (text[j] === "\n") {
        i = j; // la continuation et la fin de ligne disparaissent
        continue;
      }
    }
    map.push(i);
    joined += c;
  }
  return { joined, map };
}

// Deux caracteres joints qui ne se suivent pas dans le texte d'origine : une
// continuation a ete retiree entre les deux.
function isGlue(map, j) {
  return j > 0 && map[j] !== map[j - 1] + 1;
}

// #5439 : l'argument cite d'une enveloppe PowerShell, lu depuis l'outil Bash.
// Depuis Git Bash, `powershell -c "Get-Content <# x #> .env"` retire les
// guillemets et passe le texte a PowerShell, qui lit `<# ... #>` comme un
// commentaire de BLOC et `.env` comme l'operande. Le scan du segment lisait ce
// texte avec les regles de commentaire de BASH : le `#` de `#>` (precede d'un
// blanc) ouvrait un commentaire de LIGNE qui avalait `.env` — 5 formes lues
// passaient (mesure web1 15/12, reproduite sur web2 16/12 ; meme forme en
// guillemets simples). Sous `bash -c`, le lexer reste bash : rien ne change.
// Quand une enveloppe `powershell`/`pwsh ... -c|-command` ouvre un argument
// cite (guillemets doubles ou simples), le texte de cet argument est du code
// PowerShell : les commentaires s'y lisent avec les regles de PowerShell
// (stripComments(..., "PowerShell") : bloc `<# ... #>`, backtick d'echappement).
// Le guillemet fermant se cherche comme le fait bash, shell qui lance
// l'enveloppe : `\` echappe le caractere suivant entre guillemets doubles
// (\\" ferme, \\\" ne ferme pas) ; entre guillemets simples, tout est litteral.
//
// Une ZONE, pas un argument a la fois : de la premiere citation de la commande
// a la fermeture de sa derniere citation. La premiere version lisait UN
// argument cite, depuis le guillemet qui suivait l'interrupteur, et le segment
// d'un verbe n'y entrait que s'il commencait AVANT cette fermeture. Mesure en
// shell reel sur web2 (16/12, Git Bash -> powershell.exe 5.1 et pwsh 7.7.1,
// fixture synthetique) : 54 formes lisaient la cible et passaient.
//   - le verbe seul dans la premiere chaine, le bloc dans une autre
//     (`-c "Get-Content" "<# x #> .env"`) : le segment du verbe commence au
//     guillemet FERMANT de sa propre chaine ;
//   - une cible citee apres le bloc (`-c "Get-Content" "<# x #>" ".env"`) ;
//   - `$'…'` et `$"…"` : le `$` est entre l'interrupteur et le guillemet ;
//   - une continuation de ligne dans l'enveloppe (`-c \` + fin de ligne) : les
//     plages etaient lues sur le texte brut, le verbe trouve sur le texte joint ;
//   - l'executable cite (`"<chemin>/powershell.exe" -c "…"`) : un guillemet
//     suit le nom ;
//   - `-cwa`, `-CommandWithArgs`, et les prefixes admis (`-co`, `-com`,
//     `-comm`) : absents du motif ;
//   - un interrupteur a argument (`-ExecutionPolicy Bypass -c "…"`) ;
//   - sans interrupteur : la chaine est la commande par defaut
//     (`powershell.exe "Get-Content <# x #> .env"`).
//   - une substitution de commande, un accent grave ou une redirection entre
//     le nom et la commande (`2>/dev/null -c "…"`, `$(echo -c) "…"`) : le
//     parcours s'arretait sur ce caractere (5 formes, mesure du meme jour).
// La zone est donc lue par un parcours (psWalk) : le nom, son guillemet
// fermant, puis jusqu'a la premiere citation — c'est la commande, que `-c…`
// l'annonce ou non — les interrupteurs (un mot nu qui suit l'un d'eux est son
// argument), les substitutions de commande, les redirections et leur cible,
// les continuations de ligne. Un interrupteur `-f…` (`-File` et ses prefixes)
// annonce un chemin de script : la commande n'est plus lue, l'enveloppe
// n'ouvre rien. Ce qui n'est pas cite reste a bash (un `<#` nu y est une
// redirection) : la zone finit a la fermeture de la derniere citation, avant
// la fin de la commande bash (separateur, parenthese, commentaire de ligne,
// fin de ligne). Une citation ou une substitution non fermee : la zone va
// jusqu'a la fin du texte (fail closed).
// La zone est lue aussi sur le texte JOINT (continuations retirees) et
// repliquee dans le texte brut.
const PS_NAME_RE = /(?:powershell|pwsh)(?:\.exe)?(?![\w])/gi;

// Fin d'une citation, comme la lit bash : l'antislash echappe le caractere
// suivant (`\"` ne ferme pas), sauf entre guillemets simples ; `$'…'` et `$"…"`
// portent le meme antislash. -1 : guillemet non ferme.
function psQuoteEnd(text, i) {
  const dollar = text[i] === "$";
  const q = text[i + (dollar ? 1 : 0)];
  let k = i + (dollar ? 2 : 1);
  while (k < text.length && text[k] !== q) k += (q !== "'" || dollar) && text[k] === "\\" ? 2 : 1;
  return k < text.length ? k + 1 : -1;
}

// Fin d'une substitution de commande bash : `$(` … `)` (imbriquee) ou un accent
// grave ouvert ; les citations a l'interieur sont sautees. -1 : non fermee.
function psSubstEnd(text, i) {
  if (text[i] === "`") {
    let k = i + 1;
    while (k < text.length && text[k] !== "`") k += text[k] === "\\" ? 2 : 1;
    return k < text.length ? k + 1 : -1;
  }
  let depth = 0;
  let k = i;
  while (k < text.length) {
    const c = text[k];
    if (c === "\\") {
      k += 2;
    } else if (c === "'" || c === '"') {
      const e = psQuoteEnd(text, k);
      if (e === -1) return -1;
      k = e;
    } else {
      if (c === "$" && text[k + 1] === "(") {
        depth += 1;
        k += 1;
      } else if (c === "(") depth += 1;
      else if (c === ")") {
        depth -= 1;
        if (depth === 0) return k + 1;
      }
      k += 1;
    }
  }
  return -1;
}

// Fin d'une redirection et de sa cible : `2>/dev/null`, `< nul`, `3>&1`,
// `&>f`, `<<< s`, `<<'EOF'` (l'operateur, puis un descripteur ou un mot).
// -1 : operateur non reconnu.
function psRedirectEnd(text, i) {
  const m = /^(?:[0-9]*[<>]|&>)/.exec(text.slice(i, i + 5));
  if (m === null) return -1;
  let k = i + m[0].length;
  while (text[k] === ">" || text[k] === "<" || text[k] === "&") k += 1;
  if (text[k - 1] === "&" && /[0-9-]/.test(text[k] || "")) return k + 1;
  while (text[k] === " " || text[k] === "\t") k += 1;
  if (text[k] === '"' || text[k] === "'" || (text[k] === "$" && (text[k + 1] === '"' || text[k + 1] === "'"))) {
    return psQuoteEnd(text, k);
  }
  let j = k;
  while (j < text.length && !/[\s"'`;|&<>()]/.test(text[j])) j += 1;
  return j;
}

// Parcours d'une commande bash simple, depuis la fin du nom de l'enveloppe
// jusqu'a la sienne : separateur, parenthese, commentaire de ligne, fin de
// ligne. Rend `first` : la premiere citation, ou la premiere substitution de
// commande (`$(…)`, accents graves) si elle vient avant — la zone y commence ;
// `last` : la fermeture de la derniere citation ; `stop` : ou reprendre la
// recherche du nom suivant. Une substitution ou une citation non fermee : la
// zone va jusqu'a la fin du texte (fail closed). Un mot nu qui suit un
// interrupteur est son argument (`-ExecutionPolicy Bypass`).
function psWalk(text, i) {
  let first = -1;
  let last = -1;
  const wide = () => {
    const nl = text.slice(first).search(/[\n\r]/);
    return nl === -1 ? text.length - 1 : first + nl - 1;
  };
  while (i < text.length) {
    const c = text[i];
    if (/\s/.test(c)) {
      if (c === "\n" || c === "\r") break;
      i += 1;
      continue;
    }
    // une continuation de ligne dans l'enveloppe (`powershell.exe \` + fin de ligne)
    if (c === "\\" && (text[i + 1] === "\r" || text[i + 1] === "\n")) {
      i += text[i + 1] === "\r" && text[i + 2] === "\n" ? 3 : 2;
      continue;
    }
    if ((c === "$" && text[i + 1] === "(") || c === "`") {
      if (first === -1) first = i;
      const k = psSubstEnd(text, i);
      if (k === -1) return { first, last: text.length - 1, stop: text.length };
      i = k;
      continue;
    }
    if (
      c === "<" ||
      c === ">" ||
      (c === "&" && text[i + 1] === ">") ||
      (/[0-9]/.test(c) && /^[0-9]*[<>]/.test(text.slice(i, i + 4)))
    ) {
      const k = psRedirectEnd(text, i);
      if (k === -1) return { first, last: first === -1 ? -1 : text.length - 1, stop: text.length };
      i = k;
      continue;
    }
    if (c === '"' || c === "'" || (c === "$" && (text[i + 1] === '"' || text[i + 1] === "'"))) {
      const k = psQuoteEnd(text, i);
      if (k === -1) return { first: first === -1 ? i : first, last: text.length - 1, stop: text.length };
      if (first === -1) first = i;
      last = k - 1;
      i = k;
      continue;
    }
    if (c === "#" && /\s/.test(text[i - 1])) break;
    if (first === -1 && c === "-" && /[A-Za-z]/.test(text[i + 1] || "")) {
      if (text[i + 1].toLowerCase() === "f") break; // -File : un script, pas une commande
      let j = i + 1;
      while (j < text.length && /\w/.test(text[j])) j += 1;
      i = j;
      continue;
    }
    // un mot nu : l'argument d'un interrupteur, ou un fragment de chemin
    let j = i;
    while (j < text.length && !/[\s"'`;|&<>()]/.test(text[j])) j += 1;
    if (j === i) break;
    i = j;
  }
  return { first, last: last === -1 && first !== -1 ? wide() : last, stop: i };
}

function psZonesOf(text, out) {
  PS_NAME_RE.lastIndex = 0;
  let m;
  while ((m = PS_NAME_RE.exec(text)) !== null) {
    let i = m.index + m[0].length;
    if (text[i] === '"' || text[i] === "'") i += 1; // guillemet fermant du chemin cite
    if (!/\s/.test(text[i])) continue;
    const walk = psWalk(text, i);
    if (walk.first !== -1) out.push([walk.first, walk.last]);
    // chaque enveloppe lit une region disjointe : le parcours reste lineaire
    PS_NAME_RE.lastIndex = Math.max(PS_NAME_RE.lastIndex, Math.min(walk.stop, text.length));
  }
}

function psZones(text) {
  const zones = [];
  psZonesOf(text, zones);
  CONTINUATION_RE.lastIndex = 0;
  if (CONTINUATION_RE.test(text)) {
    const { joined, map } = joinContinuations(text);
    const joinedZones = [];
    psZonesOf(joined, joinedZones);
    for (const z of joinedZones) {
      const a = map[z[0]];
      const b = map[Math.min(z[1], map.length - 1)];
      if (a !== undefined && b !== undefined) zones.push([a, b]);
    }
  }
  // Regle de temps (revue rx#5449, 21/12) : chaque parcours rend des zones
  // ascendantes et disjointes, mais les deux listes se concatenent dans un
  // ordre quelconque. Triees et fusionnees une fois, `inPsZones` repond par
  // dichotomie. Un balayage lineaire par segment coutait verbes x zones
  // (8 000 zones et 8 000 verbes : 968 ms, 90 ms sur `main`).
  zones.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const z of zones) {
    const last = merged[merged.length - 1];
    if (last && z[0] <= last[1]) {
      if (z[1] > last[1]) last[1] = z[1];
    } else {
      merged.push([z[0], z[1]]);
    }
  }
  return merged;
}

// `from` tombe-t-il dans une des zones (triees par debut, disjointes) ?
function inPsZones(zones, from) {
  let lo = 0;
  let hi = zones.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const z = zones[mid];
    if (from < z[0]) hi = mid - 1;
    else if (from > z[1]) lo = mid + 1;
    else return true;
  }
  return false;
}

// Le segment du verbe : ses jetons, ses ancres, ses cibles. isole pour que la
// passe sur le texte brut et la passe sur le texte joint(#5291) partagent la
// meme lecture.
// `cmd` (zone cmd.exe) : le segment du verbe se lit avec les separateurs de
// cmd.exe (TOKEN_SPLIT_CMD_RE) ; son point-virgule fermant, hors des
// guillemets de cmd seulement, est decide par segmentEnd.
// #5315, famille G : lecture hors vocabulaire par une methode statique .NET.
// `[System.IO.File]::ReadAllText('.env')` (PowerShell 5.1 et 7) imprime le
// fichier sans aucun verbe d'affichage : la garde ne voyait rien. Les methodes
// de lecture de File sont reconnues (alias de namespace `IO.File` compris),
// leurs arguments sont classes par les memes regles qu'un operande de verbe
// (chemin nomme, relatif au dossier d'un `cd`, joker, forme eclatee). Les
// methodes d'ecriture ou d'existence (`Exists`, `WriteAllText`) ne lisent rien
// et restent hors du motif.
const DOTNET_READ_RE =
  /\[\s*(?:System\.)?IO\.File\s*\]\s*::\s*(?:ReadAllText|ReadAllBytes|ReadAllLines|ReadLines|OpenText|OpenRead|Open)(?:Async)?(?![A-Za-z0-9_])\s*\(/gi;
function scanDotNetReads(text, cds, ctx) {
  if (!ctx || ctx.tool !== "PowerShell" || !DOTNET_READ_RE.test(text)) {
    DOTNET_READ_RE.lastIndex = 0;
    return { hit: null, doubtful: false };
  }
  DOTNET_READ_RE.lastIndex = 0;
  let m;
  let doubtful = false;
  // Revue 6386045218 (P2, 17/12) : le scan repartait de CHAQUE appel jusqu'a sa
  // fermante -- O(texte) par appel, quadratique des que les appels s'imbriquent
  // ou qu'une parenthese reste ouverte (vrai hook, `[IO.File]::Open(` x 8 000 :
  // 69 089 ms sur la tête, 11 ms sur `main`). Le regex rend l'appel ENGLOBANT
  // d'abord et son `inner` porte deja les arguments des appels imbriques : un
  // appel dont le debut precede la fin du dernier scan est saute.
  let scannedTo = -1;
  while ((m = DOTNET_READ_RE.exec(text)) !== null) {
    if (m.index < scannedTo) continue;
    const open = m.index + m[0].length - 1; // index de la parenthese ouvrante
    let depth = 0;
    let inS = false;
    let inD = false;
    let i = open;
    for (; i < text.length; i++) {
      const c = text[i];
      if (inS) {
        if (c === "'") {
          if (text[i + 1] === "'") i += 1;
          else inS = false;
        }
        continue;
      }
      if (inD) {
        if (c === "`") {
          i += 1;
          continue;
        }
        if (c === '"') inD = false;
        continue;
      }
      if (c === "'") {
        inS = true;
        continue;
      }
      if (c === '"') {
        inD = true;
        continue;
      }
      if (c === "(") depth += 1;
      else if (c === ")") {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    scannedTo = i;
    const inner = text.slice(open + 1, i);
    if (!inner.trim()) continue;
    const cwd = cwdBefore(cds, m.index);
    const anchors = anchorsOf(cwd);
    const tokens = tokensOf(stripComments(inner, ctx.tool), false, true);
    const hit = classifyTokens(tokens, cwd, anchors);
    // #5538 : un refus rendu laissait l'index du motif (drapeau `g`) a la fin
    // de l'appel refuse ; sur le MEME module, l'appel suivant ratait une lecture
    // placee avant lui (son `test` partait de cet index). Le vrai hook n'en
    // voit rien -- un processus par commande ; un differentiel ou un banc en
    // processus mesurait un trou qui n'existe pas en production.
    if (hit) {
      DOTNET_READ_RE.lastIndex = 0;
      return hit;
    }
    if (tokens.some((tok) => isDoubtful(tok, anchors))) doubtful = true;
  }
  return { hit: null, doubtful };
}

// --- #5912 : l'environnement utilisateur (registre) et l'environnement du processus --
//
// Mesure du 28/12 sur `main` (roo-extensions#5912) : les huit formes de
// l'issue passaient. La garde refuse les fichiers de cles depuis #5047, pas
// l'environnement -- qui vit aussi dans le registre (HKCU:\Environment pour
// l'utilisateur, HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment
// pour la machine) et, pour le processus, derriere le lecteur Env: et les
// programmes env/printenv.
//
// Mesure du 31/12 sur ce siege (PowerShell 5.1.26100 et pwsh 7, cle synthetique
// HKCU:\Software\rx5912-probe-5912, valeur sentinelle, cle supprimee apres ;
// les deux moteurs rendent le meme verdict) :
//   - Get-ItemProperty <cle> et Get-ItemProperty -Path <cle> impriment TOUTES
//     les valeurs ; Get-ChildItem <cle>, lui, ne rend rien (la cle n'a pas de
//     sous-cle) ;
//   - Get-Item <cle> imprime aussi les VALEURS ; gi Env:, gci Env:, dir Env:,
//     ls Env:, Get-Item Env: impriment tout l'environnement du processus ;
//     Get-Item Env:<NOM> et Get-ChildItem Env:<NOM> impriment UNE valeur ;
//   - Get-ItemProperty Env: ne rend rien (mesure, 0 caractere) : laisse passer ;
//   - (Get-ItemProperty <cle>).PSObject.Properties.Name et
//     (Get-ItemProperty <cle>).PSObject.Properties | Select-Object
//     -ExpandProperty Name ne donnent que les NOMS ;
//     Get-ChildItem Env: -Name aussi ;
//   - Get-ItemProperty <cle> -Name <NOM> et Get-ItemPropertyValue <cle> -Name
//     <NOM> donnent une seule valeur ;
//   - [Environment]::GetEnvironmentVariables(...) rend tout ;
//     [Environment]::GetEnvironmentVariable('<NOM>') une seule valeur ;
//   - reg query <cle> sans /v rend tout ; /v <NOM> une valeur ; /ve la valeur
//     par defaut ; /s ou /f rendent des valeurs ;
//   - env et printenv sans nom (Bash) rendent tout l'environnement ; printenv
//     <NOM> une valeur ; env <commande> n'est pas un vidage.
//
// Regle : un affichage de TOUTES les valeurs est refuse ; une lecture nommee
// dont le nom ne ressemble pas a un secret passe (l'organe de #4901 lit
// ORGAN_ENV_FILE) ; les formes qui ne donnent que les NOMS passent. Un nom qui
// ressemble a un secret (mot KEY, TOKEN, SECRET, PASSWORD, ...) est refuse
// meme en lecture nommee : $env:<NOM>, -Name <NOM>, printenv <NOM>, /v <NOM>.
// Un operateur dynamique (`gci HKCU:\ | % { Get-ItemProperty $_.PSPath }`) est
// refuse quand une source du texte peut atteindre une cle d'environnement --
// pas quand elle enumere une autre branche (`HKLM:\Software\...\Uninstall`,
// ordinaire, laissee passer : le jeton doit etre la cle ou un ANCETRE).
// Sous l'outil Bash, `reg query HKCU\\Environment` non cite perd son antislash
// avant reg.exe (bash l'echappe) : la forme reelle est citee.

const ENV_REGISTRY_KEYS = [
  "hkey_current_user\\environment",
  "hkey_local_machine\\system\\currentcontrolset\\control\\session manager\\environment",
];
const ENV_REGISTRY_MENTION_RE = /registry::|hk(?:cu|lm)(?::|\\|$)|hkey_(?:current_user|local_machine)/i;

// Un nom de variable qui "ressemble a un secret" : un mot entier KEY/TOKEN/
// SECRET/... ou un mot qui se termine par l'un d'eux (APIKEY, MYTOKEN).
// ORGAN_ENV_FILE, USERPROFILE, PATH, APPDATA, COMSPEC restent benins.
// Une variable d'EN-TETES porte la cle entiere (`ANTHROPIC_CUSTOM_HEADERS`,
// affichee sur un siege le 31/12) ; l'adresse d'une base porte son mot de passe
// (`…_PG_URL`, `DATABASE_URL`, `…_DSN`, `…_CONNECTION_STRING`).
const ENV_DB_ADDRESS_RE =
  /(?:^|_)(?:(?:PG|POSTGRES|POSTGRESQL|DATABASE|DB|MYSQL|MONGO|MONGODB|REDIS|AMQP|RABBITMQ)_(?:URL|URI)|CONNECTION_?STRING|CONN_STR)$/;
function envLooksSecretName(raw) {
  const name = String(raw == null ? "" : raw).replace(/^['"$%]+|['"$%]+$/g, "");
  if (!name) return false;
  const words = name.split(/[^A-Za-z0-9]+/).filter(Boolean).map((p) => p.toUpperCase());
  const exact = {
    KEY: 1, KEYS: 1, TOKEN: 1, TOKENS: 1, SECRET: 1, SECRETS: 1, PASSWORD: 1, PASSWORDS: 1,
    PASSWD: 1, CREDENTIAL: 1, CREDENTIALS: 1, AUTH: 1, COOKIE: 1, COOKIES: 1, SIGNATURE: 1,
    HEADERS: 1, DSN: 1,
  };
  const suffix = ["KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "CREDENTIALS", "AUTH", "COOKIE", "SIGNATURE"];
  for (const w of words) {
    if (exact[w]) return true;
    for (const s of suffix) if (w.length > s.length && w.slice(-s.length) === s) return true;
  }
  return ENV_DB_ADDRESS_RE.test(words.join("_"));
}

function envRegistryNorm(raw) {
  let s = String(raw == null ? "" : raw).trim();
  if (!s) return "";
  s = s.replace(/^['"]+|['"]+$/g, "");
  s = s.replace(/^(?:microsoft\.powershell\.core\\)?registry::/i, "");
  s = s.replace(/^hkcu(?::|\\)/i, "hkey_current_user\\").replace(/^hklm(?::|\\)/i, "hkey_local_machine\\");
  s = s.replace(/\//g, "\\").replace(/\\+/g, "\\");
  s = s.replace(/^\\+/, "").replace(/\\+$/, "");
  return s.toLowerCase();
}

// Le jeton nomme-t-il une cle d'environnement du registre ? Un joker est
// resolu contre les deux cles : `HKCU:\*` les atteint, `HKLM:\Software\*` non.
function envRegistryTarget(raw) {
  const s = String(raw == null ? "" : raw);
  if (!ENV_REGISTRY_MENTION_RE.test(s)) return false;
  const norm = envRegistryNorm(s);
  if (!norm) return false;
  if (norm.indexOf("*") === -1 && norm.indexOf("?") === -1) {
    return ENV_REGISTRY_KEYS.indexOf(norm) !== -1;
  }
  let re = "";
  for (const ch of norm) {
    if (ch === "*") re += ".*";
    else if (ch === "?") re += ".";
    else re += /[.+^${}()|[\]\\]/.test(ch) ? "\\" + ch : ch;
  }
  const rx = new RegExp("^" + re + "$");
  return ENV_REGISTRY_KEYS.some((k) => rx.test(k));
}

// Le jeton est-il la cle elle-meme ou un ANCETRE d'une cle d'environnement
// (`HKCU:`, `HKCU:\`, `HKLM:\SYSTEM\...\Session Manager`), sans joker ?
// Sert a `reg query <ancetre> /s` et a la source d'une enumeration dynamique.
function envRegistryAncestor(raw) {
  const s = String(raw == null ? "" : raw);
  if (!ENV_REGISTRY_MENTION_RE.test(s)) return false;
  const norm = envRegistryNorm(s);
  if (!norm || norm.indexOf("*") !== -1 || norm.indexOf("?") !== -1) return false;
  return ENV_REGISTRY_KEYS.some((k) => k === norm || k.indexOf(norm + "\\") === 0);
}

// Retire les guillemets PowerShell d'un mot (antislash litteral hors
// guillemets : c'est le lexer PowerShell, pas le bash ou `\` echappe).
function envPsUnquote(raw) {
  let out = "";
  for (let i = 0; i < raw.length; i += 1) {
    const c = raw[i];
    if (c === "'") {
      let j = i + 1;
      while (j < raw.length) {
        if (raw[j] === "'") {
          if (raw[j + 1] === "'") { out += "'"; j += 2; continue; }
          break;
        }
        out += raw[j];
        j += 1;
      }
      i = j;
      continue;
    }
    if (c === '"') {
      let j = i + 1;
      while (j < raw.length && raw[j] !== '"') {
        if (raw[j] === "`" && j + 1 < raw.length) { out += raw[j + 1]; j += 2; continue; }
        out += raw[j];
        j += 1;
      }
      i = j;
      continue;
    }
    out += c;
  }
  return out;
}

// Mots d'un fragment PowerShell : un chemin entre guillemets reste UN mot
// (espaces inclus), separateurs ecartes, antislash litteral.
const ENV_PS_WORD_RE = /(?:'[^']*'|"[^"]*"|[^\s,;|&()])+/g;
function envPsWords(fragment) {
  const out = [];
  ENV_PS_WORD_RE.lastIndex = 0;
  let m;
  while ((m = ENV_PS_WORD_RE.exec(fragment)) !== null) out.push(envPsUnquote(m[0]));
  return out;
}

// La ligne se poursuit-elle ? Un accent grave, un operateur, une virgule, une
// parenthesis ouverte, un parametre (`-Name`) ou un operateur de mot
// (`-and`) : PowerShell poursuit l'instruction sur la ligne suivante.
function psLineContinues(text, at, words) {
  let k = at - 1;
  while (k >= 0 && /\s/.test(text[k])) k -= 1;
  if (k < 0) return false;
  const c = text[k];
  if ("`|,+-*/=([{&;@".indexOf(c) !== -1) return true;
  if (c === ":" || c === ".") return true;
  // Un mot termine par `-…` : un parametre ou un operateur de mot.
  if (words.length > 0) {
    const w = words[words.length - 1];
    if (w.end === k + 1 && /^-[A-Za-z]/.test(w.value)) return true;
  }
  return false;
}

// Mots PowerShell avec position et position de commande (pour `reg query`).
// `stmtPos` : le mot ouvre une INSTRUCTION -- le premier mot du texte, ou le
// premier mot apres `;`, `|`, la fermeture `}` d'un bloc, l'ouverture `{` d'un
// bloc de script, ou une fin de ligne HORS groupe et HORS continuation. Un mot
// apres `(` est dans un GROUPE : la commande qui le consomme reste celle
// d'avant la parenthese. Sans cela, `$x = 1; $env:N` lisait la commande (et
// l'affectation !) de l'instruction d'avant (mesure 31/12).
function psWordItems(text) {
  const out = [];
  const n = text.length;
  let i = 0;
  let cmdPos = true;
  let parenDepth = 0;
  const blank = (c) => c === " " || c === "\t" || c === "\r" || c === "\n";
  const sep = (c) => "|;&(){}".indexOf(c) !== -1;
  while (i < n) {
    let sawSep = false;
    let sawStmt = out.length === 0;
    while (i < n && (blank(text[i]) || sep(text[i]))) {
      const c = text[i];
      if (c === "\n" || sep(c)) sawSep = true;
      if (c === "(") parenDepth += 1;
      else if (c === ")") {
        if (parenDepth > 0) parenDepth -= 1;
      } else if (c === ";" || c === "|" || c === "}") sawStmt = true;
      else if (c === "{") {
        // `@{` ouvre un litteral (table de hachage), pas un bloc de script.
        const prevWord = out.length ? out[out.length - 1].value : "";
        if (!/@$/.test(prevWord)) sawStmt = true;
      } else if (c === "\n") {
        if (parenDepth === 0 && !psLineContinues(text, i, out)) sawStmt = true;
      }
      i += 1;
    }
    if (i >= n) break;
    if (sawSep) cmdPos = true;
    const start = i;
    let raw = "";
    while (i < n) {
      const c = text[i];
      if (c === "'") {
        let j = i + 1;
        while (j < n) {
          if (text[j] === "'") {
            if (text[j + 1] === "'") { j += 2; continue; }
            break;
          }
          j += 1;
        }
        raw += text.slice(i, Math.min(j + 1, n));
        i = j + 1;
        continue;
      }
      if (c === '"') {
        let j = i + 1;
        while (j < n && text[j] !== '"') {
          if (text[j] === "`") j += 1;
          j += 1;
        }
        raw += text.slice(i, Math.min(j + 1, n));
        i = j + 1;
        continue;
      }
      if (blank(c) || sep(c)) break;
      raw += c;
      i += 1;
    }
    out.push({ start: start, end: i, value: envPsUnquote(raw), cmdPos: cmdPos, stmtPos: sawStmt });
    cmdPos = false;
  }
  return out;
}

// Region d'appel d'un verbe PowerShell : de la fin du verbe jusqu'a la fin de
// l'instruction (`;` `|` `&` saut de ligne) ou jusqu'a la parenthese qui ferme
// un groupe ouvert AVANT le verbe. Guillemets et continuations (accent grave
// + fin de ligne) sautes.
function psCallRegion(text, from) {
  let depth = 0;
  let i = from;
  const n = text.length;
  while (i < n) {
    const c = text[i];
    if (c === "'") {
      let j = i + 1;
      while (j < n) {
        if (text[j] === "'") {
          if (text[j + 1] === "'") { j += 2; continue; }
          break;
        }
        j += 1;
      }
      i = j + 1;
      continue;
    }
    if (c === '"') {
      let j = i + 1;
      while (j < n && text[j] !== '"') {
        if (text[j] === "`") j += 1;
        j += 1;
      }
      i = j + 1;
      continue;
    }
    if (c === "`") {
      if (text[i + 1] === "\r" && text[i + 2] === "\n") { i += 3; continue; }
      if (text[i + 1] === "\n") { i += 2; continue; }
      i += 2;
      continue;
    }
    if (c === "(" || c === "{" || c === "[") { depth += 1; i += 1; continue; }
    if (c === ")" || c === "}" || c === "]") {
      if (depth === 0) break;
      depth -= 1;
      i += 1;
      continue;
    }
    if (depth === 0 && (c === ";" || c === "|" || c === "&" || c === "\n" || c === "\r")) break;
    i += 1;
  }
  return { end: i, text: text.slice(from, i) };
}

// `Env:`, `Env:\`, `Env:NAME`, `Env:*` -> "" (tout le lecteur), le nom, le
// joker ; null si le mot n'est pas un chemin du lecteur Env:.
function envDriveRest(word) {
  const m = /^env:(.*)$/i.exec(String(word == null ? "" : word));
  if (m === null) return null;
  return m[1].replace(/^\\+/, "").replace(/\\+$/, "");
}

function envHit(kind) {
  return { kind: kind, name: "", typed: "" };
}

// #5912 (volet `env-label`, revue ai-01 du 02/01, rx#6124) : le verbe d'une
// chaine AFFICHEE n'est pas une commande -- rien de son contenu n'execute.
// La chaine s'affiche quand elle est l'ARGUMENT d'une commande d'affichage
// (`displayCallStatement`, #5331) ou quand l'ENONCE est fait du litteral SEUL
// (il s'affiche, comme `Write-Output` le ferait : `bareLiteralStatement`).
// La regle est decidee par la POSITION de la chaine, jamais par le fait
// qu'elle soit citee : une chaine donnee a `iex`, a `[scriptblock]::Create`,
// a `Start-Process`, une sous-expression `$( … )` dans des guillemets
// doubles, un nom de commande cite avec son module -- tout cela reste du
// CODE, donc refuse (mesure ai-01 du 02/01, 24 formes des deux cotes).
// Bornes :
//   - le verbe doit etre le PREMIER MOT du contenu : une chaine dont le
//     contenu commence par un verbe PEUT etre un corps de commande
//     (`iex 'dir env:'`) -- elle reste donc refusee, meme affichee ;
//   - le verbe ne doit pas etre dans une sous-expression (`$( … )` est du
//     code) ;
//   - la chaine doit etre au niveau du CODE (une seule cadre la contient).
function psEnvVerbIsInert(text, at, frames, bad) {
  if (!frames) return false;
  let str = null;
  let depth = 0;
  for (let k = 0; k < frames.length; k += 1) {
    const f = frames[k];
    if (f.start > at) break;
    if (f.end >= at) {
      depth += 1;
      str = f;
    }
  }
  // une seule cadre contient le verbe : la chaine est au niveau du CODE
  if (depth !== 1 || !str) return false;
  if (str.kind === "code" || !str.closed) return false;
  if (at <= str.start || at >= str.end) return false;
  // le verbe est-il le PREMIER MOT du contenu ?
  if (/^\s*$/.test(text.slice(str.start + 1, at))) return false;
  if (displayCallStatement(text, str, frames, bad, at)) return true;
  return bareLiteralStatement(text, str, frames, bad, at);
}

const PS_ENV_CMDLET_RE = /\b(Get-ItemPropertyValue|Get-ItemProperty|Get-ChildItem|Get-Item|Get-Content|gci|gp|gi|gc|cat|type|dir|ls)\b/gi;
const PS_ENV_CMDLET_KIND = {
  "get-itempropertyvalue": "value",
  "get-itemproperty": "props",
  gp: "props",
  "get-item": "item",
  gi: "item",
  "get-childitem": "child",
  gci: "child",
  dir: "child",
  ls: "child",
  // Mesure du 31/12 : `gc Env:<NOM>` (Get-Content, ses alias gc/cat/type) imprime
  // la VALEUR de la variable ; `gc Env:` echoue (chemin invalide) ; `gc Env:RX*`
  // imprime les valeurs qui correspondent ; `gc HKCU:\<cle>` echoue
  // (IContentCmdletProvider non implemente par le fournisseur Registre).
  "get-content": "content",
  gc: "content",
  cat: "content",
  type: "content",
};
// Projection qui ne garde que les NOMS : `.PSObject.Properties.Name` ou
// `.PSObject.Properties | Select-Object -ExpandProperty Name`. Collee (drapeau
// `y`, `lastIndex = reg.end`) : testee sans copier la fin du texte — `slice`
// sur la fin faisait payer O(texte) par verbe sur un texte a verbes nombreux.
const PS_ENV_NAMES_ONLY_RE =
  /\s*\)?\s*(?:\.\s*(?:PSObject\s*\.\s*Properties\s*(?:\.\s*Name\b|\|[^;|\n]*(?:ExpandProperty|Expand-Property|-Expand)\s+Name\b)|Keys\b|Property\b|Name\b|GetValue(?:Kind|Names)\s*\()|\|[^;|\n]*?(?:ExpandProperty|Expand-Property|-Expand)\s+Name\b)/iy;
// Projection « noms seuls » d'un bloc de pipeline : `| ForEach-Object { $_.Name }`
// et son alias `%` (revue ai-01 du 31/12, #5912 : faux refus 4). Collee,
// testee a la fin de l'appel du verbe, comme la projection precedente.
// `{ $_.Value }`, `{ $_ }`, `"$($_.Name)=$($_.Value)"` n'y correspondent pas :
// la valeur y sortirait.
const PS_ENV_NAMES_ONLY_PIPE_RE = /\s*\|\s*(?:foreach-object|%)\s*\{\s*\$_\s*\.\s*Name\s*\}(?=\s*[;|)]|\s*$)/iy;
function psEnvNamesOnlyPipe(text, at) {
  PS_ENV_NAMES_ONLY_PIPE_RE.lastIndex = at;
  return PS_ENV_NAMES_ONLY_PIPE_RE.test(text) || psEnvSafeProjection(text, at);
}

// Un pipeline qui ne laisse sortir que les NOMS et les LONGUEURS : c'est la
// forme a proposer a qui veut savoir quelles variables sont posees. Etages lus
// de gauche a droite : un filtre ou un tri (`Where-Object`, `Sort-Object`) laisse
// passer les objets ; la premiere projection decide. `ForEach-Object { … }` et
// `Select-Object …` passent quand CHAQUE `$_` est `$_.Name`, `$_.Key` ou
// `$_.Value.Length` ; `Measure-Object` compte. Tout le reste : refus.
const PS_ENV_STAGE_MAX = 8;
const PS_ENV_ITEM_RE = /\$(?:_|PSItem)(?![A-Za-z0-9_])/gi;
const PS_ENV_ITEM_SAFE_RE = /\$(?:_|PSItem)\s*\.\s*(?:(?:Name|Key)(?![A-Za-z0-9_(.])|Value\s*\.\s*Length(?![A-Za-z0-9_]))/gi;
const PS_ENV_SELECT_WORD_RE =
  /^(?:name|key|-property|-expandproperty|-expand|-first|-last|-skip|-unique|\d+)$/i;
function psEnvItemsSafe(body) {
  const all = body.match(PS_ENV_ITEM_RE);
  if (all === null) return true;
  const safe = body.match(PS_ENV_ITEM_SAFE_RE);
  return safe !== null && safe.length === all.length;
}
// Les etages d'un pipeline a partir de `at` : [{ from, to }], null quand la
// suite n'est pas un pipeline lisible dans la borne.
function psPipelineStages(text, at) {
  const out = [];
  let i = at;
  const skip = () => { while (i < text.length && /\s/.test(text[i])) i += 1; };
  const limit = Math.min(text.length, at + PS_STATEMENT_MAX);
  while (out.length < PS_ENV_STAGE_MAX) {
    skip();
    if (text[i] !== "|" || text[i + 1] === "|") break;
    i += 1;
    skip();
    const from = i;
    let depth = 0;
    while (i < limit) {
      const c = text[i];
      if (c === "'" || c === '"') { i = psSkipQuoted(text, i, c); continue; }
      if (c === "`") { i += 2; continue; }
      if (c === "(" || c === "{" || c === "[") depth += 1;
      else if (c === ")" || c === "}" || c === "]") {
        if (depth === 0) break;
        depth -= 1;
      } else if (depth === 0 && (c === "|" || c === ";" || c === "\n" || c === "\r")) break;
      i += 1;
    }
    if (i >= limit && limit < text.length) return null;
    out.push({ from: from, to: Math.min(i, text.length) });
  }
  return out;
}
// Le fragment sans ses chaines : sa STRUCTURE (`"{0}" -f …` n'ouvre pas un bloc).
function psWithoutStrings(fragment) {
  let out = "";
  let i = 0;
  while (i < fragment.length) {
    const c = fragment[i];
    if (c === "'" || c === '"') { i = psSkipQuoted(fragment, i, c); continue; }
    out += c;
    i += 1;
  }
  return out;
}
function psEnvSafeProjection(text, at) {
  const stages = psPipelineStages(text, at);
  if (stages === null) return false;
  for (const st of stages) {
    const body = text.slice(st.from, st.to);
    const nm = /^([A-Za-z][A-Za-z-]*|[%?])/.exec(body);
    if (nm === null) return false;
    const name = nm[1].toLowerCase();
    const rest = body.slice(nm[0].length);
    if (name === "where-object" || name === "where" || name === "?" || name === "sort-object" || name === "sort") {
      // Un bloc qui affiche au passage (`{ Write-Host $_.Value; $true }`).
      if (/[;\n]|\b(?:write|out|tee|set|add|export|invoke|start)-|\b(?:echo|iex)\b/i.test(rest)) return false;
      continue;
    }
    if (name === "measure-object" || name === "measure") return !/-(?:p|pr|property)/i.test(rest);
    if (/\$(?:input|matches)\b/i.test(rest)) return false;
    if (name === "foreach-object" || name === "%") {
      return /^\s*\{[^{}]*\}\s*$/.test(psWithoutStrings(rest)) && psEnvItemsSafe(rest);
    }
    if (name === "select-object" || name === "select") {
      if (!psEnvItemsSafe(rest)) return false;
      // Les proprietes calculees (`@{n='len';e={$_.Value.Length}}`) sont sures
      // quand chacun de leurs `$_` l'est ; il ne doit rester que des noms surs.
      const words = rest.replace(/@\{[^{}]*\{[^{}]*\}[^{}]*\}/g, " ").split(/[\s,]+/).filter(Boolean);
      return words.length + (rest.indexOf("@{") === -1 ? 0 : 1) > 0 && words.every((w) => PS_ENV_SELECT_WORD_RE.test(w));
    }
    return false;
  }
  return false;
}
// Valeur NOMMEE d'une cle : `.GetValue('<NOM>')` rend la valeur de ce nom --
// refusee quand le nom ressemble a un secret ET que la valeur est affichee
// (revue ai-01 du 31/12, point 5). Un nom qui n'est pas un secret passe.
const PS_ENV_GETVALUE_RE = /\s*\)?\s*\.\s*GetValue\s*\(\s*(['"])([^'"]*)\1/iy;
// `.GetValue('<NOM>')` collee a la fin d'un appel : rend le NOM lu, null sinon.
function psEnvNamedValue(text, at) {
  PS_ENV_GETVALUE_RE.lastIndex = at;
  const m = PS_ENV_GETVALUE_RE.exec(text);
  return m === null ? null : m[2];
}
// `$env:NAME` : une AFFECTATION (`$env:X = …`) n'est pas une lecture.
// `$env:NOM` et `${env:NOM}` : la forme accoladee est la MEME lecture
// (revue ai-01 du 31/12, point 4 : « lire n'est pas afficher »).
const PS_ENV_VAR_RE = /\$(?:env:([A-Za-z_][A-Za-z0-9_]*)|\{env:([^}]*)\})/gi;
const PS_ENV_ASSIGN_RE = /\s*[+\-*/]?=(?!=)/y;
const PS_ENV_STATIC_RE =
  /\[\s*(?:System\.)?Environment\s*\]\s*::\s*(GetEnvironmentVariables|GetEnvironmentVariable)(?![A-Za-z0-9_])\s*\(/gi;

// Une source du texte peut-elle atteindre une cle d'environnement du registre ?
function envRegistryReachable(text) {
  for (const w of envPsWords(text)) {
    if (envRegistryTarget(w) || envRegistryAncestor(w)) return true;
  }
  return false;
}

// Resume des mots d'un appel : ce que les branches du verbe lisent. Calcule
// une fois ; passe le budget de lecture des regions, les verbes restants
// partagent le meme resume (region = du verbe courant a la fin du texte).
function envCallFacts(words) {
  const f = {
    regTarget: false,
    regValueName: null,
    dynamic: false,
    nameSwitch: false,
    hasNameOpt: false,
    namesOk: true,
    envNames: [],
    secretEnv: false,
  };
  let regIdx = -1;
  for (let i = 0; i < words.length; i += 1) {
    const w = words[i];
    if (envRegistryTarget(w)) { f.regTarget = true; regIdx = i; }
    const er = envDriveRest(w);
    if (er !== null) f.envNames.push(er);
    if (/^\$/.test(w)) f.dynamic = true;
    if (/^-(?:n|na|nam|name)$/i.test(w)) f.nameSwitch = true;
    const om = /^-([A-Za-z][A-Za-z0-9]*)(?::(.*))?$/.exec(w);
    if (!om) continue;
    const pn = om[1].toLowerCase();
    if (!(pn === "name" || (pn.length < 4 && "name".indexOf(pn) === 0))) continue;
    f.hasNameOpt = true;
    const vals = [];
    if (om[2] !== undefined && om[2] !== "") vals.push(om[2]);
    let j = i + 1;
    while (j < words.length && !/^-[A-Za-z]/.test(words[j])) { vals.push(words[j]); j += 1; }
    i = j - 1;
    if (!vals.length) f.namesOk = false;
    for (const v of vals) {
      if (/[*?[]/.test(v) || /^\$/.test(v) || v.indexOf("$(") !== -1) { f.namesOk = false; continue; }
      if (envLooksSecretName(v)) f.namesOk = false;
    }
  }
  // Valeur NOMMEE par position : le mot qui suit la cle (`Get-ItemProperty
  // <cle> <nom>`), quand ce n'est pas un interrupteur.
  if (regIdx >= 0 && regIdx + 1 < words.length && !/^-/.test(words[regIdx + 1])) {
    f.regValueName = words[regIdx + 1];
  }
  const envDump = f.envNames.some((r) => r === "" || /[*?[]/.test(r));
  // Nom dynamique (`Env:$n`, `Env:` + sous-expression) : on ne sait pas ce
  // qui est lu -- fail closed la ou le verbe rend des valeurs.
  f.envDump = envDump;
  f.envWildcard = f.envNames.some((r) => /[*?[]/.test(r));
  f.envDyn = f.envNames.some((r) => r.indexOf("$") !== -1 || r.indexOf("`") !== -1 || r.indexOf("(") !== -1);
  f.secretEnv = f.envNames.some((n) => n !== "" && !/[*?[]/.test(n) && envLooksSecretName(n));
  return f;
}

// ===== Affichage : LIRE n'est pas AFFICHER (revue ai-01 du 31/12, point 4) ==
// Une variable d'environnement au nom de secret n'est refusee que si sa
// VALEUR est affichee. Lire -- condition, cast, membre droit d'une
// affectation, argument d'un autre programme, table de hachage -- passe.
// Un "puits" d'affichage : la valeur finit sur l'ecran, dans un fichier ou
// dans une chaine de sortie.
const PS_DISPLAY_SINKS = new Set([
  "write-host", "write-output", "write-warning", "write-verbose", "write-debug",
  "write-information", "write-error", "out-host", "out-file", "out-printer",
  "out-default", "out-item", "set-content", "add-content", "export-csv",
  "format-table", "format-list", "format-custom", "format-wide", "format-hex",
  "echo", "tee-object",
]);
// Ces cmdlets laissent passer la valeur sur le pipeline, qui finit sur la
// console : la valeur est donc affichee, sauf si le pipeline se termine par
// Out-Null.
const PS_PIPELINE_CARRIERS = new Set([
  "select-object", "sort-object", "where-object", "foreach-object",
  "measure-object", "convertto-json", "ft", "fl", "fw",
]);
// Mots-cle de condition : la valeur y sert de TEST, elle n'est pas affichee.
const PS_CONDITION_WORDS = new Set([
  "if", "while", "until", "foreach", "for", "switch", "catch", "elseif", "else",
]);
const PS_CAST_RE = /\[(?:bool|string|int|long|uint|int64|uint64|double|decimal|version|byte|char)\]\s*$/i;
const PS_UNARY_RE = /^(?:-not|-ne|-eq|-gt|-lt|-ge|-le|!)$/i;
// Operateurs de TEST : la valeur y est COMPAREe, elle ne sort pas.
const PS_TEST_OPERATORS = new Set([
  "-eq", "-ne", "-gt", "-lt", "-ge", "-le", "-ieq", "-ine", "-igt", "-ilt", "-ige", "-ile",
  "-ceq", "-cne", "-cgt", "-clt", "-cge", "-cle", "-like", "-notlike", "-ilike", "-inotlike",
  "-clike", "-cnotlike", "-match", "-notmatch", "-imatch", "-inotmatch", "-cmatch",
  "-cnotmatch", "-contains", "-notcontains", "-icontains", "-inotcontains", "-ccontains",
  "-cnotcontains", "-in", "-notin", "-iin", "-inotin", "-cin", "-cnotin", "-is", "-isnot",
  "-and", "-or", "-xor", "-not", "!",
]);
// Operateurs d'AFFECTATION : la valeur est rangee, elle n'est pas affichee.
const PS_ASSIGN_OPERATORS = new Set(["=", "+=", "-=", "*=", "/=", "%=", "??="]);
// Operateurs qui portent la valeur dans une chaine de sortie.
const PS_STRING_BUILDERS = new Set(["-f", "-join"]);
// Affectation COLLEE au mot qui porte la valeur (sans blanc apres le signe) :
// `$t=[Environment]::Get…`, `$h['k']=$env:N`, `$env:A=$env:N`.
const PS_GLUED_ASSIGN_RE =
  /^(?:\[[^\]]*\])?\$(?:[A-Za-z_][A-Za-z0-9_]*)?(?::[A-Za-z_][A-Za-z0-9_]*)?(?:\[(?:'[^']*'|"[^"]*"|[^\]])*\])?[+\-*/]?=$/;

// Le mot qui porte l'occurrence, ses voisins, la commande qui la consomme.
// `items` (les mots du texte) est calcule UNE fois par texte : sans cela,
// chaque occurrence relait tout le texte (quadratique sur un texte long).
function psEnvOccurrence(text, index, items) {
  if (items === undefined) items = psWordItems(text);
  // Hote de l'occurrence : recherche dichotomique (les mots sont tries et
  // disjoints) -- un balayage depuis le premier mot serait quadratique sur un
  // texte a occurrences nombreuses.
  let lo = 0;
  let hi = items.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (items[mid].end <= index) lo = mid + 1;
    else hi = mid;
  }
  if (lo >= items.length || index < items[lo].start) return null;
  const hostIdx = lo;
  const host = items[hostIdx];
  // Dernier mot en position de commande a ou avant chaque mot : UNE passe par
  // texte (memorisee sur la liste des mots).
  if (items.cmdAt === undefined) {
    items.cmdAt = new Array(items.length);
    let cur = -1;
    for (let i = 0; i < items.length; i += 1) {
      if (items[i].cmdPos) cur = i;
      items.cmdAt[i] = cur;
    }
  }
  // La commande qui precede l'occurrence. Si le mot qui PORTE l'occurrence
  // ouvre une instruction (`$x = 1; $env:N`, `{ $env:N }`), la commande qui
  // precede appartient a l'instruction d'AVANT : l'occurrence est en tete de
  // pipeline. Dans un groupe (`Write-Output ($env:N)`), la commande reste
  // celle qui encadre.
  const cmdIdx = hostIdx > 0 && !host.stmtPos ? items.cmdAt[hostIdx - 1] : -1;
  const cmd = cmdIdx >= 0 ? items[cmdIdx] : null;
  return {
    host: host,
    hostIdx: hostIdx,
    prev: hostIdx > 0 ? items[hostIdx - 1] : null,
    next: hostIdx + 1 < items.length ? items[hostIdx + 1] : null,
    items: items,
    cmd: cmd,
    cmdIdx: cmdIdx,
  };
}

// L'occurrence est-elle le membre droit d'une AFFECTATION a une variable ?
// `$x = $env:N`, `$x = @($env:N)`, `$h['k'] = $env:N` : la valeur est rangee,
// elle n'est pas affichee. Une cle de litteral (`@{ Cle = $env:N }`) n'est pas
// une affectation : la valeur y entre, et c'est le litteral qui decide.
function psInAssignment(occ) {
  const items = occ.items;
  // L'occurrence ouvre une INSTRUCTION : l'affectation d'avant ne la concerne
  // pas (`$x = 1; $env:N` : le `=` appartient a l'instruction precedente).
  if (occ.host.stmtPos) return false;
  // Borne : une cible d'affectation est a portee immediate ; sans operateur
  // trouve, ce n'en est pas une.
  const floor = Math.max(0, occ.hostIdx - 16);
  for (let i = occ.hostIdx - 1; i >= floor; i -= 1) {
    const it = items[i];
    if (it.cmdPos) {
      // `@` seul ouvre un litteral (`@(...)`, `@{...}`) : on le franchit, sauf
      // s'il ouvre lui-meme l'instruction (`$x = …; @($x) -ne $null`).
      if (it.value === "@" && !it.stmtPos) continue;
      return false;
    }
    if (PS_ASSIGN_OPERATORS.has(it.value)) {
      const target = i > 0 ? items[i - 1] : null;
      if (target === null) return false;
      return /^(?:\[[^\]]*\])?\$/.test(target.value) || /\]$/.test(target.value);
    }
  }
  return false;
}

// Le pipeline qui suit se termine-t-il par Out-Null (la valeur est jetee) ?
// L'instruction s'arrete au `;` ou a la fin de ligne (une ligne terminee par
// `|` continue l'instruction) : un `| Out-Null` d'une AUTRE instruction ne
// peut pas depouiller celle-ci. Parcours SANS copie du texte et borne
// (PS_STATEMENT_MAX) : au-dela, l'instruction est lue comme ne finissant pas
// par Out-Null -- fail-closed.
const PS_STATEMENT_MAX = 4096;
function psStatementFrom(text, from) {
  const limit = Math.min(text.length, from + PS_STATEMENT_MAX);
  let end = limit;
  // `&&` et `||` ferment l'instruction (PowerShell 7) : la redirection de la
  // commande qui suit ne peut pas etre creditee a la precedente. Un `||` DANS
  // une chaine ne ferme rien (revue ai-01 du 01/01 sur rx#6062, point 2).
  let quote = "";
  for (let i = from; i < limit; i += 1) {
    const c = text[i];
    if (c === ";") { end = i; break; }
    if (c === "\n") {
      let k = i - 1;
      while (k >= from && /\s/.test(text[k])) k -= 1;
      if (k < from || text[k] !== "|") { end = i; break; }
    }
    if (quote) {
      if (c === quote) {
        if (quote === "'" && text[i + 1] === "'") { i += 1; continue; }
        if (quote === '"' && psBacktickRun(text, i) % 2 === 0) quote = "";
      }
      continue;
    }
    if (c === "'" || c === '"') { quote = c; continue; }
    if ((c === "&" && text[i + 1] === "&") || (c === "|" && text[i + 1] === "|")) { end = i; break; }
  }
  return text.slice(from, end);
}

// ===== Mise a l'ecart (revue ai-01 du 01/01, point 4 ; #5912) ================
// Une lecture ne s'affiche pas quand l'instruction JETTE sa valeur : le
// pipeline se termine par `Out-Null`, ou une redirection du flux vers `$null`
// (`> $null`, `1> $null`, `*> $null`). Mesure du 01/01 (PowerShell 5.1 et 7) :
//   -- un puits a EFFET qui precede la mise a l'ecart a deja ecrit :
//      `| Out-File o.txt | Out-Null`, `| Tee-Object o.txt > $null` laissent la
//      valeur dans le fichier ; apres la redirection, un etage ne recoit plus
//      rien (`> $null | Out-File o.txt` : fichier vide) ;
//   -- `Out-Null` ne jette que s'il est la COMMANDE du dernier etage :
//      `| ForEach-Object { Out-Null; $_ }` rend la valeur ;
//   -- `Out-Host` et `Out-Default` ecrivent dans la console de l'hote, `Write-
//      Host` dans le flux d'INFORMATION (6) : `> $null` ne les arrete pas,
//      `*> $null` et `6> $null` si ;
//   -- `2> $null` ne jette que l'erreur : la sortie standard s'affiche.
// En FIN d'instruction seulement : la redirection porte sur toute l'instruction
// (mesure), mais une redirection suivie d'un tube n'est pas lue comme une mise
// a l'ecart -- refus, comme avant.
// Puits dont l'effet est un fichier, une impression : la mise a l'ecart ne
// defait rien.
const PS_FILE_SINKS = new Set([
  "out-file", "out-printer", "set-content", "add-content", "export-csv", "tee-object",
]);
// Puits qui ecrivent dans la console de l'HOTE : aucune redirection ne les
// arrete (mesure du 01/01).
const PS_HOST_SINKS = new Set(["out-host", "out-default"]);
// Les porteuses qui REDUISENT la valeur a un compte : la valeur n'atteint pas
// la sortie (mesure 01/01, c74-measure-ps.ps1).
const PS_REDUCING_CARRIERS = new Set(["measure-object"]);
// Puits qui n'ont d'autre effet que d'emettre sur UN flux numerote.
const PS_SINK_STREAMS = new Map([
  ["write-host", 6], ["write-information", 6], ["write-error", 2], ["write-warning", 3],
  ["write-verbose", 4], ["write-debug", 5],
]);

// Etages d'un segment de pipeline au niveau superieur (`|` hors chaine,
// parentheses et accolades).
function psTopStages(seg) {
  const out = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < seg.length; i += 1) {
    const c = seg[i];
    if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < seg.length) {
        if (c === '"' && seg[j] === "`") { j += 2; continue; }
        if (seg[j] === c) {
          if (c === "'" && seg[j + 1] === "'") { j += 2; continue; }
          break;
        }
        j += 1;
      }
      i = j;
      continue;
    }
    if (c === "(" || c === "{") depth += 1;
    else if (c === ")" || c === "}") { if (depth > 0) depth -= 1; }
    else if (c === "|" && depth === 0) { out.push(seg.slice(start, i)); start = i + 1; }
  }
  out.push(seg.slice(start));
  return out;
}

// Le programme d'un etage (nom de base, minuscules) ; chaine s'il n'a pas de mot.
function psStageHead(stage) {
  const m = /^\s*([^\s|;&(){}]+)/.exec(stage);
  return m === null ? "" : m[1].toLowerCase().replace(/^.*[\\/]/, "");
}

// Revue ai-01 du 01/01 sur rx#6062, point 1 : un etage dont le BLOC ecrit ou
// affiche la valeur ne peut pas etre suivi d'une mise a l'ecart. `Write-Host`,
// `[Console]::Write*`, `Out-Host`, `Set-Content`, `Out-File`, `Add-Content` et
// `Tee-Object` n'empruntent PAS le pipeline : la valeur part a l'ecran ou dans
// un fichier AVANT que la redirection ne s'applique (`| ForEach-Object { Write-
// Host $_ } > $null` affiche ; `… | ForEach-Object { Write-Host $_ } |
// Measure-Object` affiche). Le bloc doit NOMMER la valeur (`$_`, `$PSItem`) :
// un bloc qui ecrit autre chose (`{ Write-Host "termine" }`) ne l'affiche pas.
const PS_BLOCK_SINK_RE =
  /\b(write-host|write-warning|write-verbose|write-debug|write-information|write-error|out-host|out-default|out-file|out-printer|set-content|add-content|export-csv|tee-object|format-table|format-list|format-custom|format-wide|format-hex)\b/gi;
const PS_CONSOLE_WRITE_RE = /\[\s*console\s*\]\s*::\s*write/gi;
const PS_PIPE_VALUE_RE = /\$(?:_|PSItem|\{_\})(?![A-Za-z0-9_])/gi;
// Le bloc `{ … }` d'un etage : il ecrit-il la valeur du pipeline ?
function psStageBlockDisplays(stage) {
  const open = stage.indexOf("{");
  if (open === -1) return false;
  let depth = 0;
  let close = -1;
  for (let j = open; j < stage.length; j += 1) {
    const c = stage[j];
    if (c === "{") depth += 1;
    else if (c === "}") {
      depth -= 1;
      if (depth === 0) { close = j; break; }
    }
  }
  if (close === -1) return false;
  const body = stage.slice(open + 1, close);
  const quotes = psStringSpans(body);
  // `"$_"` interpole la valeur, `'$_'` non.
  const named = [...body.matchAll(PS_PIPE_VALUE_RE)].some((m) =>
    !quotes.some((q) => q.quote === "'" && m.index >= q.start && m.index < q.end));
  if (!named) return false;
  PS_CONSOLE_WRITE_RE.lastIndex = 0;
  let cw = PS_CONSOLE_WRITE_RE.exec(body);
  if (cw !== null && psInCode(body, quotes, cw.index)) return true;
  PS_BLOCK_SINK_RE.lastIndex = 0;
  let m;
  while ((m = PS_BLOCK_SINK_RE.exec(body)) !== null) {
    if (psInCode(body, quotes, m.index)) return true;
  }
  return false;
}

// L'instruction qui commence a `from` jette-t-elle la sortie du flux `stream`
// (1 par defaut) ? Fail-closed : un etage inconnu entre la lecture et la fin,
// un puits a effet, une redirection d'un autre flux : non.
function psStatementDiscards(text, from, stream) {
  const want = stream === undefined ? 1 : stream;
  const seg = psStatementFrom(text, from);
  const stages = psTopStages(seg);
  let last = "";
  let emitted = want;     // flux du dernier puits numerote de l'instruction
  for (let i = 0; i < stages.length; i += 1) {
    const head = psStageHead(stages[i]);
    if (!head) continue;
    if (PS_FILE_SINKS.has(head) || PS_HOST_SINKS.has(head)) return false;
    // Un etage dont le bloc ecrit la valeur ne peut pas etre suivi d'une mise
    // a l'ecart (revue ai-01 du 01/01 sur rx#6062, point 1).
    if (psStageBlockDisplays(stages[i])) return false;
    if (PS_SINK_STREAMS.has(head)) emitted = PS_SINK_STREAMS.get(head);
    last = head;
  }
  // Un `Measure-Object` ne rend qu'un COMPTE (mesure 01/01 :
  // `(… | Measure-Object -Line).Lines` affiche 2, pas la valeur ; `-Property
  // Length -Sum` affiche 6) : la valeur n'atteint pas la sortie.
  // `Select-Object`, `Where-Object`, `Sort-Object` la PROPAGENT (mesure :
  // `Select-Object -First 1` affiche la valeur) : ils ne la reduisent pas.
  // Comme `Out-Null`, il ne prend que la sortie standard : `| Write-Warning |
  // Measure-Object` a deja affiche la valeur.
  if (PS_REDUCING_CARRIERS.has(last)) return emitted === 1;
  // `Out-Null` ne prend que la sortie standard du pipeline.
  if (last === "out-null") return emitted === 1;
  const tail = /(?:\d+|\*)?>+\s*\$null(?:\s+(?:\d+|\*)?>+\s*\$null)*\s*$/i.exec(seg);
  if (tail === null) return false;
  if (tail.index > 0 && !/[\s)\]'"]/.test(seg.charAt(tail.index - 1))) return false;
  const ops = tail[0].match(/(?:\d+|\*)?>/g) || [];
  for (let i = 0; i < ops.length; i += 1) {
    const fd = ops[i].slice(0, -1);
    if (fd === "" && emitted === 1) return true;
    if (fd === "*" || fd === String(emitted)) return true;
  }
  return false;
}

function psPipelineEndsWithNull(text, from) {
  return psStatementDiscards(text, from, 1);
}

// Un puits d'affichage : sa sortie est jetee seulement par une mise a l'ecart
// de SON flux (`psStatementDiscards` lit le puits comme premier etage).
function psSinkDiscards(text, from, cmdName) {
  const stream = PS_SINK_STREAMS.get(cmdName);
  return psStatementDiscards(text, from, stream === undefined ? 1 : stream);
}

// Queue d'une lecture : ou finit l'EXPRESSION lue, et quel membre la suit
// (revue ai-01 du 31/12, #5912 : faux refus 2 et 3). Un appel porte ses
// arguments APRES son nom : dans `[Environment]::GetEnvironmentVariable('X','User')
// -ne $null`, le mot qui decide est celui d'apres la parenthese fermante, pas
// le premier argument. Les parentheses qui ferment un groupe autour de la
// lecture sont franchises (`(<lecture>).Length`). `member` : le membre qui
// suit la lecture (`Length`), ou null. Rend null quand l'occurrence n'est ni
// un appel suivi de sa liste d'arguments, ni une lecture `$env:`.
const PS_READ_TAIL_VAR_RE = /\$(?:env:[A-Za-z_][A-Za-z0-9_]*|\{env:[^}]*\})/iy;
const PS_READ_TAIL_STATIC_RE = /\]\s*::\s*GetEnvironmentVariable$/i;
const PS_READ_TAIL_MEMBER_RE = /\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)/y;
// Un membre qui rend un NOMBRE : la valeur ne sort pas.
const PS_READ_LENGTH_MEMBER_RE = /^(?:length|count|longlength)$/i;
function psReadTail(text, index, occ) {
  const host = occ.host;
  let after;
  let call = false;
  if (PS_READ_TAIL_STATIC_RE.test(text.slice(host.start, host.end))) {
    let open = host.end;
    while (open < text.length && (text[open] === " " || text[open] === "\t")) open += 1;
    if (text[open] !== "(") return null;
    const close = psEnvStaticCall(text, open);
    if (close >= text.length || text[close] !== ")") return null;
    after = close + 1;
    call = true;
  } else {
    PS_READ_TAIL_VAR_RE.lastIndex = index;
    const m = PS_READ_TAIL_VAR_RE.exec(text);
    if (m === null) return null;
    after = index + m[0].length;
  }
  let closers = 0;
  for (;;) {
    let j = after;
    while (j < text.length && (text[j] === " " || text[j] === "\t")) j += 1;
    if (text[j] !== ")") break;
    after = j + 1;
    closers += 1;
  }
  PS_READ_TAIL_MEMBER_RE.lastIndex = after;
  const mm = PS_READ_TAIL_MEMBER_RE.exec(text);
  if (mm === null) return { after: after, call: call, closers: closers, member: null };
  return {
    after: mm.index + mm[0].length,
    call: call,
    closers: closers,
    member: mm[1],
  };
}

// La lecture est-elle un ELEMENT DE TABLEAU a gauche de l'operateur ? Sur un
// tableau, une comparaison rend les ELEMENTS retenus, pas un booleen :
// `@($env:N) -ne $null` et `,$env:N -ne ''` affichent la valeur (mesure 31/12,
// 5.1 et 7). `closers` : les parentheses fermees apres la lecture.
function psReadInArray(text, index, closers) {
  let p = index - 1;
  const blanks = () => { while (p >= 0 && (text[p] === " " || text[p] === "\t")) p -= 1; };
  for (let k = 0; k < closers; k += 1) {
    blanks();
    if (text[p] === "," || text[p] === ";") return true;
    if (text[p] !== "(") return false;
    p -= 1;
    if (text[p] === "@") return true;
  }
  blanks();
  return text[p] === ",";
}
// Les operateurs qui FILTRENT un tableau ; `-contains`, `-in`, `-is`, `-and`
// rendent un booleen quel que soit l'operande.
const PS_FILTER_OPERATOR_RE = /^-[ic]?(?:eq|ne|gt|lt|ge|le|like|notlike|match|notmatch)$/;

// La longueur seule sort-elle d'une sous-expression citee : `"$($env:N.Length)"` ?
// Le membre doit etre DANS le `$(…)` : `"$env:N.Length"` rend la valeur
// suivie du texte « .Length ».
const PS_QUOTED_LENGTH_RE = /\s*\.\s*(?:length|count|longlength)\s*\)/iy;
function psQuotedLengthOnly(text, start, index) {
  let p = index - 1;
  while (p > start && (text[p] === " " || text[p] === "\t")) p -= 1;
  if (p <= start || text[p] !== "(" || text[p - 1] !== "$") return false;
  PS_READ_TAIL_VAR_RE.lastIndex = index;
  const m = PS_READ_TAIL_VAR_RE.exec(text);
  if (m === null) return false;
  PS_QUOTED_LENGTH_RE.lastIndex = index + m[0].length;
  return PS_QUOTED_LENGTH_RE.test(text);
}

// Fin d'une chaine ouverte en `i`, here-string comprise (`@'…'@`, `@"…"@` : elle
// finit par sa fermante en tete de ligne, et une apostrophe n'y ferme rien).
function psSkipString(text, i) {
  const c = text[i];
  if (i > 0 && text[i - 1] === "@" && /^[ \t]*\r?\n/.test(text.slice(i + 1, i + 64))) {
    const e = text.indexOf("\n" + c + "@", i);
    return e < 0 ? text.length : e + 3;
  }
  return psSkipQuoted(text, i, c);
}
// Un commentaire `#…` ou `<#…#>` ouvert en `i` : l'offset de sa fin, -1 sinon.
function psCommentEnd(text, i) {
  if (text[i] === "<" && text[i + 1] === "#") {
    const e = text.indexOf("#>", i + 2);
    return e < 0 ? text.length : e + 2;
  }
  if (text[i] === "#" && (i === 0 || /[\s;(){}|,]/.test(text[i - 1]))) {
    const e = text.indexOf("\n", i);
    return e < 0 ? text.length : e;
  }
  return -1;
}
// Le texte sans ses commentaires, memes offsets : une apostrophe de commentaire
// (`# this session's key`) ouvrait une chaine et decalait tous les mots.
function psBlankComments(text) {
  if (text.indexOf("#") === -1) return text;
  let out = "";
  let from = 0;
  for (let i = 0; i < text.length;) {
    const c = text[i];
    if (c === "'" || c === '"') { i = psSkipString(text, i); continue; }
    if (c === "`") { i += 2; continue; }
    const e = psCommentEnd(text, i);
    if (e < 0) { i += 1; continue; }
    out += text.slice(from, i) + text.slice(i, e).replace(/[^\r\n]/g, " ");
    from = e;
    i = e;
  }
  return out + text.slice(from);
}

// Ou se trouve une position : le GROUPE qui l'enferme et l'INSTRUCTION qui la
// porte. Une seule passe par texte (memorisee sur la liste des mots) : une suite
// de reperes { at, group, from, assign } tries par offset -- a partir de `at`, le
// groupe est `group`, l'instruction commence a `from`, et `assign` dit si un `=`
// l'a deja ouverte. Les chaines sont sautees d'un bloc (les commentaires sont
// deja blanchis, psBlankComments).
//   kind "array" `@(`, "sub" `$(`, "hash" `@{`, "block" `{`, "call" (la liste
//   d'arguments d'une methode ou un index), "paren" (un groupe simple).
function psLayout(text, items) {
  if (items.layout !== undefined) return items.layout;
  const marks = [{ at: 0, group: null, from: 0, assign: false }];
  const push = (at, group, from, assign) => { marks.push({ at: at, group: group, from: from, assign: assign }); };
  let cur = marks[0];
  const stack = [];
  const n = text.length;
  let i = 0;
  while (i < n) {
    const c = text[i];
    if (c === "'" || c === '"') { i = psSkipString(text, i); continue; }
    if (c === "`") { i += 2; continue; }
    if (c === "(" || c === "{" || c === "[") {
      const p = i > 0 ? text[i - 1] : "";
      let kind = c === "{" ? "block" : "paren";
      let at = i;
      if (p === "@") { kind = c === "{" ? "hash" : "array"; at = i - 1; }
      else if (c === "(" && p === "$") { kind = "sub"; at = i - 1; }
      else if (c === "{" && p === "$") { i = text.indexOf("}", i) < 0 ? n : text.indexOf("}", i) + 1; continue; }
      else if (c === "[" || /[A-Za-z0-9_\])}]/.test(p)) kind = c === "{" ? "block" : "call";
      stack.push(cur);
      push(i + 1, { kind: kind, at: at }, i + 1, false);
      cur = marks[marks.length - 1];
      i += 1;
      continue;
    }
    if (c === ")" || c === "}" || c === "]") {
      const back = stack.pop();
      if (back !== undefined) {
        push(i, back.group, back.from, back.assign);
        cur = marks[marks.length - 1];
      }
      i += 1;
      continue;
    }
    let cuts = c === ";" || c === "|" || (c === "&" && text[i + 1] === "&");
    if (c === "\n") {
      let p = i - 1;
      while (p >= cur.from && /\s/.test(text[p])) p -= 1;
      // Une ligne finie par un operateur continue l'instruction.
      cuts = p >= cur.from && !/[,=+`]/.test(text[p]);
    }
    if (cuts) {
      push(i + 1, cur.group, i + 1, false);
      cur = marks[marks.length - 1];
    } else if (c === "=" && !cur.assign) {
      push(i + 1, cur.group, cur.from, true);
      cur = marks[marks.length - 1];
    }
    i += 1;
  }
  items.layout = marks;
  return marks;
}
function psPlaceOf(text, items, at) {
  const marks = psLayout(text, items);
  let lo = 0;
  let hi = marks.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (marks[mid].at <= at) lo = mid + 1;
    else hi = mid;
  }
  return marks[lo - 1];
}

// La valeur portee par une EXPRESSION sort-elle ? `'Bearer ' + $env:N`,
// `$a, $env:N` partent vers la console ; dans un litteral (`@(…)`, `@{…}`), un
// `$(…)` ou un groupe, c'est la place du GROUPE qui decide, de proche en proche.
// Rangee par une affectation, passee a une methode ou a un programme : lue.
const PS_COMMAND_HEAD_RE = /^\s*(?:&|\.[\s\\/]|~|([A-Za-z_][A-Za-z0-9_.-]*)|\d+[A-Za-z])/;
function psExpressionDisplayed(text, items, index) {
  let at = index;
  for (let hop = 0; hop < 16; hop += 1) {
    const place = psPlaceOf(text, items, at);
    const g = place.group;
    if (g !== null && g.kind === "hash") {
      if (!place.assign) return false;   // une cle, pas une valeur
      at = g.at;
      continue;
    }
    const head = PS_COMMAND_HEAD_RE.exec(text.slice(place.from, Math.min(at, place.from + 256)));
    if (head !== null) {
      const name = String(head[1] || "").toLowerCase();
      return PS_DISPLAY_SINKS.has(name) || PS_PIPELINE_CARRIERS.has(name);
    }
    if (place.assign) return false;
    if (g === null || g.kind === "block") return true;
    if (g.kind === "call") return false;
    at = g.at;
  }
  return true;
}

// Premier mot qui commence a `at` ou apres (les mots sont tries).
function psWordFrom(items, at) {
  let lo = 0;
  let hi = items.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (items[mid].start < at) lo = mid + 1;
    else hi = mid;
  }
  return lo < items.length ? items[lo] : null;
}

// La valeur est-elle AFFICHEE ? Fail-closed : sans mot reconnu, on affiche.
// Revue ai-01 du 31/12, point 4 : LIRE n'est pas AFFICHER. Un test, un cast,
// une affectation, un argument de programme : la valeur est LUE. Un puits
// (Write-Host, tete de pipeline, `| Out-File`) : elle est AFFICHEE.
function psEnvIsDisplayed(text, index, items) {
  for (let hop = 0; hop < 3; hop += 1) {
    const occ = psEnvOccurrence(text, index, items);
    if (occ === null) return true;
    const prefix = text.slice(occ.host.start, index);
    const prev = occ.prev && !occ.prev.cmdPos ? occ.prev.value.toLowerCase() : "";
    const next = occ.next && !occ.next.cmdPos ? occ.next.value.toLowerCase() : "";
    // Cle de litteral COLLEE a sa valeur (`@{Cle=$env:N}`) : ce qui decide de
    // l'affichage est le LITTERAL, pas la cle ; on remonte a son `@`.
    const gluedKey = /^[A-Za-z_][A-Za-z0-9_]*=$/.test(prefix) && occ.prev !== null && occ.prev.value === "@";
    if (gluedKey) {
      index = occ.prev.start;
      continue;
    }
    // Affectation collee au mot (`$t=[Environment]::Get…`, `$h['k']=$env:N`,
    // `$env:A=$env:N`) : la valeur est rangee. Un argument en `--opt=$env:N`
    // n'en est pas une : le programme qui le recoit decide.
    if (PS_GLUED_ASSIGN_RE.test(prefix)) return false;
    // Un cast ou un operateur unaire devant l'occurrence : TEST, pas affichage.
    const cast = PS_CAST_RE.exec(prefix);
    if (cast !== null || PS_UNARY_RE.test(prefix)) {
      // `[string]$env:N` seul rend la valeur ; un cast en tete de pipeline qui
      // la CONSERVE s'affiche comme elle (`[bool]`, lui, rend un booleen).
      // Derriere un puits d'affichage (`Write-Output ([string]$env:N)`), le
      // cast qui conserve s'affiche aussi ; argument d'un autre programme, un
      // test (`if ([string]$env:N)`) ou une affectation : la valeur est lue.
      const keeps = cast !== null && /^(?:string|char|object)$/i.test(String(cast[0]).replace(/^\[|\]$/g, ""));
      if (!keeps) return false;
      if (occ.cmd === null) return !psPipelineEndsWithNull(text, occ.host.end);
      const castCmd = String(occ.cmd.value || "").toLowerCase().replace(/^.*[\\/]/, "");
      if (PS_DISPLAY_SINKS.has(castCmd)) return !psSinkDiscards(text, occ.cmd.start, castCmd);
      if (PS_PIPELINE_CARRIERS.has(castCmd)) return !psPipelineEndsWithNull(text, occ.host.end);
      return false;
    }
    if (occ.prev !== null && PS_UNARY_RE.test(occ.prev.value)) return false;
    // Une affectation a une variable, un operateur de TEST : la valeur est lue.
    if (psInAssignment(occ)) return false;
    // Faux refus 2 et 3 (revue ai-01 du 31/12, #5912) : `.Length` rend un
    // NOMBRE ; derriere la liste d'arguments d'un appel (ou un groupe ferme),
    // un operateur de TEST compare le resultat. La valeur ne sort pas. Tout
    // autre membre (`.Trim()`, `.Substring()`) garde la regle ci-dessous.
    if (psQuotedLengthOnly(text, occ.host.start, index)) return false;
    const tail = psReadTail(text, index, occ);
    let filtered = false;    // element d'un tableau filtre : la valeur SORT
    if (tail !== null && tail.member === null) {
      const op = psWordFrom(items, tail.after);
      filtered = op !== null && PS_FILTER_OPERATOR_RE.test(String(op.value).toLowerCase()) &&
        /^\s*$/.test(text.slice(tail.after, op.start)) && psReadInArray(text, index, tail.closers);
    }
    if (!filtered && tail !== null && tail.after >= occ.host.end) {
      if (tail.member !== null) {
        if (PS_READ_LENGTH_MEMBER_RE.test(tail.member)) return false;
      } else if (tail.call || tail.closers > 0) {
        const w = psWordFrom(items, tail.after);
        if (w !== null && PS_TEST_OPERATORS.has(String(w.value).toLowerCase())) return false;
      }
    }
    if (!filtered && (PS_TEST_OPERATORS.has(prev) || PS_TEST_OPERATORS.has(next))) return false;
    // Cle de litteral (`@{ Cle = <valeur> }`) : ce qui decide de l'affichage
    // est le LITTERAL, pas la cle ; on remonte a son `@`.
    if (prev === "=" && occ.cmd !== null && /^[A-Za-z_][A-Za-z0-9_]*$/.test(occ.cmd.value)) {
      const at = occ.cmdIdx > 0 ? occ.items[occ.cmdIdx - 1] : null;
      // `@` seul (`@{…}`) ou colle a un litteral de type (`[pscustomobject]@{…}`).
      if (at !== null && /@$/.test(at.value)) {
        index = at.start;
        continue;
      }
    }
    // Mot-cle de condition : la valeur y sert de TEST.
    if (occ.cmd !== null) {
      const cmdName = String(occ.cmd.value || "").toLowerCase().replace(/^.*[\\/]/, "");
      if (PS_CONDITION_WORDS.has(cmdName)) return false;
    }
    // Tete de pipeline : la valeur part vers la console, sauf si l'instruction
    // la jette (`| Out-Null`, `> $null`, `*> $null` -- psStatementDiscards).
    if (occ.cmd === null) return !psPipelineEndsWithNull(text, occ.host.end);
    const cmdName = String(occ.cmd.value || "").toLowerCase().replace(/^.*[\\/]/, "");
    if (PS_DISPLAY_SINKS.has(cmdName)) return !psSinkDiscards(text, occ.cmd.start, cmdName);
    if (PS_PIPELINE_CARRIERS.has(cmdName)) return !psPipelineEndsWithNull(text, occ.host.end);
    // Un litteral de type en tete (`[pscustomobject]@{…}`) s'affiche.
    if (/^\[[^\]]*\]@?$/.test(cmdName)) return true;
    if (psExpressionDisplayed(text, items, index)) return !psPipelineEndsWithNull(text, occ.host.end);
    // Un operateur de chaine : la valeur entre dans la sortie.
    if (PS_STRING_BUILDERS.has(prev)) return true;
    // Argument d'un autre programme ou d'une cmdlet : la valeur est CONSOMMEE,
    // pas affichee.
    return false;
  }
  return true;
}

// #6035 (PowerShell) : `gh auth token`, `gh auth status --show-token` / `-t` --
// le programme affiche SA propre cle : une lecture nommee SANS nom tape. Pour
// juger l'emploi du jeton (range, passe a un programme, compte, jete, affiche),
// la lecture est remplacee, dans une COPIE du texte, par la lecture nommee
// canonique `$env:GH_TOKEN` : les regles des lectures `$env:` s'y appliquent
// tel quel. Un refus qui ne vient QUE de cette lecture rend la famille
// `gh-token` ; avec une autre lecture refusee dans la meme commande, le motif
// de cette autre lecture reste le bon.
// Portee d'une lecture : du mot-programme a la fin du segment de commande
// (avant `| ; ) } < > &` ou une fin de ligne), chaines et parentheses
// franchies. Un descripteur colle a une redirection (`2>$null`, `2>&1`)
// appartient a la redirection, qui reste dans le texte projete.
// Position de commande : debut du texte, ou apres `; | & ( {` , `=` (membre
// droit d'une affectation, `$t = gh auth token`) ou une fin de ligne --
// `echo gh auth token`, `'gh auth token'` ne sont pas des lectures.
// `--help` / `-h` : l'aide, aucun jeton -- pas une lecture. Apres la
// sous-commande, `-h` suivi d'un mot qui n'est pas une option est la forme
// courte de `--hostname` (`gh auth status -h github.com --show-token`).
function psSegmentEnd(text, from) {
  let i = from;
  let depth = 0;
  while (i < text.length) {
    const c = text[i];
    if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < text.length) {
        if (c === '"' && text[j] === "`") { j += 2; continue; }
        if (text[j] === c) {
          if (c === "'" && text[j + 1] === "'") { j += 2; continue; }
          break;
        }
        j += 1;
      }
      if (j >= text.length) return text.length;
      i = j + 1;
      continue;
    }
    if (c === "`") { i += 2; continue; }
    if (c === "(") { depth += 1; i += 1; continue; }
    if (c === ")") {
      if (depth === 0) return i;
      depth -= 1;
      i += 1;
      continue;
    }
    if (depth === 0 && "|;}\r\n<>&".indexOf(c) !== -1) return i;
    i += 1;
  }
  return text.length;
}

// Les portions de texte en CHAINE (simple ou double). Un `gh auth token`
// ecrit dans une chaine ne s'execute pas : ce n'est pas une lecture. Seule
// une sous-expression `$(…)` d'une chaine double est executee par le shell.
function psStringSpans(text) {
  const out = [];
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    if (c === "'" || c === '"') {
      const start = i;
      let j = i + 1;
      while (j < text.length) {
        if (c === '"' && text[j] === "`") { j += 2; continue; }
        if (text[j] === c) {
          if (c === "'" && text[j + 1] === "'") { j += 2; continue; }
          break;
        }
        j += 1;
      }
      out.push({ start: start, end: j, quote: c });
      i = j + 1;
      continue;
    }
    i += 1;
  }
  return out;
}

// La position `at` est-elle du CODE ? (hors chaine, ou dans une
// sous-expression `$(…)` d'une chaine double)
function psInCode(text, spans, at) {
  for (const sp of spans) {
    if (at < sp.start || at >= sp.end) continue;
    if (sp.quote === "'") return false;
    let depth = 0;
    for (let i = sp.start; i < at; i += 1) {
      if (text[i] === "`") { i += 1; continue; }
      if (text[i] === "$" && text[i + 1] === "(") { depth += 1; i += 1; continue; }
      if (text[i] === ")" && depth > 0) depth -= 1;
    }
    return depth > 0;
  }
  return true;
}

function psGhTokenReads(text) {
  const out = [];
  const spans = psStringSpans(text);
  const re = /(^|[;|&({=\r\n])[ \t]*(?:"[^"\r\n]*[\\/])?(?:[^\s|;&(){}"'`]*[\\/])?gh(?:\.exe)?"?[ \t]+(?:(?:-{1,2}[A-Za-z][\w-]*)(?:[ \t]+[^\s|;&(){}"'`]+)?[ \t]+)*auth[ \t]+(token|status)\b/ig;
  let m;
  while ((m = re.exec(text)) !== null) {
    const lead = /^[ \t]*/.exec(m[0].slice(m[1].length))[0].length;
    const start = m.index + m[1].length + lead;
    let end = psSegmentEnd(text, re.lastIndex);
    // Le descripteur `*` (tous les flux, `*> $null`) est traite comme un
    // chiffre : il reste dans le texte projete, ou la mise a l'ecart le lit.
    if (/[0-9*]/.test(text[end - 1] || "") && /[ \t]/.test(text[end - 2] || "")) end -= 1;
    while (end > re.lastIndex && /[ \t]/.test(text[end - 1])) end -= 1;
    const args = text.slice(re.lastIndex, end).split(/[ \t]+/).filter(Boolean).map((w) => w.toLowerCase());
    if (args.some((w, i) => GH_HELP_WORDS.has(w) && !(w === "-h" && i + 1 < args.length && !/^--?[a-z]/.test(args[i + 1])))) continue;
    if (m[2].toLowerCase() === "status" && !ghStatusShowsToken(args)) continue;
    // Un mot ecrit dans une chaine n'est pas une lecture.
    if (!psInCode(text, spans, start)) continue;
    out.push({ start: start, end: end });
    re.lastIndex = end;
  }
  return out;
}

// #5912 (volet `git credential`) : les lectures de credential git sous
// PowerShell (`git credential fill`, `gh auth git-credential get`,
// `git credential-store get`) -- meme portee que psGhTokenReads : du
// programme a la fin du segment de commande.
function psGitCredentialReads(text) {
  const out = [];
  const spans = psStringSpans(text);
  const re = /(^|[;|&({=\r\n])[ \t]*(?:"[^"\r\n]*[\\/])?(?:[^\s|;&(){}"'`]*[\\/])?(?:git|gh)(?:\.exe)?"?[ \t]+(?:credential[ \t]+(?:fill|get)\b|credential-(?:store|cache)[ \t]+(?:-{0,2}get)\b|auth[ \t]+git-credential[ \t]+(?:get|fill)\b)/ig;
  let m;
  while ((m = re.exec(text)) !== null) {
    const lead = /^[ \t]*/.exec(m[0].slice(m[1].length))[0].length;
    const start = m.index + m[1].length + lead;
    let end = psSegmentEnd(text, re.lastIndex);
    if (/[0-9*]/.test(text[end - 1] || "") && /[ \t]/.test(text[end - 2] || "")) end -= 1;
    while (end > re.lastIndex && /[ \t]/.test(text[end - 1])) end -= 1;
    const args = text.slice(re.lastIndex, end).split(/[ \t]+/).filter(Boolean).map((w) => w.toLowerCase());
    // `--help` demande l'aide : aucun mot de passe ne sort.
    if (args.indexOf("--help") !== -1) continue;
    // Un mot ecrit dans une chaine n'est pas une lecture.
    if (!psInCode(text, spans, start)) continue;
    out.push({ start: start, end: end });
    re.lastIndex = end;
  }
  return out;
}

// Une affectation COLLEE (`$x="…"`, `$h=@{…}`) : le membre droit commence
// sans espace apres le `=`. Les regles `$env:` lisent l'affectation a cet
// espace pres (mesure : `$x = "$($env:N)"` passe, `$x="$($env:N)"` est refuse
// -- un ecart d'ECRITURE, pas d'emploi : dans les deux cas la valeur est
// rangee, et le suivi de variable la juge sur ses usages). La projection ecrit
// la forme a espace, pour que la lecture gh soit jugee comme son equivalente
// `$env:` l'est. Ne touche que les textes qui portent une lecture gh : aucun
// verdict de la garde de reference ne bouge.
function psGluedAssign(text, at) {
  const spans = psStringSpans(text);
  let s = at;
  for (const sp of spans) {
    if (at >= sp.start && at < sp.end) { s = sp.start; break; }
  }
  const isOp = (i) => i >= 0 && /[=<>!+\-*/%|&]/.test(text.charAt(i));
  // Membre droit direct : `$x="…"` , `$env:N="$(…)"`.
  if (text.charAt(s - 1) === "=" && !isOp(s - 2)) return s - 1;
  // Litteral de table : `$h=@{ 'cle' = "…$(…)" }` -- le `=` colle est celui
  // de l'affectation du litteral, pas celui de l'entree.
  const pre = text.slice(0, s);
  const m = /(?:^|[;|&()\r\n{}])[ \t]*\$?(?:env:)?[A-Za-z_][A-Za-z0-9_]*([ \t]*=[ \t]*@\{[^{}]*)$/.exec(pre);
  if (m) {
    const eq = m.index + m[0].length - m[1].length + m[1].indexOf("=");
    if (/[ \t]/.test(text.charAt(eq + 1))) return -1;   // deja espace
    return eq;
  }
  return -1;
}

function psProjectGhToken(text, reads, replacement) {
  let out = "";
  let at = 0;
  for (let k = 0; k < reads.length; k += 1) {
    const r = reads[k];
    const glue = psGluedAssign(text, r.start);
    if (glue >= at) out += text.slice(at, glue + 1) + " " + text.slice(glue + 1, r.start);
    else out += text.slice(at, r.start);
    out += replacement;
    at = r.end;
  }
  return out + text.slice(at);
}

// Sous l'outil PowerShell seulement : `$env:NOM`, `[Environment]::Get…`, et les
// verbes d'objet (Get-ItemProperty, Get-Item, Get-ChildItem, gci, gp, gi, dir,
// ls) lus avec le lexer PowerShell (antislash litteral).
// `frames` : les cadres de citation du texte de l'appelant (memes
// positions que `text` : `psBlankComments` blanchit les commentaires sans
// changer la longueur). `null` sur une projection : la regle d'affichage
// n'y est pas applicable, le verbe y reste une lecture (fail closed).
function scanPsEnvText(source, frames) {
  const text = psBlankComments(source);
  // #6035 : les lectures du jeton gh, relues comme la lecture nommee canonique.
  const ghReads = psGhTokenReads(text);
  if (ghReads.length) {
    const asRead = scanPsEnvText(psProjectGhToken(text, ghReads, "$env:GH_TOKEN"), null);
    if (!asRead.hit) return asRead;
    const without = scanPsEnvText(psProjectGhToken(text, ghReads, "$null"), null);
    return without.hit ? without : { hit: envHit("gh-token"), doubtful: false };
  }
  // #5912 (volet `git credential`) : meme projection pour une lecture de
  // credential git : la ligne `password=` sort comme le jeton de gh.
  const credReads = psGitCredentialReads(text);
  if (credReads.length) {
    const asRead = scanPsEnvText(psProjectGhToken(text, credReads, "$env:GIT_CREDENTIAL_PASSWORD"), null);
    if (!asRead.hit) return asRead;
    const without = scanPsEnvText(psProjectGhToken(text, credReads, "$null"), null);
    return without.hit ? without : { hit: envHit("git-credential"), doubtful: false };
  }
  let m;
  // Les mots du texte, lus UNE fois : l'affichage d'une occurrence s'y lit.
  const psItems = psWordItems(text);
  // Les lectures vues par les verbes d'objet (boucle 3) : elles sont des
  // SOURCES pour le suivi de variable (une valeur rangee puis affichee).
  const taintSources = [];
  // `<lecture> -match …` depose la valeur dans `$Matches` : la lecture n'est pas
  // affichee, `$Matches` peut l'etre. Offset de l'operateur -> famille.
  const matchOps = new Map();
  // 1. [Environment]::GetEnvironmentVariables(...) rend tout ;
  //    [Environment]::GetEnvironmentVariable('<NOM>') une seule valeur.
  PS_ENV_STATIC_RE.lastIndex = 0;
  while ((m = PS_ENV_STATIC_RE.exec(text)) !== null) {
    const method = m[1].toLowerCase();
    const open = m.index + m[0].length - 1;
    const i = psEnvStaticCall(text, open);
    if (method === "getenvironmentvariables") {
      // Rend TOUTES les valeurs : refuse, sauf si la projection qui suit ne
      // garde que les NOMS (`.Keys`, `.Property`, `.PSObject.Properties.Name`).
      PS_ENV_NAMES_ONLY_RE.lastIndex = i + 1;
      if (PS_ENV_NAMES_ONLY_RE.test(text)) continue;
      return { hit: envHit("env-process"), doubtful: false };
    }
    const operand = psEnvOperandName(text, open, i);
    if (!operand.literal) {
      // Operande DYNAMIQUE : le nom n'est pas lisible, on ne peut pas dire
      // s'il designe un secret. LIRE n'est pas AFFICHER (revue ai-01 du 31/12,
      // point 4) : la valeur est refusee quand elle SORT ; rangee dans une
      // variable ou testee, elle passe.
      if (psEnvIsDisplayed(text, m.index, psItems)) return { hit: envHit("env-process"), doubtful: false };
      taintSources.push({ at: m.index, end: i + 1, kind: "process" });
      psNoteMatch(text, i + 1, "process", matchOps);
      continue;
    }
    // Une valeur nommee : refusee quand elle est AFFICHEE (revue ai-01).
    if (envLooksSecretName(operand.name) && psEnvIsDisplayed(text, m.index, psItems)) {
      return { hit: envHit("env-named"), doubtful: false };
    }
    if (envLooksSecretName(operand.name)) {
      taintSources.push({ at: m.index, end: i + 1, kind: "named" });
      psNoteMatch(text, i + 1, "named", matchOps);
    }
  }
  // 2. `$env:NOM` sur un nom qui ressemble a un secret : LIRE n'est pas
  //    AFFICHER (revue ai-01 du 31/12). Refuse quand la valeur est affichee
  //    (expression seule, argument d'un puits d'affichage, tete de pipeline) ;
  //    passe quand elle est lue (condition, cast, affectation, argument d'un
  //    autre programme, table de hachage).
  PS_ENV_VAR_RE.lastIndex = 0;
  while ((m = PS_ENV_VAR_RE.exec(text)) !== null) {
    // `${env:ProgramFiles(x86)}` : un nom litteral, pas un nom calcule.
    const raw = (m[1] !== undefined ? m[1] : m[2]).replace(/\(x86\)$/i, "");
    PS_ENV_ASSIGN_RE.lastIndex = m.index + m[0].length;
    if (PS_ENV_ASSIGN_RE.test(text)) continue;
    // Un nom DYNAMIQUE (`${env:$n}`) : on ne sait pas ce qui est lu -- juge
    // comme l'operande dynamique de la boucle 1.
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(raw)) {
      if (psEnvIsDisplayed(text, m.index, psItems)) return { hit: envHit("env-process"), doubtful: false };
      taintSources.push({ at: m.index, end: m.index + m[0].length, kind: "process" });
      psNoteMatch(text, m.index + m[0].length, "process", matchOps);
      continue;
    }
    if (!envLooksSecretName(raw)) continue;
    if (psEnvIsDisplayed(text, m.index, psItems)) return { hit: envHit("env-named"), doubtful: false };
    taintSources.push({ at: m.index, end: m.index + m[0].length, kind: "named" });
    psNoteMatch(text, m.index + m[0].length, "named", matchOps);
  }
  // 3. Verbes d'objet sur le registre ou sur le lecteur Env:.
  // Budget de lecture des regions d'appel : une region est lue une fois, mais
  // un texte pathologique (des milliers de verbes dans une instruction sans
  // separateur : chaque region court jusqu'a la fin) couterait O(verbes x
  // texte). Mesure 31/12 (vrai hook) : la charge #5486 (2000 `Get-Content
  // x.txt` cites, 92 Ko) passait de 1,0 s a 9,7 s, S5591T02 (10 000 `gc`
  // colles) de 0,7 s a 52 s. Passe le budget, les verbes restants partagent
  // un seul resume de mots (du verbe courant a la fin du texte) — un
  // sur-ensemble, donc fail-closed : la cible n'est jamais perdue, et la
  // projection « noms seuls » (qui depend de la fin de l'appel) est refusee.
  PS_ENV_CMDLET_RE.lastIndex = 0;
  let budget = 4 * text.length + 65536;
  let sharedFacts = null;
  let reachable = null;
  let prefixBad = null;
  const registryReachable = () => {
    if (reachable === null) reachable = envRegistryReachable(text);
    return reachable;
  };
  while ((m = PS_ENV_CMDLET_RE.exec(text)) !== null) {
    const kind = PS_ENV_CMDLET_KIND[m[1].toLowerCase()];
    if (!kind) continue;
    // #5912 (volet `env-label`) : un verbe lu DANS une chaine AFFICHEE n'est
    // pas une commande -- la chaine ne commande pas la lecture du lecteur
    // `Env:`. La chaine s'affiche quand elle est l'argument d'une commande
    // d'affichage ou quand l'enonce est fait du litteral SEUL ; elle est du
    // CODE dans les autres cas (`iex`, `[scriptblock]::Create`,
    // `Start-Process`, `$( … )`, nom de commande cite avec son module) et le
    // verbe y reste une lecture.
    if (frames) {
      if (!prefixBad) prefixBad = prefixGroupMap(text, frames);
      if (psEnvVerbIsInert(text, m.index, frames, prefixBad)) continue;
    }
    const from = m.index + m[0].length;
    let namesOnly = false;
    let regEnd = from;
    let f;
    if (sharedFacts !== null) {
      f = sharedFacts;
    } else {
      const reg = psCallRegion(text, from);
      budget -= reg.end - from;
      regEnd = reg.end;
      PS_ENV_NAMES_ONLY_RE.lastIndex = reg.end;
      namesOnly = PS_ENV_NAMES_ONLY_RE.test(text) || psEnvNamesOnlyPipe(text, reg.end);
      f = envCallFacts(envPsWords(reg.text));
      if (budget < 0) sharedFacts = envCallFacts(envPsWords(text.slice(from)));
    }
    // `Env:<NOM de secret>` : la valeur est refusee quand elle est AFFICHEE
    // (revue ai-01 du 31/12, point 4) ; rangee dans une variable, elle est lue
    // -- et c'est une SOURCE pour le suivi de variable.
    if (f.secretEnv && psEnvIsDisplayed(text, m.index, psItems)) {
      return { hit: envHit("env-named"), doubtful: false };
    }
    if (f.secretEnv) taintSources.push({ at: m.index, end: regEnd, kind: "named" });
    if (kind === "content") {
      // Get-Content / gc / cat / type : `Env:<NOM>` ou `Env:joker` impriment la
      // VALEUR ; `Env:` nu et une cle de registre echouent (mesure) : passent.
      if (f.envDyn || f.envWildcard) return { hit: envHit("env-process"), doubtful: false };
      continue;
    }
    if (kind === "child") {
      // Get-ChildItem <cle> ne rend rien (pas de sous-cle) ; sur Env: il rend
      // tout, sauf avec le commutateur -Name (les noms seuls).
      if ((f.envDump || f.envDyn) && !f.nameSwitch && !namesOnly) return { hit: envHit("env-process"), doubtful: false };
      continue;
    }
    if (kind === "item") {
      // Get-Item <cle> rend les VALEURS ; Get-Item/Get-ChildItem Env:<NOM> une valeur.
      if (f.regTarget) {
        // `.GetValue('<NOM>')` (revue ai-01 du 31/12, point 5) : une valeur
        // NOMMEE -- passe sur un nom qui n'est pas un secret ; sur un nom de
        // secret, refusee quand la valeur est affichee.
        const named = psEnvNamedValue(text, regEnd);
        if (named !== null) {
          if (envLooksSecretName(named) && psEnvIsDisplayed(text, m.index, psItems)) {
            return { hit: envHit("env-named"), doubtful: false };
          }
          if (envLooksSecretName(named)) {
            taintSources.push({ at: m.index, end: regEnd, kind: "registry" });
          }
          continue;
        }
        if (!namesOnly) return { hit: envHit("env-registry"), doubtful: false };
        continue;
      }
      if (f.envNames.length) {
        if ((f.envDump || f.envDyn) && !namesOnly) return { hit: envHit("env-process"), doubtful: false };
        continue;
      }
      if (f.dynamic && !namesOnly && registryReachable()) return { hit: envHit("env-registry"), doubtful: false };
      continue;
    }
    // Get-ItemProperty / Get-ItemPropertyValue : sur la cle, tout est rendu sauf
    // projection de noms seuls ou -Name <NOM> sur (mesure : Get-ItemProperty
    // Env: ne rend rien).
    if (f.regTarget) {
      // Valeur NOMMEE par position (`Get-ItemProperty <cle> <nom>`,
      // `Get-ItemPropertyValue <cle> <nom>`) : lue comme `GetValue('<nom>')`.
      if (sharedFacts === null && f.regValueName !== null) {
        if (envLooksSecretName(f.regValueName) && psEnvIsDisplayed(text, m.index, psItems)) {
          return { hit: envHit("env-named"), doubtful: false };
        }
        if (envLooksSecretName(f.regValueName)) {
          taintSources.push({ at: m.index, end: regEnd, kind: "registry" });
        }
        continue;
      }
      if (!namesOnly && !(f.hasNameOpt && f.namesOk)) return { hit: envHit("env-registry"), doubtful: false };
      continue;
    }
    if (f.dynamic && !namesOnly && registryReachable()) return { hit: envHit("env-registry"), doubtful: false };
  }
  // Suivi de variable : une lecture RANGEE puis AFFICHEE (revue ai-01 du 31/12,
  // point 4). `$k = $env:SECRET` ne l'affiche pas -- mais `Write-Output $k` si.
  if (taintSources.length) {
    const t = psTaintedDisplay(text, psItems, taintSources, matchOps);
    if (t.hit) return t;
  }
  return { hit: null, doubtful: false };
}

// ===== Suivi de variable (revue ai-01 du 31/12, point 4) ======================
// « LIRE n'est pas AFFICHER » ne doit pas laisser passer un intermediaire :
// `$k = $env:SECRET; Write-Output $k` AFFICHE la valeur. La lecture est rangee
// (l'affectation ne l'affiche pas -- c'est la regle de la revue), mais l'emploi
// ulterieur de la variable si. Une variable qui recoit une lecture (nommee ou
// dynamique) est donc SUIVIE dans le texte ; un emploi en valeur entiere est
// juge comme la lecture elle-meme : affiche -> refuse.
//
// Suivi : `$k = <lecture>`, `$env:A = <lecture>`, `$h['x'] = <lecture>` (la
// racine est suivie entiere), `Set-Variable -Name k -Value <lecture>`,
// `[Environment]::SetEnvironmentVariable('A', <lecture>)`, et la propagation
// (`$s = "…$k…"`, `$s = $k`). Non suivi : les fonctions et leurs parametres,
// les blocs qui reassignent (seule une reaffectation PROPRE, au niveau d'une
// instruction, derobe la valeur), `Invoke-Expression`, les parametres d'une
// fonction appelee avec la valeur (`function f($p) {…}; f $env:SECRET`).
//
// Deux questions, deux regles. (1) La valeur est-elle PORTEE plus loin par un
// emploi (`$j = $k`) ? Une longueur, un nombre, un booleen, une comparaison
// ne la portent pas ; tout le reste si. (2) L'emploi est-il AFFICHE ? La
// regle d'affichage du garde tranche, sur une copie du texte ou l'emploi vaut
// une lecture nommee : la valeur rangee est refusee exactement comme le serait
// sa lecture directe a la meme place.
//
// NOTE : jamais `^` sur une regex `y` -- l'ancre exige le DEBUT du texte, un
// test a `lastIndex` > 0 echoue toujours (mesure 31/12).
const PS_TAINT_MAX_OCC = 4096;      // occurrences au-dela : fail-closed
const PS_TAINT_MAX_REGION = 4096;   // region de valeur au-dela : fail-closed
const PS_TAINT_MAX_JUDGE = 64;      // jugements d'affichage au-dela : fail-closed
// Occurrences de variables : `$k`, `${k}`, `$scope:k`, `$env:X`, `${env:X}`.
const PS_VAR_RE =
  /\$(?:([A-Za-z_][A-Za-z0-9_]*)(?::([A-Za-z_][A-Za-z0-9_]*))?|\{([A-Za-z_][A-Za-z0-9_]*)(?::([^}]*))?\})?/g;
// Variables automatiques : jamais un secret, jamais une cible. `$Matches` en
// est retire : `-match` sur une valeur rangee y depose la valeur.
const PS_VAR_AUTOMATIC = new Set([
  "_", "null", "true", "false", "this", "args", "psitem", "input",
  "error", "host", "home", "pwd", "lastexitcode", "psversiontable",
  "psscriptroot", "pscommandpath", "sender", "myinvocation", "executioncontext",
  "foreach", "switch", "profile", "ofs", "stacktrace",
]);
// Un operateur d'affectation apres la variable (`$k =`, `$h['x'] =`, `$o.P =`).
const PS_WRITE_AFTER =
  /(?:(?:\s*\[[^\]]*\])|(?:\s*\.[A-Za-z_][A-Za-z0-9_]*))*\s*([+\-*/%]?=(?!=))/y;
// La chaine d'appels qui suit un emploi : `.Length`, `.Trim().Length`.
const PS_TAINT_MEMBER_CHAIN =
  /\s*(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\([^()]*\))?)+/y;
const PS_TAINT_CHAIN_MEMBER = /\.[A-Za-z_][A-Za-z0-9_]*/g;
// Un membre qui rend une LONGUEUR : la valeur n'est pas portee.
const PS_TAINT_LENGTH_MEMBER = /\.(?:Length|Count|LongLength)\b/;
// Une methode (ou une statique) qui rend un booleen ou un index.
const PS_TAINT_SAFE_METHOD = /^\.(?:Contains|StartsWith|EndsWith|Equals|IndexOf|LastIndexOf|CompareTo)$/;
const PS_TAINT_SAFE_STATIC = /::(?:IsNullOrEmpty|IsNullOrWhiteSpace)\s*\(\s*$/;
// Un cast vers un nombre ou un booleen.
const PS_TAINT_CAST_BEFORE =
  /\[\s*(?:bool|byte|sbyte|int16|int32|int64|long|uint16|uint32|uint64|single|double|decimal|float|datetime|timespan)\s*\]\s*$/i;
// Une comparaison : le resultat est un booleen (`-match` en est exclu : il
// depose la valeur dans `$Matches`).
const PS_TAINT_TEST_OPS =
  "eq|ne|gt|lt|ge|le|like|notlike|contains|notcontains|in|notin|is|isnot|" +
  "ceq|cne|ieq|ine|igt|ilt|ige|ile|clike|cnotlike|cge|cgt|cle|clt";
const PS_TAINT_TEST_AFTER = new RegExp("\\s*-(?:" + PS_TAINT_TEST_OPS + ")\\b", "iy");
const PS_TAINT_TEST_BEFORE = new RegExp("-(?:" + PS_TAINT_TEST_OPS + ")\\s+[\\w$()\\[\\].{}'\"]*$", "i");
const PS_TAINT_NOT_BEFORE = /(?:^|[\s(])-not\s+$/;
const PS_TAINT_MATCH_AFTER = /\s*-(?:(?:i|c)?notmatch|(?:i|c)?match)\b/iy;
// La lecture nommee qui remplace un emploi suivi dans la copie jugee.
const PS_TAINT_CANONICAL = "$env:GH_TOKEN";
// `++` / `--` : ni une lecture ni une valeur.
const PS_INC_AFTER = /\s*(?:\+\+|--)/y;
// Cmdlets qui rangent une valeur sous un nom que la garde doit suivre.
const PS_STORE_CMDLETS = new Set(["set-variable", "new-variable", "sv", "nv"]);

// L'appel statique : l'index de la parenthese qui le ferme.
function psEnvStaticCall(text, open) {
  let depth = 0;
  let inS = false;
  let inD = false;
  let i = open;
  for (; i < text.length; i += 1) {
    const c = text[i];
    if (inS) {
      if (c === "'") {
        if (text[i + 1] === "'") i += 1;
        else inS = false;
      }
      continue;
    }
    if (inD) {
      if (c === "`") { i += 1; continue; }
      if (c === '"') inD = false;
      continue;
    }
    if (c === "'") { inS = true; continue; }
    if (c === '"') { inD = true; continue; }
    if (c === "(") depth += 1;
    else if (c === ")") {
      depth -= 1;
      if (depth === 0) break;
    }
  }
  return i;
}

// Le premier operande d'un appel statique : litteral, ou dynamique.
function psEnvOperandName(text, open, close) {
  const inner = text.slice(open + 1, close);
  let arg = inner;
  let q = "";
  for (let k = 0; k < inner.length; k += 1) {
    const c = inner[k];
    if (q) {
      if (c === q) q = "";
      continue;
    }
    if (c === "'" || c === '"') { q = c; continue; }
    if (c === ",") { arg = inner.slice(0, k); break; }
  }
  arg = arg.trim();
  const lit = /^'([^']*)'$/.exec(arg) || /^"([^"]*)"$/.exec(arg);
  if (lit === null) return { literal: false, name: "" };
  return { literal: true, name: lit[1] };
}

// Une occurrence de variable PowerShell, avec sa clef de suivi.
function psVarOccurrence(m) {
  const braced = m[3] !== undefined;
  const name = braced ? m[3] : (m[1] === undefined ? "" : m[1]);
  const scope = braced ? (m[4] === undefined ? "" : m[4]) : (m[2] === undefined ? "" : m[2]);
  const isEnv = name.toLowerCase() === "env";
  return {
    at: m.index,
    end: m.index + m[0].length,
    name: name,
    scope: scope,
    isEnv: isEnv,
    literal: !isEnv || /^[A-Za-z_][A-Za-z0-9_]*$/.test(scope),
    key: isEnv ? "env:" + scope.toUpperCase() : "var:" + name.toLowerCase(),
  };
}

// Les occurrences de variables du texte.
function psVarOccurrences(text) {
  const list = [];
  PS_VAR_RE.lastIndex = 0;
  let m;
  while ((m = PS_VAR_RE.exec(text)) !== null) {
    const o = psVarOccurrence(m);
    if (!o.name || PS_VAR_AUTOMATIC.has(o.name.toLowerCase())) continue;
    o.idx = list.length;
    list.push(o);
    if (list.length > PS_TAINT_MAX_OCC) return { list: list, overflow: true };
  }
  return { list: list, overflow: false };
}

// L'etat du texte a chaque occurrence : profondeur des accolades et chaine
// simple (un `$k` entre simples quotes n'est PAS une expansion).
function psScanStates(text, list) {
  const states = new Array(list.length);
  let i = 0;
  let oi = 0;
  let depth = 0;
  let inSingle = false;
  let inDouble = false;
  while (i < text.length && oi < list.length) {
    if (i === list[oi].at) {
      states[oi] = { depth: depth, inSingle: inSingle };
      oi += 1;
      continue;
    }
    const c = text[i];
    if (inSingle) {
      if (c === "'") {
        if (text[i + 1] === "'") i += 1;
        else inSingle = false;
      }
      i += 1;
      continue;
    }
    if (inDouble) {
      if (c === "`") i += 1;
      else if (c === '"') inDouble = false;
      i += 1;
      continue;
    }
    if (c === "'") { inSingle = true; i += 1; continue; }
    if (c === '"') { inDouble = true; i += 1; continue; }
    if (c === "`") { i += 2; continue; }
    if (c === "#") { while (i < text.length && text[i] !== "\n") i += 1; continue; }
    if (c === "{") { depth += 1; i += 1; continue; }
    if (c === "}") { if (depth > 0) depth -= 1; i += 1; continue; }
    i += 1;
  }
  while (oi < list.length) {
    states[oi] = { depth: depth, inSingle: inSingle };
    oi += 1;
  }
  return states;
}

// La fin d'une chaine citee (apres le guillemet ouvrant).
function psSkipQuoted(text, i, q) {
  let j = i + 1;
  while (j < text.length) {
    const c = text[j];
    if (q === '"' && c === "`") { j += 2; continue; }
    if (c === q) {
      if (q === "'" && text[j + 1] === "'") { j += 2; continue; }
      return j + 1;
    }
    j += 1;
  }
  return text.length;
}

// L'instruction continue-t-elle sur la ligne suivante ?
function psContinuesLine(tail) {
  if (/[`|,=+&([{@:]$/.test(tail)) return true;
  if (/-$/.test(tail)) return true;
  if (/-[A-Za-z]+$/.test(tail)) return true;   // operateur de mot (-and, -eq…)
  return false;
}

// Fin de la region de valeur d'une affectation : l'instruction s'acheve au
// `;`, a la fin de ligne (hors continuation) ou a la fermeture d'un bloc.
// -1 : la borne est atteinte sans fin (fail-closed).
function psValueRegionEnd(text, from) {
  const limit = Math.min(text.length, from + PS_TAINT_MAX_REGION);
  let depth = 0;
  let tail = "";
  let i = from;
  while (i < limit) {
    const c = text[i];
    if (c === "'") { i = psSkipQuoted(text, i, "'"); tail = "'"; continue; }
    if (c === '"') { i = psSkipQuoted(text, i, '"'); tail = '"'; continue; }
    if (c === "`") { i += text[i + 1] === "\r" && text[i + 2] === "\n" ? 3 : 2; tail = "`"; continue; }
    if (c === "#") { while (i < limit && text[i] !== "\n") i += 1; continue; }
    if (c === "(" || c === "[" || c === "{") { depth += 1; tail = c; i += 1; continue; }
    if (c === ")" || c === "]" || c === "}") {
      if (depth === 0) return i;
      depth -= 1;
      tail = c;
      i += 1;
      continue;
    }
    if (depth === 0 && c === ";") return i;
    if (c === "\n" || c === "\r") {
      if (depth > 0) { i += 1; continue; }
      if (psContinuesLine(tail)) { i += 1; continue; }
      return i;
    }
    if (!/\s/.test(c)) tail = (tail + c).slice(-24);
    i += 1;
  }
  return limit < text.length ? -1 : limit;
}

// Les ecritures : une variable, un `Set-Variable`, un
// `[Environment]::SetEnvironmentVariable`. Chacune porte la CLE de la variable
// suivie et la region de sa valeur.
function psCollectWrites(text, list, states, items) {
  const writes = [];
  for (const o of list) {
    PS_WRITE_AFTER.lastIndex = o.end;
    const m = PS_WRITE_AFTER.exec(text);
    if (m !== null) {
      const valueFrom = o.end + m[0].length;
      writes.push({
        at: o.at,
        key: o.key,
        op: m[1].trim(),
        valueFrom: valueFrom,
        valueTo: psValueRegionEnd(text, valueFrom),
        depth: states[o.idx].depth,
      });
      o.isWrite = true;
      continue;
    }
    PS_INC_AFTER.lastIndex = o.end;
    if (PS_INC_AFTER.test(text)) o.isWrite = true;   // `++` : ni lecture ni valeur
  }
  // `Set-Variable -Name k -Value <v>` (et `New-Variable`) : le nom est donne,
  // la valeur est l'argument qui suit -Value (ou le deuxieme positionnel).
  for (let i = 0; i < items.length; i += 1) {
    const it = items[i];
    if (!it.cmdPos) continue;
    const base = String(it.value || "").toLowerCase().replace(/^.*[\\/]/, "");
    if (!PS_STORE_CMDLETS.has(base)) continue;
    let name = null;
    let value = null;
    const positionals = [];
    for (let j = i + 1; j < items.length; j += 1) {
      const a = items[j];
      if (a.cmdPos) break;
      const av = String(a.value || "");
      const al = av.toLowerCase();
      if (/^-name(:|$)/.test(al)) { name = items[j + 1] ? String(items[j + 1].value) : null; j += 1; continue; }
      if (/^-value(:|$)/.test(al)) { value = items[j + 1] || null; break; }
      if (av.charAt(0) === "-") continue;
      positionals.push(a);
    }
    if (name === null && positionals.length) name = String(positionals[0].value);
    if (value === null && positionals.length > 1) value = positionals[1];
    if (name === null || value === null) continue;
    const nm = /^['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?$/.exec(name);
    if (nm === null) continue;
    writes.push({
      at: it.start,
      key: "var:" + nm[1].toLowerCase(),
      op: "=",
      valueFrom: value.start,
      valueTo: value.end,
      depth: 0,
    });
  }
  // `[Environment]::SetEnvironmentVariable('<NOM>', <valeur>)` : la copie vit
  // dans l'environnement de l'utilisateur -- elle est suivie sous le nom donne.
  const setEnv = /\[Environment\]::SetEnvironmentVariable\s*\(/gi;
  let sm;
  while ((sm = setEnv.exec(text)) !== null) {
    const open = sm.index + sm[0].length - 1;
    const close = psEnvStaticCall(text, open);
    const args = psCallArguments(text, open, close);
    if (args.length < 2) continue;
    const raw = text.slice(args[0][0], args[0][1]).trim();
    const nm = /^['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?$/.exec(raw);
    if (nm === null) continue;
    writes.push({
      at: sm.index,
      key: "env:" + nm[1].toUpperCase(),
      op: "=",
      valueFrom: args[1][0],
      valueTo: args[1][1],
      depth: 0,
    });
  }
  writes.sort((a, b) => a.at - b.at);
  return writes;
}

// Les arguments d'un appel, bornes comprises (chaines et parentheses respectees).
function psCallArguments(text, open, close) {
  const args = [];
  let depth = 0;
  let start = open + 1;
  let i = open + 1;
  while (i < close) {
    const c = text[i];
    if (c === "'" || c === '"') { i = psSkipQuoted(text, i, c); continue; }
    if (c === "(" || c === "[" || c === "{") depth += 1;
    else if (c === ")" || c === "]" || c === "}") depth -= 1;
    else if (c === "," && depth === 0) {
      args.push([start, i]);
      start = i + 1;
    }
    i += 1;
  }
  if (start < close) args.push([start, close]);
  return args;
}

// L'emploi d'une variable PORTE-T-IL la valeur ? Une longueur, un nombre, un
// booleen, une comparaison : non. Une copie, une concatenation, une
// decoupe, une transformation : oui.
function psTaintCarries(text, o) {
  PS_TAINT_MEMBER_CHAIN.lastIndex = o.end;
  const chain = PS_TAINT_MEMBER_CHAIN.exec(text);
  const chainText = chain === null ? "" : chain[0];
  const chainLen = chainText.length;
  // une longueur dans la chaine d'appels (`.Length`, `.Trim().Length`)
  if (chainLen > 0 && PS_TAINT_LENGTH_MEMBER.test(chainText)) return false;
  // une methode qui rend un booleen ou un index (`.Contains('x')`)
  if (chainLen > 0) {
    PS_TAINT_CHAIN_MEMBER.lastIndex = 0;
    const members = chainText.match(PS_TAINT_CHAIN_MEMBER);
    if (members !== null && members.length > 0) {
      if (PS_TAINT_SAFE_METHOD.test(members[members.length - 1])) return false;
    }
  }
  const before = text.slice(Math.max(0, o.at - 200), o.at);
  // un cast vers un nombre ou un booleen (`[int]$k`, `[bool]$k`)
  if (PS_TAINT_CAST_BEFORE.test(before)) return false;
  // une statique qui rend un booleen (`[string]::IsNullOrEmpty($k)`)
  if (PS_TAINT_SAFE_STATIC.test(before)) return false;
  // une comparaison : le resultat est un booleen
  if (PS_TAINT_NOT_BEFORE.test(before)) return false;
  if (PS_TAINT_TEST_BEFORE.test(before)) return false;
  PS_TAINT_TEST_AFTER.lastIndex = o.end + chainLen;
  if (PS_TAINT_TEST_AFTER.test(text)) return false;
  return true;
}

// L'emploi est-il AFFICHE ? La regle d'affichage du garde tranche, sur une
// copie du texte ou l'emploi vaut une lecture nommee : la valeur rangee est
// refusee exactement comme le serait sa lecture directe a la meme place.
function psTaintDisplayed(text, o) {
  const rewritten = text.slice(0, o.at) + PS_TAINT_CANONICAL + text.slice(o.end);
  return psEnvIsDisplayed(rewritten, o.at, psWordItems(rewritten));
}

// Premiere occurrence dont la position est >= at (les occurrences sont triees).
function psOccurrenceFrom(list, at) {
  let lo = 0;
  let hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid].at < at) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

// La region de valeur porte-t-elle une SOURCE (une lecture nommee, une lecture
// dynamique, ou l'emploi d'une variable deja suivie) ?
function psRegionSource(text, w, list, tainted, sources) {
  if (w.valueTo < 0) return "process";   // region non terminee dans la borne
  const from = w.valueFrom;
  const to = w.valueTo;
  if (from >= to) return null;
  for (const s of sources) {
    if (s.at < from) continue;
    if (s.at >= to) break;
    // une lecture dont on ne garde qu'une longueur ne porte pas la valeur
    if (s.end !== undefined && s.end >= 0 && !psTaintCarries(text, { at: s.at, end: s.end })) continue;
    return s.kind;
  }
  for (let i = psOccurrenceFrom(list, from); i < list.length; i += 1) {
    const o = list[i];
    if (o.at >= to) break;
    if (o.isWrite || o.inSingle) continue;
    if (o.isEnv && o.literal && envLooksSecretName(o.scope)) continue;  // deja une source
    const kind = tainted.get(o.key);
    if (!kind) continue;
    if (!psTaintCarries(text, o)) continue;
    return kind;
  }
  return null;
}

// La SORTIE d'une requete web ne porte pas les en-tetes qu'on lui donne
// (revue ai-01 du 31/12, #5912 : faux refus 1). `$tok = $env:GH_TOKEN;
// $r = Invoke-WebRequest … -Headers @{ Authorization = "Bearer $tok" }` : la
// cmdlet recoit le jeton comme ARGUMENT, `$r` recoit la REPONSE. Etroit, par
// construction : (1) la valeur de l'affectation est l'appel NU d'une cmdlet de
// requete -- ni pipeline, ni expression ; (2) AUCUN mot a risque dans l'appel
// (un puits, un transporteur, un interprete ou un shell, `-PassThru`, un
// autre `Invoke-*`) : l'expression imbriquee qui afficherait la valeur reste
// refusee ; (3) la commande n'est pas definie dans le texte (une fonction, un
// alias), et le texte ne nomme rien de ce qui rend la REQUETE a partir de la
// reponse (`psOutputRevealsRequest`) ; (4) CHAQUE valeur suivie de l'appel est
// un argument de `-Headers`
// -- dans l'URL (`-Uri "…?t=$tok"`) ou le corps, elle reste suivie : la
// reponse rend l'URL demandee.
const PS_OUTPUT_REQUEST_CMDS = new Set(["invoke-webrequest", "invoke-restmethod", "iwr", "irm"]);
const PS_OUTPUT_MAX_JUDGE = 32;
const PS_OUTPUT_WORD_RE = /[A-Za-z_][A-Za-z0-9_-]*/g;
const PS_OUTPUT_RISK_PREFIX =
  /^(?:write|out|format|convertto|export|select|foreach|where|measure|print|puts|powershell|wscript|cscript|mshta|rundll32|regsvr32|invoke-)/;
const PS_OUTPUT_RISK_EXACT = new Set([
  "sh", "bash", "zsh", "wsl", "cmd", "iex", "cat", "echo", "tee", "sort", "group",
  "node", "python", "python3", "pythonw", "py", "perl", "ruby", "php", "pwsh",
  ]);
const PS_OUTPUT_PASSTHRU_RE = /^pa(?:s(?:s(?:t(?:h(?:r(?:u?)?)?)?)?)?)?$/;
function psOutputRiskWord(word) {
  const w = word.toLowerCase();
  return PS_OUTPUT_RISK_PREFIX.test(w) || PS_OUTPUT_RISK_EXACT.has(w) || PS_OUTPUT_PASSTHRU_RE.test(w);
}

// La commande est-elle definie dans le texte (une fonction, un filtre, un alias) ?
function psDefinesCommand(text, name) {
  return new RegExp(
    "(?:^|[\\s;|({}])(?:(?:function|filter|workflow|configuration)\\s+" + name +
    "(?![A-Za-z0-9_-])|(?:set-alias|new-alias|sal|nal)\\s+(?:-name\\s+)?" + name +
    "(?![A-Za-z0-9_-]))", "i").test(text);
}

// La reponse de PowerShell 7 PORTE la requete, en-tetes compris (mesure sous
// 7.6.11, jeton synthetique, 31/12) : `$r` seul et `$r | Format-List *` ne les
// rendent pas, mais `$r.BaseResponse`, sa `.RequestMessage`, le `TargetObject`
// d'une erreur, un serialiseur profond de `$r` et `$DebugPreference` les
// ecrivent. Et `Set-Item function:iwr` / `New-Item alias:iwr` redefinissent la
// commande. Le texte qui nomme l'un d'eux garde le suivi de valeur.
const PS_OUTPUT_REVEALS_RE =
  /\b(?:baseresponse|requestmessage|targetobject|debugpreference)\b|(?:^|\s)-de(?:b(?:ug?)?)?\b|\b(?:function|alias):/i;
const PS_OUTPUT_SERIALIZER_RE = /\b(?:convertto-(?:json|xml|clixml)|export-clixml|format-custom|fc)\b/i;
function psOutputRevealsRequest(text, w, list, state) {
  if (PS_OUTPUT_REVEALS_RE.test(text)) return true;
  for (const o of list) {
    if (o.key !== w.key || o.isWrite || o.inSingle) continue;
    if (text[o.end] === "." || text[o.end] === "[") continue;   // un membre : `$r.Content`
    state.out += 1;
    if (state.out > PS_OUTPUT_MAX_JUDGE) return true;           // fail-closed au-dela
    const end = psValueRegionEnd(text, o.end);
    if (end < 0) return true;
    const from = Math.max(text.lastIndexOf(";", o.at), text.lastIndexOf("\n", o.at)) + 1;
    if (PS_OUTPUT_SERIALIZER_RE.test(text.slice(from, end))) return true;
  }
  return false;
}

// Le parametre qui precede une position dans un appel -- le dernier `-Nom` lu
// a la profondeur 0, chaines sautees -- est-il `-Headers` ?
function psParamIsHeaders(text, from, at) {
  let depth = 0;
  let param = "";
  let i = from;
  while (i < at) {
    const c = text[i];
    if (c === "'" || c === '"') {
      const e = psSkipQuoted(text, i, c);
      if (e > at) break;
      i = e;
      continue;
    }
    if (c === "`") { i += 2; continue; }
    if (c === "{" || c === "(" || c === "[") { depth += 1; i += 1; continue; }
    if (c === "}" || c === ")" || c === "]") { if (depth > 0) depth -= 1; i += 1; continue; }
    if (depth === 0 && c === "-" && /[A-Za-z]/.test(text[i + 1] || "") &&
        (i === from || /[\s(]/.test(text[i - 1]))) {
      let j = i + 1;
      while (j < at && /[A-Za-z]/.test(text[j])) j += 1;
      param = text.slice(i + 1, j);
      i = j;
      continue;
    }
    i += 1;
  }
  return /^h(?:e(?:a(?:d(?:e(?:r(?:s)?)?)?)?)?)?$/i.test(param);
}

// L'affectation dont la region porte une source est-elle une requete web dont
// les valeurs suivies ne sont que des en-tetes ? Alors la variable ne porte pas
// la valeur.
function psOutputIsHeadersOnly(text, w, list, tainted, sources, state) {
  if (w.op !== "=" || w.valueTo < 0) return false;
  const from = w.valueFrom;
  const to = w.valueTo;
  let i = from;
  while (i < to && (text[i] === " " || text[i] === "\t")) i += 1;
  const nm = /^[A-Za-z][A-Za-z-]*/.exec(text.slice(i, Math.min(to, i + 24)));
  if (nm === null || !PS_OUTPUT_REQUEST_CMDS.has(nm[0].toLowerCase())) return false;
  state.out += 1;
  if (state.out > PS_OUTPUT_MAX_JUDGE) return false;   // fail-closed au-dela
  const region = text.slice(i + nm[0].length, to);
  if (region.indexOf("|") !== -1) return false;
  PS_OUTPUT_WORD_RE.lastIndex = 0;
  let wm;
  while ((wm = PS_OUTPUT_WORD_RE.exec(region)) !== null) {
    if (psOutputRiskWord(wm[0])) return false;
  }
  if (psDefinesCommand(text, nm[0])) return false;
  if (psOutputRevealsRequest(text, w, list, state)) return false;
  let seen = false;
  for (const s of sources) {
    if (s.at < i) continue;
    if (s.at >= to) break;
    if (s.end !== undefined && s.end >= 0 && !psTaintCarries(text, { at: s.at, end: s.end })) continue;
    seen = true;
    if (!psParamIsHeaders(text, i, s.at)) return false;
  }
  for (let k = psOccurrenceFrom(list, i); k < list.length; k += 1) {
    const o = list[k];
    if (o.at >= to) break;
    if (o.isWrite || o.inSingle) continue;
    if (o.isEnv && o.literal && envLooksSecretName(o.scope)) continue;  // deja une source
    if (!tainted.get(o.key)) continue;
    if (!psTaintCarries(text, o)) continue;
    seen = true;
    if (!psParamIsHeaders(text, i, o.at)) return false;
  }
  return seen;
}

// Le texte affiche-t-il une variable qui a recu une lecture ?
function psTaintedDisplay(text, items, sources, matchOps) {
  const occ = psVarOccurrences(text);
  if (occ.overflow) return { hit: envHit("env-process"), doubtful: false };
  const list = occ.list;
  if (!list.length) return { hit: null, doubtful: false };
  const states = psScanStates(text, list);
  for (const o of list) o.inSingle = states[o.idx].inSingle;
  if (!sources.length) return { hit: null, doubtful: false };
  sources.sort((a, b) => a.at - b.at);
  const writes = psCollectWrites(text, list, states, items);
  const tainted = new Map();
  const everTainted = new Set();
  const everCleanTop = new Set();
  const everKind = new Map();
  const pending = [];       // emplois rencontres avant toute ecriture de la clee
  const state = { judged: 0, out: 0, matchOps: matchOps || new Map() };
  let wi = 0;
  for (const o of list) {
    while (wi < writes.length && writes[wi].at < o.at) {
      const w = writes[wi];
      wi += 1;
      const src = psRegionSource(text, w, list, tainted, sources);
      if (src && !psOutputIsHeadersOnly(text, w, list, tainted, sources, state)) {
        tainted.set(w.key, src);
        everTainted.add(w.key);
        everKind.set(w.key, src);
      } else if (w.depth === 0 && w.op === "=") {
        // Une reaffectation PROPRE, au niveau d'une instruction, derobe la
        // valeur (dans un bloc, elle peut ne pas s'executer).
        tainted.delete(w.key);
        everCleanTop.add(w.key);
      }
    }
    if (o.isWrite || o.inSingle) continue;
    if (o.isEnv && o.literal && envLooksSecretName(o.scope)) continue;  // la boucle 2 l'a juge
    const kind = o.key === "var:matches" ? psMatchesKind(text, o.at, state) : tainted.get(o.key);
    if (kind === undefined) { pending.push(o); continue; }
    const r = psTaintJudge(text, o, kind, state);
    if (r) return r;
  }
  for (const o of pending) {
    if (!everTainted.has(o.key) || everCleanTop.has(o.key)) continue;
    const r = psTaintJudge(text, o, everKind.get(o.key), state);
    if (r) return r;
  }
  return { hit: null, doubtful: false };
}

// Une lecture suivie de `-match` (parentheses fermantes et `.Trim()` compris) :
// l'offset de l'operateur est note avec la famille de la lecture.
const PS_MATCH_TAIL_RE = /(?:\s*\)|\s*\.\s*[A-Za-z_][A-Za-z0-9_]*\([^()]*\))*/y;
function psNoteMatch(text, from, kind, ops) {
  PS_MATCH_TAIL_RE.lastIndex = from;
  const t = PS_MATCH_TAIL_RE.exec(text);
  PS_TAINT_MATCH_AFTER.lastIndex = from + (t === null ? 0 : t[0].length);
  const m = PS_TAINT_MATCH_AFTER.exec(text);
  if (m !== null) ops.set(m.index + m[0].length, kind);
}

// `$Matches` a `at` porte-t-il une valeur suivie ? Le DERNIER `-match` qui
// precede l'a rempli : une comparaison posterieure sur autre chose l'en vide.
const PS_MATCH_OPERATOR_RE = /-[ic]?(?:not)?match\b/gi;
function psMatchesKind(text, at, state) {
  if (!state.matchOps.size) return undefined;
  if (state.matchEnds === undefined) {
    state.matchEnds = [];
    PS_MATCH_OPERATOR_RE.lastIndex = 0;
    let m;
    while ((m = PS_MATCH_OPERATOR_RE.exec(text)) !== null) state.matchEnds.push(m.index + m[0].length);
  }
  let lo = 0;
  let hi = state.matchEnds.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (state.matchEnds[mid] <= at) lo = mid + 1;
    else hi = mid;
  }
  return lo === 0 ? undefined : state.matchOps.get(state.matchEnds[lo - 1]);
}

// Un emploi d'une variable suivie : la valeur y est-elle affichee ?
function psTaintJudge(text, o, kind, state) {
  // `-match` depose la valeur dans `$Matches` : elle y est suivie aussi.
  psNoteMatch(text, o.end, kind, state.matchOps);
  if (!psTaintCarries(text, o)) return null;
  if (state.judged >= PS_TAINT_MAX_JUDGE) return { hit: envHit("env-process"), doubtful: false };
  state.judged += 1;
  if (!psTaintDisplayed(text, o)) return null;
  return { hit: envHit(kind === "named" ? "env-named" : kind === "registry" ? "env-registry" : "env-process"), doubtful: false };
}

// Arguments de `reg query` (apres le verbe). Rend un hit ou null.
function regQueryHit(args) {
  if (args.length === 0) return null;
  const key = args[0];
  if (!key || key.charAt(0) === "/" || key.charAt(0) === "-") return null;
  const exact = envRegistryTarget(key);
  const ancestor = !exact && envRegistryAncestor(key);
  if (!exact && !ancestor) return null;
  if (ancestor && !exact) {
    // /s parcourt les sous-cles (la cle d'environnement en est une) ; /f cherche.
    for (let i = 1; i < args.length; i += 1) {
      const al = String(args[i]).toLowerCase();
      if (al === "/s" || al === "-s" || al === "/f" || al === "-f") return envHit("env-registry");
    }
    return null;
  }
  let named = null;
  let defaultVal = false;
  for (let i = 1; i < args.length; i += 1) {
    const al = String(args[i]).toLowerCase();
    if (al === "/s" || al === "-s" || al === "/f" || al === "-f") return envHit("env-registry");
    if (al === "/ve" || al === "-ve") { defaultVal = true; continue; }
    if (al === "/v" || al === "-v") {
      named = i + 1 < args.length ? String(args[i + 1]) : "";
      i += 1;
    }
  }
  if (defaultVal) return null;
  if (named === null || named === "") return envHit("env-registry");
  if (/[*?[]/.test(named)) return envHit("env-registry");
  if (envLooksSecretName(named)) return envHit("env-named");
  return null;
}

// `reg query <cle> ...` : Bash via bashWords/dockerStages, PowerShell via
// psWordItems (chemin Windows a antislash litteral).
function scanRegQuery(text, tool) {
  let doubtful = false;
  if (tool === "Bash") {
    if (!/\breg(?:\.exe)?\b/i.test(text)) return { hit: null, doubtful: false };
    const words = bashWords(text, null);
    const stages = dockerStages(text, words);
    for (let s = 0; s < stages.length; s += 1) {
      const items = stages[s].words;
      for (let t = 0; t < items.length; t += 1) {
        if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(items[t].w.value)) continue;
        if (dockerBaseName(items[t].w.value) !== "reg") continue;
        const pos = bashCommandWord(words, items[t].idx);
        if (pos === "doubt") { doubtful = true; continue; }
        if (!pos) continue;
        if (t + 1 >= items.length || String(items[t + 1].w.value).toLowerCase() !== "query") continue;
        const args = [];
        for (let k = t + 2; k < items.length; k += 1) args.push(items[k].w.value);
        const hit = regQueryHit(args);
        if (hit) return { hit: hit, doubtful: false };
      }
    }
    return { hit: null, doubtful: doubtful };
  }
  if (!/\breg(?:\.exe)?\b/i.test(text)) return { hit: null, doubtful: false };
  const items = psWordItems(text);
  for (let t = 0; t < items.length; t += 1) {
    if (dockerBaseName(items[t].value) !== "reg") continue;
    if (!items[t].cmdPos) continue;
    if (t + 1 >= items.length || items[t + 1].value.toLowerCase() !== "query") continue;
    const args = [];
    for (let k = t + 2; k < items.length && !items[k].cmdPos; k += 1) args.push(items[k].value);
    const hit = regQueryHit(args);
    if (hit) return { hit: hit, doubtful: false };
  }
  return { hit: null, doubtful: doubtful };
}

// ===== #5912, revue ai-01 du 31/12 : Bash ====================================
// Programmes qui METTENT la valeur sur la sortie (un puits) : une valeur
// d'environnement qui leur arrive en argument est affichee.
const BASH_DISPLAY_SINKS = new Set([
  "echo", "printf", "cat", "tee", "head", "tail", "more", "less", "od", "xxd",
  "strings", "base64", "base32", "python", "python3", "node", "ruby", "perl", "php",
]);
// Builtins qui rangent une affectation hors position de commande.
const BASH_DECLARE_BUILTINS = new Set(["export", "declare", "local", "readonly", "typeset"]);
// Mots de structure : l'affectation qui les suit ouvre une commande
// (`do GH_TOKEN="$T" gh …`, `then K=$(…)`).
const BASH_STRUCTURE_WORDS = new Set(["then", "do", "else", "elif", "if", "while", "until", "!"]);

// Le mot k est-il une AFFECTATION (`X=…`, `export X=…`) ? Un mot CITE ne
// l'est jamais : `"x=$(printenv X)"` est un argument (`echo "x=$(…)"` affiche).
// Parcours borne (au-dela : pas une affectation -- fail-closed).
function bashIsAssignmentWord(words, k) {
  const w = words[k];
  if (!w || w.quoted || !/^[A-Za-z_][A-Za-z0-9_]*=/.test(w.value)) return false;
  if (w.cmdPos) return true;
  const floor = Math.max(0, k - BASH_LOOKBACK_MAX);
  for (let i = k - 1; i >= floor; i -= 1) {
    if (words[i].cmdPos) {
      return BASH_STRUCTURE_WORDS.has(words[i].value) || BASH_DECLARE_BUILTINS.has(dockerBaseName(words[i].value)) ||
        /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i].value);
    }
    if (words[i].value.charAt(0) === "-" || BASH_STRUCTURE_WORDS.has(words[i].value)) continue;
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i].value)) continue;
    return false;
  }
  return false;
}

// Portee maximale d'une recherche vers la gauche (mots).
const BASH_LOOKBACK_MAX = 64;

// L'etage ecrit-il sa sortie dans un FICHIER (`> f`, `>> f`, `&> f`) ?
// `2>` (stderr seul) et `>&1` / `2>&1` (duplication de flux) ne comptent pas.
function envStageHasFileRedirect(text, words, st) {
  if (!st.words.length) return false;
  const first = st.words[0].w;
  const last = st.words[st.words.length - 1];
  const to = last.idx + 1 < words.length ? words[last.idx + 1].start : text.length;
  const span = text.slice(first.start, to);
  const re = /&>>?|\d*>>?/g;
  let m;
  while ((m = re.exec(span)) !== null) {
    if (span[m.index + m[0].length] === "&") continue;
    const fd = /^\d+/.exec(m[0]);
    if (fd === null || fd[0] === "1") return true;
  }
  return false;
}

// La sortie standard de l'etage part-elle dans le VIDE (`> /dev/null`,
// `&>/dev/null`, `2>&1 >/dev/null`) ? Meme doctrine que la famille docker
// (`dockerStageDiscardsOutput`) : seul le vide n'est pas un affichage ; un
// vrai fichier en est un -- la valeur y est ecrite, `cat fichier` la rend --
// comme `| Out-File` cote PowerShell.
function envStageStdoutDiscarded(text, words, stages, s) {
  const st = stages[s];
  if (!st.words.length) return false;
  return dockerStageDiscardsOutput(
    text,
    words,
    stages,
    s,
    st.words[0].w.start,
    dockerStageRawEnd(text, words, stages, s),
    true
  );
}

// La commande simple continue-t-elle apres une substitution de commande ?
// `env X=$(…) cmd` : l'etage s'arrete a la parenthese de la substitution, pas
// a la fin de la commande -- le mot qui suit la fermante est la commande que
// `env` execute, et env ne vide donc rien (revue ai-01 du 31/12). Une
// affectation (`Y=$(…)`) ou une option ne sont pas une commande : on les
// saute. Un operateur (`|`, `;`, `&`, redirection) clot la commande simple :
// env vide. Substitution non terminee : fail-closed (env vide).
function envCommandFollowsSubstitution(text, st) {
  const items = st.words;
  if (!items.length) return false;
  let pos = items[items.length - 1].w.end;
  for (let guard = 0; guard < 64; guard += 1) {
    let i = pos;
    // Un saut de ligne FINIT la commande : `env FOO=$(date)` suivi d'une autre
    // ligne est un vidage, pas `env … cmd` (31/12 : `env` seul en corps de
    // here-document lu par un shell passait par cette marche).
    while (i < text.length && (text[i] === " " || text[i] === "\t")) i += 1;
    if (i >= text.length) return false;
    if (text[i] === "\n" || text[i] === "\r") return false;
    const c = text[i];
    if (c === "(" && i > 0 && text[i - 1] === "$") {
      const close = bashCloseParen(text, i);
      if (close < 0) return false; // substitution non terminee : fail-closed
      pos = close + 1;
      continue;
    }
    if (c === "|" || c === ";" || c === "&" || c === "<" || c === ">" || c === "(" || c === ")") return false;
    let j = i;
    while (j < text.length && !/[\s(){};|"'`,=<>!+*&#%@^~?]/.test(text[j])) j += 1;
    const word = text.slice(i, j);
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(word)) { pos = j; continue; } // une affectation
    if (word.charAt(0) === "-") { pos = j; continue; } // une option
    return true; // un mot ordinaire : la commande suit
  }
  return false;
}

// La sortie de l'etage s part-elle dans un programme qui CONSOMME la valeur ?
// Une empreinte, un compte (`wc`, `grep -c`, `grep -q`) ou une ouverture de
// session (`gh auth login --with-token`, `docker login --password-stdin`)
// ne la rendent pas. Entre les deux, des filtres d'une liste fermee ; tout autre
// programme (`tee`, `xargs`, `cat`, un script) la laisse sortir : refus.
const BASH_DIGEST_PROGRAMS = new Set([
  "md5sum", "sha1sum", "sha224sum", "sha256sum", "sha384sum", "sha512sum", "shasum", "b2sum", "cksum", "wc",
]);
const BASH_PIPE_FILTERS = new Set(["tr", "cut", "head", "tail"]);
// La sortie d'une lecture de credential git est une suite de lignes
// `cle=valeur`. Un `grep` dont TOUS les motifs sont ancres sur une cle sans
// secret (`^username`, `^(protocol|host)=`) n'en laisse passer que ces lignes ;
// un `grep -v` dont un motif retire la ligne `password` ne laisse pas le secret.
// Tout le reste peut la montrer : un second motif (`-e password`,
// `^username\|^password`), le contexte (`-A1`, `-C2`, `-5`), `-z` (toute
// l'entree est UNE ligne), un motif lu dans un fichier (`-f`), une option que
// cette liste ne connait pas.
const CRED_PLAIN_KEY = "(?:username|protocol|host|path)";
const CRED_PLAIN_ALT = "\\^(?:" + CRED_PLAIN_KEY + "|\\(" + CRED_PLAIN_KEY + "=?(?:\\|" + CRED_PLAIN_KEY + "=?)*\\))=?(?:\\.[*+])?\\$?";
const CRED_PLAIN_RE = new RegExp("^" + CRED_PLAIN_ALT + "(?:\\|" + CRED_PLAIN_ALT + ")*$");
const CRED_GREP_LONG = new Set([
  "--invert-match", "--ignore-case", "--extended-regexp", "--basic-regexp", "--perl-regexp", "--line-number",
  "--only-matching", "--text", "--no-filename", "--with-filename", "--no-messages", "--line-buffered", "--color", "--colour",
]);
function credentialGrepKeepsNoSecret(text, words, st) {
  const items = st.words.filter((it) => !envIsRedirectWord(text, words, it));
  const args = items.slice(1).map((it) => wordCore(String(it.w.value)));
  const prog = dockerBaseName(String(st.words[0].w.value));
  if (prog !== "grep" && prog !== "egrep") return false; // `rg -E` est un encodage, `fgrep` ne lit pas `^`
  let extended = prog === "egrep";
  let inverted = false;
  let narrowed = false;
  const patterns = [];
  const free = [];
  for (let i = 0; i < args.length; i += 1) {
    const a = args[i];
    if (a === "--") { free.push(...args.slice(i + 1)); break; }
    if (a.slice(0, 2) === "--") {
      if (a.slice(0, 9) === "--regexp=") { patterns.push(a.slice(9)); continue; }
      const name = a.split("=")[0];
      if (!CRED_GREP_LONG.has(name)) return false;
      if (name === "--invert-match") inverted = true;
      if (name === "--extended-regexp" || name === "--perl-regexp") extended = true;
      continue;
    }
    if (a.charAt(0) !== "-" || a.length === 1) { free.push(a); continue; }
    for (let k = 1; k < a.length; k += 1) {
      const c = a.charAt(k);
      if (c === "e") { // le motif : la suite du mot, ou le mot suivant
        if (k + 1 < a.length) patterns.push(a.slice(k + 1));
        else if (i + 1 < args.length) patterns.push(args[i += 1]);
        else return false;
        break;
      }
      if (c === "m") { // le nombre de lignes : la suite du mot, ou le mot suivant
        if (!/^\d+$/.test(k + 1 < a.length ? a.slice(k + 1) : String(args[i += 1]))) return false;
        break;
      }
      if (c === "v") inverted = true;
      else if (c === "E" || c === "P") extended = true;
      else if (c === "w" || c === "x") narrowed = true;
      else if (!/[Ginohas]/.test(c)) return false;
    }
  }
  if (!patterns.length) {
    if (!free.length) return false;
    patterns.push(free.shift());
  }
  if (free.length) return false; // un fichier : ce n'est plus l'entree du tuyau
  // Une seule ecriture des operateurs : `(`, `|`, `)`. Les memes caracteres
  // pris LITTERALEMENT (`^(password=)` sans -E) ne sont pas juges : refus.
  const shapes = patterns.map((p) => {
    if (extended) return /\\[(|)]/.test(p) ? null : p;
    return /(^|[^\\])[(|)]/.test(p) ? null : p.replace(/\\([(|)])/g, "$1");
  });
  if (shapes.indexOf(null) !== -1) return false;
  if (!inverted) return shapes.every((p) => CRED_PLAIN_RE.test(p));
  if (narrowed) return false; // `-x password` ne retire pas `password=…`
  return shapes.some((p) => {
    const group = /^\^?\(([^()]*)\)=?$/.exec(p);
    return (group ? group[1] : p).split("|").some((alt) => /^\^?password=?$/.test(alt));
  });
}
// Role d'un etage qui recoit la valeur par un tuyau : `consume` (empreinte,
// compte, ouverture de session -- la valeur ne ressort pas), `filter` (liste
// fermee -- la valeur ressort, le programme suivant decide) ou `leak` (tout
// autre programme, ou un filtre qui ecrit aussi dans un fichier). `kv` : la
// valeur arrive en lignes `cle=valeur` (lecture d'un credential git) ; un jeton
// nu (`gh auth token`) n'a pas de cle, et un `grep` le montre.
function bashPipeStageUse(text, words, st, kv) {
  const args = st.words.map((it) => String(it.w.value));
  const prog = dockerBaseName(args[0]);
  if (BASH_DIGEST_PROGRAMS.has(prog)) return "consume";
  if (prog === "openssl") return args[1] === "dgst" ? "consume" : "leak";
  if (prog === "gh") {
    return (args[1] === "auth" && args[2] === "login") || (args[1] === "secret" && args[2] === "set") ? "consume" : "leak";
  }
  if (prog === "docker" || prog === "podman") {
    return args[1] === "login" && args.indexOf("--password-stdin") !== -1 ? "consume" : "leak";
  }
  if (ENV_GREP_PROGRAMS.has(prog)) {
    if (args.some((a) => /^(?:-[A-Za-z]*[cq][A-Za-z]*|--count|--quiet|--silent)$/.test(a))) return "consume";
    if (kv && credentialGrepKeepsNoSecret(text, words, st)) return "consume";
    return "leak";
  }
  if (!BASH_PIPE_FILTERS.has(prog) || envStageHasFileRedirect(text, words, st)) return "leak";
  return "filter";
}
// Les lignes `cle=valeur` arrivent-elles entieres a l'etage suivant ? `head` et
// `tail` en retirent ; `tr` et `cut` les recoupent (`| tr '\n' ' ' | grep
// ^username` rend tout sur une ligne).
function bashStageKeepsLines(st) {
  const prog = dockerBaseName(String(st.words[0].w.value));
  return prog === "head" || prog === "tail";
}
function bashPipeKeepsValue(text, words, stages, s, kv) {
  if (s < 0 || envStageHasFileRedirect(text, words, stages[s])) return false;
  for (let k = s + 1; k < stages.length; k += 1) {
    const st = stages[k];
    if (!st.words.length) return false;
    const at = st.words[0].idx;
    if (at === 0) return false;
    const gap = text.slice(words[at - 1].end, words[at].start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "");
    if (gap !== "|" && gap !== "|&") return false;
    const use = bashPipeStageUse(text, words, st, kv);
    if (use !== "filter") return use === "consume";
    kv = kv && bashStageKeepsLines(st);
  }
  return false;
}

// #6035 : la sortie standard de l'etage s (lecture `gh auth token`) sort-elle
// ailleurs que dans son tuyau ou dans le vide ? Trois sorties : un fichier
// (`> fic`, `>> fic`), une duplication vers un autre flux (`1>&2`, `>&2`) et
// la sortie d'erreur (`> /dev/stderr`). `2>&1`, `2>/dev/null` et `> /dev/null`
// ne la sortent pas. Lu sur le texte de l'etage, mots masques sauf un chiffre
// seul (celui de `2>`) : un `1>&2` cite est une chaine. `limit` borne l'etage
// (la fermante d'une capture : `X=$(gh auth token) > fic` ecrit un fichier vide).
function ghStageStdoutEscapes(text, words, stages, s, limit) {
  const items = stages[s].words;
  if (!items.length) return false;
  const rawEnd = dockerStageRawEnd(text, words, stages, s);
  const end = limit == null ? rawEnd : Math.min(rawEnd, limit);
  let span = "";
  let prev = items[0].w.start;
  for (let i = 0; i < items.length && items[i].w.start < end; i += 1) {
    const w = items[i].w;
    if (w.start > prev) span += text.slice(prev, w.start);
    const core = text.slice(w.start, Math.min(w.end, end));
    span += /^\d+$/.test(core) ? core : " ".repeat(core.length);
    prev = Math.max(prev, w.end);
  }
  if (end > prev) span += text.slice(prev, end);
  let m;
  const dup = /(\d*)>&\s*(\d+|-)/g;
  while ((m = dup.exec(span)) !== null) {
    if (m[1] === "" || m[1] === "1") {
      if (m[2] !== "1" && m[2] !== "-") return true;
    }
  }
  let file = false;
  const re = /&>>?|\d*>>?/g;
  while (!file && (m = re.exec(span)) !== null) {
    if (span[m.index + m[0].length] === "&") continue;
    const fd = /^\d+/.exec(m[0]);
    file = fd === null || fd[0] === "1";
  }
  if (!file && !/>&\s*(?![\s\d-])/.test(span)) return false;
  return !dockerStageDiscardsOutput(text, words, stages, s, items[0].w.start, end, true);
}
// Fermante de la capture qui contient le mot `idx`, lue dans les espaces ENTRE
// les mots a partir de lui : `)` ferme la capture, `(` ouvre un niveau que sa
// fermante referme. -1 hors capture.
function bashCaptureCloseAfter(text, words, idx) {
  let depth = 0;
  let at = -1;
  for (let i = idx; i < words.length && at === -1; i += 1) {
    const gap = text.slice(words[i].end, i + 1 < words.length ? words[i + 1].start : text.length);
    for (let k = 0; k < gap.length; k += 1) {
      if (gap.charAt(k) === "(") depth += 1;
      else if (gap.charAt(k) === ")" && depth === 0) { at = words[i].end + k; break; }
      else if (gap.charAt(k) === ")") depth -= 1;
    }
  }
  return at;
}
// #6035 : DANS une capture (`X=$(…)`, `"$(…)"`, accents graves), la sortie de
// la lecture doit rester dans la capture : l'affectation la range, un tuyau vers
// un programme qui la laisse sortir (`tee`, `cat`, un script) ou une
// redirection de sa sortie standard la montre ou l'ecrit quand meme. Hors
// capture, le jugement ordinaire la voit deja.
function ghReadStageLeak(text, words, stages, s, limit, kv) {
  if (limit != null && limit < 0) limit = null;
  if (ghStageStdoutEscapes(text, words, stages, s, limit)) return true;
  for (let k = s + 1; k < stages.length; k += 1) {
    const st = stages[k];
    if (!st.words.length) return false;
    const at = st.words[0].idx;
    if (at === 0) return false;
    if (limit != null && words[at].start >= limit) return false;
    const gap = text.slice(words[at - 1].end, words[at].start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "");
    if (gap !== "|" && gap !== "|&") return false;
    const use = bashPipeStageUse(text, words, st, kv);
    if (use !== "filter") return use === "leak";
    kv = kv && bashStageKeepsLines(st);
  }
  return false;
}
function ghBodyLeak(body) {
  const words = bashWords(body, null);
  const stages = dockerStages(body, words);
  for (let s = 0; s < stages.length; s += 1) {
    const items = stages[s].words;
    for (let t = 0; t < items.length; t += 1) {
      if (!isGhProgram(items[t].w.value)) continue;
      const read = ghTokenReadItems(items, t);
      if (read !== "token" && read !== "status") continue;
      if (bashCommandWord(words, items[t].idx) && ghReadStageLeak(body, words, stages, s)) return true;
    }
  }
  return false;
}

// Un interprete AFFICHE ce qu'on lui passe quand son code est dans la commande
// (`python -c 'print(…)' "$K"`, `node -e …`) ; un SCRIPT le recoit.
const BASH_INTERPRETERS = new Set(["python", "python3", "node", "ruby", "perl", "php"]);
function bashRunsScript(words, idx, h) {
  for (let i = idx + 1; i < h; i += 1) {
    const v = words[i].value;
    if (/^-(?:[A-Za-z]*[cepr]|-eval|-print)$/.test(v)) return false;
    if (/\.(?:py|js|mjs|cjs|ts|rb|pl|php)$/i.test(v)) return true;
  }
  return false;
}

// Mot qui contient l'offset `at` ; -1 hors de tout mot.
function bashWordAt(words, at) {
  let lo = 0;
  let hi = words.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].end <= at) lo = mid + 1;
    else hi = mid;
  }
  return lo < words.length && at >= words[lo].start ? lo : -1;
}

// Dernier mot qui finit avant l'offset `at` ; -1 s'il n'y en a pas.
function bashWordBefore(words, at) {
  let lo = 0;
  let hi = words.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].start < at) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1 >= 0 && words[lo - 1].end <= at ? lo - 1 : -1;
}

// Dans un corps de here-document releve par bashWorkInfo (`masked`), la valeur
// ecrite a l'offset `at` arrive a son LECTEUR : `cat` la montre, un autre
// programme la lit. null hors de ces corps.
function bashMaskedReaderUse(words, masked, at) {
  for (const b of masked || []) {
    if (at < b.start || at >= b.end) continue;
    const r = bashWordBefore(words, b.op);
    const cmd = r < 0 ? -1 : bashConsumerIndex(words, r);
    const read = cmd >= 0 && !BASH_DISPLAY_SINKS.has(dockerBaseName(words[cmd].value));
    return { displayed: !read, names: [] };
  }
  return null;
}

// La valeur lue par `printenv NOM` (etage s, mot t) est-elle AFFICHEE ? Hors
// substitution, elle part sur la sortie standard de l'etage : oui -- sauf dans
// le vide (`> /dev/null`). Dans une substitution, le mot-hote decide
// (bashValueUse) : rangee par une affectation (`X=$(printenv X)`), une boucle
// (`for K in $(…)`) ou un `read`, elle est une SOURCE ; passee a un autre
// programme, elle est lue ; un puits (echo, printf…) la montre, et rien ne la
// consomme quand la valeur se retrouve en position de commande.
// Dans un corps de here-document (`masked`), la sortie arrive a son LECTEUR ;
// dans une substitution citee, au mot qui la porte (bashUseAt).
function bashEnvReadUse(text, words, stages, s, t, masked, stageHostOk, kv) {
  const none = { displayed: false, names: [] };
  const item = stages[s].words[t];
  if (envStageStdoutDiscarded(text, words, stages, s) || bashPipeKeepsValue(text, words, stages, s, kv)) return none;
  const reader = bashMaskedReaderUse(words, masked, item.w.start);
  if (reader) return reader;
  const bodies = bashQuotedBodies(text);
  const b = bashInnermostBody(bodies, item.w.start);
  if (b !== null) {
    // Relu dans son corps : les guillemets y sont apparies.
    const body = text.slice(b.start, b.end);
    const bw = bashWords(body, null);
    const bi = bashWordAt(bw, item.w.start - b.start);
    const bs = dockerStages(body, bw);
    if (bi >= 0 && bashCaptureHost(body, bw, bi) >= 0) {
      const inner = bashValueUse(body, bw, bs, bi, "direct");
      return inner.displayed ? bashUseAt(text, words, stages, bodies, b.at, "direct") : none;
    }
    if (bi >= 0 && bashPipeKeepsValue(body, bw, bs, envStageOfWord(bs, bi), kv)) return none;
    return bashUseAt(text, words, stages, bodies, b.at, "direct");
  }
  const host = bashCaptureHost(text, words, item.idx);
  if (host >= 0) return bashValueUse(text, words, stages, item.idx, "direct");
  // gh derriere son enveloppe (`$(env -u GH_TOKEN gh auth token …)`, #6035) :
  // gh est le programme de l'etage, sa sortie celle de l'etage -- le mot-hote
  // de l'etage decide. Hors ce cas, une lecture qui n'ouvre pas sa
  // substitution est relue sans son mot-hote : refusee.
  const stageHost = stageHostOk ? bashStageCaptureHost(text, words, stages, s) : -1;
  if (stageHost < 0) return { displayed: true, names: [] };
  return bashValueUse(text, words, stages, stageHost, "direct", 0);
}

// La substitution CITEE est-elle une lecture NOMMEE seule ? La relaxation
// « lire n'est pas afficher » ne porte que la (un `env` nu capture reste
// refuse, quelle que soit sa destination).
function bashNestedIsNamedRead(body) {
  return /^\s*printenv\s+[^\s|;&<>()$`]+\s*$/i.test(body);
}

// #6035 : un programme qui affiche SA propre cle. `gh auth token` imprime le
// jeton de connexion entier ; `gh auth status --show-token` (ou `-t`) l'imprime
// avec le compte. Sans `token`, sans `--show-token`, gh masque le jeton : rien
// a lire. La SOURCE manque a la garde (bashEnvReadUse et bashPipeKeepsValue
// jugent deja l'emploi) : la lecture du jeton est tenue pour une lecture
// NOMMEE sans nom tape -- refusee quand elle SORT, passee quand elle est
// rangee (`X=$(gh auth token …)`), passee a un programme, comptee (`| wc -c`),
// reduite a une empreinte (`| sha256sum`) ou jetee (`> /dev/null`).
// Pre-filtre seul (les options globales de gh peuvent preceder `auth`) : la
// position de commande et les mots qui suivent se lisent dans l'analyse
// (ghAuthRead, bashNestedIsGhTokenRead).
const GH_TOKEN_READ_RE = /\bgh(?:"|\b)(?:\.exe)?"?[ \t]+(?:-{1,2}[A-Za-z][\w-]*(?:[ \t]+[^\s|;&<>()$`]+)?[ \t]+)*auth[ \t]+(?:token\b|status\b)/i;
const GH_TOKEN_STATUS_FLAGS = /(?:^|[ \t])(?:--show-token|-t)(?=$|[ \t])/i;

// #5912 (revue ai-01 du 01/01, point 1) : l'option `--show-token` s'ecrit de
// quatre facons, et les trois autres AFFICHENT le jeton :
//   `--show-token`  ·  `--show-token=true`  ·  `-t`  ·  `-t=true`
// et les options courtes se GROUPENT (`-at`, `-ta` : `-a` est `--active`).
// `gh auth status -ht` n'affiche RIEN : `-h` prend une valeur (l'hote), donc
// le `t` qui suit est l'hote, pas le jeton. Un groupe est donc lu lettre par
// lettre, et s'arrete au `h` (sa valeur) comme au `=` (la suite).
// Une valeur FAUSSE explicite (`false`, `0`, `no`, `off`) : l'option est
// presente, mais elle ne demande pas l'affichage.
function psFalseLiteral(v) {
  return /^(?:false|0|no|off)$/i.test(String(v == null ? "" : v).replace(/^["']|["']$/g, ""));
}
function ghStatusShowsToken(words) {
  const list = (words || []).map((w) => String(w == null ? "" : w).toLowerCase());
  if (GH_TOKEN_STATUS_FLAGS.test(list.join(" "))) return true;
  for (const w of list) {
    if (!w) continue;
    if (w.slice(0, 2) === "--") {
      if (w === "--show-token") return true;
      // `--show-token=false` n'affiche RIEN (revue ai-01 du 01/01, mineur).
      if (w.slice(0, 13) === "--show-token=") return !psFalseLiteral(w.slice(13));
      continue;
    }
    if (w.charAt(0) !== "-") continue;
    const cluster = w.slice(1);
    const eq = cluster.indexOf("=");
    const letters = eq === -1 ? cluster : cluster.slice(0, eq);
    const value = eq === -1 ? null : cluster.slice(eq + 1);
    for (let i = 0; i < letters.length; i += 1) {
      const c = letters.charAt(i);
      if (c === "h") break; // la valeur suit : hote, pas jeton
      if (c === "t") {
        // `-t=false` n'affiche rien non plus.
        if (value !== null && psFalseLiteral(value)) break;
        return true;
      }
    }
  }
  return false;
}

// Valeur d'un mot sans sa paire de guillemets : `"gh"`, `"C:\…\gh.exe"` sont
// le programme gh ; le mot de bashWords garde ses guillemets.
function wordCore(value) {
  const s = String(value == null ? "" : value);
  return s.length >= 2 && s.charAt(0) === '"' && s.charAt(s.length - 1) === '"' ? s.slice(1, -1) : s;
}

// Le mot est-il le programme gh (`gh`, `gh.exe`, `"C:\…\gh.exe"`) ?
function isGhProgram(value) {
  const base = dockerBaseName(wordCore(value)).toLowerCase();
  return base === "gh" || base === "gh.exe";
}

// Mots qui suivent le programme `gh` : quelle lecture ? Rend
//   "token" : `gh auth token` imprime le jeton entier ;
//   "status" : `gh auth status` ne l'imprime qu'avec `--show-token` (ou `-t`) ;
//   "help" : `--help` / `-h` demandent l'aide -- aucun jeton ne sort ;
//   null : toute autre sous-commande.
// Les options globales de gh (`--hostname H`, `--repo R`, `-R R`) passent
// avant la sous-commande.
const GH_GLOBAL_OPTION_OPERAND = /^(?:--hostname|--repo|-R)$/;
const GH_HELP_WORDS = new Set(["--help", "-h"]);
// Apres la sous-commande, `-h` est la forme courte de `--hostname` dans `gh auth
// token` comme dans `gh auth status` (gh 2.98 : `-h, --hostname string`).
// Suivi d'un mot qui n'est pas une option, c'est un nom d'hote : `gh auth status
// -h github.com --show-token` imprime le jeton. Seul `-h` seul, ou suivi d'une
// option, demande l'aide.
function ghIsHelpWord(words, k) {
  const x = words[k];
  if (!GH_HELP_WORDS.has(x)) return false;
  return !(x === "-h" && k + 1 < words.length && !/^--?[A-Za-z]/.test(words[k + 1]));
}
function ghAuthRead(words) {
  const w = (k) => (words[k] == null ? "" : String(words[k]).toLowerCase());
  let j = 0;
  while (/^--?[A-Za-z]/.test(w(j))) {
    if (GH_HELP_WORDS.has(w(j))) return "help";
    j += GH_GLOBAL_OPTION_OPERAND.test(w(j)) && j + 1 < words.length ? 2 : 1;
  }
  if (w(j) !== "auth") return null;
  const what = w(j + 1);
  if (what !== "token" && what !== "status") return null;
  const rest = [];
  for (let k = j + 2; k < words.length; k += 1) rest.push(w(k));
  if (rest.some((x, i) => ghIsHelpWord(rest, i))) return "help";
  if (what === "token") return "token";
  return ghStatusShowsToken(rest) ? "status" : null;
}

// Les mots qui suivent `gh` (etage, mot t) : une lecture du jeton ?
function ghTokenReadItems(items, t) {
  const words = [];
  for (let j = t + 1; j < items.length; j += 1) words.push(wordCore(items[j].w.value));
  return ghAuthRead(words);
}

// Redirections qui ne touchent que la sortie d'ERREUR d'un corps de
// substitution (`2>/dev/null`, `2>&1`, `2>fic`) : la sortie standard -- celle
// que reçoit le mot-hote -- ne bouge pas. Retirées, le corps se lit comme la
// lecture nue (`"$(gh auth token -u X 2>/dev/null)"` : rangée, comme sans la
// redirection).
const BASH_FD2_REDIR_RE = /(?:^|[ \t])2>(?:[>&]?[^\s|;&<>()$`]+)(?=$|[ \t|&;\r\n])/g;
function bashWithoutFd2Redirs(body) {
  return body.replace(BASH_FD2_REDIR_RE, " ");
}

// Corps de substitution (`"$(gh auth token)"`, `` X=`gh auth token` ``), sans
// operateur ni redirection de la sortie standard : une lecture du jeton -- le
// mot-hote decide (range, passe, montre). Un corps qui porte un operateur
// (`$(gh auth token | head -c 50)`) est relu comme une commande, par la
// branche de relecture qui suit.
// Les options de gh portent volontiers une expansion (`-u "$login"`, `-u $u`) :
// un `$NOM` n'ouvre rien ; un `$(` ou un accent grave, si.
function bashNestedIsGhTokenRead(body) {
  const clean = bashWithoutFd2Redirs(body);
  if (/[|;&<>()`]/.test(clean)) return false;
  const tokens = clean.trim().split(/[ \t]+/).filter(Boolean);
  if (!/^(?:[^ \t|;&<>()`]*[\\/])?"?gh(?:\.exe)?"?$/i.test(tokens[0] || "")) return false;
  const kind = ghAuthRead(tokens.slice(1).map(wordCore));
  return kind === "token" || kind === "status";
}

// Corps de substitution qui n'est pas la lecture nue mais dont une lecture du
// jeton arrive quand meme a la sortie du corps -- une enveloppe la precede
// (`$(env -u GH_TOKEN gh auth token …)`) ou une alternative la suit
// (`$(gh auth token … || echo absent)`) : le mot-hote decide, comme pour la
// lecture nue.
// Faux des que la sortie de la lecture n'est PAS celle du corps : un TUYAU la
// prend (`$(gh auth token | head -c 20)`, `| wc -c`) -- c'est alors la
// relecture du corps qui en juge, avec les memes regles que pour
// l'environnement ; un etage suivant la remplace (`;`, `&&`) ; une affectation
// la range dans le corps (`$(GH_TOKEN=$(gh auth token) gh api …)`) -- la
// relecture du corps y voit la lecture RANGEE.
function bashNestedGhReadReaches(body) {
  const bw = bashWords(body, null);
  const bs = dockerStages(body, bw);
  for (let s = 0; s < bs.length; s += 1) {
    const items = bs[s].words;
    for (let t = 0; t < items.length; t += 1) {
      if (!isGhProgram(items[t].w.value)) continue;
      const ghRead = ghTokenReadItems(items, t);
      if (ghRead !== "token" && ghRead !== "status") continue;
      if (bashCommandWord(bw, items[t].idx) !== true) continue;
      const next = s + 1 < bs.length && bs[s + 1].words.length ? bs[s + 1].words[0].w : null;
      const gap = next ? body.slice(items[items.length - 1].w.end, next.start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "") : "";
      // Une alternative (`||`) : la sortie du corps peut encore etre celle de la
      // lecture -- le mot-hote decide.
      if (gap.indexOf("||") !== -1) return true;
      // Un TUYAU prend la sortie : la valeur est reduite (`| wc -c`) ou montree
      // (`| head -c 20`) plus loin -- la relecture du corps en decide.
      if (gap.indexOf("|") !== -1) continue;
      // Un etage suivant remplace la sortie du corps (`;`, `&&`) : la lecture
      // n'en est pas la sortie.
      if (next) continue;
      return true;
    }
  }
  return false;
}

// Les valeurs d'un etage, pour la lecture d'un credential git : programme et
// sous-commandes ramenes a leur nom (`"C:\…\git.exe"` -> `git`).
function credentialVals(items) {
  return items.map((it) => dockerBaseName(wordCore(String(it.w.value))));
}

// #5912 (volet `git credential`) : les deux memes predicats, pour la lecture
// d'un credential git dans un corps de substitution CITE (`"$(git credential
// fill)"`, `` X=`git credential fill` ``) : corps sans operateur ni redirection
// de la sortie standard ; corps dont la lecture arrive quand meme a la sortie.
function bashNestedIsCredentialRead(body) {
  const clean = bashWithoutFd2Redirs(body);
  if (/[|;&<>()`]/.test(clean)) return false;
  const vals = clean.trim().split(/[ \t]+/).filter(Boolean).map((w) => dockerBaseName(wordCore(w)));
  if (!/^(?:[^ \t|;&<>()`]*[\\/])?"?(?:git|gh)"?$/i.test(clean.trim().split(/[ \t]+/)[0] || "")) return false;
  if (vals.indexOf("--help") !== -1) return false;
  return gitCredentialReadIndex(vals) !== -1;
}
function bashNestedCredentialReadReaches(body) {
  const bw = bashWords(body, null);
  const bs = dockerStages(body, bw);
  for (let s = 0; s < bs.length; s += 1) {
    const items = bs[s].words;
    const vals = credentialVals(items);
    const t = gitCredentialReadIndex(vals);
    if (t < 0 || vals.indexOf("--help") !== -1) continue;
    if (bashCommandWord(bw, items[t].idx) !== true) continue;
    const next = s + 1 < bs.length && bs[s + 1].words.length ? bs[s + 1].words[0].w : null;
    const gap = next ? body.slice(items[items.length - 1].w.end, next.start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "") : "";
    if (gap.indexOf("||") !== -1) return true;
    if (gap.indexOf("|") !== -1) continue;
    if (next) continue;
    return true;
  }
  return false;
}
function credentialBodyLeak(body) {
  const words = bashWords(body, null);
  const stages = dockerStages(body, words);
  for (let s = 0; s < stages.length; s += 1) {
    const items = stages[s].words;
    const vals = credentialVals(items);
    const t = gitCredentialReadIndex(vals);
    if (t < 0 || vals.indexOf("--help") !== -1) continue;
    if (bashCommandWord(words, items[t].idx) && ghReadStageLeak(body, words, stages, s, null, true)) return true;
  }
  return false;
}

// gh : le jeton lu dans une substitution est range par l'AFFECTATION qui la
// porte (`GH_TOKEN=$(gh auth token …)`). Trois corrections au suivi general,
// pour cette source seulement :
//   -- la valeur n'y est qu'une fois l'affectation finie (`at` : premier mot
//      apres la substitution) ; un `$GH_TOKEN` employe DANS la substitution lit
//      l'ancienne valeur ;
//   -- une AFFECTATION qui suit la substitution (`X=$(…) Y=$X; echo "$Y"`) peut
//      transporter la valeur qui vient d'etre rangee : le nom vit des
//      l'affectation, sinon le suivi saute le transport vers le nom suivant ;
//   -- quand l'affectation precede une commande GH (`GH_TOKEN=$(…) gh api …`) ou
//      ferme seule le corps, la variable d'une substitution englobante
//      (`out=$(GH_TOKEN=$(…) gh pr view …)`) recoit la sortie de cette
//      commande, pas le jeton : elle n'est pas suivie. Un operateur dans le
//      corps (`out=$(GH_TOKEN=$(…); echo "$GH_TOKEN")`), ou un programme autre
//      que gh (`printenv X`, `set`, un interprete : ils peuvent imprimer le
//      jeton), la laisse suivre.
// `host` : le mot qui porte la substitution. Rend `use` tel quel hors ce cas
// (puits, tuyau, lecture rangee par un `read`, nom range dans un sous-shell).
function ghStoredUse(text, words, host, use) {
  if (!use || use.displayed || !use.names || !use.names.length) return use;
  const hw = words[host];
  if (!hw || hw.quoted) return use;
  const am = /^([A-Za-z_][A-Za-z0-9_]*)\+?=/.exec(hw.value);
  if (!am || use.names[0] !== am[1]) return use;
  const inWord = text.slice(hw.start, hw.end).lastIndexOf(")");
  const close = inWord !== -1 ? hw.start + inWord : bashCloseParen(text, hw.end);
  if (close === -1) return use;
  let k = host + 1;
  while (k < words.length && words[k].start < close) k += 1;
  if (k >= words.length) return { displayed: false, names: [am[1]], at: hw.start };
  if (!words[k].quoted && /^[A-Za-z_][A-Za-z0-9_]*\+?=/.test(words[k].value)) {
    return { displayed: false, names: [am[1]], at: hw.start };
  }
  if (/[;|&]/.test(text.slice(close, words[k].start)) || !ghFollowsAssign(words, k)) {
    return { displayed: false, names: use.names, at: words[k].start };
  }
  return { displayed: false, names: [am[1]], at: words[k].start };
}

// Le programme qui suit la substitution est-il gh, apres ses affectations, ses
// enveloppes et leurs options (`timeout 60 gh api …`, `env X=1 gh …`) ? gh
// n'imprime pas le jeton qu'il recoit ; tout autre programme le peut.
function ghFollowsAssign(words, k) {
  const last = Math.min(words.length, k + BASH_LOOKBACK_MAX);
  for (let i = k; i < last; i += 1) {
    const w = words[i];
    if (w.quoted) return false;
    const v = wordCore(w.value);
    if (/^[A-Za-z_][A-Za-z0-9_]*\+?=/.test(v)) continue;                     // une affectation
    const low = v.toLowerCase();
    if (BASH_WRAPPERS.has(low)) continue;                                    // une enveloppe
    if (low.charAt(0) === "-" || /^\d+(?:\.\d+)?[smhd]?$/.test(v)) continue; // une option, une duree
    return isGhProgram(v);
  }
  return false;
}

// #6035 : l'expansion (`at`..`end`) d'un nom qui porte un jeton lu par gh est-elle
// la valeur d'un prefixe d'affectation du corps de substitution cite qui la
// porte, corps d'UNE commande dont le programme est gh (`who="$(GH_TOKEN="$TOK"
// gh api user --jq .login)"`) ? La variable qui recoit la sortie du corps recoit
// celle de gh, pas le jeton : elle n'est pas suivie. Le transport reste suivi
// des qu'un operateur ouvre une seconde commande dans le corps (`; echo
// "$GH_TOKEN"`), que le programme n'est pas gh ou qu'il peut remettre un jeton
// (`gh auth …`, `gh extension …` : leur sortie est celle d'une lecture), ou
// qu'un filtre jq y lit l'environnement (`$ENV`, `env`).
function ghUseFeedsGh(text, bodies, at, end) {
  const b = bashInnermostBody(bodies, at);
  if (!b) return false;
  const body = text.slice(b.start, b.end);
  const bw = bashWords(body, null);
  const bs = dockerStages(body, bw);
  if (bs.length !== 1) return false;
  const from = at - b.start;
  const to = end - b.start;
  for (let k = 0; k < bw.length; k += 1) {
    const w = bw[k];
    const v = wordCore(w.value);
    if (w.quoted || !/^[A-Za-z_][A-Za-z0-9_]*\+?=/.test(v)) return false;
    if (from < w.start + v.indexOf("=") + 1 || to > w.end) continue;   // une autre affectation
    // Le programme gh apres les enveloppes et leurs options (`timeout 60 gh …`).
    let g = -1;
    for (let i = k + 1; i < bw.length; i += 1) {
      const x = bw[i];
      const xv = wordCore(x.value);
      if (x.quoted) break;
      if (BASH_WRAPPERS.has(xv.toLowerCase())) continue;
      if (xv.charAt(0) === "-" || /^\d+(?:\.\d+)?[smhd]?$/.test(xv)) continue;
      if (isGhProgram(xv)) g = i;
      break;
    }
    if (g < 0) return false;
    const t = bs[0].words.findIndex((it) => it.idx === g);
    if (t < 0) return false;
    const args = bs[0].words.slice(t + 1).map((it) => wordCore(it.w.value).toLowerCase());
    let j = 0;
    while (j < args.length && /^--?[A-Za-z]/.test(args[j])) {
      j += GH_GLOBAL_OPTION_OPERAND.test(args[j]) && j + 1 < args.length ? 2 : 1;
    }
    const sub = j < args.length ? args[j] : "";
    if (!sub || sub === "extension" || sub.slice(0, 4) === "auth") return false;
    return !args.some((a) => /\$ENV|\benv\b/i.test(a));
  }
  return false;
}

// Le nom de l'affectation qui ENGLOBE la commande ouverte par l'affectation
// d'index `storeIdx` (`out=$(time X=$(…))`) : l'hote de la capture qui ouvre
// son etage. Vide hors capture englobante.
function ghOuterAssignNames(work, words, stages, storeIdx) {
  for (let s = 0; s < stages.length; s += 1) {
    const ws = stages[s].words;
    if (!ws.length || ws[0].idx > storeIdx || ws[ws.length - 1].idx < storeIdx) continue;
    const oh = bashStageCaptureHost(work, words, stages, s);
    const ow = oh >= 0 ? words[oh] : null;
    const om = ow && !ow.quoted ? /^([A-Za-z_][A-Za-z0-9_]*\+)?=\$$/.exec(ow.value) : null;
    return om ? [om[1]] : [];
  }
  return [];
}

// gh : l'AFFECTATION qui ouvre une substitution range la sortie de cette
// substitution dans sa variable. Une lecture du jeton qui arrive a la sortie
// d'un tel corps est donc rangee, meme quand le mot-hote ne la lit pas ainsi :
// une substitution englobante non quotee (`echo $s $(GH_TOKEN=$(gh auth token …)
// gh api …)`), une alternative (`X=$(a || gh auth token)`), un corps a plusieurs
// commandes (`X=$(a; gh auth token)`), un `time` devant l'affectation.
// Conditions : l'affectation OUVRE son etage (seuls `time`, `export`, `if`,
// `while`… peuvent la preceder) et le corps ne contient ni tuyau ni
// redirection de la sortie standard -- un `| head -c 20` ou un `> fichier`
// remet la decision au mot-hote, qui refuse.
const GH_ASSIGN_LEADS = ["time", "!", "if", "then", "elif", "else", "while", "until", "do", "export", "local", "declare", "typeset", "readonly"];

// Le mot-hote est-il l'affectation qui ouvre son etage ? Rend le nom de la
// variable, ou null (une affectation qui n'ouvre pas l'etage -- `echo X=$(…)` --
// n'en est pas une : sa valeur sort avec la commande).
function ghHeadAssignName(words, stage, host) {
  const hw = words[host];
  if (!hw || hw.quoted || !stage) return null;
  const am = /^([A-Za-z_][A-Za-z0-9_]*)\+?=\$$/.exec(hw.value);
  if (!am) return null;
  for (const it of stage.words) {
    if (it.idx === host) return am[1];
    if (it.w.quoted || GH_ASSIGN_LEADS.indexOf(wordCore(it.w.value)) === -1) return null;
  }
  return null;
}

// Le corps de la substitution ouverte par le mot-hote : ni tuyau ni redirection
// de la sortie standard (la redirection d'ERREUR ne compte pas : elle ne
// touche pas la sortie capturee).
function ghAssignBodyClean(work, words, host) {
  const hw = words[host];
  if (!hw || work.charAt(hw.end) !== "(") return false;
  const close = bashCloseParen(work, hw.end);
  if (close === -1) return false;
  // `||` et `&&` enchainent : la sortie de la liste reste dans la capture ; un tube seul peut la sortir.
  return !/[|<>]/.test(bashWithoutFd2Redirs(work.slice(hw.end + 1, close)).replace(/\|\|/g, " "));
}

// L'etage qui porte le mot d'index `idx`.
function stageOfWord(stages, idx) {
  for (const st of stages) {
    for (const it of st.words) if (it.idx === idx) return st;
  }
  return null;
}

// L'affectation qui range la lecture : le mot-hote de l'etage, sinon une
// affectation d'un etage anterieur dont la substitution englobe la lecture
// (`X=$(a || gh auth token)`).
function ghHeadAssignStore(work, words, stages, s, items, host) {
  const read = items[items.length - 1].w;
  const from = host >= 0 ? host : items[0].idx;
  for (let j = from; j >= 0; j -= 1) {
    const hw = words[j];
    if (!hw || hw.quoted) continue;
    if (!/^[A-Za-z_][A-Za-z0-9_]*\+?=\$$/.test(hw.value)) continue;
    if (work.charAt(hw.end) !== "(") continue;
    const name = ghHeadAssignName(words, stageOfWord(stages, j), j);
    if (!name) continue;
    const close = bashCloseParen(work, hw.end);
    if (close < read.end) continue;               // la substitution ne l'englobe pas
    if (!ghAssignBodyClean(work, words, j)) continue;
    return { idx: j, name: name };
  }
  return null;
}

// La valeur lue dans une substitution citee (`"$(printenv NOM)"`) : le mot
// qui la porte decide (bashValueUse) -- un puits (echo, printf…) la montre,
// une affectation (`X="$(…)"`) la range, un autre programme la lit.
// `at` = position du corps dans le texte (-1 : cherche une fois).
function bashNestedUse(text, words, stages, body, at, masked) {
  if (at === -1) at = text.indexOf(body);
  if (at === -1) return { displayed: true, names: [] };
  // La sortie du corps arrive la ou s'ouvre la substitution.
  const open = text[at - 1] === "(" ? at - 2 : at - 1;
  const reader = bashMaskedReaderUse(words, masked, at);
  if (reader) return reader;
  return bashUseAt(text, words, stages, bashQuotedBodies(text), Math.max(0, open), "direct");
}

// --- Projection « noms seuls » apres un `env` / `printenv` nu -----------------
// Un etage du pipeline peut ne garder que les NOMS : `cut -d= -f1`, `grep -c`,
// `grep -o` d'un motif ancre qui s'arrete au `=`, `sed 's/=.*//'`,
// `awk -F= '{print $1}'`. Les etages qui precedent la projection alimentent le
// tuyau -- un `tee` ou une redirection vers un fichier y laisse passer les
// valeurs : refuse. Ceux qui la suivent ne peuvent plus en reintroduire.
const ENV_GREP_PROGRAMS = new Set(["grep", "egrep", "fgrep", "rg"]);

function envNamesOnlyPipeline(text, words, stages, s) {
  let namesOnly = false;
  for (let k = s + 1; k < stages.length; k += 1) {
    const st = stages[k];
    if (!st.words.length) continue;
    const first = st.words[0].w;
    const prev = words[st.words[0].idx - 1];
    if (!prev) break;
    const gap = text.slice(prev.end, first.start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "");
    if (gap !== "|" && gap !== "|&") break;
    if (namesOnly) continue;
    const prog = dockerBaseName(first.value);
    if (envStageNamesOnly(prog, st)) { namesOnly = true; continue; }
    if (prog === "tee" || envStageHasFileRedirect(text, words, st)) return false;
  }
  return namesOnly;
}

// ===== Suivi de variable Bash (revue ai-01 du 31/12, point 4) ================
// « Lire n'est pas afficher » ne vaut que tant que la valeur ne SORT pas. Une
// valeur lue (`K=$(printenv NOM)`, `for K in $(printenv NOM)`, `read K <<<
// "$(printenv NOM)"`) est donc SUIVIE : une source { nom, at } par variable
// rangee, un usage par expansion `$NOM` qui la porte. Un usage qui porte la
// valeur est juge comme la lecture directe au meme endroit (bashValueUse) ;
// devant un interprete (`bash -c '…$K…'`), le texte est relu avec la lecture
// directe a la place de l'expansion -- le corps est alors lu par les regles
// existantes. Ne sont pas suivis (limites declarees, doc) : `export` (un
// interprete est toujours cense recevoir la valeur), les derives profonds
// (plus d'une substitution d'ecart), les boucles qui executes un usage AVANT
// sa source, les tableaux.
const BASH_STORED_MAX_JUDGE = 256;  // usages jugees (au-dela : refus)
const BASH_STORED_MAX_RESCAN = 8;   // relectures (au-dela : refus)
const BASH_STORED_CANONICAL = "$(printenv GH_TOKEN)";
let bashStoredBusy = false;         // une relecture ne relance pas le suivi

// Options d'enveloppe qui prennent un operande (liste fermee) : sans elle,
// l'operande (`sudo -u root`) serait pris pour le programme.
const BASH_WRAPPER_OPERAND = {
  sudo: "ugp", env: "uCS", timeout: "sk", nice: "n", xargs: "InPsdLaEe", time: "fo",
};
// Enveloppes qui tendent la valeur a un programme (environnement ou argument).
const BASH_PASS_WRAPPERS = new Set([
  "env", "sudo", "command", "exec", "nohup", "setsid", "winpty", "busybox", "builtin",
]);

// Programme qui recoit la valeur portee par le mot h : les enveloppes (`env`,
// `sudo`, `timeout`, `xargs`…), les mots-cles de structure (`then`, `do`,
// `for`…) et les affectations sont sautes -- ce qui compte est ce qui consomme.
// Rend l'index du programme, -1 sans programme dans la commande simple.
function bashConsumerIndex(words, h) {
  let c = -1;
  const floor = Math.max(0, h - BASH_LOOKBACK_MAX);
  for (let i = h; i >= floor; i -= 1) {
    if (words[i].cmdPos) { c = i; break; }
  }
  if (c < 0) return -1;
  let operand = false;   // le mot courant est l'operande de l'option precedente
  let passer = -1;       // derniere enveloppe qui tend la valeur a un programme
  let owner = "";        // nom (minuscules) de cette enveloppe
  for (let i = c; i <= h; i += 1) {
    const w = words[i];
    if (operand) { operand = false; continue; }
    const v = w.value;
    const duration = /^\d+(?:\.\d+)?[smhd]?$/.test(v);
    if (w.quoted && !duration) return i;
    if (/^[A-Za-z_][A-Za-z0-9_]*\+?=/.test(v)) continue; // une affectation
    const low = v.toLowerCase();
    if (BASH_WRAPPERS.has(low) || low === "for" || low === "select") {
      if (BASH_PASS_WRAPPERS.has(low)) { passer = i; owner = low; } else owner = "";
      continue;
    }
    if (i === c) return i;                              // le programme de la commande
    if (v.length === 2 && v.charAt(0) === "-" && owner && BASH_WRAPPER_OPERAND[owner] &&
        BASH_WRAPPER_OPERAND[owner].indexOf(v.charAt(1)) !== -1) {
      operand = true;
      continue;
    }
    if (v.charAt(0) === "-" || duration) continue;      // une option, une duree
    return i;
  }
  // Aucun programme apres l'enveloppe (`env X="$K"`, `curl -H"$K"`) : la valeur
  // lui arrive par l'environnement ou comme argument -- elle la lit.
  return passer;
}

// Le mot-hote d'un corps de substitution : le mot qui precede le premier mot
// du corps, quand ce corps est une substitution (`$(…)`) ou une substitution
// de processus (`<( … )`) et non un sous-shell.
function bashCaptureHost(text, words, h) {
  if (h <= 0) return -1;
  const prev = words[h - 1];
  const gap = text.slice(prev.end, words[h].start);
  const open = gap.indexOf("(");
  if (open === -1) return -1;
  const before = prev.end + open - 1;
  if (text[before] === "$") return h - 1;
  // Substitution de PROCESSUS : la sortie du corps alimente le programme
  // (`read -r K < <(printenv NOM)`) -- c'est une lecture rangee.
  if (text[before] === "<" && text[before - 1] === "<") return h - 1;
  return -1;
}

// Le mot h est-il l'operande d'une redirection (`> f`, `<<< v`, `<< delim`) ?
function bashIsRedirectOperand(text, words, h) {
  if (h === 0) return false;
  return /[<>]/.test(text.slice(words[h - 1].end, words[h].start));
}

// Programme de la commande simple dont la redirection a pour operande le mot h.
function bashRedirectCommand(words, h) {
  const floor = Math.max(0, h - BASH_LOOKBACK_MAX);
  for (let i = h - 1; i >= floor; i -= 1) {
    if (words[i].cmdPos) return i;
  }
  return -1;
}

// #5912 (revue ai-01 du 01/01, point 4) : le programme qui consomme la sortie
// d'une SUBSTITUTION DE PROCESSUS (`< <(cmd)`, `<(cmd)`) : l'index du mot qui
// est en position de commande avant le `<`, -1 si le mot n'est pas dans une
// telle substitution.
function bashProcSubConsumer(text, words, wordIdx) {
  const start = words[wordIdx].start;
  const head = text.slice(0, start);
  const m = /<[ \t]*\($/.exec(head);
  if (m === null) return -1;
  let consumer = -1;
  for (let i = 0; i < words.length; i += 1) {
    if (words[i].start >= m.index) break;
    if (words[i].cmdPos) consumer = i;
  }
  return consumer;
}

// #5912 (revue ai-01 du 01/01, point 4) : la sortie d'une substitution de
// processus est l'ENTREE standard du programme qui la consomme. Son role se
// lit avec les regles du TUYAU (bashPipeStageUse) -- la meme valeur, les memes
// regles : `consume` (ouverture de session `docker login --password-stdin`,
// empreinte, compte : la valeur ne ressort pas) la laisse passer ; `read` /
// `mapfile` la range dans leurs variables (elles sont suivies) ; tout autre
// programme peut la montrer, l'ecrire ou l'envoyer (`cat`, `cp`, `curl -T`,
// `nc`, un interprete, `xargs echo`) : le jugement ordinaire reste. Une
// enveloppe (`sudo`, `env`) : on ne sait pas ce qu'elle lance -- refus.
// Rend { displayed: false, names, at }, ou null (refus ordinaire).
function bashProcSubKeeps(text, words, stages, wordIdx) {
  const consumer = bashProcSubConsumer(text, words, wordIdx);
  if (consumer < 0) return null;
  let h = consumer;
  while (h + 1 < words.length && words[h + 1].start < words[wordIdx].start) h += 1;
  const names = bashStoreNames(words, consumer, h);
  if (names.length) return { displayed: false, names: names, at: words[consumer].start };
  const s = envStageOfWord(stages, consumer);
  if (s >= 0 && bashPipeStageUse(text, words, stages[s]) === "consume") {
    return { displayed: false, names: [], at: words[wordIdx].start };
  }
  return null;
}

// Variable d'une boucle `for K in $(…)` : chaque mot du corps de la
// substitution devient une valeur de la variable de boucle. `host` = le mot
// qui precede la substitution.
function bashForStoreNames(words, host) {
  if (host < 3) return null;
  if (words[host - 1].value !== "in") return null;
  const kw = words[host - 3].value.toLowerCase();
  if (kw !== "for" && kw !== "select") return null;
  const v = words[host - 2];
  if (v.quoted || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(v.value)) return null;
  return { name: v.value, at: words[host - 3].start };
}

// Variables que le programme range (`read -r K`, `mapfile -t A`).
function bashStoreNames(words, cmdIdx, h) {
  const out = [];
  const base = dockerBaseName(words[cmdIdx].value);
  if (base === "read" || base === "mapfile" || base === "readarray") {
    for (let i = cmdIdx + 1; i <= h; i += 1) {
      const w = words[i];
      if (w.quoted || w.cmdPos) continue;
      if (w.value.charAt(0) === "-") continue;
      if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(w.value)) out.push(w.value);
    }
  }
  return out;
}

// Etage qui porte le mot h ; -1 hors etage (operande de redirection).
function envStageOfWord(stages, h) {
  for (let s = 0; s < stages.length; s += 1) {
    const ws = stages[s].words;
    if (ws.length && h >= ws[0].idx && h <= ws[ws.length - 1].idx) return s;
  }
  return -1;
}

// Ou part la valeur portee par le mot h ?
//   { kind: "stored", names, at }  : rangee dans une ou plusieurs variables ;
//   { kind: "command", idx }       : un programme la recoit ;
//   { kind: "displayed" }          : personne ne la recoit, elle sort.
function bashValueTarget(text, words, h, depth) {
  const w = words[h];
  const am = !w.quoted ? /^([A-Za-z_][A-Za-z0-9_]*)\+?=/.exec(w.value) : null;
  if (w.cmdPos) {
    const host = bashCaptureHost(text, words, h);
    if (host >= 0) {
      const loop = bashForStoreNames(words, host);
      if (loop) return { kind: "stored", names: [loop.name], at: loop.at };
      const outer = (depth || 0) < 4
        ? bashValueTarget(text, words, host, (depth || 0) + 1)
        : { kind: "displayed" };
      // Un sous-shell range sa propre variable (`X=$(K=$(…); …)`) : le nom
      // porte par le corps sort avec lui.
      if (am && outer.kind === "stored") {
        return { kind: "stored", names: [am[1]].concat(outer.names || []), at: outer.at };
      }
      return outer;
    }
  }
  if (am && bashIsAssignmentWord(words, h)) {
    return { kind: "stored", names: [am[1]], at: w.start };
  }
  if (bashIsRedirectOperand(text, words, h)) {
    const cmd = bashRedirectCommand(words, h);
    return cmd < 0 || BASH_WRAPPERS.has(dockerBaseName(words[cmd].value))
      ? { kind: "displayed" }
      : { kind: "command", idx: cmd };
  }
  const cmd = bashConsumerIndex(words, h);
  if (cmd < 0 || cmd === h) return { kind: "displayed" };
  return { kind: "command", idx: cmd };
}

// Le mot-hote de l'etage s : le mot qui precede le `$(` qui ouvre l'etage (sa
// sortie est capturee par la substitution) ; -1 sinon.
function bashStageCaptureHost(text, words, stages, s) {
  const st = stages[s];
  if (!st.words.length) return -1;
  const first = st.words[0];
  if (!first.w.cmdPos) return -1;
  return bashCaptureHost(text, words, first.idx);
}

// Corps des substitutions (`$(…)`, accents graves) ouvertes entre GUILLEMETS
// DOUBLES, en coordonnees absolues : { at, start, end }. Lus sur le texte et non
// sur les mots : dans `echo "$(curl -H "k: $K" …)"` les guillemets s'imbriquent,
// et un decoupage en mots s'arrete au deuxieme. Celles qui sont ouvertes hors
// guillemets sont lues par les mots (bashCaptureHost). Le dernier texte lu est
// garde : chaque lecture d'un meme texte la redemande.
let bashQuotedBodiesOf = { text: null, bodies: null };
function bashQuotedBodies(text) {
  if (bashQuotedBodiesOf.text !== text) bashQuotedBodiesOf = { text: text, bodies: bashReadQuotedBodies(text) };
  return bashQuotedBodiesOf.bodies;
}
function bashReadQuotedBodies(text) {
  const out = [];
  const n = text.length;
  // Un cadre par contexte ouvert : "q" (guillemets doubles), "(" ou "`".
  const stack = [];
  const top = () => (stack.length ? stack[stack.length - 1].c : "");
  const close = (i) => {
    const f = stack.pop();
    if (f.quoted) out.push({ at: f.at, start: f.start, end: i });
  };
  let i = 0;
  while (i < n) {
    const c = text[i];
    const inQuotes = top() === "q";
    if (c === "\\") { i += 2; continue; }
    if (c === '"') {
      if (inQuotes) stack.pop();
      else stack.push({ c: "q" });
    } else if (c === "$" && text[i + 1] === "(") {
      stack.push({ c: "(", quoted: inQuotes, at: i, start: i + 2 });
      i += 2;
      continue;
    } else if (c === "`") {
      if (top() === "`") close(i);
      else if (inQuotes && stack.length > 1 && stack[stack.length - 2].c === "`") return out; // illisible
      else stack.push({ c: "`", quoted: inQuotes, at: i, start: i + 1 });
    } else if (!inQuotes) {
      if (c === "'") {
        const e = text.indexOf("'", i + 1);
        if (e < 0) return out;
        i = e + 1;
        continue;
      }
      if (c === "#" && (i === 0 || /[\s;(|&]/.test(text[i - 1]))) {
        const e = text.indexOf("\n", i);
        if (e < 0) return out;
        i = e;
        continue;
      }
      if (c === "(") stack.push({ c: "(" });
      else if (c === ")" && top() === "(") close(i);
    }
    i += 1;
  }
  return out;
}

// Le corps de substitution le plus interne qui contient l'offset `at`.
function bashInnermostBody(bodies, at) {
  let best = null;
  for (const b of bodies) {
    if (at >= b.start && at < b.end && (!best || b.start > best.start)) best = b;
  }
  return best;
}

// La valeur portee par le mot h est-elle AFFICHEE ? Une affectation la range
// (source), un puits (echo, printf…) ou une valeur sans consommateur la
// montre, un interprete la confie a un corps, un autre programme la lit.
//   mode "direct" : lecture directe dans une substitution citee
// (`"$(printenv NOM)"`) -- un interprete est alors relu par la relecture des
// corps (scanCommandText) ;
//   mode "stored" : valeur rangee puis employee -- devant un interprete, la
// garde demande une relecture (`rescan`).
function bashValueUse(text, words, stages, h, mode, depth) {
  const target = bashValueTarget(text, words, h, 0);
  if (target.kind === "stored") return { displayed: false, names: target.names, at: target.at };
  if (target.kind === "displayed") return { displayed: true, names: [] };
  const s = envStageOfWord(stages, target.idx);
  if (s >= 0 && envStageStdoutDiscarded(text, words, stages, s)) return { displayed: false, names: [] };
  const base = dockerBaseName(words[target.idx].value);
  if (BASH_DISPLAY_SINKS.has(base) && !(BASH_INTERPRETERS.has(base) && bashRunsScript(words, target.idx, h))) {
    if (bashPipeKeepsValue(text, words, stages, s)) return { displayed: false, names: [] };
    // La sortie du puits part-elle dans une substitution `$( … )` ? Le mot-hote
    // decide alors (`H=$(echo "$K")` : rangee dans H, pas affichee).
    const host = s >= 0 ? bashStageCaptureHost(text, words, stages, s) : -1;
    if (host >= 0 && (depth || 0) < 4) {
      return bashValueUse(text, words, stages, host, mode, (depth || 0) + 1);
    }
    return { displayed: true, names: [] };
  }
  if (BASH_SHELL_PROGS.has(base) || base === "eval") {
    return mode === "stored"
      ? { displayed: false, rescan: true, names: [] }
      : { displayed: false, names: [] };
  }
  return {
    displayed: false,
    names: bashStoreNames(words, target.idx, h),
    at: words[target.idx].start,
  };
}

// La valeur presente a l'offset `at` est-elle AFFICHEE ? De proche en proche :
// le programme du corps de substitution le plus interne la juge ; s'il la montre,
// sa sortie arrive au mot qui porte la substitution (`H="$(printf 'a: %s' "$K")"`
// : rangee dans H ; `echo "sha=$(printf %s "$K" | sha256sum)"` : une empreinte).
// Rend le verdict de bashValueUse ; `body` : le corps a relire (`rescan`).
function bashUseAt(text, words, stages, bodies, at, mode) {
  for (let hop = 0; hop < 8; hop += 1) {
    const b = bashInnermostBody(bodies, at);
    if (b === null) break;
    const body = text.slice(b.start, b.end);
    const bw = bashWords(body, null);
    const bi = bashWordAt(bw, at - b.start);
    const inner = bi < 0
      ? { displayed: true }
      : bashValueUse(body, bw, dockerStages(body, bw), bi, mode, 0);
    // Un nom range dans ce sous-shell n'en sort pas.
    if (!inner.displayed) return { displayed: false, rescan: inner.rescan, body: b, names: [] };
    at = b.at;
  }
  const h = bashWordAt(words, at);
  return h < 0 ? { displayed: true, names: [] } : bashValueUse(text, words, stages, h, mode, 0);
}

// Les expansions `$NOM` / `${NOM…}` d'un intervalle du texte, y compris
// celles imbriquees dans le reste d'une forme entre accolades (`${X:-$K}`).
// Le motif est LOCAL a l'appel : la recursion reinitialiserait sinon la
// position de lecture de l'appelant, qui repartirait du debut sans fin.
const BASH_USE_RE = /\$(?:\{([#!]?)([A-Za-z_][A-Za-z0-9_]*)([^}]*)\}|([A-Za-z_][A-Za-z0-9_]*))/g;
function bashUsesIn(text, from, to) {
  const out = [];
  const span = text.slice(from, to);
  const re = new RegExp(BASH_USE_RE.source, "g");
  let m;
  while ((m = re.exec(span)) !== null) {
    const at = from + m.index;
    const end = at + m[0].length;
    const braced = m[4] === undefined;
    if (at === 0 || text[at - 1] !== "\\") {
      out.push({ name: braced ? m[2] : m[4], at, end, braced, head: braced ? m[1] : "", rest: braced ? m[3] : "" });
    }
    if (braced && m[3] && m[3].indexOf("$") !== -1) {
      for (const u of bashUsesIn(text, end - 1 - m[3].length, end - 1)) out.push(u);
    }
  }
  return out;
}

// L'expansion porte-t-elle la valeur ? `${#K}` est une longueur ; `${K:+x}`,
// `${K+x}` (et `${K:+"x"}`) rendent `x`, jamais la valeur : ni l'une ni
// l'autre ne la portent. Les autres formes (`${K:-a}`, `${K:0:4}`, `${K^}`)
// rendent la valeur quand K est posee.
function bashUseCarries(u) {
  return !u.braced || (u.head !== "#" && !/^\+|:\+/.test(u.rest));
}

// L'expansion a `at` est-elle entre guillemets SIMPLES du mot qui commence a
// `from` ? Le shell exterieur ne l'expand alors pas (litterale).
function bashSkipDouble(text, i) {
  for (let j = i + 1; j < text.length;) {
    const c = text[j];
    if (c === "\\") { j += 2; continue; }
    if (c === '"') return j + 1;
    if (c === "$" && text[j + 1] === "(") {
      const close = bashCloseParen(text, j + 1);
      if (close > j) { j = close + 1; continue; }
    }
    j += 1;
  }
  return text.length;
}
function bashSingleQuoted(text, from, at) {
  let sq = false;
  for (let i = from; i < at;) {
    const c = text[i];
    if (sq) { if (c === "'") sq = false; i += 1; continue; }
    if (c === "\\") { i += 2; continue; }
    if (c === "'") { sq = true; i += 1; continue; }
    if (c === '"') { i = bashSkipDouble(text, i); continue; }
    i += 1;
  }
  return sq;
}

// Le suivi proprement dit : une passe des mots dans l'ordre du texte. Une
// affectation d'un nom suivi range la valeur (source, ou valeur transportee
// par une expansion) ou la remplace (affectation propre : le nom cesse de la
// porter) ; `unset` la vide ; tout usage qui la porte est juge.
function bashStoredSweep(text, words, stages, stores, masked) {
  const live = new Map();
  const storeAt = new Map();
  // #6035 : noms vivants dont la valeur vient d'une lecture de jeton par gh
  // (`stores[].gh`) ; hors d'eux, le suivi general ne change pas.
  const ghLive = new Set();
  for (const s of stores) {
    if (s.at < 0) { live.set(s.name, s.at); continue; }   // l'environnement du processus
    if (!storeAt.has(s.at)) storeAt.set(s.at, []);
    storeAt.get(s.at).push(s);
  }
  // Corps de heredoc masques et le programme qui lit leur entree (`cmd`, -1
  // sans programme) : une expansion du corps arrive a ce lecteur.
  const hdReaders = [];
  for (const b of masked || []) {
    const r = bashWordBefore(words, b.op);
    hdReaders.push({ start: b.start, end: b.end, cmd: r < 0 ? -1 : bashConsumerIndex(words, r) });
  }
  const maskedReader = (at) => {
    for (const b of hdReaders) if (at >= b.start && at < b.end) return b.cmd;
    return null;
  };
  let judged = 0;
  let rescans = 0;
  let comment = false;
  let bodies = null;                  // lus une fois, au premier usage juge
  // Relit le texte avec la lecture canonique a la place de l'usage : un
  // interprete recoit la valeur, son corps decide (regles existantes).
  const rescan = (source, at, end) => {
    if (rescans >= BASH_STORED_MAX_RESCAN) return { hit: envHit("env-named") };
    rescans += 1;
    return scanCommand(source.slice(0, at) + BASH_STORED_CANONICAL + source.slice(end), "Bash", 1);
  };
  // La relecture porte sur la COMMANDE qui contient l'usage, pas sur le texte
  // entier : la valeur ne materialise que la, et relire tout le texte pour
  // chaque usage rendait le cout quadratique (29 s sur 8000 lignes).
  const rescanAt = (u, wordIdx) => {
    const s = envStageOfWord(stages, wordIdx);
    if (s < 0) return envHitOf(rescan(text, u.at, u.end));
    const items = stages[s].words;
    if (!items.length) return envHitOf(rescan(text, u.at, u.end));
    const start = items[0].w.start;
    const end = items[items.length - 1].w.end;
    if (u.at < start || u.end > end) return envHitOf(rescan(text, u.at, u.end));
    return envHitOf(rescan(text.slice(start, end), u.at - start, u.end - start));
  };
  const envHitOf = (out) => (out.hit && String(out.hit.kind || "").indexOf("env-") === 0 ? out.hit : null);
  for (let i = 0; i < words.length; i += 1) {
    const w = words[i];
    if (i > 0) {
      const gap = text.slice(words[i - 1].end, w.start);
      if (comment && /[\r\n]/.test(gap)) comment = false;
    }
    if (!comment && !w.quoted && w.value.charAt(0) === "#") { comment = true; continue; }
    if (comment) continue;
    const here = storeAt.get(w.start);
    if (here) for (const s of here) {
      if (live.has(s.name)) continue;
      live.set(s.name, s.at);
      if (s.gh) ghLive.add(s.name);   // #6035 : la valeur vient d'une lecture de jeton par gh
    }
    const am = w.quoted ? null : /^([A-Za-z_][A-Za-z0-9_]*)(\+?=)/.exec(w.value);
    if (am && bashIsAssignmentWord(words, i)) {
      // Une affectation n'affiche rien ; elle transporte la valeur ou la remplace.
      let carries = am[2] === "+=" && live.has(am[1]);
      let fromGh = carries && ghLive.has(am[1]);
      for (const u of bashUsesIn(text, w.start + am[0].length, w.end)) {
        if (!bashUseCarries(u) || bashSingleQuoted(text, w.start, u.at)) continue;
        const src = live.get(u.name);
        if (src === undefined || src >= u.at) continue;
        // #6035 : passee a gh par le prefixe d'affectation du corps, la valeur
        // ne se transporte pas dans la variable de l'affectation.
        if (ghLive.has(u.name)) {
          if (bodies === null) bodies = bashQuotedBodies(text);
          if (ghUseFeedsGh(text, bodies, u.at, u.end)) continue;
        }
        carries = true;
        fromGh = ghLive.has(u.name);
        break;
      }
      if (!here) {
        if (carries) {
          live.set(am[1], w.start);
          if (fromGh) ghLive.add(am[1]);
          else ghLive.delete(am[1]);
        } else {
          live.delete(am[1]);
          ghLive.delete(am[1]);
        }
      }
      continue;
    }
    if (!w.quoted && w.value === "unset" && bashConsumerIndex(words, i) === i) {
      for (let j = i + 1; j < words.length && !words[j].cmdPos; j += 1) {
        if (!words[j].quoted && /^[A-Za-z_][A-Za-z0-9_]*$/.test(words[j].value)) {
          live.delete(words[j].value);
          ghLive.delete(words[j].value);
        }
      }
      continue;
    }
    // `for X in …`, `read -r A X`, `mapfile -t X` : le texte remplit X ici, sauf
    // si c'est la valeur meme qu'on y range (`read K <<< "$(printenv X)"`).
    if (!w.quoted && /^(?:for|select|read|mapfile|readarray)$/.test(w.value) && bashCommandWord(words, i) === true) {
      const loop = w.value === "for" || w.value === "select";
      for (let j = i + 1; j < words.length && !words[j].cmdPos && !(loop && j > i + 1); j += 1) {
        const name = words[j].value;
        if (words[j].quoted || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) continue;
        if (!here || !here.some((s) => s.name === name)) {
          live.delete(name);
          ghLive.delete(name);
        }
      }
      continue;
    }
    if (text.slice(w.start, w.end).indexOf("$") === -1) continue;
    for (const u of bashUsesIn(text, w.start, w.end)) {
      const src = live.get(u.name);
      if (src === undefined || src >= u.at || !bashUseCarries(u)) continue;
      if (bashSingleQuoted(text, w.start, u.at)) {
        // Litterale pour ce shell : un interprete seul peut l'expandere.
        const cmd = bashConsumerIndex(words, i);
        const base = cmd < 0 ? "" : dockerBaseName(words[cmd].value);
        if (!BASH_SHELL_PROGS.has(base) && base !== "eval") continue;
      }
      judged += 1;
      if (judged > BASH_STORED_MAX_JUDGE) return envHit("env-named");
      // Un usage dans un corps de heredoc masque arrive sur l'entree du
      // LECTEUR (`cat <<EOF … $K … EOF` : cat la montre ; `curl -K -` la lit).
      const hd = maskedReader(u.at);
      if (hd !== null) {
        if (hd < 0) return envHit("env-named");
        const s = envStageOfWord(stages, hd);
        if (s >= 0 && envStageStdoutDiscarded(text, words, stages, s)) continue;
        if (BASH_DISPLAY_SINKS.has(dockerBaseName(words[hd].value))) return envHit("env-named");
        continue;
      }
      // Un usage a l'INTERIEUR d'un corps de substitution porte par le mot est
      // juge par le programme du corps (`echo "pose: $([ -n "$K" ] && echo oui)"`
      // : la valeur y est seulement testee ; un nom range dans ce sous-shell
      // n'en sort pas).
      if (bodies === null) bodies = bashQuotedBodies(text);
      const use = bashUseAt(text, words, stages, bodies, u.at, "stored");
      if (use.rescan) {
        const b = use.body;
        const hit = b
          ? envHitOf(rescan(text.slice(b.start, b.end), u.at - b.start, u.end - b.start))
          : rescanAt(u, i);
        if (hit) return hit;
        continue;
      }
      if (use.displayed) return envHit("env-named");
      for (const n of use.names || []) if (!live.has(n)) live.set(n, w.start);
    }
  }
  return null;
}

function envStageNamesOnly(prog, st) {
  if (prog === "cut") return cutKeepsFirstField(st);
  if (ENV_GREP_PROGRAMS.has(prog)) return envGrepNamesOnly(st);
  if (prog === "sed") return envSedNamesOnly(st);
  if (prog === "awk") return envAwkNamesOnly(st);
  return false;
}

// Motif d'un `grep -o` qui ne peut attraper que des NOMS : ancre en tete de
// ligne, et aucun joker qui admette le `=` (un `=`present est le dernier
// caractere : le match s'arrete a lui).
function envPatternNamesOnly(pattern) {
  let p = String(pattern);
  if (p.charAt(0) !== "^") return false;
  p = p.slice(1).replace(/\$$/, "");
  const eq = p.indexOf("=");
  if (eq !== -1) {
    if (eq !== p.length - 1) return false;
    p = p.slice(0, eq);
  }
  return !/\.|\[\^|\\[wWSD]|\\p\{|\\x2[dD]|\\175/i.test(p);
}

// `grep -c` rend un NOMBRE ; `grep -o` ne garde que le motif.
function envGrepNamesOnly(stage) {
  const vals = stage.words.map((it) => String(it.w.value));
  let count = false;
  let only = false;
  let pattern = null;
  for (let j = 1; j < vals.length; j += 1) {
    const v = vals[j];
    if (v === "--") { if (pattern === null && j + 1 < vals.length) pattern = vals[j + 1]; break; }
    if (v.indexOf("--") === 0) {
      if (v === "--count") count = true;
      else if (v === "--only-matching") only = true;
      else if (v.indexOf("--regexp=") === 0 && pattern === null) pattern = v.slice("--regexp=".length);
      else if (/^--(?:regexp|file|exclude|include|exclude-dir|max-count|after-context|before-context|context)$/.test(v)) j += 1;
      continue;
    }
    if (v.charAt(0) === "-" && v.length > 1) {
      const rest = v.slice(1);
      // Une option qui prend une valeur (`-ePATTERN`, `-fF`, `-A1`) ferme
      // l'amas : ce qui suit est sa valeur.
      const vi = rest.search(/[efABCX]/);
      const head = vi === -1 ? rest : rest.slice(0, vi);
      if (head.indexOf("c") !== -1) count = true;
      if (head.indexOf("o") !== -1) only = true;
      if (vi !== -1) {
        if (rest[vi] === "e") {
          if (pattern === null) pattern = rest.slice(vi + 1);
          if (rest.slice(vi + 1) === "") { pattern = vals[j + 1] || null; j += 1; }
        } else if (vi + 1 >= rest.length) j += 1;
      }
      continue;
    }
    if (pattern === null) pattern = v;
  }
  if (count) return true;
  if (!only || pattern === null || pattern === "") return false;
  return envPatternNamesOnly(pattern);
}

// Le mot est-il une piece d'une REDIRECTION, et non un argument ? Soit le
// descripteur colle a l'operateur (`2>/dev/null`, `1>fic`), soit la cible d'une
// entree (`env 0<fic` : l'operateur `<` ne coupe pas l'etage, la cible reste
// dans les mots).
function envIsRedirectWord(text, words, it) {
  if (/^\d$/.test(it.w.value) && /^[<>]/.test(text.slice(it.w.end, it.w.end + 1))) return true;
  const prev = words[it.idx - 1];
  const gap = prev ? text.slice(prev.end, it.w.start) : "";
  return /^[ \t]*[<>&\d]*[<>][<>&\d]*[ \t]*$/.test(gap);
}

// `grep -q` (ou `--quiet`, `--silent`) : un status de sortie seul, rien ne sort.
function envGrepQuiet(stage) {
  const vals = stage.words.map((it) => String(it.w.value));
  for (let j = 1; j < vals.length; j += 1) {
    const v = vals[j];
    if (v === "--") break;
    if (v.indexOf("--") === 0) {
      if (v === "--quiet" || v === "--silent") return true;
      continue;
    }
    if (v.charAt(0) === "-" && v.length > 1) {
      const rest = v.slice(1);
      // Meme lecture que `envGrepNamesOnly` : une option a valeur ferme l'amas.
      const vi = rest.search(/[efABCX]/);
      const head = vi === -1 ? rest : rest.slice(0, vi);
      if (head.indexOf("q") !== -1) return true;
      if (vi !== -1) {
        if (rest[vi] === "e" && rest.slice(vi + 1) === "") j += 1;
        else if (vi + 1 >= rest.length) j += 1;
      }
    }
  }
  return false;
}

// Un vidage (`env`, `printenv` nus) n'est pas un AFFICHAGE quand rien de sa
// sortie n'atteint la console -- meme doctrine que la lecture nommee
// (`envStageStdoutDiscarded`) : seul le vide n'est pas un affichage, un vrai
// fichier en est un. (1) La sortie standard de l'etage part dans le vide
// (`env > /dev/null`). (2) Le pipeline qui la porte finit dans le vide
// (`env | grep PATH >/dev/null`) ou sur un consommateur muet : `wc` (un
// nombre), `grep -q` (un status de sortie). Un etage intermediaire qui garde
// les valeurs (`tee`, sortie ecrite dans un vrai fichier) est un affichage.
// Tout le reste sort sur la console : refuse.
function envDumpOutputDiscarded(text, words, stages, s) {
  if (envStageStdoutDiscarded(text, words, stages, s)) return true;
  let last = -1;
  for (let k = s + 1; k < stages.length; k += 1) {
    const st = stages[k];
    if (!st.words.length) continue;
    const prev = words[st.words[0].idx - 1];
    if (!prev) break;
    const gap = text.slice(prev.end, st.words[0].w.start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "");
    if (gap !== "|" && gap !== "|&") break;
    // L'etage precedent n'est plus le dernier : il ne doit rien avoir garde.
    if (last !== -1 && envStageKeepsValues(text, words, stages, last)) return false;
    last = k;
  }
  if (last === -1) return false;
  const st = stages[last];
  const prog = dockerBaseName(st.words[0].w.value);
  if (prog === "wc") return true;
  if (ENV_GREP_PROGRAMS.has(prog) && envGrepQuiet(st)) return true;
  if (envStageKeepsValues(text, words, stages, last)) return false;
  return envStageStdoutDiscarded(text, words, stages, last);
}

// L'etage ecrit-il ses entrees dans un vrai fichier (`tee fic`, `> fic`) ?
// La sortie standard jetee dans le vide n'est pas une ecriture.
function envStageKeepsValues(text, words, stages, k) {
  const st = stages[k];
  if (dockerBaseName(st.words[0].w.value) === "tee") return true;
  return envStageHasFileRedirect(text, words, st) && !envStageStdoutDiscarded(text, words, stages, k);
}

// `sed` : le programme n'est fait que de SUBSTITUTIONS, sans adresse (la
// projection doit atteindre toutes les lignes), dont l'une au moins prend la
// valeur ENTIERE (`=.*`, jusqu'a la fin de ligne) avec un remplacement qui ne
// la reintroduit pas (`&`, `\1`). Seul l'espace final s'imprime : toute autre
// commande (`p`, espace-tampon, `w`, drapeau `e`) peut laisser passer la
// ligne d'origine -- refuse.
function envSedNamesOnly(stage) {
  const vals = stage.words.map((it) => String(it.w.value));
  const scripts = [];
  for (let j = 1; j < vals.length; j += 1) {
    const v = vals[j];
    if (v === "-e" || v === "--expression") { if (j + 1 < vals.length) scripts.push(vals[j + 1]); j += 1; continue; }
    if (v.indexOf("--expression=") === 0) { scripts.push(v.slice("--expression=".length)); continue; }
    if (v.charAt(0) === "-" && v.length > 1) continue;
    scripts.push(v);
  }
  return scripts.length > 0 && envSedScriptNamesOnly(scripts.join(";"));
}

// Champ d'une expression `s` : jusqu'au delimiteur `d` (echappements passes,
// classes `[…]` lues comme dans sed). Rend le champ et la position suivant son
// delimiteur (ou la fin du script).
function envSedField(s, from, d) {
  let text = "";
  let i = from;
  let cls = false;
  while (i < s.length) {
    const c = s[i];
    if (c === "\\") { text += s.slice(i, i + 2); i += 2; continue; }
    if (c === d && !cls) { i += 1; break; }
    if (c === "[" && !cls) cls = true;
    else if (c === "]" && cls) cls = false;
    if (c === "\n") break;
    text += c;
    i += 1;
  }
  return { text: text, next: i };
}

function envSedScriptNamesOnly(script) {
  const s = String(script);
  let strip = false;
  let i = 0;
  while (i < s.length) {
    if (/\s|;/.test(s[i])) { i += 1; continue; }
    if (s[i] !== "s") return false;
    const d = s[i + 1];
    if (!d || d === "\\" || d === "\n" || /\s/.test(d)) return false;
    const pat = envSedField(s, i + 2, d);
    const repl = envSedField(s, pat.next, d);
    i = repl.next;
    const flags = /^[gpIMi0-9]*/.exec(s.slice(i))[0];
    i += flags.length;
    if (i < s.length && !/\s|;/.test(s[i])) return false;
    if (repl.text.indexOf("&") !== -1 || /\\[0-9]/.test(repl.text)) return false;
    if (/^=\.\*\$?$/.test(pat.text)) strip = true;
  }
  return strip;
}

// `awk` : separateur de champs `=`, programme qui n'imprime QUE le champ 1.
function envAwkNamesOnly(stage) {
  const vals = stage.words.map((it) => String(it.w.value));
  let fs = null;
  let program = null;
  for (let j = 1; j < vals.length; j += 1) {
    const v = vals[j];
    if (v === "-F" || v === "--field-separator") { fs = vals[j + 1] || null; j += 1; continue; }
    if (v.indexOf("-F") === 0 && v.length > 2) { fs = v.slice(2); continue; }
    if (v.charAt(0) === "-" && v.length > 1) continue;
    if (program === null) program = v;
  }
  if (fs !== "=" || program === null) return false;
  const p = program.replace(/\s+/g, "");
  return /^\{?printf?\(?(?:"%s(?:\\n)?"|'%s(?:\\n)?'?)?,?\$1;?\}?$/.test(p);
}

// --- Here-documents d'un lecteur NON shell -----------------------------------
// `python - <<'EOF'`, `node <<JS`, `git commit -F - <<'MSG'`, `cat > f <<EOF` :
// le corps n'est pas du shell, et le lire comme du shell invente des refus (un
// `env` nu sur une ligne Python). Le corps n'est masque que si le lecteur est
// un interprete NON shell CONNU et qu'aucune ligne de la commande ne NOMME un
// shell (`cat <<EOF | bash`, `xargs sh`) : lecteur inconnu ou doute, le corps
// reste lu (fail-closed). Un corps que reçoit un shell reste lu.
const HD_NON_SHELL_READERS = new Set([
  "py", "nodejs", "deno", "bun", "ruby", "php", "perl", "psql", "mysql", "sqlite3", "sqlite",
  "gh", "git", "jq", "yq", "cat", "tee", "patch", "diff", "make", "cmake", "cargo", "rustc",
  "go", "java", "dotnet", "rscript", "julia", "lua", "tclsh", "awk", "sed", "sort", "uniq",
  "wc", "tr", "base64", "xxd", "openssl", "curl", "aws", "az", "gcloud", "kubectl", "helm",
  "terraform", "npm", "npx", "pip", "pip3", "uv", "poetry", "swift", "runghc", "clang", "gcc",
  "pandoc", "gpg", "redis-cli", "sqlcmd", "bq",
]);
function hdNonShellReader(base) {
  return HD_NON_SHELL_READERS.has(base) || /^python(?:3(?:\.\d+)?)?$/.test(base);
}

// Le programme de l'etage qui precede l'operateur (enveloppes, affectations,
// options et durees passes).
function heredocReaderProgram(text, from, to) {
  const frag = text.slice(from, to);
  const stg = dockerStages(frag, bashWords(frag, null));
  for (let s = stg.length - 1; s >= 0; s -= 1) {
    const items = stg[s].words;
    for (let i = 0; i < items.length; i += 1) {
      const v = items[i].w.value;
      if (v.charAt(0) === "-") continue;
      if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(v)) continue;
      if (/^\d+(?:\.\d+)?[smhd]?$/.test(v)) continue;
      const base = dockerBaseName(v);
      if (BASH_WRAPPERS.has(base)) continue;
      return base;
    }
  }
  return "";
}

function hdLineNamesShell(line) {
  for (const w of bashWords(line, null)) {
    const base = dockerBaseName(w.value);
    if (BASH_SHELL_PROGS.has(base) || base === "eval") return true;
  }
  return false;
}

// `keepExpansions` : dans un corps dont le delimiteur n'est PAS cite, le shell
// expande `$NOM` / `${NOM…}` et execute `$(…)` pour tout lecteur -- ils restent
// donc lisibles (le suivi des valeurs rangees les juge, revue ai-01 du 31/12) ; le
// reste du corps est masque. Un delimiteur cite (simple, double, antislash)
// garde un corps litteral : tout est masque. `masked` : reçoit les corps
// masques [{ start, end, op }] (`op` : offset du `<<`).
function maskNonShellHeredocs(text, keepExpansions, masked) {
  if (text.indexOf("<<") === -1) return text;
  const st = {};
  const ix = lineIndex(text);
  const chars = text.split("");
  let ln = 0;
  while (ln < ix.starts.length) {
    const lineStart = ix.starts[ln];
    const line = text.slice(lineStart, lineEnd(text, ix.starts, ln));
    // Recherche bornee a la LIGNE : un `indexOf` depuis son debut balayerait
    // la fin du texte pour chaque ligne (quadratique).
    if (line.indexOf("<<") === -1) { ln += 1; continue; }
    const span = heredocSpan(text, st, lineStart);
    if (!span) { ln += 1; continue; }
    if (span.ops.length <= HD_MAX_OPS && !hdLineNamesShell(line)) {
      let from = span.start;
      let boundary = lineStart;
      for (const op of span.ops) {
        const body = heredocBody(text, op.abs, op.m, ix, from);
        if (!body) break;
        if (hdNonShellReader(heredocReaderProgram(text, boundary, op.abs))) {
          if (masked) masked.push({ start: body.start, end: body.end, op: op.abs });
          // Les fins de ligne sont gardees : la ligne du delimiteur reste.
          const expand = keepExpansions && op.m[5] !== undefined;
          for (let i = body.start; i < body.end;) {
            const c = text[i];
            if (c === "\n" || c === "\r") { i += 1; continue; }
            if (expand && c === "\\" && text[i + 1] !== "\n" && text[i + 1] !== "\r") {
              chars[i] = " ";
              if (i + 1 < body.end) chars[i + 1] = " ";
              i += 2;
              continue;
            }
            if (expand && c === "$") {
              const m = /^[A-Za-z_][A-Za-z0-9_]*|^\{[^}\n]*\}/.exec(text.slice(i + 1, i + 65));
              if (m) { i += 1 + m[0].length; continue; }
            }
            // `$(…)` et `…` y sont EXECUTES : leur corps reste lisible aussi.
            if (expand && (c === "`" || (c === "$" && text[i + 1] === "("))) {
              const close = c === "`" ? bashCloseBacktick(text, i) : bashCloseParen(text, i + 1);
              if (close > i && close < body.end) { i = close + 1; continue; }
            }
            chars[i] = " ";
            i += 1;
          }
        }
        from = body.end;
        boundary = op.abs + op.m[0].length;
      }
    }
    ln = ix.lineAfter(span.end - 1);
  }
  return chars.join("");
}

// --- #5912 (volet `git credential`, revue ai-01 du 01/01) ------------------
// `git credential fill` / `git credential get` / `gh auth git-credential get`
// ecrivent la ligne `password=<secret>` sur la sortie standard : c'est une
// lecture de secret nommee, comme `gh auth token`. La valeur est refusee
// quand elle SORT -- vers l'ecran, vers un fichier que rien ne masque, vers
// un tuyau qui la laisse passer. Elle passe quand elle est jetee, rangee,
// reduite a un compte ou a une empreinte, ou MASQUEE (remplacee par `****`,
// un prefixe, une longueur) avant d'atteindre l'ecran.

// L'index, dans l'etage, de la commande qui LIT un credential git.
// `vals` : les valeurs de l'etage, en minuscules. Elles sont calculees UNE
// fois par etage : le calcul repete pour chaque mot etait quadratique (un
// etage de 4 000 options : 16 millions de minuscules, ~4 s sur le siege).
function gitCredentialReadIndex(vals) {
  // La lecture est cherchee dans TOUT l'etage : `gh auth git-credential get`
  // commence par `gh`, que la branche gh laisse passer (ce n'est pas une
  // lecture de jeton).
  for (let j = 0; j < vals.length; j += 1) {
    if (vals[j] === "git" && vals[j + 1] === "credential" &&
        (vals[j + 2] === "fill" || vals[j + 2] === "get")) return j;
    if (vals[j] === "gh" && vals[j + 1] === "auth" && vals[j + 2] === "git-credential" &&
        (vals[j + 3] === "get" || vals[j + 3] === "fill")) return j;
    // Les AIDES de git (`credential-store`, `credential-cache`) : leur `get`
    // ECRIT le credential enregistre sur la sortie standard (la ligne
    // `password=`) -- c'est la meme lecture de secret que `credential fill`.
    // `store` (il ecrit) et `erase` (il efface) ne l'affichent pas.
    if (vals[j] === "git" && (vals[j + 1] === "credential-store" || vals[j + 1] === "credential-cache") &&
        (vals[j + 2] === "get" || vals[j + 2] === "--get")) return j;
  }
  return -1;
}

// Un etage de tuyau qui REMPLACE la valeur par un masque (`sed`, `awk`).
function credentialStageMasks(st) {
  if (!st.words.length) return false;
  const prog = dockerBaseName(String(st.words[0].w.value).toLowerCase());
  const args = st.words.slice(1).map((it) => String(it.w.value)).join(" ");
  if (prog === "sed") {
    return /password/i.test(args) && /\bs\/?/.test(args) && /(\*+|x{3,}|redact|mask|present)/i.test(args);
  }
  if (prog === "awk") return /password/i.test(args) && /(substr|length|printf)/i.test(args);
  return false;
}

// La cible de la DERNIERE redirection de sortie standard de l'etage.
function envStageFileRedirectTarget(text, words, stages, s) {
  const st = stages[s];
  if (!st.words.length) return null;
  const span = text.slice(st.words[0].w.start, dockerStageRawEnd(text, words, stages, s));
  const re = /&>>?|\d*>>?/g;
  let m;
  let target = null;
  while ((m = re.exec(span)) !== null) {
    const op = m[0];
    // `>&2`, `2>&1` : duplication de descripteur, pas une redirection de sortie.
    if (op.charAt(op.length - 1) === "&") continue;
    const fd = /^\d+/.exec(op);
    if (fd !== null && fd[0] !== "1") continue; // `2>` : la sortie d'erreur
    const rest = span.slice(m.index + op.length);
    const tm = /^[ \t]*("[^"]*"|'[^']*'|[^\s;|&<>]+)/.exec(rest);
    if (tm) target = tm[1];
  }
  return target;
}

// Les arguments d'un `print(...)`, a un niveau : `print(k, "len", len(line))`
// n'affiche que la cle et la longueur -- c'est un masque ; `print(k, len(line),
// line)` affiche la valeur brute : ce n'est plus un masque.
function credentialPrintArgs(code) {
  const out = [];
  const re = /\bprint\s*\(/gi;
  let m;
  while ((m = re.exec(code)) !== null) {
    let depth = 1;
    let i = re.lastIndex;
    for (; i < code.length && depth > 0; i += 1) {
      const c = code.charAt(i);
      if (c === "(") depth += 1;
      else if (c === ")") depth -= 1;
    }
    const body = code.slice(re.lastIndex, i - 1);
    let d = 0;
    let cur = "";
    for (let k = 0; k < body.length; k += 1) {
      const c = body.charAt(k);
      if (c === "(" || c === "[" || c === "{") d += 1;
      else if (c === ")" || c === "]" || c === "}") d -= 1;
      if (c === "," && d === 0) { out.push(cur.trim()); cur = ""; continue; }
      cur += c;
    }
    if (cur.trim()) out.push(cur.trim());
    re.lastIndex = i;
  }
  return out;
}

// Un nom qui porte la valeur brute.
const CREDENTIAL_RAW_NAMES = /^(?:t|s|tx|txt|text|content|contents|data|line|lines|val|value|raw|secret|password)$/i;

// Un corps de programme (heredoc ou `-c`) qui lit un credential et n'en montre
// que la longueur ou le prefixe : le code se lit dans le texte BRUT -- le
// corps d'un heredoc non shell est masque dans le texte de travail.
function credentialCodeMasks(code) {
  if (!/\b(len|substr|slice)\s*\(/.test(code)) return false;
  if (!/\bsplit\s*\(/.test(code)) return false;
  // La valeur brute ne doit pas etre affichee : ni seule, ni dans une chaine.
  for (const arg of credentialPrintArgs(code)) {
    if (CREDENTIAL_RAW_NAMES.test(arg)) return false;
    if (/^f?["'][^"']*\{[^}]*\}[^"']*["']$/.test(arg)) return false;
  }
  return true;
}

// Un programme du texte qui masque un credential.
function credentialBodyMasks(text) {
  const hd = /<<-?\s*'?([A-Za-z_][A-Za-z0-9_]*)'?\r?\n([\s\S]*?)(?:\r?\n\1\b|$)/g;
  let m;
  while ((m = hd.exec(text)) !== null) {
    if (credentialCodeMasks(m[2])) return true;
  }
  const one = /\bpython3?\b[^\n]*?-c\s+(['"])([\s\S]*?)\1/g;
  while ((m = one.exec(text)) !== null) {
    if (credentialCodeMasks(m[2])) return true;
  }
  return false;
}

// La fenetre de commande qui entoure une occurrence du fichier : du dernier
// separateur (`;`, fin de ligne) au suivant. Un tuyau ne separe pas : une
// ligne de commande est une seule sequence.
function credentialCommandWindow(text, at) {
  let start = 0;
  for (let i = at - 1; i >= 0; i -= 1) {
    const c = text.charAt(i);
    if (c === ";" || c === "\n" || c === "\r") { start = i + 1; break; }
  }
  let end = text.length;
  for (let i = at; i < text.length; i += 1) {
    const c = text.charAt(i);
    if (c === ";" || c === "\n" || c === "\r") { end = i; break; }
  }
  return text.slice(start, end);
}

// Une fenetre qui relit le fichier et le masque : un compte, un prefixe, une
// longueur.
function credentialWindowMasks(win) {
  if (!win) return false;
  if (/\bgrep\b[^\n]*(?:\s-[A-Za-z]*[cq][A-Za-z]*\b|--count\b|--quiet\b)/i.test(win)) return true;
  if (/\bawk\b[^\n]*password[^\n]*(?:substr|length)/i.test(win)) return true;
  if (/\bsed\b[^\n]*password[^\n]*\bs\/?[^\n]*(?:\*+|x{3,}|redact|mask)/i.test(win)) return true;
  return false;
}

// Le fichier de sortie est masque dans la meme ligne de commande ?
function credentialFileMasked(text, base, from) {
  if (!base) return false;
  const tail = text.slice(from);
  if (tail.indexOf(base) === -1) return false; // le fichier n'est pas relu
  let at = from;
  for (;;) {
    at = text.indexOf(base, at);
    if (at === -1) break;
    if (credentialWindowMasks(credentialCommandWindow(text, at))) return true;
    at += base.length;
  }
  // Un programme (heredoc, `-c`) qui lit le fichier et n'en montre que la
  // longueur ou le prefixe.
  return credentialBodyMasks(tail);
}

// Texte de travail d'un scan Bash : continuations recollees, corps de heredoc
// d'un lecteur non shell masques (expansions conservees).
function bashWorkInfo(text) {
  const masked = [];
  return { work: maskNonShellHeredocs(joinContinuations(text, true).joined, true, masked), masked: masked };
}

// Le mot `env` ou `printenv` (frontiere de mot) : sans lui, rien a lire ici.
const HOST_ENV_WORD_RE = /(?:^|[^A-Za-z0-9_])(?:env|printenv)(?:[^A-Za-z0-9_]|$)/i;

// La lecture d'un credential git (`git credential fill`, `gh auth
// git-credential get`) : elle ecrit la ligne `password=` sur la sortie
// standard (#5912, volet pattern-glob).
const GIT_CREDENTIAL_READ_RE = /(?:^|[^A-Za-z0-9_])git(?:\.exe)?"?\s+credential\s+(?:fill|get)\b|(?:^|[^A-Za-z0-9_])gh(?:\.exe)?"?\s+auth\s+git-credential\s+(?:get|fill)\b|(?:^|[^A-Za-z0-9_])git(?:\.exe)?"?\s+credential-(?:store|cache)\s+(?:-{0,2}get)\b/i;

// `env` / `printenv` nus (Bash) : un vidage de l'environnement du processus.
// Revue ai-01 du 31/12 sur PR #6013 :
//   point 1 -- le corps d'un here-document dont le lecteur n'est PAS un shell
//     (python, node, `git commit -F -`, un fichier ecrit par `cat`) n'est pas
//     du shell : il est masque (maskNonShellHeredocs) ;
//   point 2 -- une ligne continuee (`\` + fin de ligne) est UNE commande : elle
//     est recollee avant lecture (joinContinuations) ;
//   point 3 -- la projection qui ne garde que les NOMS passe
//     (envNamesOnlyPipeline) ;
//   point 4 -- lire n'est pas afficher : une valeur NOMMEE rangee ou jetee
//     passe (bashEnvReadUse) ; rangee, elle est SUIVIE (bashStoredSweep).
// `info` : texte de travail (bashWorkInfo), null sans `env`/`printenv` dans le
// texte. Rend aussi les lectures rangees (`stores` : { nom, at }), pour le suivi.
function hostEnvStageScan(text, tool, info) {
  const out = { hit: null, doubtful: false, stores: [] };
  if (!info) return out;
  const work = info.work;
  const words = bashWords(work, null);
  const stages = dockerStages(work, words);
  for (let s = 0; s < stages.length; s += 1) {
    const items = stages[s].words;
    // L'index du credential est le meme pour tous les mots de l'etage : il est
    // calcule une fois par etage (par mot, le cout etait quadratique).
    const credIdx = tool === "Bash" ? gitCredentialReadIndex(credentialVals(items)) : -1;
    for (let t = 0; t < items.length; t += 1) {
      // `E=/usr/bin/env` est une AFFECTATION (corpus T-029), pas le programme.
      if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(items[t].w.value)) continue;
      const base = dockerBaseName(items[t].w.value);
      // #5912 (volet `git credential`, revue ai-01 du 01/01) : `git credential
      // fill` ecrit la ligne `password=` sur la sortie standard -- une lecture
      // de secret nommee, comme `gh auth token`. Jete, range, compte ou
      // empreinte : la valeur passe ; masquee (remplacee, prefixe, longueur)
      // avant d'atteindre l'ecran : elle passe aussi. Sortie a l'ecran, ou
      // vers un fichier que rien ne masque : refus.
      // La branche est lue AVANT celle de `gh` : `gh auth git-credential get`
      // est une lecture de credential, pas une lecture de jeton -- et la
      // branche de `gh` laisse passer (`continue`) ce qu'elle ne reconnait pas.
      if (tool === "Bash") {
        if (credIdx === t) {
          const posCred = bashCommandWord(words, items[t].idx);
          if (posCred === "doubt") { out.doubtful = true; continue; }
          if (!posCred) continue;
          // `--help` demande l'aide : aucun mot de passe ne sort.
          if (items.slice(t).some((it) => String(it.w.value) === "--help")) continue;
          let useCred = bashEnvReadUse(work, words, stages, s, t, info.masked, true, true);
          // #5912 (revue ai-01 du 01/01, point 4) : substitution de processus
          // (`docker login --password-stdin < <(git credential fill)`) : le
          // programme qui la consomme decide (bashProcSubKeeps).
          if (useCred.displayed) {
            const kept = bashProcSubKeeps(work, words, stages, items[t].idx);
            if (kept) useCred = kept;
          }
          if (!useCred.displayed) {
            // Jetee, rangee, passee : oui -- mais la sortie de la lecture doit
            // rester DANS la capture (`X=$(git credential fill 1>&2)` l'affiche,
            // `X=$(git credential fill | tee fic)` l'ecrit).
            const close = bashCaptureCloseAfter(work, words, items[t].idx);
            if (close >= 0 && ghReadStageLeak(work, words, stages, s, close, true)) {
              out.hit = envHit("git-credential");
              return out;
            }
            // Rangee : ses usages sont suivis (`X=$(git credential fill); echo "$X"`).
            for (const v of useCred.names || []) out.stores.push({ name: v, at: useCred.at });
            continue;
          }
          // Le tuyau qui REMPLACE la valeur par un masque.
          const nextStage = stages[s + 1];
          if (nextStage && credentialStageMasks(nextStage)) continue;
          // Le fichier : il passe si la meme ligne de commande le masque.
          const target = envStageFileRedirectTarget(work, words, stages, s);
          const baseFile = target
            ? String(target).replace(/^["']|["']$/g, "").split(/[\\/]/).pop()
            : null;
          if (baseFile && credentialFileMasked(text, baseFile, words[items[t].idx].start)) continue;
          out.hit = envHit("git-credential");
          return out;
        }
      }
      // Sous l'outil PowerShell, la lecture du jeton est jugee par scanPsEnvText
      // (projection sur `$env:GH_TOKEN`) : la syntaxe lue ici est celle de bash.
      if (tool === "Bash" && isGhProgram(items[t].w.value)) {
        // #6035 : `gh auth token` / `gh auth status --show-token` -- le jeton
        // sort sur la sortie standard de l'etage, comme `printenv <secret>`.
        // LIRE n'est pas AFFICHER : rangee, passee a un programme, comptee,
        // reduite a une empreinte ou jetee, la valeur passe. `--help` demande
        // l'aide : aucun jeton ne sort, comme `printenv --help`.
        const ghRead = ghTokenReadItems(items, t);
        if (ghRead !== "token" && ghRead !== "status") continue;
        const posGh = bashCommandWord(words, items[t].idx);
        if (posGh === "doubt") { out.doubtful = true; continue; }
        if (!posGh) continue;
        const hostGh = bashCaptureHost(work, words, items[t].idx);
        let useGh = bashEnvReadUse(work, words, stages, s, t, info.masked, true);
        // #5912 (revue ai-01 du 01/01, point 4) : substitution de processus
        // (`docker login --password-stdin < <(gh auth token)`) : le programme
        // qui la consomme decide (bashProcSubKeeps). Un etage qui reduit deja
        // la valeur (`<(gh auth token | wc -c)`) est juge par le tuyau, avant.
        if (useGh.displayed) {
          const kept = bashProcSubKeeps(work, words, stages, items[t].idx);
          if (kept) useGh = kept;
        }
        let hostUse = hostGh >= 0 ? hostGh : bashStageCaptureHost(work, words, stages, s);
        if (useGh.displayed) {
          // #6035 : l'affectation qui ouvre la substitution range la lecture.
          const store = ghHeadAssignStore(work, words, stages, s, items, hostGh);
          if (store) {
            hostUse = store.idx;
            useGh = {
              displayed: false,
              names: [store.name].concat(ghOuterAssignNames(work, words, stages, store.idx)),
              at: words[store.idx].start,
            };
          }
        }
        useGh = ghStoredUse(work, words, hostUse, useGh);
        if (!useGh.displayed) {
          // #6035 : rangee, oui -- mais la sortie de la lecture doit rester DANS
          // la capture : `X=$(gh auth token 1>&2)` l'affiche, `X=$(gh auth token |
          // tee fic)` l'ecrit, l'affectation n'en range qu'une copie. Capture
          // non fermee dans le texte : le shell n'execute rien (fin inattendue)
          // -- la fermeture, hors du texte, ne se lit pas.
          const close = bashCaptureCloseAfter(work, words, items[t].idx);
          if (close >= 0 && ghReadStageLeak(work, words, stages, s, close)) {
            out.hit = envHit("gh-token");
            return out;
          }
          for (const v of useGh.names || []) out.stores.push({ name: v, at: useGh.at, gh: true });
          continue;
        }
        out.hit = envHit("gh-token");
        return out;
      }
      if (base !== "env" && base !== "printenv") continue;
      const pos = bashCommandWord(words, items[t].idx);
      if (pos === "doubt") { out.doubtful = true; continue; }
      if (!pos) continue;
      if (base === "env") {
        let j = t + 1;
        let helpOnly = false;
        while (j < items.length) {
          const v = items[j].w.value;
          if (v === "--") { j += 1; break; }
          if (v === "--help" || v === "--version") { helpOnly = true; j += 1; continue; }
          if (v.charAt(0) === "-" && v.length > 1) {
            if (/^(?:-[uCS]|--(?:unset|chdir|split-string))$/.test(v)) j += 1;
            j += 1;
            continue;
          }
          if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(v)) { j += 1; continue; }
          // Descripteur colle a une redirection (`env 2>/dev/null`, `env 1>fic`),
          // ou cible d'une redirection (`env 0<fic`) : ni l'un ni l'autre n'est
          // la commande -- env vide.
          if (envIsRedirectWord(work, words, items[j])) { j += 1; continue; }
          break;
        }
        if (helpOnly) continue;
        if (j < items.length) continue; // une commande suit : env ne vide rien
        if (envNamesOnlyPipeline(work, words, stages, s)) continue; // noms seuls
        // La commande simple peut continuer APRES une substitution de
        // commande (`env X=$(…) cmd`) : l'etage s'arrete a la parenthese, pas
        // a la fin de la commande -- env ne vide rien (revue ai-01 du 31/12).
        if (envCommandFollowsSubstitution(work, stages[s])) continue;
        if (envDumpOutputDiscarded(work, words, stages, s)) continue; // rien ne sort
        out.hit = envHit("env-process");
        return out;
      }
      const names = [];
      let helpOnly = false;
      for (let j = t + 1; j < items.length; j += 1) {
        const v = items[j].w.value;
        if (v === "--") continue;
        if (v === "--help" || v === "--version") { helpOnly = true; continue; }
        if (v.charAt(0) === "-" && v.length > 1) continue;
        if (envIsRedirectWord(work, words, items[j])) continue;
        names.push(v);
      }
      if (helpOnly) continue;
      if (!names.length) {
        if (envNamesOnlyPipeline(work, words, stages, s)) continue;
        if (envDumpOutputDiscarded(work, words, stages, s)) continue; // rien ne sort
        out.hit = envHit("env-process");
        return out;
      }
      for (const n of names) {
        if (n.indexOf("$") !== -1 || n.indexOf("`") !== -1) {
          // Un nom calcule : sa longueur ou son empreinte ne le montrent pas.
          if (bashPipeKeepsValue(work, words, stages, s)) continue;
          out.hit = envHit("env-process");
          return out;
        }
        if (envLooksSecretName(n)) {
          // LIRE n'est pas AFFICHER (revue ai-01 du 31/12, point 4) : la valeur
          // d'un nom de secret est refusee quand elle SORT ; rangee par une
          // affectation, une boucle ou un `read`, jetee dans le vide, ou passee
          // a un autre programme, elle passe (un vrai fichier la garde : refuse).
          const use = bashEnvReadUse(work, words, stages, s, t, info.masked);
          if (!use.displayed) {
            for (const v of use.names || []) out.stores.push({ name: v, at: use.at });
            continue;
          }
          out.hit = envHit("env-named");
          return out;
        }
      }
    }
  }
  return out;
}

// Sous Bash, `"$X_TOKEN"` lit l'environnement du processus sans passer par
// `env` ni `printenv` : la meme SOURCE, posee avant le premier mot (`at` : -1).
// Un nom en MAJUSCULES seulement (une variable locale `key`, `token` n'est pas
// l'environnement) ; un nom que le texte remplit lui-meme (`for KEY in …`,
// `read KEY`) n'en est pas une ; une affectation propre l'efface dans le suivi.
// Un nom qui designe un fichier, un compte ou un plafond (`…_TOKEN_FILE`,
// `MAX_TOKENS`, `…_TOKEN_BUDGET`) ne porte pas de secret.
const BASH_ENV_USE_RE = /\$\{?([A-Z][A-Z0-9_]*)/g;
const BASH_ENV_NOT_VALUE_RE = /(?:_(?:FILE|FILES|PATH|DIR|VAULT|ID|IDS|NAME|NAMES|COUNT|LEN|LENGTH|LIMIT|BUDGET|TYPE|VERSION)|TOKENS)$/;
function bashEnvironmentReads(text) {
  const names = new Set();
  BASH_ENV_USE_RE.lastIndex = 0;
  let m;
  while ((m = BASH_ENV_USE_RE.exec(text)) !== null) {
    if (!names.has(m[1]) && !BASH_ENV_NOT_VALUE_RE.test(m[1]) && envLooksSecretName(m[1])) names.add(m[1]);
  }
  // `for X in`, `read X` : la variable est remplie par le texte a partir de LA
  // (bashStoredSweep) -- un usage qui precede montre encore la valeur heritee.
  return Array.from(names, (n) => ({ name: n, at: -1 }));
}

function scanHostEnvProgram(text, tool, d) {
  const reads = tool === "Bash" && !(d || 0) && !bashStoredBusy ? bashEnvironmentReads(text) : [];
  // #5912 (revue ai-01 du 01/01, point 3) : une CONTINUATION DE LIGNE (`gh \`
  // puis `auth token` a la ligne suivante) est une seule commande. Le
  // pre-filtre separe donc sur le texte JOINT, sans quoi la lecture du jeton
  // n'est meme pas cherchee.
  const joined = joinContinuations(text, true).joined;
  const info = reads.length || HOST_ENV_WORD_RE.test(text) || GH_TOKEN_READ_RE.test(joined) || GIT_CREDENTIAL_READ_RE.test(joined) ? bashWorkInfo(text) : null;
  const own = hostEnvStageScan(text, tool, info);
  for (const r of reads) own.stores.push(r);
  if (own.hit) return { hit: own.hit, doubtful: false };
  let doubtful = own.doubtful;
  if (tool !== "Bash" || !info) return { hit: null, doubtful: doubtful };
  const work = info.work;
  const stores = own.stores;
  const nested = [];
  const nestedSpans = [];
  const words = bashWords(work, nested, nestedSpans);
  const stages = dockerStages(work, words);
  if ((d || 0) < PS_REREAD_MAX_DEPTH) {
    // Positions des corps releves : UNE passe (les corps sont pousses dans
    // l'ordre du texte) -- un `indexOf` par corps serait quadratique.
    // #5912 (revue ai-01 du 01/01, point 2) : la position NOTEE par bashWords
    // fait foi. La retrouver par le TEXTE du corps donnerait la premiere
    // copie -- une copie dans un autre contexte, parfois sans guillemets --
    // et le verdict de celle-ci, pas celui de la copie reellement evaluee.
    const nestedAt = [];
    let cursor = 0;
    for (let k = 0; k < nested.length; k += 1) {
      const span = nestedSpans[k];
      if (span && span.start >= 0 && work.slice(span.start, span.end) === nested[k]) {
        nestedAt.push(span.start);
        cursor = span.end;
        continue;
      }
      const at = work.indexOf(nested[k], cursor);
      nestedAt.push(at);
      cursor = at === -1 ? cursor : at + nested[k].length;
    }
    for (let k = 0; k < nested.length; k += 1) {
      if (!nested[k] || !(/(?:env|printenv)/i.test(nested[k]) || GH_TOKEN_READ_RE.test(nested[k]) || GIT_CREDENTIAL_READ_RE.test(nested[k]))) continue;
      // #6035 : `$(gh auth token …)`, lecture d'un jeton sans nom de variable
      // (corps sans operateur, ou dont la lecture atteint la sortie du corps) ;
      // le mot-hote decide (range, passe, montre). #5912 : la lecture d'un
      // credential git (`"$(git credential fill)"`) se juge de meme.
      const tokenRead = bashNestedIsGhTokenRead(nested[k]) || bashNestedGhReadReaches(nested[k]);
      const kind = tokenRead ? "gh-token"
        : (bashNestedIsCredentialRead(nested[k]) || bashNestedCredentialReadReaches(nested[k])) ? "git-credential" : null;
      if (kind !== null) {
        const openGh = nestedAt[k] - (work[nestedAt[k] - 1] === "(" ? 2 : 1);
        const hostGh = bashWordAt(words, Math.max(0, openGh));
        let useGh = bashNestedUse(work, words, stages, nested[k], nestedAt[k], info.masked);
        if (useGh.displayed && hostGh >= 0) {
          // #6035 : l'affectation qui ouvre la substitution range la lecture
          // (`X=$(cd /d/x && gh auth token)` : le mot-hote ne lit pas la
          // substitution comme une lecture nue).
          const hw = words[hostGh];
          const name = ghHeadAssignName(words, stageOfWord(stages, hostGh), hostGh);
          if (name && work.charAt(hw.end) === "(" &&
              bashCloseParen(work, hw.end) >= nestedAt[k] + nested[k].length &&
              ghAssignBodyClean(work, words, hostGh)) {
            useGh = {
              displayed: false,
              names: [name].concat(ghOuterAssignNames(work, words, stages, hostGh)),
              at: hw.start,
            };
          }
        }
        useGh = ghStoredUse(work, words, hostGh, useGh);
        if (!useGh.displayed) {
          // #6035 : rangee, oui -- mais la sortie de la lecture doit rester DANS
          // la capture : `X=$(gh auth token 1>&2)` l'affiche, `X=$(gh auth token |
          // tee fic)` l'ecrit, l'affectation n'en range qu'une copie.
          if ((kind === "gh-token" ? ghBodyLeak : credentialBodyLeak)(nested[k])) return { hit: envHit(kind), doubtful: false };
          for (const v of useGh.names || []) stores.push({ name: v, at: useGh.at, gh: kind === "gh-token" });
          continue;
        }
        return { hit: envHit(kind), doubtful: false };
      }
      // LIRE n'est pas AFFICHER (revue ai-01 du 31/12, point 4) : une lecture
      // NOMMEE (`"$(printenv NOM)"`) rangee ou passee a un programme passe.
      if (bashNestedIsNamedRead(nested[k])) {
        const use = bashNestedUse(work, words, stages, nested[k], nestedAt[k], info.masked);
        if (!use.displayed) {
          for (const v of use.names || []) stores.push({ name: v, at: use.at });
          continue;
        }
        return { hit: envHit("env-named"), doubtful: false };
      }
      // Sous l'outil Bash, commande en substitution dans un mot (`"$(env)"`) :
      // relue comme la famille docker (scanContainerEnv, #5511).
      const inner = scanHostEnvProgram(nested[k], "Bash", (d || 0) + 1);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  }
  // Valeurs rangees : leurs usages sont suivis. Une relecture demandee par le
  // suivi ne le relance pas (bashStoredBusy).
  if (stores.length && !bashStoredBusy) {
    bashStoredBusy = true;
    let hit = null;
    try {
      hit = bashStoredSweep(work, words, stages, stores, info.masked);
    } finally {
      bashStoredBusy = false;
    }
    if (hit) return { hit: hit, doubtful: false };
  }
  return { hit: null, doubtful: doubtful };
}

// #5912 : orchestrateur, appele par scanCommandText apres scanDotNetReads.
function scanEnvDump(text, tool, d, frames) {
  let doubtful = false;
  if (tool === "PowerShell") {
    const ps = scanPsEnvText(text, frames);
    if (ps.hit) return { hit: ps.hit, doubtful: false };
    if (ps.doubtful) doubtful = true;
  }
  const rq = scanRegQuery(text, tool);
  if (rq.hit) return { hit: rq.hit, doubtful: false };
  if (rq.doubtful) doubtful = true;
  const he = scanHostEnvProgram(text, tool, d);
  if (he.hit) return { hit: he.hit, doubtful: false };
  if (he.doubtful) doubtful = true;
  return { hit: null, doubtful: doubtful };
}

// Classement des jetons d'une commande en cible : chemin nomme (variantes
// incluses), operande relatif au dossier d'un `cd`, forme eclatee
// `gc (Join-Path $HOME .claude settings.json)`, joker. Partage par le segment
// d'un verbe et par la lecture .NET `[System.IO.File]::ReadAllText(…)` (#5315).
// `anchors` est complete ici (segments `.claude` / `.claudish` vus dans les
// jetons) et relu par l'appelant pour `isDoubtful`.
function classifyTokens(tokens, cwd, anchors) {
  for (const tok of tokens) {
    if (!hasAnchorWord(tok)) continue;
    const segs = splitPath(normalize(tok).toLowerCase().replace(/\/+$/, "")).segs;
    if (segs.includes(".claude")) anchors.add(".claude");
    if (segs.includes(".claudish")) anchors.add(".claudish");
  }
  for (const tok of tokens) {
    for (const v of variants(tok)) {
      const hit = classifyPath(v);
      if (hit) return { hit, doubtful: false };
    }
  }
  // Operande relatif au dossier du `cd` : `cat ./settings.json` apres
  // `cd ~/.claude`, `cat ../settings.json` apres `cd ~/.claude/sub`.
  // #5643 : la cible se lit sur la QUEUE du dossier suivi, pas sur le dossier
  // entier (quadratique sur une chaine de `cd` relatifs) ; `tailOf` donne la
  // meme reponse que `classifyPath(cwd + "/" + v)`.
  if (cwd) {
    let firstGlob = -1;
    for (const tok of tokens) {
      for (const v of variants(tok)) {
        if (!isRelative(v)) continue;
        if (firstGlob < 0) firstGlob = wildcardStart(cwd);
        const hit = classifyPath(relativeTail(cwd, v, firstGlob) + "/" + v);
        if (hit) return { hit, doubtful: false };
      }
    }
  }
  // Forme eclatee (PowerShell) : gc (Join-Path $HOME .claude settings.json)
  for (const name of Object.keys(ANCHORED)) {
    const anchor = ANCHORED[name];
    if (anchors.has(anchor) && tokens.some((tok) => normalize(tok).toLowerCase() === name)) {
      return { hit: { kind: kindOf(name), name, typed: "$HOME/" + anchor + "/" + name }, doubtful: false };
    }
  }
  for (const tok of tokens) {
    const hit = classifyGlob(tok, anchors);
    if (hit) return { hit, doubtful: false };
  }
  return null;
}

function scanSegment(text, from, cwd, ctx, verbIndex, bound, cmd, quote0, resync, strings) {
  // #5439 : le debut du segment (`from`) suit toujours le verbe matche, y
  // compris quand le motif part du guillemet ouvrant (branche 2 de
  // VERB_PATTERN) : il est dans la zone PowerShell si le verbe y est. La borne
  // est incluse : le segment d'un verbe seul dans sa chaine commence au
  // guillemet fermant de celle-ci.
  const psQuoted = ctx && ctx.psQuotes && inPsZones(ctx.psQuotes, from);
  // #5809 : le lexer est celui de bash -- ni la zone cmd.exe, ni l'argument
  // cite d'une enveloppe PowerShell, ni un texte qui MENTIONNE cmd.
  const bash = Boolean(ctx && ctx.tool === "Bash" && !cmd && !psQuoted && !ctx.noComments);
  // #5331 : les etendues de chaines doubles lues depuis l'origine sont celles
  // du lecteur bash. Sous l'outil Bash, le texte EST une commande bash : un
  // guillemet ferme la chaine que le lecteur a ouverte, et un guillemet dans le
  // corps d'un here-document (litteral) n'en ferme aucune -- dans la zone
  // cmd.exe comme hors d'elle. Hors de cet outil, le lecteur a plat reste seul.
  const end = segmentEnd(
    text,
    from,
    bound === undefined ? text.length : bound,
    cmd,
    quote0,
    psQuoted,
    resync,
    bash,
    ctx && ctx.tool === "Bash" ? strings : undefined
  );
  const raw = text.slice(from, end);
  // La redirection tous flux (`*>`) n'est reconnue que sous l'outil
  // PowerShell, et la ou PowerShell est le lexer (cf. topLevelMap). Le
  // retrait precede le collage : il n'ote qu'un `*`, jamais une continuation.
  // Un verbe nourri par un pipeline garde son `*` (c'est un joker, pas une
  // redirection) et un segment qui porte une virgule n'est pas touche
  // (`Get-Content .env,x.txt *> journal` lit les DEUX fichiers).
  const strip =
    ctx && ctx.top && raw.indexOf(",") === -1 && !(ctx.fed && ctx.fed[verbIndex]);
  const stripped = strip ? stripRedirectSpecs(raw, from, ctx.top, text) : { seg: raw, stars: 0 };
  const seg = stripped.seg;
  // L'operande du segment : ce qui precede le premier `>` top-level, la ou le
  // joker `*` de `*>` etait.
  const op = strip ? operandPart(raw, from, ctx.top) : null;
  // Le segment porte un VRAI `*>` : un `*` y a ete retire (il commencait un
  // jeton). Un `>` top-level ne suffit pas : `Get-Content $f*>out.log` n'est
  // pas une redirection en vrai PowerShell — le shell cherche le fichier
  // litteral `.env*>out.log` (« Illegal characters in path » en 5.1, chemin
  // inexistant en 7.7.1, mesure 13/12) et ne lit rien ; un `*` colle a un nom
  // est un joker d'operande (verdict de `main`), pas un specificateur.
  const redirected = stripped.stars > 0;
  // Jetons du segment, et ceux de la ligne logique une fois la continuation
  // retiree : sous bash, `cat .en` + `\` + fin de ligne + `v` lit `.env` (le
  // shell colle les deux moities). Sous PowerShell un jeton coupe par un
  // backtick n'est pas colle (rien n'est lu) : la lecture collee y est un
  // sur-refus. Les deux lectures sont gardees : coller ne doit rien retirer.
  const segJoined = seg.replace(CONTINUATION_RE, "");
  // Zone cmd.exe (#5331) : le segment du verbe se lit avec les separateurs
  // de cmd.exe (TOKEN_SPLIT_CMD_RE). Et le TEXTE des commentaires n'est pas
  // retire de la zone, ni d'une commande qui MENTIONNE cmd (`ctx.noComments`) :
  // un `#` y est un argument ordinaire de la commande interne, pas un
  // commentaire -- `cmd /c "type a.txt # .env"` lit le fichier depuis
  // PowerShell 5.1, et `cmd //c "type a.txt # .env"` depuis Git Bash (mesure
  // 14/12 sur ce siege, cmd.exe 10.0.26100 : marqueur imprime). Retire, il
  // laissait la cible hors du scan : exit 0 la ou `main` refuse.
  // #5439 : dans l'argument cite d'une enveloppe PowerShell ouverte sous un
  // autre outil (Bash), PowerShell est le lexer — les commentaires s'y lisent
  // avec ses regles (bloc `<# ... #>`, cf. psQuoted calcule plus haut).
  const commentTool = psQuoted ? "PowerShell" : ctx && ctx.tool;
  const readable = (s) => (ctx && !ctx.noComments ? stripComments(s, commentTool) : s);
  // #5315, famille 3 : sous PowerShell, la virgule separe les operandes.
  const psComma = Boolean(ctx && ctx.tool === "PowerShell" && !cmd);
  // #5423 (rx#5426) : les JETONS du segment sont relus sur le texte dont les
  // accents graves d'echappement sont retires (PowerShell 5.1 : `credential` +
  // accent grave + `s.json` lit `credentials.json`), seulement s'il en reste
  // un -- sans accent grave, la relecture serait identique a la premiere. La
  // lecture des guillemets, des commentaires et des flux reste celle du texte
  // BRUT (`` `" `` y est un guillemet echappe, `` `$ `` un dollar echappe) :
  // seuls les NOMS sont recolles, la detection de verbe n'est pas rejouee.
  // Outil PowerShell SEULEMENT : sous Bash l'accent grave OUVRE une
  // substitution de commande (passe #5425), il n'echappe pas un nom -- le
  // retirer recollerait des noms que bash ne forme pas (`cat credential`s.json`
  // est une erreur de syntaxe, rien n'est lu). Un corps PowerShell ouvert
  // depuis Bash (powershell -Command '…') arrive ici avec tool === "PowerShell".
  // Volet `pattern-glob` (#5912) : le texte d'un MOTIF (`-Pattern`, operateurs
  // `-match` / `-replace`) n'est pas un operande de chemin. Il est retire du
  // segment AVANT le decoupage en jetons : sous PowerShell, le decoupage coupe
  // une chaine citee a ses `<` et `>`, et le fragment `.*` d'un motif
  // `<title>.*</title>` ressemble alors a un joker qui atteint `.env`.
  const psPatternValues = Boolean(ctx && ctx.tool === "PowerShell" && !cmd);
  const tokenLines = (s) => {
    const line = readable(psPatternValues ? psWithoutPatternValues(s) : s);
    const out = tokensOf(line, cmd, psComma);
    if (line.indexOf("`") === -1 || !ctx || ctx.tool !== "PowerShell") return out;
    const bare = stripEscapeBackticks(line).stripped;
    if (bare === line) return out;
    return out.concat(tokensOf(bare, cmd, psComma));
  };
  const segRead = readable(seg);
  const segTokens = tokenLines(seg);
  const tokens = segJoined === seg ? segTokens : segTokens.concat(tokenLines(segJoined));
  // #5573 A : sous Git Bash, des segments adjacents colles forment UN mot
  // (`cat "credential""s.json"`, `cat cred"entials.json"`, `cat 'cred'entials.json`)
  // -- TOKEN_SPLIT_RE traite le guillemet comme un separateur et ne voyait
  // qu'un fragment du nom. Les mots assemblees comme bash les ajoutent aux
  // jetons du segment (passe additive : le decoupage existant reste).
  if (ctx && ctx.tool === "Bash" && !cmd) {
    const words = bashWords(segRead);
    for (let w = 0; w < words.length; w++) if (words[w].value) tokens.push(words[w].value);
  }
  const anchors = anchorsOf(cwd);
  const tokenHit = classifyTokens(tokens, cwd, anchors);
  if (tokenHit) return tokenHit;
  // Le joker `*` de `*>` disparait du segment : le refus qu'il apportait
  // disparait avec. Si l'operande du verbe est DYNAMIQUE (sous-expression,
  // variable, tableau, bloc de script), le segment lit un ensemble CALCULE —
  // on ne peut pas dire s'il contient une cible : on refuse en dur (fail
  // closed). Mesure 12/12 (revue ai-01, item BLOQUANT 1) : sans cette regle,
  // `Get-Content (Get-ChildItem) *> journal` sortait a exit 0 la ou `main`
  // sortait a exit 2.
  // La regle ne porte QUE sur un segment qui porte un VRAI `*>` (un `*` au
  // debut d'un jeton, retire ci-dessus) : sans `*>` reel, rien n'a ete
  // affaibli, et l'operande dynamique reste ce que `main` avait deja refuse
  // (ou laisse passer).
  // L'operande est regarde des DEUX cotes de la redirection (mesure 13/12,
  // revue web1 6318973663, BLOQUANT 1) : sous PowerShell ce qui suit la
  // redirection, hors sa cible, est encore un operande du verbe.
  // `op === null` = l'operande n'a pas pu etre delimite : un separateur
  // apparent (issu d'un `$(...)`, d'un `|` de sous-expression) precede la
  // redirection. Le texte n'est pas lisible : on refuse (fail closed). Sans
  // cette branche, `isDynamicOperand(null)` levait un TypeError avale par le
  // `catch` d'entree et le hook sortait a 0 — `.env` lu (mesure 13/12,
  // verification independante, CR4/CR7).
  // EXCEPTION mesuree : la redirection n'est rattachee au verbe que si elle
  // est sur SA ligne. Un `*>` introduit apres un saut de ligne appartient a
  // l'instruction suivante et ne dit rien de l'operande de ce verbe — c'est
  // le cas `repro 7474244979` (verbe cite dans une chaine, `*>` sur la ligne
  // d'apres), que la suite epingle comme devant PASSER. Sans cette borne, le
  // `op === null` ci-dessus refusait ce cas et la suite tombait a 2 echecs.
  // La fin de ligne doit etre une fin d'INSTRUCTION (mesure 14/12, revue web1
  // 6323559684) : cherchee dans le texte brut, elle exonerait aussi celle
  // d'une sous-expression ouverte — `Get-Content "$(gci $f |` + fin de ligne +
  // `% Name)" *>&1` passait, et lisait. Hors niveau (texte inconnu), dans une
  // continuation par backtick ou dans une sous-expression `$(` ouverte, une
  // fin de ligne ne finit rien : le `*>` est celui de cette commande.
  const starAt = redirected ? stripped.at : -1;
  const redirectOnLaterLine = starAt !== -1 && instructionEndBefore(raw, from, starAt, ctx.top, ctx.sub);
  if (
    redirected &&
    ((op === null && !redirectOnLaterLine) ||
      (op !== null && isDynamicOperand(op, from, ctx.top)) ||
      isDynamicAfterRedirect(raw, from, ctx))
  ) {
    return {
      hit: { kind: "dynamic-operand", name: "operande dynamique", typed: "" },
      doubtful: false,
    };
  }
  // #5315, famille 4 : verbe d'affichage PowerShell nourri par un pipeline
  // dont un etage amont est un fournisseur de fichiers (`Get-ChildItem * |
  // Get-Content`, `gci | cat`) : le verbe sans operande lit les fichiers que
  // cet etage enumere — tout le dossier. Les fichiers ne sont pas nommes dans
  // le texte : refus en dur, comme un operande dynamique.
  if (ctx && ctx.tool === "PowerShell" && ctx.fileFed && ctx.fileFed[verbIndex]) {
    // #5331 (revue ai-01 du 30/12, point 2) : les six programmes externes
    // ajoutes le 30/12 ne lisent pas ce que le pipeline leur donne ; le nom du
    // verbe est relu sur la tete de la correspondance (`verbIndex` -> `from`).
    const fedVerb = matchedVerbName(text.slice(verbIndex, from));
    if (!PIPELINE_FED_IGNORED_RE.test(fedVerb)) {
      // #5331 : une source BORNEE (joker qui n'atteint aucun nom canonique, cle
      // de registre) et un operande qui est l'objet du pipeline : la lecture est
      // celle d'un nom que la garde autorise deja a lire explicitement.
      // `Import-Csv` : operande `$_` non exigee (source bornee exigee tout de
      // meme).
      if (
        !pipelineReadAllowed(ctx, verbIndex, tokens, cwd, anchors, fedVerb === "import-csv")
      ) {
        return {
          hit: { kind: "dynamic-operand", name: "verbe alimente par un pipeline", typed: "" },
          doubtful: false,
        };
      }
    }
  }
  return { hit: null, doubtful: tokens.some((tok) => isDoubtful(tok, anchors)) };
}

// --- #5417 : accent grave DANS le nom d'une applet (echappement PowerShell 5.1)
//
// Sous Windows PowerShell 5.1, l'accent grave est le caractere d'echappement :
// le caractere qui le suit est pris litteralement et l'accent grave DISPARAIT du
// nom resolu. Ecrit a l'interieur du nom d'une applet de lecture, il deguise le
// verbe pour la garde sans changer la commande pour le shell : `Get-Cont` +
// accent grave + `ent <cible>` lance `Get-Content` et LIT le fichier (mesure
// 14/12, myia-web2, Windows Server 2025, PowerShell 5.1 : marqueur imprime, 4
// formes lues -- `Get-Cont`ent, `G`et-Content, la forme `powershell -Command`
// quotee depuis Git Bash, et `Get-ChildIt`em | Get-Cont`ent -- sur les quatre
// tetes alors en file). Sous PowerShell 7 les memes textes sont rejetes avant
// toute lecture (l'accent grave + `e` y code le caractere Echap : le nom reste
// deguise, commande inconnue).
//
// Remede : une passe rejoue la detection de verbe sur le texte dont les accents
// graves d'echappement sont retires. Un accent grave suivi d'une fin de ligne
// est une CONTINUATION (#5287/#5291), pas un echappement de nom : il est laisse
// en place ici (sa passe dediee le traite). Seul le `` ` `` suivi d'un autre
// caractere est supprime, le caractere etant conserve tel quel.
//
// Le texte desaccentue est lu comme la passe principale lit le texte brut
// (revue po-2023 du 15/12 sur rx#5420) : meme contexte lexical, CALCULE SUR CE
// TEXTE (`lexicalContext`) -- un commentaire n'est pas une cible
// (`Get-Cont`ent package.json # .env` passe), le `*` d'une redirection `*>`
// n'est pas un joker de lecture (`Get-Cont`ent package.json *> out.log`
// passe) -- et meme borne : le segment d'un verbe s'arrete au verbe suivant
// du texte desaccentue, ce qui garde la passe lineaire en nombre de verbes.
//
// Portee et effets assumes :
//   - une applet INCONNUE qui porte un accent grave et ne lit rien reste a 0 :
//     le texte desaccentue ne forme pas un verbe de la liste, rien ne matche ;
//   - quand le VERBE est deguise, son segment est lu sur le texte desaccentue :
//     une cible deguisee elle aussi (`~/.clau` + accent grave + `de.json`) y
//     apparait intacte et est refusee. Sur-refus assume, meme classe que les
//     effets mesures de #5287 (le shell 7 ne lit pas ces formes) ;
//   - quand le verbe est INTACT, cette passe ne s'applique pas (filtre
//     `disguised` ci-dessous) : un accent grave dans la seule CIBLE
//     (`Get-Content credential` + accent grave + `s.json`, que PowerShell 5.1
//     lit) est couvert depuis #5423 (rx#5426) par `tokenLines` dans
//     `scanSegment`, qui relit les jetons du segment sur le texte desaccentue ;
//   - sous Git Bash, un `` ` `` ouvre une substitution de commande : le retrait
//     peut former un verbe que bash ne forme pas. C'est un sur-refus assume et
//     borne (il faut deja un `` ` `` colle dans le mot du verbe) -- la
//     contre-epreuve `Get-ChildIt`em <cible>` (applet inconnue) reste a 0.
//
// La passe est ADDITIVE : elle ne retire aucun verdict de la passe brute (un
// verbe intact y est deja vu), elle ne fait qu'en ajouter. Un texte sans
// accent grave d'echappement est inchange : la passe est sautee.
function stripEscapeBackticks(text) {
  const map = [];
  let out = "";
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "`") {
      const next = text[i + 1];
      // Continuation de ligne (` + LF/CRLF) : laisser en place, pas un
      // echappement de nom -- traite par la passe de continuation.
      if (next === "\n" || next === "\r" || next === undefined) {
        map.push(i);
        out += c;
        continue;
      }
      // Echappement d'un GUILLEMET ou d'un accent grave : l'accent grave
      // reste. Ce n'est pas un echappement de nom (un nom d'applet ne
      // contient aucun de ces caracteres) ; dans une chaine, `" est un
      // guillemet litteral et la chaine reste UNE chaine -- le retirer
      // fermait la chaine trop tot et deplacait commentaire et redirection
      // (revues po-2023 et web1 du 16/12 sur rx#5420).
      if (next === '"' || next === "'" || next === "`") {
        map.push(i);
        out += c;
        continue;
      }
      // #5423 (rx#5426) : un antislash JUSTE DEVANT l'accent grave disparait
      // avec lui. Depuis Git Bash, entre guillemets doubles, bash retire
      // l'antislash et PowerShell recoit l'accent grave ("Get-Content
      // credential\" + accent grave + "s.json" lit `credentials.json`). La
      // passe ne suit pas l'etat des guillemets de bash : le meme texte entre
      // simples guillemets est refuse sans rien lire (sur-refus assume).
      if (out.endsWith("\\")) {
        out = out.slice(0, -1);
        map.pop();
      }
      // Echappement : l'accent grave disparait, le caractere suivant est garde.
      continue;
    }
    map.push(i);
    out += c;
  }
  return { stripped: out, map };
}

function scanBacktickVerbs(text, cds, tool) {
  if (text.indexOf("`") === -1) return { hit: null, doubtful: false };
  const { stripped, map } = stripEscapeBackticks(text);
  if (stripped === text) return { hit: null, doubtful: false };
  // Contexte lexical du texte LU : les index de `top`/`fed` sont ceux du texte
  // desaccentue, la ou le segment est decoupe.
  const ctx = lexicalContext(stripped, tool);
  // Le `cd` aussi peut etre deguise (``c`d ~/.claude``, ``cd ~/.cl`aude``) :
  // le dossier de travail se lit AUSSI sur le texte desaccentue, la ou le
  // shell le lit (revue web1 sur la tete 5f38b857). Les `cd` du texte brut
  // restent consultes : l'union des deux ne fait que sur-refuser.
  // Meme lecture que la passe principale (`cdAnchors`, #5414 et #5593) : sans
  // elle, un `cd` coupe par une continuation donnait deux dossiers differents
  // pour un verbe intact.
  const cdsStripped = cdAnchors(stripped, ctx.noComments, tool === "PowerShell");
  const matches = [];
  VERB_RE.lastIndex = 0;
  let m;
  while ((m = VERB_RE.exec(stripped)) !== null) matches.push(m);
  let doubtful = false;
  for (let i = 0; i < matches.length; i++) {
    const jstart = matches[i].index;
    const jend = jstart + matches[i][0].length; // exclu
    // Un verbe qui porte un accent grave RETIRE dans ses lettres n'est pas vu
    // par la passe brute. On detecte une soudure d'index.
    let disguised = false;
    for (let j = jstart + 1; j < jend; j++) {
      if (map[j] !== map[j - 1] + 1) {
        disguised = true;
        break;
      }
    }
    const cwdRaw = cwdBefore(cds, map[jstart]);
    const cwdRead = cwdBefore(cdsStripped, jstart);
    // #5331 (revue ai-01 du 30/12, point 2) : sous l'outil PowerShell, `sort`
    // sans chaine cmd.exe n'est pas un lecteur -- meme regle que la passe
    // principale (`psSortIsNotReader`).
    if (tool === "PowerShell" && psSortIsNotReader(stripped.slice(jstart, jend))) continue;
    // Verbe intact sous un dossier de travail inchange : la passe brute l'a
    // deja lu, avec le meme dossier.
    if (!disguised && cwdRead === cwdRaw) continue;
    // Meme borne que la passe principale : le verbe suivant du texte lu.
    const bound = i + 1 < matches.length ? matches[i + 1].index : stripped.length;
    // L'operande est lu sur le texte DESACCENTUE (sur-refus assume pour une
    // cible deguisee). Verbe intact + cible deguisee sous un dossier
    // inchange : couvert par `tokenLines` (#5423, rx#5426).
    const res = scanSegment(stripped, jend, cwdRead, ctx, jstart, bound);
    if (res.hit) return { hit: res.hit, doubtful: false };
    if (res.doubtful) doubtful = true;
    if (disguised && cwdRaw !== cwdRead) {
      const alt = scanSegment(stripped, jend, cwdRaw, ctx, jstart, bound);
      if (alt.hit) return { hit: alt.hit, doubtful: false };
      if (alt.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful };
}

// Passe sur le texte JOINT : un verbe dont les LETTRES sont coupees par une
// continuation (#5291). La position du verbe est repliquee dans le texte
// brut, dont l'operande (le segment qui suit le verbe) est lu comme toujours.
function scanJoinedVerbs(text, cds, ctx) {
  const { joined, map } = joinContinuations(text);
  if (joined === text) return { hit: null, doubtful: false };
  const matches = [];
  VERB_RE.lastIndex = 0;
  let m;
  while ((m = VERB_RE.exec(joined)) !== null) matches.push(m);
  let doubtful = false;
  for (let i = 0; i < matches.length; i++) {
    const mm = matches[i];
    const jstart = mm.index;
    const jend = mm.index + mm[0].length; // exclu
    let split = false;
    for (let j = jstart + 1; j < jend; j++) {
      if (isGlue(map, j)) {
        split = true;
        break;
      }
    }
    // #5331 (revue ai-01 du 30/12, point 2) : sous l'outil PowerShell, `sort`
    // sans chaine cmd.exe n'est pas un lecteur -- meme regle que la passe
    // principale (`psSortIsNotReader`).
    if (ctx && ctx.tool === "PowerShell" && psSortIsNotReader(joined.slice(jstart, jend))) continue;
    // Un verbe intact dans le texte brut est deja vu par la passe principale
    // (verbe colle a un antislash de continuation ou a un backtick compris :
    // les deux sont dans la regarde de VERB_RE).
    if (!split) continue;
    const last = map[jend - 1]; // derniere lettre du verbe, dans le texte brut
    if (last === undefined) continue;
    // Meme borne que la passe principale : le segment s'arrete au verbe
    // suivant du texte joint (replique dans le texte brut).
    const bound = i + 1 < matches.length ? map[matches[i + 1].index] : text.length;
    const res = scanSegment(text, last + 1, cwdBefore(cds, map[jstart]), ctx, map[jstart], bound);
    if (res.hit) return { hit: res.hit, doubtful: false };
    if (res.doubtful) doubtful = true;
  }
  return { hit: null, doubtful };
}

// #5331 : la zone cmd.exe (voir CMD_TYPE_RE). Un `type` suivi de l'antislash
// n'est un verbe que la ou cmd.exe est mentionne. La zone est relue sur le
// texte JOINT (continuations retirees) : le mot `cmd` comme le verbe peuvent
// y etre coupes par une continuation ; la position du verbe est repliquee
// dans le texte brut, dont l'operande est lu comme toujours. Un verbe intact
// du texte joint ramene au meme index, donc au meme segment, que la passe
// brute : le relire ne change rien.
// `ctx` (PR #5308) : la zone lit la redirection `*>` comme la passe principale
// -- la ou PowerShell est le lexer (`cmd /c type *>&2`, outil PowerShell : le
// joker du flux n'est pas un operande de cmd.exe). Entre les guillemets de
// l'argument de cmd, PowerShell n'est pas le lexer : rien n'y est retire.
function scanCmdType(text, cds, ctx) {
  const { joined, map } = joinContinuations(text);
  const rawZone = CMD_MENTION_RE.test(text);
  const joinedZone = joined !== text && CMD_MENTION_RE.test(joined);
  if (!rawZone && !joinedZone) return { hit: null, doubtful: false };
  let doubtful = false;
  let m;
  if (rawZone) {
    CMD_TYPE_RE.lastIndex = 0;
    while ((m = CMD_TYPE_RE.exec(text)) !== null) {
      // Ce que la regle a consomme AVANT le verbe (groupe 1 = le verbe).
      const before = m[0].slice(0, m[0].length - m[1].length);
      const res = scanSegment(
        text,
        m.index + m[0].length,
        cwdBefore(cds, m.index),
        ctx,
        m.index,
        undefined,
        true,
        openerOf(before)
      );
      if (res.hit) return { hit: res.hit, doubtful: false };
      if (res.doubtful) doubtful = true;
    }
  }
  if (joinedZone) {
    CMD_TYPE_RE.lastIndex = 0;
    while ((m = CMD_TYPE_RE.exec(joined)) !== null) {
      const jend = m.index + m[0].length; // exclu : derniere lettre du verbe
      const last = map[jend - 1];
      if (last === undefined) continue;
      const before = m[0].slice(0, m[0].length - m[1].length);
      const res = scanSegment(
        text,
        last + 1,
        cwdBefore(cds, map[m.index]),
        ctx,
        map[m.index],
        undefined,
        true,
        openerOf(before)
      );
      if (res.hit) return { hit: res.hit, doubtful: false };
      if (res.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful };
}

// #5416 : le circonflexe dans le mot d'un programme externe (zone cmd.exe,
// meme mention `cmd` que scanCmdType). Un verbe SANS circonflexe est deja vu par
// la passe principale ou la passe jointe : il est saute ici, pour que cette
// passe ne change que les formes qu'elle apporte. La position est rejouee dans
// le texte brut sur la passe jointe, comme dans scanCmdType.
function scanCmdCaret(text, cds, ctx) {
  const { joined, map } = joinContinuations(text);
  const rawZone = CMD_MENTION_RE.test(text);
  const joinedZone = joined !== text && CMD_MENTION_RE.test(joined);
  if (!rawZone && !joinedZone) return { hit: null, doubtful: false };
  let doubtful = false;
  let m;
  if (rawZone) {
    CMD_CARET_VERB_RE.lastIndex = 0;
    while ((m = CMD_CARET_VERB_RE.exec(text)) !== null) {
      if (m[1].indexOf("^") === -1) continue;
      const before = m[0].slice(0, m[0].length - m[1].length);
      const res = scanSegment(
        text,
        m.index + m[0].length,
        cwdBefore(cds, m.index),
        ctx,
        m.index,
        undefined,
        true,
        openerOf(before)
      );
      if (res.hit) return { hit: res.hit, doubtful: false };
      if (res.doubtful) doubtful = true;
    }
  }
  if (joinedZone) {
    CMD_CARET_VERB_RE.lastIndex = 0;
    while ((m = CMD_CARET_VERB_RE.exec(joined)) !== null) {
      if (m[1].indexOf("^") === -1) continue;
      const jend = m.index + m[0].length; // exclu : derniere lettre du verbe
      const last = map[jend - 1];
      if (last === undefined) continue;
      const before = m[0].slice(0, m[0].length - m[1].length);
      const res = scanSegment(
        text,
        last + 1,
        cwdBefore(cds, map[m.index]),
        ctx,
        map[m.index],
        undefined,
        true,
        openerOf(before)
      );
      if (res.hit) return { hit: res.hit, doubtful: false };
      if (res.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful };
}

// #5418 : la meme zone, pour les programmes EXTERNES de la liste suivis d'un
// separateur colle et d'un blanc (CMD_EXT_RE). Calquee sur scanCmdType : le
// segment du programme se lit depuis la fin du blanc, avec les separateurs de
// cmd.exe, depuis la position BRUTE du programme, et le guillemet qui ouvrait
// l'argument de cmd (quote0).
// Deux decisions que le separateur laisse au shell EXTERIEUR, pas a cmd.exe :
// - le point-virgule colle, HORS des guillemets du shell exterieur, coupe ce
//   shell : le programme ne recoit pas la suite, rien n'est lu (mesure 17/12,
//   bash et PowerShell). Il n'est pris que dans un guillemet -- colle au
//   programme (`cmd /c "cat; x"`) ou ouvert plus tot (`cmd /c "cmd /c cat; x"`,
//   lu) -- ou derriere un antislash de bash (`cat\; x`).
// - l'antislash colle au separateur n'est un echappement que hors guillemets
//   de bash : `cat\; x` y lit ; entre guillemets il parvient a cmd.exe, qui
//   cherche le programme `cat\` (mesure 17/12 : non lu).
// Le segment d'un programme s'arrete au programme suivant : meme raison que
// la passe principale (cf. scanCommand) -- O(texte) par programme sinon.
function scanCmdExternal(text, cds, ctx) {
  const { joined, map } = joinContinuations(text);
  const rawZone = CMD_MENTION_RE.test(text);
  const joinedZone = joined !== text && CMD_MENTION_RE.test(joined);
  if (!rawZone && !joinedZone) return { hit: null, doubtful: false };
  let doubtful = false;
  const run = (source, raw) => {
    const matches = [];
    CMD_EXT_RE.lastIndex = 0;
    let m;
    while ((m = CMD_EXT_RE.exec(source)) !== null) matches.push(m);
    // Le guillemet du shell exterieur encore ouvert a un index du TEXTE BRUT,
    // lu depuis le debut du texte (comme segmentEnd le ferme : antislash ou
    // backtick dans un guillemet double). Les index croissent d'un programme
    // au suivant : l'etat n'avance qu'une fois par passe.
    let qi = 0;
    let quote = null;
    const outerQuoteAt = (index) => {
      const stop = index === undefined ? 0 : Math.min(index, text.length);
      while (qi < stop) {
        const c = text[qi];
        qi += 1;
        if (quote === '"') {
          if (c === "\\" || c === "`") qi += 1; // \" (bash), `" (PowerShell)
          else if (c === '"') quote = null;
        } else if (quote === "'") {
          if (c === "'") quote = null;
        } else if (c === '"' || c === "'") quote = c;
        else if (c === "\\" || c === "`") qi += 1;
      }
      return quote;
    };
    for (let i = 0; i < matches.length; i++) {
      const mm = matches[i];
      const prefix = mm[1];
      const program = mm[2];
      const suffix = mm[3];
      const escaped = mm[4] === "\\";
      const sep = mm[5];
      const body = prefix.length + program.length + suffix.length + sep.length + (escaped ? 1 : 0);
      // Ce que la regle a consomme AVANT le prefixe du programme.
      const before = mm[0].slice(0, mm[0].length - body);
      const start = raw ? mm.index : map[mm.index];
      const last = raw ? mm.index + mm[0].length - 1 : map[mm.index + mm[0].length - 1];
      const sepStart = raw ? mm.index + mm[0].length - sep.length : map[mm.index + mm[0].length - sep.length];
      if (start === undefined || last === undefined) continue;
      const quote0 = openerOf(before);
      const outer = quote0 !== null ? quote0 : outerQuoteAt(sepStart);
      if (escaped && outer !== null) continue;
      if (!escaped && sep.indexOf(";") !== -1 && outer === null) continue;
      const next = i + 1 < matches.length ? matches[i + 1].index : undefined;
      const bound = next === undefined ? undefined : raw ? next : map[next];
      const res = scanSegment(text, last + 1, cwdBefore(cds, start), ctx, start, bound, true, quote0);
      if (res.hit) return res.hit;
      if (res.doubtful) doubtful = true;
    }
    return null;
  };
  if (rawZone) {
    const hit = run(text, true);
    if (hit) return { hit, doubtful: false };
  }
  if (joinedZone) {
    const hit = run(joined, false);
    if (hit) return { hit, doubtful: false };
  }
  return { hit: null, doubtful };
}


// Le guillemet qui ouvrait l'argument du verbe : la position de commande en
// accepte un, et la regle l'a consomme. Null quand le verbe n'est pas entre
// guillemets. `before` : ce que la regle a consomme avant le verbe (sa regarde
// ne consomme rien).
function openerOf(before) {
  let k = before.length - 1;
  while (k >= 0 && /\s/.test(before[k])) k -= 1;
  return k >= 0 && (before[k] === '"' || before[k] === "'") ? before[k] : null;
}

// `cd <dossier> && cat <nom nu>` : le separateur ouvre un segment neuf, donc
// l'ancre portee par l'argument du `cd` n'est jamais vue par le segment du
// verbe — la forme passe ET n'est pas comptee, le residu est invisible pour la
// mesure 7 jours (revue ai-01 08:05Z). Un agent qui se place dans `~/.claude`
// avant de lire est la forme accidentelle la plus plausible : la derniere
// ancre vue sur un `cd`/`pushd`/`Set-Location` est reportee sur les segments
// suivants, et n'est qu'une ancre — le nom nu doit encore figurer comme
// operande d'un verbe d'affichage pour refuser.
// Le `cd` porte le meme jeu de positions que le verbe (#5315) : un `cd` dans un
// bloc (`& { cd ~/.claude; type settings.json }`) ou apres un mot-cle de bash
// (`then cd ~/.claude`) porte l'ancre, sans quoi la cible relative passait.
// Un commentaire de bloc PowerShell ferme avant le `cd` tient la meme position
// (#5397) : `<# c #> cd <dossier .claude> ; Get-Content settings.json` lit le
// fichier (mesure 16/12, PowerShell 5.1 et 7.6.10, dossier `.claude` de fixture
// au chemin absolu, marqueur synthetique) alors que l'ancre n'etait pas vue.
// Le meme prefixe borne (BLOCK_COMMENT) est donc lu ici, entre le separateur et
// le mot-cle.
// La derniere branche est un SAUT (aucun groupe capture) : un separateur suivi
// de sa suite d'espacements, quand aucun `cd` ne suit — meme raison et meme
// mesure que pour VERB_RE (une suite d'espacements se parcourait une fois par
// caractere qui peut ouvrir une commande).
// Residu mesure (revue du 12/12) : seul le mot `cd` etait lu, son premier mot
// suivant pris pour le dossier ; `Push-Location`, `cd --`, `cd -L`, `cd -Path`,
// `cd -LiteralPath` et `Set-Location -Path ~/.claude` ne portaient pas l'ancre.
// #5593 : `push-location` est un mot lu, et des parametres nommes sont sautes
// avant l'operande -- mesures 21/12 sur ce siege, PowerShell 5.1 et 7, fixture
// synthetique, marqueur seul imprime ; chacune LISAIT le fichier et sortait a 0 :
// `Push-Location .claude; type settings.json`, `cd -Path .claude; type
// settings.json`, `cd -LiteralPath .claude; type settings.json`,
// `Set-Location -Path .claude; type settings.json`, `cd -- .claude; type
// settings.json`, `cd -L .claude; type settings.json`, `cd -Path:.claude; type
// settings.json`, `cd -Li .claude; type settings.json`, `push-location .claude;
// type settings.json`, `pushd -Path .claude`, `sl -Path .claude`.
// `-Pa` seul est ambigu (Path/PassThru) et ne lit pas ; tout `-mot` suivi d'un
// blanc (ou `-mot:` colle) est donc saute comme un parametre : sur-refus assume
// pour `cd -Pa .claude` et `cd -Path -LiteralPath .claude` (mesures : non lus).
// Un dossier dont le nom commence par `-mot ` serait aussi saute.
// Sous bash, `cd -L .claude` et `cd -P .claude` lisent aussi (options de bash) ;
// `pushd`/`push-location` avec options n'y lisent pas : sur-refus assume.
// `chdir` en est sorti (#5414) : c'est un alias de PowerShell, comme `cd` et
// `sl` (mesure 21/12 sur ce siege, 5.1 et 7 : `chdir .claude; type
// settings.json` LIT). Sous bash ce n'est pas une commande : rien n'est lu,
// sur-refus assume.
// `cdEvents` ignore deja un match sans operand.
const CD_PS_OPT = String.raw`(?:--\s+|-[A-Za-z][\w.]*(?::\s*|\s+))`;
const CD_RE = new RegExp(
  String.raw`(?:(?:^|[${VERB_SEP}]|\$\(|${PS_ASSIGN})\s*${BLOCK_COMMENT}(?:${VERB_KEYWORD}\s+)?(?:cd|chdir|pushd|set-location|sl|push-location)(?:\.exe)?\s+(?:${CD_PS_OPT})*(?:"([^"]*)"|'([^']*)'|([^\s|;&<>()]+)))` +
  // branche de saut : voir le commentaire au-dessus (String.raw : `\s` reste `\s`)
  String.raw`|(?:[${VERB_SEP}]\s*)`,
  "gi"
);

// #5363 : le commutateur `/d` de cmd.exe change aussi de lecteur. Pris pour le
// dossier, il perdait l'ancre : `cmd /c "cd /d .claude && type settings.json"`
// LIT le fichier (mesure 14/12, ce siege, marqueur synthetique) et sortait a 0.
// Le dossier est donc celui qui suit le commutateur -- dans une commande qui
// MENTIONNE cmd seulement : ailleurs `/d` est un dossier comme un autre
// (PowerShell : `cd /d .claude; type settings.json` echoue sur le second
// argument, rien n'est lu). `cd /d` seul reste un dossier.
// Dans la zone, un `cd` ouvre aussi un segment derriere le GUILLEMET de
// l'argument de cmd : `cmd /c "cd .claude && type settings.json"` LIT le
// fichier (mesure 14/12) et perdait l'ancre de la meme facon. Le guillemet de
// FIN reste dans l'argument (`cmd /c "cd .claude"` : dossier `.claude"`, sans
// ancre) -- le verbe est alors hors de l'argument de cmd et lit le dossier du
// shell exterieur (mesure : rien n'est lu).
//
// #5414 : dans la zone, le mot du changement de dossier se lit comme cmd.exe
// le lit lui-meme (mesure 21/12 sur ce siege -- cmd.exe 10.0.17763,
// PowerShell 5.1 et 7, Git Bash, fixture synthetique, marqueur seul imprime).
// Chacune de ces formes LIT le fichier et sortait a 0 :
//   - `chdir`, alias cmd.exe de `cd`, avec le meme commutateur : `chdir
//     .claude`, `chdir /d .claude` (l'issue) ;
//   - le commutateur COLLE au mot : `chdir/d .claude`, `cd/d .claude` ;
//   - un CIRCONFLEXE avant une lettre du mot, ou en tete : `c^hdir .claude`,
//     `^chdir .claude`, `c^h^d^i^r .claude`, `c^d /d .claude`, `p^ushd
//     .claude` ; devant la barre du commutateur : `cd^/d .claude`,
//     `chdir ^/d .claude` ; devant un blanc : `cd^ /d .claude`,
//     `chdir ^ .claude` ;
//   - la virgule, le point-virgule et le signe egal, separateurs d'arguments
//     de la commande interne : `chdir=.claude`, `chdir,.claude`, `chdir;.claude`,
//     `chdir= .claude`, `chdir ^= .claude`.
// Ne lisent RIEN (mesure 21/12, cmd.exe 10.0.17763.9487 et 10.0.26300, cmd
// direct, PowerShell 5.1 et 7, marqueur seul imprime) et restent hors regle :
// `^^chdir .claude` (circonflexe litteral, commande inconnue) ; `cd^n/d
// .claude` (un circonflexe devant une lettre SOUDE : commande inconnue) ;
// `cd^^.claude` (le circonflexe litteral reste dans l'operande) ; `cd
// /d^claude` (circonflexe colle apres le commutateur : le dossier garde le
// circonflexe, sans ancre) ; `cd /d=.claude`, `chdir /d,.claude` (apres le
// commutateur, seuls des blancs separent le dossier : il est lu colle
// `=.claude` / `,.claude`, sans ancre) ; `cd/d. .claude`, `chdir /d..claude`,
// `chdir /d. .claude` (le premier jeton apres le commutateur ne porte pas
// l'ancre) ; `chdir "^.claude"`, `cd ".cl^aude"` (entre guillemets, le
// circonflexe est litteral).
// #5593 (suite de #5414) : quatre familles de la zone cmd LISAIENT et sortaient
// a 0, mesurees le 21/12 sur ce siege (cmd.exe 10.0.17763.9487, cmd direct,
// PowerShell 5.1 et 7, Git Bash, fixture synthetique, marqueur seul imprime) :
//   - le SEPARATEUR entre le mot et le dossier est facultatif : `cd.claude`,
//     `cd^.claude`, `chdir^.claude`, `chdir ^.claude`, `c^d^.claude`,
//     `pushd^.claude` (les quatre premiers etaient dits « non lus » par la
//     premiere mesure de #5414, qui portait un point double) ;
//   - le CIRCONFLEXE est decode dans l'operande non cite (cmd.exe l'efface
//     devant tout caractere) : `.cla^ude`, `.cl^aude`, `.claude^`, `cd
//     ^.claude`, `cd /d^.claude`, `chdir ^.cl^aude` ;
//   - le commutateur `/d` peut porter un circonflexe avant la barre et/ou
//     devant le `d` (`/^d`, `^/^d`, `/^d^ `) et n'exige plus de blanc derriere :
//     `cd /d.claude`, `cd /d.claude\sub && cd .. && type settings.json`,
//     `cd /d.claude\sub && type ..\settings.json` LISENT ;
//   - un mot suivi directement de son operande n'est plus confondu avec un mot
//     plus long (`cdd`) : borne `(?![A-Za-z0-9_])` apres le mot.
// `set-location` et `sl` restent lus dans la zone, comme avant.
// Sur-refus assume : `pushd /d.claude` ne lit pas (mesure) mais est refuse
// comme `pushd /d .claude` l'etait deja.
const cmdWord = (word) => word.split("").map((letter) => "\\^?" + letter).join("");
// Separateurs d'arguments de cmd.exe, ou un circonflexe suivi de l'un d'eux ou
// de la barre du commutateur.
const CD_CMD_SEP = String.raw`(?:[\s,;=]|\^(?=[\s,;=/]))+`;
// Le commutateur `/d` : au plus un circonflexe devant la barre et devant le `d`.
const CD_CMD_SWITCH = String.raw`\^?\/\^?d`;
// Derriere le commutateur, seuls des blancs (ou un circonflexe suivi d'un
// blanc) separent le dossier.
const CD_CMD_SWITCH_SEP = String.raw`(?:\s|\^(?=\s))+`;
const CD_CMD_RE = new RegExp(
  String.raw`(?:(?:^|[${VERB_SEP}]|\$\(|${PS_ASSIGN})\s*(?:${VERB_KEYWORD}\s+)?(?:${cmdWord("chdir")}|${cmdWord("cd")}|${cmdWord("pushd")}|set-location|sl|push-location)(?:\.exe)?(?![A-Za-z0-9_])(?:${CD_CMD_SEP})?(?:${CD_CMD_SWITCH}(?:${CD_CMD_SWITCH_SEP})?)?(?:"+([^"]*)"+|'([^']*)'|([^\s|;&<>()]+)))` +
  String.raw`|(?:[${VERB_SEP}]\s*)`,
  "gi"
);

// Les `cd`/`pushd`/`Set-Location` de la commande, DANS L'ORDRE. Deux formes
// mesurees par Hermes le 03/12 22:49Z sur la tete `b5439973` demandent l'ordre
// et le dossier, pas seulement l'ancre :
//   - un operande relatif n'etait pas resolu contre le dossier du `cd`
//     (`cd ~/.claude && cat ./settings.json`, `cd ~/.claude/sub && cat ../settings.json`
//     restaient a exit 0), le produit des deux correctifs tombant entre les deux ;
//   - une ancre portee par un `cd` PRECEDE d'une sortie de dossier refusait a tort
//     (`cd ~/.claude && cd /tmp && cat settings.json` -> 2).
// `cmdZone` (#5363) : la commande MENTIONNE cmd -- le commutateur `/d` y est lu
// (CD_CMD_RE).
// `map` (#5414) : la carte du texte JOINT (joinContinuations). Quand elle est
// donnee, `text` est ce texte joint et l'index rendu est celui du texte BRUT.
function cdEvents(text, cmdZone, map) {
  const out = [];
  const re = cmdZone ? CD_CMD_RE : CD_RE;
  re.lastIndex = 0;
  let prevDir = null;
  let oldDir = null; // dossier d'AVANT le dernier changement : cible de `cd -`
  let m;
  while ((m = re.exec(text)) !== null) {
    let arg = m[1] || m[2] || m[3] || "";
    if (!arg) continue;
    // #5593 : dans la zone cmd.exe, un circonflexe NON CITE est efface par
    // cmd.exe devant tout caractere (`cd .cla^ude` LIT, mesure 21/12) ; entre
    // guillemets, il reste litteral (`cd ".cl^aude"` : non lu).
    if (cmdZone && m[3] !== undefined) arg = arg.replace(/\^([\s\S]?)/g, "$1");
    // #5593 : `cd -` (bash, pwsh 7 : `Set-Location -` / `Push-Location -`)
    // revient au dossier d'AVANT le dernier changement. Mesure 21/12 :
    // `cd .claude; cd ..; cd -; type settings.json` LIT sous pwsh 7 (non lu
    // sous PowerShell 5.1) ; `Push-Location .claude; Pop-Location;
    // Push-Location -; type settings.json` LIT sous pwsh 7 ; `cd .claude;
    // cd ..; cd +; type settings.json` ne lit pas. Sans dossier precedent (ou
    // apres un `Pop-Location`, non suivi), l'evenement est saute et le dossier
    // courant reste le dernier connu. Dans la zone cmd, `cd -` viserait un
    // dossier nomme `-` : meme lecture, sur-refus assume.
    let dir;
    if (arg === "-") {
      if (oldDir === null) continue;
      dir = oldDir;
    } else {
      dir = normalize(arg).replace(/\/+$/, "");
      // Un argument relatif se resout contre le dossier du `cd` PRECEDENT, comme
      // le fait le shell : `cd ~/.claude/sub && cd .. && cat settings.json` lit
      // `~/.claude/settings.json`. Sans resolution, `cwdBefore` ne gardait que le
      // dernier `cd` (`..`, sans ancre) et la garde laissait passer, sans ligne
      // UNPARSED (revue ai-01 08:02Z sur la tete 18636b46).
      if (prevDir !== null && isRelative(dir)) dir = normalize(prevDir + "/" + dir).replace(/\/+$/, "");
    }
    out.push({ index: map ? map[m.index] : m.index, dir });
    oldDir = prevDir;
    prevDir = dir;
  }
  return out;
}

// #5414 : les changements de dossier se lisent sur le texte JOINT des que la
// commande porte une continuation de ligne -- meme principe que scanJoinedVerbs
// pour le verbe. Le texte joint voit TOUS les `cd`, intacts ou coupes, et tient
// la chaine des dossiers relatifs d'un seul tenant ; l'index rendu est celui du
// texte brut. Mesure 21/12 en Git Bash (fixture synthetique) -- LISENT :
//   - `c` + antislash + fin de ligne + `d .claude && cat settings.json`,
//   - `cd` + antislash + fin de ligne + ` .claude && cat settings.json`,
//   - `cd .cl` + antislash + fin de ligne + `aude && cat settings.json`,
//   - `cmd //c "ch` + antislash + fin de ligne + `dir .claude && type
//     settings.json"`.
// Une continuation CITEE dans une chaine garde son guillemet dans l'operande
// (`.claude'`, sans ancre) : `echo 'cd` + antislash + fin de ligne + `
// .claude' && cat settings.json` passe (mesure : rien n'est lu). Couts
// assumes (mesure : rien n'est lu) : `ch` + antislash + fin de ligne + `dir
// ..` sous bash, ou le meme mot coupe par un backtick en script PowerShell --
// le texte joint y voit un `chdir` que le shell ne lance pas.
// #5593, famille 1 : sous PowerShell, un guillemet precede d'un backtick dans
// une chaine est un guillemet echappe : `cmd /c "chdir `".claude`" && type
// settings.json"` LIT le fichier (mesure 21/12, PowerShell 5.1 et 7, marqueur
// seul imprime) ; idem `cd`, `cd /d` et le dossier a guillemets doubles
// (`chdir `"`".claude`"`"`). Le backtick devant un guillemet est retire avant
// la lecture de la zone cmd ; la carte rend l'index du texte brut (composee
// avec celle de joinContinuations). Mesure : `chdir `'.claude`'` (guillemet
// simple) ne lit pas -- seul `"` est decode. Sous bash, le backtick n'echappe
// pas un guillemet : pas de decodage.
function decodeBacktickQuotes(text) {
  if (text.indexOf('`"') === -1) return null;
  const map = [];
  let out = "";
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "`" && text[i + 1] === '"') {
      i += 1;
      map.push(i);
      out += '"';
      continue;
    }
    map.push(i);
    out += text[i];
  }
  return { text: out, map };
}
function cdAnchors(text, cmdZone, ps) {
  const { joined, map } = joinContinuations(text);
  if (ps && cmdZone) {
    const dec = decodeBacktickQuotes(joined);
    if (dec) return cdEvents(dec.text, cmdZone, dec.map.map((i) => map[i]));
  }
  return joined === text ? cdEvents(text, cmdZone) : cdEvents(joined, cmdZone, map);
}

// #5589 : les passes de la zone cmd.exe (ci-dessous) lisent le dossier de
// travail sur le texte brut et le texte joint (cdAnchors). Elles doivent AUSSI
// consulter celui du texte dont les accents graves d'echappement sont retires
// -- scanBacktickVerbs le fait pour les verbes nus (`c`d .claude; cmd /c "type
// settings.json"` lit et refusait deja), pas pour les verbes de la zone cmd
// (`c`d .claude; cmd /c "c^at settings.json"`, `t^ype`, `cat,` : LISENT, mesures
// 22/12 par ai-01 et repro du 22/12 sur ce siege, outil PowerShell). Les index
// rendus sont ceux du texte brut (carte de stripEscapeBackticks). Additif,
// meme convention que scanBacktickVerbs : l'union ne fait que sur-refuser.
function cdAnchorsStripped(text, tool) {
  if (text.indexOf("`") === -1) return [];
  const { stripped, map } = stripEscapeBackticks(text);
  if (stripped === text) return [];
  const ctxS = lexicalContext(stripped, tool);
  return cdAnchors(stripped, ctxS.noComments, tool === "PowerShell").map((ev) => ({
    index: map[ev.index] === undefined ? ev.index : map[ev.index],
    dir: ev.dir,
  }));
}

// Le dossier de travail effectif AVANT le verbe : le DERNIER `cd` qui le
// precede. `null` = aucun — le nom nu n'est alors ancre par rien.
function cwdBefore(events, verbIndex) {
  let dir = null;
  for (const ev of events) if (ev.index < verbIndex) dir = ev.dir;
  return dir;
}

function anchorsOf(dir) {
  const out = new Set();
  if (!dir) return out;
  const segs = splitPath(dir.toLowerCase()).segs;
  if (segs.includes(".claude")) out.add(".claude");
  if (segs.includes(".claudish")) out.add(".claudish");
  return out;
}

// Un operande sans racine (`settings.json`, `./settings.json`, `../x`) se
// resout contre le dossier du `cd`, comme le fait le shell.
function isRelative(tok) {
  return !/^(?:[~$]|\/|[A-Za-z]:[\\/])/.test(tok);
}

// #5643 : queue du dossier suivi dont un operande relatif peut dependre.
// Contexte : `#5643 -- guard-credential-read : temps quadratique quand une
// commande enchaine des cd relatifs`. Une chaine de N `cd` relatifs construit un
// dossier suivi de N segments (`cdEvents` resout chaque relatif contre le
// precedent) ; `classifyPath(cwd + "/" + v)` repliait et decoupait ce dossier ENTIER
// pour chaque jeton de chaque verbe (N verbes x ~3 jetons x N segments).
// Seuls le dernier segment et son parent decident : il suffit de la queue.
// `need` = nombre de `..` de l'operande + 2 ; on remonte les segments du dossier
// depuis la fin -- un segment `..` eleve le besoin d'un cran, un segment ordinaire
// l'abaisse d'un cran, vide et `.` ne comptent pas (path.posix.normalize les
// ignore). On s'arrete quand le besoin est couvert, sauf si le segment a gauche
// est un `..` (il consommerait le premier segment retenu) ; un joker du dossier
// doit rester dans la queue (`firstGlob`, calcule une fois par appel), car le test
// `/[*?]/` de classifyPath regarde le texte replie : un joker laisse dans le
// prefixe coupe ferait passer une cible que l'expression entiere refusait.
// Moins de segments que le besoin : le dossier entier, comme avant. Le champ
// `typed` d'un refus porte la queue au lieu du dossier entier -- personne ne le
// lit.
function dotsOf(v) {
  let n = 0;
  for (let i = v.indexOf(".."); i !== -1; i = v.indexOf("..", i + 2)) n += 1;
  return n;
}
function wildcardStart(dir) {
  const s = dir.indexOf("*");
  const q = dir.indexOf("?");
  if (s === -1 && q === -1) return dir.length;
  return s === -1 ? q : q === -1 ? s : Math.min(s, q);
}
function tailOf(dir, need, firstGlob) {
  let p = dir.length;
  for (;;) {
    if (p === 0) return dir;
    const i = dir.lastIndexOf("/", p - 1);
    const seg = dir.slice(i + 1, p);
    if (seg === "..") need += 1;
    else if (seg !== "" && seg !== ".") need -= 1;
    if (need <= 0 && i + 1 <= firstGlob) {
      const j = dir.lastIndexOf("/", i - 1);
      const left = dir.slice(j + 1, i);
      if (left !== "..") return dir.slice(i + 1);
    }
    p = i < 0 ? 0 : i;
  }
}
// Queue du dossier suivi dont depend `v` : `relativeTail(...) + "/" + v` donne
// la meme reponse que `cwd + "/" + v` dans classifyPath.
function relativeTail(cwd, v, firstGlob) {
  return tailOf(cwd, dotsOf(v) + 2, firstGlob);
}

// Forme `--option=.env` : le chemin est aussi considere sans son prefixe d'option.
// Forme `-Param:valeur` (PowerShell, `Get-Content -Path:credentials.json *>
// journal`) : meme lecture — la valeur du parametre est un chemin, le prefixe
// ne l'est pas. Mesure 12/12 (revue ai-01, item BLOQUANT 2) : cette forme
// sortait a exit 0 sur la tete, ou le joker de `*>` avait ete retire et
// qu'aucune variante ne voyait plus la valeur.
// La valeur est lue SANS condition : le regard « a l'air d'un chemin »
// laissait passer `-LiteralPath:credentials.json` (BLOQUANT 2 de la revue
// web1 du 13/12) — un nom de fichier nu ne commence ni par `.`, ni par `~`.
// PORTEE (mesure 13/12, meme revue, MAJEUR et temoin en shell reel) : la
// forme est lue dans TOUTE commande d'un verbe d'affichage, redirection ou
// pas. Limitee a la commande redirigee, elle rouvrait `Get-Content -Path:.env`
// (lecture reelle, PowerShell 5.1 et 7.7.1) que la tete refusait par effet de
// bord. Un parametre n'est pas un chemin quand sa valeur n'est jamais lue
// comme telle : un MOTIF RECHERCHE (`-Pattern` : `Select-String -Pattern:.env
// journal` cherche la chaine, il ne lit pas le fichier — refus neuf, MAJEUR)
// ou un nom a ECARTER (`-Exclude` : `Get-Content -Exclude:.env x.txt` ne lit
// pas `.env` — mesure 13/12 en shell reel). On ne sait pas, en general, quel
// parametre porte un chemin : tout autre parametre est lu avec sa valeur
// (prefixe d'abreviation compris : `-Pa:.env` est `-Path` ; `-Ex:.env` n'est
// pas exonere — une abreviation ne dit pas quel parametre elle nomme).
// `main` refuse `-Pattern .env journal` (forme a espace : la valeur est un
// jeton de plus) et laisse passer `-Pattern:.env journal` (forme collee) : la
// forme collee donne le verdict de la forme a espace, MOTIF excepte.
// La valeur d'un motif : une chaine citee, ou un mot nu. La chaine citee est
// lue comme PowerShell la lit : `''` echappe l'apostrophe, l'accent grave
// echappe le guillemet. Une chaine non terminee va jusqu'a la fin du texte.
// Le nombre de backticks consecutifs qui precedent `at` : un nombre PAIR
// laisse le guillemet FERMER la chaine (le backtick qui le precede est
// lui-meme echappe), un nombre impair l'echappe. Mesure du 01/01 (revue
// ai-01 sur rx#6062, point 3) : `"a``"` -- le guillemet suit le backtick
// echappe, il ferme.
function psBacktickRun(text, at) {
  let n = 0;
  for (let i = at - 1; i >= 0 && text[i] === "`"; i -= 1) n += 1;
  return n;
}
function psPatternValueSpan(text, i) {
  if (i >= text.length) return null;
  const c = text[i];
  if (c === "'" || c === '"') {
    let j = i + 1;
    while (j < text.length) {
      if (c === "'" && text[j] === "'") {
        if (text[j + 1] === "'") {
          j += 2;
          continue;
        }
        return { start: i, end: j + 1, quote: c };
      }
      if (c === '"') {
        // Le backtick echappe le caractere suivant : on saute les DEUX.
        if (text[j] === "`") {
          j += 2;
          continue;
        }
        if (text[j] === '"' && psBacktickRun(text, j) % 2 === 0) {
          return { start: i, end: j + 1, quote: c };
        }
      }
      j += 1;
    }
    return { start: i, end: text.length, quote: c };
  }
  let j = i;
  while (j < text.length && !/[\s|;&<>(){},]/.test(text[j])) j += 1;
  if (j === i) return null;
  return { start: i, end: j, quote: "" };
}

// Le texte d'un motif retire du segment : sa valeur n'est un operande de
// chemin dans aucun cas (le motif ne nomme aucun fichier), et le fragment
// d'un joker (`.*`) ne peut plus naitre. Le motif est remplace par un mot
// INERTE : la citation est conservee (l'equilibre des guillemets du segment
// ne bouge pas) et le reste du segment est inchange.
// PORTEE : l'outil PowerShell seulement -- sous bash, les chaines citees sont
// reassemblees (bashWords) et le motif entier ne ressemble pas a un joker.
function psWithoutPatternValues(text) {
  if (!text || text.indexOf("-") === -1) return text;
  const spans = [];
  // Revue ai-01 du 01/01 sur rx#6062, point 3 : un `-match` / `-replace` /
  // `-Pattern` ECRIT DANS UNE CHAINE n'est pas un operateur de motif --
  // `Select-String 'use -match' .env` : le nom du fichier est un operande de
  // chemin, il doit rester lisible. Le retrait parcourt donc le texte avec UN
  // etat de quotation : un operateur situe dans une chaine est ignore.
  const quotes = psStringSpans(text);
  const collect = (re) => {
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
      const opAt = m.index + m[0].length - m[1].length - 1;
      if (!psInCode(text, quotes, opAt)) continue;
      let i = m.index + m[0].length;
      if (text[i] === ":") i += 1; // forme collee `-Pattern:.env`
      while (i < text.length && (text[i] === " " || text[i] === "\t")) i += 1;
      const span = psPatternValueSpan(text, i);
      if (span) {
        spans.push(span);
        re.lastIndex = span.end;
      }
    }
  };
  collect(PS_PATTERN_PARAM_RE);
  collect(PS_PATTERN_OP_RE);
  if (!spans.length) return text;
  spans.sort((a, b) => a.start - b.start);
  let out = "";
  let last = 0;
  for (const s of spans) {
    if (s.start < last) continue; // emboitement : le premier span gagne
    out += text.slice(last, s.start);
    out += s.quote ? s.quote + "PATTERN" + s.quote : "PATTERN";
    last = s.end;
  }
  out += text.slice(last);
  return out;
}

function variants(tok) {
  const out = [tok];
  const stripped = tok.replace(/^[^=]*=(?=\.|~|\/|\$|[A-Za-z]:[\\/])/, "");
  if (stripped !== tok) out.push(stripped);
  const param = PARAM_COLON_RE.exec(tok);
  if (param && !NON_PATH_PARAM_RE.test(param[1])) out.push(tok.slice(param[0].length));
  return out;
}

// Revue 6386045218 (P2, 17/12) : le corps de chaque enveloppe PowerShell
// (`powershell … -Command <corps>`, `pwsh … -c <corps>`). Le corps est entre
// guillemets (ferme par le meme guillemet, `\"`/`''` echappes) ou, a defaut,
// court jusqu'a la fin de ligne ou au `;`.
// #5536 : la grammaire `[-/]` (celle de l'outil PowerShell) connait aussi le
// prefixe `/`. #5603 : c'est la SEULE expression de la relecture, sous les
// deux outils (familie 1, voir psEnvelopeBodies) — l'entree `dash` n'a plus
// de lecteur.
// #5525 : la relecture lit aussi l'enveloppe SANS interrupteur terminal
// (`psImplicitEnvelope`, programme powershell seulement). DEUX expressions,
// l'EXPLICITE lue en PREMIER — pas une alternance : dans une seule expression,
// l'implicite gagne a la position 0 sur une ligne qui porte pourtant une
// enveloppe explicite plus loin (`powershell -ExecutionPolicy --% Bypass ` x
// 2000 + `-Command type .env`, outil PowerShell : l'implicite avale la fin de
// ligne comme corps, la relecture y descend un segment par niveau et la borne
// PS_REREAD_MAX_DEPTH laisse la lecture a exit 0). En deux passes, les corps
// explicites sont rendus d'abord (verdicts de `main` inchanges) ; un corps
// implicite dont le depart tombe dans l'empan d'une enveloppe explicite est
// saute (ce texte est deja relu comme corps, ou n'est pas du tout un corps).
const PS_BODY_EXPLICIT_RE = new RegExp(PS_GRAMMARS.slash.envelope, "gi");
const PS_BODY_IMPLICIT_RE = new RegExp(psImplicitEnvelope("[-/]", PS_VALUE_SLASH), "gi");
// #5538 : apres `-File <script>`, tout est argument du script, rien n'est relu.
// L'etoile implicite s'arrete sur le nom du script : quand `-File` est le
// dernier interrupteur consomme, ce qui suit n'est pas une commande.
const PS_IMPLICIT_FILE_RE = new RegExp("[" + PS_SP + "]" + psFileSwitch("[-/]") + PS_SP_PLUS + "$", "i");
// Le jeton d'arret d'analyse `--%` en tete d'un jeton (collé ou non a sa
// suite), sous l'outil PowerShell seulement : il est retire, l'espace qui le
// precede est garde.
const PS_STOP_TOKEN_RE = /(^|\s)--%/g;
// #5486, revue du 19/12 (P2-1) : la relecture du corps tourne desormais sous
// les deux outils. Un corps SANS guillemets court jusqu'au `;` ou a la fin de
// ligne : `powershell -NoProfile -Command Get-Date && ` repete n fois forme un
// corps de n-1 enveloppes, relu a chaque niveau -> quadratique (3,7 s a n=1000
// et ~65 s a n=4000 sur ce siege, au-dela du timeout de 60 s du hook ;
// contraire a la RULE OF TIME et a la borne CI 2 s). La relecture est bornee a
// PS_REREAD_MAX_DEPTH niveaux : au-dela le corps n'est plus relu et le doute
// est signale (UNPARSED, le verdict ne change pas).
const PS_REREAD_MAX_DEPTH = 3;
function psEnvelopeBodies(text, tool) {
  // The extraction follows the tool's own lexer. Under bash a backslash
  // escapes a double quote inside the string (`\"`) and the body runs to the
  // closing quote; the real PowerShell lexer does not honor `\"` — the
  // string ends at the first `"` and what follows is top level. Measured
  // 11/12 (rien n'est lu sur 5.1 ni 7.7.0): `powershell -NoProfile
  // -Command "cmd /c \"type *>&2\""` under the PowerShell tool — the outer
  // lexer consumes the `*>`; re-reading an unescaped body would deny a
  // measured benign form (#5486). `''` doubles a single quote under both.
  const bashQuotes = tool !== "PowerShell";
  // #5486, review of 19/12 (P2-2). Under the PowerShell tool `--%` is the
  // stop-parsing token: the tool's lexer stops there and the engine receives
  // the rest of the line without it. Measured 19/12 on this seat (pwsh
  // 7.6.11 as the tool, 5.1.26100 and 7.6.11 as the engine, synthetic
  // fixture): `powershell -ExecutionPolicy --% Bypass -Command type
  // <target>`, `-NoProfile -ExecutionPolicy --% Bypass -Command gc
  // <target>`, `-OutputFormat --% Text -Command gc <target>` and the glued
  // `-ExecutionPolicy --%Bypass -Command type <target>` READ at exit 0 while
  // the guard stayed at 0 — the switch and its value were two tokens around
  // one the envelope did not carry. The token is deleted (a `--%` at the
  // start of a token) before the envelopes are read. Only under this tool:
  // under bash the token is an argument the engine receives, the text is not
  // rewritten. A quoted body handed over behind the token is passed by the
  // engine as a string (nothing is read, measured) and is denied here all
  // the same: the reading of the same line without the token.
  if (!bashQuotes && text.indexOf("--%") !== -1) text = text.replace(PS_STOP_TOKEN_RE, "$1");
  // #5603 family 1 (option (b) of the issue): the body re-read uses the `[-/]`
  // grammar under BOTH tools. Under bash MSYS rewrites `/Command` into a path
  // and the engine errors, but the line can cut that rewrite — measured 21/12
  // on this seat and by myia-web2 (real Git Bash + engines, synthetic fixture):
  // `MSYS_NO_PATHCONV=1 powershell /Command gc <fx>`, the `pwsh`/`/c`/`/Com`/
  // `/NoProfile`/`type` variants, `MSYS2_ARG_CONV_EXCL='*' …`, `cmd //c
  // "powershell /Command gc <fx>"` and `bash -c "export MSYS_NO_PATHCONV=1; …"`
  // all READ at exit 0 while the guard stayed at 0. Fail-closed: the bare
  // writings are over-refused too (they fail at rc=1 under MSYS anyway) — the
  // six S5536_BASH_READS_NOTHING assertions move to deny by design. Only the
  // body re-read changes: the main scan keeps the `-` grammar under bash, so a
  // bare `/path` outside an envelope stays a path. Quoting still follows the
  // tool (`bashQuotes`).
  const out = [];
  const spans = [];
  const collect = (re, explicit) => {
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (!explicit) {
        if (PS_IMPLICIT_FILE_RE.test(m[0])) continue;
        let skipTo = -1;
        for (let s = 0; s < spans.length; s++) {
          if (m.index >= spans[s][0] && m.index < spans[s][1]) {
            skipTo = spans[s][1];
            break;
          }
        }
        if (skipTo !== -1) {
          re.lastIndex = skipTo;
          continue;
        }
      }
      let i = m.index + m[0].length;
      while (i < text.length && /[\s\u0085]/.test(text[i])) i += 1;
      const q = text[i];
      if (q === '"' || q === "'") {
        let j = i + 1;
        let body = "";
        while (j < text.length && text[j] !== q) {
          if (bashQuotes && q === '"' && text[j] === "\\" && text[j + 1] === '"') {
            body += '"';
            j += 2;
            continue;
          }
          if (q === "'" && text[j] === "'" && text[j + 1] === "'") {
            body += "'";
            j += 2;
            continue;
          }
          body += text[j];
          j += 1;
        }
        out.push(body);
        re.lastIndex = j;
        if (explicit) spans.push([m.index, j]);
        continue;
      }
      let j = i;
      while (j < text.length && text[j] !== "\n" && text[j] !== "\r" && text[j] !== ";") j += 1;
      out.push(text.slice(i, j));
      re.lastIndex = j;
      if (explicit) spans.push([m.index, j]);
    }
  };
  // Les corps explicites d'abord (verdicts de `main`), l'implicite ensuite.
  // Regle de temps (revue rx#5449, 21/12, #5603) : sans interrupteur terminal
  // dans le texte, l'enveloppe EXPLICITE ne peut matcher nulle part (cf.
  // PS_SLASH_TERMINAL_RE) ; le motif etait sinon relance a chaque `powershell`
  // d'une chaine `powershell -x ` x N (2,9 s a 8000 sur ce siege). #5603 : la
  // relecture emploie la grammaire `[-/]` sous les DEUX outils — c'est son
  // interrupteur terminal a elle qui est teste ici. La passe implicite (#5525)
  // lit des enveloppes SANS interrupteur terminal : elle court toujours.
  if (PS_SLASH_TERMINAL_RE.test(text)) collect(PS_BODY_EXPLICIT_RE, true);
  collect(PS_BODY_IMPLICIT_RE, false);
  return out;
}

// --- #5468 : PowerShell lu sur l'entree standard ------------------------------
// Depuis l'outil Bash, un script PowerShell peut arriver a `powershell`/`pwsh`
// sur son ENTREE STANDARD : `echo '...' | powershell.exe -Command -`, ou un
// heredoc `powershell.exe -Command - <<'EOF' ... EOF` (et `-File -`). Ce texte
// n'est pas un argument de l'enveloppe : la zone lue pour un argument quoté
// n'ouvre rien. Scanne comme du bash, le `#` de `#>` dans `<# ... #>` ouvrait
// un commentaire de LIGNE qui avalait la cible. Ici on retrouve le texte remis
// a stdin (corps du heredoc, ou litteraux de l'etage qui alimente le `|`) et on
// le scanne avec les regles PowerShell -- le meme scan que l'outil PowerShell.
// Sans texte retrouve (fichier redirige, litteral absent), rien n'est ajoute.

// Nom du programme : mot nu (`pwsh`), nom entre guillemets (`"pwsh"`) ou chemin
// (`./pwsh`, `"C:/Program Files/.../pwsh.exe"`) -- autant de facons pour bash
// de lancer le meme binaire. Les deux dernieres formes passaient (revue ai-01
// 20/12, limite listee en P3 ; mesure po-2027 20/12). Le motif porte son
// prefixe : le caractere qui precede le nom -- blanc, separateur, `(` ou
// guillemet ouvrant --, ou le chemin qui mene a lui.
const PS_STDIN_NAME_RE = /(?:^|[\s|;&("])(?:[^\s|;&()"'<>]*[\\/])?(?:powershell|pwsh)(?:\.exe)?(?=[\s|;&)<"]|$)/gi;
// Jeton qui SE TERMINE par le nom : le nom nu, ou le dernier element d'un chemin.
const PS_STDIN_NAME_TAIL_RE = /(?:^|[\\/])(?:powershell|pwsh)(?:\.exe)?$/i;
const PS_CMD_SWITCH_RE = /^-(?:c|co|com|comm|comma|comman|command|commandwithargs|cwa)$/i;
const PS_FILE_SWITCH_RE = /^-(?:f|fi|fil|file)$/i;
const HD_OP_RE = /<<(?!<)(-?)\s*(?:'([^']*)'|"([^"]*)"|\\([^\s;|&<>]+)|([^\s;|&<>]+))/;

// Jetons qui suivent le nom dans la ligne : coupes aux separateurs de commande
// (`\r\n`, `|`, `;`, `&`, `(`, `)`), hors guillemets. Un interrupteur
// -Command/-File tranche avec son argument : `-` = stdin ; autre chose = la
// commande ou le fichier, ce qui suit n'est plus un interrupteur de powershell.
//
// Temps de lecture LINEAIRE (revue ai-01 20/12, P1 puis P1-b de la re-revue) :
// les jetons d'UNE commande -- du premier nom au separateur suivant -- sont lus
// UNE FOIS (psTokenRun) et partages par tous les noms `powershell` qu'elle
// contient ; la decision de chaque nom se lit dans un tableau suffixe. Sans
// lecture partagee, chaque nom relisait le reste de la ligne :
// `"powershell -x ".repeat(8000) + "zzz"` (112 Ko, 8000 noms) valait 20 719 ms
// sur ai-01 (1 631 ms sur `main`) et 58 701 ms sur po-2027 (4 768 ms sur
// `main`). Une borne de jetons par nom (premiere mouture) fermait ce temps mais
// se bourrait : 31 interrupteurs avant `-Command -` poussaient la paire au-dela
// (mesure ai-01 20/12). Il n'y a plus de seuil ; la borne ne garde qu'un nom
// qui n'est pas un jeton a lui seul (cite dans un litteral).
const PS_STDIN_MAX_TOKENS = 32;
const HD_OP_ALL_RE = new RegExp(HD_OP_RE.source, "g");
// #5288 (P1) : nombre maximal d'operateurs de heredoc lus par un texte. Au
// dela, le lecteur s'abstient (aucune coupe) plutot que de deviner.
const HD_MAX_OPS = 256;

// Continuation de ligne de bash : `\` en fin de ligne. Elle ne coupe ni le
// jeton ni la commande -- `pwsh -Command \<fin de ligne> -` est `-Command -`
// (revue ai-01 20/12, limite listee en P3 ; mesure po-2027 20/12 : passait).
// Rend le nombre de caracteres a sauter en `i`, 0 s'il n'y en a pas.
function lineContinuation(text, i) {
  if (text[i] !== "\\") return 0;
  if (text[i + 1] === "\r") return text[i + 2] === "\n" ? 3 : 2;
  return text[i + 1] === "\n" ? 2 : 0;
}

// Operateur d'une redirection de bash lue en `i` (`<`, `>`, ou le `&` de `&>`)
// et son descripteur (`2>&1`, `<&0`, `>&-`) : rend l'offset qui les suit. Une
// redirection n'est pas un argument : elle ne decide rien. Sa cible -- fichier
// ou delimiteur -- reste un jeton comme un autre, qui n'est pas un interrupteur.
function afterRedirectOp(text, i) {
  if (text[i] === "&") i += 1;
  while (text[i] === "<" || text[i] === ">") i += 1;
  if (text[i] === "&") {
    i += 1;
    while (/[0-9-]/.test(text[i] || "")) i += 1;
  }
  return i;
}

// Jetons lus a partir de `from`, jusqu'au separateur de commande. `max` > 0 :
// marche bornee -- au plus `max` jetons, arret des que l'argument d'un
// interrupteur -Command/-File est lu. `starts` : offset de chaque jeton ;
// `to` : offset ou la lecture s'arrete.
function psReadTokens(text, from, max) {
  const toks = [];
  const starts = [];
  let i = from;
  while (i < text.length) {
    while (i < text.length && (text[i] === " " || text[i] === "\t")) i++;
    const lc = lineContinuation(text, i);
    if (lc) {
      i += lc;
      continue;
    }
    if (i >= text.length) break;
    if (text[i] === "<" || text[i] === ">" || (text[i] === "&" && text[i + 1] === ">")) {
      i = afterRedirectOp(text, i);
      continue;
    }
    if (/[\r\n|;&()]/.test(text[i])) break;
    const at = i;
    let tok = "";
    while (i < text.length && !/[\s|;&()<>]/.test(text[i])) {
      const inTok = lineContinuation(text, i);
      if (inTok) {
        i += inTok;
        continue;
      }
      if (text[i] === '"' || text[i] === "'") {
        const q = text[i++];
        while (i < text.length && text[i] !== q) tok += text[i++];
        if (i < text.length) i++;
      } else tok += text[i++];
    }
    toks.push(tok);
    starts.push(at);
    if (!max) continue;
    if (toks.length >= max) break;
    const prev = toks[toks.length - 2];
    if (prev && (PS_CMD_SWITCH_RE.test(prev) || PS_FILE_SWITCH_RE.test(prev))) break;
  }
  return { toks, starts, to: i };
}

// Vrai si les jetons a partir de `k` decident `-` sur l'entree standard.
function psStdinFrom(toks, k) {
  for (let i = k; i + 1 < toks.length; i++) {
    if (PS_CMD_SWITCH_RE.test(toks[i]) || PS_FILE_SWITCH_RE.test(toks[i])) return toks[i + 1] === "-";
  }
  return false;
}

// Nom qui n'est pas un jeton a lui seul : marche bornee.
function psTokensStdin(text, nameEnd) {
  return psStdinFrom(psReadTokens(text, nameEnd, PS_STDIN_MAX_TOKENS).toks, 0);
}

// Jetons de la commande qui suit `from`, lus une fois. `starts` : offset de
// chaque jeton ; `k` : numero du jeton du dernier nom lu -- les noms arrivent
// par ordre croissant, il n'avance que. `stdinFrom[k]` : decision de
// psStdinFrom a partir du jeton k, par une passe inverse -- un interrupteur
// tranche, tout autre jeton herite de la decision du jeton suivant.
function psTokenRun(text, from) {
  const read = psReadTokens(text, from, 0);
  const n = read.toks.length;
  const stdinFrom = new Array(n + 1);
  stdinFrom[n] = false;
  for (let k = n - 1; k >= 0; k--) {
    stdinFrom[k] =
      PS_CMD_SWITCH_RE.test(read.toks[k]) || PS_FILE_SWITCH_RE.test(read.toks[k])
        ? read.toks[k + 1] === "-"
        : stdinFrom[k + 1];
  }
  return { to: read.to, toks: read.toks, starts: read.starts, k: 0, stdinFrom };
}

// --- Regle de temps de scanPsStdin (revue ai-01 20/12, P1 et suites mesurees
// sur po-2027, vrai hook) : chaque nom `powershell` ne lit que SA commande, et
// chaque zone est lue ou scannee UNE FOIS. ---
// Sans bornes, quatre formes etaient quadratiques (entre parentheses : le
// temps de `main` sur la meme charge) :
//   - `"powershell -x ".repeat(8000)` (112 Ko) : 58 701 ms (4 768 ms) -- les
//     jetons de la commande du nom, lus une fois (psTokenRun) ;
//   - `echo a | pwsh -c -; ` x 8000 (160 Ko) : 9 852 ms, x 16 000 : 34 410 ms
//     (301 et 426 ms) -- pipeStage repartait de 0 et la ligne de commande
//     allait jusqu'a la fin de la ligne ;
//   - `pwsh -c - <<EOF` + fin de ligne, x 8000 (128 Ko) : 4 320 ms, x 16 000 :
//     15 687 ms (293 et 371 ms) -- le delimiteur etait cherche ligne a ligne
//     depuis CHAQUE `<<` ;
//   - la meme forme fermee par un seul `EOF` final : le corps de chaque
//     heredoc imbrique etait rescanne (228 ms a 100, 838 ms a 400).
// Apres : 279, 374, 415 et 337 ms (255, 445, 256 et 235 ms).
//
// Deux trous du meme scan, fermes avec leurs temoins (mesure po-2027 20/12) :
//   - un heredoc NON FERME est execute par bash avec ce qu'il a lu
//     (avertissement `delimited by end-of-file`) : son corps est le reste du
//     texte, il est scanne ;
//   - le `&` de `2>&1` fermait l'etage amont, dont le litteral n'etait plus
//     lu : un `&` de duplication de flux ou de redirection `&>` n'est pas un
//     separateur.

// Empreinte 32 bits (FNV-1a) d'une plage de texte ou d'une chaine. Elle ne
// decide rien : la ligne trouvee par empreinte est relue et comparee.
function hashRange(text, from, to) {
  let h = 0x811c9dc5;
  for (let i = from; i < to; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

// Index des lignes d'un texte, construit UNE FOIS par passe : debut de chaque
// ligne, et pour chaque empreinte de ligne (nue, ou sans ses tabulations de
// tete -- la forme lue par `<<-`) la liste triee des numeros de lignes.
function lineIndex(text) {
  const starts = [0];
  const raw = new Map();
  const tab = new Map();
  let pos = text.indexOf("\n");
  while (pos !== -1) {
    starts.push(pos + 1);
    pos = text.indexOf("\n", pos + 1);
  }
  for (let n = 0; n < starts.length; n++) {
    const end = lineEnd(text, starts, n);
    let cut = starts[n];
    while (cut < end && text[cut] === "\t") cut++;
    for (const [map, h] of [[raw, hashRange(text, starts[n], end)], [tab, hashRange(text, cut, end)]]) {
      const list = map.get(h);
      if (list) list.push(n);
      else map.set(h, [n]);
    }
  }
  return {
    starts,
    // Premiere ligne qui commence apres `abs` (sa fin de ligne est a
    // `starts[n] - 1`) ; starts.length s'il n'y en a pas.
    lineAfter(abs) {
      let lo = 0;
      let hi = starts.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (starts[mid] <= abs) lo = mid + 1;
        else hi = mid;
      }
      return lo;
    },
    // Numero de la premiere ligne egale a `delim` (tabulations de tete
    // retirees si `dash`), de numero >= `from` ; -1 si absente.
    findLine(delim, from, dash) {
      const list = (dash ? tab : raw).get(hashRange(delim, 0, delim.length));
      if (!list) return -1;
      let lo = 0;
      let hi = list.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (list[mid] < from) lo = mid + 1;
        else hi = mid;
      }
      for (let k = lo; k < list.length; k++) {
        const n = list[k];
        let s = starts[n];
        const end = lineEnd(text, starts, n);
        if (dash) while (s < end && text[s] === "\t") s++;
        if (end - s !== delim.length) continue;
        let same = true;
        for (let j = 0; j < delim.length && same; j++) {
          same = text.charCodeAt(s + j) === delim.charCodeAt(j);
        }
        if (same) return n;
      }
      return -1;
    },
  };
}

// Fin (hors `\r` final) de la ligne `n`.
function lineEnd(text, starts, n) {
  let end = n + 1 < starts.length ? starts[n + 1] - 1 : text.length;
  if (end > starts[n] && text[end - 1] === "\r") end--;
  return end;
}

// La ligne `ln` se poursuit-elle (`\` en fin de ligne, nombre IMPAIR
// d'antislashs) ? La commande logique continue alors sur la ligne suivante.
function lineContinues(text, ix, ln) {
  const end = lineEnd(text, ix.starts, ln);
  let n = 0;
  for (let k = end - 1; k >= 0 && text[k] === "\\"; k -= 1) n += 1;
  return n % 2 === 1;
}

// Corps d'un heredoc `<<DELIM` dont l'operateur est a `abs` : lignes jusqu'a
// la ligne egale au delimiteur (tabulations de tete retirees pour `<<-`).
// Sans cette ligne, tout le reste du texte : bash execute un heredoc non
// ferme avec ce qu'il a lu (avertissement `delimited by end-of-file`, mesure
// po-2027 20/12). Null sans fin de ligne apres l'operateur. Rend aussi
// `end` : l'offset qui suit la ligne delimitrice, ou la fin du texte.
// `fromAbs` : le corps commence au plus tot a cet offset -- celui ou finit
// le corps d'un heredoc ouvert avant lui sur la meme commande (bash les lit
// dans l'ordre de leurs operateurs).
function heredocBody(text, abs, m, ix, fromAbs) {
  const dash = m[1] === "-";
  const delim = m[2] || m[3] || m[4] || m[5];
  if (!delim) return null;
  let from = ix.lineAfter(abs);
  if (fromAbs > from) from = ix.lineAfter(fromAbs - 1);
  if (from >= ix.starts.length) return null;
  const found = ix.findLine(delim, from, dash);
  if (found === -1) {
    return {
      body: text.slice(ix.starts[from]).replace(/\r\n/g, "\n"),
      start: ix.starts[from],
      end: text.length,
    };
  }
  return {
    body: text.slice(ix.starts[from], ix.starts[found]).replace(/\r\n/g, "\n"),
    start: ix.starts[from],
    end: found + 1 < ix.starts.length ? ix.starts[found + 1] : text.length,
  };
}

// Etendue des corps de heredoc ouverts sur la ligne du `<<` a `at` : du debut
// de la ligne suivante a la fin du dernier corps -- bash lit les corps dans
// l'ordre des operateurs de la commande. Null sans operateur reconnu sur la
// ligne ou sans corps. Les operateurs sont relus sur le reste de la ligne,
// hors guillemets, echappements et commentaire (revue Hermes 22/12 : le
// suivi des guillemets du scan amont lisait les corps comme du code).
function heredocSpan(text, st, at) {
  if (!st.ix) st.ix = lineIndex(text);
  const ix = st.ix;
  const ln = ix.lineAfter(at) - 1;
  const to = lineEnd(text, ix.starts, ln);
  const ops = [];
  let j = at;
  let q = null;
  while (j < to) {
    const ch = text[j];
    if (q) {
      if (q === '"' && ch === "\\") { j += 2; continue; }
      if (ch === q) q = null;
      j += 1;
      continue;
    }
    if (ch === "'" || ch === '"') { q = ch; j += 1; continue; }
    if (ch === "\\") { j += 2; continue; }
    if (ch === "#" && /[\s;|&()<>]/.test(text[j - 1])) break;
    if (ch === "<" && text[j + 1] === "<" && text[j + 2] !== "<") {
      const m = HD_OP_RE.exec(text.slice(j, to));
      if (m) {
        ops.push({ abs: j, m });
        j += m[0].length;
        continue;
      }
    }
    j += 1;
  }
  if (!ops.length || ln + 1 >= ix.starts.length) return null;
  const start = ix.starts[ln + 1];
  let end = -1;
  let from = start;
  for (const op of ops) {
    const found = heredocBody(text, op.abs, op.m, ix, from);
    if (!found) break;
    end = found.end;
    from = end;
  }
  return end > start ? { start, end, ops } : null;
}

// Etat du scan amont (voir pipeStage) : position lue, guillemet ouvert, debut
// de l'etage, dernier tuyau isole, profondeur de groupe `{ ...; }` / sous-shell
// `( ... )` ouverte (#5571), la chaine des etages du pipeline courant (pour
// remonter les relais `cat`/`tee`), par groupe ouvert l'etat du pipeline
// exterieur mis de cote (revue du 21/12) et, le nom cherche etant dans un
// corps de heredoc, les limites de ce corps (le scan y marche comme avant,
// puis reprend a sa fin).
function pipeStageState() {
  return { i: 0, q: null, stageStart: 0, upStart: -1, upEnd: -1, depth: 0, chain: [], stack: [], inherited: {}, skip: null, ix: null };
}

// Amont herite d'un groupe ouvert, par profondeur : la source que le groupe
// reçoit de l'exterieur (revue du 21/12). Un separateur ou un `||` DANS le
// groupe ne coupe pas l'entree (mesure 21/12, vrai bash) : l'amont herite de
// la profondeur courante est restaure, sans remonter au-dela (`||` d'une
// liste : la commande suivante n'a plus d'entree). Sans groupe ouvert (ou
// sans amont herite a ce niveau) : pas d'amont.
function restoreInherited(st) {
  if (st.depth > 0) {
    const inh = st.inherited[st.depth];
    if (inh) {
      st.upStart = inh.start;
      st.upEnd = inh.end;
      st.chain = inh.chain.slice();
      return;
    }
  }
  st.upStart = -1;
  st.upEnd = -1;
  st.chain = [];
}

// `{` ou `(` qui ouvre un groupe ou un sous-shell : `{` est un mot a lui seul
// (entoure d'espacements) ; `(` suit un separateur, le debut ou un `$` (une
// substitution de commande `$(...)` est comptee pour que son `)` ferme la
// bonne profondeur). Sans cette lecture, le `;` interieur a
// `{ echo '...'; } | pwsh -Command -` remettait le debut d'etage apres le
// litteral, et l'etage amont etait ` } ` (mesure 20/12 : passait).
function opensGroup(text, i) {
  const prev = i > 0 ? text[i - 1] : "";
  if (text[i] === "{") return (prev === "" || /[\s;|&(]/.test(prev)) && /[\s]/.test(text[i + 1] || "");
  if (text[i] === "(") return prev === "" || /[\s;|&($]/.test(prev);
  return false;
}

// `}` ou `)` qui ferme un groupe / sous-shell ouvert. `}` peut suivre un `;`
// colle (`{ echo x;}` est valide) ; `)` colle au mot qu'il suit (`(echo x)`).
function closesGroup(text, i) {
  const prev = i > 0 ? text[i - 1] : "";
  const next = i + 1 < text.length ? text[i + 1] : "";
  if (next !== "" && !/[\s;|&)}]/.test(next)) return false;
  if (text[i] === "}") return prev === "" || /[\s;|&(]/.test(prev);
  if (text[i] === ")") return true;
  return false;
}

// Un `&` qui n'est pas un separateur de commande : duplication de flux
// (`2>&1`, `<&0`) ou redirection `&>` de bash.
function isRedirectAmp(text, i) {
  const prev = text[i - 1];
  const next = text[i + 1];
  return prev === ">" || prev === "<" || (next !== "&" && next === ">");
}

// Etage qui alimente le `|` avant `nameIdx` (hors guillemets) : dernier `|`
// isole, debut apres le dernier separateur de commande. Null sans `|`.
// BORNE : les noms arrivent par ordre croissant, l'amont de chacun est donc
// lu UNE FOIS -- le scan repart de `st.i`, ou il s'est arrete pour le nom
// precedent, avec son etat.
function pipeStage(text, nameIdx, st) {
  while (st.i < nameIdx) {
    // Fin d'un corps de heredoc traverse (le nom cherche y etait): l'etat de
    // guillemets, la pile de groupes et l'etage reprennent comme a l'entree du
    // corps (le corps n'est pas du code). Revue Hermes 22/12 : sans saut, une
    // apostrophe du corps (`it's`) ouvrait une quote jamais fermee et le `|`
    // qui suit le corps n'etait plus vu.
    if (st.skip && st.i >= st.skip.end) {
      st.q = null;
      st.stack.length = st.skip.stackLen;
      st.depth = st.skip.depth;
      st.i = st.skip.end;
      st.stageStart = st.skip.end;
      restoreInherited(st);
      st.skip = null;
      continue;
    }
    const c = text[st.i];
    if (st.q) {
      // Chaine ANSI-C `$'...'` : l'echappement `\` y est actif (`\'` ne ferme
      // pas), contrairement a la quote simple.
      if (st.q === "$'") {
        if (c === "\\") { st.i += 2; continue; }
        if (c === "'") st.q = null;
        st.i += 1;
        continue;
      }
      if (st.q === '"' && c === "\\") { st.i += 2; continue; }
      if (c === st.q) st.q = null;
      st.i += 1;
      continue;
    }
    if (c === "$" && text[st.i + 1] === "'") { st.q = "$'"; st.i += 2; continue; }
    if (c === "'" || c === '"') { st.q = c; st.i += 1; continue; }
    if (c === "\\") { st.i += 2; continue; }
    // Commentaire `#` : en debut de mot (debut du texte ou apres un separateur
    // ou un operateur), jusqu'a la fin de la ligne -- ni guillemets, ni `|`,
    // ni `<<` n'y sont du code (revue Hermes 22/12 : une apostrophe dans un
    // commentaire desynchronisait le suivi des quotes). La fin de ligne reste
    // un separateur, traitee au tour suivant.
    if (c === "#" && (st.i === 0 || /[\s;|&()<>]/.test(text[st.i - 1]))) {
      const nl = text.indexOf("\n", st.i);
      const endC = nl === -1 ? text.length : nl;
      // Commentaire seul dans l'etage ouvert par un `|` : la ligne continue le
      // pipeline (`echo '…' | # c` puis `pwsh -Command -` en ligne suivante) --
      // l'amont est garde et la fin de ligne est consommee (mesure 23/12,
      // vrai bash : MK17/MK18/MK20 executes).
      if (st.upStart >= 0 && /^[ \t\r]*$/.test(text.slice(st.stageStart, st.i))) {
        st.stageStart = endC + 1;
        st.i = endC + 1;
        continue;
      }
      st.i = endC;
      continue;
    }
    // Heredoc `<<DELIM` (ni here-string `<<<`, ni `<<` d'un corps deja
    // traverse) : les corps commencent a la ligne suivante et se suivent dans
    // l'ordre des operateurs de la ligne. Le nom cherche est apres les corps :
    // saut direct ; dedans : marche ordinaire, puis reprise a la fin (skip).
    if (c === "<" && text[st.i + 1] === "<" && text[st.i + 2] !== "<" && !st.skip) {
      const sk = heredocSpan(text, st, st.i);
      if (sk) {
        if (nameIdx >= sk.end) {
          st.i = sk.end;
          st.q = null;
          st.stageStart = sk.end;
          restoreInherited(st);
          continue;
        }
        st.skip = { start: sk.start, end: sk.end, depth: st.depth, stackLen: st.stack.length };
        st.i += 1;
        continue;
      }
    }
    // Groupe `{ ...; }` / sous-shell `( ... )` (#5571) : le groupe ouvert met
    // de cote l'etat du pipeline courant et en ouvre un autre. Ses separateurs
    // et son `|` decoupent DANS le groupe ; le groupe ferme rend l'etat mis
    // de cote — il est un seul etage du pipeline exterieur (`{ echo '…'; } |
    // pwsh -Command -`). Un `|` interieur n'etait pas un tuyau : `( echo '…' |
    // pwsh -Command - )` passait, refuse sur `main` (revue du 21/12).
    if (c === "{" || c === "(") {
      if (opensGroup(text, st.i)) {
        st.stack.push({ stageStart: st.stageStart, upStart: st.upStart, upEnd: st.upEnd, chain: st.chain });
        st.depth += 1;
        // Revue du 21/12 (6448030280) : un groupe alimente de l'exterieur GARDE
        // l'amont herite -- `echo '…' | ( pwsh -Command - )` lit (mesure 21/12,
        // vrai bash ; `main` refusait, la tete passait). La chaine est copiee
        // pour que les `|` interieurs ne l'ecrasent pas, et l'etage du groupe
        // commence apres son ouvreur. En bash reel un `;`/`&&`/`||` DANS le
        // groupe ne coupe pas l'entree : le groupe garde son stdin (mesure
        // 21/12 : `( echo hi; pwsh -Command - )`, `( true; pwsh -Command - )`,
        // `( cat /dev/null; pwsh -Command - )` impriment le marqueur ; un `|`
        // interieur, lui, remplace l'amont par sa source -- `cat -` en relais
        // remonte la chaine heritee). Un separateur restaure donc l'amont
        // herite ; le groupe reste un seul etage du pipeline exterieur.
        st.chain = st.chain.slice();
        st.inherited[st.depth] = st.upStart >= 0 ? { start: st.upStart, end: st.upEnd, chain: st.chain } : null;
        st.stageStart = st.i + 1;
        st.i += 1;
        continue;
      }
    } else if (c === "}" || c === ")") {
      if (st.depth > 0 && closesGroup(text, st.i)) {
        const outer = st.stack.pop();
        st.depth -= 1;
        st.stageStart = outer.stageStart;
        st.upStart = outer.upStart;
        st.upEnd = outer.upEnd;
        st.chain = outer.chain;
        st.i += 1;
        continue;
      }
    }
    if (c === "\n" || c === ";" || (c === "&" && !isRedirectAmp(text, st.i))) {
      // Fin de ligne collee a un `|` (etage encore vide) : bash continue le
      // pipeline a la ligne suivante (`echo '…' |` puis `pwsh -Command -`) --
      // l'amont n'est pas coupe (mesure 23/12, vrai bash : MK14/MK19 executes).
      if (c === "\n" && st.upStart >= 0 && /^[ \t\r]*$/.test(text.slice(st.stageStart, st.i))) {
        st.stageStart = st.i + 1;
        st.i += 1;
        continue;
      }
      st.stageStart = st.i + 1;
      restoreInherited(st);
      st.i += 1;
      continue;
    }
    if (c === "|") {
      if (text[st.i + 1] === "|") {
        st.stageStart = st.i + 2;
        restoreInherited(st);
        st.i += 2;
        continue;
      }
      // `|&` (stdout et stderr dans le tuyau) : le `&` fait partie de
      // l'operateur, il n'est pas un separateur de commande.
      st.upStart = st.stageStart;
      st.upEnd = st.i;
      // Chaine des etages du pipeline courant : sert a remonter les relais
      // (`cat` sans fichier, `tee`) au-dela de l'etage colle au `|` (#5571).
      st.chain.push({ start: st.upStart, end: st.upEnd });
      st.stageStart = st.i + (text[st.i + 1] === "&" ? 2 : 1);
      st.i = st.stageStart;
      continue;
    }
    st.i += 1;
  }
  return st.upStart < 0 ? null : { start: st.upStart, text: text.slice(st.upStart, st.upEnd) };
}

// Fin de la commande courante depuis `from` : premier separateur de commande
// hors guillemets (`;`, `&`, `|`, fin de ligne), sinon la fin du texte.
function commandEnd(text, from) {
  let q = null;
  let i = from;
  while (i < text.length) {
    const c = text[i];
    if (q) {
      if (q === '"' && c === "\\") { i += 2; continue; }
      if (c === q) q = null;
      i += 1;
      continue;
    }
    if (c === "'" || c === '"') { q = c; i += 1; continue; }
    if (c === "\\") { i += 2; continue; }
    if (c === "&" && isRedirectAmp(text, i)) { i += 1; continue; }
    if (c === "\n" || c === "\r" || c === ";" || c === "&" || c === "|") break;
    i += 1;
  }
  return i;
}

// Operateurs `<<` de la commande courante, situes a ou apres `nameEnd`, dans
// l'ordre du texte ; un tableau vide s'il n'y en a pas. Plusieurs heredocs
// peuvent etre ouverts sur une meme commande (`pwsh -c - <<'A' <<'B'`) : bash
// les lit tous, dans cet ordre (revue ai-01 20/12, limite listee en P3 ;
// mesure po-2027 20/12 : seul le premier etait lu). La commande est lue UNE
// FOIS : les operateurs sont cherches au premier nom qui la demande.
function commandHeredocs(text, cmd, nameEnd) {
  if (!cmd.ops) {
    cmd.ops = [];
    const rest = text.slice(cmd.from, cmd.to);
    for (const m of rest.matchAll(HD_OP_ALL_RE)) cmd.ops.push({ abs: cmd.from + m.index, m });
  }
  const ops = [];
  for (const op of cmd.ops) if (op.abs >= nameEnd) ops.push(op);
  return ops;
}

// Litteraux quotes d'un etage (ce qu'un `echo`/`printf` fournit a stdout),
// tels que bash les ecrit (revue Hermes 22/12, P2) : quote simple = brut, ni
// variable ni echappement ; quote double = echappements resolus et variables
// etendues. Avant, les guillemets etaient retires AVANT l'extension : un `'$X'`
// ou un `\$X` etait etendu comme entre guillemets doubles, et la garde refusait
// des formes benignes qui passent sur `main`.
function quotedLiterals(seg, vars, at) {
  const out = [];
  let i = 0;
  while (i < seg.length) {
    const c = seg[i];
    if (c === "\\") { i += 2; continue; }
    if (c === "'" || c === '"') {
      const q = c;
      let j = i + 1;
      while (j < seg.length && seg[j] !== q) {
        if (q === '"' && seg[j] === "\\" && j + 1 < seg.length) j += 2;
        else j += 1;
      }
      if (j >= seg.length) break;
      const raw = seg.slice(i + 1, j);
      out.push(q === "'" ? raw : expandQuoted(raw, vars, at));
      i = j + 1;
      continue;
    }
    i++;
  }
  return out;
}

// Contenu d'un litteral quote double : `\x` -> x (echappement ; un `\$X`
// echappe reste litteral, il n'est pas etendu), `$NAME`/`${NAME}` etendus une
// fois par la derniere affectation avant `at`.
function expandQuoted(raw, vars, at) {
  let out = "";
  let i = 0;
  while (i < raw.length) {
    const c = raw[i];
    if (c === "\\" && i + 1 < raw.length) { out += raw[i + 1]; i += 2; continue; }
    if (c === "$" && vars && vars.size) {
      const ref = shellVarRefAt(raw, i);
      if (ref) {
        const val = shellVarBefore(vars, ref.name, at);
        if (val != null) { out += shellVarClip(val); i = ref.end; continue; }
      }
    }
    out += c;
    i += 1;
  }
  return out;
}

// `$NAME` / `${NAME}` commencant a `j` : { name, end } ou null.
const SHELL_VAR_AT_RE = /\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))/y;
function shellVarRefAt(s, j) {
  SHELL_VAR_AT_RE.lastIndex = j;
  const m = SHELL_VAR_AT_RE.exec(s);
  return m ? { name: m[1] || m[2], end: j + m[0].length } : null;
}

function shellVarClip(v) {
  return v.length > SHELL_VAR_MAX_LEN ? v.slice(0, SHELL_VAR_MAX_LEN) : v;
}

// Mots d'un etage amont, guillemets retires : ce que `echo`/`printf` impriment.
// `echo gc .env` ou `echo Get-Content '<# x #>' .env` nourrit PowerShell d'un
// verbe et d'une cible qu'aucun litteral ne porte a eux deux, et les verbes
// `gc`/`type` ne sont pas des verbes d'affichage de bash (mesure po-2027
// 20/12 : passaient sur `main` et sur les deux tetes de la PR). Un verbe qui
// est ARGUMENT d'un programme n'est pas lu par le scan ; c'est pourquoi
// l'appelant retire le programme et scanne les arguments seuls.
// Variables (revue Hermes 22/12, P2) : etendues comme bash, seulement en mot
// nu et entre guillemets doubles ; un `$X` echappe ou entre quote simple reste
// litteral. Sans `vars` (relayStage : nom du programme seul), pas d'extension.
function stageWords(seg, vars, at) {
  const out = [];
  let buf = "";
  let i = 0;
  while (i < seg.length) {
    const c = seg[i];
    if (c === " " || c === "\t") {
      if (buf) out.push(buf);
      buf = "";
      i += 1;
      continue;
    }
    if (c === "\\") {
      if (i + 1 < seg.length) buf += seg[i + 1];
      i += 2;
      continue;
    }
    if (c === "'" || c === '"') {
      const q = c;
      let j = i + 1;
      while (j < seg.length && seg[j] !== q) {
        if (q === '"' && seg[j] === "\\" && j + 1 < seg.length) j += 2;
        else j += 1;
      }
      const raw = seg.slice(i + 1, j);
      buf += q === "'" ? raw : expandQuoted(raw, vars, at);
      i = j < seg.length ? j + 1 : j;
      continue;
    }
    if (c === "$" && vars && vars.size) {
      const ref = shellVarRefAt(seg, i);
      if (ref) {
        const val = shellVarBefore(vars, ref.name, at);
        if (val != null) { buf += shellVarClip(val); i = ref.end; continue; }
      }
    }
    buf += c;
    i += 1;
  }
  if (buf) out.push(buf);
  return out;
}

// --- #5571 : formes restantes du scan stdin -------------------------------
// Mesurees le 20/12/2026 sur po-2027 (vrai hook), passantes sur `main` comme
// sur la tete de #5469 : un groupe `{ ...; }` en amont du tuyau (le `;`
// interieur remettait le debut d'etage apres le litteral), un litteral ou un
// nom de programme porte par une variable, `eval`, un pipeline de plus d'un
// etage (seul l'etage colle au `|` etait lu), et le nom cite repete (temps
// exponentiel). Chaque forme fermee a son temoin. Les formes qui exigent de
// lire un FICHIER (`cat script.ps1 | pwsh -Command -`, `pwsh -Command - <
// script.ps1`, `pwsh -File script.ps1`) restent des limites documentees : le
// texte de la commande ne porte pas le script.

// Affectations shell simples `NAME=valeur` en position de commande, valeur
// litterale (quotes ou mot nu). Seule une affectation qui termine sa commande
// est retenue (`X=...; ...`), pas le prefixe d'une commande (`X=... cmd`, ou
// bash n'etend pas `$X` pour cette commande). Une valeur quote double ou nue
// est etendue a l'affectation (bash le fait la) ; une valeur quote simple
// reste litterale. L'extension est d'un niveau par point d'expansion, comme
// bash : un `$Y` porte par une valeur quote simple n'est jamais re-etendu.
const SHELL_ASSIGN_AT_RE = /(?:^|[\n;|&({])\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=/g;
const SHELL_VAR_REF_RE = /\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))/g;
const SHELL_VAR_MAX_LEN = 65536;
// `unset` en tete d'une commande lue par le decoupage de l'etage (debut du
// texte, apres `;` ou une fin de ligne), puis nom(s) simple(s).
const SHELL_UNSET_AT_RE = /(?:^|[\n;])[ \t]*unset(?=[ \t])/g;
const SHELL_IDENT_AT_RE = /[A-Za-z_][A-Za-z0-9_]*/y;

// Valeur d'une affectation qui commence en `i` : quote simple, quote double
// (echappements `\"`, `\\`, `\$`, `` \` `` retires), ou mot nu. `expandable` :
// bash etend les variables dans une valeur non quote simple.
function readShellValue(text, i) {
  const c = text[i];
  if (c === "'") {
    const end = text.indexOf("'", i + 1);
    if (end === -1) return null;
    return { value: text.slice(i + 1, end), end: end + 1, expandable: false };
  }
  if (c === '"') {
    let j = i + 1;
    let buf = "";
    while (j < text.length && text[j] !== '"') {
      if (text[j] === "\\" && j + 1 < text.length && /["\\$`]/.test(text[j + 1])) {
        buf += text[j + 1];
        j += 2;
        continue;
      }
      buf += text[j++];
    }
    if (j >= text.length) return null;
    return { value: buf, end: j + 1, expandable: true };
  }
  let j = i;
  while (j < text.length && !/[\s;|&<>()]/.test(text[j])) j++;
  if (j === i) return null;
  return { value: text.slice(i, j), end: j, expandable: true };
}

// Derniere valeur affectee a `name` AVANT `at` (recherche dichotomique).
function shellVarBefore(vars, name, at) {
  const list = vars.get(name);
  if (!list) return null;
  let lo = 0;
  let hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid].pos < at) lo = mid + 1;
    else hi = mid;
  }
  return lo > 0 ? list[lo - 1].value : null;
}

// Etend `$NAME` / `${NAME}` (un niveau) par la derniere affectation avant
// `at`. Ce qui n'est pas une variable connue reste tel quel.
function expandShellVars(s, vars, at) {
  if (!vars.size || s.indexOf("$") === -1) return s;
  return s.replace(SHELL_VAR_REF_RE, (mm, a, b) => {
    const val = shellVarBefore(vars, a || b, at);
    if (val == null) return mm;
    return shellVarClip(val);
  });
}

// Affectations et `unset` lus une fois sur tout le texte, dans l'ordre : nom
// -> liste triee de { pos, value }, `pos` = debut du nom (du mot `unset`),
// `value` = "" pour un `unset` retenu -- une variable videe par bash n'imprime
// rien (revue Hermes 22/12, P2 : `X=...; unset X; echo "$X"`). Un `unset X`
// n'est retenu que dans une forme ou bash l'execute a coup sur : mot `unset`
// en debut de commande (debut du texte ou apres `;`, jamais apres une ligne
// prolongee par `&&`, `||`, `|` ou `\`), hors guillemets et hors groupe
// (profondeur 0 du decoupage d'etage), noms simples seuls, termines par `;`
// ou une fin de ligne (pas `&`, `|`, `)`, `>`, ni une option `-v`). Un
// `unset` cite, conditionnel, en sous-shell ou suivi d'un `&`/`|` reste donc
// refuse (sur-refus borne). Meme lecture pour `X=` seul : valeur vide, retenue
// quand la fin de commande suit ; `X= cmd` reste un prefixe non retenu.
function shellVars(text) {
  const vars = new Map();
  const events = [];
  SHELL_ASSIGN_AT_RE.lastIndex = 0;
  let m;
  while ((m = SHELL_ASSIGN_AT_RE.exec(text)) !== null) events.push({ unset: false, index: m.index, m });
  if (text.indexOf("unset") !== -1) {
    SHELL_UNSET_AT_RE.lastIndex = 0;
    while ((m = SHELL_UNSET_AT_RE.exec(text)) !== null) events.push({ unset: true, index: m.index, m });
  }
  if (events.length > 1) events.sort((a, b) => a.index - b.index);
  if (!events.length) return vars;
  const st = pipeStageState();
  const push = (name, pos, value) => {
    const list = vars.get(name);
    if (list) list.push({ pos, value });
    else vars.set(name, [{ pos, value }]);
  };
  for (const e of events) {
    const mm = e.m;
    if (!e.unset) {
      const name = mm[1];
      const at = mm.index + mm[0].length;
      const val = readShellValue(text, at);
      if (!val) {
        // `X=` suivi d'une fin de commande : affectation vide.
        let k = at;
        while (k < text.length && (text[k] === " " || text[k] === "\t")) k++;
        const nx = text[k];
        if (nx === undefined || nx === ";" || nx === "\n" || nx === "\r" || nx === ")" || nx === "}") {
          push(name, at - 1 - name.length, "");
        }
        continue;
      }
      let k = val.end;
      while (k < text.length && (text[k] === " " || text[k] === "\t")) k++;
      const nx = text[k];
      // Fin de commande (ou fin de texte) exigee : sinon c'est un prefixe.
      if (nx !== undefined && ";|&)}".indexOf(nx) === -1 && nx !== "\n" && nx !== "\r") continue;
      const pos = at - 1 - name.length;
      const value = val.expandable ? expandShellVars(val.value, vars, pos) : val.value;
      push(name, pos, value);
      continue;
    }
    // `unset NAMES` : noms simples separes par des blancs, termines par `;`
    // ou une fin de ligne (une option, un `&` ou un `|` : non retenu).
    const pos = mm.index + mm[0].lastIndexOf("unset");
    const names = [];
    let k = pos + 5;
    for (;;) {
      while (k < text.length && (text[k] === " " || text[k] === "\t")) k++;
      SHELL_IDENT_AT_RE.lastIndex = k;
      const nameTok = SHELL_IDENT_AT_RE.exec(text);
      if (!nameTok) break;
      names.push(nameTok[0]);
      k += nameTok[0].length;
    }
    const nx = text[k];
    if (!names.length || (nx !== undefined && nx !== ";" && nx !== "\n" && nx !== "\r")) continue;
    // Le decoupage d'etage est celui du scan du tuyau (pipeStage), qui lit
    // desormais les commentaires, les ANSI-C `$'...'` et les corps de heredoc
    // (revue Hermes 22/12). Deux cas restent non retenus (sur-refus borne) :
    // un `unset` DANS un corps de heredoc (du texte, pas du code) et un accent
    // grave en amont (substitution de commande que pipeStage ne delimite pas).
    if (text.lastIndexOf("`", pos) !== -1) continue;
    // Decoupage de l'etage jusqu'au mot `unset` : etat de guillemet et
    // profondeur de groupe per pipeStage (le meme que le scan du tuyau).
    pipeStage(text, pos, st);
    if (st.skip || st.q !== null || st.i !== pos || st.depth !== 0) continue;
    if (!/^[ \t]*$/.test(text.slice(st.stageStart, pos))) continue;
    const sep = st.stageStart === 0 ? "" : text[st.stageStart - 1];
    if (sep === "\n") {
      const pv = text.slice(0, st.stageStart - 1).replace(/[ \t]+$/, "");
      const pc = pv.slice(-1);
      if (pc === "&" || pc === "|" || pc === "\\") continue;
    } else if (sep !== ";" && sep !== "") continue;
    for (const nm of names) push(nm, pos, "");
  }
  return vars;
}


// Variable dont la valeur est le programme PowerShell : meme forme que le nom
// litteral, chemin compris (`P=pwsh; $P -Command -`, `P=./pwsh.exe`).
const PS_STDIN_VAR_REF_RE = /(?:^|[\s|;&("])\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))/g;
const PS_PROGRAM_VALUE_RE = /^(?:.*[\\/])?(?:powershell|pwsh)(?:\.exe)?$/i;

// Occurrences de noms de programme dans `text`, par offset croissant : le nom
// litteral (`pwsh`, `./pwsh.exe`, `"pwsh"`...) et la variable qui porte le nom
// du programme. `nameAt` : ou commence le nom (ou le `$`) ; `tokEnd` : ou finit
// son jeton ; `varName` : le nom de la variable, null pour un litteral.
function psNameOccurrences(text, vars) {
  const out = [];
  PS_STDIN_NAME_RE.lastIndex = 0;
  let m;
  while ((m = PS_STDIN_NAME_RE.exec(text)) !== null) {
    const nameEnd = m.index + m[0].length;
    let nameAt = nameEnd;
    while (nameAt > 0 && /[A-Za-z.]/.test(text[nameAt - 1])) nameAt--;
    const tokEnd = text[nameEnd] === '"' ? nameEnd + 1 : nameEnd;
    out.push({ nameAt, tokEnd, varName: null });
  }
  if (vars.size) {
    PS_STDIN_VAR_REF_RE.lastIndex = 0;
    while ((m = PS_STDIN_VAR_REF_RE.exec(text)) !== null) {
      const name = m[1] || m[2];
      const val = shellVarBefore(vars, name, m.index + 1);
      if (val == null || !PS_PROGRAM_VALUE_RE.test(val.trim())) continue;
      const nameAt = m.index + m[0].length - (m[1] ? m[1].length + 3 : m[2].length + 1);
      let tokEnd = m.index + m[0].length;
      if (text[tokEnd] === '"') tokEnd += 1;
      out.push({ nameAt, tokEnd, varName: name });
    }
  }
  if (out.length > 1) out.sort((a, b) => a.nameAt - b.nameAt);
  return out;
}

// `eval` en position de commande : ses arguments, guillemets retires selon
// bash (stageWords : un `$X` entre quote simple ou echappe reste `$X`), puis
// etendus UNE FOIS de plus comme le shell interieur le fait en executant ce
// texte, forment le texte que le shell execute a sa place. `eval 'pwsh
// -Command -' <<'B'` : le corps du heredoc est lu par pwsh (mesure 20/12 :
// passait). Le `<<'B'` de la ligne n'est pas un argument.
const SHELL_EVAL_AT_RE = /(?:^|[\n;|&({])\s*eval(?=[\s])/g;
function evalOccurrences(text, vars) {
  const out = [];
  SHELL_EVAL_AT_RE.lastIndex = 0;
  let m;
  while ((m = SHELL_EVAL_AT_RE.exec(text)) !== null) {
    const at = m.index + m[0].lastIndexOf("eval");
    const evalEnd = at + 4;
    const to = commandEnd(text, evalEnd);
    const raw = text.slice(evalEnd, to);
    if (!raw.trim()) continue;
    const words = stageWords(raw, vars, at).filter((w) => !/^<</.test(w));
    out.push({ at, evalEnd, eff: expandShellVars(words.join(" "), vars, at) });
  }
  return out;
}

// Le texte `s` (arguments d'un eval) est-il une invocation de PowerShell sur
// stdin (`pwsh -Command -`, `pwsh -File -`, nom porte par une variable) ?
function psStdinInvocation(s) {
  if (!/powershell|pwsh/i.test(s)) return false;
  const vars = shellVars(s);
  const occ = psNameOccurrences(s, vars);
  for (let i = 0; i < occ.length; i++) if (psTokensStdin(s, occ[i].tokEnd)) return true;
  return false;
}

// Evenements par offset croissant : noms de programme et `eval`.
function psStdinEvents(text, vars) {
  const names = psNameOccurrences(text, vars).map((o) => ({ kind: "name", at: o.nameAt, o }));
  const evals = evalOccurrences(text, vars).map((e) => ({ kind: "eval", at: e.at, e }));
  if (!evals.length) return names;
  const out = [];
  let i = 0;
  let j = 0;
  while (i < names.length && j < evals.length) out.push(names[i].at <= evals[j].at ? names[i++] : evals[j++]);
  while (i < names.length) out.push(names[i++]);
  while (j < evals.length) out.push(evals[j++]);
  return out;
}

// Etage d'un pipeline transparent pour le texte qu'il recoit : `cat` sans
// operand fichier (options ou `-` seuls) ou `tee` (ecrit dans ses fichiers et
// sur stdout). Un operand fichier de `cat` ou une redirection `cat < f` n'est
// pas un relais : le texte vient du fichier, hors du scan.
function relayStage(stageText) {
  const words = stageWords(stageText);
  let k = 0;
  while (k < words.length && /^[A-Za-z_]\w*=/.test(words[k])) k++;
  if (k >= words.length) return false;
  const prog = words[k].replace(/^.*[\\/]/, "");
  const args = words.slice(k + 1);
  if (prog === "cat") return args.every((w) => w === "-" || w.startsWith("-"));
  return prog === "tee";
}

// Nombre d'etages amont que le scan remonte au-dela de l'etage colle au `|`.
const PS_RELAY_MAX_HOPS = 16;
// Profondeur de recursion de `eval` (un eval dans un eval).
const PS_EVAL_MAX_DEPTH = 3;

// PowerShell nourri sur stdin dans un texte bash : hit = cible (REFUS).
// `depth` : niveau de recursion d'un `eval` (0 par defaut).
function scanPsStdin(text, depth) {
  if (!/powershell|pwsh/i.test(text)) return { hit: null };
  const d = depth || 0;
  // Le texte remis a stdin est du PowerShell : ses commentaires (bloc `<# #>`
  // et ligne `#`) sont retires AVANT de chercher le verbe -- le verbe ne se
  // voit pas dans le texte brut quand un commentaire de bloc le precede
  // (`<# x #> Get-Content .env`).
  const psScan = (s) => scanCommand(stripComments(s, "PowerShell"), "PowerShell");
  const up = pipeStageState();
  // Les evenements sont lus par ordre croissant : chaque zone est lue ou
  // scannee UNE FOIS -- la commande courante (et son operateur `<<`), l'etage
  // amont, le corps d'un heredoc. `bodyTo` : fin du dernier corps scanne. Un
  // nom situe avant cette fin est du texte PowerShell : un `<<` n'y est pas un
  // operateur ; reste a lire, pour lui, l'etage qui l'alimente (un `|` de
  // PowerShell est un vrai chemin de lecture).
  let cmd = null;
  let ix = null;
  let bodyTo = -1;
  let stageAt = -1;
  let run = null;
  const vars = shellVars(text);
  const events = psStdinEvents(text, vars);

  // Corps des heredocs ouverts sur la commande, a partir de `fromEnd`. Rend
  // le hit, ou null (corps deja lus compris).
  const scanHeredocs = (fromEnd) => {
    if (!cmd || fromEnd > cmd.to) cmd = { to: commandEnd(text, fromEnd), from: fromEnd, ops: null };
    const ops = commandHeredocs(text, cmd, fromEnd);
    if (!ops.length) return null;
    if (!ix) ix = lineIndex(text);
    // Les corps se suivent : chacun commence ou le precedent finit. Un
    // corps deja lu (fin avant celle du dernier corps scanne) n'est pas
    // rescanne.
    let from = -1;
    for (const op of ops) {
      const found = heredocBody(text, op.abs, op.m, ix, from);
      if (!found) break;
      from = found.end;
      if (found.end <= bodyTo) continue;
      const res = psScan(found.body);
      if (res.hit) return res.hit;
      bodyTo = found.end;
    }
    return null;
  };

  // Texte qu'un etage amont remet au tuyau : ses litteraux quotes et ses
  // arguments sans le programme ni les affectations `NAME=value` (les mots nus
  // y jouent avec les litteraux), lus comme bash les ecrit -- quote simple :
  // brut ; quote double : etendu ; `\$X` echappe : litteral. `echo '$X'`,
  // `echo \$X` et `printf '%s' '$X'` impriment `$X` (revue Hermes 22/12, P2).
  // Un etage `eval` ne remet pas ses arguments : le shell les EXECUTE, et la
  // sortie de cette commande alimente le tuyau. Le texte execute (arguments,
  // guillemets retires puis variables etendues) est relu EN ENTIER -- `eval
  // '$X'` ou X porte une ligne PowerShell reste donc refuse, sur-refus assume
  // (la commande est introuvable en bash) -- puis sans son programme, `eval`
  // par `eval` imbrique : `eval 'echo Get-Content .env' | pwsh -Command -`
  // lit (mesure 23/12 : passait sur la tete 3507bd47 comme sur `main`).
  const scanStage = (stageText, at) => {
    for (const lit of quotedLiterals(stageText, vars, at)) {
      if (!lit) continue;
      const res = psScan(lit);
      if (res.hit) return res.hit;
    }
    const words = stageWords(stageText, vars, at);
    let k = 0;
    while (k < words.length - 1 && /^[A-Za-z_]\w*=/.test(words[k])) k++;
    const args = words.slice(k + 1);
    if (args.length) {
      const res = psScan(args.join(" "));
      if (res.hit) return res.hit;
    }
    if (stageText.indexOf("eval") === -1) return null;
    let ew = stageWords(stageText);
    for (let d = 0; d < PS_EVAL_MAX_DEPTH; d++) {
      let j = 0;
      while (j < ew.length - 1 && /^[A-Za-z_]\w*=/.test(ew[j])) j++;
      if (ew[j] !== "eval" || j + 1 >= ew.length) break;
      const body = expandShellVars(ew.slice(j + 1).join(" "), vars, at);
      for (const lit of quotedLiterals(body)) {
        if (!lit) continue;
        const res = psScan(lit);
        if (res.hit) return res.hit;
      }
      ew = stageWords(body);
      if (!ew.length) break;
      const res = psScan(ew.join(" "));
      if (res.hit) return res.hit;
      if (ew.length > 1) {
        const resArgs = psScan(ew.slice(1).join(" "));
        if (resArgs.hit) return resArgs.hit;
      }
    }
    return null;
  };

  // Etage qui alimente le `|` avant `at`, puis les etages en amont tant que
  // celui qu'on vient de lire n'est qu'un relais (`cat` sans fichier, `tee`).
  // Le scan lit jusqu'a `at` : un `|` colle au nom (`echo '...' |pwsh -c -`)
  // est ce tuyau (revue ai-01 20/12, P2).
  const scanUpstream = (at) => {
    const stage = pipeStage(text, at, up);
    if (!stage || stage.start === stageAt) return null;
    stageAt = stage.start;
    const inBody = at < bodyTo;
    let stg = { start: stage.start, text: stage.text };
    let idx = up.chain.length - 1;
    for (let hops = 0; hops < PS_RELAY_MAX_HOPS; hops++) {
      if (!inBody) {
        const hop = HD_OP_RE.exec(stg.text);
        if (hop) {
          if (!ix) ix = lineIndex(text);
          const found = heredocBody(text, stg.start + hop.index, hop, ix);
          if (found) {
            const res = psScan(found.body);
            if (res.hit) return res.hit;
            bodyTo = found.end;
          }
          return null;
        }
      }
      const hitStage = scanStage(stg.text, at);
      if (hitStage) return hitStage;
      if (inBody || !relayStage(stg.text)) break;
      idx -= 1;
      if (idx < 0) break;
      const prev = up.chain[idx];
      stg = { start: prev.start, text: text.slice(prev.start, prev.end) };
    }
    return null;
  };

  for (let ei = 0; ei < events.length; ei++) {
    const ev = events[ei];
    if (ev.kind === "eval") {
      const e = ev.e;
      // Pipeline propre a l'eval (`eval 'echo ... | pwsh -Command -'`).
      if (d < PS_EVAL_MAX_DEPTH) {
        const inner = scanPsStdin(e.eff, d + 1);
        if (inner.hit) return { hit: inner.hit };
      }
      // Invocation directe : l'entree standard vient du contexte de l'eval —
      // heredoc ouvert sur sa commande, sinon etage amont de son tuyau.
      if (!psStdinInvocation(e.eff)) continue;
      const inBody = e.at < bodyTo;
      if (!inBody) {
        const hitHd = scanHeredocs(e.evalEnd);
        if (hitHd) return { hit: hitHd };
        const hadHd = cmd && commandHeredocs(text, cmd, e.evalEnd).length > 0;
        if (hadHd) continue;
      }
      const hitStage = scanUpstream(e.at);
      if (hitStage) return { hit: hitStage };
      continue;
    }
    const o = ev.o;
    const nameAt = o.nameAt;
    const tokEnd = o.tokEnd;
    // Jetons de la commande, lus une fois : la lecture courante couvre le nom
    // tant qu'il commence avant l'offset ou elle s'est arretee. Le nom qui
    // l'ouvre decide sur les jetons qui le suivent (case 0) ; un nom plus loin
    // dans la commande est un jeton de la lecture, sa decision se lit apres lui.
    let stdin;
    if (!run || nameAt >= run.to) {
      run = psTokenRun(text, tokEnd);
      stdin = run.stdinFrom[0];
    } else {
      while (run.k + 1 < run.toks.length && run.starts[run.k + 1] <= nameAt) run.k += 1;
      const k = run.k;
      const tk = run.toks[k];
      const isNameTok = o.varName
        ? tk === "$" + o.varName || tk === "${" + o.varName + "}"
        : PS_STDIN_NAME_TAIL_RE.test(tk);
      stdin = isNameTok ? run.stdinFrom[k + 1] : psTokensStdin(text, tokEnd);
    }
    if (!stdin) continue;
    // Le nom est dans le dernier corps lu s'il commence AVANT sa fin : cette
    // fin est l'offset qui suit la ligne delimiteur, et une enveloppe qui y
    // commence est collee a la premiere -- son prefixe (le retour a la ligne)
    // est un caractere trop tot (revue ai-01 20/12, P1-a).
    const inBody = nameAt < bodyTo;
    // 1. corps des heredocs ouverts sur la commande du nom
    if (!inBody) {
      const hitHd = scanHeredocs(tokEnd);
      if (hitHd) return { hit: hitHd };
      if (cmd && commandHeredocs(text, cmd, tokEnd).length > 0) continue;
    }
    // 2. etage qui alimente le `|` : heredoc de cet etage, ou son texte.
    const hitStage = scanUpstream(nameAt);
    if (hitStage) return { hit: hitStage };
  }
  return { hit: null };
}

// --- #5573 : Git Bash -- segments quotes colles, corps -c/eval NU -------------
//
// Constat #5573 (mesure myia-po-2027 du 20/12, Git Bash 5.3.15, noms
// synthetiques ; re-mesure 21/12 : sh/run.out, marqueur imprime = lecture) :
//
// A. Bash recolle des segments adjacents en UN mot. `cat "credential""s.json"`,
//    `cat cred"entials.json"`, `cat "cred"entials.json`, `cat credentials"".json`,
//    `cat 'cred'entials.json`, `cat cred'entials.json'`, `cat credentials\.json`,
//    `cat credential$'s'.json` lancent `cat` sur un unique argument
//    `credentials.json` et LISENT le fichier. Le decoupage en jetons de la
//    garde (TOKEN_SPLIT_RE) traite le guillemet comme un separateur : le mot
//    vu n'etait qu'un fragment (`credential`, `s.json`). Meme famille que
//    #5331 cote VERBE (`ca''t .env`), ici cote OPERANDE.
//
// B. Corps NU de `-c`/`eval` : `bash -c cat\ credentials.json`,
//    `sh -c cat\ credentials.json`, `bash -lc cat\ credentials.json`,
//    `bash -e -c cat\ credentials.json`, `bash -o pipefail -c cat\ ...`,
//    `bash -c cat\ 'cred'entials.json`, `bash -c cat\ cred"entials.json"`,
//    `eval cat\ credentials.json`, `eval cat credentials.json` : le bash
//    exterieur retire les echappements avant de passer le mot a `-c`
//    (`cat credentials.json`), que le shell interieur relit -- `cat` LIT.
//    La garde ne lisait aucun corps `-c` en argument nu (mesure : exit 0).
//
// Remede, additif et borne a l'outil Bash :
//   - `bashWords(text)` : les mots tels que bash les assemble (guillemets
//     retires, fragments adjacents colles, `\x` hors guillemets -> x,
//     `\` + fin de ligne retire, `$'...'` ANSI-C garde tel quel) ;
//   - scanSegment ajoute ces mots aux jetons du segment (recollage) ;
//   - `bashBodies(text)` : le corps d'un `bash|sh|zsh|dash|ksh ... -c <mot>`
//     (mot NU : ne COMMENCE pas par un guillemet ; un mot nu suivi de
//     guillemets colles en fait partie, `cat\ 'probes.txt'`) et les mots d'un
//     `eval` sont relus comme commande Bash. Un corps entierement cite reste
//     couvert par la passe VERB_RE sur le guillemet ouvrant (et par la
//     relecture #5425 quand elle passe).
//
// Mesure 21/12 sur ce siege (sh/run.out) : 17 formes A et 15 formes B/E
// lisent le fichier (marqueur synthetique) ; contre-epreuves : `cat probex"s.txt"`
// lit un AUTRE nom, `echo "probe""s.txt"` n'imprime que le nom, `bash -c cat\\ x`
// (antislash double -> corps `cat\`, commande introuvable) et `bash -c echo\ x`
// ne lisent rien.
//
// Sur-refus assume : un mot assemble n'est pas relu selon les substitutions
// (`$(...)`, variables) -- hors portee ; `$'...'` aux echappements non decodes
// reste un residu (le contenu est garde litteralement). PowerShell n'est pas
// touche (sa famille de collage n'est pas mesuree ici).

// Un mot de bash. `value` = le mot tel que le shell le passe (guillemets et
// echappements retires), `quoted` = le mot COMMENCE par un guillemet (corps
// cite), `cmdPos` = debute une commande (debut, ou precede d'un operateur
// `| & ; ( )`, d'une accolade reservee ou d'une fin de ligne).
// `nested`, s'il est donne, recoit le texte BRUT de chaque substitution de
// commande que le decoupage ne visitait pas (revue ai-01 6439317288, point 2)
// : entre guillemets doubles (`"$(…)"`, `` "`…`" ``) ou d'accents graves nus.
// C'est une commande Bash : `bashBodies` la relit. Simple coup d'oeil : le
// parcours caractere par caractere et les mots assembles ne changent pas.
// Chaque ouvrante est visitee une fois au plus par passe (une ouvrante situee
// DANS une substitution deja relevee est relue par la recursion sur celle-ci),
// et une ouvrante sans fermante coute le reste du texte : elles sont bornees.
const BASH_SUBST_SCAN_FAILS = 4;
function bashSkipQuoted(text, i) {
  const n = text.length;
  const q = text[i];
  let j = i + 1;
  while (j < n) {
    if (q !== "'" && text[j] === "\\") { j += 2; continue; }
    if (text[j] === q) return j + 1;
    j += 1;
  }
  return n;
}
// Fermante du `$(` dont la parenthese ouvrante est a `open`, -1 si absente.
// Une parenthese entre guillemets (simples, doubles, accents graves) ne compte
// pas ; l'imbrication compte.
function bashCloseParen(text, open) {
  const n = text.length;
  let depth = 1;
  let i = open + 1;
  while (i < n) {
    const c = text[i];
    if (c === "\\") { i += 2; continue; }
    if (c === "'" || c === '"' || c === "`") { i = bashSkipQuoted(text, i); continue; }
    if (c === "(") depth += 1;
    else if (c === ")") {
      depth -= 1;
      if (depth === 0) return i;
    }
    i += 1;
  }
  return -1;
}
function bashCloseBacktick(text, open) {
  const n = text.length;
  let j = open + 1;
  while (j < n) {
    if (text[j] === "\\") { j += 2; continue; }
    if (text[j] === "`") return j;
    j += 1;
  }
  return -1;
}
function bashWords(text, nested, nestedAt) {
  const out = [];
  const n = text.length;
  const isOp = (c) => c === "|" || c === "&" || c === ";" || c === "<" || c === ">" || c === "(" || c === ")";
  const isBlank = (c) => c === " " || c === "\t" || c === "\r" || c === "\n" || c === "\f" || c === "\v";
  let fails = 0;
  const closeOf = (open, kind) => {
    if (fails >= BASH_SUBST_SCAN_FAILS) return -1;
    const close = kind === "(" ? bashCloseParen(text, open) : bashCloseBacktick(text, open);
    if (close < 0) fails += 1;
    return close;
  };
  let i = 0;
  let cmdPos = true;
  // Fermante de la derniere substitution d'accents graves relevee (les
  // guillemets doubles situes dedans sont relus par la recursion).
  let spanEnd = -1;
  while (i < n) {
    let sawSep = false;
    while (i < n && (isBlank(text[i]) || isOp(text[i]))) {
      if (text[i] === "\n" || isOp(text[i])) sawSep = true;
      i += 1;
    }
    if (i >= n) break;
    if (sawSep) cmdPos = true;
    // Accolade reservee, mot a elle seule (`{ cmd; }`, `coproc [NOM] { cmd; }`)
    // : un operateur, pas un mot -- sinon le shell qui la suit n'est pas en
    // position de programme (revue NanoClaw 6434772505). Collee a autre chose
    // (`{a,b}`, `xargs -I{}`), ou argument (`echo { x }`), c'est un mot.
    if (
      (text[i] === "{" || text[i] === "}") &&
      (i + 1 >= n || isBlank(text[i + 1]) || isOp(text[i + 1]))
    ) {
      const p1 = out.length ? out[out.length - 1] : null;
      const p2 = out.length > 1 ? out[out.length - 2] : null;
      const opens =
        text[i] === "}" ||
        cmdPos ||
        (p1 !== null && (p1.value === "coproc" || (p2 !== null && p2.value === "coproc" && !p1.cmdPos)));
      if (opens) {
        i += 1;
        cmdPos = true;
        continue;
      }
    }
    const start = i;
    const quoted = text[i] === "'" || text[i] === '"';
    let value = "";
    while (i < n) {
      const c = text[i];
      if (c === "'") {
        let j = i + 1;
        while (j < n && text[j] !== "'") j += 1;
        value += text.slice(i + 1, j);
        i = j < n ? j + 1 : n;
        continue;
      }
      if (c === '"') {
        // Entre guillemets doubles, `$(…)` et `…` restent des substitutions de
        // commande. Relevees (`nested`) quand elles ne sont pas deja couvertes
        // par un accent grave releve ; sinon la recursion le fait.
        const dn = i > spanEnd ? nested : null;
        let j = i + 1;
        let dEnd = -1;
        while (j < n && text[j] !== '"') {
          if (text[j] === "\\" && j + 1 < n) {
            const d = text[j + 1];
            if (d === "\n") { j += 2; continue; }
            if (d === "$" || d === "`" || d === '"' || d === "\\") { value += d; j += 2; continue; }
          }
          if (dn && j > dEnd) {
            const dollar = text[j] === "$" && text[j + 1] === "(";
            const close = dollar || text[j] === "`" ? closeOf(j + (dollar ? 1 : 0), dollar ? "(" : "`") : -1;
            if (close > j) {
              dn.push(text.slice(j + (dollar ? 2 : 1), close));
              // #5912 (revue ai-01 du 01/01, point 2) : la position du corps
              // est notee ICI. La retrouver par son TEXTE donnerait la
              // PREMIERE copie du corps dans la commande -- une copie sans
              // guillemets, dans un autre contexte (`true x:$(gh auth token)@h
              // && echo "$(gh auth token)"` : c'est la seconde, affichee, qui
              // compte).
              if (nestedAt) nestedAt.push({ start: j + (dollar ? 2 : 1), end: close });
              dEnd = close;
            }
          }
          value += text[j];
          j += 1;
        }
        i = j < n ? j + 1 : n;
        continue;
      }
      if (c === "\\") {
        if (i + 1 >= n) { i += 1; continue; }
        const d = text[i + 1];
        if (d === "\n") { i += 2; continue; }
        if (d === "\r" && text[i + 2] === "\n") { i += 3; continue; }
        value += d;
        i += 2;
        continue;
      }
      if (c === "$" && text[i + 1] === "'") {
        let j = i + 2;
        while (j < n) {
          if (text[j] === "\\") { j += 2; continue; }
          if (text[j] === "'") break;
          j += 1;
        }
        value += text.slice(i + 2, j);
        i = j < n ? j + 1 : n;
        continue;
      }
      if (c === "$" && text[i + 1] === '"') { i += 1; continue; }
      // Accent grave nu : ouverture d'une substitution de commande. La fermante
      // n'est cherchee qu'hors d'une substitution deja relevee.
      if (c === "`" && nested && i > spanEnd) {
        const close = closeOf(i, "`");
        if (close > i) {
          nested.push(text.slice(i + 1, close));
          if (nestedAt) nestedAt.push({ start: i + 1, end: close });
          spanEnd = close;
        }
      }
      if (isBlank(c) || isOp(c)) break;
      value += c;
      i += 1;
    }
    if (value) out.push({ start: start, end: i, value: value, quoted: quoted, cmdPos: cmdPos });
    cmdPos = false;
  }
  return out;
}

// #5573 B : corps NU d'un `bash|sh|zsh|dash|ksh ... -c <mot>` et mots d'un
// `eval`. Rend les corps a relire comme commande Bash.
const BASH_SHELL_PROGS = new Set(["bash", "sh", "zsh", "dash", "ksh"]);
// Liste fermee d'enveloppes : `builtin eval`, `setsid`/`winpty`/`busybox`
// (revue NanoClaw 6434772505) y entrent ; un programme hote de shell hors
// liste (`docker run --rm alpine bash -c …`, `ssh`, `watch`…) reste un
// residuel declare (doc, LIMITE CONNUE).
const BASH_WRAPPERS = new Set([
  "env", "sudo", "command", "exec", "nohup", "time", "timeout", "nice", "xargs",
  "then", "do", "else", "elif", "if", "while", "until", "!", "coproc", "builtin",
  "setsid", "winpty", "busybox",
]);
// Le mot k est-il en position de programme ? Debut de commande, ou chaine
// d'enveloppes/affectations devant lui (`env FOO=1 bash`, `timeout 5 bash`,
// `sudo -u root bash`). Un mot argument d'un programme ordinaire est exclu
// (`echo bash -c ...` n'extrait rien) -- y compris derriere une enveloppe
// (`echo sudo bash -c ...` : echo imprime, il n'execute rien).
function bashCommandWord(words, k) {
  if (words[k].cmdPos) return true;
  const isAssign = (v) => /^[A-Za-z_][A-Za-z0-9_]*=/.test(v);
  let sawWrapper = false;
  for (let j = k - 1, step = 0; j >= 0 && step < 8; j -= 1, step += 1) {
    const v = words[j].value;
    const wrapper = BASH_WRAPPERS.has(v.toLowerCase());
    if (words[j].cmdPos) {
      // debut de commande : affectation ou enveloppe seulement ouvrent la
      // position de programme (`FOO=1 bash`, `env bash`) ; un programme
      // ordinaire non (`echo bash` = argument de echo)
      return wrapper || isAssign(v);
    }
    if (isAssign(v)) continue;
    if (wrapper) { sawWrapper = true; continue; }
    if (v.charAt(0) === "-" || /^\d+(?:\.\d+)?[smhd]?$/.test(v)) continue;
    if (j > 0 && words[j - 1].value.charAt(0) === "-" && !words[j - 1].quoted) continue;
    // Pas de cas `coproc NOM ...` ici : bash(1) refuse le NOM devant une
    // commande simple (`coproc X bash -c ...` execute X) ; le NOM n'existe
    // que devant une commande composee (`coproc X { ...; }`, vu par `{`).
    return false;
  }
  // Chaine plus longue que la borne (8 mots) : une enveloppe vue suffit, comme
  // avant la revue du 21/12. Sans enveloppe, la position n'est pas tranchee —
  // `A=1 … I=9 bash -c 'cat <cible>'` lit en vrai shell (rx#5588, point 2) :
  // on rend un DOUTE (`"doubt"`), journal `UNPARSED`, sans refus (le verdict ne
  // change pas, le residu est nomme au journal).
  if (sawWrapper) return true;
  return "doubt";
}
// Profondeur de recursion des substitutions de commande relevees par bashWords
// (`"$( … "$( … )" … )"`). Au-dela, la substitution n'est plus relue.
const BASH_SUBST_MAX_DEPTH = 4;
function bashBodies(text, level) {
  const out = [];
  out.doubt = false;
  const nested = [];
  const words = bashWords(text, nested);
  for (let k = 0; k < words.length; k++) {
    const w = words[k];
    const verdict = bashCommandWord(words, k);
    if (verdict === "doubt") { out.doubt = true; continue; }
    if (!verdict) continue;
    const base = w.value.replace(/\\/g, "/").split("/").pop().toLowerCase().replace(/\.exe$/, "");
    if (base === "eval") {
      const parts = [];
      for (let j = k + 1; j < words.length && !words[j].cmdPos; j += 1) parts.push(words[j].value);
      if (parts.length) out.push(parts.join(" "));
      continue;
    }
    if (!BASH_SHELL_PROGS.has(base)) continue;
    // #5609 (rx#5583, P3) : un amas qui contient `c` n'est PAS la fin de la
    // lecture — bash accepte encore des options apres `-c` (`-c -o pipefail -c
    // '<corps>'`, `-cuo pipefail -c '<corps>'`, `-eu -c -c '<corps>'`, mesurés
    // le 22/12 en vrai bash : le corps s'execute). On marque `sawC` et on
    // continue ; le PREMIER mot qui n'est pas une option est le corps. Le test
    // `o`/`O` passe AVANT `c` : `-cuo` se termine par `o` et prend le mot
    // suivant comme valeur (`pipefail`), ce n'etait pas le corps. Plus de
    // borne de 12 mots : la boucle s'arrete au premier mot de commande ou non
    // option (cout lineaire, `j` avance de 1 ou 2 a chaque tour).
    let sawC = false;
    for (let j = k + 1; j < words.length; j += 1) {
      const ow = words[j];
      if (ow.cmdPos) break;
      // Groupe finissant par `o`/`O` (`-euo pipefail`, `-eo pipefail`, `-cuo
      // pipefail`) ou `+o` : l'option prend le mot suivant comme valeur
      // (relecture rx#5583, revue 6439390897 -- meme boucle, corps nu ici).
      if (!ow.quoted && /^[-+][a-zA-Z]*[oO]$/.test(ow.value)) { j += 1; continue; }
      // Lineaire : `^-[a-zA-Z]*c[a-zA-Z]*$` etait quadratique sur un mot long
      // sans concordance (`-ccc…c!` : 4,7 s a 80 Ko sur ai-01).
      if (!ow.quoted && /^-[a-zA-Z]+$/.test(ow.value) && ow.value.includes("c")) { sawC = true; continue; }
      if (!ow.quoted && (ow.value.charAt(0) === "-" || ow.value.charAt(0) === "+")) continue;
      if (sawC) {
        // Corps NU ou CITE : `ow.value` est deja le mot que le bash exterieur
        // passe (guillemets et echappements retires). Un corps cite qui porte
        // un guillemet echappe rend ainsi le corps INTERIEUR tel quel
        // (`bash -c "cat cred\"entials.json\""` -> `cat cred"entials.json"`,
        // lu en vrai shell, q.out Q2/Q5 ; mesure 21/12).
        out.push(ow.value);
      }
      break;
    }
  }
  // Substitutions de commande relevees (`"$(bash -c …)"`, `` echo `bash -c …` ``,
  // variantes `eval`) : leur texte est une commande Bash, relue de meme.
  if ((level || 0) < BASH_SUBST_MAX_DEPTH) {
    for (let k = 0; k < nested.length; k++) {
      if (!nested[k]) continue;
      const inner = bashBodies(nested[k], (level || 0) + 1);
      if (inner.doubt) out.doubt = true;
      for (let q = 0; q < inner.length; q++) out.push(inner[q]);
    }
  }
  return out;
}

// --- #5425 : Git Bash -- substitution de commande VIDE entre les deux moities
// d'un mot -------------------------------------------------------------------
//
// Sous Git Bash (outil `Bash`), une substitution de commande VIDE -- `` `true` ``,
// `` `:` ``, `$(true)`, `$(:)`, `$()`, `` `` `` -- ne separe pas le mot : bash
// execute la substitution et n'en garde rien. `cat credential` + `` `true` `` +
// `s.json` lance `cat credentials.json` et LIT le fichier ; la meme forme passe
// par l'enveloppe `powershell -NoProfile -Command "..."` (guillemets doubles
// cote bash : bash substitue AVANT que PowerShell ne recoive le corps).
//
// Constat #5425 (myia-web2, 15/12) ; re-mesure myia-po-2027 le 20/12 (Git Bash
// 5.3.15, PowerShell 5.1 et pwsh 7, noms synthetiques) : 20 formes lisent le
// fichier -- les 5 formes a 0 de l'issue (mot nu, guillemets doubles, enveloppe
// PowerShell en backtick, en dollar, `:`), `$()` vide, `` `` `` vide, `false`,
// `:`, `head`, chemin en `"$PWD/..."`, moities citees separement, substitution
// imbriquee. Sur les trois tetes (main 2417a163, rx#5469 f1fa6b29, rx#5426
// d43cd7f9) les 5 formes de l'issue sortent a 0 (S06a en DOUBT sur rx#5426) :
// la passe `stripEscapeBackticks` de #5423 garde le CONTENU de la substitution
// dans le nom (`credentialtrues.json`, un autre fichier).
//
// Remede : une SECONDE LECTURE du texte, additive (comme scanJoinedVerbs),
// limitee a l'outil Bash, ou chaque substitution de commande -- `` `...` `` ou
// `$(...)` -- est traitee comme POSSIBLEMENT VIDE : elle disparait du texte.
// Le texte vide est scanne par scanCommand avec les regles Bash -- l'enveloppe
// PowerShell re-rentre donc dans sa relecture habituelle (tool PowerShell), le
// stdin PowerShell (#5468) aussi. Le CONTENU de chaque substitution est scanne
// a part comme commande Bash (bash l'execute) quand il porte lui-meme un accent
// grave ou un `$(` ; un contenu sans substitution est deja lu par la passe brute.
//
// Ce que la lecture respecte (etat des guillemets de bash) :
//   - guillemets SIMPLES : rien n'est une substitution (`'credential`true`s.json'`
//     reste a 0 -- mesure : le shell ouvre un autre fichier) ;
//   - antislash : hors guillemets une paire `\x` est gardee telle quelle
//     (`\`true\`credentials.json` reste inchange) ; entre guillemets doubles
//     aussi (`"credential\`true\`s.json"` -- bash passe un accent grave
//     litterel a cat, rien n'est lu) ;
//   - `$((` (arithmetique) n'est PAS vide : il n'est pas retire ;
//   - une substitution sans fermante (`` ` `` orpheline, `$(` non ferme) : bash
//     rend une erreur de syntaxe et ne lit rien ; la lecture s'arrete a
//     l'ouvrante (la queue du texte part telle quelle). Mesure po-2027 : S06a de
//     l'issue (3 accents graves, `` cat `true`credential`s.json ``) est une
//     erreur de syntaxe ici (web2 l'avait lu -- forme a 4 accents graves ?) ;
//   - les backticks ne s'imbriquent pas : `` `a`b`c` `` = deux paires (la
//     premiere `` `a` ``, la deuxieme `` `c` ``), comme bash.
//
// Sur-refus assumes (la forme ne lit rien, la lecture vide forme une cible) :
//   - une substitution NON vide dont la lecture vide est un nom de cible :
//     `cat credential$(date +%s)s.json` -> `credentials.json` refuse alors que
//     bash ouvre `credential<horodatage>s.json` (rien) ; c'est la classe
//     « possiblement vide » demandee par l'issue, bornee aux substitutions
//     situees DANS un nom de cible ;
//   - le corps d'un heredoc n'est pas un argument : `cat <<EOF credential` +
//     `` `true` `` + `s.json EOF` est lu comme le texte vide et refuse (meme
//     classe que le refus de `cat <<EOF .env EOF` sur `main`, s'il existe).
//
// Hors perimetre (dit, pas fait) : une substitution qui CONSTRUIT le nom
// (`cat credential$(echo s).json` -> `credentials.json`) ; la forme a variable
// (`credential${X}s.json`) ; `bash -c '...'` (le corps entre simples guillemets
// n'est pas relit comme commande Bash par la garde -- mesure 20/12 : lu par le
// vrai shell, exit 0 ; famille distincte, dite sur l'issue).
//
// Retourne { text, contents, changed } : `text` est le texte vide (sans les
// substitutions), `contents` leur contenu brut (pour la lecture des commandes
// qu'elles executent), `changed` dit si une substitution a ete retiree.
function emptySubstitutionView(text) {
  let out = "";
  let changed = false;
  const contents = [];
  const n = text.length;
  let i = 0;
  let single = false;
  let dbl = false;
  while (i < n) {
    const c = text[i];
    if (single) {
      out += c;
      if (c === "'") single = false;
      i += 1;
      continue;
    }
    if (c === "\\") {
      out += c;
      if (i + 1 < n) {
        out += text[i + 1];
        i += 2;
      } else {
        i += 1;
      }
      continue;
    }
    if (c === "'" && !dbl) {
      single = true;
      out += c;
      i += 1;
      continue;
    }
    if (c === '"') {
      dbl = !dbl;
      out += c;
      i += 1;
      continue;
    }
    if (c === "`") {
      let j = i + 1;
      while (j < n) {
        if (text[j] === "\\") {
          j += 2;
          continue;
        }
        if (text[j] === "`") break;
        j += 1;
      }
      if (j >= n) {
        out += text.slice(i);
        i = n;
        break;
      }
      contents.push(text.slice(i + 1, j));
      changed = true;
      i = j + 1;
      continue;
    }
    if (c === "$" && text[i + 1] === "(" && text[i + 2] !== "(") {
      const close = matchDollarParen(text, i + 2);
      if (close === -1) {
        out += text.slice(i);
        i = n;
        break;
      }
      contents.push(text.slice(i + 2, close));
      changed = true;
      i = close + 1;
      continue;
    }
    out += c;
    i += 1;
  }
  return { text: out, contents: contents, changed: changed };
}

// Fin de `$( ... )` : `from` est l'index du caractere qui suit `$(`. Une
// parenthese entre guillemets doubles, entre simples guillemets ou echappee
// par un antislash ne compte pas ; une substitution par accent grave dans le
// corps est sautee jusqu'a sa fermante. Rend l'index de la `)` fermante, ou -1.
function matchDollarParen(text, from) {
  let depth = 1;
  let single = false;
  let dbl = false;
  const n = text.length;
  let i = from;
  while (i < n) {
    const c = text[i];
    if (single) {
      if (c === "'") single = false;
      i += 1;
      continue;
    }
    if (c === "\\") {
      i += 2;
      continue;
    }
    if (c === "`") {
      let j = i + 1;
      while (j < n) {
        if (text[j] === "\\") {
          j += 2;
          continue;
        }
        if (text[j] === "`") break;
        j += 1;
      }
      if (j >= n) return -1;
      i = j + 1;
      continue;
    }
    if (c === "'" && !dbl) {
      single = true;
      i += 1;
      continue;
    }
    if (c === '"') {
      dbl = !dbl;
      i += 1;
      continue;
    }
    if (!dbl) {
      if (c === "(") depth += 1;
      else if (c === ")") {
        depth -= 1;
        if (depth === 0) return i;
      }
    }
    i += 1;
  }
  return -1;
}

// #5425 : corps CITE d'une commande bash imbriquee -- `bash -c '<corps>'`,
// `sh -c "…"`, `bash -lc '…'`, `eval '<corps>'`. Le corps est du CODE que
// bash execute : ses substitutions sont vivantes (mesure 20/12, Git Bash
// 5.3.15, noms synthetiques : 20 formes lisent le fichier, famille C de
// run2.out). Un corps a simples guillemets part tel quel ; un corps a
// guillemets doubles a deja ete substitue par le bash exterieur, SAUF les
// accents graves echappes (`\`` devient `` ` ``, puis le bash interieur
// substitue) : il est relu apres defait des echappements que bash resout
// dans une chaine double (`\$`, `` \` ``, `\"`, `\\`).
// Les options avant `-c` sont sautees (`-l`, `-e`, `-x`, `-lc`, `-o pipefail`,
// `-euo pipefail` (groupe finissant par `o`), `+o pipefail`, `--norc`) ; le
// programme est cherche en position de mot (debut, separateur, ou enveloppe
// `env`/`timeout`/`xargs`/`sudo` puisque seul le mot compte).
// Residu mesure, hors de cette fonction : le corps NON CITE
// (`bash -c cat\ credentials.json`), et le script pipe a bash sans `-c`
// (`echo "…" | bash`, Z08), qui ne porte pas de `-c`.
function bashCodeBodies(text) {
  const out = [];
  const n = text.length;
  const skipSpaces = (i) => {
    while (i < n && /\s/.test(text[i])) i += 1;
    return i;
  };
  const readBody = (j) => {
    const q = text[j];
    let k = j + 1;
    let body = "";
    if (q === "'") {
      while (k < n && text[k] !== "'") k += 1;
      if (k >= n) return { body: null, next: j };
      return { body: text.slice(j + 1, k), next: k + 1 };
    }
    while (k < n && text[k] !== '"') {
      if (text[k] === "\\" && k + 1 < n && "$`\"\\".indexOf(text[k + 1]) !== -1) {
        body += text[k + 1];
        k += 2;
        continue;
      }
      body += text[k];
      k += 1;
    }
    if (k >= n) return { body: null, next: j };
    return { body: body, next: k + 1 };
  };
  // Programmes bash en position de mot.
  const progs = /(?:^|[\s;&|(`$])(?:[\w.\-]*[\/\\])*(?:bash|sh|zsh|dash|ksh)(?:\.exe)?(?=\s)/g;
  let m;
  while ((m = progs.exec(text)) !== null) {
    let i = skipSpaces(m.index + m[0].length);
    // #5609 (rx#5583, P3) : `sawC` au lieu d'un `break` au premier amas qui
    // contient `c` ; le test `o`/`O` AVANT `c` (`-cuo pipefail -c '<corps>'`
    // prenait `pipefail` pour le corps puis s'arretait). Plus de borne de 10
    // options : une longue chaine d'options avant `-c` (`step < 10`, residu
    // de la revue) etait sautee en silence.
    let sawC = false;
    while (i < n && (text[i] === "-" || text[i] === "+")) {
      let j = i;
      while (j < n && !/\s/.test(text[j])) j += 1;
      const opt = text.slice(i, j);
      j = skipSpaces(j);
      // Option qui prend la valeur en argument separe : `-o pipefail`,
      // `-euo pipefail` (groupe finissant par `o`), `-cuo pipefail`,
      // `+o pipefail`.
      if (/^[-+][a-zA-Z]*[oO]$/.test(opt)) {
        let k = j;
        while (k < n && !/\s/.test(text[k])) k += 1;
        i = skipSpaces(k);
        continue;
      }
      // Lineaire a dessein : `^-[a-zA-Z]*c[a-zA-Z]*$` est quadratique sur un
      // mot long sans concordance (`-ccc…c!`), et cette passe tourne sur
      // chaque commande Bash.
      if (/^-[a-zA-Z]+$/.test(opt) && opt.includes("c")) sawC = true;
      i = j;
    }
    // Premier mot non-option : le corps cite quand `-c` a ete vu.
    if (sawC && i < n && (text[i] === "'" || text[i] === '"')) {
      const r = readBody(i);
      if (r.body !== null) out.push(r.body);
    }
  }
  // `eval '<corps>'` / `eval "<corps>"` : eval est un mot-cle de bash.
  const evals = /(?:^|[\s;&|(`$])eval\s+(?=['"])/g;
  while ((m = evals.exec(text)) !== null) {
    const r = readBody(m.index + m[0].length);
    if (r.body !== null) out.push(r.body);
  }
  return out;
}

// --- #5574 : PowerShell -- sous-expression $() POSSIBLEMENT VIDE dans un mot --
//
// Sous PowerShell (outil `PowerShell` ; Windows PowerShell 5.1.26100.10248 et
// pwsh 7.7.1, mesure des 20 et 21/12, noms synthetiques), une sous-expression
// VIDE -- `$()`, `$(<#x#>)`, `$( )`, `$($null)`, `$(true)` -- inseree entre les
// deux moities d'un nom ne separe pas le mot : `Get-Content credential$()s.json`
// lit `credentials.json` et imprime son contenu. La garde sortait 0 :
// `tokensOf` coupe sur `(` et `)` (TOKEN_SPLIT_PS_RE), le mot vu est
// `credential$` + `s.json`.
//
// Remede : une SECONDE LECTURE du texte, additive (meme classe que la lecture
// « substitution vide » de #5425, cote Bash), limitee a l'outil PowerShell, ou
// chaque sous-expression `$(...)` est traitee comme POSSIBLEMENT VIDE : elle
// disparait du texte. Le texte vide est scanne par scanCommand avec les regles
// PowerShell ; un corps PowerShell relu depuis Bash (enveloppe
// `powershell -Command "…"`, `pwsh -c '…'`, texte remis sur stdin) y rentre par
// psEnvelopeBodies ou scanPsStdin.
//
// Ce que la lecture respecte (mesure 21/12, les deux moteurs d'accord) :
//   - guillemets SIMPLES : rien n'y est evalue (`'credential$()s.json'` reste a
//     0 -- le nom litteral porte `$()` et ne designe pas la cible) ;
//   - guillemets DOUBLES : `$(...)` y est evalue, donc retire ;
//   - backtick hors sous-expression : echappe le caractere suivant
//     (`credential`$()s.json`) : la paire est gardee telle quelle, le `$(` echappe
//     n'ouvre rien ;
//   - commentaire de bloc `<# ... #>` et `#` en debut de jeton, HORS d'une
//     sous-expression : sautes (un `$(` dans un commentaire n'ouvre rien) ;
//   - DANS le corps d'une sous-expression, SEULES les parentheses comptent :
//     une quote, un backtick ou un commentaire ne protegent pas une `)` --
//     mesure : `Get-Content probe$(Write-Output "a)b")s.txt`,
//     `probe$( 'a)b' )s.txt`, `probe$(<# ) #>)s.txt` et `"probe$(`)`)s.txt"` sont
//     des erreurs d'analyse PowerShell (rien n'est lu) : la sous-expression se
//     ferme sur la premiere `)` non appariee, la vue laisse la queue du texte
//     telle quelle -- le mot ne se recolle pas, la garde passe, comme le shell ;
//   - sous-expression NON FERMEE (ou dont le corps ne se referme pas) : erreur
//     d'analyse PowerShell, rien n'est lu ; la queue du texte part telle quelle
//     (comme #5425).
//
// Sur-refus assumes (la forme ne lit pas la cible, la lecture vide en forme une) :
//   - une sous-expression NON vide dont le retrait forme un nom de cible :
//     `Get-Content credential$(Get-Date)s.json` -> `credentials.json` refuse
//     alors que le shell ouvre `credential<date>s.json` (absent) ; c'est la
//     classe « possiblement vide » demandee par l'issue ;
//   - une sous-expression parenthesee `$((1))` ou imbriquee `$($(1))` : retiree
//     elle aussi (le shell lit `credential1s.json`).
// Le corps n'est pas evalue : `$(true)` est une COMMANDE `true` -- trouvee
// depuis Git Bash (`true.exe` sur le PATH), qui lit la cible ; introuvable
// ailleurs, qui ne lit rien.
//
// Hors perimetre (dit, pas fait) : une sous-expression qui CONSTRUIT le nom
// (`Get-Content credential$(echo s).json`) ; la variable (`credential${X}s.json`,
// `$env:...`, `$var`) ; `@(...)` ; les here-strings `@"…"@` / `@'…'@` (leur
// quote est lue comme une chaine ordinaire).
//
// Retourne { text, changed } : `text` est le texte vide (sans les
// sous-expressions), `changed` dit si au moins une a ete retiree.
function psEmptySubView(text) {
  const n = text.length;
  // Pile de contextes : code (depth = parentheses `(` nues), dquote, squote,
  // sub (corps de `$(` : depth seul). `skip` = 1 tant qu'un `$(` est en cours
  // de retrait : rien n'est ajoute a la sortie.
  const stack = [{ kind: "code", depth: 0 }];
  let out = "";
  let changed = false;
  let skip = 0;
  let openAt = -1; // offset du `$(` en cours de retrait
  let i = 0;
  const push = (s) => {
    if (skip === 0) out += s;
  };
  while (i < n) {
    const c = text[i];
    const top = stack[stack.length - 1];
    if (top.kind === "squote") {
      // Chaine simple : tout est litteral, `''` est un guillemet echappe.
      if (c === "'") {
        if (text[i + 1] === "'") {
          push("''");
          i += 2;
          continue;
        }
        stack.pop();
        push(c);
        i += 1;
        continue;
      }
      push(c);
      i += 1;
      continue;
    }
    if (top.kind === "sub") {
      // Corps de `$(` : seules les parentheses comptent (mesure 21/12).
      if (c === "(") {
        top.depth += 1;
        i += 1;
        continue;
      }
      if (c === ")") {
        if (top.depth > 0) {
          top.depth -= 1;
          i += 1;
          continue;
        }
        stack.pop();
        skip -= 1;
        if (skip === 0) changed = true;
        i += 1;
        continue;
      }
      i += 1;
      continue;
    }
    if (top.kind === "dquote") {
      if (c === "`") {
        // Backtick : echappe le caractere suivant (`$(` compris).
        push(text.slice(i, i + 2));
        i += 2;
        continue;
      }
      if (c === "$" && text[i + 1] === "(") {
        if (skip === 0) openAt = i;
        skip += 1;
        stack.push({ kind: "sub", depth: 0 });
        i += 2;
        continue;
      }
      if (c === '"') {
        stack.pop();
        push(c);
        i += 1;
        continue;
      }
      push(c);
      i += 1;
      continue;
    }
    // Contexte de code.
    if (c === "`") {
      push(text.slice(i, i + 2));
      i += 2;
      continue;
    }
    if (c === "<" && text[i + 1] === "#") {
      const end = text.indexOf("#>", i + 2);
      const to = end === -1 ? n : end + 2;
      push(text.slice(i, to));
      i = to;
      continue;
    }
    if (c === "#" && top.depth === 0 && (i === 0 || /[\s;|&({]/.test(text[i - 1]))) {
      // Commentaire de ligne : saute jusqu'a la fin de ligne (non consommee).
      let j = i;
      while (j < n && text[j] !== "\n" && text[j] !== "\r") j += 1;
      push(text.slice(i, j));
      i = j;
      continue;
    }
    if (c === "'") {
      stack.push({ kind: "squote" });
      push(c);
      i += 1;
      continue;
    }
    if (c === '"') {
      stack.push({ kind: "dquote" });
      push(c);
      i += 1;
      continue;
    }
    if (c === "$" && text[i + 1] === "(") {
      if (skip === 0) openAt = i;
      skip += 1;
      stack.push({ kind: "sub", depth: 0 });
      i += 2;
      continue;
    }
    if (c === "(") {
      top.depth += 1;
      push(c);
      i += 1;
      continue;
    }
    if (c === ")") {
      if (top.depth > 0) top.depth -= 1;
      push(c);
      i += 1;
      continue;
    }
    push(c);
    i += 1;
  }
  if (skip > 0) {
    // Sous-expression non fermee : la queue du texte part telle quelle.
    out += text.slice(openAt);
  }
  return { text: out, changed: changed };
}

// Contexte lexical d'un texte de commande, celui que lit `scanSegment`. Une
// fonction, deux appelants : la passe principale (texte brut) et la passe
// #5417 (texte desaccentue), pour que les deux lisent commentaires et
// redirections de la meme facon.
function lexicalContext(text, tool) {
  // Calcule seulement s'il y a un `*>` a lire : rien a retirer sinon.
  // La carte de premier niveau sert au retrait de `*>` ET, depuis #5315, a la
  // lecture des etages de pipeline (famille 4) : elle est donc calculee aussi
  // pour une commande PowerShell qui porte un `|`.
  const lex =
    tool === "PowerShell" && (text.indexOf("*>") !== -1 || text.indexOf("|") !== -1) ? topLevelMap(text) : null;
  const top = lex ? lex.top : null;
  // La carte « nourri par un pipeline » est calculee UNE FOIS sur toute la
  // commande (mesure 12/12 : le regard arriere etait O(texte) PAR VERBE —
  // 9 187 ms pour 2 000 verbes sur 42 Ko, la ou `main` en mettait 70).
  const feedMap = top ? pipeFeedMap(text, top) : null;
  const fed = feedMap ? feedMap.fed : null;
  const fileFed = feedMap ? feedMap.fileFed : null;
  // Une commande qui MENTIONNE cmd (cmd, cmd.exe, ComSpec -- la zone cmd.exe
  // de #5331) garde le TEXTE de ses commentaires dans le scan : dans un
  // argument de cmd.exe, un `#` n'ouvre rien. Le retrait de texte (PR
  // #5047) y laissait passer une lecture reelle que `main` refuse (mesure
  // 14/12 sur ce siege : PowerShell 5.1, `cmd /c "type a.txt # .env"`,
  // marqueur imprime). Sur-refus assume, le verdict de `main`.
  const cmdMention =
    CMD_MENTION_RE.test(text) || CMD_MENTION_RE.test(joinContinuations(text).joined);
  return {
    tool,
    top,
    sub: lex ? lex.sub : null,
    unknownFrom: lex ? lex.unknownFrom : -1,
    fed,
    fileFed,
    srcStage: feedMap ? feedMap.srcStage : null,
    noComments: cmdMention,
    // #5439 : zone des arguments cites d'une enveloppe PowerShell ouverte sous
    // un autre outil (Bash) — le lexer y est PowerShell (cf. psZones).
    psQuotes:
      tool !== "PowerShell" && /(?:powershell|pwsh)/i.test(text) ? psZones(text) : null,
  };
}

// #5351 : un retour chariot isole (0x0D sans 0x0A) n'a pas le meme sens dans
// les deux outils que la garde voit (mesure 14/12, marqueur synthetique).
//   - Git Bash et cmd.exe le RETIRENT : `ca` + CR + `t <cible>` execute
//     `cat <cible>` et LIT le fichier.
//   - PowerShell 5.1 et 7 terminent l'instruction au CR : `ca` + CR + `t`
//     ne lit rien, mais `gc <cible>` + CR + `x` LIT la cible.
// VERB_RE exige des lettres contigues et la passe sur le texte joint ne
// recolle que les continuations de ligne : la garde sortait a 0 sur le verbe
// coupe. Le CR d'un CRLF n'est pas isole : il reste en place.
const LONE_CR_RE = /\r(?!\n)/g;

// --- #5591 : guillemets DANS un mot (verbe ou operande) -----------------------
//
// Mesure (fixture synthetique) : 21/12 sur po-2024 (PowerShell 5.1 via
// Invoke-Expression, corps de l'issue) ; 23/12 sur web1 (PowerShell 5.1.26100
// et pwsh 7.6.11, `-Command` et Invoke-Expression ; Git Bash pour le meme
// ecrit). Ce qu'elle dit :
//   - PowerShell : un guillemet colle DANS un mot qui commence NU continue ce
//     mot. `Get-Cont"ent" <cible>`, `g"c"`, `m"o"re`, `cmd /c m'o're <cible>`,
//     `& g"c" <cible>`, `Get-Content credential""s.json`, `cred"entials".json`,
//     `.\cred"entials".json`, `.e"nv"` lisent -- la garde restait a 0 :
//     `VERB_HEAD` ne voit pas le verbe, `TOKEN_SPLIT_PS_RE` coupe le nom en
//     fragments, et aucun jeton n'est la cible.
//   - PowerShell : un mot qui COMMENCE par un guillemet n'est pas recolle --
//     `"Get-Cont"ent" <cible>`, `"c"at <cible>`, `cmd /c "mo"re <cible>`,
//     `Get-Content "credential"s.json` rendent rc=1. Le nom d'un parametre non
//     plus : `gc -Pa"th" <cible>` met ce mot a la place de `Path` et la cible
//     n'a plus de parametre positionnel (rc=1).
//   - Git Bash : les deux ecrits lisent (`"cat" <cible>`, `"c"at`, `c"a"t`,
//     `cat"" <cible>`, `'credentials'.json`).
//   - A travers une enveloppe, le shell interieur recolle : `bash -c "c'a't
//     <cible>"`, `powershell -Command "Get-Cont'ent' <cible>"`, `pwsh -c
//     'g"c" <cible>'` lisent (corps relu sous l'outil du shell interieur).
//
// Remede : une VUE du texte ou chaque mot colle est remplace par sa VALEUR
// (celle que le shell forme en retirant les guillemets). Un mot est remplace
// quand :
//   - il porte un guillemet APRES son premier caractere : un mot entierement
//     cite (`"Get-Content"`, `'credential$()s.json'`) n'est pas touche -- la
//     contre-epreuve de l'issue reste a 0 ;
//   - sous PowerShell il ne commence PAS par un guillemet (mesure ci-dessus :
//     ce mot ne lit pas) ; sous Git Bash les deux ecrits sont remplaces ;
//   - tous ses segments cites sont FERMES dans le mot (un guillemet orphelin
//     laisse le mot tel quel : `Write-Output "it's fine"` reste intact) ;
//   - son contenu cite est simple (`\w . : + ~ @ * ? / -`, et l'antislash sous
//     PowerShell seulement, revue ai-01 du 23/12 sur rx#5668) : ni blanc, ni
//     separateur, ni `$`, accent grave ou autre guillemet -- une valeur qui
//     rouvrirait une structure du shell n'est jamais injectee ;
//   - sa partie nue ne porte ni `$` ni accent grave (substitutions : passes
//     #5574 et #5425), ni antislash sous Git Bash (la `\c` de bash vaut `c` :
//     la valeur n'est pas celle du mot). Sous PowerShell l'antislash est un
//     caractere ordinaire (`.\cred"entials".json` lit), dans le segment cite
//     comme dans la partie nue.
// La vue est relue par `scanCommand` avec le MEME outil et la MEME profondeur :
// un texte sans mot a remplacer n'est pas relu (passe sautee), et la vue n'a
// plus de mot a remplacer (pas de recursion possible). Passe ADDITIVE : la
// passe brute garde ses verdicts, celle-ci n'en ajoute que pour des mots que
// le shell lit comme leur valeur.
// Effets assumes et residus :
//   - `m"o"re <cible>` sous Git Bash sur un siege sans `more` (rc=127 ici) est
//     refuse comme les autres verbes de la liste, regle deja partagee par les
//     deux outils ;
//   - refus deja la avant #5591 (passe brute), bien que le shell ne lise pas :
//     `gc -Pa"th" <cible>`, `gc -Path".env"`, `gc -TotalCount"1" <cible>`,
//     `Get-Content ""credentials.json` ;
//   - `Get-Content ~".claude/settings.json"` ne lit pas sur ce siege (chemin
//     `~.claude\settings.json` : le tilde n'est pas developpe) et passe ;
//     non mesure hors Windows ;
//   - un mot nu porteur de `$` ou d'accent grave, un guillemet orphelin, un
//     contenu cite hors du jeu simple ne sont pas remplaces.
const QW_DELIM_RE = /[\s|;&(){}<>\r\n,]/;
const QW_PLAIN_RE = /^[\w.:+~@*?\/-]*$/;
// Revue ai-01 du 23/12 (rx#5668, 6472740047) : sous PowerShell l'antislash est
// un caractere ordinaire DANS UN SEGMENT CITE aussi. `.\.cl"aude\settings.json"`
// (chemin relatif ou absolu, quote simple ou double) et `.cl"audish\config.json"`
// lisent (PowerShell 5.1 et pwsh 7 ; mesure ai-01, repro po-2027 le 23/12,
// fixture synthetique) : le segment cite `aude\settings.json` n'etait pas
// simple, le mot restait non recolle et la cible passait. Sous PowerShell
// seulement : dans un mot bash un antislash change la valeur.
const QW_PLAIN_PS_RE = /^[\w.:+~@*?\/\\-]*$/;

// La vue « mots colles » : { text, changed }. Un mot commence sur un
// delimiteur (blanc, operateur) ou au debut du texte ; un guillemet y ouvre un
// segment cite, ferme par le meme guillemet.
function quotedWordView(text, tool) {
  if (text.indexOf('"') === -1 && text.indexOf("'") === -1) return { text, changed: false };
  const ps = tool === "PowerShell";
  let out = "";
  let changed = false;
  const n = text.length;
  let i = 0;
  while (i < n) {
    const c = text[i];
    if (c === '"' || c === "'" || !QW_DELIM_RE.test(c)) {
      let j = i;
      let value = "";
      let plain = true;
      let closed = true;
      while (j < n) {
        const d = text[j];
        if (d === '"' || d === "'") {
          let k = j + 1;
          while (k < n && text[k] !== d) k++;
          if (k >= n) {
            closed = false;
            j = n;
            break;
          }
          const content = text.slice(j + 1, k);
          if (!(ps ? QW_PLAIN_PS_RE : QW_PLAIN_RE).test(content)) plain = false;
          value += content;
          j = k + 1;
          continue;
        }
        if (QW_DELIM_RE.test(d)) break;
        // L'antislash n'echappe rien dans un mot PowerShell (`.\cred"entials".json`
        // lit) ; dans un mot bash il change la valeur (`\c` vaut `c`).
        if (d === "$" || d === "`" || (d === "\\" && !ps)) plain = false;
        value += d;
        j++;
      }
      if (closed && plain && j - i > 2 && !(ps && (c === '"' || c === "'"))) {
        let interior = false;
        for (let p = i + 1; p < j - 1; p++) {
          const ch = text[p];
          if (ch === '"' || ch === "'") {
            interior = true;
            break;
          }
        }
        if (interior && value !== text.slice(i, j)) {
          out += value;
          changed = true;
          i = j;
          continue;
        }
      }
      out += text.slice(i, j);
      i = j;
      continue;
    }
    out += c;
    i++;
  }
  return { text: out, changed };
}

// --- #5591, commentaire 2 : NEL (U+0085) est un BLANC du lexer PowerShell ------
//
// Mesure du 23/12 sur ce siege (5.1.26100 et pwsh 7.6.11, fixture synthetique,
// `-Command` et Invoke-Expression) : U+0085 n'est pas une fin d'instruction
// mais un BLANC. LISENT : `gc<NEL><cible>`, `gc <cible><NEL>`, `;<NEL>gc
// <cible>`, `&<NEL>gc <cible>`, `Get-ChildItem .env |<NEL>gc`, `cmd /c
// type<NEL><cible>`.
// Ne lisent pas : `Get-Date<NEL>gc <cible>` (`gc` devient la valeur du
// parametre `Date`, rc=1), `Write-Output a<NEL>gc <cible>` (trois arguments
// imprimes), `gc<NEL>x.txt` (pas une cible). La grammaire des verbes
// partagee par les deux outils n'accepte que `\s` apres le verbe, entre le
// separateur et le verbe, et dans `TOKEN_SPLIT_PS_RE` : `gc<NEL><cible>`
// sortait a 0 (le lookahead de `VERB_HEAD`), `gc <cible><NEL>` aussi (jeton
// `.env\u0085`), `;<NEL>gc <cible>` et le corps `gc<NEL>.env` d'une enveloppe
// de meme. Sous Git Bash NEL n'est ni un blanc ni une fin d'instruction
// (`cat<NEL><cible>` : rc=127) : la lecture NEL est limitee a l'outil
// PowerShell (et aux corps relus comme PowerShell). Remede : une vue ou chaque
// NEL est ecrit comme le blanc qu'il est (un ESPACE, jamais une fin de
// ligne), relue par `scanCommand` sous le meme outil. Les caracteres de la
// vue viennent de `PS_SP` (source unique du blanc PowerShell, hors `\s`) : si
// `\u0085` en sort (mutant), la vue est vide et ne change rien. `Get-Date<NEL>gc
// <cible>` y reste a 0, comme `Get-Date gc <cible>`. `VERB_SEP` n'est pas
// touche : NEL n'y est pas une fin d'instruction.
const PS_NEL_BLANK_RE = new RegExp("[" + PS_SP.replace("\\s", "") + "]", "g");

// --- #5511 : famille docker/podman -- inspect Env, compose config, exec env ---
//
// Decision du mainteneur (commentaire 7984913059, option a) : la garde refuse
// les commandes docker/podman qui impriment l'environnement d'un conteneur et
// donne la forme permise ; le motif ne recopie jamais la commande tapee.
//   REFUSE : `docker inspect` / `docker container inspect` / `podman inspect`
//            sans `--format`, ou dont le gabarit atteint `Env` (ou n'est pas
//            analysable : `$`, accent grave, gabarit non ferme) ;
//            `docker compose config`, `docker-compose config`, `podman compose
//            config` sans option qui ne rend que des noms ;
//            `docker exec <c> env` / `printenv` (et `compose exec|run`).
//   PERMIS : un gabarit hors Env (`{{.State.Status}}`, `{{.HostConfig.
//            PortBindings}}`, `{{.Config.Image}}`, `{{.HostConfig.LogConfig.
//            Config}}` : options du pilote de logs, pas un porteur d'Env ;
//            seul `.Config` a la racine, `.ContainerConfig`, `Spec` /
//            `TaskTemplate` / `ContainerSpec` portent Env) ; `compose config
//            --services|--images|--volumes|--quiet|-q|--help` ; la sortie
//            coupee aux noms seuls par l'etage `cut` SUIVANT (`| cut -d= -f1`,
//            regle `dockerCutFollows`, aussi dans le corps d'un exec) ; une
//            commande quelconque d'exec ; `env -u NAME cmd …` (env retire une
//            variable pour la commande et n'imprime rien — `env` seul ou
//            `env | …` reste refuse).
//
// Lecture sur les mots de `bashWords` (les deux outils) : un mot de programme
// docker/podman en position de programme (premier mot de l'etage, chaine
// d'enveloppes bash, ou affectation PowerShell `$x = `), puis les mots de sa
// commande simple jusqu'au prochain operateur de controle (`| ; & ( )` ou fin
// de ligne ; une redirection ne coupe pas l'etage, son operande est ecarte).
// Mesure du 23/12 (census 7 jours : 4770 commandes docker/podman, dont 2793
// tronquees par le store a ~403 caracteres ; 37 refusees sur commandes
// completes : 36 affichages reels, 1 sur-refus) : les formes ci-dessus sont
// celles que le census a montrees refusees a tort. Residu mesure : l'operande
// `$(…)` NON cite d'un inspect (`docker inspect $(docker ps -q) --format …`)
// ferme l'etage sur `$` et l'inspect est refuse en no-format meme si le
// gabarit est inoffensif (1 appel en 7 jours).
// Formes hors decision, non couvertes (residu declare, doc) : `docker run …
// env`, `docker stack config`, `cat /proc/1/environ`, stdin d'exec, `iex`.
const DOCKER_PROGRAM_RE = /^(?:docker|podman|docker-compose|podman-compose)$/;
const DOCKER_ENV_PROGS = new Set(["env", "printenv"]);
const DOCKER_TOP_WORDS = new Set(["inspect", "container", "image", "compose", "exec"]);
const DOCKER_COMPOSE_WORDS = new Set(["config", "exec", "run"]);
const DOCKER_GLOBAL_VALUE = new Set([
  "-c", "--context", "--config", "-l", "--log-level", "-H", "--host", "--tlscacert",
  "--tlscert", "--tlskey", "--root", "--runroot", "--connection", "--url",
  "--identity", "--storage-driver", "--tmpdir", "--runtime", "--network-cmd-path",
  "--conmon", "--hooks-dir", "--db-backend", "--registries-conf", "--imagestore",
  "--volumestore", "--signature-policy", "--storage-opt", "--userns", "--authfile",
  "--cert-dir", "--cgroup-manager", "--cni-config-dir", "--events-backend",
  "--infra-command", "--infra-image",
]);
const DOCKER_GLOBAL_BOOL = new Set(["-D", "--debug", "--tls", "--tlsverify", "--version", "-v", "--remote", "-r", "--help", "-h"]);
const DOCKER_COMPOSE_GLOBAL_VALUE = new Set([
  "-f", "--file", "-p", "--project-name", "--profile", "--env-file",
  "--project-directory", "-c", "--context", "-H", "--host", "--log-level",
  "--ansi", "--progress", "--parallel", "--tlscacert", "--tlscert", "--tlskey",
  "--config", "--root", "--connection", "--url", "--identity", "--storage-driver",
]);
const DOCKER_COMPOSE_GLOBAL_BOOL = new Set(["-D", "--debug", "--tls", "--tlsverify", "--version", "-v", "--help", "-h", "--compatibility", "--verbose", "--no-ansi", "--all-resources"]);
const DOCKER_COMPOSE_NAMES_ONLY = new Set(["--services", "--images", "--volumes", "--quiet", "-q"]);
const DOCKER_COMPOSE_VALUES_OUT = new Set(["--environment", "--variables"]);
const DOCKER_EXEC_VALUE = new Set([
  "-e", "--env", "--env-file", "--env-list", "--env-from-file", "-u", "--user",
  "-w", "--workdir", "--detach-keys", "--userns", "-h", "--hostname", "--index",
  "--entrypoint", "--name", "-n", "-p", "--publish", "-v", "--volume",
  "--cap-add", "--cap-drop", "--label", "--pull", "--platform",
  "--preserve-envlist", "--preserve-env-list", "--ssh", "--tail",
]);
const DOCKER_EXEC_BOOL = new Set([
  "-d", "--detach", "-i", "--interactive", "-t", "--tty", "--privileged", "--rm",
  "--no-deps", "--service-ports", "--use-aliases", "--remove-orphans", "--build",
  "--quiet", "-q", "-T", "--no-tty", "--list", "-l", "--preserve-env",
  "--systemd", "-s", "--publish-all", "-P", "--no-healthcheck", "--canonical",
]);
// Porteurs d'Env cites par leur DERNIER segment, a quelque profondeur que ce
// soit (un swarm imbrique Spec / TaskTemplate / ContainerSpec). `.Config` ne
// compte qu'a la racine : `.HostConfig.LogConfig.Config` (options du pilote de
// logs) est hors Env.
const DOCKER_HOLDER_KEYS = new Set(["spec", "containerspec", "tasktemplate"]);
const DOCKER_ROOT_HOLDER_KEYS = new Set(["config", "containerconfig"]);
const DOCKER_ENV_TOKEN_RE = /(?:^|[\s;|&()'"`])(?:[^\s;|&()'"`]*[\\/])?(?:env|printenv)(?:\.[a-z]+)?(?=$|[\s;|&()'"`])/i;
// Redirections d'un blanc entre deux mots (`2>&1`, `>`, `>>`, `&>`, `<<-`…).
const DOCKER_GAP_REDIR_RE = /\d*(?:&>>?|<<<|<<-?|<>|>&\d*|<&\d*|>>?\|?)/g;

function dockerBaseName(value) {
  const s = String(value).replace(/\\/g, "/");
  return s.slice(s.lastIndexOf("/") + 1).toLowerCase().replace(/\.(?:exe|com|cmd|bat)$/, "");
}

// Incidences des mots d'une ligne : etages separes par un operateur de controle
// (`| ; & ( )`, accolade, fin de ligne) ; l'operande d'une redirection est
// ecarte (il reste dans l'etage, marque `operand: true` pour le saut).
function dockerStages(text, words) {
  const stages = [];
  let cur = null;
  let skipOperand = false;
  let comment = false;
  for (let j = 0; j < words.length; j += 1) {
    const w = words[j];
    if (j === 0) {
      DOCKER_GAP_REDIR_RE.lastIndex = 0;
      if (DOCKER_GAP_REDIR_RE.test(text.slice(0, w.start))) skipOperand = true;
    }
    if (j > 0) {
      const gap = text.slice(words[j - 1].end, w.start);
      if (comment && /[\r\n]/.test(gap)) comment = false;
      if (!comment) {
        DOCKER_GAP_REDIR_RE.lastIndex = 0;
        const hadRedir = DOCKER_GAP_REDIR_RE.test(gap);
        const rest = gap.replace(DOCKER_GAP_REDIR_RE, "");
        if (/[|;&()\r\n]/.test(rest)) { cur = null; skipOperand = false; }
        else if (hadRedir) skipOperand = true;
      }
    }
    if (comment) continue;
    if (!w.quoted && w.value.charAt(0) === "#") { comment = true; cur = null; skipOperand = false; continue; }
    if (w.value === "{" || w.value === "}") { cur = null; skipOperand = false; continue; }
    if (!cur) { cur = { words: [] }; stages.push(cur); }
    if (skipOperand) { skipOperand = false; continue; }
    cur.words.push({ w: w, idx: j });
  }
  return stages;
}

// Avance sur les mots-options ; rend le premier mot non-option et le drapeau
// `unknown` (option hors liste : son eventuel operande n'est pas reconnu).
function dockerSkipOpts(words, from, valueSet, boolSet) {
  let j = from;
  let unknown = false;
  while (j < words.length) {
    const v = words[j].value;
    if (v === "--") { j += 1; break; }
    if (v.length < 2 || v.charAt(0) !== "-") break;
    if (v.indexOf("=") !== -1) { j += 1; continue; }
    // #5511 (2e PR) : la casse des options COURTES compte (`-H` hote != `-h`
    // aide chez docker) ; seules les longues sont comparees en minuscules.
    const lv = v.charAt(1) === "-" ? v.toLowerCase() : v;
    if (valueSet.has(lv)) { j += 2; continue; }
    if (boolSet.has(lv)) { j += 1; continue; }
    if (v.charAt(1) !== "-" && v.length > 2 && dockerShortCluster(v, valueSet, boolSet)) { j += 1; continue; }
    unknown = true;
    j += 1;
  }
  return { j: j, unknown: unknown };
}
// Amas de drapeaux courts (`-it`, `-uroot`, `-eFOO=1`) : chaque lettre avant
// la derniere est un booleen court, la derniere un booleen ou une option a
// valeur (la valeur est collee).
function dockerShortCluster(v, valueSet, boolSet) {
  const chars = v.slice(1);
  for (let i = 0; i < chars.length; i += 1) {
    const s = "-" + chars[i];
    if (boolSet.has(s)) continue;
    if (i === chars.length - 1 && valueSet.has(s)) return true;
    return false;
  }
  return true;
}

// --- #5511 (2e PR) : enveloppes wsl/ssh, redirection vers l'oubli -------------
// `wsl -d Ubuntu -- docker inspect X` et `ssh hote 'docker inspect X'` font
// sortir l'environnement par le meme chemin que `docker inspect` : le corps
// enveloppe est relu par `scanContainerEnv` (borne en profondeur). La commande
// `docker -H … inspect X` (option globale avant la commande) est traitee par
// `DOCKER_GLOBAL_VALUE` + la casse exacte des options courtes ci-dessus.
// `docker inspect X >/dev/null 2>&1` n'affiche rien (idiome de test d'existence):
// admis quand stdout ET stderr de l'etage finissent dans le vide.
const DOCKER_WSL_VALUE = /^(?:-d|-u|--distribution|--user|--cd|--shell-type)$/i;
const DOCKER_SSH_VALUE = new Set([
  "-B", "-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l",
  "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w", "-P",
]);
// Mots de `wsl` qui suivent ses options : la commande enveloppee.
function dockerWslTail(rest) {
  let j = 0;
  while (j < rest.length) {
    const v = rest[j].value;
    if (v === "--" || v === "-e" || v === "--exec") { j += 1; break; }
    if (v.length > 1 && v.charAt(0) === "-") {
      if (v.indexOf("=") !== -1) { j += 1; continue; }
      if (DOCKER_WSL_VALUE.test(v)) { j += 2; continue; }
      j += 1;
      continue;
    }
    break;
  }
  return rest.slice(j);
}
// Mots de `ssh` qui suivent la destination : la commande distante.
function dockerSshTail(rest) {
  let j = 0;
  while (j < rest.length) {
    const v = rest[j].value;
    if (v === "--") { j += 1; break; }
    if (v.length > 1 && v.charAt(0) === "-") {
      if (v.indexOf("=") !== -1) { j += 1; continue; }
      if (DOCKER_SSH_VALUE.has(v)) { j += 2; continue; }
      j += 1;
      continue;
    }
    break;
  }
  if (j >= rest.length) return [];
  return rest.slice(j + 1);
}
// Corps enveloppe : la tranche brute de l'etage a partir de la commande
// (guillemets et redirections conserves) ; une commande entiere entre
// guillemets (`ssh hote 'docker inspect X'`) est de-cotee par le shell local
// puis relue par le shell distant : sa VALEUR est la ligne de commande.
function dockerWrapBody(tail, text, rawEnd) {
  if (tail.length === 1 && tail[0].quoted) return tail[0].value + text.slice(tail[0].end, rawEnd);
  return text.slice(tail[0].start, rawEnd);
}
// Fin brute de l'etage (operateur de controle exclu, redirections comprises).
// `stages[s+1]` commence apres l'operateur ; le blanc entre le dernier mot de
// l'etage et le premier mot suivant est relu hors operateurs de redirection.
function dockerStageRawEnd(text, words, stages, s) {
  const next = stages[s + 1];
  if (!next || !next.words.length) return text.length;
  const first = next.words[0];
  const prev = words[first.idx - 1];
  if (!prev) return first.w.start;
  const gap = text.slice(prev.end, first.w.start);
  for (let i = 0; i < gap.length; i += 1) {
    DOCKER_GAP_REDIR_RE.lastIndex = i;
    const m = DOCKER_GAP_REDIR_RE.exec(gap);
    if (m && m.index === i && m[0].length > 0) { i += m[0].length - 1; continue; }
    if (/[|;&()\r\n]/.test(gap.charAt(i))) return prev.end + i;
  }
  return first.w.start;
}
const DOCKER_REDIR_RE = /(?:(\d+)?(>>|>\||>&|>)|(&>>|&>))/y;
const DOCKER_REDIR_TARGET_RE = /^[ \t]*("[^"]*"|'[^']*'|`[^`]*`|[^\s;|&()<>]+)/;
// stdout et stderr de l'etage finissent-ils dans le vide (/dev/null, $null) ?
// Simulation gauche-droite des redirections : `> /dev/null` (fd 1), `2>/dev/null`
// (fd 2), `&>/dev/null` (les deux), `2>&1` (dup de fd 1 COURANT : apres
// `> /dev/null`, stderr passe dans le vide ; avant, non). Les `>` d'un mot cite
// (gabarit) ne comptent pas. `stdoutOnly` : seule la sortie standard doit
// finir dans le vide (lecture nommee `printenv NOM` : la valeur sort sur stdout).
function dockerStageDiscardsOutput(text, words, stages, s, stageStart, rawEnd, stdoutOnly) {
  const st = stages[s];
  if (!st.words.length) return false;
  const start = stageStart;
  const quoted = [];
  for (let k = 0; k < words.length; k += 1) {
    const w = words[k];
    if (w.start < start) continue;
    if (w.start >= rawEnd) break;
    if (w.quoted) quoted.push([w.start - start, Math.min(w.end, rawEnd) - start]);
  }
  const region = text.slice(start, rawEnd);
  let f1 = "other";
  let f2 = "other";
  let i = 0;
  while (i < region.length) {
    let skipTo = -1;
    for (let q = 0; q < quoted.length; q += 1) {
      if (i >= quoted[q][0] && i < quoted[q][1]) { skipTo = quoted[q][1]; break; }
    }
    if (skipTo > i) { i = skipTo; continue; }
    DOCKER_REDIR_RE.lastIndex = i;
    const m = DOCKER_REDIR_RE.exec(region);
    if (!m || m.index !== i) { i += 1; continue; }
    const both = m[3] !== undefined;
    const op = both ? m[3] : m[2];
    let p = i + m[0].length;
    const tm = DOCKER_REDIR_TARGET_RE.exec(region.slice(p));
    if (!tm) break;
    p += tm[0].length;
    const target = tm[1].replace(/^["'`]|["'`]$/g, "");
    const isNull = target === "/dev/null" || target === "$null" || target === "nul" || target === "NUL";
    if (both) {
      f1 = isNull ? "null" : "other";
      f2 = isNull ? "null" : "other";
    } else if (op === ">&") {
      const fd = m[1] || "1";
      if (/^\d+$/.test(target)) {
        const src = target === "1" ? f1 : target === "2" ? f2 : "other";
        if (fd === "1") f1 = src; else if (fd === "2") f2 = src;
      } else if (fd === "1") {
        f1 = isNull ? "null" : "other";
        f2 = isNull ? "null" : "other";
      } else if (fd === "2") {
        f2 = isNull ? "null" : "other";
      }
    } else {
      const fd = m[1] || "1";
      if (fd === "1") f1 = isNull ? "null" : "other";
      else if (fd === "2") f2 = isNull ? "null" : "other";
    }
    i = p;
  }
  return stdoutOnly ? f1 === "null" : f1 === "null" && f2 === "null";
}

function dockerTopParse(argv) {
  const g = dockerSkipOpts(argv, 0, DOCKER_GLOBAL_VALUE, DOCKER_GLOBAL_BOOL);
  let j = g.j;
  let v = j < argv.length ? argv[j].value.toLowerCase() : "";
  // Option globale hors liste : on suppose qu'elle a pris le mot suivant pour
  // valeur et que le sous-commande est celui d'apres.
  if (g.unknown && !DOCKER_TOP_WORDS.has(v)) {
    const g2 = dockerSkipOpts(argv, j + 1, DOCKER_GLOBAL_VALUE, DOCKER_GLOBAL_BOOL);
    const c = g2.j < argv.length ? argv[g2.j].value.toLowerCase() : "";
    if (DOCKER_TOP_WORDS.has(c)) { j = g2.j; v = c; }
  }
  return { verb: v, rest: argv.slice(j + 1) };
}

function dockerComposeParse(argv) {
  const g = dockerSkipOpts(argv, 0, DOCKER_COMPOSE_GLOBAL_VALUE, DOCKER_COMPOSE_GLOBAL_BOOL);
  let j = g.j;
  let v = j < argv.length ? argv[j].value.toLowerCase() : "";
  if (g.unknown && !DOCKER_COMPOSE_WORDS.has(v)) {
    const g2 = dockerSkipOpts(argv, j + 1, DOCKER_COMPOSE_GLOBAL_VALUE, DOCKER_COMPOSE_GLOBAL_BOOL);
    const c = g2.j < argv.length ? argv[g2.j].value.toLowerCase() : "";
    if (DOCKER_COMPOSE_WORDS.has(c)) { j = g2.j; v = c; }
  }
  return { verb: v, rest: argv.slice(j + 1) };
}

// --- gabarit Go d'un `--format` -------------------------------------------------
// Classes : root (l'objet entier), env (le tableau Env ou sa descendance),
// holder (un objet qui CONTIENT Env : `.Config` a la racine, ContainerConfig,
// Spec, TaskTemplate, ContainerSpec), unknown (variable non liee, corps de
// define). `safe` = hors de ces classes.
function dockerPathClass(segs) {
  const low = [];
  for (let i = 0; i < segs.length; i += 1) {
    const s = segs[i].toLowerCase();
    if (s === "env") return "env";
    low.push(s);
  }
  if (!low.length) return "safe";
  const last = low[low.length - 1];
  if (DOCKER_HOLDER_KEYS.has(last)) return "holder";
  if (low.length === 1 && DOCKER_ROOT_HOLDER_KEYS.has(last)) return "holder";
  return "safe";
}

// Actions `{{ … }}` (chaines, caracteres bruts et runes sautes) ; `null` =
// action non fermee.
function dockerTplActions(tpl) {
  const out = [];
  const n = tpl.length;
  let i = 0;
  while (i < n) {
    const open = tpl.indexOf("{{", i);
    if (open < 0) break;
    let j = open + 2;
    let close = -1;
    while (j < n) {
      const c = tpl[j];
      if (c === '"' || c === "`" || c === "'") {
        const q = c;
        j += 1;
        while (j < n && tpl[j] !== q) { if (tpl[j] === "\\") j += 1; j += 1; }
        if (j >= n) break;
        j += 1;
        continue;
      }
      if (c === "}" && tpl[j + 1] === "}") { close = j; break; }
      j += 1;
    }
    if (close < 0) { out.push(null); break; }
    out.push(tpl.slice(open + 2, close));
    i = close + 2;
  }
  return out;
}

const DOCKER_TPL_TOKEN_RE = /\s+|("(?:[^"\\]|\\.)*"?|`[^`]*`?)|('(?:[^'\\]|\\.)*'?)|(:=|[(),=|])|(\$\.[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*|\$[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*|\$|\.(?=[A-Za-z_])[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*|\.)|(-?[0-9][0-9A-Za-z_.]*)|([A-Za-z_][A-Za-z0-9_]*)|(.)/g;

function dockerTplTokens(src) {
  const out = [];
  DOCKER_TPL_TOKEN_RE.lastIndex = 0;
  let m;
  while ((m = DOCKER_TPL_TOKEN_RE.exec(src)) !== null) {
    if (m[0] === "") { DOCKER_TPL_TOKEN_RE.lastIndex += 1; continue; }
    if (m[1] !== undefined || m[2] !== undefined) { out.push({ t: "str" }); continue; }
    if (m[3] !== undefined) { out.push({ t: "p", v: m[3] }); continue; }
    if (m[4] !== undefined) { out.push({ t: "path", v: m[4] }); continue; }
    if (m[5] !== undefined) { out.push({ t: "num" }); continue; }
    if (m[6] !== undefined) { out.push({ t: "word", v: m[6] }); continue; }
    if (m[7] !== undefined) { out.push({ t: "op" }); continue; }
  }
  return out;
}

// Analyse du gabarit : chaque chemin ou variable cite est classe ; un chemin
// sous la portee d'un `range`/`with` se resout contre la valeur de l'objet de
// portee (`.`), une variable non liee est `unknown` (refus).
function dockerTemplateVerdict(tpl) {
  const out = { env: false, root: false, holder: false, unknown: false, split: false };
  const mark = (cls) => { if (cls !== "safe") out[cls] = true; };
  const rank = { safe: 0, root: 1, holder: 2, unknown: 3, env: 4 };
  const worst = (a, b) => (rank[b] > rank[a] ? b : a);
  const stack = [{ ctx: "root", vars: new Map() }];
  const top = () => stack[stack.length - 1];
  const lookup = (name) => {
    for (let k = stack.length - 1; k >= 0; k -= 1) {
      if (stack[k].vars.has(name)) return stack[k].vars.get(name);
    }
    return "unknown";
  };
  const resolvePath = (v) => {
    let base;
    let rest = "";
    if (v.charAt(0) === "$") {
      const m = /^\$([A-Za-z_][A-Za-z0-9_]*)?(.*)$/.exec(v);
      rest = m[2];
      base = m[1] ? lookup("$" + m[1]) : "root";
    } else {
      rest = v.slice(1);
      base = top().ctx;
    }
    const segs = rest ? (rest.charAt(0) === "." ? rest.slice(1) : rest).split(".") : [];
    if (base === "root") return segs.length ? dockerPathClass(segs) : "root";
    if (base === "safe") return "safe";
    return base;
  };
  // Evalue une suite de jetons a partir de `from` ; reconnait une declaration
  // `$x [, $y] := pipeline` et lie les variables a la classe du resultat.
  const evalTokens = (toks, from) => {
    let i = from;
    let cls = "safe";
    const vars = [];
    while (i < toks.length && toks[i].t === "path" && /^\$[A-Za-z_]/.test(toks[i].v)) {
      vars.push(toks[i].v.split(".")[0]);
      i += 1;
      if (toks[i] && toks[i].t === "p" && toks[i].v === ",") { i += 1; continue; }
      break;
    }
    let decl = false;
    if (vars.length && toks[i] && toks[i].t === "p" && (toks[i].v === ":=" || toks[i].v === "=")) { decl = true; i += 1; }
    else if (vars.length) { i = from; vars.length = 0; }
    for (; i < toks.length; i += 1) {
      // `split` detache la valeur de son nom (`index (split . "=") 1`) : un
      // `cut -d= -f1` suivant ne retirerait alors rien.
      if (toks[i].t === "word" && toks[i].v === "split") out.split = true;
      if (toks[i].t !== "path") continue;
      const c = resolvePath(toks[i].v);
      cls = worst(cls, c);
      mark(c);
    }
    if (decl) {
      for (let k = 0; k < vars.length; k += 1) top().vars.set(vars[k], cls);
    }
    return cls;
  };
  const actions = dockerTplActions(tpl);
  for (let a = 0; a < actions.length; a += 1) {
    const src = actions[a];
    if (src === null) { out.unknown = true; break; }
    const toks = dockerTplTokens(src);
    if (!toks.length) continue;
    const kw = toks[0].t === "word" ? toks[0].v : "";
    if (kw === "end") { if (stack.length > 1) stack.pop(); else out.unknown = true; continue; }
    if (kw === "else") {
      if (toks[1] && toks[1].t === "word" && toks[1].v === "if") evalTokens(toks, 2);
      continue;
    }
    if (kw === "range" || kw === "with") {
      const cls = evalTokens(toks, 1);
      stack.push({ ctx: cls, vars: new Map() });
      continue;
    }
    if (kw === "if") {
      evalTokens(toks, 1);
      stack.push({ ctx: top().ctx, vars: new Map() });
      continue;
    }
    if (kw === "define") { stack.push({ ctx: "unknown", vars: new Map() }); continue; }
    if (kw === "template") { evalTokens(toks, 2); continue; }
    if (kw === "block") { stack.push({ ctx: evalTokens(toks, 2), vars: new Map() }); continue; }
    evalTokens(toks, 0);
  }
  return out;
}

// Le mot `--format` est-il lisible (aucune substitution du shell dedans) ?
// Un `$` ou un accent grave hors guillemets simples est expanse par bash ou
// PowerShell : le gabarit recu n'est pas celui qu'on lit.
function dockerFormatReadable(fw) {
  const v = fw.value;
  if (v.indexOf("$") === -1 && v.indexOf("`") === -1) return true;
  return /^\$?'/.test(fw.raw);
}

function dockerInspectVerdict(rest, text) {
  let hasFormat = false;
  let formatWord = null;
  for (let j = 0; j < rest.length; j += 1) {
    const w = rest[j];
    const v = w.value;
    if (v === "--format" || v === "-f") {
      hasFormat = true;
      const nw = rest[j + 1];
      formatWord = nw ? { value: nw.value, raw: text.slice(nw.start, nw.end) } : { value: "", raw: "" };
      j += 1;
      continue;
    }
    if (v.indexOf("--format=") === 0) {
      hasFormat = true;
      const rw = text.slice(w.start, w.end);
      formatWord = { value: v.slice("--format=".length), raw: rw.slice(rw.indexOf("=") + 1) };
      continue;
    }
    if (/^-f./.test(v) && v.indexOf("--") !== 0) {
      hasFormat = true;
      const rw = text.slice(w.start, w.end);
      let raw = rw.slice(2);
      let val = v.slice(2);
      if (raw.charAt(0) === "=") { raw = raw.slice(1); val = v.slice(3); }
      formatWord = { value: val, raw: raw };
      continue;
    }
    if (v === "--type") { j += 1; continue; }
  }
  if (!hasFormat) return { kind: "docker-inspect", why: "no-format", cutable: false };
  if (!dockerFormatReadable(formatWord)) return { kind: "docker-inspect", why: "unreadable", cutable: false };
  const t = dockerTemplateVerdict(formatWord.value);
  if (t.env || t.root || t.holder || t.unknown) {
    const why = t.env ? "format-env" : t.unknown ? "format-unknown" : "format-object";
    return { kind: "docker-inspect", why: why, cutable: t.env && !(t.root || t.holder || t.unknown || t.split) };
  }
  return null;
}

function dockerComposeConfigVerdict(rest) {
  let names = false;
  let out = false;
  for (let j = 0; j < rest.length; j += 1) {
    const v = rest[j].value.toLowerCase();
    if (v === "-h" || v === "--help") return null;
    if (DOCKER_COMPOSE_NAMES_ONLY.has(v)) names = true;
    if (DOCKER_COMPOSE_VALUES_OUT.has(v) || /^--(?:environment|variables)=/.test(v)) out = true;
  }
  if (names && !out) return null;
  return { kind: "docker-compose-config", why: out ? "environment" : "full", cutable: false };
}

// Le texte (commande d'un conteneur, sans le nom du conteneur) AFFICHE-t-il
// l'environnement ? `printenv`, toujours ; `env` seulement sans commande a
// lancer (`env`, `env -u NAME`, `env NAME=v`, `env | …` impriment) ;
// `env -u NAME cmd …` lance la commande et n'imprime rien. La sortie d'un
// dump `NAME=valeur` taillee par le `cut` suivant est admise (regle
// `dockerCutFollows`) ; `printenv NOM` n'imprime que la VALEUR seule, un
// `cut -d= -f1` n'y protegerait rien : jamais admis (cutOk false).
// Position de programme via `bashCommandWord`, corps de shell relus par
// `bashBodies` ; au-dela de la borne, position non tranchee : lecture fermee
// sur le mot. Rend { dump, cutOk }.
function dockerEnvProgram(text, depth) {
  const none = { dump: false, cutOk: false };
  if (!text || !/(?:env|printenv)/i.test(text)) return none;
  let doubt = false;
  const words = bashWords(text, null);
  const stages = dockerStages(text, words);
  for (let s = 0; s < stages.length; s += 1) {
    const items = stages[s].words;
    for (let t = 0; t < items.length; t += 1) {
      const base = dockerBaseName(items[t].w.value);
      if (!DOCKER_ENV_PROGS.has(base)) continue;
      const verdict = bashCommandWord(words, items[t].idx);
      if (verdict === "doubt") { doubt = true; continue; }
      if (!verdict) continue;
      let dumps = true;
      let cutOk = true;
      if (base === "env") {
        // Options et affectations passees, le mot qui suit est-il une commande ?
        let j = items[t].idx + 1;
        while (j < words.length) {
          const v = words[j].value;
          if (words[j].cmdPos || v === "--") break;
          if (v.charAt(0) === "-" && v.length > 1) {
            // Options a valeur separee : -u / -C / -S (et leur forme longue).
            if (/^(?:-[uCS]|--(?:unset|chdir|split-string))$/i.test(v) && !(words[j + 1] && words[j + 1].cmdPos)) j += 1;
            j += 1;
            continue;
          }
          if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(v)) { j += 1; continue; }
          break;
        }
        if (j < words.length && !words[j].cmdPos) dumps = false;
      } else {
        // `printenv NOM` : la valeur seule sort ; `--` termine les options.
        let dashdash = false;
        for (let j = items[t].idx + 1; j < words.length && !words[j].cmdPos; j += 1) {
          const v = words[j].value;
          if (dashdash) { cutOk = false; break; }
          if (v === "--") { dashdash = true; continue; }
          if (v.charAt(0) === "-" && v.length > 1) continue;
          cutOk = false;
          break;
        }
      }
      if (dumps && !(cutOk && dockerCutFollows(text, words, stages, s))) return { dump: true, cutOk: cutOk };
    }
  }
  if ((depth || 0) < PS_REREAD_MAX_DEPTH) {
    const bodies = bashBodies(text, 0);
    for (let k = 0; k < bodies.length; k += 1) {
      const r = dockerEnvProgram(bodies[k], (depth || 0) + 1);
      if (r.dump) return r;
    }
  } else if (bashBodies(text, 0).length > 0) {
    doubt = true;
  }
  if (doubt && DOCKER_ENV_TOKEN_RE.test(text)) return { dump: true, cutOk: false };
  return none;
}

// `docker exec …` : options sautees, le premier mot non-option est le
// conteneur et le texte qui le suit est relu comme une ligne de commande.
function dockerExecVerdict(rest, text, stageEnd, d) {
  let j = 0;
  let unknown = false;
  while (j < rest.length) {
    const v = rest[j].value;
    if (v === "--") { j += 1; break; }
    if (v.length < 2 || v.charAt(0) !== "-") break;
    if (v.indexOf("=") !== -1) { j += 1; continue; }
    const lv = v.toLowerCase();
    if (DOCKER_EXEC_VALUE.has(lv)) { j += 2; continue; }
    if (DOCKER_EXEC_BOOL.has(lv)) { j += 1; continue; }
    if (v.charAt(1) !== "-" && v.length > 2 && dockerShortCluster(v, DOCKER_EXEC_VALUE, DOCKER_EXEC_BOOL)) { j += 1; continue; }
    unknown = true;
    j += 1;
  }
  if (j >= rest.length) return null;
  const tail = text.slice(rest[j].end, stageEnd);
  const env = dockerEnvProgram(tail, d);
  if (env.dump) return { kind: "docker-exec-env", why: "tail", cutable: env.cutOk };
  if (unknown && DOCKER_ENV_TOKEN_RE.test(tail)) return { kind: "docker-exec-env", why: "unknown-flag", cutable: false };
  return null;
}

// Etage suivant = `cut` qui ne garde que le premier champ (`-d= -f1`, `-s`
// admis) : la sortie d'un inspect Env ou d'un exec env y perd sa valeur.
// Regle : l'operateur est un pipe, `cut` est le programme, les seules options
// sont un delimiteur `=` unique et le champ `1`, aucun operande fichier.
function dockerCutFollows(text, words, stages, s) {
  const next = stages[s + 1];
  if (!next || !next.words.length) return false;
  // Le blanc se lit entre le mot REEL qui precede `cut` (un operande de
  // redirection ecarte en fait partie : `2>/dev/null | cut`) et `cut`.
  const first = next.words[0].w;
  const prev = words[next.words[0].idx - 1];
  if (!prev) return false;
  const gap = text.slice(prev.end, first.start).replace(DOCKER_GAP_REDIR_RE, "").replace(/\s+/g, "");
  if (gap !== "|" && gap !== "|&") return false;
  if (dockerBaseName(first.value) !== "cut") return false;
  return cutKeepsFirstField(next);
}

// Options d'un etage `cut` qui ne garde que le premier champ : un delimiteur
// `=` unique et le champ `1` (`-s` admis), aucun operande fichier. Partage
// par la famille docker (dockerCutFollows) et la projection « noms seuls »
// d'un `env` nu (#5912, revue ai-01 du 31/12, point 3).
function cutKeepsFirstField(stage) {
  let delim = false;
  let fields = false;
  for (let j = 1; j < stage.words.length; j += 1) {
    const v = stage.words[j].w.value;
    const lv = v.toLowerCase();
    const isLong = (name) => lv.indexOf("--") === 0 && lv.length >= 3 && name.indexOf(lv) === 0;
    if (lv === "-d" || lv === "--delimiter" || isLong("--delimiter")) {
      const nw = stage.words[j + 1];
      if (!nw || nw.w.value !== "=") return false;
      delim = true;
      j += 1;
      continue;
    }
    if (lv.indexOf("-d") === 0 && lv.length > 2) { if (v.slice(2) !== "=") return false; delim = true; continue; }
    if (lv.indexOf("--delimiter=") === 0) { if (v.slice("--delimiter=".length) !== "=") return false; delim = true; continue; }
    if (lv === "-f" || lv === "--fields" || isLong("--fields")) {
      const nw = stage.words[j + 1];
      if (!nw || nw.w.value !== "1") return false;
      fields = true;
      j += 1;
      continue;
    }
    if (lv.indexOf("-f") === 0 && lv.length > 2) { if (v.slice(2) !== "1") return false; fields = true; continue; }
    if (lv.indexOf("--fields=") === 0) { if (v.slice("--fields=".length) !== "1") return false; fields = true; continue; }
    if (lv === "-s" || lv === "--suppress-empty" || isLong("--suppress-empty")) continue;
    return false;
  }
  return delim && fields;
}

function dockerStageVerdict(base, st, t, text, stageEnd, d) {
  let argv = st.words.slice(t + 1).map((it) => it.w);
  if (base === "docker-compose" || base === "podman-compose") {
    const c = dockerComposeParse(argv);
    if (c.verb === "config") return dockerComposeConfigVerdict(c.rest);
    if (c.verb === "exec" || c.verb === "run") return dockerExecVerdict(c.rest, text, stageEnd, d);
    return null;
  }
  let p = dockerTopParse(argv);
  if (p.verb === "compose") {
    const c = dockerComposeParse(p.rest);
    if (c.verb === "config") return dockerComposeConfigVerdict(c.rest);
    if (c.verb === "exec" || c.verb === "run") return dockerExecVerdict(c.rest, text, stageEnd, d);
    return null;
  }
  if (p.verb === "exec") return dockerExecVerdict(p.rest, text, stageEnd, d);
  if (p.verb === "container" || p.verb === "image") {
    const g = dockerSkipOpts(p.rest, 0, DOCKER_GLOBAL_VALUE, DOCKER_GLOBAL_BOOL);
    const sub = g.j < p.rest.length ? p.rest[g.j].value.toLowerCase() : "";
    const rest = p.rest.slice(g.j + 1);
    if (sub === "inspect") return dockerInspectVerdict(rest, text);
    if (p.verb === "container" && sub === "exec") return dockerExecVerdict(rest, text, stageEnd, d);
    return null;
  }
  if (p.verb === "inspect") return dockerInspectVerdict(p.rest, text);
  return null;
}

// Affectation PowerShell `$x = docker …` (ou `[type]$x = `, `$a = $b = `).
function dockerPsAssign(words, k) {
  if (k < 2) return false;
  if (words[k - 1].value !== "=") return false;
  return /^(?:\[[^\]]*\])?\$[A-Za-z_]/.test(words[k - 2].value);
}

// Corps d'un `cmd /c …` / `cmd /k …` : le mot unique tel quel, ou les mots
// joints par un espace (cmd relit la ligne). Null hors de cette forme.
function dockerCmdBody(items) {
  let k = 0;
  while (k < items.length) {
    const v = items[k].w.value;
    if (/^\/[ck]$/i.test(v)) {
      const rest = items.slice(k + 1);
      if (!rest.length) return null;
      return rest.length === 1 ? rest[0].w.value : rest.map((x) => x.w.value).join(" ");
    }
    if (/^\/[a-z](?::[^\s]*)?$/i.test(v)) { k += 1; continue; }
    return null;
  }
  return null;
}

function scanContainerEnv(text, tool, d) {
  if (!/(?:docker|podman)/i.test(text)) return { hit: null, doubtful: false };
  let doubtful = false;
  const nested = [];
  const words = bashWords(text, nested);
  const stages = dockerStages(text, words);
  for (let s = 0; s < stages.length; s += 1) {
    const st = stages[s];
    const stageEnd = st.words.length ? st.words[st.words.length - 1].w.end : 0;
    const stageStart = st.words.length ? st.words[0].w.start : 0;
    const rawEnd = st.words.length ? dockerStageRawEnd(text, words, stages, s) : 0;
    for (let t = 0; t < st.words.length; t += 1) {
      const item = st.words[t];
      const base = dockerBaseName(item.w.value);
      const isDocker = DOCKER_PROGRAM_RE.test(base);
      const isCmd = base === "cmd";
      const isWrap = base === "wsl" || base === "ssh";
      if (!isDocker && !isCmd && !isWrap) continue;
      let pos = t === 0;
      if (!pos) {
        const verdict = bashCommandWord(words, item.idx);
        if (verdict === "doubt") { if (isDocker || isWrap) doubtful = true; continue; }
        pos = verdict === true || (tool === "PowerShell" && dockerPsAssign(words, item.idx));
      }
      if (!pos) continue;
      if (isCmd) {
        if (d >= PS_REREAD_MAX_DEPTH) { doubtful = true; continue; }
        const body = dockerCmdBody(st.words.slice(t + 1));
        if (body !== null) {
          const inner = scanCommand(body, "Bash", d + 1);
          if (inner.hit) return { hit: inner.hit, doubtful: false };
          if (inner.doubtful) doubtful = true;
        }
        continue;
      }
      if (isWrap) {
        if ((d || 0) >= PS_REREAD_MAX_DEPTH) { doubtful = true; continue; }
        const rest = st.words.slice(t + 1).map((it) => it.w);
        const tail = base === "wsl" ? dockerWslTail(rest) : dockerSshTail(rest);
        if (!tail.length) continue;
        const body = dockerWrapBody(tail, text, rawEnd);
        if (/(?:docker|podman)/i.test(body)) {
          const inner = scanContainerEnv(body, tool, (d || 0) + 1);
          if (inner.hit) return { hit: inner.hit, doubtful: false };
          if (inner.doubtful) doubtful = true;
        }
        // Le shell distant relit lui-meme un `bash -c <mot>` /
        // `sh -c <mot>` : `ssh hote 'bash -c "docker inspect c1"'`. Meme
        // relecture bornee que la passe Bash de `scanCommand`.
        const innerBodies = bashBodies(body, 0);
        if (innerBodies.doubt) doubtful = true;
        for (let k = 0; k < innerBodies.length; k += 1) {
          const innerCmd = scanCommand(innerBodies[k], "Bash", (d || 0) + 1);
          if (innerCmd.hit) return { hit: innerCmd.hit, doubtful: false };
          if (innerCmd.doubtful) doubtful = true;
        }
        continue;
      }
      let res = dockerStageVerdict(base, st, t, text, stageEnd, d);
      if (res && res.cutable && dockerCutFollows(text, words, stages, s)) res = null;
      if (res && dockerStageDiscardsOutput(text, words, stages, s, stageStart, rawEnd)) res = null;
      if (res) return { hit: res, doubtful: false };
    }
  }
  // Sous l'outil Bash, commande en substitution dans un mot (`"$(docker
  // inspect c)"`, `` `docker inspect c` ``) : `bashWords` l'a relevee, le mot
  // qui la porte n'est pas un programme. Relue par cette passe seule, bornee
  // en profondeur (le corps est plus court).
  if (tool === "Bash" && nested.length && (d || 0) < PS_REREAD_MAX_DEPTH) {
    for (let k = 0; k < nested.length; k++) {
      if (!nested[k] || !/(?:docker|podman)/i.test(nested[k])) continue;
      const inner = scanContainerEnv(nested[k], "Bash", (d || 0) + 1);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful: doubtful };
}

// --- #5331 : l'operande d'un verbe ouvert par une parenthese --------------------
//
// Mesure du 22/12 (commentaire ai-01 sur roo-extensions#5331) : des formes
// Python ordinaires sont refusees a tort -- `t.split(nl) ** 2`, `len(head) *
// 2`, `print(len(nl) * 2)`. Le verbe d'affichage y est un ARGUMENT de la
// fonction, pas une commande : rien n'est lu. Le garde, lui, voyait le verbe
// en position de commande et prenait pour operande ce qui suivait la
// parenthese qui le ferme -- le `*` de `** 2` devenait un joker, et un joker
// atteint toujours `.env` (famille « 70 refus sans lecture »).
//
// Repere : sous le lexer Bash, un verbe d'affichage suivi immediatement d'une
// `(` est la commande d'un sous-shell ou d'un groupe (`( list )`). Ses
// operandes sont DANS les parentheses ; ce qui suit la `)` ne peut plus etre
// son operande -- un mot place juste apres une `)` est une erreur de syntaxe
// bash (`(cat) .env` : "syntax error near unexpected token `.env'"). Le
// segment du verbe est donc coupe a la `)` qui le ferme.
//
// Ce qui ne change pas (le segment coupe est un PREFIXE de l'ancien : le
// garde ne peut que raréfier ses refus, jamais les étendre) :
//   - le lexer n'est pas Bash (outil PowerShell) : la `( … )` y est une
//     sous-expression d'argument, pas un sous-shell (`gc (gc) .env` lit) ;
//   - la zone cmd.exe (`ctx.noComments`) : la parenthese y a un autre sens ;
//   - une enveloppe PowerShell citee (`ctx.psQuotes`) ;
//   - une commande distante nommee (ssh, docker, podman, wsl, psexec,
//     winrm) : le lexer du corps n'est pas connu ;
//   - une parenthese IMBROQUEE : `$(`, `<(`, `>(`, `\\(`, ou une `(` precedee
//     d'un guillemet -- le groupe est alors evalue par un autre shell
//     (`x=$(head) * 2` : la substitution est vivante) ;
//   - une redirection qui suit la `)` : `(cat) < .env` LIT le fichier. La
//     coupe est donc refusee des que la `)` est suivie d'une redirection
//     (`<`, `<<`, `<<<`, `0<` …), d'un `&>` ou d'une continuation de ligne
//     (`\`) ; et, plus largement, des que le texte porte une redirection
//     APRES le verbe : le garde de `main` analysait encore, dans le segment
//     trop long du verbe, la redirection d'une commande voisine --
//     `'f(nl) * 2' | xargs 0< .env` : le `xargs` LIT, le garde refusait par
//     le joker, pas par la redirection ;
//   - une region entre le verbe et la `)` qui porte un guillemet, un
//     antislash, un `$`, un accent grave, un `;`, un `|`, un `&` ou un
//     saut de ligne : la `)` qui la ferme n'est alors pas celle du groupe.
//
// Ce qui reste refuse (formes mesurees le 22/12, hors de ce volet) :
//   - `python -c "print(len(nl) * 2)"` DONNE A L'OUTIL POWERSHELL : le
//     lexer est PowerShell, la coupe ne s'applique pas ;
//   - `x=$(head) * 2`, `$(nl) * 2` : groupes imbriques, verdict inchange ;
//   - `ssh h "f(nl) * 2"` : shell distant, lexer inconnu, verdict inchange.
const PAREN_VERB_EXACT_RE = /^(?:cat|type|gc|sls|strings|get-content|select-string|head|tail|less|more|nl)$/i;
const PAREN_EXE_SUFFIX_RE = /\.(?:exe|com)$/i;
const PAREN_VERB_WORD_RE = /[\w-]+$/;
const PAREN_REGION_CHAR_RE = /^[\w \t,.=+\-/%:^~[\]@*?]$/;
const PAREN_EMBEDDING_RE = /[$<>\\`"']/;
const PAREN_TAIL_RE = /^[ \t)\]}]*(?:[*+\-/%=,.:;!|^~?(]|$)/;
const OTHER_SHELL_RE = /(?:^|[^\w.-])(?:ssh|docker|podman|psexec|winrm|wsl)(?![\w])/i;

// Borne le segment d'un verbe ouvert par une `(` : le segment s'arrete a la
// `)` qui ferme le groupe. Voir la famille plus haut.
function parenOperandLimit(text, mm, from, bound, ctx, otherShell, lastRedirect) {
  if (!ctx || ctx.tool !== "Bash") return bound;
  if (ctx.noComments) return bound; // zone cmd.exe
  if (ctx.psQuotes) return bound; // enveloppe PowerShell citee
  if (otherShell) return bound; // shell distant : lexer inconnu
  const head = mm[0].replace(PAREN_EXE_SUFFIX_RE, "");
  const wm = PAREN_VERB_WORD_RE.exec(head);
  if (!wm || !PAREN_VERB_EXACT_RE.test(wm[0])) return bound;
  const verbStart = mm.index + mm[0].length - wm[0].length;
  let open = verbStart - 1;
  while (open >= 0 && (text[open] === " " || text[open] === "\t")) open -= 1;
  if (open < 0 || text[open] !== "(") return bound;
  // Une redirection APRES le verbe : la coupe retirerait des jetons que le
  // garde de `main` analysait encore (le segment d'un verbe s'arrete a la
  // fin de la commande, pas a la fin du texte).
  if (lastRedirect > open) return bound;
  // Une `(` precedee d'un guillemet, d'un `$`, d'un `<`, d'un `>` ou d'un
  // antislash ouvre un groupe IMBRIQUE : le shell qui l'evalue n'est pas
  // celui du lexer Bash, la coupe ne s'y applique pas.
  let j = open - 1;
  while (j >= 0 && "([{ \t".indexOf(text[j]) !== -1) j -= 1;
  if (j >= 0 && PAREN_EMBEDDING_RE.test(text[j])) return bound;
  let depth = 0;
  for (let i = from; i < bound; i++) {
    const c = text[i];
    if (c === ")") {
      if (depth === 0) {
        // Ce qui suit la `)` : un mot est une erreur de syntaxe bash, mais
        // une REDIRECTION (`<`, `<<`, `0<`, `&>`) LIT encore le fichier, et
        // une continuation de ligne (`\`) peut la cacher -- la coupe est
        // refusee dans ces deux cas. Les `)`/`]`/`}` qui suivent sont regardes
        // (le groupe peut etre imbrique : `( (cat) ) < .env` LIT encore).
        return PAREN_TAIL_RE.test(text.slice(i + 1, bound)) ? i : bound;
      }
      depth -= 1;
      continue;
    }
    if (c === "(") {
      depth += 1;
      continue;
    }
    if (!PAREN_REGION_CHAR_RE.test(c)) return bound;
  }
  return bound;
}

// --- #5331 : le filtre qui finit une substitution de processus ------------------
//
// Mesure du 31/12 (310 839 commandes reelles de la flotte sur 7 jours, relues par
// `main` et par cette branche) : la comparaison des NOMS de deux fichiers,
// `diff <(sed 's/=.*//' a/.env | sort) <(sed 's/=.*//' b/.env | sort)`, passait
// sur `main` et etait refusee ici. `sort`, ajoute le 30/12, prenait pour operande
// la substitution ecrite APRES la `)` qui le ferme -- celle de la commande
// exterieure. C'est la forme conseillee : elle ne montre aucune valeur.
//
// Regle : un des programmes ajoutes le 30/12, nourri par un tube et ferme par une
// `)`, n'a pas pour operandes les `<( ... )` qui suivent cette `)`. Leur contenu
// n'est pas perdu : un verbe d'affichage qui s'y trouve est lu pour lui-meme
// (`diff <(a | sort) <(sort b/.env)` reste refuse). Ce qui n'est pas dans une
// substitution reste dans le segment (`comm <(a | sort) b/.env` reste refuse).
//
// Bornes -- rien de ce que `main` refuse n'est leve :
//   - les programmes ajoutes seulement : `cat <(a | head) <(sed ... .env)` garde
//     le verdict de `main` ;
//   - derriere un TUBE seulement : le segment du verbe precedent s'y arretait deja
//     sur `main`. Ouvert par la `(` (`cat <(sort a) <(sed ... .env)`), le filtre
//     coupe le segment de `cat`, que `main` lisait jusqu'au bout : inchange ;
//   - lexer Bash, hors d'une chaine, sans `<#` ni zone d'un autre lexer.
// Rend { close, tail } (la `)` qui ferme, le debut du reste du segment), ou null.
const PIPE_FILTER_RE = /^(?:tac|od|xxd|base64|sort|shuf|dd)$/;
function pipeFilterTail(text, mm, from, bound) {
  if (mm[0][0] !== "|" || !PIPE_FILTER_RE.test(matchedVerbName(mm[0]))) return null;
  let close = from;
  while (close < bound && text[close] !== ")") {
    if (!PAREN_REGION_CHAR_RE.test(text[close])) return null;
    close += 1;
  }
  if (close >= bound) return null;
  let tail = close + 1;
  for (;;) {
    let i = tail;
    while (i < bound && (text[i] === " " || text[i] === "\t")) i += 1;
    if (i + 1 >= bound || text[i] !== "<" || text[i + 1] !== "(") break;
    let depth = 1;
    i += 2;
    while (i < bound && depth > 0) {
      const c = text[i];
      if (c === "\\") { i += 2; continue; }
      if (c === "'" || c === '"' || c === "`") { i = bashSkipQuoted(text, i); continue; }
      if (c === "(") depth += 1;
      else if (c === ")") depth -= 1;
      i += 1;
    }
    tail = Math.min(i, bound); // non fermee avant la borne : le reste est dedans
    if (depth > 0) break;
  }
  return tail > close + 1 ? { close, tail } : null;
}

// --- #5809 : les redirections d'une commande composee alimentent ses verbes ---
//
// Constat (issue #5809, mesure du 26/12 sur ce siege, vrai hook, charge
// PreToolUse, cible de synthese) : `(cat) &> out.txt < .env` LIT le fichier et
// la garde sort a 0. Le `cat` est la commande d'un sous-shell ; sous bash, les
// redirections ecrites apres la `)` qui le ferme s'appliquent au sous-shell :
// son entree standard est celle du fichier, et `cat` la lit.
//
// La cause tient en deux trous de meme nature -- la cible n'etait pas dans le
// segment du verbe :
//   - `segmentEnd` fermait le segment sur le `&` de `&>` (lu comme un
//     separateur de commande) : tout ce qui suivait etait invisible, dans un
//     sous-shell comme dans une commande simple (`cat &> out.txt < .env`
//     lisait aussi) -- corrige dans `segmentEnd` ;
//   - le segment d'un verbe se ferme au `;` qui le suit, a la `)` de son
//     sous-shell, au `done` de sa boucle, au `fi` de son `if`, a la `}` de son
//     groupe : `{ cat; } < .env`, `(cat; ) < .env`, `for f in a; do cat; done
//     < .env` et `if true; then cat; fi < .env` lisaient le fichier et
//     passaient -- corrige ici.
//
// Regle : les redirections qui suivent le mot qui FERME une commande composee
// (`)`, `}`, `done`, `fi`, `esac`) sont lues comme un segment SUPPLEMENTAIRE
// de la commande, quand elle contient un verbe d'affichage qui LIT l'entree
// standard du groupe. Ce segment passe par `scanSegment` : la cible y est
// classee et nommee comme celle de n'importe quel autre verbe.
//   `bashCompoundMap` parcourt le texte (guillemets, commentaires, heredocs) et
//   releve les commandes composees avec leur region de redirection
//   (`compoundRedirects`) et les verbes d'affichage en POSITION DE COMMANDE.
//   Le verbe est reconnu avec les ENVELOPPES de la passe principale (`sudo`,
//   `command`, `exec`, `env`, affectation, `xargs`, `timeout`, `nice`, `nohup`,
//   `cmd /c`, le mot-cle `time`), depuis un guillemet ouvrant (`{ "cat"; }`) et
//   derriere une negation (`{ ! cat; }`) : meme grammaire que `VERB_RE`, meme
//   tete `VERB_HEAD_BODY`. Seule la regarde change -- elle accepte aussi ce qui
//   FERME la commande du verbe (`;`, `&`, `}`), parce qu'ici le verbe peut
//   n'avoir AUCUN operande (`{ command cat; } < .env`, `{ "cat"; } < .env`).
//   `if`, `while` et `until` laissent le mot suivant en position de commande :
//   `if cat; then …; fi < .env` et `while cat; do …; done < .env` sont lus
//   (`case` non : `case x in cat) …` a `cat` pour motif).
//   Le verbe alimente le groupe s'il n'a pas d'OPERANDE DE FICHIER
//   (`compoundVerbOperand`) : un mot qui n'est ni un drapeau (`-n`), ni un
//   argument numerique (`-n 1`, `tail -n +1`), ni la cible d'une redirection
//   propre du verbe (`cat > out.txt`). Un mot SANS PARTIE LITTERALE (`$F`,
//   `${F}`, `$1`, `"$F"`, `$(…)`) n'en est pas un : il peut s'etendre a vide
//   (mesure 26/12 : `{ cat $F; } < .env` lit le fichier, `$F` vide -- il
//   passait, corrige par cette regle).
//
// Ce qui garde son verdict :
//   - l'outil Bash seulement : sous PowerShell `<` n'est pas un operateur
//     (erreur d'analyse, rien n'est lu -- mesure 26/12, 5.1 et 7.6.11 : « Le
//     terme '&>' n'est pas reconnu ») ; une chaine citee est sautee par le
//     parcours, un corps PowerShell cite n'y est pas lu ;
//   - un verbe qui porte son operande de fichier lit CE fichier, pas l'entree
//     standard du groupe : `{ cat a.txt; } < .env` et `{ cat "a.txt"; } < .env`
//     passent (mesure 26/12 en shell reel : rien n'est lu) -- comme
//     `(cat notes.txt) < .env`, sur-refus de la passe principale, y reste
//     refuse ;
//   - un MOT qui suit les redirections est une erreur de syntaxe bash : la
//     commande composee ne s'execute pas, rien n'est lu -- elle est ignoree
//     (`(true) &>out.txt cat .env` reste a 0) ;
//   - une commande composee sans verbe d'affichage, ou sans redirection qui
//     nomme une cible : rien ne change ;
//   - un heredoc (`<<`), une here-string (`<<<`) et une duplication de
//     descripteur (`<&0`, `2>&1`) ne nomment pas de fichier.
//
// Effet assume : un groupe dont le corps ne s'execute pas ou ne lit pas est
// refuse quand meme -- `while false; do cat; done < .env` (le corps ne tourne
// pas), `( cat a.txt ) &> out.txt < .env` (operande dans un sous-shell),
// `{ echo x | cat; } < .env` (le verbe lit le tube, pas le groupe),
// `{ cat < a.txt; } < .env` et `{ cat $(echo a.txt); } < .env` (le verbe a sa
// propre source) : meme classe que les sur-refus deja assumes (une cible
// nommee dans le segment d'un verbe, lue ou non). Mesure du differentiel 26/12 :
// 3 968 nouveaux refus sur 16 204 commandes, 0 REFUS->PASS, 3 648 lus en shell
// reel, 320 sur-refus.
//
// NON PRIS (residus mesures le 26/12 sur ce siege, vrai hook et shell reel) :
//   - `while read l; do echo "$l"; done < .env` lit le fichier ligne a ligne et
//     passe -- `read` et `echo` ne sont pas des verbes d'affichage de la liste ;
//   - `f() { cat; }; f < .env` (le verbe est dans le corps d'une fonction, la
//     redirection au site d'appel) ;
//   - `{ eval cat; } < .env`, `{ sh -c cat; } < .env` et `{ C=cat; $C; } < .env`
//     -- enveloppes non listees et variable non resolue, memes residus que la
//     passe principale (`eval cat < .env` et `sh -c cat < .env` y passent
//     aussi : mesure 26/12).
// Voir la doc, section « Redirection d'un verbe d'affichage dans une commande
// composee, et `&>` (#5809) ».
const COMPOUND_HEAD_WORDS = new Set(["while", "until", "for", "select", "if", "case"]);
const COMPOUND_TAIL_WORDS = { done: "loop", fi: "if", esac: "case" };
const BASH_WORD_STOP_RE = /[\s|;&()<>{}'"`\\]/;
const REDIRECT_WORD_STOP_RE = /[\s|;&()<>]/;
// Un mot-cle ou un mot ordinaire en position de commande : ce qui peut ouvrir
// un mot (`$F`, un guillemet, un antislash, `!`) n'en est pas un.
const COMPOUND_PEEK_STOP_RE = /[\s|;&()<>'"`\\$!{}]/;

// #5809 : le verbe d'affichage d'une commande composee, lu depuis une position
// de commande avec les enveloppes de la passe principale et depuis un guillemet
// ouvrant. COLLANTE (`y`) : essayee a une position de commande du parcours,
// jamais sur le texte entier.
const COMPOUND_VERB_LOOKAHEAD = String.raw`(?=[\s"'\`(<|);&}]|\\\s|$)`;
const compoundVerbSource = (envelope) =>
  String.raw`(?:"\s*)?(?:${envelope}){0,4}(?:"\s*)?${VERB_HEAD_BODY}` + COMPOUND_VERB_LOOKAHEAD;
const COMPOUND_VERB_AT_RE = new RegExp(compoundVerbSource(VERB_ENVELOPE), "iy");
const COMPOUND_VERB_AT_NO_PS_RE = new RegExp(compoundVerbSource(VERB_ENVELOPE_NO_PS), "iy");

// #5809 : un mot de bash lu depuis `i` (guillemets, parametres, substitutions et
// echappements compris). Rend { end, literal } : `literal` = les caracteres du
// mot qui NE dependent pas d'une expansion (`$F`, `${F}`, `$(…)`, accent
// grave). Vide, le mot peut s'etendre a VIDE : `{ cat $F; } < .env` lit le
// fichier quand `$F` est vide -- `cat` n'a alors plus d'operande.
function bashWord(text, i) {
  const n = text.length;
  let j = i;
  let literal = "";
  while (j < n) {
    const ch = text[j];
    if (/[\s|;&()<>]/.test(ch)) break;
    if (ch === "'" || ch === '"') {
      const e = bashSkipQuoted(text, j);
      const inner = text.slice(j + 1, Math.max(j + 1, e - 1));
      literal +=
        ch === "'"
          ? inner
          : inner.replace(/\$\([^)]*\)|\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|\$[0-9@#?*!$-]|`[^`]*`/g, "");
      j = e;
      continue;
    }
    if (ch === "`") { j = bashSkipQuoted(text, j); continue; }
    if (ch === "\\") { if (j + 1 < n) literal += text[j + 1]; j += 2; continue; }
    if (ch === "$" && text[j + 1] === "(") {
      // Substitution de commande : jusqu'a la `)` de meme profondeur.
      let d = 0;
      j += 1;
      while (j < n) {
        if (text[j] === "(") d += 1;
        else if (text[j] === ")") { d -= 1; if (d === 0) { j += 1; break; } }
        else if (text[j] === "'" || text[j] === '"' || text[j] === "`") { j = bashSkipQuoted(text, j); continue; }
        j += 1;
      }
      continue;
    }
    if (ch === "$" && text[j + 1] === "{") {
      const e = text.indexOf("}", j + 2);
      j = e === -1 ? n : e + 1;
      continue;
    }
    if (ch === "$") {
      j += 1;
      if (/[A-Za-z_0-9@#?*!$-]/.test(text[j] || "")) j += 1;
      while (j < n && /[A-Za-z0-9_]/.test(text[j])) j += 1;
      continue;
    }
    literal += ch;
    j += 1;
  }
  return { end: j, literal };
}

// #5809 : le verbe a-t-il un OPERANDE DE FICHIER ? Lit les mots qui suivent la
// tete du verbe, dans sa commande, et rend true seulement si un operande de
// fichier est present SANS qu'un autre operande demande l'entree standard :
//   - un drapeau (`-n`, `-c`, `--`), un nombre (`-n 1`, `tail -n +1`) et la
//     cible d'une redirection PROPRE du verbe (`cat > out.txt`) n'en sont pas ;
//   - `-`, `/dev/stdin` et `/dev/fd/0` lisent l'entree standard : false
//     (`{ cat a.txt -; } < .env` lit le fichier) ;
//   - un mot sans partie litterale (`$F`, `"$F"`, `$(…)`) peut s'etendre a
//     vide : il n'est pas compte (`{ cat $F; } < .env` lit le fichier ; `{ cat
//     "$F" a.txt; } < .env` a un operande statique et passe).
function compoundVerbOperand(text, from) {
  const n = text.length;
  let i = from;
  let fileOperand = false;
  while (i < n) {
    const ch = text[i];
    if (ch === " " || ch === "\t" || ch === "\r") { i += 1; continue; }
    if (ch === "\n" || ch === ";" || ch === "|" || ch === "&" || ch === "(" || ch === ")" || ch === "}") break;
    if (ch === "#") break; // commentaire jusqu'a la fin de ligne
    if (ch === "<" || ch === ">") { i = skipRedirectWord(text, i); continue; }
    const w = bashWord(text, i);
    i = w.end === i ? i + 1 : w.end;
    // Sans partie litterale, un drapeau ou un nombre : pas un operande de
    // fichier. `-` demande l'entree standard.
    if (w.literal === "-") return false;
    if (w.literal === "" || w.literal.startsWith("-") || /^[+-]?\d+$/.test(w.literal)) continue;
    if (w.literal === "/dev/stdin" || w.literal === "/dev/fd/0") return false;
    fileOperand = true;
  }
  return fileOperand;
}

// Les redirections qui suivent le mot qui ferme une commande composee.
// Rend { from, to, ok, any } : `any` = au moins une redirection lue ; `ok` =
// false si un MOT suit les redirections (erreur de syntaxe bash : la commande
// composee ne s'execute pas).
function compoundRedirects(text, from) {
  const n = text.length;
  let i = from;
  let any = false;
  const blanks = (j) => {
    while (j < n && (text[j] === " " || text[j] === "\t" || text[j] === "\r")) j += 1;
    return j;
  };
  const wordEnd = (j) => {
    // #5331 (revue rx#5838) : un guillemet dans le mot de redirection est suivi
    // jusqu'a sa fermeture -- la cible de `< "a b/.env"` est UN mot (`a b/.env`),
    // pas `"a` puis un mot perdu qui faisait echouer la commande composee.
    while (j < n && !REDIRECT_WORD_STOP_RE.test(text[j])) {
      if (text[j] === "\"" || text[j] === "'") {
        const skipped = bashSkipQuoted(text, j);
        j = skipped > j ? skipped : j + 1;
        continue;
      }
      if (text[j] === "\\") { j += 2; continue; } // `a\ b/.env` : blanc echappe
      j += 1;
    }
    return j;
  };
  while (i < n) {
    i = blanks(i);
    if (i >= n) break;
    const c = text[i];
    // Un commentaire (`#` en tete d'un mot) ferme la commande, il n'est pas
    // un mot : `(cat) &> out.txt < .env # cmd` s'execute.
    if (c === "#" || c === "\n" || c === ";" || c === "|" || c === ")" || c === "}") break;
    let j = i;
    if (c === "&") {
      // `&>` / `&>>` : redirection de bash. `&&` et `&` sont des separateurs.
      if (text[j + 1] !== ">") break;
      j += 2;
      if (text[j] === ">") j += 1;
    } else {
      // Un descripteur (`0<`, `2>`) puis l'operateur.
      while (j < n && text[j] >= "0" && text[j] <= "9") j += 1;
      if (text[j] !== "<" && text[j] !== ">") {
        // Un MOT : bash refuse la commande (erreur de syntaxe) -- rien ne
        // s'execute, la commande composee est ignoree.
        return { from, to: i, ok: false, any };
      }
      const op = text[j];
      j += 1;
      if (op === "<" && text[j] === "<") {
        // Heredoc (`<<`, `<<-`) ou here-string (`<<<`) : le delimiteur ou la
        // chaine n'est pas un fichier.
        j += 1;
        if (text[j] === "<") j += 1;
        else if (text[j] === "-") j += 1;
      } else if (text[j] === "&") {
        j += 1; // `>&` / `<&` : un descripteur ou un fichier
      } else if (op === ">") {
        if (text[j] === ">") j += 1; // `>>`
        if (text[j] === "|") j += 1; // `>|` / `>>|`
      }
    }
    j = blanks(j);
    j = wordEnd(j);
    i = j;
    any = true;
  }
  return { from, to: i, ok: true, any };
}

// La cible d'une redirection : l'operateur et le mot qui le suit. Le mot
// d'une redirection n'est PAS un operande du verbe : `cat < f` lit l'entree
// standard, pas `f`.
function skipRedirectWord(text, i) {
  const n = text.length;
  let j = i;
  if (text[j] === "<" && text[j + 1] === "<") {
    j += 2;
    if (text[j] === "<" || text[j] === "-") j += 1;
  } else if (text[j] === ">" && text[j + 1] === ">") {
    j += 2;
    if (text[j] === "|") j += 1;
  } else if ((text[j] === ">" || text[j] === "<") && text[j + 1] === "&") {
    j += 2; // `>&` / `<&` : un descripteur, pas un fichier
  } else {
    j += 1;
  }
  while (j < n && (text[j] === " " || text[j] === "\t")) j += 1;
  if (text[j] === "\"" || text[j] === "'") return bashSkipQuoted(text, j);
  while (j < n && !REDIRECT_WORD_STOP_RE.test(text[j])) j += 1;
  return j;
}

// Les commandes composees d'un texte bash : pour chacune, l'etendue de ses
// redirections (celles qui suivent le mot qui la ferme), et les verbes
// d'affichage qu'elles contiennent.
// Rend { groups, verbs } : `groups` = les commandes composees (sous-shell
// `( … )`, groupe `{ …; }`, boucle `… done`, `if … fi`, `case … esac`) avec
// leurs redirections ; `verbs` = les verbes d'affichage rencontres en position
// de commande, avec `start` (leur position) et `from` (la fin de la tete du
// verbe, ou commence son operande).
function bashCompoundMap(text) {
  const n = text.length;
  const groups = [];
  const verbs = [];
  const stack = [];
  const st = { ix: null };
  const verbRe = PS_TERMINAL_RE.test(text) ? COMPOUND_VERB_AT_RE : COMPOUND_VERB_AT_NO_PS_RE;
  let skip = null; // corps de heredoc a sauter
  let cmdPos = true; // le mot suivant est en position de commande
  let i = 0;
  const closeGroup = (frame, close, regionStart) => {
    const red = compoundRedirects(text, regionStart);
    if (!red.any || !red.ok) return;
    groups.push({ open: frame.open, close, from: red.from, to: red.to });
  };
  const peek = (from) => {
    let j = from;
    while (j < n && !COMPOUND_PEEK_STOP_RE.test(text[j])) j += 1;
    return { word: text.slice(from, j).toLowerCase(), end: j };
  };
  // Le verbe en position de commande courante. Le guillemet qui le FERME
  // (`{ "cat"; }`, `command "cat"`) est consomme avec lui, et quand le verbe
  // ouvre une chaine qui CONTINUE (`powershell -Command "Get-Content a.txt"`),
  // la lecture reprend apres le guillemet fermant : une lecture de chaine
  // depuis ce guillemet avalerait la fin de la commande composee.
  const takeVerb = () => {
    const start = i;
    verbRe.lastIndex = i;
    const m = verbRe.exec(text);
    if (!m) return false;
    const odd = (m[0].split('"').length - 1) % 2 === 1;
    const end = verbRe.lastIndex;
    // `from` (ou commence l'operande) saute le guillemet fermant avec la tete.
    const from = odd && text[end] === '"' ? end + 1 : end;
    i = from;
    if (odd && text[end] !== '"') i = bashSkipQuoted(text, start + m[0].lastIndexOf('"'));
    verbs.push({ start, from });
    cmdPos = false;
    return true;
  };
  while (i < n) {
    if (skip && i >= skip.start) {
      i = skip.end;
      skip = null;
      continue;
    }
    const c = text[i];
    if (cmdPos && (c === '"' || c === "\\")) {
      // Verbe entre guillemets (`{ "cat"; }`) ou colle a un antislash
      // (`{ \cat; }`) : essaye avant la lecture de chaine.
      if (takeVerb()) continue;
    }
    if (c === "\\") { i += 2; continue; }
    if (c === "`") {
      // Accent grave : une substitution, comme `$( … )` -- son corps est du
      // code (`{ echo `cat`; } < .env` lit le fichier).
      const top = stack.length ? stack[stack.length - 1] : null;
      if (top && top.kind === "tick") {
        stack.pop();
        cmdPos = false;
      } else {
        stack.push({ kind: "tick", open: i });
        cmdPos = true;
      }
      i += 1;
      continue;
    }
    if (c === "'" || c === '"') {
      i = bashSkipQuoted(text, i);
      cmdPos = false;
      continue;
    }
    if (c === "$" && text[i + 1] === "'") {
      i = bashSkipQuoted(text, i + 1);
      cmdPos = false;
      continue;
    }
    if (c === "#" && (i === 0 || /[\s|&()<>]/.test(text[i - 1]))) {
      const nl = text.indexOf("\n", i);
      i = nl === -1 ? n : nl;
      continue;
    }
    if (c === " " || c === "\t" || c === "\r") { i += 1; continue; }
    if (c === "\n" || c === ";") { cmdPos = true; i += 1; continue; }
    if (c === "|") { cmdPos = true; i += text[i + 1] === "|" ? 2 : 1; continue; }
    if (c === "&") {
      // `&>` : redirection (l'operateur et sa cible). `&&` et `&` :
      // separateurs de commande. `>&` / `<&` : l'operateur et sa cible sont
      // consommes par skipRedirectWord, qui ne laisse rien derriere.
      if (text[i + 1] === ">") { i = skipRedirectWord(text, i + 1); continue; }
      cmdPos = true;
      i += text[i + 1] === "&" ? 2 : 1;
      continue;
    }
    if (c === "(") {
      if (opensGroup(text, i)) {
        const prev = i > 0 ? text[i - 1] : "";
        // `$( … )`, `<( … )` et `>( … )` : une substitution, pas un
        // sous-shell -- elle ne porte pas de redirection propre.
        stack.push({ kind: prev === "$" || prev === "<" || prev === ">" ? "subst" : "sub", open: i });
        cmdPos = true;
        i += 1;
        continue;
      }
      i += 1;
      continue;
    }
    if (c === ")") {
      const frame = stack.length ? stack[stack.length - 1] : null;
      if (frame && (frame.kind === "sub" || frame.kind === "subst")) {
        stack.pop();
        if (frame.kind === "sub") closeGroup(frame, i, i + 1);
        cmdPos = false;
      } else if (frame && frame.kind === "case") {
        // Branche d'un `case` (`x) cat;;`) : le mot qui suit la `)` est en
        // position de commande.
        cmdPos = true;
      }
      i += 1;
      continue;
    }
    if (c === "{") {
      if (opensGroup(text, i)) { stack.push({ kind: "grp", open: i }); cmdPos = true; i += 1; continue; }
      i += 1;
      continue;
    }
    if (c === "}") {
      const frame = stack.length ? stack[stack.length - 1] : null;
      if (frame && frame.kind === "grp" && closesGroup(text, i)) {
        stack.pop();
        closeGroup(frame, i, i + 1);
        cmdPos = false;
      }
      i += 1;
      continue;
    }
    if (c === "<" && text[i + 1] === "<" && text[i + 2] !== "<") {
      const span = heredocSpan(text, st, i);
      if (span) skip = span;
      i += 2;
      continue;
    }
    if (c === "<" || c === ">") { i = skipRedirectWord(text, i); continue; }
    if (cmdPos) {
      if (c === "!") { i += 1; continue; } // negation de bash : `! cat` lit
      const pk = peek(i);
      if (pk.end > i) {
        if (COMPOUND_HEAD_WORDS.has(pk.word)) {
          stack.push({ kind: pk.word === "if" ? "if" : pk.word === "case" ? "case" : "loop", open: i });
          i = pk.end;
          cmdPos = pk.word === "if" || pk.word === "while" || pk.word === "until";
          continue;
        }
        if (COMPOUND_TAIL_WORDS[pk.word]) {
          const kind = COMPOUND_TAIL_WORDS[pk.word];
          for (let k = stack.length - 1; k >= 0; k -= 1) {
            if (stack[k].kind !== kind) continue;
            const frame = stack.splice(k, 1)[0];
            closeGroup(frame, pk.end - 1, pk.end);
            break;
          }
          i = pk.end;
          cmdPos = false;
          continue;
        }
        if (pk.word === "do" || pk.word === "then" || pk.word === "else" || pk.word === "elif") {
          i = pk.end;
          cmdPos = true;
          continue;
        }
      }
      if (takeVerb()) continue;
      cmdPos = false;
    }
    // Un MOT (hors position de commande).
    const start = i;
    while (i < n && !BASH_WORD_STOP_RE.test(text[i])) i += 1;
    if (i === start) i += 1;
  }
  return { groups, verbs };
}

// Les redirections d'une commande composee alimentent les verbes d'affichage
// qu'elle contient (outil Bash). La passe est ADDITIVE : elle n'enleve aucun
// verdict de la passe principale, elle n'en ajoute que la ou la cible nommee
// etait invisible.
function scanCompoundRedirects(text, tool, ctx, cds) {
  const none = { hit: null, doubtful: false };
  if (tool !== "Bash") return none;
  // Ni la zone cmd.exe ni une enveloppe PowerShell ne coupent la passe : leur
  // mention est n'importe ou dans le texte (un commentaire), et la coupe etait
  // un contournement -- `(cat) &> out.txt < .env # cmd` sortait a 0 (mesure
  // 26/12). Le parcours a son lexer bash : une chaine citee est sautee, un
  // corps PowerShell cite n'y est pas lu. Le segment de redirection se lit
  // avec le MÊME lexer (bash), quoi que le texte mentionne : sous celui de
  // cmd.exe, le `&` de `&>` fermait le segment avant sa cible.
  const bashCtx = ctx ? { tool: ctx.tool, noComments: false, psQuotes: null } : null;
  const map = bashCompoundMap(text);
  if (!map.groups.length || !map.verbs.length) return none;
  let doubtful = false;
  for (const g of map.groups) {
    // Le groupe contient-il un verbe d'affichage SANS operande de fichier ?
    // C'est lui qui lit l'entree standard du groupe -- donc la cible de la
    // redirection. Un verbe qui a son operande (`{ cat a.txt; } < .env`) lit
    // ce fichier-la, l'entree standard du groupe n'est pas lue.
    let feeds = false;
    for (const v of map.verbs) {
      if (v.start < g.open || v.start >= g.close) continue;
      if (compoundVerbOperand(text, v.from)) continue;
      feeds = true;
      break;
    }
    if (!feeds) continue;
    // Les redirections du groupe nomment-elles une cible ? Le dossier courant
    // est lu au moment de la redirection ET au moment du groupe : un `cd`
    // dans un groupe `{ …; }` change le dossier de la redirection.
    const cwds = [cwdBefore(cds, g.from), cwdBefore(cds, g.open)];
    for (const cwd of cwds) {
      const res = scanSegment(text, g.from, cwd, bashCtx, -1, g.to, false, undefined, undefined);
      if (res.hit) return { hit: res.hit, doubtful: false };
      if (res.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful };
}

// Le texte nomme-t-il une cible avec un verbe d'affichage ?
// Rend { hit, doubtful } : hit = cible (REFUS), doubtful = doute de parse.
function scanCommandText(text, tool, depth) {
  const d = depth || 0;
  const ctx = lexicalContext(text, tool);
  // La mention de cmd et les changements de dossier se lisent l'un et l'autre
  // sur le texte brut OU joint (#5414) : `c` + antislash + fin de ligne + `md
  // //c "cd /d .claude && type settings.json"` lit le fichier (Git Bash). La
  // mention de cmd est celle du contexte lexical (`noComments`).
  const cds = cdAnchors(text, ctx.noComments, tool === "PowerShell");
  // #5589 : la zone cmd.exe consulte aussi le dossier du texte dont les accents
  // graves d'echappement sont retires (``c`d .claude; cmd /c "c^at settings.json"``).
  const cdsCmd = cds.concat(cdAnchorsStripped(text, tool));
  // Les segments sont bornes par le verbe SUIVANT : le segment d'un verbe ne
  // peut pas depasser le debut du suivant. Sans cette borne, une ligne qui
  // enchaine beaucoup de verbes (`(cat foo.txt) x (cat foo.txt) x ...`,
  // 42 Ko) donnait a CHAQUE verbe tout ce qui suivait — O(texte) par verbe,
  // soit 17 s pour 2 000 verbes (mesure 12/12 ; la forme quadratique
  // existait deja sur `main`, ou la meme charge etait refusee tot).
  // La borne ne perd aucun jeton : chaque jeton du texte reste dans le
  // segment d'un verbe (le sien, ou celui du verbe suivant). Seule la coupe
  // #5331 (verbe ouvert par une `(`) retire des jetons : ceux qui suivent la
  // `)` qui ferme le groupe -- inertes sous bash (un mot apres une `)` est
  // une erreur de syntaxe).
  const matches = [];
  VERB_RE.lastIndex = 0;
  let m;
  while ((m = VERB_RE.exec(text)) !== null) matches.push(m);
  let doubtful = false;
  // #5288 : l'etat de citation au verbe, lu depuis l'ORIGINE du texte. Les
  // contextes de chaine sont ceux de `stripComments` (le lecteur deja revu du
  // hook) ; ils sont empiles dans `open` (les verbes sont lus dans l'ordre du
  // texte : la pile avance avec eux, le cout reste lineaire).
  const frames = [];
  // #5288 (P1) : etat de lecture des corps de heredoc (le lecteur les saute :
  // bash les lit litteralement). `uncertain` = le lecteur n'a pas su modeliser
  // le cas (ligne poursuivie, trop d'operateurs) : il s'abstient alors, et la
  // coupe n'a lieu -> le segment est lu en entier (fail closed).
  const hd = tool === "Bash" ? { ix: null, lastEnd: -1, ops: 0, uncertain: false } : null;
  stripComments(text, tool, frames, hd);
  // #5331 : etendue de chaque chaine double LUE DEPUIS L'ORIGINE (cle = indice du
  // guillemet ouvrant), remise au lexer bash du segment (cf. segmentEnd) : une
  // seule passe sur les contextes, cout lineaire.
  const dquoteSpans = new Map();
  for (let k = 0; k < frames.length; k += 1) {
    if (frames[k].kind === "dquote" && frames[k].closed) dquoteSpans.set(frames[k].start, frames[k]);
  }
  // La premiere chaine NON TERMINEE du texte : sous bash, une chaine non
  // terminee rend le shell muet (« unexpected EOF ») -- le segment qui la
  // contient ne lit rien. Sous PowerShell la regle ne s'applique PAS : le
  // jeton d'arret de l'analyse `--%` rend le texte qui suit LITERAL (le
  // lecteur de chaines ne le voit pas) ; une apostrophe y serait un faux
  // « non termine » qui laisserait passer une lecture reelle.
  let unclosedFrom = -1;
  for (let k = 0; k < frames.length && !(hd && hd.uncertain); k += 1) {
    if (!frames[k].closed) {
      const s = frames[k].start;
      // Le guillemet non termine ouvre-t-il un MOT ? `x.md 'y` : oui (le mot
      // commence au guillemet) ; `cred"entials.json` : non (le guillemet est
      // AU MILIEU du mot). Une coupe au milieu d'un mot tronquerait le jeton
      // deja forme : la coupe ne s'applique qu'a un guillemet qui commence un
      // mot (le mot reste alors entier, et le segment qui le contient est
      // mort : bash echoue avant d'executer quoi que ce soit).
      unclosedFrom = s === 0 || /[\s;|&()<>]/.test(text[s - 1]) ? s : -1;
      break;
    }
  }
  // #5331 : un shell distant nomme dans le texte change le lexer du corps --
  // la coupe du segment d'un verbe ouvert par une `(` ne s'y applique pas.
  // La recherche est faite UNE fois par texte (le cout resterait lineaire).
  const otherShell = OTHER_SHELL_RE.test(text);
  // Un `<#` dans le texte : `segmentEnd` ne ferme pas un segment sur un `|` du bloc.
  const blockMark = text.indexOf("<#") !== -1;
  // Derniere redirection du texte (-1 : aucune) : la coupe #5331 ne
  // s'applique pas a un verbe place avant elle.
  let lastRedirect = -1;
  for (let k = text.length - 1; k >= 0; k--) {
    if (text[k] === "<" || text[k] === ">") {
      lastRedirect = k;
      break;
    }
  }
  const open = [];
  let fp = 0;
  // #5331 : la carte « groupe ou variable dans le prefixe » (prefixGroupMap),
  // calculee UNE fois par texte, a la premiere chaine candidate.
  let prefixBad = null;
  for (let i = 0; i < matches.length; i++) {
    const mm = matches[i];
    const from = mm.index + mm[0].length;
    let bound = i + 1 < matches.length ? matches[i + 1].index : text.length;
    while (open.length && open[open.length - 1].end < from) open.pop();
    while (fp < frames.length && frames[fp].start < from) {
      if (frames[fp].end >= from) open.push(frames[fp]);
      fp += 1;
    }
    // La chaine qui contient le verbe (null s'il est au niveau code).
    const str = enclosingString(open);
    // #5331 (decision ai-01 du 30/12, point 3 ; revue du 30/12, point 1) : les
    // chaines `Write-Host '… type .env'` sont un SUR-REFUS. Sous l'outil
    // PowerShell, une chaine citee peut etre UN ARGUMENT LITTERAL d'une
    // commande d'affichage : rien de son contenu ne s'execute. La levee est
    // decidee par la POSITION de la chaine, jamais par son mot de tete :
    //   1. l'outil est PowerShell (les formes bash de la meme famille restent
    //      refusees : elles relevent du lecteur de chaines de #5288) ;
    //   2. le verbe est dans une chaine TERMINEE, et n'est pas le premier mot
    //      de son contenu (`'cat .env'` reste refuse : une chaine dont le
    //      contenu commence par un verbe PEUT etre un corps de commande) ;
    //   3. l'enonce est un appel de commande d'affichage (`Write-Host`,
    //      `Write-Output`, `echo`), sans groupe ni variable devant lui, et
    //      rien ne reprend sa sortie derriere. Le mot de tete ne suffit pas :
    //      executees, `return gc X` et `if cat X; then :; fi` AFFICHENT le
    //      fichier (mesure du 30/12, PowerShell 5.1 et 7). `iex`,
    //      `Invoke-Expression`, `[scriptblock]::Create`, `bash -c`, `pwsh -c`
    //      et les tubes `| iex` / `| bash` restent donc refuses, comme sur
    //      `main`. Raison d'etre et bornes : `displayCallStatement`.
    // Temoins de vrai shell : la suite (section « chaines inertes », #5331).
    if (
      tool === "PowerShell" &&
      str &&
      str.closed &&
      str.kind !== "code" &&
      str.end > str.start &&
      // la chaine est au niveau du CODE : elle n'est pas dans une autre
      // chaine. Une chaine imbriquee n'existe que dans une sous-expression
      // `"$( '…' )"` (sur-refus borne) ou derriere un lecteur desynchronise
      // (`"a\" … "`, here-string) : le groupe reel y serait invisible.
      open.length === 1
    ) {
      const off = verbOffsetInMatch(mm[0]);
      if (off >= 0) {
        const at = mm.index + off;
        if (at > str.start + 1 && at < str.end) {
          // la carte du prefixe est calculee une fois par texte, a la premiere
          // chaine candidate
          if (!prefixBad) prefixBad = prefixGroupMap(text, frames);
          if (displayCallStatement(text, str, frames, prefixBad, at)) continue;
        }
      }
    }
    // #5331 (revue ai-01 du 30/12, point 2) : sous l'outil PowerShell, `sort`
    // est l'alias de `Sort-Object` -- il ordonne des objets, il ne lit pas.
    // `Get-ChildItem | sort Name` etait refuse. Le verbe reste refuse derriere
    // une chaine cmd.exe (`cmd /c sort X`), avec un suffixe d'executable
    // (`sort.exe X`), dans une chaine et sous l'outil Bash (`sort X`).
    // Raison d'etre : `psSortIsNotReader`.
    if (tool === "PowerShell" && !str && psSortIsNotReader(mm[0])) continue;
    // Chaine NON TERMINEE contenant le verbe : rien ne s'execute -- le segment
    // est lu comme avant (fail closed), sans re-synchronisation ni coupe.
    const inUnclosed = !!(str && !str.closed);
    // #5331 : l'operande qui suit la `)` qui ferme un groupe ouvert devant le
    // verbe est INERTE sous bash : le segment s'arrete a la `)`. La coupe est
    // calculee sur la borne NON encore reduite (la garde de redirection de
    // #5331 doit voir la queue entiere du segment).
    const parenBound = parenOperandLimit(text, mm, from, bound, ctx, otherShell, lastRedirect);
    // Bash : une chaine non terminee plus loin dans le segment rend ce
    // segment mort (le shell echoue avant d'executer quoi que ce soit).
    if (tool === "Bash" && !inUnclosed && unclosedFrom >= from && unclosedFrom < bound) {
      bound = unclosedFrom;
    }
    // Les deux coupes (#5288 chaine non terminee, #5331 operande inerte) ne se
    // cumulent pas : la plus resserree l'emporte. Sous une chaine non terminee
    // (#5288), le segment est lu ENTIER (fail closed) : la coupe #5331 ne
    // s'y'applique pas.
    const segmentBound = inUnclosed ? bound : Math.min(bound, parenBound);
    // #5331 : filtre qui finit une substitution de processus (pipeFilterTail).
    // Ses operandes propres sont lus, puis le reste du segment apres les
    // `<( ... )` de la commande exterieure.
    let segmentFrom = from;
    if (tool === "Bash" && !str && !ctx.noComments && !ctx.psQuotes && !otherShell && !blockMark) {
      const cut = pipeFilterTail(text, mm, from, segmentBound);
      if (cut) {
        const own = scanSegment(
          text, from, cwdBefore(cds, mm.index), ctx, mm.index, cut.close, false, undefined, undefined, dquoteSpans
        );
        if (own.hit) return { hit: own.hit, doubtful: false };
        if (own.doubtful) doubtful = true;
        segmentFrom = cut.tail;
      }
    }
    const res = scanSegment(
      text,
      segmentFrom,
      cwdBefore(cds, mm.index),
      ctx,
      mm.index,
      segmentBound,
      false,
      undefined,
      !inUnclosed && str ? str.end : undefined,
      dquoteSpans
    );
    if (res.hit) return { hit: res.hit, doubtful: false };
    if (res.doubtful) doubtful = true;
  }
  // #5809 : les redirections d'une commande composee (`( … )`, `{ …; }`,
  // `… done`, `… fi`) alimentent les verbes d'affichage qu'elle contient.
  const compound = scanCompoundRedirects(text, tool, ctx, cds);
  if (compound.hit) return { hit: compound.hit, doubtful: false };
  if (compound.doubtful) doubtful = true;
  // #5291 : verbe d'affichage coupe par une continuation de ligne.
  const joined = scanJoinedVerbs(text, cds, ctx);
  if (joined.hit) return { hit: joined.hit, doubtful: false };
  if (joined.doubtful) doubtful = true;
  // #5417 : accent grave dans le nom d'une applet (echappement PowerShell 5.1).
  const tick = scanBacktickVerbs(text, cds, tool);
  if (tick.hit) return { hit: tick.hit, doubtful: false };
  if (tick.doubtful) doubtful = true;
  // #5591 : guillemets dans le mot d'un verbe ou d'un operande -- la vue des
  // mots colles est relue avec le meme outil et la meme profondeur (la vue n'a
  // plus de mot a remplacer : pas de recursion possible).
  const glue = quotedWordView(text, tool);
  if (glue.changed) {
    const glued = scanCommand(glue.text, tool, d);
    if (glued.hit) return { hit: glued.hit, doubtful: false };
    if (glued.doubtful) doubtful = true;
  }
  // #5591, commentaire 2 : NEL (U+0085), blanc du lexer PowerShell -- vue ou
  // chaque NEL devient un espace, relue sous l'outil PowerShell (la vue n'a
  // plus de NEL : pas de recursion possible).
  if (tool === "PowerShell" && text.indexOf("\u0085") !== -1) {
    const blanked = text.replace(PS_NEL_BLANK_RE, " ");
    if (blanked !== text) {
      const inner = scanCommand(blanked, "PowerShell", d);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  }
  // #5331 : zone cmd.exe -- `type` colle a un antislash ; #5363 : separateur
  // colle, circonflexe.
  const cmd = scanCmdType(text, cdsCmd, ctx);
  if (cmd.hit) return { hit: cmd.hit, doubtful: false };
  if (cmd.doubtful) doubtful = true;
  // #5416 : circonflexe dans le mot d'un programme externe (zone cmd.exe).
  const caret = scanCmdCaret(text, cdsCmd, ctx);
  if (caret.hit) return { hit: caret.hit, doubtful: false };
  if (caret.doubtful) doubtful = true;
  // #5418 : zone cmd.exe -- programme externe suivi d'un separateur colle.
  const ext = scanCmdExternal(text, cdsCmd, ctx);
  if (ext.hit) return { hit: ext.hit, doubtful: false };
  if (ext.doubtful) doubtful = true;
  // #5315 : lecture .NET hors vocabulaire (`[System.IO.File]::ReadAllText(…)`).
  const dotnet = scanDotNetReads(text, cds, ctx);
  if (dotnet.hit) return { hit: dotnet.hit, doubtful: false };
  if (dotnet.doubtful) doubtful = true;
  // #5912 : l'environnement utilisateur (registre) et l'environnement du
  // processus -- `Get-ItemProperty HKCU:\Environment`, `gci Env:`, `reg query`,
  // `env` / `printenv` nus. Les noms seuls passent, une lecture nommee sans
  // nom de secret passe, une valeur de nom ressemblant a un secret est refusee.
  const envdump = scanEnvDump(text, tool, d, frames);
  if (envdump.hit) return { hit: envdump.hit, doubtful: false };
  if (envdump.doubtful) doubtful = true;
  // #5511 : famille docker/podman -- `inspect` sans format ou qui atteint
  // `Env`, `compose config` complet, `exec <c> env|printenv`. Relue telle
  // quelle dans chaque corps re-scannne (enveloppe PowerShell, `bash -c`,
  // substitution, vue des mots colles).
  const cenv = scanContainerEnv(text, tool, d);
  if (cenv.hit) return { hit: cenv.hit, doubtful: false };
  if (cenv.doubtful) doubtful = true;
  // #5315, revue 6386045218 (P2) : sous l'outil Bash, une enveloppe PowerShell
  // etait lue avec les regles Bash. Mesure du 17/12 (vrai hook, outil Bash) :
  // `powershell -NoProfile -Command "Get-Content .env,x.txt"` (famille 3 : la
  // virgule ne separe pas les operandes en Bash), `pwsh -NoProfile -c "gci |
  // gc"` (famille 4 : le `|` est dans la chaine, l'etage fournisseur n'est pas
  // vu) et `powershell -NoProfile -Command "[IO.File]::ReadAllText('.env')"`
  // (famille G : scan .NET reserve a l'outil PowerShell) passaient, refusees
  // par l'outil PowerShell. Chaque corps est relu avec l'outil PowerShell
  // (la relecture y re-rentre pour une enveloppe PowerShell imbriguee dans
  // le corps ; bornee en profondeur depuis la revue du 19/12 —
  // PS_REREAD_MAX_DEPTH —, la charge reste lineaire).
  // #5486 : sous l'outil PowerShell aussi. Un corps CITE est un argument :
  // son `|` n'est pas un separateur de premier niveau, l'etage fournisseur
  // est invisible au scan externe. Mesure du 19/12 (vrai hook, outil
  // PowerShell, fixture de synthese) : `powershell -NoProfile -Command
  // "gci <dossier> | gc"` lit chaque fichier du dossier et rendait exit 0 ;
  // idem derriere `-CommandWithArgs`. La relecture tourne desormais sous les
  // deux outils — les contre-epreuves (corps cite sans verbe de lecture)
  // restent a exit 0.
  // #5486, revue du 19/12 (P2-1) : au-dela de PS_REREAD_MAX_DEPTH le corps
  // n'est plus relu ; s'il reste des enveloppes, le doute est signale.
  if (d < PS_REREAD_MAX_DEPTH) {
    const bodies = psEnvelopeBodies(text, tool);
    for (let k = 0; k < bodies.length; k++) {
      const inner = scanCommand(bodies[k], "PowerShell", d + 1);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  } else if (psEnvelopeBodies(text, tool).length > 0) {
    doubtful = true;
  }
  // #5468 : PowerShell lit sur stdin (pipe ou heredoc) -- le texte remis a
  // stdin est scanne avec les regles PowerShell.
  if (tool === "Bash") {
    const stdinPs = scanPsStdin(text);
    if (stdinPs.hit) return { hit: stdinPs.hit, doubtful: false };
  }
  // #5573 B : sous Git Bash, corps NU d'un `bash -c <mot>` / `eval <mots>` :
  // le bash exterieur retire les echappements, le shell interieur relit le mot
  // comme une commande -- relu avec les regles Bash. Borne en profondeur comme
  // les enveloppes PowerShell ; le corps est plus court, chaque niveau descend.
  // Au-dela de la borne, un corps qui reste est signale comme doute (revue
  // ai-01 6439317288, mineur : parite avec la branche PowerShell ci-dessus).
  if (tool === "Bash" && d < PS_REREAD_MAX_DEPTH) {
    const bodies = bashBodies(text, 0);
    // #5609 (rx#5588 point 2) : chaine de plus de 8 mots devant le shell, sans
    // enveloppe — la position n'est pas tranchee, doute signale (UNPARSED).
    if (bodies.doubt) doubtful = true;
    for (let k = 0; k < bodies.length; k++) {
      const inner = scanCommand(bodies[k], "Bash", d + 1);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  } else if (tool === "Bash" && bashBodies(text, 0).length > 0) {
    doubtful = true;
  }
  // #5425 : sous Git Bash, une substitution de commande VIDE entre les deux
  // moities d'un nom ne separe pas le mot (20 formes mesurees le 20/12).
  // Seconde lecture, additive, limitee a l'outil Bash : chaque substitution
  // est traitee comme possiblement vide. Bornee en profondeur (partagee avec
  // la relecture des enveloppes) ; le texte vide est plus court, chaque
  // niveau descend d'un cran. Le contenu de chaque substitution est relu a
  // part quand il porte lui-meme une substitution (bash l'execute).
  if (tool === "Bash" && d < PS_REREAD_MAX_DEPTH) {
    const view = emptySubstitutionView(text);
    if (view.changed) {
      const empty = scanCommand(view.text, "Bash", d + 1);
      if (empty.hit) return { hit: empty.hit, doubtful: false };
      if (empty.doubtful) doubtful = true;
      const seen = new Set();
      for (let k = 0; k < view.contents.length; k++) {
        const body = view.contents[k];
        if (body.indexOf("`") === -1 && body.indexOf("$(") === -1) continue;
        if (seen.has(body)) continue;
        seen.add(body);
        const inner = scanCommand(body, "Bash", d + 1);
        if (inner.hit) return { hit: inner.hit, doubtful: false };
        if (inner.doubtful) doubtful = true;
      }
    }
  }
  // #5425, famille C : corps cite d'un `bash -c '<…>'` / `eval '<…>'` (les
  // deux outils : le corps est du bash dans les deux cas). Relu avec les
  // regles Bash -- la lecture « substitution possiblement vide » y rentre.
  if (d < PS_REREAD_MAX_DEPTH) {
    const codeBodies = bashCodeBodies(text);
    for (let k = 0; k < codeBodies.length; k++) {
      const inner = scanCommand(codeBodies[k], "Bash", d + 1);
      if (inner.hit) return { hit: inner.hit, doubtful: false };
      if (inner.doubtful) doubtful = true;
    }
  }
  // #5574 : sous PowerShell, une sous-expression VIDE entre les deux moities
  // d'un nom ne separe pas le mot (`Get-Content credential$()s.json` lit
  // `credentials.json`). Seconde lecture additive, limitee a l'outil
  // PowerShell : un corps PowerShell relu depuis Bash (enveloppe
  // `powershell -Command "…"` ou `pwsh -c '…'`) y re-rentre par
  // psEnvelopeBodies. Bornee par PS_REREAD_MAX_DEPTH (le texte vide est plus
  // court, chaque niveau descend d'un cran).
  if (tool === "PowerShell" && d < PS_REREAD_MAX_DEPTH) {
    const view = psEmptySubView(text);
    if (view.changed) {
      const empty = scanCommand(view.text, "PowerShell", d + 1);
      if (empty.hit) return { hit: empty.hit, doubtful: false };
      if (empty.doubtful) doubtful = true;
    }
  }
  return { hit: null, doubtful };
}

// La commande nomme-t-elle une cible ? Deux lectures du texte, un refus des
// que l'une nomme une cible (#5351) :
//   1. le texte brut — le CR isole y separe les jetons ET ouvre une nouvelle
//      instruction (PowerShell) : un verbe qui SUIT un CR y est vu, comme le
//      `gc` de `Write-Output ok` + CR + `gc .env` (mesure 14/12, verification
//      independante, F1 : ps5 et pwsh lisent, la garde passait) ;
//   2. le texte sans ses CR isoles — la lecture de Git Bash et de cmd.exe, qui
//      les retirent et recollent les lettres d'un verbe coupe (`ca`+CR+`t`).
function scanCommand(command, tool, depth) {
  const raw = String(command || "");
  const base = scanCommandText(raw, tool, depth);
  const text = raw.replace(LONE_CR_RE, "");
  if (text === raw || base.hit) return base;
  const alt = scanCommandText(text, tool, depth);
  if (alt.hit) return { hit: alt.hit, doubtful: false };
  return { hit: null, doubtful: base.doubtful || alt.doubtful };
}

// --- Journal -----------------------------------------------------------------

function seat() {
  return String(process.env.COMPUTERNAME || os.hostname() || "unknown");
}

// Une ligne JSON par refus (outil, type du fichier, siege) — pour la lecture
// flotte au journal. Jamais le texte de la commande, jamais le dossier, jamais
// le nom reel d'un `.env.*` (son suffixe peut porter une valeur).
function logEvent(evt) {
  try {
    try {
      if (fs.statSync(LOG_PATH).size > LOG_MAX_BYTES) fs.renameSync(LOG_PATH, LOG_PATH + ".1");
    } catch (e) {
      // journal absent : premier evenement
    }
    fs.appendFileSync(LOG_PATH, JSON.stringify(evt) + "\n");
  } catch (e) {
    // un journal muet ne doit jamais changer le verdict de la garde
  }
}

// Ce que le motif de refus et le journal peuvent dire du fichier : son TYPE.
// Le nom reel n'est pas recopie : un suffixe de `.env.*` ou un nom de
// credentials peut lui-meme porter une valeur (`.env.<JETON>`), et stderr comme
// le journal sont captures par le harnais.
function publicName(hit) {
  if (!hit) return "?";
  switch (hit.kind) {
    case "dotenv":
      return hit.name === ".env" ? ".env" : ".env.*";
    case "credentials":
      return "credentials.json";
    case "claude-json":
      return ".claude.json";
    case "claude-settings":
      return ".claude/settings.json";
    case "claudish-config":
      return ".claudish/config.json";
    case "glob":
      return "joker (" + (hit.name === ".env" || hit.name.indexOf(".env.") === 0 ? ".env*" : hit.name) + ")";
    // #5511 : la famille suffit — ni la commande, ni le gabarit ne sont recopies.
    case "docker-inspect":
      return "docker inspect (environnement d'un conteneur)";
    case "docker-compose-config":
      return "docker compose config (environnement des services)";
    case "docker-exec-env":
      return "docker exec env (environnement d'un conteneur)";
    // #5331 : la famille etait affichee par la branche par defaut (« fichier
    // de cles ») : l'agent cherchait un secret que sa commande ne nomme pas.
    case "dynamic-operand":
      if (hit.name === "verbe alimente par un pipeline") return "nourri par un pipeline de fichiers";
      return "a operande dynamique";
    // #5912 : l'environnement -- famille nommee, jamais la valeur ni le nom tape.
    case "env-registry":
      return "l'environnement utilisateur du registre (HKCU:\\Environment)";
    case "env-process":
      return "l'environnement du processus (Env:, env, printenv)";
    case "env-named":
      return "variable d'environnement au nom ressemblant a un secret";
    // #6035 : le programme et sa sous-commande, jamais le compte ni le jeton.
    case "gh-token":
      return "jeton de connexion de gh (gh auth token)";
    // #5912 : idem pour le credential git -- jamais le mot de passe.
    case "git-credential":
      return "mot de passe de credential git (git credential fill)";
    default:
      return "fichier de cles";
  }
}

// --- Motif de refus ----------------------------------------------------------

// Le motif ne recopie JAMAIS le chemin tape : ni dans la phrase, ni dans la
// commande de projection. Le type du fichier suffit a comprendre le refus ; la
// commande proposee prend un `<chemin>` a completer, ce qui vaut pour un nom de
// fichier qui porterait une valeur et pour les formes a variables non resolues.
function blockMessage(hit) {
  const hook = __filename.replace(/\\/g, "/");
  const what =
    hit.tool === "Read"
      ? "lecture de"
      : hit.kind === "dynamic-operand"
      ? "verbe d'affichage"
      : hit.kind === "gh-token"
      ? "lecture du"
      : hit.kind === "git-credential"
      ? "lecture du"
      : hit.kind === "env-named"
      ? "lecture de"
      : "verbe d'affichage sur";
  const lines = [];
  lines.push("guard-credential-read (#5047) : " + what + " " + publicName(hit) + " -- jamais l'afficher brut.");
  lines.push("Un affichage brut passe dans toutes les requetes suivantes et dans les captures du hub.");
  // #5511 : formes permises de la famille docker — des noms, un champ hors
  // Env, ou une presence ; jamais une valeur, jamais la commande tapee.
  if (String(hit.kind).indexOf("docker-") === 0) {
    lines.push("A la place :");
    if (hit.kind === "docker-inspect") {
      lines.push("  docker inspect --format '{{.State.Status}}' <conteneur>        # un champ qui ne touche pas Env");
      lines.push("  docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' <conteneur> | cut -s -d= -f1   # les NOMS seuls");
    } else if (hit.kind === "docker-compose-config") {
      lines.push("  docker compose config --services    # ou --images, --volumes, --quiet : des noms, ou rien");
    } else {
      lines.push("  docker exec <conteneur> sh -c '[ -n \"${VAR+x}\" ] && echo definie || echo absente'   # une presence, sans valeur");
    }
    return lines.join("\n") + "\n";
  }
  // #6035 : formes sures de gh — une presence, un compte ; jamais le jeton,
  // jamais le compte tape.
  if (hit.kind === "gh-token") {
    lines.push("A la place :");
    if (hit.tool === "PowerShell") {
      lines.push("  if ((gh auth token --user <compte>).Length -gt 20) { \"present\" } else { \"absent\" }   # une presence, sans le jeton");
      lines.push("  gh auth status                                                  # le compte et son etat ; gh y masque le jeton");
      lines.push("Le ranger (`$t = gh auth token --user <compte>`), le passer a un programme (`$env:GH_TOKEN = gh auth token --user <compte>; gh api …`) ou le jeter (`| Out-Null`) n'est pas refuse.");
      return lines.join("\n") + "\n";
    }
    lines.push("  gh auth token --user <compte> | wc -c      # une presence et une longueur, sans le jeton");
    lines.push("  gh auth status                             # le compte et son etat ; gh y masque le jeton");
    lines.push("Le ranger (`X=$(gh auth token …)`), le passer a un programme, le compter (`| wc -c`), le reduire a une empreinte (`| sha256sum`) ou le jeter (`> /dev/null`) n'est pas refuse.");
    lines.push("Il reste refuse quand la valeur sort de la variable : vers l'ecran (`X=$(gh auth token 1>&2)`), vers un fichier (`X=$(gh auth token | tee fic)`), ou par un tuyau qui la laisse passer (`gh auth token | tee /dev/tty`).");
    return lines.join("\n") + "\n";
  }
  // #5912 : formes sures d'un credential git -- une presence, un compte, une
  // longueur ; jamais le mot de passe.
  if (hit.kind === "git-credential") {
    lines.push("A la place :");
    lines.push("  git credential fill | grep -c '^password='                    # une presence, sans le mot de passe");
    lines.push("  git credential fill | sed -E 's/^(password=).+/\\1****/'         # le mot de passe masque");
    lines.push("Le jeter (`> /dev/null`), le ranger (`X=$(git credential fill)`), le compter (`| wc -c`) ou le reduire a une empreinte (`| sha256sum`) n'est pas refuse.");
    lines.push("Il reste refuse quand la valeur sort brute : vers l'ecran, ou vers un fichier que rien ne masque.");
    return lines.join("\n") + "\n";
  }
  // #5912 : formes permises de l'environnement -- les noms seuls, ou une
  // variable au nom sans secret ; jamais une valeur, jamais le nom tape.
  if (hit.kind === "env-registry" || hit.kind === "env-process" || hit.kind === "env-named") {
    lines.push("A la place :");
    if (hit.kind === "env-process") {
      lines.push("  Get-ChildItem Env: -Name                 # PowerShell : les NOMS seuls, aucune valeur");
      lines.push("  env | cut -s -d= -f1                     # bash : les NOMS seuls");
      lines.push("  printenv <NOM>   /   $env:<NOM>          # une seule variable, nom sans secret");
    } else if (hit.kind === "env-named") {
      lines.push("Sa presence ou sa longueur suffisent, sans la valeur :");
      lines.push("  echo \"${<NOM>:+definie}\" \"${#<NOM>}\"      # bash ; ${<NOM>:-absente} AFFICHE la valeur quand elle existe");
      lines.push("  Test-Path Env:<NOM>  ;  \"$($env:<NOM>.Length)\"     # PowerShell");
      lines.push("  Get-ChildItem Env:<PREFIXE>* | ForEach-Object { \"$($_.Name) len=$($_.Value.Length)\" }   # tout un prefixe");
      lines.push("  (Get-ItemProperty HKCU:\\Environment).PSObject.Properties.Name   # registre : les NOMS seuls");
      lines.push("Comparer deux valeurs : printf %s \"$<NOM>\" | sha256sum. La passer a un programme n'est pas refuse.");
    } else {
      lines.push("  (Get-ItemProperty HKCU:\\Environment).PSObject.Properties.Name   # les NOMS seuls, aucune valeur");
      lines.push("  Get-ItemProperty HKCU:\\Environment -Name <NOM>           # une seule variable, nom sans secret");
      lines.push("  idem sur HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment pour la machine");
    }
    return lines.join("\n") + "\n";
  }
  lines.push("A la place, la projection qui n'imprime que les NOMS de cles, aucune valeur :");
  lines.push('  node "' + hook + '" --project "<chemin du fichier>"');
  if (hit.kind === "dotenv") {
    lines.push('Presence d\'une variable sans afficher sa valeur : [ -n "${VAR+x}" ] && echo definie || echo absente');
  }
  return lines.join("\n") + "\n";
}

// --- Projection --------------------------------------------------------------
// Contrat de sortie : des NOMS seulement — cles d'un objet JSON (tableaux =
// compte), variables d'un fichier CLE=... . Aucune valeur scalaire ne sort, quel
// que soit le contenu :
//   - un JSON qui ne se parse pas n'est PAS relu par expression reguliere (une
//     regex sur du texte brut peut capturer un fragment de valeur) : exit 1 ;
//   - une cle n'est imprimee que si elle a la forme d'un identifiant ; un nom
//     libre (phrase, jeton, chemin, secret colle dans une cle) est compte comme
//     non imprimable, jamais affiche ;
//   - dernier filet : toute ligne qui porterait une forme de jeton est retiree.

const PROJECTION_LINES = 400;
const DEFAULT_MAX_BYTES = 16 * 1024 * 1024;
const MAX_DEPTH = 12;
const NAME_RE = /^[A-Za-z_][A-Za-z0-9_.@/-]{0,63}$/;
// Une forme de jeton est testee sur le NOM ENTIER : un bloc de 32+ caracteres
// sans separateur. Sans ce test, un jeton (`sk-MA-VALEUR-123`) passait comme nom.
// Les deux familles sont tenues a part (#6115) : l'exemption « nom en mots »
// (#5047) ne vaut que pour le BLOC GENERIQUE. Empilee sur les deux, elle
// annulait aussi les formes prefixees -- une cle AWS collee dans un nom
// (`MY_AKIA...`) redevenait affichable.
// Une forme PREFIXEE est CHERCHEE PARTOUT dans le nom, sans ancre de fin : un
// mot devant, derriere ou les deux (`MY_...`, `..._BACKUP`, `PROD_..._1`,
// `..._KEY`) ne la change pas en nom. Ancoree par `$`, la recherche la laissait
// refaire des qu'un mot suivait la forme (revue ai-01 du 02/01, rx#6117).
const SECRET_SHAPE_ANCHORED_RE =
  /sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|xox[baprs]-[A-Za-z0-9-]{8,}|eyJ[A-Za-z0-9_-]{10,}|AKIA[0-9A-Z]{12,}/;
const SECRET_SHAPE_GENERIC_RE = new RegExp(
  "^([A-Fa-f0-9]{24,}|[A-Za-z0-9+/_-]{24,})$"
);
const VAR_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
// Un nom de variable long est fait de mots en majuscules separes par `_`
// (`EMBEDDING_API_BASE_URL_FALLBACK`) : le bloc de 24+ caracteres ci-dessus le
// prenait pour un jeton. Chaque mot reste borne, et une seule minuscule suffit a
// le laisser masque.
const WORDS_NAME_RE = /^[A-Z]{1,20}[0-9]{0,4}[A-Z]{0,10}(?:_(?:[A-Z]{1,20}[0-9]{0,4}[A-Z]{0,10}|[0-9]{1,4}[A-Z]{0,10}))+$/;

function tokenShaped(name) {
  // Une forme prefixee masque toujours, ou qu'elle soit dans le nom ;
  // l'exemption « nom en mots » ne concerne que le bloc generique de 24+
  // caracteres, testee sur le nom entier (#6115).
  if (SECRET_SHAPE_ANCHORED_RE.test(name)) return true;
  return SECRET_SHAPE_GENERIC_RE.test(name) && !WORDS_NAME_RE.test(name);
}

function printableName(name) {
  return NAME_RE.test(name) && !tokenShaped(name);
}

function expandHome(p) {
  const s = String(p);
  if (s === "~") return os.homedir();
  if (s.indexOf("~/") === 0 || s.indexOf("~\\") === 0) return path.join(os.homedir(), s.slice(2));
  return s;
}

// Noms d'un objet JSON : parcours en largeur, profondeur bornee. Les cles
// contenus dans des tableaux ne sont pas descendues (un tableau rend un compte) ;
// un objet racine `projects` rend un compte (ses cles sont des chemins).
function jsonNames(root) {
  const out = [];
  const stats = { elided: 0, unread: false };
  if (root === null || typeof root !== "object" || Array.isArray(root)) return { out, stats };
  const queue = [[[], root]];
  while (queue.length) {
    const pair = queue.shift();
    const prefix = pair[0];
    const node = pair[1];
    for (const key of Object.keys(node)) {
      if (out.length + stats.elided >= PROJECTION_LINES) {
        stats.unread = true;
        break;
      }
      const child = node[key];
      const namePath = prefix.concat([key]);
      const scalar = child === null || typeof child !== "object";
      const isArray = Array.isArray(child);
      const isProjects = key === "projects" && prefix.length === 0 && !isArray;
      if (scalar || isArray || isProjects) {
        if (namePath.every(printableName)) {
          out.push(namePath.join(".") + (isArray || isProjects ? "[] (" + Object.keys(child).length + " item(s))" : ""));
        } else {
          stats.elided += 1;
        }
      } else if (namePath.length <= MAX_DEPTH) {
        queue.push([namePath, child]);
      } else {
        stats.elided += 1;
      }
    }
    if (stats.unread) break;
  }
  return { out, stats };
}

// Noms des variables d'un fichier CLE=... : identifiants seulement, hors des
// blocs multi-lignes (un certificat ou un JSON cite peut contenir `mot=`).
function dotenvNames(text) {
  const out = [];
  let elided = 0;
  let block = null;
  for (const line of text.split(/\r?\n/)) {
    if (block) {
      let quotes = 0;
      for (let i = 0; i < line.length; i++) if (line[i] === block && line[i - 1] !== "\\") quotes += 1;
      if (quotes % 2 === 1) block = null;
      continue;
    }
    const m = /^\s*(?:export\s+)?([^\s=]+)\s*=(.*)$/.exec(line);
    if (!m) continue;
    if (VAR_NAME_RE.test(m[1])) out.push(m[1]);
    else elided += 1;
    for (const q of ['"', "'"]) {
      let quotes = 0;
      for (let i = 0; i < m[2].length; i++) if (m[2][i] === q && m[2][i - 1] !== "\\" && m[2][i - 1] !== "`") quotes += 1;
      if (quotes % 2 === 1) block = q;
    }
  }
  return { out, elided };
}

function runProjection(file) {
  const fail = (why) => {
    process.stderr.write("guard-credential-read --project : " + why + " — aucune projection. Ne pas afficher le fichier brut.\n");
    return 1;
  };
  const maxBytes = parseInt(process.env.CREDENTIAL_READ_PROJECT_MAX_BYTES || "", 10) || DEFAULT_MAX_BYTES;
  let text;
  try {
    const target = expandHome(file);
    const st = fs.statSync(target);
    if (!st.isFile()) return fail("ce n'est pas un fichier");
    if (st.size > maxBytes) return fail("fichier trop grand (" + st.size + " octets)");
    text = fs.readFileSync(target, "utf8");
  } catch (e) {
    return fail("lecture impossible (" + (e.code || "erreur") + ")");
  }
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  if (text.indexOf("\0") !== -1) return fail("fichier binaire");

  let names;
  let elided;
  let unread = false;
  const head = text.trim()[0];
  if (head === "{" || head === "[") {
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch (e) {
      return fail("JSON non parsable");
    }
    const res = jsonNames(parsed);
    names = res.out;
    elided = res.stats.elided;
    unread = res.stats.unread;
  } else {
    const res = dotenvNames(text);
    names = res.out;
    elided = res.elided;
  }
  // Dernier filet : une ligne qui porterait une forme de jeton ne sort pas.
  const safe = [];
  let dropped = 0;
  for (const name of names.slice(0, PROJECTION_LINES)) {
    if (tokenShaped(name)) dropped += 1;
    else safe.push(name);
  }
  process.stdout.write(safe.join("\n") + (safe.length ? "\n" : "") + "# " + safe.length + " nom(s), " + (elided + dropped) + " non imprimable(s), aucune valeur affichee\n");
  if (unread) process.stdout.write("# borne de " + PROJECTION_LINES + " lignes atteinte : reste non parcouru\n");
  return 0;
}

// --- Hook --------------------------------------------------------------------

function runHook(d) {
  const payload = JSON.parse(d) || {};
  const tool = String(payload.tool_name || "");
  const input = payload.tool_input;
  if (!input || typeof input !== "object") return 0;
  const base = { ts: new Date().toISOString(), seat: seat() };
  if (tool === "Read") {
    const hit = classifyPath(input.file_path);
    if (!hit) return 0;
    hit.tool = "Read";
    logEvent(Object.assign({}, base, { event: "DENY", tool, file: publicName(hit) }));
    process.stderr.write(blockMessage(hit));
    return 2;
  }
  if (tool === "Bash" || tool === "PowerShell") {
    const scan = scanCommand(input.command, tool);
    if (scan.hit) {
      scan.hit.tool = tool;
      logEvent(Object.assign({}, base, { event: "DENY", tool, file: publicName(scan.hit) }));
      process.stderr.write(blockMessage(scan.hit));
      return 2;
    }
    if (scan.doubtful) logEvent(Object.assign({}, base, { event: "UNPARSED", tool }));
  }
  return 0;
}

// Les helpers de la passe sur le texte joint sont exportes pour la suite de
// tests (boite blanche, revue ai-01 11/12) : la decision de soudure
// (`isGlue`) ne change AUCUN verdict de la suite noire — une implementation
// qui la renvoie toujours vraie y passe aussi — elle ne peut donc etre
// epinglee que par un appel direct a la fonction. Le hook ne lit stdin QUE
// lorsqu'il est le point d'entree : la garde le declenche comme script
// (`node <chemin du hook>`), ce comportement est inchange.
module.exports = { joinContinuations, isGlue, scanCommand, scanJoinedVerbs, cwdBefore, cdEvents, globMatch, emptySubstitutionView, scanBacktickVerbs, stripEscapeBackticks, quotedWordView, lexicalContext, classifyPath, classifyGlob, isDoubtful, relativeTail, wildcardStart, scanContainerEnv, dockerTemplateVerdict };

if (require.main === module) {
  const argv = process.argv.slice(2);
  if (argv.length) {
    if (argv[0] === "--project" && argv.length === 2 && argv[1]) process.exit(runProjection(argv[1]));
    process.stderr.write("usage : node guard-credential-read.js --project <fichier>\n");
    process.exit(1);
  }
  if (process.env.CREDENTIAL_READ_GUARD === "0") process.exit(0);
  let data = "";
  process.stdin.on("data", (c) => (data += c));
  process.stdin.on("end", () => {
    try {
      process.exit(runHook(data));
    } catch (e) {
      // FAIL-OPEN : payload illisible = laisser passer.
      process.exit(0);
    }
  });
}
