"""Static harness for the daily throwaway-PG e2e check (#5274).

A guard nothing runs is documentation, not a guard (#4348): this suite is pure
stdlib unittest, zero network, zero docker, zero schtask -- it is collected by
the CI static job's `python3 -m unittest discover -s scripts/testing/python`.

It pins the CONTRACTS that make the runner safe to schedule unattended, not a
cosmetic shape:
  * secrets: a per-run random password, the connection string confined to the
    CHILD environment, redaction of the URL from logs/records, and a REFUSAL of
    any operator-supplied --pg-url (throwaway credentials only);
  * the reporting path is the fleet's ONE transport (append_dashboard from
    detect-approval-stalls + the organ's bearer resolution), never a second
    hand-rolled MCP client, and never the bearer in a payload;
  * a green verdict requires at least 10 passed / 0 failed / 0 pending: a suite
    that silently skips again must never read as green;
  * the container is destroyed in `finally`, and migrations/fixture failures
    are `instrument` (exit 2), never green and never a fake test failure;
  * the installer follows the fleet form: pythonw (#4771), wscript+SW_HIDE
    (#4327), RunLevel Limited (no UAC), -WhatIf writes nothing, daily trigger.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

shutil_which = shutil.which

REPO = Path(__file__).resolve().parents[3]
RUNNER = REPO / "scripts" / "scheduling" / "run-pg-e2e-check.py"
INSTALLER = REPO / "scripts" / "scheduling" / "install-pg-e2e-check-schtask.ps1"
FIXTURE = REPO / "scripts" / "scheduling" / "fixtures" / "pg-e2e-conversations.sql"


def load_runner():
    spec = importlib.util.spec_from_file_location("pg_e2e_check", str(RUNNER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunnerContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = RUNNER.read_text(encoding="utf-8")
        cls.mod = load_runner()

    def test_refuses_an_operator_supplied_url(self):
        """#5274 closure criterion: throwaway credentials only. A run against an
        operator database is not this job's contract -- the flag must REFUSE,
        and the refusal must precede any docker/subprocess call."""
        rc = self.mod.main(["--pg-url", "postgres://user:pw@pg.myia.io:5432/unified_store"])
        self.assertEqual(rc, 2)

    def test_pg_url_flag_is_hidden_from_help(self):
        """The refusal is a contract, not an invitation: --pg-url is SUPPRESSed
        from --help so nobody discovers a lever that must not be used."""
        proc = subprocess.run([sys.executable, str(RUNNER), "--help"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("--pg-url", proc.stdout)

    def test_default_port_avoids_observed_windows_exclusion(self):
        # po-2028 excludes 54257–54356; 55432 was exercised with real Docker PG.
        self.assertEqual(self.mod.DEFAULT_PORT, 55432)
        self.assertFalse(54257 <= self.mod.DEFAULT_PORT <= 54356)

    def test_password_is_random_per_run(self):
        self.assertIn("secrets.token_hex", self.text)

    def test_connection_string_only_reaches_the_child_env(self):
        """ROOSYNC_E2E_PG_URL must be set on a COPY of os.environ for vitest,
        never exported to the runner's own environment (a scheduled task's
        environment is visible to every child it spawns afterwards)."""
        self.assertIn('vitest_env = dict(os.environ)', self.text)
        self.assertIn('vitest_env["ROOSYNC_E2E_PG_URL"] = url', self.text)
        self.assertNotIn('os.environ["ROOSYNC_E2E_PG_URL"]', self.text)

    def test_no_report_writes_no_dashboard_call(self):
        self.assertIn("if args.no_report:", self.text)

    def test_container_removed_in_finally(self):
        """The throwaway guarantee is structural: `docker rm -f` sits in the
        finally block, so an exception mid-migration cannot leave a database
        (and its password) running on the seat."""
        self.assertRegex(self.text, r"finally:\s*\n(?:.*\n)*?\s+rm = docker\(\[\"rm\", \"-f\", container\]")

    def test_migrations_retry_only_on_transient_boot_state(self):
        transient = self.mod.is_transient_pg_startup
        for state in ("shutting down", "starting up"):
            self.assertTrue(transient(2, f"FATAL:  the database system is {state}"))
            self.assertTrue(transient(2, f"FATAL: the database system is {state}"))
            self.assertFalse(transient(0, f"FATAL:  the database system is {state}"))
        missing_socket = 'psql: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: No such file or directory'
        self.assertTrue(transient(2, missing_socket))
        self.assertFalse(transient(0, missing_socket))
        self.assertFalse(transient(2, 'connection to server on socket "/other" failed: No such file or directory'))
        self.assertFalse(transient(2, "ERROR: syntax error in migration"))
        self.assertFalse(transient(2, "FATAL: password authentication failed"))
        self.assertIn("for attempt in range(1, 6):", self.text)

    def test_verdict_accepts_growth_and_rejects_missing_or_failed_tests(self):
        classify = self.mod.classify_vitest
        v = {"total": 14, "passed": 14, "failed": 0, "pending": 0, "exit": 0}
        self.assertEqual(classify(v)[0], "green")
        self.assertIn("14/14", classify(v)[1])
        self.assertEqual(classify({**v, "total": 9, "passed": 9})[0], "instrument")
        self.assertEqual(classify({**v, "passed": 13, "failed": 1})[0], "red")
        self.assertEqual(classify({**v, "pending": 1, "passed": 13})[0], "instrument")
        self.assertEqual(classify({**v, "exit": 1})[0], "instrument")
        self.assertEqual(classify({**v, "total": None})[0], "instrument")

    def test_failure_report_preserves_source_line_without_stack(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps({"testResults": [{"name": "lock.test.ts",
                "assertionResults": [{"status": "failed", "title": "lock",
                    "failureMessages": ["AssertionError: expected 0 to be 1\n at lock.test.ts:298:42"]}]}]}))
            rec = self.mod.Recorder(Path(tmp) / "record.json", "img", 55432, "c", "m", datetime.now(timezone.utc))
            self.mod.parse_vitest_report(path, rec)
            failure = rec.data["vitest"]["failures"][0]
            self.assertEqual(failure["line"], 298)
            self.assertEqual(failure["message"], "AssertionError: expected 0 to be 1")

    def _suite_tree(self, root, names, body="process.env.ROOSYNC_E2E_PG"):
        folder = Path(root) / "src" / "services" / "x" / "__tests__"
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            (folder / name).write_text(body, encoding="utf-8")
        return folder

    def test_every_opt_in_suite_is_run_including_new_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._suite_tree(tmp, self.mod.REQUIRED_SUITES + ("added-later.e2e.test.ts",))
            self._suite_tree(tmp, ("no-opt-in.e2e.test.ts",), body="nothing here")
            found = self.mod.discover_suites(Path(tmp))
        names = {f.rsplit("/", 1)[1] for f in found}
        self.assertEqual(names, set(self.mod.REQUIRED_SUITES) | {"added-later.e2e.test.ts"})
        self.assertTrue(all(f.startswith("src/") for f in found), found)

    def test_a_missing_required_suite_is_not_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._suite_tree(tmp, self.mod.REQUIRED_SUITES[1:])
            with self.assertRaisesRegex(RuntimeError, self.mod.REQUIRED_SUITES[0]):
                self.mod.discover_suites(Path(tmp))

    def test_reporting_reuses_the_fleet_transport(self):
        """One transport, not two (#4519): the post MUST go through the shared
        dashboard call and the organ's bearer resolution."""
        for marker in ("detect-approval-stalls.py", "check-degraded-escalations.py",
                       "call_dashboard_tool", "load_organ_env_file", "resolve_proxy_config"):
            self.assertIn(marker, self.text)
        # No hand-rolled MCP client and no header carrying a secret of our own.
        self.assertNotIn("urllib.request.Request", self.text)
        self.assertNotIn("Authorization", self.text)

    def test_author_stamp_refusal_retries_once_same_message_id(self):
        """#5041/#4135, measured 22:59Z: the remote host can REFUSE the seat's
        author stamp. The retry must drop only `author` and keep messageId
        (idempotency), and any OTHER server rejection is a failure, not a post."""
        mod = self.mod

        class FakeStalls:
            def __init__(self, answers):
                self.answers = list(answers)
                self.calls = []

            def call_dashboard_tool(self, arguments, url, bearer, timeout=0.0, client="", return_rejected_text=False):
                self.calls.append(dict(arguments))
                return self.answers.pop(0)

        class FakeOrgan:
            ORGAN_ENV_FILE = None

            @staticmethod
            def resolve_env_file(_):
                return None, "default"

            @staticmethod
            def load_organ_env_file(_p, explicit=False):
                return {"MCP_PROXY_BEARER": "x"}, None

            @staticmethod
            def resolve_proxy_config(_u, _b, _v):
                return "https://example.invalid", "x"

            @staticmethod
            def author_stamp_refused(text):
                return '"author"' in text and "assertable" in text

        base = {"action": "append", "messageId": "m1",
                "author": {"machineId": "m", "workspace": "w"}}

        # Refusal then success -> exactly two calls, same messageId, author dropped.
        stalls = FakeStalls(['Error: Paramètre "author" refusé : ... assertable ...', {"content": []}])
        with unittest.mock.patch.object(mod, "_load_module", side_effect=[stalls, FakeOrgan]):
            _url, _bearer, post = mod.read_report_transport(REPO)
            self.assertTrue(post(base))
        self.assertEqual(len(stalls.calls), 2)
        self.assertNotIn("author", stalls.calls[1])
        self.assertEqual(stalls.calls[0]["messageId"], stalls.calls[1]["messageId"])

        # Any other server rejection -> False, no retry.
        stalls = FakeStalls(['Error: quota exceeded'])
        with unittest.mock.patch.object(mod, "_load_module", side_effect=[stalls, FakeOrgan]):
            _url, _bearer, post = mod.read_report_transport(REPO)
            self.assertFalse(post(base))
        self.assertEqual(len(stalls.calls), 1)

        # Transport failure (None) -> False, no retry, no crash.
        stalls = FakeStalls([None])
        with unittest.mock.patch.object(mod, "_load_module", side_effect=[stalls, FakeOrgan]):
            _url, _bearer, post = mod.read_report_transport(REPO)
            self.assertFalse(post(base))

    def test_redaction_covers_logs_and_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            from datetime import datetime, timezone
            rec = self.mod.Recorder(Path(tmp) / "last-run.json", "img", 54329, "c", "m", datetime.now(timezone.utc))
            rec._secret = "postgres://postgres:SECRET@127.0.0.1:54329/unified_store"
            self.assertNotIn("SECRET", rec.redact("connecting to " + rec._secret))
            rec.data["reason"] = "boom " + rec._secret
            rec.log("failure at " + rec._secret)
            rec.save()
            on_disk = (Path(tmp) / "last-run.json").read_text(encoding="utf-8")
            self.assertNotIn("SECRET", on_disk)
            self.assertNotIn("SECRET", rec.log_path.read_text(encoding="utf-8"))
            self.assertIn("<redacted-pg-url>", on_disk)

    def _run_main_with(self, fake_run, which):
        """main() against a faked docker: returns (exit code, record, log text)."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as repo:
            server = Path(repo) / "mcps" / "internal" / "servers" / "roo-state-manager"
            (server / "node_modules" / "vitest").mkdir(parents=True)
            (server / "node_modules" / "vitest" / "vitest.mjs").write_text("", encoding="utf-8")
            (server / "vitest.config.ci.ts").write_text("", encoding="utf-8")
            out = Path(tmp) / "last-run.json"
            with unittest.mock.patch.object(self.mod.subprocess, "run", fake_run), \
                    unittest.mock.patch.object(self.mod.shutil, "which", lambda *_: which):
                code = self.mod.main(["--no-report", "--out", str(out), "--repo-root", repo])
            logs = "".join(p.read_text(encoding="utf-8") for p in Path(tmp).rglob("*.log"))
            return code, json.loads(out.read_text(encoding="utf-8")), logs

    def test_missing_docker_still_leaves_an_instrument_record(self):
        """`docker rm` in the finally block raises too when docker is missing:
        without its own guard the run died before saving any record."""
        def no_docker(argv, **_kw):
            raise FileNotFoundError("docker")
        code, record, _logs = self._run_main_with(no_docker, None)
        self.assertEqual(code, 2)
        self.assertEqual(record["verdict"], "instrument")
        self.assertIn("docker CLI not on PATH", record["reason"])

    def test_docker_run_timeout_does_not_publish_the_password(self):
        """The timeout reason quotes the docker argument list, where the
        password stands alone, outside any URL."""
        seen = []

        def slow_docker(argv, **_kw):
            if argv[1] == "run":
                seen.extend(a.split("=", 1)[1] for a in argv if a.startswith("POSTGRES_PASSWORD="))
                raise subprocess.TimeoutExpired(argv, 120)
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        code, record, logs = self._run_main_with(slow_docker, "docker")
        self.assertEqual(code, 2)
        self.assertEqual(len(seen), 1)
        self.assertNotIn(seen[0], json.dumps(record) + logs)
        self.assertIn("<redacted-pg-password>", record["reason"])

    def test_record_is_written_atomically(self):
        self.assertIn("os.replace", self.text)

    def test_no_hardcoded_credential_or_prod_host_in_the_runner(self):
        self.assertNotIn("pg.myia.io:5432", self.text)
        # No literal user:pw@ URL. The only postgres:// literal in the runner
        # must be the TEMPLATE whose password is a format placeholder.
        literals = re.findall(r'postgres://[^\s"\']+', self.text)
        self.assertTrue(literals, "the runner must build exactly one URL template")
        for lit in literals:
            self.assertIn("%s@", lit, "password must be a placeholder, never a literal: %s" % lit)
            self.assertNotIn("myia.io", lit)


class InstallerContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = INSTALLER.read_text(encoding="utf-8")

    def test_hidden_launcher_form(self):
        """#4771 + #4327: pythonw next to python.exe, wscript + Run(...,0,True)
        so no conhost window flashes at every tick."""
        self.assertIn("pythonw.exe", self.text)
        self.assertIn("wscript.exe", self.text)
        self.assertIn('Run("$vbsCmd", 0, True)', self.text)

    def test_no_elevation(self):
        self.assertIn("RunLevel Limited", self.text)
        self.assertIn("LogonType Interactive", self.text)
        self.assertNotIn("RunLevel Highest", self.text)

    def test_dry_run_is_a_real_shouldprocess(self):
        self.assertIn("SupportsShouldProcess = $true", self.text)
        self.assertIn("$PSCmdlet.ShouldProcess($taskName", self.text)

    def test_daily_trigger(self):
        self.assertIn("New-ScheduledTaskTrigger -Daily", self.text)

    def test_no_overlap_and_a_time_limit(self):
        self.assertIn("MultipleInstances IgnoreNew", self.text)
        self.assertIn("ExecutionTimeLimit", self.text)

    def test_vbs_written_without_bom(self):
        self.assertIn("New-Object System.Text.UTF8Encoding($false)", self.text)

    def test_installer_executes_on_this_seat(self):
        """Beyond parsing: run the REAL installer end-to-end on a THROWAWAY task
        name (a private copy of the script in a temp dir, so no seat task named
        roo-pg-e2e-check is ever created), then prove idempotent re-register,
        then uninstall. Windows only; skipped elsewhere."""
        if os.name != "nt" or not shutil_which("powershell.exe"):
            self.skipTest("Windows-only scheduled-task execution")
        import shutil as _sh
        with tempfile.TemporaryDirectory() as tmp:
            # The installer resolves its runner/fixture next to itself; give the
            # copy the real files so preflight passes.
            sched = Path(tmp) / "scripts" / "scheduling"
            (sched / "fixtures").mkdir(parents=True)
            copy = sched / INSTALLER.name
            text = INSTALLER.read_text(encoding="utf-8").replace("$taskName = 'roo-pg-e2e-check'",
                                                                 "$taskName = 'roo-pg-e2e-check-UNITTEST'")
            self.assertNotEqual(text, INSTALLER.read_text(encoding="utf-8"))
            copy.write_text(text, encoding="utf-8")
            _sh.copy(RUNNER, sched / RUNNER.name)
            _sh.copy(FIXTURE, sched / "fixtures" / FIXTURE.name)
            launcher_dir = Path(tmp) / "launchers"

            def run(*extra):
                return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                       "-File", str(copy), "-LauncherDir", str(launcher_dir), *extra],
                                      capture_output=True, text=True, timeout=180)

            dry = run("-WhatIf")
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertFalse((launcher_dir / "roo-pg-e2e-check-UNITTEST.vbs").exists(),
                             "-WhatIf must write no VBS")
            real = run()
            self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
            vbs = launcher_dir / "roo-pg-e2e-check-UNITTEST.vbs"
            self.assertTrue(vbs.exists())
            self.assertNotIn(b"\xef\xbb\xbf", vbs.read_bytes()[:3], "VBS must be written without BOM")
            again = run()
            self.assertEqual(again.returncode, 0, "re-register must be idempotent: " + again.stdout + again.stderr)
            gone = run("-Uninstall")
            self.assertEqual(gone.returncode, 0, gone.stdout + gone.stderr)
            check = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                    "if (Get-ScheduledTask -TaskName roo-pg-e2e-check-UNITTEST -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"],
                                   capture_output=True, timeout=120)
            self.assertEqual(check.returncode, 0, "the throwaway task must be gone after -Uninstall")

    def test_ps51_parse(self):
        """Parse under Windows PowerShell 5.1 when available (CI ubuntu has
        pwsh only; the guard degrades to a parse under the current engine)."""
        import shutil
        candidates = ["powershell.exe"] if os.name == "nt" else ["pwsh", "powershell"]
        exe = next((c for c in candidates if shutil.which(c)), None)
        if exe is None:
            self.skipTest("no PowerShell engine on this runner")
        cmd = [exe, "-NoProfile", "-Command",
               "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e); if (@($e).Count -gt 0) { $e | ForEach-Object { $_.Message }; exit 1 }" % str(INSTALLER)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class FixtureContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = FIXTURE.read_text(encoding="utf-8")

    def test_counts_match_the_date_window_suite(self):
        """5 200 rows in 08/2026 + 300 rows in 05/2026 = 5 500: the cap (5 000)
        is spent on August rows, so a May window is only reachable if the WHERE
        precedes the LIMIT (#2428)."""
        self.assertIn("generate_series(1, 5200)", self.text)
        self.assertIn("generate_series(1, 300)", self.text)
        self.assertIn("2026-08-01", self.text)
        self.assertIn("2026-05-01", self.text)

    def test_ids_are_prefixed_and_deterministic(self):
        self.assertIn("pg-e2e-new-", self.text)
        self.assertIn("pg-e2e-old-", self.text)
        self.assertNotIn("now()", self.text.lower())


if __name__ == "__main__":
    unittest.main()
