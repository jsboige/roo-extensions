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
// `docker exec … bash -c "rm …"`), le corps d'un here-document (hormis ses
// substitutions, quand le delimiteur n'est pas quote : le corps est alors
// developpe par bash), un commentaire.
// Exception : le texte donne a `eval` est du shell, relu comme tel —
// `eval "rm -f x"` est refuse.
// `git rm` n'est pas `rm` : il passe dans les DEUX volets (#6033).
// Limites assumees, mesurees (sonde a 163 formes) : un `rm` lance par un fichier
// de script, par un autre programme (`find … -exec`, `ssh`, `docker exec`,
// `npm exec`), dans une branche de `case`, derriere une
// variable (`${RM} -f x`, `eval "$CMD"`), sous une enveloppe hors table
// (`strace`) ou une option longue a argument separe (`sudo --user bob rm`) ;
// `cmd & rm x` (un `&` seul n'est pas un separateur compose) ; la fin d'une
// etape apres un guillemet non ferme ; une substitution ecrite sur PLUSIEURS
// lignes dans le corps d'un here-document a delimiteur nu (`$(` puis `rm -rf
// y` puis `)`) ; `ls | xargs sudo rm` (le `sudo` est hors table d'enveloppe).
// Le volet 1, lui, reste lu sur le texte brut : un here-document ou un commentaire
// qui porte `rm` est refuse des que la commande fait aussi un `cd`.
//
// Deux faux refus corriges le 31/12 (revue independante de #6037) :
//   1. Le MOTIF d'une commande de recherche n'est pas une commande : `grep`,
//      `egrep`, `fgrep`, `rg` et `git grep` ne lancent pas leur premier
//      operande, elles le cherchent. `cd X && grep -nE 'rm -rf|trap' fichier`
//      cherchait le TEXTE `rm`. Rejeu d'ai-01 sur son siege (rapporte) : 65
//      commandes passees au refuse par le volet `cd`+`rm`, dont la plupart
//      cherchaient le texte `rm`. Seul le MOTIF est couvert (le premier
//      operande, ou l'argument de `-e`) ; les operandes suivants restent lus
//      comme avant. Les options de `git` a valeur separee (`-C <chemin>`,
//      `-c <expr>`) ne sont pas une sous-commande : `git -C repo grep` passe.
//   2. Un here-document ouvert DANS `"$( … "` est un here-document : son corps
//      est le message du commit, pas une commande. `git commit -m "$(cat
//      <<'EOF' … EOF)"` : le guillemet du message fermait celui de `-m`, et la
//      suite etait relue comme une commande (`; rm -f y`). Le volet 1, lui,
//      refuse encore cette forme des que la commande fait un `cd`.
//
// Revue ai-01 du 31/12 (sur #6047) : cinq trous (quatre de la garde, un de
// config-view), neuf defauts caches de son code. Les trous — des formes qui
// PASSAIENT et ne doivent pas :
//   3. Un here-STRING (`<<<mot`) n'est pas un here-document : lu comme `<<`, il
//      ouvrait un here-document et cachait la suite (`cat <<<EOF` puis
//      `rm -rf y`). Le mot qui suit `<<<` est une chaine, pas un corps.
//   4. Une commande APRES le marqueur de fin d'un here-document, dans une
//      substitution, est lancee : le marqueur de fin reste dans le texte relu,
//      sinon le corps avalait la suite (`git commit -m "$(cat <<'EOF' … EOF
//      rm -rf y …)"`).
//   5. La chaine ANSI-C (`$'…'`) est UNE donnee : l'antislash y echappe et le
//      guillemet echappe ne la ferme pas (`$'a\''`). Elle est desormais connue
//      partout ou une chaine est lue — sans quoi `grep $'a\'' f && rm -rf y`
//      passait.
//   6. La valeur d'une OPTION de recherche n'est pas le motif : `grep -A 3
//      'rm -rf'`, `grep -m 1 'rm -rf'`, `rg -g '*.sh' 'rm -rf'`, `rg -t sh
//      'rm -rf'`, `git grep -A 3 'rm -rf'` — la valeur est le contexte, le
//      motif vient apres. Tables d'options verifiees sur les binaires du siege
//      (GNU grep 3.0, ripgrep 14, git grep 2.51) ; seules les options a
//      argument OBLIGATOIRE y sont.
//   7. config-view.py : un nom publie doit etre un nom de fichier sur TOUS les
//      segments de son chemin (`--cle=dossier/VALEUR.js` publiait `valeur.js`),
//      et le mot qui suit une option longue en est l'argument (`--cle
//      VALEUR.js`) : une valeur ne se publie pas. Le docstring du module
//      portait `[\w.-]+` dans une chaine non brute : `SyntaxWarning` sur
//      Python 3.12+.
// Les neuf defauts injectes dans le code de #6047 que la suite ne voyait pas
// sont chacun contre-epreuves par une ligne de test (210 assertions) ; la
// preuve de mutation est dans la PR de ce correctif.
//
// Revue ai-01 du 01/01 (sur rx#6055, APPROUVEE) : six points, aucun bloquant.
// Les cinq FAUX REFUS ci-dessous sont corriges — ils etaient des refus a
// tort, sur des formes ou aucun `rm` n'est lance :
//   A. `$$'` n'est pas une chaine ANSI-C : `$$` est le PID, le guillemet qui
//      suit est ordinaire. Lu comme ANSI-C, la chaine avalait la suite.
//   B. `quotedEnd()` : la condition ANSI-C etait INVERSEE — sa branche ne
//      s'executait jamais, une chaine ANSI-C etait relue comme une chaine
//      ordinaire (`grep $'a\' rm -rf y' f` : le `rm` du motif etait lu).
//   C. `closingParen()` : le guillemet FERMANT d'une chaine, dans une
//      substitution, etait relu comme un guillemet OUVRANT — la substitution
//      alorsait la suite du texte (`$(cat "f") rm -rf y` : le `rm` passait ;
//      `x="$(cat "f") && rm -rf y"` : le `rm` etait refuse a tort).
//   D. La VALEUR d'une option n'est pas une commande : `grep -f rm f` cherche
//      dans le fichier `rm`, il ne le supprime pas. Les options COURTES
//      collees sont lues comme bash les lit (`-nA` = `-n -A`, valeur separee ;
//      `-A3` = valeur attachee) : `grep -nA 3 'rm -rf y' f` est un motif.
//   E. `git log --grep <motif>` cherche dans les messages : le motif n'est
//      pas une commande.
// Les trois DETECTIONS que la revue dit encore rater (point 6) sont corrigees
// ici — ce sont des suppressions REELLES que la garde laissait passer :
//   F. Sous `xargs`, les operandes du `rm` viennent de l'ENTREE STANDARD :
//      `cat liste | xargs rm` supprime les fichiers de la liste, sans qu'aucun
//      chemin soit ecrit. La limite « `| xargs rm` » est levee.
//   G. Le corps d'une SUBSTITUTION est un shell : `x="$(rm -rf y)"` supprime,
//      meme sans separateur dans la commande. Le `rm` qui est DANS le corps
//      d'une substitution est donc refuse sans separateur.
//   H. Le corps d'un here-document a delimiteur NON quote est DEVELOPPE par
//      bash : la substitution qu'il porte est lancee (`cat <<EOF` suivi de
//      `$(rm -rf y)`). Un delimiteur quote reste litteral.
//
// Revue ai-01 du 01/01 02:03Z (sur rx#6059, CHANGES_REQUESTED) : deux points,
// les deux mesures sur 1 319 540 commandes reelles (0 refus perdu, 6 refus
// nouveaux : 3 justes — `xargs … rm` — et 3 a tort).
//   I. OU est le `rm` decide : DANS le corps d'une substitution -> refus, meme
//      sans separateur (`rm -f "$(rm y)"` supprime) ; HORS substitution -> refus
//      seulement si la commande est composee. `rm -f "$(pwd)/a.txt"`,
//      `rm -r "$(cygpath -u "$TEMP")/dossier"` sont des `rm` ISOLEs : c'est la
//      forme que la regle demande, ils passent. Une substitution ne fait donc
//      plus une commande « composee ».
//   J. `<<\EOF` est un delimiteur QUOTE : l'antislash le protege comme
//      `<<'EOF'`, le corps du here-document est litteral.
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

