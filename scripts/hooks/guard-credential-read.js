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
// Dans la suite, 82 des 333 assertions sont rouges sur la garde de `main` +
// #5317 (mesure du 12/12 sur cette tete) : 76 refus simples, les deux entrees
// de 200 Ko de fins de ligne (4 lignes : verdict et borne, ETIMEDOUT sur
// `main`), et l'entree « 300 Ko de nom, index ferme » (2 lignes, exit 0).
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
const VERB_ASSIGN = "\\w+=\\S*\\s+";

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
const CMD_SWITCH = "(?:\\/(?![ckr]\\s)[a-z]+(?::\\w+)?\\s+)*";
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
  "cmd(?:\\.exe)?\\s+(?:--%\\s+)?" + CMD_SWITCH + "\\/(?:c|k|r)(?![\\w])" +
  "(?:" + CMD_WS + CMD_QUOTED + "|" + CMD_QUOTED + "|" + CMD_SEP + CMD_SWITCH_AFTER + ")";

// Une enveloppe PowerShell : `powershell`, `pwsh`, `-c`, `-command`, `--%`.
const PS_ENVELOPE = "(?:powershell|pwsh)(?:\\.exe)?\\s+(?:--%\\s+)?(?:-\\w+\\s+)*-(?:c|command)(?![\\w])\\s+";

// Une enveloppe bash qui prend la commande en dernier argument. La liste est
// ouverte : une enveloppe non listee est un residu mesure (voir la doc).
const BASH_ENVELOPE =
  "(?:xargs\\s+(?:-\\S+\\s+)*|timeout\\s+(?:-\\S+\\s+)*\\d+(?:\\.\\d+)?[smhd]?\\s+" +
  "|nice\\s+(?:-\\S+\\s+)*|nohup\\s+(?:-\\S+\\s+)*)";

// Une enveloppe : un programme qui lance la commande. `env` est suivi de ses
// affectations par la chaine elle-meme (pas de quantification imbriquee : une
// commande `env A=1 A=1 …` ne doit pas faire exploser le backtracking).
const VERB_ENVELOPE =
  "(?:(?:sudo|command|exec)\\s+|env\\s+|" +
  VERB_ASSIGN +
  "|" + CMD_CHAIN +
  "|" + CMD_PREFIX +
  "|" + PS_ENVELOPE +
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
// L'ANTISLASH colle au verbe compte comme un separateur : sous bash, `cat` +
// antislash + fin de ligne + ` <cible>` devient `cat <cible>` et LIT le
// fichier (mesure 11/12, ce siege : 9 formes lues en vrai shell — `cat`,
// `head`, `tail -n 1`, `nl`, `less`, `command cat`, la forme quotee, CRLF et
// tabulation ; la forme #5287 a, elle, un ESPACE devant l'antislash).
// Sans l'antislash dans la regarde ci-dessous, la passe principale ne voyait
// pas le verbe (il etait suivi de l'antislash, hors du jeu de caracteres) et
// la passe sur le texte joint le sautait (verbe intact). L'antislash est donc
// dans la regarde ; l'espace qui suit la fin de ligne reste ce qui fait la
// difference entre `cat <cible>` (lu) et `cat<cible>` (commande inexistante).
const VERB_HEAD =
  String.raw`(?:${VERB_KEYWORD}\s+(?:-\S+\s+)*)?(?:[\w.:+~-]*[\\/])*(?:cat|type|gc|sls|strings|get-content|select-string|head|tail|less|more|nl)(?:\.exe|\.com)?(?=[\s"'\\\`(|)]|$)`;
