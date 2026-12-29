'use strict';
// Suite for compact-identifiers.js (#5520 V1 pilot): plain text on PreCompact,
// nothing on stdout otherwise, the firing log, fail-open. Pure node spawnSync
// of the REAL hook, zero npm deps.
// Run: node scripts/hooks/tests/compact-identifiers.test.js
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const hook = process.env.COMPACT_IDENTIFIERS_TEST_HOOK || path.join(__dirname, '..', 'compact-identifiers.js');
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'compact-identifiers-test-'));
const log = path.join(temp, 'log.jsonl');
let checks = 0;
let failures = 0;

function call(payload, extra = {}) {
  return spawnSync(process.execPath, [hook], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, TMP: temp, TEMP: temp, TMPDIR: temp, COMPACT_IDENTIFIERS_LOG: log, ...extra },
  });
}

function check(name, condition) {
  checks++;
  console.log((condition ? '  ok   ' : '  FAIL ') + name);
  if (!condition) failures++;
}

function readLog() {
  return fs.existsSync(log) ? fs.readFileSync(log, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line)) : [];
}

function compact(trigger, session, extra = {}) {
  return call({ hook_event_name: 'PreCompact', trigger, session_id: session, cwd: 'D:/seat/workspace' }, extra);
}

const common = { hook_event_name: 'PreCompact', session_id: 'session-a', cwd: 'D:/seat/workspace' };
const auto = compact('auto', 'session-a');
check('auto compaction gets plain text, exit 0', auto.status === 0 && auto.stdout.startsWith('Open-task identifier list.') && !auto.stderr);
check('manual compaction gets the same text', compact('manual', 'session-b').stdout === auto.stdout);
const text = auto.stdout.trim();
check('text is not a JSON envelope', !text.startsWith('{'));
check('text asks for issues, PRs and their repository', /issue and PR numbers with their repository/.test(text));
check('text asks for full commit SHAs', /full 40-character commit SHAs/.test(text));
check('text asks for file paths and function names', /file paths and function names/.test(text));
check('text forbids inventing', /Do not shorten, complete or invent any/.test(text));
check('text stays under the 10000-character cap', text.length > 0 && text.length < 10000);
check('text is short (under 800 characters)', text.length < 800);
check('text is ASCII only', /^[\x20-\x7e\s]+$/.test(text));

for (const event of ['SessionStart', 'Stop', 'PreToolUse', 'PostToolUse', 'UserPromptSubmit', 'SubagentStop', 'Notification', 'PreSkillLoad', 'SessionEnd']) {
  const r = call({ hook_event_name: event, trigger: 'auto', session_id: 'session-a' });
  check(event + ' stays silent', r.status === 0 && !r.stdout && !r.stderr);
}
for (const [name, payload] of [['malformed JSON', '{'], ['empty stdin', ''], ['non-object JSON', '[1,2]'], ['null', 'null']]) {
  const r = call(payload);
  check(name + ' fails open', r.status === 0 && !r.stdout && !r.stderr);
}
check('nothing was logged by the silent paths', readLog().length === 2);

const rows = readLog();
check('each PreCompact firing is one log line', rows.length === 2 && rows.every((row) => row.event === 'PreCompact'));
check('log line carries trigger, session and cwd', rows[0].trigger === 'auto' && rows[0].session_id === 'session-a' && rows[0].cwd === 'D:/seat/workspace');
check('log line carries an ISO UTC timestamp', !Number.isNaN(Date.parse(rows[0].ts)) && /Z$/.test(rows[0].ts));
check('firing is appended, never overwritten', rows[1].session_id === 'session-b' && rows[1].trigger === 'manual');

const posted = call({ hook_event_name: 'PostCompact', trigger: 'auto', session_id: 'session-a', cwd: 'D:/seat/workspace', compact_summary: 'abc'.repeat(100) });
const postedRows = readLog();
const last = postedRows.at(-1);
check('PostCompact is silent and logs the summary size', posted.status === 0 && !posted.stdout && !posted.stderr && postedRows.length === 3 && last.event === 'PostCompact' && last.summary_chars === 300);
const blocks = call({ hook_event_name: 'PostCompact', trigger: 'manual', compact_summary: [{ type: 'text', text: 'abcd' }, { type: 'other' }, { type: 'text', text: 'ef' }] });
check('PostCompact sums the text blocks', blocks.status === 0 && !blocks.stdout && readLog().at(-1).summary_chars === 6);
const missing = call({ hook_event_name: 'PostCompact', trigger: 'auto', session_id: 'session-a' });
check('PostCompact without a summary logs zero', missing.status === 0 && !missing.stdout && readLog().at(-1).summary_chars === 0);

const unwritable = compact('auto', 'session-c', { COMPACT_IDENTIFIERS_LOG: path.join(temp, 'no-such-dir', 'log.jsonl') });
check('unwritable log still sends the text, exit 0', unwritable.status === 0 && unwritable.stdout === auto.stdout && !unwritable.stderr);
const blocked = call({ hook_event_name: 'PostCompact', compact_summary: 'x' }, { COMPACT_IDENTIFIERS_LOG: path.join(temp, 'no-such-dir', 'log.jsonl') });
check('unwritable log on PostCompact fails open', blocked.status === 0 && !blocked.stdout && !blocked.stderr);

fs.rmSync(temp, { recursive: true, force: true });
console.log(`${checks - failures}/${checks} checks passed`);
process.exitCode = failures ? 1 : 0;
