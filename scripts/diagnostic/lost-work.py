#!/usr/bin/env python3
"""lost-work.py — what an ended session left in flight, per lane and per window (#5336 organ 4).

The synthesis the coordinator reads and that ``/reprise`` consumes at its step 2: for a
window, per lane: the ends of session, the obligations still in flight, the ones that
were lost, the ones that were recovered, and the delay to recovery.

An end of session is not always a cut (review of 2026-12-30). The cause read by organ 1
separates three populations, and only the first one is a cut:

* ``redemarrage``   a cut: the interruption is measured (a boot of the seat follows the
                    last record within the boot window);
* ``inconnue``      the session is dead, the cause is not measured -- an end without a
                    known cause, never called a cut;
* ``indeterminee``  the end itself could not be read.

``ends`` counts the three; ``cuts``, ``ends_cause_unknown`` and ``ends_unreadable`` count
them apart. A row that says ``ends 26, cuts 3`` says: three interruptions were measured,
twenty-three ends were not.

It is a view over the two organs before it, never a new measurement:

* organ 2, ``open-obligations.py`` — the obligations of the ended sessions, each line
  naming its detector;
* organ 3, ``channel-trace.py`` — for each obligation, the trace of a durable channel
  after the cut: ``carried`` (the calibration class ``recovered``: a rearm is attested)
  or ``orphan`` (the class ``lost``), or ``indeterminate`` when the end itself could not
  be read.

Every row of this organ carries the detector that produced it (``D1-c``, the only one
the calibration kept above 0.8 — jsboige/claudish#1668). The organ judges nothing: it
counts what the two organs measured and names the blind spots it inherits.

Exit codes: 0 measured; 2 nothing measured (input report unreadable or malformed).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import statistics
import sys

ORGAN = "lost-work"
ISSUE = 5336
SCHEMA = 2

DEFAULT_TOP = 25
# The vocabulary of organ 1 (session-ends.py), read from its JSON report: only a measured
# restart is a cut; an end whose cause is not measured (``inconnue``, or a cause this organ
# does not know) is not one.
CAUSE_REDEMARRAGE = "redemarrage"
CAUSE_INDETERMINEE = "indeterminee"
CAUSE_FERMETURE_PROPRE = "fermeture-propre"


def _iso(epoch):
    return datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _load_report(path, organ):
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict) or document.get("organ") != organ:
        raise RuntimeError("%s: not a JSON report of %s" % (path, organ))
    return document


def _blank():
    return {"ends": 0, "cuts": 0, "ends_cause_unknown": 0, "ends_unreadable": 0,
            "obligations": 0, "recovered": 0, "lost": 0, "indeterminate": 0,
            "same_prompt": 0, "delays": [], "detectors": {}}


def collect(args, now_epoch=None):
    now_epoch = datetime.datetime.now(datetime.timezone.utc).timestamp() if now_epoch is None \
        else now_epoch
    obligations_doc = _load_report(args.obligations, "open-obligations")
    traces_doc = _load_report(args.traces, "channel-trace")
    obligations = obligations_doc.get("obligations") or []
    traces = traces_doc.get("traces") or []

    lanes = {}
    for session in obligations_doc.get("sessions") or []:
        lane = session.get("lane") or "?"
        bucket = lanes.setdefault(lane, _blank())
        cause = session.get("cause")
        if cause == CAUSE_FERMETURE_PROPRE:
            # a clean closure leaves no work in flight: it is not an end of session of the
            # population, and organ 2 does not list it either
            continue
        bucket["ends"] += 1
        if cause == CAUSE_REDEMARRAGE:
            # the only measured cut
            bucket["cuts"] += 1
        elif cause == CAUSE_INDETERMINEE:
            bucket["ends_unreadable"] += 1
        else:
            # ``inconnue``, or a cause organ 1 does not name: the cause is not measured.
            # Every end falls in exactly one of the three, so ``ends`` always adds up.
            bucket["ends_cause_unknown"] += 1
    for obligation in obligations:
        lane = obligation.get("lane") or "?"
        bucket = lanes.setdefault(lane, _blank())
        bucket["obligations"] += 1
        detector = obligation.get("detector") or "?"
        bucket["detectors"][detector] = bucket["detectors"].get(detector, 0) + 1
    for trace in traces:
        lane = trace.get("lane") or "?"
        bucket = lanes.setdefault(lane, _blank())
        calibration = trace.get("calibration_class") or trace.get("verdict")
        if calibration == "recovered":
            bucket["recovered"] += 1
            if trace.get("rearm_attested_by") == "same-prompt":
                bucket["same_prompt"] += 1
            if trace.get("lost_for_seconds") is not None:
                bucket["delays"].append(trace["lost_for_seconds"])
        elif calibration == "lost":
            bucket["lost"] += 1
        else:
            bucket["indeterminate"] += 1

    def summarize(bucket):
        delays = bucket["delays"]
        traced = bucket["recovered"] + bucket["lost"] + bucket["indeterminate"]
        return {
            "ends": bucket["ends"],
            "cuts": bucket["cuts"],
            "ends_cause_unknown": bucket["ends_cause_unknown"],
            "ends_unreadable": bucket["ends_unreadable"],
            "obligations": bucket["obligations"],
            "recovered": bucket["recovered"],
            "lost": bucket["lost"],
            "indeterminate": bucket["indeterminate"],
            # of the recovered ones, those attested by the rearm of the SAME cadence
            "recovered_same_prompt": bucket["same_prompt"],
            # an obligation of organ 2 that no line of organ 3 traces: neither lost nor recovered
            "untraced": max(0, bucket["obligations"] - traced),
            "delay_to_recovery_seconds": {
                "count": len(delays),
                "median": round(statistics.median(delays), 3) if delays else None,
                "max": round(max(delays), 3) if delays else None,
                "min": round(min(delays), 3) if delays else None,
            },
            "by_detector": dict(sorted(bucket["detectors"].items())),
        }

    per_lane = []
    total = _blank()
    for lane in sorted(lanes):
        bucket = lanes[lane]
        per_lane.append(dict({"lane": lane}, **summarize(bucket)))
        total["ends"] += bucket["ends"]
        total["cuts"] += bucket["cuts"]
        total["ends_cause_unknown"] += bucket["ends_cause_unknown"]
        total["ends_unreadable"] += bucket["ends_unreadable"]
        total["obligations"] += bucket["obligations"]
        total["recovered"] += bucket["recovered"]
        total["lost"] += bucket["lost"]
        total["indeterminate"] += bucket["indeterminate"]
        total["same_prompt"] += bucket["same_prompt"]
        total["delays"] += bucket["delays"]
        for detector, count in bucket["detectors"].items():
            total["detectors"][detector] = total["detectors"].get(detector, 0) + count

    window = {
        "hours": obligations_doc.get("window_hours"),
        "measured_at": obligations_doc.get("measured_at"),
        "traces_measured_at": traces_doc.get("measured_at"),
    }
    blind_spots = []
    for line in (traces_doc.get("blind_spots") or []) + (obligations_doc.get("blind_spots") or []):
        if line not in blind_spots:
            blind_spots.append(line)
    if len(traces) != len(obligations):
        blind_spots.append(
            "les deux rapports ne portent pas le meme nombre d'obligations (%d tracees, %d "
            "listees) : rapports mesures a des moments differents, les lignes sont comptees telles "
            "quelles" % (len(traces), len(obligations)))
    blind_spots.append(
        "cet organe ne mesure rien de lui-meme : il compte ce que les organes 2 et 3 ont mesure "
        "sur la fenetre de l'organe 2 ; une fin de session sans cadence armee n'y apparait que "
        "par son nombre")
    return {
        "organ": ORGAN,
        "issue": ISSUE,
        "schema": SCHEMA,
        "measured_at": _iso(now_epoch),
        "machine": obligations_doc.get("machine"),
        "window": window,
        "detectors": {"built": obligations_doc.get("detectors", {}).get("built", []),
                      "documented_ideas": obligations_doc.get("detectors", {}).get(
                          "documented_ideas", [])},
        "totals": summarize(total),
        "lanes": per_lane,
        "blind_spots": blind_spots,
    }


def render_table(report, top=DEFAULT_TOP):
    totals = report["totals"]
    lines = []
    lines.append("%s - %s - measured %s" % (
        report["organ"], report["machine"], report["measured_at"]))
    hours = report["window"]["hours"]
    lines.append("window: %s (obligations measured %s, traces measured %s)" % (
        ("%s h" % hours) if hours else "no limit", report["window"]["measured_at"],
        report["window"]["traces_measured_at"]))
    lines.append("detectors: built %s | documented ideas, not built: %s" % (
        ", ".join(report["detectors"]["built"]),
        ", ".join(report["detectors"]["documented_ideas"])))
    lines.append("totals: ends of session %d (cuts measured %d, cause not measured %d, "
                 "unreadable end %d) | obligations in flight %d | recovered %d | lost %d | "
                 "indeterminate %d | untraced %d" % (
                     totals["ends"], totals["cuts"], totals["ends_cause_unknown"],
                     totals["ends_unreadable"], totals["obligations"], totals["recovered"],
                     totals["lost"], totals["indeterminate"], totals["untraced"]))
    lines.append("recovered attested by the rearm of the SAME cadence (same prompt): %d of %d" % (
        totals["recovered_same_prompt"], totals["recovered"]))
    delay = totals["delay_to_recovery_seconds"]
    if delay["count"]:
        lines.append("delay to recovery: median %d s | max %d s | min %d s (n=%d)" % (
            delay["median"], delay["max"], delay["min"], delay["count"]))
    lines.append("")
    shown = report["lanes"] if not top else report["lanes"][:top]
    lines.append("lanes (%d of %d):" % (len(shown), len(report["lanes"])))
    lines.append("  %-34s %5s %5s %5s %6s %8s %9s %6s %7s %8s %10s %13s %s" % (
        "lane", "ends", "cuts", "unk", "unrd", "in flight", "recovered", "lost", "indet.",
        "untraced", "same prompt", "delay_median", "detectors"))
    for lane in shown:
        delay = lane["delay_to_recovery_seconds"]
        lines.append("  %-34s %5d %5d %5d %6d %8d %9d %6d %7d %8d %10d %13s %s" % (
            lane["lane"][:34], lane["ends"], lane["cuts"], lane["ends_cause_unknown"],
            lane["ends_unreadable"], lane["obligations"], lane["recovered"], lane["lost"],
            lane["indeterminate"], lane["untraced"], lane["recovered_same_prompt"],
            "-" if delay["median"] is None else "%d s" % delay["median"],
            ", ".join("%s %d" % item for item in lane["by_detector"].items())))
    lines.append("")
    lines.append("blind spots:")
    for line in report["blind_spots"]:
        lines.append("  - " + line)
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="lost-work.py",
        description=("Synthesis of the work left in flight by the ended sessions, per lane and "
                     "per window (#5336 organ 4): ends of session (the measured cuts counted "
                     "apart), obligations in flight, recovered, lost, delay to recovery. A view "
                     "over open-obligations.py and channel-trace.py. JSON with --json, table on "
                     "stdout."),
        epilog=("Reads the JSON reports of the two organs. It measures nothing of its own and "
                "prints no message content."),
    )
    parser.add_argument("--obligations", required=True,
                        help="JSON report of open-obligations.py (--json PATH)")
    parser.add_argument("--traces", required=True,
                        help="JSON report of channel-trace.py (--json PATH)")
    parser.add_argument("--json", default=None,
                        help="write the JSON report to PATH ('-' = JSON on stdout, no table)")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP,
                        help="lane rows in the table, 0 = all (default: %(default)s)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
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
