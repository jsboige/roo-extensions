#!/usr/bin/env node
// Tests du hook guard-credential-read (#5047) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-credential-read.test.js    # exit 0 = tout vert
//
// Chaque cas pipe un payload PreToolUse reel (spawnSync du VRAI hook) et verifie
// le code de sortie. La contre-epreuve est structurante : chaque forme
// d'affichage brut mesuree doit rougir (exit 2), chaque forme benigne proche
// doit passer (exit 0) — sinon la garde deny-wide devient deny-total.
//
// TOUTES les fixtures sont synthetiques : fichiers crees dans un dossier
// temporaire, valeurs SENTINEL-* inventees. Aucun vrai fichier de cles n'est lu.
// La contre-epreuve decisive : aucune sortie de --project ne contient une valeur
// SENTINEL, quelle que soit la place de cette valeur dans le fichier (scalaire,
// cle JSON, guillemets non fermes, bloc multi-lignes, octet NUL, JSON casse).

const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const HOOK = fs.existsSync(path.join(__dirname, "..", "guard-credential-read.js"))
  ? path.join(__dirname, "..", "guard-credential-read.js")
  : path.join(__dirname, "hook", "guard-credential-read.js");
const BS = String.fromCharCode(92); // antislash, sans l'aval du quoting bash
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "credguard-"));
const LOG = path.join(TMP, "guard.jsonl");

let failures = 0;
let assertions = 0;

function check(name, cond, detail) {
  assertions += 1;
  if (cond) {
    console.log("  ok   " + name);
  } else {
    failures += 1;
    console.log("  FAIL " + name + (detail ? " -- " + detail : ""));
  }
}

function call(toolName, toolInput, rawPayload, env) {
  const payload =
    rawPayload !== undefined
      ? rawPayload
      : JSON.stringify({ session_id: "s", tool_name: toolName, tool_input: toolInput });
  const r = spawnSync(process.execPath, [HOOK], {
    input: payload,
    encoding: "utf8",
    env: { ...process.env, CREDENTIAL_READ_LOG: LOG, ...(env || {}) },
  });
  return { code: r.status, stderr: r.stderr || "", stdout: r.stdout || "" };
}

function deny(name, tool, input) {
  const r = call(tool, input);
  check("refuse: " + name, r.code === 2 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout);
  return r;
}

function pass(name, tool, input) {
  const r = call(tool, input);
  check("passe: " + name, r.code === 0 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout + " stderr=" + r.stderr);
  return r;
}

// --- Read : les six cibles, quel que soit le prefixe ---

const READ_DENY = [
  ["settings du siege", "~/.claude/settings.json"],
  ["settings en chemin Windows", "C:" + BS + "Users" + BS + "x" + BS + ".claude" + BS + "settings.json"],
  ["claude.json du siege", "~/.claude.json"],
  ["config claudish", "~/.claudish/config.json"],
  ["env local", ".env"],
  ["env suffixe", ".env.production"],
  ["credentials", "D:" + BS + "work" + BS + "credentials.json"],
  ["casse differente", "~/.claude/SETTINGS.JSON"],
];
for (const [name, file] of READ_DENY) {
  const r = deny("Read " + name, "Read", { file_path: file });
  check("  ... motif avec la commande de projection", /--project/.test(r.stderr), JSON.stringify(r.stderr));
}

const READ_PASS = [
  ["le canon de deploiement n'est PAS une cible", ".claude/configs/settings.template.json"],
  ["un config.json hors .claudish", "package.json"],
  ["un settings.json hors .claude", ".vscode/settings.json"],
  ["une sauvegarde settings n'est pas une cible nommee", "~/.claude/settings.json.bak-20261019"],
  ["un .env~ n'est pas une cible nommee", ".env~"],
  ["un nom qui ressemble a .env sans l'etre", ".environment"],
  ["joker = hors Read", "~/.claude/settings*.json"],
];
for (const [name, file] of READ_PASS) {
  pass("Read " + name, "Read", { file_path: file });
}

// --- Revue ai-01 03/12 (tete b3a09fe0) : segments `.` / `..` dans le chemin ---
// Le chemin se resout sur le fichier protege ; sans repli, la garde laissait
// passer (classifyPath comparait le parent au litteral). Un temoin par forme.

const DOT_DENY = [
  ["segment . interne", "~/.claude/./settings.json"],
  ["double slash et .", "~/.claude/.//settings.json"],
  ["remontee sub/..", "~/.claude/sub/../settings.json"],
  ["Windows avec .", "C:" + BS + "Users" + BS + "ME" + BS + ".claude" + BS + "." + BS + "settings.json"],
  ["claudish avec .", "~/.claudish/./config.json"],
];
for (const [name, file] of DOT_DENY) {
  deny("Read " + name, "Read", { file_path: file });
}
deny("cat avec segment .", "Bash", { command: "cat ~/.claude/./settings.json" });
deny("cat avec remontee x/../", "Bash", { command: "cat ~/.claude/x/../settings.json" });
// Contre-epreuves : le repli ne doit pas rendre la garde deny-total.
// `x/./settings.json` se replie sur `x/settings.json` — un AUTRE fichier que la
// cible `<...>/.claude/settings.json` : la revue le citait comme refus attendu,
// il reste un pass assume (refuser tout `settings.json` sous `.claude` serait
// du deny-wide, pas du deny-target).
pass("Read dossier x/./ (autre fichier)", "Read", { file_path: "~/.claude/x/./settings.json" });
pass("Read ./.env-tilde non cible", "Read", { file_path: "./.environment" });
pass("ls sur un chemin avec segments", "Bash", { command: "ls -l .claude/./settings.json" });

// --- Revue ai-01 03/12 : `cd <dossier> && cat <nom nu>` ---
// Le `&&` ouvrait un segment neuf : l'ancre du `cd` etait perdue, le refus
// n'eait pas lieu et le cas n'etait meme pas compte UNPARSED.

deny("cd ~/.claude && cat nom nu", "Bash", { command: "cd ~/.claude && cat settings.json" });
deny("cd .claudish && cat config.json", "Bash", { command: "cd .claudish && cat config.json" });
deny("cd Windows puis gc nom nu", "PowerShell", { command: "cd $env:USERPROFILE\\.claude; gc settings.json" });
deny("Set-Location puis Get-Content", "PowerShell", { command: "Set-Location ~/.claudish; Get-Content config.json" });
deny("pushd puis head", "Bash", { command: "pushd ~/.claude > /dev/null && head -5 settings.json" });
// Contre-epreuves : un cd qui ne mene pas a un dossier ancre ne porte rien.
pass("cd /tmp puis nom nu", "Bash", { command: "cd /tmp && cat settings.json" });
pass("cd hors dossier apres remontee", "Bash", { command: "cd ~/.claude/.. && cat settings.json" });
pass("cd ancre sans verbe d'affichage", "Bash", { command: "cd ~/.claude && ls" });

// --- Revue Hermes 03/12 22:49Z : trois formes voisines de la tete `b5439973` ---
// L'operande relatif n'etait pas resolu contre le dossier du `cd` (exit 0), et
// une ancre portee par un `cd` depasse refusait a tort.

deny("cd ancre puis operande ./", "Bash", { command: "cd ~/.claude && cat ./settings.json" });
deny("cd ancre puis operande ../", "Bash", { command: "cd ~/.claude/sub && cat ../settings.json" });
// Contre-epreuves : un cd posterieur hors ancre retire l'ancre (faux positif
// signale par la revue, pas une fuite) ; un cd posterieur ancre la pose.
pass("cd ancre puis cd hors ancre", "Bash", { command: "cd ~/.claude && cd /tmp && cat settings.json" });
deny("cd hors ancre puis cd ancre", "Bash", { command: "cd /tmp && cd ~/.claude && cat settings.json" });
pass("operande ./ sous un cd non ancre", "Bash", { command: "cd /tmp && cat ./settings.json" });

// --- Revue ai-01 04/12 08:02Z (tete 18636b46) : `cd` relatif enchaine ---
// `cdEvents` stockait l'argument relatif tel quel et `cwdBefore` ne gardait que
// le DERNIER `cd` : `cd ~/.claude/sub && cd ..` laissait `..` comme dossier,
// sans ancre, et la commande passait — sans ligne UNPARSED. Le shell resout
// l'argument relatif contre le dossier courant : `..` depuis `~/.claude/sub`
// rend `~/.claude`, le dossier de la cible.

deny("cd ancre/sous-dossier puis remontee ..", "Bash", { command: "cd ~/.claude/sub && cd .. && cat settings.json" });
deny("cd ancre puis descente puis remontee", "Bash", { command: "cd ~/.claude && cd sub && cd .. && cat settings.json" });
deny("remontee avec slash final ../", "Bash", { command: "cd ~/.claude/sub && cd ../ && cat settings.json" });
deny("remontee depuis un cd quote", "Bash", { command: 'cd "~/.claude/sub" && cd .. && cat settings.json' });
// Contre-epreuve : la resolution ne doit pas rendre la garde deny-total — une
// remontee qui SORT de `.claude` ne pose aucune ancre.
pass("remontee hors du dossier ancre", "Bash", { command: "cd ~/.claude && cd .. && cat settings.json" });

