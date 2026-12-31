// Witness for scripts/pg/probe-store-credential-rows.mjs (#5195 volet 3, rx#5595 review;
// #6021 second count).
//
//   node --test tests/pg/probe-store-credential-rows.test.mjs
//
// node:test, not vitest: the root vitest include is 'tests/**/*.test.ts' only
// (same reason as tests/monitoring, #4348). CI runs this file from the
// monitoring-tests job of .github/workflows/ci.yml. It needs no store and no
// driver: only the pure exports of the probe are exercised.
//
// Importing the probe must run nothing (no .env read, no store query, no
// process.exit): this file importing it at top level and still running its
// tests is that guard's witness. Every string below is synthetic — no
// credential is read here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  MIN_VALUE_LENGTH, ROW_FORM, VALUE_COLUMNS, boxVerdict, classifyRows, liveHashOf,
  isLoopbackUrl, liveValueSpellings, logSafety, measureWholeValue, readabilitySql, valueCountSql,
} from '../../scripts/pg/probe-store-credential-rows.mjs';

const PROBE = fileURLToPath(new URL('../../scripts/pg/probe-store-credential-rows.mjs', import.meta.url));

const SHAPE = 'UNIFIED_STORE_PG_URL=postgres://';
const LIVE = 'postgres://alice:Synth-Pass-1@db.example.internal:5432/store';
const LIVE_ROW = `UNIFIED_STORE_PG_URL=${LIVE}`;
const LIVE_HASH = liveHashOf(LIVE);
const row = (task_id, content) => ({ task_id, ts: '2026-08-17T11:14:30Z', role: 'user', machine_id: 'seat-a', workspace: 'ws', content });
const ids = (list) => list.map((r) => r.task_id);

// A password long enough to be searched as a whole value (#6021): the phase-1
// hash comparison accepts any length, the phase-2 count refuses under 12.
const LONG_SECRET = 'Synth-Pass-0001';
const LIVE_LONG = `postgres://alice:${LONG_SECRET}@db.example.internal:5432/store`;

test('liveHashOf: hashes user:password@ only, null without readable userinfo', () => {
  assert.match(LIVE_HASH, /^[0-9a-f]{64}$/);
  // The scheme spelling is not part of the credential.
  assert.equal(liveHashOf('postgresql://alice:Synth-Pass-1@other.example/other'), LIVE_HASH);
  // The user and the password both are.
  assert.notEqual(liveHashOf('postgres://alice:Synth-Pass-2@db.example.internal:5432/store'), LIVE_HASH);
  assert.notEqual(liveHashOf('postgres://bob:Synth-Pass-1@db.example.internal:5432/store'), LIVE_HASH);
  // No user:password@ -> nothing to compare against.
  assert.equal(liveHashOf('postgres://db.example.internal:5432/store'), null);
  assert.equal(liveHashOf('postgres://alice@db.example.internal/store'), null);
  assert.equal(liveHashOf(''), null);
  assert.equal(liveHashOf(undefined), null);
});

test('ROW_FORM: every occurrence, any case, and only the one shape', () => {
  const content = `${SHAPE}a:b@h1/db and unified_store_pg_url=POSTGRES://c:d@h2?x=1 end`;
  assert.deepEqual(Array.from(content.matchAll(ROW_FORM), (m) => m[1]), ['postgres://a:b@', 'POSTGRES://c:d@']);
  // matchAll leaves no position behind: a later row is read from its start.
  assert.equal(ROW_FORM.lastIndex, 0);
  // Out of the probe's scope on purpose — the verdict line names the shape for that reason.
  assert.equal(ROW_FORM.test('UNIFIED_STORE_PG_URL=postgresql://a:b@h'), false);
  assert.equal(ROW_FORM.test('{"UNIFIED_STORE_PG_URL": "postgres://a:b@h"}'), false);
  assert.equal(ROW_FORM.test('see postgres://a:b@h'), false);
});

