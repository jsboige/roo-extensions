#!/usr/bin/env python3
"""session-ends.py — census of Claude Code session ends, per lane and per seat (#5336 organ 1).

For every top-level Claude Code transcript of the seat (``~/.claude/projects/*/*.jsonl``;
sub-agent transcripts under ``<project>/<uuid>/subagents/`` are NOT sessions and are not
counted) this script reports the first and last stamped record, the file size, and the
cause of the session end when that cause is measured:

* ``ouverte``          the session registry (``~/.claude/sessions/<pid>.json``, same liveness
                       probe as session-view.py, #4694) says the process is alive: not an end;
* ``fermeture-propre`` a closure marker is in the read window (a dashboard append tagged
                       ``DONE``, an append whose content starts with ``[HANDOVER]``, or a
                       write of ``memory/handover-<lane>.md``), no invite came after the last
                       marker, no work tool was called after it, and the last assistant
                       record stops on ``end_turn``;
* ``redemarrage``      no clean closure, and a Windows boot (System event log 6005) follows
                       the last record within ``--boot-window-seconds`` (the gap is printed);
* ``indeterminee``     counted APART, never « coupee », with a reason:
                       ``sommet-jumeau`` (the last row the store holds for the session is a
                       twinned top, #5266), ``fin-figee-store`` (the store end is frozen and
                       the twinned-top check could not clear it), ``transcript-illisible``,
                       ``fenetre-de-lecture-insuffisante`` (no marker found and the file is
                       larger than the read cap);
* ``inconnue``         the rest, with the reason the clean-closure test failed
                       (``sans-marqueur``, ``invite-apres-marqueur``,
                       ``travail-apres-marqueur``, ``arret-sans-end_turn``).

Calibration (myia-po-2024, 2026-12-20, 616 transcripts) — the rule is the one the measures
kept, not the first draft: "marker + no invite after" alone misclassified 15 sessions with a
boot gap <= 300 s (13 stopping on ``tool_use``) and 140 sessions that kept calling work tools
after the marker (founding case of #5336 included: a handover file was written 05:10:39Z,
then 79 assistant records and 84 work-tool calls followed, stop ``tool_use``, reboot 54 s
later). With ``stop_reason == end_turn`` and no work tool after the marker: 90 closed
sessions, 82 of them with the last record <= 300 s after the marker; the 2 outliers are a
clean handover followed 80 min later by a stray ``pr-link`` record (so the delta is NOT part
of the rule) and a session woken by a non-invite message. The boot window of 300 s sits in
a measured valley: 31 cut sessions rebooted 31-137 s after their last record, the next gap
is 419 s. Boots are System event log 6005 (26 events on the seat, 2026-10-23 .. 2026-12-18).

Twinned top (#5266, ai-01 requirement of 19/12 13:09Z): the store writer anchors a batch on
an exact row identity (role, timestamp, detector content); when the transcript holds two rows
with that identity at the top, the anchor is ambiguous and the append is held — the session's
stored end is frozen on a twinned top. ``--store-frozen`` takes the JSON of
``scripts/pg/probe-frozen-session-ends.mjs`` (key ``frozen_all_1h``: ``task_id``,
``machine_id``, ``last_msg_ts`` …). For a frozen session of this seat the transcript is
searched (backwards from EOF, bounded by ``--twin-scan-max-bytes``) for the rows stamped
``last_msg_ts`` and their identities are counted: two identical rows -> ``indeterminee`` /
``sommet-jumeau``; one row -> the transcript classification stands; not reached within the
budget -> ``indeterminee`` / ``fin-figee-store`` (the twinned case cannot be ruled out, so
no reboot verdict), unless the transcript itself proves a clean closure.
Frozen entries without a local transcript (other seats) are listed ``indeterminee`` /
``fin-figee-store`` too. ``--store-list`` takes the JSON of ``conversation_browser list``
(``conversations[].taskId`` + ``metadata``): conversations without a local transcript are
listed ``indeterminee`` / ``siege-sans-transcript``.

What the organ never prints: message content, tool input or output, full paths,
``firstUserMessage``. Ids, timestamps, workspace names and structural types only.

Exit codes: 0 measured; 2 nothing measured (projects directory unreadable, input file
unreadable or malformed).
"""

from __future__ import annotations

import argparse
import bisect
import datetime
import importlib.util
import json
import ntpath
import os
import re
import socket
import subprocess
import sys
import time
from collections import Counter

ORGAN = "session-ends"
ISSUE = 5336

