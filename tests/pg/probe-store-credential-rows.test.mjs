// Witness for scripts/pg/probe-store-credential-rows.mjs (#5195 volet 3, rx#5595 review).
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
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROW_FORM, boxVerdict, classifyRows, liveHashOf } from '../../scripts/pg/probe-store-credential-rows.mjs';

const PROBE = fileURLToPath(new URL('../../scripts/pg/probe-store-credential-rows.mjs', import.meta.url));

const SHAPE = 'UNIFIED_STORE_PG_URL=postgres://';
const LIVE = 'postgres://alice:Synth-Pass-1@db.example.internal:5432/store';
const LIVE_ROW = `UNIFIED_STORE_PG_URL=${LIVE}`;
const LIVE_HASH = liveHashOf(LIVE);
const row = (task_id, content) => ({ task_id, ts: '2026-08-17T11:14:30Z', role: 'user', machine_id: 'seat-a', workspace: 'ws', content });
const ids = (list) => list.map((r) => r.task_id);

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
const PG_STUB = `
const { readFileSync } = require('node:fs');
exports.Pool = class {
  query(sql) {
    const m = /\\b(ILIKE|LIKE)\\s+'%([^%']+)%'/.exec(String(sql));
    const text = (r) => (typeof r.content === 'string' ? r.content : '');
    const anyCase = m && /^ilike$/i.test(m[1]);
    const hit = !m ? null
      : (r) => (anyCase ? text(r).toLowerCase().includes(m[2].toLowerCase()) : text(r).includes(m[2]));
    const rows = hit ? JSON.parse(readFileSync(process.env.PROBE_ROWS, 'utf8')).filter(hit) : [];
    return Promise.resolve({ rows });
  }
  end() { return Promise.resolve(); }
};
`;

function runProbe(urlLine, rows) {
  const dir = mkdtempSync(join(tmpdir(), 'probe-cred-rows-'));
  try {
    mkdirSync(join(dir, 'node_modules', 'pg'), { recursive: true });
    writeFileSync(join(dir, 'package.json'), '{}');
    writeFileSync(join(dir, '.env'), `UNIFIED_STORE_PG_URL=${urlLine}\n`);
    writeFileSync(join(dir, 'rows.json'), JSON.stringify(rows));
    writeFileSync(join(dir, 'node_modules', 'pg', 'index.js'), PG_STUB);
    const env = { ...process.env, RSM_SERVER_DIR: dir, PROBE_ROWS: join(dir, 'rows.json') };
    delete env.UNIFIED_STORE_PG_URL;
    const run = spawnSync(process.execPath, [PROBE], { env, encoding: 'utf8' });
    return { status: run.status, out: `${run.stdout ?? ''}${run.stderr ?? ''}` };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('CLI: a live URL without readable userinfo exits 2 and never prints TENU (review point 1)', () => {
  const run = runProbe('postgres://db.example.internal:5432/store', [row('t', LIVE_ROW)]);
  assert.equal(run.status, 2);
  assert.match(run.out, /NON mesuré/);
  assert.equal(run.out.includes('TENU'), false);
});

test('CLI: measured, the verdict names the shape and no credential text is printed', () => {
  const rows = [row('live', LIVE_ROW), row('other', `${SHAPE}svc:Other-Pass-2@host/db`)];
  const run = runProbe(LIVE, rows);
  assert.equal(run.status, 0);
  assert.match(run.out, /1 ligne\(s\) à URL vivante — NON tenu/);
  assert.ok(run.out.includes(`pour la seule forme ${SHAPE}`));
  assert.equal(run.out.includes('Synth-Pass-1'), false);
  assert.equal(run.out.includes('Other-Pass-2'), false);
  assert.equal(run.out.includes('alice:'), false);
});

test('CLI: a mixed-case row is counted — the SQL pre-filter reads any case, as ROW_FORM does (rx#5595 P3)', () => {
  const mixedCase = `${SHAPE.split('=')[0].toLowerCase()}=POSTGRES://${LIVE.slice('postgres://'.length)}`;
  const run = runProbe(LIVE, [row('live-upper', LIVE_ROW), row('live-mixed-case', mixedCase)]);
  assert.equal(run.status, 0);
  // 1 is what a case-sensitive pre-filter (LIKE) reads: the row never reaches the probe.
  assert.match(run.out, /2 ligne\(s\) à URL vivante — NON tenu/);
});
