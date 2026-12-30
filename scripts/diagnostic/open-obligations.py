#!/usr/bin/env python3
"""open-obligations.py — open obligations of an ended session, per detector (#5336 organ 2).

Extraction, never a verdict. For every ended session of the seat the organ lists the
obligations its detectors find, and each line names the detector that produced it. What an
obligation became after the end (carried, recovered, lost) is organ 3, ``channel-trace.py``.

The population and the cause of each end come from organ 1 (``session-ends.py``), whose
census is run again, or reused through ``--session-ends``:

* ``ouverte``          the process is alive: not an end, nothing is extracted;
* ``redemarrage``      a CUT, measured: a boot of the seat follows the last record within
                       the boot window. Obligations are extracted and counted;
* ``inconnue``         the session is dead, the cause is NOT measured (no closure marker,
                       work after the marker, a stop without ``end_turn``): an end of
                       session without a known cause, never called a cut. Obligations are
                       extracted and counted;
* ``indeterminee``     the end cannot be read (twinned stored top, unreadable transcript ...).
                       It is still an end of session -- organ 4 counts it in ``ends``, apart,
                       as ``ends_unreadable``, never as a cut. Its obligations are extracted,
                       LISTED with the reason and counted, never dropped, never given a
                       verdict;
* ``fermeture-propre`` a clean closure. Outside the population the detector was calibrated
                       on: a recurring cron still armed there is counted in the blind spots,
                       not reported as an obligation.

ONE detector is built, the only one the calibration kept (jsboige/claudish#1668):

* ``D1-c``, class ``cadence`` (rule R1-c): a recurring cron armed in the session and not
  deleted before the end. Its recovery is not read here (R1-c-chrono): a rearm lives in the
  NEXT session of the same lane, never on the dead session's own records.

A one-shot cron (``recurring: false``) is another detector, ``D1-o``: not built, counted
only. The other detectors of the calibration (D2, D3, D4, D5, D6) measured under the
threshold on the labelled sample: they stay documented ideas and are not coded here.

What the organ prints: ids, timestamps, cron expressions, a fingerprint of the cron prompt,
workspace names. Never the prompt, the message content, the tool output, a full path.
The cron job id is the first 8-hex token of the ``CronCreate`` result; it is taken only
when the result is not an error.

Exit codes: 0 measured; 2 nothing measured (projects directory or input file unreadable).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import sys

ORGAN = "open-obligations"
ISSUE = 5336
SCHEMA = 1

DETECTOR_CADENCE = "D1-c"
DETECTOR_ONE_SHOT = "D1-o"
CLASS_CADENCE = "cadence"
BUILT_DETECTORS = (DETECTOR_CADENCE,)
DOCUMENTED_IDEAS = (DETECTOR_ONE_SHOT, "D2", "D3", "D4", "D5", "D6")

DEFAULT_SINCE_HOURS = 720.0  # 30 days: the cron events are read over whole transcripts
DEFAULT_TOP = 25
DEFAULT_CHUNK_BYTES = 8 * 1024 * 1024
PROMPT_FINGERPRINT_HEX = 12

CRON_MARKER = b'"name":"Cron'
RESULT_MARKER = b'"tool_result"'
# Job ids are 8 alphanumeric characters (measured on this seat: a6598250, d2240cad,
# ef3f1919, 0s0h07a1). The primary shape is the result sentence, the fallback is a token
# that carries at least one digit.
SCHEDULED_ID_RE = re.compile(r"\bScheduled\s+\S+\s+job\s+([0-9A-Za-z]{8})\b")
JOB_ID_RE = re.compile(r"(?<![0-9A-Za-z])([0-9A-Za-z]{8})(?![0-9A-Za-z])")
LIST_LINE_RE = re.compile(r"^([0-9A-Za-z]{8})\s*\u2014\s*(.+?)\s*\((recurring|one-shot)\)", re.M)
SCHEDULED_RE = re.compile(r"\bscheduled\b", re.IGNORECASE)


def _load_session_ends():
    """Organ 1, loaded from the same directory (same pattern as organ 1 -> session-view.py)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session-ends.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("session_ends", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


session_ends = _load_session_ends()


# ---------------------------------------------------------------------------
# Schedule events of one transcript
# ---------------------------------------------------------------------------

def _has_marker(path, marker, chunk_bytes=DEFAULT_CHUNK_BYTES):
    """True when ``marker`` occurs anywhere in the file. Chunked: bounded memory, and a
    transcript with no cron call is skipped without a line-by-line read."""
    tail = b""
    with open(path, "rb") as handle:
        while True:
            data = handle.read(chunk_bytes)
            if not data:
                return False
            if marker in tail + data:
                return True
            tail = data[-(len(marker) - 1):]


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block["text"] for block in content
                         if isinstance(block, dict) and isinstance(block.get("text"), str))
    return ""


