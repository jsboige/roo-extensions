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

// --- #5829 : rattrapage au demarrage ---------------------------------------
// Mesure web1 26/12 : une session interrompue en plein tour (fenetre fermee,
// processus tue) ne declenche ni Stop ni PreCompact. Son offset reste en
// retard, ou l'etat n'a jamais entendu parler de son transcript, et la
// derniere parole du user reste dans le transcript : 1 perdue sur 4 en 30 j.
// Chaque demarrage rattrape maintenant les transcripts du meme dossier projet
// modifies dans la fenetre de rappel, sous UN budget d'octets partage.
const cuDir = () => fs.mkdtempSync(path.join(os.tmpdir(), "uwj-cu-"));
const cuPaths = (d) => ({ J: path.join(d, "memory", "j.jsonl"), S: path.join(d, "memory", "j.state.json") });
const cuStart = (tp, o, env) =>
  spawnSync(process.execPath, [HOOK], {
    input: JSON.stringify({ hook_event_name: "SessionStart", source: "startup", transcript_path: tp }),
    encoding: "utf8",
    env: { ...process.env, USER_WORDS_JOURNAL: o.J, USER_WORDS_STATE: o.S, ...(env || {}) },
  });
const cuEvent = (event, tp, o) =>
  spawnSync(process.execPath, [HOOK], {
    input: JSON.stringify({ hook_event_name: event, session_id: "s", transcript_path: tp }),
    encoding: "utf8",
    env: { ...process.env, USER_WORDS_JOURNAL: o.J, USER_WORDS_STATE: o.S },
  });
const cuCtx = (r) => {
  try {
    return JSON.parse(r.stdout).hookSpecificOutput.additionalContext;
  } catch (e) {
    return "";
  }
};
const cuOffsets = (o) => {
  try {
    return JSON.parse(fs.readFileSync(o.S, "utf8")).offsets;
  } catch (e) {
    return {};
  }
};
// Une ligne non humaine de 207 o : sous le plafond de ligne du test de budget.
const TINY = (i) => L({ type: "assistant", uuid: "t" + i, message: { content: "y".repeat(150) } });

// (1) Temoin rouge sur le code d'avant #5829 : sess-a s'est terminee EN PLEIN
// TOUR (derniere ligne coupee, jamais de Stop). Le demarrage de sess-b doit
// reprendre sa parole, et la reinjecter a ce meme demarrage.
const cuA = cuDir();
const cuA1 = path.join(cuA, "sess-a.jsonl");
const cuA2 = path.join(cuA, "sess-b.jsonl");
fs.writeFileSync(cuA1, HUM("a1", "parole de la session interrompue") + '{"type":"user","uuid":"a2","origin":{"kind":"human"},"message":{"content":"coupee en plein');
fs.writeFileSync(cuA2, "");
const cuAo = cuPaths(cuA);
const cuAr = cuStart(cuA2, cuAo);
check(
  "#5829 session interrompue en plein tour : sa parole entre au journal au demarrage suivant",
  texts(cuAo.J).join("|") === "parole de la session interrompue",
  texts(cuAo.J).join("|")
);
check("#5829 ... et ce demarrage la reinjecte", cuCtx(cuAr).indexOf("parole de la session interrompue") >= 0, cuCtx(cuAr).slice(0, 200));
check("#5829 ... sans rien inventer pour la ligne coupee", cuAr.status === 0 && !/coupee en plein/.test(cuCtx(cuAr)), "exit=" + cuAr.status);
cuStart(cuA2, cuAo);
check("#5829 un deuxieme demarrage n'ajoute rien", texts(cuAo.J).length === 1, "got " + texts(cuAo.J).length);

