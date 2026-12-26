#!/usr/bin/env node
// user-words-journal — what the user SAID survives the session (user mandate 20/10)
//
// Origin: user, 20/10/2026 — « si tu n'as pris aucune note de tout ce que je
// t'ai dit entre hier et aujourd'hui, c'est comme si je pissais dans un violon
// car tu auras tout oublié demain » / « un resserrage de harnais pour lutter
// [...] sur l'amnésie systémique ». Measured the same day: the coordinator's
// memory kept what it DID, not what the user SAID; 13 compactions in 48 h, each
// summary written by the agent itself, and nothing re-reads a transcript.
//
// Two roles, chosen by the payload's hook_event_name:
//   Stop / PreCompact / SessionEnd -> CAPTURE: copy every transcript entry
//       marked origin.kind == "human" into the workspace journal, verbatim.
//       Two shapes carry it: `type:"user"` (typed prompt) and the
//       `queued_command` attachment (message sent mid-turn). Cron prompts,
//       task notifications, skill bodies (isMeta) and compaction summaries
//       carry no human origin and are never captured.
//   SessionStart (startup / resume / clear / compact) -> CATCH-UP, then RECALL.
//       Catch-up (#5829): a session that is interrupted never fires Stop, so
//       its last words stayed in its transcript. Every start catches up on the
//       transcripts of the same project folder modified within the recall
//       window, known to the state or not, newest first, under ONE byte budget
//       per start (CATCHUP_MAX_BYTES) — what does not fit is resumed at the
//       next start. It never blocks one: an error or an exhausted budget
//       leaves the recall as it is.
//       RECALL re-injects the last RECALL_DAYS of the journal as
//       additionalContext. Editor tags (<ide_...>) are stripped from the
//       RE-INJECTED text only: the journal keeps the full text (#5516). An
//       entry marked as a one-off instruction already executed is re-injected
//       under « déjà fait le <date> », one line, instead of as an instruction
//       to apply (#5516).
//   --mark-done <key> --journal <file> --date YYYY-MM-DD --session <id>
//       --proof <text> -> the ONLY way to mark an entry: explicit, by the lane
//       that executed it, with date, session and proof (PR, message, command).
//       Nothing is marked by deduction, nothing is erased; marks live in
//       user-words-journal.done.json next to the journal ({<key>:{date,session,proof}}).
//
// Contract:
//   - stdin : the hook JSON payload (session_id, transcript_path, cwd, hook_event_name)
//   - stdout: only on SessionStart, the hookSpecificOutput JSON (and the
//       --backfill / --mark-done one-shot replies)
//   - exit 0: ALWAYS on hook events — a memory hook must never block a turn or
//       a session. --mark-done exits 1 on a refused mark.
//   - bounded: the delta is read in 1 MiB blocks up to CAPTURE_MAX_BYTES per
//       pass (8 MiB), never in one Buffer the size of the delta. An unfinished
//       tail is re-read by the next pass — a lagging offset costs progress, not
//       memory. The catch-up at session start reads at most CATCHUP_MAX_BYTES
//       (8 MiB) over every transcript of the window, plus at most one
//       over-long line on its last pass. Override for tests/tuning:
//       USER_WORDS_CAPTURE_MAX_BYTES, USER_WORDS_MAX_LINE_BYTES,
//       USER_WORDS_CATCHUP_MAX_BYTES, USER_WORDS_CATCHUP_MAX_FILES.
//   - one writer at a time: each capture pass runs under an exclusive lock
//       next to the state file (<state>.lock), so a Stop and a catch-up that
//       meet on the same transcript do not write the same message twice. A
//       hook that cannot take it waits at most USER_WORDS_LOCK_WAIT_MS (1 s)
//       and skips that pass; the bytes are resumed later. At session start the
//       wait is paid once: the catch-up stops at the first lock not taken.
//
// Journal: <dir of transcript_path>/memory/user-words-journal.jsonl — the
// workspace's own memory directory, one JSON line per human message:
//   {"ts":"...","session_id":"...","key":"<uuid>","text":"..."}
// State (byte offset per transcript, seen keys): user-words-journal.state.json
// next to it. Overrides for tests: USER_WORDS_JOURNAL, USER_WORDS_STATE,
// USER_WORDS_DONE (marks file).
// The journal stays in the user profile, like the transcripts it copies.
//
// Compaction counter (#1997 step 2): PreCompact fires once per compaction, so
// each PreCompact also appends one line to compactions.jsonl next to the
// journal: {"ts","session_id","machine","trigger"} — no transcript content.
// Before it, no instrument in the repo counted compactions. Kill-switch:
// USER_WORDS_COMPACTION_COUNTER=0. Override for tests: USER_WORDS_COMPACTIONS.

