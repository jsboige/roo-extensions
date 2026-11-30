#!/usr/bin/env node
// Tests du hook user-words-journal — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/user-words-journal.test.js     # exit 0 = tout vert
//
// Chaque cas pipe un payload reel (spawnSync du VRAI hook) sur un transcript
// fabrique avec les formes MESUREES le 20/10 dans un transcript ai-01 :
// prompt tape (type:user + origin human), message mid-turn (attachment
// queued_command + origin human), et les quatre formes qui ne sont PAS des
// paroles du user (cron sans origin, task-notification, isMeta, resume de
// compaction). La contre-epreuve est structurante : un journal qui capture
// le bruit noie la parole, un journal qui rate le mid-turn rate le cas fondateur.

const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const HOOK = path.join(__dirname, "..", "user-words-journal.js");
const DIR = fs.mkdtempSync(path.join(os.tmpdir(), "uwj-"));
const TRANSCRIPT = path.join(DIR, "session.jsonl");
const JOURNAL = path.join(DIR, "memory", "user-words-journal.jsonl");
const STATE = path.join(DIR, "memory", "user-words-journal.state.json");

let failures = 0;
function check(name, cond, detail) {
  if (cond) console.log("  ok   " + name);
  else {
    failures += 1;
    console.log("  FAIL " + name + (detail ? " -- " + detail : ""));
  }
}

function run(event, extra, env) {
  const payload = JSON.stringify({
    session_id: "s1",
    transcript_path: TRANSCRIPT,
    cwd: DIR,
    hook_event_name: event,
    ...(extra || {}),
  });
  const r = spawnSync(process.execPath, [HOOK], { input: payload, encoding: "utf8", env: { ...process.env, ...(env || {}) } });
  return { code: r.status, out: r.stdout || "" };
}

function journal() {
  try {
    return fs.readFileSync(JOURNAL, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
  } catch (e) {
    return [];
  }
}

const now = new Date().toISOString();
const old = new Date(Date.now() - 10 * 86400000).toISOString();
const L = (o) => JSON.stringify(o) + "\n";

// --- Transcript, premiere tranche ---------------------------------------
fs.writeFileSync(
  TRANSCRIPT,
  L({ type: "user", uuid: "u1", timestamp: now, origin: { kind: "human" }, message: { role: "user", content: "Go pour tes recos" } }) +
    L({ type: "user", uuid: "u2", timestamp: now, message: { content: "<command-message>coordinate</command-message>\n<command-name>/coordinate</command-name>" } }) +
    L({ type: "user", uuid: "u3", timestamp: now, isMeta: true, origin: { kind: "human" }, message: { content: "# Coordination skill body" } }) +
    L({ type: "user", uuid: "u4", timestamp: now, origin: { kind: "task-notification" }, message: { content: "<task-notification>x</task-notification>" } }) +
    L({ type: "user", uuid: "u5", timestamp: now, isCompactSummary: true, message: { content: "This session is being continued" } }) +
    L({ type: "user", uuid: "u6", timestamp: now, message: { content: [{ type: "tool_result", tool_use_id: "t", content: "human" }] } }) +
    L({ type: "attachment", uuid: "a1", timestamp: now, attachment: { type: "queued_command", origin: { kind: "human" }, source_uuid: "src-1", timestamp: now, prompt: [{ type: "text", text: "Et puis note accessoirement" }] } }) +
    L({ type: "attachment", uuid: "a2", timestamp: now, attachment: { type: "queued_command", origin: { kind: "task-notification" }, source_uuid: "src-2", prompt: "<task-notification>y</task-notification>" } }) +
    L({ type: "user", uuid: "u7", timestamp: now, origin: { kind: "human" }, message: { content: "<command-name>/coordinate</command-name>" } }) +
    L({ type: "user", uuid: "u8", timestamp: now, origin: { kind: "human" }, message: { content: "<command-name>/executor</command-name>\n<command-args>prends #4293</command-args>" } }) +
    // ligne a moitie ecrite : ne doit pas etre lue avant d'etre complete
    '{"type":"user","uuid":"u9","origin":{"kind":"human"},"message":{"content":"plus tard'
);

let r = run("Stop", null, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE });
let j = journal();
check("Stop exits 0", r.code === 0, "exit=" + r.code);
check("Stop writes nothing to stdout", r.out === "", JSON.stringify(r.out));
check("typed prompt captured verbatim", j.some((e) => e.text === "Go pour tes recos"));
check("mid-turn queued_command captured", j.some((e) => e.text === "Et puis note accessoirement" && e.key === "src-1"));
check("slash command with args kept as '/cmd args'", j.some((e) => e.text === "/executor prends #4293"));
check("bare slash command dropped", !j.some((e) => /coordinate/.test(e.text)));
check("cron / isMeta / notification / summary / tool_result not captured", j.length === 3, "got " + j.length + ": " + j.map((e) => e.text).join(" | "));
check("half-written line not read yet", !j.some((e) => /plus tard/.test(e.text)));

