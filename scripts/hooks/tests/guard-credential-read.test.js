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

// --- #5315 : les POSITIONS d'un verbe d'affichage (constat web2, 11-12 et 12/12) ---
//
// Le verbe d'affichage n'etait vu qu'apres un separateur reconnu : dans un corps
// de bloc, apres un mot-cle de bash, apres une affectation, dans une chaine
// `cmd` ou apres un `cd` cache dans un bloc, le segment du verbe n'etait pas
// scanse et la cible passait.
//
// Chaque forme ci-dessous a ete JOUEE dans le VRAI shell (PowerShell 5.1.26100
// et 7.7.0, Git Bash) sur des fichiers sentinelles de synthese : le fichier etait
// lu. Un temoin rouge par forme ; le `main` (f7d5446f) laissait passer les 46.
//
// Les formes qui ne lisent pas (une fonction definie sans etre appelee, un `else`
// non atteint) sont des SUR-REFUSALS assumes : la garde refuse la forme, le
// shell ne lit rien. Elles ne sont pas des temoins.
const CR = String.fromCharCode(13); // retour chariot seul

// --- PowerShell : le verbe dans un corps de bloc --------------------------------
deny("PowerShell : bloc if, le verbe dans le bloc", "PowerShell", { command: "if ($true) { type .env }" });
deny("PowerShell : bloc appele par &", "PowerShell", { command: "& { Get-Content .env }" });
deny("PowerShell : bloc foreach", "PowerShell", { command: "foreach ($i in 1) { Get-Content .env }" });
deny("PowerShell : bloc switch", "PowerShell", { command: "switch (1) { 1 { type .env } }" });
deny("PowerShell : bloc do", "PowerShell", { command: "do { type .env } while ($false)" });
deny("PowerShell : bloc try/catch", "PowerShell", { command: "try { Get-Content .env } catch { Get-Content .env }" });
deny("PowerShell : branche else atteinte", "PowerShell", { command: "if (0) { } else { type .env }" });
deny("PowerShell : fonction definie puis appelee", "PowerShell", { command: "function f { Get-Content .env }; f" });
deny("PowerShell : return dans une fonction appelee", "PowerShell", { command: "function f { return Get-Content .env }; f" });
// --- PowerShell : fin d'instruction sans saut de ligne --------------------------
deny("PowerShell : retour chariot seul entre deux instructions", "PowerShell", { command: "echo hi" + CR + "type .env" });
// --- PowerShell : mot-cle de PowerShell ------------------------------------------
deny("PowerShell : throw", "PowerShell", { command: "throw Get-Content .env" });
// --- PowerShell : extension .com -------------------------------------------------
deny("PowerShell : more.com", "PowerShell", { command: "more.com .env" });
// --- PowerShell : la chaine cmd --------------------------------------------------
deny("PowerShell : cmd avec --%", "PowerShell", { command: "cmd --% /c type .env" });
deny("PowerShell : cmd /k", "PowerShell", { command: "cmd /k type .env" });
deny("PowerShell : cmd /r", "PowerShell", { command: "cmd /r type .env" });
deny("PowerShell : cmd /c if exist", "PowerShell", { command: "cmd /c if exist .env type .env" });
deny("PowerShell : cmd /c if not exist", "PowerShell", { command: "cmd /c if not exist absent-xyz.txt type .env" });
deny("PowerShell : cmd /c if not defined", "PowerShell", { command: "cmd /c if not defined NOVAR_XYZ type .env" });
deny("PowerShell : cmd /c if errorlevel", "PowerShell", { command: "cmd /c if errorlevel 0 type .env" });
deny("PowerShell : cmd /c si une comparaison", "PowerShell", { command: "cmd /c if 1==1 type .env" });
deny("PowerShell : cmd /v:on /c", "PowerShell", { command: "cmd /v:on /c type .env" });
deny("PowerShell : cmd /c puis --%", "PowerShell", { command: "cmd /c --% type .env" });
// --- PowerShell : enveloppe PowerShell -------------------------------------------
deny("PowerShell : pwsh -Command", "PowerShell", { command: "pwsh -NoProfile -Command type .env" });
deny("PowerShell : powershell -c", "PowerShell", { command: "powershell -NoProfile -c type .env" });
deny("PowerShell : powershell --% -Command", "PowerShell", { command: "powershell --% -NoProfile -Command type .env" });
// --- PowerShell : affectation ----------------------------------------------------
// L'affectation LIT le fichier : la valeur est stockee, pas affichee (la mesure
// reelle le montre en affichant la variable apres l'affectation).
deny("PowerShell : affectation d'une lecture", "PowerShell", { command: "$x = Get-Content .env" });
// Le `=` n'ouvre une instruction qu'apres une variable de PowerShell (revue du
// 12/12, voir les contre-epreuves sur le `=` nu) : ces formes lisent le fichier
// (PowerShell 5.1 et 7.7.0, 12/12) et doivent rester refusees.
deny("PowerShell : affectation composee d'une lecture", "PowerShell", { command: "$x += Get-Content .env" });
deny("PowerShell : affectation a une variable entre accolades", "PowerShell", { command: "${x} = Get-Content .env" });
// Le membre de gauche peut etre un element (`$h['k']`, `$a[0]`, `$a[$i]`, `$a[0,1]`) :
// ces formes lisent et affichent le fichier (PowerShell 5.1 et 7.7.0, 12/12). Le `=` nu
// les refusait par accident ; sans la lecture de l'index dans le prefixe, elles
// passaient comme sur `main`.
deny("PowerShell : affectation a un element de table", "PowerShell", { command: "$h['k'] = Get-Content .env; $h['k']" });
deny("PowerShell : affectation a un element de tableau", "PowerShell", { command: "$a[0] = Get-Content .env; $a[0]" });
deny("PowerShell : affectation composee a un element", "PowerShell", { command: "$a[0] += Get-Content .env" });
deny("PowerShell : affectation a un element d'indice multiple", "PowerShell", { command: "$a[0,1] = type .env; $a[0,1]" });
// --- PowerShell : le cd d'ancre cache dans un bloc --------------------------------
// La mesure reelle se fait dans un dossier `.claude` jetable ; la forme du test
// utilise `~/.claude`, que la garde resout comme ancre.
deny("PowerShell : cd d'ancre dans un bloc & { }", "PowerShell", { command: "& { cd ~/.claude; type settings.json }" });
deny("PowerShell : cd d'ancre dans un bloc if", "PowerShell", { command: "if ($true) { cd ~/.claude; type settings.json }" });

