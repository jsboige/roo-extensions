#!/usr/bin/env python3
"""
test_pr_range_base.py — scripts/git/pr_range_base.py (base of a PR gate's range, #5587).

Each case builds a real repository in a temp dir — a bare origin, a main branch,
a parent branch stacked on it and a child branch stacked on the parent — and runs
the REAL helper as a subprocess. Two cases also run the REAL lane-signature guard
or git itself over the range the helper printed, so the acceptance criterion of
#5587 is exercised end to end and not only the helper's output.

Cases:
  - STACKED_BASE          : the PR base given is printed (40 hex); the range it
                            yields holds the child's commits only, where
                            origin/main..HEAD holds the parent's too.
  - NO_BASE / EMPTY_BASE  : no base (outside a PR event) -> origin/main.
  - UNKNOWN_BASE          : a base the clone does not have -> origin/main,
                            said on stderr (never "nothing to scan").
  - OPTION_LOOKALIKE      : a base that looks like a git option stays a
                            revision, not an option (--end-of-options).
  - FLAG_OVER_ENV         : --base wins over PR_RANGE_BASE.
  - MAIN_BASED_PR         : base = origin/main tip -> same sha as the fallback.
  - BASE_MOVED_SINCE_FORK : the base gained commits the PR does not have ->
                            the PR's own commits only.
  - CUSTOM_FALLBACK       : --fallback <ref> is honoured.
  - REPO_OPTION           : --repo checks another checkout, from any cwd.
  - REPO_MISSING / WITHOUT_REPO / FALLBACK_UNKNOWN : exit 2 (instrument).
  - LANE_GATE_OWN_COMMITS : check_lane_signature.py "<helper>..HEAD" exits 0 on
                            a stacked head whose parent commit is unsigned, where
                            origin/main..HEAD exits 1 on that parent commit; an
                            unsigned commit OF the child still exits 1.
  - THREE_DOT_DIFF        : the parent bumped the mcps/internal pointer, the
                            child did not: origin/main...HEAD lists mcps/internal,
                            <helper>...HEAD does not.
  - WORKFLOW_WIRING       : lane-signature.yml and ci.yml (check-submodule-pointer)
                            pass PR_RANGE_BASE and scan from the helper; no
                            origin/main range remains in either gate.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "scripts" / "git" / "pr_range_base.py"
GUARD = ROOT / "scripts" / "git" / "check_lane_signature.py"
LANE = "myia-po-2024:roo-extensions"  # present in the real fleet manifest

GIT_ENV = {
    **os.environ,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "tester",
    "GIT_AUTHOR_EMAIL": "tester@example.invalid",
    "GIT_COMMITTER_NAME": "tester",
    "GIT_COMMITTER_EMAIL": "tester@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}
GIT_ENV.pop("PR_RANGE_BASE", None)

UNSET = object()


def git(cwd, *args, extra_env=None):
    env = {**GIT_ENV, **(extra_env or {})}
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr}")
    return proc.stdout.strip()


def run_helper(cwd, *args, env_base=UNSET):
    env = dict(GIT_ENV)
    if env_base is not UNSET:
        env["PR_RANGE_BASE"] = env_base
    proc = subprocess.run([sys.executable, str(HELPER), *args], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout.strip(), proc.stderr


def without_comments(text):
    """Keep commands only: a gate's explanatory comment may still name the old range."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def run_guard(cwd, rev_range):
    proc = subprocess.run([sys.executable, str(GUARD), rev_range], cwd=cwd, env=GIT_ENV,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, proc.stderr


class StackedRepo:
    """main <- wt/parent (unsigned commit + mcps/internal bump) <- wt/child (signed)."""

    def __init__(self, root):
        self.dir = Path(root)
        self.work = self.dir / "work"
        self.work.mkdir()
        git(self.work, "init", "-b", "main")
        git(self.work, "config", "user.name", "tester")
        git(self.work, "config", "user.email", "tester@example.invalid")
        self.origin = self.dir / "origin.git"
        git(self.dir, "init", "--bare", str(self.origin))
        self.main0 = self.commit("base commit", lane=LANE)
        git(self.work, "remote", "add", "origin", str(self.origin))
        git(self.work, "push", "origin", "main")
        git(self.work, "fetch", "origin")

        git(self.work, "checkout", "-q", "-b", "wt/parent", "origin/main")
        self.parent_work = self.commit("parent work")  # UNSIGNED on purpose
        # Parent bumps the submodule pointer (gitlink), the child never touches it.
        git(self.work, "update-index", "--add", "--cacheinfo",
            f"160000,{self.main0},mcps/internal")
        git(self.work, "commit", "-m", f"parent submodule bump\n\nLane: {LANE}")
        self.parent = git(self.work, "rev-parse", "HEAD")
        git(self.work, "push", "origin", "wt/parent")
        git(self.work, "fetch", "origin")

        git(self.work, "checkout", "-q", "-b", "wt/child", "wt/parent")
        self.child = self.commit("child work", lane=LANE)

        # A plain branch off main for the main-based-PR case.
        git(self.work, "checkout", "-q", "-b", "feature", "origin/main")
        self.feature = self.commit("feature work", lane=LANE)
        git(self.work, "checkout", "-q", "wt/child")

    def commit(self, subject, lane=None):
        name = subject.replace(" ", "-") + ".txt"
        (self.work / name).write_text(subject + "\n", encoding="utf-8")
        git(self.work, "add", "--", name)
        msg = subject + (f"\n\nLane: {lane}" if lane else "")
        git(self.work, "commit", "-m", msg)
        return git(self.work, "rev-parse", "HEAD")


class PrRangeBaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fx = StackedRepo(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_stacked_base_is_the_parent_tip_and_range_holds_own_commits_only(self):
        rc, out, err = run_helper(self.fx.work, env_base=self.fx.parent)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.parent)
        own = git(self.fx.work, "rev-list", f"{out}..HEAD").splitlines()
        self.assertEqual(own, [self.fx.child])
        broader = git(self.fx.work, "rev-list", "origin/main..HEAD").splitlines()
        self.assertEqual(len(broader), 3)  # parent work + parent bump + child work
        self.assertIn(self.fx.parent_work, broader)

    def test_no_base_falls_back_to_origin_main(self):
        rc, out, err = run_helper(self.fx.work)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.main0)
        self.assertIn("repli", err)

    def test_empty_base_falls_back_to_origin_main(self):
        rc, out, _ = run_helper(self.fx.work, env_base="")
        self.assertEqual(rc, 0)
        self.assertEqual(out, self.fx.main0)

    def test_unknown_base_falls_back_and_says_so(self):
        missing = "0" * 40
        rc, out, err = run_helper(self.fx.work, env_base=missing)
        self.assertEqual(rc, 0)
        self.assertEqual(out, self.fx.main0)
        self.assertIn(missing, err)

    def test_option_lookalike_base_stays_a_revision(self):
        rc, out, err = run_helper(self.fx.work, env_base="--help")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.main0)

    def test_base_flag_wins_over_env(self):
        rc, out, err = run_helper(self.fx.work, "--base", self.fx.parent, env_base="0" * 40)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.parent)

    def test_main_based_pr_base_equals_fallback(self):
        rc, out, err = run_helper(self.fx.work, env_base=self.fx.main0)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.main0)
        _, fb, _ = run_helper(self.fx.work)
        self.assertEqual(out, fb)

    def test_base_moved_since_fork_keeps_own_commits_only(self):
        git(self.fx.work, "checkout", "-q", "main")
        newer = self.fx.commit("main moved on", lane=LANE)
        git(self.fx.work, "push", "origin", "main")
        git(self.fx.work, "fetch", "origin")
        git(self.fx.work, "checkout", "-q", "wt/child")
        rc, out, err = run_helper(self.fx.work, env_base=newer)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, newer)
        own = git(self.fx.work, "rev-list", f"{out}..feature").splitlines()
        self.assertEqual(own, [self.fx.feature])

    def test_custom_fallback_is_honoured(self):
        rc, out, err = run_helper(self.fx.work, "--fallback", "feature")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.feature)

    def test_repo_option_checks_another_checkout_from_any_cwd(self):
        rc, out, err = run_helper(self.fx.dir, "--repo", str(self.fx.work),
                                  env_base=self.fx.parent)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, self.fx.parent)

    def test_without_repo_is_instrument_error(self):
        rc, out, err = run_helper(self.fx.dir)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("[ERROR]", err)

    def test_missing_repo_is_instrument_error(self):
        rc, out, err = run_helper(self.fx.work, "--repo", str(self.fx.dir / "nope"))
        self.assertEqual(rc, 2)
        self.assertIn("[ERROR] --repo", err)

    def test_unknown_fallback_is_instrument_error(self):
        solo = self.fx.dir / "solo"
        solo.mkdir()
        git(solo, "init", "-b", "main")
        git(solo, "config", "user.name", "tester")
        git(solo, "config", "user.email", "tester@example.invalid")
        (solo / "a.txt").write_text("a\n", encoding="utf-8")
        git(solo, "add", "--", "a.txt")
        git(solo, "commit", "-m", f"solo\n\nLane: {LANE}")
        rc, out, err = run_helper(solo)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("[ERROR] repli inconnu", err)

    def test_lane_gate_judges_own_commits_only(self):
        rc, base, err = run_helper(self.fx.work, env_base=self.fx.parent)
        self.assertEqual(rc, 0, err)
        # Stacked child: its own commit is signed -> the base-scoped range is OK.
        rc, out, err_ok = run_guard(self.fx.work, f"{base}..HEAD")
        self.assertEqual(rc, 0, err_ok)
        self.assertIn("1 commit(s)", out)
        # Same checkout, origin/main range: the parent's unsigned commit reddens it.
        rc, _, err_broad = run_guard(self.fx.work, "origin/main..HEAD")
        self.assertEqual(rc, 1)
        self.assertIn("parent work", err_broad)
        # No hole: an unsigned commit OF the child is still refused.
        self.fx.commit("child unsigned")
        rc, _, err_child = run_guard(self.fx.work, f"{base}..HEAD")
        self.assertEqual(rc, 1)
        self.assertIn("child unsigned", err_child)
        self.assertNotIn("parent work", err_child)

    def test_three_dot_diff_excludes_the_parent_pointer_bump(self):
        rc, base, err = run_helper(self.fx.work, env_base=self.fx.parent)
        self.assertEqual(rc, 0, err)
        broad = git(self.fx.work, "diff", "--name-only", "origin/main...HEAD").splitlines()
        self.assertIn("mcps/internal", broad)
        scoped = git(self.fx.work, "diff", "--name-only", f"{base}...HEAD").splitlines()
        self.assertNotIn("mcps/internal", scoped)
        self.assertEqual(scoped, ["child-work.txt"])


