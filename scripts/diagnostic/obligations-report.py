#!/usr/bin/env python3
"""obligations-report.py — the wiring of #5336 (organ 5). Not an organ.

The three organs of #5336 answer one question each, in this order:

  2. open-obligations.py  what an ended session left in flight, by detector (extraction)
  3. channel-trace.py     for each obligation, is a rearm attested after the end
  4. lost-work.py         the synthesis per lane: ends, in flight, recovered, lost, delay

This script runs the three in that order and prints the row of ONE lane — by default the
lane of the seat that runs it — so that a session resuming after a restart reads what the
last end left behind BEFORE it reads the channels by hand (the step 2 of /reprise).

It measures nothing of its own: every number comes from the three reports. It prints no
message content, no cron prompt and no full path — ids, timestamps, expressions only.

Exit codes (the two failures are told apart, review of 2026-12-30):
  0  the lane row was measured and printed
  1  usage error (argparse), or the ``--json`` report could not be written -- two causes,
     both said on stderr: the folder does not exist (said BEFORE the organs run, they
     read for minutes, by the name of the folder only) or the write failed AFTER the
     measurement (the row is still printed)
  2  NOTHING WAS READ: an instrument failed (unreadable source, malformed report) -- say
     it, never conclude "nothing was in flight"
  3  the lane is ABSENT: the organs read their sources, and this lane has no end of
     session in the window -- said as it is (a wrong lane name is a frequent cause)

The row announces the exit the script returns, and it is printed AFTER the ``--json``
write: a row that says ``exit 3`` is followed by the exit 3, never by a 1 (review of
2026-12-30: the row announced 3, then the write failed and the script returned 1).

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

# The two failures are told apart: nothing was read (an instrument failed) is not the
# lane being absent (the organs read, this lane has no end of session in the window).
EXIT_MEASURED = 0
EXIT_USAGE = 1
EXIT_NOTHING_READ = 2
EXIT_LANE_ABSENT = 3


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


def render(result, exit_code=EXIT_LANE_ABSENT):
    """The lane row and what the organs could not measure. No content, ever.

    ``exit_code`` is the exit the script will return: the row announces it, so it is
    printed after the ``--json`` write (review of 2026-12-30).
    """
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
        # The organs read their sources: this lane has no end of session in the window.
        # This is NOT "nothing was in flight" (that is exit 2, nothing read).
        read = [item.get("lane") for item in (view.get("lanes") or []) if item.get("lane")]
        lines.append("lane %s : absente de la fenetre -- les organes ont lu, aucune fin de "
                     "session de cette lane n'y est (exit %d)" % (lane, exit_code))
        if read:
            lines.append("lanes lues dans la fenetre (%d) : %s" % (
                len(read), ", ".join(read[:DEFAULT_TOP])))
        else:
            lines.append("aucune fin de session mesuree dans la fenetre, pour aucune lane")
    else:
        delay = row.get("delay_to_recovery_seconds", {})
        lines.append("lane %s - fins %d (coupures %d, cause non mesuree %d, fin illisible %d) | "
                     "en vol %d | retrouvees %d (meme cadence %d) | "
                     "perdues %d | indeterminees %d | non tracees %d | delai median %s" % (
                         lane, row.get("ends", 0), row.get("cuts", 0),
                         row.get("ends_cause_unknown", 0), row.get("ends_unreadable", 0),
                         row.get("obligations", 0),
                         row.get("recovered", 0), row.get("recovered_same_prompt", 0),
                         row.get("lost", 0), row.get("indeterminate", 0),
                         row.get("untraced", 0),
                         "-" if delay.get("median") is None else "%d s" % delay["median"]))
        if row.get("lost"):
            lines.append("  une cadence armee dans une session terminee n'a pas ete rearmee "
                         "depuis : a rearmer avant de clore")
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


def _json_target_ok(path):
    """Say whether the ``--json`` report can be written, before the organs are run.

    Measured on 2026-12-30: a ``--json`` given in a folder that does not exist made the
    runner read the transcripts for two minutes, print the row, then die on a traceback.
    The name of the folder is printed, never a full path.
    """
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.isdir(folder):
        return True
    print("error: le dossier du rapport --json n'existe pas (exit %d) : %s -- rien n'a "
          "ete lu" % (EXIT_USAGE, os.path.basename(folder) or "."), file=sys.stderr)
    return False


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.json and not _json_target_ok(args.json):
        return EXIT_USAGE
    try:
        result = run(lane=args.lane, since_hours=args.since_hours, work_dir=args.work_dir,
                     projects_dir=args.projects_dir, sessions_dir=args.sessions_dir,
                     boots_file=args.boots_file)
    except (OSError, ValueError, RuntimeError) as exc:
        # nothing was read: an instrument failed -- never "nothing was in flight"
        print("error: rien n'a ete lu (exit %d) : %s" % (EXIT_NOTHING_READ, exc), file=sys.stderr)
        return EXIT_NOTHING_READ
    # The exit is decided BEFORE the row is printed: the row announces it (review of
    # 2026-12-30 -- it announced exit 3, then the --json write failed and the script
    # returned 1). The write is attempted first, the row comes after.
    # exit 3: the organs read their sources and this lane has no end of session in the
    # window -- a second meaning, a second exit. It is NOT "nothing was read" (2).
    exit_code = EXIT_LANE_ABSENT if result["row"] is None else EXIT_MEASURED
    json_written = True
    if args.json:
        try:
            with open(args.json, "w", encoding="utf-8") as handle:
                json.dump(result["view"], handle, indent=2, ensure_ascii=False)
                handle.write("\n")
        except OSError:
            # the report file was not written; the row is still printed below. Said, never
            # a traceback. The exit is the usage error, whatever the lane is.
            exit_code = EXIT_USAGE
            json_written = False
    print(render(result, exit_code))
    if not json_written:
        # printed after the row: the row says the exit the script returns (1), and it
        # stays true.
        print("error: le rapport --json n'a pas ete ecrit (exit %d) -- la ligne "
              "mesuree reste ci-dessus" % EXIT_USAGE, file=sys.stderr)
        return EXIT_USAGE
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