// --- bash : le verbe apres un mot-cle --------------------------------------------
deny("bash : mot-cle then", "Bash", { command: "if true; then cat .env; fi" });
deny("bash : mot-cle else", "Bash", { command: "if false; then echo x; else cat .env; fi" });
deny("bash : mot-cle do", "Bash", { command: "for f in 1; do cat .env; done" });
deny("bash : mot-cle time", "Bash", { command: "time cat .env" });
deny("bash : mot-cle time -p", "Bash", { command: "time -p cat .env" });
deny("bash : negation", "Bash", { command: "! cat .env" });
deny("bash : condition de if", "Bash", { command: "if cat .env; then echo y; fi" });
deny("bash : condition de while", "Bash", { command: "while cat .env; do break; done" });
deny("bash : condition de until", "Bash", { command: "until cat .env; do break; done" });
// --- bash : le verbe dans un corps de bloc ---------------------------------------
deny("bash : bloc { }", "Bash", { command: "{ cat .env; }" });
deny("bash : case", "Bash", { command: "case x in x) cat .env;; esac" });
// --- bash : le cd d'ancre cache dans un bloc -------------------------------------
deny("bash : cd d'ancre apres then", "Bash", { command: "if true; then cd ~/.claude; cat settings.json; fi" });
deny("bash : cd d'ancre apres do", "Bash", { command: "for i in 1; do cd ~/.claude; cat settings.json; done" });
deny("bash : cd d'ancre dans un bloc", "Bash", { command: "{ cd ~/.claude; cat settings.json; }" });
// --- bash : enveloppe qui prend la commande en dernier argument ------------------
deny("bash : timeout", "Bash", { command: "timeout 5 cat .env" });
deny("bash : xargs", "Bash", { command: "echo x | xargs cat .env" });
deny("bash : nice", "Bash", { command: "nice cat .env" });
deny("bash : nohup", "Bash", { command: "nohup cat .env" });

