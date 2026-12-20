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
              model="sonnet", output_style="Proactive", flags=None):
    """Build a snapshot payload shaped like config-view.py --write."""
    return {
        "machine": machine,
        "generatedAt": generated_at,
        "schemaVersion": "1.0.0",
        "config": {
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
            "flags": flags if flags is not None else {"disableBundledSkills": True},
        },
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
        """3 machines, 3 different model values: no majority -> the split is
        REPORTED (B1, PR #4764 review) and drives exit 1, not silence."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO, model="sonnet"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, model="opus"))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, model="haiku"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("SANS majorite", out)
        self.assertIn("model", out)  # the split key is named
        # no machine is blamed: the disagreement has no majority to contradict
        self.assertIn("0 machine(s) en derive sur les autres cles", out)
        self.assertNotIn("1 machine(s) en derive", out)

    def test_two_fresh_disagree_split_reported(self):
        """B1 reproduction (2-seat pilot): 2 fresh seats disagreeing must NOT
        be certified healthy."""
        self._write_manifest(["myia-web1", "myia-web2"])
        self._write_state("myia-web1", _snapshot(FRESH_ISO, model="sonnet"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, model="opus"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("SANS majorite", out)
        self.assertIn("model", out)
        # the pre-fix bug: consensus line claimed "0 machine(s) en derive" exit 0
        self.assertNotIn("0 machine(s) en derive,", out)
        # --json: the case-19 consumer field
        code, out_json, err = self._run("--json")
        self.assertEqual(code, 1)
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["splitKeys"], ["model"])
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(len(payload["splits"]["model"]), 2)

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

    # -- declared seat choices (#5277) ----------------------------------------

    CHOSEN = {
        "env:CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000",
        "model": "opus[1m]",
    }

    def _choice_snapshots(self):
        """web1/web2 hold the consensus values; po-2028 holds a different
        window and model — the measured ai-01 shape of #5277."""
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-po-2028",
            _snapshot(
                FRESH_ISO,
                model="opus[1m]",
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
        self.assertIn("choisi: env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        self.assertEqual(payload["summary"]["driftingMachines"], 0)
        self.assertEqual(payload["summary"]["splitKeys"], [])
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"], [])
        self.assertEqual(
            per_machine["myia-po-2028"]["chosenKeys"],
            ["env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", "model"],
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
            ["env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", "model"],
        )
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], [])

    def test_absent_key_with_other_choices_declared_stays_drift(self):
        """Case 3/3: a declared model choice does not hide a key ABSENT from
        the snapshot — absence is drift, distinct from the chosen output."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"model": "opus[1m]"}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO))
        self._write_state("myia-web2", _snapshot(FRESH_ISO))
        self._write_state(
            "myia-po-2028",
            _snapshot(
                FRESH_ISO,
                model="opus[1m]",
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
        self.assertIn("choisi: model", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"],
                         ["env:ENABLE_TOOL_SEARCH"])
        self.assertEqual(per_machine["myia-po-2028"]["chosenKeys"], ["model"])

    def test_stale_declared_choice_is_drift(self):
        """A declaration the seat no longer honours (actual value differs) is
        DRIFT: a stale declaration must not blind the reader."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-po-2028": {"model": "sonnet"}},  # seat holds opus[1m]
        )
        self._choice_snapshots()
        code, out, err = self._run()
        self.assertEqual(code, 1)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertIn("model", per_machine["myia-po-2028"]["driftKeys"])
        self.assertNotIn("model", per_machine["myia-po-2028"]["chosenKeys"])

    def test_declared_choice_still_counts_in_consensus(self):
        """A declared seat still votes: web2 declares (and holds) opus[1m],
        po-2028 holds opus[1m] undeclared -> opus is the majority and the lone
        sonnet seat drifts; the declaring seat is chosen, never blamed."""
        self._write_manifest(
            ["myia-web1", "myia-web2", "myia-po-2028"],
            choices={"myia-web2": {"model": "opus[1m]"}},
        )
        self._write_state("myia-web1", _snapshot(FRESH_ISO, model="sonnet"))
        self._write_state("myia-web2", _snapshot(FRESH_ISO, model="opus[1m]"))
        self._write_state("myia-po-2028", _snapshot(FRESH_ISO, model="opus[1m]"))
        code, out, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("1 machine(s) en derive", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-web1"]["driftKeys"], ["model"])
        self.assertEqual(per_machine["myia-web2"]["driftKeys"], [])
        self.assertEqual(per_machine["myia-web2"]["chosenKeys"], ["model"])
        self.assertEqual(payload["summary"]["splitKeys"], [])

    def test_non_object_choices_ignored(self):
        """A malformed ``choices`` (not an object) is ignored — the reader
        judges as before, it neither crashes nor invents a choice."""
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": {"myia-web1": {}, "myia-web2": {},
                                    "myia-po-2028": {"choices": ["model"]}}},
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
        read as utf-8-sig, like the roster: the declared window and model stay
        choisi / exit 0 instead of every declaration dropping in silence."""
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
        self.assertIn("choisi: env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", out)
        code, out_json, err = self._run("--json")
        payload = json.loads(out_json)
        per_machine = {m["machine"]: m for m in payload["machines"]}
        self.assertEqual(per_machine["myia-po-2028"]["driftKeys"], [])
        self.assertEqual(
            per_machine["myia-po-2028"]["chosenKeys"],
            ["env:CLAUDE_CODE_AUTO_COMPACT_WINDOW", "model"],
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


if __name__ == "__main__":
    unittest.main()
