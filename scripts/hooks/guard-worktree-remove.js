#!/usr/bin/env node
// guard-worktree-remove — garde PreToolUse anti destruction hors worktree (#5964)
//
// Origine : trois incidents mesures sur cette lane (05/10, 29/09 cote ai-01,
// 29/12 cote po-2024). `git worktree remove` SUIT une jonction et supprime
// l'arbre CIBLE : le lien de workspace npm (`node_modules/roo-state-manager`
// -> `servers/roo-state-manager`) a fait disparaitre 154 fichiers suivis du
// clone principal, son `.env` et son `build-current`. La regle est deja
// ecrite (`.claude/rules/worktree-lifecycle.md`, v1.5.0 : « Jonction =
// frontiere ») ; ce hook l'APPLIQUE, il n'ajoute aucune regle.
//
// Contrat (meme forme que guard-bash-composite, #4243) :
//   - stdin   : le payload JSON du PreToolUse (tool_name / tool_input.command / cwd)
//   - stdout  : rien, sauf le JSON de l'AVERTISSEMENT (non bloquant)
//   - stderr  : le motif du refus + la reecriture attendue
//   - exit 2  : REFUS quand un lien (jonction ou lien symbolique) existe sous
//               la cible du `git worktree remove`, ou quand la recherche n'a
//               pas abouti
//   - exit 0  : laisser passer — y compris sur erreur de parse (FAIL-OPEN :
//               un hook casse ne doit jamais couper l'outil)
//
// Les quatre cas (criteres d'acceptation de #5964) :
//   1. lien present sous la cible   -> REFUS, les premiers liens sont nommes
//   2. aucun lien                   -> PASS, avec `--force` ou sans
//   3. recherche NON ABOUTIE (temps) -> REFUS par prudence : l'absence de lien
//                                      n'est pas prouvee ; le message porte la
//                                      commande qui verifie a la main
//   4. cible ILLISIBLE depuis la commande (variable, substitution) -> PASS
//      avec AVERTISSEMENT, jamais un refus
//
// La recherche est bornee en temps et ne suit JAMAIS un lien : un lien trouve
// est signale, pas traverse.
//
// Limites connues :
//   - un retrait lance depuis un FICHIER de script (`powershell -File x.ps1`)
//     est invisible depuis la commande ; la garde ne dit alors rien.
//   - une COMMANDE CONSTRUITE par une substitution (`$(...)` ou des accents
//     graves) n'est pas lue du tout : ni refus, ni avertissement (mesure du
//     30/12). Attention a la distinction : le cas 4 (ci-dessus) porte sur la
//     CIBLE illisible -- variable, substitution DANS la cible -- et la garde
//     y avertit ; ici c'est la commande entiere qui est produite par la
//     substitution, la garde ne voit meme pas le `git`.
//
// Câblage (detail : docs/harness/reference/worktree-remove-guard.md) :
//   settings harness -> hooks.PreToolUse -> matcher "Bash|PowerShell"
//   -> command : node <repo>/scripts/hooks/guard-worktree-remove.js
//
// Rollback : WORKTREE_REMOVE_GUARD=0 desactive la garde (env, defaut actif).

const fs = require("fs");
const path = require("path");

const DEFAULT_BUDGET_MS = 10000;
const MAX_LINKS_NAMED = 5;
const IS_WIN = process.platform === "win32";

// Budget de recherche, borne haute : au-dela on refuse par prudence (cas 3).
// Surchargeable par l'environnement (tests, machine lente). Valeur invalide
// -> defaut : un budget NaN ne bornerait rien.
function budgetMs() {
  const raw = process.env.WORKTREE_REMOVE_GUARD_BUDGET_MS;
  if (raw === undefined || raw === "") return DEFAULT_BUDGET_MS;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : DEFAULT_BUDGET_MS;
}

// --- Lecture de la commande ------------------------------------------------