const fs = require("fs");
const os = require("os");
const path = require("path");

const RECALL_DAYS = parseFloat(process.env.USER_WORDS_RECALL_DAYS || "7");
const RECALL_MAX_CHARS = parseInt(process.env.USER_WORDS_RECALL_MAX_CHARS || "8000", 10);
const ENTRY_MAX_CHARS = 4000;
const SEEN_KEEP = 2000;

// Bounds one capture pass. A transcript can be hundreds of MB (measured on
// po-2028, 30/11: two of them at 289 MB) and the state offset can lag a long
// way behind — fresh install, backfill, or a rewrite that resets the offset to
// 0. Sizing a single Buffer to that whole delta turned every turn end into a
// ~289 MB allocation, i.e. the hook could be OOM-killed exactly when it is the
// only thing preserving the user's words. Now the delta is read in 1 MiB
// blocks, a pass stops at CAPTURE_MAX_BYTES, and an unfinished tail is simply
// re-read by the next pass: the cost of a lag is offset progress, not memory.
// A hook event loops over passes (HOOK_MAX_PASSES), so a lag is caught up at the
// event: SessionEnd is the last one of a transcript, nothing would read the rest.
// Override for tests: USER_WORDS_READ_CHUNK_BYTES (multi-block path on small files).
const READ_CHUNK_BYTES = Math.max(1, parseInt(process.env.USER_WORDS_READ_CHUNK_BYTES, 10) || 1024 * 1024);
const CAPTURE_MAX_BYTES = parseInt(process.env.USER_WORDS_CAPTURE_MAX_BYTES || String(8 * 1024 * 1024), 10);
// A single JSONL line above this is skipped, never buffered (and never retried:
// the offset moves past it). 4 MiB is orders of magnitude above any typed
// prompt, and ENTRY_MAX_CHARS truncates an entry to 4000 chars anyway.
const MAX_LINE_BYTES = parseInt(process.env.USER_WORDS_MAX_LINE_BYTES || String(4 * 1024 * 1024), 10);
// One pass emits at most this many entries, so a pathological window cannot
// grow the journal unboundedly; the rest is picked up by the next pass.
const MAX_ENTRIES_PER_PASS = 500;
// Passes per hook event: 64 x 8 MiB bounds the time a Stop can spend on a very
// long lag; whatever is left is caught up by the next event, like before.
const HOOK_MAX_PASSES = 64;
// #5829 — the catch-up budget, shared by every transcript of ONE session
// start. A seat holds tens of GB of transcripts: only the recall window (7 j)
// is read, newest first, and what does not fit is resumed at the next start.
const CATCHUP_MAX_BYTES = parseInt(process.env.USER_WORDS_CATCHUP_MAX_BYTES || String(8 * 1024 * 1024), 10);
// Lagging transcripts read per start. Transcripts already at their read
// position are discarded BEFORE this cap, so they never push a lag out.
const CATCHUP_MAX_FILES = parseInt(process.env.USER_WORDS_CATCHUP_MAX_FILES || "200", 10);

function readStdin() {
  try {
    return fs.readFileSync(0, "utf8");
  } catch (e) {
    return "";
  }
}

function paths(payload) {
  const base = payload.transcript_path ? path.join(path.dirname(payload.transcript_path), "memory") : null;
  const journal = process.env.USER_WORDS_JOURNAL || (base && path.join(base, "user-words-journal.jsonl"));
  const state = process.env.USER_WORDS_STATE || (journal && journal.replace(/\.jsonl$/, "") + ".state.json");
  const compactions = process.env.USER_WORDS_COMPACTIONS || (journal && path.join(path.dirname(journal), "compactions.jsonl"));
  const done = process.env.USER_WORDS_DONE || (journal && journal.replace(/\.jsonl$/, "") + ".done.json");
  return { journal, state, compactions, done };
}

