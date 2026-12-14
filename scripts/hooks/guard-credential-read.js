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

// Verbe d'affichage en position de commande : debut, apres un separateur shell
// (`|`, `;`, `&&`, `(`, `$(`, guillemet), apres une enveloppe (sudo, env) ou un
// prefixe de chemin (/usr/bin/, .\), avec ou sans .exe. head/tail/less/more/nl
// sont ajoutes a la liste de l'issue : ils impriment un fichier comme cat, sans
// eux la garde se contourne en changeant un mot (signale dans la PR).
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
//
// LE `<` EST DANS LA REGARDE (#5323) : `cat<cible` et `cat< cible` sont un
// VERBE SUIVI D'UNE REDIRECTION D'ENTREE — sous bash, `cat<.env` lit le
// fichier (le nom devient l'entree standard du verbe) ; la redirection collee
// au verbe n'etait pas dans la regarde, donc le verbe n'etait pas vu et la
// cible passait (mesure 12/12 sur ce siege : sortie 0 pour `cat<.env`,
// `cat< .env`, `cat</tmp/x/.env`). Le `<` ouvre la meme lecture que l'espace :
// c'est un separateur d'operande. Effet assume : sous PowerShell, `<` est un
// operateur reserve (erreur de syntaxe, fichier non lu) — la garde refuse la
// forme quand meme, comme les autres sur-refus.
//
// LE PREFIXE DE CHEMIN N'ACCEPTE PLUS L'ANTISLASH (#5323) : la classe
// `[\w.:+~\-]` contenait l'antislash, qui est aussi dans `[\\/]` — une suite
// de N antislashs se repartissait de 2^(N-1) facons, et l'expression
// backtrackait EXPONENTIELLEMENT : mesure 12/12 sur ce siege, 20 antislashs
// 9 ms, 24 → 150 ms, 28 → 2,6 s (doublement par antislash : 32 → ~45 s, 64
// → heures). L'ENSEMBLE DES CHAINES ACCEPTEES par le prefixe est INCHANGE
// (toute chaine finissant par un separateur de chemin) ; seule la
// repartition devient unique, donc le temps lineaire.
const VERB_RE = new RegExp(
  String.raw`(?:^|[|;&(\n\`"'$]|\$\()\s*(?:&\s*)?(?:(?:sudo|command|exec)\s+|env\s+(?:\w+=\S*\s+)*|\w+=\S*\s+|cmd(?:\.exe)?\s+(?:\/[a-z]\s+)*\/c\s+|powershell(?:\.exe)?\s+(?:-\w+\s+)*-command\s+)*(?:[\w.:+~\-]*[\\/])*(?:cat|type|gc|sls|strings|get-content|select-string|head|tail|less|more|nl)(?:\.exe)?(?=[\s"'\\\`(<|)]|$)`,
  "gi"
);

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
const CD_RE = /(?:^|[|;&(\n`])\s*(?:cd|pushd|set-location|sl)(?:\.exe)?\s+(?:"([^"]*)"|'([^']*)'|([^\s|;&<>()]+))/gi;

// Les `cd`/`pushd`/`Set-Location` de la commande, DANS L'ORDRE. Deux formes
// mesurees par Hermes le 03/12 22:49Z sur la tete `b5439973` demandent l'ordre
// et le dossier, pas seulement l'ancre :
//   - un operande relatif n'etait pas resolu contre le dossier du `cd`
//     (`cd ~/.claude && cat ./settings.json`, `cd ~/.claude/sub && cat ../settings.json`
//     restaient a exit 0), le produit des deux correctifs tombant entre les deux ;
//   - une ancre portee par un `cd` PRECEDE d'une sortie de dossier refusait a tort
//     (`cd ~/.claude && cd /tmp && cat settings.json` -> 2).
//
// Un `cd` COUPE PAR UNE CONTINUATION (#5323) : sous bash, `c` + antislash +
// fin de ligne + `d ~/.claude && cat settings.json` devient `cd ~/.claude &&
// cat settings.json` et LIT le fichier ; dans le texte brut il n'y a pas de
// `cd` (deux jetons `c` et `d`), l'ancre etait perdue et la cible passait
// sans ligne au journal (mesure 12/12 sur ce siege : 5 formes a exit 0). Meme
// perte quand l'ARGUMENT du `cd` est coupe (`cd ~/.clau` + continuation +
// `de`) : la passe brute lit `~/.clau`, sans ancre.
//
// Le `cd` est donc aussi lu sur le texte JOINT (continuations retirees), et
// une lecture jointe n'est retenue que si une continuation tombe DANS la
// zone reconnue — un `cd` intact est deja vu par la passe brute. La lecture
// jointe REMPLACE la lecture brute du meme `cd` (meme position dans le texte
// brut) : c'est la lecture du shell. La position est repliquee dans le texte
// brut, pour `cwdBefore`, qui compare des positions du texte brut.
function cdEvents(text) {
  const list = [];
  CD_RE.lastIndex = 0;
  let m;
  while ((m = CD_RE.exec(text)) !== null) {
    const arg = m[1] || m[2] || m[3] || "";
    if (!arg) continue;
    list.push({ index: m.index, arg, joined: false });
  }
  const { joined, map } = joinContinuations(text);
  if (joined !== text) {
    CD_RE.lastIndex = 0;
    while ((m = CD_RE.exec(joined)) !== null) {
      const arg = m[1] || m[2] || m[3] || "";
      if (!arg) continue;
      const jstart = m.index;
      const jend = jstart + m[0].length; // exclu
      let glued = false;
      for (let j = jstart + 1; j < jend; j++) {
        if (isGlue(map, j)) {
          glued = true;
          break;
        }
      }
      if (!glued) continue;
      list.push({ index: map[jstart], arg, joined: true });
    }
  }
  // Fusion par position : la lecture jointe remplace la lecture brute du meme
  // `cd` ; l'ordre de la commande est conserve (tri stable).
  const byIndex = new Map();
  for (const ev of list) {
    const seen = byIndex.get(ev.index);
    if (seen === undefined || (ev.joined && !seen.joined)) byIndex.set(ev.index, ev);
  }
  const out = [];
  let prevDir = null;
  for (const ev of Array.from(byIndex.values()).sort((a, b) => a.index - b.index)) {
    let dir = normalize(ev.arg).replace(/\/+$/, "");
    // Un argument relatif se resout contre le dossier du `cd` PRECEDENT, comme
    // le fait le shell : `cd ~/.claude/sub && cd .. && cat settings.json` lit
    // `~/.claude/settings.json`. Sans resolution, `cwdBefore` ne gardait que le
    // dernier `cd` (`..`, sans ancre) et la garde laissait passer, sans ligne
    // UNPARSED (revue ai-01 08:02Z sur la tete 18636b46).
    if (prevDir !== null && isRelative(dir)) dir = normalize(prevDir + "/" + dir).replace(/\/+$/, "");
    out.push({ index: ev.index, dir });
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
