#!/usr/bin/env python3
"""Detect Claude Code sessions currently stalled on an approval wait (#4243, volet 3).

A session frozen on a silent approval wait has a distinctive transcript tail: an
assistant message carrying a shell `tool_use` whose `tool_result` never arrives —
nothing is appended to the JSONL while the client sits on the permission prompt
(measured incidents, issue #4243: ~1 h and ~16 h freezes in bypass mode). The
signature is transcript-only and needs no live process access, so it works on any
seat and on copied transcripts alike:

    last shell tool_use unterminated at EOF + age >= N minutes -> stall report.

Exit codes mirror scan-approval-waits: 0 clean, 1 error, 2 waiting stalls
(with --hook-log, a tail adjudicated executing does not trip 2) -- a
scheduler can use the exit code alone as the signal.

Usage:
    python detect-approval-stalls.py                     # ~/.claude/projects, >= 10 min
    python detect-approval-stalls.py --min-minutes 5     # tighter threshold
    python detect-approval-stalls.py --root <dir>        # copied transcripts (e.g. incident)
    python detect-approval-stalls.py --hook-log PATH     # adjudicate waits vs executions (#4214)
    python detect-approval-stalls.py --dashboard [...]   # WARN note on the lane dashboard
                                                          # when waiting stalls are found (#4243
                                                          # volet 3; bearer via env or arg)
    python detect-approval-stalls.py --json              # machine-readable
    python detect-approval-stalls.py --selftest

The hook-log join (#4214 log-tool-start journal) separates the two states a bare
dangling tool_use cannot: `waiting-suspected` (no execution marker -- the approval
never came) vs `executing` (marker at/after the tool_use -- the command runs or
ran; the transcript tail lags). Without --hook-log every dangling tail reports as
waiting-suspected.

The `abandoned` state (review nit on #4245, real case 2d17885a 12/10) retires a
third shape: a SIDECHAIN tool_use that dangles while the parent session kept
writing after it -- the subagent was orphaned mid-wait, nobody will ever answer,
yet the dangling tail reads "live" until the mtime window rolls it off (days).
Sidechain records live in the parent's JSONL (per-record isSidechain flag), so
the join is same-file: parent activity after the tool_use ts -> abandoned. An
abandoned tail is reported for visibility but does NOT trip exit 2 (like
executing, it is not an approval wait someone could still answer).

#4311 extends the same retirement to MAIN sessions, with a stricter signal. The
defect was symmetrical -- the "did the session write after?" test was gated on
`sidechain`, so a main-session wait rode the mtime window for days and dominated
the 2 h WARN (measured po-2025 21/10: three sessions writing 2.3 to 6.6 days
after the pending tool_use). The raw tail timestamp cannot be the test: a live
approval wait also keeps writing progress/hook lines and the tool_result of a
parallel sibling call. The safe proof is a later NON-sidechain `assistant`
record whose `message.id` differs from the pending tool_use's own message -- the
model only opens a new message once the whole tool batch of the previous one is
resolved, so that wait can never be answered. The message.id condition is
load-bearing: one assistant message is emitted as several JSONL lines (one per
content block), so a sibling tool_use would otherwise read as "the turn went
on".

The `abandoned-process` state (#4243 detector facet, ai-01 27/10) retires the
fourth shape, and it is the one that made this detector noisy: a session whose
own process is GONE. Its dangling tail is textually identical to a frozen one --
that is the whole point of a stall, nothing is written -- so the old version
re-signalled the same dead session at every tick for as long as the file stayed
inside the mtime window (the reported case was a 24/10 session still announced
on 27/10). Liveness is read from the process table, not from the transcript:

    a wait created at T can only be answered by a process that existed at T and
    is still running.

No live Claude process started at or before T -> the wait is DEAD, classified
`abandoned-process`, and recorded once in a state file so later ticks never
re-report it. At least one such process -> the wait is POSSIBLY alive and keeps
signalling: the mapping is per-host, not per-session, so the rule proves death
and can only fail to prove life. That asymmetry is deliberate -- a repeat
warning costs a line, a missed freeze costs a whole lane.

Honest limits: the process table is read from this host only (a copied
transcript scanned elsewhere classifies as `unknown`, never as dead -- a
non-default --root forces it), and a host where the enumeration fails, or a
process row cannot be dated, degrades to `unknown` = today's behaviour. Both
defaults are the behaviour itself -- no flag to opt in.

#6097 sharpens the mapping from the host to the SESSION. The per-host rule
above proves death only: "no live Claude process older than the wait" says
nothing about WHICH session froze, so on a seat with several open sessions a
session stopped on purpose kept announcing itself as frozen (reported
01/01 on myia-po-2025: a lane stopped its session in the middle of a
`sleep 40`, and the detector called it frozen for a whole day). The client
keeps one file per running process -- ~/.claude/sessions/<pid>.json -- naming
the session it drives (`sessionId`) and the start of its process
(`procStart`), so the pairing is READ, not guessed:

    a wait whose session has no live process is `abandoned-process`,
    whatever the other sessions of the host do.

Measured on myia-web2 (02/01): the entries of dead processes STAY in the
folder (3 stale entries), which is what makes "this session's process is
gone" a proof; `procStart` is a decimal string of 100-nanosecond units
since 1601 (a JSON number would lose precision past 2^53); the `.key`
sibling of each entry is never read; and `status` (busy / idle / absent)
does NOT name an approval wait -- no such value was observed -- so it takes
no part in the verdict. An absent entry is a death proof only when the
registry covers every live client process of the host: an older client
writes no file at all and would hide there -- then the per-host rule stands.

Two corrections from the review of #6110 (myia-ai-01, 02/01), each reproduced
before its fix:

    a sub-agent writes under <session>/subagents/agent-<id>.jsonl and the
    registry never names that file: paired with its own name, a sub-agent
    frozen inside a LIVE session was classified `abandoned-process` and
    recorded as dead (measured on ai-01: 84 of the 120 transcripts of the
    seat are sub-agent files). The wait is paired with the folder above
    `subagents`, the line names that owner (<project>/<session>/agent-<id>),
    and the file name stays as the key.

    the old Windows filter (node.exe + a command line holding "claude") also
    counted the MCP servers of the seat, node.exe under ~/.claude/mcp-runtimes/
    -- 26 of 43 "live clients" on ai-01: they can answer no wait, and counted
    they kept the registry from ever covering the host. Both platforms now
    share one rule (_is_client_process): the `claude` binary, or an
    interpreter running the client's own script (claude-code/cli.js, or its
    `claude` link).

    a third correction (ai-01, 02/01): that rule cut the command line on the
    spaces, but a REAL Windows line carries its quotes -- `"node"
    "C:\\...\\claude-code\\cli.js"` and `"C:\\Program Files\\nodejs\\node.exe"
    "...\\cli.js"` -- and a path holding a space was cut in two. The client was
    read as "not a client", it left the table, and its wait was retired as
    `abandoned-process` while the session was alive. The script is now looked
    for in the whole line, and the tokens are compared without their quotes.
"""

import argparse
import contextlib
import hashlib
import http.client
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Shared helpers live in a hyphen-named sibling -- load it by path so the secret
# redaction families stay single-source (they evolve with review follow-ups, see
# scan-approval-waits.py #4227).
_SIBLING = Path(__file__).resolve().parent / "scan-approval-waits.py"
_spec = importlib.util.spec_from_file_location("scan_approval_waits", _SIBLING)
_saw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_saw)

EXIT_CLEAN = _saw.EXIT_CLEAN
EXIT_ERROR = _saw.EXIT_ERROR
EXIT_FINDINGS = _saw.EXIT_FINDINGS
DEFAULT_TOOLS = _saw.DEFAULT_TOOLS
parse_ts = _saw.parse_ts
delta_s = _saw.delta_s
command_of = _saw.command_of
redact = _saw.redact

PREVIEW_CHARS = 160


def now_utc():
    return datetime.now(timezone.utc)


def scan_session(path, tools):
    """Parse one session JSONL.

    Returns (dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd).

    dangling: list of unterminated shell tool_use records at EOF, in emission
    order (uuid-deduped against resume copies, same rule as scan-approval-waits).
    last_parent_ts: timestamp of the last non-sidechain record -- the parent
    session's own watermark, used to retire orphaned sidechain waits (abandoned).
    parent_turns: (datetime, message.id) of every non-sidechain assistant record
    -- the only proof that a MAIN session moved its turn on without closing a
    pending tool_use (#4311). Raw timestamps are not usable for that: a live wait
    keeps writing progress/hook lines and sibling tool_results, and one assistant
    message is emitted as several lines (one per content block).
    last_cwd: the last root-level ``cwd`` seen -- where the session worked, i.e.
    the lane whose dashboard a stall note must reach (#4243 volet 3 routing).
    """
    tools_lower = {t.lower() for t in tools}
    pending = {}
    stats = {"lines": 0, "rewritten_nodes": 0, "shell_tool_use": 0}
    seen_uuids = set()
    last_ts = None
    last_parent_ts = None
    parent_turns = []
    last_cwd = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            stats["lines"] += 1
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if entry.get("cwd"):
                last_cwd = entry["cwd"]
            if entry.get("timestamp"):
                last_ts = entry["timestamp"]  # tracked on every record: the tail lag
                if not entry.get("isSidechain"):
                    last_parent_ts = entry["timestamp"]
            # Collected BEFORE the tool_use/tool_result fast-path below: a
            # text-only assistant record carries no tool block, yet it is exactly
            # what proves the turn advanced past a pending tool_use (#4311).
            if entry.get("type") == "assistant" and not entry.get("isSidechain"):
                turn_ts = parse_ts(entry.get("timestamp"))
                if turn_ts is not None:
                    turn_msg = entry.get("message")
                    parent_turns.append(
                        (turn_ts, turn_msg.get("id") if isinstance(turn_msg, dict) else None))
            if '"tool_use"' not in line and '"tool_result"' not in line:
                continue
            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            node_uuid = entry.get("uuid") or f"line:{lineno}"
            if node_uuid in seen_uuids:
                stats["rewritten_nodes"] += 1
                continue
            seen_uuids.add(node_uuid)
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "tool_use" and block.get("id"):
                    if (block.get("name") or "").lower() not in tools_lower:
                        continue
                    tid = block["id"]
                    if tid in pending:
                        continue
                    stats["shell_tool_use"] += 1
                    pending[tid] = {
                        "line": lineno,
                        "ts": entry.get("timestamp"),
                        "tool": block.get("name"),
                        "command": command_of(block),
                        "sidechain": bool(entry.get("isSidechain")),
                        "message_id": msg.get("id"),
                    }
                elif btype == "tool_result" and block.get("tool_use_id"):
                    pending.pop(block["tool_use_id"], None)
    return (list(pending.values()), last_ts, last_parent_ts, parent_turns, stats,
            last_cwd)


def parent_turn_advanced(started, message_id, parent_turns):
    """Did a MAIN session move its turn on after ``started`` without closing it?

    A later non-sidechain assistant record whose ``message.id`` differs from the
    pending tool_use's own message is the proof (#4311): the model only starts a
    new message once every tool block of the previous batch is resolved, so this
    wait can never be answered -- it is transcript residue, not a live wait.

    The message.id condition is load-bearing, not cosmetic: one assistant message
    is written as several JSONL lines, one per content block (up to 9 per message
    measured on this fleet), and a SIBLING tool_use of the same batch would
    otherwise read as "the turn went on".

    Timestamps of any OTHER record do not count either: a live approval wait
    keeps writing progress/hook lines and the tool_result of a parallel sibling
    call. Using the raw tail timestamp (``last_ts``) would retire real waits.
    """
    for turn_ts, turn_mid in parent_turns:
        if turn_ts > started and turn_mid != message_id:
            return True
    return False


