#!/usr/bin/env python3
"""
test_check_lane_signature.py — scripts/git/check_lane_signature.py (lane trailer guard).

Each case builds a real repository in a temp dir (with a local bare origin so the
default range origin/main..HEAD works), runs the REAL script as a subprocess,
and asserts exit code + stderr naming. The script resolves the fleet manifest
from its own location (the real repo checkout) — myia-po-2024 IS in the real
manifest, myia-zz-99 is NOT, so both manifest paths are exercised without
fixtures.

Cases:
  - OK                 : every non-merge commit signed -> exit 0.
  - UNSIGNED           : one commit missing the trailer -> exit 1, sha named.
  - MERGE_EXCLUDED     : merge commit (2 parents) unsigned + signed commits -> exit 0.
  - BAD_FORMAT         : Lane: po-204 (no myia- prefix) -> exit 1.
  - UNKNOWN_MACHINE    : Lane: myia-zz-99:x -> machine absent from the real
                         fleet-manifest -> exit 1.
  - UNICODE_WORKSPACE  : Lane: myia-ai-01:LivresAgités -> exit 0 in both modes
                         (#5383); Unicode in the MACHINE part stays refused;
                         blank workspace / space / second ':' refused.
  - COMMIT_MSG_OK      : message FILE (commit-msg hook mode) with trailer ->
                         exit 0, template comment lines ignored.
  - COMMIT_MSG_MISSING : message file without trailer -> exit 1.
  - TRAILERS_CONTIGUOUS: `Lane:` and `Co-Authored-By:` on adjacent lines ->
                         exit 0.
  - TRAILERS_SEPARATED : a BLANK LINE between `Lane:` and `Co-Authored-By:` ->
                         exit 1 in BOTH modes (range + commit-msg). git reads
                         the trailers of the LAST PARAGRAPH only, so the Lane
                         trailer becomes invisible to git itself (#5086).
  - ONE_AUTHORITY (#5241): the hook (commit-msg, file mode) judges by the same
                         authority as the CI (range mode) -- git's own trailer
                         parser. Table of layouts: both modes must return the
                         same verdict, starting with the issue's reproduction,
                         `Refs #N` glued to the trailers in the last paragraph.
  - REPO_OPTION        : `--repo <path>` checks another checkout / worktree.
  - COMMIT_MSG_REPO (#5255): a RELATIVE `--commit-msg` path is read from the
                         checkout named by `--repo`, never from the process
                         cwd; missing there = instrument error, no fallback.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "git" / "check_lane_signature.py"

GIT_ENV = {
    **os.environ,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "tester",
    "GIT_AUTHOR_EMAIL": "tester@example.invalid",
    "GIT_COMMITTER_NAME": "tester",
    "GIT_COMMITTER_EMAIL": "tester@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(cwd, *args, msg=None, extra_env=None):
    env = {**GIT_ENV, **(extra_env or {})}
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", input=msg)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr}")
    return proc.stdout.strip()


def run_guard(cwd, *args):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, env=GIT_ENV,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, proc.stderr


def both_modes(fx, raw_msg):
    """(rc, stderr) of the CI mode (range) and of the hook mode (message file)
    for one commit message, as committed in `fx`."""
    msgfile = Path(fx.dir) / "COMMIT_EDITMSG"
    msgfile.write_text(raw_msg, encoding="utf-8")
    rc_hook, _, err_hook = run_guard(fx.work, "--commit-msg", str(msgfile))
    rc_ci, _, err_ci = run_guard(fx.work, fx.range())
    return rc_ci, err_ci, rc_hook, err_hook


class RepoFixture:
    """Temp repo with a bare origin carrying one signed commit on main."""

    def __init__(self, root):
        self.dir = root
        self.work = Path(root) / "work"
        self.work.mkdir()
        git(self.work, "init", "-b", "main")
        git(self.work, "config", "user.name", "tester")
        git(self.work, "config", "user.email", "tester@example.invalid")
        self.origin = Path(self.dir) / "origin.git"
        git(self.dir, "init", "--bare", str(self.origin))
        self.commit("base", lane="myia-po-2024:roo-extensions")
        git(self.work, "remote", "add", "origin", str(self.origin))
        git(self.work, "push", "origin", "main")
        git(self.work, "fetch", "origin")

    def commit(self, subject, lane=None, extra_trailer=None, date=None, raw_msg=None):
        f = self.work / f"{subject.replace(' ', '-')}.txt"
        f.write_text(subject, encoding="utf-8")
        git(self.work, "add", "-A")
        if raw_msg is not None:
            # verbatim message: lets a case control the paragraph layout
            msg = raw_msg
        else:
            msg = subject
            if lane:
                msg += f"\n\nLane: {lane}"
            if extra_trailer:
                msg += f"\n{extra_trailer}"
        extra_env = {"GIT_COMMITTER_DATE": date} if date else None
        git(self.work, "commit", "-m", msg, extra_env=extra_env)

    def commit_on_new_branch(self, branch, raw_msg):
        """One commit on a fresh branch off origin/main: `origin/main..HEAD` then
        holds exactly that commit, so a range verdict is a verdict on `raw_msg`."""
        git(self.work, "checkout", "-q", "-b", branch, "origin/main")
        self.commit(branch, raw_msg=raw_msg)

    def merge_commit(self, subject):
        """A real merge (2 parents) without any Lane trailer."""
        git(self.work, "checkout", "-b", "side")
        self.commit("side work", lane="myia-po-2024:roo-extensions")
        git(self.work, "checkout", "main")
        git(self.work, "merge", "--no-ff", "-m", subject, "side")

    def range(self):
        return "origin/main..HEAD"


class LaneSignatureGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lane-sig-")
        # cleanup() lifts the read-only flag git puts on its objects, which a
        # plain rmtree would fail on (ignore_errors=True: leave behind) on Windows.
        self.addCleanup(self.tmp.cleanup)
        self.fx = RepoFixture(self.tmp.name)

    def test_ok_all_signed(self):
        self.fx.commit("second", lane="myia-ai-01:CoursIA-2")
        self.fx.commit("third", lane="myia-web1")
        rc, out, _ = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 0, out)
        self.assertIn("OK", out)

    def test_unsigned_commit_refused(self):
        self.fx.commit("signed", lane="myia-po-2024:roo-extensions")
        self.fx.commit("unsigned one")
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 1)
        self.assertIn("UNSIGNED", err)
        self.assertIn("unsigned one", err)

    def test_merge_commit_excluded(self):
        self.fx.commit("signed", lane="myia-po-2024:roo-extensions")
        self.fx.merge_commit("Merge branch 'side'")
        rc, out, _ = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 0, out)

    def test_bad_format_refused(self):
        self.fx.commit("bad lane", lane="po-204")  # no myia- prefix
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 1)
        self.assertIn("format invalide", err)

    def test_unknown_machine_refused(self):
        # The real fleet-manifest (resolved from the script's own location) does
        # not know myia-zz-99.
        self.fx.commit("ghost machine", lane="myia-zz-99:roo-extensions")
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 1)
        self.assertIn("fleet-manifest", err)

    # #5383: the workspace part accepts letters of any alphabet -- `LivresAgités`
    # is a real workspace name the guard used to refuse. The machine stays ASCII.
    def test_unicode_workspace_accepted_in_both_modes(self):
        raw = "accented workspace\n\nLane: myia-ai-01:LivresAgités\n"
        self.fx.commit_on_new_branch("unicode-ws", raw)
        rc_ci, err_ci, rc_hook, err_hook = both_modes(self.fx, raw)
        self.assertEqual(rc_hook, rc_ci, err_hook + err_ci)
        self.assertEqual(rc_ci, 0, err_ci)

    def test_unicode_workspace_keeps_digits_dot_underscore_dash(self):
        # The rest of the workspace alphabet is unchanged: ASCII digits, `_`,
        # `.` and `-` stay accepted next to Unicode letters.
        raw = "mixed workspace\n\nLane: myia-ai-01:Livres_Agités-2.v1\n"
        self.fx.commit_on_new_branch("mixed-ws", raw)
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 0, err)

    def test_unicode_machine_refused_in_both_modes(self):
        raw = "accented machine\n\nLane: myia-aï-01:roo-extensions\n"
        self.fx.commit_on_new_branch("unicode-machine", raw)
        rc_ci, err_ci, rc_hook, err_hook = both_modes(self.fx, raw)
        self.assertEqual(rc_hook, rc_ci, err_hook + err_ci)
        self.assertEqual(rc_ci, 1, err_ci)
        self.assertIn("UNSIGNED", err_ci)

    def test_workspace_refuses_blank_space_and_second_colon(self):
        # A blank workspace, a space inside it and a second ':' are not a
        # workspace: both modes refuse (the message differs, the verdict not).
        cases = ["myia-ai-01:", "myia-ai-01:Livres Agités", "myia-ai-01:Livres:Agités"]
        for i, lane in enumerate(cases):
            with self.subTest(lane=lane):
                raw = f"bad workspace\n\nLane: {lane}\n"
                self.fx.commit_on_new_branch(f"bad-ws-{i}", raw)
                rc_ci, err_ci, rc_hook, err_hook = both_modes(self.fx, raw)
                self.assertEqual(rc_hook, rc_ci, err_hook + err_ci)
                self.assertEqual(rc_ci, 1, err_ci)
                self.assertIn("UNSIGNED", err_ci)

    def test_commit_msg_mode_ok_with_template_comments(self):
        msgfile = Path(self.fx.dir) / "COMMIT_EDITMSG"
        msgfile.write_text(
            "subject line\n\nBody paragraph.\n\n"
            "Lane: myia-po-2024:roo-extensions\n"
            "Co-Authored-By: Someone <x@y>\n"
            "# ------------------------ >8 ------------------------\n"
            "# Please enter the commit message...\n",
            encoding="utf-8",
        )
        rc, out, err = run_guard(self.fx.work, "--commit-msg", str(msgfile))
        self.assertEqual(rc, 0, err)

    def test_commit_msg_mode_missing(self):
        msgfile = Path(self.fx.dir) / "COMMIT_EDITMSG"
        msgfile.write_text("subject line\n\nno trailer here\n", encoding="utf-8")
        rc, _, err = run_guard(self.fx.work, "--commit-msg", str(msgfile))
        self.assertEqual(rc, 1)
        self.assertIn("Lane:", err)

    # #5086 follow-up: git reads the trailers of a message from its LAST
    # PARAGRAPH only. A blank line between `Lane:` and `Co-Authored-By:` hides
    # the Lane trailer from git itself -- the commit is genuinely unsigned and
    # the guard must refuse it. Measured on this seat: with the contiguous
    # layout `%(trailers:key=Lane,valueonly)` returns the lane id, with the
    # blank-line-separated layout it returns the empty string.
    # The guard stays strict (semantics `git interpret-trailers`, arbitrated by
    # ai-01 on 03/12); these cases pin the behaviour so it cannot drift.

    def test_lane_and_coauthored_contiguous_accepted(self):
        self.fx.commit("contiguous trailers", raw_msg=(
            "contiguous trailers\n\n"
            "Lane: myia-po-2024:roo-extensions\n"
            "Co-Authored-By: Someone <x@y>\n"
        ))
        rc, out, _ = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 0, out)

    def test_lane_separated_from_coauthored_by_blank_line_refused(self):
        self.fx.commit("separated trailers", raw_msg=(
            "separated trailers\n\n"
            "Lane: myia-po-2024:roo-extensions\n\n"
            "Co-Authored-By: Someone <x@y>\n"
        ))
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 1)
        self.assertIn("UNSIGNED", err)
        self.assertIn("separated trailers", err)

    def test_commit_msg_mode_lane_separated_by_blank_line_refused(self):
        msgfile = Path(self.fx.dir) / "COMMIT_EDITMSG"
        msgfile.write_text(
            "subject line\n\n"
            "Lane: myia-po-2024:roo-extensions\n\n"
            "Co-Authored-By: Someone <x@y>\n",
            encoding="utf-8",
        )
        rc, out, err = run_guard(self.fx.work, "--commit-msg", str(msgfile))
        self.assertEqual(rc, 1, out)
        self.assertIn("Lane:", err)

    # #5241: the hook (commit-msg, file mode) used to scan the last paragraph
    # line by line and read `Lane:` there whatever else sat in it. git reads a
    # trailer block only when the last paragraph is trailers (comment lines
    # aside, with one tolerated case below): glued to `Refs #N`, the Lane
    # trailer is invisible to `%(trailers:key=Lane)` -- the commit the hook
    # accepted was refused by the CI. One authority now: the file mode asks git.
    # Expected verdicts measured on git 2.43.0 (Linux) and 2.50.1 (Windows).
    LANE = "myia-po-2024:roo-extensions"
    GLUED_MSG = (
        "Sujet\n\ncorps\n\nRefs #N\n"
        f"Lane: {LANE}\n"
        "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>\n"
    )
    LAYOUTS = [
        ("Refs #N glued to the trailers (issue repro)", GLUED_MSG, 1),
        ("blank line inserted before the trailers", f"Sujet\n\ncorps\n\nRefs #N\n\nLane: {LANE}\n", 0),
        ("`---` glued above the trailer", f"Sujet\n\ncorps\n\n---\nLane: {LANE}\n", 1),
        ("`---`, blank line, trailer", f"Sujet\n\ncorps\n\n---\n\nLane: {LANE}\n", 0),
        ("non-trailer line after the trailer", f"Sujet\n\ncorps\n\nLane: {LANE}\nRefs #N\n", 1),
        # git tolerates a non-trailer line when a git-generated trailer
        # (Signed-off-by) vouches for the block: the hook must not be stricter
        # than the CI, which is why the fix follows git instead of demanding
        # "every line is a trailer".
        ("Signed-off-by vouches for the block", f"Sujet\n\ncorps\n\nRefs #N\nLane: {LANE}\nSigned-off-by: S <s@x>\n", 0),
        ("lowercase token", f"Sujet\n\ncorps\n\nlane: {LANE}\n", 0),
        ("indented: a continuation line, not a trailer", f"Sujet\n\ncorps\n\n Lane: {LANE}\n", 1),
        ("two lanes", f"Sujet\n\ncorps\n\nLane: {LANE}\nLane: myia-web1\n", 0),
        ("`Lane:` in the body, plain last paragraph", f"Sujet\n\nLane: {LANE}\n\nplain last paragraph\n", 1),
        # The template git opens in the editor ends with a comment block. The
        # hook reads the file before git drops it; the only layout where a
        # regression would refuse every commit written with an editor (#5255).
        ("template comment block after the trailers",
         f"Sujet\n\ncorps\n\nLane: {LANE}\n"
         "# ------------------------ >8 ------------------------\n"
         "# Please enter the commit message...\n", 0),
    ]

    def test_commit_msg_mode_refuses_lane_glued_to_a_non_trailer_line(self):
        msgfile = Path(self.fx.dir) / "COMMIT_EDITMSG"
        msgfile.write_text(self.GLUED_MSG, encoding="utf-8")
        rc, out, err = run_guard(self.fx.work, "--commit-msg", str(msgfile))
        self.assertEqual(rc, 1, out)
        self.assertIn("UNSIGNED", err)
        # The refusal says what to do, not only that `Lane:` is missing.
        self.assertIn("ligne vide", err)

    def test_hook_and_ci_give_the_same_verdict(self):
        for i, (layout, raw_msg, expected) in enumerate(self.LAYOUTS):
            with self.subTest(layout=layout):
                self.fx.commit_on_new_branch(f"case{i}", raw_msg)
                rc_ci, err_ci, rc_hook, err_hook = both_modes(self.fx, raw_msg)
                self.assertEqual(rc_hook, rc_ci, f"hook vs CI:\n{err_hook}{err_ci}")
                self.assertEqual(rc_ci, expected, err_ci)

    def test_repo_option_checks_another_worktree(self):
        # #5241, second point: run from here, check a worktree over there.
        other = Path(self.fx.dir) / "other-wt"
        git(self.fx.work, "worktree", "add", "-q", "-b", "other", str(other), "origin/main")
        git(other, "commit", "--allow-empty", "-m", f"signed elsewhere\n\nLane: {self.LANE}")
        git(other, "commit", "--allow-empty", "-m", "unsigned elsewhere")
        rc, _, err = run_guard(self.fx.work, "--repo", str(other))
        self.assertEqual(rc, 1)
        self.assertIn("unsigned elsewhere", err)
        # Same call without --repo looks at the directory it runs from, where
        # there is nothing to flag.
        rc, out, _ = run_guard(self.fx.work)
        self.assertEqual(rc, 0, out)
        # The path as a positional argument is read as a revision: the symptom
        # reported in the issue (exit 2, git "outside repository").
        rc, _, err = run_guard(self.fx.work, str(other))
        self.assertEqual(rc, 2, err)

    def test_repo_option_missing_directory_is_instrument_error(self):
        rc, _, err = run_guard(self.fx.work, "--repo", str(Path(self.fx.dir) / "nope"))
        self.assertEqual(rc, 2)
        self.assertIn("--repo", err)

    def test_repo_option_directory_outside_any_repository_is_instrument_error(self):
        plain = Path(self.fx.dir) / "plain"
        plain.mkdir()
        rc, _, err = run_guard(self.fx.work, "--repo", str(plain))
        self.assertEqual(rc, 2)
        # #5255: read from the guard's own words, never from git's -- a French
        # locale rewrites "not a git repository".
        self.assertTrue(err.startswith("[ERROR]"), err)
        self.assertIn("origin/main", err)

    # #5255, first point: a RELATIVE `--commit-msg` path. Resolved against the
    # directory the process runs from, `--repo <another checkout> --commit-msg
    # .git/COMMIT_EDITMSG` judged the COMMIT_EDITMSG of the WRONG repository.

    def test_commit_msg_relative_path_is_read_from_repo_not_from_cwd(self):
        other = Path(self.fx.dir) / "other"
        git(self.fx.dir, "clone", "-q", "--branch", "main", str(self.fx.origin), str(other))
        here_msg = Path(self.fx.work) / ".git" / "COMMIT_EDITMSG"
        other_msg = other / ".git" / "COMMIT_EDITMSG"
        signed = f"subject line\n\nLane: {self.LANE}\n"
        unsigned = "subject line\n\nno trailer here\n"
        # The file in the process cwd is signed, the one --repo points at is
        # not: the verdict must follow --repo.
        here_msg.write_text(signed, encoding="utf-8")
        other_msg.write_text(unsigned, encoding="utf-8")
        rc, _, err = run_guard(self.fx.work, "--repo", str(other),
                               "--commit-msg", ".git/COMMIT_EDITMSG")
        self.assertEqual(rc, 1, err)
        self.assertIn("UNSIGNED", err)
        # ...and the other way round.
        here_msg.write_text(unsigned, encoding="utf-8")
        other_msg.write_text(signed, encoding="utf-8")
        rc, _, err = run_guard(self.fx.work, "--repo", str(other),
                               "--commit-msg", ".git/COMMIT_EDITMSG")
        self.assertEqual(rc, 0, err)

    def test_commit_msg_relative_path_missing_under_repo_is_instrument_error(self):
        # A readable file of that name sits in the process cwd: it is NOT read
        # in place of the one --repo points at -- the same wrong-file risk.
        plain = Path(self.fx.dir) / "plain"
        plain.mkdir()
        (Path(self.fx.work) / ".git" / "MSG").write_text(
            f"subject line\n\nLane: {self.LANE}\n", encoding="utf-8")
        rc, _, err = run_guard(self.fx.work, "--repo", str(plain), "--commit-msg", ".git/MSG")
        self.assertEqual(rc, 2, err)
        self.assertTrue(err.startswith("[ERROR]"), err)
        self.assertIn(str(plain), err)

    def test_commit_msg_relative_path_without_repo_reads_the_process_cwd(self):
        # The hook's own call shape: git runs it at the root of the repository
        # and hands `.git/COMMIT_EDITMSG` over. Unchanged by #5255.
        (Path(self.fx.work) / ".git" / "COMMIT_EDITMSG").write_text(
            f"subject line\n\nLane: {self.LANE}\n", encoding="utf-8")
        rc, _, err = run_guard(self.fx.work, "--commit-msg", ".git/COMMIT_EDITMSG")
        self.assertEqual(rc, 0, err)

    def test_default_range_uses_origin_main(self):
        # No explicit range: script must resolve origin/main..HEAD by itself.
        self.fx.commit("on top", lane="myia-po-2024:roo-extensions")
        rc, out, _ = run_guard(self.fx.work)
        self.assertEqual(rc, 0, out)

    def test_since_exempts_pre_rule_commits(self):
        # An UNSIGNED commit dated before the rule (--since) is exempt; a
        # signed one after it still counts. Rollout buffer for open PRs.
        import time
        self.fx.commit("legacy unsigned", lane=None, date="2026-01-01T00:00:00")
        self.fx.commit("fresh signed", lane="myia-po-2024:roo-extensions")
        rc, out, _ = run_guard(self.fx.work, self.fx.range(), "--since", "2026-11-01T00:00:00")
        self.assertEqual(rc, 0, out)
        # Without --since the legacy commit is still refused.
        rc, _, err = run_guard(self.fx.work, self.fx.range())
        self.assertEqual(rc, 1)
        self.assertIn("legacy unsigned", err)


if __name__ == "__main__":
    unittest.main()
