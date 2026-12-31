#!/usr/bin/env python3
"""channel-trace.py — durable-channel trace of the open obligations (#5336 organ 3).

For every obligation of organ 2 (``open-obligations.py``), the organ looks for a trace
AFTER the cut in a durable channel and returns ``carried`` or ``orphan``. It never
relances, never judges the work, never prints the content of a transcript: ids,
timestamps, channel names.

One detector is in scope, the only one the calibration kept (jsboige/claudish#1668):
``D1-c``, class ``cadence`` (a recurring cron armed at the cut).

The rules of the calibration that decide here:

* ``R1-c`` — a recurring cadence armed at the cut is an item, class ``cadence``; it is
  never ``carried``: it is ``recovered`` when a rearm is attested after the cut, and
  ``lost`` otherwise. This organ renders those two classes as ``carried`` (recovered) and
  ``orphan`` (lost), the vocabulary of the issue.
* ``R1-c-chrono`` — the proof of a rearm lives in the CHANNEL or in the NEXT session of
  the same lane, never on the card; a session CONCURRENT with the cut (alive when the
  session died) is not « the next session » and is not read for a rearm.

So the channel read here is the ``session`` channel: the transcripts of the same lane
that START after the cut. The other channels of the issue (dashboard journal, inbox,
MEMORY.md and handover fiche, GitHub, git) are not reachable from a read-only local
script: they are named in the blind spots rather than faked.

The lost-for delay is the time from the cut to the rearm, the measure the calibration
reports for a recovered cadence.

What ``the cut`` names here: the MOMENT the session that carried the obligation ended
(``cut_at``), the boundary a rearm is compared to. It is not a claim that the work was
interrupted. Organ 1 reads the cause of that end: ``redemarrage`` alone is a measured
cut; ``inconnue`` is an end whose cause was not measured. The trace reads the cause of
the end (``indeterminate`` when it could not be read), never reads a verdict into it.

Exit codes: 0 measured; 2 nothing measured (obligations file or projects directory
unreadable).
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import statistics
import sys

ORGAN = "channel-trace"
ISSUE = 5336
SCHEMA = 1

DETECTOR_CADENCE = "D1-c"
# same word as organ 1 (session-ends.py), kept local so the rule reads without the module
CAUSE_INDETERMINEE = "indeterminee"
VERDICT_CARRIED = "carried"
VERDICT_ORPHAN = "orphan"
VERDICT_INDETERMINATE = "indetermine"
CLASS_OF_VERDICT = {VERDICT_CARRIED: "recovered", VERDICT_ORPHAN: "lost",
                    VERDICT_INDETERMINATE: "undetermined"}
# what attests the rearm of a carried cadence, from the strongest proof to the weakest
ATTEST_SAME_PROMPT = "same-prompt"
ATTEST_SAME_EXPRESSION = "same-expression"
ATTEST_OTHER_CADENCE = "other-cadence"

CHANNEL_SESSION = "session"

DEFAULT_SINCE_HOURS = 720.0
DEFAULT_TOP = 25


def _load(name, filename):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


session_ends = _load("session_ends", "session-ends.py")
open_obligations = _load("open_obligations", "open-obligations.py")


# ---------------------------------------------------------------------------
# Session index of the seat
# ---------------------------------------------------------------------------

def session_index(args, now_epoch):
    """Every session of the seat with its workspace and its span (organ 1's census)."""
    if args.session_ends:
        with open(args.session_ends, "r", encoding="utf-8") as handle:
            ends = json.load(handle)
        if not isinstance(ends, dict) or not isinstance(ends.get("sessions"), list):
            raise RuntimeError("session-ends: not a JSON report of session-ends.py")
        return ends["sessions"], ends.get("machine")
    if session_ends is None:
        raise RuntimeError("session-ends.py not found next to this script (organ 1 is required)")
    namespace = argparse.Namespace(
        projects_dir=args.projects_dir, sessions_dir=args.sessions_dir,
        boots_file=args.boots_file, boot_window_seconds=args.boot_window_seconds,
        window_start_bytes=args.window_start_bytes, max_bytes=args.max_bytes,
        twin_scan_max_bytes=session_ends.DEFAULT_TWIN_SCAN_MAX_BYTES,
        twin_chunk_bytes=session_ends.DEFAULT_TWIN_CHUNK_BYTES,
        store_frozen=None, store_list=None, since_hours=args.since_hours)
    ends = session_ends.census(namespace, now_epoch=now_epoch)
    return ends["sessions"], ends.get("machine")


def _epoch(value):
    if not value:
        return None
    try:
        return session_ends.to_epoch(value)
    except ValueError:
        return None


def rearm_events(args, sessions):
    """The recurring crons created by each session, with the moment they were armed.

    Only the transcripts that carry a cron call are read, and only for the sessions
    given. The job id, the cron expression and the timestamps are kept; the prompt and
    the tool output are dropped after reading.
    """
    paths = open_obligations.transcript_paths(args.projects_dir)
    index = {}
    for session in sessions:
        sid = session.get("session_id")
        path = paths.get(sid)
        if not path or not os.path.isfile(path):
            continue
        try:
            if not open_obligations._has_marker(path, open_obligations.CRON_MARKER):
                continue
            events = open_obligations.scan_schedule(path)
        except OSError:
            continue
        created = []
        for event in events:
            if event["kind"] != "create" or not event["recurring"]:
                continue
            if not event.get("cron_id"):
                continue
            created.append({"cron_id": event["cron_id"], "expression": event.get("expression"),
                            "armed_at": event.get("result_at"),
                            "prompt_sha256": event.get("prompt_sha256")})
        if created:
            index[sid] = created
    return index


# ---------------------------------------------------------------------------
# The trace of one obligation
# ---------------------------------------------------------------------------

def trace_obligation(obligation, index, sessions_by_workspace):
    """Decide the trace of one D1-c obligation (R1-c and R1-c-chrono).

    ``carried`` (calibration class ``recovered``) when a recurring cron was created
    after the cut in a session of the same lane that starts after the cut; ``orphan``
    (class ``lost``) otherwise; ``indeterminate`` when the end itself could not be read.

    ``cut_at`` is the moment the end of the session that carried the obligation was
    measured. It is the boundary the rearm is compared to, not a claim that the work
    was cut: only the cause ``redemarrage`` is a measured cut, ``inconnue`` is an end
    whose cause was not measured. The trace never reads a cause into the verdict.
    """
    cut = _epoch(obligation.get("cut_at"))
    workspace = obligation.get("workspace")
    line = {
        "detector": obligation.get("detector"),
        "class": obligation.get("class"),
        "session_id": obligation.get("session_id"),
        "lane": obligation.get("lane"),
        "workspace": workspace,
        "cause": obligation.get("cause"),
        "cut_at": obligation.get("cut_at"),
        "cron_id": obligation.get("cron_id"),
        "expression": obligation.get("expression"),
        "channel": CHANNEL_SESSION,
        "rearm_attested_by": None,
        "rearm_at": None,
        "rearm_cron_id": None,
        "rearm_expression": None,
        "rearm_session_id": None,
        "next_session_id": None,
        "lost_for_seconds": None,
        "sessions_examined": 0,
    }
    if obligation.get("cause") == CAUSE_INDETERMINEE or cut is None:
        line["verdict"] = VERDICT_INDETERMINATE
        line["calibration_class"] = CLASS_OF_VERDICT[VERDICT_INDETERMINATE]
        return line
    candidates = []
    for session in sessions_by_workspace.get(workspace, []):
        first = _epoch(session.get("first_ts"))
        if first is None or first <= cut:
            continue  # R1-c-chrono: a session that was already running is not the next one
        candidates.append((first, session))
    candidates.sort(key=lambda item: item[0])
    if candidates:
        line["next_session_id"] = candidates[0][1].get("session_id")
    rearms = []
    for _first, session in candidates:
        created = index.get(session.get("session_id")) or []
        line["sessions_examined"] += 1
        for event in created:
            armed = _epoch(event.get("armed_at"))
            if armed is not None and armed > cut:
                rearms.append((armed, event, session))
    if not rearms:
        line["verdict"] = VERDICT_ORPHAN
        line["calibration_class"] = CLASS_OF_VERDICT[VERDICT_ORPHAN]
        return line
    # the rearm of the SAME cadence first (same prompt); a job id changes at each rearm
    # (session-only jobs), the fingerprint of the prompt is what identifies a cadence
    wanted = obligation.get("prompt_sha256")
    same = [item for item in rearms
            if wanted and item[1].get("prompt_sha256") == wanted]
    # the earliest attested rearm, whichever later session carries it
    armed, event, session = min(same or rearms, key=lambda item: item[0])
    if same:
        attested = ATTEST_SAME_PROMPT
    elif event.get("expression") and event.get("expression") == obligation.get("expression"):
        attested = ATTEST_SAME_EXPRESSION
    else:
        attested = ATTEST_OTHER_CADENCE
    line.update({
        "verdict": VERDICT_CARRIED,
        "calibration_class": CLASS_OF_VERDICT[VERDICT_CARRIED],
        "rearm_attested_by": attested,
        "rearm_at": event.get("armed_at"),
        "rearm_cron_id": event.get("cron_id"),
        "rearm_expression": event.get("expression"),
        "rearm_session_id": session.get("session_id"),
        "lost_for_seconds": round(armed - cut, 3),
    })
    return line


def collect(args, now_epoch=None):
    now_epoch = datetime.datetime.now(datetime.timezone.utc).timestamp() if now_epoch is None \
        else now_epoch
    with open(args.obligations, "r", encoding="utf-8") as handle:
        obligations_doc = json.load(handle)
    if not isinstance(obligations_doc, dict) or not isinstance(
            obligations_doc.get("obligations"), list):
        raise RuntimeError("obligations: not a JSON report of open-obligations.py")
    obligations = [item for item in obligations_doc["obligations"] if isinstance(item, dict)]
    sessions, machine = session_index(args, now_epoch)
    by_workspace = {}
    for session in sessions:
        by_workspace.setdefault(session.get("workspace"), []).append(session)
    # only the sessions that could hold a rearm are read
    wanted = set()
    for obligation in obligations:
        cut = _epoch(obligation.get("cut_at"))
        if cut is None:
            continue
        for session in by_workspace.get(obligation.get("workspace"), []):
            first = _epoch(session.get("first_ts"))
            if first is not None and first > cut:
                wanted.add(session.get("session_id"))
    index = rearm_events(args, [item for item in sessions if item.get("session_id") in wanted])
    traces = [trace_obligation(obligation, index, by_workspace) for obligation in obligations]
    counts = {"obligations": len(traces)}
    for verdict in (VERDICT_CARRIED, VERDICT_ORPHAN, VERDICT_INDETERMINATE):
        counts[verdict] = sum(1 for line in traces if line["verdict"] == verdict)
    recovered = [line for line in traces if line["verdict"] == VERDICT_CARRIED]
    delays = [line["lost_for_seconds"] for line in recovered
              if line.get("lost_for_seconds") is not None]
    counts["recovered_delay_seconds_max"] = max(delays) if delays else None
    counts["recovered_delay_seconds_median"] = (
        round(statistics.median(delays), 3) if delays else None)
    for attest in (ATTEST_SAME_PROMPT, ATTEST_SAME_EXPRESSION, ATTEST_OTHER_CADENCE):
        counts["carried_" + attest] = sum(
            1 for line in recovered if line["rearm_attested_by"] == attest)
    blind_spots = [
        "seul le canal 'session' (transcript de la session suivante de la lane) est lu : le "
        "journal des tableaux, la boite de reception, MEMORY.md et la fiche de passation, "
        "GitHub et git ne sont pas atteignables par un script local en lecture seule",
        "une cadence rearmee dans une session concurrente de la coupe n'est pas comptee "
        "(regle R1-c-chrono)",
        "le canal 'session' ne lit que les transcripts de ce siege : une lane distante n'est "
        "pas couverte",
    ]
    if counts["carried_" + ATTEST_OTHER_CADENCE] or counts["carried_" + ATTEST_SAME_EXPRESSION]:
        blind_spots.append(
            "%d cadence(s) 'carried' sur la preuve d'une cadence d'un AUTRE prompt de la meme "
            "lane (%d autre expression, %d meme expression) : c'est la lane qui a ete rearmee, "
            "pas cette cadence" % (
                counts["carried_" + ATTEST_OTHER_CADENCE]
                + counts["carried_" + ATTEST_SAME_EXPRESSION],
                counts["carried_" + ATTEST_OTHER_CADENCE],
                counts["carried_" + ATTEST_SAME_EXPRESSION]))
    if obligations_doc.get("blind_spots"):
        blind_spots.append("angles morts de l'organe 2 repris tels quels : %d" %
                            len(obligations_doc["blind_spots"]))
    return {
        "organ": ORGAN,
        "issue": ISSUE,
        "schema": SCHEMA,
        "measured_at": session_ends.iso_from_epoch(now_epoch) if session_ends else None,
        "machine": machine,
        "source": obligations_doc.get("source"),
        "detectors": {"built": [DETECTOR_CADENCE]},
        "rules": {"D1-c": "R1-c (recovered / lost), R1-c-chrono (preuve dans la session suivante)"},
        "counts": counts,
        "traces": traces,
        "blind_spots": blind_spots,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _stamp(value):
    """A timestamp to the second in the table; the JSON report keeps the millisecond."""
    return value[:19] if value else "-"


def render_table(report, top=DEFAULT_TOP):
    counts = report["counts"]
    lines = []
    lines.append("%s - %s - measured %s - %d obligations" % (
        report["organ"], report["machine"], report["measured_at"], counts["obligations"]))
    lines.append("verdicts: carried %d | orphan %d | indetermine %d" % (
        counts[VERDICT_CARRIED], counts[VERDICT_ORPHAN], counts[VERDICT_INDETERMINATE]))
    if counts.get("recovered_delay_seconds_max") is not None:
        lines.append("rearm delay: max %d s | median %d s" % (
            counts["recovered_delay_seconds_max"], counts["recovered_delay_seconds_median"]))
    lines.append("carried, attested by: same prompt %d | same expression %d | another cadence %d"
                 % (counts["carried_" + ATTEST_SAME_PROMPT],
                    counts["carried_" + ATTEST_SAME_EXPRESSION],
                    counts["carried_" + ATTEST_OTHER_CADENCE]))
    lines.append("")
    shown = report["traces"] if not top else report["traces"][:top]
    lines.append("obligations (latest cut first, %d of %d):" % (
        len(shown), len(report["traces"])))
    lines.append("  %-8s %-9s %-19s %-11s %-11s %-14s %-10s %-19s %-9s" % (
        "detector", "session", "cut_at", "verdict", "class", "attested", "lost_for",
        "rearm_at", "cron_id"))
    for line in shown:
        lines.append("  %-8s %-9s %-19s %-11s %-11s %-14s %-10s %-19s %-9s" % (
            line["detector"], (line["session_id"] or "")[:8], _stamp(line["cut_at"]),
            line["verdict"], line["calibration_class"],
            line["rearm_attested_by"] or "-",
            "-" if line.get("lost_for_seconds") is None else "%d" % round(line["lost_for_seconds"]),
            _stamp(line["rearm_at"]), line["cron_id"] or "-"))
    lines.append("")
    lines.append("blind spots:")
    for line in report["blind_spots"]:
        lines.append("  - " + line)
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="channel-trace.py",
        description=("Durable-channel trace of the open obligations of #5336 organ 2 "
                     "(#5336 organ 3). Built detector: D1-c, a recurring cron armed at the "
                     "cut: carried when a rearm is attested after the cut in the next "
                     "session of the lane, orphan otherwise. JSON with --json."),
        epilog=("Reads the JSON report of open-obligations.py and the local transcripts of "
                "the seat. Never prints message content, tool output or a full path."),
    )
    parser.add_argument("--obligations", required=True,
                        help="JSON report of open-obligations.py (--json PATH)")
    parser.add_argument("--projects-dir", default=os.path.expanduser("~/.claude/projects"),
                        help="Claude Code projects directory (default: ~/.claude/projects)")
    parser.add_argument("--sessions-dir", default=os.path.expanduser("~/.claude/sessions"),
                        help="session registry directory (default: ~/.claude/sessions)")
    parser.add_argument("--boots-file", default=None,
                        help="boot history of organ 1 (one ISO-8601 UTC timestamp per line)")
    parser.add_argument("--boot-window-seconds", type=float,
                        default=session_ends.DEFAULT_BOOT_WINDOW_SECONDS if session_ends else 300.0,
                        help="passed to organ 1 (default: %(default)s s)")
    parser.add_argument("--window-start-bytes", type=int,
                        default=session_ends.DEFAULT_WINDOW_START_BYTES if session_ends else 262144,
                        help="passed to organ 1: first tail window read (default: %(default)s)")
    parser.add_argument("--max-bytes", type=int,
                        default=session_ends.DEFAULT_MAX_BYTES if session_ends else 16777216,
                        help="passed to organ 1: cap of the tail window (default: %(default)s)")
    parser.add_argument("--session-ends", default=None,
                        help="JSON report of session-ends.py: reuse it instead of running the "
                             "census of organ 1 again")
    parser.add_argument("--since-hours", type=float, default=DEFAULT_SINCE_HOURS,
                        help="window of the session index (default: %(default)s h, 0 = no limit)")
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