def adjudicate_state(record, session_id, hook_index):
    """waiting-suspected / executing, from the #4214 execution-start journal.

    A marker at or after the tool_use ts means execution began: the dangling
    tail is a transcript lag, not an approval wait. No marker -> the command
    never started -> approval wait suspected (or a refusal nobody answered).
    """
    if hook_index is None:
        return "waiting-suspected"
    candidates = hook_index.get((session_id, record["tool"], record["command"])) or []
    started = parse_ts(record["ts"])
    for ts in candidates:
        if started is not None and ts >= started:
            return "executing"
    return "waiting-suspected"


# --- process liveness (#4243 detector facet) ---------------------------------
#
# The transcript cannot tell a frozen session from a dead one: a stalled session
# writes nothing, which is exactly what makes the tail dangle. The process table
# can, with the one asymmetry described in the module docstring: no live process
# older than the wait proves DEATH; any live process older than it only leaves
# the wait possible. Enumeration failures return None (unknown), never [].

_AUTO = object()  # "ask the host" -- distinct from None ("host cannot tell")

STATE_VERSION = 1
RETENTION_DAYS = 30
DEFAULT_STATE_DIR = Path.home() / ".roo-state-manager" / "detect-approval-stalls"
DEFAULT_PROJECTS_ROOT = Path.home() / ".claude" / "projects"

# --- client session registry (#6097) ------------------------------------------
DEFAULT_SESSIONS_DIR = Path.home() / ".claude" / "sessions"
# The registry's `procStart` and the process table's creation time come from
# two different sources: measured on myia-web2 they agree to the millisecond
# for one pid and are 0.4 s apart for another. The tolerance covers that
# spread and stays far below any plausible pid-reuse window.
PROC_START_TOLERANCE_S = 5.0
# FILETIME: 100-nanosecond units since 1601-01-01 -> epoch seconds.
FILETIME_EPOCH_OFFSET_S = 11644473600.0


def _norm_ps_fraction(value):
    """PS `{0:o}` emits 7 fractional digits; fromisoformat on Python <= 3.10
    accepts only 3 or 6, which silently dropped EVERY row (#4397 review pt 1).
    Truncating to 6 makes the row readable on every Python."""
    return re.sub(r"(\.\d{6})\d+", r"\1", value)


# The client script and its bin link, looked for in the WHOLE command line: a
# real Windows line carries its quotes, and a path may hold a space
# (`"C:\Program Files\nodejs\node.exe" "...\claude-code\cli.js"`). Splitting
# the line on the spaces alone broke both and took the client out of the table.
_CLIENT_SCRIPT_RE = re.compile(r"claude-code[\\/]cli\.js\b")
_CLIENT_LINK_RE = re.compile(r"[\\/]claude(?:\.js|\.exe)?(?:[\"' ]|$)")


def _is_client_process(name, command_line):
    """Is this process a Claude Code CLIENT? One rule for both platforms.

    A client is the `claude` binary, or an interpreter running the client's own
    script (`claude-code/cli.js`, or its bin link `claude`). Nothing else is a
    session. Measured ai-01 02/01: 26 of the 43 "live clients" of that seat were
    MCP servers -- `node.exe` running `.../.claude/mcp-runtimes/<server>/cli.js`
    -- taken by the old filters because their path holds `.claude` (Windows) or
    the word `claude` (POSIX). A server can never answer an approval wait, and
    counted as a client it kept the registry from ever covering the host, so a
    session that had closed cleanly went on being announced as frozen.

    The command line is a REAL one, and it carries its quotes: Windows writes
    `"node" "C:\\...\\claude-code\\cli.js"` and `"C:\\Program Files\\nodejs\\
    node.exe" "...\\cli.js"`. Splitting the line on the spaces alone left the
    quotes attached to the tokens, and a path holding a space was cut in two:
    the client went out of the table, and its wait was retired as
    `abandoned-process`. The script is therefore looked for in the WHOLE line,
    and every token is compared with its quotes stripped.
    """
    low = (command_line or "").lower()
    if "--ant-search-server" in low:
        return False  # the IDE's search helper: the same binary, not a session
    tokens = [t.strip('"') for t in low.split(None, 2)]
    exe = (name or "").strip().strip('"').lower() or (os.path.basename(tokens[0]) if tokens else "")
    if exe in ("claude", "claude.exe"):
        return True
    if tokens:
        parts = tokens[0].replace("\\", "/").split("/")
        if "claude" in parts[:-1]:
            return True  # the native install runs .../share/claude/versions/<version>
    if _CLIENT_SCRIPT_RE.search(low):
        return True  # `node .../@anthropic-ai/claude-code/cli.js`: the client itself
    return bool(_CLIENT_LINK_RE.search(low))  # `node /usr/local/bin/claude`: its bin link


def _windows_rows(stdout):
    """Parse `pid|started|name|command line` rows from the PowerShell enumeration.

    Returns the CLIENT rows, or None when a row could not be dated: an unreadable
    row would read as "no live process" downstream and mass-classify waits
    as dead (the module's own rule: enumeration failure is None, never []).
    A stdout that printed something but no row is the same failure -- rc=0
    with an unusable payload used to skip every line silently and hand back
    [] (#4397 follow-up W1).

    A row that is not a client (an MCP server, the IDE search helper) is
    dropped in silence: that is the rule, not a failure. A table left empty
    this way is a real answer -- no live client on the host.
    """
    out = []
    dropped = 0
    printed = False
    dated = 0
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        printed = True
        if "|" not in line:
            continue
        pid, started, name, command_line = (line.split("|", 3) + ["", ""])[:4]
        ts = parse_ts(_norm_ps_fraction(started))
        if ts is not None:
            dated += 1
            if (name or command_line) and not _is_client_process(name, command_line):
                continue
            out.append({"pid": pid, "started": ts.timestamp()})
        else:
            dropped += 1
    if dropped:
        print(f"WARNING: {dropped} process row(s) with an unparseable start time "
              f"-- liveness unknown, every wait keeps signalling", file=sys.stderr)
        return None
    if printed and not dated:
        # Nothing printed at all stays a legitimate empty table (a scheduled
        # tick on a seat with no live session); output without a single dated
        # row is an enumeration that cannot be trusted.
        print("WARNING: process enumeration printed output but not one "
              "'pid|started' row -- liveness unknown, every wait keeps signalling",
              file=sys.stderr)
        return None
    return out


def _windows_processes():
    """[(pid, start_epoch)] for live Claude Code CLIENT processes (Windows).

    The query keeps every `claude.exe` and every `node.exe`; `_is_client_process`
    decides which ones are sessions. `claude.exe` is the current native build;
    older npm installs run the CLI through node.exe -- and so does every MCP
    server, which must not count as a live session.

    The IDE's search helper is the same binary under another name -- measured
    myia-web2 02/01: two rows `claude.exe rg --ant-search-server`, each a
    child of a client pid. A helper is not a session and can never answer an
    approval wait, yet it is long-lived: counted, it kept every later wait
    "possibly alive" on any seat that had used the IDE search.
    """
    script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { ($_.Name -eq 'claude.exe') -or ($_.Name -eq 'node.exe') } | "
        "ForEach-Object { if ($_.CreationDate) { "
        "'{0}|{1:o}|{2}|{3}' -f $_.ProcessId, $_.CreationDate.ToUniversalTime(), "
        "$_.Name, ($_.CommandLine -replace '[|\\r\\n]+', ' ') } }"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise OSError(f"process enumeration failed (rc={proc.returncode}): "
                      f"{proc.stderr.strip()[:200]}")
    return _windows_rows(proc.stdout)


def _posix_processes(now_ts):
    """[(pid, start_epoch)] from `ps -eo pid=,etimes=,args=` (Linux/macOS).

    Same client rule as Windows (`_is_client_process`): the old test -- the
    word `claude` anywhere in the command line -- took every MCP server
    installed under `~/.claude/`.
    """
    proc = subprocess.run(["ps", "-eo", "pid=,etimes=,args="],
                          capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise OSError(f"ps failed (rc={proc.returncode})")
    out = []
    dropped = 0
    for line in proc.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, etimes, args = parts
        if not _is_client_process(None, args):
            continue  # an MCP server or the IDE search helper: not a session
        try:
            out.append({"pid": pid, "started": now_ts - float(etimes)})
        except ValueError:
            dropped += 1  # same rule as Windows: undatable row -> unknown, not []
    if dropped:
        print(f"WARNING: {dropped} process row(s) with an unparseable etime "
              f"-- liveness unknown, every wait keeps signalling", file=sys.stderr)
        return None
    return out


def _parse_process_override(value):
    """Test seam: STALL_DETECTOR_LIVE_PROCESSES = 'none' | 'pid@epoch,pid@epoch'.

    Not a CLI flag on purpose -- the new classification IS the default; this
    only makes the host's process table replaceable so a test can pin both
    verdicts deterministically on any machine.
    """
    if value.strip().lower() == "none":
        return []
    out = []
    for chunk in value.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        pid, _, epoch = chunk.partition("@")
        out.append({"pid": pid or "?", "started": float(epoch)})
    return out


def live_claude_processes(now=None):
    """Live Claude processes on this host, or None when the host cannot tell."""
    override = os.environ.get("STALL_DETECTOR_LIVE_PROCESSES")
    if override is not None:
        try:
            return _parse_process_override(override)
        except ValueError as exc:
            # A malformed seam value used to crash every tick with exit 1
            # (#4397 review, non-blocking): degrade like any unreadable table.
            print(f"WARNING: bad STALL_DETECTOR_LIVE_PROCESSES ({exc}) -- "
                  f"liveness unknown, every wait keeps signalling", file=sys.stderr)
            return None
    now = now or now_utc()
    try:
        if os.name == "nt":
            return _windows_processes()
        return _posix_processes(now.timestamp())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"WARNING: cannot read the process table ({exc}) -- liveness "
              f"unknown, every wait keeps signalling", file=sys.stderr)
        return None


def liveness_of(record, processes):
    """'alive' | 'dead' | 'unknown' for one dangling tool_use."""
    if processes is None:
        return "unknown"
    started = parse_ts(record["ts"])
    if started is None:
        return "unknown"
    ts = started.timestamp()
    return "alive" if any(p["started"] <= ts for p in processes) else "dead"


# --- per-session liveness (#6097) ---------------------------------------------
#
# The per-host rule above proves DEATH only: "no live Claude process older
# than the wait" says nothing about WHICH session froze. On a seat with
# several open sessions there is always one, so a session stopped on purpose
# kept announcing itself as frozen (reported 01/01 on myia-po-2025: a lane
# stopped its session in the middle of a `sleep 40`).
#
# The client keeps one file per running process -- ~/.claude/sessions/<pid>.json
# -- carrying the session it drives (`sessionId`) and the start of its process
# (`procStart`). The pairing is therefore READ, not guessed. Measured on
# myia-web2 (02/01): the entries of dead processes STAY in the folder (3
# stale entries), which is what makes "this session's process is gone" a
# proof rather than a guess; the `.key` sibling of each entry is never read;
# and `status` (busy / idle / absent) does NOT name an approval wait -- no
# such value was observed -- so it takes no part in the verdict.


def sessions_dir_path():
    """Folder holding the client session registry (None disables it)."""
    override = os.environ.get("STALL_DETECTOR_SESSIONS_DIR")
    if override:
        if override.strip().lower() in ("off", "none", "0"):
            return None
        return Path(override)
    return DEFAULT_SESSIONS_DIR


def _proc_start_epoch(raw):
    """Epoch seconds from the registry's `procStart` (Windows FILETIME).

    The client writes it as a decimal STRING of 100-nanosecond units since
    1601-01-01: a JSON number would lose precision past 2^53. Measured
    myia-web2 02/01: the value lands on the process table's CreationDate to
    the millisecond for one pid and 0.4 s away for another.
    """
    if raw is None:
        return None
    try:
        filetime = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return filetime / 1e7 - FILETIME_EPOCH_OFFSET_S


