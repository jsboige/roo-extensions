#!/usr/bin/env python3
"""Tests for run-fleet-view-check.py (#3833 case 19 / #603 case 19).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up.

The consumer runs the REAL readers (session-view-fleet.py,
config-view-fleet.py) in-process against a temporary state directory with
fabricated machine snapshots and a frozen clock (``--now``): no shared store
is consulted and nothing is written anywhere but the temp dir.

What the #3833 case-19 acceptance needs is covered here: a scheduled run
leaves a record that (a) is green only when both readers exit 0, (b) names
the seats that are not fresh, the machines that drift and the keys split
without majority — kept distinct, and (c) never turns an instrument failure
into a green verdict (exit 2, fail-closed).
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "diagnostic", "run-fleet-view-check.py",
)
_SPEC = importlib.util.spec_from_file_location("run_fleet_view_check", _SCRIPT)
run_fleet_view_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_fleet_view_check)

NOW_ISO = "2026-11-15T21:00:00+00:00"
FRESH_ISO = "2026-11-15T20:59:00+00:00"
SESSION_LATE_ISO = "2026-11-15T20:00:00+00:00"  # older than the 15 min session threshold

MACHINES = ("myia-web1", "myia-web2", "myia-po-2028")

# Real snapshots carry the canonical permissions.deny ENSURE-list, and the
# reader now judges that key by inclusion of the repository template (#5162):
# a fixture that omits canonical entries is a seat in genuine drift, not a
# quiet fleet. Read the template instead of hard-coding a copy of it.
_TEMPLATE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "..", ".claude", "configs", "settings.template.json",
)


def _canonical_deny():
    with open(_TEMPLATE, "r", encoding="utf-8") as handle:
        return list(json.load(handle)["permissions"]["deny"])


def _session_payload(generated_at):
    """Machine state file shaped like session-view.py --write."""
    return {
        "machine": "some-machine",
        "generatedAt": generated_at,
        "restSeconds": 3600,
        "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 0},
        "sessions": [
            {
                "file": "0.json", "pid": 1000, "workspace": "roo-extensions",
                "status": "repos-recent", "ageMs": 1000, "kind": "interactive",
                "entrypoint": "claude-vscode",
            }
        ],
    }


def _canonical_hooks():
    """The hook list a seat holds once the template's hooks are deployed.

    Built by the PRODUCER's own reader (config-view.py `_collect_hooks`), so
    the fixture never drifts from the template (#6033).
    """
    spec = importlib.util.spec_from_file_location(
        "config_view",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "..", "diagnostic", "config-view.py"),
    )
    config_view = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config_view)
    with open(_TEMPLATE, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    return config_view._collect_hooks(payload)


def _config_payload(generated_at, machine, model="sonnet", effort_level="high"):
    """Machine snapshot shaped like config-view.py --write."""
    return {
        "machine": machine,
        "generatedAt": generated_at,
        "schemaVersion": "1.1.0",
        "config": {
            "mcpServers": ["roo-state-manager"],
            "env": {
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
                "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
                "ENABLE_TOOL_SEARCH": "true",
            },
            "permissions": {
                "mode": "auto-approve",
                "deny": _canonical_deny(),
            },
            "model": model,
            "outputStyle": "Proactive",
            "effortLevel": effort_level,
            "flags": {"disableBundledSkills": True},
            "hooks": _canonical_hooks(),
        },
    }


class FleetViewCheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, "session-view"))
        os.makedirs(os.path.join(self.root, "config-view"))
        self.manifest = os.path.join(self.root, "fleet-manifest.json")
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": {name: {} for name in MACHINES}}, handle)
        self.out = os.path.join(self.root, "out", "last-check.json")

    def tearDown(self):
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _write(self, subdir, machine, payload):
        path = os.path.join(self.root, subdir, f"{machine}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

    def _all_fresh(self):
        for machine in MACHINES:
            self._write("session-view", machine, _session_payload(FRESH_ISO))
            self._write("config-view", machine, _config_payload(FRESH_ISO, machine))

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run_fleet_view_check.main([
                "--shared-path", self.root,
                "--manifest", self.manifest,
                "--out", self.out,
                "--now", NOW_ISO,
                *extra,
            ])
        return code, out.getvalue(), err.getvalue()

    def _record(self):
        with open(self.out, encoding="utf-8") as handle:
            return json.load(handle)

    # -- green ------------------------------------------------------------

    def test_all_fresh_records_green_and_exits_0(self):
        self._all_fresh()
        code, out, _ = self._run()
        self.assertEqual(code, 0)
        self.assertIn("fleet-view-check: green (session=0 config=0)", out)
        record = self._record()
        self.assertEqual(record["verdict"], "green")
        self.assertEqual(record["checkedAt"], NOW_ISO)
        self.assertEqual(record["sharedPath"], self.root)
        self.assertEqual(sorted(record["readers"]), ["config", "session"])
        for entry in record["readers"].values():
            self.assertEqual(entry["exit"], 0)
            self.assertEqual(entry["notFresh"], [])
            self.assertEqual(entry["drifting"], [])
            self.assertEqual(entry["splitKeys"], [])
            self.assertNotIn("error", entry)

    # -- attention: the three exit-1 causes stay distinct ------------------

    def test_seat_published_before_the_hooks_section_is_named(self):
        """A seat whose snapshot carries NO hook section (a producer older
        than #6033) is not certified green: it is named, under its own key, so
        a missing hook is never confused with an unread one."""
        self._all_fresh()
        payload = _config_payload(FRESH_ISO, "myia-po-2028")
        payload["config"].pop("hooks")
        payload["schemaVersion"] = "1.0.0"
        self._write("config-view", "myia-po-2028", payload)
        code, out, _ = self._run()
        self.assertEqual(code, 0)  # a verdict was recorded: the reader's exit is inside it
        self.assertIn("fleet-view-check: attention", out)
        self.assertEqual(self._record()["verdict"], "attention")
        config = self._record()["readers"]["config"]
        self.assertEqual(config["exit"], 1)
        self.assertEqual([d["machine"] for d in config["drifting"]],
                         ["myia-po-2028"])
        self.assertEqual(config["drifting"][0]["driftKeys"], ["hooks-non-mesure"])

    def test_late_session_seat_is_attention_not_a_task_failure(self):
        self._all_fresh()
        code, _, _ = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(self._record()["verdict"], "green")

        # A second run must overwrite the first record, not stack beside it.
        self._write("session-view", "myia-web2", _session_payload(SESSION_LATE_ISO))
        code, out, _ = self._run()
        self.assertEqual(code, 0, "a late fleet is a finding, not a task failure")
        self.assertIn("fleet-view-check: attention (session=1 config=0)", out)
        record = self._record()
        self.assertEqual(record["verdict"], "attention")
        session = record["readers"]["session"]
        self.assertEqual(session["exit"], 1)
        self.assertEqual(
            [(item["machine"], item["state"]) for item in session["notFresh"]],
            [("myia-web2", "en-retard")],
        )
        self.assertEqual(record["readers"]["config"]["exit"], 0)

    def test_absent_config_seat_is_attention(self):
        self._all_fresh()
        os.remove(os.path.join(self.root, "config-view", "myia-po-2028.json"))
        code, _, _ = self._run()
        self.assertEqual(code, 0)
        config = self._record()["readers"]["config"]
        self.assertEqual(config["exit"], 1)
        self.assertEqual(
            [(item["machine"], item["state"]) for item in config["notFresh"]],
            [("myia-po-2028", "absent")],
        )
        self.assertEqual(config["drifting"], [])

    def test_drifting_machine_is_named_with_its_keys(self):
        self._all_fresh()
        self._write("config-view", "myia-po-2028",
                    _config_payload(FRESH_ISO, "myia-po-2028", effort_level="low"))
        code, _, _ = self._run()
        self.assertEqual(code, 0)
        record = self._record()
        self.assertEqual(record["verdict"], "attention")
        config = record["readers"]["config"]
        self.assertEqual(config["exit"], 1)
        self.assertEqual(config["notFresh"], [], "a drifting machine is still fresh")
        self.assertEqual(len(config["drifting"]), 1)
        self.assertEqual(config["drifting"][0]["machine"], "myia-po-2028")
        self.assertTrue(config["drifting"][0]["driftKeys"])
        self.assertEqual(config["splitKeys"], [])
        self.assertEqual(record["readers"]["session"]["exit"], 0)

    def test_split_without_majority_is_recorded_apart_from_drift(self):
        self._all_fresh()
        self._write("config-view", "myia-web2",
                    _config_payload(FRESH_ISO, "myia-web2", effort_level="low"))
        # Two fresh witnesses disagreeing: no strict majority (review B1, PR #4764).
        os.remove(os.path.join(self.root, "config-view", "myia-po-2028.json"))
        code, _, _ = self._run()
        self.assertEqual(code, 0)
        config = self._record()["readers"]["config"]
        self.assertEqual(config["exit"], 1)
        self.assertTrue(config["splitKeys"], "a split fleet is reported, never certified green")
        self.assertEqual(config["drifting"], [], "a split has no machine to blame")

    # -- instrument: fail-closed -------------------------------------------

    def test_missing_state_dirs_is_instrument_and_exits_2(self):
        empty = os.path.join(self.root, "nowhere")
        os.makedirs(empty)
        code, out, _ = self._run("--shared-path", empty)
        self.assertEqual(code, 2)
        self.assertIn("fleet-view-check: instrument", out)
        record = self._record()
        self.assertEqual(record["verdict"], "instrument")
        for name in ("session", "config"):
            self.assertEqual(record["readers"][name]["exit"], 2)
            self.assertTrue(record["readers"][name]["error"])

    def test_no_shared_path_is_instrument_and_exits_2(self):
        code, _, _ = self._run("--shared-path", "")
        self.assertEqual(code, 2)
        record = self._record()
        self.assertEqual(record["verdict"], "instrument")
        self.assertEqual(record["readers"], {})
        self.assertIn("shared-path", record["error"])

    def test_reader_that_fails_to_load_overwrites_a_previous_green_record(self):
        """Review BLOCKER on PR #5137: the import lives inside the fail-closed path.

        A renamed reader / syntax error after a bad pull must overwrite the
        record, never leave an earlier ``green`` in place for a lane to read.
        """
        self._all_fresh()
        code, _, _ = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(self._record()["verdict"], "green")

        original = run_fleet_view_check.READERS
        try:
            run_fleet_view_check.READERS = (
                ("session", "no-such-reader.py"),
                ("config", "config-view-fleet.py"),
            )
            code, out, _ = self._run()
        finally:
            run_fleet_view_check.READERS = original

        self.assertEqual(code, 2)
        self.assertIn("fleet-view-check: instrument", out)
        record = self._record()
        self.assertEqual(record["verdict"], "instrument",
                         "the stale green record must be replaced, not kept")
        self.assertEqual(record["checkedAt"], NOW_ISO)
        session = record["readers"]["session"]
        self.assertEqual(session["exit"], 2)
        self.assertTrue(session["error"], "the import failure is named, not swallowed")
        self.assertEqual(record["readers"]["config"]["exit"], 0,
                         "the healthy reader still measured")

    # -- building blocks ---------------------------------------------------

    def test_verdict_of_precedence(self):
        green = {"exit": 0}
        finding = {"exit": 1}
        broken = {"exit": 2}
        self.assertEqual(run_fleet_view_check.verdict_of({"a": green, "b": green}), "green")
        self.assertEqual(run_fleet_view_check.verdict_of({"a": green, "b": finding}), "attention")
        self.assertEqual(run_fleet_view_check.verdict_of({"a": finding, "b": broken}),
                         "instrument", "an instrument failure is never downgraded to attention")

    def test_write_record_creates_directory_and_overwrites(self):
        path = os.path.join(self.root, "nested", "dir", "last-check.json")
        run_fleet_view_check.write_record(path, {"verdict": "green"})
        run_fleet_view_check.write_record(path, {"verdict": "attention"})
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), {"verdict": "attention"})
        leftovers = [name for name in os.listdir(os.path.dirname(path)) if ".tmp-" in name]
        self.assertEqual(leftovers, [], "the tmp file is replaced, never left behind")


if __name__ == "__main__":
    unittest.main()
