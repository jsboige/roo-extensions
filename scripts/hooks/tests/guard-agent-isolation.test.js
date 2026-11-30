#!/usr/bin/env node
// Tests du hook guard-agent-isolation (#4934) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-agent-isolation.test.js     # exit 0 = tout vert
//
// Chaque cas pipe un payload PreToolUse (spawnSync du VRAI hook) et verifie le
// code de sortie. Contre-epreuve : la forme mesuree sur #4934 (Agent +
// isolation worktree sous `d:\`) doit rougir ; le controle positif (`D:\`),
// l'appel sans isolation et `remote` doivent passer.

const { spawnSync } = require("child_process");
const path = require("path");

const HOOK = path.join(__dirname, "..", "guard-agent-isolation.js");

let failures = 0;

function check(name, cond, detail) {
  if (cond) {
    console.log("  ok   " + name);
  } else {
    failures += 1;
    console.log("  FAIL " + name + (detail ? " -- " + detail : ""));
  }
}

function call(payloadObj, env, raw) {
  const input = raw !== undefined ? raw : JSON.stringify(payloadObj);
  const r = spawnSync(process.execPath, [HOOK], {
    input,
    encoding: "utf8",
    env: { ...process.env, ...(env || {}) },
  });
  return { code: r.status, stderr: r.stderr || "" };
}

function agent(cwd, toolInput, toolName) {
  return {
    session_id: "s",
    hook_event_name: "PreToolUse",
    cwd,
    tool_name: toolName || "Agent",
    tool_input: { description: "d", prompt: "p", ...toolInput },
  };
}

// --- La forme mesuree sur #4934 : REFUS ---

const r1 = call(agent("d:\\CoursIA", { isolation: "worktree" }));
check("Agent + worktree sous d:\\ refuse", r1.code === 2, "exit=" + r1.code);
check(
  "  ... message donne la reecriture (sans isolation, worktree manuel)",
  /SANS le parametre `isolation`/.test(r1.stderr) && /git worktree add/.test(r1.stderr) && /#4934/.test(r1.stderr),
  JSON.stringify(r1.stderr)
);
check("  ... message nomme le lecteur fautif", /`d:\\`/.test(r1.stderr), JSON.stringify(r1.stderr));

const DENY = [
  ["slash avant (c:/)", agent("c:/dev/roo-extensions", { isolation: "worktree" })],
  ["ancien nom d'outil Task", agent("d:\\roo-extensions", { isolation: "worktree" }, "Task")],
  ["sous-dossier profond", agent("d:\\roo-extensions\\.claude\\worktrees\\wt-x", { isolation: "worktree" })],
];
for (const [name, p] of DENY) {
  const r = call(p);
  check("refuse: " + name, r.code === 2, "exit=" + r.code);
}

// --- Formes a laisser passer ---

const PASS = [
  ["controle positif : majuscule D:\\", agent("D:\\roo-extensions", { isolation: "worktree" })],
  ["sans isolation sous d:\\", agent("d:\\CoursIA", {})],
  ["isolation remote (hors perimetre)", agent("d:\\CoursIA", { isolation: "remote" })],
  ["chemin POSIX", agent("/home/u/repo", { isolation: "worktree" })],
  ["autre outil avec isolation", agent("d:\\CoursIA", { isolation: "worktree" }, "Bash")],
];
for (const [name, p] of PASS) {
  const r = call(p);
  check("passe: " + name, r.code === 0, "exit=" + r.code + " stderr=" + r.stderr);
}

// --- Payloads malformes : FAIL-OPEN ---

check("JSON malforme = exit 0 (fail-open)", call(null, null, "{not json").code === 0);
check("tool_input absent = exit 0", call({ tool_name: "Agent", cwd: "d:\\x" }).code === 0);

// --- Rollback env ---

check(
  "AGENT_ISOLATION_GUARD=0 desactive",
  call(agent("d:\\CoursIA", { isolation: "worktree" }), { AGENT_ISOLATION_GUARD: "0" }).code === 0
);

console.log(
  failures === 0 ? "\nGUARD-AGENT-ISOLATION: ALL GREEN" : "\nGUARD-AGENT-ISOLATION: " + failures + " FAILURE(S)"
);
process.exit(failures === 0 ? 0 : 1);
