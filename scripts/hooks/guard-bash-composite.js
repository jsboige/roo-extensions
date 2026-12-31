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
//   - exit 2  : REFUS — volet 1 : commande composee contenant a la fois un
//               `cd <cible>` (cible != ".") et un `rm` portant un chemin ;
//               volet 3 : commande composee dont une etape lance `rm <chemin>`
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
// Quand un refus s'applique, il est rendu seul : il prime sur le WARN.
//
// Volet 3 — REFUS : `rm` sur un chemin en position de commande dans une commande
// composee (#6033, decision ai-01 du 31/12 : refuser, et donner la reecriture).
// La regle 2 de shell-composite-discipline.md l'interdit depuis le 30/12 ; sans
// garde elle restait de la prose : la commande de #6033 (`rm <wt>/node_modules
// && … ; git worktree remove …`) est passee sans un mot. Le volet lit la lettre
// de la regle — avec ou sans `cd`.
// Position de commande = le mot qui nomme la commande d'une etape, d'un corps de
// substitution (`$(…)`, accents graves, `<(…)`) ou d'un groupe : apres les
// prefixes VAR=valeur, les mots-cles (`if`, `then`, `do`, `time`, `exec`, `!`)
// et, sous une enveloppe (`sudo`, `env`, `nice`, `xargs`, `timeout`… : table
// WRAPPER), ses options et leurs arguments. Le premier mot qui n'est ni `rm`
// ni une enveloppe est LA commande : un `rm` qui suit est un argument
// (`sudo echo rm -f x` passe).
// Ne sont PAS une commande : un texte entre guillemets (`bash -c "rm …"`,
// `docker exec … bash -c "rm …"`), le corps d'un here-document, un commentaire.
// Exception : le texte donne a `eval` est du shell, relu comme tel —
// `eval "rm -f x"` est refuse.
// `git rm` n'est pas `rm` : il passe dans les DEUX volets (#6033).
// Limites assumees, mesurees (sonde a 163 formes) : un `rm` lance par un fichier
// de script, sans chemin (`| xargs rm`), par un autre programme (`find … -exec`,
// `ssh`, `docker exec`, `npm exec`), dans une branche de `case`, derriere une
// variable (`${RM} -f x`, `eval "$CMD"`), sous une enveloppe hors table
// (`strace`) ou une option longue a argument separe (`sudo --user bob rm`) ;
// `cmd & rm x` (un `&` seul n'est pas un separateur compose) ; la fin d'une
// etape apres un guillemet non ferme.
// Le volet 1, lui, reste lu sur le texte brut : un here-document ou un commentaire
// qui porte `rm` est refuse des que la commande fait aussi un `cd`.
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
// Volet 3 : mots-cles qui precedent la commande dans la meme etape
// (`if rm -f x; then …`, `coproc rm -f x`).
const KEYWORD = /^(if|elif|while|until|coproc)$/;
// Volet 3 : enveloppes dont un argument est la commande lancee. La commande
// suit les options et les prefixes VAR=valeur. `value` : options courtes dont
// l'argument est un mot SEPARE (`sudo -u bob rm`, `nice -n 10 rm`,
// `xargs -n 1 rm`) ; `lead` : mots positionnels fixes avant la commande
// (`timeout 10 rm`). Une option longue ne consomme jamais le mot qui la suit.
// `eval` n'y est pas : ses arguments sont du texte de shell, relu comme tel
// (voir rmInCommandPosition).
const WRAPPER = {
  sudo: { value: "CDghpRrTtUu", lead: 0 },
  doas: { value: "uC", lead: 0 },
  env: { value: "uCS", lead: 0 },
  nice: { value: "n", lead: 0 },
  xargs: { value: "adEILnPs", lead: 0 },
  timeout: { value: "ksa", lead: 1 },
  watch: { value: "nex", lead: 0 },
  stdbuf: { value: "ioe", lead: 0 },
  setsid: { value: "", lead: 0 },
  command: { value: "", lead: 0 },
  builtin: { value: "", lead: 0 },
  nohup: { value: "", lead: 0 },
};
const isWrapper = (name) => Object.prototype.hasOwnProperty.call(WRAPPER, name);

function hasCdOut(command) {
  const re = /(?:^|[\s;&|(])cd\s+([^\s;&|)\\]+)/g;
  let m;
  while ((m = re.exec(command)) !== null) {
    if (m[1] !== "." && m[1] !== "") return true;
  }
  return false;
}