// (2) Un transcript que l'etat ne connait pas (aucun offset) est repris depuis
// le debut ; un transcript deja a jour n'est pas relu.
const cuB = cuDir();
const cuB1 = path.join(cuB, "connue.jsonl");
const cuB2 = path.join(cuB, "inconnue.jsonl");
fs.writeFileSync(cuB1, HUM("b1", "deja journalisee"));
fs.writeFileSync(cuB2, HUM("b2", "jamais vue par l'etat"));
const cuBo = cuPaths(cuB);
fs.mkdirSync(path.dirname(cuBo.S), { recursive: true });
fs.writeFileSync(cuBo.S, JSON.stringify({ offsets: { [cuB1]: fs.statSync(cuB1).size }, seen: ["b1"] }));
cuStart(cuB1, cuBo);
check(
  "#5829 un transcript inconnu de l'etat est repris depuis le debut, un transcript a jour n'est pas relu",
  texts(cuBo.J).join("|") === "jamais vue par l'etat",
  texts(cuBo.J).join("|")
);
check(
  "#5829 l'etat connait maintenant les deux transcripts",
  Object.keys(cuOffsets(cuBo)).sort().join() === [cuB1, cuB2].sort().join(),
  JSON.stringify(cuOffsets(cuBo))
);

// (2b) Hors fenetre : jamais lu. Ce type de siege porte des dizaines de Go de
// transcripts ; un transcript modifie il y a 10 j n'est pas touche.
const cuB3 = path.join(cuB, "vieux.jsonl");
const cuPast = new Date(Date.now() - 10 * 86400000);
fs.writeFileSync(cuB3, HUM("b3", "parole hors fenetre"));
fs.utimesSync(cuB3, cuPast, cuPast);
cuStart(cuB1, cuBo);
check("#5829 un transcript modifie hors de la fenetre de rappel n'est jamais lu", !texts(cuBo.J).some((t) => /hors fenetre/.test(t)), texts(cuBo.J).join("|"));

// (3) Deux sessions : une soeur tourne encore. Chaque parole est ecrite UNE
// fois, et le Stop de la soeur n'ecrit pas la sienne une seconde fois.
const cuC = cuDir();
const cuC1 = path.join(cuC, "soeur.jsonl");
const cuC2 = path.join(cuC, "mienne.jsonl");
fs.writeFileSync(cuC1, HUM("c1", "parole de la session soeur"));
fs.writeFileSync(cuC2, HUM("c2", "parole de la session courante"));
const cuCo = cuPaths(cuC);
cuStart(cuC2, cuCo);
check(
  "#5829 deux sessions : les deux paroles sont au journal, une fois chacune",
  texts(cuCo.J).slice().sort().join("|") === "parole de la session courante|parole de la session soeur",
  texts(cuCo.J).join("|")
);
fs.appendFileSync(cuC1, HUM("c3", "parole suivante de la soeur"));
cuEvent("Stop", cuC1, cuCo);
check(
  "#5829 puis le Stop de la soeur : rien deux fois, la suite une fois",
  texts(cuCo.J).slice().sort().join("|") === "parole de la session courante|parole de la session soeur|parole suivante de la soeur",
  texts(cuCo.J).join("|")
);

// (3b) Le meme transcript lu par DEUX hooks A LA FOIS (le Stop de la soeur et
// le rattrapage d'un demarrage). L'etat est un lire-modifier-ecrire : la cle
// vue decide entre deux captures qui se suivent, pas entre deux qui
// s'entrelacent — toutes deux chargeraient l'etat avant que l'une l'ecrive,
// et la parole serait au journal deux fois. Un verrou borne les serialise.
const cuD = cuDir();
const cuD1 = path.join(cuD, "soeur.jsonl");
const cuD2 = path.join(cuD, "mienne.jsonl");
const cuDo = cuPaths(cuD);
fs.writeFileSync(cuD2, "");
const cuBody = [];
for (let i = 0; i < 2900; i++) cuBody.push(FILL(i));
cuBody.push(HUM("d1", "parole disputee"));
fs.writeFileSync(cuD1, cuBody.join(""));
const RACE =
  'const { spawn } = require("child_process");' +
  'const hook = process.argv[1], t = process.argv[2], u = process.argv[3];' +
  'const opt = { stdio: ["pipe", "ignore", "ignore"] };' +
  'const a = spawn(process.execPath, [hook], opt);' +
  'a.stdin.end(JSON.stringify({ hook_event_name: "Stop", session_id: "s", transcript_path: t }));' +
  'const b = spawn(process.execPath, [hook], opt);' +
  'b.stdin.end(JSON.stringify({ hook_event_name: "SessionStart", source: "startup", transcript_path: u }));' +
  "let done = 0, code = 0;" +
  "const fin = (c) => { code = code || c; if (++done === 2) process.exit(code); };" +
  "a.on('exit', fin); b.on('exit', fin);";