class WorkflowWiringTest(unittest.TestCase):
    """The workflows cannot be exercised by running them here: pin the wiring."""

    def test_lane_signature_scans_from_the_pr_base(self):
        text = without_comments((ROOT / ".github" / "workflows" / "lane-signature.yml")
                                .read_text(encoding="utf-8"))
        self.assertRegex(text, r"PR_RANGE_BASE:\s*\$\{\{\s*github\.event\.pull_request\.base\.sha\s*\}\}")
        self.assertIn('BASE="$(python3 scripts/git/pr_range_base.py)"', text)
        self.assertRegex(text, r'check_lane_signature\.py "\$\{BASE\}\.\.HEAD"')
        self.assertNotIn("origin/main..HEAD", text)

    def test_submodule_pointer_check_scans_from_the_pr_base(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        start = text.index("  check-submodule-pointer:")
        end = text.index("\n  build-and-test:", start)
        block = without_comments(text[start:end])
        self.assertRegex(block, r"PR_RANGE_BASE:\s*\$\{\{\s*github\.event\.pull_request\.base\.sha\s*\}\}")
        self.assertIn('BASE="$(python3 scripts/git/pr_range_base.py)"', block)
        self.assertIn('git diff --name-only "${BASE}...HEAD" | grep -q \'^mcps/internal$\'', block)
        self.assertNotIn("origin/main...HEAD", block)


if __name__ == "__main__":
    unittest.main()