// Nom de commande d'un mot (valeur du mot, guillemets et echappements deja
// resolus) : antislash lu comme separateur de chemin (un chemin Windows entre
// guillemets doubles garde les siens), dernier segment, minuscules — sous
// Git Bash, `RM` est `rm` (mesure : `type RM` -> /usr/bin/RM) — sans fermante
// ni suffixe .exe/.cmd/.bat.
function commandName(word) {
  return word
    .replace(/\\/g, "/")
    .split("/")
    .pop()
    .toLowerCase()
    .replace(/[)}]+$/, "")
    .replace(/\.(exe|cmd|bat)$/, "");
}

// Les mots d'argument designent-ils une cible ? Ni option, ni sortie de
// redirection ; apres `--`, tout est une cible.
function namesTarget(words) {
  let operands = false;
  let skip = 0;
  for (const w of words) {
    if (skip > 0) {
      skip -= 1;
      continue;
    }
    if (operands) return true;
    if (w === "") continue;
    if (w === "--") {
      operands = true;
      continue;
    }
    if (w.startsWith("-")) continue;
    if (/^\d*[<>]$/.test(w)) {
      skip = 1;
      continue;
    }
    if (/^\d*[<>]/.test(w)) continue;
    return true;
  }
  return false;
}

// Volet 1 : un `rm` portant un chemin, lu sur le TEXTE BRUT, etape par etape.
// Les guillemets ne protegent pas — la cause de l'attente silencieuse n'est pas
// isolee (#4243), le volet reste deny-wide. Seule exception (#6033) : le mot
// `rm` nu d'une etape `git` est `git rm`, qui n'est pas `rm`.
function rmWordInStage(stage) {
  const words = stage.trim().split(/\s+/);
  let sawGit = false;
  for (let k = 0; k < words.length; k += 1) {
    const raw = words[k];
    if (sawGit && raw === "rm") continue;
    const bare = raw
      .replace(/^["']+|["']+$/g, "")
      .replace(/^\\+/, "")
      .replace(/^\$?[({]+/, "")
      .replace(/[)};,]+$/, "");
    if (bare === "git") sawGit = true;
    if (bare === "rm" && namesTarget(words.slice(k + 1))) return true;
  }
  return false;
}

// Les mots d'une etape, decoupes hors guillemets, resolus comme le fait bash :
// un texte entre guillemets reste un seul mot ; hors guillemets `\x` vaut `x`
// (`r\m` est `rm`) ; entre guillemets doubles, `\x` ne vaut `x` que devant
// `$ ` " \` et un saut de ligne ; entre guillemets simples, rien n'est resolu.
function wordsOf(text) {
  const words = [];
  let cur = "";
  let quote = "";
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (quote === "'") {
      if (c === "'") quote = "";
      else cur += c;
    } else if (c === "\\" && i + 1 < text.length) {
      if (text[i + 1] === "\n") i += 1;
      else if (quote === '"' && !/[$`"\\]/.test(text[i + 1])) cur += c + text[i + 1];
      else cur += text[i + 1];
      i += 1;
    } else if (quote !== "") {
      if (c === quote) quote = "";
      else cur += c;
    } else if (c === "'" || c === '"') {
      quote = c;
    } else if (/\s/.test(c)) {
      if (cur !== "") words.push(cur);
      cur = "";
    } else {
      cur += c;
    }
  }
  if (cur !== "") words.push(cur);
  return words;
}

// Index de la parenthese fermante de celle ouverte en `open` (echappements et
// guillemets sautes). Non fermee : la fin du texte.
function closingParen(text, open) {
  let depth = 0;
  for (let i = open; i < text.length; i += 1) {
    const c = text[i];
    if (c === "\\") {
      i += 1;
    } else if (c === "'" || c === '"') {
      while (i + 1 < text.length && text[i + 1] !== c) i += 1;
    } else if (c === "(") {
      depth += 1;
    } else if (c === ")") {
      depth -= 1;
      if (depth === 0) return i;
    }
  }
  return text.length;
}

// Les substitutions de commande d'un texte — `$( … )`, entre accents graves,
// `<( … )` et `>( … )` — : chacune est une commande lancee par l'etape, ou
// qu'elle se trouve (`echo $(rm -f x)`). Rend leurs corps ET le texte sans
// eux, chaque corps remplace par une espace : les mots de l'etape se lisent
// alors sans les leurs. L'arithmetique `$(( … ))` n'est pas une substitution.
// Entre guillemets simples rien n'est lu ; entre guillemets doubles, seulement
// `$(` et les accents graves.
function splitSubstitutions(text) {
  const bodies = [];
  let plain = "";
  let kept = 0; // debut du texte non encore recopie
  // Recopie [kept, start), puis [start, end) remplace par une espace quand un
  // corps est donne (l'arithmetique, elle, est recopiee telle quelle).
  const cut = (start, end, body) => {
    plain += body === undefined ? text.slice(kept, end) : `${text.slice(kept, start)} `;
    kept = end;
    if (body !== undefined) bodies.push(body);
  };
  let quote = "";
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (c === "\\" && quote !== "'") {
      i += 1;
    } else if (quote === "'") {
      if (c === "'") quote = "";
    } else if (quote !== "" && c === quote) {
      quote = "";
    } else if (quote === "" && (c === "'" || c === '"')) {
      quote = c;
    } else if (c === "`") {
      const end = text.indexOf("`", i + 1);
      const stop = end === -1 ? text.length : end;
      cut(i, stop + 1, text.slice(i + 1, stop));
      i = stop;
    } else if (c === "$" && text[i + 1] === "(") {
      const close = closingParen(text, i + 1);
      cut(i, close + 1, text[i + 2] === "(" ? undefined : text.slice(i + 2, close));
      i = close;
    } else if (quote === "" && (c === "<" || c === ">") && text[i + 1] === "(") {
      const close = closingParen(text, i + 1);
      cut(i, close + 1, text.slice(i + 2, close));
      i = close;
    }
  }
  plain += text.slice(Math.min(kept, text.length));
  return { bodies, plain };
}

// Volet 3 : l'etape lance `rm` sur un chemin — le mot est en position de commande.
// Trois etats : `head` (le mot de commande n'est pas atteint), `wrapped` (une
// enveloppe vient d'etre lue : la commande suit, apres ses options), `args` (le
// mot de commande est atteint : le reste est argument, un `rm` y est un mot).
// Toute substitution de commande est lue comme une etape a part entiere, et le
// texte donne a `eval` comme une etape a part entiere.
function rmInCommandPosition(stage) {
  const { bodies, plain } = splitSubstitutions(stage);
  for (const body of bodies) {
    if (stagesOf(shellText(body)).some(rmInCommandPosition)) return true;
  }
  const words = wordsOf(plain);
  let state = "head";
  let wrap = null; // la syntaxe de l'enveloppe lue (etat `wrapped`)
  let lead = 0; // mots positionnels restants avant la commande
  let value = 0; // mots restant consommes comme argument d'une option
  for (let k = 0; k < words.length; k += 1) {
    const word = words[k];
    if (state === "args") continue;
    if (value > 0) {
      value -= 1;
      continue;
    }
    if (/^\d*[<>]$/.test(word)) {
      value = 1; // redirection nue : le mot suivant est sa cible
      continue;
    }
    if (/^\d*[<>]/.test(word)) continue;
    if (NOT_A_COMMAND.test(word)) continue; // prefixe VAR=valeur, `then`, `time`…
    if (word.startsWith("-")) {
      // Option de l'enveloppe ; sous `time`/`exec`, option du mot-cle.
      const short = /^-([A-Za-z])(.*)$/.exec(word);
      if (state === "wrapped" && short && wrap.value.includes(short[1]) && short[2] === "") {
        value = 1;
      }
      continue;
    }
    if (state === "wrapped" && lead > 0) {
      lead -= 1;
      continue;
    }
    const group = word === "{" || word.startsWith("("); // `{` isole et `(` ouvrent un groupe
    const body = group ? word.slice(1) : word;
    if (KEYWORD.test(body)) continue;
    const name = commandName(body);
    if (name === "") continue;
    if (name === "rm") return namesTarget(words.slice(k + 1));
    if (name === "eval") {
      // Les arguments de `eval` sont du texte de shell, relu comme tel : le mot
      // de commande s'y lit apres une seconde interpretation (`eval "rm -f x"`).
      return stagesOf(shellText(words.slice(k + 1).join(" "))).some(rmInCommandPosition);
    }
    if (isWrapper(name)) {
      state = "wrapped";
      wrap = WRAPPER[name];
      lead = wrap.lead;
      continue;
    }
    state = "args"; // git compris : `git rm` n'est pas `rm`
  }
  return false;
}

// Le texte de la commande sans ce qui n'est pas une commande : les commentaires
// (hors guillemets) et le corps des here-documents. L'arithmetique `$(( … ))`
// est recopiee telle quelle : son `<<` n'ouvre pas un here-document.
function shellText(command) {
  const out = [];
  let pending = [];
  for (const line of command.split("\n")) {
    if (pending.length > 0) {
      out.push("");
      const { delimiter, dash } = pending[0];
      if (line === delimiter || (dash && line.replace(/^\t+/, "") === delimiter)) {
        pending.shift();
      }
      continue;
    }
    const scanned = scanLine(line.replace(/\r$/, ""));
    out.push(scanned.text);
    pending = scanned.hereDocs;
  }
  return out.join("\n");
}

function arithmeticEnd(line, start) {
  let depth = 0;
  for (let j = start; j < line.length; j += 1) {
    if (line[j] === "(") depth += 1;
    else if (line[j] === ")") {
      depth -= 1;
      if (depth === 0) return j + 1;
    }
  }
  return line.length;
}

function scanLine(line) {
  let text = "";
  const hereDocs = [];
  let i = 0;
  while (i < line.length) {
    const c = line[i];
    const arithmetic =
      (c === "$" && line[i + 1] === "(" && line[i + 2] === "(") || (c === "(" && line[i + 1] === "(");
    if (arithmetic) {
      const end = arithmeticEnd(line, i + (c === "$" ? 1 : 0));
      text += line.slice(i, end);
      i = end;
    } else if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < line.length && line[j] !== c) {
        if (line[j] === "\\" && c === '"' && j + 1 < line.length) j += 1;
        j += 1;
      }
      text += line.slice(i, Math.min(j + 1, line.length));
      i = j + 1;
    } else if (c === "\\" && i + 1 < line.length) {
      text += line.slice(i, i + 2);
      i += 2;
    } else if (c === "#" && (i === 0 || /[\s;&|()<>]/.test(line[i - 1]))) {
      break;
    } else if (c === "<" && line[i + 1] === "<" && !/[<=]/.test(line[i + 2] || "")) {
      let j = i + 2;
      const dash = line[j] === "-";
      if (dash) j += 1;
      while (line[j] === " " || line[j] === "\t") j += 1;
      let delimiter = "";
      while (j < line.length && !/[\s;&|<>()]/.test(line[j])) {
        if (line[j] === "'" || line[j] === '"') {
          const quote = line[j];
          j += 1;
          while (j < line.length && line[j] !== quote) {
            delimiter += line[j];
            j += 1;
          }
          j += 1;
        } else {
          delimiter += line[j];
          j += 1;
        }
      }
      if (delimiter !== "") hereDocs.push({ delimiter, dash });
      text += "<<";
      i = j;
    } else {
      text += c;
      i += 1;
    }
  }
  return { text, hereDocs };
}

// Les etapes d'un texte decoupe par tokenize (segments, hors separateurs).
function stagesOf(text) {
  return tokenize(text)
    .filter((item) => item.pipe === undefined)
    .map((item) => item.seg);
}

// Une commande composee : au moins un separateur (`|` et `|&` compris).
function isCompound(text) {
  return tokenize(text).some((item) => item.pipe === true || item.pipe === false);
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

function rmReason() {
  return [
    "guard-bash-composite (#6033) : `rm` sur un chemin en position de commande dans une commande composee —",
    "la regle 2 de shell-composite-discipline l'interdit : un `rm <chemin>` se lance seul.",
    "Reecrire : la suppression SEULE, en commande ISOLEE, sur des fichiers NOMMES (pas de `rm -rf`) ;",
    "`git -C <chemin> ...` au lieu de `cd`. Worktree : delier d'abord les jonctions sous lui et verifier",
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
    if (hasCdOut(command) && stagesOf(command).some(rmWordInStage)) {
      process.stderr.write(blockReason());
      process.exit(2);
    }
    // Volet 3 : le texte nettoye (sans commentaires ni corps de here-document)
    // dit si un `rm <chemin>` est lance en position de commande.
    const text = shellText(command);
    if (isCompound(text) && stagesOf(text).some(rmInCommandPosition)) {
      process.stderr.write(rmReason());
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