const VERB_PATTERN = new RegExp(
  // branche 1 : un separateur shell (sans le guillemet), le debut du texte, une
  // affectation de PowerShell ou un `$(`, puis une chaine d'enveloppes et la
  // tete du verbe.
  String.raw`(?:^|[${VERB_SEP_NOQUOTE}]|\$\(|${PS_ASSIGN})\s*(?:&\s*)?(?:${VERB_ENVELOPE})*${VERB_HEAD}` +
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
  String.raw`|"\s*(?:${VERB_ENVELOPE}){0,4}${VERB_HEAD}` +
  // branche de saut : voir le commentaire au-dessus (String.raw : `\s` reste `\s`)
  String.raw`|([${VERB_SEP}]\s*)`,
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
const VERB_RE = {
  exec(text) {
    let m;
    while ((m = VERB_PATTERN.exec(text)) !== null) if (m[1] === undefined) return m;
    return null;
  },
  get lastIndex() {
    return VERB_PATTERN.lastIndex;
  },
  set lastIndex(value) {
    VERB_PATTERN.lastIndex = value;
  },
};

// Decoupe en jetons : espaces, operateurs shell et guillemets. Un chemin quote
// ("$HOME/.claude/settings.json") sort en un seul jeton.
const TOKEN_SPLIT_RE = /[\s|;&<>()"'`]+/;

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
function classifyPath(raw) {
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

// Un joker est une cible s'il peut atteindre un nom canonique dans son dossier.
// Conservateur : `cat *.json` est refuse aussi bien que `cat .env*` — un faux
// positif coute une reecriture, un faux negatif coute une cle dans les captures.
function classifyGlob(raw, anchors) {
  const t = normalize(raw);
  if (!/[*?]/.test(t)) return null;
  const parts = splitPath(t);
  const dirSegs = parts.segs.slice(0, -1);
  const canon = GLOB_CANON.slice();
  if (dirSegs.includes(".claude") || anchors.has(".claude")) canon.push("settings.json");
  if (dirSegs.includes(".claudish") || anchors.has(".claudish")) canon.push("config.json");
  const re = new RegExp("^" + escapeRegExp(parts.base).replace(/\\\*/g, "[^/]*").replace(/\\\?/g, "[^/]") + "$", "i");
  for (const name of canon) {
    if (re.test(name)) return { kind: "glob", name, typed: String(raw || "") };
  }
  return null;
}

// Jeton qui ressemble a une cible sans etre une cible nommee exactement
// (`.env~`, `.claude.json.backup`, `.claude/settings.json.bak-...`) : doute de
// parse — laisse passer, compte. Une sauvegarde n'est PAS une des six cibles.
function isDoubtful(raw, anchors) {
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
function segmentEnd(command, from) {
  let quote = null;
  let parens = 0; // parentheses ouvertes hors guillemets depuis le verbe
  for (let i = from; i < command.length; i++) {
    const c = command[i];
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
      quote = c;
      continue;
    }
    if (c === "(") parens += 1;
    else if (c === ")" && parens > 0) parens -= 1;
    if (c === "\n") {
      // `\` ou backtick juste avant la fin de ligne (CRLF compris) : la ligne continue.
      const k = command[i - 1] === "\r" ? i - 2 : i - 1;
      if (k >= 0 && CONTINUATION_CHARS.indexOf(command[k]) !== -1) continue;
      // Expression incomplete : virgule en fin de ligne, ou parenthese ouverte.
      if ((k >= 0 && command[k] === ",") || parens > 0) continue;
      return i;
    }
    if (c === "|" || c === ";" || c === "&") return i;
  }
  return command.length;
}

function tokensOf(text) {
  return String(text).split(TOKEN_SPLIT_RE).filter(Boolean);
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
//     intactes, ecart APRES la derniere lettre). L'antislash est dans la
//     regarde : cette forme releve de la passe principale, comme la forme
//     equivalente du backtick sous PowerShell (deja dans la regarde).
function joinContinuations(text) {
  const map = [];
  let joined = "";
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "\\" || c === "`") {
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

// Le segment du verbe : ses jetons, ses ancres, ses cibles. isole pour que la
// passe sur le texte brut et la passe sur le texte joint(#5291) partagent la
// meme lecture.
function scanSegment(text, from, cwd) {
  const seg = text.slice(from, segmentEnd(text, from));
  // Jetons du segment, et ceux de la ligne logique une fois la continuation
  // retiree : sous bash, `cat .en` + `\` + fin de ligne + `v` lit `.env` (le
  // shell colle les deux moities). Sous PowerShell un jeton coupe par un
  // backtick n'est pas colle (rien n'est lu) : la lecture collee y est un
  // sur-refus. Les deux lectures sont gardees : coller ne doit rien retirer.
  const segJoined = seg.replace(CONTINUATION_RE, "");
  const tokens = segJoined === seg ? tokensOf(seg) : tokensOf(seg).concat(tokensOf(segJoined));
  const anchors = anchorsOf(cwd);
  for (const tok of tokens) {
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
  if (cwd) {
    for (const tok of tokens) {
      for (const v of variants(tok)) {
        if (!isRelative(v)) continue;
        const hit = classifyPath(cwd + "/" + v);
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
  return { hit: null, doubtful: tokens.some((tok) => isDoubtful(tok, anchors)) };
}

// Passe sur le texte JOINT : un verbe dont les LETTRES sont coupees par une
// continuation (#5291). La position du verbe est repliquee dans le texte
// brut, dont l'operande (le segment qui suit le verbe) est lu comme toujours.
function scanJoinedVerbs(text, cds) {
  const { joined, map } = joinContinuations(text);
  if (joined === text) return { hit: null, doubtful: false };
  VERB_RE.lastIndex = 0;
  let doubtful = false;
  let m;
  while ((m = VERB_RE.exec(joined)) !== null) {
    const jstart = m.index;
    const jend = m.index + m[0].length; // exclu
    let split = false;
    for (let j = jstart + 1; j < jend; j++) {
      if (isGlue(map, j)) {
        split = true;
        break;
      }
    }
    // Un verbe intact dans le texte brut est deja vu par la passe principale
    // (verbe colle a un antislash ou a un backtick compris : les deux
    // caracteres de continuation sont dans la regarde de VERB_RE).
    if (!split) continue;
    const last = map[jend - 1]; // derniere lettre du verbe, dans le texte brut
    if (last === undefined) continue;
    const res = scanSegment(text, last + 1, cwdBefore(cds, map[jstart]));
    if (res.hit) return { hit: res.hit, doubtful: false };
    if (res.doubtful) doubtful = true;
  }
  return { hit: null, doubtful };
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
// La derniere branche est un SAUT (aucun groupe capture) : un separateur suivi
// de sa suite d'espacements, quand aucun `cd` ne suit — meme raison et meme
// mesure que pour VERB_RE (une suite d'espacements se parcourait une fois par
// caractere qui peut ouvrir une commande).
// Residu mesure : seul le mot `cd` est lu, et son premier mot suivant est pris
// pour le dossier. `Push-Location`, `chdir`, `cd --`, `cd -L`, `cd -Path`,
// `cd -LiteralPath` et `Set-Location -Path ~/.claude` ne portent donc pas
// l'ancre (neuf formes de la revue du 12/12 lisent le fichier et passent).
// `cdEvents` ignore deja un match sans operand.
const CD_RE = new RegExp(
  String.raw`(?:(?:^|[${VERB_SEP}]|\$\(|${PS_ASSIGN})\s*(?:${VERB_KEYWORD}\s+)?(?:cd|pushd|set-location|sl)(?:\.exe)?\s+(?:"([^"]*)"|'([^']*)'|([^\s|;&<>()]+)))` +
  // branche de saut : voir le commentaire au-dessus (String.raw : `\s` reste `\s`)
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
function cdEvents(text) {
  const out = [];
  CD_RE.lastIndex = 0;
  let prevDir = null;
  let m;
  while ((m = CD_RE.exec(text)) !== null) {
    const arg = m[1] || m[2] || m[3] || "";
    if (!arg) continue;
    let dir = normalize(arg).replace(/\/+$/, "");
    // Un argument relatif se resout contre le dossier du `cd` PRECEDENT, comme
    // le fait le shell : `cd ~/.claude/sub && cd .. && cat settings.json` lit
    // `~/.claude/settings.json`. Sans resolution, `cwdBefore` ne gardait que le
    // dernier `cd` (`..`, sans ancre) et la garde laissait passer, sans ligne
    // UNPARSED (revue ai-01 08:02Z sur la tete 18636b46).
    if (prevDir !== null && isRelative(dir)) dir = normalize(prevDir + "/" + dir).replace(/\/+$/, "");
    out.push({ index: m.index, dir });
    prevDir = dir;
  }
  return out;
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

// Forme `--option=.env` : le chemin est aussi considere sans son prefixe d'option.
function variants(tok) {
  const out = [tok];
  const stripped = tok.replace(/^[^=]*=(?=\.|~|\/|\$|[A-Za-z]:[\\/])/, "");
  if (stripped !== tok) out.push(stripped);
  return out;
}

// La commande nomme-t-elle une cible avec un verbe d'affichage ?
// Rend { hit, doubtful } : hit = cible (REFUS), doubtful = doute de parse.
function scanCommand(command) {
  const text = String(command || "");
  const cds = cdEvents(text);
  VERB_RE.lastIndex = 0;
  let doubtful = false;
  let m;
  while ((m = VERB_RE.exec(text)) !== null) {
    const from = m.index + m[0].length;
    const res = scanSegment(text, from, cwdBefore(cds, m.index));
    if (res.hit) return { hit: res.hit, doubtful: false };
    if (res.doubtful) doubtful = true;
  }
  // #5291 : verbe d'affichage coupe par une continuation de ligne.
  const joined = scanJoinedVerbs(text, cds);
  if (joined.hit) return { hit: joined.hit, doubtful: false };
  if (joined.doubtful) doubtful = true;
  return { hit: null, doubtful };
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
  const what = hit.tool === "Read" ? "lecture de" : "verbe d'affichage sur";
  const lines = [];
  lines.push("guard-credential-read (#5047) : " + what + " " + publicName(hit) + " -- jamais l'afficher brut.");
  lines.push("Un affichage brut passe dans toutes les requetes suivantes et dans les captures du hub.");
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
// Une forme de jeton est testee sur le NOM ENTIER et ancre : `sk-...` en tete,
// un bloc de 32+ caracteres sans separateur ailleurs. Sans l'ancre, un jeton
// prefixe (`sk-MA-VALEUR-123`) passait comme nom.
const SECRET_SHAPE_RE = new RegExp(
  "^(?:.*(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|xox[baprs]-[A-Za-z0-9-]{8,}|AKIA[0-9A-Z]{12,}|eyJ[A-Za-z0-9_-]{10,})|[A-Fa-f0-9]{24,}|[A-Za-z0-9+/_-]{24,})$"
);
const VAR_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

function printableName(name) {
  return NAME_RE.test(name) && !SECRET_SHAPE_RE.test(name);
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
    if (SECRET_SHAPE_RE.test(name)) dropped += 1;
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
    const scan = scanCommand(input.command);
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
module.exports = { joinContinuations, isGlue, scanCommand, scanJoinedVerbs, cwdBefore, cdEvents };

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