def client_sessions(sessions_dir):
    """The client session registry: one entry per running client process.

    Returns a list of {"pid", "session_id", "started", "path"}, or None when
    the registry cannot be read (absent folder, no usable entry). None means
    "this client keeps no registry" -- never "no session runs".

    Only `<pid>.json` is read; the `.key` sibling next to it holds key
    material and is never opened.
    """
    if sessions_dir is None:
        return None
    directory = Path(sessions_dir)
    try:
        files = sorted(directory.glob("*.json"))
    except OSError as exc:
        print(f"WARNING: cannot list the session registry ({exc}) -- the "
              f"per-host rule stands", file=sys.stderr)
        return None
    entries = []
    for path in files:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        pid = payload.get("pid")
        session_id = payload.get("sessionId")
        if pid is None or not session_id:
            continue
        entries.append({"pid": str(pid), "session_id": str(session_id),
                        "started": _proc_start_epoch(payload.get("procStart")),
                        "path": path})
    return entries or None


def _registry_describes_live(registry, processes):
    """Does the registry describe a process that is alive right now?

    A registry left behind by a client that stopped updating it would call
    every session dead -- the loudest possible wrong answer. When nothing it
    describes is alive, it is not trusted: the per-host rule stands.
    """
    for entry in registry:
        if entry["started"] is None:
            continue
        for proc in processes:
            if str(proc["pid"]) != entry["pid"]:
                continue
            if abs(proc["started"] - entry["started"]) <= PROC_START_TOLERANCE_S:
                return True
    return False


def _registry_is_complete(registry, processes):
    """Does the registry cover every live client process of this host?

    Only then is an ABSENT session a death proof. A client older than the
    registry writes no file at all, and that session would hide there -- then
    the per-host rule stands.
    """
    for proc in processes:
        described = False
        for entry in registry:
            if str(proc["pid"]) != entry["pid"] or entry["started"] is None:
                continue
            if abs(proc["started"] - entry["started"]) <= PROC_START_TOLERANCE_S:
                described = True
                break
        if not described:
            return False
    return True


def session_liveness(session_id, registry, processes, wait_ts=None):
    """'alive' | 'dead' | 'unknown' for ONE session, from the registry.

    alive:   one of the session's entries names a live process, the pid was
             not reused, and that process predates the wait.
    dead:    the registry names this session and NONE of its entries does --
             or the registry covers every live client process of the host and
             does not name this session at all.
    unknown: the registry cannot be read, is not backed by a live process,
             cannot date a live pid of this session, or does not cover every
             live client process -- the per-host rule stands.

    A session resumed in a new process has two entries (the old one stays
    behind): the session is alive if ANY of them is.
    """
    if registry is None or processes is None:
        return "unknown"
    if not _registry_describes_live(registry, processes):
        return "unknown"  # stale registry: today's per-host rule
    entries = [e for e in registry if e["session_id"] == session_id]
    if not entries:
        return "dead" if _registry_is_complete(registry, processes) else "unknown"
    undatable = False
    for entry in entries:
        proc = next((p for p in processes if str(p["pid"]) == entry["pid"]), None)
        if proc is None:
            continue  # that process is gone; a later entry may still be alive
        if entry["started"] is None:
            undatable = True  # a live pid that cannot be dated: no proof either way
            continue
        if abs(proc["started"] - entry["started"]) > PROC_START_TOLERANCE_S:
            continue  # reused pid: not this session's process
        if wait_ts is not None and proc["started"] > wait_ts + PROC_START_TOLERANCE_S:
            continue  # born after the wait: this process cannot have created it
        return "alive"
    return "unknown" if undatable else "dead"


def state_dir_path():
    override = os.environ.get("STALL_DETECTOR_STATE_DIR")
    return Path(override) if override else DEFAULT_STATE_DIR


def stall_key(stall):
    """Identity of one wait: a resumed session that stalls again is a new wait."""
    return f"{_host()}|{stall['session']}|{stall['since']}|{stall['tool']}"


def load_classified(state_dir):
    """Classifications already reported on a previous tick (empty on any error)."""
    path = Path(state_dir) / "classified.json"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        entries = payload.get("entries")
        return entries if isinstance(entries, dict) else {}
    except (OSError, ValueError):
        return {}


def save_classified(state_dir, entries, now=None):
    """Persist atomically; a failure only costs one repeat line next tick."""
    now = now or now_utc()
    cutoff = now.timestamp() - RETENTION_DAYS * 86400
    pruned = {k: v for k, v in entries.items()
              if isinstance(v, dict) and v.get("first_seen_epoch", 0) >= cutoff}
    path = Path(state_dir) / "classified.json"
    payload = {"version": STATE_VERSION, "host": _host(),
               "updated": now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
               "entries": pruned}
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent),
                                         prefix=".classified-", suffix=".tmp",
                                         delete=False) as fh:
            tmp = fh.name
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        print(f"WARNING: cannot persist stall classifications ({exc}) -- a dead "
              f"session may be re-reported next tick", file=sys.stderr)
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def _owner_session_id(path):
    """The session that OWNS a transcript file.

    A sub-agent writes its transcript under `<session>/subagents/agent-<id>.jsonl`:
    the file's stem (`agent-<id>`) is not a session the client registry ever
    names, so pairing the wait with it retired a wait of a LIVE parent session
    (measured ai-01 02/01: 84 of the 120 transcripts of that workspace modified
    in 7 days are sub-agents, and the review of #6110 measured the wait
    disappearing from the signal). The owner is the folder above `subagents`;
    every other transcript owns itself.
    """
    parent = path.parent
    if parent.name == "subagents":
        return parent.parent.name
    return path.stem


def detect(root, min_minutes, tools, active_hours, hook_log=None, as_json=False,
           live_procs=_AUTO, state_dir=None, sessions_dir=_AUTO):
    """Scan every session JSONL under root whose mtime falls in the active window.

    The active window is a cheap pre-filter, NOT a liveness proof (#4311). A
    stalled session writes nothing on its own account (that IS the symptom), but
    a transcript keeps growing for other reasons -- progress/hook lines, the
    tool_result of a parallel sibling call, and every later turn. Its mtime is
    the LAST write, often days after the pending tool_use: that is exactly how a
    dead wait used to ride a 7-day window. Liveness is decided per record
    (abandoned / abandoned-process); the window only bounds how many files are
    read.

    live_procs: _AUTO reads this host's process table; a list (possibly empty)
    overrides it; None means "host cannot tell". state_dir holds the once-only
    classifications (#4243 detector facet). sessions_dir: _AUTO reads the
    client's session registry (the default folder, and only on a real host
    run); a Path reads that folder; None reads nothing (#6097).
    """
    hook_index = _saw.load_hook_log([Path(hook_log)])[0] if hook_log else None
    seam = os.environ.get("STALL_DETECTOR_LIVE_PROCESSES")
    processes = live_claude_processes() if live_procs is _AUTO else live_procs
    if processes is not None and live_procs is _AUTO and seam is None and \
            Path(root).resolve() != DEFAULT_PROJECTS_ROOT.resolve():
        # #4397 review pt 2: this host's table proves death only for
        # transcripts written on THIS host. A tree copied in (#4243
        # forensics) carries foreign waits the local table knows nothing
        # about -- unknown, never dead. An injected table (live_procs or the
        # env seam) is the caller vouching for the pairing; None already
        # means "cannot tell".
        print("WARNING: scanning a non-default root with this host's process "
              "table -- liveness unknown, every wait keeps signalling",
              file=sys.stderr)
        processes = None
    # #6097: the client session registry, read only when the process table is
    # there to pair it with (the registry names live processes) and only on a
    # real host run -- an injected table (test seam) must not pick up the
    # host's own sessions.
    registry = None
    if processes is not None:
        if sessions_dir is _AUTO:
            if live_procs is _AUTO:
                registry = client_sessions(sessions_dir_path())
        elif sessions_dir is not None:
            registry = client_sessions(sessions_dir)
    cutoff = now_utc().timestamp() - active_hours * 3600
    threshold_s = min_minutes * 60

    stalls = []
    files = active = 0
    for path in sorted(root.rglob("*.jsonl")):
        files += 1
        try:
            if path.stat().st_mtime < cutoff:
                continue
        except OSError:
            continue
        active += 1
        try:
            dangling, _last_ts, last_parent_ts, parent_turns, _stats, last_cwd = \
                scan_session(path, tools)
        except OSError as exc:
            print(f"WARNING: unreadable {path}: {exc}", file=sys.stderr)
            continue
        session_id = path.stem
        # A sub-agent's transcript is filed under the session that owns it:
        # the stem (`agent-<id>`) is not a session the registry ever names.
        owner_session = _owner_session_id(path)
        project = path.parent.name
        # A sub-agent's file sits under <project>/<session>/subagents/: the
        # label must name the session that OWNS it, or the operator cannot
        # tell which session froze (the file name alone says nothing).
        owner = ""
        if project == "subagents":
            owner = path.parent.parent.name
            project = path.parent.parent.parent.name
        # The transcript's last cwd names the workspace the session worked in
        # (git common dir -> worktree marker -> final segment: see
        # _workspace_from_cwd). None when the transcript never carried a cwd
        # -- the note then falls back to the detector's own workspace.
        workspace = _workspace_from_cwd(last_cwd)
        for record in dangling:
            started = parse_ts(record["ts"])
            if started is None:
                continue
            age_s = (now_utc() - started).total_seconds()
            if age_s < threshold_s:
                continue
            if record["sidechain"]:
                # Orphaned subagent: the parent session wrote on after this
                # tool_use, so the wait will never be answered -- retire it
                # (review nit #4245, real case 2d17885a: false "live" for days).
                parent_ts = parse_ts(last_parent_ts)
                retired = parent_ts is not None and parent_ts > started
            else:
                # Main session, same class (#4311): an assistant record later
                # than this tool_use, with a DIFFERENT message.id, proves the turn
                # advanced while the tool_use stayed open -- a phantom that used
                # to ride the mtime window for days and dominate the 2 h WARN
                # (measured po-2025 21/10: three sessions, 2.3 to 6.6 days of
                # writes after the wait). Raw last_ts is deliberately NOT used.
                retired = parent_turn_advanced(started, record["message_id"], parent_turns)
            if retired:
                state = "abandoned"
            else:
                state = adjudicate_state(record, session_id, hook_index)
                if state == "waiting-suspected":
                    # #6097: the session first, the host second. The registry
                    # pairs the wait with the process that drives ITS session
                    # -- the session that owns the file, a parent for a
                    # sub-agent; the per-host rule is the fallback when it
                    # cannot tell. The stem stays for the display and the key.
                    verdict = session_liveness(owner_session, registry, processes,
                                               started.timestamp() if started else None)
                    if verdict == "dead" or (verdict == "unknown" and
                                             liveness_of(record, processes) == "dead"):
                        # No live process existed when this wait began: its
                        # session is gone, nobody will ever answer (#4243
                        # detector facet, sharpened per session by #6097).
                        state = "abandoned-process"
            stalls.append({
                "session": session_id,
                "project": project,
                "owner": owner,
                "workspace": workspace,
                "since": record["ts"],
                "age_min": round(age_s / 60, 1),
                "tool": record["tool"],
                "command": redact(record["command"] or "")[:PREVIEW_CHARS],
                "sidechain": record["sidechain"],
                "state": state,
            })
    stalls.sort(key=lambda s: -s["age_min"])

    # #4243 detector facet: a dead session is classified ONCE. The first tick
    # that proves it dead reports it (visibility); every later tick drops it, so
    # the same gone session cannot ride the mtime window for a week.
    state_dir = Path(state_dir) if state_dir else state_dir_path()
    classified = load_classified(state_dir)
    reported = []
    suppressed = 0
    touched = False
    now = now_utc()
    for s in stalls:
        if s["state"] == "abandoned-process":
            key = stall_key(s)
            if key in classified:
                suppressed += 1
                continue
            classified[key] = {"state": s["state"], "session": s["session"],
                               "project": s["project"], "since": s["since"],
                               "first_seen_epoch": now.timestamp()}
            touched = True
        reported.append(s)
    if touched:
        save_classified(state_dir, classified, now=now)
    stalls = reported

    totals = {"files": files, "active": active, "stalls": len(stalls),
              "waiting": sum(1 for s in stalls if s["state"] == "waiting-suspected"),
              "executing": sum(1 for s in stalls if s["state"] == "executing"),
              "abandoned": sum(1 for s in stalls if s["state"] == "abandoned"),
              "abandoned_process": sum(1 for s in stalls if s["state"] == "abandoned-process"),
              "already_classified": suppressed}
    if as_json:
        print(json.dumps({"root": str(root), "min_minutes": min_minutes,
                          "active_hours": active_hours, "totals": totals,
                          "stalls": stalls}, ensure_ascii=False, indent=2))
    else:
        print(f"\n{totals['active']} active session file(s) of {totals['files']} "
              f"(window {active_hours:g} h) -- {totals['stalls']} stall(s) >= {min_minutes:g} min"
              + (f" (+{totals['already_classified']} dead session(s) already classified)"
                 if totals["already_classified"] else ""))
        for s in stalls:
            chain = " [sidechain]" if s["sidechain"] else ""
            owner = f"{s['owner']}/" if s.get("owner") else ""
            print(f"  {s['age_min']:>8.1f} min  {s['state']:<18} {s['project']}/{owner}{s['session'][:8]}"
                  f"{chain}  {s['tool']}: {s['command']}")
            print(f"            waiting since {s['since']}")
    return totals, stalls


