#!/usr/bin/env node
// Tests du hook guard-bash-composite (#4243, #6033) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-bash-composite.test.js     # exit 0 = tout vert
//
// Chaque cas pipe un payload PreToolUse reel (spawnSync du VRAI hook) et
// verifie le code de sortie. La contre-epreuve est structurante : chaque forme
// d'incident mesuree doit rougir (exit 2), chaque forme benigne proche doit
// passer (exit 0) — sinon la garde deny-wide devient deny-total.

const { spawnSync } = require("child_process");
const path = require("path");

const HOOK = path.join(__dirname, "..", "guard-bash-composite.js");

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
    env: { ...process.env, ...(env || {}) },
  });
  return { code: r.status, stderr: r.stderr || "", stdout: r.stdout || "" };
}

// --- Les deux incidents mesures sur #4243 (formes exactes) : REFUS ---

const INCIDENT_1 =
  "rm -rf /c/Temp/x 2>/dev/null; git worktree add ../wt-x -b b && cd ../wt-x && ls ; timeout 120 wsl -d Ubuntu -- bash -lc 'echo hi'";
const INCIDENT_2 =
  "cd ../other-worktree && rm -f ../file.txt; git status --short; python -m pytest -q";

const r1 = call("Bash", { command: INCIDENT_1 });
check("incident 15/10 (rm -rf + worktree + cd) refuse", r1.code === 2, "exit=" + r1.code);
check(
  "  ... message porte la reecriture git -C",
  /git -C/.test(r1.stderr) && /rm/.test(r1.stderr),
  JSON.stringify(r1.stderr)
);

// #5964 : `git worktree remove` suit une jonction et supprime sa cible ; le
// message ne doit jamais le prescrire sans le deliement qui le precede.
check(
  "  ... message : delier les jonctions AVANT git worktree remove",
  /jonctions[\s\S]*verifier[\s\S]*git worktree remove/.test(r1.stderr) &&
    !/worktree -> `git worktree remove`/.test(r1.stderr),
  JSON.stringify(r1.stderr)
);

const r2 = call("Bash", { command: INCIDENT_2 });
check("incident 17/10 (cd worktree + rm -f) refuse", r2.code === 2, "exit=" + r2.code);

// --- Formes benignes proches : PASSER ---
// Trois formes qui passaient avant #6033 sont refusees desormais, et assumees :
// `rm -f out.js; git status --short`, `cd . && rm -f out.js`, et le `cd` d'un
// chemin suivi de `rm` — voir DENY_V3.

const PASS = [
  ["rm seul (pas compose)", "rm -f build/out.js"],
  ["cd seul (pas compose)", "cd ../wt-x && git status"],
  ["cd + git sans rm", "cd ../wt-x && git log --oneline -3"],
  ["rm options seules sans chemin", "git status && rm -rf"],
  ["commande simple cd+rm sans separateur", "cd ../x"], // pas de composite
  ["pipe sans cd/rm", "git log --oneline | head -5"],
  ["rm mot dans une string", "echo 'please rm nothing' && git status"],
];

for (const [name, command] of PASS) {
  const r = call("Bash", { command });
  check(
    "passe: " + name,
    r.code === 0 && r.stdout === "",
    "exit=" + r.code + " stderr=" + r.stderr + " stdout=" + r.stdout
  );
}

// --- Payloads non-Bash / malformes : FAIL-OPEN ---

check(
  "outil non-Bash ignore",
  call("Read", { file_path: "x.pdf", command: INCIDENT_2 }).code === 0
);
check(
  "JSON malforme = exit 0 (fail-open)",
  call(null, null, "{not json").code === 0
);
check(
  "tool_input absent = exit 0",
  call(null, null, JSON.stringify({ tool_name: "Bash" })).code === 0
);
check(
  "command absente = exit 0",
  call(null, null, JSON.stringify({ tool_name: "Bash", tool_input: {} })).code === 0
);

// --- Rollback env ---

check(
  "BASH_COMPOSITE_GUARD=0 desactive",
  call("Bash", { command: INCIDENT_2 }, undefined, { BASH_COMPOSITE_GUARD: "0" }).code === 0
);

// --- Cas limites du detecteur ---

const EDGE_DENY = [
  ["cd en tete de commande (^)", "cd ../x && rm -f y"],
  ["separateur newline", "cd ../x\nrm -f y"],
  ["rm avant le cd (; ordre inverse)", "rm -f ../y ; cd ../x"],
  ["cd avec chemin absolu", "cd /d/other && rm -f ./x"],
  ["cd cible '-'", "git status && cd - && rm -f y"],
];

for (const [name, command] of EDGE_DENY) {
  const r = call("Bash", { command });
  check("refuse: " + name, r.code === 2, "exit=" + r.code);
}

