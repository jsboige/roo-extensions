#!/usr/bin/env python3
"""run-fleet-view-check.py — case 19 consumer (#3833 / #603): one run, one recorded verdict.

The two aggregated fleet readers already answer "is the fleet fresh and in
consensus": session-view-fleet.py (freshness of the per-seat session files,
step 3) and config-view-fleet.py (freshness + consensus drift, cases 17-18).
Each encodes its verdict in an exit code and prints the details with --json.

Case 19 ("verification periodique planifiee") was open because nothing ran
those readers on a schedule: as of 01/12 no script, task or workflow of the
repo called them (issue #3833 state block). This consumer is what the
scheduled task runs (installer:
``scripts/scheduling/install-fleet-view-check-schtask.ps1``). It:

1. runs BOTH readers against the same shared state, in-process, capturing
   their --json payload (never their table);
2. reduces each payload to what an alert needs: the seats that are not
   fresh, the machines drifting from the consensus, the keys split without a
   majority (the three exit-1 causes, kept distinct on purpose);
3. overwrites ONE record file atomically (default
   ``~/.roo-state-manager/fleet-view/last-check.json``).

Quiet channel: the consumer never posts to a dashboard (#3833). A lane cycle
reads the record and relays what it finds: the reader is named in
``.claude/skills/executor/SKILL.md``, Phase 1 step 6 ("Canal agrégé"), which a
lane executes at every cycle.

Verdict of the record:

* ``green``      -- both readers exit 0.
* ``attention``  -- at least one reader exits 1 (something is late, drifting
                    or split): the run itself succeeded.
* ``instrument`` -- a reader exits 2 (no shared path, no state directory, no
                    usable roster) or prints unparseable JSON: nothing was
                    measured. Fail-closed: never reported as green.

Exit code of this script (what the scheduled task stores as LastTaskResult):
``0`` when a verdict was recorded (green or attention), ``2`` on instrument
failure. The fleet being late is a finding, not a task failure: the task
stays green while the record says ``attention``.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import io
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", ".."))
DEFAULT_MANIFEST = os.path.join(_REPO_ROOT, ".claude", "configs", "fleet-manifest.json")
DEFAULT_OUT = os.path.join(
    os.path.expanduser("~"), ".roo-state-manager", "fleet-view", "last-check.json"
)

STATE_FRAIS = "frais"

# (record key, reader file). Dashes in filenames forbid plain imports: load
# by path, same pattern as the readers and their tests.
READERS = (
    ("session", "session-view-fleet.py"),
    ("config", "config-view-fleet.py"),
)

VERDICT_GREEN = "green"
VERDICT_ATTENTION = "attention"
VERDICT_INSTRUMENT = "instrument"

EXIT_OK = 0
EXIT_FINDING = 1
EXIT_INSTRUMENT = 2


def _load_reader(name, filename):
    spec = importlib.util.spec_from_file_location(
        f"fleet_check_reader_{name}", os.path.join(_SCRIPT_DIR, filename)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_reader(name, filename, shared_path, manifest, now):
    """Load one reader and run it with --json; return its reduced record entry.

    Fail-closed: anything that prevents a reading (import failure, reader
    exit 2, raised system exit, unparseable output) yields ``exit: 2`` and an
    ``error`` — the entry is never mistaken for a green reading. The import
    lives INSIDE the try on purpose: a renamed file or a syntax error after a
    bad pull must overwrite the previous record, never leave it in place.
    """
    argv = ["--json", "--shared-path", shared_path, "--manifest", manifest]
    if now:
        argv += ["--now", now]

    entry = {
        "exit": EXIT_INSTRUMENT,
        "error": None,
        "notFresh": [],
        "drifting": [],
        "splitKeys": [],
    }
    out, err = io.StringIO(), io.StringIO()
    try:
        reader = _load_reader(name, filename)
        with redirect_stdout(out), redirect_stderr(err):
            entry["exit"] = int(reader.main(argv))
    except SystemExit as exc:
        entry["exit"] = EXIT_INSTRUMENT
        entry["error"] = f"reader exited: {exc.code}"
    except Exception as exc:  # a reader that crashes did not measure anything
        entry["exit"] = EXIT_INSTRUMENT
        entry["error"] = f"reader raised {type(exc).__name__}: {exc}"

    payload = None
    if entry["exit"] != EXIT_INSTRUMENT and out.getvalue().strip():
        try:
            payload = json.loads(out.getvalue())
        except ValueError:
            payload = None
    if payload is None:
        entry["exit"] = EXIT_INSTRUMENT
        entry["error"] = entry["error"] or err.getvalue().strip() or "reader printed no JSON"
        return entry

    del entry["error"]
    summary = payload.get("summary", {})
    entry["summary"] = summary
    for machine in payload.get("machines", []):
        name = machine.get("machine")
        if machine.get("state") != STATE_FRAIS:
            entry["notFresh"].append({
                "machine": name,
                "state": machine.get("state"),
                "ageSeconds": machine.get("ageSeconds"),
            })
        if machine.get("driftKeys"):
            entry["drifting"].append({
                "machine": name,
                "driftKeys": machine["driftKeys"],
            })
    # The config reader reports keys with no strict majority here (review B1
    # on PR #4764): a fleet-wide disagreement with no machine to blame.
    entry["splitKeys"] = list(summary.get("splitKeys", []))
    return entry


def verdict_of(entries):
    codes = [entry["exit"] for entry in entries.values()]
    if any(code not in (EXIT_OK, EXIT_FINDING) for code in codes):
        return VERDICT_INSTRUMENT
    if EXIT_FINDING in codes:
        return VERDICT_ATTENTION
    return VERDICT_GREEN


def write_record(path, record):
    """Overwrite the record atomically (tmp file + replace)."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp_path = f"{path}.tmp-{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp_path, path)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="run-fleet-view-check.py",
        description=(
            "Case 19 consumer (#3833 / #603): run both aggregated fleet readers "
            "and record ONE verdict file. Quiet channel: nothing is posted to a "
            "dashboard. Exit 0 = verdict recorded (green or attention), "
            "exit 2 = the instrument could not measure."
        ),
    )
    parser.add_argument("--shared-path", default=os.environ.get("ROOSYNC_SHARED_PATH"),
                        help="shared state root (default: $ROOSYNC_SHARED_PATH)")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST,
                        help="fleet manifest providing the roster "
                             "(default: .claude/configs/fleet-manifest.json)")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="record file, overwritten atomically "
                             "(default: %(default)s)")
    parser.add_argument("--now", help="freeze the clock (ISO 8601, tests only)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    checked_at = args.now or datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat(timespec="seconds")

    if not args.shared_path:
        record = {
            "checkedAt": checked_at,
            "sharedPath": None,
            "verdict": VERDICT_INSTRUMENT,
            "readers": {},
            "error": "--shared-path or $ROOSYNC_SHARED_PATH is required",
        }
        write_record(args.out, record)
        print(f"fleet-view-check: {VERDICT_INSTRUMENT} (no shared path) -> {args.out}")
        return EXIT_INSTRUMENT

    entries = {}
    for name, filename in READERS:
        entries[name] = run_reader(name, filename, args.shared_path, args.manifest, args.now)

    record = {
        "checkedAt": checked_at,
        "sharedPath": args.shared_path,
        "verdict": verdict_of(entries),
        "readers": entries,
    }
    write_record(args.out, record)
    codes = " ".join(f"{name}={entry['exit']}" for name, entry in entries.items())
    print(f"fleet-view-check: {record['verdict']} ({codes}) -> {args.out}")
    return EXIT_INSTRUMENT if record["verdict"] == VERDICT_INSTRUMENT else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