let cuDup = 0;
let cuBad = 0;
const RACES = 8;
for (let i = 0; i < RACES; i++) {
  for (const f of [cuDo.J, cuDo.S]) if (fs.existsSync(f)) fs.unlinkSync(f);
  const rr = spawnSync(process.execPath, ["-e", RACE, HOOK, cuD1, cuD2], {
    encoding: "utf8",
    env: { ...process.env, USER_WORDS_JOURNAL: cuDo.J, USER_WORDS_STATE: cuDo.S },
  });
  const n = texts(cuDo.J).filter((t) => t === "parole disputee").length;
  if (n !== 1) cuDup += 1;
  if (rr.status !== 0) cuBad += 1;
}
check("#5829 deux hooks sur le meme transcript a la fois : la parole est ecrite une seule fois (" + RACES + " courses)", cuDup === 0, cuDup + " course(s) sans exactement une copie");
check("#5829 ... et chaque hook sort en 0", cuBad === 0, cuBad + " course(s) en echec");

// (4) Budget epuise : UN budget d'octets pour tout le demarrage, le plus
// recent d'abord. Ce qui ne tient pas attend le demarrage suivant, et le
// demarrage n'est jamais bloque : le rappel a lieu.
const cuE = cuDir();
const cuE1 = path.join(cuE, "ancien.jsonl");
const cuE2 = path.join(cuE, "recent.jsonl");
fs.writeFileSync(cuE1, HUM("e1", "parole du transcript ancien"));
const cuRecent = [HUM("e2", "parole du transcript recent")];
for (let i = 0; i < 30; i++) cuRecent.push(TINY(i));
fs.writeFileSync(cuE2, cuRecent.join(""));
const cuTwoDays = new Date(Date.now() - 2 * 86400000);
fs.utimesSync(cuE1, cuTwoDays, cuTwoDays);
const cuEo = cuPaths(cuE);
const cuEr = cuStart(cuE2, cuEo, { USER_WORDS_CATCHUP_MAX_BYTES: "2048", USER_WORDS_MAX_LINE_BYTES: "256" });
check(
  "#5829 budget epuise : le demarrage sort en 0 et le rappel a lieu",
  cuEr.status === 0 && cuCtx(cuEr).indexOf("parole du transcript recent") >= 0,
  "exit=" + cuEr.status + " " + cuCtx(cuEr).slice(0, 200)
);
check("#5829 budget epuise : le plus recent passe en premier", texts(cuEo.J).join("|") === "parole du transcript recent", texts(cuEo.J).join("|"));
check(
  "#5829 budget epuise : l'ancien attend, le plus recent n'est lu que jusqu'au budget",
  cuOffsets(cuEo)[cuE1] === undefined && cuOffsets(cuEo)[cuE2] > 0 && cuOffsets(cuEo)[cuE2] < fs.statSync(cuE2).size,
  JSON.stringify(cuOffsets(cuEo)) + " size=" + fs.statSync(cuE2).size
);
cuStart(cuE2, cuEo);
check(
  "#5829 le retard est repris au demarrage suivant, sans doublon",
  texts(cuEo.J).slice().sort().join("|") === "parole du transcript ancien|parole du transcript recent",
  texts(cuEo.J).join("|")
);
check(
  "#5829 ... jusqu'au bout des deux transcripts",
  cuOffsets(cuEo)[cuE1] === fs.statSync(cuE1).size && cuOffsets(cuEo)[cuE2] === fs.statSync(cuE2).size,
  JSON.stringify(cuOffsets(cuEo))
);