// --- Volet 3 (#6033) : `rm` sur un chemin en position de commande, sans cd ---
// Decision ai-01 31/12 : refuser, et donner la reecriture. Les trois premieres
// formes passaient avant #6033 ; la quatrieme est la commande de l'incident.

const DENY_V3 = [
  ["rm puis git (passait avant #6033)", "rm -f out.js; git status --short"],
  ["cd . puis rm (passait avant #6033)", "cd . && rm -f out.js"],
  ["cd dans un chemin seulement, puis rm (passait avant #6033)", "ls ../cd-folder && rm -f x 2>/dev/null; true"],
  ["rejeu de #6033 : rm, puis worktree remove", "rm wt-x/node_modules && ls -la wt-x | grep -c node_modules; git -C repo worktree remove wt-x 2>&1 | tail -2; git -C repo worktree list"],
  ["rm apres un &&", "git status && rm -rf build"],
  ["separateur newline, sans cd", "git status\nrm -f out.js"],
  ["tube puis rm", "ls | grep x; rm -f out.js"],
  ["prefixe VAR=valeur", "FOO=1 rm -f y; git status"],
  ["prefixe VAR=valeur entre guillemets", 'X="a b" rm -f y; git status'],
  ["sous-shell", "(rm -f x) && git status"],
  ["groupe entre accolades", "{ rm -f x; }"],
  ["boucle do ... done", 'for f in a b; do rm -f "$f"; done'],
  ["if ... then ... fi", "if [ -f y ]; then rm -f y; fi"],
  ["if puis rm, sans test", "if rm -f x; then echo ok; fi"],
  ["while puis rm", "while rm -f lock; do sleep 1; done"],
  ["enveloppe sudo", "sudo rm -rf x && git status"],
  ["enveloppe sudo avec option valuee", "sudo -u bob rm -f x && git status"],
  ["enveloppe xargs, chemin nomme", "cat list | xargs rm -f x.tmp"],
  // Revue ai-01 du 01/01 (#6033, point 6) : sous `xargs`, les operandes du
  // `rm` viennent de l'ENTREE STANDARD — `cat liste | xargs rm` supprime les
  // fichiers de la liste, sans qu'aucun chemin soit ecrit.
  ["enveloppe xargs, operandes venus de l'entree standard", "git status && cat list | xargs rm"],
  ["enveloppe xargs, options et operands de l'entree standard", "rg motif | xargs rm -f"],
  ["antislash devant rm", "\\rm -f x; git status"],
  ["chemin absolu de rm", "/usr/bin/rm -f x && git status"],
  ["mot rm entre guillemets comme commande", '"rm" -f x && git status'],
  ["redirection avant le chemin", "rm -f x > /dev/null 2>&1 && git status"],
  ["-- avant le chemin", "git status && rm -f -- -weird-name"],
  ["substitution tapee en toutes lettres", "git status && $(rm -f x)"],
  ["attribution depuis une substitution", "X=$(rm -f x) && git status"],
  ["mot-cle time", "time rm -f x && git status"],
  ["arithmetique << n'est pas un here-document", "X=$(( 1 << 2 )); git status\nrm -f y"],
  ["# colle a un mot : pas un commentaire", "echo a#b && rm -f x"],
  ["${#…} n'ouvre pas un commentaire", "echo ${#arr[@]}; rm -f x"],
  // Revue independante du 31/12 : formes qui passaient, des `rm` reels.
  ["enveloppe timeout et sa duree", "git status && timeout 10 rm -f x"],
  ["enveloppe timeout, option -k valuee", "git status && timeout -k 5 10 rm -f x"],
  ["enveloppe eval", "git status; eval rm -f x"],
  ["enveloppe setsid", "git status && setsid rm -f x"],
  ["enveloppe watch, option -n valuee", "git status && watch -n 5 rm -f x"],
  ["enveloppe watch, sans option", "git status && watch rm -f x"],
  ["enveloppe stdbuf, valeur attachee", "git status && stdbuf -oL rm -f x"],
  ["enveloppe stdbuf, valeur separee", "git status && stdbuf -o L rm -f x"],
  ["enveloppe nice, option -n valuee", "git status && nice -n 10 rm -f x"],
  ["option longue valuee, attachee", "git status && nice --adjustment=10 rm -f x"],
  ["enveloppes imbriquees", "sudo env FOO=1 rm -f x && git status"],
  ["redirection nue, puis rm", "> out rm -f x && git status"],
  ["time -p puis rm", "time -p rm -f x && git status"],
  ["coproc", "coproc rm -f x; git status"],
  ["rm ecrit r\\m", "git status && r\\m -f x"],
  ["rm en position de commande dans une substitution", "git status && echo $(rm -f x)"],
  ["substitution en argument de printf", "git status && printf '%s' $(rm -f x)"],
  ["substitution entre guillemets doubles", 'git status && echo "$(rm -f x)"'],
  ["substitution entre accents graves", "git status && echo `rm -f x`"],
  ["substitution de processus", "diff <(rm -f x) file; git status"],
  ["commande apres une attribution qui porte une substitution", "X=$(echo a) rm -f x && git status"],
  ["RM : rm sous Git Bash", "git status && RM -f x"],
  // Deuxieme passe de la revue : le texte donne a `eval` est du shell, relu comme tel.
  ["eval d'un texte entre guillemets doubles", 'eval "rm -f x"; git status'],
  ["eval d'un texte entre guillemets simples", "eval 'rm -f x' && git status"],
  ["eval d'un enchainement, apres un &&", 'git status && eval "cd a && rm -f b"'],
  ["eval sous une enveloppe", 'timeout 5 eval "rm -f x"; git status'],
  ["eval apres un prefixe VAR=valeur", 'X=1 eval "rm -f x"; git status'],
  ["eval dans une branche then", 'if true; then eval "rm -f x"; fi; git status'],
  ["eval d'un eval", "eval \"eval 'rm -f x'\"; git status"],
  // Revue de #6037 : les deux lectures corrigees ne couvrent que leur cas.
  ["rm reel apres un commit en here-document", 'git commit -m "$(cat <<\'EOF\'\nfix: x\nEOF\n)" && rm -f out.js'],
  ["cd + rm dans une autre etape qu'un motif de grep", "cd x && grep -n 'rm -rf' fichier; rm -f y"],
];

