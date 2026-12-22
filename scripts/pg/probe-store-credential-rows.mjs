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
 * Scope — ONE shape: `UNIFIED_STORE_PG_URL=postgres://user:password@…`, any
 * case. A live credential written as `postgresql://…`, as a JSON value
 * (`"UNIFIED_STORE_PG_URL": "postgres://…"`) or without the variable name is
 * not seen here: the verdict line speaks for that shape only, never for the
 * whole of box 1.
 *
 * SELECT only. Prints counts, dates and machine/workspace labels — NEVER the
 * connection string, a credential value, a hash of one, or message content.
 * The live value stays in process: the comparison is a local sha256 of its
 * `user:password@`, never printed either. The scheme spelling is not part of
 * the credential: a live URL written `postgresql://` compares equal to
 * `postgres://` rows (hashing the whole prefix would read 0 live rows — TENU —
 * on a spelling difference).
 *
 * Usage (from a roo-extensions checkout):
 *   node scripts/pg/probe-store-credential-rows.mjs [--json out.json]
 * RSM_SERVER_DIR overrides the server dir (the .env lives in the main checkout).
 *
 * Exit 0 when the store answered AND the live value could be compared.
 * Exit 2 when the probe cannot measure (no URL, no driver, query refused, or
 * a live URL without readable `user:password@`) — "unmeasured", never
 * "0 rows", never TENU. Importing the module runs nothing: the pure exports
 * are what tests/pg/probe-store-credential-rows.test.mjs pins.
 */
