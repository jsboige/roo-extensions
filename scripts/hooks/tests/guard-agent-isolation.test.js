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
//
// #5497 (accord user du 26/12, « OK pour a) ») : `isolation: "remote"` est retire
// sous TOUT lecteur Windows, quelle que soit la casse, par la meme reecriture que
// sous lecteur en minuscule (`remote` n'est jamais accorde ; AGENT_ISOLATION_GUARD=0
// reste le contournement). `worktree` sous `D:\` ne change pas.
// #5133 (c) : `isolation: "worktree"` demande depuis un lecteur synchronise
// (DriveFS, #4875) est refuse d'avance pour un agent non epingle (message :
// lecteur + remede) ; un agent epingle recoit la reecriture. Detection : dossier
// `Mon Drive` / `My Drive` a la racine, ou AGENT_ISOLATION_SYNC_DRIVES (tests, CI).
//
// Suite de rx#5839 (revue ai-01 du 26/12) : une lettre nue dans
// AGENT_ISOLATION_SYNC_DRIVES vaut sa racine (`G,H`) ; `isSyncedDrive` est
// exporte et recoit un `exists` injecte -- un faux dossier `Mon Drive` dans un
// dossier temporaire donne son temoin automatise a la sonde par dossier, qui
// decide sur un siege sans declaration (le runner Linux n'a pas de lecteur `G:\`).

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

// --- #5497 (accord user 26/12) : `remote` retire sous TOUT lecteur Windows ---

const r7a = call(agent("D:\\roo-extensions", { subagent_type: "general-purpose", model: "sonnet", isolation: "remote" }));
const u7a = rewrite(r7a);
check("remote sous D:\\ (majuscule) : passe en reecriture (exit 0, jamais refuse)", r7a.code === 0 && r7a.stderr === "", "exit=" + r7a.code + " stderr=" + r7a.stderr);
check("  ... isolation retiree, model conserve", u7a && !("isolation" in u7a) && u7a.model === "sonnet", r7a.stdout);
check(
  "  ... note #5497 : remote retire, remede worktree, sans la mention 'lecteur en minuscule'",
  u7a && /#5497/.test(u7a.prompt) && /git worktree add/.test(u7a.prompt) && /checkout de l'appelant/.test(u7a.prompt) && !/lecteur en minuscule/.test(u7a.prompt),
  r7a.stdout
);
check("  ... permissionDecision allow", /"permissionDecision":"allow"/.test(r7a.stdout), r7a.stdout);

const R5497 = [
  ["remote sous D:/ (majuscule, slash)", agent("D:/CoursIA", { isolation: "remote" })],
  ["remote sous D:\\ via l'ancien nom Task", agent("D:\\roo-extensions", { isolation: "remote" }, "Task")],
  ["remote sous d:\\ (minuscule, inchange)", agent("d:\\CoursIA", { isolation: "remote" })],
];
for (const [name, p] of R5497) {
  const r = call(p);
  const u = rewrite(r);
  check("reecrit (#5497): " + name, r.code === 0 && u && !("isolation" in u) && r.stderr === "", "exit=" + r.code + " stdout=" + r.stdout + " stderr=" + r.stderr);
}

const r7p = call(agent("D:\\roo-extensions", { subagent_type: "terra", model: "sonnet", isolation: "remote" }));
const u7p = rewrite(r7p);
check(
  "terra + model + remote sous D:\\ : model et isolation retires, note seche #5497",
  r7p.code === 0 && u7p && !("model" in u7p) && !("isolation" in u7p) && /#5497/.test(u7p.prompt) && /N'ecris aucun fichier/.test(u7p.prompt),
  r7p.stdout
);

const r7g = call(agent("D:\\roo-extensions", { isolation: "remote" }), { AGENT_ISOLATION_GUARD: "0" });
check("contournement AGENT_ISOLATION_GUARD=0 : remote sous D:\\ passe intact", r7g.code === 0 && r7g.stdout === "", "exit=" + r7g.code + " stdout=" + r7g.stdout);

