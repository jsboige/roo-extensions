#!/usr/bin/env python3
"""Tests for config-view-fleet.py (#3833, step 4 / #603 cases 17-18).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up.

Everything runs against a temporary state directory with fabricated machine
snapshots and a frozen clock (``--now``): no shared store is consulted and
nothing is written anywhere but the temp dir.

The #3833 acceptance criterion — « une alerte part quand une machine de test
dérive » — is covered at unit level by FleetConfigViewTest.test_divergent_machine_flagged:
a fixture machine holding a divergent value is flagged in the table AND drives
exit 1 (the alert signal consumed by the periodic check, case 19).

Split fleets (no strict majority — review B1 on PR #4764) are covered by
test_split_fleet_no_majority_reported_exit_1, test_two_fresh_disagree_split_reported
(the 2-seat pilot reproduction) and test_four_fresh_two_two_split: the split is
reported SANS MAJORITE, drives exit 1, and surfaces as summary.splitKeys in
--json — never certified healthy.

``model`` is observe-only since #5510: two fresh seats holding different model
values report nothing (test_model_observe_only_two_seats_differ_exit_0), the
values stay published per seat, and a declared ``model`` choice is inert
(test_declared_model_choice_is_inert).
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "diagnostic", "config-view-fleet.py",
)
_SPEC = importlib.util.spec_from_file_location("config_view_fleet", _SCRIPT)
config_view_fleet = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(config_view_fleet)

NOW_ISO = "2026-11-15T21:00:00+00:00"
FRESH_ISO = "2026-11-15T20:59:00+00:00"


def _snapshot(generated_at, env=None, permissions=None, machine="some-machine",
              model="sonnet", output_style="Proactive", effort_level="high",
              flags=None, hooks=None):
    """Build a snapshot payload shaped like config-view.py --write.

    ``hooks`` is the section published by config-view.py since #6033 (event /
    matcher / script names). Left out, the snapshot carries NO hook section —
    the shape of a producer older than #6033.
    """
    config = {
        "mcpServers": ["roo-state-manager", "sk-agent"],
        "env": env if env is not None else {
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
            "ENABLE_TOOL_SEARCH": "true",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
        },
        "permissions": permissions if permissions is not None else {
            "mode": "auto-approve",
            "deny": ["AskUserQuestion", "NotebookEdit"],
        },
        "model": model,
        "outputStyle": output_style,
        "effortLevel": effort_level,
        "flags": flags if flags is not None else {"disableBundledSkills": True},
    }
    if hooks is not None:
        config["hooks"] = hooks
    return {
        "machine": machine,
        "generatedAt": generated_at,
        "schemaVersion": "1.1.0",
        "config": config,
    }


class FleetConfigViewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.state_dir = os.path.join(self.root, "config-view")
        os.makedirs(self.state_dir)
        self.manifest = os.path.join(self.root, "fleet-manifest.json")
        self._write_manifest(["myia-web1", "myia-web2", "myia-po-2028"])
        self.template = os.path.join(self.root, "settings.template.json")
        self._write_template(["AskUserQuestion", "NotebookEdit"])

    def tearDown(self):
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _write_manifest(self, names, choices=None):
        """Write a fixture manifest; ``choices`` maps machine -> declared
        judged-key values (#5277), written as ``machines.<machine>.choices``."""
        choices = choices or {}
        machines = {
            name: ({"choices": choices[name]} if name in choices else {})
            for name in names
        }
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": machines}, handle)

    def _write_manifest_bytes(self, raw):
        """Write the manifest verbatim (e.g. UTF-8 with BOM, as PS 5.1 emits)."""
        with open(self.manifest, "wb") as handle:
            handle.write(raw)

    def _write_template(self, deny):
        """The canonical ENSURE-list the drift verdict judges deny against
        (#5162). Tests never read the repository's real template."""
        with open(self.template, "w", encoding="utf-8") as handle:
            json.dump({"permissions": {"mode": "auto-approve", "deny": deny}}, handle)

    def _write_state(self, machine, payload):
        with open(os.path.join(self.state_dir, f"{machine}.json"), "w",
                  encoding="utf-8") as handle:
            if isinstance(payload, str):
                handle.write(payload)
            else:
                json.dump(payload, handle)

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = config_view_fleet.main([
                "--shared-path", self.root,
                "--manifest", self.manifest,
                "--template", self.template,
                "--now", NOW_ISO,
                *extra,
            ])
        return code, out.getvalue(), err.getvalue()

    def _three_fresh(self):
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO))

    # -- freshness / states ------------------------------------------------

    def test_all_fresh_no_drift_exit_0(self):
        self._three_fresh()
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("3 frais", out)
        self.assertIn("0 machine(s) en derive", out)

    def test_absent_machine_flagged_exit_1(self):
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        # myia-po-2028: no file
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("absent", out)

    def test_stale_machine_en_retard_does_not_vote(self):
        stale = "2026-11-15T10:00:00+00:00"  # way beyond the 120-min threshold
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        diverging_stale = _snapshot(
            stale, env={"ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-4-1",
                        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "99999",
                        "ENABLE_TOOL_SEARCH": "true"}
        )
        self._write_state("myia-po-2028", diverging_stale)
        code, out, err = self._run()
        self.assertEqual(code, 1)  # en-retard alone drives exit 1
        self.assertIn("en-retard", out)
        # the stale divergent values must NOT create drift flags on fresh rows
        self.assertNotIn("env:ANTHROPIC_DEFAULT_OPUS_MODEL", out)

    def test_illisible_snapshot(self):
        self._three_fresh()
        self._write_state("myia-po-2028", "{not json")
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("illisible", out)

    # -- drift consensus (case 18) ------------------------------------------

    def test_divergent_machine_flagged(self):
        """Acceptance criterion: a diverging machine is flagged + exit 1."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-po-2028",
            _snapshot(FRESH_ISO, env={
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-4-1",  # diverges
                "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "99999",         # diverges
                "ENABLE_TOOL_SEARCH": "true",
                "ANTHROPIC_BASE_URL": "http://192.168.0.99:3000",   # observe-only
            }),
        )
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("env:ANTHROPIC_DEFAULT_OPUS_MODEL", out)
        self.assertIn("env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        self.assertIn("1 machine(s) en derive", out)
        # observe-only key: reported in the snapshot but never drift-judged
        self.assertNotIn("env:ANTHROPIC_BASE_URL", out)

    def test_absent_key_is_drift(self):
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-web2",
            _snapshot(FRESH_ISO, env={
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
                "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
                # ENABLE_TOOL_SEARCH absent: drift by absence
            }),
        )
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("env:ENABLE_TOOL_SEARCH", out)

    def test_deny_list_drift(self):
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-web2",
            _snapshot(FRESH_ISO, permissions={
                "mode": "auto-approve",
                "deny": ["AskUserQuestion"],  # missing NotebookEdit
            }),
        )
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("permissions:deny", out)

    # -- permissions.deny judged by ENSURE-list inclusion (#5162) -------------

    def test_deny_extra_local_entry_is_not_drift(self):
        """The measured false positive (#5162): 2 seats hold the canonical list
        plus a preserved local entry (ScheduleWakeup), 1 seat holds the canon.
        Equality blames the lone seat on every cycle; inclusion blames no one."""
        extra = {"mode": "auto-approve",
                 "deny": ["AskUserQuestion", "NotebookEdit", "ScheduleWakeup"]}
        canon = {"mode": "auto-approve", "deny": ["AskUserQuestion", "NotebookEdit"]}
        self._write_state("myia-web1", _snapshot(FRESH_ISO, permissions=extra))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, permissions=extra))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, permissions=canon))
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("0 machine(s) en derive", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        self.assertEqual(payload["summary"]["denyJudgedBy"], "canon-inclusion")
        # inclusion judged: nothing canonical is missing anywhere
        self.assertEqual(payload["summary"]["denyMissingCanon"], {})

    def test_deny_missing_canon_entry_is_drift(self):
        """The other half of the criterion: a canonical entry actually missing
        on a seat stays drift — inclusion must not turn blindness into calm."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, permissions={
            "mode": "auto-approve",
            "deny": ["AskUserQuestion"],  # missing the canonical NotebookEdit
        }))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("permissions:deny", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        blamed = {m["machine"] for m in payload["machines"] if m["driftKeys"]}
        self.assertEqual(blamed, {"myia-web2"})
        self.assertEqual(payload["summary"]["splitKeys"], [])
        # WHICH canonical entry is missing, and on which seat (#5162 review)
        self.assertEqual(payload["summary"]["denyMissingCanon"],
                         {"NotebookEdit": ["myia-web2"]})
        per_machine = {m["machine"]: m.get("denyMissingCanon")
                       for m in payload["machines"]}
        self.assertEqual(per_machine["myia-web2"], ["NotebookEdit"])
        self.assertEqual(per_machine["myia-web1"], [])

    def test_deny_canon_ahead_of_fleet_names_the_entry(self):
        """The canon moved ahead of every seat (a new canonical entry, nobody
        redeployed yet): all seats drift on it, and the verdict SAYS WHICH entry
        — otherwise it reads as N stale seats."""
        self._write_template(["AskUserQuestion", "NotebookEdit", "NewTool"])
        self._three_fresh()  # every seat holds only AskUserQuestion+NotebookEdit
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("entree canon manquante: NewTool", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 3)
        self.assertEqual(payload["summary"]["denyMissingCanon"],
                         {"NewTool": ["myia-web1", "myia-web2", "myia-po-2028"]})

    def test_deny_unreadable_template_falls_back_to_consensus(self):
        """No canonical list readable: the pre-#5162 equality rule applies and
        the JSON says which rule was used — never a silent "no drift"."""
        self._three_fresh()
        missing = os.path.join(self.root, "absent-template.json")
        code, out, err = self._run("--template", missing)
        self.assertEqual(code, 0)  # identical lists: same verdict either rule
        code, out_json, err = self._run("--template", missing, "--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["denyJudgedBy"], "consensus-equality")
        # the canonical entries were never compared: nothing measured, so the
        # field is null — never an empty dict that would read as "nothing
        # is missing"
        self.assertIsNone(payload["summary"]["denyMissingCanon"])

    def test_single_witness_no_quorum(self):
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        # web2 + po-2028 absent
        code, out, err = self._run()
        self.assertEqual(code, 1)  # absent machines still drive exit 1
        self.assertIn("PAS de verdict", out)

    def test_split_fleet_no_majority_reported_exit_1(self):
        """3 machines, 3 different effortLevel values: no majority -> the split
        is REPORTED (B1, PR #4764 review) and drives exit 1, not silence."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO, effort_level="high"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, effort_level="medium"))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, effort_level="low"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("SANS majorite", out)
        self.assertIn("effortLevel", out)  # the split key is named
        # no machine is blamed: the disagreement has no majority to contradict
        self.assertIn("0 machine(s) en derive sur les autres cles", out)
        self.assertNotIn("1 machine(s) en derive", out)

    def test_two_fresh_disagree_split_reported(self):
        """B1 reproduction (2-seat pilot): 2 fresh seats disagreeing must NOT
        be certified healthy."""
        self._write_manifest(["myia-web1", "myia-web2"])
        self._write_state("myia-web1", _snapshot(FRESH_ISO, effort_level="high"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, effort_level="medium"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("SANS majorite", out)
        self.assertIn("effortLevel", out)
        # the pre-fix bug: consensus line claimed "0 machine(s) en derive" exit 0
        self.assertNotIn("0 machine(s) en derive,", out)
        # --json: the case-19 consumer field
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 1)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["splitKeys"], ["effortLevel"])
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(len(payload["splits"]["effortLevel"]), 2)

    def test_four_fresh_two_two_split(self):
        """4 fresh seats split 2-2 on one key: reported, no machine blamed."""
        self._write_manifest(["myia-web1", "myia-web2", "myia-po-2023", "myia-po-2028"])
        half = _snapshot(FRESH_ISO, env={
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
            "ENABLE_TOOL_SEARCH": "true",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
        })
        other = _snapshot(FRESH_ISO, env={
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "99999",
            "ENABLE_TOOL_SEARCH": "true",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
        })
        self._write_state("myia-web1", half)
        self._write_state("myia-web2", half)
        self._write_state("myia-po-2023", other)
        self._write_state("myia-po-2028", other)
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("SANS majorite", out)
        self.assertIn("env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        self.assertIn("0 machine(s) en derive sur les autres cles", out)

    # -- model is observe-only (#5510) ----------------------------------------

    def test_model_observe_only_two_seats_differ_exit_0(self):
        """#5510: two fresh seats holding different ``model`` values report
        nothing — never a drift, never a split — and each seat's model stays
        published per seat in the JSON."""
        self._write_manifest(["myia-web1", "myia-web2"])
        self._write_state("myia-web1", _snapshot(FRESH_ISO, model="sonnet"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, model="opus[1m]"))
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("0 machine(s) en derive", out)
        self.assertNotIn("SANS majorite", out)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        self.assertEqual(payload["splits"], {})
        per_machine = {m["machine"]: m for m in payload["machines"]}
        for name in ("myia-web1", "myia-web2"):
            self.assertEqual(per_machine[name]["driftKeys"], [])
            self.assertEqual(per_machine[name]["chosenKeys"], [])
        # observe-only = published per seat, like ANTHROPIC_BASE_URL
        self.assertEqual(per_machine["myia-web1"]["config"]["model"], "sonnet")
        self.assertEqual(per_machine["myia-web2"]["config"]["model"], "opus[1m]")

    def test_custom_model_option_is_observe_only(self):
        """The extra /model entry is the seat's choice: two values, or none,
        report nothing, and each value stays published."""
        self._write_manifest(["myia-web1", "myia-web2", "myia-po-2028"])
        seats = {"myia-web1": "gpt-6.1-sol", "myia-web2": "gpt-6.2-sol", "myia-po-2028": None}
        for name, option in seats.items():
            env = {"ENABLE_TOOL_SEARCH": "true"}
            if option:
                env["ANTHROPIC_CUSTOM_MODEL_OPTION"] = option
            self._write_state(name, _snapshot(FRESH_ISO, env=env))
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        published = {m["machine"]: m["config"]["env"].get("ANTHROPIC_CUSTOM_MODEL_OPTION")
                     for m in payload["machines"]}
        self.assertEqual(published, seats)

    def test_declared_model_choice_is_inert(self):
        """The real manifest declares a ``model`` choice (myia-ai-01,
        #5277/#5518). #5510 makes ``model`` observe-only: that declaration
        neither exempts a drift nor renders ``choisi``."""
        self._write_manifest(
            ["myia-web1", "myia-web2"],
            choices={"myia-web2": {"model": "opus[1m]"}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO, model="sonnet"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, model="opus[1m]"))
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertNotIn("choisi:", out)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-web2"]["chosenKeys"], [])
        self.assertEqual(per_machine["myia-web2"]["driftKeys"], [])
        self.assertEqual(payload["summary"]["splitKeys"], [])

    # -- declared seat choices (#5277) ----------------------------------------

    CHOSEN = {
        "env:CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000",
        "effortLevel": "max",
    }

    def _choice_snapshots(self):
        """web1/web2 hold the consensus values; po-2028 holds a different
        window and effort level — the measured ai-01 shape of #5277."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-po-2028",
            _snapshot(
                FRESH_ISO,
                effort_level="max",
                env={
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
                    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000",
                    "ENABLE_TOOL_SEARCH": "true",
                    "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
                },
            ),
        )

    def test_declared_choice_rendered_chosen_not_drift(self):
        """Case 1/3: a value declared as the seat's choice is rendered
        ``choisi`` and does not drive attention (exit 0)."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": dict(self.CHOSEN)},
        )
        self._choice_snapshots()
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("0 machine(s) en derive", out)
        self.assertIn("choisi: effortLevel, env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"], [])
        self.assertEqual(
            per_machine["myia-po-2028"]["chosenKeys"],
            ["effortLevel", "env:CLAUDE_CODE_AUTO_COMPACT_WINDOW"],
        )
        self.assertEqual(per_machine["myia-web1"]["chosenKeys"], [])

    def test_undeclared_divergent_value_is_still_drift(self):
        """Case 2/3: the same divergent value with NO declaration stays drift
        and drives exit 1 — the two outputs are distinct."""
        self._choice_snapshots()  # manifest carries no choices
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("1 machine(s) en derive", out)
        self.assertNotIn("choisi:", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(
            sorted(per_machine["myia-po-2028"]["driftKeys"]),
            ["effortLevel", "env:CLAUDE_CODE_AUTO_COMPACT_WINDOW"],
        )
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], [])

    def test_absent_key_with_other_choices_declared_stays_drift(self):
        """Case 3/3: a declared effort-level choice does not hide a key ABSENT
        from the snapshot — absence is drift, distinct from the chosen output."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"effortLevel": "max"}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-po-2028",
            _snapshot(
                FRESH_ISO,
                effort_level="max",
                env={
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
                    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
                    # ENABLE_TOOL_SEARCH absent: drift by absence
                    "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
                },
            ),
        )
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("env:ENABLE_TOOL_SEARCH", out)
        self.assertIn("choisi: effortLevel", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"],
                         ["env:ENABLE_TOOL_SEARCH"])
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], ["effortLevel"])

    def test_stale_declared_choice_is_drift(self):
        """A declaration the seat no longer honours (actual value differs) is
        DRIFT: a stale declaration must not blind the reader."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"effortLevel": "high"}},  # seat holds max
        )
        self._choice_snapshots()
        code, out, err = self._run()
        self.assertEqual(code, 1)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertIn("effortLevel", per_machine["myia-po-2028"]["driftKeys"])
        self.assertNotIn("effortLevel", per_machine["myia-po-2028"]["chosenKeys"])

    def test_declared_choice_still_counts_in_consensus(self):
        """A declared seat still votes: web2 declares (and holds) max,
        po-2028 holds max undeclared -> max is the majority and the lone
        high seat drifts; the declaring seat is chosen, never blamed."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-web2": {"effortLevel": "max"}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO, effort_level="high"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, effort_level="max"))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, effort_level="max"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("1 machine(s) en derive", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-web1"]["driftKeys"], ["effortLevel"])
        self.assertEqual(per_machine["myia-web2"]["driftKeys"], [])
        self.assertEqual(per_machine["myia-web2"]["chosenKeys"], ["effortLevel"])
        self.assertEqual(payload["summary"]["splitKeys"], [])

    def test_non_object_choices_ignored(self):
        """A malformed ``choices`` (not an object) is ignored — the reader
        judges as before, it neither crashes nor invents a choice."""
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": {"myia-web1": {}, "myia-web2": {},
                                    "myia-po-2028": {"choices": ["effortLevel"]}}},
                      handle)
        self._choice_snapshots()
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertNotIn("choisi:", out)

    def test_deny_declaration_never_exempts_when_canon_readable(self):
        """A seat that DECLARES its reduced deny list still drifts (#5277
        review): the deny list carries the harness invariants, no declaration
        waives the ENSURE-list rule."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"permissions:deny": ["AskUserQuestion"]}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, permissions={
            "mode": "auto-approve",
            "deny": ["AskUserQuestion"],  # declared, still missing NotebookEdit
        }))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertNotIn("choisi:", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"],
                         ["permissions:deny"])
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], [])
        self.assertEqual(payload["summary"]["denyMissingCanon"],
                         {"NotebookEdit": ["myia-po-2028"]})

    def test_deny_declaration_never_exempts_when_canon_unreadable(self):
        """The review's exact case: template unreadable, consensus equality
        fallback — the declaration must NOT read a reduced deny as choisi."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"permissions:deny": ["AskUserQuestion"]}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, permissions={
            "mode": "auto-approve",
            "deny": ["AskUserQuestion"],
        }))
        missing = os.path.join(self.root, "absent-template.json")
        code, out, err = self._run("--template", missing)
        self.assertEqual(code, 1)
        self.assertNotIn("choisi:", out)
        code, out_json, err = self._run("--template", missing, "--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["denyJudgedBy"], "consensus-equality")
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"],
                         ["permissions:deny"])
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], [])

    def test_bom_manifest_keeps_declared_choices(self):
        """A manifest re-written by PowerShell 5.1 carries a UTF-8 BOM. It is
        read as utf-8-sig, like the roster: the declared window and effort
        level stay choisi / exit 0 instead of every declaration dropping in
        silence."""
        self._write_manifest_bytes(b"\xef\xbb\xbf" + json.dumps({
            "machines": {
                "myia-web1": {}, "myia-web2": {},
                "myia-po-2028": {"choices": self.CHOSEN},
            }
        }).encode("utf-8"))
        # the choices loader alone (load_roster already tolerates a BOM)
        self.assertEqual(config_view_fleet.load_machine_choices(self.manifest),
                         {"myia-po-2028": dict(self.CHOSEN)})
        self._choice_snapshots()
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("choisi: effortLevel, env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"], [])
        self.assertEqual(
            per_machine["myia-po-2028"]["chosenKeys"],
            ["effortLevel", "env:CLAUDE_CODE_AUTO_COMPACT_WINDOW"],
        )

    def test_unreadable_manifest_no_choices_reading_unchanged(self):
        """Non-blocking review remark, covered: a manifest that cannot be
        parsed yields no choice, the reader judges exactly as before."""
        self._write_manifest_bytes(b"{not json")
        self._choice_snapshots()
        code, out, err = self._run("--machines", "myia-web1,myia-web2,myia-po-2028")
        self.assertEqual(code, 1)
        self.assertIn("1 machine(s) en derive", out)
        self.assertNotIn("choisi:", out)

    # -- instrument (exit 2) --------------------------------------------------

    def test_missing_state_dir_exit_2(self):
        os.rmdir(self.state_dir)
        code, out, err = self._run()
        self.assertEqual(code, 2)

    def test_json_output(self):
        self._three_fresh()
        code, out, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["view"], "config-view-fleet")
        self.assertEqual(payload["summary"]["frais"], 3)
        self.assertEqual(payload["summary"]["driftQuorum"], True)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        self.assertEqual(payload["splits"], {})
        self.assertEqual(payload["machines"][0]["driftKeys"], [])