def _result_block(record):
    """The (tool_result block, text) of a user record, or (None, "")."""
    if record.get("type") != "user" or record.get("isApiErrorMessage"):
        return None, ""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return None, ""
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_result":
            return block, _text_of(block.get("content"))
    return None, ""


def _job_id(text):
    """The job id carried by a cron result, or None. The result sentence is the primary
    shape; the fallback accepts an 8-character token that carries a digit."""
    if not text:
        return None
    match = SCHEDULED_ID_RE.search(text)
    if match:
        return match.group(1)
    for match in JOB_ID_RE.finditer(text):
        token = match.group(1)
        if any(character.isdigit() for character in token):
            return token
    return None


def _fingerprint(text):
    digest = hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()
    return digest[:PROMPT_FINGERPRINT_HEX]


def _new_event(record):
    epoch = session_ends._record_epoch(record)
    return {"at": session_ends.iso_from_epoch(epoch)}, epoch


def scan_schedule(path):
    """Stream one transcript and keep its cron schedule events only.

    Returns the events in file order: ``create`` (recurring flag, cron expression, prompt
    fingerprint, the job id once its result comes back), ``delete`` (target id, whether the
    result confirms it), ``list`` (ids listed, a measured snapshot of what was armed then).
    The cron prompt and every tool output are dropped after reading.
    """
    events = []
    pending = {}  # tool_use id -> create event waiting for its result
    with open(path, "rb") as handle:
        for raw in handle:
            is_call = CRON_MARKER in raw
            is_result = bool(pending) and RESULT_MARKER in raw and any(
                tool_use_id.encode("ascii", "replace") in raw for tool_use_id in pending)
            if not (is_call or is_result):
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            if is_call and record.get("type") == "assistant":
                message = record.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                if isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict) or block.get("type") != "tool_use":
                            continue
                        name = block.get("name")
                        if name not in ("CronCreate", "CronDelete", "CronList"):
                            continue
                        payload = block.get("input") if isinstance(block.get("input"), dict) else {}
                        event, _epoch = _new_event(record)
                        if name == "CronCreate":
                            cron = payload.get("cron")
                            prompt = payload.get("prompt")
                            event.update({
                                "kind": "create",
                                "recurring": bool(payload.get("recurring", True)),
                                "expression": cron if isinstance(cron, str) else None,
                                "prompt_sha256": _fingerprint(prompt) if isinstance(prompt, str) else None,
                                "cron_id": None, "result_at": None, "result": "absent",
                                "tool_use_id": block.get("id"),
                            })
                            if isinstance(block.get("id"), str):
                                pending[block["id"]] = event
                            events.append(event)
                        elif name == "CronDelete":
                            target = payload.get("id")
                            event.update({
                                "kind": "delete",
                                "cron_id": target if isinstance(target, str) else None,
                                "confirmed": None, "result_at": None,
                                "tool_use_id": block.get("id"),
                            })
                            if isinstance(block.get("id"), str):
                                pending[block["id"]] = event
                            events.append(event)
                        else:
                            event.update({"kind": "list", "ids": [], "tool_use_id": block.get("id")})
                            if isinstance(block.get("id"), str):
                                pending[block["id"]] = event
                            events.append(event)
                continue
            if is_result and record.get("type") == "user":
                block, text = _result_block(record)
                if block is None:
                    continue
                event = pending.pop(block.get("tool_use_id"), None)
                if event is None:
                    continue
                failed = bool(block.get("is_error"))
                event["result"] = "error" if failed else "ok"
                event["result_at"] = session_ends.iso_from_epoch(session_ends._record_epoch(record))
                if event["kind"] == "create":
                    event["cron_id"] = None if failed else _job_id(text)
                    event["result"] = "scheduled" if (
                        event["cron_id"] and SCHEDULED_RE.search(text)) else event["result"]
                elif event["kind"] == "delete":
                    event["confirmed"] = (not failed) and _job_id(text) == event["cron_id"]
                else:
                    if not failed:
                        event["ids"] = [{"cron_id": match.group(1), "expression": match.group(2),
                                         "recurring": match.group(3) == "recurring"}
                                        for match in LIST_LINE_RE.finditer(text)]
    return events


