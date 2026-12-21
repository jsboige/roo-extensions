#!/usr/bin/env node
/**
 * #5195 — read-only recall probe of the conversation store: message rows of
 * public.messages that carry a connection URL with credentials in clear
 * (`UNIFIED_STORE_PG_URL=postgres://user:password@host…`), and how many of
 * them carry the store's LIVE credential value.
 *
 * Measured by web1 on 07/12 (#5195): 70 rows in 59 conversations carried the
 * shape (1 of them without extractable userinfo); 48 rows in 44 conversations
 * carried the same credentials as the live value (17/08 11:14Z → 14/11 12:25Z).
 *
 * Volet 1 (ms#2124, bumped rx#5259) masks secrets at the store write boundary;
 * ms#2188 pins the skeleton-to-store path. This probe is the recall side
 * (volet 3): run it before/after the stored rows are masked (volet 2, the
 * store owner's gesture) to measure zero on the acceptance criterion.
 *
 * SELECT only. Prints counts, dates and machine/workspace labels — NEVER the
 * connection string, a credential value, a hash of one, or message content.
 * The live value stays in process: the comparison is a local sha256 of its
 * `scheme://user:password@` prefix, never printed either.
 *
 * Usage (from a roo-extensions checkout):
 *   node scripts/pg/probe-store-credential-rows.mjs [--json out.json]
 * RSM_SERVER_DIR overrides the server dir (the .env lives in the main checkout).
 *
 * Exit 0 when the store answered. Exit 2 when the probe cannot measure
 * (no URL, no driver, query refused) — "unmeasured", never "0 rows".
 */
import { readFile } from 'node:fs/promises';
import { writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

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
if (flag('--help') || flag('-h')) {
  console.log(`Usage: node scripts/pg/probe-store-credential-rows.mjs [--json out.json]

  --json out.json   Also write the full result (aggregates only) as JSON.

  Read-only recall probe of #5195: rows of public.messages carrying
  UNIFIED_STORE_PG_URL=postgres://user:password@… and how many of them carry
  the store's LIVE credential value. Counts only — never values, hashes or
  message content. Exit 0 measured, exit 2 unmeasured.`);
  process.exit(0);
}

// ── server .env (values stay in-process) ──
const envPath = join(SERVER_DIR, '.env');
let envText;
try {
  envText = await readFile(envPath, 'utf-8');
} catch (err) {
  console.error(`.env serveur illisible (${err.code ?? 'read error'}) — depuis un worktree, poser RSM_SERVER_DIR — non mesuré, exit 2.`);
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
  console.error(`Driver pg introuvable depuis le serveur — non mesuré, exit 2 (${err.code ?? 'require error'}).`);
  process.exit(2);
}

// ── credential shapes (never printed) ──
// The row side: `UNIFIED_STORE_PG_URL=postgres://<user>:<password>@` — the
// userinfo runs to the first `@` before any whitespace, quote or backslash.
// Placeholders such as `<password>` are part of the shape (the issue's 07/12
// count includes them); the live-value comparison is what separates them.
// Group 1 is the `scheme://user:password@` prefix hashed.
const ROW_FORM = /UNIFIED_STORE_PG_URL=(postgres:\/\/[^\s'"\\]+?@)/gi;
const sha256 = (s) => createHash('sha256').update(s, 'utf8').digest('hex');
// The live side: same `scheme://user:password@` prefix read from the live URL.
const livePrefixMatch = url.match(/^[a-z][a-z0-9+.-]*:\/\/[^/@\s]+@/i);
const liveHash = livePrefixMatch ? sha256(livePrefixMatch[0]) : null;
const hasUserinfo = (prefix) => /:\/\/[^/@]+:[^/@]+@/.test(prefix);

// pg reads `connectionTimeoutMillis` (camelCase): `connection_timeout_millis`
// passes silently and the connect wait stays unbounded (#5266 probe note).
const CONNECT_TIMEOUT_MS = 10_000;
// The LIKE is a full scan of public.messages (8.1 M rows on 07/12): the
// statement timeout leaves it room, the frozen-end probe uses the same value.
const STATEMENT_TIMEOUT_MS = 600_000;

const CANDIDATE_ROWS = `
  SELECT m.id, m.task_id, m.ts, m.role, c.machine_id, c.workspace, m.content
    FROM messages m
    JOIN conversations c ON c.task_id = m.task_id
   WHERE m.content LIKE '%UNIFIED_STORE_PG_URL=postgres://%'`;

const pool = new pg.Pool({ connectionString: url, max: 1, statement_timeout: STATEMENT_TIMEOUT_MS, connectionTimeoutMillis: CONNECT_TIMEOUT_MS });
let rows;
try {
  rows = (await pool.query(CANDIDATE_ROWS)).rows;
} catch (err) {
  console.error(`Le store n'a pas répondu à la sonde — non mesuré, exit 2 (${err.code ?? 'query error'}).`);
  await pool.end().catch(() => {});
  process.exit(2);
}
await pool.end().catch(() => {});

const iso = (v) => (v instanceof Date ? v.toISOString() : v);
const windowOf = (list) => {
  const ts = list.map((r) => new Date(r.ts).getTime()).filter(Number.isFinite);
  if (!ts.length) return { first_ts: null, last_ts: null };
  return { first_ts: new Date(Math.min(...ts)).toISOString(), last_ts: new Date(Math.max(...ts)).toISOString() };
};
const countBy = (list, keyOf) => {
  const out = {};
  for (const r of list) { const k = keyOf(r) ?? '(null)'; out[k] = (out[k] ?? 0) + 1; }
  return Object.fromEntries(Object.entries(out).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])));
};

