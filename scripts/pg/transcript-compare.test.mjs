#!/usr/bin/env node
// Suite of scripts/pg/transcript-compare.mjs (#5616) — zero dependency, run by `node`.
//
//   node scripts/pg/transcript-compare.test.mjs     # exit 0 = all green
//
// Synthetic records only: the module has no I/O (the probe owns the store, the
// filesystem and the RSM build), so the classification and aggregation rules
// are tested without a database or a real transcript.

import {
  ACTIVE_MINUTES_DEFAULT,
  classifyRowCounts,
  cachedRows,
  summarizeTranscriptComparison,
} from './transcript-compare.mjs';

let failures = 0;
let assertions = 0;
function check(name, cond, detail) {
  assertions += 1;
  if (cond) {
    console.log('  ok   ' + name);
  } else {
    failures += 1;
    console.log('  FAIL ' + name + (detail !== undefined ? ' -- ' + JSON.stringify(detail) : ''));
  }
}

const MIN = 60_000;
const NOW = Date.UTC(2026, 11, 22, 12, 0, 0);

console.log('classifyRowCounts');
check('store < transcript -> shorter', classifyRowCounts(9, 10) === 'shorter');
check('store == transcript -> equal', classifyRowCounts(10, 10) === 'equal');
check('store > transcript -> longer', classifyRowCounts(11, 10) === 'longer');
check('0 vs 0 is equal, not shorter', classifyRowCounts(0, 0) === 'equal');

console.log('cachedRows');
const entries = {
  t1: { size: 100, mtimeMs: 5000, rows: 42 },
  t2: { size: 100, mtimeMs: 5000, rows: 'not-a-number' },
  t3: { size: 100, mtimeMs: 5000, rows: -1 },
};
check('exact file state -> cached rows', cachedRows(entries, 't1', 100, 5000) === 42);
check('size changed -> miss', cachedRows(entries, 't1', 101, 5000) === null);
check('mtime changed -> miss', cachedRows(entries, 't1', 100, 5001) === null);
check('unknown task -> miss', cachedRows(entries, 'nope', 100, 5000) === null);
check('non-finite rows -> miss', cachedRows(entries, 't2', 100, 5000) === null);
check('negative rows -> miss', cachedRows(entries, 't3', 100, 5000) === null);
check('no cache object -> miss', cachedRows(undefined, 't1', 100, 5000) === null);
check('null cache object -> miss', cachedRows(null, 't1', 100, 5000) === null);

console.log('summarizeTranscriptComparison — mixed records');
{
  const records = [
    { task_id: 'stable-short', status: 'compared', store_rows: 90, transcript_rows: 100, mtime_ms: NOW - 60 * MIN, cached: true },
    { task_id: 'inflight-short', status: 'compared', store_rows: 45, transcript_rows: 50, mtime_ms: NOW - 5 * MIN, cached: false },
    { task_id: 'equal', status: 'compared', store_rows: 30, transcript_rows: 30, mtime_ms: NOW - 200 * MIN, cached: true },
    { task_id: 'empty', status: 'compared', store_rows: 0, transcript_rows: 0, mtime_ms: NOW - 1 * MIN, cached: false },
    { task_id: 'longer', status: 'compared', store_rows: 12, transcript_rows: 10, mtime_ms: NOW - 300 * MIN, cached: true },
    { task_id: 'broken-b', status: 'unreadable', error: 'EACCES' },
    { task_id: 'broken-a', status: 'unreadable', error: 'lecture du transcript incomplète' },
  ];
  const s = summarizeTranscriptComparison(records, { activeMinutes: 15, nowMs: NOW });
  check('files = every record', s.files === 7, s.files);
  check('compared = the compared ones', s.compared === 5, s.compared);
  check('cached = 3, streamed = 2', s.cached === 3 && s.streamed === 2, [s.cached, s.streamed]);
  check('equal = 1', s.equal === 1, s.equal);
  check('empty = 1 (0=0 never a gap)', s.empty === 1, s.empty);
  check('longer = 1 (redacted transcript, not a gap)', s.longer === 1 && s.shorter === 2, [s.longer, s.shorter]);
  check('shorter stable = 1', s.shorter_stable === 1, s.shorter_stable);
  check('shorter in flight = 1', s.shorter_in_flight === 1, s.shorter_in_flight);
  check('missing rows stable = 10', s.missing_rows_stable === 10, s.missing_rows_stable);
  check('missing rows in flight = 5', s.missing_rows_in_flight === 5, s.missing_rows_in_flight);
  check('unreadable = 2, sorted list', s.unreadable === 2 && s.unreadable_list.join(',') === 'broken-a,broken-b', s.unreadable_list);
  check('shorter_list sorted by missing desc', s.shorter_list.map((x) => x.task_id).join(',') === 'stable-short,inflight-short', s.shorter_list.map((x) => x.task_id));
  const stable = s.shorter_list.find((x) => x.task_id === 'stable-short');
  const flight = s.shorter_list.find((x) => x.task_id === 'inflight-short');
  check('stable entry: in_flight false, missing 10', stable.in_flight === false && stable.missing_rows === 10, stable);
  check('inflight entry: in_flight true, missing 5', flight.in_flight === true && flight.missing_rows === 5, flight);
}

console.log('summarizeTranscriptComparison — in-flight boundary');
{
  const at = (mtime_ms) => summarizeTranscriptComparison([
    { task_id: 'x', status: 'compared', store_rows: 1, transcript_rows: 2, mtime_ms, cached: false },
  ], { activeMinutes: 15, nowMs: NOW });
  check('exactly activeMinutes old -> in flight', at(NOW - 15 * MIN).shorter_in_flight === 1, at(NOW - 15 * MIN));
  check('activeMinutes + 1 ms old -> stable', at(NOW - 15 * MIN - 1).shorter_stable === 1, at(NOW - 15 * MIN - 1));
  check('mtime in the future -> in flight', at(NOW + MIN).shorter_in_flight === 1);
  check('activeMinutes 0: same instant -> in flight', summarizeTranscriptComparison([
    { task_id: 'x', status: 'compared', store_rows: 1, transcript_rows: 2, mtime_ms: NOW, cached: false },
  ], { activeMinutes: 0, nowMs: NOW }).shorter_in_flight === 1);
  check('activeMinutes 0: 1 ms old -> stable', summarizeTranscriptComparison([
    { task_id: 'x', status: 'compared', store_rows: 1, transcript_rows: 2, mtime_ms: NOW - 1, cached: false },
  ], { activeMinutes: 0, nowMs: NOW }).shorter_stable === 1);
}

console.log('summarizeTranscriptComparison — empty input and defaults');
{
  check('default active minutes is 15', ACTIVE_MINUTES_DEFAULT === 15, ACTIVE_MINUTES_DEFAULT);
  const s = summarizeTranscriptComparison([], { nowMs: NOW });
  check('no records -> zeros, empty lists', s.files === 0 && s.compared === 0 && s.shorter === 0 && s.shorter_list.length === 0 && s.unreadable_list.length === 0, s);
  const d = summarizeTranscriptComparison([
    { task_id: 'a', status: 'compared', store_rows: 0, transcript_rows: 3, mtime_ms: NOW - 60 * MIN, cached: false },
  ], { nowMs: NOW });
  check('default activeMinutes applies (1 h old -> stable)', d.shorter_stable === 1, d);
}

console.log('');
if (failures > 0) {
  console.log(`${failures} FAILED out of ${assertions} assertions`);
  process.exit(1);
}
console.log(`all ${assertions} assertions passed`);
process.exit(0);