// --- #5287 (constat web2, 10/12) : continuation de ligne ---
// Hors guillemets, `\` + fin de ligne (bash) et backtick + fin de ligne
// (PowerShell) continuent l'instruction. Le segment du verbe se fermait a la
// premiere : la cible de la ligne suivante n'etait jamais vue (exit 0, et
// aucune ligne au journal -- une passe n'en laisse pas). Chaque forme ci-dessous
// a ete jouee en shell reel le 10/12 (PowerShell 5.1 et 7, Git Bash), sur des
// fichiers inoffensifs : lue pour les temoins de refus, non lue pour les
// effets assumes.
const NL = "\n";
const CRLF = "\r\n";
const TK = String.fromCharCode(96); // backtick (PowerShell), sans l'aval du quoting bash

// Les deux constats de l'issue, LF et CRLF.
deny("continuation : constat 1 (bash antislash)", "Bash", { command: "cat " + BS + NL + "  .env" });
deny("continuation : constat 1, CRLF", "Bash", { command: "cat " + BS + CRLF + "  .env" });
deny("continuation : constat 2 (PowerShell backtick)", "PowerShell", { command: "Get-Content " + TK + NL + "  .env" });
deny("continuation : constat 2, CRLF", "PowerShell", { command: "Get-Content " + TK + CRLF + "  .env" });
deny("continuation bash sur settings.json", "Bash", { command: "cat " + BS + NL + "  ~/.claude/settings.json" });
deny("continuation bash sur .claude.json", "Bash", { command: "tail -3 " + BS + NL + "  ~/.claude.json" });
deny("continuation apres un cd ancre", "Bash", { command: "cd ~/.claude && cat " + BS + NL + "  settings.json" });
deny("continuation PowerShell sur .env.local", "PowerShell", { command: "gc " + TK + NL + "  .env.local" });
deny("continuation PowerShell, cible apres une option", "PowerShell", { command: "Select-String " + TK + NL + "  -Path .env -Pattern x" });
deny("continuation PowerShell, cible apres un nom de parametre", "PowerShell", { command: "Get-Content -Path " + TK + NL + "  .env" });
deny("continuation PowerShell, cible apres une virgule", "PowerShell", { command: "gc a.txt, " + TK + NL + ".env" });
// Jeton coupe par la continuation : sous bash, `cat .en` + `\` + fin de ligne +
// `v` lit `.env` (le shell colle les deux moities).
deny("jeton coupe par la continuation (bash)", "Bash", { command: "cat .en" + BS + NL + "v" });
// Contre-epreuves : la continuation ne doit pas rendre la garde deny-total.
pass("continuation vers un tuyau : la cible est l'operande du tuyau", "Bash", { command: "cat " + BS + NL + "  package.json | grep -c KEY .env" });
pass("continuation sans cible", "Bash", { command: "cat package.json " + BS + NL + "  | grep x" });
pass("continuation sans verbe d'affichage", "Bash", { command: "ls " + BS + NL + "  .env" });
pass("cible dans le segment precedent, verbe continue", "Bash", { command: "Test-Path .env; cat " + BS + NL + "  package.json" });
pass("fin de ligne nue : deux commandes, pas une continuation", "Bash", { command: "cat package.json" + NL + ".env" });
pass("corps de heredoc hors du segment du verbe", "Bash", { command: "cat <<'EOF'" + NL + "see " + BS + NL + ".env" + NL + "EOF" });
pass("fin de ligne nue sous PowerShell : deux instructions", "PowerShell", { command: 'Get-Content "$f"' + NL + "Test-Path .env" });
// Effets assumes, mesures (doc, limites connues) -- la regle est la meme pour
// les deux outils, elle refuse donc des formes qu'un shell ne lit pas. Une
// regle propre a chaque outil les leverait : ces temoins disent que le choix
// est assume, pas oublie.
//   - PowerShell : chemin finissant par `\` en fin de ligne (deux instructions) ;
//     backtick colle au nom du verbe (commande non reconnue) ; backtick apres un
//     argument (liaison du parametre en echec) ; jeton coupe par un backtick
//     (le shell ne colle pas).
//   - bash : commentaire apres une continuation ; backtick en fin de ligne
//     (substitution de commande).
deny("EFFET ASSUME : PowerShell, chemin finissant par un antislash", "PowerShell", { command: "Get-Content C:" + BS + "logs" + BS + NL + ".env" });
deny("EFFET ASSUME : PowerShell, backtick colle au nom du verbe", "PowerShell", { command: "Get-Content" + TK + NL + "  .env" });
deny("EFFET ASSUME : PowerShell, backtick apres un argument", "PowerShell", { command: "gc a.txt " + TK + NL + "  .env" });
deny("EFFET ASSUME : PowerShell, jeton coupe par un backtick", "PowerShell", { command: "Get-Content $HOME" + BS + ".claude" + BS + "settings.j" + TK + NL + "son" });
deny("EFFET ASSUME : bash, commentaire apres une continuation", "Bash", { command: "cat README.md " + BS + NL + "  # see .env" });
deny("EFFET ASSUME : bash, backtick en fin de ligne", "Bash", { command: "cat " + TK + NL + "  .env" });

// --- #5291 (constat po-2024, 11/12) : VERBE d'affichage coupe par une
// continuation de ligne ---
// Sous bash, un antislash suivi d'une fin de ligne COLLE les deux moities d'un
// mot : `ca` + antislash + fin de ligne + `t <cible>` devient `cat <cible>` et
// LIT le fichier (mesure 11/12 sur myia-po-2023 : sortie 0, fichier lu,
// marqueur imprime ; LF comme CRLF). La regle du segment (#5287) etend le
// segment, mais elle ne voit pas le verbe : dans le texte brut `ca` et `t` sont
// deux jetons, aucun n'est un verbe d'affichage — la commande sortait a 0.
deny("verbe coupe par la continuation (bash)", "Bash", { command: "ca" + BS + NL + "t .env" });
deny("verbe coupe par la continuation, CRLF", "Bash", { command: "ca" + BS + CRLF + "t .env" });
deny("verbe head coupe par la continuation", "Bash", { command: "he" + BS + NL + "ad -1 .env" });
deny("verbe coupe par la continuation sur settings.json", "Bash", { command: "ca" + BS + NL + "t ~/.claude/settings.json" });
deny("verbe gc coupe par la continuation (PowerShell)", "PowerShell", { command: "g" + TK + NL + "c .env" });
// Contre-epreuves : la jointure ne doit pas rendre la garde deny-total, ni
// inventer un verbe la ou le shell n'en forme pas.
pass("deux moities qui ne forment pas un verbe", "Bash", { command: "zz" + BS + NL + "q .env" });
pass("verbe coupe sans cible", "Bash", { command: "ca" + BS + NL + "t package.json" });
pass("fin de ligne nue : deux commandes, pas une continuation", "Bash", { command: "ca" + NL + "t .env" });
// Effets assumes, MESURES (11/12) : la jointure refuse deux formes que le
// shell ne lit pas, dans des classes que la regle refusait DEJA avant #5291.
//   - bash : le verbe est dans une chaine ou dans un corps de heredoc. La regle
//     refusait deja `echo "cat" .env` et `cat .env` dans un heredoc (exit 2
//     mesure sur `main` avant le correctif) : la jointure n'ouvre pas une
//     classe, elle etend la regle au verbe coupe.
//   - PowerShell : le backtick + fin de ligne NE COLLE PAS les deux moities
//     (mesure 11/12, 5.1 et 7 : le nom de la commande devient `ca  t`,
//     commande inconnue, fichier NON lu). Meme classe que le jeton coupe par
//     un backtick, assumee depuis #5287.
deny("EFFET ASSUME : bash, verbe coupe dans une chaine", "Bash", { command: 'echo "ca' + BS + NL + 't" .env' });
deny("EFFET ASSUME : bash, verbe coupe dans un heredoc", "Bash", { command: "cat <<'EOF'" + NL + "ca" + BS + NL + "t .env" + NL + "EOF" });
deny("EFFET ASSUME : PowerShell, verbe coupe par un backtick", "PowerShell", { command: "ca" + TK + NL + "t .env" });