// (5) Jamais un demarrage bloque. Un etat illisible a perdu ses cles vues : un
// rattrapage par-dessus copierait la fenetre une deuxieme fois — on n'y
// touche pas, et le rappel reste ce qu'il est.
const cuF = cuDir();
const cuF1 = path.join(cuF, "s.jsonl");
const cuFo = cuPaths(cuF);
fs.writeFileSync(cuF1, HUM("f1", "parole qui attendra"));
fs.mkdirSync(path.dirname(cuFo.S), { recursive: true });
fs.writeFileSync(cuFo.S, "{ pas du json");
fs.writeFileSync(cuFo.J, JSON.stringify({ ts: now, session_id: "s0", key: "old", text: "rappel deja present" }) + "\n");
const cuFr = cuStart(cuF1, cuFo);
check(
  "#5829 un etat illisible : sortie 0, rien copie, le rappel reste",
  cuFr.status === 0 && texts(cuFo.J).join("|") === "rappel deja present" && cuCtx(cuFr).indexOf("rappel deja present") >= 0,
  "exit=" + cuFr.status + " " + texts(cuFo.J).join("|")
);

// (5b) Le verrou : un holder mort laisse le fichier, il expire ; un verrou
// vivant retarde au plus USER_WORDS_LOCK_WAIT_MS, puis la passe est sautee —
// et reprise ensuite.
const cuG = cuDir();
const cuG1 = path.join(cuG, "s.jsonl");
const cuGo = cuPaths(cuG);
const cuLock = cuGo.S + ".lock";
fs.writeFileSync(cuG1, HUM("g1", "parole sous un verrou mort"));
fs.mkdirSync(path.dirname(cuGo.S), { recursive: true });
fs.writeFileSync(cuLock, "0");
fs.utimesSync(cuLock, cuPast, cuPast);
const cuGr = cuStart(cuG1, cuGo);
check("#5829 un verrou laisse par un holder mort expire : le rattrapage passe", cuGr.status === 0 && texts(cuGo.J).join("|") === "parole sous un verrou mort", "exit=" + cuGr.status + " " + texts(cuGo.J).join("|"));
check("#5829 ... et le verrou est reparti", !fs.existsSync(cuLock));
fs.appendFileSync(cuG1, HUM("g2", "parole sous un verrou vivant"));
fs.writeFileSync(cuLock, String(process.pid));
const t0 = Date.now();
const cuGr2 = cuStart(cuG1, cuGo, { USER_WORDS_LOCK_WAIT_MS: "150" });
const waited = Date.now() - t0;
check(
  "#5829 un verrou vivant : la passe est sautee dans le delai, sortie 0, rappel present",
  cuGr2.status === 0 && waited < 5000 && !texts(cuGo.J).some((t) => /verrou vivant/.test(t)) && cuCtx(cuGr2).indexOf("parole sous un verrou mort") >= 0,
  "exit=" + cuGr2.status + " waited=" + waited + "ms " + texts(cuGo.J).join("|")
);
fs.unlinkSync(cuLock);
cuStart(cuG1, cuGo);
check("#5829 ... et la parole attendue est reprise au demarrage suivant", texts(cuGo.J).slice().sort().join("|") === "parole sous un verrou mort|parole sous un verrou vivant", texts(cuGo.J).join("|"));
const cuH = cuDir();
const cuH1 = path.join(cuH, "s.jsonl");
const cuHo = cuPaths(cuH);
fs.writeFileSync(cuH1, HUM("h1", "parole sans verrou"));
cuStart(cuH1, cuHo, { USER_WORDS_STATE_LOCK: "0" });
check("#5829 kill-switch USER_WORDS_STATE_LOCK=0 : la capture passe sans verrou", texts(cuHo.J).join("|") === "parole sans verrou", texts(cuHo.J).join("|"));

