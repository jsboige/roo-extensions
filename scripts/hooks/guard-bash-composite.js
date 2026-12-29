#!/usr/bin/env node
// guard-bash-composite — garde PreToolUse anti gel silencieux des Bash composees (#4243)
//
// Origine : incidents ai-01:CoursIA 15/10 (~1 h) et 17/10 (~16 h) — en bypass,
// une commande composee qui fait un `cd` hors du repertoire de travail AVEC un
// `rm` sur un chemin dans la MEME commande declenche une attente d'approbation
// SILENCIEUSE : l'agent ne sait pas qu'il attend, le cron suivant ne debloque
// pas, la lane est gelee. 2-3 agents/jour perdus (priorite user 18/10).
//
// Contrat (modeles sur guard-pdf-read, #3579) :
//   - stdin   : le payload JSON du PreToolUse (tool_name / tool_input.command)
//   - stdout  : rien, sauf le JSON de l'AVERTISSEMENT (volet 2 ci-dessous)
//   - stderr  : le motif du refus + la reecriture attendue (remonte au modele)
//   - exit 2  : REFUS si commande composee contenant a la fois un `cd <cible>`
//               (cible != ".") et un `rm` portant un chemin
//   - exit 0  : laisser passer — y compris sur erreur de parse (FAIL-OPEN :
//               un hook casse ne doit jamais couper l'outil)
//
// Deliberement conservateur (deny-wide) : la conjunction seule suffit au refus,
// sans resolution de cwd — `cd sous-dossier && rm x` est refuse aussi ; la
// reecriture (`git -C`, suppression isolee) est toujours disponible et le
// message la donne mot pour mot. Les faux negatifs d'une detection plus fine
// (quel cd est "hors cwd" ?) coutent des lanes gelees ; les faux positifs
// coutent une reecriture.
//
// Volet 2 — AVERTISSEMENT non bloquant : organe redirige dans `tail`/`head`
// (#4243, accord ai-01 02/12 : WARN seulement, jamais un refus).
// `<organe> | tail -N` rend le code de sortie de `tail`, pas celui de l'organe,
// et coupe la tete de sa sortie. 4 recidives mesurees sur web1 (derniere : c.868)
// alors que la lecon etait deja ecrite deux fois : la prose seule a echoue, comme
// pour cd+rm. Un hook qui sort en 0 n'est PAS entendu par stderr (invisible au
// modele) : le WARN passe par stdout, en JSON — exit 0 inchange, l'outil
// s'execute normalement :
//   {"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"..."}}
// Detection etroite (un WARN bruyant est un WARN ignore) : un pipeline dont une
// etape lance un organe (interprete / launcher) et dont une etape SUIVANTE est
// `tail` ou `head`. `git log | head -5`, `cat f | tail` ne declenchent rien.
// Quand le refus cd+rm s'applique, il est rendu seul : il prime sur le WARN.
//
// Câblage (detail : docs/harness/reference/bash-composite-guard.md) :
//   settings harness -> hooks.PreToolUse -> matcher "Bash"
//   -> command : node <repo>/scripts/hooks/guard-bash-composite.js
//
// Rollback : BASH_COMPOSITE_GUARD=0 desactive la garde (env, defaut actif).

const SEPARATORS = /(?:&&|\|\||;|\n|\|)/;

// Volet 2 : organes (interpretes / launchers) et coupeurs de sortie, par nom de
// commande (dernier segment du chemin, sans suffixe .exe/.cmd/.bat).
const ORGAN = /^(python\d*(\.\d+)*|py|powershell|pwsh|node|npx|npm|bash|sh)$/;
const TAILER = /^(tail|head)$/;
// Mots d'en-tete d'etape qui ne designent pas la commande.
const NOT_A_COMMAND = /^[A-Za-z_][A-Za-z0-9_]*=|^(then|do|else|time|exec|!)$/;

function hasCdOut(command) {
  const re = /(?:^|[\s;&|(])cd\s+([^\s;&|)\\]+)/g;
  let m;
  while ((m = re.exec(command)) !== null) {
    if (m[1] !== "." && m[1] !== "") return true;
  }
  return false;
}

