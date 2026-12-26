#!/usr/bin/env python3
"""Tests for count-gh-auth-switches.py (#5533, the before/after instrument of the
per-process pinned gh identity).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up. No network, no gh, nothing outside a temp dir:
the organ only reads JSONL fixtures.
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "diagnostic", "count-gh-auth-switches.py",
)
_SPEC = importlib.util.spec_from_file_location("count_gh_auth_switches", _SCRIPT)
organ = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(organ)


def _occurrences(command):
    return [(o["sub"], o["invocation"], o["exposure"])
            for o in organ.analyze_command(command)]


def _node(ts, tool, tid, name, command, uuid="u"):
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": ts,
                       "message": {"role": "assistant", "content": [
                           {"type": "tool_use", "id": tid, "name": name,
                            "input": {tool: command}}]}})


def _dt(hours_ago):
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class ClassifierTest(unittest.TestCase):
    """An invocation is gh at a command position; anything else is a mention."""

    def test_guarded_switch_line_is_one_switch_invocation(self):
        command = ('gh auth switch --user someone >/dev/null 2>&1; '
                   '[ "$(gh api user --jq .login)" = "someone" ] && gh pr review 1 --approve')
        self.assertEqual(_occurrences(command), [("switch", True, None)])

    def test_switch_after_cd_and_inside_bash_c_are_invocations(self):
        self.assertEqual(_occurrences('cd "/d/x" && gh auth switch --user a'),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('bash -c \'gh auth switch --user a && gh auth login\''),
                         [("switch", True, None), ("login", True, None)])

    def test_quoted_windows_path_and_powershell_wrapper(self):
        self.assertEqual(
            _occurrences('& "C:\\Program Files\\GitHub CLI\\gh.exe" auth switch --user a'),
            [("switch", True, None)])
        self.assertEqual(
            _occurrences('powershell -NoProfile -Command "gh auth logout"'),
            [("logout", True, None)])

    def test_env_prefix_and_if_not(self):
        self.assertEqual(_occurrences('if ! env -u GH_TOKEN gh auth login --with-token; then :; fi'),
                         [("login", True, None)])

    def test_documentation_and_messages_are_mentions(self):
        self.assertEqual(_occurrences('echo "gh auth switch --user a is forbidden"'),
                         [("switch", False, None)])
        self.assertEqual(_occurrences("git commit -m 'docs: drop gh auth switch'"),
                         [("switch", False, None)])
        self.assertEqual(_occurrences("grep -rn 'gh auth switch' docs/"),
                         [("switch", False, None)])

    def test_quoted_heredoc_body_is_literal_a_shell_heredoc_is_commands(self):
        literal = ("gh pr create --body \"$(cat <<'EOF'\n"
                   "run gh auth switch --user a\nEOF\n)\"")
        self.assertEqual(_occurrences(literal), [("switch", False, None)])
        self.assertEqual(_occurrences("python - <<'PY'\nprint('gh auth token')\nPY"),
                         [("token", False, None)])
        self.assertEqual(_occurrences("bash <<'EOF'\ngh auth switch --user a\nEOF"),
                         [("switch", True, None)])

    def test_other_subcommands_are_counted_not_findings(self):
        self.assertEqual(_occurrences("gh auth status"), [("status", True, None)])
        self.assertEqual(_occurrences("gh auth refresh -h github.com -s admin:org"),
                         [("refresh", True, None)])

    def test_envelopes_that_run_the_command_they_carry(self):
        self.assertEqual(_occurrences('eval "gh auth switch --user a"'),
                         [("switch", True, None)])
        self.assertEqual(_occurrences("ssh host gh auth switch --user a"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences("ssh -p 22 -o StrictHostKeyChecking=no host gh auth login"),
                         [("login", True, None)])
        self.assertEqual(_occurrences("docker exec -it c gh auth switch --user a"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences("docker exec -e TOK=1 --user root c gh auth login"),
                         [("login", True, None)])
        self.assertEqual(_occurrences("printf 'x\\n' | xargs gh auth switch --user a"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('cmd /c "gh auth switch --user a"'),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('iex "gh auth login --with-token"'),
                         [("login", True, None)])
        # an option with a value before the flag does not hide the command list
        self.assertEqual(
            _occurrences('powershell -NoProfile -ExecutionPolicy Bypass '
                         '-Command "a; gh auth switch"'),
            [("switch", True, None)])
        self.assertEqual(_occurrences("bash -o pipefail -c 'a; gh auth login'"),
                         [("login", True, None)])
        literal_path = ('powershell -NoProfile -Command "Get-Content -LiteralPath '
                        '\'C:\\x\\gh auth switch\'"')
        self.assertEqual(_occurrences(literal_path), [("switch", False, None)])
        # the path heuristic (`.../gh`) reads a slash inside a quoted argument as a mention
        self.assertEqual(_occurrences("/usr/bin/gh auth switch --user a"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('grep -E "src/gh auth switch" f'),
                         [("switch", False, None)])

    def test_a_separator_inside_quotes_starts_nothing(self):
        """#5837: a quoted search pattern or message is a mention, whatever separator
        (`|`, `(`, `)`, an escaped backtick) it carries."""
        self.assertEqual(_occurrences(
            'git -C $R grep -n -I -E "gh-worker-guard|gh auth token|guard-credential" '
            'origin/main -- f 2>&1 | sed s/x/y/ | cut -c1-80'), [("token", False, None)])
        self.assertEqual(_occurrences('grep -n -E "gh-as|gh auth switch" f'),
                         [("switch", False, None)])
        self.assertEqual(_occurrences('grep -n -E "(gh auth switch|gh auth login)" f'),
                         [("switch", False, None), ("login", False, None)])
        self.assertEqual(
            _occurrences(r'echo "remplace \`gh auth switch\` par gh-as.sh" > note.md'),
            [("switch", False, None)])
        self.assertEqual(
            _occurrences('grep -n -E "gh auth switch" f && gh auth switch --user a'),
            [("switch", False, None), ("switch", True, None)])
        self.assertEqual(
            _occurrences("bash -c 'grep -E \"a|gh auth switch\" f; gh auth login'"),
            [("switch", False, None), ("login", True, None)])
        # an apostrophe or a quote in a comment opens nothing: the next line still runs
        self.assertEqual(_occurrences("# don't touch the seat\ngh auth switch --user x"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences("echo hi # it's fine\ngh auth switch --user x"),
                         [("switch", True, None)])

    def test_escaped_quotes_and_literal_heredoc(self):
        cases = (
            (r'echo "\""; gh auth switch --user x', True),
            (r'echo \"; gh auth switch --user x', True),
            (r"echo \'; gh auth switch --user x", True),
            (r'echo "x\"; gh auth switch --user x"', False),
            ("cat <<'EOF'\nl'autre\nEOF\ngh auth switch --user x", True),
        )
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(_occurrences(command), [("switch", expected, None)])

    def test_single_quoted_backslash_and_powershell_control(self):
        self.assertEqual(_occurrences("echo '\\'; gh auth switch --user x"),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('Write-Host "hello"; gh auth switch --user x'),
                         [("switch", True, None)])

    def test_backslash_escapes_nothing_under_powershell(self):
        command = 'Set-Location "C:\\dir\\"; gh auth switch --user x'
        for tool, expected in (("PowerShell", True), ("Bash", False)):
            with self.subTest(tool=tool):
                found = organ.analyze_command(command, tool)
                self.assertEqual([o["invocation"] for o in found], [expected])

    def test_quoted_witnesses_still_run(self):
        """The same separators outside quotes, inside `$(`, or in a quoted command
        list (`bash -c '...'`) still start a command."""
        self.assertEqual(_occurrences("gh auth switch --user x"), [("switch", True, None)])
        self.assertEqual(_occurrences('bash -c "cd x; gh auth switch"'),
                         [("switch", True, None)])
        self.assertEqual(_occurrences('echo "a $(gh auth token) b"'),
                         [("token", True, "echo")])
        self.assertEqual(_occurrences('gh auth token --user "a;b" | grep x'),
                         [("token", True, "piped")])
        self.assertEqual(_occurrences('gh auth token | grep "x|y" | Out-File t'),
                         [("token", True, "echo")])


class TokenExposureTest(unittest.TestCase):
    """Executed token reads carry an exposure class; only echo/heredoc/bare exit 2."""

    PINNED = (
        "GH_TOKEN=$(gh auth token --user a) gh api user",
        'export GH_TOKEN=$(gh auth token --user a --hostname github.com) && curl -s x',
        'GH_TOKEN="$(gh auth token -u a 2>/dev/null)" gh api repos/o/r',
        'token="$(env -u GH_TOKEN gh auth token --user "$a" 2>/dev/null)"',
        "tok=$(gh auth token)",
        "$tok = gh auth token --user a",
        "$lines = @(& gh auth token --user $a 2>$null)",
        "$env:GH_TOKEN = gh auth token --user a",
        "$t = (gh auth token --user a)",
        '$t = "$(gh auth token --user a)"',
    )

    def test_pinned_forms(self):
        for command in self.PINNED:
            with self.subTest(command=command):
                self.assertEqual(_occurrences(command), [("token", True, "pinned")])

    def test_argv_piped_and_bare(self):
        self.assertEqual(_occurrences('curl -s -H "Authorization: token $(gh auth token)" x'),
                         [("token", True, "argv")])
        self.assertEqual(_occurrences("gh auth token --user a 2>$null"),
                         [("token", True, "bare")])
        self.assertEqual(_occurrences("gh auth token --user a | gh auth login --with-token"),
                         [("token", True, "piped"), ("login", True, None)])
        self.assertEqual(_occurrences("gh auth token --user a > $null"),
                         [("token", True, "piped")])
        self.assertEqual(_occurrences("gh auth token --user a 2>/dev/null"),
                         [("token", True, "bare")])

    def test_echo_redirect_and_unquoted_heredoc_are_exposed(self):
        self.assertEqual(_occurrences('echo "$(gh auth token --user a)"'),
                         [("token", True, "echo")])
        self.assertEqual(_occurrences('Write-Host "tok: $(gh auth token --user a)"'),
                         [("token", True, "echo")])
        self.assertEqual(_occurrences("gh auth token --user a > tok.txt"),
                         [("token", True, "echo")])
        self.assertEqual(
            _occurrences("cat <<EOF > /tmp/x\nGH_TOKEN=$(gh auth token --user a) gh api user\nEOF"),
            [("token", True, "heredoc")])

    def test_tee_pipeline_is_an_echo_exposure(self):
        self.assertEqual(_occurrences("gh auth token --user a | tee /tmp/tok"),
                         [("token", True, "echo")])
        self.assertEqual(_occurrences("gh auth token --user a | base64 | tee tok.txt"),
                         [("token", True, "echo")])
        self.assertEqual(_occurrences("gh auth token --user a | Tee-Object -FilePath tok.txt"),
                         [("token", True, "echo")])

    def test_token_text_is_not_a_read(self):
        self.assertEqual(_occurrences("echo gh auth token --user a"), [("token", False, None)])
        self.assertEqual(_occurrences("git commit -m 'never gh auth token'"),
                         [("token", False, None)])


class ProjectKeyTest(unittest.TestCase):

    def test_worktree_folds_into_its_workspace_and_case_folds(self):
        self.assertEqual(organ.normalize_project("d--Dev-roo-extensions"), "d--dev-roo-extensions")
        self.assertEqual(
            organ.normalize_project("D--Dev-roo-extensions--claude-worktrees-wt-5533-gh-as"),
            "d--dev-roo-extensions")
        self.assertEqual(organ.normalize_project("plain-dir"), "plain-dir")


class TranscriptWalkTest(unittest.TestCase):
    """Dedupe by tool_use id, the time window, --project, the exit contract and the
    no-command-text guarantee."""

    SECRET = "ghp_FAKE0123456789abcdef"
    MARKER = "UNIQUESECRETMARKER"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "projects"
        (self.root / "d--Dev-demo").mkdir(parents=True)
        (self.root / "d--Dev-demo--claude-worktrees-wt-1").mkdir(parents=True)
        lines = [
            _node(_dt(1), "command", "t1", "Bash", 'gh auth switch --user someone && gh pr merge 1', "u1"),
            _node(_dt(1), "script", "t2", "PowerShell", "gh auth switch --user someone", "u2"),
            _node(_dt(1), "command", "t3", "Bash",
                  'GH_TOKEN=$(gh auth token --user someone) gh api user', "u3"),
            _node(_dt(1), "command", "t4", "Bash",
                  "bash scripts/github/gh-as.sh someone api user", "u4"),
            _node(_dt(1), "command", "t5", "Bash",
                  "echo %s %s" % (self.MARKER, self.SECRET), "u5"),
            _node(_dt(1), "command", "t6", "Bash",
                  'echo "$(gh auth token --user someone)" %s' % self.MARKER, "u6"),
            _node(_dt(1), "file_path", "t7", "Read", "gh auth switch", "u7"),
            _node(_dt(80), "command", "t8", "Bash", "gh auth switch --user old", "u8"),
            _node(None, "command", "t9", "Bash", "gh auth logout", "u9"),
            # resume copy of u1: same tool_use id, counted once
            _node(_dt(1), "command", "t1", "Bash", 'gh auth switch --user someone && gh pr merge 1', "u1"),
        ]
        (self.root / "d--Dev-demo" / "s1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (self.root / "d--Dev-demo--claude-worktrees-wt-1" / "s2.jsonl").write_text(
            _node(_dt(1), "command", "t10", "Bash", "gh auth switch --user b", "u10") + "\n",
            encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = organ.main(["--root", str(self.root), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_selftest_passes(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(organ.selftest(), organ.EXIT_CLEAN)

    def test_window_dedupe_and_findings(self):
        code, text, _ = self._run()
        self.assertEqual(code, organ.EXIT_FINDINGS)
        self.assertIn("switch=3", text)                 # t1 (×1, resume copy deduped), t2, t10
        self.assertIn("commands with a switch: 3", text)
        self.assertIn("pinned=1", text)
        self.assertIn("echo=1", text)
        self.assertIn("d--dev-demo=3", text)            # the worktree folds into its workspace
        self.assertIn("gh-as calls (scripts/github/gh-as.sh|.ps1): 1", text)
        self.assertIn("RESULT: 4 finding(s)", text)     # 3 switch + 1 echo token read
        self.assertNotIn("switch=3, login=0, logout=1", text)   # t9 has no timestamp -> out of window

    def test_whole_history_includes_old_and_timeless(self):
        code, text, _ = self._run("--since-hours", "0")
        self.assertEqual(code, organ.EXIT_FINDINGS)
        self.assertIn("switch=4", text)
        self.assertIn("logout=1", text)
        self.assertIn("commands with a switch: 4", text)

    def test_json_shape_and_counts(self):
        code, text, _ = self._run("--json")
        self.assertEqual(code, organ.EXIT_FINDINGS)
        payload = json.loads(text)
        report = payload["report"]
        self.assertEqual(report["by_kind"]["switch"], 3)
        self.assertEqual(report["invocations"]["switch"], 3)
        self.assertEqual(report["commands"], 7)          # t1,t2,t3,t4,t5,t6,t10 in window
        self.assertEqual(report["duplicates"], 1)
        self.assertEqual(report["no_ts"], 1)
        self.assertEqual(report["findings"], 4)
        self.assertEqual(payload["findings"][0].keys(), {
            "kind", "exposure", "ts", "day", "project", "session", "line", "tool"})
        kinds = sorted((f["kind"], f["exposure"]) for f in payload["findings"])
        self.assertEqual(kinds, [("switch", None), ("switch", None), ("switch", None),
                                 ("token", "echo")])

    def test_project_filter_clean_exit_0(self):
        code, text, _ = self._run("--project", "other-workspace")
        self.assertEqual(code, organ.EXIT_CLEAN)
        self.assertIn("RESULT: clean", text)

    def test_no_command_text_and_no_secret_in_any_output(self):
        for extra in ((), ("--json",), ("--since-hours", "0")):
            code, text, err = self._run(*extra)
            self.assertNotIn(self.MARKER, text + err)
            self.assertNotIn(self.SECRET, text + err)
            self.assertNotIn("someone", text + err)
            self.assertNotIn("gh auth switch", text + err)
            self.assertNotIn("gh auth token", text + err)

    def test_missing_target_is_exit_1(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = organ.main(["--root", str(Path(self._tmp.name) / "nope")])
        self.assertEqual(code, organ.EXIT_ERROR)
        self.assertIn("target not found", err.getvalue())

    def test_single_file_mode_on_a_clean_session(self):
        clean = Path(self._tmp.name) / "clean.jsonl"
        clean.write_text(_node(_dt(1), "command", "c1", "Bash", "git status", "uc") + "\n",
                         encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = organ.main(["--file", str(clean)])
        self.assertEqual(code, organ.EXIT_CLEAN)
        self.assertIn("RESULT: clean", out.getvalue())

    def test_incomplete_verdict_when_something_could_not_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            (root / "d--Dev-broken").mkdir(parents=True)
            (root / "d--Dev-broken" / "s.jsonl").write_text(
                '{"type":"assistant","message":{"content":[{"type":"tool_use"\n',
                encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = organ.main(["--root", str(root)])
            self.assertEqual(code, organ.EXIT_INCOMPLETE)
            self.assertIn("RESULT: incomplete", out.getvalue())
            self.assertNotIn("RESULT: clean", out.getvalue())
            # a directory matched by the *.jsonl glob is an unreadable file: same verdict
            (root / "d--Dev-dir.jsonl").mkdir()
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = organ.main(["--root", str(root)])
            self.assertEqual(code, organ.EXIT_INCOMPLETE)
            self.assertIn("1 unreadable file(s)", out.getvalue())
            # findings plus unreadable part: exit 2, and the verdict says lower bound
            (root / "d--Dev-broken" / "ok.jsonl").write_text(
                _node(_dt(1), "command", "t1", "Bash", "gh auth switch --user a", "u1") + "\n",
                encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = organ.main(["--root", str(root)])
            self.assertEqual(code, organ.EXIT_FINDINGS)
            self.assertIn("INCOMPLETE:", out.getvalue())


if __name__ == "__main__":
    unittest.main()