for (const [name, command] of DENY_V3) {
  const r = call("Bash", { command });
  check("refuse sans cd: " + name, r.code === 2 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout);
}

const rV3 = call("Bash", { command: DENY_V3[3][1] });
check(
  "  ... message porte la reecriture (suppression isolee, fichiers nommes, git -C)",
  /#6033/.test(rV3.stderr) &&
    /commande ISOLEE/.test(rV3.stderr) &&
    /fichiers NOMMES/.test(rV3.stderr) &&
    /git -C/.test(rV3.stderr),
  JSON.stringify(rV3.stderr)
);
check(
  "  ... message : delier les jonctions AVANT git worktree remove",
  /jonctions[\s\S]*verifier[\s\S]*git worktree remove/.test(rV3.stderr) &&
    !/worktree -> `git worktree remove`/.test(rV3.stderr),
  JSON.stringify(rV3.stderr)
);

// Ce qui n'est PAS un `rm` en position de commande : PASSER (exit 0, muet).
const PASS_V3 = [
  ["git rm sans cd (n'est pas rm)", "git rm --cached y && git commit -m x"],
  ["git rm avec cd : passe aussi le volet 1", "cd x && git rm --cached y"],
  ["git -C … rm", "git -C x rm -r --cached d; git status"],
  ["rm dans une string passee a bash -c", 'bash -c "rm -f x" && git status'],
  ["docker exec … bash -c", 'docker exec c bash -c "rm -rf /tmp/x" && echo done'],
  ["corps d'un here-document (delimiteur quote)", "cat > run.sh <<'EOF'\nrm -f out.js\ngit status\nEOF\nbash run.sh"],
  ["here-document apres un &&", "git status && cat <<EOF\nrm -f x\nEOF\ntrue"],
  ["here-document <<- (corps et limite en tabulation)", "cat <<-EOF\n\trm -f x\n\tEOF\nls"],
  ["commentaire en fin de ligne", "git status # rm -f out.js && cd .."],
  ["commentaire apres un separateur", "git status; # rm -f out.js"],
  ["separateur entre guillemets seulement", 'rm -f "a; b && c"'],
  ["rm options seules et redirection, composee", "git status && rm -rf > /dev/null 2>&1"],
  ["echo du mot rm, sans cd", "echo rm -f x && git status"],
  ["rm lance depuis un fichier (limite documentee)", "printf 'rm -f x\\n' > run.sh && bash run.sh"],
  ["find … -exec rm (limite documentee)", "git status && find . -name '*.tmp' -exec rm {} +"],
  ["substitution d'une autre commande", "git status && X=$(ls) && echo ok"],
  ["sous une enveloppe, git rm n'est pas rm", "sudo git rm --cached y && git status"],
  // Revue independante du 31/12 : sous une enveloppe, `rm` peut etre un ARGUMENT.
  ["sous une enveloppe, rm est un argument de la commande", "sudo echo rm -f x && git status"],
  ["xargs echo rm : rm est un argument", "cat list | xargs echo rm -f x"],
  ["enveloppe avec option valuee, rm argument", "cat list | xargs -n 1 echo rm -f x"],
  ["command -v rm : pas de chemin", "git status && command -v rm"],
  ["-- d'une enveloppe ne consomme jamais le mot suivant", "sudo -- echo rm -f x && git status"],
  ["redirection puis echo : rm argument", "echo x > out rm; git status"],
  ["which rm dans une substitution", "git status && echo $(which rm)"],
  ["rm entre guillemets simples dans une substitution", "git status && echo $(printf '%s' 'rm -f x')"],
  ["deux lettres encadrant une substitution ne font pas rm", "git status && r$(echo x)m -f x"],
  ["corps d'un here-document dans une substitution entre guillemets doubles", "echo \"$(cat <<'EOF'\nrm -f x\nEOF\n)\""],
  ["${RM} : commande derriere une variable (limite documentee)", "git status && ${RM} -f x"],
  ["option longue a argument separe (limite documentee)", "git status && sudo --user bob rm -f x"],
  ["amalgame d'options courtes -nu bob (limite documentee)", "git status && sudo -nu bob rm -f x"],
  ["enveloppe hors table (strace, limite documentee)", "git status && strace rm -f x"],
  // Deuxieme passe de la revue : un `eval` ou `rm` n'est pas en position de commande.
  ["eval d'un echo", 'eval "echo rm" && git status'],
  ["eval d'un texte ou rm est entre guillemets simples", "eval \"echo 'rm -f x'\"; git status"],
  ["eval d'un echo ou rm reste entre guillemets doubles", "eval 'echo \"a; rm -f b\"'; git status"],
  ["eval en argument d'une commande", 'echo eval "rm -f x"; git status'],
  ["eval d'une variable (limite documentee)", 'eval "$CMD" && git status'],
  ["eval d'une substitution (limite documentee)", "eval \"$(echo 'rm -f x')\"; git status"],
  ["eval seul n'est pas une commande composee", 'eval "rm -f x"'],
  // Revue de #6037 (ai-01, 31/12) : deux faux refus. Le MOTIF d'une recherche
  // (`grep`, `rg`, `git grep`) est cherche, pas lance ; un here-document ouvert
  // dans `"$( est un here-document — son corps n'est pas une commande.
  ["cd + motif de grep entre guillemets", "cd x && grep -nE 'rm -rf|trap' fichier"],
  ["cd + motif de rg", "cd x && rg -n 'rm -rf' src/"],
  ["cd + motif de git grep", 'cd x && git grep -n "rm -rf" -- path'],
  ["cd + motif de grep -e", "cd x && grep -e 'rm -rf' fichier"],
  ["cd + motif de grep sous une enveloppe", "cd x && sudo grep -n 'rm -rf' fichier"],
  [
    "here-document ouvert dans \"$( : un guillemet du message ne ferme pas celui de -m",
    'git commit -m "$(cat <<\'EOF\'\nfix: x\n\nThe log said "done; rm -f y" and stopped.\nEOF\n)"',
  ],
  // Même famille : une option de `git` à valeur séparée n'est pas une
  // sous-commande (`git -C <chemin> grep`).
  ["cd + motif de git -C grep", "cd x && git -C repo grep -n 'rm -rf' -- path"],
  ["cd + motif de git --git-dir=valeur grep", 'cd x && git --git-dir=repo grep -n "rm -rf" -- path'],
  ["cd + motif de git -C grep sous une enveloppe", "cd x && sudo git -C repo grep -n 'rm -rf' fichier"],
  // La regle `git rm` (le mot `rm` d'une etape `git` n'est pas un `rm`) couvre
  // aussi l'operande nomme `rm` d'une recherche git : aucun `rm` n'est execute.
  ["cd + operande rm d'une recherche git (regle git rm)", "cd x && git -C repo grep -n motif rm fichier"],
];

