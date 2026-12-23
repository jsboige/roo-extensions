#!/usr/bin/env node
/**
 * #5266 — read-only probe of the conversation store: conversations whose
 * message rows stopped before their header did ("frozen end").
 *
 * The dual-write refreshes a conversation HEADER on every skeleton refresh and
 * its MESSAGE rows in the same call. When the rows stop while the header keeps
 * moving, the store no longer holds the end of the conversation: browse, search
 * and summarize, read from the store, stop at the freeze point.
 *
 * "Lag" = conversations.last_ts - MAX(messages.ts) for one conversation. A lag
 * of a few seconds is normal (trailing action-only entries); a lag of hours or
 * days is a frozen end. The probe cannot say WHY a given row is frozen — it
 * measures the signature; the cause is read in the code and in the transcript.
 *
 * SELECT only. Prints counts, dates and task ids — never the connection string
 * nor message content.
 *
 * #5616 — "store shorter than transcript" (--transcripts): the frozen-end
 * signature above cannot see it — the end is up to date and the seqs are
 * contiguous, yet whole blocks are missing in the middle. --transcripts adds,
 * for THIS seat's Claude sessions (the transcripts live here), the number of
 * sessions whose stored row count is lower than the rows the heal's own
 * streamer + mapper read from the transcript (ClaudeStorageDetector
 * .streamSessionChunks + mapConversationSliceToRows from the served RSM
 * build — same pair as heal-frozen-claude-sessions.mjs). A transcript written
 * within --transcript-active-minutes (default 15) is counted apart ("in
 * flight": the dual-write is asynchronous, its tail may still land). Row
 * counts are cached per file state (size + mtimeMs) in
 * ~/.roo-state-manager/probe-transcript-rows-cache.json — task id, size,
 * mtime, rows only, never content; --no-transcript-cache reads and writes
 * nothing. Still no store write.
 *
 * Usage (from a roo-extensions checkout):
 *   node scripts/pg/probe-frozen-session-ends.mjs [--json out.json] [--top N]
 *        [--active-hours H] [--machine myia-ai-01] [--harness claude]
 *        [--task <task_id>] [--transcripts] [--transcript-active-minutes N]
 *        [--transcript-cache FILE] [--no-transcript-cache]
 * RSM_SERVER_DIR overrides the server dir (needed from a worktree: the .env
 * lives in the main checkout).
 *
 * Exit 0 when the store answered. Exit 2 when the probe cannot measure
 * (no URL, no driver, query refused) — "unmeasured", never "nothing frozen".
 * A failing read on the --task path is an unmeasured probe too: exit 2, not a
 * crash. A --transcripts comparison that cannot run (no RSM build, other
 * seat's --machine filter) never changes the exit code: it is reported as
 * "non mesurées" with its reason (transcripts.measured = false in the JSON).
 */
