// #5616 — pure helpers of the transcript comparison added to
// scripts/pg/probe-frozen-session-ends.mjs (--transcripts).
//
// "Store shorter than transcript": for one Claude session, the store holds
// fewer message rows than the rows the heal's own streamer + mapper read from
// the transcript. The frozen-end probe cannot see it: the end is up to date
// and the seqs are contiguous.
//
// No I/O here: the probe owns the filesystem, the store and the RSM build.
// This module only classifies and aggregates, so the rules are testable
// without a database or a transcript.

/** A transcript written within this many minutes is "in flight" (the dual-write is asynchronous:
 *  its last rows may still be on their way to the store — never counted as a stable gap). */
export const ACTIVE_MINUTES_DEFAULT = 15;

/** 'shorter' = the store holds FEWER rows than the transcript (the gap this probe looks for). */
export function classifyRowCounts(storeRows, transcriptRows) {
  if (storeRows < transcriptRows) return 'shorter';
  if (storeRows > transcriptRows) return 'longer';
  return 'equal';
}

/** Rows cached for this exact file state (size + mtime), or null when the file changed or is unknown. */
export function cachedRows(cacheEntries, taskId, size, mtimeMs) {
  const entry = cacheEntries?.[taskId];
  if (!entry || typeof entry !== 'object') return null;
  if (entry.size !== size || entry.mtimeMs !== mtimeMs) return null;
  if (!Number.isFinite(entry.rows) || entry.rows < 0) return null;
  return entry.rows;
}

/**
 * Aggregate the per-session records of one comparison run.
 *
 * A record is either
 *   { task_id, status: 'compared', store_rows, transcript_rows, mtime_ms, cached }
 * or
 *   { task_id, status: 'unreadable', error }
 *
 * `shorter_in_flight` = store shorter AND the transcript was written within
 * `activeMinutes` of `nowMs`: the tail may still be in flight, reported apart
 * from `shorter_stable` (the sessions that show a real gap).
 */
export function summarizeTranscriptComparison(records, { activeMinutes = ACTIVE_MINUTES_DEFAULT, nowMs = Date.now() } = {}) {
  const activeMs = Math.max(0, Number(activeMinutes) || 0) * 60_000;
  const summary = {
    files: records.length,
    compared: 0,
    cached: 0,
    streamed: 0,
    equal: 0,
    empty: 0,
    shorter: 0,
    shorter_stable: 0,
    shorter_in_flight: 0,
    longer: 0,
    unreadable: 0,
    missing_rows_stable: 0,
    missing_rows_in_flight: 0,
    shorter_list: [],
    unreadable_list: [],
  };
  for (const record of records) {
    if (record?.status !== 'compared') {
      summary.unreadable++;
      summary.unreadable_list.push(record?.task_id ?? '?');
      continue;
    }
    summary.compared++;
    if (record.cached) summary.cached++;
    else summary.streamed++;
    const storeRows = Number(record.store_rows) || 0;
    const transcriptRows = Number(record.transcript_rows) || 0;
    if (storeRows === 0 && transcriptRows === 0) { summary.empty++; continue; }
    if (storeRows === transcriptRows) { summary.equal++; continue; }
    if (storeRows > transcriptRows) { summary.longer++; continue; }
    const missing = transcriptRows - storeRows;
    const inFlight = nowMs - Number(record.mtime_ms) <= activeMs;
    summary.shorter++;
    if (inFlight) {
      summary.shorter_in_flight++;
      summary.missing_rows_in_flight += missing;
    } else {
      summary.shorter_stable++;
      summary.missing_rows_stable += missing;
    }
    summary.shorter_list.push({
      task_id: record.task_id,
      store_rows: storeRows,
      transcript_rows: transcriptRows,
      missing_rows: missing,
      transcript_mtime_ms: record.mtime_ms,
      in_flight: inFlight,
    });
  }
  summary.shorter_list.sort((a, b) => b.missing_rows - a.missing_rows || String(a.task_id).localeCompare(String(b.task_id)));
  summary.unreadable_list.sort();
  return summary;
}