#!/usr/bin/env python3
"""Tests for scripts/diagnostic/audit-stale-mcp-disables.py (#4937, #4195, #5445).

unittest style on purpose: the CI static job runs
`python3 -m unittest discover -s scripts/testing/python`, which collects nothing
from plain pytest functions; pytest also runs these classes. Fixtures live in a
temp dir, never the real ~/.claude.json.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "..", "diagnostic", "audit-stale-mcp-disables.py")


def _run(*args):
    return subprocess.run([sys.executable, _SCRIPT, *args],
                          capture_output=True, text=True, encoding="utf-8")


class AuditStaleMcpDisables(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="audit-stale-mcp-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.live = self.tmp / "live-ws"
        self.live.mkdir()
        self.ghost = str(self.tmp / "moved-away" / "ws")

    def _config(self, data):
        path = self.tmp / "claude.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data),
                        encoding="utf-8")
        return str(path)

    def test_ghost_path_is_stale_exit_2(self):
        cfg = self._config({"projects": {self.ghost: {"disabledMcpServers": ["google-workspace"]}}})
        r = _run("--config", cfg)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("[STALE-GHOST]", r.stdout)

    def test_existing_path_is_active_exit_0(self):
        # #5445: on Windows the list must also sit under the other casing of
        # the drive letter — one casing alone is a finding (see the casing tests).
        live = str(self.live)
        projects = {live: {"disabledMcpServers": ["sk-agent"]}}
        if os.name == "nt":
            projects[live[0].swapcase() + live[1:]] = {"disabledMcpServers": ["sk-agent"]}
        r = _run("--config", self._config({"projects": projects}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[ACTIVE]", r.stdout)
        self.assertNotIn("[STALE-GHOST]", r.stdout)

    # ── #5445: the drive-letter casing of the workspace key ──────────────────
    # Fixed drive-letter paths: they exist on no seat, so they are stale ghosts
    # everywhere and the verdict does not depend on the temp dir.

    def _casing_json(self, projects):
        r = _run("--config", self._config({"projects": projects}), "--json")
        return json.loads(r.stdout.split("[FINDINGS]")[0])

    def _casing_one(self, key):
        return self._config({"projects": {key: {"disabledMcpServers": ["sk-agent"]}}})

    def test_case_mismatch_lower_casing_only_names_the_upper_twin(self):
        out = self._casing_json({"c:/dev/ws-case": {"disabledMcpServers": ["playwright", "searxng", "sk-agent"]}})
        self.assertEqual([(m["key"], m["twin"], m["disabledMcpServers"]) for m in out["case_mismatch"]],
                         [("c:/dev/ws-case", "C:/dev/ws-case", ["playwright", "searxng", "sk-agent"])])

    def test_case_mismatch_upper_casing_only_names_the_lower_twin(self):
        out = self._casing_json({"C:/dev/ws-case": {"disabledMcpServers": ["playwright"]}})
        self.assertEqual([(m["key"], m["twin"]) for m in out["case_mismatch"]],
                         [("C:/dev/ws-case", "c:/dev/ws-case")])

    def test_case_mismatch_line_names_both_spellings(self):
        r = _run("--config", self._casing_one("c:/dev/ws-case"))
        self.assertIn("[CASE-MISMATCH] liste sous c:/dev/ws-case mais pas sous C:/dev/ws-case", r.stdout)
        self.assertNotIn("[CLEAN]", r.stdout)

    def test_both_casings_carrying_the_list_is_no_mismatch(self):
        out = self._casing_json({
            "c:/dev/ws-case": {"disabledMcpServers": ["sk-agent"]},
            "C:/dev/ws-case": {"disabledMcpServers": ["sk-agent"]}})
        self.assertEqual(out["case_mismatch"], [])

    def test_twin_present_with_an_empty_list_still_mismatches(self):
        out = self._casing_json({
            "c:/dev/ws-case": {"disabledMcpServers": ["sk-agent"]},
            "C:/dev/ws-case": {"disabledMcpServers": []}})
        self.assertEqual([m["key"] for m in out["case_mismatch"]], ["c:/dev/ws-case"])

    def test_stale_ghost_takes_precedence_over_case_mismatch(self):
        r = _run("--config", self._casing_one("C:/dev/gone-ws"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("[STALE-GHOST]", r.stdout)
        self.assertIn("[CASE-MISMATCH]", r.stdout)

    @unittest.skipUnless(os.name == "nt", "a drive letter on an EXISTING directory exists only on Windows")
    def test_live_workspace_under_one_casing_exit_3_both_casings_exit_0(self):
        live = str(self.live)
        twin = live[0].swapcase() + live[1:]
        for spelled in (live, twin):
            with self.subTest(key=spelled):
                r = _run("--config", self._casing_one(spelled))
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("[ACTIVE]", r.stdout)
                self.assertIn("[CASE-MISMATCH]", r.stdout)
        r = _run("--config", self._config({"projects": {
            live: {"disabledMcpServers": ["sk-agent"]},
            twin: {"disabledMcpServers": ["sk-agent"]}}}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.count("[ACTIVE]"), 2)
        self.assertNotIn("[CASE-MISMATCH]", r.stdout)

    def test_no_projects_or_no_disable_exit_0(self):
        for data in ({}, {"projects": {str(self.live): {"other": 1}}},
                     {"projects": {self.ghost: {"disabledMcpServers": []}}}):
            with self.subTest(data=data):
                r = _run("--config", self._config(data))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_unreadable_json_exit_1(self):
        r = _run("--config", self._config("{not json"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_missing_file_exit_1(self):
        r = _run("--config", str(self.tmp / "absent.json"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_json_output_names_ghost_keys(self):
        cfg = self._config({"projects": {
            self.ghost: {"disabledMcpServers": ["google-workspace"]},
            str(self.live): {"disabledMcpServers": ["sk-agent"]}}})
        r = _run("--config", cfg, "--json")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        out = json.loads(r.stdout.split("[FINDINGS]")[0])
        self.assertEqual([s["key"] for s in out["stale"]], [self.ghost])
        self.assertEqual([a["key"] for a in out["active"]], [str(self.live)])

    def test_selftest_exit_0(self):
        r = _run("--selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