// --- Deuxieme passe : idempotence + reprise a l'offset -------------------
r = run("Stop", null, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE });
check("second Stop with no new line adds nothing", journal().length === 3, "got " + journal().length);

fs.appendFileSync(TRANSCRIPT, '"}}\n' + L({ type: "user", uuid: "u1", timestamp: now, origin: { kind: "human" }, message: { content: "Go pour tes recos" } }));
r = run("PreCompact", null, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE });
j = journal();
check("PreCompact captures the completed line", j.some((e) => e.text === "plus tard"));
check("an already seen uuid is not duplicated", j.filter((e) => e.text === "Go pour tes recos").length === 1);

// --- Compteur de compactions (#1997 etape 2) ------------------------------
const COMPACTIONS = path.join(DIR, "memory", "compactions.jsonl");
function compactions(file) {
  try {
    return fs.readFileSync(file || COMPACTIONS, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
  } catch (e) {
    return [];
  }
}
let c = compactions();
check("PreCompact counts one compaction next to the journal, Stop counts none", c.length === 1, "got " + c.length);
check(
  "the count line carries session, machine and trigger, never transcript text",
  c.length === 1 && c[0].session_id === "s1" && c[0].machine === os.hostname().toLowerCase() &&
    c[0].trigger === "" && !Number.isNaN(Date.parse(c[0].ts)) && Object.keys(c[0]).sort().join() === "machine,session_id,trigger,ts",
  JSON.stringify(c[0])
);
run("PreCompact", { trigger: "auto" }, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE });
c = compactions();
check("each PreCompact adds one line, with its trigger", c.length === 2 && c[1].trigger === "auto", JSON.stringify(c));
fs.appendFileSync(TRANSCRIPT, L({ type: "user", uuid: "u10", timestamp: now, origin: { kind: "human" }, message: { content: "apres le compteur coupe" } }));
r = run("PreCompact", null, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE, USER_WORDS_COMPACTION_COUNTER: "0" });
check("kill-switch USER_WORDS_COMPACTION_COUNTER=0 writes no count", compactions().length === 2, "got " + compactions().length);
check("kill-switch leaves the capture running", journal().some((e) => e.text === "apres le compteur coupe"));
const C2 = path.join(DIR, "c2", "compactions.jsonl");
r = run("PreCompact", { transcript_path: path.join(DIR, "absent.jsonl") }, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE, USER_WORDS_COMPACTIONS: C2 });
check("a capture that cannot read its transcript still counts, exit 0", r.code === 0 && compactions(C2).length === 1, "exit=" + r.code + " got " + compactions(C2).length);

// --- Recall ---------------------------------------------------------------
fs.appendFileSync(JOURNAL, JSON.stringify({ ts: old, session_id: "s0", key: "old", text: "vieille consigne" }) + "\n");
r = run("SessionStart", { source: "compact" }, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE });
let ctx = "";
try {
  ctx = JSON.parse(r.out).hookSpecificOutput.additionalContext;
} catch (e) {}
check("SessionStart exits 0", r.code === 0, "exit=" + r.code);
check("SessionStart emits additionalContext", /ALREADY GIVEN/.test(ctx), r.out.slice(0, 200));
check("recall carries the mid-turn message", ctx.indexOf("Et puis note accessoirement") >= 0);
check("recall drops entries older than the window", ctx.indexOf("vieille consigne") < 0);