function hasRmPath(command) {
  const re = /(?:^|[\s;&|(])rm\s+([^;&|\n]*)/g;
  let m;
  while ((m = re.exec(command)) !== null) {
    const args = m[1].trim();
    if (args === "") continue;
    const nonOption = args.split(/\s+/).filter((a) => a !== "" && !a.startsWith("-"));
    if (nonOption.length > 0) return true;
  }
  return false;
}

// Decoupe la commande en segments et separateurs. `||`, `&&`, `;` et le saut de
// ligne separent ; `|` et `|&` sont des tubes. Ce qui est entre guillemets est
// recopie tel quel : une string n'est pas une commande.
function tokenize(command) {
  const out = [];
  let cur = "";
  const cut = (pipe) => {
    out.push({ seg: cur });
    cur = "";
    out.push({ pipe });
  };
  for (let i = 0; i < command.length; i += 1) {
    const c = command[i];
    if (c === "'" || c === '"') {
      cur += c;
      i += 1;
      while (i < command.length) {
        cur += command[i];
        if (command[i] === "\\" && c === '"' && i + 1 < command.length) {
          i += 1;
          cur += command[i];
        } else if (command[i] === c) {
          break;
        }
        i += 1;
      }
    } else if (c === "\\" && i + 1 < command.length) {
      cur += c + command[i + 1];
      i += 1;
    } else if (c === ";" || c === "\n") {
      cut(false);
    } else if (c === "&") {
      if (command[i + 1] === "&") {
        cut(false);
        i += 1;
      } else {
        cur += c;
      }
    } else if (c === "|" && command[i + 1] === "|") {
      cut(false);
      i += 1;
    } else if (c === "|") {
      cut(true);
      if (command[i + 1] === "&") i += 1;
    } else {
      cur += c;
    }
  }
  out.push({ seg: cur });
  return out;
}

// Chaque pipeline = la liste de ses etapes, dans l'ordre. Les segments relies
// par un tube forment un pipeline ; un pipeline d'une seule etape n'a pas de tube.
function pipelines(command) {
  const res = [];
  let cur = [];
  for (const item of tokenize(command)) {
    if (item.pipe) continue;
    if (item.pipe === false) {
      if (cur.length > 1) res.push(cur);
      cur = [];
      continue;
    }
    cur.push(item.seg);
  }
  if (cur.length > 1) res.push(cur);
  return res;
}

// Nom de la commande d'une etape (dernier segment du chemin, minuscules, sans
// suffixe .exe/.cmd/.bat). Les prefixes VAR=valeur et les mots-cles d'en-tete
// (`do`, `then`...) sont sautes ; etape vide -> "".
function headWord(stage) {
  const words = stage.trim().split(/\s+/);
  let k = 0;
  while (k < words.length) {
    const w = words[k];
    k += 1;
    if (!w || NOT_A_COMMAND.test(w)) continue;
    return w
      .replace(/^["']+|["']+$/g, "")
      .replace(/^[({]+/, "")
      .replace(/[)}]+$/, "")
      .replace(/\\/g, "/")
      .split("/")
      .pop()
      .toLowerCase()
      .replace(/\.(exe|cmd|bat)$/, "");
  }
  return "";
}

function organPipedToTail(command) {
  for (const stages of pipelines(command)) {
    for (let i = 0; i < stages.length; i += 1) {
      if (!ORGAN.test(headWord(stages[i]))) continue;
      for (let j = i + 1; j < stages.length; j += 1) {
        if (TAILER.test(headWord(stages[j]))) return true;
      }
    }
  }
  return false;
}

function blockReason() {
  return [
    "guard-bash-composite (#4243) : commande composee `cd` + `rm` sur un chemin —",
    "cette forme declenche en bypass une attente d'approbation SILENCIEUSE qui gele la lane.",
    "Reecrire : `git -C <chemin> ...` au lieu de `cd` ; suppression en commande ISOLEE",
    "(jamais `rm` dans une commande composee). Worktree : delier d'abord les jonctions sous lui et verifier",
    "qu'il n'en reste aucune, puis `git worktree remove` — il suit une jonction et supprime sa cible.",
  ].join("\n");
}

function warnReason() {
  return [
    "guard-bash-composite (#4243) — avertissement, non bloquant : cette commande redirige un organe dans `tail` ou `head`.",
    "Le code de sortie rendu est alors celui de `tail`/`head`, pas celui de l'organe, et la tete de sa sortie est coupee.",
    "Reecriture : sortie de l'organe dans un fichier, puis lecture du code de sortie —",
    '`<organe> > fichier 2>&1; echo "exit=$?" >> fichier`, puis lire le fichier.',
  ].join("\n");
}

let d = "";
process.stdin.on("data", (c) => (d += c));
process.stdin.on("end", () => {
  try {
    if (process.env.BASH_COMPOSITE_GUARD === "0") process.exit(0);
    const payload = JSON.parse(d) || {};
    if (payload.tool_name !== "Bash") process.exit(0);
    const command = String((payload.tool_input || {}).command || "");
    if (!SEPARATORS.test(command)) process.exit(0); // commande simple : jamais bloquee
    if (hasCdOut(command) && hasRmPath(command)) {
      process.stderr.write(blockReason());
      process.exit(2);
    }
    if (organPipedToTail(command)) {
      process.stdout.write(
        JSON.stringify({
          hookSpecificOutput: {
            hookEventName: "PreToolUse",
            additionalContext: warnReason(),
          },
        })
      );
    }
    process.exit(0);
  } catch (e) {
    // FAIL-OPEN : payload illisible = laisser passer.
    process.exit(0);
  }
});