// --- #5291, seconde forme (revue ai-01 11/12 22:34Z) : le verbe est COLLE a
// l'antislash de continuation ---
// Sous bash, `cat` + antislash + fin de ligne + ` <cible>` devient
// `cat <cible>` et LIT le fichier (mesure 11/12 en vrai shell : 9 formes lues,
// marqueur du fichier `.env` factice imprime ; LF comme CRLF). La forme COLLE
// n'etait vue par PERSONNE : pas par la passe principale (l'antislash etait
// hors de la regarde de VERB_RE, le verbe ne matchait pas), pas par la passe
// sur le texte joint (les lettres du verbe sont intactes). La garde sortait a
// 0. L'antislash est desormais dans la regarde — la parite avec le backtick de
// PowerShell, qui y etait deja (forme refusee depuis #5287).
deny("antislash colle au verbe (bash)", "Bash", { command: "cat" + BS + NL + " .env" });
deny("antislash colle au verbe, CRLF", "Bash", { command: "cat" + BS + CRLF + " .env" });
deny("antislash colle au verbe, tabulation", "Bash", { command: "cat" + BS + NL + "\t.env" });
deny("antislash colle : head", "Bash", { command: "head" + BS + NL + " .env" });
deny("antislash colle : tail -n 1", "Bash", { command: "tail" + BS + NL + " -n 1 .env" });
deny("antislash colle : nl", "Bash", { command: "nl" + BS + NL + " .env" });
deny("antislash colle : less", "Bash", { command: "less" + BS + NL + " .env" });
deny("antislash colle : command cat", "Bash", { command: "command cat" + BS + NL + " .env" });
deny("antislash colle, forme quotee", "Bash", { command: '"cat' + BS + NL + ' .env"' });
deny("antislash colle apres un cd ancre", "Bash", { command: "cd ~/.claude && cat" + BS + NL + " settings.json" });
// Le dossier du `cd` doit etre lu sur l'index BRUT du verbe : huit
// continuations precedent le `cd`, donc son separateur (la fin de ligne d'une
// continuation) se trouve APRES l'index JOINT du verbe. Un dossier calcule
// dans le mauvais espace d'index perd l'ancre, et la forme passe.
deny("cd lu sur l'index brut du verbe", "Bash", { command: (BS + NL).repeat(8) + "cd .claude && ca" + BS + NL + "t settings.json" });
// Contre-epreuves : la regle ne doit pas devenir deny-total.
pass("antislash colle, cible ordinaire", "Bash", { command: "cat" + BS + NL + " package.json" });
pass("antislash colle, pas un verbe d'affichage", "Bash", { command: "ls" + BS + NL + " .env" });
// Effet assume, MESURE : sans l'espace qui suit la fin de ligne, le shell
// forme `cat.env` (commande inconnue, fichier NON lu) ; la regle refuse
// quand meme. Meme classe que le backtick colle sous PowerShell, refuse
// depuis #5287 : la regle refuse des formes que le shell ne lit pas.
deny("EFFET ASSUME : bash, antislash colle sans espace", "Bash", { command: "cat" + BS + NL + ".env" });

// --- #5331 (constat ai-01 12/12 10:02Z) : dans la regarde, l'antislash n'est
// qu'une CONTINUATION de ligne ---
// #5317 avait mis l'antislash NU dans la regarde de VERB_RE. Un composant d'un
// chemin Windows porte alors le nom d'un verbe -- `"C:\src\cat\a.txt"` est lu
// comme un `cat` suivi de `\` -- et la commande sortait a 2 des qu'une cible
// figurait dans le segment, alors que rien ne l'affiche : 0 avant #5317, 2
// apres (les deux formes d'ai-01). Un antislash suivi d'autre chose qu'une fin
// de ligne est un echappement (bash) ou un caractere ordinaire (PowerShell) :
// le mot de commande n'est jamais le verbe. Mesure 12/12 en vrai shell
// (PowerShell 5.1 et Git Bash, fichiers factices) : aucune forme ci-dessous
// n'affiche le marqueur.
const WIN_COMP = [
  ["copie, composant cat", "PowerShell", 'Copy-Item "C:' + BS + 'src' + BS + 'cat' + BS + 'a.txt" D:' + BS + 'bk' + BS + '.env'],
  ["existence, composant type", "PowerShell", 'Test-Path "D:' + BS + 'logs' + BS + 'type' + BS + 'a.txt"; Test-Path .env'],
  ["existence, composant gc", "PowerShell", 'Test-Path "C:' + BS + 'src' + BS + 'gc' + BS + 'a.txt"; Test-Path .env'],
  ["liste de chemins, composant head", "PowerShell", 'Get-Item "C:' + BS + 'src' + BS + 'head' + BS + 'a.txt", "C:' + BS + 'x' + BS + '.env"'],
  ["casse du composant", "PowerShell", 'Copy-Item "C:' + BS + 'src' + BS + 'CAT' + BS + 'a.txt" D:' + BS + 'bk' + BS + '.env'],
  ["chemin UNC, composant nl", "PowerShell", 'Copy-Item "' + BS + BS + 'srv' + BS + 'share' + BS + 'nl' + BS + 'a.txt" D:' + BS + 'bk' + BS + '.env'],
  ["verbe reel sur un fichier ordinaire, composant tail", "PowerShell", 'Get-Content "C:' + BS + 'src' + BS + 'tail' + BS + 'a.txt" -TotalCount 1; Test-Path .env'],
  ["chemin Windows sous bash", "Bash", 'ls "C:' + BS + 'src' + BS + 'cat' + BS + 'a.txt" .env'],
  ["chemin Windows dans un echo", "Bash", 'echo "C:' + BS + 'src' + BS + 'type' + BS + 'a.txt" .env'],
];
for (const [name, tool, command] of WIN_COMP) {
  pass("composant de chemin nomme comme un verbe : " + name, tool, { command });
}
// Temoin d'asymetrie : la meme forme a barres obliques n'a jamais ete refusee.
pass("composant de chemin nomme comme un verbe : barres obliques", "PowerShell", { command: "Copy-Item 'C:/src/cat/a.txt' D:/bk/.env" });
// Le BACKTICK, lui, n'est pas restreint : en bash il ouvre une substitution de
// commande, et quand la sortie commence par une espace le verbe est bien la
// commande -- `cat` + backtick + `printf " .env"` + backtick LIT le fichier
// (mesure 12/12, marqueur imprime). Le backtick colle nu ne lit pas
// (`cat` + backtick + `echo .env` + backtick forme `cat.env`, commande
// inconnue) : c'est la forme qui lit que l'assertion suivante refuse.
deny("backtick colle au verbe, substitution dont la sortie commence par une espace", "Bash", { command: "cat" + TK + 'printf " .env"' + TK });

// --- Revue ai-01 12/12 16:01Z : l'antislash DEVANT UN BLANC est une fin de
// verbe ---
// La restriction a une fin de ligne seule (ci-dessus) laissait passer
// `type\ .env` : cmd.exe reconnait sa commande INTERNE malgre l'antislash qui
// termine le mot, et affiche le fichier. Mesure 12/12, ai-01 puis ce siege
// (marqueur imprime) : devant une espace, devant une tabulation, sans
// guillemets, par `cmd /c` et par `cmd //c`. Ces temoins sont ROUGES sur la
// tete 41fb9f5e (regarde restreinte a `\\\r?\n`) et VERTS sur le correctif.
const CMD_BS_BLANK = [
  ["cmd /c, forme citee", 'cmd /c "type' + BS + ' .env"'],
  ["cmd //c, forme citee", 'cmd //c "type' + BS + ' .env"'],
  ["cmd /c, sans guillemets", "cmd /c type" + BS + " .env"],
  ["cmd /c, tabulation", 'cmd /c "type' + BS + '\t.env"'],
  ["verbe nu", "type" + BS + " .env"],
  ["verbe nu, cat", "cat" + BS + " .env"],
];
for (const [name, command] of CMD_BS_BLANK) {
  deny("antislash puis blanc : " + name, "Bash", { command });
}
// La frontiere, HORS de cmd : colle au caractere qui suit, l'antislash n'est
// pas une fin de verbe (bash : echappement ; PowerShell : commande
// introuvable). Sous cmd, la meme ligne LIT -- voir la zone cmd.exe ci-dessous.
pass("antislash colle, pas une fin de verbe, hors de cmd (bash)", "Bash", { command: "type" + BS + "a.txt .env" });
pass("antislash colle, pas une fin de verbe, hors de cmd (PowerShell)", "PowerShell", { command: "type" + BS + "a.txt .env" });