r = run("SessionStart", { source: "startup" }, { USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE, USER_WORDS_RECALL_MAX_CHARS: "40" });
try {
  ctx = JSON.parse(r.out).hookSpecificOutput.additionalContext;
} catch (e) {
  ctx = "";
}
check("budget keeps the newest and names the overflow", ctx.indexOf("plus tard") >= 0 && /beyond the budget/.test(ctx), ctx.slice(0, 300));

// --- Fail-open ------------------------------------------------------------
let bad = spawnSync(process.execPath, [HOOK], { input: "not json", encoding: "utf8" });
check("malformed payload exits 0 silently", bad.status === 0 && !bad.stdout);
bad = spawnSync(process.execPath, [HOOK], {
  input: JSON.stringify({ hook_event_name: "Stop", transcript_path: path.join(DIR, "absent.jsonl") }),
  encoding: "utf8",
  env: { ...process.env, USER_WORDS_JOURNAL: JOURNAL, USER_WORDS_STATE: STATE },
});
check("missing transcript exits 0", bad.status === 0);
bad = spawnSync(process.execPath, [HOOK], {
  input: JSON.stringify({ hook_event_name: "SessionStart", transcript_path: path.join(DIR, "nowhere", "x.jsonl") }),
  encoding: "utf8",
});
check("no journal yet: SessionStart exits 0 and says nothing", bad.status === 0 && !bad.stdout);

// --- Default location = the workspace memory directory ----------------------
const d2 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj2-"));
const t2 = path.join(d2, "s.jsonl");
fs.writeFileSync(t2, L({ type: "user", uuid: "x1", timestamp: now, origin: { kind: "human" }, message: { content: "ici" } }));
spawnSync(process.execPath, [HOOK], { input: JSON.stringify({ hook_event_name: "Stop", transcript_path: t2 }), encoding: "utf8" });
check("default journal lands in <transcript dir>/memory/", fs.existsSync(path.join(d2, "memory", "user-words-journal.jsonl")));

// --- Backfill at install time, then chronological recall across sessions ---
const d3 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj3-"));
const t1 = new Date(Date.now() - 2 * 86400000).toISOString();
const t3 = new Date(Date.now() - 1 * 86400000).toISOString();
fs.writeFileSync(path.join(d3, "b-newer.jsonl"), L({ type: "user", uuid: "n1", timestamp: t3, origin: { kind: "human" }, message: { content: "hier" } }));
fs.writeFileSync(path.join(d3, "a-older.jsonl"), L({ type: "user", uuid: "o1", timestamp: t1, origin: { kind: "human" }, message: { content: "avant-hier" } }));
const bf = spawnSync(process.execPath, [HOOK, "--backfill", d3, "7"], { encoding: "utf8" });
check("backfill reports both transcripts", /backfilled 2 transcript/.test(bf.stdout), bf.stdout);
const rec = spawnSync(process.execPath, [HOOK], {
  input: JSON.stringify({ hook_event_name: "SessionStart", source: "startup", transcript_path: path.join(d3, "new.jsonl") }),
  encoding: "utf8",
});
let ctx3 = "";
try {
  ctx3 = JSON.parse(rec.stdout).hookSpecificOutput.additionalContext;
} catch (e) {}
check("recall is chronological across sessions", ctx3.indexOf("avant-hier") >= 0 && ctx3.indexOf("avant-hier") < ctx3.indexOf("] hier"), ctx3);

// --- Lecture bornee (defaut mesure le 30/11) -------------------------------
// Deux transcripts de 289 Mo mesures sur ce siege : un offset en retard
// (installation neuve, backfill, reecriture) faisait allouer TOUT le delta d'un
// Buffer.alloc a chaque fin de tour. Le contrat : une passe ne depasse jamais
// son plafond, et le retard se rattrape sur les passes suivantes, sans perte.
const d4 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj4-"));
const t4 = path.join(d4, "big.jsonl");
const J4 = path.join(d4, "memory", "j.jsonl");
const S4 = path.join(d4, "memory", "j.state.json");
const FILL = (i) => L({ type: "assistant", uuid: "f" + i, message: { content: "x".repeat(1000) } });
let big = L({ type: "user", uuid: "h1", timestamp: now, origin: { kind: "human" }, message: { content: "premier bloc" } });
for (let i = 0; Buffer.byteLength(big) < 100 * 1024; i++) big += FILL(i);
big += L({ type: "user", uuid: "h2", timestamp: now, origin: { kind: "human" }, message: { content: "deuxieme bloc" } });
for (let i = 0; Buffer.byteLength(big) < 200 * 1024; i++) big += FILL(i);
big += L({ type: "user", uuid: "h3", timestamp: now, origin: { kind: "human" }, message: { content: "troisieme bloc" } });
fs.writeFileSync(t4, big);