test('classifyRows: a row is live when ANY of its URLs is the live value (review point 2)', () => {
  const rows = [
    row('placeholder-then-live', `${SHAPE}<user>:<password>@host/db ... ${LIVE_ROW}`),
    row('other-single', `${SHAPE}svc:Other-Pass-2@host/db`),
    row('other-twice', `${SHAPE}a:B-1@h ${SHAPE}a:B-2@h`),
  ];
  const c = classifyRows(rows, LIVE_HASH);
  assert.equal(c.comparable, true);
  assert.deepEqual(ids(c.live), ['placeholder-then-live']);
  assert.deepEqual(ids(c.other), ['other-single', 'other-twice']);
  // Distinct values are counted over ALL matches, not the first one of a row.
  assert.equal(c.formDistinctValues, 5);
  assert.equal(c.otherDistinctValues, 3);
  assert.equal(c.form[0].hashes.length, 2);
  // A classified row carries labels and hashes, nothing else.
  assert.deepEqual(Object.keys(c.form[0]).sort(), ['hashes', 'machine_id', 'role', 'task_id', 'ts', 'workspace']);
});

test('classifyRows: the content is dropped — no credential text leaves the rows', () => {
  const c = classifyRows([row('t', `${SHAPE}alice:Synth-Pass-1@db.example.internal/store`)], LIVE_HASH);
  const dumped = JSON.stringify(c);
  assert.equal(dumped.includes('Synth-Pass-1'), false);
  assert.equal(dumped.includes('alice:'), false);
  assert.equal(dumped.includes('postgres://'), false);
  assert.equal('content' in c.form[0], false);
  assert.deepEqual(ids(c.live), ['t']);
});

test('classifyRows: rows without readable userinfo, or without text, are not form rows', () => {
  const rows = [
    row('no-userinfo', `${SHAPE}@host/db`),
    row('at-in-path', 'UNIFIED_STORE_PG_URL=postgres:///dir/x@y'),
    row('number', 42),
    row('no-content', undefined),
    row('live', LIVE_ROW),
  ];
  const c = classifyRows(rows, LIVE_HASH);
  assert.deepEqual(ids(c.form), ['live']);
  assert.deepEqual(ids(c.live), ['live']);
  assert.deepEqual(c.other, []);
  assert.equal(c.otherDistinctValues, 0);
  assert.equal(c.formDistinctValues, 1);
});

test('classifyRows: without a live hash nothing is comparable — unmeasured is not zero (review point 1)', () => {
  const liveHash = liveHashOf('postgres://db.example.internal:5432/store');
  assert.equal(liveHash, null);
  const c = classifyRows([row('t', `${SHAPE}a:b@h`)], liveHash);
  assert.equal(c.comparable, false);
  assert.equal(c.live, null);
  assert.equal(c.other, null);
  assert.equal(c.otherDistinctValues, null);
  // The shape itself is still counted.
  assert.deepEqual(ids(c.form), ['t']);
  assert.equal(c.formDistinctValues, 1);
  // The CLI path: the verdict this classification feeds exits 2.
  const verdict = boxVerdict(c.comparable, c.comparable ? c.live.length : null);
  assert.equal(verdict.exitCode, 2);
  assert.match(verdict.text, /NON mesuré/);
  assert.doesNotMatch(verdict.text, /TENU/);
});

test('boxVerdict: unmeasured is never TENU; TENU names the one shape (review points 1 and 3)', () => {
  for (const unmeasured of [boxVerdict(false, 0), boxVerdict(false, null)]) {
    assert.equal(unmeasured.exitCode, 2);
    assert.match(unmeasured.text, /NON mesuré/);
    assert.doesNotMatch(unmeasured.text, /TENU/);
  }
  const held = boxVerdict(true, 0);
  assert.equal(held.exitCode, 0);
  assert.match(held.text, /TENU pour cette forme uniquement/);
  assert.ok(held.text.includes(`pour la seule forme ${SHAPE}`));
  assert.equal(ROW_FORM.test(`${SHAPE}a:b@h`), true);
  const notHeld = boxVerdict(true, 48);
  assert.equal(notHeld.exitCode, 0);
  assert.match(notHeld.text, /48 ligne/);
  assert.match(notHeld.text, /NON tenu/);
  assert.doesNotMatch(notHeld.text, /TENU/);
});

// ── #6021: the whole value, four columns ──