// One line per PreCompact. Written before the capture, in its own try: a
// failed capture must not lose the count, and the reverse.
function countCompaction(payload, p) {
  if (process.env.USER_WORDS_COMPACTION_COUNTER === "0" || !p.compactions) return;
  fs.mkdirSync(path.dirname(p.compactions), { recursive: true });
  fs.appendFileSync(
    p.compactions,
    JSON.stringify({
      ts: new Date().toISOString(),
      session_id: payload.session_id || "",
      machine: os.hostname().toLowerCase(),
      trigger: payload.trigger || "",
    }) + "\n",
    "utf8"
  );
}

function textOf(content) {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .filter((b) => b && b.type === "text" && typeof b.text === "string")
      .map((b) => b.text)
      .join("\n");
  }
  return "";
}

// A typed slash command is recorded as <command-name>/x</command-name> plus
// optional <command-args>. Keep "/x args" when there are args, drop it otherwise:
// a bare "/coordinate" carries no words to remember.
function normalize(text) {
  const name = text.match(/<command-name>([^<]*)<\/command-name>/);
  if (name) {
    const args = text.match(/<command-args>([\s\S]*?)<\/command-args>/);
    const a = args ? args[1].trim() : "";
    return a ? name[1].trim() + " " + a : "";
  }
  return text.trim();
}

// Returns { key, ts, text } for a human entry, null otherwise.
function humanEntry(d) {
  if (!d || typeof d !== "object") return null;
  if (d.type === "user" && d.origin && d.origin.kind === "human" && !d.isMeta && d.message) {
    return { key: d.uuid, ts: d.timestamp, text: textOf(d.message.content) };
  }
  const a = d.attachment;
  if (d.type === "attachment" && a && a.type === "queued_command" && a.origin && a.origin.kind === "human") {
    return { key: a.source_uuid || d.uuid, ts: a.timestamp || d.timestamp, text: textOf(a.prompt) };
  }
  return null;
}

function loadState(file) {
  try {
    const s = JSON.parse(fs.readFileSync(file, "utf8"));
    return { offsets: s.offsets || {}, seen: Array.isArray(s.seen) ? s.seen : [] };
  } catch (e) {
    return { offsets: {}, seen: [] };
  }
}