// --- Revue ai-01 12/12 23:46Z (tete 998219ed) : la ZONE cmd.exe ---
// La regarde resserree a rouvert une lecture. cmd.exe reconnait sa commande
// INTERNE malgre l'antislash colle au mot, et l'antislash ouvre un chemin depuis
// la racine du lecteur du dossier courant : `type\Users\MYIA\.claude.json` LIT
// le fichier, et la commande sortait a 0 alors qu'elle refusait sur main. Le
// nom nu `type\.env` designe `<lecteur>:\.env` (lu seulement si ce fichier y
// est) ; depuis Git Bash sans guillemets, bash mange l'antislash et cmd lit le
// `.env` du dossier. Un `type` suivi de l'antislash nu est donc un verbe des
// que la commande MENTIONNE cmd (`cmd`, `cmd.exe`, `ComSpec`, n'importe ou : par
// l'entree standard le verbe precede le mot cmd). Ces temoins sont ROUGES sur la
// tete 998219ed et VERTS sur le correctif. Chaque forme a ete jouee en vrai
// shell le 13/12 (Git Bash, PowerShell 5.1 et 7, cmd.exe, marqueur synthetique).
// LISAIENT le fichier : le chemin depuis la racine du lecteur (depuis les trois
// shells), la cible en deuxieme argument, les separateurs de cmd colles a
// l'antislash, la cible separee par un blanc. Ne lisaient RIEN sur ce siege, et
// sont refusees PAR NOM (meme ecriture que la forme qui lit) : le nom nu, dont
// le chemin tombe a la racine du lecteur, et l'entree standard.
const Q = '"';
const CMD_ZONE_DENY = [
  ["cmd /c, forme citee (temoin ai-01)", "PowerShell", "cmd /c " + Q + "type" + BS + ".env" + Q],
  ["cmd /c, sans guillemets (temoin ai-01)", "PowerShell", "cmd /c type" + BS + ".env"],
  ["cmd /c, chemin depuis la racine du lecteur (temoin ai-01)", "PowerShell", "cmd /c " + Q + "type" + BS + "Users" + BS + "MYIA" + BS + ".claude.json" + Q],
  // Git Bash replie un antislash DOUBLE en un seul : cmd.exe recoit la ligne
  // du temoin et lit le fichier (mesure 13/12, deux lecteurs). Sous PowerShell
  // le meme texte est un chemin UNC : rien n'est lu, et la zone le refuse par
  // nom.
  ["cmd //c, antislash double replie par Git Bash", "Bash", "cmd //c " + Q + "type" + BS + BS + "Dev" + BS + "x" + BS + "sub" + BS + ".claude.json" + Q],
  ["cmd //c, forme msys (Git Bash)", "Bash", "cmd //c " + Q + "type" + BS + ".env" + Q],
  ["cmd //c, sans guillemets (Git Bash)", "Bash", "cmd //c type" + BS + ".env"],
  ["cmd.exe, commutateurs", "Bash", "cmd.exe //d //q //c " + Q + "type" + BS + ".env" + Q],
  ["cmd.exe /k", "PowerShell", "cmd.exe /k " + Q + "type" + BS + ".env" + Q],
  ["cmd /c, guillemets simples", "PowerShell", "cmd /c 'type" + BS + ".env'"],
  ["operateur d'appel", "PowerShell", "& cmd.exe '/c' " + Q + "type" + BS + ".env" + Q],
  ["ComSpec", "PowerShell", "& $env:ComSpec /c " + Q + "type" + BS + ".env" + Q],
  ["Start-Process", "PowerShell", "Start-Process cmd -ArgumentList '/c','type" + BS + ".env'"],
  ["entree standard, tuyau", "Bash", "echo 'type" + BS + ".env' | cmd"],
  ["entree standard, chaine", "Bash", "cmd <<< 'type" + BS + ".env'"],
  ["cd /d puis type", "PowerShell", "cmd /c " + Q + "cd /d C:" + BS + "x && type" + BS + ".env" + Q],
  ["casse", "Bash", "CMD /C " + Q + "TYPE" + BS + ".ENV" + Q],
  ["verbe coupe par une continuation", "Bash", "cmd //c " + Q + "ty" + BS + NL + "pe" + BS + ".env" + Q],
  ["mot cmd coupe par une continuation", "Bash", "c" + BS + NL + "md //c " + Q + "type" + BS + ".env" + Q],
  // Le dossier du `cd` doit etre lu sur l'index BRUT du verbe : huit
  // continuations precedent la commande, donc l'index JOINT du verbe tombe
  // AVANT le separateur du `cd` dans le texte brut. Un dossier calcule dans le
  // mauvais espace d'index perd l'ancre, et la forme passe.
  ["cd lu sur l'index brut du verbe", "Bash", (BS + NL).repeat(8) + "cmd //c " + Q + "echo x && cd .claude && ty" + BS + NL + "pe settings.json" + Q],
  // La position du verbe de la passe jointe est rejouee dans le texte BRUT
  // (map), jamais lue dans l'espace joint : huit continuations precedent la
  // commande, donc l'index JOINT du verbe tombe AVANT le separateur `&&` du
  // texte brut ; un segment ouvert a cet index se ferme avant l'operande et la
  // forme passe (mesure 13/12 : ce mutant deplace 666 verdicts de la famille
  // cmd). Sous ce mutant la ligne `cd lu sur l'index brut du verbe` reste
  // refusee : la passe jointe principale la refuse aussi. Celle-ci n'est vue
  // que par la zone (l'antislash colle au verbe).
  ["index du verbe rejoue dans le texte brut", "Bash", (BS + NL).repeat(8) + "echo x && cmd //c " + Q + "ty" + BS + NL + "pe" + BS + ".env" + Q],
  ["cible en deuxieme argument", "PowerShell", "cmd /c " + Q + "type" + BS + "a.txt" + Q + " .env"],
  ["cmd /k, cible separee par une espace", "PowerShell", "cmd /k type .env"],
  ["cmd //c, cible separee par une espace", "Bash", "cmd //c type .env"],
  // Sous cmd.exe la virgule, le point-virgule et le signe egal sont des
  // SEPARATEURS D'ARGUMENTS de la commande interne : colles a l'antislash,
  // ils ne ferment rien et la cible est lue -- `type\;.env` LIT le fichier
  // (mesure 13/12, cmd.exe 10.0.26300, marqueur synthetique). Le point-virgule
  // fermait le segment du verbe, la cible tombait dans le segment suivant.
  ["separateur point-virgule colle a l'antislash", "PowerShell", "cmd /c " + Q + "type" + BS + ";.env" + Q],
  ["separateur point-virgule, cible separee (Git Bash)", "Bash", "cmd //c " + Q + "type" + BS + "; .env" + Q],
  ["separateur point-virgule, credentials.json", "PowerShell", "cmd /c " + Q + "type" + BS + ";credentials.json" + Q],
  ["separateur virgule colle a l'antislash", "PowerShell", "cmd /c " + Q + "type" + BS + ",.env" + Q],
  ["separateur virgule, credentials.json (Git Bash)", "Bash", "cmd //c " + Q + "type" + BS + ",credentials.json" + Q],
  ["separateur signe egal colle, credentials.json", "PowerShell", "cmd /c " + Q + "type" + BS + "=credentials.json" + Q],
  // Le point-virgule reste a cmd.exe quand il est sous un ANTISLASH IMPAIR de
  // bash (l'antislash est retire avant cmd : `type;.env` arrive a cmd), ou
  // entre les guillemets de l'argument de cmd -- meme NU, eloigne du verbe par
  // un blanc : c'est un separateur d'arguments de la commande interne, la
  // cible est lue (mesure 13/12, marqueur synthetique).
  ["separateur point-virgule sous antislash impair (Git Bash)", "Bash", "cmd //c type" + BS + ";.env"],
  ["separateur point-virgule nu, dans l'argument cite de cmd", "PowerShell", "cmd /c " + Q + "type ;.env" + Q],
  ["separateur point-virgule nu, apres des blancs dans l'argument cite", "PowerShell", "cmd /c " + Q + "  type ;.env" + Q],
  ["separateur point-virgule nu puis cible separee (Git Bash)", "Bash", "cmd //c " + Q + "type ; .env" + Q],
  // Meme forme, verbe coupe par une continuation et argument SANS guillemets.
  // La premiere porte un separateur AVANT cmd : la position du verbe de la
  // passe jointe doit etre rejouee dans le texte brut (huit continuations
  // precedent la commande, l'index joint tombe sur le `&&`). La deuxieme n'est
  // refusee que par la lecture cmd du segment de la passe jointe (le
  // point-virgule sous antislash impair ne ferme pas).
  ["index rejoue, argument sans guillemets", "Bash", (BS + NL).repeat(8) + "echo x && cmd //c ty" + BS + NL + "pe" + BS + ".env"],
  ["point-virgule sous antislash, verbe coupe", "Bash", (BS + NL).repeat(8) + "cmd //c ty" + BS + NL + "pe" + BS + ";.env"],
  // Apres un tuyau DANS l'argument cite de cmd, la commande suivante est un
  // verbe a part entiere (mesure 13/12 : le fichier est lu).
  ["verbe apres un tuyau dans l'argument cite de cmd", "PowerShell", "cmd /c " + Q + "type a.txt | type .env" + Q],
];
for (const [name, tool, command] of CMD_ZONE_DENY) {
  deny("zone cmd : " + name, tool, { command });
}
// Contre-epreuves : la zone ne doit refuser ni le chemin dont un composant
// s'appelle `type` (le leve de #5331 reste acquis, avec et sans cmd), ni la
// commande externe collee (son nom garde l'antislash : `cat\<cible>` et
// `more\<cible>` sont introuvables sous cmd, rien n'est lu -- mesure 13/12),
// ni le verbe colle hors de cmd, ni un mot qui ressemble a `cmd`.
const CMD_ZONE_PASS = [
  ["composant de chemin nomme type, sans cmd (temoin ai-01)", "PowerShell", "Copy-Item " + Q + "C:" + BS + "src" + BS + "type" + BS + "a.txt" + Q + " D:" + BS + "bk" + BS + ".env"],
  ["composant de chemin nomme type, sous cmd", "PowerShell", "cmd /c " + Q + "copy C:" + BS + "src" + BS + "type" + BS + "a.txt D:" + BS + "bk" + BS + ".env" + Q],
  ["composant de chemin nomme cat, sous cmd", "Bash", "cmd //c " + Q + "copy C:" + BS + "src" + BS + "cat" + BS + "a.txt D:" + BS + "bk" + BS + ".env" + Q],
  // La ligne `composant de chemin nomme type, sous cmd` lit `a.txt` : elle
  // passe meme si la regle de la zone accepte un prefixe de chemin. Celle-ci
  // met une CIBLE derriere le composant -- sous cmd, `<chemin>\type\.env` est
  // un chemin a executer, pas le verbe interne (mesure 13/12 : le dossier
  // `type` de la fixture contient le fichier, rien n'est affiche).
  ["composant de chemin nomme type, devant une cible", "PowerShell", "cmd /c " + Q + "C:" + BS + "src" + BS + "type" + BS + ".env" + Q],
  ["verbe colle a l'antislash, sans cmd (bash)", "Bash", "type" + BS + ".env"],
  ["verbe colle a l'antislash, sans cmd (PowerShell)", "PowerShell", "type" + BS + ".env"],
  ["commande externe collee : cat", "PowerShell", "cmd /c " + Q + "cat" + BS + ".env" + Q],
  ["commande externe collee : more", "PowerShell", "cmd /c " + Q + "more" + BS + ".env" + Q],
  ["`Cmdlet` n'est pas une mention de cmd", "PowerShell", "Get-Command -CommandType Cmdlet | Out-Null; type" + BS + ".env"],
  ["un fichier `.cmd` n'est pas une mention de cmd", "PowerShell", "." + BS + "build.cmd; type" + BS + ".env"],
  // Les separateurs de cmd.exe ne s'appliquent que dans la zone : hors de
  // cmd, `;` ferme une commande (bash, PowerShell) et `.env` n'est pas un
  // operande du verbe -- rien n'est lu.
  ["separateurs de cmd hors de la zone", "Bash", "cat package.json;.env"],
  ["separateurs de cmd hors de la zone (PowerShell)", "PowerShell", "Get-Content package.json;.env"],
  ["virgule d'un nom de fichier hors de la zone", "Bash", "cat a,.env"],
  // Dans la zone, un point-virgule HORS des guillemets de l'argument de cmd et
  // sans antislash devant est celui du shell exterieur : il ferme le segment.
  // Sans guillemets, cmd ne recoit que `type a.txt` et `.env` est l'argument
  // d'un `echo` ; apres l'argument cite, il separe deux commandes du shell ;
  // sous un antislash PAIR, l'antislash reste et le point-virgule separe. Dans
  // les quatre cas rien n'est lu (mesure 13/12, marqueur synthetique).
  ["point-virgule du shell apres le verbe (PowerShell)", "PowerShell", "cmd /c type a.txt; echo .env"],
  ["point-virgule du shell apres le verbe (Git Bash)", "Bash", "cmd //c type a.txt; echo .env"],
  ["point-virgule du shell apres l'argument cite", "PowerShell", "cmd /c " + Q + "type" + BS + "a.txt" + Q + "; echo .env"],
  ["point-virgule du shell sous antislash pair (Git Bash)", "Bash", "cmd //c type" + BS + BS + ";.env"],
  // `|` et `&` DANS l'argument cite de cmd separent deux commandes de cmd.exe
  // (le point-virgule, lui, n'y ferme rien) : le segment du verbe s'y ferme.
  // Rien n'est lu dans les quatre cas (mesure 13/12, marqueur synthetique) --
  // sous cmd, l'antislash n'echappe pas le tuyau.
  ["tuyau dans l'argument cite de cmd", "PowerShell", "cmd /c " + Q + "type a.txt|.env" + Q],
  ["esperluette dans l'argument cite de cmd", "PowerShell", "cmd /c " + Q + "type a.txt & echo .env" + Q],
  ["tuyau sous l'antislash, dans l'argument cite de cmd", "Bash", "cmd //c " + Q + "type" + BS + "|.env" + Q],
  ["esperluette sous l'antislash, dans l'argument cite de cmd", "Bash", "cmd //c " + Q + "type" + BS + "&.env" + Q],
];
for (const [name, tool, command] of CMD_ZONE_PASS) {
  pass("zone cmd : " + name, tool, { command });
}

