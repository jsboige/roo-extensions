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
 * ── Second count (#6021, follow-up of #5195) ──
 * The shape above answered « 0 live rows » while 16 rows carried the live
 * value: five of them in `messages.tool_calls`, a column the shape never
 * reads, and eleven outside any URL form at all. A shape is a lower bound;
 * the count that matters is the one that looks for the WHOLE password value,
 * whatever the spelling around it, in the four text columns every seat reads:
 * `messages.content`, `messages.tool_calls`, `roosync_messages.body`,
 * `roosync_dashboard_messages.content`. The value travels as a BOUND PARAMETER
 * (`position($1::text in …)`), never inside the SQL text, and is never
 * printed, hashed or returned. Before binding it, the probe proves two things:
 * the server cannot write a bind parameter to its log, and the value does not
 * cross a network in clear (loopback, or a TLS session). SCRAM never sends the
 * password; a bound parameter does. A column that cannot be read, or that
 * times out, is « unmeasured » — never 0.
 *
 * Usage (from a roo-extensions checkout):
 *   node scripts/pg/probe-store-credential-rows.mjs [--json out.json]
 * RSM_SERVER_DIR overrides the server dir (the .env lives in the main checkout).
 *
 * Exit 0 when the store answered, the live value could be compared, AND the
 * four whole-value counts could be read.
 * Exit 2 when the probe cannot measure (no URL, no driver, query refused, a
 * live URL without readable `user:password@`, a value too short to be a
 * credential, a server that could log the bound parameter, a remote link
 * without TLS, log settings it cannot read, or any of the four columns
 * unreadable) — "unmeasured", never "0 rows", never TENU. Importing the module
 * runs nothing: the pure exports are what
 * tests/pg/probe-store-credential-rows.test.mjs pins.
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

// ── the whole live value, in the four text columns (#6021) ──
// A shape is a lower bound: the 07/12 shape read 0 live rows on 30/12 while 16
// rows carried the value, five of them in tool_calls alone. These are the four
// text columns every seat reads; `column` is the SQL expression searched, `ts`
// the date column of its table.
export const VALUE_COLUMNS = Object.freeze([
  Object.freeze({ key: 'messages.content', table: 'messages', column: 'content', ts: 'ts' }),
  Object.freeze({ key: 'messages.tool_calls', table: 'messages', column: 'tool_calls::text', ts: 'ts' }),
  Object.freeze({ key: 'roosync_messages.body', table: 'roosync_messages', column: 'body', ts: 'created_at' }),
  Object.freeze({ key: 'roosync_dashboard_messages.content', table: 'roosync_dashboard_messages', column: 'content', ts: 'created_at' }),
]);

// Under this length the value would match ordinary text and the count would
// mean nothing: unmeasured, not a number.
export const MIN_VALUE_LENGTH = 12;

// `encodeURIComponent` leaves !'()* alone; a URL may encode them. This is the
// strict RFC 3986 spelling of the same value.
const encodeStrictly = (s) => encodeURIComponent(s).replace(/[!'()*]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);

/**
 * The whole password value of the live URL, in every spelling a row may carry
 * it: decoded first, then the spelling written in the URL, the strict
 * URL-encoded form and the JSON-escaped form when they differ. null when there is no readable password,
 * or when it is too short to be a credential — unmeasured, not 0.
 */
export function liveValueSpellings(url) {
  const m = typeof url === 'string' ? url.match(LIVE_PREFIX) : null;
  if (!m) return null;
  const userinfo = m[0].replace(SCHEME, '').replace(/@$/, '');
  const sep = userinfo.indexOf(':');
  if (sep < 0) return null;
  const written = userinfo.slice(sep + 1);
  if (!written) return null;
  let decoded = written;
  try { decoded = decodeURIComponent(written); } catch { decoded = written; }
  if (decoded.length < MIN_VALUE_LENGTH) return null;
  const spellings = [decoded];
  for (const s of [written, encodeStrictly(decoded), JSON.stringify(decoded).slice(1, -1)]) if (!spellings.includes(s)) spellings.push(s);
  return spellings;
}

const LOG_SETTINGS = [
  'log_statement', 'log_min_duration_statement', 'log_min_error_statement', 'log_parameter_max_length', 'log_parameter_max_length_on_error',
  'log_min_duration_sample', 'log_transaction_sample_rate', 'auto_explain.log_min_duration', 'auto_explain.log_parameter_max_length',
];
const LOG_SETTINGS_SQL = `SELECT name, setting FROM pg_settings WHERE name IN (${LOG_SETTINGS.map((n) => `'${n}'`).join(', ')})`;

/** Read the server's logging GUCs; null for the ones the server does not have. */
export async function readLogSettings(pool) {
  const res = await pool.query(LOG_SETTINGS_SQL);
  return Object.fromEntries(res.rows.map((r) => [r.name, r.setting]));
}

const SEVERITIES = ['debug5', 'debug4', 'debug3', 'debug2', 'debug1', 'info', 'notice', 'warning', 'error', 'log', 'fatal', 'panic'];
const numberOf = (v) => {
  if (v === undefined || v === null || String(v).trim() === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/**
 * Can the server write a BIND PARAMETER to its log? Three doors: the normal
 * statement logs (`log_statement`, `log_min_duration_statement` and the two
 * sampled forms, trimmed by `log_parameter_max_length`), the error logs
 * (`log_min_error_statement`, trimmed by `log_parameter_max_length_on_error`,
 * both parameter settings since PG 13) and `auto_explain` when it is loaded.
 * The probe refuses to bind the value unless ALL are closed. A base setting it
 * cannot read is unknown, and unknown is not safe; a sampling or `auto_explain`
 * setting the server does not list does not exist on it.
 */
export function logSafety(settings) {
  const reasons = [];
  const statement = String(settings?.log_statement ?? '').trim().toLowerCase();
  const duration = numberOf(settings?.log_min_duration_statement);
  const maxLen = numberOf(settings?.log_parameter_max_length);
  const errorSeverity = String(settings?.log_min_error_statement ?? '').trim().toLowerCase();
  if (!['none', 'ddl', 'mod', 'all'].includes(statement)) reasons.push('log_statement illisible sur ce serveur');
  if (duration === null) reasons.push('log_min_duration_statement illisible sur ce serveur');
  if (maxLen === null) reasons.push('log_parameter_max_length illisible sur ce serveur');
  // `ddl` and `mod` do not log a SELECT: only `all` does, and so does any duration floor.
  if ((statement === 'all' || (duration !== null && duration >= 0)) && maxLen !== 0) {
    reasons.push('log_statement / log_min_duration_statement peut journaliser une instruction et log_parameter_max_length ≠ 0');
  }
  const sample = numberOf(settings?.log_min_duration_sample);
  const txRate = numberOf(settings?.log_transaction_sample_rate);
  if (((sample !== null && sample >= 0) || (txRate !== null && txRate > 0)) && maxLen !== 0) {
    reasons.push('log_min_duration_sample / log_transaction_sample_rate peut journaliser une instruction et log_parameter_max_length ≠ 0');
  }
  const explain = numberOf(settings?.['auto_explain.log_min_duration']);
  if (explain !== null && explain >= 0 && numberOf(settings?.['auto_explain.log_parameter_max_length']) !== 0) {
    reasons.push('auto_explain peut journaliser une instruction avec ses paramètres');
  }
  if (!SEVERITIES.includes(errorSeverity)) reasons.push('log_min_error_statement illisible sur ce serveur');
  const errorsLogged = SEVERITIES.indexOf(errorSeverity) <= SEVERITIES.indexOf('error');
  if (errorsLogged) {
    const onErrorRaw = settings?.log_parameter_max_length_on_error;
    const onError = onErrorRaw === undefined ? maxLen : numberOf(onErrorRaw);
    if (onError !== 0) {
      reasons.push(onErrorRaw === undefined
        ? 'log_min_error_statement journalise les instructions en erreur et ce serveur n’a pas log_parameter_max_length_on_error'
        : 'log_min_error_statement journalise les instructions en erreur et log_parameter_max_length_on_error ≠ 0');
    }
  }
  return { safe: reasons.length === 0, reasons };
}

/** Loopback host in the URL: the value never leaves the machine. */
export function isLoopbackUrl(url) {
  try {
    const u = new URL(url);
    // pg honours `?host=` over the authority: such a URL is not judged local.
    return !u.searchParams.has('host') && ['localhost', '127.0.0.1', '[::1]', '::1'].includes(u.hostname.toLowerCase());
  } catch {
    return false;
  }
}

/**
 * Does the bound value stay off a clear network link? True on loopback, else
 * only when the SERVER says this very session is TLS. Anything else — a
 * refusal, an empty answer — is unknown, and unknown is not safe.
 */
export async function linkIsPrivate(pool, url) {
  if (isLoopbackUrl(url)) return true;
  try {
    const res = await pool.query('SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()');
    return res.rows[0]?.ssl === true;
  } catch {
    return false;
  }
}

/** The count of one column: rows carrying the value, first and last date. */
export function valueCountSql(col, spellings) {
  const where = spellings.map((_, i) => `position($${i + 1}::text in coalesce(${col.column}, '')) > 0`).join('\n       OR ');
  return `SELECT count(*)::int AS n,
       to_char(min(${col.ts}) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS first_ts,
       to_char(max(${col.ts}) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS last_ts
  FROM ${col.table}
 WHERE ${where}`;
}

/**
 * Readability of one column, WITHOUT the value: the errors a column can raise
 * (table absent, column absent, SELECT refused) are met here, where no
 * parameter is bound. The value is only bound to a statement that just ran.
 */
export function readabilitySql(col) {
  return `SELECT length(coalesce(${col.column}, '')) AS n FROM ${col.table} LIMIT 1`;
}

const reasonOf = (err) => {
  const code = err?.code ?? 'erreur';
  return code === '57014' ? 'délai dépassé (statement_timeout)' : code === '42P01' ? 'table absente' : code === '42703' ? 'colonne absente' : code === '42501' ? 'droit de lecture refusé' : `code ${code}`;
};

/**
 * The four counts. A column that cannot be read, or that times out, is
 * unmeasured — never 0 — and the phase is unmeasured as a whole when the
 * value is missing, too short, could be logged by the server, or would cross a
 * network in clear.
 */
export async function measureWholeValue(pool, url) {
  const out = { spellings: 0, settings: null, safe: false, reasons: [], columns: [], measured: false };
  try {
    out.settings = await readLogSettings(pool);
  } catch (err) {
    out.reasons = [`journal serveur illisible (${reasonOf(err)})`];
    return out;
  }
  const spellings = liveValueSpellings(url);
  if (!spellings) {
    out.reasons = ['valeur vivante absente ou trop courte (moins de 12 caractères)'];
    return out;
  }
  const safety = logSafety(out.settings);
  out.safe = safety.safe;
  out.reasons = safety.reasons;
  if (!safety.safe) return out;
  if (!(await linkIsPrivate(pool, url))) {
    out.safe = false;
    out.reasons = ['liaison distante sans TLS : la valeur liée passerait en clair sur le réseau'];
    return out;
  }
  out.spellings = spellings.length;
  for (const col of VALUE_COLUMNS) {
    try {
      await pool.query(readabilitySql(col));
    } catch (err) {
      out.columns.push({ column: col.key, measured: false, reason: `colonne illisible : ${reasonOf(err)}` });
      continue;
    }
    try {
      const row = (await pool.query(valueCountSql(col, spellings), spellings)).rows[0];
      const rows = Number(row?.n ?? NaN);
      if (!Number.isInteger(rows)) throw new Error('no count in the answer');
      out.columns.push({ column: col.key, measured: true, rows, first_ts: row.first_ts ?? null, last_ts: row.last_ts ?? null });
    } catch (err) {
      out.columns.push({ column: col.key, measured: false, reason: `lecture impossible : ${reasonOf(err)}` });
    }
  }
  out.measured = out.columns.every((c) => c.measured);
  if (!out.measured) out.reasons = out.columns.filter((c) => !c.measured).map((c) => `${c.column} — ${c.reason}`);
  return out;
}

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
  the store's LIVE credential value. Second count (#6021): rows carrying the
  WHOLE live value, in messages.content, messages.tool_calls,
  roosync_messages.body and roosync_dashboard_messages.content. Counts only —
  never values, hashes or message content. Exit 0 measured, exit 2 unmeasured.`;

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
  // Phase 2 runs on the same connection: one session, one log configuration.
  const wholeValue = await measureWholeValue(pool, url);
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
    whole_value: {
      measured: wholeValue.measured,
      spellings: wholeValue.spellings,
      reasons: wholeValue.reasons,
      columns: wholeValue.columns,
      log_settings: wholeValue.settings,
    },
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

  // ── phase 2: the whole value, four columns (#6021) ──
  console.log('');
  console.log('# Comptage de la valeur ENTIÈRE (#6021) — les quatre colonnes de texte');
  console.log('  (lecture seule ; la valeur part en paramètre lié, jamais dans le texte SQL ; compteurs, dates et libellés seulement)');
  const shown = wholeValue.columns.length ? wholeValue.columns : VALUE_COLUMNS.map((col) => ({ column: col.key, measured: false, reason: wholeValue.reasons.join(' ; ') || 'non mesuré' }));
  for (const col of shown) {
    console.log(col.measured
      ? `  ${col.column.padEnd(38)} : ${col.rows} ligne(s)   ${col.first_ts ?? '—'} → ${col.last_ts ?? '—'}`
      : `  ${col.column.padEnd(38)} : NON mesuré — ${col.reason}`);
  }
  const wholeVerdict = wholeValue.measured
    ? `Critère #6021 : les quatre colonnes ont été lues — ${shown.reduce((s, c) => s + (c.measured ? c.rows : 0), 0)} ligne(s) au total.`
    : `Critère #6021 : NON mesuré — ${wholeValue.reasons.join(' ; ')} ; exit 2.`;
  console.log(wholeVerdict);
  return verdict.exitCode === 2 || !wholeValue.measured ? 2 : 0;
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