import { readFile } from 'node:fs/promises';
import { realpathSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const SERVER_DIR = process.env.RSM_SERVER_DIR
  ?? resolve(HERE, '../../mcps/internal/servers/roo-state-manager');

// ── credential shapes (never printed) ──
// Row side: `UNIFIED_STORE_PG_URL=postgres://<user>:<password>@` — the userinfo
// runs to the first `@` before any whitespace, quote or backslash. Placeholders
// such as `<password>` are part of the shape (the issue's 07/12 count includes
// them); the live-value comparison is what separates them. Group 1 is the
// `scheme://user:password@` prefix. The SQL pre-filter uses the same shape
// case-insensitively (ILIKE), so both sides agree on case.
export const ROW_FORM = /UNIFIED_STORE_PG_URL=(postgres:\/\/[^\s'"\\]+?@)/gi;
// Live side: same `scheme://user:password@` prefix read from the live URL.
const LIVE_PREFIX = /^[a-z][a-z0-9+.-]*:\/\/[^/@\s]+@/i;
const SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i;
const sha256 = (s) => createHash('sha256').update(s, 'utf8').digest('hex');
const hasUserinfo = (prefix) => /:\/\/[^/@]+:[^/@]+@/.test(prefix);
// What gets hashed: `user:password@`, scheme removed. The scheme spelling is
// not part of the credential, and the two sides can differ on it: a live URL
// written `postgresql://` would equal no row at all and read 0 live rows —
// TENU — on a spelling difference.
const credentialHash = (prefix) => sha256(prefix.replace(SCHEME, ''));

/** sha256 of the live URL's `user:password@` (scheme ignored); null when it has none. */
export function liveHashOf(url) {
  const m = typeof url === 'string' ? url.match(LIVE_PREFIX) : null;
  return m && hasUserinfo(m[0]) ? credentialHash(m[0]) : null;
}

/**
 * Pure classification of candidate rows. The content string is dropped here;
 * only the sha256 of each matched `user:password@` is kept.
 *
 * Every occurrence of the shape in a row is read (`matchAll`), not only the
 * first one: a row whose first URL is a placeholder and whose second is the
 * live value is a `live` row (rx#5595 review, point 2). `live` = rows with at
 * least one live value, `other` = rows with userinfo but none live. Distinct
 * values are counted over all matches. Without a live hash nothing is
 * comparable: `comparable` is false and `live`, `other`, `otherDistinctValues`
 * are null — unmeasured is not zero, and a caller that ignores `comparable`
 * fails loudly instead of reading an empty list as "0 live rows".
 */
export function classifyRows(rows, liveHash) {
  const form = [];
  for (const r of rows) {
    if (typeof r.content !== 'string') continue;
    const hashes = Array.from(r.content.matchAll(ROW_FORM), (m) => m[1]).filter(hasUserinfo).map(credentialHash);
    if (!hashes.length) continue;
    form.push({ task_id: r.task_id, ts: r.ts, role: r.role, machine_id: r.machine_id, workspace: r.workspace, hashes });
  }
  const distinctValues = (list) => new Set(list.flatMap((r) => r.hashes)).size;
  const comparable = liveHash !== null && liveHash !== undefined;
  if (!comparable) {
    return { comparable, form, live: null, other: null, formDistinctValues: distinctValues(form), otherDistinctValues: null };
  }
  const live = [];
  const other = [];
  for (const r of form) (r.hashes.includes(liveHash) ? live : other).push(r);
  return {
    comparable,
    form,
    live,
    other,
    formDistinctValues: distinctValues(form),
    otherDistinctValues: distinctValues(other),
  };
}

const SHAPE_LABEL = 'UNIFIED_STORE_PG_URL=postgres://';

/**
 * Final line and exit code of the probe. Unmeasured never reads as TENU:
 * without a comparable live value the box is NON mesuré and the exit is 2
 * (rx#5595 review, point 1). TENU / NON tenu names the one shape the probe
 * reads (point 3) — never box 1 as a whole.
 */
export function boxVerdict(comparable, liveRows) {
  if (!comparable) {
    return {
      exitCode: 2,
      text: "Critère box 1 : NON mesuré — la valeur vivante n'a pas d'identifiants lisibles (comparaison impossible) ; exit 2.",
    };
  }
  const scope = `pour la seule forme ${SHAPE_LABEL}utilisateur:mot_de_passe@…`;
  return liveRows === 0
    ? { exitCode: 0, text: `Critère box 1, ${scope} : 0 ligne à URL vivante — TENU pour cette forme uniquement.` }
    : { exitCode: 0, text: `Critère box 1, ${scope} : ${liveRows} ligne(s) à URL vivante — NON tenu.` };
}

export const OUT_OF_SCOPE_NOTE =
  'Hors de portée de cette sonde : postgresql://…, valeur JSON ("UNIFIED_STORE_PG_URL": "…"), URL sans nom de variable — la ligne ci-dessus ne dit rien de ces formes.';

// pg reads `connectionTimeoutMillis` (camelCase): `connection_timeout_millis`
// passes silently and the connect wait stays unbounded (#5266 probe note).
const CONNECT_TIMEOUT_MS = 10_000;
// The ILIKE is a full scan of public.messages (8.1 M rows on 07/12): the
// statement timeout leaves it room, the frozen-end probe uses the same value.
const STATEMENT_TIMEOUT_MS = 600_000;

const CANDIDATE_ROWS = `
  SELECT m.id, m.task_id, m.ts, m.role, c.machine_id, c.workspace, m.content
    FROM messages m
    JOIN conversations c ON c.task_id = m.task_id
   WHERE m.content ILIKE '%UNIFIED_STORE_PG_URL=postgres://%'`;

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

const USAGE = `Usage: node scripts/pg/probe-store-credential-rows.mjs [--json out.json]

  --json out.json   Also write the full result (aggregates only) as JSON.

  Read-only recall probe of #5195: rows of public.messages carrying
  UNIFIED_STORE_PG_URL=postgres://user:password@… and how many of them carry
  the store's LIVE credential value. Counts only — never values, hashes or
  message content. Exit 0 measured, exit 2 unmeasured.`;

async function main(argv) {
  const opt = (flag) => {
    const i = argv.indexOf(flag);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log(USAGE);
    return 0;
  }
  const jsonOut = opt('--json');

  // ── server .env (values stay in-process) ──
  const envPath = join(SERVER_DIR, '.env');
  let envText;
  try {
    envText = await readFile(envPath, 'utf-8');
  } catch (err) {
    console.error(`.env serveur illisible (${err.code ?? 'read error'}) — depuis un worktree, poser RSM_SERVER_DIR — non mesuré, exit 2.`);
    return 2;
  }
  for (const line of envText.split(/\r?\n/)) {
    const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
    if (m && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
  const url = process.env.UNIFIED_STORE_PG_URL;
  if (!url) {
    console.error('UNIFIED_STORE_PG_URL absent du .env serveur — non mesuré, exit 2.');
    return 2;
  }
  const require = createRequire(join(SERVER_DIR, 'package.json'));
  let pg;
  try {
    pg = require('pg');
  } catch (err) {
    console.error(`Driver pg introuvable depuis le serveur — non mesuré, exit 2 (${err.code ?? 'require error'}).`);
    return 2;
  }
  const liveHash = liveHashOf(url);

  const pool = new pg.Pool({ connectionString: url, max: 1, statement_timeout: STATEMENT_TIMEOUT_MS, connectionTimeoutMillis: CONNECT_TIMEOUT_MS });
  let rows;
  try {
    rows = (await pool.query(CANDIDATE_ROWS)).rows;
  } catch (err) {
    console.error(`Le store n'a pas répondu à la sonde — non mesuré, exit 2 (${err.code ?? 'query error'}).`);
    await pool.end().catch(() => {});
    return 2;
  }
  await pool.end().catch(() => {});

  const c = classifyRows(rows, liveHash);
  const formWin = windowOf(c.form);
  const liveWin = c.comparable ? windowOf(c.live) : { first_ts: null, last_ts: null };
  const verdict = boxVerdict(c.comparable, c.comparable ? c.live.length : null);
  const result = {
    probe: 'store-credential-rows (#5195)',
    shape: SHAPE_LABEL + 'utilisateur:mot_de_passe@…',
    measured_at: new Date().toISOString(),
    ilike_rows: rows.length,
    form_rows: c.form.length,
    form_conversations: new Set(c.form.map((r) => r.task_id)).size,
    form_first_ts: formWin.first_ts,
    form_last_ts: formWin.last_ts,
    form_distinct_values: c.formDistinctValues,
    live_comparable: c.comparable,
    live_rows: c.comparable ? c.live.length : null,
    live_conversations: c.comparable ? new Set(c.live.map((r) => r.task_id)).size : null,
    live_first_ts: liveWin.first_ts,
    live_last_ts: liveWin.last_ts,
    live_by_machine: c.comparable ? countBy(c.live, (r) => r.machine_id) : null,
    live_by_role: c.comparable ? countBy(c.live, (r) => r.role) : null,
    live_workspaces: c.comparable ? Object.keys(countBy(c.live, (r) => r.workspace)).sort() : null,
    other_rows: c.comparable ? c.other.length : null,
    other_conversations: c.comparable ? new Set(c.other.map((r) => r.task_id)).size : null,
    other_distinct_values: c.comparable ? c.otherDistinctValues : null,
    verdict: { text: verdict.text, exit_code: verdict.exitCode },
  };
  if (jsonOut) writeFileSync(jsonOut, JSON.stringify(result, null, 2));

  console.log(`# Sonde de rappel #5195 — identifiants en clair dans public.messages — ${result.measured_at}`);
  console.log('  (lecture seule ; compteurs, dates et libellés seulement — aucune valeur, aucune empreinte, aucun contenu)');
  console.log(`  forme mesurée : ${result.shape} (seule forme lue)`);
  console.log('');
  console.log(`Lignes ILIKE '%UNIFIED_STORE_PG_URL=postgres://%' : ${result.ilike_rows}`);
  console.log(`Lignes portant la forme scheme://utilisateur:mot_de_passe@ : ${result.form_rows} dans ${result.form_conversations} conversations`);
  console.log(`  fenêtre de la forme : ${result.form_first_ts ?? '—'} → ${result.form_last_ts ?? '—'}`);
  console.log(`  identifiants distincts toutes occurrences (sha256 local, non publié) : ${result.form_distinct_values}`);
  console.log('');
  if (!c.comparable) {
    console.log('Valeur vivante sans identifiants utilisateur:mot_de_passe@ lisibles : comparaison NON mesurée — aucun verdict rendu.');
  } else {
    console.log(`Lignes = identifiants de la valeur vivante (au moins une occurrence) : ${result.live_rows} dans ${result.live_conversations} conversations`);
    console.log(`  fenêtre : ${result.live_first_ts ?? '—'} → ${result.live_last_ts ?? '—'}`);
    console.log(`  par machine : ${Object.entries(result.live_by_machine).map(([k, v]) => `${k}=${v}`).join(' ') || '—'}`);
    console.log(`  par rôle    : ${Object.entries(result.live_by_role).map(([k, v]) => `${k}=${v}`).join(' ') || '—'}`);
    console.log(`  workspaces  : ${result.live_workspaces.join(', ') || '—'}`);
    console.log(`Lignes d'autres identifiants (aucune occurrence vivante) : ${result.other_rows} dans ${result.other_conversations} conversations (${result.other_distinct_values} valeurs distinctes)`);
  }
  console.log('');
  console.log(OUT_OF_SCOPE_NOTE);
  console.log(verdict.text);
  return verdict.exitCode;
}

const isEntryPoint = (() => {
  if (!process.argv[1]) return false;
  try {
    const same = (a, b) => (process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b);
    return same(realpathSync(resolve(process.argv[1])), realpathSync(fileURLToPath(import.meta.url)));
  } catch {
    return false;
  }
})();

if (isEntryPoint) {
  main(process.argv.slice(2))
    .then((code) => process.exit(code))
    .catch((err) => {
      console.error(`Sonde interrompue — non mesuré, exit 2 (${err.code ?? 'error'}).`);
      process.exit(2);
    });
}