for (const [name, command] of PASS_V3) {
  const r = call("Bash", { command });
  check(
    "passe sans cd: " + name,
    r.code === 0 && r.stdout === "",
    "exit=" + r.code + " stderr=" + r.stderr + " stdout=" + r.stdout
  );
}

// --- Revue ai-01 du 31/12 (#6033) : les cinq trous et les neuf defauts -------
// La revue a sur les 15 defauts injectes dans le nouveau code : 5 vus, 9
// passes inaperus. Chaque cas ci-dessous est le CONTRE-EPREUVE d'un defaut :
// la forme correcte donne le verdict attendu, la forme injectee fait
// rougir CE cas. Une suite qui ne voit pas un defaut ne tient pas.

const DENY_REVIEW = [
  // Trou 1 : un here-string (`<<<`) lu comme un here-document — le corps
  // qui suivait etait masque, le `rm` passait.
  ["here-string suivi d'un rm", "cat <<<EOF\nrm -rf y"],
  [
    "here-string dans une substitution quotee, puis un rm",
    'echo "$(cat <<<EOF\n)"; rm -rf y',
  ],
  // Trou 2 : une commande APRES le marqueur de fin d'un here-document, dans
  // la substitution — elle est lancee, elle n'est pas du texte.
  [
    "commande apres le marqueur de fin, dans la substitution",
    "git commit -m \"$(cat <<'EOF'\nfix: x\nEOF\nrm -rf y\n)\"",
  ],
  [
    "idem, entre accents graves",
    "echo \"`cat <<'EOF'\nfix: x\nEOF\nrm -rf y\n`\"",
  ],
  // Trou 3 : la chaine ANSI-C (`$'…'`) n'etait pas connue — le `rm` reel
  // derriere un guillemet que bash ne ferme pas la passait.
  ["chaine ANSI-C puis un rm reel", "grep $'a\\'' f && rm -rf y"],
  // Le marqueur de fin d'un here-document ne mange pas la suite.
  ["la commande qui suit un here-document est lue", "cat <<'EOF'\nbody\nEOF\nrm -rf y"],
  ["un here-document et un rm dans la meme etape", "cat <<'EOF' && rm -rf y"],
  // Defaut 6 : toute sous-commande de git prise pour une recherche.
  ["une sous-commande git n'est pas une recherche", "cd x && git commit -m 'rm -rf' fichier"],
  [
    "une sous-commande git n'est pas une recherche (operande nu)",
    "cd x && git commit 'rm -rf' fichier",
  ],
  // Defauts 7 et 8 : un `$(` echappe ou ferme n'ouvre pas de substitution.
  ["un $( echappe n'ouvre pas de substitution", "git commit -m \"\\$(cat <<'EOF'\n\" && rm -rf y\nEOF"],
  ["un $( ferme n'ouvre pas de substitution", "git commit -m \"$(cat <<EOF)\nEOF\n\" && rm -rf y"],
  [
    "un $( ferme n'ouvre pas de substitution (guillemet ouvert)",
    'git commit -m "$(cat <<EOF) \n"; rm -rf y',
  ],
];