function capture(payload, p, maxBytes) {
  const tp = payload.transcript_path;
  if (!tp || !p.journal) return { more: false, advanced: false, written: 0, consumed: 0 };
  let size;
  try {
    size = fs.statSync(tp).size;
  } catch (e) {
    return { more: false, advanced: false, written: 0, consumed: 0 };
  }
  const state = loadState(p.state);
  let start = state.offsets[tp] || 0;
  if (start > size) start = 0; // transcript rewritten: rescan, the seen keys dedup
  if (start === size) return { more: false, advanced: false, written: 0, consumed: 0 };

  const budget = Math.max(1, maxBytes || CAPTURE_MAX_BYTES);
  // A pass never reads more than its budget of *landed* work, plus one
  // over-long line's worth while looking for the newline that ends it.
  const windowLimit = budget + MAX_LINE_BYTES;
  const seen = new Set(state.seen);
  const out = [];
  const consume = (block) => {
    for (const line of block.split("\n")) {
      if (line.indexOf('"human"') < 0) continue; // cheap prefilter
      let d;
      try {
        d = JSON.parse(line);
      } catch (e) {
        continue;
      }
      const h = humanEntry(d);
      if (!h || !h.key || seen.has(h.key)) continue;
      const text = normalize(h.text);
      seen.add(h.key);
      if (!text) continue;
      out.push(
        JSON.stringify({
          ts: h.ts || new Date().toISOString(),
          session_id: payload.session_id || d.sessionId || "",
          key: h.key,
          text: text.length > ENTRY_MAX_CHARS ? text.slice(0, ENTRY_MAX_CHARS) + " […]" : text,
        })
      );
    }
  };

  let pos = start;
  let landed = start; // absolute offset just after the last complete line seen
  let pending = []; // bytes of the line being assembled (< MAX_LINE_BYTES)
  let pendingBytes = 0;
  let discarding = false; // inside an over-long line: skip to its newline, never buffer it
  let fd;
  try {
    fd = fs.openSync(tp, "r");
  } catch (e) {
    return { more: false, advanced: false, written: 0, consumed: 0 };
  }
  try {
    while (pos < size && landed - start < budget && pos - start < windowLimit && out.length < MAX_ENTRIES_PER_PASS) {
      const want = Math.min(READ_CHUNK_BYTES, size - pos, windowLimit - (pos - start));
      if (want <= 0) break;
      const buf = Buffer.allocUnsafe(want);
      const got = fs.readSync(fd, buf, 0, want, pos);
      if (got <= 0) break;
      pos += got;
      const data = buf.subarray(0, got);
      const nl = data.lastIndexOf(0x0a);
      if (nl < 0) {
        // No complete line yet: keep the bytes, unless the line is over-long.
        if (!discarding) {
          pending.push(Buffer.from(data));
          pendingBytes += got;
          if (pendingBytes > MAX_LINE_BYTES) {
            pending = [];
            pendingBytes = 0;
            discarding = true;
          }
        }
        continue;
      }
      if (discarding) {
        // The over-long line ends at the FIRST newline of this block. Between
        // that newline and the last one lie ordinary complete lines: they must
        // go through consume(), or they are neither captured nor ever re-read.
        // Only the tail after the last newline is the start of the next line.
        const firstNl = data.indexOf(0x0a);
        consume(data.subarray(firstNl + 1, nl).toString("utf8"));
        pending = [Buffer.from(data.subarray(nl + 1))];
        pendingBytes = pending[0].length;
        discarding = false;
      } else {
        // Stop at the last complete line; a half-written line is read next time.
        const head = Buffer.concat(pending.concat([data.subarray(0, nl)]));
        pending = [Buffer.from(data.subarray(nl + 1))];
        pendingBytes = pending[0].length;
        consume(head.toString("utf8"));
      }
      landed = pos - pendingBytes;
    }
  } catch (e) {
    /* a read error leaves the offset at the last line we know is complete */
  } finally {
    try {
      fs.closeSync(fd);
    } catch (e) {
      /* nothing to do */
    }
  }

  // No complete line inside the whole read window means one line is longer than
  // the window: skip the bytes we read so the next pass starts further in. The
  // fragment is not parseable JSON, and line alignment returns at its newline.
  // A short partial line at EOF is NOT this case — it is left untouched for the
  // next pass, exactly like the half-written line the journal always tolerated.
  if (landed === start && pos - start >= windowLimit) landed = pos;

  if (landed > start) {
    fs.mkdirSync(path.dirname(p.journal), { recursive: true });
    if (out.length) fs.appendFileSync(p.journal, out.join("\n") + "\n", "utf8");
    state.offsets[tp] = landed;
    const keep = Array.from(seen).slice(-SEEN_KEEP);
    fs.writeFileSync(p.state, JSON.stringify({ offsets: state.offsets, seen: keep }), "utf8");
  }
  // `more` means bytes remain after this pass: the caller may loop (backfill).
  // `written` and `consumed` feed the catch-up budget: entries appended to the
  // journal, bytes read from the transcript.
  return { more: landed < size, advanced: landed > start, written: out.length, consumed: pos - start };
}

// #5829 — the state file is a read-modify-write. Until now two sessions never
// read the SAME transcript; the catch-up below makes a session start read its
// sisters', so two captures can meet on one message. The seen key decides
// between two captures that follow each other, not between two that
// interleave: both load the state before either writes it, and the message
// lands in the journal twice. An exclusive create serialises them, per pass.
// Bounded and fail-open: a hook that cannot take the lock within LOCK_WAIT_MS
// skips that pass — the bytes stay in the transcript, and the next event or
// the next start resumes them. A holder that died leaves the file behind: it
// expires. A filesystem that refuses the lock gets the unlocked behaviour of
// before. Kill-switch: USER_WORDS_STATE_LOCK=0.
const LOCK_WAIT_MS_PARSED = parseInt(process.env.USER_WORDS_LOCK_WAIT_MS, 10);
const LOCK_WAIT_MS = Number.isNaN(LOCK_WAIT_MS_PARSED) ? 1000 : Math.max(0, LOCK_WAIT_MS_PARSED);
const LOCK_STALE_MS = 30000;
const LOCK_POLL_MS = 20;