test('liveValueSpellings: decoded first, then the URL spellings when they differ; null under 12 characters', () => {
  // A plain password: one spelling only.
  assert.deepEqual(liveValueSpellings(LIVE_LONG), [LONG_SECRET]);
  // The password written URL-encoded in the live URL: both spellings are searched.
  const encoded = liveValueSpellings('postgres://alice:Synth-P%40ss-0001@db.example.internal/store');
  assert.deepEqual(encoded, ['Synth-P@ss-0001', 'Synth-P%40ss-0001']);
  // The strict RFC 3986 spelling joins when encodeURIComponent leaves a character alone.
  const strict = liveValueSpellings(`postgres://alice:${LONG_SECRET}!x@db.example.internal/store`);
  assert.deepEqual(strict, [`${LONG_SECRET}!x`, `${LONG_SECRET}%21x`]);
  // The JSON spelling joins when JSON escapes a character: tool_calls is JSON.
  const quoted = liveValueSpellings(`postgres://alice:${LONG_SECRET}%22x@db.example.internal/store`);
  assert.deepEqual(quoted, [`${LONG_SECRET}"x`, `${LONG_SECRET}%22x`, `${LONG_SECRET}\\"x`]);
  // Under the floor the count would mean nothing: unmeasured, not a number.
  assert.equal(liveValueSpellings(`postgres://alice:${'x'.repeat(MIN_VALUE_LENGTH - 1)}@h/db`), null);
  assert.equal(liveValueSpellings(`postgres://alice:${'x'.repeat(MIN_VALUE_LENGTH)}@h/db`).length, 1);
  // No password at all.
  assert.equal(liveValueSpellings('postgres://alice@db.example.internal/store'), null);
  assert.equal(liveValueSpellings('postgres://db.example.internal:5432/store'), null);
  assert.equal(liveValueSpellings(undefined), null);
});

