#!/usr/bin/env python3
"""obligations-report.py — the wiring of #5336 (organ 5). Not an organ.

The three organs of #5336 answer one question each, in this order:

  2. open-obligations.py  what a cut session left in flight, by detector (extraction)
  3. channel-trace.py     for each obligation, is a rearm attested after the cut
  4. lost-work.py         the synthesis per lane: cuts, in flight, recovered, lost, delay

This script runs the three in that order and prints the row of ONE lane — by default the
lane of the seat that runs it — so that a session resuming after a restart reads what the
last cut left behind BEFORE it reads the channels by hand (the step 2 of /reprise).

It measures nothing of its own: every number comes from the three reports. It prints no
message content, no cron prompt and no full path — ids, timestamps, expressions only.

Exit codes:
  0  the lane row was measured and printed
  1  usage error (argparse)
  2  nothing measured for that lane, or an instrument failed -- say it, never conclude
     "nothing was in flight"

Usage:
  python -I scripts/diagnostic/obligations-report.py
  python -I scripts/diagnostic/obligations-report.py --lane myia-po-2024:roo-extensions
  python -I scripts/diagnostic/obligations-report.py --since-hours 336 --json $D/report.json

unittest style: the static CI job discovers it under scripts/testing/python.
"""

import argparse
import importlib.util
import json
import ntpath
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SINCE_HOURS = 720.0   # 30 days, the window of the organs
DEFAULT_TOP = 25
DEFAULT_WORK_DIR = os.path.join(".tmp", "obligations")


def _load(name, filename):
    """Import a module of this directory by path (same helper as channel-trace.py)."""
    path = os.path.join(HERE, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("%s not found next to this script" % filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


open_obligations = _load("open_obligations", "open-obligations.py")
channel_trace = _load("channel_trace", "channel-trace.py")
lost_work = _load("lost_work", "lost-work.py")


def default_lane(cwd=None):
    """The lane of the seat that runs this script: ``<machine>:<workspace>``.

    The workspace is read with ``ntpath`` (like organ 1 does): the cwd comes from a
    transcript written on Windows, whatever the platform that reads it.
    """
    machine = os.environ.get("COMPUTERNAME") or "unknown"
    workspace = ntpath.basename(str(cwd or os.getcwd()).rstrip("/\\"))
    return "%s:%s" % (machine, workspace or "?")


def _organ_args(parser, argv):
    return parser.parse_args(argv)


def _write(path, report):
    """Write the JSON report of an organ where the next organ reads it."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def run(lane=None, since_hours=DEFAULT_SINCE_HOURS, work_dir=DEFAULT_WORK_DIR,
        projects_dir=None, sessions_dir=None, boots_file=None, now_epoch=None):
    """Run the three organs and return the report of organ 4 plus the lane row.

    The two intermediate reports are written in ``work_dir``; the caller may read them.
    """
    os.makedirs(work_dir, exist_ok=True)
    obligations_path = os.path.join(work_dir, "obligations.json")
    traces_path = os.path.join(work_dir, "traces.json")

    shared = []
    if projects_dir:
        shared += ["--projects-dir", projects_dir]
    if sessions_dir:
        shared += ["--sessions-dir", sessions_dir]
    if boots_file:
        shared += ["--boots-file", boots_file]

    args = _organ_args(open_obligations.build_parser(), shared + [
        "--since-hours", str(since_hours), "--json", obligations_path])
    if since_hours == 0:
        args.since_hours = None
    obligations = open_obligations.collect(args, now_epoch=now_epoch)
    _write(obligations_path, obligations)

    args = _organ_args(channel_trace.build_parser(), shared + [
        "--obligations", obligations_path, "--since-hours", str(since_hours),
        "--json", traces_path])
    if since_hours == 0:
        args.since_hours = None
    traces = channel_trace.collect(args, now_epoch=now_epoch)
    _write(traces_path, traces)

    args = _organ_args(lost_work.build_parser(), [
        "--obligations", obligations_path, "--traces", traces_path])
    view = lost_work.collect(args, now_epoch=now_epoch)

    wanted = lane or default_lane()
    row = None
    # The machine of the seat is written in upper case by the OS and in lower case by
    # the session metadata: the lane is compared without case.
    for item in view.get("lanes", []):
        if (item.get("lane") or "").lower() == wanted.lower():
            row = item
            break
    return {"view": view, "lane": wanted, "row": row,
            "obligations_path": obligations_path, "traces_path": traces_path}


def render(result):
    """The lane row and what the organs could not measure. No content, ever."""
    view = result["view"]
    lane = result["lane"]
    row = result["row"]
    lines = []
    lines.append("obligations-report (#5336 organe 5) - %s - mesure %s" % (
        lane, view.get("measured_at")))
    hours = view.get("window", {}).get("hours")
    lines.append("fenetre : %s | detecteurs construits : %s | idees documentees, non construites : %s" % (
        ("%s h" % hours) if hours else "sans limite",
        ", ".join(view.get("detectors", {}).get("built", [])),
        ", ".join(view.get("detectors", {}).get("documented_ideas", []))))
    if row is None:
        lines.append("lane %s : aucune coupe mesuree dans la fenetre" % lane)
    else:
        delay = row.get("delay_to_recovery_seconds", {})
        lines.append("lane %s - cuts %d | en vol %d | retrouvees %d (meme cadence %d) | "
                     "perdues %d | indeterminees %d | non tracees %d | delai median %s" % (
                         lane, row.get("cuts", 0), row.get("obligations", 0),
                         row.get("recovered", 0), row.get("recovered_same_prompt", 0),
                         row.get("lost", 0), row.get("indeterminate", 0),
                         row.get("untraced", 0),
                         "-" if delay.get("median") is None else "%d s" % delay["median"]))
        if row.get("lost"):
            lines.append("  une cadence armee a la coupe n'a pas ete rearmee depuis : "
                         "a rearmer avant de clore")
    spots = view.get("blind_spots") or []
    if spots:
        lines.append("angles morts :")
        for spot in spots:
            lines.append("  - " + spot)
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="obligations-report.py",
        description=("Runs the three organs of #5336 in order and prints the row of one "
                     "lane: what the last cut left in flight (the step 2 of /reprise)."),
        epilog=("Reads the local transcripts of the seat. Never prints message content, "
                "cron prompt, tool output or a full path."),
    )
    parser.add_argument("--lane", default=None,
                        help="lane to read (default: the lane of this seat)")
    parser.add_argument("--since-hours", type=float, default=DEFAULT_SINCE_HOURS,
                        help="window of the organs, in hours (default: %(default)s h)")
    parser.add_argument("--work-dir", default=DEFAULT_WORK_DIR,
                        help="where the two intermediate reports are written "
                             "(default: %(default)s)")
    parser.add_argument("--projects-dir", default=None,
                        help="projects directory (default: ~/.claude/projects)")
    parser.add_argument("--sessions-dir", default=None,
                        help="session registry directory (default: ~/.claude/sessions)")
    parser.add_argument("--boots-file", default=None,
                        help="boot history of organ 1 (one ISO-8601 UTC timestamp per line)")
    parser.add_argument("--json", default=None,
                        help="write the report of organ 4 to PATH")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = run(lane=args.lane, since_hours=args.since_hours, work_dir=args.work_dir,
                     projects_dir=args.projects_dir, sessions_dir=args.sessions_dir,
                     boots_file=args.boots_file)
    except (OSError, ValueError, RuntimeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(render(result))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(result["view"], handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    if result["row"] is None:
        # Nothing measured for that lane: say it, never conclude "nothing was in flight".
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