function sleepSync(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

// Runs fn() under the lock and returns its result; undefined = lock not taken.
function withStateLock(p, fn) {
  if (!p.state || process.env.USER_WORDS_STATE_LOCK === "0") return fn();
  const lock = p.state + ".lock";
  const deadline = Date.now() + LOCK_WAIT_MS;
  let madeDir = false;
  let fd;
  for (;;) {
    try {
      fd = fs.openSync(lock, "wx");
      break;
    } catch (e) {
      if (e.code === "ENOENT" && !madeDir) {
        madeDir = true; // first capture of this workspace: the directory comes with it
        try {
          fs.mkdirSync(path.dirname(lock), { recursive: true });
        } catch (e2) {
          /* the capture reports the same failure its own way */
        }
        continue;
      }
      if (e.code !== "EEXIST") return fn();
      if (Date.now() >= deadline) return undefined;
      try {
        if (Date.now() - fs.statSync(lock).mtimeMs > LOCK_STALE_MS) {
          fs.unlinkSync(lock);
          continue;
        }
      } catch (e2) {
        continue; // released in between: try again at once (the deadline still bounds this)
      }
      sleepSync(LOCK_POLL_MS);
    }
  }
  try {
    return fn();
  } finally {
    try {
      fs.closeSync(fd);
    } catch (e) {
      /* nothing to do */
    }
    try {
      fs.unlinkSync(lock);
    } catch (e) {
      /* nothing to do: it expires */
    }
  }
}

// One capture pass under the lock. A skipped pass reads as "nothing moved",
// so every caller loop ends on it and the bytes wait for the next event.
// `skipped` tells it apart from "nothing to do": a loop that walks several
// transcripts ends on the FIRST skip instead of paying one wait per
// transcript — the lock is one for the whole state, so every later attempt
// would wait for the same holder.
function lockedCapture(payload, p, maxBytes) {
  return withStateLock(p, () => capture(payload, p, maxBytes)) || { more: false, advanced: false, written: 0, consumed: 0, skipped: true };
}

// A state file that exists but cannot be parsed has lost its seen keys: a
// catch-up on top of it would copy the whole window into the journal a second
// time. It is left alone. An absent state is the normal first start.
function stateUsable(file) {
  if (!file || !fs.existsSync(file)) return true;
  try {
    const s = JSON.parse(fs.readFileSync(file, "utf8"));
    return !!(s && typeof s === "object" && !Array.isArray(s));
  } catch (e) {
    return false;
  }
}

// #5829 — the catch-up. A session that is interrupted (window closed, process
// killed) never fires Stop or PreCompact: its offset stays behind, or the
// state never heard of its transcript, and the user's last words stay in the
// transcript instead of the journal (measured on web1, 26/12: 1 of 4 messages
// with words, lost for 18 days). Every session start now catches up on the
// transcripts of the same project folder modified within the recall window,
// whether the state knows them or not.
//
// ONE byte budget is shared by the whole start, newest transcript first: a lag
// that does not fit is resumed at the next start. Only the window is looked
// at — this seat type holds tens of GB of transcripts. An error, an unusable
// state or an exhausted budget leaves the recall exactly as it is.
function catchUp(payload, p, opts) {
  const o = opts || {};
  const tp = payload.transcript_path;
  if (!tp || !p.journal || !stateUsable(p.state)) return;
  const budget0 = o.maxBytes !== undefined ? o.maxBytes : CATCHUP_MAX_BYTES;
  if (!(budget0 > 0)) return; // also a NaN override: no catch-up
  let budget = budget0;
  const dir = path.dirname(tp);
  const cutoff = Date.now() - (o.days !== undefined ? o.days : RECALL_DAYS) * 86400000;
  let names;
  try {
    names = fs.readdirSync(dir);
  } catch (e) {
    return;
  }
  const cands = [];
  for (const name of names) {
    if (!name.endsWith(".jsonl")) continue;
    const full = path.join(dir, name);
    try {
      const st = fs.statSync(full);
      if (st.isFile() && st.mtimeMs >= cutoff) cands.push({ full, size: st.size, mtime: st.mtimeMs });
    } catch (e) {
      /* vanished or unreadable: not a candidate */
    }
  }
  cands.sort((a, b) => b.mtime - a.mtime);
  // Up to date FIRST, cap AFTER: the cap bounds what is READ, so it counts the
  // transcripts that lag. Capping first let 200 recent transcripts already
  // read push an older lag out of the window at every start.
  const known = loadState(p.state).offsets; // one read of the state for the whole scan
  const lagging = [];
  for (const c of cands) {
    if ((known[c.full] || 0) === c.size) continue; // up to date: nothing to read, nothing to lock
    lagging.push(c);
    if (lagging.length >= CATCHUP_MAX_FILES) break; // the rest waits for the next start
  }
  for (const c of lagging) {
    if (budget <= 0) break; // the rest waits for the next start
    const sub = { transcript_path: c.full, session_id: path.basename(c.full, ".jsonl") };
    for (let pass = 0; pass < HOOK_MAX_PASSES; pass++) {
      const r = lockedCapture(sub, p, Math.min(budget, CAPTURE_MAX_BYTES));
      if (r.skipped) return; // lock not taken: ONE wait per start, never one per transcript
      budget -= r.consumed;
      if (!r.more || !r.advanced || budget <= 0) break;
    }
  }
}

// #5516 — editor tags (`<ide_opened_file>…</ide_opened_file>`, measured
// 15/12 on web2: the tag was glued to the user's word and re-injected whole).
// Stripped from the RE-INJECTED text only; the journal keeps the full text.
// Paired block with its own closing name, self-closing tag, then any lone
// opening/closing tag left (truncated entry).
const IDE_TAG_PAIRED_RE = /<ide_([a-z0-9_-]+)(?:\s[^>]*)?>[\s\S]*?<\/ide_\1>/gi;
const IDE_TAG_SELF_RE = /<ide_[a-z0-9_-]+\b[^>]*\/>/gi;
const IDE_TAG_LONE_RE = /<\/?ide_[a-z0-9_-]+\b[^>]*>/gi;

function stripIdeTags(text) {
  return String(text || "")
    .replace(IDE_TAG_PAIRED_RE, "")
    .replace(IDE_TAG_SELF_RE, "")
    .replace(IDE_TAG_LONE_RE, "")
    .trim();
}

// One line: whitespace runs (newlines included) collapse to a single space.
function oneLine(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

// Marks file ({<key>: {date, session, proof}}): fail-open — an unreadable marks
// file never kills the recall, it only means "no mark" (#5516).
function loadDoneMarks(file) {
  if (!file) return {};
  try {
    const raw = JSON.parse(fs.readFileSync(file, "utf8"));
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch (e) {
    return {};
  }
}

const DONE_PREFIX = "déjà fait le ";
const DONE_SECTION = "Already done — one-off instructions a lane already executed (déjà fait le …): do NOT replay them, do not ask them again.";

function recall(payload, p) {
  if (!p.journal) return;
  let raw;
  try {
    raw = fs.readFileSync(p.journal, "utf8");
  } catch (e) {
    return;
  }
  const cutoff = Date.now() - RECALL_DAYS * 86400000;
  const marks = loadDoneMarks(p.done);
  const entries = [];
  for (const line of raw.split("\n")) {
    if (!line) continue;
    try {
      const e = JSON.parse(line);
      if (Date.parse(e.ts) < cutoff) continue;
      const text = stripIdeTags(e.text);
      if (!text) continue; // a message that was only editor context says nothing
      entries.push({ ts: e.ts, text, mark: marks[e.key] || null });
    } catch (err) {
      /* a torn line never kills the recall */
    }
  }
  if (!entries.length) return;
  // Several sessions append to the same journal (and the backfill goes file by
  // file): order by timestamp, not by line.
  entries.sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  const stamp = (ts) => "[" + String(ts).slice(0, 16).replace("T", " ") + "Z] ";
  const activeLine = (e) => "- " + stamp(e.ts) + e.text;
  const doneLine = (e) =>
    "- " + DONE_PREFIX + e.mark.date + " — " + stamp(e.ts) + oneLine(e.text) +
    " (session " + oneLine(e.mark.session) + " ; preuve : " + oneLine(e.mark.proof) + ")";
  // Newest first until the budget is spent, then print oldest -> newest.
  const picked = [];
  let used = 0;
  for (let i = entries.length - 1; i >= 0; i--) {
    const line = entries[i].mark ? doneLine(entries[i]) : activeLine(entries[i]);
    if (used + line.length > RECALL_MAX_CHARS && picked.length) break;
    picked.unshift(line);
    used += line.length;
  }
  const dropped = entries.length - picked.length;
  const doneCount = picked.filter((l) => l.startsWith("- " + DONE_PREFIX)).length;
  const activeCount = picked.length - doneCount;
  const base =
    "User's own words in this workspace over the last " + RECALL_DAYS + " days " +
    "(automatic journal, verbatim, " + picked.length + " message(s)" +
    (dropped ? ", " + dropped + " older one(s) beyond the budget in " + p.journal : "") + "). ";
  const promote = "Anything that must outlive " + RECALL_DAYS + " days must be promoted into a memory fiche with the verbatim quote.";
  const header = activeCount > 0
    ? base +
      "These are instructions ALREADY GIVEN: act on them, never ask them again. " +
      (doneCount > 0
        ? "Entries under « " + DONE_PREFIX + "… » are one-off instructions a lane already executed: they are NOT active instructions — do NOT replay them, do not ask them again. "
        : "") +
      promote
    : base +
      "Every entry below is listed under « " + DONE_PREFIX + "… »: a one-off instruction a lane already executed. Do NOT replay it; nothing is left to apply. " +
      promote;
  const section = picked.filter((l) => !l.startsWith("- " + DONE_PREFIX));
  const doneLines = picked.filter((l) => l.startsWith("- " + DONE_PREFIX));
  const body = [];
  if (section.length) body.push(section.join("\n"));
  if (doneLines.length) body.push(DONE_SECTION + "\n" + doneLines.join("\n"));
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: { hookEventName: "SessionStart", additionalContext: header + "\n" + body.join("\n") },
    })
  );
}