// --- contre-epreuves : la regle ne doit pas devenir deny-total ------------------
// Ces six formes ne lisent rien (mesurees dans le vrai shell, 12/12) et doivent
// continuer de passer : un mot-cle ou un verbe AU MILIEU d'une ligne n'est pas
// une position de commande, et une table ou un parametre ne sont pas des
// lectures.
pass("contre-epreuve : le verbe dans une chaine (PowerShell)", "PowerShell", {
  command: "Write-Host 'ne pas faire : type .env'",
});
pass("contre-epreuve : le verbe dans une table (PowerShell)", "PowerShell", {
  command: "$h = @{type = 1; cat = 2}; $h",
});
pass("contre-epreuve : le verbe dans un nom de variable (PowerShell)", "PowerShell", {
  command: "foreach ($cat in 1..2) { $cat }",
});
pass("contre-epreuve : le verbe dans l'argument de cmd (PowerShell)", "PowerShell", {
  command: "cmd /c echo type .env",
});
pass("contre-epreuve : le mot-cle au milieu d'une ligne (bash)", "Bash", { command: "echo then cat .env" });
pass("contre-epreuve : le verbe au milieu d'une ligne (bash)", "Bash", { command: "echo more .env" });

// --- PowerShell : la chaine cmd, `call` et l'operande d'un `if` --------------------
// Revue independante de la PR #5329 (12/12), puis mesure cmd.exe au meme banc (un
// lot `.cmd`, un fichier sentinelle de synthese).
//
// `call` lance aussi une commande interne : les quatre formes affichent le
// fichier. Le commentaire d'une version anterieure disait le contraire.
// `cmd /c call x.bat` lit l'interieur du .bat, que la garde ne voit pas.
deny("PowerShell : cmd /c call type", "PowerShell", { command: "cmd /c call type .env" });
deny("PowerShell : cmd /c call type, cible quotee", "PowerShell", { command: 'cmd /c call type ".env"' });
deny("PowerShell : cmd /c call more", "PowerShell", { command: "cmd /c call more .env" });
deny("PowerShell : cmd /c CALL TYPE", "PowerShell", { command: "cmd /c CALL TYPE .env" });
pass("contre-epreuve : cmd /c call d'un lot (PowerShell)", "PowerShell", { command: "cmd /c call build.bat" });
pass("contre-epreuve : call dans l'argument de echo (PowerShell)", "PowerShell", {
  command: "cmd /c echo call type .env",
});
// L'operande d'un `if` a une lecture unique (chaine entre guillemets, ou suite
// sans espacement qui n'est PAS une chaine complete). Les cinq formes refusees
// ci-dessous sont celles qu'une lecture unique simplifiee perdrait. Trois ont
// un guillemet mal place : cmd.exe ne lit rien (rc=1, erreur de syntaxe) ; la
// garde les refuse comme la tete precedente de la PR. Ce sont des
// SUR-REFUSALS assumes, pas des temoins.
deny("PowerShell : cmd /c if not exist, guillemet dans l'operande", "PowerShell", {
  command: 'cmd /c if not exist a"b type .env',
});
deny("PowerShell : cmd /c if not exist, antislash puis guillemet", "PowerShell", {
  command: "cmd /c if not exist a" + BS + '"b type .env',
});
deny("PowerShell : cmd /c if, deux chaines vides", "PowerShell", { command: 'cmd /c if ""=="" type .env' });
deny("PowerShell : cmd /c if, espaces dans les deux chaines", "PowerShell", {
  command: 'cmd /c if "a b"=="a b" type .env',
});
deny("PowerShell : cmd /c if not, signe egal dans le premier operande", "PowerShell", {
  command: "cmd /c if not a=b==c type .env",
});
pass("contre-epreuve : cmd /c if not exist, guillemet dans l'operande, sans lecture (PowerShell)", "PowerShell", {
  command: 'cmd /c if not exist a"b echo hello',
});
// --- cmd : les formes mesurees le 12/12 -----------------------------------------
// Un operande entre parentheses et une parenthese fermante suivie d'une lecture :
// cmd.exe lit le fichier (`if not exist a(b) type X` et `if (a)==(a) type X`
// affichent X, mesure cmd.exe du 12/12). L'operande n'est pas lu comme tel
// (regle de temps, « La fin ») : la regle generale refuse le verbe qui suit
// la parenthese fermante.
// Derriere `--%`, PowerShell s'arrete et le reste va a cmd.exe : la
// sous-commande entre guillemets est lue, elle aussi (mesure cmd.exe du 12/12).
deny("PowerShell : cmd /c if not exist, operande entre parentheses", "PowerShell", {
  command: "cmd /c if not exist a(b) type .env",
});
deny("PowerShell : cmd /c if, parenthese fermante puis lecture", "PowerShell", {
  command: "cmd /c if (a)==(a) type .env",
});
deny("PowerShell : cmd /c --% puis guillemets", "PowerShell", {
  command: 'cmd /c --% "if 1==1 type .env"',
});
// La sous-commande de `cmd /c` entre guillemets : cmd.exe la lit (mesure
// cmd.exe du 12/12 : `cmd /c "if 1==1 type X"` affiche X). Son guillemet est
// ouvert depuis l'enveloppe `cmd /c`, jamais depuis lui-meme (regle de temps).
// Un etat intermediaire de cette tete, jamais pousse, la laissait passer.
deny("PowerShell : cmd /c, sous-commande entre guillemets", "PowerShell", {
  command: 'cmd /c "if 1==1 type .env"',
});
deny("PowerShell : cmd /k, sous-commande entre guillemets", "PowerShell", {
  command: 'cmd /k "if 1==1 type .env"',
});
deny("PowerShell : cmd /c, guillemets et espaces de tete", "PowerShell", {
  command: 'cmd /c "  if 1==1 type .env"',
});
deny("PowerShell : cmd /c, guillemets et if /i", "PowerShell", {
  command: 'cmd /c "if /i a==A type .env"',
});
deny("PowerShell : cmd /c, guillemets et if exist", "PowerShell", {
  command: 'cmd /c "if exist zzz.txt type .env"',
});
deny("PowerShell : cmd /c, guillemets et call", "PowerShell", {
  command: 'cmd /c "call type .env"',
});
// Un interrupteur derriere le guillemet d'ouverture : cmd.exe ne le reconnait
// pas (mesure cmd.exe du 12/12 : `cmd /c "/q if 1==1 type X"` rend `'/q' is not
// recognized`). Rien n'est lu.
pass("contre-epreuve : cmd /c, interrupteur derriere les guillemets (PowerShell)", "PowerShell", {
  command: 'cmd /c "/q if 1==1 type .env"',
});
// Un guillemet sans fermant a gauche d'une comparaison : cmd.exe repond une
// erreur de syntaxe (mesure cmd.exe du 12/12 : `cmd /c if not a"=="b type X` rend
// `type was unexpected at this time.`). La forme passe : depuis le guillemet,
// `"=="` est lu comme une chaine fermee du premier operande, et l'operateur
// n'est plus reconnu.
pass("contre-epreuve : cmd /c if not, guillemet dans les deux operandes, erreur de syntaxe (PowerShell)", "PowerShell", {
  command: 'cmd /c if not a"=="b type .env',
});
// Une chaine fermee qui finit un operande, puis `call` : cmd.exe lit le fichier
// (mesure cmd.exe du 12/12 : `if not "a"=="b"  call type X` affiche X). Le
// guillemet ne rouvre pas d'enveloppe (regle de temps) : c'est la
// conditionnelle, lue depuis `cmd /c`, qui porte le refus.
deny("PowerShell : cmd /c if not, chaine puis call", "PowerShell", {
  command: 'cmd /c if not "a"=="b"  call type .env',
});
// L'operande de `exist` derriere un point-virgule, ou fini par une parenthese
// fermee : cmdraw lit le fichier (oracle shell13 du 12/12 : `if not exist ;a
// type X`, `if not exist a(b), call type X`). Un
// operande sans aucun caractere separateur de shell laissait passer ces deux
// formes ; le point-virgule n'est accepte qu'a cette place (regle de temps).
deny("PowerShell : cmd /c if not exist, point-virgule puis operande", "PowerShell", {
  command: "cmd /c if not exist ;a type .env",
});
deny("PowerShell : cmd /c if not exist, operande entre parentheses puis call", "PowerShell", {
  command: "cmd /c if not exist a(b), call type .env",
});
// La parenthese fermee n'est lue dans l'operande que si `=` ou une virgule
// suit (regle de temps) ; avec des espacements seuls, c'est elle qui ouvre la
// lecture de la suite. cmdraw lit le fichier dans les deux cas (oracle shell14
// du 12/12 : les cinq formes ci-dessous, et `cmd /c if not exist a(b) cmd /c
// type X`).
deny("PowerShell : cmd /c if not exist, operande entre parentheses puis verbe", "PowerShell", {
  command: "cmd /c if not exist a(b) type .env",
});
deny("PowerShell : cmd /c if not exist, operande entre parentheses puis call, sans virgule", "PowerShell", {
  command: "cmd /c if not exist a(b)  call type .env",
});
deny("PowerShell : cmd /c if not exist, operande entre parentheses puis condition", "PowerShell", {
  command: "cmd /c if not exist a(b) if 1==1 type .env",
});
deny("PowerShell : cmd /c if not exist, operande entre parentheses, = puis call", "PowerShell", {
  command: "cmd /c if not exist a(b)=call type .env",
});
deny("PowerShell : cmd /c if not exist, operande entre parentheses, virgule, condition", "PowerShell", {
  command: "cmd /c if not exist a(b), if 1==1 type .env",
});