// Le guillemet simple d'une chaine ANSI-C (`$'…'`) : le `$` qui le precede
// n'est pas echappe. dedans, l'antislash echappe le caractere suivant.
function isAnsiStart(text, i) {
  return (
    text[i] === "'" &&
    i > 0 &&
    text[i - 1] === "$" &&
    !(i > 1 && text[i - 2] === "\\") &&
    ansiStart(text, i - 1)
  );
}

// Le `$` d'une chaine ANSI-C (`$'…'`) : il n'est pas echappe. `$$` est le
// numero de processus : le guillemet qui le suit est ORDINAIRE (`x=$$'a'`
// lit le PID puis une chaine simple, pas une chaine ANSI-C). Le nombre de
// `$` consecutifs QUI PRECEDENT le guillemet decide : un nombre PAIR -> chaine
// ANSI-C, un nombre IMPAIR -> c'est le PID.
function ansiStart(text, i) {
  if (text[i] !== "$" || text[i + 1] !== "'") return false;
  if (i > 0 && text[i - 1] === "\\") return false;
  let dollars = 0;
  for (let j = i - 1; j >= 0 && text[j] === "$"; j -= 1) dollars += 1;
  return dollars % 2 === 0;
}

// Index du guillemet fermant la region qui commence au guillemet `i` (la
// fin du texte si elle n'est pas fermee). Un guillemet double et le guillemet
// simple d'une chaine ANSI-C resolvent l'antislash ; un guillemet simple
// ordinaire ne resout rien.
function quoteEnd(text, i) {
  const c = text[i];
  const ansi = c === "'" && isAnsiStart(text, i);
  let j = i + 1;
  while (j < text.length && text[j] !== c) {
    if (text[j] === "\\" && (ansi || c === '"') && j + 1 < text.length) j += 1;
    j += 1;
  }
  return j;
}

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
// Deuxieme exception (#6033, revue du 31/12) : le MOTIF d'une recherche et la
// VALEUR de ses options ne sont pas des commandes — voir `searchDataRanges`.
function rmWordInStage(stage) {
  const words = stage.trim().split(/\s+/);
  const data = searchDataRanges(words);
  let sawGit = false;
  for (let k = 0; k < words.length; k += 1) {
    const raw = words[k];
    if (data && covers(data.patterns, k)) continue;
    if (data && covers(data.values, k)) continue;
    if (sawGit && raw === "rm") continue;
    const bare = bareWord(raw);
    if (bare === "git") sawGit = true;
    if (bare === "rm" && namesTarget(words.slice(k + 1))) return true;
  }
  return false;
}

