#!/usr/bin/env python3
"""CI wrapper for check-deny-fallback.py (#4340).

The probe carries its own fixture selftest (`--selftest`, argparse style —
not discoverable); this wrapper pins it to the unittest discovery the static
CI job runs (`python3 -m unittest discover -s scripts/testing/python`), plus
a CLI surface smoke. No bare CLI run here on purpose: without overrides the
probe reads the REAL ~/.claude/settings.json of whoever runs it — a live
finding on a deny seat (po-2024 today) would make CI red for an environment
reason, not a code reason. The selftest itself performs a REAL stdio
handshake against an in-process fake MCP server: it covers ok / flag-inert /
missing-config / spec-form-deny / disabled-seat (exact key and another spelling
of the path) / foreign project entry ignored (#4481) / local scope under another
spelling / inert / deaf / other-deny; and, for #5365, the recorded-decision
path: no decision keeps the original conduct, a decision recorded for the seat
closes the ask (finding and exit unchanged), a decision of another seat or
workspace is ignored, an unreadable decisions file applies no decision.
For #5920 the wrapper also covers the two guards the probe gained: a bare
workspace NAME is refused before any measure (the expected shape named), and
an unmeasured need never reads as a CLEAN seat.
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "..", "diagnostic", "check-deny-fallback.py")
_DECISIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "..", "diagnostic", "deny-fallback-decisions.json")


def _load_probe():
    """The probe is a hyphenated script name: importable by path only."""
    spec = importlib.util.spec_from_file_location("check_deny_fallback", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CheckDenyFallbackSelftest(unittest.TestCase):

    def test_selftest_passes(self):
        proc = subprocess.run([sys.executable, _SCRIPT, "--selftest"],
                              capture_output=True, text=True, timeout=180)
        self.assertEqual(proc.returncode, 0,
                         f"selftest failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("[SELFTEST] PASS", proc.stdout)

    def test_cli_help_smoke(self):
        # The pre-flight invokes `python check-deny-fallback.py --workspace ...`:
        # argparse must exist and document the flags the wiring relies on.
        proc = subprocess.run([sys.executable, _SCRIPT, "--help"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        for flag in ("--workspace", "--timeout", "--json", "--selftest"):
            self.assertIn(flag, proc.stdout)


class CheckDenyFallbackWorkspaceArgument(unittest.TestCase):

    def test_cli_refuses_a_workspace_name_before_any_measure(self):
        # #5920: --workspace takes a PATH. A bare name is resolved from the
        # cwd, and on web1 it came back UNMEASURED behind a CLEAN summary
        # line, so a reader took the seat for clean. The refusal comes before
        # any measure: this run reads no settings of the machine it runs on.
        proc = subprocess.run([sys.executable, _SCRIPT,
                               "--workspace", "no-such-workspace-5920"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("attendu : un chemin", proc.stdout)
        self.assertNotIn("[CLEAN]", proc.stdout)
        self.assertNotIn("[UNMEASURED]", proc.stdout)

    def test_a_path_is_accepted_and_a_bare_name_is_not(self):
        probe = _load_probe()
        self.assertIsNone(probe.workspace_arg_error("sub/dir"))
        self.assertIsNone(probe.workspace_arg_error("C:\\dev\\ws"))
        with tempfile.TemporaryDirectory() as existing:
            self.assertIsNone(probe.workspace_arg_error(existing))
        refused = probe.workspace_arg_error("no-such-workspace-5920")
        self.assertIsNotNone(refused)
        self.assertIn("attendu : un chemin", refused)

    def test_an_unmeasured_need_never_reads_clean(self):
        probe = _load_probe()
        records = [{"tool": "NotebookEdit", "mcp_server": "jupyter-papermill",
                    "rule": "harnais-tightening.md", "workspace": "x",
                    "status": "unmeasured", "detail": "parcours en echec"}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            probe.report(records, False)
        printed = out.getvalue()
        self.assertNotIn("[CLEAN]", printed)
        self.assertNotIn("[FINDINGS]", printed)
        self.assertIn("[INCOMPLETE] 1 besoin(s) non mesure(s)", printed)


class CheckDenyFallbackDecisions(unittest.TestCase):

    def test_shipped_decisions_load_and_close_only_mapped_tools(self):
        # #5365: the shipped decisions are what stops the probe from asking a
        # seat again for an arbitration the user already gave. They are read at
        # every pre-flight: an entry that does not load, or that names a tool
        # outside DENY_FALLBACK_MAP, would ask that seat forever while looking
        # recorded.
        probe = _load_probe()
        entries = probe.load_json(_DECISIONS)["decisions"]
        self.assertTrue(entries, "the shipped decisions file carries no entry")
        for entry in entries:
            self.assertEqual(entry["answer"], "no", entry)
            self.assertIn(entry["tool"], probe.DENY_FALLBACK_MAP, entry)
            found, warning = probe.load_decisions(None, entry["machine"], entry["workspace"])
            self.assertIsNone(warning)
            self.assertEqual(found, {entry["tool"]: entry})
        found, warning = probe.load_decisions(None, "no-such-seat", "no-such-workspace")
        self.assertEqual((found, warning), ({}, None))


if __name__ == "__main__":
    unittest.main()