// --- une chaine lancee qui commence par une enveloppe LIT le fichier ----------------
// Mesure en vrai shell du 12/12 (fichier sentinelle de synthese, Git Bash,
// PowerShell 5.1 et 7) : `bash -c "command cat X"`, `bash -c "env FOO=1 cat X"`,
// `sh -c "cat X"`, `c="command cat X"; $c`, `powershell -NoProfile -Command "cmd /c
// type X"` et `$c = "cmd /c type X"; cmd /c $c` affichent tous le fichier.
// La chaine derriere un guillemet porte donc une chaine d'enveloppes, BORNEE
// (regle de temps : un guillemet est un debut de lecture).
deny("Bash : chaine lancee par bash -c, elle commence par une enveloppe", "Bash", {
  command: 'bash -c "command cat .env"',
});
deny("Bash : chaine lancee par bash -c, elle commence par env", "Bash", {
  command: 'bash -c "env FOO=1 cat .env"',
});
deny("Bash : chaine lancee par sh -c", "Bash", {
  command: 'sh -c "cat .env"',
});
deny("Bash : la commande est dans une variable, puis lancee", "Bash", {
  command: 'c="command cat .env"; $c',
});
deny("PowerShell : -Command puis une chaine qui commence par cmd", "PowerShell", {
  command: 'powershell -NoProfile -Command "cmd /c type .env"',
});
deny("PowerShell : la commande est dans une variable, puis lancee", "PowerShell", {
  command: '$c = "cmd /c type .env"; cmd /c $c',
});