// --- Boite blanche : la decision de soudure (revue ai-01 11/12 22:34Z) ---
// `isGlue` decide si deux caracteres joints dans le texte JOINT etaient
// separes par une continuation dans le texte BRUT. AUCUN code de sortie ne
// distingue une implementation qui la renvoie toujours vraie de la bonne : la
// suite noire passe dans les deux cas (mesure 11/12 : le mutant survit). Elle
// est donc epinglee ici, sur la fonction exportee. Le hook exporte ses
// helpers sans s'executer (le bloc CLI ne court que si `require.main ===
// module`) : le comportement du hook appele en script est unchanged.
const GUARD = require(HOOK);
const glued = GUARD.joinContinuations("ca" + BS + NL + "t .env");
check("jointure : la continuation disparait", glued.joined === "cat .env", JSON.stringify(glued.joined));
check("jointure : la carte saute la continuation retiree", glued.map.length === 8 && glued.map[2] === 4, JSON.stringify(glued.map));
const glueAt = [];
for (let j = 1; j < glued.map.length; j++) if (GUARD.isGlue(glued.map, j)) glueAt.push(j);
check("soudure : vrai au seul caractere qui suit la continuation", glueAt.length === 1 && glueAt[0] === 2, JSON.stringify(glueAt));
const plain = GUARD.joinContinuations("cat .env");
check("soudure : aucune soudure sans continuation", plain.map.every((v, j) => j === 0 || v === plain.map[j - 1] + 1));

// --- Boite blanche #5417 : stripEscapeBackticks ---------------------------
// Le retrait de l'accent grave d'echappement est epingle sur la fonction
// exportee : un mutant qui retirerait ce traitement (ou supprimerait le
// caractere suivant au lieu de le garder) change ces resultats. L'accent grave
// de continuation (suivi d'une fin de ligne) doit rester en place.
const stripTick = GUARD.stripEscapeBackticks("Get-Cont" + TK + "ent x");
check("desaccentuation : l'accent grave d'echappement disparait, la lettre est gardee", stripTick.stripped === "Get-Content x", JSON.stringify(stripTick.stripped));
const stripCont = GUARD.stripEscapeBackticks("Get-Content " + TK + NL + " x");
check("desaccentuation : l'accent grave de continuation reste en place", stripCont.stripped === "Get-Content " + TK + NL + " x", JSON.stringify(stripCont.stripped));
const stripNone = GUARD.stripEscapeBackticks("Get-Content x");
check("desaccentuation : texte sans accent grave inchange", stripNone.stripped === "Get-Content x" && stripNone.map.every((v, j) => v === j));
// Un mutant qui desactiverait la passe entiere est tue par les refus noirs
// ci-dessus (Get-Cont`ent, G`et-Content, g`c, Select-Stri`ng, la forme quotee).

// --- #5287, expression incomplete (PowerShell, mesure 10/12) : une virgule en
// fin de ligne, ou une parenthese encore ouverte, continuent l'instruction SANS
// caractere de continuation. Jouees en shell reel (5.1 et 7, fichiers
// inoffensifs) : le fichier de la ligne suivante est lu.
deny("virgule en fin de ligne (PowerShell)", "PowerShell", { command: "gc a.txt," + NL + ".env" });
deny("virgule en fin de ligne, CRLF", "PowerShell", { command: "gc a.txt," + CRLF + ".env" });
deny("parenthese ouverte en fin de ligne", "PowerShell", { command: "Get-Content (" + NL + "'.env'" + NL + ")" });
deny("parenthese ouverte apres un nom de parametre", "PowerShell", { command: "Get-Content -Path (" + NL + "'.env'" + NL + ")" });
deny("liste @(...) sur plusieurs lignes", "PowerShell", { command: "gc @(" + NL + "'a.txt'," + NL + "'.env'" + NL + ")" });
// Contre-epreuves : ni la virgule ni la parenthese ne doivent rendre la garde
// deny-total.
pass("virgule en fin de ligne sans cible", "PowerShell", { command: "gc a.txt," + NL + "b.txt" });
pass("parentheses fermees sur la ligne du verbe", "PowerShell", { command: "Get-Content (Join-Path $HOME 'a.txt')" });
pass("parenthese fermee avant la fin de ligne, cible dans l'instruction suivante", "PowerShell", { command: "Get-Content (Get-Item a.txt).Length" + NL + "Test-Path .env" });
pass("substitution de processus sur la ligne du verbe", "Bash", { command: "cat <(echo x)" });
// Effet assume, mesure : sous bash une virgule ne continue rien (deux commandes).
deny("EFFET ASSUME : bash, virgule en fin de ligne", "Bash", { command: "cat a.txt," + NL + ".env" });

