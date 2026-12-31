#!/usr/bin/env python3
"""Vibe landing organ: every dispatched Mistral Vibe grain ends as a CoursIA PR or a recorded verdict.

roo-extensions #5541. The feeder (vibe-feeder.ps1) dispatches a grain, Vibe edits the grain
worktree and the ACP driver leaves a checkpoint commit. Nothing turned that checkpoint into a PR:
the relay was an unversioned script run by hand, so the feeder kept dispatching (one grain an
hour) while no relay PR opened in CoursIA between 2026-12-07 and 2026-12-19.

This organ keeps one ledger entry per dispatched grain and drives it to a terminal state.

  RUNNING     the worker holds its per-grain lock, or the dispatch is younger than the run window
  NOOP        the run ended without touching the targets (terminal)
  CHECKPOINT  HEAD moved past the payload base: to land
  DIRTY       uncommitted edits on the base: to land, except in a campaign read a second time
  BATCHED     committed on a local sub-series branch, the batch PR is not open yet
  HELD        a recorded reason the grain does not land now (gate, content, campaign, collision,
              batch-wait, error, manual)
  PR_OPEN     a PR carries this head; MERGED / CLOSED once GitHub says so (terminal)
  ABANDONED   recorded verdict: nothing landable, or superseded by a later generation that merged (terminal)
  DIVERGED    the worktree no longer descends from the payload base (reused by a later generation)
  GONE        payload missing (terminal); worktree missing with nothing measurable on the branch
              (re-read each pass: it may come back); or worktree missing with the branch shown
              delivered on origin/main, by ancestry or by identical content on every file the branch
              changed (terminal)
  STRANDED    worktree missing while the grain branch holds commits that neither the recorded PR
              nor origin/main is shown to carry: listed by `status` and by every `land` pass
              (#5558), never silently settled; the note says what was measured

TO REPAIR = paid work the relay refused on its content: a HELD gate or `content` verdict, or a file
dropped from a grain that landed without it. No retry fixes it, so `status` and every `land` pass name
it until a repaired head, a verdict or `verdict --state reopen` settles it. ABANDONED/nothing is kept
for a relay that lost nothing (2026-12-22: nine finished grains had been abandoned because main had
renamed their directory).

ORPHAN = a CHECKPOINT or DIRTY grain older than ORPHAN_H with no PR and no verdict on its head, a
BATCHED grain whose batch did not open within ORPHAN_H, or a HELD error whose retries are spent.
The guarantee is "no orphan": `gate --wip` stops the feeder from dispatching while orphans pile up,
`land` relays them, `status` exits 2 while one exists.

Delivery form. A campaign of SERIES_ISSUES (#13410, contract of 2026-11-30: one PR = one
sub-series, single-notebook PRs are not approved) lands by batches: each grain is committed on a
local sub-series branch (`vibe_relay.py <grain> --series <label> --go --allow-small`), then the
batch opens ONE PR (`vibe_relay.py @open --series <label> --go`). A batch touching a single
notebook waits up to BATCH_WAIT_H for a sibling of its sub-series. Any other campaign lands one PR
per grain, except a grain under SMALL_DIFF lines (CoursIA §A bis: such a PR does not open alone):
its family (issue, sub-series) lands as a batch, and a batch still under SMALL_DIFF lines waits for
a sibling instead of opening. A campaign opens at most DAILY_PRS PRs a day, and each of its grains
is read a second time first (vibe_review.py): nobody to read it, the grain waits untouched. The
coordinator's current limits (open sub-series, PRs a day, 0 = none for now) are read from
`series-gate.json` beside the ledger (series_gate); a closed sub-series waits, unrelayed. What is read
is a commit, so a grain with uncommitted edits is HELD, TO REPAIR, until they are committed. Grains that
wait for the cap or for their reading still count as orphans: the feeder dispatches nothing new while
paid work is waiting, on purpose. A grain of a closed sub-series does not count in `gate --wip`: nothing
here can land it, and `status` still names it.

When the feeder re-dispatched a notebook whose earlier grain never landed, the newest generation
wins: an older grain wholly covered is HELD (covered) until the later one is merged, then ABANDONED
(superseded); its later one closed without merge, it is landable again. A partial overlap relays the
rest with the shared files excluded. Files are compared at their current path on origin/main
(vibe_rebase.Moves), and a later generation that already landed counts too.

Commands (each reconciles the ledger first):
  status [--json] [--prs]             exit 0, or 2 when orphans exist
  gate --wip [--wip-limit N]          exit 0, or 4 when orphans >= N (default WIP_LIMIT)
  gate <grain> [--queue Q]            before dispatch: exit 0 allow, 3 campaign refused,
                                      5 grain refused, 1 instrument failure (fail closed)
  verdict <grain> --state held|abandoned|pr|reopen [--reason R] [--pr N|URL] [--numbers-checked]
                                      reopen drops the recorded verdict: the grain is landable again;
                                      --numbers-checked: every number the fabrication gate named was
                                      checked by hand on this head (the reason says how)
  land [--max N] [--budget-min M] [--dry-run]

The ledger (outputs/vibe/landing-ledger.json, gitignored) is owned by this organ; the feeder
cooldown file, the queue and the payload files are only read.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vibe_rebase  # noqa: E402  (sibling module: the tests load this file by path)
import vibe_review  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(REPO_ROOT, 'outputs', 'vibe')
UTC = dt.timezone.utc

DEFAULTS = {
    'ledger': os.path.join(OUT, 'landing-ledger.json'),
    'cooldown': os.path.join(OUT, 'feeder-cooldown.json'),
    'queue': os.path.join(OUT, 'feeder-queue.json'),
    'payload_dir': tempfile.gettempdir(),
    'lock_dir': os.path.join(REPO_ROOT, 'outputs', 'scheduling', 'logs'),
    'relay_state': os.environ.get('VIBE_RELAY_STATE') or os.path.join(OUT, 'relay'),
    'runtime': 'D:/dev/CoursIA-vibe-runtime',
    'guard': 'D:/dev/CoursIA-vibe/_guard',
    'relay_script': os.path.join(HERE, 'vibe_relay.py'),
    'review_script': os.path.join(HERE, 'vibe_review.py'),
    'lane': 'myia-po-2025:CoursIA',
    'repo': 'jsboige/CoursIA',
    'gh_login': 'jsboige',
    'epoch': '2026-12-07T00:00:00Z',
    'claim_retry_s': 60.0,   # pause before the one retry of an unmeasured claim check
}
PAYLOAD_PREFIX = 'vibe-feeder-payload-'
RUN_GRACE_H = 2.0        # driver timeout 6000 s plus start-up: a run older than this is over
ORPHAN_H = 2.0           # coordinator policy (ai-01:CoursIA 19/12): no grain more than 2 h without a PR
# A campaign opens DAILY_PRS PRs a day: once reached, every finished grain waits, so a small limit stops
# dispatch for good while the relay is healthy. 80 is about three days of dispatch at one grain an hour;
# the gate still closes when nothing lands for that long.
WIP_LIMIT = 80
QUAL_TTL_MIN = 30        # check_lane_claim costs 10-120 s: one qualification per issue per window
GUARD_REFRESH_MIN = 10
CHECK_TIMEOUT_S = 300
RELAY_TIMEOUT_S = 2400
REVIEW_TIMEOUT_S = 7200  # a batch of eight grains, some 15 notebooks at 1-5 min each, two at a time
LEDGER_WAIT_S = 1800     # a live holder re-reads some 300 trees: over 5 min on a loaded seat stopped a landing pass
RELEASE_TRIES = 50          # 0.1 s apart: the release of a lock a waiter is reading
ERROR_RETRY_H = 2.0
ERROR_MAX_ATTEMPTS = 3
COLLISION_RETRY_H = 6.0  # also the retry delay of a batch whose @open failed a gate
TREE_WORKERS = 8         # read-only git reads on distinct worktrees (sequential: 99 s on 286 grains)
SERIES_ISSUES = {'13410'}
SERIES_GATE_FILE = 'series-gate.json'   # beside the ledger: the coordinator's current limits on campaign PRs
MAX_BATCH = 8            # grains per sub-series PR (1-2 notebooks each): half the CI runs of batches of 4
# PRs of a series campaign per UTC day: CoursIA's CI queue is the bottleneck, not the review
# (ai01-c0396-vibe-rust-13410, 2026-12-22: six until Friday 25/12 evening, then ten)
DAILY_PRS = (('2026-12-25T23:00:00Z', 6), (None, 10))
MIN_BATCH_FILES = 2      # #13410: a single-notebook PR is not approved
BATCH_WAIT_H = 24.0      # a lone notebook waits this long for a sibling, then lands alone
SMALL_DIFF = 20          # CoursIA §A bis (user decision 03/11, Q162 b), the relay's SMALL-DIFF GATE
TERMINAL = {'NOOP', 'MERGED', 'CLOSED', 'ABANDONED', 'GONE', 'DIVERGED'}
LANDABLE = {'CHECKPOINT', 'DIRTY'}
SETTLED = {'MERGED', 'CLOSED', 'GONE', 'DIVERGED', 'ABANDONED'}
WORKTREE_MISSING = 'worktree missing'   # the GONE that is re-read: a moved or pruned path may return
TARGET_REF = 'refs/remotes/origin/main'  # the runtime clone's view of the landing target (#5558)


# ---------------------------------------------------------------- time and parsing helpers

def parse_ts(value):
    """ISO-8601 (Z, offset or none = UTC, any fraction length) -> aware UTC datetime, or None."""
    if not value:
        return None
    m = re.match(r'^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$', str(value).strip())
    if not m:
        return None
    base = dt.datetime.strptime(f'{m.group(1)}T{m.group(2)}', '%Y-%m-%dT%H:%M:%S')
    tz = m.group(4)
    if tz in (None, 'Z'):
        return base.replace(tzinfo=UTC)
    sign = 1 if tz[0] == '+' else -1
    hh, mm = int(tz[1:3]), int(tz[-2:])
    return (base - sign * dt.timedelta(hours=hh, minutes=mm)).replace(tzinfo=UTC)


def daily_cap(now):
    return next(n for until, n in DAILY_PRS if until is None or now < parse_ts(until))


def iso(t):
    return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ') if t else None


def hours_between(later, earlier):
    return (later - earlier).total_seconds() / 3600.0


def parse_payload(content):
    """Fields of a feeder payload: issue (first #NNN of the first line), base, worktree, branch, targets."""
    text = (content or '').replace('\r\n', '\n')
    first = text.split('\n', 1)[0]
    m_issue = re.search(r'#(\d+)', first)
    m_base = re.search(r'^baseSha:\s*([0-9a-f]{40})', text, re.M)
    m_wt = re.search(r'^worktree:\s*(\S+)', text, re.M)
    m_branch = re.search(r'^branch:\s*(\S+)', text, re.M)
    m_block = re.search(r'^targetPath:\n((?:- .+(?:\n|$))+)', text, re.M)
    targets = [l[2:].strip() for l in m_block.group(1).splitlines() if l.startswith('- ')] if m_block else []
    return {
        'issue': m_issue.group(1) if m_issue else None,
        'base': m_base.group(1) if m_base else None,
        'worktree': m_wt.group(1) if m_wt else None,
        'branch': m_branch.group(1) if m_branch else None,
        'targets': targets,
    }


def family_of(gid):
    """Sub-series of a grain id: g10-genai-5-2 -> genai, g3-gametheory-gametheory-17 -> gametheory."""
    m = re.match(r'^g\d+-([a-z0-9]+)', gid or '')
    return m.group(1) if m else 'misc'


def occupied_files(out):
    """Files the guard reports as touched by other lanes' open PRs (`open_pr_collisions` of its JSON report)."""
    try:
        report = json.loads(out[out.index('{'):out.rindex('}') + 1])
        return {f for c in report.get('open_pr_collisions') or [] for f in c.get('files_intersecting') or []}
    except ValueError:      # no report: nothing is attributed to a file, the whole call keeps its verdict
        return set()


def classify_claim(rc, out, err, with_paths=False):
    """check_lane_claim.py result -> (verdict, reason).

    verdict: 'ok' | 'scoped' (issue mode only: other lanes hold claims this call could not prove
             disjoint without paths - the grain's own paths decide) | 'campaign' (the whole issue
             is refused) | 'grain' (these paths are refused) | 'instrument' (nothing was measured).

    The guard's exit codes (its docstring, and lane_claim_verdict.decide_verdict):
    1 = qualification refusal, LOCKED, BLOCKED claim or EPIC cap - or a `gh` failure;
    2 = io/gh error, NOT_SCOPED, OPEN-PR collision, IMPLICIT_UNMEASURED;
    3 = IMPLICIT (an open PR of another lane holds the issue without a marker).
    An exit 2 that names none of these is the io/gh error: never a collision, never 'ok'.
    """
    text = f'{out}\n{err}'
    if rc == 0:
        return 'ok', ''

    def line(pattern):
        m = re.search(pattern, text, re.M)
        return m.group(0).strip()[:400] if m else ''

    if rc == 1:
        qual = line(r'^\[QUALIFICATION\][^\n]*')
        if qual:
            return 'campaign', qual
        locked = line(r'^LOCKED[^\n]*')
        if locked:
            return 'campaign', ('claim: ' + locked)[:400]
        held = line(r'^BLOCKED: another lane holds[^\n]*')
        if held:
            return ('grain' if with_paths else 'campaign'), ('claim: ' + held)[:400]
        cap = line(r'^BLOCKED:[^\n]*')
        if cap:
            return 'campaign', ('claim: ' + cap)[:400]
    elif rc == 2 and not line(r'^IMPLICIT_UNMEASURED[^\n]*'):
        not_scoped = line(r'^NOT_SCOPED:[^\n]*')
        if not_scoped:
            return ('grain' if with_paths else 'scoped'), ('claim: ' + not_scoped)[:400]
        # without --paths the guard measures the lane's own claim scope: an open PR of another lane
        # on some of those files leaves the campaign open, each grain's paths decide (the guard's
        # batch reducer reads it like NOT_SCOPED, lane_claim_batch.names_a_blocker)
        coll = line(r'^BLOCKED: OPEN PR[^\n]*')
        if coll:
            return ('grain' if with_paths else 'scoped'), coll
    elif rc == 3:
        # same reading in issue mode: the guard filters IMPLICIT by scope once given --paths, so one
        # open PR naming a campaign must not refuse the whole of it (#13410, 24/12: 49 grains held
        # for a PR on RL notebooks, while their own paths measured free)
        implicit = line(r'^IMPLICIT:[^\n]*')
        if implicit:
            return ('grain' if with_paths else 'scoped'), ('claim: ' + implicit)[:400]
    tail = (err.strip() or out.strip()).splitlines()[-1:] or ['(no output)']
    return 'instrument', f'check_lane_claim exit {rc}: {tail[0][:300]}'


# per-file relay verdicts that lose nothing: any other one leaves paid work behind
NOTHING_LOST = ('OK ', 'unchanged by Vibe', 'excluded by', 'superseded by', 'every edited place already covered',
                'nothing left after the second reading',
                'derived translation (_en)')


def per_file(out):
    """{path: final verdict} of the relay's per-file block. A path may carry informational lines first
    (moved, merged cell by cell): the last one is the verdict."""
    verdicts = {}
    if '== per-file verdict' not in out:
        return verdicts
    for line in out.split('== per-file verdict', 1)[1].splitlines()[1:]:
        m = re.match(r'  (\S.*?): (.+)$', line)
        if not m:
            break
        verdicts[m.group(1)] = m.group(2)
    return verdicts


def lost_files(out):
    """{path: verdict} of the grain's files the relay left out although Vibe had changed them."""
    return {p: v[:300] for p, v in per_file(out).items()
            if not v.startswith(NOTHING_LOST) or re.search(r"'unplaced': [1-9]", v)}


def classify_relay(rc, out):
    """vibe_relay.py result -> (state, kind, reason, pr_url).

    PR_OPEN (a PR line), BATCHED (committed on a sub-series branch, `SERIES:` line), ABANDONED
    (nothing to relay and nothing lost), HELD (collision with an open PR, content the relay refused,
    gate failure, or error).
    """
    pr = re.findall(r'^PR (https://github\.com/\S+/pull/\d+)\s*$', out, re.M)
    if rc == 0:
        if pr:
            return 'PR_OPEN', None, '', pr[-1]
        if re.search(r'^SERIES: grain \S+ committed', out, re.M):
            return 'BATCHED', None, '', None
        return 'HELD', 'error', 'relay exit 0 without a PR or SERIES line', None
    if rc == 3:
        verdicts = per_file(out)
        reasons = '; '.join(f'{p.rsplit("/", 1)[-1]}: {v}' for p, v in verdicts.items())[:600] or 'NOTHING_TO_RELAY'
        if any('held by open PR' in v for v in verdicts.values()):
            return 'HELD', 'collision', reasons, None
        if lost_files(out) or not verdicts:
            return 'HELD', 'content', reasons, None
        return 'ABANDONED', 'nothing', reasons, None
    if rc == 4:
        gates = re.findall(r'^(?:SMALL-DIFF GATE|FABRICATION GATE|GATE FAIL|CI GATE FAIL|SERIES GATE FAIL)[^\n]*', out, re.M)
        return 'HELD', 'gate', (' | '.join(g.strip() for g in gates) or 'relay gate failure (exit 4)')[:600], None
    tail = out.strip().splitlines()[-1:] or ['(no output)']
    return 'HELD', 'error', f'relay exit {rc}: {tail[0][:300]}', None


def gate_kind(reason):
    if reason.startswith('SMALL-DIFF'):
        # the relay lists every failed gate: small-diff only when nothing else refused the grain
        listed = re.search(r'GATE FAIL[^\[]*\[([^\]]*)\]', reason)
        others = [x for x in re.findall(r"'([^']*)'", listed.group(1)) if not x.startswith('small-diff:')] \
            if listed else []
        return 'notebook' if others else 'small-diff'
    if reason.startswith('FABRICATION'):
        return 'fabrication'
    if 'CI GATE' in reason or 'SERIES GATE' in reason:
        return 'ci'
    return 'notebook'


def relay_lines(e):
    """Diff lines of a grain: the relay's own measure on this head when it ran, else the ledger's estimate
    (numstat of the grain's files against its base). None when neither is known."""
    m = e.get('measured') or {}
    if m.get('head') == e.get('head') and isinstance(m.get('lines'), int):
        return m['lines']
    v = e.get('verdict') or {}
    hit = re.search(r'SMALL-DIFF GATE[^:]*:\s*(\d+)\s*<', v.get('reason') or '') if v.get('kind') == 'gate' else None
    if hit:
        return int(hit.group(1))
    return e.get('lines') if isinstance(e.get('lines'), int) else None


def is_small(e):
    n = relay_lines(e)
    return n is not None and n < SMALL_DIFF


def supersede(grains, todo, landed=()):
    """Newest generation wins on a file: {gid: {'by': newer|None, 'taken': [...], 'owners': [...]}}.

    The feeder re-dispatches a notebook whose earlier grain never landed; landing both would stack
    two generations of reading cells. A grain all of whose changed files belong to a newer
    candidate is superseded; on a partial overlap the shared files are excluded from its relay.
    `landed` names the grains already carried by a PR: a later one owns the files it did land.
    """
    owner = {}
    for gid in sorted({*todo, *landed}, key=lambda g: (grains[g].get('dispatched') or '', g)):
        for p in grains[gid].get('files') or []:
            if gid in todo or p not in (grains[gid].get('dropped') or {}):
                owner[p] = gid
    plan = {}
    for gid in todo:
        files = grains[gid].get('files') or []
        taken = sorted(p for p in files if owner.get(p) not in (None, gid))
        owners = sorted({owner[p] for p in taken})
        by = owners[-1] if files and len(taken) == len(files) else None
        plan[gid] = {'by': by, 'taken': taken, 'owners': owners}
    return plan


def default_runner(cmd, cwd=None, timeout=None, env=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=timeout, env=env)
        return p.returncode, p.stdout or '', p.stderr or ''
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode('utf-8', 'replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
        return 124, out, f'TIMEOUT after {timeout}s'
    except OSError as e:
        return 127, '', f'cannot run {cmd[0]}: {e}'


def pid_alive(pid):
    """Unknown counts as alive: a lock is never stolen on a doubt."""
    if not str(pid).isdigit():
        return True
    if os.name == 'nt':
        r = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH', '/FO', 'CSV'],
                           capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            return True
        return f'"{pid}"' in r.stdout
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- the organ

class Landing:
    def __init__(self, cfg=None, runner=None, now=None, pid_alive_fn=None, out=None, clock=None):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(cfg or {})
        self.run = runner or default_runner
        self.now = now or (lambda: dt.datetime.now(UTC))
        self.pid_alive = pid_alive_fn or pid_alive
        self.out = out or sys.stdout
        self.clock = clock or time.time
        self.epoch = parse_ts(self.cfg['epoch'])

    def say(self, msg):
        print(msg, file=self.out)

    # ----- ledger persistence (short exclusive lock, atomic replace)

    @contextlib.contextmanager
    def _file_lock(self, path, wait_s=300.0):
        lock = path + '.lock'
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        t0 = time.time()
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    owner = open(lock, encoding='utf-8').read().strip()
                except OSError:
                    owner = ''
                if owner and not self.pid_alive(owner):
                    with contextlib.suppress(OSError):
                        os.remove(lock)
                    continue
                if time.time() - t0 > wait_s:
                    raise RuntimeError(f'ledger lock {lock} held by pid {owner or "?"} for {wait_s:.0f} s')
                time.sleep(0.5)
            except PermissionError as exc:
                # Windows refuses the create with EACCES, not EEXIST, while the lock its
                # holder just removed is still open elsewhere (delete pending). That is
                # contention: wait like any other waiter instead of failing the caller.
                if time.time() - t0 > wait_s:
                    raise RuntimeError(f'ledger lock {lock} refused for {wait_s:.0f} s: {exc}')
                time.sleep(0.2)
        try:
            yield
        finally:
            # A waiter reading the owner pid makes the removal fail on Windows (sharing
            # violation). Giving up there leaves the lock to a live pid, and every other
            # process waits its full delay: retry while the reader closes its handle.
            for _ in range(RELEASE_TRIES):
                try:
                    os.remove(lock)
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.1)

    def _load(self):
        path = self.cfg['ledger']
        if not os.path.exists(path):
            return {'_comment': 'Vibe landing ledger (roo-extensions #5541) - owned by vibe_landing.py',
                    'epoch': self.cfg['epoch'], 'updated': None, 'qualification': {}, 'guard': {},
                    'grains': {}, 'batches': {}}
        with open(path, encoding='utf-8-sig') as fh:
            led = json.load(fh)
        for key in ('qualification', 'guard', 'grains', 'batches'):
            led.setdefault(key, {})
        return led

    def _save(self, led):
        path = self.cfg['ledger']
        led['updated'] = iso(self.now())
        tmp = f'{path}.{os.getpid()}.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(led, fh, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, path)

    @contextlib.contextmanager
    def ledger(self):
        with self._file_lock(self.cfg['ledger'], wait_s=LEDGER_WAIT_S):
            led = self._load()
            yield led
            self._save(led)

    # ----- sources

    def payloads(self):
        """{grain: (dispatch time, payload fields, file)} for payload files dispatched since the epoch."""
        found = {}
        d = self.cfg['payload_dir']
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return found
        for name in names:
            if not (name.startswith(PAYLOAD_PREFIX) and name.endswith('.json')):
                continue
            gid = name[len(PAYLOAD_PREFIX):-len('.json')]
            full = os.path.join(d, name)
            try:
                with open(full, encoding='utf-8-sig') as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            at = parse_ts(data.get('timestamp'))
            if at is None:
                at = dt.datetime.fromtimestamp(os.path.getmtime(full), UTC)
            if self.epoch and at < self.epoch:
                continue
            found[gid] = (at, parse_payload(data.get('content') or ''), full)
        return found

    def cooldown_dispatches(self):
        try:
            with open(self.cfg['cooldown'], encoding='utf-8-sig') as fh:
                grains = (json.load(fh) or {}).get('grains') or {}
        except (OSError, ValueError):
            return {}
        out = {}
        for gid, ent in grains.items():
            times = [parse_ts(x) for x in (ent or {}).get('dispatches') or []]
            times = [t for t in times if t and (not self.epoch or t >= self.epoch)]
            if times:
                out[gid] = max(times)
        return out

    def read_queue(self, path=None):
        try:
            with open(path or self.cfg['queue'], encoding='utf-8-sig') as fh:
                return json.load(fh) or {}
        except (OSError, ValueError):
            return {}

    def worker_live(self, worktree):
        leaf = re.sub(r'[^A-Za-z0-9._-]', '', re.split(r'[\\/]', worktree or '')[-1])
        if not leaf:
            return False
        lock = os.path.join(self.cfg['lock_dir'], f'vibe-worker-{leaf}.lock')
        if not os.path.exists(lock):
            return False
        try:
            with open(lock, 'rb') as fh:
                fh.read(1)
            return False      # readable = no live holder (a live worker opens it FileShare.None)
        except OSError:
            return True

    def git(self, wt, *args):
        return self.run(['git', '-C', wt, *args], timeout=60)

    def read_tree(self, wt, base, targets):
        """Git facts of a grain worktree (no state decision)."""
        if not wt or not os.path.isdir(wt):
            return {'exists': False}
        rc, head, err = self.git(wt, 'rev-parse', 'HEAD')
        if rc != 0:
            return {'exists': True, 'error': f'rev-parse: {err.strip()[:200]}'}
        head = head.strip()
        rc, st, err = self.git(wt, 'status', '--porcelain', '--untracked-files=all')
        if rc != 0:
            return {'exists': True, 'error': f'status: {err.strip()[:200]}'}
        # The relay takes the grain's targets only, so the grain's work is measured on them: a
        # worktree that merged origin/main carries ~1500 foreign files past its base (6 s per
        # unbounded diff, measured 19/12 on g49). A target missing from the tree (directory renamed
        # on main since the scan) admits the changed file with the same basename, as the relay does.
        missing = {os.path.basename(t) for t in targets if not os.path.exists(os.path.join(wt, t))}

        def mine(path):
            return not targets or path in targets or os.path.basename(path) in missing

        dirty = []
        for line in st.splitlines():
            if not line.strip():
                continue
            path = line[3:].strip().strip('"')
            if ' -> ' in path:
                path = path.split(' -> ', 1)[1]
            if mine(path):
                dirty.append(path)
        facts = {'exists': True, 'head': head, 'dirty': dirty}
        scope = [] if (missing or not targets) else ['--', *targets]
        if base and head != base:
            rc, _, _ = self.git(wt, 'merge-base', '--is-ancestor', base, head)
            if rc != 0:
                facts['diverged'] = True
                return facts
            rc, names, _ = self.git(wt, 'diff', '--name-only', base, head, *scope)
            facts['committed'] = [n.strip() for n in names.splitlines() if n.strip() and mine(n.strip())]
            rc, ct, _ = self.git(wt, 'log', '-1', '--format=%cI', head)
            facts['commit_time'] = iso(parse_ts(ct.strip())) if rc == 0 else None
        if base and (facts.get('committed') or dirty):
            paths = sorted(set(facts.get('committed') or []) | set(dirty))
            rc, ns, _ = self.git(wt, 'diff', '--numstat', base, '--', *paths)
            facts['lines'] = sum(int(x) for l in ns.splitlines() for x in l.split('\t')[:2] if x.isdigit())
        return facts

    def target_state(self):
        """The runtime clone's origin/main, and whether it still matches the remote (#5558).

        Read once per pass, not per grain. fresh = None when either side is unreadable: a delivery
        measured against this reference is then reported as unverified, never as fresh.
        """
        runtime = self.cfg['runtime']
        if not os.path.isdir(runtime):
            return {'sha': None, 'fresh': None}
        rc, local, _ = self.git(runtime, 'rev-parse', '--verify', '-q', TARGET_REF)
        local = (local.strip() or None) if rc == 0 else None
        rc, out, _ = self.git(runtime, 'ls-remote', 'origin', 'refs/heads/main')
        remote = out.split()[0] if rc == 0 and out.strip() else None
        return {'sha': local, 'fresh': (local == remote) if local and remote else None}

    def branch_facts(self, branch, base, pr_head=None, target=None):
        """What a grain branch still holds once its worktree is gone, read in the runtime clone.

        #5558: the worktree is gone, not the branch (the organ deletes neither). `base..tip` alone
        does not say the work is undelivered (review on 72e568b0): the recorded PR may carry it, or
        origin/main may already hold it, by ancestry or by a squash merge (identical content).
        The squash test compares every file the branch changed, not only its targets (review on
        0245fd9a): a change outside the targets that main lacks keeps the branch STRANDED. A branch
        that merged origin/main also lists main's files; one main changed since reads as differing,
        a visible STRANDED, never a silent GONE.
        None = not measurable (no runtime clone, unknown base, branch absent).
        """
        runtime = self.cfg['runtime']
        if not branch or not base or not os.path.isdir(runtime):
            return None
        rc, tip, _ = self.git(runtime, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}^{{commit}}')
        tip = tip.strip()
        if rc != 0 or not tip:
            return None

        def count(rng):
            rc, out, _ = self.git(runtime, 'rev-list', '--count', rng)
            return int(out.strip()) if rc == 0 and out.strip().isdigit() else None

        facts = {'tip': tip, 'past_base': count(f'{base}..{tip}')}
        head = (pr_head or '').rstrip('*')
        if head:
            facts['past_pr'] = count(f'{head}..{tip}')
        target = target or {}
        if facts['past_base'] and target.get('sha'):
            facts['past_target'] = count(f'{target["sha"]}..{tip}')
            facts['target_fresh'] = target.get('fresh')
            if facts['past_target']:
                # -z: paths verbatim, never quoted by core.quotePath; the two lists are intersected
                # here, never passed back as pathspecs (review on 53a8de99: a quoted non-ASCII
                # name matched nothing and the branch read as identical to main).
                rc, names, _ = self.git(runtime, 'diff', '--name-only', '-z', base, tip)
                files = {n for n in names.split('\0') if n} if rc == 0 else set()
                if files:
                    rc, out, _ = self.git(runtime, 'diff', '--name-only', '-z', target['sha'], tip)
                    if rc == 0:
                        facts['files'] = len(files)
                        facts['differ'] = len(files & {n for n in out.split('\0') if n})
                        facts['same_content'] = facts['differ'] == 0
        return facts

    # ----- reconcile

    def reconcile(self, led, refresh_prs=False, only=None):
        """Merge the dispatch sources into the ledger, then refresh the grain states (all, or `only`)."""
        now = self.now()
        pls = self.payloads()
        cds = self.cooldown_dispatches()
        queue = {g.get('id'): g for g in (self.read_queue().get('grains') or []) if isinstance(g, dict)}
        for gid in sorted(set(pls) | set(cds)):
            if only is not None and gid != only:
                continue
            at, fields, pfile = pls.get(gid, (cds.get(gid), None, None))
            if gid in cds and cds[gid] > at + dt.timedelta(minutes=5):
                at = cds[gid]      # a later dispatch whose payload file was not rewritten (should not happen)
            e = led['grains'].get(gid)
            if e and parse_ts(e.get('dispatched')) and at > parse_ts(e['dispatched']) + dt.timedelta(minutes=5):
                hist = e.pop('history', [])
                hist.append({k: e.get(k) for k in ('dispatched', 'head', 'state', 'verdict', 'pr')})
                e = {'history': hist[-5:]}
                led['grains'][gid] = e
            if e is None:
                e = led['grains'].setdefault(gid, {})
            e['dispatched'] = iso(at)
            if fields is None and gid in queue:
                fields = parse_payload(queue[gid].get('payload') or '')
                fields['issue'] = str(queue[gid].get('issue') or fields.get('issue') or '')
            if fields:
                e['issue'] = str(fields.get('issue') or e.get('issue') or '') or None
                e['base'] = fields.get('base') or e.get('base')
                e['worktree'] = fields.get('worktree') or e.get('worktree')
                e['targets'] = fields.get('targets') or e.get('targets') or []
            branch = (fields or {}).get('branch') or (queue.get(gid) or {}).get('branch') or e.get('branch')
            if branch:
                e['branch'] = branch
            if pfile:
                e['payload_file'] = pfile
        qual = led.get('qualification') or {}
        todo = [(gid, e) for gid, e in led['grains'].items() if only is None or gid == only]
        need = [(gid, e) for gid, e in todo if self._needs_tree(e, now)]
        facts = {}
        if need:
            with concurrent.futures.ThreadPoolExecutor(max_workers=TREE_WORKERS) as pool:
                futs = {gid: pool.submit(self.read_tree, e['worktree'], e['base'], e.get('targets') or [])
                        for gid, e in need}
                facts = {gid: f.result() for gid, f in futs.items()}
                # #5558: a missing worktree leaves its branch; what it still holds is measured against
                # the PR head and against origin/main, whose freshness is read once for the pass
                lost = [(gid, e) for gid, e in need if not facts[gid].get('exists') and e.get('branch')]
                if lost:
                    target = self.target_state()
                    futs = {gid: pool.submit(self.branch_facts, e['branch'], e['base'],
                                             (e.get('pr') or {}).get('head'), target)
                            for gid, e in lost}
                    for gid, f in futs.items():
                        facts[gid] = dict(facts[gid], branch=f.result())
        for gid, e in todo:
            self._apply(e, now, qual, facts.get(gid))
        if refresh_prs:
            self.refresh_prs(led)
        return led

    def _settled(self, e, now):
        state = e.get('state')
        if state == 'GONE' and e.get('note') == WORKTREE_MISSING:
            return False      # #5558: a missing worktree may return, and its branch may hold the work
        if state in SETTLED:
            return True       # terminal until a new dispatch of the same id opens a new generation
        return state == 'NOOP' and hours_between(now, parse_ts(e.get('dispatched')) or now) > 24

    def _needs_tree(self, e, now):
        if self._settled(e, now) or not e.get('worktree') or not e.get('base'):
            return False
        return not self.worker_live(e['worktree'])

    def _apply(self, e, now, qual, facts):
        if self._settled(e, now):
            return
        pr = e.get('pr') or {}
        dispatched = parse_ts(e.get('dispatched')) or now
        if not e.get('worktree') or not e.get('base'):
            e['state'] = 'GONE'
            e['note'] = 'no payload (base/worktree unknown)'
            return
        if facts is None:
            e['state'] = 'RUNNING'      # the worker holds its lock
            return
        if not facts.get('exists'):
            e['state'], e['note'] = self._missing_worktree(e, pr, facts.get('branch'))
            return
        if facts.get('error'):
            e['state'] = 'HELD'
            e['verdict'] = {'state': 'HELD', 'kind': 'error', 'reason': facts['error'], 'at': iso(now),
                            'head': e.get('head'), 'auto': True}
            return
        if facts.get('diverged'):
            e['state'] = 'DIVERGED'
            e['head'] = facts['head']
            e['note'] = 'payload base is not an ancestor of HEAD (worktree reused by a later generation)'
            return
        head = facts['head'] + ('*' if facts['dirty'] else '')
        e['head'] = head
        e['files'] = sorted(set(facts.get('committed') or []) | set(facts['dirty']))
        e['lines'] = facts.get('lines')
        e['commit_time'] = facts.get('commit_time')
        changed = bool(facts.get('committed')) or bool(facts['dirty'])
        if not changed:
            e['state'] = 'RUNNING' if hours_between(now, dispatched) < RUN_GRACE_H else 'NOOP'
            return
        base_state = 'CHECKPOINT' if facts.get('committed') else 'DIRTY'
        if pr.get('head') == head:
            e['state'] = {'MERGED': 'MERGED', 'CLOSED': 'CLOSED'}.get(pr.get('state'), 'PR_OPEN')
            return
        v = e.get('verdict') or {}
        if v.get('head') == head:
            if v.get('state') == 'HELD' and v.get('kind') == 'campaign' and v.get('auto'):
                q = qual.get(str(e.get('issue'))) or {}
                if q.get('verdict') in ('ok', 'scoped'):
                    e.pop('verdict', None)      # the campaign qualifies again: back to landable
                    e['state'] = base_state
                    return
            e['state'] = v.get('state', base_state)
            return
        e['state'] = base_state

    @staticmethod
    def _missing_worktree(e, pr, bf):
        """(state, note) of a grain whose worktree is gone, from what its branch still holds (#5558).

        STRANDED says only what was measured: commits not reachable from origin/main may still be
        delivered by a squash on files main changed since, and a stale origin/main is named as such.
        """
        branch = e.get('branch')
        if not bf or not bf.get('past_base'):
            return 'GONE', WORKTREE_MISSING            # nothing measurable on the branch: re-read next pass
        if pr.get('number') and bf.get('past_pr') == 0 and pr.get('state') != 'CLOSED':
            # a PR closed without merge carries the tip but delivers nothing: its delivery to
            # origin/main is measured below (review on 4c2d498e)
            return ('MERGED' if pr.get('state') == 'MERGED' else 'PR_OPEN',
                    f'{WORKTREE_MISSING}; branch {branch} carried by PR #{pr["number"]}')
        if bf.get('past_target') == 0:
            return 'GONE', f'{WORKTREE_MISSING}; branch {branch} delivered: every commit is on origin/main'
        if bf.get('same_content'):
            return 'GONE', (f'{WORKTREE_MISSING}; branch {branch} delivered: its {bf.get("files")} file(s) '
                            'are identical on origin/main (squash merge)')
        parts = [f'{WORKTREE_MISSING}; branch {branch} holds {bf["past_base"]} commit(s) past the payload base']
        if bf.get('past_target') is None:
            parts.append('delivery to origin/main not measured')
        else:
            fresh = bf.get('target_fresh')
            parts.append(f'{bf["past_target"]} not reachable from origin/main'
                         + ('' if fresh else ' (origin/main stale: fetch the runtime clone)' if fresh is False
                            else ' (origin/main freshness unverified)'))
            if 'same_content' in bf:
                parts.append(f'{bf.get("differ", bf.get("files"))} of its {bf.get("files")} file(s) differ on '
                             'origin/main (undelivered, or changed on main since)')
        if not pr.get('number'):
            parts.append('no PR recorded')
        elif bf.get('past_pr') is None:
            parts.append(f'PR #{pr["number"]} recorded, its coverage of the branch not measured')
        elif bf.get('past_pr') == 0:
            parts.append(f'PR #{pr["number"]} closed without merge carries the branch tip')
        else:
            parts.append(f'PR #{pr["number"]} {pr.get("state") or ""} carries an older head, the branch is '
                         f'{bf["past_pr"]} commit(s) past it'.replace('  ', ' '))
        return 'STRANDED', '; '.join(parts)

    def refresh_prs(self, led):
        seen = {}
        for e in led['grains'].values():
            pr = e.get('pr') or {}
            if not pr.get('number') or pr.get('state') in ('MERGED', 'CLOSED'):
                continue
            num = pr['number']
            if num not in seen:      # a batch PR carries several grains: one read per PR
                rc, out, _ = self.run(['gh', 'pr', 'view', str(num), '--repo', self.cfg['repo'],
                                       '--json', 'state'], timeout=60)
                try:
                    seen[num] = json.loads(out).get('state') if rc == 0 else None
                except ValueError:
                    seen[num] = None
            if not seen[num]:
                continue
            pr['state'] = seen[num]
            pr['checked'] = iso(self.now())
            if pr.get('head') == e.get('head') and pr['state'] in ('MERGED', 'CLOSED'):
                # #5558 (review on 4c2d498e): the recorded head is the worktree's last one, not the
                # branch tip. A STRANDED branch, or a lost worktree whose PR closed without merge,
                # keeps its state: the next pass re-measures it against the new PR state.
                lost = str(e.get('note') or '').startswith(WORKTREE_MISSING)
                if e.get('state') == 'STRANDED' or (lost and pr['state'] == 'CLOSED'):
                    continue
                e['state'] = pr['state']
        for b in led['batches'].values():
            num = (b.get('pr') or {}).get('number')
            if seen.get(num):
                b['pr']['state'] = seen[num]
                if seen[num] in ('MERGED', 'CLOSED'):
                    b['state'] = seen[num]

    # ----- views

    def age_h(self, e, now):
        ref = parse_ts(e.get('commit_time')) or parse_ts(e.get('dispatched')) or now
        return hours_between(now, ref)

    def orphans(self, led):
        now = self.now()
        out = []
        for gid, e in sorted(led['grains'].items()):
            st = e.get('state')
            if st in LANDABLE and self.age_h(e, now) >= ORPHAN_H:
                out.append(gid)
            elif st == 'BATCHED':
                last = parse_ts(e.get('last_attempt')) or parse_ts((e.get('verdict') or {}).get('at')) or now
                if hours_between(now, last) >= ORPHAN_H:
                    out.append(gid)
            elif st == 'HELD':
                v = e.get('verdict') or {}
                if v.get('kind') == 'error' and int(e.get('attempts') or 0) >= ERROR_MAX_ATTEMPTS:
                    out.append(gid)
        return out

    def stranded(self, led):
        """Grains whose worktree is gone while their branch still holds work (#5558)."""
        return [gid for gid, e in sorted(led['grains'].items()) if e.get('state') == 'STRANDED']

    def say_stranded(self, led, prefix):
        gids = self.stranded(led)
        if gids:
            self.say(f'{prefix}{len(gids)} stranded grain(s) - worktree missing, branch work not shown on a '
                     'PR or on origin/main (see each note): '
                     + ', '.join(f'{g} ({led["grains"][g].get("branch")})' for g in gids))
        return gids

    @staticmethod
    def never_lands(e):
        """A grain whose files nobody will deliver: its PR was closed, its tree is gone, or it had nothing."""
        return e.get('state') in ('CLOSED', 'GONE', 'DIVERGED') or (
            e.get('state') == 'ABANDONED' and (e.get('verdict') or {}).get('kind') == 'nothing')

    def to_repair(self, led):
        """{grain: reason}: paid work the relay refused on its content, which no retry fixes."""
        out = {}
        for gid, e in sorted(led['grains'].items()):
            v = e.get('verdict') or {}
            if e.get('state') == 'HELD' and (v.get('kind') == 'content' or (
                    v.get('kind') == 'gate' and v.get('gate') != 'small-diff')):
                out[gid] = str(v.get('reason'))
            elif e.get('state') in ('BATCHED', 'PR_OPEN', 'MERGED'):
                lost = dict(e.get('dropped') or {})
                for p, owners in (e.get('left_to') or {}).items():
                    if all(self.never_lands(led['grains'].get(o) or {}) for o in owners):
                        lost[p] = f'left to {", ".join(owners)}, never merged'
                if lost:
                    out[gid] = 'left out of its PR: ' + '; '.join(
                        f'{p.rsplit("/", 1)[-1]}: {why}' for p, why in sorted(lost.items()))
        return out

    def say_to_repair(self, led, prefix):
        found = self.to_repair(led)
        if found:
            self.say(f'{prefix}{len(found)} grain(s) TO REPAIR - paid work the relay refused on its content:')
            for gid, why in found.items():
                self.say(f'    {gid}: {why[:220]}')
        return found

    def summary(self, led):
        counts = {}
        for e in led['grains'].values():
            counts[e.get('state') or '?'] = counts.get(e.get('state') or '?', 0) + 1
        return counts

    def cmd_status(self, as_json=False, refresh_prs=False):
        with self.ledger() as led:
            self.reconcile(led, refresh_prs=refresh_prs)
            orphans = self.orphans(led)
        now = self.now()
        if as_json:
            self.say(json.dumps({'counts': self.summary(led), 'orphans': orphans,
                                 'stranded': self.stranded(led), 'to_repair': self.to_repair(led),
                                 'qualification': led.get('qualification'), 'batches': led['batches'],
                                 'grains': led['grains']}, ensure_ascii=False, indent=1, sort_keys=True))
            return 2 if orphans else 0
        counts = self.summary(led)
        self.say(f'vibe landing ledger: {len(led["grains"])} grain(s) since {self.cfg["epoch"]} :: '
                 + ', '.join(f'{k}={v}' for k, v in sorted(counts.items())))
        for issue, q in sorted((led.get('qualification') or {}).items()):
            self.say(f'  campaign #{issue}: {q.get("verdict")} (checked {q.get("checked")}) {q.get("reason") or ""}'.rstrip())
        for label, b in sorted(led['batches'].items()):
            if b.get('state') in ('MERGED', 'CLOSED'):
                continue
            pr = b.get('pr') or {}
            v = b.get('verdict') or {}
            self.say(f'  batch {label} #{b.get("issue")}: {b.get("state")}, {len(b.get("grains") or [])} grain(s)'
                     + (f', PR #{pr.get("number")} {pr.get("state") or ""}' if pr else '')
                     + (f' [{v.get("kind")}] {str(v.get("reason"))[:140]}' if b.get('state') == 'HELD' else ''))
        for st in ('RUNNING', 'CHECKPOINT', 'DIRTY', 'BATCHED', 'HELD', 'PR_OPEN', 'STRANDED'):
            for gid, e in sorted(led['grains'].items()):
                if e.get('state') != st:
                    continue
                v = e.get('verdict') or {}
                pr = e.get('pr') or {}
                extra = (f' PR #{pr.get("number")} {pr.get("state") or ""}' if st == 'PR_OPEN' else
                         f' [{v.get("kind")}] {str(v.get("reason"))[:160]}' if st == 'HELD' else
                         f' batch {v.get("reason")}' if st == 'BATCHED' else
                         f' {e.get("note")}' if st == 'STRANDED' else
                         f' +{e.get("lines")} lines, {len(e.get("files") or [])} file(s)')
                flag = ' ORPHAN' if gid in orphans else ''
                self.say(f'  {st:<10} {gid} #{e.get("issue")} age {self.age_h(e, now):.1f} h{flag}{extra}')
        self.say_stranded(led, 'STRANDED: ')
        self.say_to_repair(led, 'REPAIR: ')
        if orphans:
            self.say(f'ORPHANS: {len(orphans)} grain(s) without PR or verdict for more than {ORPHAN_H:g} h: '
                     + ', '.join(orphans))
            return 2
        self.say('no orphan: every finished grain carries a PR or a recorded verdict')
        return 0

    # ----- qualification (CoursIA claim guard, fresh checkout)
    # The claim guard takes 10-120 s: it never runs under the ledger lock (the feeder's gate would
    # wait on a landing pass). Its own lock serialises the guard worktree (fetch/checkout + run).

    def refresh_guard(self):
        guard = self.cfg['guard']
        with self.ledger() as led:
            g = dict(led.get('guard') or {})
        now = self.now()
        last = parse_ts(g.get('refreshed'))
        if last and hours_between(now, last) * 60 < GUARD_REFRESH_MIN and os.path.isdir(guard):
            return True, ''
        runtime = self.cfg['runtime']
        if not os.path.isdir(guard):
            rc, _, err = self.run(['git', '-C', runtime, 'worktree', 'add', '--no-checkout', '--detach',
                                   guard, 'origin/main'], timeout=300)
            if rc != 0:
                return False, f'guard worktree add failed: {err.strip()[:200]}'
            rc, _, err = self.run(['git', '-C', guard, 'sparse-checkout', 'set', '--cone', 'scripts'], timeout=300)
            if rc != 0:
                return False, f'guard sparse-checkout failed: {err.strip()[:200]}'
        rc_f, _, err_f = self.run(['git', '-C', guard, 'fetch', '-q', 'origin', 'main'], timeout=300)
        rc_c, _, err_c = self.run(['git', '-C', guard, 'checkout', '-q', '--detach', '--force', 'origin/main'],
                                  timeout=300)
        rc_t, ct, _ = self.run(['git', '-C', guard, 'log', '-1', '--format=%cI', 'HEAD'], timeout=60)
        head_time = parse_ts(ct.strip()) if rc_t == 0 else None
        if head_time is None or hours_between(now, head_time) > 24:
            return False, (f'guard checkout stale or unreadable (fetch exit {rc_f}: {err_f.strip()[:120]}; '
                           f'checkout exit {rc_c}: {err_c.strip()[:120]})')
        with self.ledger() as led:
            led['guard'] = {'refreshed': iso(now), 'head_time': iso(head_time)}
        return True, ''

    def claim_check(self, issue, paths=None):
        """One claim measurement, retried once when nothing was measured.

        An unmeasured verdict stops the whole tick. On 24-25/12 two ticks stopped on
        IMPLICIT_UNMEASURED from a check that measured when run again.
        """
        verdict, reason = self._claim_once(issue, paths)
        if verdict == 'instrument':
            self.say(f'GATE RETRY #{issue}: {reason[:160]}')
            time.sleep(self.cfg['claim_retry_s'])
            verdict, reason = self._claim_once(issue, paths)
        return verdict, reason

    def _claim_once(self, issue, paths):
        with self._file_lock(os.path.join(self.cfg['relay_state'], 'guard'), wait_s=2 * CHECK_TIMEOUT_S):
            ok, why = self.refresh_guard()
            if not ok:
                return 'instrument', why
            script = os.path.join(self.cfg['guard'], 'scripts', 'check_lane_claim.py')
            cmd = [sys.executable, script, '--lane', self.cfg['lane'], str(issue)]
            if paths:
                cmd += ['--paths', *paths]
            rc, out, err = self.run(cmd, cwd=self.cfg['guard'], timeout=CHECK_TIMEOUT_S)
        self.occupied = occupied_files(out)
        return classify_claim(rc, out, err, with_paths=bool(paths))

    def record_qualification(self, issue, verdict, reason):
        with self.ledger() as led:
            led.setdefault('qualification', {})[str(issue)] = {'verdict': verdict, 'reason': reason,
                                                               'checked': iso(self.now())}

    def qualify(self, issue, fresh=False):
        """Issue-level verdict, cached QUAL_TTL_MIN: ('ok'|'scoped'|'campaign'|'instrument', reason).

        'scoped': the issue is open, but other lanes hold claims only the grain's paths can clear.
        """
        with self.ledger() as led:
            q = dict((led.get('qualification') or {}).get(str(issue)) or {})
        checked = parse_ts(q.get('checked'))
        if not fresh and checked and hours_between(self.now(), checked) * 60 < QUAL_TTL_MIN \
                and q.get('verdict') in ('ok', 'scoped', 'campaign'):
            return q['verdict'], q.get('reason') or ''
        verdict, reason = self.claim_check(issue)
        if verdict in ('ok', 'scoped', 'campaign'):
            self.record_qualification(issue, verdict, reason)
        return verdict, reason

    # ----- gates

    def cmd_gate_wip(self, limit):
        with self.ledger() as led:
            self.reconcile(led)
            orphans = self.orphans(led)
            # no pass can land a grain of a sub-series the coordinator closed, and the series gate
            # already stops new ones: counting it would end the dispatch of the open sub-series too
            held = {g for g in orphans if self.series_closed(led['grains'][g].get('issue'), g)}
        orphans = [g for g in orphans if g not in held]
        note = f' ({len(held)} more wait on a closed sub-series)' if held else ''
        if len(orphans) >= limit:
            shown = ', '.join(orphans[:30]) + (f' ... (+{len(orphans) - 30})' if len(orphans) > 30 else '')
            self.say(f'WIP REFUSED: {len(orphans)} orphan(s) >= limit {limit}{note} - land them or record a '
                     f'verdict before any new dispatch: {shown}')
            return 4
        self.say(f'WIP OK: {len(orphans)} orphan(s) < limit {limit}{note}')
        return 0

    def cmd_gate_grain(self, gid, queue_path=None):
        queue = self.read_queue(queue_path)
        grain = next((g for g in queue.get('grains') or [] if isinstance(g, dict) and g.get('id') == gid), None)
        if grain is None:
            self.say(f'GATE INSTRUMENT: grain {gid} not in the queue')
            return 1
        fields = parse_payload(grain.get('payload') or '')
        issue = str(grain.get('issue') or fields.get('issue') or '')
        if not issue.isdigit():
            self.say(f'GATE INSTRUMENT: grain {gid} carries no campaign issue')
            return 1
        closed = self.series_closed(issue, gid)
        if closed:
            self.say(f'GATE GRAIN REFUSED {gid}: {closed}')
            return 5
        try:
            with self.ledger() as led:
                self.reconcile(led, only=gid)
                prior = dict(led['grains'].get(gid) or {})
            pv = prior.get('verdict') or {}
            if prior.get('state') in LANDABLE | {'BATCHED'} or (
                    prior.get('state') == 'HELD' and pv.get('kind') in ('error', 'batch-wait', 'collision')):
                self.say(f'GATE GRAIN REFUSED: {gid} still holds unlanded work ({prior.get("state")}, head '
                         f'{str(prior.get("head"))[:12]}) - a re-dispatch would reset its worktree; land it first')
                return 5
            verdict, reason = self.qualify(issue)
            if verdict == 'campaign':
                self.say(f'GATE CAMPAIGN REFUSED #{issue}: {reason}')
                return 3
            if verdict == 'instrument':
                self.say(f'GATE INSTRUMENT #{issue}: {reason}')
                return 1
            targets = fields.get('targets') or []
            if verdict == 'scoped' and not targets:
                self.say(f'GATE GRAIN REFUSED {gid}: #{issue} {reason[:200]} - the grain names no target '
                         f'path to prove it disjoint')
                return 5
            if targets:
                verdict, reason = self.claim_check(issue, targets)
                if verdict == 'campaign':
                    self.record_qualification(issue, 'campaign', reason)
                    self.say(f'GATE CAMPAIGN REFUSED #{issue}: {reason}')
                    return 3
                if verdict == 'grain':
                    self.say(f'GATE GRAIN REFUSED {gid}: {reason}')
                    return 5
                if verdict == 'instrument':
                    self.say(f'GATE INSTRUMENT {gid}: {reason}')
                    return 1
        except RuntimeError as e:
            self.say(f'GATE INSTRUMENT: {e}')
            return 1
        self.say(f'GATE OK {gid} #{issue}')
        return 0

    # ----- verdicts

    def cmd_verdict(self, gid, state, reason='', pr=None, numbers_checked=False):
        with self.ledger() as led:
            self.reconcile(led, only=gid)
            e = led['grains'].get(gid)
            if e is None:
                self.say(f'unknown grain {gid}')
                return 1
            now = iso(self.now())
            if state == 'pr':
                m = re.search(r'(\d+)\s*$', str(pr or ''))
                if not m:
                    self.say('--pr N|URL required with --state pr')
                    return 1
                num = int(m.group(1))
                e['pr'] = {'number': num, 'url': f'https://github.com/{self.cfg["repo"]}/pull/{num}',
                           'at': now, 'head': e.get('head'), 'state': 'OPEN', 'by': 'manual'}
                e['state'] = 'PR_OPEN'
            elif not reason:
                self.say('--reason required')
                return 1
            elif state == 'reopen':
                # an instrument defect wrote the verdict, or the work was repaired: measure the grain again
                e['reopened'] = {'at': now, 'reason': reason, 'was': e.pop('verdict', None), 'state': e.get('state')}
                e['state'], e['attempts'] = 'RUNNING', 0
                self.reconcile(led, only=gid)
                if numbers_checked:
                    e['numbers_checked'] = e.get('head')
            else:
                st = state.upper()
                e['verdict'] = {'state': st, 'kind': 'manual', 'reason': reason, 'at': now, 'head': e.get('head')}
                e['state'] = st
        self.say(f'{gid}: {e["state"]} recorded on head {str(e.get("head"))[:12]}')
        return 0

    # ----- land

    @contextlib.contextmanager
    def land_lock(self):
        os.makedirs(self.cfg['relay_state'], exist_ok=True)
        lock = os.path.join(self.cfg['relay_state'], 'landing.lock')
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                owner = open(lock, encoding='utf-8').read().split()[0]
            except (OSError, IndexError):
                owner = ''
            if owner and not self.pid_alive(owner):
                os.remove(lock)
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            else:
                yield False
                return
        os.write(fd, f'{os.getpid()} {iso(self.now())}'.encode())
        os.close(fd)
        try:
            yield True
        finally:
            with contextlib.suppress(OSError):
                os.remove(lock)

    def candidates(self, led):
        now = self.now()
        out = []
        for gid, e in led['grains'].items():
            st = e.get('state')
            if st in LANDABLE:
                out.append(gid)
            elif st == 'HELD':
                v = e.get('verdict') or {}
                last = parse_ts(e.get('last_attempt')) or parse_ts(v.get('at')) or now
                if v.get('kind') in ('batch-wait', 'covered'):
                    out.append(gid)      # re-read each pass: a sibling may have arrived, the later PR may be closed
                elif v.get('kind') == 'gate' and v.get('gate') == 'small-diff':
                    out.append(gid)      # §A bis refused it alone: it rides in its family's batch
                elif v.get('kind') == 'error' and int(e.get('attempts') or 0) < ERROR_MAX_ATTEMPTS \
                        and hours_between(now, last) >= ERROR_RETRY_H:
                    out.append(gid)
                elif v.get('kind') == 'collision' and hours_between(now, last) >= COLLISION_RETRY_H:
                    out.append(gid)
        return sorted(out, key=lambda g: (parse_ts(led['grains'][g].get('commit_time'))
                                          or parse_ts(led['grains'][g].get('dispatched')) or now, g))

    def batches_to_open(self, led):
        now = self.now()
        out = []
        for label, b in sorted(led['batches'].items()):
            if b.get('state') == 'LOCAL':
                out.append(label)      # committed by a pass that stopped before its @open
            elif b.get('state') == 'HELD' and int(b.get('attempts') or 0) < ERROR_MAX_ATTEMPTS:
                last = parse_ts(b.get('last_attempt')) or now
                if hours_between(now, last) >= COLLISION_RETRY_H:
                    out.append(label)
        return out

    def series_gate(self, issue):
        """The coordinator's current limits on one campaign's PRs -> (per_day or None, families or None).

        `series-gate.json` beside the ledger, read at each use:
        {"13410": {"per_day": 2, "families": ["probas"], "why": "..."}}. No file, or no entry for the
        issue: no limit beyond DAILY_PRS. A file that cannot be read lifts nothing: (0, [])."""
        path = os.path.join(os.path.dirname(self.cfg['ledger']), SERIES_GATE_FILE)
        try:
            with open(path, encoding='utf-8-sig') as fh:
                entry = json.load(fh).get(str(issue)) or {}
            per_day, families = entry.get('per_day'), entry.get('families')
            return (None if per_day is None else int(per_day),
                    None if families is None else [str(f) for f in families])
        except FileNotFoundError:
            return None, None
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.say(f'series gate unreadable ({path}: {exc}): no campaign PR opens')
            return 0, []

    def series_family(self, issue, gid):
        """family_of(gid), or the longer sub-series the gate names that the grain id starts with.

        g22-ml-apprentissageparrenforcement-posttr is `ml` for family_of; a gate that opens
        `ml-apprentissageparrenforcement` opens it without opening the rest of ML."""
        if issue in SERIES_ISSUES:
            name = re.sub(r'^g\d+-', '', gid or '')
            for fam in sorted(self.series_gate(issue)[1] or [], key=len, reverse=True):
                if name == fam or name.startswith(fam + '-'):
                    return fam
        return family_of(gid)

    def series_closed(self, issue, gid):
        """Why the gate closes this grain's sub-series, or None. It bounds dispatch as well as PRs:
        a grain nobody may deliver is not worth a paid run."""
        if issue not in SERIES_ISSUES:
            return None
        families = self.series_gate(issue)[1]
        family = self.series_family(issue, gid)
        if families is None or family in families:
            return None
        return f'sub-series {family} is not open ({SERIES_GATE_FILE})'

    def series_wait(self, issue, family):
        """Why a campaign sub-series may not open a PR now, or None."""
        per_day, families = self.series_gate(issue)
        if families is not None and family not in families:
            return f'sub-series {family} is not open ({SERIES_GATE_FILE})'
        now = self.now()
        cap = daily_cap(now) if per_day is None else min(daily_cap(now), per_day)
        with self.ledger() as led:
            today = [b for b in led['batches'].values() if str(b.get('issue')) in SERIES_ISSUES
                     and str((b.get('pr') or {}).get('at') or '')[:10] == iso(now)[:10]]
        if len(today) >= cap:
            return f'{cap} campaign PR(s) already opened today' if cap else f'no campaign PR opens ({SERIES_GATE_FILE})'
        return None

    def plan_groups(self, grains, ready):
        """Relay groups: [(issue, family, [gid...])] - one per grain, or sub-series chunks of MAX_BATCH.

        A series campaign always batches. Elsewhere a family (issue, sub-series) batches as soon as one
        of its grains is under SMALL_DIFF lines: the small grain rides with its siblings (§A bis)."""
        small = {(str(grains[g]['issue']), self.series_family(str(grains[g]['issue']), g))
                 for g in ready if is_small(grains[g])}
        groups, buckets = [], {}
        for gid in ready:
            issue = str(grains[gid]['issue'])
            key = (issue, self.series_family(issue, gid))
            if issue not in SERIES_ISSUES and key not in small:
                groups.append((issue, None, [gid]))
                continue
            if key not in buckets:
                buckets[key] = []
                groups.append((issue, key[1], buckets[key]))
            buckets[key].append(gid)
        out = []
        for issue, fam, members in groups:
            for i in range(0, len(members), MAX_BATCH):
                out.append((issue, fam, members[i:i + MAX_BATCH]))
        return out

    def relay_log(self, name, text):
        d = os.path.join(self.cfg['relay_state'], 'logs')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f'{name}-{self.now().strftime("%Y%m%dT%H%M%SZ")}.log')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        return path

    def _relay(self, args, name):
        cmd = [sys.executable, self.cfg['relay_script'], *args]
        env = {**os.environ, 'PYTHONUTF8': '1', 'VIBE_RELAY_STATE': self.cfg['relay_state'],
               'VIBE_GH_LOGIN': self.cfg['gh_login']}
        rc, out, err = self.run(cmd, cwd=REPO_ROOT, timeout=RELAY_TIMEOUT_S, env=env)
        log = self.relay_log(name, f'$ {" ".join(cmd)}\nexit {rc}\n\n{out}\n--- stderr ---\n{err}')
        return rc, out + ('\n' + err if rc not in (0, 3, 4) else ''), log

    def second_reading(self, gids, grains):
        """The grains of a campaign batch whose readings another model has read on their head.

        The reviews missing are made here, by the local endpoint; when it is down, the grains wait untouched:
        nothing of a campaign opens unread. A grain it gave no usable answer on, pass after pass, is named, and
        so is one with uncommitted edits: a review is bound to a commit, which does not hold them."""
        loose = [g for g in gids if vibe_review.uncommitted(grains[g].get('head'))]
        for g in loose:
            why = 'uncommitted edits in its worktree, the second reading reads a commit: commit them or drop them'
            self.say(f'  {g}: HELD [content] {why}')
            with self.ledger() as led:
                self._set_verdict(led['grains'][g], 'HELD', 'content', why, grains[g].get('head'))
        gids = [g for g in gids if g not in loose]

        def missing():
            return [g for g in gids if not vibe_review.load_review(self.cfg['relay_state'], g, grains[g].get('head'))]
        todo = missing()
        if todo:
            self.say(f'  second reading of {", ".join(todo)} ...')
            rc, out, err = self.run([sys.executable, self.cfg['review_script'], *todo, '--ledger', self.cfg['ledger']],
                                    cwd=REPO_ROOT, timeout=REVIEW_TIMEOUT_S,
                                    env={**os.environ, 'PYTHONUTF8': '1', 'VIBE_RELAY_STATE': self.cfg['relay_state']})
            log = self.relay_log('review', f'exit {rc}\n\n{out}\n--- stderr ---\n{err}')
            unread = missing()
            if unread:
                self.say(f'  {", ".join(unread)}: waits, no second reading (exit {rc}, log {log})')
            for g in unread:
                rec = vibe_review.load_review(self.cfg['relay_state'], g, grains[g].get('head'), partial=True)
                if rec and int(rec.get('attempts') or 0) >= ERROR_MAX_ATTEMPTS:
                    why = (f'no usable second reading in {rec["attempts"]} attempts (vibe_review.py {g} --again): '
                           + '; '.join(f'{p.rsplit("/", 1)[-1]}: {w}' for p, w in rec['open'].items())[:400])
                    self.say(f'  {g}: HELD [content] {why}')
                    with self.ledger() as led:
                        self._set_verdict(led['grains'][g], 'HELD', 'content', why, grains[g].get('head'))
            return [g for g in gids if g not in unread]
        return list(gids)

    def _set_verdict(self, e, state, kind, why, head):
        e['verdict'] = {'state': state, 'kind': kind, 'reason': why, 'at': iso(self.now()), 'head': head,
                        'auto': True}
        if kind == 'gate':
            e['verdict']['gate'] = gate_kind(why)
        e['state'] = state

    def _record_pr(self, e, url, by):
        num = int(url.rstrip('/').rsplit('/', 1)[-1])
        e['pr'] = {'number': num, 'url': url, 'at': iso(self.now()), 'head': e.get('head'), 'state': 'OPEN',
                   'by': by}
        e.pop('verdict', None)
        e['state'] = 'PR_OPEN'
        return num

    def relay_grain(self, gid, issue, label=None, exclude=None, owners=None):
        """One grain through the relay -> state (PR_OPEN, BATCHED, HELD, ABANDONED)."""
        with self.ledger() as led:
            e = dict(led['grains'][gid])
        head, pfile = e.get('head'), e.get('payload_file')
        if not pfile or not os.path.exists(pfile):
            with self.ledger() as led:
                ent = led['grains'][gid]
                self._set_verdict(ent, 'HELD', 'error', 'payload file missing', head)
                ent['attempts'] = ERROR_MAX_ATTEMPTS
            self.say(f'  {gid}: HELD [error] payload file missing')
            return 'HELD'
        args = [gid, '--go', '--issue', issue, '--payload-file', pfile]
        if label:
            args += ['--series', label, '--allow-small']      # §A bis: a small grain joins its batch
        if exclude:
            args += ['--exclude', *exclude, '--exclude-note',
                     f'superseded by the later generation {", ".join(owners or [])}']
        if str(issue) in SERIES_ISSUES:
            args.append('--reviewed')                         # the relay refuses what no review of its head covers
        if head and e.get('numbers_checked') == head:
            args.append('--allow-unseen-numbers')             # checked by hand on this very head
        self.say(f'  {gid}: relaying head {str(head)[:12]}{" into batch " + label if label else ""} ...')
        rc, out, log = self._relay(args, gid)
        state, kind, why, url = classify_relay(rc, out)
        with self.ledger() as led:
            ent = led['grains'][gid]
            ent['last_attempt'] = iso(self.now())
            ent['attempts'] = int(ent.get('attempts') or 0) + 1
            ent['last_log'] = log
            measured = re.search(r'^== relayed diff: (\d+) lines', out, re.M)
            if measured:
                ent['measured'] = {'head': head, 'lines': int(measured.group(1))}
            ent.pop('dropped', None)
            ent.pop('left_to', None)
            if state in ('PR_OPEN', 'BATCHED') and lost_files(out):
                ent['dropped'] = lost_files(out)
            if state in ('PR_OPEN', 'BATCHED') and exclude:
                ent['left_to'] = {p: list(owners or []) for p in exclude}
            if state == 'PR_OPEN':
                self._record_pr(ent, url, 'land')
            elif state == 'BATCHED' and label:
                self._set_verdict(ent, 'BATCHED', 'batch', label, head)
                b = led['batches'].setdefault(label, {
                    'issue': issue, 'family': self.series_family(issue, gid), 'branch': f'wt/vibe-relay-series-{label}',
                    'created': iso(self.now()), 'state': 'LOCAL', 'grains': []})
                if gid not in b['grains']:
                    b['grains'].append(gid)
            else:
                if state == 'BATCHED':
                    state, kind, why = 'HELD', 'error', 'relay committed on a series branch without a batch label'
                self._set_verdict(ent, state, kind, why, head)
        self.say(f'  {gid}: {state}{" " + url if url else ""}{" [" + kind + "] " + why[:200] if kind else ""}'
                 f' (log {log})')
        return state

    def open_batch(self, label):
        """Open the sub-series PR of a committed batch -> 'PR_OPEN' or 'HELD'."""
        with self.ledger() as led:
            b = dict(led['batches'][label])
        rc, out, log = self._relay(['@open', '--series', label, '--go', '--issue', str(b['issue'])], f'open-{label}')
        state, kind, why, url = classify_relay(rc, out)
        if state not in ('PR_OPEN', 'HELD'):
            state, kind, why = 'HELD', 'error', f'@open returned {state}: {why}'
        with self.ledger() as led:
            bb = led['batches'][label]
            bb['attempts'] = int(bb.get('attempts') or 0) + 1
            bb['last_attempt'] = iso(self.now())
            bb['last_log'] = log
            if state == 'PR_OPEN':
                num = int(url.rstrip('/').rsplit('/', 1)[-1])
                bb['state'] = 'PR_OPEN'
                bb['pr'] = {'number': num, 'url': url, 'at': iso(self.now()), 'state': 'OPEN'}
                bb.pop('verdict', None)
                for gid in bb['grains']:
                    self._record_pr(led['grains'][gid], url, f'batch {label}')
            else:
                bb['state'] = 'HELD'
                bb['verdict'] = {'kind': kind, 'reason': why, 'at': iso(self.now())}
                for gid in bb['grains']:
                    ent = led['grains'][gid]
                    self._set_verdict(ent, 'HELD', 'batch', f'{label}: @open {kind}: {why}', ent.get('head'))
        self.say(f'  batch {label}: {state}{" " + url if url else ""}{" [" + kind + "] " + why[:200] if kind else ""}'
                 f' (log {log})')
        return state

    def gh_identity(self):
        rc, out, err = self.run(['gh', 'api', 'user', '--jq', '.login'], timeout=60)
        login = out.strip()
        if rc != 0 or login != self.cfg['gh_login']:
            return False, f'gh identity {login or "?"} (exit {rc}) is not {self.cfg["gh_login"]} {err.strip()[:160]}'
        return True, ''

    def cmd_land(self, max_n=3, budget_min=50, dry_run=False):
        t0 = self.clock()

        def spent():
            return (self.clock() - t0) / 60 > budget_min

        with self.land_lock() as got:
            if not got:
                self.say('LAND: another landing pass holds the lock - nothing to do')
                return 0
            with self.ledger() as led:
                self.reconcile(led, refresh_prs=True)
                parked = sorted({str(e.get('issue')) for e in led['grains'].values()
                                 if e.get('state') == 'HELD' and (e.get('verdict') or {}).get('kind') == 'campaign'
                                 and str(e.get('issue') or '').isdigit()})
            # campaigns parked on a qualification refusal are re-measured each pass (cached): a
            # requalified campaign puts its grains back in the landable set at the next reconcile
            if parked:
                for issue in parked:
                    self.qualify(issue)
                with self.ledger() as led:
                    self.reconcile(led)
            with self.ledger() as led:
                todo = self.candidates(led)
                landed = [g for g, e in led['grains'].items() if e.get('state') in ('BATCHED', 'PR_OPEN', 'MERGED')]
                grains = {g: dict(led['grains'][g]) for g in [*todo, *landed]}
                reopen = self.batches_to_open(led)
                series = {k: (str(b.get('issue')), b.get('family')) for k, b in led['batches'].items()
                          if str(b.get('issue')) in SERIES_ISSUES}
                self.say_stranded(led, 'LAND: ')
            self.say(f'LAND: {len(todo)} candidate grain(s), {len(reopen)} batch(es) to open')
            if not dry_run and (todo or reopen):
                ok, why = self.gh_identity()
                if not ok:
                    self.say(f'LAND STOPPED: {why}')
                    return 1
            opened = held = 0
            for label in reopen:
                if opened >= max_n or spent():
                    break
                wait = self.series_wait(*series[label]) if label in series else None
                if wait:
                    self.say(f'  batch {label}: waits, {wait}')
                    continue
                if dry_run:
                    self.say(f'  batch {label}: would open')
                    continue
                st = self.open_batch(label)
                opened += st == 'PR_OPEN'
                held += st != 'PR_OPEN'
            # 1. the newest generation of a notebook wins, whatever path each generation knew it under
            moves = vibe_rebase.Moves(lambda *c: self.git(self.cfg['runtime'], *c)[:2], TARGET_REF)
            for e in grains.values():
                e['files'] = [moves.resolve(p)[0] or p for p in e.get('files') or []]
                e['dropped'] = {moves.resolve(p)[0] or p: why for p, why in (e.get('dropped') or {}).items()}
            plan = supersede(grains, todo, landed)
            live = []
            for gid in todo:
                p = plan[gid]
                if p['by']:
                    # closed for good only by a merged PR: an open one may still be closed, a candidate refused
                    open_ = [o for o in p['owners'] if grains[o].get('state') != 'MERGED']
                    state, kind = ('HELD', 'covered') if open_ else ('ABANDONED', 'superseded')
                    why = (f'covered by the later generation {", ".join(open_)}, not merged yet' if open_ else
                           f'superseded by the later generation {p["by"]}') + f': {", ".join(p["taken"])}'
                    self.say(f'  {gid}: {state} {why}')
                    if not dry_run:
                        with self.ledger() as led:
                            ent = led['grains'][gid]
                            self._set_verdict(ent, state, kind, why, ent.get('head'))
                    continue
                live.append(gid)
            # 2. a campaign that does not qualify parks its grains (no relay, no count)
            ready, scoped = [], set()
            for gid in live:
                issue = str(grains[gid].get('issue') or '')
                verdict, reason = self.qualify(issue) if issue.isdigit() else ('instrument', 'no campaign issue')
                if verdict == 'scoped':
                    scoped.add(issue)   # other lanes hold claims: each relay group's paths decide below
                    verdict = 'ok'
                if verdict == 'campaign':
                    self.say(f'  {gid}: HELD campaign #{issue} - {reason[:160]}')
                    if not dry_run:
                        with self.ledger() as led:
                            ent = led['grains'][gid]
                            self._set_verdict(ent, 'HELD', 'campaign', reason, ent.get('head'))
                    continue
                if verdict == 'instrument':
                    self.say(f'LAND STOPPED: qualification of #{issue} not measurable - {reason}')
                    return 1
                ready.append(gid)
            # 3. relay: series campaigns by sub-series batch (one PR per batch), the others one PR per grain
            #    unless a grain under SMALL_DIFF puts its family in a batch (§A bis)
            now = self.now()
            stamp = now.strftime('%m%d%H%M')
            for n, (issue, fam, members) in enumerate(self.plan_groups(grains, ready)):
                if opened >= max_n:
                    self.say(f'LAND: {max_n} PR(s) opened - next pass continues')
                    break
                if spent():
                    self.say(f'LAND: budget {budget_min} min spent - next pass continues')
                    break
                # a family batched for one small grain: a lone grain of normal size still lands alone
                label = f'{fam}-{stamp}-{n}' if fam and (issue in SERIES_ISSUES or len(members) > 1) else None
                files = {f for g in members for f in grains[g].get('files') or []} - \
                    {f for g in members for f in plan[g]['taken']}
                oldest = max(self.age_h(grains[g], now) for g in members)
                sizes = [relay_lines(grains[g]) for g in members]
                why = None
                if fam and None not in sizes and sum(sizes) < SMALL_DIFF:
                    why = (f'§A bis: {fam} batch of {len(members)} grain(s), {sum(sizes)} diff line(s) < {SMALL_DIFF} '
                           f'- a PR under {SMALL_DIFF} lines does not open alone; waits for a sibling of its family')
                elif label and issue in SERIES_ISSUES and len(files) < MIN_BATCH_FILES and oldest < BATCH_WAIT_H:
                    why = (f'sub-series {fam}: {len(files)} notebook(s) < {MIN_BATCH_FILES} - waits for a sibling '
                           f'(lands alone after {BATCH_WAIT_H:g} h, oldest {oldest:.1f} h)')
                if why:
                    self.say(f'  {", ".join(members)}: HELD batch-wait - {why}')
                    if not dry_run:
                        with self.ledger() as led:
                            for g in members:
                                ent = led['grains'][g]
                                self._set_verdict(ent, 'HELD', 'batch-wait', why, ent.get('head'))
                    continue
                if issue in scoped:
                    verdict, why = self.claim_check(issue, sorted(files))
                    if verdict == 'instrument':
                        self.say(f'LAND STOPPED: claim check of #{issue} on {len(files)} file(s) not measurable - {why}')
                        return 1
                    busy = [g for g in members
                            if self.occupied & (set(grains[g].get('files') or []) - set(plan[g]['taken']))]
                    if verdict == 'grain' and busy and len(busy) < len(members):
                        # one occupied notebook holds its own grain, not its whole batch (#13410, 24/12:
                        # one canon PR on one file held 8 grains); the others are planned again next pass
                        self.say(f'  {", ".join(busy)}: HELD collision #{issue} - {why[:160]}')
                        self.say(f'  {", ".join(g for g in members if g not in busy)}: free, next pass')
                        if not dry_run:
                            with self.ledger() as led:
                                for g in busy:
                                    ent = led['grains'][g]
                                    self._set_verdict(ent, 'HELD', 'collision', why, ent.get('head'))
                        continue
                    if verdict != 'ok':
                        kind = 'campaign' if verdict == 'campaign' else 'collision'
                        self.say(f'  {", ".join(members)}: HELD {kind} #{issue} - {why[:160]}')
                        if not dry_run:
                            if kind == 'campaign':
                                self.record_qualification(issue, 'campaign', why)
                            with self.ledger() as led:
                                for g in members:
                                    ent = led['grains'][g]
                                    self._set_verdict(ent, 'HELD', kind, why, ent.get('head'))
                        continue
                wait = self.series_wait(issue, fam) if issue in SERIES_ISSUES else None
                if wait:
                    self.say(f'  #{issue} {fam}: waits, {wait}')
                    continue
                if dry_run:
                    self.say(f'  would relay #{issue} {"batch " + label if label else "grain"} '
                             f'({len(files)} file(s)): {", ".join(members)}')
                    continue
                if issue in SERIES_ISSUES:
                    read = self.second_reading(members, grains)
                    left = {f for g in read for f in grains[g].get('files') or []} - \
                        {f for g in read for f in plan[g]['taken']}
                    if len(read) < len(members) and len(left) < MIN_BATCH_FILES and oldest < BATCH_WAIT_H:
                        self.say(f'  {", ".join(read) or fam}: waits, {len(left)} notebook(s) read < {MIN_BATCH_FILES}')
                        continue
                    members = read
                batched = 0
                for gid in members:
                    p = plan[gid]
                    st = self.relay_grain(gid, issue, label=label, exclude=p['taken'] or None, owners=p['owners'])
                    opened += st == 'PR_OPEN'
                    batched += st == 'BATCHED'
                    held += st not in ('PR_OPEN', 'BATCHED')
                if label and batched:
                    st = self.open_batch(label)
                    opened += st == 'PR_OPEN'
                    held += st != 'PR_OPEN'
            with self.ledger() as led:
                self.say_to_repair(led, 'LAND: ')
            self.say(f'LAND: {opened} PR(s) opened, {held} verdict(s) recorded')
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('status')
    s.add_argument('--json', action='store_true')
    s.add_argument('--prs', action='store_true', help='refresh the state of recorded PRs (gh)')
    g = sub.add_parser('gate')
    g.add_argument('grain', nargs='?')
    g.add_argument('--wip', action='store_true')
    g.add_argument('--wip-limit', type=int, default=WIP_LIMIT)
    g.add_argument('--queue')
    v = sub.add_parser('verdict')
    v.add_argument('grain')
    v.add_argument('--state', required=True, choices=['held', 'abandoned', 'pr', 'reopen'])
    v.add_argument('--reason', default='')
    v.add_argument('--pr')
    v.add_argument('--numbers-checked', action='store_true')
    la = sub.add_parser('land')
    la.add_argument('--max', type=int, default=3, help='PRs opened per pass')
    la.add_argument('--budget-min', type=int, default=50)
    la.add_argument('--dry-run', action='store_true')
    for p in (s, g, v, la):
        p.add_argument('--ledger')
        p.add_argument('--epoch')
        # the feeder starts `land` detached and hidden: its output only survives in a file
        p.add_argument('--log', help='also append the output (and any traceback) to this file')
    a = ap.parse_args(argv)
    cfg = {k: getattr(a, k) for k in ('ledger', 'epoch') if getattr(a, k, None)}
    logf = None
    out = sys.stdout
    if a.log:
        os.makedirs(os.path.dirname(os.path.abspath(a.log)), exist_ok=True)
        logf = open(a.log, 'a', encoding='utf-8')
        out = _Tee(sys.stdout, logf)
        print(f'--- {iso(dt.datetime.now(UTC))} {a.cmd} pid {os.getpid()}', file=out)
    org = Landing(cfg, out=out)
    try:
        if a.cmd == 'status':
            return org.cmd_status(as_json=a.json, refresh_prs=a.prs)
        if a.cmd == 'gate':
            if a.wip:
                return org.cmd_gate_wip(a.wip_limit)
            if not a.grain:
                ap.error('gate needs a grain or --wip')
            return org.cmd_gate_grain(a.grain, a.queue)
        if a.cmd == 'verdict':
            return org.cmd_verdict(a.grain, a.state, a.reason, a.pr, a.numbers_checked)
        if a.cmd == 'land':
            return org.cmd_land(a.max, a.budget_min, a.dry_run)
    except RuntimeError as e:
        print(f'INSTRUMENT: {e}', file=out if logf else sys.stderr)
        return 1
    except Exception:
        if not logf:
            raise
        import traceback
        traceback.print_exc(file=out)
        return 1
    finally:
        if logf:
            logf.close()
    return 1


class _Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            try:
                s.write(data)
                s.flush()
            except (OSError, ValueError):
                pass        # a hidden detached process may have no usable stdout: the file still gets it
        return len(data)

    def flush(self):
        pass


if __name__ == '__main__':
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