const ENV4 = { USER_WORDS_JOURNAL: J4, USER_WORDS_STATE: S4, USER_WORDS_CAPTURE_MAX_BYTES: "65536", USER_WORDS_MAX_LINE_BYTES: "4096" };
const run4 = () => run("Stop", { transcript_path: t4 }, ENV4);
const lines4 = () => {
  try {
    return fs
      .readFileSync(J4, "utf8")
      .split("\n")
      .filter(Boolean)
      .map((l) => JSON.parse(l));
  } catch (e) {
    return [];
  }
};

const size4 = fs.statSync(t4).size;
run4();
check("plafond d'une passe : seule la 1re ligne humaine est lue", lines4().length === 1 && lines4()[0].text === "premier bloc", JSON.stringify(lines4().map((e) => e.text)));
const off1 = JSON.parse(fs.readFileSync(S4, "utf8")).offsets[t4];
check("l'offset avance sans sauter au bout du transcript", off1 > 0 && off1 < size4, "offset=" + off1 + " size=" + size4);
check("le plafond est respecte a une ligne pres", off1 > 60 * 1024 && off1 <= 65536 + 4096, "offset=" + off1);
for (let i = 0; i < 6; i++) run4();
const texts4 = lines4().map((e) => e.text);
check("les passes suivantes rattrapent le retard, sans perte ni doublon", texts4.join("|") === "premier bloc|deuxieme bloc|troisieme bloc", texts4.join("|"));

// Une seule ligne plus longue que la fenetre de lecture doit etre sautee (jamais
// tamponnee) sans casser l'alignement : la ligne suivante reste capturee, et
// l'offset progresse a chaque passe au lieu de rester bloque sur la geante.
const d5 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj5-"));
const t5 = path.join(d5, "long.jsonl");
const J5 = path.join(d5, "memory", "j.jsonl");
const S5 = path.join(d5, "memory", "j.state.json");
fs.writeFileSync(
  t5,
  L({ type: "user", uuid: "L1", timestamp: now, origin: { kind: "human" }, message: { content: "A".repeat(4096) } }) +
    L({ type: "user", uuid: "L2", timestamp: now, origin: { kind: "human" }, message: { content: "apres la ligne geante" } })
);
const ENV5 = { USER_WORDS_JOURNAL: J5, USER_WORDS_STATE: S5, USER_WORDS_CAPTURE_MAX_BYTES: "512", USER_WORDS_MAX_LINE_BYTES: "256" };
for (let i = 0; i < 15; i++) run("Stop", { transcript_path: t5 }, ENV5);
const texts5 = (() => {
  try {
    return fs
      .readFileSync(J5, "utf8")
      .split("\n")
      .filter(Boolean)
      .map((l) => JSON.parse(l).text);
  } catch (e) {
    return [];
  }
})();
check("ligne au-dela du plafond de ligne : ignoree, jamais tamponnee", !texts5.some((t) => /^AAAA/.test(t)), texts5.join("|"));
check("l'alignement revient apres la ligne geante : la suivante est capturee", texts5.indexOf("apres la ligne geante") >= 0, texts5.join("|"));
check("progression garantie : l'offset atteint la fin", JSON.parse(fs.readFileSync(S5, "utf8")).offsets[t5] === fs.statSync(t5).size, JSON.stringify(JSON.parse(fs.readFileSync(S5, "utf8")).offsets));

console.log(failures ? "\n" + failures + " FAIL" : "\nall green");
process.exit(failures ? 1 : 0);