// Classify each candidate row in process. Only the sha256 of the matched
// prefix is kept; the content string is dropped here.
const form = [];   // rows whose shape matched: { task_id, ts, role, machine_id, workspace, hash }
for (const r of rows) {
  if (typeof r.content !== 'string') continue;
  ROW_FORM.lastIndex = 0;
  const m = ROW_FORM.exec(r.content);
  if (!m || !hasUserinfo(m[1])) continue;
  form.push({ task_id: r.task_id, ts: r.ts, role: r.role, machine_id: r.machine_id, workspace: r.workspace, hash: sha256(m[1]) });
}
const live = liveHash ? form.filter((r) => r.hash === liveHash) : [];
const other = liveHash ? form.filter((r) => r.hash !== liveHash) : form;
const distinct = (list) => new Set(list.map((r) => r.hash)).size;

const formWin = windowOf(form);
const liveWin = liveHash ? windowOf(live) : { first_ts: null, last_ts: null };
const result = {
  probe: 'store-credential-rows (#5195)',
  measured_at: new Date().toISOString(),
  like_rows: rows.length,
  form_rows: form.length,
  form_conversations: new Set(form.map((r) => r.task_id)).size,
  form_first_ts: formWin.first_ts,
  form_last_ts: formWin.last_ts,
  form_distinct_values: distinct(form),
  live_comparable: liveHash !== null,
  live_rows: live.length,
  live_conversations: new Set(live.map((r) => r.task_id)).size,
  live_first_ts: liveWin.first_ts,
  live_last_ts: liveWin.last_ts,
  live_by_machine: liveHash ? countBy(live, (r) => r.machine_id) : null,
  live_by_role: liveHash ? countBy(live, (r) => r.role) : null,
  live_workspaces: liveHash ? Object.keys(countBy(live, (r) => r.workspace)).sort() : null,
  other_rows: other.length,
  other_conversations: new Set(other.map((r) => r.task_id)).size,
  other_distinct_values: distinct(other),
};
if (jsonOut) writeFileSync(jsonOut, JSON.stringify(result, null, 2));

console.log(`# Sonde de rappel #5195 — identifiants en clair dans public.messages — ${result.measured_at}`);
console.log('  (lecture seule ; compteurs, dates et libellés seulement — aucune valeur, aucune empreinte, aucun contenu)');
console.log('');
console.log(`Lignes LIKE '%UNIFIED_STORE_PG_URL=postgres://%' : ${result.like_rows}`);
console.log(`Lignes portant la forme scheme://utilisateur:mot_de_passe@ : ${result.form_rows} dans ${result.form_conversations} conversations`);
console.log(`  fenêtre de la forme : ${result.form_first_ts ?? '—'} → ${result.form_last_ts ?? '—'}`);
console.log(`  identifiants distincts (sha256 local, non publié) : ${result.form_distinct_values}`);
if (!liveHash) {
  console.log('');
  console.log('UNIFIED_STORE_PG_URL vivante sans userinfo lisible : comparaison à la valeur vivante NON mesurée.');
} else {
  console.log('');
  console.log(`Lignes = identifiants de la valeur vivante : ${result.live_rows} dans ${result.live_conversations} conversations`);
  console.log(`  fenêtre : ${result.live_first_ts ?? '—'} → ${result.live_last_ts ?? '—'}`);
  console.log(`  par machine : ${Object.entries(result.live_by_machine).map(([k, v]) => `${k}=${v}`).join(' ') || '—'}`);
  console.log(`  par rôle    : ${Object.entries(result.live_by_role).map(([k, v]) => `${k}=${v}`).join(' ') || '—'}`);
  console.log(`  workspaces  : ${result.live_workspaces.join(', ') || '—'}`);
  console.log(`Lignes d'autres identifiants : ${result.other_rows} dans ${result.other_conversations} conversations (${result.other_distinct_values} valeurs distinctes)`);
}
console.log('');
console.log(result.live_rows === 0 ? 'Critère box 1 : 0 ligne à URL vivante — TENU' : `Critère box 1 : ${result.live_rows} ligne(s) à URL vivante — NON tenu`);