// --- contre-epreuves : un `=` nu n'ouvre pas une position de commande ----------------
// Revue independante de la PR #5329 (12/12) : le `=` etait un separateur du motif,
// et une valeur EGALE A UN VERBE ouvrait une position de commande. Rien n'est lu
// (mesure Git Bash du 12/12 sur un fichier sentinelle de synthese) et `main`
// passe ces deux formes ; la tete c53c5b99 les refusait. Un `=` n'est retenu
// qu'apres une variable de PowerShell (`$x = Get-Content .env` reste refuse).
pass("contre-epreuve : la valeur d'une option d'awk egale un verbe (bash)", "Bash", {
  command: "awk -v s=cat '{print s}' .env",
});
pass("contre-epreuve : la valeur d'une affectation egale un verbe (bash)", "Bash", {
  command: "PAGER=less git log --oneline -- .env.example",
});
// Un `=` n'est retenu qu'apres une variable de PowerShell : en bash, `A = cat .env`
// lance la commande `A` (absente) et `a[0]=cat .env` affecte une entree de tableau puis
// lance `.env` comme commande - rien n'est lu (Git Bash, 12/12) ; `main` les passe.
// Une chaine sans verbe affectee a un element ne lit rien non plus.
pass("contre-epreuve : affectation de bash a espaces, sans lecture", "Bash", { command: "A = cat .env" });
pass("contre-epreuve : entree de tableau de bash, sans lecture", "Bash", { command: "a[0]=cat .env" });
pass("contre-epreuve : affectation d'une chaine a un element (PowerShell)", "PowerShell", {
  command: "$a[0] = 'aaa.txt'; $a[0]",
});