# ---------------------------------------------------------------------------
# Reduction: the D1-c lines of one session
# ---------------------------------------------------------------------------

def reduce_session(events):
    """Apply detector D1-c to the schedule events of one session.

    Returns ``{"obligations": [...], "undetermined": [...], "one_shots": n,
    "deletes_unconfirmed": n}``. ``obligations`` holds recurring crons whose creation
    returned a job id and that no confirmed delete removed afterwards.
    """
    created = []
    deletes = []
    last_list = None
    one_shots = []
    undetermined = []
    deletes_unconfirmed = 0
    for event in events:
        if event["kind"] == "create":
            if event["recurring"]:
                created.append(event)
            else:
                one_shots.append(event)
        elif event["kind"] == "delete":
            if event.get("confirmed"):
                deletes.append(event)
            else:
                deletes_unconfirmed += 1
        else:
            last_list = event
    obligations = []
    deleted_ids = set(event["cron_id"] for event in deletes)
    for event in created:
        if event.get("cron_id") is None:
            undetermined.append({
                "detector": DETECTOR_CADENCE, "class": CLASS_CADENCE,
                "called_at": event["at"], "expression": event.get("expression"),
                "prompt_sha256": event.get("prompt_sha256"), "result": event.get("result"),
                "why": ("appel sans resultat (coupure pendant l'appel)"
                        if event.get("result") == "absent" else
                        "appel en echec, aucun job arme" if event.get("result") == "error" else
                        "resultat sans identifiant de job"),
            })
            continue
        listed = None
        listed_at = None
        if last_list is not None and last_list.get("result_at") and \
                last_list["result_at"] >= event["result_at"]:
            listed_at = last_list["result_at"]
            listed = any(item["cron_id"] == event["cron_id"] for item in last_list["ids"])
        obligations.append({
            "detector": DETECTOR_CADENCE,
            "class": CLASS_CADENCE,
            "cron_id": event["cron_id"],
            "expression": event.get("expression"),
            "prompt_sha256": event.get("prompt_sha256"),
            "called_at": event["at"],
            "armed_at": event["result_at"],
            "armed_evidence": event.get("result"),
            "deleted_before_end": event["cron_id"] in deleted_ids,
            "in_last_list": listed,
            "last_list_at": listed_at,
        })
    return {
        "obligations": [item for item in obligations if not item["deleted_before_end"]],
        "deleted_before_end": [item for item in obligations if item["deleted_before_end"]],
        "undetermined": undetermined,
        "one_shots_armed": sorted(set(
            event["cron_id"] for event in one_shots if event.get("cron_id")) - deleted_ids),
        "deletes_unconfirmed": deletes_unconfirmed,
    }


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def transcript_paths(projects_dir):
    """session id -> transcript path, top-level transcripts only (sub-agents are not sessions)."""
    paths = {}
    try:
        project_names = sorted(os.listdir(projects_dir))
    except OSError as exc:
        raise RuntimeError("cannot read projects directory: %s" % exc)
    for project_name in project_names:
        project_path = os.path.join(projects_dir, project_name)
        if not os.path.isdir(project_path):
            continue
        try:
            names = sorted(os.listdir(project_path))
        except OSError:
            continue
        for name in names:
            if name.endswith(".jsonl"):
                paths[name[:-6]] = os.path.join(project_path, name)
    return paths


