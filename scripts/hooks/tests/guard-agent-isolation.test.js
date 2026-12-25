#!/usr/bin/env node
// Tests du hook guard-agent-isolation (#4934, #5089) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-agent-isolation.test.js     # exit 0 = tout vert
//
// Chaque cas pipe un payload PreToolUse (spawnSync du VRAI hook) et verifie le
// code de sortie, la reecriture ou le refus. Contre-epreuve : la forme mesuree
// sur #4934 (Agent + isolation worktree sous `d:\`) doit etre neutralisee, et
// `remote` avec elle (le client le fait retomber sur `worktree`) ; le controle
// positif (`D:\`) et l'appel sans isolation doivent passer sans reecriture.
//
// Depuis #5089 G1d (demande po-2025:claudish du 06/12), la neutralisation est
// une REECRITURE pour TOUT `subagent_type` : `isolation` seule est retiree, le
// brief recoit le remede du message de refus (creer un worktree si l'on doit
// ecrire), `model` n'est pas touche. Le refus ne subsiste que sous
// AGENT_ISOLATION_REWRITE=0.
//
// Agents epingles (#5089 G1c) : `sol`, `terra`, `luna` perdent en plus `model`
// (toujours) et recoivent la note seche « n'ecris aucun fichier » ; sous `D:\`,
// leur isolation est gardee comme pour tous.

const { spawnSync } = require("child_process");
const path = require("path");

const HOOK = path.join(__dirname, "..", "guard-agent-isolation.js");

let failures = 0;
let checks = 0;

