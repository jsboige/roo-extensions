#!/usr/bin/env python3
"""census-semantic-search-calls.py — census of the real semantic-search calls of a seat (#5564).

For every Claude Code transcript of the seat (``~/.claude/projects/*/*.jsonl`` and the sub-agent
transcripts under ``<project>/<uuid>/subagents/``) this script lists each call to
``codebase_search`` and to ``roosync_search`` stamped inside ``--since`` .. ``--until``, with what
the tool returned and what the agent did next in the same turn:

* the call     : timestamp, seat (``--seat``, default the local ``COMPUTERNAME``, else the host
                 name), session, origin (session or sub-agent), turn, tool, requested mode, input
                 parameters, query profile (language by a stop-word heuristic, keyword count);
* the result   : error flag, parse state, returned mode, result count, collection / variant /
                 writer / fallback / recall-budget information, the result items (file paths or
                 task ids), the ``codebase_search`` status;
* the follow-up: the next tool calls of the same turn, up to the next invite -- the whole turn by
                 default, ``--window N`` bounds them to N (tool name and target only) --, the
                 result items touched afterwards, the number of locating calls;
* a proposal   : ``ERREUR`` | ``ILLISIBLE`` | ``SANS-RESULTAT`` | ``INDECIS`` | ``ZERO-RESULTAT`` |
                 ``RESULTAT-UTILISE`` | ``AUTRE-CHEMIN`` | ``SANS-SUITE`` -- a proposal only: the
                 HIT / MISS labels of #5564 are decided on review, then checked against the log.
                 ``ERREUR`` covers a call flagged in error and a ``codebase_search`` the tool
                 answered without a served search (a status other than ``success``: no collection,
                 unreachable backend), even when rendered with ``isError: false``. ``INDECIS`` is a
                 ``codebase_search`` whose status is missing or not a string: the proposal follows
                 ``served()``, which counts it neither as served nor as an error;
* the protocol : explicit ``workspace``, ``directory_prefix``, rank of the call among the
                 in-scope (semantic) search calls of its turn.

A turn starts at an invite: a user record that is neither a tool result nor a machine notice
(meta record, task notification, message of a peer session, shell echo). The harness field
``turnOrigin`` names the origin of a prompt (``human``, ``scheduled``, ``task_notification``,
``peer``); without it (older transcripts) the first tag of the text decides, and the summary says
how many invites were decided that way. The scope of #5564 is the semantic
mode: every ``codebase_search`` call, and the ``roosync_search`` calls whose ``action`` is
``semantic``. The other ``roosync_search`` modes are counted, not judged.

Nodes sharing the same uuid are the same record re-written (resume copy artifact, see
scan-duplicate-tool-use.py): collapsed to their first occurrence, across the scanned files; the
same uuid with another content is counted as a collision. A tool_use and its tool_result are
paired across the files, and a call whose turn ended before its result came is read again when
the result arrives.

Reading limits said by the summary: the calls seen before the first invite of the window sit in
turn 0 (origin unknown) and are kept out of the count of turns with several search calls; a file
that cannot be read whole is counted as unreadable, never read as empty; a record whose timestamp
is missing or unreadable is skipped and counted (``unreadable timestamps``); a transcript is
selected on its modification date, so a restored file with an old modification date is missed.

What the script prints by default: counts, and labels of closed categories (a value outside its
vocabulary is counted as ``other``; a raw string of a transcript or of a tool output is never a
key). ``--table`` adds one line per in-scope call with the query cut to ``--query-chars``. The
full records -- queries, input parameters cut, returned file paths and task titles, the targets
of the follow-up calls -- go to ``--out`` (``calls.jsonl`` and ``summary.json``, overwritten in
the given directory). Nothing else of a transcript is printed.

Usage:
    python census-semantic-search-calls.py                                    # counts, last 30 days
    python census-semantic-search-calls.py --project d--Dev-roo-extensions --table
    python census-semantic-search-calls.py --out D:/Evidence/search-census     # calls.jsonl + summary.json

Exit codes: 0 measured (a readable root, with or without calls); 2 nothing measured (projects
directory unreadable, no transcript selected, or ``--since`` after ``--until``).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ORGAN = "census-semantic-search-calls"
ISSUE = 5564

DEFAULT_DAYS = 30
DEFAULT_QUERY_CHARS = 90
TARGET_CHARS = 110
VALUE_CHARS = 300

TOOL_CODEBASE = "codebase_search"
TOOL_ROOSYNC = "roosync_search"
SEARCH_TOOLS = (TOOL_CODEBASE, TOOL_ROOSYNC)
MODE_SEMANTIC = "semantic"

# proposals, in display order -- the HIT / MISS labels of #5564 are decided on review
P_ERREUR = "ERREUR"
P_ILLISIBLE = "ILLISIBLE"
P_SANS_RESULTAT = "SANS-RESULTAT"
P_INDECIS = "INDECIS"
P_ZERO = "ZERO-RESULTAT"
P_RESULTAT_UTILISE = "RESULTAT-UTILISE"
P_AUTRE_CHEMIN = "AUTRE-CHEMIN"
P_SANS_SUITE = "SANS-SUITE"
PROPOSALS = (P_ERREUR, P_ILLISIBLE, P_SANS_RESULTAT, P_INDECIS, P_ZERO, P_RESULTAT_UTILISE, P_AUTRE_CHEMIN,
             P_SANS_SUITE)

FILE_TOOLS = ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit")
LOCATING_TOOLS = ("Read", "Grep", "Glob", "Bash", "PowerShell", "Agent", "Task", "WebFetch", "WebSearch",
                  "conversation_browser", TOOL_CODEBASE, TOOL_ROOSYNC)

# a user record that starts with one of these is a machine notice, not an invite
MACHINE_PROMPT_PREFIXES = (
    "<task-notification>", "<system-reminder>", "[SYSTEM NOTIFICATION", "<local-command",
    "<user-shell-command>", "<command-contents>", "<command-stdout>", "Caveat:", "[Request interrupted",
)
TEST_FILE_RE = re.compile(r"(__tests__|\.test\.|\.spec\.|(^|/)tests?/)", re.IGNORECASE)

FRENCH_STOPWORDS = frozenset(
    "le la les de des du une un et pour dans sur avec cette qui que pas est sont au aux mais nous vous "
    "ils elles plus par".split()
)
WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]{2,}")
ACCENT_RE = re.compile(r"[À-ÖØ-öø-ÿ]")
FOOTER_RE = re.compile(r"\[⏱[^\]]*?(?<![\d.])(\d+(?:\.\d+)?)s\]\s*$")

# Closed vocabularies of the summary: a value outside its list is counted as ``other`` and never
# printed as a key -- a raw string of a transcript or of a tool output does not reach the summary.
ROOSYNC_ACTIONS = (MODE_SEMANTIC, "text", "diagnose", "inconnu")
TURN_ORIGINS = ("human", "scheduled", "sdk", "task_notification", "peer", "inconnu")
RETURNED_MODES = (MODE_SEMANTIC, "text", "diagnose")
# codebase_search status: "success", the failure modes of the tool's error classifier
# (search-error-classifier.ts -- collection_not_found comes back with isError:false,
# embedding_unreachable with isError:true), and a bare "error" of older outputs
CODEBASE_STATUSES = ("success", "collection_not_found", "qdrant_unreachable", "error",
                     "embedding_unreachable", "embedding_timeout", "embedding_endpoint_not_found",
                     "qdrant_client_failure", "qdrant_proxy_drop", "qdrant_backend_slow",
                     "qdrant_collection_missing", "auth_failed", "resource_exhausted", "unknown")
RELEVANCE_LABELS = ("good", "moderate", "low", "marginal", "text-match")
INDEX_ORIGINS = ("main", "supplement")
# a free label (a host name, a file kind): one short token, without space nor path separator
SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9.][A-Za-z0-9_.-]{0,39}$")

EXIT_MEASURED = 0
EXIT_NOTHING_MEASURED = 2


# --------------------------------------------------------------------------- small helpers


def short_name(name):
    """``codebase_search`` for ``mcp__roo-state-manager__codebase_search`` or
    ``mcp__vibe-conversations__codebase_search`` (#5914: the split servers of #2190)."""
    return name.split("__")[-1] if isinstance(name, str) else ""


def to_datetime(value):
    """UTC datetime of an ISO-8601 timestamp; a naive timestamp is read as UTC."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text[-1:] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc)


def to_date(value):
    """UTC day of a timestamp (``2026-12-01T23:30:00-02:00`` is 2 December in UTC)."""
    moment = to_datetime(value)
    return moment.date() if moment is not None else None


def epoch(value):
    """Seconds since the Unix epoch of a timestamp, ``-inf`` without one (sort key)."""
    moment = to_datetime(value)
    return moment.timestamp() if moment is not None else float("-inf")


def delta_ms(first, second):
    a, b = to_datetime(first), to_datetime(second)
    if a is None or b is None:
        return None
    return round((b - a).total_seconds() * 1000)


def cat(value, allowed):
    """Counter key of a closed category: the known label, ``none`` when missing, ``other`` else."""
    if value is None:
        return "none"
    return value if isinstance(value, str) and value in allowed else "other"


def token(value):
    """Counter key of a free category (host name, file kind): a short token, or ``other``."""
    if value is None:
        return "none"
    return value if isinstance(value, str) and SAFE_TOKEN_RE.match(value) else "other"


def seat_token(value):
    """A seat name read as a short lower-case token; ``None`` when it is not one."""
    name = value.strip().lower() if isinstance(value, str) else ""
    return name if SAFE_TOKEN_RE.match(name) else None


def default_seat():
    """The local seat: ``COMPUTERNAME`` (Windows), else the host name, as a plain token."""
    return seat_token(os.environ.get("COMPUTERNAME") or platform.node() or "")


def design_kinds(kinds):
    """``not_indexed_by_design.kinds`` reduced to integer counts under safe keys."""
    out = {}
    if isinstance(kinds, dict):
        for key, value in list(kinds.items())[:40]:
            if isinstance(value, int) and not isinstance(value, bool):
                name = token(key)
                out[name] = out.get(name, 0) + value
    return out or None


def sub(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, dict) else {}


def cap(value):
    """Input parameters kept whole up to VALUE_CHARS, so that a record stays small."""
    if isinstance(value, str):
        return value if len(value) <= VALUE_CHARS else value[:VALUE_CHARS] + "…"
    if isinstance(value, list):
        return [cap(v) for v in value[:20]]
    if isinstance(value, dict):
        return {str(k): cap(v) for k, v in list(value.items())[:30]}
    return value


def text_of(content):
    """Text of a message content: a string, or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def parse_json_output(text):
    """JSON object printed by the tool, without its trailing ``[⏱ tool 1.5s]`` footer.

    Returns ``(object | None, footer seconds | None)``.
    """
    footer = None
    match = FOOTER_RE.search(text)
    if match:
        try:
            footer = float(match.group(1))
        except ValueError:  # a malformed footer is no reading
            footer = None
        text = text[: match.start()]
    start = text.find("{")
    if start < 0:
        return None, footer
    for candidate in (text[start:], text[start : text.rfind("}") + 1]):
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        return (obj if isinstance(obj, dict) else None), footer
    return None, footer


def query_profile(query):
    """Language proposal and keyword count of a query (the protocol asks for English keywords)."""
    words = WORD_RE.findall(query or "")
    stops = sum(1 for w in words if w.lower() in FRENCH_STOPWORDS)
    accented = sum(1 for w in words if ACCENT_RE.search(w))
    if not words:
        lang = "aucun-mot"
    elif stops >= 2 or (stops and stops / len(words) >= 0.25) or accented >= 2:
        lang = "fr"
    else:
        lang = "en"
    return {"lang": lang, "keywords": len(words), "french_stopwords": stops}


def norm(path):
    return str(path).replace("\\", "/").lower()


def touches(item, match):
    """Does a follow-up call touch this result item (a file path or a task id)?"""
    path, task = item.get("path"), item.get("task")
    if match.get("file") and path:
        a, b = norm(match["file"]), norm(path)
        return a == b or a.endswith("/" + b) or b.endswith("/" + a)
    if match.get("glob_tail") and path:
        tail = norm(match["glob_tail"])
        return len(tail) > 3 and norm(path).endswith(tail)
    if match.get("task") and task:
        return str(match["task"]).split("#")[0] == str(task).split("#")[0]
    if match.get("command") and path:
        tail = "/".join(norm(path).split("/")[-2:])
        return len(tail) > 4 and tail in norm(match["command"])
    return False


MACHINE_TURN_ORIGINS = ("task_notification", "peer")


def is_invite(entry, content):
    """A user record that starts a turn: neither a tool result (checked by the caller), nor a
    machine notice (meta record, task notification, peer message, shell echo)."""
    if entry.get("isMeta"):
        return False
    origin = entry.get("turnOrigin")
    if origin is not None:
        return origin not in MACHINE_TURN_ORIGINS
    return not text_of(content).lstrip().startswith(MACHINE_PROMPT_PREFIXES)


def ordered(counter, order):
    out = {key: counter[key] for key in order if counter.get(key)}
    out.update({key: value for key, value in sorted(counter.items()) if key not in order})
    return out


# --------------------------------------------------------------------------- result summaries


def summarize_codebase(obj):
    design = sub(obj, "not_indexed_by_design")
    out = {
        "status": obj.get("status"),
        "message": cap(obj.get("message")),
        "resolved_by": obj.get("collection_resolved_by"),
        "returned_mode": MODE_SEMANTIC,
        "workspace": obj.get("workspace"),
        "workspace_source": obj.get("workspace_source"),
        "collection": obj.get("collection"),
        "collection_variants": [v.get("name") for v in obj.get("collection_variants") or [] if isinstance(v, dict)],
        "flipped_from_largest": sub(obj, "variant_selection").get("flipped_from_largest"),
        "coverage_pending": obj.get("coverage_pending"),
        "writer": sub(obj, "collection_writer").get("writer"),
        "writer_status": sub(obj, "collection_writer").get("status"),
        "not_indexed_by_design": design_kinds(sub(design, "kinds")),
        "supplement_hits": sub(obj, "supplement").get("hits"),
        "n": obj.get("results_count"),
        "items": [],
    }
    for r in obj.get("results") or []:
        if isinstance(r, dict):
            out["items"].append({
                "path": r.get("file_path"),
                "score": r.get("score"),
                "relevance": r.get("relevance"),
                "index": r.get("index", "main"),
                "lines": r.get("lines"),
            })
    if not isinstance(out["n"], int):
        out["n"] = len(out["items"])
    return out


def summarize_roosync(obj):
    current = sub(obj, "current_machine")
    budget = sub(current, "recall_budget")
    source = obj.get("results") if isinstance(obj.get("results"), list) else obj.get("tasks")
    items = []
    for r in source or []:
        if not isinstance(r, dict):
            continue
        chunks = [c for c in r.get("chunks") or [] if isinstance(c, dict)]
        items.append({
            "task": r.get("taskId") or r.get("task_id"),
            "title": r.get("task_title") or r.get("title"),
            "workspace": r.get("workspace"),
            "host": r.get("host_os"),
            "score": r.get("best_score"),
            "relevance": r.get("relevance"),
            "when": next((c.get("relative_time") for c in chunks if c.get("relative_time")), None),
        })
    return {
        "returned_mode": obj.get("actual_search_mode"),
        "requested_mode": obj.get("original_search_mode"),
        "fallback_used": obj.get("fallback_used"),
        "n": current.get("results_count") if current else len(items),
        "unique_tasks": current.get("unique_tasks"),
        "fetched": budget.get("candidates_fetched"),
        "after_filter": budget.get("candidates_after_filter"),
        "human_passages": sub(current, "authorship_bins").get("human_passages"),
        "machines": sub(obj, "cross_machine_analysis").get("machines_found"),
        "items": items,
    }


# --------------------------------------------------------------------------- follow-up view


def target_view(name, inp):
    """Display target of a tool call (truncated) and the values used to match a result item."""
    short = short_name(name)
    view = {"tool": short, "target": ""}
    match = {"file": None, "glob_tail": None, "task": None, "command": None}
    if not isinstance(inp, dict):
        return view, match

    def text(key):
        value = inp.get(key)
        return value if isinstance(value, str) and value else None

    pattern = text("pattern")
    if isinstance(inp.get("pattern"), dict) and isinstance(inp["pattern"].get("value"), str):
        pattern = inp["pattern"]["value"]
    if short in FILE_TOOLS:
        match["file"] = text("file_path") or text("notebook_path")
        view["target"] = "file=" + (match["file"] or "")[:TARGET_CHARS]
    elif short == "Glob":
        view["target"] = "pattern=" + (pattern or "")[:TARGET_CHARS]
        match["glob_tail"] = (pattern or "").split("*")[-1]
    elif short == "Grep":
        view["target"] = "pattern=" + (pattern or "")[:TARGET_CHARS]
        given = text("path")
        match["file"] = given if given and "." in os.path.basename(given) else None
    elif short in ("Bash", "PowerShell"):
        match["command"] = text("command") or ""
        view["target"] = "command=" + match["command"][:TARGET_CHARS]
    elif short == "conversation_browser":
        task = inp.get("task_id") or inp.get("taskId") or inp.get("conversation_id")
        match["task"] = task if isinstance(task, str) and task else None
        view["target"] = "action=" + str(inp.get("action")) + " task=" + (match["task"] or "")[:60]
    else:
        action = inp.get("action")
        first = next((v for k, v in inp.items() if k != "action" and isinstance(v, str) and v), "")
        view["target"] = ("action=" + str(action) + " " if action else "") + first[:TARGET_CHARS]
    return view, match


def outside_prefix(record):
    """Number of returned file items outside ``directory_prefix`` (None without a prefix)."""
    params = record.get("input")
    prefix = params.get("directory_prefix") if isinstance(params, dict) else None
    if not isinstance(prefix, str) or not prefix.strip():
        return None
    prefix = norm(prefix.strip())
    items = (record.get("returned") or {}).get("items") or []
    return sum(1 for it in items
               if isinstance(it.get("path"), str) and not norm(it["path"]).startswith(prefix))


def not_served(record):
    """A ``codebase_search`` the tool answered without a served search: a status other than
    ``success`` (``collection_not_found`` is rendered with ``isError: false``). A result without a
    status string is left undecided."""
    returned = record.get("returned")
    if record["tool"] != TOOL_CODEBASE or not isinstance(returned, dict):
        return False
    status = returned.get("status")
    return isinstance(status, str) and status != "success"


def served(record):
    """A search the tool executed: parsed JSON, not flagged in error, and for
    ``codebase_search`` a ``success`` status -- a missing or non-string status is undecided and
    counts as served neither way. A ``roosync_search`` answered by its text fallback
    (``fallback_used``) still counts as served; the summary reports it in ``by_returned_mode``
    and ``fallback_true``."""
    result = record["result"]
    if result is None or result["is_error"] or result["parse"] != "json":
        return False
    if record["tool"] == TOOL_CODEBASE:
        returned = record.get("returned")
        return isinstance(returned, dict) and returned.get("status") == "success"
    return True


def served_zero(record):
    """A served search that returned nothing: served, result count 0."""
    return served(record) and record["n"] == 0


def propose(record):
    result = record["result"]
    if result is None:
        return P_SANS_RESULTAT
    if result["is_error"]:
        return P_ERREUR
    if result["parse"] != "json":
        return P_ILLISIBLE
    if not_served(record):
        return P_ERREUR
    # a codebase_search whose status is missing or not a string is undecided; served() counts it
    # neither way, so the proposal must not call it a served zero (ai-01 review of rx#5578, P2)
    if not served(record):
        return P_INDECIS
    if record["n"] == 0:
        return P_ZERO
    if record["touched"]:
        return P_RESULTAT_UTILISE
    if record["locating_after"]:
        return P_AUTRE_CHEMIN
    return P_SANS_SUITE


# --------------------------------------------------------------------------- scan


def locate(path, root):
    """``(origin, session)``: a session transcript, or a sub-agent transcript under it."""
    try:
        rel = path.relative_to(root).parts
    except ValueError:
        rel = path.parts[-3:]
    if len(rel) >= 3 and rel[-2] == "subagents":
        return "subagent", rel[-3]
    return "session", path.stem


def node_signature(entry):
    """What a re-written node repeats: its stamp, its type and the hash of its message."""
    payload = json.dumps(entry.get("message"), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()
    return entry.get("timestamp"), entry.get("type"), digest


def scan_file(path, root, since, until, window=None, seen_nodes=None, shared=None, seat=None):
    """Scan one transcript. Returns ``(calls, stats)``.

    ``window`` bounds the tool calls read after each search call of its turn (``None``: the whole
    turn); ``seat`` is the name stamped on every record.
    ``seen_nodes`` (uuids) is shared by the caller across the files, so a range re-appended into
    another file is counted once; the nodes of a file are committed only when it is read whole.
    ``shared`` carries the tool_use ids and the calls waiting for their result across the files,
    so a result written into a later file still closes its call. A call whose turn ended before
    its result came is read again when the result arrives."""
    calls = []
    stats = {"rewritten_nodes": 0, "uuid_collisions": 0, "forked_uses": 0, "duplicate_results": 0,
             "invites": 0, "orphan_results": 0, "legacy_prompts": 0, "unreadable_timestamps": 0}
    seen_nodes = set() if seen_nodes is None else seen_nodes
    shared = {} if shared is None else shared
    staged, signatures = set(), shared.setdefault("signatures", {})
    known_uses = shared.setdefault("known_uses", set())
    resolved = shared.setdefault("resolved", set())
    pending = shared.setdefault("pending", {})
    late = shared.setdefault("late", {})
    streams = {}
    origin, session = locate(path, root)

    def state_of(key):
        state = streams.get(key)
        if state is None:
            # turn 0: the calls seen before the first invite of the window, origin unknown
            state = {"turn": 0, "origin": None, "events": []}
            streams[key] = state
        return state

    def finalize(record, later):
        """Follow-up reading and proposal of a search call, given the ``later`` calls of its turn."""
        record["followups"] = [{"seq": j + 1, **e["view"]} for j, e in enumerate(later)]
        items = (record.get("returned") or {}).get("items") or []
        record["touched"] = [
            it.get("path") or it.get("task") for it in items if any(touches(it, e["match"]) for e in later)
        ]
        record["locating_after"] = sum(1 for e in later if e["view"]["tool"] in LOCATING_TOOLS)
        record["proposal"] = propose(record)

    def close_turn(state):
        events = state["events"]
        n_search = sum(1 for e in events if e["kind"] == "search" and e["call"]["in_scope"])
        rank = 0
        for i, event in enumerate(events):
            if event["kind"] != "search":
                continue
            record = event["call"]
            # the whole turn follows by default; a window keeps the N calls that come next.
            # Whole turn: O(search calls x tool calls of the turn) follow-up views, written to
            # --out as they are (measured on the po-2026 corpus: 1,901 entries for 54 in-scope
            # calls, max 157 per call); --window N bounds the cost of a very long turn.
            later = events[i + 1:] if window is None else events[i + 1 : i + 1 + window]
            # the rank counts the in-scope (semantic) calls of the turn only
            rank += 1 if record["in_scope"] else 0
            record["search_rank_in_turn"] = rank if record["in_scope"] else None
            record["search_calls_in_turn"] = n_search if record["in_scope"] else None
            finalize(record, later)
            if record["result"] is None:
                late[record["id"]] = later
        state["events"] = []

    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"message"' not in line or not (
                '"tool_use"' in line or '"tool_result"' in line or '"user"' in line
            ):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            node = entry.get("uuid")
            if node:
                if node in seen_nodes or node in staged:
                    stats["rewritten_nodes"] += 1
                    if signatures.get(node) != node_signature(entry):
                        # same uuid, another content: not a resume copy -- counted, first kept
                        stats["uuid_collisions"] += 1
                    continue
                staged.add(node)
                signatures[node] = node_signature(entry)
            day = to_date(entry.get("timestamp"))
            if day is None:
                # no readable stamp: the record cannot be placed in the window -- counted, skipped
                stats["unreadable_timestamps"] += 1
                continue
            if not since <= day <= until:
                continue
            message = entry.get("message")
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            kind = entry.get("type")
            if kind == "user" and not (
                isinstance(content, list)
                and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
            ):
                state = state_of((entry.get("sessionId"), bool(entry.get("isSidechain")), entry.get("agentId")))
                if is_invite(entry, content):
                    # an invite ends the turn of its stream
                    close_turn(state)
                    state["turn"] += 1
                    state["origin"] = entry.get("turnOrigin") or "inconnu"
                    stats["invites"] += 1
                    stats["legacy_prompts"] += entry.get("turnOrigin") is None
                continue
            if not isinstance(content, list):
                continue
            sidechain = bool(entry.get("isSidechain"))
            state = state_of((entry.get("sessionId"), sidechain, entry.get("agentId")))
            ts = entry.get("timestamp")

            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")

                if btype == "tool_use" and block.get("id"):
                    use_id = block["id"]
                    if use_id in known_uses:
                        stats["forked_uses"] += 1
                        continue
                    known_uses.add(use_id)
                    name, inp = block.get("name"), block.get("input")
                    tool = short_name(name)
                    record = None
                    if tool in SEARCH_TOOLS:
                        params = inp if isinstance(inp, dict) else {}
                        query = params.get("search_query") if tool == TOOL_ROOSYNC else params.get("query")
                        query = query if isinstance(query, str) else ""
                        action = params.get("action")
                        mode = MODE_SEMANTIC if tool == TOOL_CODEBASE else (
                            action if isinstance(action, str) and action else "inconnu"
                        )
                        record = {
                            "id": use_id,
                            "ts": ts,
                            "date": day.isoformat(),
                            "week": "%s-W%02d" % (day.isocalendar()[0], day.isocalendar()[1]),
                            "seat": seat,
                            "session": session,
                            "origin": "subagent" if sidechain else origin,
                            "turn": state["turn"],
                            "turn_origin": state["origin"],
                            "tool": tool,
                            "mode_requested": mode,
                            "in_scope": tool == TOOL_CODEBASE or mode == MODE_SEMANTIC,
                            "input": cap(params),
                            "query": query,
                            "query_profile": query_profile(query),
                            "workspace_explicit": bool(params.get("workspace")),
                            "directory_prefix": bool(params.get("directory_prefix")),
                            "result": None,
                            "duration_ms": None,
                            "returned": None,
                            "n": None,
                            "items_outside_prefix": None,
                        }
                        calls.append(record)
                        pending[use_id] = record
                        view, match = {"tool": tool, "target": "query=" + query[:TARGET_CHARS]}, {}
                    else:
                        view, match = target_view(name, inp)
                    state["events"].append({
                        "kind": "search" if record is not None else "other",
                        "call": record,
                        "view": view,
                        "match": match,
                    })

                elif btype == "tool_result" and block.get("tool_use_id"):
                    use_id = block["tool_use_id"]
                    if use_id not in pending:
                        if use_id not in known_uses:
                            stats["orphan_results"] += 1
                        elif use_id in resolved:
                            stats["duplicate_results"] += 1
                        continue
                    record = pending.pop(use_id)
                    resolved.add(use_id)
                    text = text_of(block.get("content"))
                    obj, footer = parse_json_output(text)
                    record["result"] = {
                        "is_error": bool(block.get("is_error")),
                        "parse": "json" if obj is not None else "non-json",
                        "chars": len(text),
                        "footer_s": footer,
                    }
                    record["duration_ms"] = delta_ms(record["ts"], ts)
                    if obj is not None:
                        record["returned"] = (
                            summarize_codebase(obj) if record["tool"] == TOOL_CODEBASE else summarize_roosync(obj)
                        )
                        record["n"] = record["returned"].get("n")
                        if record["tool"] == TOOL_CODEBASE:
                            record["items_outside_prefix"] = outside_prefix(record)
                    if use_id in late:
                        # the turn ended before the result came: read the follow-up again
                        finalize(record, late.pop(use_id))

    for state in streams.values():
        close_turn(state)
    seen_nodes.update(staged)
    return calls, stats


def select_files(root, projects, since):
    """Transcripts of the selected projects, modified since ``since``."""
    wanted = [p.lower() for p in projects]
    since_ts = datetime.datetime.combine(since, datetime.time.min, tzinfo=datetime.timezone.utc).timestamp()
    selected = []
    for path in sorted(root.glob("*/*.jsonl")) + sorted(root.glob("*/*/subagents/*.jsonl")):
        name = path.relative_to(root).parts[0].lower()
        if wanted and not any(w in name for w in wanted):
            continue
        try:
            if path.stat().st_mtime < since_ts:
                continue
        except OSError:
            continue
        selected.append(path)
    return selected


# --------------------------------------------------------------------------- summary


def summarize(calls, seat=None, window=None):
    scoped = [c for c in calls if c["in_scope"]]
    durations = sorted(c["duration_ms"] for c in scoped if isinstance(c["duration_ms"], int))
    footers = sorted(c["result"]["footer_s"] for c in scoped
                     if c["result"] and isinstance(c["result"]["footer_s"], float))
    keywords = sorted(c["query_profile"]["keywords"] for c in scoped)

    codebase = [c for c in scoped if c["tool"] == TOOL_CODEBASE]
    items = [it for c in codebase for it in (c["returned"] or {}).get("items") or []]
    roosync = [c for c in scoped if c["tool"] == TOOL_ROOSYNC]
    roosync_ms = sorted(c["duration_ms"] for c in roosync if isinstance(c["duration_ms"], int))
    hosts = Counter(token(it.get("host")) for c in roosync
                    for it in (c["returned"] or {}).get("items") or [])
    prefixed = [c for c in scoped if c["directory_prefix"] and isinstance(c.get("items_outside_prefix"), int)]
    prefixed_items = sum(len((c["returned"] or {}).get("items") or []) for c in prefixed)

    def median(values):
        return round(statistics.median(values), 1) if values else None

    def p90(values):
        return round(values[min(len(values) - 1, int(len(values) * 0.9))], 1) if values else None

    return {
        "seat": seat,
        "followup_window": "whole-turn" if window is None else window,
        "calls_total": len(calls),
        "calls_in_scope": len(scoped),
        "sessions": len({c["session"] for c in calls}),
        "subagent_calls": sum(1 for c in calls if c["origin"] == "subagent"),
        "by_tool_and_mode": dict(Counter("%s:%s" % (c["tool"], cat(c["mode_requested"], ROOSYNC_ACTIONS))
                                         for c in calls)),
        "by_week": dict(sorted(Counter(c["week"] for c in scoped).items())),
        "by_turn_origin": dict(Counter(cat(c["turn_origin"], TURN_ORIGINS) for c in scoped)),
        "by_proposal": ordered(Counter(c["proposal"] for c in scoped), PROPOSALS),
        "proposal_by_tool": {
            tool: ordered(Counter(c["proposal"] for c in scoped if c["tool"] == tool), PROPOSALS)
            for tool in SEARCH_TOOLS
        },
        "by_returned_mode": dict(Counter(cat((c["returned"] or {}).get("returned_mode"), RETURNED_MODES)
                                         for c in scoped)),
        "errors": sum(1 for c in scoped if c["result"] and c["result"]["is_error"]),
        "codebase_not_served": sum(1 for c in codebase if not_served(c)),
        "fallback_true": sum(1 for c in scoped if (c["returned"] or {}).get("fallback_used") is True),
        # zero result counts the served searches only: an unserved search did not run, a status
        # that is missing or not a string is served neither way
        "zero_result": sum(1 for c in scoped if served_zero(c)),
        "zero_with_directory_prefix": sum(1 for c in scoped if served_zero(c) and c["directory_prefix"]),
        "workspace_explicit": sum(1 for c in scoped if c["workspace_explicit"]),
        "directory_prefix": sum(1 for c in scoped if c["directory_prefix"]),
        "by_query_lang": dict(Counter(c["query_profile"]["lang"] for c in scoped)),
        "median_keywords": median(keywords),
        "median_duration_ms": median(durations),
        "max_duration_ms": max(durations) if durations else None,
        "roosync_median_duration_ms": median(roosync_ms),
        "roosync_max_duration_ms": max(roosync_ms) if roosync_ms else None,
        "median_footer_s": median(footers),
        "p90_footer_s": p90(footers),
        "relevance_labels": dict(Counter(cat(it.get("relevance"), RELEVANCE_LABELS) for it in items).most_common()),
        "index_origin": dict(Counter(cat(it.get("index"), INDEX_ORIGINS) for it in items).most_common()),
        "codebase_status": dict(Counter(cat((c["returned"] or {}).get("status"), CODEBASE_STATUSES)
                                        for c in codebase if c["returned"]).most_common()),
        "codebase_text_match_only": sum(
            1 for c in codebase if (c["returned"] or {}).get("items") and all(
                it.get("relevance") == "text-match" for it in c["returned"]["items"])),
        "directory_prefix_items": prefixed_items,
        "directory_prefix_items_outside": sum(c["items_outside_prefix"] for c in prefixed),
        # turn 0 = before the first invite of the window: the turn is not established
        "calls_before_first_invite": sum(1 for c in scoped if c["turn"] == 0),
        "multi_call_turns": sum(1 for c in scoped if c["turn"] > 0 and c["search_rank_in_turn"] == 1
                                and c["search_calls_in_turn"] >= 2),
        "codebase_items": len(items),
        "codebase_test_items": sum(1 for it in items if isinstance(it.get("path"), str) and TEST_FILE_RE.search(it["path"])),
        "codebase_multi_variant": sum(1 for c in codebase if len((c["returned"] or {}).get("collection_variants") or []) > 1),
        "codebase_flipped_variant": sum(1 for c in codebase if (c["returned"] or {}).get("flipped_from_largest") is True),
        "codebase_coverage_pending": sum(1 for c in codebase if (c["returned"] or {}).get("coverage_pending") is True),
        "codebase_not_indexed_by_design": next(
            (c["returned"]["not_indexed_by_design"] for c in reversed(codebase)
             if (c["returned"] or {}).get("not_indexed_by_design")), None),
        "roosync_human_passages": sum(
            (c["returned"] or {}).get("human_passages") or 0 for c in roosync
        ),
        "roosync_result_hosts": dict(hosts.most_common(12)),
    }


def print_summary(summary, stats, scope_line):
    print("[%s] #5564 — %s" % (ORGAN, scope_line))
    print("seat: %s | follow-up read after each search call: %s"
          % (summary["seat"], "the whole turn" if summary["followup_window"] == "whole-turn"
             else "%s tool call(s)" % summary["followup_window"]))
    print("files scanned: %s (unreadable: %s) | invites: %s (decided by the text tag: %s) | "
          "rewritten nodes collapsed: %s | uuid collisions: %s | forked tool_use: %s | "
          "duplicate results: %s | orphan results: %s | unreadable timestamps: %s"
          % (stats["files"], stats["unreadable_files"], stats["invites"], stats["legacy_prompts"],
             stats["rewritten_nodes"], stats["uuid_collisions"],
             stats["forked_uses"], stats["duplicate_results"], stats["orphan_results"],
             stats["unreadable_timestamps"]))
    print("calls: total %s | in scope (semantic) %s | sessions %s | sub-agent calls %s"
          % (summary["calls_total"], summary["calls_in_scope"], summary["sessions"], summary["subagent_calls"]))
    print("by tool and requested mode: %s" % summary["by_tool_and_mode"])
    print("by week (in scope): %s | by turn origin: %s" % (summary["by_week"], summary["by_turn_origin"]))
    print("proposals (in scope): %s" % summary["by_proposal"])
    for tool, counts in summary["proposal_by_tool"].items():
        print("  %s: %s" % (tool, counts))
    print("returned mode: %s | fallback true: %s | zero result: %s (served searches only; with "
          "directory_prefix: %s) | codebase_search not served: %s | errors: %s"
          % (summary["by_returned_mode"], summary["fallback_true"], summary["zero_result"],
             summary["zero_with_directory_prefix"], summary["codebase_not_served"], summary["errors"]))
    print("durations: median %s ms, max %s ms | tool footer: median %s s, p90 %s s"
          % (summary["median_duration_ms"], summary["max_duration_ms"],
             summary["median_footer_s"], summary["p90_footer_s"]))
    print("protocol: workspace explicit %s/%s | directory_prefix %s | query language %s | median keywords %s"
          % (summary["workspace_explicit"], summary["calls_in_scope"], summary["directory_prefix"],
             summary["by_query_lang"], summary["median_keywords"]))
    print("turns with 2+ search calls (in scope, after an invite seen): %s | in-scope calls before the "
          "first invite of the window: %s"
          % (summary["multi_call_turns"], summary["calls_before_first_invite"]))
    print("codebase_search items: %s, of which test files: %s | relevance labels: %s | index origin: %s"
          % (summary["codebase_items"], summary["codebase_test_items"], summary["relevance_labels"],
             summary["index_origin"]))
    print("codebase_search calls answered by text matches only: %s | status: %s"
          % (summary["codebase_text_match_only"], summary["codebase_status"]))
    print("codebase_search items outside the asked directory_prefix: %s of %s"
          % (summary["directory_prefix_items_outside"], summary["directory_prefix_items"]))
    print("codebase_search calls served a variant of a multi-variant collection: %s (smaller than the largest: %s) "
          "| coverage pending: %s | files never indexed by the main collection, as the tool reports them: %s"
          % (summary["codebase_multi_variant"], summary["codebase_flipped_variant"],
             summary["codebase_coverage_pending"], summary["codebase_not_indexed_by_design"]))
    print("roosync_search duration: median %s ms, max %s ms" % (
        summary["roosync_median_duration_ms"], summary["roosync_max_duration_ms"]))
    print("roosync_search human passages returned: %s | result hosts: %s"
          % (summary["roosync_human_passages"], summary["roosync_result_hosts"]))


def print_table(calls, query_chars):
    for c in calls:
        if not c["in_scope"]:
            continue
        print("%s | %-16s | %-16s | n=%-3s | %s | %-8s | %s/%s | %s" % (
            c["ts"][:19], c["tool"], c["proposal"], c["n"],
            "ws" if c["workspace_explicit"] else "--", c["query_profile"]["lang"],
            c.get("search_rank_in_turn", "?"), c.get("search_calls_in_turn", "?"),
            (c["query"] or "")[:query_chars],
        ))


# --------------------------------------------------------------------------- entry point


STAT_KEYS = ("rewritten_nodes", "uuid_collisions", "forked_uses", "duplicate_results", "invites",
             "orphan_results", "legacy_prompts", "unreadable_timestamps")


def run(root, projects, since, until, window=None, seat=None):
    """Returns ``(calls, summary, stats)``; ``stats['files']`` is the number of transcripts read.
    ``window`` bounds the follow-up read after each search call (``None``: the whole turn, ``0``:
    none); ``seat`` is stamped on every record (``None``: the local seat)."""
    seat = default_seat() if seat is None else seat_token(seat)
    files = select_files(root, projects, since)
    calls = []
    stats = {"files": 0, "unreadable_files": 0, **dict.fromkeys(STAT_KEYS, 0)}
    seen_nodes, shared = set(), {}
    for path in files:
        try:
            found, file_stats = scan_file(path, root, since, until, window, seen_nodes, shared, seat)
        except (OSError, ValueError, TypeError, KeyError):
            # a file that could not be read whole is counted, never read as empty
            stats["unreadable_files"] += 1
            continue
        stats["files"] += 1
        calls.extend(found)
        for key in STAT_KEYS:
            stats[key] += file_stats[key]
    calls.sort(key=lambda c: (epoch(c["ts"]), c["session"], c["id"]))
    return calls, summarize(calls, seat, window), stats


def parse_date(value):
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("date attendue AAAA-MM-JJ : %r" % value)


def parse_seat(value):
    seat = seat_token(value)
    if seat is None:
        raise argparse.ArgumentTypeError("nom de siège attendu (lettres, chiffres, « . », « _ », « - ») : %r" % value)
    return seat


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        # a query may carry any character: never fail on a console code page
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    parser = argparse.ArgumentParser(description="Census of the semantic-search calls of a seat (#5564).")
    parser.add_argument("--root", default=str(Path.home() / ".claude" / "projects"),
                        help="Claude Code projects directory (default ~/.claude/projects)")
    parser.add_argument("--project", action="append", default=[],
                        help="substring of a project directory name; repeatable (default: every project)")
    parser.add_argument("--since", type=parse_date,
                        help="first stamped day, UTC (default: 30 days ago); a transcript is read only "
                             "if it was modified since that day")
    parser.add_argument("--until", type=parse_date, help="last stamped day, UTC (default: today)")
    parser.add_argument("--window", type=int, default=None,
                        help="tool calls of the same turn examined after each search call (default: "
                             "the whole turn; 0 = no follow-up)")
    parser.add_argument("--seat", type=parse_seat, default=None,
                        help="seat name stamped on every record and the summary (default: "
                             "COMPUTERNAME, lower-cased, else the host name)")
    parser.add_argument("--table", action="store_true", help="also print one line per in-scope call (query cut)")
    parser.add_argument("--query-chars", type=int, default=DEFAULT_QUERY_CHARS)
    parser.add_argument("--out", help="directory for calls.jsonl and summary.json: full records (queries, cut "
                                      "input parameters, returned paths and task titles, follow-up targets); "
                                      "both files are overwritten")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print("[%s] projects directory unreadable: %s" % (ORGAN, root), file=sys.stderr)
        return EXIT_NOTHING_MEASURED
    today = datetime.datetime.now(datetime.timezone.utc).date()
    since = args.since or today - datetime.timedelta(days=DEFAULT_DAYS)
    until = args.until or today
    if since > until:
        print("[%s] --since is after --until" % ORGAN, file=sys.stderr)
        return EXIT_NOTHING_MEASURED

    window = None if args.window is None else max(args.window, 0)
    calls, summary, stats = run(root, args.project, since, until, window, args.seat)
    scope_line = "since %s until %s | projects %s" % (since, until, args.project or "*")
    if stats["files"] == 0:
        print("[%s] no transcript selected — nothing measured. %s" % (ORGAN, scope_line), file=sys.stderr)
        return EXIT_NOTHING_MEASURED
    print_summary(summary, stats, scope_line)
    if args.table:
        print_table(calls, args.query_chars)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        with open(out / "calls.jsonl", "w", encoding="utf-8") as fh:
            for c in calls:
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        with open(out / "summary.json", "w", encoding="utf-8") as fh:
            json.dump({"organ": ORGAN, "issue": ISSUE, "scope": scope_line,
                       # "whole-turn" or the --window bound: the default says what it reads
                       "window": summary["followup_window"],
                       "stats": stats, "summary": summary}, fh, ensure_ascii=False, indent=2)
    return EXIT_MEASURED


if __name__ == "__main__":
    sys.exit(main())