// Decoupe une commande en segments separes par `;`, `&&`, `||`, `|` ou un
// saut de ligne. Ce qui est entre guillemets n'est pas un separateur.
function segments(command) {
  const out = [];
  let cur = "";
  let quote = null;
  for (let i = 0; i < command.length; i += 1) {
    const c = command[i];
    if (quote) {
      cur += c;
      if (c === "\\" && quote === '"' && i + 1 < command.length) {
        cur += command[i + 1];
        i += 1;
      } else if (c === quote) {
        quote = null;
      }
    } else if (c === "'" || c === '"') {
      quote = c;
      cur += c;
    } else if (c === ";" || c === "\n" || c === "|") {
      out.push(cur);
      cur = "";
      if (c === "|" && command[i + 1] === "|") i += 1;
    } else if (c === "&") {
      if (command[i + 1] === "&") {
        out.push(cur);
        cur = "";
        i += 1;
      } else {
        cur += c;
      }
    } else {
      cur += c;
    }
  }
  out.push(cur);
  return out.filter((s) => s.trim() !== "");
}

// Decoupe un segment en mots, en retirant les guillemets. Hors guillemets un
// antislash n'echappe que l'espace, le guillemet, `$` et lui-meme : un chemin
// Windows `D:\Dev\x` reste intact.
function words(segment) {
  const out = [];
  let cur = "";
  let has = false;
  let quote = null;
  const flush = () => {
    if (has) out.push(cur);
    cur = "";
    has = false;
  };
  for (let i = 0; i < segment.length; i += 1) {
    const c = segment[i];
    if (quote) {
      if (c === "\\" && quote === '"' && i + 1 < segment.length && '"\\$`'.includes(segment[i + 1])) {
        cur += segment[i + 1];
        i += 1;
      } else if (c === quote) {
        quote = null;
      } else {
        cur += c;
      }
    } else if (c === "'" || c === '"') {
      quote = c;
      has = true;
    } else if (c === "\\" && i + 1 < segment.length && ' "\\$`'.includes(segment[i + 1])) {
      cur += segment[i + 1];
      has = true;
      i += 1;
    } else if (/\s/.test(c)) {
      flush();
    } else {
      cur += c;
      has = true;
    }
  }
  flush();
  return out;
}

// Nom de commande d'un mot : dernier segment du chemin, minuscules, sans
// suffixe .exe/.cmd/.bat.
function commandName(word) {
  return word
    .replace(/\\/g, "/")
    .split("/")
    .pop()
    .toLowerCase()
    .replace(/\.(exe|cmd|bat)$/, "");
}