function check(name, cond, detail) {
  checks += 1;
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
  return { code: r.status, stderr: r.stderr || "", stdout: r.stdout || "" };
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

function rewrite(r) {
  try {
    const out = JSON.parse(r.stdout).hookSpecificOutput;
    return out && out.hookEventName === "PreToolUse" && out.permissionDecision === "allow" ? out.updatedInput : null;
  } catch (e) {
    return null;
  }
}

// --- Defaut : la forme mesuree sur #4934 est REEECRITE, pour tout agent ---

const a1 = call(agent("d:\\roo-extensions", { subagent_type: "general-purpose", model: "sonnet", isolation: "worktree" }));
const ua1 = rewrite(a1);
check("general-purpose + model + worktree sous d:\\ : passe (exit 0, jamais refuse)", a1.code === 0, "exit=" + a1.code + " stderr=" + a1.stderr);
check("  ... isolation retiree", ua1 && !("isolation" in ua1), a1.stdout);
check("  ... model CONSERVE (la portee est l'isolation seule)", ua1 && ua1.model === "sonnet", a1.stdout);
check("  ... subagent_type et description conserves", ua1 && ua1.subagent_type === "general-purpose" && ua1.description === "d", a1.stdout);
check(
  "  ... le brief recoit le remede prescrit par le refus (worktree manuel)",
  ua1 && ua1.prompt.startsWith("p") && /git worktree add/.test(ua1.prompt) && /checkout de l'appelant/.test(ua1.prompt),
  a1.stdout
);
check("  ... permissionDecision allow", /"permissionDecision":"allow"/.test(a1.stdout), a1.stdout);

// Les formes qui declenchaient le refus sont toutes neutralisees par defaut.
const REWRITTEN = [
  ["ancien nom d'outil Task", agent("d:\\roo-extensions", { isolation: "worktree" }, "Task")],
  ["remote", agent("d:\\CoursIA", { isolation: "remote" })],
  ["slash avant (c:/)", agent("c:/dev/roo-extensions", { isolation: "worktree" })],
  ["sous-dossier profond", agent("d:\\roo-extensions\\.claude\\worktrees\\wt-x", { isolation: "worktree" })],
  ["sans subagent_type", agent("d:\\x", { isolation: "worktree" })],
  ["ouverture forcee d'un agent non epingle", agent("d:\\roo-extensions", { subagent_type: "code-fixer", isolation: "remote" })],
];
for (const [name, p] of REWRITTEN) {
  const r = call(p);
  const u = rewrite(r);
  check("reecrit (defaut): " + name, r.code === 0 && u && !("isolation" in u) && r.stderr === "", "exit=" + r.code + " stdout=" + r.stdout + " stderr=" + r.stderr);
}
const uRemote = rewrite(call(agent("d:\\CoursIA", { isolation: "remote" })));
check("  ... la note est celle du chemin generique (remede worktree, pas interdiction seche)", uRemote && /git worktree add/.test(uRemote.prompt) && !/N'ecris aucun fichier/.test(uRemote.prompt), JSON.stringify(uRemote));

// --- Formes a laisser passer, sans reecriture ---

const PASS = [
  ["controle positif : majuscule D:\\", agent("D:\\roo-extensions", { isolation: "worktree" })],
  ["controle positif : majuscule D:\\ avec remote", agent("D:\\roo-extensions", { isolation: "remote" })],
  ["majuscule D:\\ + subagent_type + model", agent("D:\\roo-extensions", { subagent_type: "general-purpose", model: "sonnet" })],
  ["sans isolation sous d:\\", agent("d:\\CoursIA", {})],
  ["chemin POSIX", agent("/home/u/repo", { isolation: "worktree" })],
  ["chemin POSIX avec remote", agent("/home/u/repo", { isolation: "remote" })],
  ["autre outil avec isolation", agent("d:\\CoursIA", { isolation: "worktree" }, "Bash")],
  ["autre outil avec remote", agent("d:\\CoursIA", { isolation: "remote" }, "Bash")],
];
for (const [name, p] of PASS) {
  const r = call(p);
  check("passe: " + name, r.code === 0 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout + " stderr=" + r.stderr);
}

// --- Agents epingles (#5089 G1c) : inchanges ---

// La forme mesuree le 04/12 (parent gpt-6-luna) : model + isolation sous d:\\.
const p1 = call(agent("d:\\roo-extensions", { subagent_type: "terra", model: "sonnet", isolation: "worktree" }));
const u1 = rewrite(p1);
check("terra + model + worktree sous d:\\ : passe (exit 0)", p1.code === 0, "exit=" + p1.code + " stderr=" + p1.stderr);
check("  ... model et isolation retires", u1 && !("model" in u1) && !("isolation" in u1), p1.stdout);
check("  ... subagent_type et description conserves", u1 && u1.subagent_type === "terra" && u1.description === "d", p1.stdout);
check(
  "  ... le brief recoit l'interdiction d'ecrire (note seche des epingles)",
  u1 && u1.prompt.startsWith("p") && /N'ecris aucun fichier/.test(u1.prompt),
  p1.stdout
);

const p2 = call(agent("d:\\CoursIA", { subagent_type: "luna", isolation: "remote" }));
const u2 = rewrite(p2);
check("luna + remote sous d:\\ : passe, isolation retiree", p2.code === 0 && u2 && !("isolation" in u2), p2.stdout);

// Majuscule : l'isolation fonctionne, elle est gardee ; seul model part.
const p3 = call(agent("D:\\roo-extensions", { subagent_type: "sol", model: "sonnet", isolation: "worktree" }));
const u3 = rewrite(p3);
check(
  "sol + model + worktree sous D:\\ : model retire, isolation gardee, brief intact",
  p3.code === 0 && u3 && !("model" in u3) && u3.isolation === "worktree" && u3.prompt === "p",
  p3.stdout
);

const p4 = call(agent("D:\\roo-extensions", { subagent_type: "terra", model: "sonnet" }));
const u4 = rewrite(p4);
check("terra + model, sans isolation : model retire", p4.code === 0 && u4 && !("model" in u4), p4.stdout);

const p4b = call(agent("d:\\roo-extensions", { subagent_type: "muse", model: "haiku", isolation: "worktree" }));
const u4b = rewrite(p4b);
check(
  "muse (modele local) + model + worktree sous d:\\ : model et isolation retires",
  p4b.code === 0 && u4b && !("model" in u4b) && !("isolation" in u4b),
  p4b.stdout
);

const p5 = call(agent("d:\\roo-extensions", { subagent_type: "terra" }));
check("terra sans model ni isolation : passe sans reecriture", p5.code === 0 && p5.stdout === "", p5.stdout);

// --- Rollback du refus : AGENT_ISOLATION_REWRITE=0 ---

const DENY = [
  ["Agent + worktree sous d:\\", agent("d:\\CoursIA", { isolation: "worktree" })],
  ["Agent + remote sous d:\\", agent("d:\\CoursIA", { isolation: "remote" })],
  ["slash avant (c:/)", agent("c:/dev/roo-extensions", { isolation: "worktree" })],
  ["ancien nom d'outil Task", agent("d:\\roo-extensions", { isolation: "worktree" }, "Task")],
  ["sous-dossier profond", agent("d:\\roo-extensions\\.claude\\worktrees\\wt-x", { isolation: "worktree" })],
  ["subagent_type non epingle", agent("d:\\roo-extensions", { subagent_type: "general-purpose", isolation: "worktree" })],
];
for (const [name, p] of DENY) {
  const r = call(p, { AGENT_ISOLATION_REWRITE: "0" });
  check("refuse (AGENT_ISOLATION_REWRITE=0): " + name, r.code === 2 && r.stdout === "", "exit=" + r.code + " stdout=" + r.stdout);
}

const d1 = call(agent("d:\\CoursIA", { isolation: "worktree" }), { AGENT_ISOLATION_REWRITE: "0" });
check(
  "  ... message donne la reecriture (sans isolation, worktree manuel)",
  /SANS le parametre `isolation`/.test(d1.stderr) && /git worktree add/.test(d1.stderr) && /#4934/.test(d1.stderr),
  JSON.stringify(d1.stderr)
);
check("  ... message nomme le lecteur fautif", /`d:\\`/.test(d1.stderr), JSON.stringify(d1.stderr));
const d2 = call(agent("d:\\CoursIA", { isolation: "remote" }), { AGENT_ISOLATION_REWRITE: "0" });
check(
  "  ... message nomme `remote` et la retombee sur worktree",
  /`isolation: "remote"`/.test(d2.stderr) && /retomber `remote` sur `worktree`/.test(d2.stderr),
  JSON.stringify(d2.stderr)
);

// --- Combinaisons de rollbacks ---

const p8 = call(agent("d:\\roo-extensions", { subagent_type: "terra", model: "sonnet", isolation: "worktree" }), {
  AGENT_PIN_STRIP: "0",
});
const u8 = rewrite(p8);
check(
  "AGENT_PIN_STRIP=0 : terra traitee comme les autres — isolation retiree, model CONSERVE",
  p8.code === 0 && u8 && !("isolation" in u8) && u8.model === "sonnet" && /git worktree add/.test(u8.prompt),
  p8.stdout
);

const p8b = call(agent("d:\\roo-extensions", { subagent_type: "terra", model: "sonnet", isolation: "worktree" }), {
  AGENT_PIN_STRIP: "0",
  AGENT_ISOLATION_REWRITE: "0",
});
check(
  "AGENT_PIN_STRIP=0 + AGENT_ISOLATION_REWRITE=0 : terra + worktree sous d:\\ refuse",
  p8b.code === 2 && p8b.stdout === "",
  "exit=" + p8b.code
);

const p9 = call(agent("d:\\roo-extensions", { subagent_type: "terra", model: "sonnet", isolation: "worktree" }), {
  AGENT_ISOLATION_GUARD: "0",
});
const u9 = rewrite(p9);
check(
  "AGENT_ISOLATION_GUARD=0 : model retire, isolation gardee (plus refusee ni retiree)",
  p9.code === 0 && u9 && !("model" in u9) && u9.isolation === "worktree" && u9.prompt === "p",
  p9.stdout
);

const g1 = call(agent("d:\\CoursIA", { subagent_type: "general-purpose", isolation: "worktree" }), {
  AGENT_ISOLATION_GUARD: "0",
});
check(
  "AGENT_ISOLATION_GUARD=0 : agent non epingle passe intact (ni reecrit, ni refuse)",
  g1.code === 0 && g1.stdout === "",
  "exit=" + g1.code + " stdout=" + g1.stdout
);

// --- Payloads malformes : FAIL-OPEN ---

check("JSON malforme = exit 0 (fail-open)", call(null, null, "{not json").code === 0);
check("tool_input absent = exit 0", call({ tool_name: "Agent", cwd: "d:\\x" }).code === 0);

console.log(
  failures === 0
    ? "\nGUARD-AGENT-ISOLATION: " + checks + " assertions, ALL GREEN"
    : "\nGUARD-AGENT-ISOLATION: " + failures + " FAILURE(S) on " + checks + " assertions"
);
process.exit(failures === 0 ? 0 : 1);