# --- dashboard signal (#4243 attendu 3) --------------------------------------
#
# The detector's product is stdout + exit code; a scheduler watching them needs
# nothing else. What was missing (volet 3) is a signal that reaches the FLEET:
# a frozen lane sits silent, so the detector itself must raise the flag on the
# lane's dashboard -- the DASHboard OF THE STALLED SESSION'S WORKSPACE (its
# transcript cwd), never the detector's own, and at most once per day per
# unchanged stall set (the 15-min id bucket re-posted the same note every tick;
# measured on po-2024: CoursIA stalls re-noted hourly to roo-extensions).
# Transport = the bots' canonical path (mcp-chain-watchdog
# Publish-FleetNote): HTTP JSON-RPC against the mcp-proxy, initialize ->
# notifications/initialized -> tools/call roosync_dashboard append. Best-effort
# ONLY -- a signaling failure never changes the exit code (the detection result
# is the product; the note is telemetry). Activation (scheduler, bearer wiring)
# stays with the coordinator, out of this file.

DASHBOARD_PATH = "/roo-state-manager/mcp"
DEFAULT_DASHBOARD_URL = "https://mcp-tools.myia.io"
NOTE_STALL_LINES = 5


def _host():
    return os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "unknown-host"


WORKTREE_MARKER = "/.claude/worktrees/"


