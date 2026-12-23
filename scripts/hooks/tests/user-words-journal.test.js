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
// son plafond, un evenement enchaine les passes, et le retard se rattrape sans perte.
const HUM = (id, text) => L({ type: "user", uuid: id, origin: { kind: "human" }, message: { content: text } });
const GIANT = (i, n) => L({ type: "assistant", uuid: "g" + i, message: { content: "x".repeat(n) } });
const texts = (file) => {
  try {
    return fs
      .readFileSync(file, "utf8")
      .split("\n")
      .filter(Boolean)
      .map((l) => JSON.parse(l).text);
  } catch (e) {
    return [];
  }
};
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
const first4 = lines4().map((e) => e.text);
check("un evenement rattrape un retard de plusieurs passes, sans perte ni doublon", first4.join("|") === "premier bloc|deuxieme bloc|troisieme bloc", first4.join("|"));
check("l'offset atteint la fin du transcript", JSON.parse(fs.readFileSync(S4, "utf8")).offsets[t4] === size4);
run4();
check("un evenement sans nouvelle ligne n'ajoute rien", lines4().length === 3, "got " + lines4().length);

// La boucle d'evenement est bornee (HOOK_MAX_PASSES = 64 passes) : un retard
// plus long que 64 plafonds n'est pas rattrape en un seul evenement, et le suivant
// finit le travail sans perte ni doublon.
const t4b = path.join(d4, "huge.jsonl");
const J4b = path.join(d4, "memory", "huge.jsonl");
const S4b = path.join(d4, "memory", "huge.state.json");
let huge = L({ type: "user", uuid: "H1", timestamp: now, origin: { kind: "human" }, message: { content: "debut" } });
for (let i = 0; Buffer.byteLength(huge) < 4.7 * 1024 * 1024; i++) huge += FILL(10000 + i);
huge += L({ type: "user", uuid: "H2", timestamp: now, origin: { kind: "human" }, message: { content: "fin" } });
fs.writeFileSync(t4b, huge);
const ENV4b = { USER_WORDS_JOURNAL: J4b, USER_WORDS_STATE: S4b, USER_WORDS_CAPTURE_MAX_BYTES: "65536", USER_WORDS_MAX_LINE_BYTES: "4096" };
run("Stop", { transcript_path: t4b }, ENV4b);
const sizeB = fs.statSync(t4b).size;
const offB = JSON.parse(fs.readFileSync(S4b, "utf8")).offsets[t4b];
check("borne d'evenement : un tres long retard n'est pas rattrape en un seul evenement", offB < sizeB && offB >= 64 * 65536 && offB <= 64 * (65536 + 4096), "offset=" + offB + " size=" + sizeB);
run("Stop", { transcript_path: t4b }, ENV4b);
check("l'evenement suivant finit le travail, sans perte ni doublon", JSON.parse(fs.readFileSync(S4b, "utf8")).offsets[t4b] === sizeB && texts(J4b).join("|") === "debut|fin", texts(J4b).join("|"));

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

// Chemin multi-bloc (revue rx#5035, ai-01) : READ_CHUNK_BYTES surchargeable, pour
// exercer les blocs sans transcripts de plusieurs Mio.

// (1) Temoin rouge sur d9e08a8a : les lignes completes qui suivent une ligne trop
// longue, DANS LE MEME BLOC, doivent etre capturees. Blocs par defaut (1 Mio),
// plafond de ligne 4096. Reproduction de la revue rx#5035 : la 1re geante (1,5 Mio)
// ouvre le transcript, donc le 1er bloc n'a pas de retour a la ligne et la passe
// entre en `discarding` ; sa fin partage le 2e bloc avec deux lignes humaines.
// La 2e (2,5 Mio) tient sur trois blocs, et sa fin partage le dernier bloc avec
// deux autres. Sur la tête d9e08a8a : 0 sur 4.
const d6 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj6-"));
const t6 = path.join(d6, "after.jsonl");
const J6 = path.join(d6, "memory", "j.jsonl");
const S6 = path.join(d6, "memory", "j.state.json");
const MI = 1024 * 1024;
const want6 = ["apres1", "apres2", "apres3", "apres4"];
const BODY6 = HUM("c0", "avant") + GIANT(1, 660) + HUM("c1", "apres1") + HUM("c2", "apres2") + GIANT(2, 860) + HUM("c3", "apres3") + HUM("c4", "apres4");
fs.writeFileSync(t6, GIANT(1, 1.5 * MI) + HUM("c1", "apres1") + HUM("c2", "apres2") + GIANT(2, 2.5 * MI) + HUM("c3", "apres3") + HUM("c4", "apres4"));
run("Stop", { transcript_path: t6 }, { USER_WORDS_JOURNAL: J6, USER_WORDS_STATE: S6, USER_WORDS_MAX_LINE_BYTES: "4096" });
const got6 = texts(J6);
check("apres une ligne geante : les lignes completes du meme bloc sont capturees", got6.join("|") === want6.join("|"), got6.join("|"));
check("apres une ligne geante : l'offset est en fin de transcript", JSON.parse(fs.readFileSync(S6, "utf8")).offsets[t6] === fs.statSync(t6).size);