const r7d = call(agent("D:\\roo-extensions", { isolation: "remote" }), { AGENT_ISOLATION_REWRITE: "0" });
check("AGENT_ISOLATION_REWRITE=0 : remote sous D:\\ refuse (exit 2, stdout vide)", r7d.code === 2 && r7d.stdout === "", "exit=" + r7d.code + " stdout=" + r7d.stdout);
check(
  "  ... message #5497 nomme le parametre, la retombee worktree et le remede",
  /#5497/.test(r7d.stderr) && /`isolation: "remote"`/.test(r7d.stderr) && /retomber `remote` sur `worktree`/.test(r7d.stderr) && /SANS le parametre `isolation`/.test(r7d.stderr),
  JSON.stringify(r7d.stderr)
);

const r7w = call(agent("D:\\roo-extensions", { subagent_type: "general-purpose", isolation: "worktree" }));
check("temoin #5497 : worktree sous D:\\ reste intact (ni reecrit, ni refuse)", r7w.code === 0 && r7w.stdout === "", "exit=" + r7w.code + " stdout=" + r7w.stdout);

// --- #5133 (c) : worktree isole depuis un lecteur synchronise (DriveFS) ---

const SYNC = { AGENT_ISOLATION_SYNC_DRIVES: "G:" };
const s1 = call(agent("G:\\Mon Drive\\Maintenance", { subagent_type: "general-purpose", isolation: "worktree" }), SYNC);
check("worktree sous G:\\ (lecteur synchronise) : refuse (exit 2, stdout vide)", s1.code === 2 && s1.stdout === "", "exit=" + s1.code + " stdout=" + s1.stdout);
check(
  "  ... le message nomme le lecteur G:\\ et la cause (#5133, DriveFS)",
  /#5133 c/.test(s1.stderr) && /`G:\\`/.test(s1.stderr) && /lecteur synchronise/.test(s1.stderr) && /DriveFS/.test(s1.stderr),
  JSON.stringify(s1.stderr)
);
check(
  "  ... le message donne le remede (relancer SANS isolation, ou disque local)",
  /SANS le parametre `isolation`/.test(s1.stderr) && /disque local/.test(s1.stderr) && /git worktree add/.test(s1.stderr),
  JSON.stringify(s1.stderr)
);

const s2 = call(agent("g:\\Mon Drive\\Maintenance", { isolation: "worktree" }), SYNC);
check(
  "worktree sous g:\\ (minuscule, lecteur synchronise) : refuse aussi par la branche synchronisee",
  s2.code === 2 && s2.stdout === "" && /#5133 c/.test(s2.stderr),
  "exit=" + s2.code + " stderr=" + s2.stderr
);

const s3 = call(agent("G:\\Mon Drive\\Maintenance", { isolation: "remote" }), SYNC);
const u3s = rewrite(s3);
check(
  "remote sous G:\\ synchronise : retire (#5497, reecriture), pas refuse",
  s3.code === 0 && u3s && !("isolation" in u3s) && /#5497/.test(u3s.prompt),
  "exit=" + s3.code + " stdout=" + s3.stdout
);

const s4 = call(agent("G:\\Mon Drive\\Maintenance", { subagent_type: "terra", model: "sonnet", isolation: "worktree" }), SYNC);
const u4s = rewrite(s4);
check(
  "terra + model + worktree sous G:\\ synchronise : reecriture (exit 0), model et isolation retires",
  s4.code === 0 && u4s && !("model" in u4s) && !("isolation" in u4s),
  "exit=" + s4.code + " stdout=" + s4.stdout
);
check(
  "  ... note seche #5133 nommant le lecteur synchronise",
  u4s && /#5133/.test(u4s.prompt) && /N'ecris aucun fichier/.test(u4s.prompt) && /`G:\\`/.test(u4s.prompt),
  s4.stdout
);

const s5 = call(agent("G:\\Mon Drive\\Maintenance", { isolation: "worktree" }), { AGENT_ISOLATION_SYNC_DRIVES: "G:", AGENT_ISOLATION_GUARD: "0" });
check("contournement AGENT_ISOLATION_GUARD=0 : worktree sous G:\\ passe intact", s5.code === 0 && s5.stdout === "", "exit=" + s5.code + " stdout=" + s5.stdout);

const s6 = call(agent("D:\\roo-extensions", { subagent_type: "general-purpose", isolation: "worktree" }), SYNC);
check("temoin : worktree sous D:\\ avec G: declare synchronise : passe intact (majuscule)", s6.code === 0 && s6.stdout === "", "exit=" + s6.code + " stdout=" + s6.stdout);