const PASS_REVIEW = [
  // Contre-epreuve du trou 1 : un here-string sans rm ne bloque rien.
  ["here-string sans rm", 'cat <<<"hello" && git status'],
  [
    "here-string dont le texte porte rm (pas une commande)",
    'git status && cat <<< "rm -f y"',
  ],
  // Contre-epreuve du trou 4 : la valeur d'une option n'est pas le motif
  // (`grep -A 3 'rm -rf'` : le `3` est le contexte, le motif est `'rm -rf'`).
  ["motif de grep apres -A (valeur separee)", "cd x && grep -A 3 'rm -rf' fichier"],
  ["motif de grep apres -m (valeur separee)", "cd x && grep -m 1 'rm -rf' fichier"],
  ["motif de rg apres -g (valeur separee)", "cd x && rg -g '*.sh' 'rm -rf' src/"],
  ["motif de rg apres -t (valeur separee)", "cd x && rg -t sh 'rm -rf' src/"],
  ["motif de rg apres --glob (valeur separee)", "cd x && rg --glob '*.sh' 'rm -rf' src/"],
  ["motif de git grep apres -A", "cd x && git grep -A 3 'rm -rf' -- path"],
  ["motif de grep -e apres -A", "cd x && grep -A 3 -e 'rm -rf' fichier"],
  ["motif de grep apres -C", "cd x && grep -C 1 'rm -rf' fichier"],
  ["motif de grep apres --after-context", "cd x && grep --after-context 3 'rm -rf' fichier"],
  // Defauts 1 a 5 et 9 : le motif, sa forme, ses options et ses echappements.
  ["motif de fgrep", "cd x && fgrep -n 'rm -rf' fichier"],
  ["motif de git -c grep", "cd x && git -c core.pager=cat grep -n 'rm -rf' -- path"],
  ["motif de git --git-dir grep", "cd x && git --git-dir repo grep -n 'rm -rf' -- path"],
  ["motif de grep sur plusieurs mots", "cd x && grep -n 'x rm' fichier"],
  [
    "motif de grep -e sur plusieurs mots",
    "cd x && grep -e 'a' -e 'x rm' fichier",
  ],
  ["motif de grep avec un echappement", 'cd x && grep -n "a\\" rm" fichier'],
  // Contre-epreuve du trou 3 : le texte d'une chaine ANSI-C n'est pas une
  // commande.
  ["ANSI-C : le texte porte rm, pas une commande", "git status && printf $'rm -f y'"],
  ["ANSI-C seule, sans rm", "printf $'a\\tb' && git status"],
];

for (const [name, command] of DENY_REVIEW) {
  const r = call("Bash", { command });
  check(
    "refuse (revue du 31/12): " + name,
    r.code === 2 && r.stdout === "",
    "exit=" + r.code + " stdout=" + r.stdout
  );
}

for (const [name, command] of PASS_REVIEW) {
  const r = call("Bash", { command });
  check(
    "passe (revue du 31/12): " + name,
    r.code === 0 && r.stdout === "",
    "exit=" + r.code + " stderr=" + r.stderr
  );
}