// (1b) Memes geantes en tete, blocs de 256 o et plafond de ligne 256 o : le
// chemin multi-bloc, sans fichiers de plusieurs Mio.
const d6b = fs.mkdtempSync(path.join(os.tmpdir(), "uwj6b-"));
const t6b = path.join(d6b, "after.jsonl");
const J6b = path.join(d6b, "memory", "j.jsonl");
const S6b = path.join(d6b, "memory", "j.state.json");
fs.writeFileSync(t6b, GIANT(1, 660) + HUM("c1", "apres1") + HUM("c2", "apres2") + GIANT(2, 860) + HUM("c3", "apres3") + HUM("c4", "apres4"));
run("Stop", { transcript_path: t6b }, { USER_WORDS_JOURNAL: J6b, USER_WORDS_STATE: S6b, USER_WORDS_READ_CHUNK_BYTES: "256", USER_WORDS_MAX_LINE_BYTES: "256" });
const got6b = texts(J6b);
check("petits blocs : memes lignes capturees, offset en fin de transcript", got6b.join("|") === want6.join("|") && JSON.parse(fs.readFileSync(S6b, "utf8")).offsets[t6b] === fs.statSync(t6b).size, got6b.join("|"));

// (2) Temoin rouge sur d9e08a8a : SessionEnd est le dernier evenement d'un
// transcript — un retard de plusieurs passes doit etre rattrape sur cet evenement.
const d7 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj7-"));
const t7 = path.join(d7, "end.jsonl");
const J7 = path.join(d7, "memory", "j.jsonl");
const S7 = path.join(d7, "memory", "j.state.json");
fs.copyFileSync(t4, t7);
run("SessionEnd", { transcript_path: t7 }, { USER_WORDS_JOURNAL: J7, USER_WORDS_STATE: S7, USER_WORDS_CAPTURE_MAX_BYTES: "65536", USER_WORDS_MAX_LINE_BYTES: "4096" });
const got7 = texts(J7);
check("SessionEnd rattrape un retard de plusieurs passes", got7.join("|") === "premier bloc|deuxieme bloc|troisieme bloc", got7.join("|"));

// (3) Couverture : une ligne a cheval sur des blocs de 64 o, avec un caractere
// UTF-8 coupe exactement a la frontiere, est capturee intacte.
const d8 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj8-"));
const t8 = path.join(d8, "split.jsonl");
const J8 = path.join(d8, "memory", "j.jsonl");
const S8 = path.join(d8, "memory", "j.state.json");
const PRE8 = '{"type":"user","uuid":"u8","origin":{"kind":"human"},"message":{"content":"x';
const K8 = (63 - (Buffer.byteLength(PRE8) % 64) + 64) % 64;
const want8 = "x".repeat(K8 + 1) + "é€";
fs.writeFileSync(t8, HUM("v1", "ligne d avant") + PRE8 + "x".repeat(K8) + 'é€"}}\n' + HUM("v2", "ligne d apres"));
run("Stop", { transcript_path: t8 }, { USER_WORDS_JOURNAL: J8, USER_WORDS_STATE: S8, USER_WORDS_READ_CHUNK_BYTES: "64" });
const got8 = texts(J8);
check("ligne a cheval sur des blocs, caractere UTF-8 coupe en frontiere : captureee intacte", got8.join("|") === "ligne d avant|" + want8 + "|ligne d apres", got8.join("|"));

// --- #5516 : balises <ide_...> retirees du texte reinjecte, journal intact ----
// Cas mesure web2 15/12 : la balise <ide_opened_file> est collee a la parole,
// reinjectee entiere ; le journal doit garder le texte complet.
const d9 = fs.mkdtempSync(path.join(os.tmpdir(), "uwj9-"));
const t9 = path.join(d9, "s.jsonl");
const J9 = path.join(d9, "memory", "j.jsonl");
const D9 = path.join(d9, "memory", "j.done.json");
fs.mkdirSync(path.dirname(J9), { recursive: true });
const TAGGED =
  "<ide_opened_file>d:/dev/roo-extensions/CLAUDE.md</ide_opened_file>\nTu pourras lire tes messages\net faire la passation demandee?";
fs.writeFileSync(
  J9,
  JSON.stringify({ ts: now, session_id: "s9", key: "k9", text: TAGGED }) + "\n" +
    JSON.stringify({ ts: now, session_id: "s9", key: "k9b", text: "<ide_selection>const x = 1;</ide_selection>" }) + "\n"
);
const rec9 = (env) => {
  const rr = spawnSync(process.execPath, [HOOK], {
    input: JSON.stringify({ hook_event_name: "SessionStart", source: "startup", transcript_path: t9 }),
    encoding: "utf8",
    env: { ...process.env, USER_WORDS_JOURNAL: J9, USER_WORDS_DONE: D9, ...(env || {}) },
  });
  try {
    return JSON.parse(rr.stdout).hookSpecificOutput.additionalContext;
  } catch (e) {
    return "";
  }
};
let ctx9 = rec9();
check("recall strips <ide_...> tags from the re-injected text", ctx9.includes("Tu pourras lire tes messages") && ctx9.includes("passation demandee?") && ctx9.indexOf("<ide_") < 0, ctx9);
check("a message that was only editor context is not re-injected", ctx9.indexOf("const x = 1") < 0 && /1 message\(s\)/.test(ctx9), ctx9.slice(0, 220));
check("the journal itself keeps the full text with the tag", fs.readFileSync(J9, "utf8").includes("<ide_opened_file>d:/dev/roo-extensions/CLAUDE.md</ide_opened_file>"));