DEFAULT_BOOT_WINDOW_SECONDS = 300.0
DEFAULT_WINDOW_START_BYTES = 256 * 1024
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_TWIN_SCAN_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_TWIN_CHUNK_BYTES = 16 * 1024 * 1024
DEFAULT_BOOT_EVENTS_MAX = 2000
DEFAULT_TOP = 25
HEAD_BYTES = 64 * 1024
BOOT_REST_MS = 3600 * 1000

CAUSE_OUVERTE = "ouverte"
CAUSE_FERMETURE_PROPRE = "fermeture-propre"
CAUSE_REDEMARRAGE = "redemarrage"
CAUSE_INDETERMINEE = "indeterminee"
CAUSE_INCONNUE = "inconnue"
# display / seeded order
CAUSES = (CAUSE_OUVERTE, CAUSE_FERMETURE_PROPRE, CAUSE_INDETERMINEE, CAUSE_REDEMARRAGE, CAUSE_INCONNUE)

REASON_SOMMET_JUMEAU = "sommet-jumeau"
REASON_FIN_FIGEE_STORE = "fin-figee-store"
REASON_TRANSCRIPT_ILLISIBLE = "transcript-illisible"
REASON_FENETRE_INSUFFISANTE = "fenetre-de-lecture-insuffisante"
REASON_SIEGE_SANS_TRANSCRIPT = "siege-sans-transcript"

REASON_SANS_MARQUEUR = "sans-marqueur"
REASON_INVITE_APRES_MARQUEUR = "invite-apres-marqueur"
REASON_TRAVAIL_APRES_MARQUEUR = "travail-apres-marqueur"
REASON_ARRET_SANS_END_TURN = "arret-sans-end_turn"

# Tool calls that mean the session is still doing work. Calibrated: with this set, the
# clean-closure rule no longer keeps a session that posted [DONE] and then kept working.
WORK_TOOLS = frozenset({
    "Bash", "Edit", "Write", "PowerShell", "NotebookEdit",
    "mcp__jupyter-papermill__add_cell", "mcp__jupyter-papermill__update_cell",
    "mcp__jupyter-papermill__write_notebook", "mcp__jupyter-papermill__execute_notebook_cell",
})

HANDOVER_FILE_RE = re.compile(r"memory[/\\]handover-[^/\\]+\.md$")
BOOT_EVENT_QUERY = "*[System[(EventID=6005)]]"
_BOOT_TS_RE = re.compile(rb"SystemTime=['\"]([^'\"]+)['\"]")
_ISO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$")


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def to_epoch(value):
    """ISO-8601 timestamp -> epoch seconds. Accepts a trailing Z, a fraction of any
    length (truncated to microseconds) and an explicit offset."""
    text = value.strip()
    match = _ISO_RE.match(text)
    if not match:
        raise ValueError("not an ISO-8601 timestamp: %r" % (value,))
    base, fraction, offset = match.groups()
    if offset in (None, "Z"):
        offset = "+00:00"
    fraction_text = ("." + fraction[:6]) if fraction else ""
    return datetime.datetime.fromisoformat(base + fraction_text + offset).timestamp()


def iso_from_epoch(epoch):
    if epoch is None:
        return None
    return datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _record_epoch(record):
    timestamp = record.get("timestamp")
    if not isinstance(timestamp, str):
        return None
    try:
        return to_epoch(timestamp)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Boot history (Windows System event log, event 6005)
# ---------------------------------------------------------------------------

def read_boots_file(path):
    """One ISO-8601 UTC timestamp per line -> sorted epoch list."""
    boots = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                boots.append(to_epoch(text))
    boots.sort()
    return boots