// --- #5417 (constat web2, 14/12) : accent grave DANS le nom d'une applet ---
// Sous Windows PowerShell 5.1, l'accent grave est le caractere d'echappement :
// le caractere qui le suit est pris litteralement et l'accent grave disparait du
// nom resolu. `Get-Cont` + accent grave + `ent` lance `Get-Content` et LIT le
// fichier (mesure 14/12, myia-web2, PowerShell 5.1, marqueur synthetique : 4
// formes lues, garde a 0 sur les quatre tetes en file). Sous PowerShell 7 les
// memes textes sont rejetes avant lecture (l'accent grave + `e` y code Echap).
// La passe #5417 retire l'accent grave d'echappement (jamais celui de
// continuation) et rejoue la detection de verbe.
deny("accent grave : Get-Cont`ent (cible claude.json)", "PowerShell", { command: "Get-Cont" + TK + "ent ~/.claude.json" });
deny("accent grave : G`et-Content (settings)", "PowerShell", { command: "G" + TK + "et-Content ~/.claude/settings.json" });
deny("accent grave : g`c (.env)", "PowerShell", { command: "g" + TK + "c .env" });
deny("accent grave : Select-Stri`ng -Path", "PowerShell", { command: "Select-Stri" + TK + "ng -Path .env -Pattern x" });
deny("accent grave : powershell -Command quote depuis Bash", "Bash", { command: "powershell -NoProfile -Command 'Get-Cont" + TK + "ent ~/.claude.json'" });
deny("accent grave : apres un cd ancre", "PowerShell", { command: "Set-Location ~/.claude; Get-Cont" + TK + "ent settings.json" });
deny("accent grave : cible suffixee .env.*", "PowerShell", { command: "Get-Cont" + TK + "ent .env.production" });
deny("accent grave : verbe cat deguise", "PowerShell", { command: "c" + TK + "at credentials.json" });
deny("accent grave : plusieurs accents dans le nom", "PowerShell", { command: "G" + TK + "et-C" + TK + "ontent ~/.claude.json" });
// Contre-epreuves : la passe ne doit pas devenir deny-total ni inventer un verbe.
pass("accent grave : applet INCONNUE qui porte un accent grave ne lit rien", "PowerShell", { command: "Get-ChildIt" + TK + "em ~/.claude.json" });
pass("accent grave : verbe deguise sur un fichier ordinaire", "PowerShell", { command: "Get-Cont" + TK + "ent package.json" });
pass("accent grave : pas un verbe d'affichage (Test-Path deguise)", "PowerShell", { command: "Test-Pa" + TK + "th ~/.claude.json" });
// Effet assume : la forme tuyau transmet la cible par le pipeline, jamais en
// operande du verbe d'affichage -- la forme INTACTE equivalente passe aussi sur
// main (limite structurelle). L'accent grave n'ouvre aucun trou nouveau : la
// passe est en parite avec la forme intacte.
pass("EFFET ASSUME : tuyau, cible passee par le pipeline (parite intact)", "PowerShell", { command: "Get-ChildIt" + TK + "em ~/.claude/settings.json | Get-Cont" + TK + "ent" });
// La continuation de ligne (accent grave + fin de ligne) reste traitee par sa
// passe dediee (#5287/#5291) : un accent grave en fin de ligne n'est pas un
// echappement de nom et ne casse pas le decoupage.
deny("accent grave : continuation de ligne toujours refusee", "PowerShell", { command: "Get-Content " + TK + NL + "  ~/.claude.json" });

// --- #5423 (constat ai-01 15/12) : accent grave DANS LA CIBLE, verbe intact ---
// Sous PowerShell (5.1 comme 7), un accent grave devant une lettre ORDINAIRE
// disparait du nom resolu : `Get-Content credential` + accent grave + `s.json`
// lit `credentials.json`. Dans le texte brut l'accent grave coupe le jeton en
// deux et aucun morceau n'est un nom de la liste ; la passe #5417 ne rejouait le
// texte desaccentue que pour un verbe DEGUISE. Mesure 15/12, myia-web2,
// PowerShell 5.1.26100 et 7.7.1, marqueur synthetique : lues sous l'outil
// PowerShell (forme directe, -Path, alias gc, Select-String -Path, accent grave
// dans le dossier, deux accents dans le nom) et depuis Git Bash (simples
// guillemets ; guillemets doubles avec un antislash devant l'accent grave, que
// bash retire ; antislash de chemin devant la cible) ; garde a 0 sur main
// (f45b1e9e), rx#5308 (f511f7e8) et rx#5420 (97ec8395).
deny("accent grave : cible credentials.json, verbe intact", "PowerShell", { command: "Get-Content credential" + TK + "s.json" });
deny("accent grave : cible ~/.claude.json, verbe intact", "PowerShell", { command: "Get-Content ~/.claude" + TK + ".json" });
deny("accent grave : cible ~/.claude/settings.json, verbe intact", "PowerShell", { command: "Get-Content ~/.claude/settings.js" + TK + "on" });
deny("accent grave : cible ~/.claudish/config.json, verbe intact", "PowerShell", { command: "Get-Content ~/.claudish/config.js" + TK + "on" });
deny("accent grave : cible echappee, forme a parametre -Path", "PowerShell", { command: "Get-Content -Path credential" + TK + "s.json" });
deny("accent grave : cible echappee, forme a parametre -LiteralPath", "PowerShell", { command: "Get-Content -LiteralPath credential" + TK + "s.json" });
deny("accent grave : cible echappee, alias gc", "PowerShell", { command: "gc credential" + TK + "s.json" });
deny("accent grave : cible echappee, Select-String -Path", "PowerShell", { command: "Select-String -Path credential" + TK + "s.json -Pattern x" });
deny("accent grave : cible echappee apres un point-virgule", "PowerShell", { command: "Get-ChildItem; gc credential" + TK + "s.json" });
deny("accent grave : cible echappee apres un cd ancre", "PowerShell", { command: "Set-Location ~/.claude; Get-Content settings.js" + TK + "on" });
deny("accent grave : accent grave dans le dossier de la cible", "PowerShell", { command: "Get-Content ~/.cla" + TK + "ude/settings.json" });
deny("accent grave : deux accents dans le nom (en tete, puis lettre ordinaire)", "PowerShell", { command: "Get-Content " + TK + "cred" + TK + "entials.json" });
deny("accent grave : cible echappee depuis Bash, simples guillemets", "Bash", { command: "powershell -NoProfile -Command 'Get-Content credential" + TK + "s.json'" });
deny("accent grave : cible echappee depuis Bash, pwsh 7", "Bash", { command: "pwsh -NoProfile -Command 'Get-Content credential" + TK + "s.json'" });
// Guillemets doubles : bash retire l'antislash, PowerShell recoit l'accent grave.
// Sans la regle de l'antislash le texte desaccentue donne `credential\s.json`,
// un chemin vers un autre fichier, et la garde sort a 0.
deny("accent grave : cible echappee depuis Bash, guillemets doubles, antislash devant l'accent grave", "Bash", { command: 'powershell -NoProfile -Command "Get-Content credential\\' + TK + 's.json"' });
deny("accent grave : antislash de chemin devant la cible echappee", "Bash", { command: "powershell -NoProfile -Command 'Get-Content .\\credential" + TK + "s.json'" });
deny("accent grave : cible echappee depuis Bash, forme a parametre", "Bash", { command: "powershell -NoProfile -Command 'Get-Content -Path ~/.claudish/config.js" + TK + "on'" });
// Effets assumes, mesures (rien n'est lu en vrai shell, la garde refuse quand
// meme) : une sequence de controle dont la LETTRE est celle du nom (`.e` + accent
// grave + `nv` : PowerShell garde la fin de ligne dans l'argument) ; un accent
// grave double (accent grave literal dans le nom) ; l'antislash entre simples
// guillemets (PowerShell lit `credential\s.json`, un autre fichier).
deny("EFFET ASSUME : accent grave, sequence de controle dont la lettre est celle du nom", "PowerShell", { command: "Get-Content .e" + TK + "nv" });
deny("EFFET ASSUME : accent grave, accent grave double dans le nom", "PowerShell", { command: "Get-Content credential" + TK + TK + "s.json" });
deny("EFFET ASSUME : accent grave, antislash entre simples guillemets (un autre fichier)", "Bash", { command: "powershell -NoProfile -Command 'Get-Content credential\\" + TK + "s.json'" });
// Contre-epreuves : le refus ne devient ni total, ni invente.
pass("accent grave : verbe intact sur un fichier ordinaire, accent a la meme position", "PowerShell", { command: "Get-Content credential" + TK + "s.txt" });
pass("accent grave : verbe intact sur un fichier ordinaire depuis Bash", "Bash", { command: "powershell -NoProfile -Command 'Get-Content ~/.claude" + TK + ".txt'" });
pass("accent grave : applet INCONNUE, cible desaccentuee", "PowerShell", { command: "Get-ChildIt" + TK + "em ~/.claude" + TK + ".json" });
pass("accent grave : pas un verbe d'affichage, cible desaccentuee (Test-Path)", "PowerShell", { command: "Test-Path ~/.claude" + TK + ".json" });
// Une sequence de controle ne recolle rien : `credential` + accent grave + `n`
// donne `credentialns.json`, pas un nom de la liste (et PowerShell n'y lit rien).
pass("accent grave : sequence de controle qui ne recolle pas la cible", "PowerShell", { command: "Get-Content credential" + TK + "ns.json" });
// Parite avec la forme intacte : la cible passe par le pipeline, jamais en
// operande du verbe d'affichage (limite structurelle, deja la sur main).
pass("EFFET ASSUME : tuyau, cible echappee passee par le pipeline (parite intact)", "PowerShell", { command: "Get-ChildItem ~/.claude/settings.js" + TK + "on | Get-Content" });
pass("accent grave : substitution Bash sans cible formee", "Bash", { command: "echo \"today: " + TK + "date" + TK + "\"" });
pass("accent grave : continuation de ligne sans cible", "PowerShell", { command: "Get-ChildItem " + TK + NL + "  -Filter *.md" });
// Effets assumes, mesures le 15/12 (rien n'est lu en vrai shell, la garde refuse
// quand meme) :
//  - accent grave entre SIMPLES guillemets : literal pour PowerShell comme pour
//    bash, le shell ouvre un autre fichier (outil PowerShell, Bash, et la route
//    Bash -> PowerShell) ;
//  - sous Bash, accent grave non apparie : erreur de syntaxe, rien n'est lance ;
//  - continuation DANS le mot, puis echappement : la fin de ligne reste dans
//    l'argument (PowerShell 5.1 et 7), rien n'est lu ;
//  - `strings` : applet absente sous PowerShell sur le siege de mesure.
deny("EFFET ASSUME : accent grave, simples guillemets sous l'outil PowerShell", "PowerShell", { command: "Get-Content 'credential" + TK + "s.json'" });
deny("EFFET ASSUME : accent grave, simples guillemets sous Bash", "Bash", { command: "cat 'credential" + TK + "s.json'" });
deny("EFFET ASSUME : accent grave, simples guillemets par la route Bash -> PowerShell", "Bash", { command: 'powershell -NoProfile -Command "Get-Content \'credential\\' + TK + 's.json\'"' });
deny("EFFET ASSUME : accent grave, accent grave non apparie sous Bash", "Bash", { command: "cat credential" + TK + "s.json" });
deny("EFFET ASSUME : accent grave, continuation dans le mot puis echappement", "PowerShell", { command: "Get-Content credenti" + TK + NL + "al" + TK + "s.json" });
deny("EFFET ASSUME : accent grave, applet absente (strings)", "PowerShell", { command: "strings credential" + TK + "s.json" });
// Refus justifies par une lecture mesuree :
//  - `head` est un PROGRAMME de Git for Windows dans le PATH du siege : il lit
//    l'operande desaccentuee ;
//  - `e` est une lettre ORDINAIRE sous PowerShell 5.1 (caractere ESC sous 7).
deny("accent grave : cible echappee, programme Git for Windows (head)", "PowerShell", { command: "head credential" + TK + "s.json" });
deny("accent grave : cible echappee, accent grave devant e (lu sous PowerShell 5.1)", "PowerShell", { command: "Get-Content cr" + TK + "edentials.json" });
// Boite blanche #5423, sur les fonctions exportees.
const stripBs = GUARD.stripEscapeBackticks("Get-Content credential\\" + TK + "s.json");
check("desaccentuation : l'antislash devant l'accent grave disparait avec lui", stripBs.stripped === "Get-Content credentials.json", JSON.stringify(stripBs.stripped));
const stripMid = GUARD.stripEscapeBackticks("Get-Content credential" + TK + "s.json");
const rawTick = "Get-Content credential".length; // position de l'accent grave dans le texte brut
check("desaccentuation : la carte pointe dans le texte brut (l'accent grave saute)", stripMid.stripped === "Get-Content credentials.json" && stripMid.map.length === stripMid.stripped.length && stripMid.map[rawTick] === rawTick + 1 && stripMid.map[rawTick - 1] === rawTick - 1, JSON.stringify(stripMid.map.slice(rawTick - 3, rawTick + 2)));
const tickIntact = GUARD.scanBacktickVerbs("Get-Content credential" + TK + "s.json", []);
check("passe accent grave : verbe intact, cible desaccentuee = refus", !!tickIntact.hit && tickIntact.hit.kind === "credentials", JSON.stringify(tickIntact));

