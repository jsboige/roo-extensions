#!/usr/bin/env node
// condensation-loop (#5307)
// Contract: SessionStart JSON on stdin; compact only; stdout is SessionStart
// additionalContext above the limit. Every error is fail-open (exit 0, no output).
// Wiring: settings.template.json -> hooks.SessionStart -> node <repo>/scripts/hooks/condensation-loop.js
// State: <tmp>/condensation-loop/<session hash>.json; durable log: ~/.claude/condensation-loop.jsonl.

const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');

function envInt(name, fallback) {
  const value = process.env[name];
  if (!value || !/^\d+$/.test(value)) return fallback;
  const n = Number(value);
  return Number.isSafeInteger(n) ? n : fallback;
}

try {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  if (input.source === 'compact') {
    if (typeof input.session_id !== 'string' || !input.session_id.trim()) throw new Error('missing session');
    // 0 = count, never instruct. A summary rate shows work, not a full session (maintainer, 23/12, #5307).
    const limit = envInt('CONDENSATION_LOOP_MAX', 0);
    const windowMin = envInt('CONDENSATION_LOOP_WINDOW_MIN', 60);
    const dir = path.join(os.tmpdir(), 'condensation-loop');
    const id = crypto.createHash('sha256').update(input.session_id).digest('hex');
    const state = path.join(dir, id + '.json');
    // An unreadable state restarts the count at zero: throwing here would leave
    // the bad file in place and silence the counter for the rest of the session.
    let timestamps = [];
    try {
      const stored = JSON.parse(fs.readFileSync(state, 'utf8'));
      if (Array.isArray(stored)) timestamps = stored.filter(Number.isFinite);
    } catch (_) {}
    const now = Date.now();
    timestamps = timestamps.filter(t => t >= now - windowMin * 60000 && t <= now);
    timestamps.push(now);
    const count = timestamps.length;
    const instructed = limit !== 0 && count > limit;
    const log = process.env.CONDENSATION_LOOP_LOG || path.join(os.homedir(), '.claude', 'condensation-loop.jsonl');
    fs.mkdirSync(dir, { recursive: true });
    fs.mkdirSync(path.dirname(log), { recursive: true });
    const temp = state + '.' + process.pid + '.' + crypto.randomBytes(8).toString('hex') + '.tmp';
    fs.writeFileSync(temp, JSON.stringify(timestamps), { flag: 'wx' });
    fs.renameSync(temp, state);
    fs.appendFileSync(log, JSON.stringify({ ts: new Date(now).toISOString(), session_id: input.session_id, cwd: input.cwd, count, limit, instructed }) + '\n');
    if (instructed) {
      const message = `Cette session a été résumée ${count} fois en ${windowMin} minutes (limite ${limit} posée sur ce poste, #5307). Ne prends aucun nouveau travail. Lance /handover maintenant : écris la passation, commit et push le travail utile, supprime le cron de cette session et poste [HANDOVER] en précisant l'arrêt sur boucle de condensation et le nombre ${count}. Pour que la lane ne reste pas éteinte, termine ce post par une ligne « [WAKE-CLAUDE] <machine>:<workspace> » : une session fraîche reprend. Une session lancée par un worker planifié ou par un [WAKE-CLAUDE] ne pose pas cette ligne : elle écrit le reste sur son issue et termine. Puis arrête-toi. Si la passation est déjà écrite, arrête-toi simplement.`;
      process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: message } }));
    }
  }
} catch (_) {
  // Never block a session, including on corrupt state or a failed log write.
}
