#!/usr/bin/env python3
"""Issue-claim guard — the "one command before you edit" of roo-extensions (#3676).

The dashboard-claim protocol (agent-claim-discipline.md v1.x) had three measured
defects, all inherited from the locus: (a) the per-workspace dashboard is a silo
-- the claim signal does not cross machines natively; (b) the intercom channel
is garbage-collected by auto-condensation at 92%, so a [CLAIMED] can vanish
during the "I decided to work on X" -> "I pushed" window; (c) body stamps mixed
local time and UTC. During the 2026-08-16 GDrive outage (PR #3155) the whole
claim organ went down with the dashboard -- CoursIA, whose claims live on the
GitHub issue, kept working (ADR 017).

This tool operationalises the worker side of ADR 017 (the locus change is in
.claude/rules/agent-claim-discipline.md v2.0):

  - **check** (default): before editing a file for work attached to issue #N, run
        python scripts/github/check_issue_claim.py N --agent myia-po-2026
    It reads the issue comments, reconstructs the claim state per machine, and
    exits 1 if ANOTHER machine holds an active (unreleased) claim -- do not
    start, pick elsewhere. Exit 0 means the way is clear (optionally: your own
    machine already claimed, you are resuming). The check precedes the EDIT,
    not the push.

  - **--stale-threshold HOURS** (check mode, default 24): treat OTHER machines'
    claims older than HOURS as STALE -- the guard no longer blocks on them, it
    prints a `STALE_CLAIM <machine> <age>h` warning instead. This unblocks work
    when a prior claimer died (killed session, re-image, exhausted credit)
    without a release. Age is the server `createdAt`, never the body. The new
    claimant MUST still post its own `[CLAIMED]`; a stale claim is not a silent
    bypass.

  - **--claim "<intention>"**: post a `[CLAIMED] <machine> -- <intention>`
    comment. GitHub server-stamps it UTC -- the body carries NO timestamp, so a
    local time wearing a `Z` suffix is impossible by construction.

  - **--release [--note "..."]**: post a `[RELEASED]` comment, closing the
    active claim of this machine on the issue. Posting `[DONE]` or `[RESULT]`
    on the issue at delivery closes the claim too.

The authoritative timestamp is the comment's server `createdAt`, NEVER a stamp
written in the body (ADR 017, decision 1).

Claim identity is the LANE id `machine[:workspace]` (#4114), e.g.
`myia-po-2026:roo-extensions` -- the machine token (`myia-ai-01`,
`myia-po-2023`..`2027`, `myia-web1`, `myia-web2`) plus an optional workspace
suffix, read from the marker line, never the comment author: agents post under
shared gh identities. The workspace defaults to the basename of the git
toplevel (`--workspace` overrides the suffix, `--agent` replaces the whole
id). A pre-#4114 claim carrying NO workspace is seen by a lane of the SAME
machine as a FOREIGN claim -- fail-closed with a `LEGACY_CLAIM` warning: two
lanes share one machine, only the workspace tells them apart. A `[CLAIMED]`
marker with NO identifiable machine at all is fail-CLOSED: it blocks as an
unowned claim and the guard prints the repair gesture (re-post with the lane
id), because silently ignoring a malformed lock is how collisions happen.

Markers are line-anchored, case-insensitive and decoration-tolerant
(`**[CLAIMED] x**`, `## [CLAIMED] x`, `- [CLAIMED] x` are all events): a marker
MENTIONED mid-sentence in prose is not (the claim template itself cites
`[RELEASED]` in instructions). A comment carrying several markers is legal only
across lines -- each line-anchored marker is its own event and walk order
applies ("last marker wins": a `[CLAIMED] m1` followed on a LATER LINE by
`[RELEASED] m1` reduces to released).

Limitation (documented, same as the CoursIA organ): claim state is
comment-based. A merged PR referencing the issue is not auto-detected as a
release -- post `--release` (or `[DONE]`) when the PR lands.

SCOPED CLAIMS (#5109, maintainer sign-off 2026-12-10). An issue can carry
parallel volets (an EPIC of disjoint deliverables); a whole-issue lock
serialised work that nothing connects. `--volet SLUG` gives a claim the key
`<issue>#<volet>`:

  - the marker line carries the volet token -- `[CLAIMED] <lane> volet:<slug>
    -- <intention>`, `[RELEASED] <lane> volet:<slug>` -- so the ledger stays
    comment-based and the volet travels with the marker, like the lane.
  - a scoped claim conflicts ONLY with another claim on the same volet
    (case-insensitive slug); claims on disjoint volets never block each other.
  - a WHOLE-issue claim (no volet token) keeps full force: it blocks every
    volet, and it supersedes that lane's own scoped claims.
  - a close WITHOUT a volet (`[RELEASED] <lane>`, `[DONE]`, `[RESULT]`)
    releases all of that lane's volets; a volet close releases only that
    volet and never closes a whole-issue claim (fail-closed).
  - without `--volet` the guard keeps the conservative whole-issue view: a
    scoped foreign claim reads as a lane claim and blocks. Never fail-open.
    That view is projected from the scoped state (`reduce_claims` derives
    from `reduce_scoped_claims`): a lane is active while ANY of its volets is
    active, released only when ALL are -- a volet close never frees the lane
    (review ai-01 10/12: the 3-tuple projection dropped the volet and read the
    grain FREE after `[RELEASED] lane volet:pt1` while pt2 was still claimed).
  - pre-#5109 claims have no volet token: they are whole-issue claims, which
    is exactly how they were written.

The picker (pick_idle_grain.py) consumes `scan_comment_events` (3-tuple
projection, for its served/reopen fold) and `reduce_claims`, the whole-issue
view, so a grain claimed only on one volet still reads as taken there --
deliberate, and unchanged by the review fix above.

Exit codes: 0 ok / 1 blocked (other machine holds active claim, unowned claim,
or issue closed) / 2 io-or-gh error, which INCLUDES "the repo could not be
determined" -- a lookup that failed, or a number that is an issue in neither
repo / 3 repo ambiguity (#3768: the number is an issue in BOTH repos and --repo
was not given -- the guard refuses to guess) / 65 a claim or a release is
refused because the active gh account is hidden on GitHub (#5494: GET
/users/<login> without a token answers 404 -- what it posts is invisible to the
other lanes; nothing was posted; GH_AS_ALLOW_HIDDEN=1 forces).

Exit 3 is reserved for a question that WAS answered and whose answer is
ambiguous. A lookup that never happened is an io error (2), not an ambiguity:
reporting an outage as an ambiguity would send the operator hunting for a
collision that does not exist.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_REPO = "jsboige/roo-extensions"
SUBMODULE_REPO = "jsboige/jsboige-mcp-servers"
KNOWN_REPOS = (DEFAULT_REPO, SUBMODULE_REPO)

# Hidden-account guard (#5494, decision 8003220179).
HIDDEN_ACCOUNT_EXIT = 65
USERS_URL = "https://api.github.com/users/{login}"
DEFAULT_SHOWN_ACCOUNT = "jsboige"
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?$")

# The ONE failure `gh api` reports that actually means "this number is not here".
# Every other non-zero exit (403 secondary limit, auth, network) means the lookup
# did not happen -- see classify_number.
#
# Matched on the HTTP code alone, never on the prose: `gh api` always renders an
# API error as "... (HTTP NNN)", while "not found" appears in plenty of messages
# that are NOT a 404 -- including this module's own "gh could not be launched"
# when the OS strerror happens to contain it. Sniffing prose for a status code
# re-opens the fail-open this guard exists to close.
NOT_FOUND_RE = re.compile(r"HTTP 404")

# `_gh_exec` returncode when gh could not be launched at all. Distinct from any
# exit code gh itself can return, so it never has to be recognised from prose.
GH_UNRUNNABLE = -1

# --- markers -----------------------------------------------------------------

# A comment line is a claim EVENT only if it STARTS with one of these bracketed
# markers, after optional markdown decoration (header hashes, list dash, bold,
# inline-code backticks -- #3826: a release comment whose marker is wrapped in
# backticks must still close the claim).
# Line-anchored: a marker mentioned mid-sentence is prose, not an event.
#
# ACCEPTED RESIDUAL (#3878 follow-up): a backticked marker that starts a line
# of its own inside a QUOTATION (a fenced example block, or a quoted reply
# where the quote marker was stripped and the line rejoins column 0) is
# indistinguishable from a real event -- the line anchor cannot see quoting
# context. Mitigations, layered:
#   - #4818: a comment carrying SEVERAL markers is an enumeration/status block;
#     its backticked markers are CITATIONS, dropped by scan_comment_events
#     (bare markers in the same comment still count -- worker protocol #4000).
#   - the lane token still has to resolve (extract_lane), so a quote naming no
#     machine stays inert.
# A SINGLE backticked marker keeps full event semantics (#3826: a release
# comment whose marker is wrapped in backticks must still close the claim).
MARKER_RE = re.compile(
    r"(?im)^#{0,6}\s*[-*]?\s*(?P<deco>[*/`]{0,2})\["
    r"(?P<marker>CLAIMED|RELEASED|RESULT|DONE|CANCELLED|ABANDONED|DELIVERED)"
    r"\]",
)

# Opening / closing semantics for the reducer. RESULT closes as well as DONE:
# the worker protocol delivers as "[CLAIMED] by ..." then "[RESULT] ..." --
# a delivery that does not release its own lock is a 24h false-block
# (reproduced on live stock #3626 during the #3680 review).
OPEN_MARKERS = {"CLAIMED"}
CLOSE_MARKERS = {"RELEASED", "RESULT", "DONE", "CANCELLED", "ABANDONED", "DELIVERED"}

# Lane identity token (#4114): machine + optional ":workspace" suffix. Read
# from the marker LINE (first match), not the whole body -- a repair comment
# may quote another lane's marker in prose below its own. The machine part is
# lowercased; the workspace keeps its written case (display only -- every
# comparison is case-insensitive). The workspace accepts letters of any alphabet, as
# check_lane_signature.py does (#5383): cut at the first accent, `LivresAgités` read as
# `LivresAgit` and the lane took its own claim for another lane's.
LANE_RE = re.compile(
    r"\b(?P<machine>myia-(?:ai|po|web)[a-z0-9-]*)"
    r"(?::(?P<workspace>(?:[^\W\d_]|[0-9._-])+))?",
    re.IGNORECASE,
)

# Volet token (#5109): "volet:<slug>" on the marker line. The slug is written
# in the claim body as its human key; identity comparisons are case-insensitive
# and the FIRST token on the line names the claim (same rule as the lane).
VOLET_RE = re.compile(
    r"\bvolet[ \t]*:[ \t]*(?P<volet>[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
# A posted volet must be usable in the marker line: no spaces, no brackets, no
# newline. Refused before any gh call -- a mangled token would split the claim
# from its own lock.
VOLET_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


# --- pure helpers ------------------------------------------------------------


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso_utc(raw: str) -> datetime:
    """Parse a GitHub server `createdAt` (ISO 8601, UTC) into an aware datetime."""
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:  # defensive: server stamps are always tz-aware
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def extract_lane(line: str) -> str | None:
    """First lane id on the marker line: "machine" or "machine:workspace".

    Machine part lowercased, workspace kept as written (#4114). None when no
    machine token resolves.
    """
    match = LANE_RE.search(line)
    if not match:
        return None
    machine = match.group("machine").lower()
    workspace = match.group("workspace")
    return f"{machine}:{workspace}" if workspace else machine


def extract_volet(line: str) -> str | None:
    """First volet slug on the marker line, as written (#5109).

    None when the line carries no volet token (whole-issue claim). The slug
    keeps its written case for display; comparisons are case-insensitive.
    """
    match = VOLET_RE.search(line)
    if not match:
        return None
    return match.group("volet")


def scan_scoped_events(body: str):
    """Yield (marker_upper, lane_or_None, line, volet_or_None) per marker (#5109).

    Same line-anchored, decoration-tolerant, #4818 citation rules as
    scan_comment_events -- which is now the 3-tuple projection of this scan
    (pick_idle_grain.py unpacks it as (marker, lane, line)).
    """
    events = []
    for line in body.splitlines():
        match = MARKER_RE.search(line)
        if match:
            quoted = "`" in match.group("deco")
            events.append(
                (
                    match.group("marker").upper(),
                    extract_lane(line),
                    line.strip(),
                    extract_volet(line),
                    quoted,
                )
            )
    if len(events) > 1:
        events = [event for event in events if not event[4]]
    for marker, lane, line, volet, _quoted in events:
        yield marker, lane, line, volet


def scan_comment_events(body: str):
    """Yield (marker_upper, lane_or_None, line) for every line-anchored marker.

    Ordered top-to-bottom as written -- the reducer applies them in that order
    per lane ("last marker wins").

    #4818: a comment listing SEVERAL markers is an enumeration/status block
    (e.g. "- `[CLAIMED]` **lane** at 08:31Z" per lane). Its backticked markers
    are citations, not events: when the comment holds more than one marker,
    backticked ones are dropped and only bare markers survive (worker protocol
    #4000 posts RESULT then CLAIMED bare in one body). A SINGLE backticked
    marker keeps full event semantics (#3826 release comments).

    #5109: whole-issue projection of scan_scoped_events -- the volet is read
    on the line and dropped here, never guessed from the body.
    """
    for marker, lane, line, _volet in scan_scoped_events(body):
        yield marker, lane, line


def reduce_claims(comments):
    """Reconstruct the WHOLE-ISSUE claim state from issue comments.

    `comments`: iterable of dicts with `body` (str) and `createdAt` (ISO str),
    in ANY order -- they are sorted by server `createdAt` (stable) first.

    Returns dict lane -> {'state': 'active'|'released', 'since': datetime,
    'line': str} where lane is "machine" or "machine:workspace" (#4114).
    Unowned markers (no machine on the line) aggregate under the sentinel key
    ``None``: fail-closed, they block everyone but their own (nonexistent)
    owner.

    #5109: derived from reduce_scoped_claims, NEVER from the 3-tuple
    projection of scan_scoped_events -- that dropped the volet, so
    `[RELEASED] lane volet:pt1` was applied as a whole-lane close while pt2
    was still claimed (review ai-01, 10/12: a third lane reading the default
    no-`--volet` path, and pick_idle_grain.py, saw the grain FREE). A lane is
    'active' if ANY of its (lane, volet) entries is active, 'since' being the
    MOST RECENT active one: freshness of the whole-issue claim is the freshness
    of its freshest live volet, never of its oldest one (review ai-01, 10/12,
    second pass: the earliest timestamp let a 30 h volet mask a 1 h one, so
    `classify` aged the lane past the threshold and the whole-issue path --
    default guard and picker -- reported the grain available while a volet was
    freshly claimed). It is 'released' only when every entry of the lane is
    released.
    """
    scoped = reduce_scoped_claims(comments)
    state: dict = {}
    for (lane, _volet), entry in scoped.items():
        current = state.get(lane)
        if current is None:
            state[lane] = {
                "state": entry["state"],
                "since": entry["since"],
                "line": entry["line"],
            }
            continue
        if entry["state"] == "active":
            if current["state"] != "active" or entry["since"] > current["since"]:
                # active wins over released; among active, the MOST RECENT one
                # (#5109, review ai-01 10/12 second pass): stale-ness must be
                # judged on the freshest live volet. Keeping the earliest let
                # an old volet age the whole lane past the threshold while a
                # fresh volet was live -- a fail-open on the whole-issue path.
                current["state"] = "active"
                current["since"] = entry["since"]
                current["line"] = entry["line"]
        elif current["state"] != "active" and entry["since"] >= current["since"]:
            # every entry released: representative = most recent one
            current["since"] = entry["since"]
            current["line"] = entry["line"]
    return state


def reduce_scoped_claims(comments):
    """Reconstruct the volet-scoped claim state (#5109).

    `comments`: same shape as reduce_claims. Returns dict keyed
    (lane, volet_or_None) -> {'state', 'since', 'line', 'volet'}.

    Rules (maintainer sign-off 2026-12-10):
      - open with volet v   : (lane, v) active
      - open without volet  : (lane, None) active AND supersedes that lane's
                              own scoped claims (whole-issue lock)
      - close with volet v  : releases (lane, v) only -- never a whole claim
      - close without volet : releases every entry of that lane
      - unowned marker      : sentinel (None, None), whole-issue, fail-closed
        -- a claim nobody owns cannot be attributed to a volet.
    """
    ordered = sorted(comments, key=lambda c: c.get("createdAt", ""))
    state: dict = {}

    def _lane_keys(lane):
        # entries of THIS lane, matched case-insensitively (keys keep written
        # case; a same-lane close must not miss on case drift)
        return [
            k for k in state if k[0] is not None and _same_lane(k[0], lane)
        ]

    for comment in ordered:
        since = parse_iso_utc(comment["createdAt"])
        for marker, lane, line, volet in scan_scoped_events(
            comment.get("body", "")
        ):
            if marker in OPEN_MARKERS:
                if lane is None:
                    state[(None, None)] = {
                        "state": "active",
                        "since": since,
                        "line": line,
                        "volet": None,
                    }
                    continue
                if volet is None:
                    for key in _lane_keys(lane):
                        del state[key]
                else:
                    for key in _lane_keys(lane):
                        if key[1] is not None and key[1].lower() == volet.lower():
                            del state[key]
                state[(lane, volet)] = {
                    "state": "active",
                    "since": since,
                    "line": line,
                    "volet": volet,
                }
            elif marker in CLOSE_MARKERS:
                if lane is None:
                    entry = state.get((None, None))
                    if entry is not None:
                        entry["state"] = "released"
                        entry["line"] = line
                    continue
                keys = _lane_keys(lane)
                if volet is not None:
                    keys = [
                        k
                        for k in keys
                        if k[1] is not None and k[1].lower() == volet.lower()
                    ]
                for key in keys:
                    entry = state.get(key)
                    if entry is not None:
                        entry["state"] = "released"
                        entry["line"] = line
    return state


def _same_lane(claim_lane: str, agent: str) -> bool:
    """Case-insensitive lane equality (workspace case is display-only)."""
    return claim_lane.lower() == agent.lower()


def _legacy_same_machine(claim_lane: str, agent: str) -> bool:
    """Same machine, one side without a workspace suffix (#4114).

    A pre-#4114 claim ("myia-po-2026") seen by "myia-po-2026:roo-extensions"
    -- or the converse. Both sides lane-less is plain equality (handled by
    _same_lane); this predicate catches only the half-migrated shape.
    """
    claim_machine, _, claim_ws = claim_lane.partition(":")
    agent_machine, _, agent_ws = agent.partition(":")
    return claim_machine.lower() == agent_machine.lower() and (
        not claim_ws or not agent_ws
    )


def classify(state, agent, threshold_hours, now=None):
    """Classify claims for the checking agent. Returns (blocking, warnings, notes).

    Identity is the lane id "machine[:workspace]" (#4114): the agent resumes
    only its OWN lane's claim. A different machine, or the same machine with
    a different workspace, is FOREIGN (blocks while fresh, STALE past the
    threshold). A claim without a workspace seen from a lane of the same
    machine is LEGACY: fail-closed -- it blocks while fresh, with a
    LEGACY_CLAIM warning naming the repair gesture.

    blocking : list of (lane, age_hours, line) -- OTHER active claims within
               the staleness threshold (plus the unowned sentinel, always).
    warnings : list of strings (STALE_CLAIM ... / LEGACY_CLAIM ...).
    notes    : list of strings (own-claim status).
    """
    now = now or now_utc()
    threshold = threshold_hours
    blocking, warnings, notes = [], [], []
    for lane, entry in state.items():
        if entry["state"] != "active":
            continue
        age = (now - entry["since"]).total_seconds() / 3600.0
        label = lane if lane else "<UNOWNED -- repair the marker>"
        if lane is None:
            # Fail-closed: an active claim nobody owns blocks every claimant.
            blocking.append((label, age, entry["line"]))
            continue
        if _same_lane(lane, agent):
            notes.append(
                f"own claim active since {entry['since'].isoformat()} "
                f"({age:.1f}h) -- resuming"
            )
            continue
        if _legacy_same_machine(lane, agent):
            warnings.append(
                f"LEGACY_CLAIM {lane} -- claim without workspace on this "
                "machine; treated as FOREIGN (fail-closed, #4114); repair: "
                "its owner re-posts with its lane id, or wait out the "
                "staleness threshold"
            )
        if age > threshold:
            warnings.append(
                f"STALE_CLAIM {lane} {age:.1f}h (> {threshold}h) -- not blocking; "
                "you MUST still post your own [CLAIMED]"
            )
        else:
            blocking.append((label, age, entry["line"]))
    return blocking, warnings, notes


def classify_volet(state, agent, threshold_hours, volet, now=None):
    """Classify volet-scoped claims for the checking agent (#5109).

    `state`: (lane, volet_or_None)-keyed dict from reduce_scoped_claims.
    `volet`: the slug the caller is looking at (`--volet`).

    Returns (blocking, warnings, notes); blocking entries are
    (lane_label, volet_or_None, age_hours, line) -- the volet so the caller
    can render the claim key `<issue>#<volet>`.

    Conflict rules: a scoped claim conflicts only with the SAME volet
    (case-insensitive); a whole-issue claim (no volet) conflicts with every
    volet; disjoint volets are invisible to each other -- they never block
    and never warn. Unowned markers stay whole-issue fail-closed.
    """
    now = now or now_utc()
    threshold = threshold_hours
    blocking, warnings, notes = [], [], []
    want = volet.lower()
    for (lane, entry_volet), entry in state.items():
        if entry["state"] != "active":
            continue
        age = (now - entry["since"]).total_seconds() / 3600.0
        if lane is None:
            blocking.append(("<UNOWNED -- repair the marker>", None, age, entry["line"]))
            continue
        scoped = entry_volet is not None
        same_volet = scoped and entry_volet.lower() == want
        if _same_lane(lane, agent):
            if scoped and not same_volet:
                notes.append(
                    f"own claim on volet {entry_volet} (disjoint from {volet}) "
                    "-- not resumed"
                )
            else:
                notes.append(
                    f"own claim active since {entry['since'].isoformat()} "
                    f"({age:.1f}h) -- resuming"
                )
            continue
        if scoped and not same_volet:
            # Disjoint volet: parallel work by design, not state to report.
            continue
        if _legacy_same_machine(lane, agent):
            warnings.append(
                f"LEGACY_CLAIM {lane} -- claim without workspace on this "
                "machine; treated as FOREIGN (fail-closed, #4114); repair: "
                "its owner re-posts with its lane id, or wait out the "
                "staleness threshold"
            )
        if age > threshold:
            warnings.append(
                f"STALE_CLAIM {lane} {age:.1f}h (> {threshold}h) -- not blocking; "
                "you MUST still post your own [CLAIMED]"
            )
        else:
            blocking.append((lane, entry_volet, age, entry["line"]))
    return blocking, warnings, notes


# --- gh IO -------------------------------------------------------------------

def _gh_exec(args):
    """The single seam every gh invocation goes through.

    Returns `(returncode, stdout, stderr)` instead of raising, so a caller can
    tell a PROVEN 404 from a lookup that never happened. Tests patch this.

    An unrunnable `gh` (absent from PATH, not executable) is reported the same
    way rather than raised: letting OSError escape produced a traceback and
    exit 1 -- which this tool's contract defines as "another machine holds the
    claim". A cron worker with a broken PATH would read an environment failure
    as a concurrent lock and quietly route elsewhere. Same shape as the exit-3
    confusion this organ was just fixed for: never let a failure to measure
    borrow the exit code of a measured verdict.
    """
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as err:
        return GH_UNRUNNABLE, "", f"gh could not be launched: {err}"
    return proc.returncode, proc.stdout, proc.stderr


def run_gh(args, check=True):
    """Run a gh command, return stdout. Raises RuntimeError with stderr on failure."""
    code, out, err = _gh_exec(args)
    if check and code != 0:
        raise RuntimeError(
            f"gh {' '.join(args)} failed (exit {code}): "
            f"{err.strip() or out.strip()}"
        )
    return out


# --- hidden-account guard (#5494, decision 8003220179) -----------------------
# What a HIDDEN gh account posts is invisible to the other lanes: a claim posted
# under it is a lock nobody sees. Before --claim / --release posts, the active
# account is asked about with ONE request WITHOUT a token on /users/<login>.


def users_url_path(login: str) -> str:
    """A login as the URL segment of /users/<login>: [ and ] percent-encoded."""
    return urllib.parse.quote(login, safe="")


def _users_status_unauthenticated(login: str) -> str | None:
    """HTTP status of GET /users/<login> WITHOUT a token, or None if it did not answer.

    200 = GitHub shows the account, 404 = GitHub hides it. No Authorization header
    is ever set: the question is about the ACCOUNT, and an authenticated request
    answers about the token. Any failure (no network, bad URL, unreadable answer)
    is None: the caller then warns and lets the post run.
    """
    request = urllib.request.Request(
        USERS_URL.format(login=users_url_path(login)),
        headers={"User-Agent": "check-issue-claim", "Accept": "application/vnd.github+json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return str(response.status)
    except urllib.error.HTTPError as err:
        err.close()  # an HTTPError holds the response: left open, Python >= 3.13 warns on stderr
        return str(err.code)
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return None


def _active_gh_login() -> str | None:
    """The login GitHub resolves the active gh token to, or None when unreadable."""
    code, out, _err = _gh_exec(["api", "user", "--jq", ".login"])
    if code != 0:
        return None
    return out.strip() or None


def hidden_account_refusal() -> str | None:
    """The refusal to print on stderr before `HIDDEN_ACCOUNT_EXIT`, or None.

    None means "post": the account is shown, or the question could not be
    answered (then ONE `warning:` line is already on stderr), or
    GH_AS_ALLOW_HIDDEN=1 forces. The refusal names an account that is shown when
    one was measured the same way (GH_AS_SHOWN_ACCOUNT, jsboige by default); a
    [bot] login gets none named. Check mode is a read and never calls this.
    """
    if os.environ.get("GH_AS_ALLOW_HIDDEN") == "1":
        return None
    login = _active_gh_login()
    if not login:
        print(
            "warning: could not tell which gh account is active (gh api user failed); "
            "posting anyway",
            file=sys.stderr,
        )
        return None
    status = _users_status_unauthenticated(login)
    if status == "200":
        return None
    if status != "404":
        answered = status or "000"
        print(
            f"warning: could not tell whether the active gh account '{login}' is shown on "
            f"GitHub (GET /users/{users_url_path(login)} without a token answered "
            f"'{answered}'); posting anyway",
            file=sys.stderr,
        )
        return None
    message = (
        f"[check-issue-claim] REFUSED ({HIDDEN_ACCOUNT_EXIT}): the active gh account "
        f"'{login}' is hidden on GitHub (GET /users/{users_url_path(login)} without a "
        "token answered 404): what it posts is invisible to the other lanes, so a claim "
        "posted under it is a lock nobody sees. Nothing was posted."
    )
    if login.endswith("[bot]"):
        # The login is an application: "post under another account" names nothing useful.
        return f"{message} GH_AS_ALLOW_HIDDEN=1 forces."
    shown = os.environ.get("GH_AS_SHOWN_ACCOUNT") or DEFAULT_SHOWN_ACCOUNT
    if not LOGIN_RE.match(shown):
        return (
            f"{message} Post under an account that is shown instead (none measured: "
            "GH_AS_SHOWN_ACCOUNT is not a GitHub login). GH_AS_ALLOW_HIDDEN=1 forces."
        )
    if _users_status_unauthenticated(shown) == "200":
        return (
            f"{message} Post under an account that is shown instead, e.g. '{shown}' "
            f"(GET /users/{users_url_path(shown)} without a token answered 200). "
            "GH_AS_ALLOW_HIDDEN=1 forces."
        )
    return (
        f"{message} Post under an account that is shown instead (none measured: "
        f"GET /users/{users_url_path(shown)} without a token did not answer 200). "
        "GH_AS_ALLOW_HIDDEN=1 forces."
    )


def classify_number(number: str, repo: str) -> str:
    """Is `number` an ISSUE, a PULL REQUEST, absent, or UNMEASURED in `repo`?

    Issues and PRs share ONE numbering space per repo, and `gh issue view` renders
    a PR without complaint. The discriminant is the `pull_request` key of the REST
    payload (#3768): #980 was a MERGED PR in the parent and an OPEN issue in the
    submodule, so reading the parent produced a sincere -- and false --
    "BLOCKED: issue #980 is MERGED", skipping a grain nobody had claimed.

    Returns "issue", "pr", "absent" (a 404 the server actually returned) or
    "error" (the question was never answered: 403 secondary limit, auth, network).
    That last value is the whole point of this function's contract. Folding a
    failed lookup into "absent" is fail-OPEN: `resolve_repo` would then see a
    single candidate and silently resolve to the repo that happened to answer,
    writing `--claim` on the wrong repo's ticket. "The instrument returned
    nothing" is never "there is nothing".
    """
    code, out, err = _gh_exec(
        [
            "api",
            f"repos/{repo}/issues/{number}",
            "--jq",
            'if .pull_request then "pr" else "issue" end',
        ]
    )
    if code == 0:
        kind = out.strip()
        return kind if kind in ("issue", "pr") else "error"
    if code == GH_UNRUNNABLE:
        return "error"
    return "absent" if NOT_FOUND_RE.search(f"{err}\n{out}") else "error"


def resolve_repo(number: str):
    """Pick the repo carrying issue `number` when --repo was NOT given.

    Returns `(repo, note, 0)` on a unique match, or `(None, message, code)` with
    the exit code the caller must use: 2 when the question could not be ANSWERED
    (a lookup failed, or the number is an issue in neither repo), 3 when it was
    answered and the answer is genuinely ambiguous.

    Fail-closed by construction, and that includes PARTIAL failure: if either
    repo could not be read, the guard refuses instead of resolving to the one
    that answered. A wrong pick does not merely skip a grain -- it makes
    `--claim` write the lock on the WRONG repo's issue, leaving the real grain
    unlocked while polluting an unrelated one. Since the fleet meets GitHub's
    secondary rate limit at active hours, "one repo did not answer" is an
    ordinary condition here, not an exotic one.

    PRECONDITION: the caller's token must reach BOTH repos. GitHub answers 404
    -- not 403 -- for a private repo the token cannot see, so a seat without
    submodule access reads every submodule issue as genuinely absent and
    resolves to the parent. That is indistinguishable from a real absence at
    the protocol level; it is a fleet-configuration invariant, not something
    this function can detect. Pass --repo explicitly from such a seat.
    """
    kinds = {repo: classify_number(number, repo) for repo in KNOWN_REPOS}

    unmeasured = [repo for repo, kind in kinds.items() if kind == "error"]
    if unmeasured:
        return None, (
            f"error: cannot tell where #{number} lives -- the lookup FAILED in "
            f"{', '.join(unmeasured)}.\n"
            "       That is a measurement failure, not an absence (403 secondary\n"
            "       limit, auth, network). Pass --repo explicitly, or retry."
        ), 2

    candidates = [repo for repo, kind in kinds.items() if kind == "issue"]
    if len(candidates) == 1:
        other = next(r for r in KNOWN_REPOS if r != candidates[0])
        note = ""
        if kinds[other] == "pr":
            note = (
                f"note: #{number} is a PULL REQUEST in {other}; resolved to "
                f"{candidates[0]} (the #3768 trap)"
            )
        return candidates[0], note, 0
    if not candidates:
        detail = ", ".join(f"{r}={k}" for r, k in kinds.items())
        return None, (
            f"error: #{number} is an issue in neither known repo ({detail}).\n"
            "       Pass --repo explicitly if it lives somewhere else."
        ), 2
    return None, (
        f"AMBIGUOUS: #{number} is a numbering collision -- it is an issue in\n"
        "           BOTH repos, and guessing would lock the wrong one. Re-run with:\n"
        f"             --repo {DEFAULT_REPO}\n"
        f"             --repo {SUBMODULE_REPO}"
    ), 3


def fetch_issue(issue_number: str, repo: str):
    """Fetch issue state + comments as a dict. Raises RuntimeError on gh failure.

    REST-native (#4604 doctrine, #4150 grain 1): `gh api repos/...` runs on
    the core budget, which the fleet's GraphQL fragmentation never touches.
    This tool is the hottest claim path -- every pre-edit check and every
    --claim used to pay one GraphQL call (`gh issue view --json`, the #3899
    primary), precisely the budget that dies at active hours, when collisions
    matter most. The GraphQL leg and its quota-error fallback (#3899) are
    gone; if REST itself fails or is limited, `run_gh` raises and the caller
    exits 2 -- the fail-closed contract is unchanged.

    The REST comments endpoint is paginated; with `--paginate --jq` gh emits
    one compact JSON object per line across pages, which is parsed line-wise.
    Field names are mapped to the shape reduce_claims expects (`createdAt`).
    """
    state = json.loads(
        run_gh(
            ["api", f"repos/{repo}/issues/{issue_number}", "--jq", "{state: .state}"]
        )
    )
    comments_raw = run_gh(
        [
            "api",
            f"repos/{repo}/issues/{issue_number}/comments",
            "--paginate",
            "--jq",
            ".[] | {createdAt: .created_at, body: .body}",
        ]
    )
    comments = [
        json.loads(line) for line in comments_raw.splitlines() if line.strip()
    ]
    # REST serves open/closed in lower case; main() compares "OPEN" (#3909).
    return {"state": state["state"].upper(), "comments": comments}


def post_comment(issue_number: str, repo: str, body: str) -> None:
    """Post a comment over REST (#4604 doctrine, #4150 grain 1).

    The write leg used to go through `gh issue comment` (GraphQL) with a REST
    fallback (#4155): during a fleet quota window a lane could READ the
    verdict yet not TAKE the lock -- measured 2026-10-09, a bare check
    answered CLEAR while `--claim` died, leaving the collision guard silently
    disarmed exactly when the fleet was most active. REST-native removes the
    GraphQL leg entirely: the POST runs on the core budget (same as the read
    leg), and any failure surfaces as-is -- fail-closed, no silent no-op
    claim.

    A double post cannot corrupt the ledger: the comment carries the SAME
    marker for the SAME lane, and the reducer is last-marker-wins per lane.
    """
    run_gh(
        [
            "api",
            "--method",
            "POST",
            f"repos/{repo}/issues/{issue_number}/comments",
            "-f",
            f"body={body}",
        ]
    )


# --- main ---------------------------------------------------------------------


def _evaluate(issue_number, comments, agent, threshold_hours, volet=None):
    """Shared guard for check mode and --claim (#4818, #5109 aware).

    Returns (blocked_lines, warnings, notes, unowned):
      blocked_lines -- ready-to-print BLOCKED lines; empty means clear;
      unowned       -- True when an unowned marker is among the blockers
                       (the only case where the repair hint applies).
    """
    if volet is None:
        state = reduce_claims(comments)
        blocking, warnings, notes = classify(state, agent, threshold_hours)
        lines = [
            f"BLOCKED: active claim by {lane} ({age:.1f}h) -- {line}"
            for lane, age, line in blocking
        ]
        unowned = any(str(lane).startswith("<UNOWNED") for lane, _, _ in blocking)
        return lines, warnings, notes, unowned

    state = reduce_scoped_claims(comments)
    blocking, warnings, notes = classify_volet(
        state, agent, threshold_hours, volet
    )
    lines = []
    for lane, entry_volet, age, line in blocking:
        where = (
            f"#{issue_number}#{entry_volet}"
            if entry_volet
            else f"#{issue_number} (whole issue)"
        )
        lines.append(
            f"BLOCKED: active claim by {lane} on {where} ({age:.1f}h) -- {line}"
        )
    unowned = any(str(lane).startswith("<UNOWNED") for lane, _, _, _ in blocking)
    return lines, warnings, notes, unowned


def _resolve_gitfile_toplevel(gitfile: Path) -> Path | None:
    """Main-checkout toplevel from a linked worktree's `.git` file (#4122).

    The file holds `gitdir: <main>/.git/worktrees/<name>`; stripping the
    `worktrees/<name>` tail reaches the common `.git` dir, whose parent is
    the main toplevel. A pointer without a worktrees segment (submodule:
    `.git/modules/<name>`) or an unreadable file returns None -- the caller
    keeps walking instead of guessing.
    """
    try:
        text = gitfile.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    gitdir = Path(text[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = (gitfile.parent / gitdir).resolve()
    parts = gitdir.parts
    for i in range(len(parts) - 2):
        if parts[i] == ".git" and parts[i + 1] == "worktrees":
            return Path(*parts[:i])
    return None


def detect_workspace() -> str:
    """Default workspace: basename of the git toplevel (#4114).

    A pure-filesystem walk-up -- NO subprocess: the picker's tests mock all
    of subprocess.run with exact call sequences, and a stray `git` call would
    both consume a mocked response and return garbage as a workspace. A
    linked worktree's `.git` is a FILE (gitdir pointer): it resolves back to
    the main checkout's toplevel -- a worktree is where a lane works, not a
    workspace of its own, so claiming from a worktree must not fragment the
    lane identity (#4122 review). A `.git` file that does not parse
    (submodule pointer, corrupt) falls through and the walk-up continues.
    """
    try:
        cwd = Path.cwd().resolve()
        for candidate in (cwd, *cwd.parents):
            git = candidate / ".git"
            if git.is_dir():
                return candidate.name
            if git.is_file():
                resolved = _resolve_gitfile_toplevel(git)
                if resolved is not None:
                    return resolved.name
    except OSError:
        pass
    return ""


def default_agent(workspace: str | None = None) -> str | None:
    """Lane identity "machine[:workspace]" from the environment (#4114).

    `workspace` overrides the suffix; the default is the basename of the git
    toplevel. Without a detectable toplevel the identity degrades to the
    machine token (legacy shape). Off-fleet COMPUTERNAME -> None.
    """
    name = os.environ.get("COMPUTERNAME", "")
    machine = name.lower() if name.startswith("MYIA-") else None
    if machine is None:
        return None
    ws = workspace if workspace is not None else detect_workspace()
    return f"{machine}:{ws}" if ws else machine


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Issue-claim guard -- check/pose/lift the cross-machine claim "
        "lock living on the GitHub issue (ADR 017, #3676)."
    )
    parser.add_argument("issue", help="issue number")
    parser.add_argument(
        "--repo",
        default=None,
        help=f"default: auto-detected between {DEFAULT_REPO} and {SUBMODULE_REPO}; "
        "pass it explicitly on submodule grains to skip detection (#3768)",
    )
    parser.add_argument(
        "--agent",
        default=None,
        help="this lane's id, machine[:workspace] (e.g. myia-po-2026:roo-extensions); "
        "default: COMPUTERNAME + detected workspace (#4114)",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        metavar="NAME",
        help="workspace suffix override; default: basename of the git toplevel "
        "(#4114); ignored when --agent already carries a workspace",
    )
    parser.add_argument(
        "--volet",
        default=None,
        metavar="SLUG",
        help="scope check/claim/release to one volet of the issue (#5109): "
        "claim key <issue>#<volet>; a scoped claim conflicts only with the "
        "same volet, whole-issue claims keep full force",
    )
    parser.add_argument(
        "--stale-threshold",
        type=float,
        default=24.0,
        metavar="HOURS",
        help="other machines' claims older than this are STALE, not blocking "
        "(default: 24; age = server createdAt)",
    )
    parser.add_argument(
        "--claim",
        metavar="INTENTION",
        help='post "[CLAIMED] <agent> -- <intention>" (no timestamp: server createdAt is authoritative)',
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help='post "[RELEASED] <agent>" closing this machine\'s claim',
    )
    parser.add_argument(
        "--note", default="", help="optional note appended to --release body"
    )
    args = parser.parse_args(argv)

    if args.volet is not None and not VOLET_SLUG_RE.match(args.volet):
        # A mangled token would split the claim from its own lock; refuse
        # BEFORE any gh call (#5109).
        print(
            f"error: --volet {args.volet!r} is not a slug "
            "([A-Za-z0-9._-]+); nothing was read or posted",
            file=sys.stderr,
        )
        return 2

    if args.agent is None:
        # Lane identity composition (#4114): --agent replaces the whole id,
        # --workspace overrides only the suffix.
        args.agent = default_agent(args.workspace)

    if args.repo is None:
        resolved, message, code = resolve_repo(args.issue)
        if resolved is None:
            print(message, file=sys.stderr)
            return code
        args.repo = resolved
        if message:
            print(message, file=sys.stderr)
        if args.claim or args.release:
            # A mutation under an auto-detected repo must be legible in the log:
            # the operator has to be able to see WHICH ticket got the lock.
            print(
                f"note: --repo was not given; this MUTATION targets {resolved}",
                file=sys.stderr,
            )

    if args.claim or args.release:
        if not args.agent:
            print("error: --agent (or COMPUTERNAME) required to post a claim", file=sys.stderr)
            return 2
        if args.claim and args.release:
            print("error: --claim and --release are mutually exclusive", file=sys.stderr)
            return 2
        if args.claim:
            # #4818: --claim applies the SAME guard as check mode BEFORE
            # posting -- posting over a fresh foreign claim (or on a closed
            # issue) was the defect: the lock landed on top of a conflict.
            try:
                issue = fetch_issue(args.issue, args.repo)
            except (RuntimeError, json.JSONDecodeError) as err:
                print(f"error: {err}", file=sys.stderr)
                return 2
            if issue.get("state") != "OPEN":
                print(
                    f"BLOCKED: issue #{args.issue} is {issue.get('state')} "
                    "-- do not post a claim"
                )
                return 1
            lines, warnings, notes, _unowned = _evaluate(
                args.issue,
                issue.get("comments", []),
                args.agent,
                args.stale_threshold,
                args.volet,
            )
            for note in notes:
                print(f"note: {note}")
            for warning in warnings:
                print(warning)
            for line in lines:
                print(line)
            if lines:
                print(
                    "Another lane holds an active claim -- do not start, pick elsewhere."
                )
                return 1
        marker_line = (
            f"[CLAIMED] {args.agent}"
            + (f" volet:{args.volet}" if args.volet else "")
            + f" -- {args.claim}"
            if args.claim
            else f"[RELEASED] {args.agent}"
            + (f" volet:{args.volet}" if args.volet else "")
            + (f" -- {args.note}" if args.note else "")
        )
        body = (
            marker_line
            + (
                "\n(lock per ADR 017 -- server createdAt is authoritative; "
                "lift with --release, [DONE] or [RESULT])"
                if args.claim
                else ""
            )
        )
        # #5494: what a hidden gh account posts is invisible to the other lanes.
        # Asked only now -- a blocked verdict above keeps its priority, and the
        # refusal never costs a gh call beyond reading the active login.
        refusal = hidden_account_refusal()
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return HIDDEN_ACCOUNT_EXIT
        try:
            post_comment(args.issue, args.repo, body)
        except RuntimeError as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        key = f"#{args.issue}" + (f"#{args.volet}" if args.volet else "")
        print(f"posted on {key} ({args.repo}):\n  {body.splitlines()[0]}")
        return 0

    # --- check mode ----------------------------------------------------------
    if not args.agent:
        print(
            "error: --agent (or COMPUTERNAME) required to distinguish self from others",
            file=sys.stderr,
        )
        return 2
    try:
        issue = fetch_issue(args.issue, args.repo)
    except (RuntimeError, json.JSONDecodeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    if issue.get("state") != "OPEN":
        print(f"BLOCKED: issue #{args.issue} is {issue.get('state')} -- do not start work")
        return 1

    lines, warnings, notes, unowned = _evaluate(
        args.issue,
        issue.get("comments", []),
        args.agent,
        args.stale_threshold,
        args.volet,
    )

    for note in notes:
        print(f"note: {note}")
    for warning in warnings:
        print(warning)
    for line in lines:
        print(line)
    if lines:
        print("Another lane holds an active claim -- do not start, pick elsewhere.")
        # The hint addresses the <UNOWNED> sentinel only. A foreign claim that
        # parses to a lane is healthy state; printed on that path too, the hint
        # read as "this marker needs repair" by a coordinator (#4481, 02/11)
        # and dispatched a repair task for a well-formed claim.
        if unowned:
            # The gesture has TWO lines. A close marker closes the entry of
            # the lane named on ITS line (#4114, symmetric): only a close that
            # names no machine reaches the unowned entry. A well-formed
            # [CLAIMED] posted alone opens a second claim and leaves the
            # unowned one active -- the issue stays blocked. Until 2026-11-13
            # the hint named that half only. The release line is written by
            # hand: --release composes '[RELEASED] <lane>', which names a
            # machine and therefore cannot reach the unowned entry.
            print("Repair hint (unowned marker): after reading who posted it, "
                  "post one comment by hand (--release always appends your "
                  "lane name) whose first line is '[RELEASED]' with NO machine "
                  "name on that line -- it closes the unowned marker -- and "
                  "only then '[CLAIMED] <machine[:workspace]> -- ...' on the "
                  "first line of another comment. A well-formed [CLAIMED] "
                  "posted alone does not unblock the issue.")
        return 1

    if args.volet is not None:
        # #5109: render every active claim with its key <issue>#<volet>
        # (whole-issue claims have no volet key).
        state = reduce_scoped_claims(issue.get("comments", []))
        active = sorted(
            ((l, v) for (l, v), e in state.items() if e["state"] == "active"),
            key=lambda claim: (claim[0] or "", claim[1] or ""),
        )
        rendered = ", ".join(
            f"#{args.issue}" + (f"#{v}" if v else "")
            + (f" by {l}" if l else "")
            for l, v in active
        )
        own = any(
            l is not None
            and _same_lane(l, args.agent)
            and (v is None or v.lower() == args.volet.lower())
            for l, v in active
        )
        if own:
            print(f"CLEAR (resuming; active claims: {rendered})")
        elif active:
            print(
                f"CLEAR -- no blocking claim on #{args.issue}#{args.volet} "
                f"(already active: {rendered}); your claim: --claim "
                f"--volet {args.volet}"
            )
        else:
            print(
                f"CLEAR -- no active claim on #{args.issue}#{args.volet}; "
                f"post yours with --claim --volet {args.volet}"
            )
        return 0

    state = reduce_claims(issue.get("comments", []))
    active = [l for l, e in state.items() if e["state"] == "active"]
    if active:
        print(f"CLEAR (resuming; active claims: {', '.join(sorted(str(l) for l in active))})")
    else:
        print("CLEAR -- no active claim on this issue; post yours with --claim")
    return 0


if __name__ == "__main__":
    sys.exit(main())