// --- Revue ai-01 du 01/01 (#6033) : les six points de la revue ---------------
// La revue APPROUVEE de rx#6055 liste six points ; ce bloc en porte la
// contre-epreuve, forme par forme. Les quatre premiers sont des faux refus
// (le `rm` est du TEXTE cherche ou un nom de fichier) ; les deux derniers sont
// des suppressions reelles que la garde laissait passer.

const DENY_REVIEW2 = [
  // Point 1 : `$$'` n'est PAS une chaine ANSI-C — `$$` est le PID, le
  // guillemet qui suit est ordinaire. Le `rm` qui suit est reellement lance.
  ["`$$'` : le rm qui suit est lance", "true; x=$$'a\\'; rm -rf y"],
  // Point 3 : le corps d'une substitution est un shell : `$(rm -rf y)` lance
  // le `rm`, meme sans separateur dans la commande.
  ["rm dans une substitution, sans separateur", 'echo "$(rm -rf y)"'],
  ["affectation dont la substitution lance un rm", 'x="$(rm -rf y)"'],
  // Point 6 : un corps de here-document a delimiteur NON quote est DEVELOPPE
  // par bash — la substitution qu'il porte est lancee.
  [
    "rm dans le corps developpe d'un here-document",
    "x=\"$(cat <<EOF\n$(rm -rf y)\nEOF\n)\"",
  ],
  [
    "rm dans le corps developpe d'un here-document, sans substitution",
    "cat <<EOF\n$(rm -rf y)\nEOF",
  ],
  // Point 3 : le guillemet FERMANT d'une chaine, dans une substitution, ne
  // doit pas etre relu comme un guillemet OUVRANT — sinon la substitution
  // avale la suite et le `rm` qui suit passe.
  // (La forme SANS separateur a change de verdict : voir REVIEW3 — l'arbitrage
  // d'ai-01 du 01/01 02:03Z ; la forme avec separateur reste refusee.)
  [
    '$(cat "f") rm -rf y : le rm qui suit est lance (apres un separateur)',
    '$(cat "f") rm -rf y && git status',
  ],
];

const PASS_REVIEW2 = [
  // Point 4 : la VALEUR d'une option n'est pas une commande — `grep -f rm f`
  // cherche dans le fichier `rm`, il ne le supprime pas.
  ["valeur de `-f` : le fichier de motifs se nomme rm", "cd x && grep -f rm f"],
  ["valeur de `-g` : le motif se nomme rm", "cd x && rg -g rm f"],
  ["valeur de `-f` : le fichier de motifs de git grep se nomme rm", "cd x && git grep -f rm f"],
  // Point 5 : `git log --grep` cherche dans les messages ; les options
  // courtes collees (`-nA`) se lisent comme bash les lit.
  ["motif de `git log --grep`", "cd x && git log --grep 'rm -rf y'"],
  ["motif de grep apres `-nA` (options collees)", "cd x && grep -nA 3 'rm -rf y' f"],
  ["motif de grep en chaine ANSI-C", "cd x && grep $'a\\' rm -rf y' f"],
  ["motif de grep apres `-A3` (valeur attachee)", "cd x && grep -A3 'rm -rf' fichier"],
  // Contre-epreuve : une substitution sans `rm` ne bloque rien.
  ["substitution sans rm", 'git status && echo "$(ls)"'],
  ["substitution d'un fichier, sans rm", "git status && printf '%s' \"$(cat file)\""],
  // Contre-epreuve : le corps developpe d'un here-document sans `rm` ne
  // bloque rien.
  ["corps developpe d'un here-document, sans rm", "cat <<EOF\n$(ls)\nEOF"],
  // Contre-epreuve : un `rm` dans une chaine double-quotee n'est pas lance.
  ['rm dans une chaine double-quotee', 'x="$(cat "f") && rm -rf y"'],
];

for (const [name, command] of DENY_REVIEW2) {
  const r = call("Bash", { command });
  check(
    "refuse (revue du 01/01): " + name,
    r.code === 2 && r.stdout === "",
    "exit=" + r.code + " stdout=" + r.stdout
  );
}

for (const [name, command] of PASS_REVIEW2) {
  const r = call("Bash", { command });
  check(
    "passe (revue du 01/01): " + name,
    r.code === 0 && r.stdout === "",
    "exit=" + r.code + " stderr=" + r.stderr
  );
}

// --- Revue ai-01 du 01/01 02:03Z (sur rx#6059, CHANGES_REQUESTED) ----------
// Deux points demandes : ou est le `rm` (I) et le delimiteur protege `<<\EOF`
// (J). Mesures d'ai-01 : 1 319 540 commandes reelles, 0 refus perdu, 6 refus
// nouveaux — 3 justes (`xargs … rm`, acceptes) et 3 a tort : des `rm` ISOLEs
// dont le chemin porte une substitution.