// #5516 — explicit marking of an executed one-off instruction. The lane that
// executed it gives key, date, session and proof (PR, message, command); the
// hook re-injects it under « déjà fait le <date> ». Nothing is erased, nothing
// is marked by deduction: the key must exist in the journal and be marked once.
function parseCliFlags(list) {
  const flags = {};
  for (let i = 0; i < list.length; i++) {
    const a = String(list[i]);
    if (!a.startsWith("--")) continue;
    const k = a.slice(2);
    const next = list[i + 1];
    if (next !== undefined && !String(next).startsWith("--")) {
      flags[k] = String(next);
      i += 1;
    } else {
      flags[k] = "";
    }
  }
  return flags;
}

function markDone(flags) {
  const fail = (msg) => {
    process.stderr.write("mark-done failed: " + msg + "\n");
    process.exitCode = 1;
  };
  const key = String(flags["mark-done"] || "").trim();
  const journal = flags.journal || process.env.USER_WORDS_JOURNAL || "";
  const date = String(flags.date || "").trim();
  const session = String(flags.session || "").trim();
  const proof = String(flags.proof || "").trim();
  if (!journal) return fail("journal path required (--journal <file> or USER_WORDS_JOURNAL)");
  if (!key) return fail("key required: --mark-done <key> (the entry's key in the journal)");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || Number.isNaN(Date.parse(date + "T00:00:00Z"))) {
    return fail("--date YYYY-MM-DD required (the date the instruction was executed)");
  }
  if (!session) return fail("--session <id> required (the session that executed it)");
  if (!proof) return fail("--proof <text> required (PR, message id or command)");
  let raw;
  try {
    raw = fs.readFileSync(journal, "utf8");
  } catch (e) {
    return fail("journal unreadable: " + journal);
  }
  let found = false;
  for (const line of raw.split("\n")) {
    if (!line) continue;
    try {
      const e = JSON.parse(line);
      if (e && e.key === key) {
        found = true;
        break;
      }
    } catch (err) {
      /* torn line: not the key */
    }
  }
  if (!found) return fail('key "' + key + '" not found in ' + journal + " — nothing marked");
  const done = flags["done-file"] || process.env.USER_WORDS_DONE || journal.replace(/\.jsonl$/, "") + ".done.json";
  let marks = {};
  if (fs.existsSync(done)) {
    try {
      marks = JSON.parse(fs.readFileSync(done, "utf8"));
      if (!marks || typeof marks !== "object" || Array.isArray(marks)) throw new Error("not an object");
    } catch (e) {
      return fail("marks file unreadable or malformed: " + done + " — nothing marked");
    }
  }
  if (marks[key]) {
    return fail('key "' + key + '" is already marked (' + DONE_PREFIX + marks[key].date + ", session " + marks[key].session + ") — nothing changed");
  }
  marks[key] = { date, session, proof };
  fs.mkdirSync(path.dirname(done), { recursive: true });
  const tmp = done + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(marks, null, 2) + "\n", "utf8");
  fs.renameSync(tmp, done);
  process.stdout.write("marked " + key + " " + DONE_PREFIX + date + " (session " + session + ", preuve: " + proof + ") in " + done + "\n");
}