def _git_main_checkout_name(cwd):
    """Main checkout directory name for a cwd inside a git repository (#4122).

    A linked worktree can sit ANYWHERE on disk -- ``D:/Dev/wt-ms-4131-d``,
    ``C:/dev/mcpsint-4149-argv`` (both real this week) -- so the in-repo
    ``.claude/worktrees/`` marker cannot see it. The git common dir always
    points back to the main checkout, wherever the worktree lives, and inside
    the main checkout itself it IS that checkout's .git -- so one call covers
    both. ``None`` when cwd is not inside a repository (or git is unusable);
    the caller then falls through to cheaper heuristics.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute",
             "--git-common-dir"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    segments = proc.stdout.strip().replace("\\", "/").rstrip("/").split("/")
    if segments[-1] == ".git":
        segments = segments[:-1]
    return (segments[-1] or None) if segments else None


def _workspace_from_cwd(cwd):
    """Dashboard workspace carried by a session cwd (#4243 volet 3).

    Resolution order, each step learned the hard way:

    1. **Live path -> git common dir**: a worktree is not a workspace (#4122).
       PR work happens in worktrees, and a linked worktree may sit anywhere on
       disk, so asking git for the main checkout is the only form that covers
       them all. The subprocess runs only for the cwd of a STALLED session
       (rare), with a 10-s timeout; any failure falls through.
    2. **Path gone (worktree removed) -> marker fold**, case-insensitively:
       ``<repo>/.claude/worktrees/<name>`` belongs to ``<repo>``'s workspace.
       The comparison is lowered because real paths carry ``.Claude/Worktrees``
       (measured #4506 review).
    3. **Last segment** as today, host-independent: ``os.path.basename``
       treats a Windows cwd as one segment under POSIX, which broke the
       ubuntu CI (#4501 review).

    ``None`` when the transcript never carried a cwd -- the note then falls
    back to the detector's own workspace.
    """
    if not cwd:
        return None
    if os.path.isdir(cwd):
        git_name = _git_main_checkout_name(cwd)
        if git_name:
            return git_name
    norm = cwd.replace("\\", "/").rstrip("/")
    idx = norm.lower().find(WORKTREE_MARKER)
    if idx != -1:
        norm = norm[:idx]
    tail = norm.split("/")[-1]
    return tail or None


def build_note_id(stalls, now=None):
    """Idempotency key (#3276 doctrine): host + content digest + 24-h bucket.

    A scheduler ticking inside one incident converges to ONE note per DAY
    instead of one per tick -- an append whose messageId already exists is
    skipped server-side (deduplicated: true). The digest covers the stall set,
    so a NEW stall (or a gone one) produces a fresh id and a fresh note. The
    next calendar day rolls the bucket, which IS the at-most-24-h reminder: the
    unchanged set re-notes once per day, never once per tick (the 15-min bucket
    measured on po-2024 re-posted the same note hourly -- #4243 volet 3).
    """
    now = now or time.time()
    bucket = int(now // 86400)
    payload = "|".join(f"{s['session']}:{s['since']}" for s in stalls)
    digest = hashlib.md5(payload.encode("utf-8")).hexdigest()[:12]
    return f"stall-detector-{_host()}-{digest}-{bucket}"


def build_note_content(stalls, workspace):
    lines = [f"[WARN][STALL-DETECTOR] {_host()}:{workspace} -- "
             f"{len(stalls)} session(s) gellee(s) sur attente d'approbation "
             f"(plus ancienne: {stalls[0]['age_min']:.0f} min)"]
    for s in stalls[:NOTE_STALL_LINES]:
        chain = " [sidechain]" if s["sidechain"] else ""
        owner = f"{s['owner']}/" if s.get("owner") else ""
        lines.append(f"- {s['project']}/{owner}{s['session'][:8]}{chain} {s['tool']} "
                     f"depuis {s['since']}: {s['command']}")
    if len(stalls) > NOTE_STALL_LINES:
        lines.append(f"- ... +{len(stalls) - NOTE_STALL_LINES} autre(s)")
    lines.append("Signal best-effort detect-approval-stalls.py (#4243 volet 3) -- "
                 "detail: --json ; verdicts executing/abandoned non signales.")
    return "\n".join(lines)


def rejected_text_from_result(result):
    """Concatenated text of an isError MCP result, or None (#4643).

    Verbatim production shape (ai-01 measurement 12/11, c.6823202164):
    {'_meta': {...}, 'content': [{'type': 'text', 'text': 'Error: ...'}],
     'isError': True}. The organ classifies server rejections (0-byte husk
    vs real error); this helper is the ONE place the envelope becomes text,
    so tests can feed the verbatim envelope straight in.
    """
    if not (isinstance(result, dict) and result.get("isError")):
        return None
    return "".join(item.get("text", "") for item in result.get("content", [])
                   if isinstance(item, dict))


_dashboard_connections = threading.local()


@contextlib.contextmanager
def _dashboard_open(req, timeout, retry_stale=False):
    """Reuse a direct HTTP connection per thread; preserve urllib proxy handling."""
    parsed = urllib.parse.urlsplit(req.full_url)
    proxies = urllib.request.getproxies()
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or (proxies.get(parsed.scheme)
                and not urllib.request.proxy_bypass(req.host))):
        with urllib.request.urlopen(req, timeout=timeout) as response:
            yield response
        return
    key = (parsed.scheme, parsed.hostname, parsed.port)
    connections = getattr(_dashboard_connections, "connections", None)
    if connections is None:
        connections = _dashboard_connections.connections = {}
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = connections.get(key)
    if conn is None:
        conn = connections[key] = cls(parsed.hostname, parsed.port, timeout=timeout)
    reused = conn.sock is not None
    conn.timeout = timeout
    path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    try:
        try:
            if reused:
                conn.sock.settimeout(timeout)
            conn.request(req.get_method(), path, body=req.data, headers=dict(req.header_items()))
            response = conn.getresponse()
        except (ConnectionError, http.client.RemoteDisconnected):
            if not (reused and retry_stale):
                raise
            # Only initialize may be repeated: tools/call may have written.
            conn.close()
            conn = connections[key] = cls(parsed.hostname, parsed.port, timeout=timeout)
            conn.request(req.get_method(), path, body=req.data, headers=dict(req.header_items()))
            response = conn.getresponse()
        if response.status in (301, 302, 303):
            # Delegate redirects to urllib without re-sending the original POST.
            req.timeout = timeout
            redirected = urllib.request.build_opener().error(
                "http", req, response, response.status, response.reason, response.headers)
            connections.pop(key, None)
            conn.close()
            with redirected:
                yield redirected
        else:
            if response.status >= 300:
                raise urllib.error.HTTPError(req.full_url, response.status, response.reason,
                                             response.headers, response)
            with response:
                yield response
    except BaseException:
        connections.pop(key, None)
        conn.close()
        raise


def call_dashboard_tool(arguments, url, bearer, timeout=10.0, client="stall-detector",
                        return_rejected_text=False, telemetry=None):
    """One `roosync_dashboard` tools/call over the bots' JSON-RPC path.

    Returns the JSON-RPC result dict (the MCP tool result -- `content` list
    included), or None on any failure. The bool append wrapper lives below.

    #4643 opt-in: with return_rejected_text=True, a server-side isError
    rejection returns its text (str) instead of None, so the organ can
    classify it. Every other caller keeps the fail-closed None.

    #4729 recidive (witness 18/11): an optional `telemetry` dict, when
    passed, is filled with WHERE the exchange spent its time and, on
    failure, WHICH of the four MCP phases died --

        {"phases": {"initialize": {"ms": ...}, "initialized": {"ms": ...},
                    "tools-call": {"ms": ...},
                    "lecture": {"ms": ..., "bytes": N}},
         "failure": {"phase": "tools-call", "exception": "URLError",
                     "elapsed_ms": 45210.0}}     # present only on failure

    Durations, byte counts and the exception TYPE only: never a header,
    never the bearer, never body content. Before this, a muted read was
    just None -- the recurrence of 18/11 (two archives muted through first
    read AND retry, the same archive served in 154 ms right after) was
    undiagnosable because establishment, tool call and body read all
    collapsed behind the same "sans contenu".

    Generic transport, deliberately argument-agnostic: the CALLER decides what
    is worth a note and what goes in `arguments`; this function only moves the
    bytes. Shared with check-degraded-escalations.py (#4517) so the fleet keeps
    ONE dashboard transport instead of two that drift apart -- same reason
    check-mcp-seats.py imports handshake() rather than copying it.

    Any failure -> False + stderr warning, never an exception: signaling is
    telemetry, not the product (the detection result and its exit code stand).

    The tools/call response body IS read: an MCP tool result can carry
    `result.isError: true` (rejected append, server-side error) behind an HTTP
    200 -- without this check a dead note would report success (gap flagged by
    ai-01 on PR #4251, 22:34Z). A body that is not parseable JSON-RPC does NOT
    fail the note (some transports answer SSE or empty on accepted calls), but
    an explicit isError does.
    """
    init_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2024-11-05",
                                       "capabilities": {},
                                       "clientInfo": {"name": client,
                                                      "version": "1.1"}}}).encode()
    call_body = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "roosync_dashboard",
                                       "arguments": arguments}}).encode()
    headers = {"Authorization": f"Bearer {bearer}",
               "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    base = url.rstrip("/")
    if not base.endswith(DASHBOARD_PATH):
        base += DASHBOARD_PATH

    # #4729 : phase courante + debut de phase. Le except ci-dessous est le
    # seul filet d'echec ; sans cet etat, une exception pendant la lecture
    # du corps et une exception d'establishment de session se ressemblent
    # exactement (le meme None, le meme message).
    where = {"phase": None, "t0": time.monotonic()}

    def record_phase(name, t0, extra=None):
        if telemetry is not None:
            entry = {"ms": round((time.monotonic() - t0) * 1000.0, 1)}
            if extra:
                entry.update(extra)
            telemetry.setdefault("phases", {})[name] = entry

    def post(body, extra=None, phase=None, read_phase=None):
        """One POST timed as `phase`. With `read_phase`, the response open
        is timed as `phase` and the BODY read as its own phase (#4729: a
        body-read timeout -- big archive, cut body -- is a different animal
        from an establishment timeout; both used to be the same None)."""
        req_headers = dict(headers)
        if extra:
            req_headers.update(extra)
        req = urllib.request.Request(base, data=body, headers=req_headers, method="POST")
        where["phase"], where["t0"] = phase, time.monotonic()
        with _dashboard_open(req, timeout=timeout, retry_stale=phase == "initialize") as resp:
            got = resp.headers
            if read_phase is not None:
                record_phase(phase, where["t0"])
                where["phase"], where["t0"] = read_phase, time.monotonic()
            raw = resp.read()
        if read_phase is not None:
            record_phase(read_phase, where["t0"], {"bytes": len(raw)})
        elif phase is not None:
            record_phase(phase, where["t0"])
        return got, raw

    def result_payload(raw):
        """First JSON-RPC result in the body, or None. Tolerates SSE framing
        (event: message\\ndata: {...}) and a non-JSON body (returns None --
        the note stands; only an explicit isError kills it)."""
        text = raw.decode("utf-8", "replace").strip()
        candidates = [text]
        candidates += [ln[len("data:"):].strip() for ln in text.splitlines()
                       if ln.startswith("data:")]
        for cand in candidates:
            try:
                decoded = json.loads(cand)
            except ValueError:
                continue
            if isinstance(decoded, dict) and isinstance(decoded.get("result"), dict):
                return decoded["result"]
        return None

    try:
        init_headers, _init_raw = post(init_body, phase="initialize")
        session_header = init_headers.get("mcp-session-id")
        extra = {"mcp-session-id": session_header} if session_header else None
        if extra:
            # notification -- no id, no response expected
            post(b'{"jsonrpc":"2.0","method":"notifications/initialized"}', extra,
                 phase="initialized")
        _call_headers, call_raw = post(call_body, extra, phase="tools-call",
                                       read_phase="lecture")
        where["phase"] = None  # body read OK: a later error is not a phase loss
        result = result_payload(call_raw)
        rejected = rejected_text_from_result(result)
        if rejected is not None:
            print(f"WARNING: dashboard call rejected server-side (isError) -- "
                  f"result NOT usable: {str(result)[:200]}", file=sys.stderr)
            if return_rejected_text:
                # #4643 : l'organe degraded classe les rejets serveur (coque
                # 0 octet vs vraie erreur) — le texte lui est rendu. Les
                # autres appelants gardent le None fail-closed.
                return rejected
            return None
        return result
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as exc:
        # HTTPException: a body cut mid-read (IncompleteRead) on a slow proxy
        # must stay a warning, not a traceback that replaces the exit code.
        phase = where["phase"] or "unknown"
        fail_ms = round((time.monotonic() - where["t0"]) * 1000.0, 1)
        if telemetry is not None and where["phase"] is not None:
            telemetry["failure"] = {
                "phase": where["phase"],
                "exception": type(exc).__name__,
                "elapsed_ms": fail_ms,
            }
        print(f"WARNING: dashboard call NOT completed ({exc}) -- signal is "
              f"best-effort, the caller's own verdict stands "
              f"[phase {phase}, {type(exc).__name__} after {fail_ms} ms]",
              file=sys.stderr)
        return None


def append_dashboard(arguments, url, bearer, timeout=10.0, client="stall-detector"):
    """One `roosync_dashboard` append. True on success.

    Thin bool wrapper over call_dashboard_tool -- append callers only need to
    know the note landed. Shared with check-degraded-escalations.py (#4517) so
    the fleet keeps ONE dashboard transport instead of two that drift apart --
    same reason check-mcp-seats.py imports handshake() rather than copying it.
    """
    return call_dashboard_tool(arguments, url, bearer, timeout=timeout,
                               client=client) is not None


def publish_dashboard_note(stalls, workspace, url, bearer, dash_type="workspace",
                           timeout=10.0, now=None):
    """Append the stall note to the lane dashboard. Returns True on success.

    Only the CALLER decides what is worth a note (waiting stalls); the
    transport itself lives in append_dashboard().
    """
    arguments = {
        "action": "append",
        "type": dash_type,
        "tags": ["WARN", "stall-detector"],
        "content": build_note_content(stalls, workspace),
        "messageId": build_note_id(stalls, now=now),
    }
    if dash_type == "workspace":
        arguments["workspace"] = workspace
    return append_dashboard(arguments, url, bearer, timeout=timeout)


def maybe_publish_dashboard_note(totals, stalls, workspace, url, bearer,
                                 dash_type="workspace", timeout=10.0, now=None):
    """Gate: only WAITING stalls are a signal. Returns True/False/None.

    `executing` is a transcript lag and `abandoned` a dead sidechain -- neither
    is something a human or a coordinator could still answer, so neither earns
    a note. Returns None when there is nothing to signal (no request made).

    Routing (#4243 volet 3): a workspace note lands on the dashboard of the
    workspace the stalled SESSION worked in (its transcript cwd), not on the
    detector's own -- the frozen lane reads its own dashboard, and po-2024
    re-posted CoursIA stalls to roo-extensions all day. Stalls whose transcript
    carried no cwd fall back to `workspace`. One append per target dashboard,
    each with its own digest-derived id (a set that changes on one dashboard
    must not be silenced by the dedup of another). Non-workspace dash types
    (machine/global) keep the single shared note.
    """
    waiting = [s for s in stalls if s["state"] == "waiting-suspected"]
    if not waiting:
        return None
    if dash_type != "workspace":
        return publish_dashboard_note(waiting, workspace, url, bearer,
                                      dash_type=dash_type, timeout=timeout, now=now)
    groups = {}
    for s in waiting:
        groups.setdefault(s.get("workspace") or workspace, []).append(s)
    published = False
    for target in sorted(groups):
        if publish_dashboard_note(groups[target], target, url, bearer,
                                  dash_type=dash_type, timeout=timeout, now=now):
            published = True
    return published


# --- selftest ---------------------------------------------------------------

def _rec(role, blocks, ts, uuid, sidechain=False, mid=None):
    message = {"role": role, "content": blocks}
    if mid:
        message["id"] = mid     # real transcripts always carry one (measured)
    entry = {"type": role, "uuid": uuid, "timestamp": ts, "message": message}
    if sidechain:
        entry["isSidechain"] = True
    return json.dumps(entry, ensure_ascii=False)


def _tool_use(tid, tool, command):
    return {"type": "tool_use", "id": tid, "name": tool, "input": {"command": command}}


def _tool_result(tid):
    return {"type": "tool_result", "tool_use_id": tid, "content": "ok"}


def selftest():
    """Synthetic fixtures covering the live signatures (exit 0 = pass)."""
    from datetime import timedelta
    base = now_utc()
    iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        state = Path(tmp) / "state"
        # One live Claude process, born 2 h before the fixture base: every stall
        # below (25-50 min old) is younger than it, i.e. possibly answerable.
        # Injected -- the real process table would make the verdicts machine-
        # dependent, and CI runs with no Claude process at all.
        LIVE_TWO_HOURS_AGO = [{"pid": "4242", "started": (base - timedelta(hours=2)).timestamp()}]

        def write(name, records):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(records) + "\n", encoding="utf-8")
            return path

        # 1. The measured incident shape: dangling Bash tool_use 30 min old -> flagged.
        write("proj-a/stalled.jsonl", [
            _rec("user", [{"type": "text", "text": "go"}], iso(base - timedelta(minutes=35)), "u1"),
            _rec("assistant", [_tool_use("t1", "Bash",
                "cd ../other && rm -f file; git status --short")],
                iso(base - timedelta(minutes=30)), "a1"),
        ])

        # 2. Fresh dangling tail (2 min) -- below the default 10 min threshold.
        write("proj-a/fresh.jsonl", [
            _rec("assistant", [_tool_use("t2", "Bash", "echo hi")],
                 iso(base - timedelta(minutes=2)), "a2"),
        ])

        # 3. Closed tool_use -> clean, whatever the age.
        write("proj-b/closed.jsonl", [
            _rec("assistant", [_tool_use("t3", "Bash", "echo done")],
                 iso(base - timedelta(hours=2)), "a3"),
            _rec("user", [_tool_result("t3")],
                 iso(base - timedelta(hours=2)), "u3"),
            _rec("assistant", [{"type": "text", "text": "finished"}],
                 iso(base - timedelta(hours=2)), "a4"),
        ])

        # 4. Session that simply ended on prose -> not a stall.
        write("proj-b/idle.jsonl", [
            _rec("assistant", [{"type": "text", "text": "au revoir"}],
                 iso(base - timedelta(hours=20)), "a5"),
        ])

        # 5. Sidechain dangling PowerShell -> flagged, sidechain marked.
        write("proj-c/side.jsonl", [
            _rec("assistant", [_tool_use("t5", "PowerShell", "Get-Thing -Verbose")],
                 iso(base - timedelta(minutes=45)), "a6", sidechain=True),
        ])

        # 6. Secret in the dangling command -> preview carries [REDACTED], never the value.
        write("proj-c/secret.jsonl", [
            _rec("assistant", [_tool_use("t6", "Bash",
                "curl -H 'Authorization: Bearer abcdef1234567890' https://x")],
                 iso(base - timedelta(minutes=25)), "a7"),
        ])

        # 7. Resume copy: the same uuid re-appended must not double-report.
        dup = _rec("assistant", [_tool_use("t7", "Bash", "echo dup")],
                   iso(base - timedelta(minutes=50)), "a8")
        write("proj-d/resumed.jsonl", [dup, dup])

        # 8. Abandoned sidechain: parent wrote AFTER the dangling tool_use -- the
        #    subagent was orphaned mid-wait (nit #4245, case 2d17885a): reported
        #    as abandoned, not as an answerable approval wait.
        write("proj-e/orphan.jsonl", [
            _rec("assistant", [_tool_use("t8", "Bash", "cd ../x && rm -f y")],
                 iso(base - timedelta(hours=3)), "a9", sidechain=True),
            _rec("assistant", [{"type": "text", "text": "parent moved on"}],
                 iso(base - timedelta(hours=2)), "a10"),
        ])

        # 12. #4311: MAIN session, a tool_use never closed, then a NEW assistant
        #     message two days later -- the turn moved on, so this wait is
        #     residue. Before the fix it stayed waiting-suspected forever and the
        #     WARN re-posted it every 2 h (measured po-2025 21/10: 2.3 to 6.6
        #     days of writes after the pending tool_use).
        write("proj-h/main-orphan.jsonl", [
            _rec("assistant", [_tool_use("t12", "Bash", "git status --short")],
                 iso(base - timedelta(days=2)), "a12", mid="msg_12a"),
            _rec("assistant", [{"type": "text", "text": "moving on"}],
                 iso(base - timedelta(minutes=20)), "a13", mid="msg_12b"),
        ])

        # 13. #4311 counterexample -- the mutant "just use the tail timestamp"
        #     dies here. Only records a LIVE wait can write: a hook/progress
        #     line, the tool_result of a PARALLEL sibling call, and a sibling
        #     content block of the SAME message.id (one message spans several
        #     lines). None of them proves the turn advanced: stay waiting.
        write("proj-h/main-live.jsonl", [
            _rec("assistant", [_tool_use("t13", "Bash", "npm run build")],
                 iso(base - timedelta(minutes=40)), "a14", mid="msg_13a"),
            _rec("assistant", [{"type": "text", "text": "sibling block"}],
                 iso(base - timedelta(minutes=39)), "a15", mid="msg_13a"),
            _rec("user", [_tool_result("other-tool")],
                 iso(base - timedelta(minutes=38)), "u13"),
            json.dumps({"type": "progress", "data": "hook fired",
                        "timestamp": iso(base - timedelta(minutes=37))},
                       ensure_ascii=False),
        ])

        totals, stalls = detect(root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                live_procs=LIVE_TWO_HOURS_AGO,
                                state_dir=Path(tmp) / "state")

        assert totals["stalls"] == 7, f"expected 7 stalls, got {totals['stalls']}: {stalls}"
        assert totals["abandoned"] == 2, totals
        by_key = {(s["project"], s["session"]): s for s in stalls}
        stuck = by_key[("proj-a", "stalled")]
        assert stuck["state"] == "waiting-suspected" and stuck["sidechain"] is False
        assert 29 <= stuck["age_min"] <= 31, stuck["age_min"]
        assert "cd ../other" in stuck["command"]
        assert ("proj-a", "fresh") not in by_key, "under-threshold tail must not report"
        assert ("proj-b", "closed") not in by_key and ("proj-b", "idle") not in by_key
        side = by_key[("proj-c", "side")]
        assert side["sidechain"] is True and side["tool"] == "PowerShell"
        assert side["state"] == "waiting-suspected", side  # no parent after: still answerable
        orphan = by_key[("proj-e", "orphan")]
        assert orphan["state"] == "abandoned" and orphan["sidechain"] is True, orphan
        # 12/13. Main-session retirement, and its counterexample: a later assistant
        # message with a DIFFERENT id retires the wait; progress/hook lines, a
        # sibling tool_result and a sibling block of the SAME message do not.
        main_orphan = by_key[("proj-h", "main-orphan")]
        assert main_orphan["state"] == "abandoned", main_orphan
        assert main_orphan["sidechain"] is False, main_orphan
        main_live = by_key[("proj-h", "main-live")]
        assert main_live["state"] == "waiting-suspected", main_live
        secret = by_key[("proj-c", "secret")]
        assert "abcdef1234567890" not in secret["command"], secret["command"]
        assert "[REDACTED]" in secret["command"]
        # 7. Resume copy: the re-appended uuid is skipped -- one report, not two.
        assert len([s for s in stalls if s["session"] == "resumed"]) == 1

        # 9. Hook-log join: a marker at/after the tool_use flips the verdict to executing.
        hook_dir = Path(tmp) / "hook"
        hook_dir.mkdir()
        hook_path = hook_dir / "tool-starts.jsonl"
        marker = {"ts": iso(base - timedelta(minutes=29, seconds=30)), "session_id": "stalled",
                  "tool": "Bash", "command": "cd ../other && rm -f file; git status --short"}
        hook_path.write_text(json.dumps(marker) + "\n", encoding="utf-8")
        _totals2, stalls2 = detect(root, 10.0, list(DEFAULT_TOOLS), 168.0, hook_log=hook_path,
                                   live_procs=LIVE_TWO_HOURS_AGO, state_dir=state)
        stuck2 = [s for s in stalls2 if s["session"] == "stalled"][0]
        assert stuck2["state"] == "executing", stuck2
        # Totals carry the adjudication split alongside the exit-code driver.
        assert _totals2["executing"] == 1 and _totals2["waiting"] == 4, _totals2
        assert _totals2["abandoned"] == 2, _totals2  # retired waits are not re-adjudicated

        # 11. Liveness (#4243 detector facet): the SAME dangling tail, two
        #     process tables. A live process older than the wait keeps the
        #     signal; a table where every process was born AFTER the wait
        #     proves the session is gone -- classified once, then never again.
        #     (The reported case: a 24/10 session re-announced on 27/10.)
        with tempfile.TemporaryDirectory() as live_tmp:
            live_root = Path(live_tmp)
            live_state = Path(live_tmp) / "state"
            (live_root / "proj-f").mkdir(parents=True)
            (live_root / "proj-g").mkdir(parents=True)
            stalled_ts = base - timedelta(hours=12)
            tail = [
                _rec("user", [{"type": "text", "text": "go"}], iso(stalled_ts - timedelta(minutes=1)), "u20"),
                _rec("assistant", [_tool_use("t20", "Bash", "git status --short")], iso(stalled_ts), "a20"),
            ]
            for proj, session in (("proj-f", "dead-a"), ("proj-g", "dead-b")):
                (live_root / proj / f"{session}.jsonl").write_text(
                    "\n".join(tail) + "\n", encoding="utf-8")

            alive_table = [{"pid": "11", "started": (stalled_ts - timedelta(hours=2)).timestamp()}]
            dead_table = [{"pid": "12", "started": (stalled_ts + timedelta(hours=4)).timestamp()}]

            # a) process alive and older than the wait -> still a signal.
            t_alive, s_alive = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                      live_procs=alive_table, state_dir=live_state)
            assert t_alive["waiting"] == 2, t_alive
            assert t_alive["abandoned_process"] == 0, t_alive
            assert {s["state"] for s in s_alive} == {"waiting-suspected"}, s_alive

            # b) only processes born AFTER the wait -> both are dead waits: not
            #    waiting (exit 2 stays clean), classified, and reported once.
            t_dead, s_dead = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                    live_procs=dead_table, state_dir=live_state)
            assert t_dead["waiting"] == 0, t_dead
            assert t_dead["abandoned_process"] == 2 and t_dead["stalls"] == 2, t_dead
            assert {s["state"] for s in s_dead} == {"abandoned-process"}, s_dead
            assert t_dead["already_classified"] == 0, t_dead
            saved = json.loads((live_state / "classified.json").read_text(encoding="utf-8"))
            assert saved["version"] == STATE_VERSION and len(saved["entries"]) == 2, saved

            # c) the next tick: same dead session, silent -- the whole point.
            t_again, s_again = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                      live_procs=dead_table, state_dir=live_state)
            assert t_again["stalls"] == 0 and s_again == [], (t_again, s_again)
            assert t_again["already_classified"] == 2, t_again

            # d) host cannot tell (enumeration failed) -> unknown, never dead:
            #    the conservative default keeps signalling.
            t_unknown, _s_unknown = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                           live_procs=None, state_dir=live_state)
            assert t_unknown["waiting"] == 2 and t_unknown["abandoned_process"] == 0, t_unknown

            # e) a NEW wait in the same session is a new key, so dedup does not
            #    swallow it: the retired wait stays silent, the next one reports.
            later_ts = base - timedelta(hours=10)
            (live_root / "proj-f" / "dead-a.jsonl").write_text(
                "\n".join(tail + [_rec("assistant", [_tool_use("t21", "Bash", "git log -1")],
                                       iso(later_ts), "a21")]) + "\n", encoding="utf-8")
            t_new, s_new = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                  live_procs=dead_table, state_dir=live_state)
            assert t_new["already_classified"] == 2, t_new    # both first waits retired
            assert t_new["abandoned_process"] == 1, t_new     # t21 reported once
            assert [s["session"] for s in s_new] == ["dead-a"], s_new

            # f) #4397 review pt 1: PS `{0:o}` emits 7 fractional digits and
            #    fromisoformat on Python <= 3.10 reads only 3 or 6 -- unnormalised
            #    rows were dropped SILENTLY, an empty table classified every wait
            #    dead. A 7-digit row must survive (truncated to microseconds),
            #    and a row that cannot be dated at all must degrade the table to
            #    unknown, never [].
            rows = _windows_rows(
                "123|2026-10-28T04:41:59.1234567Z\n"
                "456|2026-10-28T04:41:58.000000Z\n")
            assert rows is not None and len(rows) == 2, rows
            assert rows[0]["started"] == datetime(
                2026, 10, 28, 4, 41, 59, 123456, tzinfo=timezone.utc).timestamp(), rows[0]
            bad = _windows_rows("123|2026-10-28T04:41:59.1234567Z\n999|not-a-date\n")
            assert bad is None, bad
            assert liveness_of({"ts": iso(stalled_ts)}, bad) == "unknown"

            #    W1 (#4397 follow-up, same fail-to-silence class): rc=0 with an
            #    unusable stdout. A line that is not a row was skipped silently,
            #    so a garbage table read as [] -- "no live process" -- and every
            #    wait went dead. Nothing printed at all stays a legitimate empty
            #    table (a scheduled tick on a seat with no live session); a table
            #    that printed something but no row never is.
            assert _windows_rows("") == [], _windows_rows("")
            assert _windows_rows("\n \n") == [], _windows_rows("\n \n")
            unusable = _windows_rows("no pid here\nsecond noise line\n")
            assert unusable is None, unusable
            assert liveness_of({"ts": iso(stalled_ts)}, unusable) == "unknown"

            # g) #4397 review pt 2: a root that is not this host's projects
            #    tree is foreign (#4243 forensics copies) -- the host's own
            #    table must not classify foreign waits dead. No seam here:
            #    live_procs stays _AUTO so the REAL host table backs the
            #    verdict, and whatever it says (alive, empty, or unreadable)
            #    a foreign root forces unknown. Deterministic with the fix.
            t_foreign, s_foreign = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                          state_dir=live_state)
            assert t_foreign["waiting"] == 3, t_foreign  # t20a, t20b, t21 all live again
            assert t_foreign["abandoned_process"] == 0, t_foreign
            assert {s["state"] for s in s_foreign} == {"waiting-suspected"}, s_foreign

            #    W2 (#4397 follow-up): that half has no machine-independent
            #    witness -- where a claude.exe older than the fixtures always
            #    exists (ai-01), the REAL table alone says "possibly alive", so the
            #    guard could be neutralised and the selftest would stay green.
            #    Patch the enumeration to an EMPTY, entirely plausible table:
            #    without the guard those three foreign waits are dead by
            #    construction, with it they stay unknown.
            import contextlib
            import io
            real_live = globals()["live_claude_processes"]
            globals()["live_claude_processes"] = lambda *a, **k: []
            foreign_err = io.StringIO()
            try:
                with contextlib.redirect_stderr(foreign_err):
                    t_wit, s_wit = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                          state_dir=live_state)
            finally:
                globals()["live_claude_processes"] = real_live
            assert t_wit["waiting"] == 3 and t_wit["abandoned_process"] == 0, t_wit
            assert {s["state"] for s in s_wit} == {"waiting-suspected"}, s_wit
            assert "liveness unknown" in foreign_err.getvalue(), foreign_err.getvalue()

            # h) #4397 review (non-blocking): a malformed seam value must not
            #    crash the tick -- it degrades the table to unknown.
            os.environ["STALL_DETECTOR_LIVE_PROCESSES"] = "12@notanumber"
            try:
                t_seam, _s_seam = detect(live_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                                         state_dir=live_state)
                assert t_seam["waiting"] == 3 and t_seam["abandoned_process"] == 0, t_seam
            finally:
                del os.environ["STALL_DETECTOR_LIVE_PROCESSES"]

        # 14. #6097: per-session liveness, read from the client session
        #     registry (~/.claude/sessions/<pid>.json). The reported case: a
        #     lane stopped session A on purpose while session B stayed open --
        #     the per-host rule saw "a live process older than the wait" and
        #     kept announcing A as frozen for a whole day.
        with tempfile.TemporaryDirectory() as reg_tmp:
            reg_root = Path(reg_tmp)
            for proj in ("proj-i", "proj-j"):
                (reg_root / proj).mkdir(parents=True)
            wait_ts = base - timedelta(hours=3)
            for proj, session in (("proj-i", "sess-a"), ("proj-j", "sess-b")):
                (reg_root / proj / f"{session}.jsonl").write_text(
                    _rec("assistant", [_tool_use(f"t-{session}", "Bash", "sleep 40")],
                         iso(wait_ts), f"a-{session}") + "\n", encoding="utf-8")
            old = (wait_ts - timedelta(hours=2)).timestamp()   # born before the wait
            later = (wait_ts + timedelta(hours=1)).timestamp()  # born after it

            def registry(name, entries):
                """A registry folder: (pid, session_id, start_epoch) per entry."""
                folder = reg_root / f"reg-{name}"
                folder.mkdir()
                for pid, session, epoch in entries:
                    # The client's shape: procStart is a decimal STRING of
                    # 100-nanosecond units since 1601 (a JSON number would lose
                    # precision past 2^53).
                    filetime = ("" if epoch is None else
                                str(int(round((epoch + FILETIME_EPOCH_OFFSET_S) * 1e7))))
                    (folder / f"{pid}.json").write_text(json.dumps({
                        "pid": pid, "sessionId": session, "procStart": filetime,
                        "status": "busy"}), encoding="utf-8")
                return folder

            def run(name, table, entries=(), folder=None, root=None):
                return detect(root or reg_root, 10.0, list(DEFAULT_TOOLS), 168.0,
                              live_procs=table,
                              state_dir=reg_root / f"state-{name}",
                              sessions_dir=folder if folder is not None
                              else registry(name, entries))

            b_live = {"pid": "501", "started": old}

            # a) The reported case: A stopped on purpose (its entry stays, its
            #    pid is gone), B open and older than the wait. Today's rule
            #    keeps A signalling; the registry retires it.
            t_a, s_a = run("a", [b_live], [("500", "sess-a", old),
                                           ("501", "sess-b", old)])
            by = {s["session"]: s["state"] for s in s_a}
            assert by == {"sess-a": "abandoned-process",
                           "sess-b": "waiting-suspected"}, by
            assert t_a["waiting"] == 1 and t_a["abandoned_process"] == 1, t_a

            # b) The same wait with A's OWN process alive: still a signal. The
            #    dead entry of the previous pid does not hide the live one.
            t_b, s_b = run("b", [{"pid": "502", "started": old}, b_live],
                           [("500", "sess-a", old), ("502", "sess-a", old),
                            ("501", "sess-b", old)])
            by = {s["session"]: s["state"] for s in s_b}
            assert by == {"sess-a": "waiting-suspected",
                           "sess-b": "waiting-suspected"}, by
            assert t_b["waiting"] == 2 and t_b["abandoned_process"] == 0, t_b

            # c) No registry (older client, or the folder is gone): today's
            #    answer, unchanged -- the per-host rule alone.
            t_c, s_c = run("c", [b_live], folder=reg_root / "no-such-folder")
            assert t_c["waiting"] == 2 and t_c["abandoned_process"] == 0, t_c
            assert {s["state"] for s in s_c} == {"waiting-suspected"}, s_c

            # d) A reused pid is not proof: A's entry names 501, but the 501
            #    alive today was born long after A's process.
            t_d, s_d = run("d", [{"pid": "501", "started": later},
                                 {"pid": "502", "started": old}],
                           [("501", "sess-a", old), ("502", "sess-b", old)])
            by = {s["session"]: s["state"] for s in s_d}
            assert by == {"sess-a": "abandoned-process",
                           "sess-b": "waiting-suspected"}, by

            # e) A stale registry (nothing it describes is alive) is not
            #    trusted: today's rule stands.
            t_e, s_e = run("e", [b_live], [("500", "sess-a", old)])
            assert t_e["waiting"] == 2 and t_e["abandoned_process"] == 0, t_e
            assert {s["state"] for s in s_e} == {"waiting-suspected"}, s_e

            # f) An absent session is a death proof ONLY when the registry
            #    covers every live client process of the host. Here a live
            #    process is NOT described (an older client writes no file):
            #    today's rule stands.
            t_f, s_f = run("f", [{"pid": "501", "started": old},
                                 {"pid": "900", "started": old}],
                           [("501", "sess-b", old)])
            assert t_f["waiting"] == 2 and t_f["abandoned_process"] == 0, t_f
            assert {s["state"] for s in s_f} == {"waiting-suspected"}, s_f

            # g) Full coverage: every live process is described, so a session
            #    the registry does not name has no live process.
            t_g, s_g = run("g", [b_live], [("501", "sess-b", old)])
            by = {s["session"]: s["state"] for s in s_g}
            assert by == {"sess-a": "abandoned-process",
                           "sess-b": "waiting-suspected"}, by
            assert t_g["waiting"] == 1 and t_g["abandoned_process"] == 1, t_g

            # h) A process born AFTER the wait cannot have created it: the
            #    session was resumed in another process.
            t_h, s_h = run("h", [{"pid": "503", "started": later}, b_live],
                           [("503", "sess-a", later), ("501", "sess-b", old)])
            by = {s["session"]: s["state"] for s in s_h}
            assert by == {"sess-a": "abandoned-process",
                           "sess-b": "waiting-suspected"}, by

            # i) A live pid the registry cannot date is no proof either way.
            t_i, s_i = run("i", [{"pid": "504", "started": old}, b_live],
                           [("504", "sess-a", None), ("501", "sess-b", old)])
            assert t_i["waiting"] == 2 and t_i["abandoned_process"] == 0, t_i

            # j) The registry reader: only `<pid>.json` is opened, the `.key`
            #    sibling is never touched, and an unusable entry is skipped.
            folder = registry("j", [("505", "sess-a", old)])
            (folder / "505.deadbeef.key").write_text("not-a-registry", encoding="utf-8")
            (folder / "broken.json").write_text("{not json", encoding="utf-8")
            (folder / "list.json").write_text("[]", encoding="utf-8")
            (folder / "nosession.json").write_text(
                json.dumps({"pid": "506", "procStart": "1"}), encoding="utf-8")
            entries = client_sessions(folder)
            assert [e["session_id"] for e in entries] == ["sess-a"], entries
            assert entries[0]["pid"] == "505" and entries[0]["started"] is not None
            assert abs(entries[0]["started"] - old) < 0.001, entries[0]
            assert client_sessions(reg_root / "no-such-folder") is None
            assert client_sessions(None) is None

            # k) Review of #6110 (ai-01, 02/01): a sub-agent frozen inside a
            #    LIVE session. Its transcript is filed under the parent's
            #    folder and its stem (`agent-x1`) names no session the registry
            #    knows; paired with the stem under full coverage, the wait of
            #    a live session was retired as dead and never signalled again.
            #    The wait belongs to the session that OWNS the file.
            sub_root = reg_root / "sub"   # outside the tree of cases a) to j)
            sub_file = sub_root / "proj-k" / "sess-k" / "subagents" / "agent-x1.jsonl"
            sub_file.parent.mkdir(parents=True)
            sub_file.write_text(
                _rec("assistant", [_tool_use("t-agent", "Bash", "sleep 40")],
                     iso(wait_ts), "a-agent", sidechain=True) + "\n", encoding="utf-8")
            assert _owner_session_id(sub_file) == "sess-k"
            assert _owner_session_id(reg_root / "proj-i" / "sess-a.jsonl") == "sess-a"
            t_k, s_k = run("k", [b_live], [("501", "sess-k", old)], root=sub_root)
            assert {s["session"]: s["state"] for s in s_k} == {
                "agent-x1": "waiting-suspected"}, s_k
            assert t_k["waiting"] == 1 and t_k["abandoned_process"] == 0, t_k

            # l) The same file once the parent's process is gone, another
            #    session of the host being alive: the wait is abandoned.
            t_l, s_l = run("l", [b_live], [("500", "sess-k", old),
                                           ("501", "sess-z", old)], root=sub_root)
            assert {s["session"]: s["state"] for s in s_l} == {
                "agent-x1": "abandoned-process"}, s_l
            assert t_l["waiting"] == 0 and t_l["abandoned_process"] == 1, t_l

            # m) The client rule of the process table: an MCP server is not a
            #    session (ai-01, 02/01: 26 of the 43 "live clients" of that
            #    seat were `node.exe` under `.claude\mcp-runtimes`).
            for name, command_line, want in (
                ("claude.exe", r"C:\Users\x\AppData\Local\Programs\claude\claude.exe", True),
                ("claude.exe", r"C:\Users\x\claude.exe rg --ant-search-server", False),
                ("node.exe", r"node C:\Users\x\.claude\mcp-runtimes\playwright\cli.js", False),
                ("node.exe", r"node C:\Users\x\.claude\mcp-runtimes\searxng\cli.js", False),
                ("node.exe", r"node C:\Users\x\.vscode\extensions\anthropic.claude-code-2.1.358\dist\extension.js", False),
                ("node.exe", r"node C:\Users\x\npm\node_modules\@anthropic-ai\claude-code\cli.js", True),
                (None, "/usr/local/bin/claude --dangerously-skip-permissions", True),
                (None, "node /usr/local/bin/claude", True),
                (None, "/home/x/.local/share/claude/versions/2.1.358", True),
                (None, "node /home/x/.claude/mcp-runtimes/searxng/cli.js", False),
                (None, "node /usr/local/lib/node_modules/@anthropic-ai/claude-code/cli.js", True),
                (None, "/opt/claude/claude rg --ant-search-server", False),
                # A REAL Windows line carries its quotes (ai-01, 02/01): the
                # quoted shim and the quoted `Program Files` interpreter were
                # read as "not a client", and a live session left the table.
                ("node.exe", r'"node" "C:\Users\x\npm\node_modules\@anthropic-ai\claude-code\cli.js"', True),
                ("node.exe", r'"C:\Program Files\nodejs\node.exe" "C:\Users\x\npm\node_modules\@anthropic-ai\claude-code\cli.js"', True),
                ("node.exe", r'"node" "--max-old-space-size=8192" "C:\Users\x\npm\node_modules\@anthropic-ai\claude-code\cli.js" --resume', True),
                ("node.exe", r'"node" "C:\Users\x\.claude\mcp-runtimes\searxng\cli.js"', False),
                (None, '"/usr/local/bin/claude" --dangerously-skip-permissions', True),
            ):
                assert _is_client_process(name, command_line) is want, (name, command_line)
            # The Windows row parser drops the non-clients; a table left empty
            # that way is a real answer (no live client), and a row it cannot
            # date is still "unknown", never [].
            rows = _windows_rows(
                "10|2026-12-31T12:00:00.0000000Z|claude.exe|C:\\x\\claude.exe\n"
                "11|2026-12-31T12:00:01.0000000Z|node.exe|node C:\\x\\.claude\\mcp-runtimes\\searxng\\cli.js\n"
                "12|2026-12-31T12:00:02.0000000Z|claude.exe|C:\\x\\claude.exe rg --ant-search-server\n")
            assert [r["pid"] for r in rows] == ["10"], rows
            servers_only = _windows_rows(
                "11|2026-12-31T12:00:01.0000000Z|node.exe|node C:\\x\\.claude\\mcp-runtimes\\searxng\\cli.js\n")
            assert servers_only == [], servers_only
            assert _windows_rows("") == []
            err_undated = io.StringIO()
            with contextlib.redirect_stderr(err_undated):
                assert _windows_rows("11|not-a-date|claude.exe|C:\\x\\claude.exe\n") is None
            assert "unparseable start time" in err_undated.getvalue()

        # 10. Dashboard signal (#4243 attendu 3): waiting stalls reach the lane
        #     dashboard through the bots' JSON-RPC path -- initialize ->
        #     initialized -> tools/call, idempotent messageId, redacted content.
        #     Non-waiting verdicts earn no note; transport failure is swallowed.
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        requests_seen = []
        call_response = {"body": '{"jsonrpc":"2.0","id":3,"result":{}}',
                         "sse": False, "truncate": False}
        # #4729 recidive : modes de defaillance par phase. Le serveur peut
        # suspendre la N-ieme requete (open en timeout : phase initialize /
        # initialized / tools-call) ou servir les en-tetes puis suspendre le
        # corps (read en timeout : phase lecture). ThreadingHTTPServer : les
        # handlers suspendus ne serialisent pas les requetes suivantes.
        server_control = {"hang_request": None, "hang_body": False}

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8")
                requests_seen.append((self.path, dict(self.headers), body))
                is_call = '"tools/call"' in body
                if server_control["hang_request"] == len(requests_seen):
                    time.sleep(3.0)   # > client timeout: the OPEN times out
                    return
                if is_call and server_control["hang_body"]:
                    self.send_response(200)
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    time.sleep(3.0)   # body withheld: the READ times out
                    return
                self.send_response(200)
                self.send_header("mcp-session-id", "sess-1")
                if is_call and call_response["sse"]:
                    self.send_header("Content-Type", "text/event-stream")
                else:
                    self.send_header("Content-Type", "application/json")
                if is_call:
                    if call_response["sse"]:
                        payload = ("event: message\r\ndata: "
                                   + call_response["body"] + "\r\n\r\n").encode()
                    else:
                        payload = call_response["body"].encode()
                else:
                    payload = b'{"jsonrpc":"2.0","id":1,"result":{}}'
                if is_call and call_response["truncate"]:
                    # Announce more bytes than sent: the client read raises IncompleteRead.
                    self.send_header("Content-Length", str(len(payload) + 100))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{srv.server_port}"

        # Gate: nothing waiting-only -> no request at all.
        assert maybe_publish_dashboard_note({"waiting": 0}, [], "roo-extensions",
                                            base_url, "tok") is None
        assert len(requests_seen) == 0
        # Gate: executing/abandoned entries in the set earn no note line.
        assert maybe_publish_dashboard_note(_totals2, stalls2, "roo-extensions",
                                            base_url, "tok") is True
        assert len(requests_seen) == 3, [r[0] for r in requests_seen]
        init_path, init_headers, _init_body = requests_seen[0]
        assert init_path.endswith(DASHBOARD_PATH), init_path
        assert init_headers.get("Authorization") == "Bearer tok"
        assert json.loads(requests_seen[1][2])["method"] == "notifications/initialized"
        call = json.loads(requests_seen[2][2])
        assert call["params"]["name"] == "roosync_dashboard"
        args = call["params"]["arguments"]
        assert args["action"] == "append" and args["type"] == "workspace"
        assert args.get("workspace") == "roo-extensions"
        assert "WARN" in args["tags"] and "stall-detector" in args["tags"]
        assert args["messageId"].startswith(f"stall-detector-{_host()}-"), args["messageId"]
        # Only waiting stalls earn note lines: executing (stalled, flipped by the
        # hook-log join) and abandoned (orphan) are excluded; secret stays redacted.
        assert "proj-d/resumed" in args["content"] and "proj-c/secret" in args["content"]
        assert "[REDACTED]" in args["content"]
        assert "proj-a/stalled" not in args["content"]  # executing -> not a signal
        assert "proj-e/orphan" not in args["content"]    # abandoned -> not a signal
        # HTTP headers are case-insensitive (urllib capitalizes keys on send):
        # the initialize session id must propagate to the tools/call request.
        call_headers = {k.lower(): v for k, v in requests_seen[2][1].items()}
        assert call_headers.get("mcp-session-id") == "sess-1", call_headers.get("mcp-session-id")
        # 10b. An isError tool result behind HTTP 200 must fail the note
        #      (gap flagged by ai-01 on PR #4251: the body was never read).
        call_response["body"] = json.dumps({"jsonrpc": "2.0", "id": 3,
                                            "result": {"isError": True,
                                                       "content": [{"type": "text",
                                                                    "text": "append denied"}]}})
        assert maybe_publish_dashboard_note(_totals2, stalls2, "roo-extensions",
                                            base_url, "tok") is False
        # 10c. SSE framing: the result rides a data: line -- still parsed,
        #      and a non-error SSE result confirms the note.
        call_response["body"] = '{"jsonrpc":"2.0","id":3,"result":{}}'
        call_response["sse"] = True
        assert maybe_publish_dashboard_note(_totals2, stalls2, "roo-extensions",
                                            base_url, "tok") is True
        # 10d. A body cut mid-read (IncompleteRead, an http.client.HTTPException)
        #      stays best-effort: False, no traceback over the exit code.
        call_response["sse"] = False
        call_response["truncate"] = True
        assert maybe_publish_dashboard_note(_totals2, stalls2, "roo-extensions",
                                            base_url, "tok") is False
        call_response["truncate"] = False
        # 10e. #4729 recidive (18/11) : un timeout NOMME sa phase. Quatre
        #      temoins deterministes, un par phase MCP — le serveur suspend
        #      le stade vise, la telemetrie et le stderr disent LEQUEL. Sur
        #      la base, tout echec se ressemblait : None, puis « sans
        #      contenu » — deux archives muettes A TRAVERS la relance, la
        #      meme archive servie en 154 ms juste apres, cause inconnue.
        tel = {}
        ok = call_dashboard_tool({"action": "list"}, base_url, "tok",
                                 timeout=5.0, telemetry=tel)
        assert ok is not None
        assert set(tel["phases"]) == {"initialize", "initialized",
                                      "tools-call", "lecture"}, tel
        assert tel["phases"]["lecture"]["bytes"] == \
            len(call_response["body"].encode()), tel
        assert "failure" not in tel, tel
        for phase_name, hang_request, hang_body in (
                ("initialize", 1, False),
                ("initialized", 2, False),
                ("tools-call", 3, False),
                ("lecture", None, True)):
            server_control["hang_request"] = (
                len(requests_seen) + hang_request if hang_request else None)
            server_control["hang_body"] = hang_body
            hung_err = io.StringIO()
            t = {}
            try:
                with contextlib.redirect_stderr(hung_err):
                    hung = call_dashboard_tool({"action": "list"}, base_url,
                                               "tok", timeout=0.5, telemetry=t)
            finally:
                server_control["hang_request"] = None
                server_control["hang_body"] = False
            assert hung is None, (phase_name, hung)
            assert t.get("failure", {}).get("phase") == phase_name, (phase_name, t)
            assert t["failure"]["exception"], t
            assert t["failure"]["elapsed_ms"] >= 400.0, (phase_name, t)
            assert f"phase {phase_name}" in hung_err.getvalue(), \
                (phase_name, hung_err.getvalue())
            # the failing phase earned no successful timing entry
            assert phase_name not in t.get("phases", {}), (phase_name, t)
        # Transport failure: best-effort -> False, no raise.
        srv.shutdown()
        srv.server_close()
        assert maybe_publish_dashboard_note(_totals2, stalls2, "roo-extensions",
                                            "http://127.0.0.1:1", "tok",
                                            timeout=2.0) is False

    print("selftest OK: dangling shell tool_use flags a stall; fresh tail and closed")
    print("             tool_use stay silent; prose-ending session ignored; sidechain")
    print("             marked; secret values redacted in previews; resume copies")
    print("             deduped; orphaned sidechain retired as abandoned; hook-log")
    print("             marker adjudicates waiting vs executing; a main-session wait")
    print("             retired only by a LATER assistant message with a DIFFERENT")
    print("             message.id, while hook lines, sibling results and same-id")
    print("             blocks keep it waiting; a wait older than")
    print("             every live process is classified dead ONCE and never")
    print("             re-signalled, while a live older process keeps the signal")
    print("             and an unreadable process table stays conservative; a")
    print("             wait is paired with ITS session's process through the")
    print("             client registry (a stopped session is retired even next")
    print("             to a live one, a reused pid or a resumed process is not")
    print("             proof of life, and an absent or stale registry falls")
    print("             back to the per-host rule); a sub-agent's wait is paired")
    print("             with the session that owns the file, and only the client")
    print("             processes enter the table (MCP servers and the IDE search")
    print("             helper never do); dashboard signal gated to waiting stalls,")
    print("             best-effort, and failed by a server-side isError (SSE")
    print("             framing tolerated).")
    return EXIT_CLEAN


def main():
    parser = argparse.ArgumentParser(
        description="Detect sessions stalled on an approval wait (issue #4243, volet 3).")
    parser.add_argument("--root", type=Path, default=DEFAULT_PROJECTS_ROOT,
                        help="scan this directory recursively (default: ~/.claude/projects)")
    parser.add_argument("--min-minutes", type=float, default=10.0,
                        help="report stalls older than this many minutes (default: 10)")
    parser.add_argument("--tools", default=",".join(DEFAULT_TOOLS),
                        help="comma-separated tool names to watch (default: Bash,PowerShell)")
    parser.add_argument("--active-hours", type=float, default=168.0,
                        help="only read session files modified within this window "
                             "(default: 168). A pre-filter, not a liveness proof: "
                             "mtime is the last write of the transcript, which can "
                             "be days after the pending tool_use (#4311)")
    parser.add_argument("--hook-log", type=Path, default=None, metavar="PATH",
                        help="adjudicate each stall with the log-tool-start journal "
                             "(#4214): PATH and PATH.1 are indexed, a marker at/after "
                             "the tool_use means the command executes (transcript lag), "
                             "no marker means approval wait suspected")
    parser.add_argument("--sessions-dir", type=Path, default=None, metavar="PATH",
                        help="client session registry pairing each live process "
                             "with its session (#6097): the folder holding one "
                             "<pid>.json per running client process (default: "
                             "~/.claude/sessions, or STALL_DETECTOR_SESSIONS_DIR; "
                             "the env value 'off' disables it -- the per-host "
                             "rule then stands alone)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--dashboard", action="store_true",
                        help="append a WARN note to the lane dashboard when WAITING "
                             "stalls are found (#4243 volet 3) -- needs a bearer "
                             "(--dashboard-bearer or MCP_PROXY_BEARER env); best-effort, "
                             "never changes the exit code")
    parser.add_argument("--dashboard-url", default=None, metavar="URL",
                        help="mcp-proxy base URL for the dashboard signal (default: "
                             "MCP_PROXY_BASE_URL env or https://mcp-tools.myia.io)")
    parser.add_argument("--dashboard-bearer", default=None, metavar="TOKEN",
                        help="bearer token for the mcp-proxy (default: MCP_PROXY_BEARER env)")
    parser.add_argument("--dashboard-type", choices=["workspace", "machine", "global"],
                        default="workspace",
                        help="dashboard the signal lands on (default: workspace)")
    parser.add_argument("--dashboard-workspace", default="roo-extensions", metavar="NAME",
                        help="fallback workspace dashboard for stalls whose "
                             "transcript carries no cwd -- stalls route to "
                             "their own session's workspace (#4243 volet 3)")
    parser.add_argument("--dashboard-timeout", type=float, default=10.0, metavar="SECONDS",
                        help="per-request timeout of the dashboard signal (default: 10); "
                             "a scheduled tick can afford more -- on the proxied path a "
                             "dashboard call above 5 s had a 23 s median on 19/10")
    parser.add_argument("--selftest", action="store_true", help="run synthetic fixture validation and exit")
    args = parser.parse_args()

    if args.selftest:
        sys.exit(selftest())

    root = args.root.resolve()
    if not root.exists():
        print(f"ERROR: target not found: {root}", file=sys.stderr)
        sys.exit(EXIT_ERROR)
    tools = [t.strip() for t in args.tools.split(",") if t.strip()] or list(DEFAULT_TOOLS)
    totals, stalls = detect(root, args.min_minutes, tools, args.active_hours,
                            hook_log=args.hook_log, as_json=args.json,
                            sessions_dir=args.sessions_dir if args.sessions_dir
                            else _AUTO)
    if args.dashboard:
        bearer = args.dashboard_bearer or os.environ.get("MCP_PROXY_BEARER")
        if not bearer:
            print("WARNING: --dashboard without bearer (--dashboard-bearer or "
                  "MCP_PROXY_BEARER env) -- dashboard signal skipped", file=sys.stderr)
        else:
            url = (args.dashboard_url or os.environ.get("MCP_PROXY_BASE_URL")
                   or DEFAULT_DASHBOARD_URL)
            maybe_publish_dashboard_note(totals, stalls, args.dashboard_workspace, url,
                                         bearer, dash_type=args.dashboard_type,
                                         timeout=args.dashboard_timeout)
    if totals["waiting"] > 0:
        sys.exit(EXIT_FINDINGS)
    sys.exit(EXIT_CLEAN)


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()