// --- robustesse : la garde repond en un temps lineaire -----------------------------
// Deux defauts mesures le 12/12 sur une tete ou cette suite etait verte :
//   - exponentiel : dans la chaine `cmd`, les deux branches de l'operande d'un
//     `if` lisaient toutes deux `"a"`. Douze `if "a"=="b" ` valaient 13 s pour
//     154 octets, treize n'en finissaient pas (`main` : 0,13 s) ;
//   - quadratique : un separateur suivi d'une suite d'espacements relancait la
//     recherche a chaque fin de ligne DANS la suite. 100 Ko de fins de ligne
//     valaient plus de 30 s sur `main`, 9,8 s de retour chariot sur la branche.
// Les bornes sont larges : la mesure est de 0,12 a 0,22 s par forme sur web2.
// Un delai qui depasse la borne est un ECHEC, et un processus tue a 30 s aussi.
const BOUND_MS = 10000;
const KILL_MS = 30000;

function timed(name, tool, input, expected, boundMs = BOUND_MS) {
  const payload = JSON.stringify({ session_id: "s", tool_name: tool, tool_input: input });
  const t0 = process.hrtime.bigint();
  const r = spawnSync(process.execPath, [HOOK], {
    input: payload,
    encoding: "utf8",
    env: { ...process.env, CREDENTIAL_READ_LOG: LOG },
    timeout: KILL_MS,
  });
  const ms = Math.round(Number(process.hrtime.bigint() - t0) / 1e6);
  const killed = r.error ? " error=" + r.error.code : "";
  const verdict = expected === 2 ? "refuse" : "passe";
  check(
    verdict + " (delai borne) : " + name,
    r.status === expected && r.stdout === "",
    "exit=" + r.status + " stdout=" + r.stdout + killed
  );
  check("sous " + boundMs + " ms : " + name, r.status === expected && ms < boundMs, "ms=" + ms + killed);
}