// One-shot at install time: `node user-words-journal.js --backfill <projectDir> [days]`
// captures every transcript of that project directory touched in the last
// `days` (default RECALL_DAYS), so the first recall is not empty.
//
// Backfill walks the same bounded capture() as the hooks, only with a larger
// per-pass budget: the first install faces transcripts whose offset is 0, and
// a single 289 MB allocation per transcript is exactly the defect this bounds.
// It loops until a transcript stops making progress, so coverage stays complete.
const BACKFILL_MAX_BYTES = 64 * 1024 * 1024;
const BACKFILL_MAX_PASSES = 200; // hard stop: ~12,8 Go d'entree par transcript

function backfill(projectDir, days) {
  const cutoff = Date.now() - days * 86400000;
  let n = 0;
  for (const f of fs.readdirSync(projectDir)) {
    if (!f.endsWith(".jsonl")) continue;
    const tp = path.join(projectDir, f);
    if (fs.statSync(tp).mtimeMs < cutoff) continue;
    const payload = { transcript_path: tp, session_id: f.replace(/\.jsonl$/, "") };
    const p = paths({ transcript_path: tp });
    for (let pass = 0; pass < BACKFILL_MAX_PASSES; pass++) {
      const r = lockedCapture(payload, p, BACKFILL_MAX_BYTES);
      if (!r.more || !r.advanced) break;
    }
    n += 1;
  }
  process.stdout.write("backfilled " + n + " transcript(s) into " + paths({ transcript_path: path.join(projectDir, "x") }).journal + "\n");
}