// --- #5516 : marquage explicite d'une consigne ponctuelle deja executee ------
const mark = (args) =>
  spawnSync(process.execPath, [HOOK, ...args], {
    encoding: "utf8",
    env: { ...process.env, USER_WORDS_JOURNAL: "", USER_WORDS_DONE: "" },
  });
let mk = mark(["--mark-done", "k9", "--journal", J9, "--date", "2026-12-15", "--session", "9cbed6e4", "--proof", "PR jsboige/roo-extensions#123"]);
check("--mark-done records an explicit mark, exit 0", mk.status === 0 && /déjà fait le 2026-12-15/.test(mk.stdout), "exit=" + mk.status + " out=" + mk.stdout + " err=" + mk.stderr);
check("the marks file sits next to the journal", fs.existsSync(D9) && JSON.parse(fs.readFileSync(D9, "utf8")).k9.date === "2026-12-15");
let mk2 = mark(["--mark-done", "k9", "--journal", J9, "--date", "2026-12-15", "--session", "9cbed6e4", "--proof", "PR jsboige/roo-extensions#123"]);
check("a second mark of the same key is refused, nothing changed", mk2.status === 1 && /already marked/.test(mk2.stderr), mk2.stderr);
let mk3 = mark(["--mark-done", "inconnu", "--journal", J9, "--date", "2026-12-15", "--session", "s", "--proof", "x"]);
check("an unknown key is refused (nothing marked by deduction)", mk3.status === 1 && /not found/.test(mk3.stderr) && !JSON.parse(fs.readFileSync(D9, "utf8")).inconnu, mk3.stderr);
let mk4 = mark(["--mark-done", "k9", "--journal", J9, "--date", "2026-12-15", "--session", "s"]);
check("a mark without proof is refused", mk4.status === 1 && /--proof/.test(mk4.stderr), mk4.stderr);
let mk5 = mark(["--mark-done", "k9b", "--journal", J9, "--date", "15/12/2026", "--session", "s", "--proof", "x"]);
check("a mark without a YYYY-MM-DD date is refused", mk5.status === 1 && /--date/.test(mk5.stderr), mk5.stderr);

fs.appendFileSync(J9, JSON.stringify({ ts: now, session_id: "s9", key: "k10", text: "consigne encore active" }) + "\n");
ctx9 = rec9();
const doneLine = ctx9.split("\n").find((l) => l.startsWith("- déjà fait le"));
check(
  "a marked entry is re-injected under « déjà fait le … » with session and proof, on one line",
  !!doneLine && doneLine.includes("déjà fait le 2026-12-15") && doneLine.includes("session 9cbed6e4") &&
    doneLine.includes("preuve : PR jsboige/roo-extensions#123") && doneLine.includes("Tu pourras lire tes messages et faire la passation demandee?"),
  ctx9
);
check(
  "active entries stay ALREADY GIVEN, marked ones sit in their own section",
  /ALREADY GIVEN/.test(ctx9) && /do NOT replay/.test(ctx9) && ctx9.indexOf(doneLine) > ctx9.indexOf("consigne encore active"),
  ctx9
);

// Recall when EVERY entry is marked: none is presented as an instruction to apply.
const J10 = path.join(d9, "memory", "only.jsonl");
fs.writeFileSync(J10, JSON.stringify({ ts: now, session_id: "s10", key: "only1", text: "tache ponctuelle" }) + "\n");
mark(["--mark-done", "only1", "--journal", J10, "--date", "2026-12-16", "--session", "s10", "--proof", "commande: cron supprime"]);
const rec10 = spawnSync(process.execPath, [HOOK], {
  input: JSON.stringify({ hook_event_name: "SessionStart", source: "startup", transcript_path: t9 }),
  encoding: "utf8",
  env: { ...process.env, USER_WORDS_JOURNAL: J10 },
});
let ctx10 = "";
try {
  ctx10 = JSON.parse(rec10.stdout).hookSpecificOutput.additionalContext;
} catch (e) {}
check(
  "all-done recall says déjà fait … and never ALREADY GIVEN",
  ctx10.includes("déjà fait le 2026-12-16") && !/ALREADY GIVEN/.test(ctx10) && /Do NOT replay/.test(ctx10) && ctx10.includes("tache ponctuelle"),
  ctx10
);

console.log(failures ? "\n" + failures + " FAIL" : "\nall green");
process.exit(failures ? 1 : 0);