const DENY_REVIEW3 = [
  // Point I : le `rm` est DANS le corps d'une substitution -> refus, meme sans
  // separateur. C'est la substitution qui lance le `rm`, pas la ligne.
  ['le rm est dans la substitution : il est lance', 'rm -f "$(rm y)"'],
  [
    "le rm est dans la substitution, dans une commande composee",
    'cd x && rm -f "$(rm y)"',
  ],
  // Contre-epreuve : le `rm` est HORS substitution et la commande est composee
  // -> refus, meme si le chemin porte une substitution.
  [
    "le rm est hors substitution, dans une commande composee",
    'cd x && rm -f "$(pwd)/a.txt"',
  ],
  // Les trois refus JUSTES mesures par ai-01 le 01/01 (sur 1 319 540
  // commandes) : le `rm` recoit ses operandes de l'entree standard.
  ["xargs : le rm recoit ses operandes de l'entree standard", "ls | xargs -r rm -v"],
  [
    "xargs : le rm recoit ses operandes de l'entree standard (-a, -d)",
    "ls | xargs -a liste -d '\\n' rm --",
  ],
];

const PASS_REVIEW3 = [
  // Point I : un `rm` ISOLE dont le CHEMIN porte une substitution n'est pas un
  // refus : la substitution ne lance aucun `rm`, et la forme est celle que la
  // regle demande (suppression seule, sur un chemin nomme).
  ['rm isole dont le chemin porte une substitution', 'rm -f "$(pwd)/a.txt"'],
  [
    "rm isole dont le chemin porte une substitution (cygpath)",
    'rm -r "$(cygpath -u "$TEMP")/dossier"',
  ],
  ["rm isole dont le chemin porte des accents graves", "rm -f `pwd`/a.txt"],
  // Point I (arbitrage d'ai-01) : la forme SANS separateur a change de verdict
  // — « les deux verdicts me vont ; l'important est qu'il reste refuse avec
  // `&& git status` » (deny, ci-dessus).
  ['$(cat "f") rm -rf y : sans separateur, les deux verdicts conviennent', '$(cat "f") rm -rf y'],
  // Point J : `<<\EOF` est un delimiteur QUOTE — l'antislash le protege comme
  // `<<'EOF'`, le corps du here-document est litteral.
  ["delimiteur protege par un antislash", "cat <<\\EOF\n$(rm -rf y)\nEOF"],
  // Limite assumee : `sudo` n'est pas dans la table des enveloppes de
  // `xargs` — le `rm` recoit bien ses operandes de l'entree standard, mais
  // la garde ne le voit pas (revue ai-01 du 01/01, sans correctif demande).
  ["limite : xargs sudo rm", "ls | xargs sudo rm"],
  // Comportement identique a `main` : un `rm` sous `xargs` HORS commande
  // composee n'est pas refuse — la regle du volet 3 ne vise que les
  // commandes composees. Les refus que la revue compte comme justes sont
  // les formes composees (`… | xargs rm`).
  ["limite : xargs hors commande composee", "xargs -a liste -d '\\n' rm --"],
];

for (const [name, command] of DENY_REVIEW3) {
  const r = call("Bash", { command });
  check(
    "refuse (revue du 01/01 02:03Z): " + name,
    r.code === 2 && r.stdout === "",
    "exit=" + r.code + " stdout=" + r.stdout
  );
}

for (const [name, command] of PASS_REVIEW3) {
  const r = call("Bash", { command });
  check(
    "passe (revue du 01/01 02:03Z): " + name,
    r.code === 0 && r.stdout === "",
    "exit=" + r.code + " stderr=" + r.stderr
  );
}