class HooksCoverageTest(unittest.TestCase):
    """#6033 : the wired hooks are covered like ``permissions.deny``.

    The reader judges them by INCLUSION of the template's hook list (the
    deployment ADDS the canonical hooks and never removes a local one), never
    by consensus: two seats may legitimately hold different hook sets. A seat
    whose snapshot carries no hook section (a producer older than #6033) is
    reported NOT MEASURED — nothing is claimed missing, and it is no free pass.
    """

    CANON = [
        {"event": "PreToolUse", "matcher": "Bash",
         "scripts": ["guard-bash-composite.js"]},
        {"event": "SessionStart", "matcher": "",
         "scripts": ["user-words-journal.js"]},
    ]
    TEMPLATE_HOOKS = {
        "PreToolUse": [
            {"matcher": "Bash",
             "hooks": [{"type": "command",
                        "command": 'node "C:/repo/scripts/hooks/guard-bash-composite.js"'}]},
        ],
        "SessionStart": [
            {"hooks": [{"type": "command",
                        "command": 'node "C:/repo/scripts/hooks/user-words-journal.js"'}]},
        ],
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.state_dir = os.path.join(self.root, "config-view")
        os.makedirs(self.state_dir)
        self.manifest = os.path.join(self.root, "fleet-manifest.json")
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": {"myia-web1": {}, "myia-web2": {},
                                    "myia-po-2028": {}}}, handle)
        self.template = os.path.join(self.root, "settings.template.json")
        self._write_template_with_hooks(self.TEMPLATE_HOOKS)

    def tearDown(self):
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _write_template_with_hooks(self, hooks=None):
        """The canonical ENSURE-list, with the canonical hook list (#6033)."""
        payload = {"permissions": {"mode": "auto-approve",
                                   "deny": ["AskUserQuestion", "NotebookEdit"]}}
        if hooks is not None:
            payload["hooks"] = hooks
        with open(self.template, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

    def _write_state(self, machine, payload):
        with open(os.path.join(self.state_dir, f"{machine}.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(payload, handle)

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = config_view_fleet.main([
                "--shared-path", self.root,
                "--manifest", self.manifest,
                "--template", self.template,
                "--now", NOW_ISO,
                *extra,
            ])
        return code, out.getvalue(), err.getvalue()

    def _three_seats(self, web1=None, web2=None, po2028=None):
        self._write_state("myia-web1", _snapshot(FRESH_ISO, hooks=web1))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, hooks=web2))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, hooks=po2028))

    # -- the canon ---------------------------------------------------------

    def test_canon_is_read_through_the_producer_reader(self):
        """The template's hooks go through the SAME reader as the producer
        (config-view.py `_collect_hooks`): names only, never the raw command."""
        canon = config_view_fleet.load_hooks_canon(self.template)
        self.assertEqual(canon, frozenset({
            "PreToolUse|guard-bash-composite.js",
            "SessionStart|user-words-journal.js",
        }))

    def test_unreadable_template_leaves_the_hooks_unjudged(self):
        missing = os.path.join(self.root, "absent-template.json")
        self.assertIsNone(config_view_fleet.load_hooks_canon(missing))
        self._three_seats(web1=self.CANON, web2=self.CANON, po2028=self.CANON)
        code, out, err = self._run("--template", missing, "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["hooksJudgedBy"], "template-unreadable")
        # nothing measured -> null, never an empty dict that would read as
        # "every seat is covered"
        self.assertIsNone(payload["summary"]["hooksMissingCanon"])
        self.assertIsNone(payload["summary"]["hooksNotMeasured"])
        per_machine = {m["machine"]: m for m in payload["machines"]}
        for name in ("myia-web1", "myia-web2", "myia-po-2028"):
            self.assertNotIn("hooks", per_machine[name]["driftKeys"])

    def test_template_without_hooks_is_not_a_canon(self):
        self._write_template_with_hooks(hooks=None)
        self.assertIsNone(config_view_fleet.load_hooks_canon(self.template))

    # -- drift -------------------------------------------------------------

    def test_missing_canonical_hook_is_drift(self):
        """A guard merged but not deployed on a seat is named, hook by hook."""
        partial = [self.CANON[0]]  # the SessionStart hook is missing
        self._three_seats(web1=self.CANON, web2=partial, po2028=self.CANON)
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("hook canon manquant", out)
        self.assertIn("SessionStart user-words-journal.js", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["hooksJudgedBy"], "canon-inclusion")
        blamed = {m["machine"] for m in payload["machines"] if m["driftKeys"]}
        self.assertEqual(blamed, {"myia-web2"})
        self.assertEqual(payload["summary"]["hooksMissingCanon"],
                         {"SessionStart|user-words-journal.js": ["myia-web2"]})
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-web2"]["hooksMissingCanon"],
                         ["SessionStart|user-words-journal.js"])
        self.assertEqual(per_machine["myia-web1"]["hooksMissingCanon"], [])

    def test_extra_local_hook_is_not_drift(self):
        """Inclusion, not equality: a seat holding the canon plus its own hook
        is clean — the deployment never removes a local hook."""
        extra = self.CANON + [{"event": "Stop", "matcher": "",
                               "scripts": ["seat-local.js"]}]
        self._three_seats(web1=extra, web2=self.CANON, po2028=self.CANON)
        code, out, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("0 machine(s) en derive", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["hooksMissingCanon"], {})

    def test_hooks_are_never_consensus_judged(self):
        """Two seats holding different hook sets, both complete: no split, no
        drift — the hook list has no fleet-wide value to compare."""
        other = self.CANON + [{"event": "Stop", "matcher": "",
                               "scripts": ["seat-local.js"]}]
        self._three_seats(web1=self.CANON, web2=other, po2028=self.CANON)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        self.assertEqual(payload["summary"]["driftingMachines"], 0)

    def test_snapshot_without_hooks_is_not_measured(self):
        """A producer older than #6033 published no hook section: the hooks
        were never read — nothing is claimed missing, and the seat still
        drifts, under its OWN key so a missing hook is never confused with an
        unread one."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO, hooks=self.CANON))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, hooks=self.CANON))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO))  # no hooks
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("NON MESURE", out)
        self.assertIn("myia-po-2028", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["hooksNotMeasured"], ["myia-po-2028"])
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"],
                         ["hooks-non-mesure"])
        self.assertNotIn("hooksMissingCanon", per_machine["myia-po-2028"])
        # nothing is claimed missing on that seat
        self.assertEqual(payload["summary"]["hooksMissingCanon"], {})

    def test_malformed_hook_section_is_read_as_empty(self):
        """A hook section that is not a list: the seat holds no known hook, so
        every canonical hook is missing on it — never a silent pass."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO, hooks=self.CANON))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, hooks="nope"))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, hooks=self.CANON))
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 1)
        payload = json.loads(out_json)
        blamed = {m["machine"] for m in payload["machines"] if m["driftKeys"]}
        self.assertEqual(blamed, {"myia-web2"})
        self.assertEqual(sorted(payload["summary"]["hooksMissingCanon"]),
                         ["PreToolUse|guard-bash-composite.js",
                          "SessionStart|user-words-journal.js"])

    def test_hook_entries_ignore_a_broken_entry(self):
        """A malformed entry (no scripts) is skipped, not fatal."""
        entries = config_view_fleet._hook_entries({"hooks": [
            {"event": "PreToolUse", "matcher": "Bash", "scripts": ["a.js"]},
            {"event": "Stop"},
            {"event": "Stop", "matcher": "", "scripts": "nope"},
            "not a dict",
        ]})
        self.assertEqual(entries, frozenset({"PreToolUse|a.js"}))

    def test_the_matcher_is_not_judged(self):
        """The deployer decides coverage per event and per command and ignores
        the matcher (Ensure-FleetHooks): a seat already running the command
        under another matcher is NOT given a second copy. Judging the matcher
        here would demand a drift the deployment can never repair."""
        under_another_matcher = [
            {"event": "PreToolUse", "matcher": "Read",
             "scripts": ["guard-bash-composite.js"]},
            {"event": "SessionStart", "matcher": "",
             "scripts": ["user-words-journal.js"]},
        ]
        self._three_seats(web1=under_another_matcher, web2=self.CANON,
                          po2028=self.CANON)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["hooksMissingCanon"], {})

    def test_a_script_on_another_event_is_not_covered(self):
        """The deployer's coverage is EVENT-scoped: the same command wired on
        Stop does not cover SessionStart (user-words-journal runs one script on
        three events)."""
        wrong_event = [
            {"event": "PreToolUse", "matcher": "Bash",
             "scripts": ["guard-bash-composite.js"]},
            {"event": "Stop", "matcher": "",
             "scripts": ["user-words-journal.js"]},
        ]
        self._three_seats(web1=wrong_event, web2=self.CANON, po2028=self.CANON)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 1)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["hooksMissingCanon"],
                         {"SessionStart|user-words-journal.js": ["myia-web1"]})

    def test_basename_case_is_not_a_drift(self):
        """The deployer folds case: a seat wiring the script in upper case is
        covered, never a drift the deployment would not repair."""
        upper = [{"event": "PreToolUse", "matcher": "Bash",
                  "scripts": ["GUARD-BASH-COMPOSITE.JS"]},
                 {"event": "SessionStart", "matcher": "",
                  "scripts": ["User-Words-Journal.js"]}]
        self._three_seats(web1=upper, web2=self.CANON, po2028=self.CANON)
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)

    def test_a_template_with_a_bom_still_gives_the_canon(self):
        """PowerShell 5.1 writes UTF-8 with a BOM: the canon must still be
        read (utf-8-sig), never reported as unreadable."""
        with open(self.template, "wb") as handle:
            handle.write(b"\xef\xbb\xbf" + json.dumps(
                {"hooks": self.TEMPLATE_HOOKS}).encode("utf-8"))
        self.assertEqual(config_view_fleet.load_hooks_canon(self.template),
                         frozenset({
                             "PreToolUse|guard-bash-composite.js",
                             "SessionStart|user-words-journal.js",
                         }))

    def test_no_quorum_does_not_claim_inclusion(self):
        """One fresh witness: nothing is judged, and the label says so — the
        null hooksMissingCanon beside it must not read as inclusion."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO, hooks=self.CANON))
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 1)  # the two absent seats drive exit 1
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftQuorum"], False)
        self.assertEqual(payload["summary"]["hooksJudgedBy"], "no-quorum")
        self.assertIsNone(payload["summary"]["hooksMissingCanon"])
        self.assertIsNone(payload["summary"]["hooksNotMeasured"])


if __name__ == "__main__":
    unittest.main()
