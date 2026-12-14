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

// --- #5323 : trois familles de contournement (revue de rx#5317, 11/12) ---
//
// 1. UN `cd` COUPE PAR UNE CONTINUATION PERDAIT SON ANCRE. Sous bash,
//    `c` + antislash + fin de ligne + `d ~/.claude && cat settings.json`
//    devient `cd ~/.claude && cat settings.json` et LIT le fichier ; la garde
//    ne lisait que le texte BRUT (deux jetons, `c` et `d`) et laissait passer
//    la cible, sans ligne au journal (mesure 12/12, ce siege : 5 formes a
//    exit 0 ; jouees en vrai shell Git Bash 5.2.37, les 8 formes de cette
//    famille LISENT le fichier, la 9e — un `cd` coupe qui vient APRES le
//    verbe — ne le lit pas).
deny("cd coupe : les lettres", "Bash", { command: "c" + BS + NL + "d ~/.claude && cat settings.json" });
deny("cd coupe : point-virgule", "Bash", { command: "c" + BS + NL + "d ~/.claude; cat settings.json" });
deny("cd coupe : l'argument", "Bash", { command: "cd ~/.clau" + BS + NL + "de && cat settings.json" });
// Témoin : cette forme était déjà refusée avant le correctif (l'argument brut
// `~/.claude/su\` porte encore l'ancre) ; elle reste pour garder la lecture
// `sub` en place de `su`.
deny("cd coupe : l'argument, sous-dossier", "Bash", { command: "cd ~/.claude/su" + BS + NL + "b && cat ../settings.json" });
deny("cd coupe : CRLF", "Bash", { command: "c" + BS + CRLF + "d ~/.claude && cat settings.json" });
deny("pushd coupe", "Bash", { command: "push" + BS + NL + "d ~/.claude && cat settings.json" });
// Effet assume, MESURE : sous PowerShell 5.1 et 7, le backtick n'assemble
// PAS le mot coupe (le parseur insere une espace : `Set-Locati on` est une
// commande inconnue, mesure 12/12 sur ce siege) — le shell ne lit donc rien.
// La garde refuse quand meme, comme les sur-refus backtick de #5287/#5291.
deny("EFFET ASSUME : PowerShell, Set-Location coupe", "PowerShell", { command: "Set-Locati`" + NL + "on ~/.claude; type settings.json" });
deny("cd coupe : dossier relatif resolu", "Bash", { command: "c" + BS + NL + "d ~/.claude/sub && cd .. && cat settings.json" });
// Contre-epreuve : un `cd` coupe vers un dossier ordinaire n'ancre rien.
pass("cd coupe : dossier ordinaire", "Bash", { command: "c" + BS + NL + "d /tmp && cat package.json" });
// Contre-epreuve : un `cd` coupe TARDIF ne doit pas ancrer un verbe
// ANTERIEUR. Douze continuations precedent le verbe : son index BRUT (30) est
// bien plus grand que l'index JOINT du `cd` (23). Un `cd` indexe sur le
// texte joint ancrerait a tort le `cat` qui le precede — le mutant qui
// remplace l'index brut par l'index joint meurt ici.
pass(
  "cd coupe posterieur : pas d'ancre en amont",
  "Bash",
  { command: "echo a" + (BS + NL).repeat(12) + ";cat settings.json;c" + BS + NL + "d ~/.claude" }
);

// 2. UNE REDIRECTION COLLEE AU VERBE. La regarde du verbe n'avait pas de
//    `<` : `cat<.env` (le nom devient l'entree standard du verbe) passait.
deny("redirection collee : sans espace", "Bash", { command: "cat<.env" });
deny("redirection collee : avec espace", "Bash", { command: "cat< .env" });
deny("redirection collee : chemin absolu", "Bash", { command: "cat</tmp/x/.env" });
deny("redirection collee : cible ancree par un cd", "Bash", { command: "cd ~/.claude && cat<settings.json" });
deny("redirection collee : verbe coupe", "Bash", { command: "ca" + BS + NL + "t<.env" });
deny("redirection collee : head", "Bash", { command: "head<.env" });
deny("redirection collee : type (PowerShell)", "PowerShell", { command: "type<.env" });
// Contre-epreuves : la garde ne doit pas devenir deny-total.
pass("redirection collee : fichier ordinaire", "Bash", { command: "cat<package.json" });
pass("redirection collee : comparaison, pas une redirection", "Bash", { command: "echo 1<2" });
// La garde porte sur la LECTURE : `cat>.env` n'affiche rien (il ecrase le
// fichier) — la forme n'est pas couverte, mesure et assumee.
pass("redirection de SORTIE : ne lit pas", "Bash", { command: "cat>.env" });
// Effet assume, MESURE : sous PowerShell `<` est un operateur reserve
// (erreur de syntaxe, fichier non lu) — la garde refuse la forme quand meme,
// comme les autres sur-refus.
deny("EFFET ASSUME : PowerShell, redirection collee", "PowerShell", { command: "cat<.env" });

// 3. LE PREFIXE DE CHEMIN BACKTRACKEAIT EXPONENTIELLEMENT. La classe
//    `[\w.:+~\-]` contenait l'antislash, qui est aussi dans `[\\/]` : une suite
//    de N antislashs se repartissait de 2^(N-1) facons (mesure 12/12, ce siege
//    : 20 antislashs 9 ms, 24 → 150 ms, 28 → 2,6 s ; 16,8 s sur ai-01).
//    Le prefixe n'accepte plus l'antislash : la repartition est unique, le
//    temps lineaire. La borne est sur le TEMPS, pas sur le verdict — un
//    mutant qui restaure l'antislash met 2,6 s a 28 antislashs et meurt ici.
//    Mesure en processus (le hook exporte `scanCommand`) : le spawn du hook
//    (~50 ms de demarrage node) rendrait une borne de 100 ms inexploitable.
const LADDER = [16, 20, 24, 28, 64];
const BOUND_MS = 100;
function ladderMs(n, shape) {
  const cmd = shape === "prefixe" ? "C:" + BS.repeat(n) + " cat .env" : "; " + BS.repeat(n) + " echo x";
  let best = Infinity;
  for (let k = 0; k < 3; k++) {
    const t0 = process.hrtime.bigint();
    GUARD.scanCommand(cmd);
    const ms = Number(process.hrtime.bigint() - t0) / 1e6;
    if (ms < best) best = ms;
  }
  return best;
}
for (const n of LADDER) {
  const msSep = ladderMs(n, "separateur");
  const msPre = ladderMs(n, "prefixe");
  check(
    "temps : " + n + " antislashs sous " + BOUND_MS + " ms",
    msSep < BOUND_MS && msPre < BOUND_MS,
    "separateur=" + msSep.toFixed(1) + " ms prefixe=" + msPre.toFixed(1) + " ms"
  );
  if (msSep >= BOUND_MS || msPre >= BOUND_MS) break; // arret : le mutant ne fait pas tourner l'echelle
}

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