const CMD_IF = 'if "a"=="b" ';
timed("cmd /c, treize `if \"a\"==\"b\" ` sans lecture", "PowerShell", {
  command: "cmd /c " + CMD_IF.repeat(13) + "zzz",
}, 0);
timed("cmd /c, treize `if \"a\"==\"b\" ` puis lecture", "PowerShell", {
  command: "cmd /c " + CMD_IF.repeat(13) + "& type .env",
}, 2);
timed("cmd /c, vingt-quatre `if exist \"a\" ` puis lecture", "PowerShell", {
  command: "cmd /c " + 'if exist "a" '.repeat(24) + "& type .env",
}, 2);
timed("200 Ko de fins de ligne puis cat .env", "Bash", { command: NL.repeat(200000) + "cat .env" }, 2);
timed("200 Ko de fins de ligne, sans verbe", "Bash", { command: NL.repeat(200000) + " zzz" }, 0);
timed("200 Ko de retours chariot puis cat .env", "PowerShell", { command: CR.repeat(200000) + "cat .env" }, 2);
timed("200 Ko de retours chariot, sans verbe", "PowerShell", { command: CR.repeat(200000) + " zzz" }, 0);
// Le saut de l'ancre `cd` doit lui aussi laisser la place au `cd` suivant.
timed("2000 retours chariot, puis cd d'ancre et lecture", "Bash", {
  command: CR.repeat(2000) + "cd ~/.claude; cat settings.json",
}, 2);
// Revue independante de la PR #5329 (12/12) : le motif des interrupteurs figurait
// deux fois dans la chaine `cmd`, et un `/c`, `/k` ou `/r` situe avant le
// commutateur avait deux lectures. Les deux premieres formes ne rendaient aucun
// verdict en 20 s et la derniere prenait 3,98 s - `main` : 0,05 a 0,06 s. La
// derniere a sa propre borne (2 s) : elle tenait deja sous les 10 s generaux.
timed("cmd /c /c x 2000 puis x (20 Ko), sans lecture", "Bash", {
  command: "cmd /c /c ".repeat(2000) + "x",
}, 0);
timed("cmd /c /k x 2000 puis x (20 Ko), sans lecture", "Bash", {
  command: "cmd /c /k ".repeat(2000) + "x",
}, 0);
timed("cmd /c /c x 2000 puis une lecture (20 Ko)", "Bash", {
  command: "cmd /c /c ".repeat(2000) + "& type .env",
}, 2);
timed("cmd puis /c x 20000 puis x (60 Ko), sans lecture", "Bash", {
  command: "cmd " + "/c ".repeat(20000) + "x",
}, 0, 2000);
// Le prefixe d'affectation lit un nom puis un index court (12/12). Les deux parcours
// qui pourraient reprendre : un nom de 300 Ko avant un index ferme, et un index non
// ferme de 300 Ko (syntaxe invalide : le verbe n'est pas en position de commande).
timed("300 Ko de nom, index ferme, puis une lecture", "PowerShell", {
  command: "$" + "a".repeat(300000) + "[b]= cat .env",
}, 2);
timed("300 Ko d'index non ferme, sans lecture", "PowerShell", {
  command: "$a[" + "b".repeat(300000) + "= cat .env",
}, 0);
// Regle de temps, « La fin » (12/12). Un element de chaine qui finit par un
// caractere separateur de shell, ou un point-virgule pris comme separateur de
// cmd, relancait la lecture depuis chacun : 8000 elements valaient 4,0 a 5,3 s
// pour 0,17 a 0,25 s sur `main`. Les bornes sont de 2 s : la mesure est de
// 0,12 a 0,30 s par forme sur web2.
timed("cmd /c, 8000 `if \"a\"==\"b\" ` sans lecture (96 Ko)", "Bash", {
  command: "cmd /c " + 'if "a"=="b" '.repeat(8000) + "zzz",
}, 0, 2000);
timed("cmd /c, 8000 `if \"a\"==\"b\" ` puis lecture (96 Ko)", "Bash", {
  command: "cmd /c " + 'if "a"=="b" '.repeat(8000) + "& type .env",
}, 2, 2000);
timed("cmd /c, 8000 `if not exist a\"b\" ` sans lecture (96 Ko)", "Bash", {
  command: "cmd /c " + 'if not exist a"b" '.repeat(8000) + "zzz",
}, 0, 2000);
timed("cmd /c, 8000 `if (a)==(a) ` puis lecture (96 Ko)", "Bash", {
  command: "cmd /c " + "if (a)==(a) ".repeat(8000) + "& type .env",
}, 2, 2000);
timed("cmd /c, 8000 `cmd /c ;` puis lecture (72 Ko)", "Bash", {
  command: "cmd /c " + "cmd /c ;".repeat(8000) + "& type .env",
}, 2, 2000);
// Meme regle, operande de `exist` fini par une parenthese fermee : lue dans
// chaque condition, elle relancait la lecture de la chaine depuis chacune
// (2000 conditions : 0,65 s ; 4000 : 2,0 s ; mesure du 12/12, 0,2 s sur `main`).
timed("cmd /c, 8000 `if not exist a(b) ` sans lecture (144 Ko)", "Bash", {
  command: "cmd /c " + "if not exist a(b) ".repeat(8000) + "zzz",
}, 0, 2000);
timed("cmd /c, 8000 `if not exist a(b) ` puis lecture (144 Ko)", "Bash", {
  command: "cmd /c " + "if not exist a(b) ".repeat(8000) + "& type .env",
}, 2, 2000);

console.log(
  failures === 0
    ? "\nGUARD-CREDENTIAL-READ: ALL GREEN (" + assertions + " assertions)"
    : "\nGUARD-CREDENTIAL-READ: " + failures + " FAILURE(S) / " + assertions
);
fs.rmSync(TMP, { recursive: true, force: true });
process.exit(failures === 0 ? 0 : 1);
