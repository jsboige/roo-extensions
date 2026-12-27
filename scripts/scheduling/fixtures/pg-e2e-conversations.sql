-- Synthetic fixture for the opt-in PG e2e suites (roo-extensions#5274).
--
-- WHY: pg-list-conversations-date.e2e.test.ts is NOT a schema-only test. It
-- asserts that a May-2026 window returns rows and that an unfiltered call is
-- capped at exactly DEFAULT_PG_LIST_LIMIT (5 000). Against an empty database
-- it fails 0/2 by construction (measured 2026-12-14 on po-2028: "expected 0
-- to be greater than 0", "expected +0 to be 5000"). The two other suites
-- (locks, pinned blocks) create and delete their own e2e-* rows.
--
-- The bug being pinned (#2428): listConversations took the 5 000 newest rows
-- and let the caller filter the window in JS, so any older window rendered 0
-- while the store held the rows. This fixture makes that bite again if the
-- regression returns: the May-2026 rows are OLDER than the 5 000 newest
-- (August 2026), so a "newest 5 000 then filter" implementation returns 0
-- for the window and the suite goes red.
--
-- Deterministic, idempotent within a throwaway database, prefixed pg-e2e-*:
-- it never collides with the e2e-* keys of the other suites, and the whole
-- container is destroyed after the run (no cleanup needed here).
-- Timestamps are fixed instants, not relative to now: the window assertions
-- use the same hard-coded bounds as the test file. The two newest rows use
-- roo and zoo so the harness allow-list and unfiltered 200-row tests both
-- exercise a mixed population without changing the total or date window.

INSERT INTO conversations (task_id, machine_id, harness, workspace, title, first_ts, last_ts, msg_count)
SELECT 'pg-e2e-new-' || g, 'e2e-pg',
       CASE WHEN g = 5199 THEN 'roo' WHEN g = 5200 THEN 'zoo' ELSE 'claude' END,
       'e2e', 'pg-e2e fixture new ' || g,
       timestamptz '2026-08-01 00:00:00+00' + make_interval(mins => g::int),
       timestamptz '2026-08-01 00:00:00+00' + make_interval(mins => g::int), 0
FROM generate_series(1, 5200) g;

INSERT INTO conversations (task_id, machine_id, harness, workspace, title, first_ts, last_ts, msg_count)
SELECT 'pg-e2e-old-' || g, 'e2e-pg', 'claude', 'e2e', 'pg-e2e fixture old ' || g,
       timestamptz '2026-05-01 00:00:00+00' + make_interval(hours => g::int * 2),
       timestamptz '2026-05-01 00:00:00+00' + make_interval(hours => g::int * 2), 0
FROM generate_series(1, 300) g;