const s7 = call(agent("G:\\Mon Drive\\Maintenance", { isolation: "worktree" }), { AGENT_ISOLATION_SYNC_DRIVES: "G:", AGENT_ISOLATION_REWRITE: "0" });
check("AGENT_ISOLATION_REWRITE=0 : worktree sous G:\\ refuse aussi (exit 2)", s7.code === 2 && s7.stdout === "", "exit=" + s7.code + " stdout=" + s7.stdout);

// --- Suite de rx#5839 : lettre nue dans la variable, temoin automatise de la sonde par dossier ---

const s8 = call(agent("H:\\Mon Drive\\Maintenance", { subagent_type: "general-purpose", isolation: "worktree" }), { AGENT_ISOLATION_SYNC_DRIVES: "G,H" });
check(
  "lettre nue (`H` dans `G,H`) : le lecteur declare est refuse (exit 2, stdout vide), lecteur nomme",
  s8.code === 2 && s8.stdout === "" && /#5133 c/.test(s8.stderr) && /`H:\\`/.test(s8.stderr),
  "exit=" + s8.code + " stderr=" + s8.stderr
);

const s9 = call(agent("D:\\roo-extensions", { subagent_type: "general-purpose", isolation: "worktree" }), { AGENT_ISOLATION_SYNC_DRIVES: "G,H" });
check("lettre nue : temoin D:\\ reste intact quand `G,H` sont declares", s9.code === 0 && s9.stdout === "", "exit=" + s9.code + " stdout=" + s9.stdout);

const os = require("os");
const fs = require("fs");
const { isSyncedDrive } = require(HOOK);
check("isSyncedDrive est exporte par le hook (couture de test, require.main le garde)", typeof isSyncedDrive === "function");

const savedSyncDrives = process.env.AGENT_ISOLATION_SYNC_DRIVES;
delete process.env.AGENT_ISOLATION_SYNC_DRIVES;
// Faux lecteur : seule la lettre `G:` est redirigee vers le dossier temporaire.
const fakeDrive = fs.mkdtempSync(path.join(os.tmpdir(), "guard-sync-"));
fs.mkdirSync(path.join(fakeDrive, "Mon Drive"));
const fakeExists = (p) => p.startsWith("G:") && fs.existsSync(path.join(fakeDrive, p.slice(3)));
check(
  "sonde par dossier, `exists` injecte (faux `Mon Drive` temporaire, sans variable) : G:\\Mon Drive\\Maintenance -> synchronise",
  isSyncedDrive("G:\\Mon Drive\\Maintenance", fakeExists) === true
);
check("  ... meme sonde : D:\\roo-extensions (aucun faux dossier sur D:) -> non synchronise", isSyncedDrive("D:\\roo-extensions", fakeExists) === false);
check("  ... meme sonde : H:\\x (aucun dossier) -> non synchronise", isSyncedDrive("H:\\x", fakeExists) === false);
check("  ... dossier `My Drive` (interface anglaise) reconnu aussi", isSyncedDrive("J:\\x", (p) => p === "J:\\My Drive") === true);
check(
  "  ... sans `exists` : la sonde par defaut reste fs.existsSync (valeur du siege)",
  isSyncedDrive("G:\\Mon Drive\\Maintenance") === (fs.existsSync("G:\\Mon Drive") || fs.existsSync("G:\\My Drive"))
);
process.env.AGENT_ISOLATION_SYNC_DRIVES = "G,H";
check(
  "  ... lettre nue declaree : la sonde n'est pas appelee (declaration d'abord)",
  isSyncedDrive("H:\\x", () => {
    throw new Error("sonde appelee");
  }) === true
);
if (savedSyncDrives === undefined) delete process.env.AGENT_ISOLATION_SYNC_DRIVES;
else process.env.AGENT_ISOLATION_SYNC_DRIVES = savedSyncDrives;
fs.rmSync(fakeDrive, { recursive: true, force: true });

// --- Payloads malformes : FAIL-OPEN ---

check("JSON malforme = exit 0 (fail-open)", call(null, null, "{not json").code === 0);
check("tool_input absent = exit 0", call({ tool_name: "Agent", cwd: "d:\\x" }).code === 0);

console.log(
  failures === 0
    ? "\nGUARD-AGENT-ISOLATION: " + checks + " assertions, ALL GREEN"
    : "\nGUARD-AGENT-ISOLATION: " + failures + " FAILURE(S) on " + checks + " assertions"
);
process.exit(failures === 0 ? 0 : 1);
