#!/usr/bin/env python3
"""#5993 -- ensure_ascii=False JSON on stdout must survive a cp1252 console.

Every entry point in scripts/diagnostic and scripts/scheduling that prints
JSON to stdout forces stdout/stderr to UTF-8 at CLI entry only (under
``if __name__ == "__main__"``), so importing the module leaves the caller's
streams untouched. Without the guard, a character outside cp1252 (U+21D2)
raises UnicodeEncodeError and the process exits 1 instead of its verdict.

Stdlib ``unittest`` only; subprocesses run with PYTHONIOENCODING=cp1252 so
the regression is exercised even on a UTF-8-configured seat.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARROW = "\u21d2"

GUARDED = [
    # The original collector was already protected on main; keep it covered.
    "diagnostic/collect_open_user_questions.py",
    "diagnostic/channel-trace.py",
    "diagnostic/check-mcp-seats.py",
    "diagnostic/check-node-tree-integrity.py",
    "diagnostic/check-gh-seat-identity.py",
    "diagnostic/config-view.py",
    "diagnostic/config-view-fleet.py",
    "diagnostic/count-gh-auth-switches.py",
    "diagnostic/detect-approval-stalls.py",
    "diagnostic/detect-missing-chunk-heads.py",
    "diagnostic/lost-work.py",
    "diagnostic/measure-mode-prompt-prefix.py",
    "diagnostic/open-obligations.py",
    "diagnostic/probe-codebase-search.py",
    "diagnostic/probe-hermes-liveness.py",
    "diagnostic/probe-qdrant-ingress.py",
    "diagnostic/scan-approval-waits.py",
    "diagnostic/scan-duplicate-tool-use.py",
    "diagnostic/session-ends.py",
    "diagnostic/session-view-fleet.py",
    "diagnostic/audit-stale-mcp-disables.py",
    "diagnostic/check-deny-fallback.py",
    "scheduling/refresh-vibe-queue.py",
    "scheduling/vibe_landing.py",
    "scheduling/vibe_twin_audit.py",
]


def cp1252_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"
    env.pop("PYTHONUTF8", None)
    return env


def run_bytes(*args):
    return subprocess.run(
        [sys.executable, *map(str, args)],
        capture_output=True, env=cp1252_env(), check=False,
    )


class TestJsonStdoutUtf8(unittest.TestCase):
    def test_measure_mode_prompt_prefix_json_under_cp1252(self):
        with tempfile.TemporaryDirectory() as tmp:
            modes_file = Path(tmp) / f"dir-{ARROW}" / "modes.json"
            modes_file.parent.mkdir()
            modes_file.write_text(
                json.dumps({"customModes": [{
                    "slug": f"mode-{ARROW}", "name": "x",
                    "roleDefinition": "r", "customInstructions": "c",
                }]}, ensure_ascii=False),
                encoding="utf-8",
            )
            proc = run_bytes(ROOT / "diagnostic" / "measure-mode-prompt-prefix.py",
                             modes_file, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        text = proc.stdout.decode("utf-8")  # strict: cp1252 bytes would fail here
        self.assertIn(ARROW, text)
        self.assertEqual(json.loads(text)[0]["modes"], [f"mode-{ARROW}"])

    def test_count_gh_auth_switches_json_under_cp1252(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / f"proj-{ARROW}"
            target.mkdir()
            proc = run_bytes(ROOT / "diagnostic" / "count-gh-auth-switches.py",
                             "--file", target, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        text = proc.stdout.decode("utf-8")
        self.assertIn(ARROW, text)
        self.assertEqual(json.loads(text)["target"], str(target))

    def test_redirected_file_preserves_json_and_success_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / f"proj-{ARROW}"
            target.mkdir()
            output = Path(tmp) / "out.json"
            with output.open("wb") as handle:
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "diagnostic" / "count-gh-auth-switches.py"),
                     "--file", str(target), "--json"],
                    stdout=handle, stderr=subprocess.PIPE, env=cp1252_env(), check=False,
                )
            data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(data["target"], str(target))

    @unittest.skipUnless(os.name == "nt", "Windows locale regression")
    def test_windows_default_redirected_encoding(self):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "0"
        env.pop("PYTHONIOENCODING", None)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.json"
            encoding = subprocess.run(
                [sys.executable, "-c", "import sys; print(sys.stdout.encoding)"],
                stdout=subprocess.PIPE, env=env, check=True,
            ).stdout.decode("ascii").strip().lower()
            if encoding not in ("cp1252", "windows-1252"):
                self.skipTest(f"redirected stdout uses {encoding}, not cp1252")
            target = Path(tmp) / f"proj-{ARROW}"
            target.mkdir()
            with output.open("wb") as handle:
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "diagnostic" / "count-gh-auth-switches.py"),
                     "--file", str(target), "--json"],
                    stdout=handle, stderr=subprocess.PIPE, env=env, check=False,
                )
            data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(data["target"], str(target))

    def test_import_does_not_reconfigure_stdout(self):
        script = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location("
            f"'m', r'{ROOT / 'diagnostic' / 'measure-mode-prompt-prefix.py'}')\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "print(sys.stdout.encoding)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, env=cp1252_env(), check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(proc.stdout.decode("ascii").strip().lower(), "cp1252")

    def test_all_audited_entry_points_guard_inside_main_only(self):
        guard = ('stream.reconfigure(encoding="utf-8", errors="replace")')
        for rel in GUARDED:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('if __name__', text, rel)
            head, _, tail = text.partition('if __name__')
            self.assertNotIn("reconfigure", head, f"{rel}: import-time reconfigure")
            self.assertIn(guard, tail, f"{rel}: missing UTF-8 guard under __main__")


if __name__ == "__main__":
    unittest.main()