// Le volet 1 reste deny-wide sur le texte brut : avec un `cd`, un `rm` entre
// guillemets ou dans un here-document est toujours refuse.
for (const [name, command] of [
  ["cd + rm entre guillemets (bash -c)", 'cd x && bash -c "rm -f y"'],
  ["cd + here-document portant rm", "cd x && cat <<EOF\nrm -f y\nEOF\n"],
  // La correction du here-document ouvert dans `"$( ne lève que le volet 3 :
  // avec un `cd`, le volet 1 le lit encore sur le texte brut.
  ["cd + here-document ouvert dans \"$( portant rm", 'cd x && git commit -m "$(cat <<\'EOF\'\nfix: x\n\nThe log said "done; rm -f y" and stopped.\nEOF\n)"'],
  // Revue de #6037 : seul le MOTIF d'une recherche est couvert — un opérande
  // suivant nommé `rm` reste lu.
  ["cd + opérande de grep nommé rm (seul le motif est couvert)", "cd x && grep -n motif rm fichier"],
]) {
  const r = call("Bash", { command });
  check("refuse, volet 1 deny-wide: " + name, r.code === 2 && /#4243/.test(r.stderr), "exit=" + r.code);
}

// --- Volet 2 : AVERTISSEMENT non bloquant, organe redirige dans tail/head ---
// Mesure web1 (4 recidives, derniere c.868) : `<organe> | tail -N` rend le code de
// `tail` et coupe la tete de la sortie. Le WARN ne bloque JAMAIS : exit 0, la
// commande s'execute ; le message passe par stdout en JSON (stderr est invisible
// au modele sur un exit 0). Contre-epreuve : les pipes sans organe restent muets,
// sinon l'avertissement devient du bruit et finit ignore.

const REWRITE = /sortie de l.organe dans un fichier, puis lecture du code de sortie/;

function warnContext(r) {
  try {
    return JSON.parse(r.stdout).hookSpecificOutput || null;
  } catch (e) {
    return null;
  }
}

function isWarn(r) {
  const ctx = warnContext(r);
  return (
    r.code === 0 &&
    r.stderr === "" &&
    ctx !== null &&
    ctx.hookEventName === "PreToolUse" &&
    typeof ctx.additionalContext === "string" &&
    REWRITE.test(ctx.additionalContext)
  );
}

const WARN_CASES = [
  ["organe python | tail", "python scripts/diagnostic/check-degraded-escalations.py | tail -15"],
  [
    "forme c.868 (preflight, puis echo du code de tail)",
    'powershell.exe -ExecutionPolicy Bypass -File scripts/claude/executor-preflight.ps1 2>&1 | tail -30; echo "exit=$?"',
  ],
  ["organe python | head", "python organ.py 2>&1 | head -40"],
  ["tail en aval d'un grep", "python organ.py | grep ERR | tail -5"],
  ["organe au milieu du pipeline", "cat f.json | python parse.py | tail -20"],
  ["node | tail", "node scripts/hooks/tests/guard-bash-composite.test.js | tail -20"],
  ["npx | tail", "npx vitest run 2>&1 | tail -30"],
  ["tube a l'interieur d'une string", 'python -c "print({\'a\': 1} | {\'b\': 2})" | tail -3'],
  ["prefixe VAR=valeur", "FOO=1 python x.py | tail -3"],
  ["boucle do ... | tail", 'for f in a b; do python x.py "$f" | tail -3; done'],
  ["tube |&", "python x.py |& tail -5"],
  ["python.exe (Windows)", "python.exe x.py | tail -5"],
];

for (const [name, command] of WARN_CASES) {
  const r = call("Bash", { command });
  check("avertit (sans bloquer): " + name, isWarn(r), "exit=" + r.code + " stdout=" + r.stdout);
}

const QUIET = [
  ["pipe sans organe", "git log --oneline | head -5"],
  ["cat | tail", "cat out.log | tail -20"],
  ["organe sans tail/head", "python x.py | grep ERR"],
  [
    "forme canonique (fichier, puis code de sortie)",
    'python x.py > out.log 2>&1; echo "exit=$?" >> out.log',
  ],
  ["|| n'est pas un tube", "python x.py || tail -5 out.log"],
  ["tube et organe uniquement dans une string", 'echo "python x.py | tail -5"'],
  ["tail en amont de l'organe", "head -100 f | python x.py"],
  ["tail sans organe dans le pipeline", "cat f | grep x | tail -5"],
  ["lecture du fichier apres l'organe", "python x.py > out.log 2>&1; tail -5 out.log"],
];

for (const [name, command] of QUIET) {
  const r = call("Bash", { command });
  check("reste muet: " + name, r.code === 0 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout);
}

// Le refus cd+rm prime : jamais de JSON quand la commande est refusee.
check(
  "refus cd+rm prime sur le WARN",
  (() => {
    const r = call("Bash", { command: "cd ../wt-x && python x.py | tail -3; rm -f y" });
    return r.code === 2 && r.stdout === "" && /git -C/.test(r.stderr);
  })(),
  ""
);

check(
  "BASH_COMPOSITE_GUARD=0 desactive aussi le WARN",
  (() => {
    const r = call("Bash", { command: WARN_CASES[0][1] }, undefined, { BASH_COMPOSITE_GUARD: "0" });
    return r.code === 0 && r.stdout === "";
  })(),
  ""
);

check(
  "outil non-Bash : jamais de WARN",
  (() => {
    const r = call("PowerShell", { command: WARN_CASES[0][1] });
    return r.code === 0 && r.stdout === "";
  })(),
  ""
);

console.log(
  failures === 0
    ? "\nGUARD-BASH-COMPOSITE: ALL GREEN (" + assertions + " assertions)"
    : "\nGUARD-BASH-COMPOSITE: " + failures + " FAILURE(S) / " + assertions
);
process.exit(failures === 0 ? 0 : 1);