// Mots de tete qui ne designent pas la commande (`VAR=valeur`, `then`, ...).
const NOISE = /^(?:[A-Za-z_][A-Za-z0-9_]*=.*|then|do|else|elif|fi|done|time|exec|!|&|\(|\{)$/;
// Enveloppes transparentes : la commande veritable vient apres.
const WRAPPERS = /^(?:env|sudo|command|nohup)$/;
// Options d'enveloppe qui consomment la valeur qui les suit (`sudo -u root`).
const WRAPPER_VALUE_OPTIONS = new Set(["-u", "--user", "-g", "--group"]);
// Un interpreteur suivi d'une chaine de commande inline : on regarde DEDANS.
const INTERPRETERS = /^(?:bash|sh|zsh|powershell|pwsh|cmd)$/;
// `-c`, `-lc`, `-ic` (bash), `-Command`, `-CommandWithArgs` (pwsh), `/c` (cmd).
const INLINE_FLAG = /^(?:-[a-zA-Z]*c|-command|-commandwithargs|\/c)$/i;
// Options de `git` qui consomment la valeur qui les suit.
const GIT_VALUE_OPTIONS = new Set([
  "-C",
  "--exec-path",
  "--git-dir",
  "--work-tree",
  "--namespace",
  "--super-prefix",
  "--config-env",
]);
// Une redirection (`2>/dev/null`, `>> log`, `> out`) : ni option ni cible.
const REDIRECTION = /^\d*[<>]/;

// Une cible qui n'est pas lisible telle quelle : variable, substitution,
// jokers, home, sous-expression. Jamais un refus sur ces formes (cas 4).
const NOT_LITERAL = /[$%`~*?\[\]{}()]/;

// Cherche les invocations `git worktree remove <cible>` d'une commande.
// Retourne pour chacune la cible ecrite, son litteral, et le repertoire de
// reference donne par `git -C <rep>` (null sinon).
function findRemovals(command, depth) {
  const found = [];
  for (const seg of segments(command)) {
    const ws = words(seg);
    let i = 0;
    while (i < ws.length && NOISE.test(ws[i])) i += 1;
    if (i >= ws.length) continue;
    let head = commandName(ws[i]);

    if (INTERPRETERS.test(head)) {
      if (depth >= 2) continue; // `bash -c "bash -c ..."` : pas de recursion
      for (let k = i + 1; k < ws.length; k += 1) {
        if (INLINE_FLAG.test(ws[k]) && ws[k + 1]) {
          found.push(...findRemovals(ws[k + 1], depth + 1));
          break;
        }
      }
      continue;
    }
    while (WRAPPERS.test(head) && i < ws.length) {
      i += 1;
      while (i < ws.length) {
        if (NOISE.test(ws[i])) {
          i += 1;
          continue;
        }
        if (WRAPPER_VALUE_OPTIONS.has(ws[i])) {
          i += 2;
          continue;
        }
        if (ws[i].startsWith("-")) {
          i += 1;
          continue;
        }
        break;
      }
      if (i < ws.length) head = commandName(ws[i]);
    }
    if (i >= ws.length || commandName(ws[i]) !== "git") continue;

    // Options globales de git, jusqu'a la sous-commande.
    let base = null;
    let baseLiteral = true;
    let j = i + 1;
    while (j < ws.length && ws[j].startsWith("-")) {
      const w = ws[j];
      if (w === "-C" || GIT_VALUE_OPTIONS.has(w)) {
        if (w === "-C" && ws[j + 1]) {
          base = ws[j + 1];
          baseLiteral = !NOT_LITERAL.test(base);
        }
        j += 2;
      } else if (w.startsWith("-C") && w.length > 2) {
        base = w.slice(2);
        baseLiteral = !NOT_LITERAL.test(base);
        j += 1;
      } else if (w === "-c" || w.startsWith("-c")) {
        j += w === "-c" ? 2 : 1;
      } else {
        j += 1;
      }
    }
    if (ws[j] !== "worktree" || ws[j + 1] !== "remove") continue;

    // Arguments de `remove` : options et redirections ecartees, premier mot
    // restant = la cible.
    let target = null;
    for (let k = j + 2; k < ws.length; k += 1) {
      const w = ws[k];
      if (w.startsWith("-")) continue; // -f / --force : sans effet sur les liens
      if (REDIRECTION.test(w)) {
        if (/^\d*[<>]$/.test(w)) k += 1; // `> log` : le nom du fichier suit
        continue;
      }
      target = w;
      break;
    }
    if (target !== null) {
      found.push({ target, literal: !NOT_LITERAL.test(target) && baseLiteral, base });
    }
  }
  return found;
}

// --- Resolution de la cible ------------------------------------------------

// Un chemin `/d/Dev/x` (forme git-bash) devient `D:/Dev/x` : sous Windows,
// Node ne comprend pas la forme MSYS.
function fromMsys(p) {
  if (!IS_WIN) return p;
  const m = /^\/([A-Za-z])(\/.*)?$/.exec(p);
  return m ? m[1].toUpperCase() + ":" + (m[2] || "/") : p;
}

// Rend une cible litterale absolue, ou null quand elle ne peut pas l'etre
// (chemin absolu que Node ne sait pas resoudre sur cette plateforme).
function resolveTarget(removal, cwd) {
  let t = fromMsys(removal.target);
  if (!path.isAbsolute(t)) {
    const b = removal.base ? path.resolve(cwd, fromMsys(removal.base)) : cwd;
    if (!b) return null;
    t = path.resolve(b, t);
  }
  // Sous Windows, un chemin absolu qui n'est pas une lettre de lecteur
  // (`/tmp/x`, `/mnt/...`) n'a pas de traduction connue.
  if (IS_WIN && !/^[A-Za-z]:[\\/]/.test(path.resolve(t))) return null;
  return path.resolve(t);
}

// --- Recherche des liens ---------------------------------------------------

// Parcours l'arbre en largeur, SANS suivre les liens. `lstat` rapporte une
// jonction et un lien symbolique comme lien sous Windows (mesure 29/12).
// Retourne { links, timedOut, visited }.
function findLinks(root, deadline) {
  const links = [];
  const queue = [root];
  let cursor = 0;
  let timedOut = false;
  let visited = 0;
  while (cursor < queue.length) {
    if (Date.now() >= deadline) {
      timedOut = true;
      break;
    }
    const dir = queue[cursor];
    cursor += 1;
    visited += 1;
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch (e) {
      continue; // repertoire illisible : rien a en conclure ici
    }
    for (const ent of entries) {
      const full = path.join(dir, ent.name);
      if (ent.isSymbolicLink()) {
        links.push(full); // signale, JAMAIS traverse
        continue;
      }
      if (ent.isDirectory() && ent.name !== ".git") queue.push(full);
    }
  }
  return { links, timedOut, visited };
}

// --- Messages ---------------------------------------------------------------

const RECOUNT = "Get-ChildItem -LiteralPath <cible> -Recurse -Force -Attributes ReparsePoint";

function blockLinks(target, links) {
  const shown = links.slice(0, MAX_LINKS_NAMED);
  const rest = links.length - shown.length;
  const lines = [
    "guard-worktree-remove (#5964) : REFUS — `git worktree remove " + target + "` alors que " +
      links.length + " lien(s) (jonction / lien symbolique) existe(nt) sous la cible.",
    "Premiers liens trouves :",
  ];
  shown.forEach((l, i) => lines.push("  " + (i + 1) + ". " + l));
  if (rest > 0) lines.push("  ... et " + rest + " autre(s).");
  lines.push(
    "`git worktree remove` SUIT un lien et supprime l'arbre CIBLE : le retrait detruit des fichiers hors du worktree",
    "(incident du 29/12 : 154 fichiers suivis du clone principal, son `.env` et son `build-current`).",
    "Reecriture attendue : delier d'abord les jonctions sous la cible et verifier qu'il n'en reste aucune,",
    "puis `git worktree remove` — il suit une jonction et supprime sa cible.",
    "  1. PowerShell : dot-sourcer `scripts/common/path-guards.ps1`, puis `Remove-ReparsePointsUnder -Path <cible>`.",
    "  2. Recompter : " + RECOUNT + " doit rendre 0.",
    "`--force` ne protege pas la cible liee."
  );
  return lines.join("\n");
}

function blockTimeout(target, budget) {
  return [
    "guard-worktree-remove (#5964) : REFUS PAR PRUDENCE — la recherche de liens sous `" + target +
      "` n'a pas abouti dans le temps imparti (" + budget + " ms).",
    "L'absence de lien n'est donc PAS prouvee, et `git worktree remove` SUIT un lien : il supprime l'arbre CIBLE.",
    "Verifier a la main avec la commande qui compte les liens, puis retirer :",
    "  PowerShell : " + RECOUNT.replace("<cible>", "'" + target + "'") +
      " | Select-Object -ExpandProperty FullName",
    "  git bash   : find '" + target + "' -type l",
    "Liste vide : le retrait est sur. Liste non vide : delier d'abord (`Remove-ReparsePointsUnder`,",
    "`scripts/common/path-guards.ps1`), recompter, puis `git worktree remove`.",
  ].join("\n");
}

function warnNotLiteral(target) {
  return [
    "guard-worktree-remove (#5964) — avertissement, non bloquant : la cible `" + target +
      "` n'est pas lisible telle quelle (variable, substitution ou jokers) ;",
    "la garde n'a pas pu chercher les liens sous elle. `git worktree remove` SUIT un lien et supprime l'arbre CIBLE.",
    "Reecriture : donner la cible en chemin litteral — la garde la mesure — ou verifier a la main : " + RECOUNT + ".",
  ].join("\n");
}

function warnNotEvaluated(target, err) {
  return [
    "guard-worktree-remove (#5964) — avertissement, non bloquant : la garde n'a pas pu evaluer les liens sous `" +
      target + "` (erreur interne : " + String((err && err.code) || (err && err.message) || err) + ").",
    "L'absence de lien n'est PAS prouvee, et `git worktree remove` SUIT un lien : il supprime l'arbre CIBLE.",
    "Verifier a la main avant de retirer : " + RECOUNT + ".",
  ].join("\n");
}

// --- Decision ---------------------------------------------------------------

// Retourne null (laisser passer, sans rien dire), ou { code, stderr, warn }.
// Un refus n'est jamais emis sur une cible que la garde n'a pas mesuree.
function decide(payload) {
  if (payload.tool_name !== "Bash" && payload.tool_name !== "PowerShell") return null;
  const command = String((payload.tool_input || {}).command || "");
  // Sortie rapide : la commande ne parle pas de retrait de worktree.
  if (!/\bworktree\b/i.test(command) || !/\bremove\b/i.test(command)) return null;

  const budget = budgetMs();
  const cwd = payload.cwd || process.cwd();
  let warn = null;
  for (const rem of findRemovals(command, 0)) {
    try {
      if (!rem.literal) {
        warn = warn || warnNotLiteral(rem.target);
        continue;
      }
      const resolved = resolveTarget(rem, cwd);
      if (resolved === null) {
        warn = warn || warnNotLiteral(rem.target);
        continue;
      }
      // La cible elle-meme est un lien.
      let st;
      try {
        st = fs.lstatSync(resolved);
      } catch (e) {
        continue; // cible absente : git refusera de son cote
      }
      if (st.isSymbolicLink()) return { code: 2, stderr: blockLinks(rem.target, [resolved]) };
      if (!st.isDirectory()) continue;

      const found = findLinks(resolved, Date.now() + budget);
      if (found.links.length > 0) return { code: 2, stderr: blockLinks(rem.target, found.links) };
      if (found.timedOut) return { code: 2, stderr: blockTimeout(rem.target, budget) };
    } catch (e) {
      // Erreur interne sur une cible IDENTIFIEE : un passage muet ferait
      // d'un bug de la garde une autorisation silencieuse. On ne bloque pas,
      // on ne se tait pas.
      warn = warn || warnNotEvaluated(rem.target, e);
    }
  }
  if (warn) return { code: 0, warn };
  return null;
}

let data = "";
process.stdin.on("data", (c) => (data += c));
process.stdin.on("end", () => {
  try {
    if (process.env.WORKTREE_REMOVE_GUARD === "0") process.exit(0);
    const verdict = decide(JSON.parse(data) || {});
    if (!verdict) process.exit(0);
    if (verdict.stderr) process.stderr.write(verdict.stderr + "\n");
    if (verdict.warn) {
      process.stdout.write(
        JSON.stringify({
          hookSpecificOutput: {
            hookEventName: "PreToolUse",
            additionalContext: verdict.warn,
          },
        })
      );
    }
    process.exit(verdict.code);
  } catch (e) {
    // FAIL-OPEN : payload illisible ou erreur interne = laisser passer.
    process.exit(0);
  }
});
