#!/usr/bin/env python3
"""
test_ci_scope_build_and_test.py - the `changes` job of ci.yml (#5695).

`build-and-test` runs on a pull request only when the PR can change its result.
The tests run the REAL shell block of the workflow, with a fake `gh` first on the
PATH that prints the list of changed files (or fails), and read the output the
block writes.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8").replace("\r\n", "\n")


def job(name, following):
    start = CI.index(f"\n  {name}:\n") + 1
    return CI[start:CI.index(f"\n  {following}:\n", start)]


CHANGES = job("changes", "build-and-test")
BLOCK = textwrap.dedent(CHANGES.split("        run: |\n", 1)[1])


def find_bash():
    if sys.platform != "win32":
        return shutil.which("bash")
    # On Windows `bash` may be the WSL launcher: take the one of Git.
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else []:
        candidate = parent / "bin" / "bash.exe"
        if candidate.exists():
            return str(candidate)
    return None


BASH = find_bash()


class ScopeTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(BASH, "bash is required: this block runs in bash in CI")
        self.dir = Path(tempfile.mkdtemp(prefix="ci-scope-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def scope(self, files=(), event="pull_request", gh_exit=0):
        (self.dir / "files.txt").write_text("".join(f + "\n" for f in files), encoding="utf-8", newline="\n")
        gh = self.dir / "gh"
        gh.write_text(f'#!/usr/bin/env bash\necho "$@" >> args.txt\ncat files.txt\nexit {gh_exit}\n',
                      encoding="utf-8", newline="\n")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        # The fake goes first through the shell itself: a PATH built here would mix
        # Windows and POSIX separators under Git Bash.
        script = self.dir / "step.sh"
        script.write_text('PATH="$PWD:$PATH"\n' + BLOCK, encoding="utf-8", newline="\n")
        out = self.dir / "out.txt"
        out.write_text("", encoding="utf-8")
        env = dict(os.environ, EVENT=event, REPO="o/r", PR="7", GITHUB_OUTPUT="out.txt")
        run = subprocess.run([BASH, "-e", "step.sh"], cwd=self.dir, env=env,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        return out.read_text(encoding="utf-8").strip()

    def test_a_pr_that_cannot_change_the_result_skips_it(self):
        self.assertEqual(self.scope(["docs/a.md", "scripts/x/y.ps1", ".claude/rules/security.md",
                                     "CLAUDE.md", "roo-config/mcps-notes.md"]), "rsm=false")

    def test_each_input_of_the_suite_runs_it(self):
        for path in ("mcps/internal", "mcps/INSTALLATION.md", ".gitmodules", ".github/workflows/ci.yml",
                     ".claude/rules/skepticism-protocol.md", ".roo/rules/21-skepticism-protocol.md"):
            with self.subTest(path=path):
                self.assertEqual(self.scope(["docs/a.md", path, "scripts/z.sh"]), "rsm=true")

    def test_a_push_a_schedule_and_a_manual_run_always_run_it_without_asking_github(self):
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                self.assertEqual(self.scope(["docs/a.md"], event=event), "rsm=true")
                self.assertFalse((self.dir / "args.txt").exists())

    def test_an_unreadable_partial_or_empty_list_runs_it(self):
        self.assertEqual(self.scope([], gh_exit=1), "rsm=true")
        # First page read, second page refused: the list is not the PR.
        self.assertEqual(self.scope(["docs/a.md"], gh_exit=1), "rsm=true")
        self.assertEqual(self.scope([]), "rsm=true")

    def test_the_list_is_paginated_and_carries_the_old_name_of_a_rename(self):
        self.scope(["docs/a.md"])
        args = (self.dir / "args.txt").read_text(encoding="utf-8")
        self.assertIn("repos/o/r/pulls/7/files", args)
        self.assertIn("--paginate", args)
        self.assertIn(".previous_filename", args)


class WiringTest(unittest.TestCase):
    def test_build_and_test_depends_on_changes_and_runs_when_changes_fails(self):
        block = job("build-and-test", "monitoring-tests")
        self.assertIn("    needs: changes\n", block)
        # A failed `changes` leaves an empty output: only an explicit 'false' skips.
        self.assertIn("    if: ${{ !cancelled() && needs.changes.outputs.rsm != 'false' }}\n", block)
        self.assertIn("      rsm: ${{ steps.filter.outputs.rsm }}\n", CHANGES)

    def test_the_two_rule_files_exist(self):
        # They are the only files of this repo the suite reads
        # (skepticism-protocol.test.ts): a rename must be followed in ci.yml.
        for path in (".claude/rules/skepticism-protocol.md", ".roo/rules/21-skepticism-protocol.md"):
            self.assertTrue((ROOT / path).is_file(), path)
            self.assertIn(path, BLOCK)


if __name__ == "__main__":
    unittest.main()
