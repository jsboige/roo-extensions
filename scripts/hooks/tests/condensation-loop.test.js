#!/usr/bin/env node
// Child-process tests: node scripts/hooks/tests/condensation-loop.test.js
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const hook = process.env.CONDENSATION_TEST_HOOK || path.join(__dirname, '..', 'condensation-loop.js');
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'condensation-test-'));
const dir = path.join(temp, 'condensation-loop');
const log = path.join(temp, 'events.jsonl');
let failures = 0, checks = 0;
function check(name, condition) {
  checks++;
  console.log((condition ? '  ok   ' : '  FAIL ') + name);
  if (!condition) failures++;
}
function call(payload, extra = {}) {
  return spawnSync(process.execPath, [hook], { input: typeof payload === 'string' ? payload : JSON.stringify(payload), encoding: 'utf8', env: { ...process.env, TMP: temp, TEMP: temp, TMPDIR: temp, CONDENSATION_LOOP_LOG: log, ...extra } });
}
function compact(id, extra) { return call({ session_id: id, cwd: '/example', source: 'compact' }, { CONDENSATION_LOOP_MAX: '4', ...extra }); }
function state(id) { return path.join(dir, crypto.createHash('sha256').update(id).digest('hex') + '.json'); }
function readLog() { return fs.readFileSync(log, 'utf8').trim().split('\n').map(JSON.parse); }
for (const source of ['startup', 'resume', 'clear']) {
  const r = call({ session_id: 'ignored', source });
  check('other source ' + source + ' writes nothing', r.status === 0 && !r.stdout && !fs.existsSync(dir) && !fs.existsSync(log));
}
const first = Array.from({ length: 4 }, () => compact('threshold'));
check('four are silent', first.every(r => r.status === 0 && r.stdout === ''));
const fifth = compact('threshold');
let output;
try { output = JSON.parse(fifth.stdout).hookSpecificOutput; } catch (_) { output = {}; }
check('fifth gives SessionStart instruction with count', fifth.status === 0 && output.hookEventName === 'SessionStart' && /5 fois/.test(output.additionalContext || ''));
check('instruction names the hand-over and the relay', /\/handover/.test(output.additionalContext || '') && /\[WAKE-CLAUDE\]/.test(output.additionalContext || ''));
const sixth = compact('threshold');
check('sixth repeats instruction with count', /6 fois/.test(sixth.stdout));
check('log records counts and instruction', JSON.stringify(readLog().map(x => [x.count, x.limit, x.instructed])) === JSON.stringify([[1,4,false],[2,4,false],[3,4,false],[4,4,false],[5,4,true],[6,4,true]]));
fs.writeFileSync(state('old'), JSON.stringify([Date.now() - 61 * 60000]));
compact('old');
check('expired timestamp is pruned', JSON.parse(fs.readFileSync(state('old'), 'utf8')).length === 1 && readLog().at(-1).count === 1);
compact('other');
check('sessions remain separate', readLog().at(-1).count === 1);
const zero = Array.from({ length: 6 }, () => compact('zero', { CONDENSATION_LOOP_MAX: '0' }));
check('zero counts but never instructs', zero.every(r => !r.stdout && r.status === 0) && readLog().at(-1).count === 6 && readLog().at(-1).limit === 0);
// undefined removes the variable from the child's environment: this is the seat that set nothing.
const unset = Array.from({ length: 12 }, () => compact('unset', { CONDENSATION_LOOP_MAX: undefined }));
check('without a limit a very active session is never stopped', unset.every(r => !r.stdout && r.status === 0) && readLog().at(-1).count === 12 && readLog().at(-1).limit === 0);
for (const [name, payload] of [['bad JSON', '{'], ['missing session', { source: 'compact' }]]) {
  const r = call(payload);
  check(name + ' fails open', r.status === 0 && !r.stdout && !r.stderr);
}
fs.writeFileSync(state('corrupt'), '{');
const corrupt = compact('corrupt');
check('corrupt state fails open', corrupt.status === 0 && !corrupt.stdout && !corrupt.stderr);
const recovered = Array.from({ length: 4 }, () => compact('corrupt'));
check('corrupt state restarts the count instead of silencing it', /5 fois/.test(recovered.at(-1).stdout));
const unwritable = compact('unwritable', { CONDENSATION_LOOP_LOG: dir });
check('unwritable log fails open', unwritable.status === 0 && !unwritable.stdout && !unwritable.stderr);
const hostile = '../../escape\\outside';
compact(hostile);
check('path characters cannot escape state folder', fs.existsSync(state(hostile)) && !fs.existsSync(path.join(temp, 'escape')));
const invalid = Array.from({ length: 6 }, () => compact('invalid', { CONDENSATION_LOOP_MAX: '1x' }));
check('invalid limit uses default', invalid.every(r => !r.stdout) && readLog().at(-1).limit === 0);
console.log(`${checks - failures}/${checks} checks passed`);
process.exitCode = failures ? 1 : 0;