// --- Bash / PowerShell : verbe d'affichage sur une cible ---

deny("cat claudish", "Bash", { command: "cat ~/.claudish/config.json" });
deny("Get-Content settings", "PowerShell", { command: "Get-Content $env:USERPROFILE\\.claude\\settings.json" });
deny("gc claude.json", "PowerShell", { command: "gc $env:USERPROFILE\\.claude.json" });
deny("Select-String .env", "PowerShell", { command: 'Select-String -Path .env -Pattern "^KEY"' });
deny("cat .env*", "Bash", { command: "cat .env*" });
deny("head .env", "Bash", { command: "head -5 .env" });
deny("tail claude.json", "Bash", { command: "tail -20 ~/.claude.json" });
deny("strings credentials", "Bash", { command: "strings credentials.json" });
deny("verbe prefixe par son chemin", "Bash", { command: "/usr/bin/cat ~/.claude/settings.json" });
deny("sudo cat", "Bash", { command: "sudo cat .env" });
deny("env VAR=1 cat", "Bash", { command: "FOO=1 env BAR=2 cat .env" });
deny("apres un point-virgule", "Bash", { command: "cd /tmp; cat .env" });
deny("chemin quote", "Bash", { command: 'cat "$HOME/.claude/settings.json"' });
deny("option --file=.env", "Bash", { command: "cat --file=.env" });
deny("forme eclatee Join-Path", "PowerShell", { command: "gc (Join-Path $HOME .claude settings.json)" });
deny("joker large qui atteint une cible", "Bash", { command: "cat *.json" });

// Le motif ne recopie jamais le chemin tape (un nom `.env.<JETON>` porte une valeur).
const CARRIER = "SK-SENTINELKEY000000000000";
const msg = deny("suffixe de .env porteur d'une valeur", "Bash", { command: "cat .env." + CARRIER });
check("  ... motif sans le suffixe", !/SENTINELKEY/.test(msg.stderr), JSON.stringify(msg.stderr));
check("  ... motif : type public + commande de projection", /\.env\.\*/.test(msg.stderr) && /--project "<chemin du fichier>"/.test(msg.stderr), JSON.stringify(msg.stderr));
const msgR = deny("Read : chemin tape non recopie", "Read", { file_path: "C:" + BS + "dossier-prive" + BS + ".env.local" });
check("  ... ni le dossier ni le nom reel", !/dossier-prive|\.env\.local/.test(msgR.stderr), JSON.stringify(msgR.stderr));
deny("cmd /c type", "Bash", { command: "cmd /c type %USERPROFILE%\\.claude.json" });
deny("powershell -Command gc", "Bash", { command: "powershell -NoProfile -Command gc $env:USERPROFILE\\.claude.json" });
deny("less sur une cible", "Bash", { command: "less ~/.claude/settings.json" });

// --- Contre-epreuve : les formes benignes proches passent ---

pass("Test-Path sur la cible", "Bash", { command: "Test-Path ~/.claudish/config.json" });
pass("ls sur la cible", "Bash", { command: "ls -l ~/.claude/settings.json" });
pass("stat sur la cible", "PowerShell", { command: "Get-Item .env | Select-Object Length" });
pass("git gc n'est pas le verbe gc", "Bash", { command: "git gc --prune=now" });
pass("cat d'un fichier ordinaire", "Bash", { command: "cat package.json" });
pass("cat docs/*.md", "Bash", { command: "cat docs/*.md" });
pass("cible dans le segment precedent", "Bash", { command: "Test-Path ~/.claude/settings.json; cat package.json" });
pass("cible dans le segment d'un autre verbe", "Bash", { command: "grep -c KEY .env | tail -1" });
pass("cible avant le verbe", "PowerShell", { command: "$f = '.env'; Get-Content $f" });
pass("verbe cite dans une chaine d'un autre verbe", "Bash", { command: "echo 'ne pas faire : cat .env'" });
pass("cible comme argument d'un verbe non liste", "Bash", { command: "wc -l .env" });
pass("backup hors perimetre (compte UNPARSED)", "Bash", { command: "cat ~/.claude/settings.json.bak-20261019" });
pass("grep n'est pas un verbe d'affichage brut liste", "Bash", { command: "grep -l FOO .env.example.txt" });

// --- Journal : un refus = une ligne, sans texte de commande ---