def query_boot_events(max_events=DEFAULT_BOOT_EVENTS_MAX):
    """Read System event log 6005 (logged by the Event Log service at boot) via wevtutil.
    Returns (sorted epoch list, truncated) or (None, False) when the history cannot be
    read (non-Windows seat, wevtutil missing, access denied, timeout ...).
    None means unknown, never empty."""
    try:
        completed = subprocess.run(
            ["wevtutil", "qe", "System", "/q:" + BOOT_EVENT_QUERY,
             "/rd:true", "/c:%d" % max_events, "/f:xml"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None, False
    if completed.returncode != 0:
        return None, False
    boots = []
    for match in _BOOT_TS_RE.finditer(completed.stdout):
        try:
            boots.append(to_epoch(match.group(1).decode("ascii", "ignore")))
        except ValueError:
            continue
    if not boots:
        return None, False
    boots = sorted(set(boots))
    return boots, len(boots) >= max_events


def next_boot_after(boots, epoch):
    """First boot strictly after epoch, or None (boots is sorted)."""
    if not boots:
        return None
    index = bisect.bisect_right(boots, epoch)
    return boots[index] if index < len(boots) else None


def boot_verdict_for(last_record, boots, next_boot, gap, window_seconds):
    if not boots:
        return "historique-absent"
    if next_boot is None:
        return "aucun-boot-apres"
    if gap is not None and gap <= window_seconds:
        return "dans-fenetre"
    return "hors-fenetre"


# ---------------------------------------------------------------------------
# Session registry liveness (socle session-view.py, #4694)
# ---------------------------------------------------------------------------

def _load_session_view():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session-view.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("session_view", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SESSION_VIEW = _load_session_view()


def probe_process(pid):
    """Process creation probe; tests replace this attribute, no real process is touched."""
    if _SESSION_VIEW is None:
        return None
    return _SESSION_VIEW.probe_process(pid)


def alive_session_ids(sessions_dir, now_ms):
    """Session ids whose process is alive: classify() != mort, same rule as session-view.py."""
    alive = set()
    if _SESSION_VIEW is None:
        return alive
    try:
        names = sorted(os.listdir(sessions_dir))
    except OSError:
        return alive
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(sessions_dir, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or not isinstance(record.get("pid"), int):
            continue
        try:
            start = probe_process(record["pid"])
            status, _age = _SESSION_VIEW.classify(record, start, now_ms, BOOT_REST_MS)
        except Exception:
            continue
        if status != _SESSION_VIEW.STATUS_MORT:
            session_id = record.get("sessionId")
            if isinstance(session_id, str):
                alive.add(session_id)
    return alive


# ---------------------------------------------------------------------------
# Transcript reading (head + growing tail window)
# ---------------------------------------------------------------------------

def is_invite(record):
    """Start of a user-facing turn: type user, not meta, not a compaction summary,
    string content or a block list holding text and no tool_result."""
    if record.get("type") != "user" or record.get("isMeta") or record.get("isCompactSummary"):
        return False
    message = record.get("message")
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        kinds = [block.get("type") for block in content if isinstance(block, dict)]
        return "tool_result" not in kinds and "text" in kinds
    return False


def _marker_of(tool_name, payload):
    """Closure marker carried by one tool call, or None."""
    if "roosync_dashboard" in tool_name and payload.get("action") == "append":
        tags = payload.get("tags") or []
        content = payload.get("content") if isinstance(payload.get("content"), str) else ""
        if any(isinstance(tag, str) and tag.upper() == "DONE" for tag in tags) \
                or content.lstrip().startswith("[DONE]"):
            return "DONE-append"
        if content.lstrip().startswith("[HANDOVER]"):
            return "HANDOVER-append"
    if tool_name in ("Write", "Edit"):
        file_path = payload.get("file_path") or payload.get("path") or ""
        if isinstance(file_path, str) and HANDOVER_FILE_RE.search(file_path):
            return "handover-file"
    return None


def parse_records(lines):
    """Walk JSONL lines and keep only what classification needs: timestamps, record
    types, tool names, stop reasons, closure markers, the workspace cwd. Message
    content is never retained."""
    last_record = None
    markers = []      # (kind, epoch)
    invites = []      # epoch
    assistants = []   # (epoch | None, stop_reason, [tool names])
    cwd = None
    for line in lines:
        if b'"timestamp":"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if cwd is None and isinstance(record.get("cwd"), str) and record["cwd"]:
            cwd = record["cwd"]
        epoch = _record_epoch(record)
        if epoch is not None and (last_record is None or epoch > last_record):
            last_record = epoch
        record_type = record.get("type")
        if record_type == "user" and is_invite(record):
            if epoch is not None:
                invites.append(epoch)
        elif record_type == "assistant":
            message = record.get("message") if isinstance(record.get("message"), dict) else {}
            names = []
            content = message.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    tool_name = block.get("name") or ""
                    names.append(tool_name)
                    payload = block.get("input") if isinstance(block.get("input"), dict) else {}
                    if epoch is not None:
                        marker = _marker_of(tool_name, payload)
                        if marker is not None:
                            markers.append((marker, epoch))
            assistants.append((epoch, message.get("stop_reason"), names))
    return {"last_record": last_record, "markers": markers, "invites": invites,
            "assistants": assistants, "cwd": cwd}


def read_tail_lines(path, size, window):
    start = max(0, size - window)
    with open(path, "rb") as handle:
        handle.seek(start)
        data = handle.read(size - start)
    lines = data.split(b"\n")
    if start > 0 and lines:
        lines = lines[1:]  # first line is a fragment
    return lines


def scan_transcript(path, size, window_start, max_bytes):
    """Read the tail window, growing x4 until a closure marker shows up (or the file /
    the cap is reached). Returns (parsed, window_bytes, capped)."""
    window = min(window_start, max_bytes)
    while True:
        parsed = parse_records(read_tail_lines(path, size, window))
        if parsed["markers"] or window >= max_bytes or window >= size:
            break
        window = min(window * 4, max_bytes)
    capped = window >= max_bytes and size > window
    return parsed, window, capped


def read_head_first_ts(path):
    """Earliest record timestamp in the first HEAD_BYTES of the transcript."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(HEAD_BYTES)
    except OSError:
        return None
    lines = data.split(b"\n")
    if len(data) == HEAD_BYTES and lines:
        lines = lines[:-1]  # last line may be truncated
    best = None
    for line in lines:
        if b'"timestamp":"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        epoch = _record_epoch(record)
        if epoch is not None and (best is None or epoch < best):
            best = epoch
    return best


def evaluate_closure(parsed):
    """Evaluate the clean-closure rule on the parsed window. None when no closure
    marker is in the window."""
    markers = parsed["markers"]
    if not markers:
        return None
    kind, epoch = max(markers, key=lambda item: item[1])
    invites_after = sum(1 for ts in parsed["invites"] if ts > epoch)
    after = [item for item in parsed["assistants"] if item[0] is not None and item[0] > epoch]
    tools = Counter()
    for _epoch, _stop, names in after:
        tools.update(names)
    work_after = sum(count for name, count in tools.items() if name in WORK_TOOLS)
    last_stop_after = after[-1][1] if after else None
    return {
        "marker": kind,
        "marker_ts": iso_from_epoch(epoch),
        "invites_after": invites_after,
        "assistants_after": len(after),
        "work_tools_after": work_after,
        "last_stop_after": last_stop_after,
        "clean": invites_after == 0 and work_after == 0 and last_stop_after == "end_turn",
    }


def decide_cause(*, alive, twin, store_frozen, capped, closure, has_timestamp,
                 boot_gap, boot_window_seconds):
    """Return (cause, reason). ``twin``: True (twinned top), False (top cleared),
    None (not evaluated / could not be checked)."""
    if alive:
        return CAUSE_OUVERTE, None
    if twin is True:
        return CAUSE_INDETERMINEE, REASON_SOMMET_JUMEAU
    if not has_timestamp:
        return CAUSE_INDETERMINEE, REASON_TRANSCRIPT_ILLISIBLE
    if closure is None and capped:
        return CAUSE_INDETERMINEE, REASON_FENETRE_INSUFFISANTE
    if closure is not None and closure["clean"]:
        return CAUSE_FERMETURE_PROPRE, None
    if store_frozen and twin is None:
        # the transcript does not prove a clean closure and the twinned-top case could
        # not be ruled out: no "coupée" verdict on a frozen stored end
        return CAUSE_INDETERMINEE, REASON_FIN_FIGEE_STORE
    if boot_gap is not None and boot_gap <= boot_window_seconds:
        return CAUSE_REDEMARRAGE, None
    if closure is None:
        return CAUSE_INCONNUE, REASON_SANS_MARQUEUR
    if closure["invites_after"] > 0:
        return CAUSE_INCONNUE, REASON_INVITE_APRES_MARQUEUR
    if closure["work_tools_after"] > 0:
        return CAUSE_INCONNUE, REASON_TRAVAIL_APRES_MARQUEUR
    return CAUSE_INCONNUE, REASON_ARRET_SANS_END_TURN


# ---------------------------------------------------------------------------
# Twinned stored top (#5266)
# ---------------------------------------------------------------------------

def extract_content(content, max_len=400):
    """Replicates claude-storage-detector.ts extractContent (maxLength 400): the row
    identity the store writer compares is (role, timestamp, this text)."""
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        results = []
        texts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                raw = block.get("content")
                if isinstance(raw, list):
                    raw = "".join(
                        part.get("text", "") for part in raw
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    )
                elif not isinstance(raw, str):
                    raw = ""
                results.append("[tool_result] Result: " + raw)
            elif block.get("type") == "text" and block.get("text"):
                texts.append(block["text"])
        text = "\n\n".join(results + texts)
    if len(text) > max_len:
        half = max_len // 2
        return text[:half] + "..." + text[-half:]
    return text


def check_stored_top(path, size, top_ts, max_bytes=DEFAULT_TWIN_SCAN_MAX_BYTES,
                     chunk_bytes=DEFAULT_TWIN_CHUNK_BYTES):
    """Count the transcript rows stamped at the stored top (last_msg_ts) by identity.

    Scans backwards from EOF in chunks until the timestamp shows up or max_bytes have
    been read, then counts identities over that chunk and its two neighbours.

    Returns one of: ``twinned`` (>= 2 rows share one identity),
    ``not-twinned``, ``not-found`` (timestamp absent from the transcript),
    ``out-of-budget`` (timestamp sits further from EOF than max_bytes)."""
    if not top_ts:
        return "not-found"
    needle = ('"timestamp":"' + top_ts + '"').encode("utf-8", "ignore")
    read = 0
    position = size
    found_at = None
    with open(path, "rb") as handle:
        while position > 0 and read < max_bytes:
            start = max(0, position - chunk_bytes)
            handle.seek(start)
            data = handle.read(position - start)
            read += len(data)
            if needle in data:
                found_at = start
                break
            position = start
        if found_at is None:
            return "out-of-budget" if position > 0 else "not-found"
        low = max(0, found_at - chunk_bytes)
        high = min(size, found_at + 2 * chunk_bytes)
        handle.seek(low)
        data = handle.read(high - low)
    lines = data.split(b"\n")
    if low > 0 and lines:
        lines = lines[1:]
    identities = Counter()
    for line in lines:
        if needle not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("type") not in ("user", "assistant"):
            continue
        if record.get("timestamp") != top_ts:
            continue
        message = record.get("message")
        if not isinstance(message, dict) or not message:
            continue
        role = message.get("role") or record.get("type")
        identities[(role, extract_content(message.get("content")))] += 1
    if not identities:
        return "not-found"
    if max(identities.values()) >= 2:
        return "twinned"
    return "not-twinned"


def _twin_value(check_result):
    if check_result == "twinned":
        return True
    if check_result == "not-twinned":
        return False
    return None


# ---------------------------------------------------------------------------
# Census
# ---------------------------------------------------------------------------

def _machine_of():
    name = os.environ.get("COMPUTERNAME") or socket.gethostname() or "unknown"
    return name.lower()


def _workspace_of_cwd(cwd):
    if not isinstance(cwd, str) or not cwd:
        return "?"
    return ntpath.basename(cwd.rstrip("/\\")) or cwd


def _load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _store_info_of_frozen(entry, twin_check):
    return {
        "frozen": True,
        "last_msg_ts": entry.get("last_msg_ts"),
        "header_last_ts": entry.get("header_last_ts"),
        "lag_days": entry.get("lag_days"),
        "top_twin": _twin_value(twin_check),
        "top_twin_check": twin_check,
    }


def census(args, now_epoch=None):
    now_epoch = time.time() if now_epoch is None else now_epoch
    now_ms = int(now_epoch * 1000)
    machine = _machine_of()

    try:
        project_names = sorted(os.listdir(args.projects_dir))
    except OSError as exc:
        raise RuntimeError("cannot read projects directory: %s" % exc)

    if args.boots_file:
        boots = read_boots_file(args.boots_file)
        # an empty file is an unknown history, never "no boot happened"
        boots_source, boots_truncated = ("file" if boots else None), False
    else:
        boots, boots_truncated = query_boot_events()
        boots_source = "eventlog-6005" if boots else None

    alive = alive_session_ids(args.sessions_dir, now_ms)

    frozen_by_sid = {}
    frozen_free = []  # frozen entries that do not name a local transcript (other seats)
    if args.store_frozen:
        frozen_doc = _load_json(args.store_frozen)
        if not isinstance(frozen_doc, dict):
            raise RuntimeError("store-frozen: not a JSON object")
        for entry in frozen_doc.get("frozen_all_1h") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("task_id"), str):
                continue
            sid = entry["task_id"].rsplit("--", 1)[-1]
            if entry.get("machine_id") == machine and entry.get("harness") == "claude":
                frozen_by_sid[sid] = entry
            else:
                frozen_free.append(entry)

    sessions = []
    local_sids = set()
    twin_counts = Counter()
    cutoff = (now_epoch - args.since_hours * 3600.0) if args.since_hours else None

    for project_name in project_names:
        project_path = os.path.join(args.projects_dir, project_name)
        if not os.path.isdir(project_path):
            continue
        try:
            names = sorted(os.listdir(project_path))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(project_path, name)
            if not os.path.isfile(path):
                continue
            sid = name[:-6]
            local_sids.add(sid)
            task_id = "claude-%s--%s" % (project_name, sid)
            try:
                size = os.path.getsize(path)
                parsed, window, capped = scan_transcript(
                    path, size, args.window_start_bytes, args.max_bytes)
                first_ts = read_head_first_ts(path)
            except OSError:
                sessions.append({
                    "session_id": sid, "task_id": task_id, "machine": machine,
                    "workspace": "?", "source": "transcript", "size_bytes": None,
                    "first_ts": None, "last_ts": None,
                    "cause": CAUSE_INDETERMINEE, "reason": REASON_TRANSCRIPT_ILLISIBLE,
                    "last_stop_reason": None, "closure": None,
                    "next_boot_ts": None, "boot_gap_seconds": None,
                    "boot_verdict": None, "store": None,
                })
                continue

            last = parsed["last_record"]
            if cutoff is not None:
                reference = last if last is not None else first_ts
                if reference is None or reference < cutoff:
                    continue

            entry = frozen_by_sid.get(sid)
            store_frozen = entry is not None
            twin = None
            twin_check = None
            if store_frozen and sid not in alive:
                try:
                    twin_check = check_stored_top(
                        path, size, entry.get("last_msg_ts"), args.twin_scan_max_bytes,
                        args.twin_chunk_bytes)
                except OSError:
                    twin_check = "not-found"
                twin = _twin_value(twin_check)
                twin_counts[twin_check] += 1

            closure = evaluate_closure(parsed)
            nb = next_boot_after(boots, last) if (boots and last is not None) else None
            gap = (nb - last) if (nb is not None and last is not None) else None
            verdict = boot_verdict_for(last, boots, nb, gap, args.boot_window_seconds)
            cause, reason = decide_cause(
                alive=sid in alive, twin=twin, store_frozen=store_frozen, capped=capped,
                closure=closure, has_timestamp=last is not None,
                boot_gap=gap, boot_window_seconds=args.boot_window_seconds)
            last_stop = parsed["assistants"][-1][1] if parsed["assistants"] else None
            sessions.append({
                "session_id": sid,
                "task_id": task_id,
                "machine": machine,
                "workspace": _workspace_of_cwd(parsed.get("cwd")),
                "source": "transcript",
                "size_bytes": size,
                "first_ts": iso_from_epoch(first_ts),
                "last_ts": iso_from_epoch(last),
                "cause": cause,
                "reason": reason,
                "last_stop_reason": last_stop,
                "closure": closure,
                "next_boot_ts": iso_from_epoch(nb),
                "boot_gap_seconds": round(gap, 3) if gap is not None else None,
                "boot_verdict": verdict,
                "store": _store_info_of_frozen(entry, twin_check) if store_frozen else None,
            })

    # Frozen entries without a local transcript (other seats, or a transcript gone).
    seen_task_ids = {s["task_id"] for s in sessions}
    for entry in frozen_free + [frozen_by_sid[sid] for sid in frozen_by_sid if sid not in local_sids]:
        task_id = entry["task_id"]
        if task_id in seen_task_ids:
            continue
        seen_task_ids.add(task_id)
        header = entry.get("header_last_ts")
        last_msg = entry.get("last_msg_ts")
        reference = None
        for value in (header, last_msg):
            if isinstance(value, str):
                try:
                    reference = to_epoch(value)
                    break
                except ValueError:
                    continue
        if cutoff is not None and (reference is None or reference < cutoff):
            continue
        workspace_raw = entry.get("workspace") if isinstance(entry.get("workspace"), str) else ""
        sessions.append({
            "session_id": task_id.rsplit("--", 1)[-1],
            "task_id": task_id,
            "machine": entry.get("machine_id"),
            "workspace": ntpath.basename(workspace_raw.rstrip("/\\")) or workspace_raw or "?",
            "source": "store-frozen",
            "size_bytes": None,
            "first_ts": None,
            "last_ts": last_msg,
            "cause": CAUSE_INDETERMINEE,
            "reason": REASON_FIN_FIGEE_STORE,
            "last_stop_reason": None,
            "closure": None,
            "next_boot_ts": None,
            "boot_gap_seconds": None,
            "boot_verdict": None,
            "store": _store_info_of_frozen(entry, "not-checked"),
        })

    # conversation_browser list dump: store sessions with no local transcript.
    if args.store_list:
        store_doc = _load_json(args.store_list)
        conversations = store_doc.get("conversations") if isinstance(store_doc, dict) else None
        if not isinstance(conversations, list):
            raise RuntimeError("store-list: no conversations[] array")
        for conv in conversations:
            if not isinstance(conv, dict):
                continue
            task_id = conv.get("taskId")
            if not isinstance(task_id, str):
                continue
            sid = task_id.rsplit("--", 1)[-1]
            if sid in local_sids or task_id in seen_task_ids:
                continue
            meta = conv.get("metadata") if isinstance(conv.get("metadata"), dict) else {}
            last_activity = meta.get("lastActivity")
            reference = None
            if isinstance(last_activity, str):
                try:
                    reference = to_epoch(last_activity)
                except ValueError:
                    reference = None
            if cutoff is not None and (reference is None or reference < cutoff):
                continue
            seen_task_ids.add(task_id)
            sessions.append({
                "session_id": sid,
                "task_id": task_id,
                "machine": meta.get("machineId"),
                "workspace": meta.get("workspaceShort") or "?",
                "source": "store",
                "size_bytes": meta.get("totalSize"),
                "first_ts": meta.get("createdAt"),
                "last_ts": last_activity,
                "cause": CAUSE_INDETERMINEE,
                "reason": REASON_SIEGE_SANS_TRANSCRIPT,
                "last_stop_reason": None,
                "closure": None,
                "next_boot_ts": None,
                "boot_gap_seconds": None,
                "boot_verdict": None,
                "store": {"frozen": False},
            })

    sessions.sort(key=lambda s: s.get("last_ts") or "", reverse=True)

    by_cause = {cause: 0 for cause in CAUSES}
    indet_by_reason = Counter()
    inconnue_by_reason = Counter()
    lanes = {}
    for session in sessions:
        by_cause[session["cause"]] = by_cause.get(session["cause"], 0) + 1
        if session["cause"] == CAUSE_INDETERMINEE:
            indet_by_reason[session["reason"]] += 1
        elif session["cause"] == CAUSE_INCONNUE:
            inconnue_by_reason[session["reason"]] += 1
        lane = "%s:%s" % (session.get("machine") or "?", session.get("workspace") or "?")
        bucket = lanes.setdefault(lane, {"lane": lane, "sessions": 0,
                                         "by_cause": {cause: 0 for cause in CAUSES}})
        bucket["sessions"] += 1
        bucket["by_cause"][session["cause"]] += 1

    blind_spots = []
    if args.store_frozen:
        blind_spots.append(
            "twinned top (#5266): %d frozen store ends checked on this seat "
            "(twinned %d, not twinned %d, timestamp not found %d, beyond the read budget %d)"
            % (sum(twin_counts.values()), twin_counts.get("twinned", 0),
               twin_counts.get("not-twinned", 0), twin_counts.get("not-found", 0),
               twin_counts.get("out-of-budget", 0)))
        blind_spots.append(
            "store-frozen ends without a local transcript (other seats, or transcript gone): "
            "%d listed indeterminee / fin-figee-store, twinned top not checked there"
            % sum(1 for s in sessions if s["source"] == "store-frozen"))
    else:
        blind_spots.append("twinned top (#5266): not evaluated (no --store-frozen)")
    if not args.store_list:
        blind_spots.append("sessions of other seats: not listed (no --store-list)")
    if not boots:
        blind_spots.append(
            "no boot history (empty or unreadable): the redemarrage cause is not evaluated")
    elif boots_truncated:
        blind_spots.append("boot history truncated to %d events 6005" % DEFAULT_BOOT_EVENTS_MAX)
    blind_spots.append("sub-agent transcripts excluded (they are not sessions)")

    return {
        "organ": ORGAN,
        "issue": ISSUE,
        "measured_at": iso_from_epoch(now_epoch),
        "machine": machine,
        "params": {
            "boot_window_seconds": args.boot_window_seconds,
            "window_start_bytes": args.window_start_bytes,
            "max_bytes": args.max_bytes,
            "twin_scan_max_bytes": args.twin_scan_max_bytes,
            "since_hours": args.since_hours,
        },
        "boots": {
            "source": boots_source,
            "count": len(boots) if boots else 0,
            "oldest": iso_from_epoch(boots[0]) if boots else None,
            "newest": iso_from_epoch(boots[-1]) if boots else None,
            "truncated": bool(boots_truncated),
        },
        "counts": {
            "sessions": len(sessions),
            "by_cause": by_cause,
            "indeterminee_by_reason": dict(sorted(indet_by_reason.items())),
            "inconnue_by_reason": dict(sorted(inconnue_by_reason.items())),
        },
        "lanes": sorted(lanes.values(), key=lambda b: (-b["sessions"], b["lane"])),
        "blind_spots": blind_spots,
        "sessions": sessions,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_table(report, top=DEFAULT_TOP):
    lines = []
    counts = report["counts"]
    lines.append("%s - %s - measured %s - %d sessions" % (
        report["organ"], report["machine"], report["measured_at"], counts["sessions"]))
    lines.append("causes: " + " | ".join(
        "%s %d" % (cause, counts["by_cause"].get(cause, 0)) for cause in CAUSES))
    if counts["indeterminee_by_reason"]:
        lines.append("indeterminee: " + ", ".join(
            "%s %d" % item for item in counts["indeterminee_by_reason"].items()))
    if counts["inconnue_by_reason"]:
        lines.append("inconnue: " + ", ".join(
            "%s %d" % item for item in counts["inconnue_by_reason"].items()))
    lines.append("")
    lines.append("lanes:")
    lines.append("  %-40s %8s %9s %10s %9s %8s %8s" % (
        "lane", "sessions", "ouverte", "fermeture", "indet.", "redem.", "inconnue"))
    for bucket in report["lanes"]:
        row = bucket["by_cause"]
        lines.append("  %-40s %8d %9d %10d %9d %8d %8d" % (
            bucket["lane"][:40], bucket["sessions"], row.get(CAUSE_OUVERTE, 0),
            row.get(CAUSE_FERMETURE_PROPRE, 0), row.get(CAUSE_INDETERMINEE, 0),
            row.get(CAUSE_REDEMARRAGE, 0), row.get(CAUSE_INCONNUE, 0)))
    lines.append("")
    lines.append("blind spots:")
    for line in report["blind_spots"]:
        lines.append("  - " + line)
    lines.append("")
    shown = report["sessions"] if not top else report["sessions"][:top]
    lines.append("sessions (latest first, %d of %d):" % (len(shown), len(report["sessions"])))
    lines.append("  %-22s %-8s %-20s %-14s %-28s %7s" % (
        "last_ts", "session", "workspace", "cause", "reason", "gap_s"))
    for session in shown:
        gap = session.get("boot_gap_seconds")
        lines.append("  %-22s %-8s %-20s %-14s %-28s %7s" % (
            session.get("last_ts") or "-", (session.get("session_id") or "")[:8],
            (session.get("workspace") or "?")[:20], session["cause"],
            session.get("reason") or "-", "-" if gap is None else "%d" % round(gap)))
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="session-ends.py",
        description=("Census of Claude Code session ends per lane and per seat: first and "
                     "last record, size, measured cause (ouverte / fermeture-propre / "
                     "redemarrage / indeterminee / inconnue). JSON with --json, table on stdout."),
        epilog=("Reads the local transcripts (~/.claude/projects/*/*.jsonl), the session "
                "registry (~/.claude/sessions/*.json) and the System event log 6005 "
                "(Windows boot). Never prints message content, tool input/output, full "
                "paths or firstUserMessage."),
    )
    parser.add_argument("--projects-dir", default=os.path.expanduser("~/.claude/projects"),
                        help="Claude Code projects directory (default: ~/.claude/projects)")
    parser.add_argument("--sessions-dir", default=os.path.expanduser("~/.claude/sessions"),
                        help="session registry directory (default: ~/.claude/sessions)")
    parser.add_argument("--boots-file", default=None,
                        help="boot history file (one ISO-8601 UTC timestamp per line); "
                             "default: System event log 6005 via wevtutil")
    parser.add_argument("--boot-window-seconds", type=float,
                        default=DEFAULT_BOOT_WINDOW_SECONDS,
                        help="a boot at most this many seconds after the last record makes "
                             "a redemarrage (default: %(default)s s, measured valley)")
    parser.add_argument("--window-start-bytes", type=int, default=DEFAULT_WINDOW_START_BYTES,
                        help="first tail window read (default: %(default)s bytes)")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES,
                        help="cap of the tail window (default: %(default)s bytes)")
    parser.add_argument("--twin-scan-max-bytes", type=int,
                        default=DEFAULT_TWIN_SCAN_MAX_BYTES,
                        help="how far from EOF the stored-top timestamp is searched for the "
                             "twinned-top check (default: %(default)s bytes)")
    parser.add_argument("--twin-chunk-bytes", type=int, default=DEFAULT_TWIN_CHUNK_BYTES,
                        help="chunk size of the backwards stored-top scan (default: %(default)s)")
    parser.add_argument("--store-frozen", default=None,
                        help="JSON of scripts/pg/probe-frozen-session-ends.mjs (--json output)")
    parser.add_argument("--store-list", default=None,
                        help="JSON of conversation_browser list (conversations[] + metadata)")
    parser.add_argument("--since-hours", type=float, default=None,
                        help="keep sessions whose last record is within the last H hours")
    parser.add_argument("--json", default=None,
                        help="write the JSON report to PATH ('-' = JSON on stdout, no table)")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP,
                        help="detail rows in the table, 0 = all (default: %(default)s)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = census(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.json == "-":
        json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    print(render_table(report, top=args.top))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())