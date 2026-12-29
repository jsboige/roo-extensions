#!/usr/bin/env node
// Tests du hook guard-bash-composite (#4243) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-bash-composite.test.js     # exit 0 = tout vert
//
// Chaque cas pipe un payload PreToolUse reel (spawnSync du VRAI hook) et
// verifie le code de sortie. La contre-epreuve est structurante : chaque forme
// d'incident mesure sur #4243 doit rougir (exit 2), chaque forme bénigne
// proche doit passer (exit 0) — sinon la garde deny-wide devient deny-total.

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

const PASS = [
  ["rm seul (pas compose)", "rm -f build/out.js"],
  ["cd seul (pas compose)", "cd ../wt-x && git status"],
  ["cd + git sans rm", "cd ../wt-x && git log --oneline -3"],
  ["rm + git sans cd", "rm -f out.js; git status --short"],
  ["cd . exempte", "cd . && rm -f out.js"],
  ["rm options seules sans chemin", "git status && rm -rf"],
  ["commande simple cd+rm sans separateur", "cd ../x"], // pas de composite
  ["pipe sans cd/rm", "git log --oneline | head -5"],
  ["rm mot dans une string", "echo 'please rm nothing' && git status"],
  ["cd mot dans un chemin (pas un builtin)", "ls ../cd-folder && rm -f x 2>/dev/null; true"],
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