import { readFile, readdir, stat } from 'node:fs/promises';
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { homedir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { summarizeTranscriptComparison, cachedRows } from './transcript-compare.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SERVER_DIR = process.env.RSM_SERVER_DIR
  ?? resolve(HERE, '../../mcps/internal/servers/roo-state-manager');

const argv = process.argv.slice(2);
const opt = (flag) => {
  const i = argv.indexOf(flag);
  return i >= 0 ? argv[i + 1] : undefined;
};
const flag = (name) => argv.includes(name);
const jsonOut = opt('--json');
const TOP = Math.max(0, parseInt(opt('--top') ?? '12', 10) || 0);
const ACTIVE_HOURS = Math.max(0, parseFloat(opt('--active-hours') ?? '24'));
const MACHINE = (opt('--machine') ?? '').trim().toLowerCase() || null;
const HARNESS = (opt('--harness') ?? '').trim().toLowerCase() || null;
const TASK = (opt('--task') ?? '').trim() || null;
const TRANSCRIPTS = flag('--transcripts');
const NO_TRANSCRIPT_CACHE = flag('--no-transcript-cache');
const ACTIVE_RAW = opt('--transcript-active-minutes');
const TRANSCRIPT_ACTIVE_MIN = ACTIVE_RAW === undefined ? 15 : Math.max(0, Number.parseFloat(ACTIVE_RAW) || 0);
const TRANSCRIPT_CACHE = opt('--transcript-cache');
const CACHE_PATH = TRANSCRIPT_CACHE ?? join(homedir(), '.roo-state-manager', 'probe-transcript-rows-cache.json');
if (flag('--help') || flag('-h')) {
  console.log(`Usage: node scripts/pg/probe-frozen-session-ends.mjs [--json out.json] [--top N]
       [--active-hours H] [--machine ID] [--harness claude|roo|zoo] [--task <task_id>]
       [--transcripts] [--transcript-active-minutes N] [--transcript-cache FILE] [--no-transcript-cache]

  --json out.json   Also write the full result (aggregates + frozen list) as JSON.
  --top N           Frozen conversations listed individually, most recent header first (default 12).
  --active-hours H  A conversation is "active" when its header last_ts is younger than H hours (default 24).
  --machine ID      Restrict to one machine id (case-insensitive).
  --harness X       Restrict to one harness.
  --task <task_id>  Detail one conversation: header fields, row range, last rows (seq, role, ts).

  --transcripts     #5616 — add the count "store shorter than transcript" for THIS seat's Claude
                    sessions: per transcript, stored row count vs the rows the heal's own streamer +
                    mapper read from it (served RSM build). Local seat only: a --machine of another
                    seat or a --harness other than claude reports "non mesurées". With --task, that
                    task alone is compared. Streams the transcripts once (large seats take minutes).
  --transcript-active-minutes N  A transcript written within N minutes is "in flight" (the dual-write
                    is asynchronous) and counted apart from the stable gaps (default 15).
  --transcript-cache FILE  Row-count cache, keyed per file state (size + mtimeMs). Default
                    ~/.roo-state-manager/probe-transcript-rows-cache.json (counts only, never content).
  --no-transcript-cache  Neither read nor write the cache: every transcript is streamed again.`);
  process.exit(0);
}

// ── server .env (values stay in-process) ──
const envPath = join(SERVER_DIR, '.env');
let envText;
try {
  envText = await readFile(envPath, 'utf-8');
} catch (err) {
  console.error(`.env serveur illisible (${envPath}, ${err.code ?? err.message}) — depuis un worktree, poser RSM_SERVER_DIR — non mesuré, exit 2.`);
  process.exit(2);
}
for (const line of envText.split(/\r?\n/)) {
  const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
  if (m && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^["']|["']$/g, '');
}
const url = process.env.UNIFIED_STORE_PG_URL;
if (!url) {
  console.error('UNIFIED_STORE_PG_URL absent du .env serveur — non mesuré, exit 2.');
  process.exit(2);
}
const require = createRequire(join(SERVER_DIR, 'package.json'));
let pg;
try {
  pg = require('pg');
} catch (err) {
  console.error(`Driver pg introuvable depuis ${SERVER_DIR} — non mesuré, exit 2 (${err.code ?? err.message}).`);
  process.exit(2);
}

const H1 = 3600;
const D1 = 86400;
// pg reads `connectionTimeoutMillis` (camelCase, pg 8.21.0 client.js:112 and
// pg-pool index.js:206): `connection_timeout_millis` passes silently and the
// connect wait stays unbounded — statement_timeout only bounds execution.
const CONNECT_TIMEOUT_MS = 10_000;
// A lag of decades is not a frozen end: it is a timestamp read in the wrong
// unit (measured 09/12: roo/zoo rows ~20 628 days behind their header). Those
// rows are counted apart and left out of the frozen counts.
const EPOCH_ARTIFACT_S = 3650 * D1;

/** Per-conversation header × message-range join; one row per conversation that has message rows. */
const PER_CONVERSATION = `
  WITH m AS (
    SELECT task_id,
           COUNT(*)::int      AS rows,
           MAX(seq)::int      AS max_seq,
           MIN(ts)            AS first_msg_ts,
           MAX(ts)            AS last_msg_ts
      FROM messages
     GROUP BY task_id
  )
  SELECT c.task_id, c.machine_id, c.harness, c.workspace, c.msg_count,
         c.first_ts AS header_first_ts, c.last_ts AS header_last_ts,
         m.rows, m.max_seq, m.first_msg_ts, m.last_msg_ts,
         (m.rows = m.max_seq + 1) AS contiguous,
         EXTRACT(EPOCH FROM (c.last_ts - m.last_msg_ts))::float8 AS lag_s
    FROM conversations c
    JOIN m ON m.task_id = c.task_id
   WHERE ($1::text IS NULL OR LOWER(c.machine_id) = $1)
     AND ($2::text IS NULL OR c.harness = $2)`;

const HEADERS_WITHOUT_ROWS = `
  SELECT c.machine_id, c.harness, COUNT(*)::int AS n
    FROM conversations c
    LEFT JOIN messages m ON m.task_id = c.task_id
   WHERE m.task_id IS NULL
     AND ($1::text IS NULL OR LOWER(c.machine_id) = $1)
     AND ($2::text IS NULL OR c.harness = $2)
   GROUP BY c.machine_id, c.harness`;

const pool = new pg.Pool({ connectionString: url, max: 2, statement_timeout: 300_000, connectionTimeoutMillis: CONNECT_TIMEOUT_MS });
const iso = (v) => (v instanceof Date ? v.toISOString() : v);
const days = (s) => +(s / D1).toFixed(2);

let perConv;
let noRows;
try {
  [perConv, noRows] = await Promise.all([
    pool.query(PER_CONVERSATION, [MACHINE, HARNESS]),
    pool.query(HEADERS_WITHOUT_ROWS, [MACHINE, HARNESS]),
  ]);
} catch (err) {
  console.error(`Le store n'a pas répondu à la sonde — non mesuré, exit 2 (${err.code ?? err.message}).`);
  await pool.end().catch(() => {});
  process.exit(2);
}
await pool.end().catch(() => {});

const now = Date.now();
const activeMs = ACTIVE_HOURS * H1 * 1000;
const key = (r) => `${r.machine_id}|${r.harness}`;
const groups = new Map();
const group = (k) => {
  if (!groups.has(k)) groups.set(k, {
    machine_id: k.split('|')[0], harness: k.split('|')[1],
    conversations: 0, rows_gt_header: 0, frozen_1h: 0, frozen_1d: 0,
    active_conversations: 0, active_frozen_1h: 0, active_frozen_1d: 0,
    non_contiguous: 0, no_lag: 0, max_lag_days: 0, no_rows: 0, epoch_artifact: 0,
  });
  return groups.get(k);
};

const frozen = [];
for (const r of perConv.rows) {
  const g = group(key(r));
  g.conversations++;
  if (r.rows > r.msg_count) g.rows_gt_header++;
  if (!r.contiguous) g.non_contiguous++;
  const lag = r.lag_s === null ? null : Number(r.lag_s);
  const headerMs = r.header_last_ts ? new Date(r.header_last_ts).getTime() : NaN;
  const active = Number.isFinite(headerMs) && now - headerMs <= activeMs;
  if (active) g.active_conversations++;
  if (lag === null) { g.no_lag++; continue; }
  if (lag > EPOCH_ARTIFACT_S) { g.epoch_artifact++; continue; }
  if (lag > D1) g.frozen_1d++;
  if (lag > H1) {
    g.frozen_1h++;
    if (active) { g.active_frozen_1h++; if (lag > D1) g.active_frozen_1d++; }
    frozen.push({
      task_id: r.task_id, machine_id: r.machine_id, harness: r.harness, workspace: r.workspace,
      active, msg_count: r.msg_count, rows: r.rows, max_seq: r.max_seq, contiguous: r.contiguous,
      header_last_ts: iso(r.header_last_ts), last_msg_ts: iso(r.last_msg_ts), lag_days: days(lag),
    });
  }
  g.max_lag_days = Math.max(g.max_lag_days, days(lag));
}
for (const r of noRows.rows) group(key(r)).no_rows += Number(r.n);

const table = [...groups.values()].sort((a, b) =>
  a.machine_id.localeCompare(b.machine_id) || a.harness.localeCompare(b.harness));
const sum = (f) => table.reduce((acc, g) => acc + f(g), 0);
const total = {
  machine_id: 'total', harness: '*',
  conversations: sum((g) => g.conversations),
  rows_gt_header: sum((g) => g.rows_gt_header),
  frozen_1h: sum((g) => g.frozen_1h),
  frozen_1d: sum((g) => g.frozen_1d),
  active_conversations: sum((g) => g.active_conversations),
  active_frozen_1h: sum((g) => g.active_frozen_1h),
  active_frozen_1d: sum((g) => g.active_frozen_1d),
  non_contiguous: sum((g) => g.non_contiguous),
  no_lag: sum((g) => g.no_lag),
  max_lag_days: Math.max(0, ...table.map((g) => g.max_lag_days)),
  no_rows: sum((g) => g.no_rows),
  epoch_artifact: sum((g) => g.epoch_artifact),
};
frozen.sort((a, b) => String(b.header_last_ts).localeCompare(String(a.header_last_ts)));

let detail = null;
if (TASK) {
  // A second, narrow read: only when a conversation was named. Same connect
  // timeout as the main pool — a pool without one can hang forever.
  const p2 = new pg.Pool({ connectionString: url, max: 1, statement_timeout: 60_000, connectionTimeoutMillis: CONNECT_TIMEOUT_MS });
  try {
    const head = (await p2.query(
      `SELECT task_id, machine_id, harness, workspace, msg_count, first_ts, last_ts
         FROM conversations WHERE task_id = $1`, [TASK])).rows[0] ?? null;
    const range = (await p2.query(
      `SELECT COUNT(*)::int AS rows, MIN(seq)::int AS min_seq, MAX(seq)::int AS max_seq,
              MIN(ts) AS first_msg_ts, MAX(ts) AS last_msg_ts
         FROM messages WHERE task_id = $1`, [TASK])).rows[0];
    const lastRows = (await p2.query(
      `SELECT seq, role, ts FROM messages WHERE task_id = $1 ORDER BY seq DESC LIMIT 5`, [TASK])).rows;
    // Same epoch guard as the aggregate: a lag of decades is a timestamp read
    // in the wrong unit, not a frozen end — it is reported apart, never as a
    // real delay.
    const lagS = head && range.last_msg_ts
      ? (new Date(head.last_ts) - new Date(range.last_msg_ts)) / 1000
      : null;
    const epochArtifact = lagS !== null && lagS > EPOCH_ARTIFACT_S;
    detail = {
      header: head ? {
        task_id: head.task_id, machine_id: head.machine_id, harness: head.harness,
        workspace: head.workspace, msg_count: head.msg_count,
        first_ts: iso(head.first_ts), last_ts: iso(head.last_ts),
      } : null,
      rows: Number(range.rows),
      min_seq: range.min_seq, max_seq: range.max_seq,
      contiguous: Number(range.rows) === 0 || Number(range.rows) === range.max_seq - range.min_seq + 1,
      first_msg_ts: iso(range.first_msg_ts), last_msg_ts: iso(range.last_msg_ts),
      lag_days: epochArtifact || lagS === null ? null : days(lagS),
      epoch_artifact: epochArtifact,
      last_rows: lastRows.map((x) => ({ seq: x.seq, role: x.role, ts: iso(x.ts) })),
    };
  } catch (err) {
    // A failed read is an unmeasured probe, not a crash: exit 2, as documented.
    // Same one-line rendering as the main path (pg code, else message) —
    // measured to carry neither the connection string nor a value.
    console.error(`Le store n'a pas répondu au détail de la tâche — non mesuré, exit 2 (${err.code ?? err.message}).`);
    await p2.end().catch(() => {});
    process.exit(2);
  }
  await p2.end().catch(() => {});
}

// ── #5616 — "store shorter than transcript" (--transcripts) ──
// Local seat only: the transcripts live here. SELECT on the store + local
// transcript reads; the only write is the row-count cache (never content).
async function measureTranscripts() {
  const localMachine = (process.env.ROOSYNC_MACHINE_ID ?? process.env.COMPUTERNAME ?? 'unknown').toLowerCase();
  if (MACHINE && MACHINE !== localMachine) {
    return { measured: false, reason: `filtre --machine ${MACHINE} ≠ siège local ${localMachine} : les transcripts locaux ne sont pas comparés` };
  }
  if (HARNESS && HARNESS !== 'claude') {
    return { measured: false, reason: `filtre --harness ${HARNESS} : la comparaison ne porte que sur les sessions Claude (harness claude)` };
  }
  let ClaudeStorageDetector;
  let mapConversationSliceToRows;
  let buildDir;
  try {
    const { pathToFileURL } = await import('node:url');
    const { resolveBuildDir } = await import(pathToFileURL(join(SERVER_DIR, 'scripts/lib/resolve-build-dir.mjs')).href);
    buildDir = resolveBuildDir(SERVER_DIR);
    ({ ClaudeStorageDetector } = await import(pathToFileURL(join(buildDir, 'utils/claude-storage-detector.js')).href));
    ({ mapConversationSliceToRows } = await import(pathToFileURL(join(buildDir, 'services/unified-store/dual-write.js')).href));
  } catch (err) {
    return { measured: false, reason: `build RSM illisible (${err.code ?? err.message})` };
  }
  let locations;
  try {
    locations = await ClaudeStorageDetector.detectStorageLocations();
  } catch (err) {
    return { measured: false, reason: `transcripts Claude illisibles (${err.code ?? err.message})` };
  }
  // Same task id as the heal (heal-frozen-claude-sessions.mjs): claude-<projectDir>--<sessionUuid>.
  const transcripts = new Map();
  const seenProjects = new Set();
  for (const location of locations) {
    if (!location?.projectPath || seenProjects.has(location.projectPath)) continue;
    seenProjects.add(location.projectPath);
    let files;
    try {
      files = (await readdir(location.projectPath)).filter((f) => f.endsWith('.jsonl'));
    } catch {
      continue; // unreadable project dir
    }
    const projectBasename = basename(location.projectPath);
    for (const file of files) {
      transcripts.set(`claude-${projectBasename}--${file.replace(/\.jsonl$/, '')}`, join(location.projectPath, file));
    }
  }
  let scope = [...transcripts.keys()];
  if (TASK) {
    if (!transcripts.has(TASK)) return { measured: false, reason: `la tâche ${TASK} n a pas de transcript local` };
    scope = [TASK];
  }

  // Stored row count for the scoped task ids (own pool, same connect timeout as the others).
  const storeRows = new Map();
  const p3 = new pg.Pool({ connectionString: url, max: 1, statement_timeout: 120_000, connectionTimeoutMillis: CONNECT_TIMEOUT_MS });
  try {
    const res = await p3.query(
      `WITH ids AS (SELECT unnest($1::text[]) AS task_id),
            m AS (SELECT task_id, COUNT(*)::int AS rows FROM messages WHERE task_id = ANY($1::text[]) GROUP BY task_id)
       SELECT ids.task_id, COALESCE(m.rows, 0)::int AS rows
         FROM ids LEFT JOIN m ON m.task_id = ids.task_id`, [scope]);
    for (const row of res.rows) storeRows.set(row.task_id, row.rows);
  } catch (err) {
    await p3.end().catch(() => {});
    return { measured: false, reason: `le store n a pas répondu aux comptes par tâche (${err.code ?? err.message})` };
  }
  await p3.end().catch(() => {});

  // Row-count cache: reused only for the exact same file state (size + mtimeMs);
  // pruned to the transcripts this seat holds.
  const cacheEnabled = !NO_TRANSCRIPT_CACHE;
  const cacheEntries = {};
  if (cacheEnabled) {
    try {
      const doc = JSON.parse(readFileSync(CACHE_PATH, 'utf-8'));
      if (doc && typeof doc === 'object' && doc.entries && typeof doc.entries === 'object') Object.assign(cacheEntries, doc.entries);
    } catch { /* no cache yet */ }
  }
  const nextEntries = {};
  for (const taskId of transcripts.keys()) {
    if (cacheEntries[taskId]) nextEntries[taskId] = cacheEntries[taskId];
  }

  const records = [];
  for (const taskId of scope) {
    const file = transcripts.get(taskId);
    let st;
    try {
      st = await stat(file);
    } catch (err) {
      records.push({ task_id: taskId, status: 'unreadable', error: err.code ?? err.message });
      continue;
    }
    const hit = cacheEnabled ? cachedRows(cacheEntries, taskId, st.size, st.mtimeMs) : null;
    if (hit !== null) {
      records.push({ task_id: taskId, status: 'compared', store_rows: storeRows.get(taskId) ?? 0, transcript_rows: hit, mtime_ms: st.mtimeMs, cached: true });
      continue;
    }
    delete nextEntries[taskId]; // stale entry: recomputed below
    try {
      let n = 0;
      const stream = await ClaudeStorageDetector.streamSessionChunks(file, { chunkEntries: 500 }, (sequence) => {
        n += mapConversationSliceToRows(taskId, sequence, 0).length;
      });
      if (!stream.complete) {
        records.push({ task_id: taskId, status: 'unreadable', error: 'lecture du transcript incomplète' });
        continue;
      }
      let mtimeMs = st.mtimeMs;
      if (cacheEnabled) {
        const st2 = await stat(file);
        mtimeMs = st2.mtimeMs;
        // only a file that did not move under the reader is cached
        if (st2.size === st.size && st2.mtimeMs === st.mtimeMs) nextEntries[taskId] = { size: st.size, mtimeMs: st.mtimeMs, rows: n };
      }
      records.push({ task_id: taskId, status: 'compared', store_rows: storeRows.get(taskId) ?? 0, transcript_rows: n, mtime_ms: mtimeMs, cached: false });
    } catch (err) {
      records.push({ task_id: taskId, status: 'unreadable', error: err.code ?? err.message });
    }
  }

  let cacheNote = null;
  if (cacheEnabled) {
    try {
      mkdirSync(dirname(CACHE_PATH), { recursive: true });
      const tmp = `${CACHE_PATH}.tmp-${process.pid}`;
      writeFileSync(tmp, JSON.stringify({ version: 1, updated_at: new Date().toISOString(), entries: nextEntries }));
      renameSync(tmp, CACHE_PATH);
    } catch (err) {
      cacheNote = `cache non écrit (${err.code ?? err.message})`;
    }
  }
  const summary = summarizeTranscriptComparison(records, { activeMinutes: TRANSCRIPT_ACTIVE_MIN, nowMs: Date.now() });
  return {
    measured: true,
    local_machine: localMachine,
    build: basename(buildDir),
    active_minutes: TRANSCRIPT_ACTIVE_MIN,
    cache: cacheEnabled ? CACHE_PATH : null,
    ...(cacheNote ? { cache_note: cacheNote } : {}),
    ...(TASK ? { task: TASK } : {}),
    ...summary,
  };
}

const transcriptStats = TRANSCRIPTS ? await measureTranscripts() : null;

const result = {
  probe: 'frozen-session-ends (#5266)',
  measured_at: new Date().toISOString(),
  active_hours: ACTIVE_HOURS,
  filters: { machine: MACHINE, harness: HARNESS },
  table, total,
  frozen_count_1h: frozen.length,
  frozen: frozen.slice(0, TOP),
  detail,
  transcripts: transcriptStats,
};
if (jsonOut) writeFileSync(jsonOut, JSON.stringify({ ...result, frozen_all_1h: frozen }, null, 2));

const pad = (s, n) => String(s).padStart(n);
console.log(`# Sondes des fins figées (#5266) — ${result.measured_at}`);
console.log(`Filtres : machine=${MACHINE ?? '*'} harness=${HARNESS ?? '*'} ; actif = en-tête de moins de ${ACTIVE_HOURS} h`);
console.log('');
console.log(`${'machine'.padEnd(14)}${'harness'.padEnd(8)}${'convs'.padStart(7)}${'>hdr'.padStart(7)}${'fig1h'.padStart(7)}${'fig1j'.padStart(7)}${'act'.padStart(6)}${'actFig1h'.padStart(10)}${'actFig1j'.padStart(10)}${'trous'.padStart(7)}${'maxJ'.padStart(8)}${'sansR'.padStart(7)}${'époque'.padStart(8)}`);
const line = (g) => `${g.machine_id.padEnd(14)}${g.harness.padEnd(8)}${pad(g.conversations, 7)}${pad(g.rows_gt_header, 7)}${pad(g.frozen_1h, 7)}${pad(g.frozen_1d, 7)}${pad(g.active_conversations, 6)}${pad(g.active_frozen_1h, 10)}${pad(g.active_frozen_1d, 10)}${pad(g.non_contiguous, 7)}${pad(g.max_lag_days, 8)}${pad(g.no_rows, 7)}${pad(g.epoch_artifact, 8)}`;
for (const g of table) console.log(line(g));
console.log(line(total));
console.log('  (>hdr = rangées > msg_count de l en-tête ; fig1h/fig1j = fin figée > 1 h / > 1 j ; act = sessions actives ;');
console.log('   actFig = actives et figées ; trous = rangée de seq non contiguës ; maxJ = retard max en jours ; sansR = en-têtes sans aucune rangée ;');
console.log('   époque = retard > 10 ans, horodatage d une autre unité — exclu des fins figées)');
console.log('');
console.log(`Fin figée > 1 h : ${frozen.length} conversations. Les ${Math.min(TOP, frozen.length)} plus récentes par en-tête :`);
for (const f of frozen.slice(0, TOP)) {
  console.log(`  ${f.header_last_ts}  ${f.machine_id}/${f.harness}  lag ${pad(f.lag_days, 6)} j  rows ${pad(f.rows, 6)} (max_seq ${f.max_seq}${f.contiguous ? '' : ', TROUS'})  msg_count ${pad(f.msg_count, 6)}  ${f.active ? 'ACTIVE' : '      '}  ${f.task_id}`);
}
if (transcriptStats === null) {
  console.log('');
  console.log('Transcriptions : non comparées (--transcripts ajoute le compte « store plus court que la transcription »).');
} else if (!transcriptStats.measured) {
  console.log('');
  console.log(`Transcriptions : non mesurées — ${transcriptStats.reason}`);
} else {
  const t = transcriptStats;
  console.log('');
  console.log(`Transcriptions locales comparées — Claude, siège ${t.local_machine}, build ${t.build} : ${t.files} fichiers ; ${t.compared} comparées (${t.cached} cache, ${t.streamed} lues) ; ${t.unreadable} illisibles`);
  console.log(`  store plus court que la transcription : ${t.shorter} — ${t.shorter_stable} stables (${t.missing_rows_stable} rangées manquantes) + ${t.shorter_in_flight} en vol (transcript écrit depuis moins de ${t.active_minutes} min, ${t.missing_rows_in_flight} rangées)`);
  console.log(`  égales ${t.equal} ; vides (0 = 0) ${t.empty} ; store plus long que la transcription (transcript caviardé) ${t.longer}`);
  if (t.shorter_list.length) {
    console.log(`  Les ${Math.min(TOP, t.shorter_list.length)} plus courtes (manquantes décroissantes) :`);
    for (const s of t.shorter_list.slice(0, TOP)) {
      console.log(`  ${s.task_id}  store ${pad(s.store_rows, 6)}  transcript ${pad(s.transcript_rows, 6)}  manquantes ${pad(s.missing_rows, 6)}  mtime ${new Date(s.transcript_mtime_ms).toISOString()}  ${s.in_flight ? 'EN VOL' : 'stable'}`);
    }
  }
  if (t.unreadable_list.length) console.log(`  illisibles : ${t.unreadable_list.join(', ')}`);
  if (t.cache_note) console.log(`  ${t.cache_note}`);
}
if (detail) {
  console.log('');
  console.log(`Détail ${TASK}:`);
  console.log(JSON.stringify(detail, null, 2));
}