function main() {
  if (process.argv[2] === "--backfill") {
    try {
      backfill(process.argv[3], parseFloat(process.argv[4] || String(RECALL_DAYS)));
    } catch (e) {
      process.stdout.write("backfill failed: " + e.message + "\n");
    }
    return;
  }
  if (process.argv[2] === "--mark-done") {
    try {
      markDone(parseCliFlags(process.argv.slice(2)));
    } catch (e) {
      process.stderr.write("mark-done failed: " + e.message + "\n");
      process.exitCode = 1;
    }
    return;
  }
  let payload;
  try {
    payload = JSON.parse(readStdin() || "{}");
  } catch (e) {
    return;
  }
  const p = paths(payload);
  const ev = payload.hook_event_name;
  if (ev === "PreCompact") {
    try {
      countCompaction(payload, p);
    } catch (e) {
      /* exit 0 whatever happens */
    }
  }
  try {
    if (ev === "SessionStart") {
      // #5829: catch up first, so this start's recall already carries what an
      // interrupted session left in its transcript. It writes nothing to
      // stdout, and nothing it does can reach the recall.
      try {
        catchUp(payload, p);
      } catch (e) {
        /* the recall stays what it is */
      }
      recall(payload, p);
    } else if (ev === "Stop" || ev === "PreCompact" || ev === "SessionEnd") {
      // A pass is capped; loop while the offset moved and bytes remain, so the
      // lag is caught up at the event. SessionEnd is the last event of a
      // transcript: what is left unread here is resumed by the next start.
      for (let pass = 0; pass < HOOK_MAX_PASSES; pass++) {
        const r = lockedCapture(payload, p);
        if (!r.more || !r.advanced) break;
      }
    }
  } catch (e) {
    /* exit 0 whatever happens */
  }
}

main();
// exitCode, not exit(): a piped stdout write is async and exit() can drop it.
// Hook events always exit 0; --mark-done may set 1 on a refused mark.
if (typeof process.exitCode !== "number") process.exitCode = 0;