// (5c) Revue rx#5831 : « rien a faire » et « verrou non obtenu » se lisaient
// pareil, et le balayage payait UNE attente par transcript en retard — une
// reprise de session attendait d'autant plus qu'il y en avait. Le verrou est
// un pour tout l'etat : au premier non obtenu, le demarrage rend la main.
const cuI = cuDir();
const cuI0 = path.join(cuI, "s.jsonl");
const cuIo = cuPaths(cuI);
fs.writeFileSync(cuI0, "");
const CU_LAGS = 6;
for (let i = 0; i < CU_LAGS; i++) fs.writeFileSync(path.join(cuI, "lag" + i + ".jsonl"), HUM("i" + i, "parole en retard " + i));
fs.mkdirSync(path.dirname(cuIo.S), { recursive: true });
fs.writeFileSync(cuIo.S + ".lock", String(process.pid)); // tenu pendant tout le demarrage
const CU_WAIT = 400;
const tI = Date.now();
const cuIr = cuStart(cuI0, cuIo, { USER_WORDS_LOCK_WAIT_MS: String(CU_WAIT) });
const waitedI = Date.now() - tI;
check(
  "#5829 un verrou tenu : " + CU_LAGS + " transcripts en retard, le demarrage n'attend qu'UNE fois",
  cuIr.status === 0 && waitedI < CU_WAIT * 3 && texts(cuIo.J).length === 0,
  "exit=" + cuIr.status + " waited=" + waitedI + "ms (une attente = " + CU_WAIT + "ms, une par transcript = " + CU_WAIT * CU_LAGS + "ms) " + texts(cuIo.J).join("|")
);
fs.unlinkSync(cuIo.S + ".lock");
cuStart(cuI0, cuIo);
check("#5829 ... et rien n'est perdu : le demarrage suivant rattrape les " + CU_LAGS, texts(cuIo.J).length === CU_LAGS, "got " + texts(cuIo.J).length);

// (6) Revue rx#5831 : le plafond de fichiers s'appliquait AVANT d'ecarter les
// transcripts a jour. Sur un siege qui en a plus de 200 de recents deja lus,
// un transcript en retard plus ancien restait hors fenetre a chaque passage.
const cuJ = cuDir();
const cuJ0 = path.join(cuJ, "s.jsonl");
const cuJo = cuPaths(cuJ);
fs.writeFileSync(cuJ0, "");
const CU_READ = 201;
const cuRead = {};
for (let i = 0; i < CU_READ; i++) {
  const f = path.join(cuJ, "lu" + i + ".jsonl");
  fs.writeFileSync(f, HUM("l" + i, "parole deja lue " + i));
  cuRead[f] = fs.statSync(f).size;
}
const cuJLag = path.join(cuJ, "en-retard.jsonl");
fs.writeFileSync(cuJLag, HUM("r1", "parole du transcript en retard"));
fs.utimesSync(cuJLag, cuTwoDays, cuTwoDays); // plus ancien que tous les transcripts a jour, dans la fenetre
fs.mkdirSync(path.dirname(cuJo.S), { recursive: true });
fs.writeFileSync(cuJo.S, JSON.stringify({ offsets: cuRead, seen: [] }));
cuStart(cuJ0, cuJo);
check(
  "#5829 " + CU_READ + " transcripts a jour n'ecartent pas du plafond un retard plus ancien",
  texts(cuJo.J).join("|") === "parole du transcript en retard",
  texts(cuJo.J).length + " entree(s) -- " + texts(cuJo.J).slice(0, 3).join("|")
);

// ... et le plafond compte toujours, sur les transcripts a rattraper.
const cuK = cuDir();
const cuK0 = path.join(cuK, "s.jsonl");
const cuKo = cuPaths(cuK);
fs.writeFileSync(cuK0, "");
for (let i = 0; i < 5; i++) {
  const f = path.join(cuK, "lag" + i + ".jsonl");
  fs.writeFileSync(f, HUM("k" + i, "parole k" + i));
  const at = new Date(Date.now() - i * 60000);
  fs.utimesSync(f, at, at);
}
cuStart(cuK0, cuKo, { USER_WORDS_CATCHUP_MAX_FILES: "3" });
check("#5829 le plafond compte les transcripts a rattraper : 3 par demarrage", texts(cuKo.J).length === 3, "got " + texts(cuKo.J).length);
cuStart(cuK0, cuKo, { USER_WORDS_CATCHUP_MAX_FILES: "3" });
check("#5829 ... et les 2 autres au demarrage suivant", texts(cuKo.J).length === 5, "got " + texts(cuKo.J).length);

console.log(failures ? "\n" + failures + " FAIL" : "\nall green");
process.exit(failures ? 1 : 0);
