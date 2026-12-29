#!/usr/bin/env node
'use strict';
// Contract: PreCompact / PostCompact JSON on stdin (#5520, V1 pilot).
// PreCompact: plain stdout is used as instructions for the compaction summary,
// capped at 10000 characters per hook. Nothing on stdout for any other event.
// PostCompact (Claude Code >= 2.1.76): stdout has no documented effect; the hook
// only logs the summary size, the guardrail of the trial.
// Every error is fail-open (exit 0, no output).

const fs = require('fs');
const os = require('os');
const path = require('path');

const REQUEST = [
  'Open-task identifier list. At the end of the summary, add a section titled "Open identifiers".',
  'For each task that is still open or in progress, list the identifiers that task still needs:',
  'issue and PR numbers with their repository (form: owner/repo#1234), full 40-character commit SHAs,',
  'file paths and function names. Copy each one exactly as it appears in the conversation.',
  'Do not shorten, complete or invent any. Nothing else goes in that section.',
].join('\n');

function logLine(fields) {
  const file = process.env.COMPACT_IDENTIFIERS_LOG || path.join(os.homedir(), '.claude', 'compact-identifiers.jsonl');
  fs.appendFileSync(file, JSON.stringify(fields) + '\n');
}

function summaryChars(summary) {
  if (typeof summary === 'string') return summary.length;
  if (!Array.isArray(summary)) return 0;
  return summary.reduce((n, block) => n + (block && typeof block.text === 'string' ? block.text.length : 0), 0);
}

function main(raw) {
  const payload = raw ? JSON.parse(raw) : {};
  const event = payload.hook_event_name;
  const base = {
    ts: new Date().toISOString(),
    event,
    session_id: payload.session_id || '',
    trigger: payload.trigger || '',
    cwd: payload.cwd || '',
  };
  if (event === 'PreCompact') {
    // The instruction goes out even if the log cannot be written: a cut that is
    // not in the log is simply not counted in the armed arm.
    process.stdout.write(REQUEST + '\n');
    logLine(base);
  } else if (event === 'PostCompact') {
    logLine({ ...base, summary_chars: summaryChars(payload.compact_summary) });
  }
}

let raw = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => { raw += chunk; });
process.stdin.on('end', () => {
  try {
    main(raw);
  } catch (_) {
    // fail-open: a broken hook never blocks a compaction
  }
});