const logText = fs.existsSync(LOG) ? fs.readFileSync(LOG, "utf8") : "";
check("journal : des refus sont comptes", /"event":"DENY"/.test(logText));
check("journal : un doute est compte UNPARSED", /"event":"UNPARSED"/.test(logText));
check("journal : jamais le texte d'une commande", !/Test-Path|Get-Content|grep/.test(logText));
check("journal : jamais le suffixe d'un .env.*", !/SENTINELKEY/.test(logText), logText.slice(-300));
check("journal : type public du fichier seulement", /"file":"\.env\.\*"/.test(logText) && /"file":"\.claude\/settings.json"/.test(logText), logText.slice(0, 300));

// --- Fail-open et rollback ---

check("JSON malforme = exit 0", call(null, null, "{not json").code === 0);
check("tool_input absent = exit 0", call(null, null, JSON.stringify({ tool_name: "Bash" })).code === 0);
check("outil hors perimetre (Write) = exit 0", call("Write", { file_path: ".env", content: "X=1" }).code === 0);
check("command non chaine = exit 0", call("Bash", { command: 42 }).code === 0);
check(
  "CREDENTIAL_READ_GUARD=0 desactive",
  call("Bash", { command: "cat .env" }, undefined, { CREDENTIAL_READ_GUARD: "0" }).code === 0
);

// --- Projection : des NOMS, jamais une valeur -------------------------------

function project(file, env) {
  const r = spawnSync(process.execPath, [HOOK, "--project", file], {
    encoding: "utf8",
    env: { ...process.env, CREDENTIAL_READ_LOG: LOG, ...(env || {}) },
  });
  return { code: r.status, stdout: r.stdout || "", stderr: r.stderr || "" };
}

function writeFixture(name, content) {
  const file = path.join(TMP, name);
  fs.writeFileSync(file, content, "utf8");
  return file;
}

const SENTINELS = [
  "SENTINEL-VALUE-123",
  "sk-SENTINELABCDEFGHIJ123456",
  "ghp_SENTINELabcdefghij",
  "SENTINELHEX0123456789abcdef0123456789abcdef",
];

function noSentinel(name, out) {
  check("  ... aucune valeur sentinelle dans la sortie", !SENTINELS.some((s) => out.stdout.includes(s) || out.stderr.includes(s)), JSON.stringify(out.stdout).slice(0, 400));
}

// 1. JSON normal : cles imprimees, valeurs non.
const j1 = writeFixture(
  "settings.json",
  JSON.stringify(
    {
      env: { API_KEY: SENTINELS[0], PLAIN: "ok" },
      mcpServers: { srv: { type: "stdio", env: { TOKEN: SENTINELS[1] }, list: [1, 2, 3] } },
      projects: { "D:/dev/roo-extensions": { allowedTools: [] } },
      model: "sonnet",
    },
    null,
    2
  )
);
const p1 = project(j1);
check("projection JSON : exit 0", p1.code === 0, p1.stderr);
noSentinel("JSON normal", p1);
check("  ... les noms de cles sont presents", /env\.API_KEY/.test(p1.stdout) && /mcpServers\.srv\.type/.test(p1.stdout), p1.stdout);
check("  ... la valeur ordinaire d'un scalaire ne sort pas non plus", !/\bok\b/.test(p1.stdout) && !/sonnet/.test(p1.stdout), p1.stdout);
check("  ... un tableau rend un compte", /list\[\] \(3 item\(s\)\)/.test(p1.stdout), p1.stdout);
check("  ... projects rend un compte (cles = chemins)", /projects\[\] \(1 item\(s\)\)/.test(p1.stdout), p1.stdout);

// 2. Cle JSON hostile : la valeur est dans la CLE.
const j2 = writeFixture("hostile.json", JSON.stringify({ [SENTINELS[1]]: "x", goodKey: SENTINELS[0], "nested": { [SENTINELS[2]]: 1 } }));
const p2 = project(j2);
check("projection JSON a cle hostile : exit 0", p2.code === 0, p2.stderr);
noSentinel("cle hostile", p2);
check("  ... les cles hostiles sont comptees (valeur seule, non l'objet parent)", /goodKey/.test(p2.stdout) && /2 non imprimable/.test(p2.stdout), p2.stdout);
check("  ... un objet dont le nom est une forme de jeton n'est pas descendu", !/nested\./.test(p2.stdout), p2.stdout);

// 3. JSON casse : aucune lecture par repli (le repli regex capturerait une valeur).
const j3 = writeFixture("broken.json", '{ "a": "' + SENTINELS[0] + '\\" ' + SENTINELS[1] + '": 1,');
const p3 = project(j3);
check("projection JSON casse : exit 1", p3.code === 1, "exit=" + p3.code);
noSentinel("JSON casse", p3);
check("  ... rien sur stdout", p3.stdout === "", p3.stdout);

// 4. BOM : la fixture est lue comme du JSON.
const j4 = writeFixture("bom.json", "﻿" + JSON.stringify({ env: { KEY: SENTINELS[0] } }));
const p4 = project(j4);
check("projection JSON avec BOM : exit 0", p4.code === 0, p4.stderr);
noSentinel("BOM", p4);
check("  ... cle lue malgre le BOM", /env\.KEY/.test(p4.stdout), p4.stdout);

// 5. Fichier binaire (NUL) : aucune projection.
const bin = path.join(TMP, "bin.env");
fs.writeFileSync(bin, Buffer.from("KEY=" + SENTINELS[0] + "\0more", "utf8"));
const p5 = project(bin);
check("projection binaire : exit 1", p5.code === 1, "exit=" + p5.code);
noSentinel("binaire", p5);

// 6. Dotenv : noms seuls, valeurs multi-lignes ignorees.
const d1 = writeFixture(
  "sample.env",
  [
    "# commentaire",
    "API_KEY=" + SENTINELS[0],
    "export OTHER=" + SENTINELS[1],
    "QUOTED=\"debut " + SENTINELS[0],
    "DANS_LE_BLOC=" + SENTINELS[1],
    "fin\"",
    "NOT A KEY=" + SENTINELS[0],
    "APRES=valeur",
    "3BADNAME=" + SENTINELS[0],
    "",
  ].join("\n")
);const p6 = project(d1);
check("projection dotenv : exit 0", p6.code === 0, p6.stderr);
noSentinel("dotenv", p6);
check("  ... les noms sont la", /API_KEY/.test(p6.stdout) && /OTHER/.test(p6.stdout) && /APRES/.test(p6.stdout) && /QUOTED/.test(p6.stdout), p6.stdout);
check("  ... une ligne du bloc multi-lignes n'est pas un nom", !/DANS_LE_BLOC/.test(p6.stdout), p6.stdout);
check("  ... un nom non identifiant est compte (l'autre forme n'est pas reconnue, ni imprimee)", /1 non imprimable/.test(p6.stdout), p6.stdout);

// 7. Fichier absent : exit 1, message sans contenu.
const p7 = project(path.join(TMP, "absent.env"));
check("projection d'un absent : exit 1", p7.code === 1 && p7.stdout === "");

// 8. Borne de taille : refuse avant de lire.
const p8 = project(j1, { CREDENTIAL_READ_PROJECT_MAX_BYTES: "10" });
check("projection au-dessus de la borne : exit 1", p8.code === 1 && p8.stdout === "", "exit=" + p8.code);

// 9. Usage : ni option ni argument en trop.
const usage = spawnSync(process.execPath, [HOOK, "--project"], { encoding: "utf8" });
check("--project sans argument : exit 1 + usage", usage.status === 1 && /usage/.test(usage.stderr));

// 10. La commande proposee par le motif fonctionne telle quelle sur une fixture.
const fixtureClaude = path.join(TMP, ".claude", "settings.json");
fs.mkdirSync(path.dirname(fixtureClaude), { recursive: true });
fs.writeFileSync(fixtureClaude, JSON.stringify({ env: { KEY: SENTINELS[0] } }), "utf8");
const denied = call("Read", { file_path: fixtureClaude });
check("motif Read : refus + commande de projection", denied.code === 2 && /--project "<chemin du fichier>"/.test(denied.stderr), denied.stderr);
const projected = project(fixtureClaude);
check("  ... la projection de ce fichier tourne et ne fuit pas", projected.code === 0 && /env\.KEY/.test(projected.stdout) && !projected.stdout.includes(SENTINELS[0]), projected.stdout + projected.stderr);
const projectedHome = project("~/absent-pour-test.env");
check("  ... ~ est compris hors shell (absent = exit 1)", projectedHome.code === 1 && /ENOENT/.test(projectedHome.stderr), projectedHome.stderr);

console.log(
  failures === 0
    ? "\nGUARD-CREDENTIAL-READ: ALL GREEN (" + assertions + " assertions)"
    : "\nGUARD-CREDENTIAL-READ: " + failures + " FAILURE(S) / " + assertions
);
fs.rmSync(TMP, { recursive: true, force: true });
process.exit(failures === 0 ? 0 : 1);