// Le mot brut d'index `k` est-il couvert par l'une des tranches `ranges` ?
function covers(ranges, k) {
  return ranges.some((range) => k >= range[0] && k < range[1]);
}

// Le mot BRUT, lu comme bash : guillemets et enveloppe otes.
function bareWord(word) {
  return word
    .replace(/^["']+|["']+$/g, "")
    .replace(/^\\+/, "")
    .replace(/^\$?[({]+/, "")
    .replace(/[)};,]+$/, "");
}

// Volet 1 : commandes dont le premier operande est un MOTIF de recherche, pas
// une commande : `grep`, `egrep`, `fgrep`, `rg` (et `git grep`). Elles ne
// lancent pas leur motif — elles le cherchent. Revue independante du 31/12
// (mesure d'ai-01 sur son siege, rapportee) : 65 commandes passees au refuse,
// dont la plupart, comme `cd X && grep -nE 'rm -rf|trap' fichier`.
const SEARCH = /^(e?grep|fgrep|rg)$/;

// Options de `git` qui prennent une valeur SEPAREE : leur valeur n'est pas une
// commande (`git -C <chemin> grep` : `<chemin>` n'est pas une sous-commande).
const GIT_VALUE_OPTS = new Set([
  "C",
  "c",
  "namespace",
  "exec-path",
  "git-dir",
  "work-tree",
]);

// Options d'une RECHERCHE dont la valeur est un mot SEPARE (`grep -A 3`,
// `rg -t sh`) : cette valeur n'est pas le MOTIF. Les listes sont celles des
// pages de manuel des outils (GNU grep 3.0, ripgrep 14, git grep) — verifiees
// sur les binaires de ce siege. Seules les options a argument OBLIGATOIRE y
// sont : une option a argument facultatif (`--open-files-in-pager[=pager]`,
// `--color[=when]`) peut se passer de valeur, et le mot qui suit serait alors
// le motif (revue ai-01 du 31/12, #6033).
const SEARCH_VALUE_OPTS = {
  grep: {
    short: "ABCdfm",
    long: "after-context before-context binary-files context devices directories file max-count",
  },
  rg: {
    short: "ABCEfgjmMrtT",
    long: "after-context before-context context encoding file glob iglob ignore-file max-columns max-count max-filesize path-separator pre-glob replace sort sortr threads type type-add type-clear",
  },
  "git grep": {
    short: "ABCfm",
    long: "after-context before-context context file max-count max-depth threads",
  },
};

// L'option courte `letter` de la recherche `tool` prend-elle une valeur
// separee ?
function searchOptionTakesValue(tool, letter) {
  const table = SEARCH_VALUE_OPTS[tool];
  return table !== undefined && table.short.includes(letter);
}

// L'option longue `name` de la recherche `tool` prend-elle une valeur separee ?
function searchLongOptionTakesValue(tool, name) {
  const table = SEARCH_VALUE_OPTS[tool];
  return table !== undefined && table.long.split(" ").includes(name);
}

// L'option `bare` prend-elle une valeur SEPAREE (le mot qui suit) ? Les
// options courtes collees sont lues comme bash les lit : `-nA` = `-n -A` (la
// valeur de `A` est le mot SUIVANT), `-A3` = `-A` avec la valeur ATTACHEE,
// `-An3` = `-A` avec la valeur attachee `n3`. La premiere lettre qui prend une
// valeur la consomme ; si l'amas continue apres elle, la valeur y est attachee
// (revue ai-01 du 31/12, #6033 : `grep -nA 3 'rm -rf y'`). Rend l'option
// trouvee (la lettre ou le nom long) ou null.
function optionTakesSeparateValue(bare, tool) {
  const long = /^--([A-Za-z][A-Za-z-]*)$/.exec(bare);
  if (long) return searchLongOptionTakesValue(tool, long[1]) ? long[1] : null;
  const short = /^-([A-Za-z]+)(.*)$/.exec(bare);
  if (!short) return null;
  const letters = short[1];
  const rest = short[2];
  for (let j = 0; j < letters.length; j += 1) {
    if (!searchOptionTakesValue(tool, letters[j])) continue;
    if (j < letters.length - 1) return null; // la valeur est attachee a l'amas
    return rest === "" ? letters[j] : null;
  }
  return null;
}

// Les mots bruts d'une etape qui sont des DONNEES, pas des commandes : le
// MOTIF d'une recherche (le texte cherche) et la VALEUR de ses options (un
// fichier de motifs, un compte, un motif de `git log --grep`). Un `rm` qui s'y
// trouve n'est pas lance : il est cherche, ou c'est un nom de fichier (revue
// ai-01 du 31/12, #6033 : `grep -f rm f`, `git log --grep 'rm -rf y'`).
// Rend `{ patterns, values }`, ou null (l'etape ne lance pas de recherche).
function searchDataRanges(words) {
  let sawGit = false;
  let wrap = null;
  let lead = 0;
  let value = 0;
  for (let k = 0; k < words.length; k += 1) {
    const bare = bareWord(words[k]);
    if (value > 0) {
      value -= 1;
      continue;
    }
    if (/^\d*[<>]$/.test(bare)) {
      value = 1; // redirection nue : le mot suivant est sa cible
      continue;
    }
    if (/^\d*[<>]/.test(bare)) continue;
    if (NOT_A_COMMAND.test(bare)) continue; // prefixe VAR=valeur, `then`, `time`…
    if (bare.startsWith("-")) {
      const short = /^-([A-Za-z])(.*)$/.exec(bare);
      if (wrap && short && wrap.value.includes(short[1]) && short[2] === "") {
        value = 1;
      } else if (sawGit) {
        // Option de `git` a valeur separee : `-C <chemin>`, `-c <expr>`,
        // `--namespace <nom>`… (la forme `--option=valeur` porte sa valeur).
        const long = /^--([A-Za-z][A-Za-z-]*)$/.exec(bare);
        const name = long ? long[1] : (short && short[2] === "" ? short[1] : null);
        if (name && GIT_VALUE_OPTS.has(name)) value = 1;
      }
      continue;
    }
    if (wrap && lead > 0) {
      lead -= 1;
      continue;
    }
    const name = commandName(bare);
    if (name === "") continue;
    if (KEYWORD.test(name)) continue;
    if (sawGit && name === "grep") return patternRanges(words, k + 1, "git grep");
    if (sawGit && name === "log") return gitLogRanges(words, k + 1);
    if (name === "git") {
      sawGit = true;
      continue;
    }
    if (SEARCH.test(name)) {
      return patternRanges(words, k + 1, name === "rg" ? "rg" : "grep");
    }
    if (isWrapper(name)) {
      wrap = WRAPPER[name];
      lead = wrap.lead;
      continue;
    }
    return null;
  }
  return null;
}

// `git log --grep <motif>` : le motif est cherche dans les messages de commit,
// il n'est pas lance (revue ai-01 du 31/12, #6033 : `git log --grep 'rm -rf
// y'` etait refuse a tort).
function gitLogRanges(words, from) {
  for (let k = from; k < words.length; k += 1) {
    const bare = bareWord(words[k]);
    if (bare === "--") return null; // fin des options : plus d'option a lire
    if (bare !== "--grep") continue;
    const end = quotedEnd(words, k + 1);
    return { patterns: [[k + 1, end]], values: [] };
  }
  return null;
}

// Le MOTIF d'une recherche : son premier operande (hors options et
// redirections), ou les arguments de `-e` (le premier operande est alors un
// fichier, pas un motif). Rend `{ patterns, values }` : la LISTE des [debut,
// fin) des mots bruts couverts par le MOTIF — un `rm` la-dedans est du TEXTE
// cherche, pas une commande — et la liste des mots qui sont la VALEUR d'une
// option (`grep -f rm f` : `rm` est le fichier de motifs, pas une commande).
function patternRanges(words, from, tool) {
  const ranges = [];
  const values = [];
  let k = from;
  let value = 0;
  let optionValue = false;
  let sawE = false;
  let sawFile = false;
  while (k < words.length) {
    const bare = bareWord(words[k]);
    if (value > 0) {
      if (optionValue) {
        // La valeur peut etre un texte entre guillemets : elle couvre
        // plusieurs mots bruts.
        const end = quotedEnd(words, k);
        values.push([k, end]);
        optionValue = false;
        value -= 1;
        k = end;
        continue;
      }
      value -= 1;
      k += 1;
      continue;
    }
    if (/^\d*[<>]$/.test(bare)) {
      value = 1;
      k += 1;
      continue;
    }
    if (/^\d*[<>]/.test(bare)) {
      k += 1;
      continue;
    }
    if (bare.startsWith("-")) {
      // `-e MOTIF` : le motif est l'argument de l'option.
      const short = /^-([A-Za-z])(.*)$/.exec(bare);
      const long = /^--([A-Za-z][A-Za-z-]*)$/.exec(bare);
      if ((short && short[1] === "e" && short[2] === "") || (long && long[1] === "regexp")) {
        // `-e MOTIF` : le motif est l'argument de l'option. On saute aussi
        // l'argument : sans cela, la boucle s'arreterait dessus et le motif
        // d'un `-e` SUIVANT (`grep -e 'a' -e 'x rm'`) ne serait pas lu.
        sawE = true;
        const end = quotedEnd(words, k + 1);
        ranges.push([k + 1, end]);
        k = end;
        continue;
      }
      // Option a valeur SEPAREE : sa valeur n'est ni le motif ni une
      // commande (`grep -A 3 'rm -rf'` : le `3` est le contexte ; `grep -f rm
      // f` : `rm` est le fichier de motifs).
      const opt = optionTakesSeparateValue(bare, tool);
      if (opt) {
        value = 1;
        optionValue = true;
        // `-f`/`--file` : le motif vient du fichier, les operandes sont des
        // FICHIERS — le premier n'est donc pas un motif.
        if (opt === "f" || opt === "file") sawFile = true;
      }
      k += 1;
      continue;
    }
    // Sans `-e` ni `-f`, le motif est le premier operande ; avec, les
    // operandes sont des fichiers.
    if (!sawE && !sawFile) return { patterns: [[k, quotedEnd(words, k)]], values };
    return { patterns: ranges, values };
  }
  return ranges.length > 0 || values.length > 0 ? { patterns: ranges, values } : null;
}

// Fin (index exclu) de l'argument ouvert au mot `start` : jusqu'a la fermeture
// de son guillemet, s'il en ouvre un.
function quotedEnd(words, start) {
  let quote = "";
  let ansi = false;
  for (let k = start; k < words.length; k += 1) {
    const word = words[k];
    for (let i = 0; i < word.length; i += 1) {
      const c = word[i];
      if (quote === "" && c === "$" && word[i + 1] === "'" && ansiStart(word, i)) {
        // Chaine ANSI-C : l'antislash echappe, le guillemet echappe ne ferme
        // pas la chaine (`$'a\''` est le mot `a'`).
        ansi = true;
        quote = "'";
        i += 1;
        continue;
      }
      if (ansi) {
        if (c === "\\" && i + 1 < word.length) {
          i += 1;
          continue;
        }
        if (c === "'") {
          quote = "";
          ansi = false;
        }
        continue;
      }
      if (c === "\\" && quote !== "'") {
        const next = word[i + 1];
        if (next === undefined) break;
        // Entre guillemets doubles, seuls `$ ` " \ echappent ; ailleurs, tout.
        if (quote === "" || /[$`"\\]/.test(next)) i += 1;
        continue;
      }
      if (quote === "") {
        if (c === "'" || c === '"') quote = c;
      } else if (c === quote) {
        quote = "";
      }
    }
    if (quote === "") return k + 1;
  }
  return words.length;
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
    } else if (quote === "" && c === "$" && text[i + 1] === "'") {
      // Chaine ANSI-C : UN mot, le contenu est une donnee. L'antislash y
      // echappe — le guillemet echappe ne ferme pas la chaine.
      const j = quoteEnd(text, i + 1);
      cur += text.slice(i + 2, Math.max(i + 2, j));
      i = j;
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
    } else if (ansiStart(text, i)) {
      i = quoteEnd(text, i + 1);
    } else if (c === "'" || c === '"') {
      // Le guillemet FERMANT est consomme : relu comme un guillemet OUVRANT,
      // il faisait de la fin du texte la fin de la chaine — une chaine dans
      // un `$( … )` masquait alors tout ce qui suivait (revue ai-01 du
      // 31/12, #6033).
      i = quoteEnd(text, i);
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
    } else if (quote === "" && ansiStart(text, i)) {
      // Chaine ANSI-C : elle n'est pas du texte de shell — pas de
      // substitution dedans.
      i = quoteEnd(text, i + 1);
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
  return rmInsideSubstitution(stage) || rmInStage(stage);
}

// Un `rm` lance par le CORPS d'une substitution : le corps est un shell lance
// par l'etape — `rm -f "$(rm y)"` supprime, meme sans separateur (revue ai-01
// du 31/12 et du 01/01, #6033).
function rmInsideSubstitution(stage) {
  const { bodies } = splitSubstitutions(stage);
  for (const body of bodies) {
    if (stagesOf(shellText(body)).some(rmInCommandPosition)) return true;
  }
  return false;
}

// Un `rm` lance par l'ETAPE elle-meme, HORS corps de substitution : c'est le
// `rm` de la ligne. Son chemin peut porter une substitution — `rm -f
// "$(pwd)/a.txt"` — qui n'est pas une commande (revue ai-01 du 01/01, #6033).
function rmInStage(stage) {
  const { plain } = splitSubstitutions(stage);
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
    if (name === "rm") {
      // Sous `xargs`, les operandes du `rm` viennent de l'ENTREE STANDARD :
      // `cat liste | xargs rm -f` supprime les fichiers de la liste sans
      // qu'aucun chemin soit ecrit (revue ai-01 du 31/12, #6033).
      if (wrap === WRAPPER.xargs) return true;
      return namesTarget(words.slice(k + 1));
    }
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
      const { delimiter, dash, quoted } = pending[0];
      const isEnd = line === delimiter || (dash && line.replace(/^\t+/, "") === delimiter);
      // Le CORPS d'un here-document est du texte, pas une commande ; son
      // MARQUEUR DE FIN reste dans le texte : relu, le here-document se
      // ferme la ou il doit se fermer — sinon la suite (`rm -rf y`) passe
      // pour du corps (revue ai-01 du 31/12, #6033).
      // Un delimiteur NON quote : le corps est DEVELOPPE par bash, donc ses
      // substitutions sont lancees — elles sont relues, le reste du corps
      // n'est que du texte (revue ai-01 du 31/12, #6033).
      out.push(isEnd ? line : quoted ? "" : heredocSubstitutions(line));
      if (isEnd) pending.shift();
      continue;
    }
    const scanned = scanLine(line.replace(/\r$/, ""));
    out.push(scanned.text);
    pending = scanned.hereDocs;
  }
  return out.join("\n");
}

// Les substitutions d'un CORPS de here-document a delimiteur NON quote : ce
// corps est DEVELOPPE par bash, donc `$( … )` y est LANCE. Les quotes du corps
// ne protegent rien — seul l'antislash echappe — : `cat <<EOF` suivi de
// `'$(rm -rf y)'` supprime quand meme (revue ai-01 du 31/12, #6033). Rend le
// TEXTE des substitutions, pour que l'analyse les relise comme des etapes.
function heredocSubstitutions(line) {
  const out = [];
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (c === "\\") {
      i += 1;
      continue;
    }
    if (c === "`") {
      const end = line.indexOf("`", i + 1);
      const stop = end === -1 ? line.length : end;
      out.push(line.slice(i, stop + 1));
      i = stop;
      continue;
    }
    if (c === "$" && line[i + 1] === "(") {
      if (line[i + 2] === "(") {
        i = closingParen(line, i + 1); // arithmetique : ce n'est pas une commande
        continue;
      }
      const close = closingParen(line, i + 1);
      out.push(line.slice(i, close + 1));
      i = close;
    }
  }
  return out.join(" ");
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

// Index du `$(` ouvert dans `[from, fin)` que sa parenthese ne ferme pas sur la
// ligne : le plus profond (le dernier), ou -1. Un `$(` echappe (`\$(`) reste un
// litteral.
function unclosedSubstitution(line, from) {
  let open = -1;
  for (let i = from; i < line.length - 1; i += 1) {
    if (line[i] !== "$" || line[i + 1] !== "(") continue;
    if (i > 0 && line[i - 1] === "\\") continue;
    if (closingParen(line, i + 1) >= line.length) open = i;
  }
  return open;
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
      const j = quoteEnd(line, i);
      text += line.slice(i, Math.min(j + 1, line.length));
      // #6033 (revue du 31/12) : un here-document ouvert DANS une substitution
      // portee par un guillemet non ferme (`git commit -m "$(cat <<'EOF'`) est un
      // here-document : son corps est le message, pas une commande. Sans cette
      // lecture, le guillemet du message fermait celui de `-m` et la suite etait
      // relue comme une commande (`; rm -f y`).
      if (c === '"' && j >= line.length) {
        const open = unclosedSubstitution(line, i + 1);
        if (open !== -1) hereDocs.push(...scanLine(line.slice(open)).hereDocs);
      }
      i = j + 1;
    } else if (c === "\\" && i + 1 < line.length) {
      text += line.slice(i, i + 2);
      i += 2;
    } else if (c === "#" && (i === 0 || /[\s;&|()<>]/.test(line[i - 1]))) {
      break;
    } else if (c === "<" && line[i + 1] === "<" && line[i + 2] === "<") {
      // Here-STRING (`<<<mot`) : le mot qui suit est une chaine, pas un corps
      // de commande. Lu comme `<<`, il ouvrait un here-document et cachait la
      // suite — `cat <<<EOF` + `rm -rf y` passait (revue ai-01 du 31/12, #6033).
      text += "<<<";
      i += 3;
    } else if (c === "<" && line[i + 1] === "<" && !/[<=]/.test(line[i + 2] || "")) {
      let j = i + 2;
      const dash = line[j] === "-";
      if (dash) j += 1;
      while (line[j] === " " || line[j] === "\t") j += 1;
      let delimiter = "";
      let quoted = false;
      while (j < line.length && !/[\s;&|<>()]/.test(line[j])) {
        if (line[j] === "\\" && j + 1 < line.length) {
          // Un delimiteur PROTEGE par un antislash : `<<\EOF`. Bash le quote
          // comme `<<'EOF'` — le corps est litteral (revue ai-01 du 01/01,
          // #6033). `<<\\EOF` : l'antislash est lui-meme echappe, il fait
          // partie du delimiteur et ne protege rien.
          if (line[j + 1] === "\\") {
            delimiter += "\\";
            j += 2;
          } else {
            quoted = true;
            j += 1;
          }
        } else if (line[j] === "'" || line[j] === '"') {
          // Un delimiteur QUOTE : le corps du here-document n'est pas
          // developpe par bash (il est litteral).
          const quote = line[j];
          quoted = true;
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
      if (delimiter !== "") hereDocs.push({ delimiter, dash, quoted });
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
// Une substitution NE FAIT PAS une commande composee : `rm -f "$(pwd)/a.txt"`
// est un `rm` ISOLE, la forme que la regle demande (revue ai-01 du 01/01,
// #6033). Le `rm` DANS le corps d'une substitution reste refuse, lui.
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
      // Une chaine (`'…'`, `"…"`, `$'…'`) est une DONNEE : un separateur
      // dedans n'en est pas un. La chaine ANSI-C (`$'…'`) resout l'antislash
      // — sans quoi `grep $'a\'' f && rm -rf y` masquait le `rm` derriere un
      // guillemet que bash ne fermes pas la (revue ai-01 du 31/12, #6033).
      const j = quoteEnd(command, i);
      cur += command.slice(i, Math.min(j + 1, command.length));
      i = j;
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
    // Une commande simple n'est jamais bloquee. Une SUBSTITUTION ne l'est pas
    // non plus : le corps d'une substitution est un shell lance par l'etape
    // (`x="$(rm -rf y)"` supprime — revue ai-01 du 31/12, #6033).
    if (!SEPARATORS.test(command) && !/\$\(|`/.test(command)) process.exit(0);
    if (hasCdOut(command) && stagesOf(command).some(rmWordInStage)) {
      process.stderr.write(blockReason());
      process.exit(2);
    }
    // Volet 3 : le texte nettoye (sans commentaires ni corps de here-document)
    // dit si un `rm <chemin>` est lance en position de commande.
    // OU est le `rm` ? DANS le corps d'une substitution -> refus, meme sans
    // separateur (`rm -f "$(rm y)"` supprime) ; HORS substitution -> refus
    // seulement si la commande est composee (`rm -f "$(pwd)/a.txt"` est un `rm`
    // ISOLE, la forme que la regle demande — revue ai-01 du 01/01, #6033).
    const text = shellText(command);
    if (rmInsideSubstitution(text) || (isCompound(text) && stagesOf(text).some(rmInStage))) {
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