def _census_namespace(args):
    return argparse.Namespace(
        projects_dir=args.projects_dir, sessions_dir=args.sessions_dir,
        boots_file=args.boots_file, boot_window_seconds=args.boot_window_seconds,
        window_start_bytes=args.window_start_bytes,
        max_bytes=args.max_bytes,
        twin_scan_max_bytes=session_ends.DEFAULT_TWIN_SCAN_MAX_BYTES,
        twin_chunk_bytes=session_ends.DEFAULT_TWIN_CHUNK_BYTES,
        store_frozen=args.store_frozen, store_list=args.store_list,
        since_hours=args.since_hours)


def collect(args, now_epoch=None):
    """Run the collection and build the JSON report."""
    if session_ends is None:
        raise RuntimeError("session-ends.py not found next to this script (organ 1 is required)")
    now_epoch = datetime.datetime.now(datetime.timezone.utc).timestamp() if now_epoch is None \
        else now_epoch
    if args.session_ends:
        with open(args.session_ends, "r", encoding="utf-8") as handle:
            ends = json.load(handle)
        if not isinstance(ends, dict) or not isinstance(ends.get("sessions"), list):
            raise RuntimeError("session-ends: not a JSON report of session-ends.py")
        machine = ends.get("machine") or session_ends._machine_of()
        sessions = [item for item in ends["sessions"] if isinstance(item, dict)]
    else:
        ends = session_ends.census(_census_namespace(args), now_epoch=now_epoch)
        machine = ends.get("machine")
        sessions = ends["sessions"]

    only = None
    if args.transcript:
        only = {}
        for path in args.transcript:
            only.setdefault(os.path.basename(path)[:-6] if path.endswith(".jsonl") else path,
                            []).append(path)

    paths = transcript_paths(args.projects_dir) if only is None else None
    cutoff = (now_epoch - args.since_hours * 3600.0) if args.since_hours else None

    studied = []
    blind_spots = []
    clean_closures_with_cadence = 0
    for session in sessions:
        cause = session.get("cause")
        if cause == session_ends.CAUSE_OUVERTE:
            continue
        if only is not None and session.get("session_id") not in only:
            continue
        if cutoff is not None:
            reference = session_ends.to_epoch(session["last_ts"]) if session.get("last_ts") \
                else None
            if reference is None or reference < cutoff:
                continue
        sid = session.get("session_id") or ""
        path = only[sid][0] if only is not None else (paths or {}).get(sid)
        entry = {
            "session_id": sid,
            "lane": "%s:%s" % (session.get("machine") or machine, session.get("workspace") or "?"),
            "workspace": session.get("workspace"),
            "cause": cause,
            "reason": session.get("reason"),
            "first_ts": session.get("first_ts"),
            "cut_at": session.get("last_ts"),
            "obligations": [],
            "undetermined": [],
        }
        if not path or not os.path.isfile(path):
            entry["unreadable"] = True
            blind_spots.append(
                "session %s (%s) : transcript introuvable, aucun detecteur applique" % (
                    sid[:8], cause))
            studied.append(entry)
            continue
        try:
            events = scan_schedule(path) if _has_marker(path, CRON_MARKER) else []
        except OSError:
            entry["unreadable"] = True
            blind_spots.append(
                "session %s (%s) : transcript illisible, aucun detecteur applique" % (
                    sid[:8], cause))
            studied.append(entry)
            continue
        reduced = reduce_session(events)
        entry["undetermined"] = reduced["undetermined"]
        entry["one_shots_armed"] = reduced["one_shots_armed"]
        entry["deletes_unconfirmed"] = reduced["deletes_unconfirmed"]
        entry["cadences_deleted_before_end"] = len(reduced["deleted_before_end"])
        if cause == session_ends.CAUSE_FERMETURE_PROPRE:
            # outside the population D1-c was calibrated on: counted, not reported
            if reduced["obligations"]:
                clean_closures_with_cadence += 1
            continue
        for item in reduced["obligations"]:
            line = dict(item)
            line.update({
                "session_id": sid, "lane": entry["lane"], "workspace": entry["workspace"],
                "cause": cause, "reason": entry["reason"], "cut_at": entry["cut_at"],
            })
            entry["obligations"].append(line)
        studied.append(entry)

    obligations = [line for entry in studied for line in entry["obligations"]]
    obligations.sort(key=lambda item: item.get("cut_at") or "", reverse=True)
    by_cause = {}
    for line in obligations:
        by_cause[line["cause"]] = by_cause.get(line["cause"], 0) + 1
    one_shots = sorted(set(item for entry in studied for item in entry.get("one_shots_armed", [])))
    undetermined = sum(len(entry["undetermined"]) for entry in studied)

    blind_spots[0:0] = [
        "seul le cron de session est lu (CronCreate / CronDelete / CronList) ; une tache "
        "planifiee de la lane n'est pas vue",
        "un cron cree dans un sous-agent n'est pas lu (un sous-agent n'est pas une session)",
        "detecteurs non construits, sous le seuil de la calibration : %s" % ", ".join(
            DOCUMENTED_IDEAS),
    ]
    if one_shots:
        blind_spots.append(
            "%d one-shot(s) arme(s) et non supprime(s) : detecteur %s, non construit, non evalue"
            % (len(one_shots), DETECTOR_ONE_SHOT))
    if clean_closures_with_cadence:
        blind_spots.append(
            "%d fermeture(s) propre(s) avec une cadence recurrente armee et non supprimee : "
            "hors de la population etalonnee, non rapportees comme obligations" %
            clean_closures_with_cadence)
    if undetermined:
        blind_spots.append(
            "%d appel(s) CronCreate sans identifiant de job (coupure pendant l'appel ou echec) : "
            "listes, non comptes" % undetermined)
    listed_indeterminee = [line for line in obligations
                           if line["cause"] == session_ends.CAUSE_INDETERMINEE]
    if listed_indeterminee:
        # The end is counted (organ 4: ``ends``, apart, as ``ends_unreadable``), never as a
        # cut; the obligation is counted and gets no verdict -- never abandoned.
        blind_spots.append(
            "%d obligation(s) liste(s) sur une fin indeterminee : la fin est comptee comme fin "
            "de session (illisible, jamais comme coupe) ; l'obligation est comptee, sans verdict "
            "-- ni retrouvee, ni perdue, ni abandonnee" % len(listed_indeterminee))

    return {
        "organ": ORGAN,
        "issue": ISSUE,
        "schema": SCHEMA,
        "measured_at": session_ends.iso_from_epoch(now_epoch),
        "machine": machine,
        "source": ("session-ends report %s" % args.session_ends) if args.session_ends
                  else "census of organ 1, run here",
        "window_hours": args.since_hours,
        "detectors": {"built": list(BUILT_DETECTORS), "documented_ideas": list(DOCUMENTED_IDEAS)},
        "counts": {
            "sessions_studied": len(studied),
            "obligations": len(obligations),
            "obligations_by_cause": by_cause,
            "obligations_by_detector": {DETECTOR_CADENCE: len(obligations)},
            "undetermined": undetermined,
            "one_shots_armed_not_built": len(one_shots),
            "clean_closures_with_cadence": clean_closures_with_cadence,
            "unreadable_sessions": sum(1 for entry in studied if entry.get("unreadable")),
        },
        "sessions": studied,
        "obligations": obligations,
        "blind_spots": blind_spots,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_table(report, top=DEFAULT_TOP):
    counts = report["counts"]
    lines = []
    lines.append("%s - %s - measured %s - %d sessions studied (end of session: cut, cause not "
                 "measured, or unreadable end)" % (
        report["organ"], report["machine"], report["measured_at"],
        counts["sessions_studied"]))
    lines.append("detectors: built %s | documented ideas, not built: %s" % (
        ", ".join(report["detectors"]["built"]), ", ".join(report["detectors"]["documented_ideas"])))
    by_cause = " | ".join("%s %d" % item for item in sorted(counts["obligations_by_cause"].items()))
    lines.append("obligations: %d (%s) | one-shots armed, not built: %d | "
                 "clean closures with an armed cadence, outside the population: %d" % (
                     counts["obligations"], by_cause or "none",
                     counts["one_shots_armed_not_built"], counts["clean_closures_with_cadence"]))
    lines.append("")
    shown = report["obligations"] if not top else report["obligations"][:top]
    lines.append("obligations (latest cut first, %d of %d):" % (
        len(shown), len(report["obligations"])))
    lines.append("  %-8s %-9s %-18s %-24s %-9s %-18s %-24s %-7s %s" % (
        "detector", "session", "cause", "cut_at", "cron_id", "expression", "armed_at",
        "deleted", "last_list"))
    for line in shown:
        listed = line.get("in_last_list")
        lines.append("  %-8s %-9s %-18s %-24s %-9s %-18s %-24s %-7s %s" % (
            line["detector"], line["session_id"][:8], line["cause"], line["cut_at"] or "-",
            line["cron_id"], line["expression"] or "-", line["armed_at"] or "-",
            "yes" if line.get("deleted_before_end") else "no",
            "-" if line.get("last_list_at") is None else "%s %s" % (
                "listed" if listed else "absent", line["last_list_at"])))
    lines.append("")
    lines.append("blind spots:")
    for line in report["blind_spots"]:
        lines.append("  - " + line)
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="open-obligations.py",
        description=("Open obligations of the ended sessions of a seat, per detector "
                     "(#5336 organ 2, extraction only). Built detector: D1-c, a recurring cron "
                     "armed and not deleted before the end. JSON with --json, table on stdout."),
        epilog=("Reuses organ 1 (session-ends.py) for the cause of each end. Reads the local "
                "transcripts (~/.claude/projects/*/*.jsonl) and the session registry. Never "
                "prints the cron prompt, message content, tool output or a full path."),
    )
    parser.add_argument("--projects-dir", default=os.path.expanduser("~/.claude/projects"),
                        help="Claude Code projects directory (default: ~/.claude/projects)")
    parser.add_argument("--sessions-dir", default=os.path.expanduser("~/.claude/sessions"),
                        help="session registry directory (default: ~/.claude/sessions)")
    parser.add_argument("--boots-file", default=None,
                        help="boot history of organ 1 (one ISO-8601 UTC timestamp per line); "
                             "default: System event log 6005 via wevtutil")
    parser.add_argument("--boot-window-seconds", type=float,
                        default=session_ends.DEFAULT_BOOT_WINDOW_SECONDS if session_ends else 300.0,
                        help="passed to organ 1 (default: %(default)s s)")
    parser.add_argument("--store-frozen", default=None,
                        help="passed to organ 1: JSON of probe-frozen-session-ends.mjs")
    parser.add_argument("--store-list", default=None,
                        help="passed to organ 1: JSON of conversation_browser list")
    parser.add_argument("--window-start-bytes", type=int,
                        default=session_ends.DEFAULT_WINDOW_START_BYTES if session_ends else 262144,
                        help="passed to organ 1: first tail window read (default: %(default)s)")
    parser.add_argument("--max-bytes", type=int,
                        default=session_ends.DEFAULT_MAX_BYTES if session_ends else 16777216,
                        help="passed to organ 1: cap of the tail window (default: %(default)s)")
    parser.add_argument("--session-ends", default=None,
                        help="JSON report of session-ends.py (--json PATH): reuse it instead "
                             "of running the census of organ 1 again")
    parser.add_argument("--transcript", action="append", default=None, metavar="PATH",
                        help="restrict to these transcripts (repeatable); classification "
                             "still comes from organ 1")
    parser.add_argument("--since-hours", type=float, default=DEFAULT_SINCE_HOURS,
                        help="keep sessions whose last record is within the last H hours "
                             "(default: %(default)s h, 0 = no limit)")
    parser.add_argument("--json", default=None,
                        help="write the JSON report to PATH ('-' = JSON on stdout, no table)")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP,
                        help="obligation rows in the table, 0 = all (default: %(default)s)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.since_hours == 0:
        args.since_hours = None
    try:
        report = collect(args)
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