test('logSafety: the bound parameter must be unable to reach the server log', () => {
  // The store as measured on 31/12 (PG 18.7): nothing logs a statement, and an
  // errored statement is logged without its parameters.
  const safe = logSafety({ log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0' });
  assert.equal(safe.safe, true);
  // Statement logging on, parameters in full: the value would be written.
  const leaky = logSafety({ log_statement: 'all', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0' });
  assert.equal(leaky.safe, false);
  assert.match(leaky.reasons.join(' '), /log_statement/);
  // Duration logging is a statement log too.
  assert.equal(logSafety({ log_statement: 'none', log_min_duration_statement: '0', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0' }).safe, false);
  // log_parameter_max_length = 0 closes the normal door…
  assert.equal(logSafety({ log_statement: 'all', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '0', log_parameter_max_length_on_error: '0' }).safe, true);
  // …but not the error door, which has its own setting.
  const errorLeak = logSafety({ log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '0', log_parameter_max_length_on_error: '-1' });
  assert.equal(errorLeak.safe, false);
  assert.match(errorLeak.reasons.join(' '), /log_parameter_max_length_on_error/);
  // A server that does not list that setting falls back to log_parameter_max_length.
  const older = { log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'error' };
  assert.equal(logSafety({ ...older, log_parameter_max_length: '0' }).safe, true);
  assert.equal(logSafety({ ...older, log_parameter_max_length: '-1' }).safe, false);
  // Errors not logged at all: the error door is shut.
  assert.equal(logSafety({ log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'panic', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '-1' }).safe, true);
  // Unknown settings are unknown, and unknown is not safe.
  assert.equal(logSafety({}).safe, false);
  assert.equal(logSafety({ log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0', log_statement_bogus: 'x' }).safe, true);
  // The sampled logs and auto_explain are doors too (PG 13+, and when loaded).
  const base = { log_statement: 'none', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0' };
  assert.equal(logSafety({ ...base, log_min_duration_sample: '-1', log_transaction_sample_rate: '0' }).safe, true);
  assert.equal(logSafety({ ...base, log_min_duration_sample: '100' }).safe, false);
  assert.equal(logSafety({ ...base, log_transaction_sample_rate: '0.01' }).safe, false);
  assert.equal(logSafety({ ...base, 'auto_explain.log_min_duration': '-1', 'auto_explain.log_parameter_max_length': '-1' }).safe, true);
  assert.equal(logSafety({ ...base, 'auto_explain.log_min_duration': '5000', 'auto_explain.log_parameter_max_length': '-1' }).safe, false);
  assert.equal(logSafety({ ...base, 'auto_explain.log_min_duration': '5000', 'auto_explain.log_parameter_max_length': '0' }).safe, true);
  // `ddl` and `mod` do not log a SELECT.
  assert.equal(logSafety({ log_statement: 'mod', log_min_duration_statement: '-1', log_min_error_statement: 'error', log_parameter_max_length: '-1', log_parameter_max_length_on_error: '0' }).safe, true);
});

test('valueCountSql / readabilitySql: the value is a bound parameter, never a text', () => {
  const col = VALUE_COLUMNS[1];
  const sql = valueCountSql(col, [LONG_SECRET, `${LONG_SECRET}%21`]);
  assert.equal(sql.includes(LONG_SECRET), false);
  assert.match(sql, /position\(\$1::text in coalesce\(tool_calls::text, ''\)\) > 0/);
  assert.match(sql, /position\(\$2::text in coalesce\(tool_calls::text, ''\)\) > 0/);
  assert.match(sql, /FROM messages/);
  assert.match(sql, /count\(\*\)::int AS n/);
  // The four columns are the four the store owner named.
  assert.deepEqual(VALUE_COLUMNS.map((c) => c.key), ['messages.content', 'messages.tool_calls', 'roosync_messages.body', 'roosync_dashboard_messages.content']);
  // Readability carries no parameter at all.
  for (const c of VALUE_COLUMNS) {
    const r = readabilitySql(c);
    assert.equal(/\$\d/.test(r), false);
    assert.match(r, /SELECT length\(coalesce\(/);
  }
});

const SETTINGS_SAFE = [
  { name: 'log_statement', setting: 'none' },
  { name: 'log_min_duration_statement', setting: '-1' },
  { name: 'log_min_error_statement', setting: 'error' },
  { name: 'log_parameter_max_length', setting: '-1' },
  { name: 'log_parameter_max_length_on_error', setting: '0' },
];

function recordingPool(answer) {
  const calls = [];
  return {
    calls,
    async query(sql, params) {
      calls.push({ sql: String(sql), params });
      if (/\bpg_settings\b/.test(String(sql))) {
        if (answer.settingsError) throw Object.assign(new Error('refused'), { code: answer.settingsError });
        return { rows: answer.settings ?? SETTINGS_SAFE };
      }
      if (/\bpg_stat_ssl\b/.test(String(sql))) return { rows: 'ssl' in answer ? answer.ssl : [{ ssl: true }] };
      if (/\blength\(/.test(String(sql))) {
        if (answer.refuse) throw Object.assign(new Error('refused'), { code: answer.refuse });
        return { rows: [{ n: 1 }] };
      }
      if (answer.countError) throw Object.assign(new Error('refused'), { code: answer.countError });
      return { rows: answer.countRows ?? [{ n: 0, first_ts: null, last_ts: null }] };
    },
  };
}

test('measureWholeValue: refuses to bind the value when the server could log it', async () => {
  const pool = recordingPool({ settings: [
    { name: 'log_statement', setting: 'all' },
    { name: 'log_min_duration_statement', setting: '-1' },
    { name: 'log_min_error_statement', setting: 'error' },
    { name: 'log_parameter_max_length', setting: '-1' },
    { name: 'log_parameter_max_length_on_error', setting: '0' },
  ] });
  const out = await measureWholeValue(pool, LIVE_LONG);
  assert.equal(out.measured, false);
  assert.equal(out.safe, false);
  assert.ok(out.reasons.length >= 1);
  // Only the settings query ran, and it carries no parameter at all.
  assert.equal(pool.calls.length, 1);
  assert.equal(pool.calls[0].params, undefined);
  assert.equal(JSON.stringify(pool.calls).includes(LONG_SECRET), false);
});

test('measureWholeValue: a remote link without TLS never receives the value; loopback needs no proof', async () => {
  for (const ssl of [[{ ssl: false }], [], [{ ssl: null }]]) {
    const pool = recordingPool({ ssl });
    const out = await measureWholeValue(pool, LIVE_LONG);
    assert.equal(out.measured, false);
    assert.equal(out.safe, false);
    assert.match(out.reasons.join(' '), /sans TLS/);
    assert.equal(pool.calls.some((c) => Array.isArray(c.params)), false);
    assert.equal(JSON.stringify(pool.calls).includes(LONG_SECRET), false);
  }
  const local = recordingPool({ ssl: [{ ssl: false }] });
  assert.equal((await measureWholeValue(local, `postgres://alice:${LONG_SECRET}@127.0.0.1:5433/store`)).measured, true);
  assert.equal(local.calls.some((c) => /pg_stat_ssl/.test(c.sql)), false);
});

test('measureWholeValue: a readable column whose count fails is unmeasured, never 0', async () => {
  // The scan reads the whole column: a timeout meets the count, not the readability check.
  for (const [answer, reason] of [[{ countError: '57014' }, /délai dépassé/], [{ countRows: [] }, /lecture impossible/], [{ countRows: [{}] }, /lecture impossible/]]) {
    const out = await measureWholeValue(recordingPool(answer), LIVE_LONG);
    assert.equal(out.measured, false);
    assert.equal(out.columns.length, 4);
    for (const c of out.columns) {
      assert.equal(c.measured, false);
      assert.equal('rows' in c, false);
      assert.match(c.reason, reason);
    }
  }
});

test('measureWholeValue: log settings that cannot be read bind nothing', async () => {
  const pool = recordingPool({ settingsError: '42501' });
  const out = await measureWholeValue(pool, LIVE_LONG);
  assert.equal(out.measured, false);
  assert.match(out.reasons.join(' '), /journal serveur illisible/);
  assert.equal(pool.calls.length, 1);
});

test('isLoopbackUrl: loopback hosts only, and never when ?host= overrides the authority', () => {
  for (const h of ['127.0.0.1:5433', 'localhost', '[::1]:5432']) assert.equal(isLoopbackUrl(`postgres://a:b@${h}/store`), true, h);
  for (const u of [LIVE_LONG, 'postgres://a:b@127.0.0.1.example.com/store', 'postgres://a:b@localhost/store?host=db.example.internal', 'not a url', undefined]) assert.equal(isLoopbackUrl(u), false, String(u));
});

test('measureWholeValue: the value travels as a bound parameter, never in the SQL text', async () => {
  const pool = recordingPool({});
  const out = await measureWholeValue(pool, LIVE_LONG);
  assert.equal(out.measured, true);
  assert.equal(out.columns.length, 4);
  const counts = pool.calls.filter((c) => /count\(\*\)/.test(c.sql));
  assert.equal(counts.length, 4);
  for (const c of counts) {
    assert.equal(c.sql.includes(LONG_SECRET), false);
    assert.deepEqual(c.params, [LONG_SECRET]);
  }
  // The readability queries bind nothing.
  for (const c of pool.calls.filter((x) => /\blength\(/.test(x.sql))) assert.equal(c.params, undefined);
  // Nothing of the value leaves the measurement.
  assert.equal(JSON.stringify(out).includes(LONG_SECRET), false);
  assert.equal(JSON.stringify(out).includes('Synth'), false);
});

test('measureWholeValue: an unreadable column is unmeasured, never 0, and the others are read', async () => {
  const pool = recordingPool({ refuse: '42501' });
  const out = await measureWholeValue(pool, LIVE_LONG);
  assert.equal(out.measured, false);
  assert.equal(out.columns.length, 4);
  assert.equal(out.columns.every((c) => c.measured === false), true);
  assert.match(out.columns[0].reason, /droit de lecture refusé/);
  // The value was never bound: the refusal happened on the parameter-free query.
  assert.equal(pool.calls.some((c) => Array.isArray(c.params)), false);
});

test('measureWholeValue: a value too short to be a credential is unmeasured', async () => {
  const pool = recordingPool({});
  const out = await measureWholeValue(pool, 'postgres://alice:Short-1@db.example.internal/store');
  assert.equal(out.measured, false);
  assert.match(out.reasons.join(' '), /trop courte/);
  assert.equal(pool.calls.filter((c) => /count\(\*\)/.test(c.sql)).length, 0);
});

// ── CLI boundary: the process itself, over a fake server dir (no store) ──
// The probe takes RSM_SERVER_DIR for its .env and loads `pg` from that dir:
// a temp dir with a synthetic .env, a rows file and a Pool stub is enough to
// run the real entry point. Synthetic strings only.
// The stub answers by the predicate the SQL text carries: `ILIKE '%p%'` keeps
// the rows containing p in any case, `LIKE '%p%'` the exact case only, any
// other text nothing. The case of the SQL pre-filter is thereby a witnessed
// behaviour and not a string of the query: a mixed-case row reaches the probe
// only through ILIKE, which reads it in any case, as ROW_FORM (/gi) does
// (rx#5595, P3 of review 6443957071).
// #6021: the stub also answers the settings query (pg_settings), the
// readability query (length) and the count query (position($n …)), so the
// four columns are counted from a rows file keyed by table. An unreadable
// table is refused with the SQLSTATE the test names.
const PG_STUB = `
const { readFileSync } = require('node:fs');
const load = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')); } catch { return null; } };
const refused = (code) => Promise.reject(Object.assign(new Error('refused'), { code }));
exports.Pool = class {
  query(sql, params) {
    const text = String(sql);
    if (/\\bpg_settings\\b/.test(text)) {
      const settings = load(process.env.PROBE_SETTINGS) ?? {};
      return Promise.resolve({ rows: Object.entries(settings).map(([name, setting]) => ({ name, setting })) });
    }
    if (/\\bpg_stat_ssl\\b/.test(text)) return Promise.resolve({ rows: [{ ssl: process.env.PROBE_SSL !== 'off' }] });
    const table = (/\\bFROM\\s+([a-z_]+)/i.exec(text) || [])[1];
    const all = load(process.env.PROBE_ROWS);
    const rowsOf = Array.isArray(all) ? all : ((all ?? {})[table] ?? []);
    const unreadable = load(process.env.PROBE_UNREADABLE) ?? {};
    if (/\\blength\\(/.test(text)) return unreadable[table] ? refused(unreadable[table]) : Promise.resolve({ rows: [{ n: 1 }] });
    if (/\\bcount\\(\\*\\)/.test(text)) {
      if (unreadable[table]) return refused(unreadable[table]);
      const clauses = Array.from(text.matchAll(/position\\(\\$(\\d+)::text\\s+in\\s+coalesce\\(([a-z_.]+?)(?:::text)?,\\s*''\\)\\)\\s*>\\s*0/gi));
      const tsCol = (/\\bmin\\((\\w+)\\)/.exec(text) || [])[1];
      const hit = (r) => clauses.some((m) => {
        const value = params[Number(m[1]) - 1];
        const cell = r[m[2]];
        return typeof cell === 'string' && cell.includes(value);
      });
      const hits = rowsOf.filter(hit);
      const ts = hits.map((r) => String(r[tsCol])).sort();
      return Promise.resolve({ rows: [{ n: hits.length, first_ts: ts[0] ?? null, last_ts: ts[ts.length - 1] ?? null }] });
    }
    if (process.env.PROBE_DOWN) return refused(process.env.PROBE_DOWN);
    const m = /\\b(ILIKE|LIKE)\\s+'%([^%']+)%'/.exec(text);
    const contentOf = (r) => (typeof r.content === 'string' ? r.content : '');
    const anyCase = m && /^ilike$/i.test(m[1]);
    const hit = !m ? null
      : (r) => (anyCase ? contentOf(r).toLowerCase().includes(m[2].toLowerCase()) : contentOf(r).includes(m[2]));
    const rows = hit ? rowsOf.filter(hit) : [];
    return Promise.resolve({ rows });
  }
  end() { return Promise.resolve(); }
};
`;

function runProbe(urlLine, rows, opts = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'probe-cred-rows-'));
  try {
    mkdirSync(join(dir, 'node_modules', 'pg'), { recursive: true });
    writeFileSync(join(dir, 'package.json'), '{}');
    writeFileSync(join(dir, '.env'), `UNIFIED_STORE_PG_URL=${urlLine}\n`);
    writeFileSync(join(dir, 'rows.json'), JSON.stringify(rows));
    writeFileSync(join(dir, 'node_modules', 'pg', 'index.js'), PG_STUB);
    const settings = join(dir, 'settings.json');
    writeFileSync(settings, JSON.stringify(Object.fromEntries((opts.settings ?? SETTINGS_SAFE).map((s) => [s.name, s.setting]))));
    const env = { ...process.env, RSM_SERVER_DIR: dir, PROBE_ROWS: join(dir, 'rows.json'), PROBE_SETTINGS: settings };
    if (opts.unreadable) {
      const unreadable = join(dir, 'unreadable.json');
      writeFileSync(unreadable, JSON.stringify(opts.unreadable));
      env.PROBE_UNREADABLE = unreadable;
    }
    delete env.UNIFIED_STORE_PG_URL;
    env.PROBE_SSL = opts.ssl ?? 'on';
    if (opts.down) env.PROBE_DOWN = opts.down;
    const json = join(dir, 'out.json');
    const run = spawnSync(process.execPath, [PROBE, ...(opts.json ? ['--json', json] : [])], { env, encoding: 'utf8' });
    return { status: run.status, out: `${run.stdout ?? ''}${run.stderr ?? ''}`, json: opts.json ? readFileSync(json, 'utf8') : null };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const messageRow = (task_id, content, extra = {}) => ({ ...row(task_id, content), ...extra });

test('CLI: a live URL without readable userinfo exits 2 and never prints TENU (review point 1)', () => {
  const run = runProbe('postgres://db.example.internal:5432/store', { messages: [messageRow('t', LIVE_ROW)] });
  assert.equal(run.status, 2);
  assert.match(run.out, /NON mesuré/);
  assert.equal(run.out.includes('TENU'), false);
});

test('CLI: measured, the verdict names the shape, the four counts are printed, and no credential text is printed', () => {
  const rows = {
    messages: [
      messageRow('live', `UNIFIED_STORE_PG_URL=${LIVE_LONG}`, { tool_calls: '{}' }),
      messageRow('other', `${SHAPE}svc:Other-Pass-2@host/db`, { tool_calls: '{}' }),
    ],
    roosync_messages: [],
    roosync_dashboard_messages: [],
  };
  const run = runProbe(LIVE_LONG, rows);
  assert.equal(run.status, 0);
  assert.match(run.out, /1 ligne\(s\) à URL vivante — NON tenu/);
  assert.ok(run.out.includes(`pour la seule forme ${SHAPE}`));
  // The four columns, one count each, with their dates.
  for (const key of VALUE_COLUMNS.map((c) => c.key)) assert.match(run.out, new RegExp(`\\s${key.replace('.', '\\.')}\\s+:`));
  assert.match(run.out, /messages\.content\s+: 1 ligne\(s\)/);
  assert.match(run.out, /messages\.tool_calls\s+: 0 ligne\(s\)/);
  assert.match(run.out, /Critère #6021 : les quatre colonnes ont été lues/);
  // Not the value, not its encoded spelling, not the other credential, not a hash.
  assert.equal(run.out.includes(LONG_SECRET), false);
  assert.equal(run.out.includes('Other-Pass-2'), false);
  assert.equal(run.out.includes('alice:'), false);
  assert.equal(run.out.includes('postgres://alice'), false);
});

test('CLI: a value carried by tool_calls ONLY is counted — the shape probe reads 0', () => {
  const rows = {
    messages: [messageRow('tool-only', 'nothing to see in the content', {
      tool_calls: JSON.stringify([{ name: 'bash', arguments: { command: `psql ${LIVE_LONG}` } }]),
    })],
  };
  const run = runProbe(LIVE_LONG, rows);
  assert.equal(run.status, 0);
  assert.match(run.out, /messages\.content\s+: 0 ligne\(s\)/);
  assert.match(run.out, /messages\.tool_calls\s+: 1 ligne\(s\)\s+2026-08-17T11:14:30Z → 2026-08-17T11:14:30Z/);
  assert.equal(run.out.includes(LONG_SECRET), false);
});

test('CLI: a URL-encoded value is counted — both spellings are searched', () => {
  const urlLine = 'postgres://alice:Synth-P%40ss-0001@db.example.internal:5432/store';
  const rows = {
    messages: [],
    roosync_messages: [
      { created_at: '2026-12-30T09:00:00Z', body: 'see postgres://alice:Synth-P%40ss-0001@db.example.internal/store' },
    ],
  };
  const run = runProbe(urlLine, rows);
  assert.equal(run.status, 0);
  assert.match(run.out, /roosync_messages\.body\s+: 1 ligne\(s\)/);
  assert.match(run.out, /messages\.content\s+: 0 ligne\(s\)/);
  // Neither spelling is printed.
  assert.equal(run.out.includes('Synth-P%40ss-0001'), false);
  assert.equal(run.out.includes('Synth-P@ss-0001'), false);
});

test('CLI: an unreadable column exits 2 and is reported unmeasured, never 0', () => {
  const rows = { messages: [messageRow('live', `UNIFIED_STORE_PG_URL=${LIVE_LONG}`, { tool_calls: '{}' })] };
  const run = runProbe(LIVE_LONG, rows, { unreadable: { roosync_dashboard_messages: '42501' } });
  assert.equal(run.status, 2);
  assert.match(run.out, /roosync_dashboard_messages\.content\s+: NON mesuré — colonne illisible : droit de lecture refusé/);
  assert.match(run.out, /messages\.content\s+: 1 ligne\(s\)/);
  assert.match(run.out, /Critère #6021 : NON mesuré/);
  assert.equal(run.out.includes(LONG_SECRET), false);
});

test('CLI: a server that could log the bound parameter is refused — no count at all', () => {
  const rows = { messages: [messageRow('live', `UNIFIED_STORE_PG_URL=${LIVE_LONG}`, { tool_calls: '{}' })] };
  const settings = SETTINGS_SAFE.map((s) => (s.name === 'log_statement' ? { ...s, setting: 'all' } : s));
  const run = runProbe(LIVE_LONG, rows, { settings });
  assert.equal(run.status, 2);
  assert.match(run.out, /Critère #6021 : NON mesuré/);
  assert.match(run.out, /log_statement/);
  // The four columns are still named, each as unmeasured.
  for (const key of VALUE_COLUMNS.map((c) => c.key)) assert.match(run.out, new RegExp(`${key.replace('.', '\\.')}\\s+: NON mesuré`));
  assert.equal(run.out.includes(LONG_SECRET), false);
});

test('CLI: a store that does not answer exits 2 — no count, no verdict', () => {
  const run = runProbe(LIVE_LONG, { messages: [] }, { down: '57014' });
  assert.equal(run.status, 2);
  assert.match(run.out, /non mesuré, exit 2 \(57014\)/);
  assert.equal(/ligne\(s\)|TENU/.test(run.out), false);
});

test('CLI: --json carries the four counts and never the value, in any spelling', () => {
  const live = 'postgres://alice:Synth-P%40ss-0001@db.example.internal:5432/store';
  const rows = { messages: [messageRow('live', `UNIFIED_STORE_PG_URL=${live}`, { tool_calls: '{"p":"Synth-P@ss-0001"}' })] };
  const run = runProbe(live, rows, { json: true });
  assert.equal(run.status, 0);
  assert.deepEqual(JSON.parse(run.json).whole_value.columns.map((c) => [c.column, c.rows]), [
    ['messages.content', 1], ['messages.tool_calls', 1], ['roosync_messages.body', 0], ['roosync_dashboard_messages.content', 0],
  ]);
  for (const s of ['Synth-P%40ss-0001', 'Synth-P@ss-0001', liveHashOf(live)]) assert.equal(run.json.includes(s), false);
});

test('CLI: a remote store without TLS is refused — exit 2, no count', () => {
  const rows = { messages: [messageRow('live', `UNIFIED_STORE_PG_URL=${LIVE_LONG}`, { tool_calls: '{}' })] };
  const run = runProbe(LIVE_LONG, rows, { ssl: 'off' });
  assert.equal(run.status, 2);
  assert.match(run.out, /messages\.content\s+: NON mesuré — liaison distante sans TLS/);
  assert.equal(run.out.includes(LONG_SECRET), false);
});

test('CLI: a mixed-case row is counted — the SQL pre-filter reads any case, as ROW_FORM does (rx#5595 P3)', () => {
  const mixedCase = `${SHAPE.split('=')[0].toLowerCase()}=POSTGRES://${LIVE_LONG.slice('postgres://'.length)}`;
  const rows = { messages: [messageRow('live-upper', `UNIFIED_STORE_PG_URL=${LIVE_LONG}`, { tool_calls: '{}' }), messageRow('live-mixed-case', mixedCase, { tool_calls: '{}' })] };
  const run = runProbe(LIVE_LONG, rows);
  assert.equal(run.status, 0);
  // 1 is what a case-sensitive pre-filter (LIKE) reads: the row never reaches the probe.
  assert.match(run.out, /2 ligne\(s\) à URL vivante — NON tenu/);
});
