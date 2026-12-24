#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Daily throwaway-PostgreSQL run of the opt-in PG e2e suites (#5274 (a)).

Nothing anywhere set the opt-in: CI skips these suites by design (no PG,
default-deny #4131) and no scheduled job ran them, so the defect class they
catch -- a class-42 error on a real PG making every pinned write count as a
database outage and cutting `append` too (web2 R2 on ms#2097, #5168) -- could
come back silently. Measured 2026-12-14: `grep -rn ROOSYNC_E2E_PG` over
.github/workflows/ and scripts/scheduling/ of BOTH repos = 0 hit; outside
node_modules/build the variable then existed in three test files only.

The production PG lives on ai-01 (pg.myia.io, unified-store-ops-runbook.md).
This run NEVER touches it: the suites run against an EPHEMERAL container that
this script creates and always destroys:

    docker run --rm (random password, 127.0.0.1 binding only)
      -> apply every migrations/*.sql in order (psql inside the container)
      -> load the synthetic conversations fixture (fixtures/*.sql)
      -> vitest run --config vitest.config.ci.ts on EVERY opt-in suite, with
         ROOSYNC_E2E_PG=1 and ROOSYNC_E2E_PG_URL=<the ephemeral URL>
      -> destroy the container in `finally`, ALWAYS
      -> atomically overwrite ONE record (default
         <profile>/.roo-state-manager/pg-e2e/last-run.json)
      -> post ONE [INFO]/[WARN] line on the seat's workspace dashboard.

WHY A FIXTURE, AND WHAT IT PROVES. Two suites only need the schema (002 for
the pinned blocks, 009 for the locks). The date-window suite is NOT
schema-only: it asserts a May-2026 window returns rows and that an unfiltered
call is capped at exactly DEFAULT_PG_LIST_LIMIT (5 000). Against an empty PG
it fails 0/2 by construction -- measured 14/12 ("expected 0 to be greater
than 0", "expected +0 to be 5000"). The fixture inserts 5 500 synthetic
conversations (5 200 in 08/2026, 300 in 05/2026, ids prefixed pg-e2e-), so the
window is served from rows OLDER than the 5 000 newest: exactly the #2428
bite. It does not reproduce the production corpus and does not need to.

WHICH SUITES. Every `__tests__/*.e2e.test.ts` under src/ that reads
ROOSYNC_E2E_PG is run: a hand-written list missed the suites added after it
(dedup, ms#2232; census index, #5382), which nothing else replays. The names
in REQUIRED_SUITES are a floor -- one of them missing is `instrument`, so a
renamed suite or a broken search cannot shrink the run in silence.

THROWAWAY CREDENTIALS ONLY (#5274 closure criterion). The password is drawn
from secrets.token_hex per run, never logged, never written to disk; the
connection string lives only in the child process environment and is redacted
from every logged line. No seat .env ever gains ROOSYNC_E2E_PG_URL, and the
runner refuses --pg-url: it never tests against an operator-supplied database.
If ai-01 wants the same suites against production, that is her own run, not
this job's contract.

REPORTING = THE FLEET'S ONE DASHBOARD TRANSPORT. The post goes through
detect-approval-stalls.py:append_dashboard (shared with the degraded-escalation
organ, #4519) and the bearer resolution through check-degraded-escalations.py
(load_organ_env_file + resolve_proxy_config, #4672/#4901): same JSON-RPC
handshake, same isError reading, same seat env file (~/.roo-state-manager/
stall-detector.env) -- no second transport to drift, no secret harvested by
hand, nothing printed. The post is best-effort: its failure degrades the run
to exit 3 but never masks the recorded verdict.

EXIT CODES (also the record's `exit` field):
    0  green      -- all tests passed, with at least 10 tests and no skips;
    1  red        -- the suites ran and at least one test FAILED (a finding);
    2  instrument -- docker/PG/migrations/fixture/startup failed: nothing was
                     measured (never reported as green, nor as a test failure);
    3  reporting  -- the verdict could not be posted; the local record stands.

usage: python -X utf8 scripts/scheduling/run-pg-e2e-check.py [--no-report]
PS 5.1 needs no part of this: the scheduled task runs pythonw.exe (#4771).
Install from the MAIN checkout, never a throwaway worktree.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

if sys.stdout is not None:
    try:  # cp1252 console: never die on an accent in an assertion title
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ISSUE = "roo-extensions#5274"
DEFAULT_IMAGE = "pgvector/pgvector:pg16"
# 54329 falls in the Windows excluded TCP range observed on po-2028.
DEFAULT_PORT = 55432
MINIMUM_TOTAL = 10
FIXTURE_ROWS = 5500
OPT_IN_MARKER = "ROOSYNC_E2E_PG"
REQUIRED_SUITES = (
    "dashboard-lock-store.e2e.test.ts",
    "pg-list-conversations-date.e2e.test.ts",
    "roosync-dashboard-census-index.e2e.test.ts",
    "roosync-dashboard-dedup.e2e.test.ts",
    "roosync-dashboard-pinned.e2e.test.ts",
)


def discover_suites(server: Path) -> list:
    """Paths (relative to `server`) of every e2e suite behind the PG opt-in."""
    found = sorted(p for p in (server / "src").glob("**/__tests__/*.e2e.test.ts")
                   if OPT_IN_MARKER in p.read_text(encoding="utf-8", errors="replace"))
    missing = sorted(set(REQUIRED_SUITES) - {p.name for p in found})
    if missing:
        raise RuntimeError("required PG suite(s) not found: %s" % ", ".join(missing))
    return [p.relative_to(server).as_posix() for p in found]


def _load_module(name: str, path: Path):
    """Load a dash-named sibling script as a module (the fleet's own pattern:
    check-degraded-escalations.py does exactly this for detect-approval-stalls).
    NEVER import these by filename convention tricks; importlib only."""
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Recorder:
    """One atomic record per run + one append-only log. No secret ever lands in
    either: the record holds counts, durations, verdicts and assertion titles,
    never a connection string, a password, a bearer, or raw process output."""

    def __init__(self, out_path: Path, image: str, port: int, container: str, machine: str, started: datetime):
        self.machine = machine
        self.out_path = out_path
        self.log_dir = out_path.parent / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / ("pg-e2e-%s.log" % started.strftime("%Y%m%dT%H%M%SZ"))
        self.data = {
            "schema": 1,
            "issue": ISSUE,
            "machine": machine,
            "started_at": started.isoformat().replace("+00:00", "Z"),
            "duration_ms": 0,
            "image": image,
            "port": port,
            "container": container,
            "migrations": {"applied": 0, "failed": []},
            "fixture_rows": None,
            "vitest": {"exit": None, "total": None, "passed": None, "failed": None,
                       "pending": None, "files": [], "failures": []},
            "verdict": "instrument",
            "reason": "",
            "exit": 2,
            "dashboard": {"posted": False, "error": None},
            "log": str(self.log_path),
        }
        self._t0 = time.monotonic()
        self._secret = ""
        self._password = ""

    def redact(self, text) -> str:
        s = str(text)
        if self._secret:
            s = s.replace(self._secret, "<redacted-pg-url>")
        # The password also travels alone, in the `docker run -e` argument: a
        # timeout prints that argument list, which holds no URL to redact.
        if self._password:
            s = s.replace(self._password, "<redacted-pg-password>")
        return s

    def log(self, line: str) -> None:
        line = self.redact(line)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (stamp, line))
        print(line, flush=True)

    def save(self) -> None:
        self.data["duration_ms"] = int((time.monotonic() - self._t0) * 1000)
        self.data["log"] = str(self.log_path)
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        # Redaction at the SERIALIZATION boundary, not only at log time: any
        # field written by any future code path (a reason, an assertion title,
        # a stderr tail) is scrubbed before it can reach the record on disk.
        payload = self.redact(json.dumps(self.data, ensure_ascii=False, indent=2))
        tmp = self.out_path.with_name(self.out_path.name + ".tmp-%d" % os.getpid())
        tmp.write_text(payload, encoding="utf-8")
        os.replace(str(tmp), str(self.out_path))


def docker(args, *, stdin_path: Path | None = None, env=None, timeout=180):
    """One docker call with an argument LIST (no shell re-parses the password or
    the paths) and stdin from a FILE. Under Git Bash a heredoc piped into
    `docker exec -i` delivered nothing (measured c.277: fixture 0 rows); a
    redirected file works from both shells and from pythonw."""
    stdin = None
    if stdin_path is not None:
        stdin = open(stdin_path, "rb")
    try:
        proc = subprocess.run(["docker"] + list(args), stdin=stdin,
                              capture_output=True, timeout=timeout, env=env)
    finally:
        if stdin is not None:
            stdin.close()
    return proc


def decode(b) -> str:
    return (b or b"").decode("utf-8", "replace")


def read_report_transport(repo_root: Path):
    """The fleet's dashboard transport and bearer resolution, reused as modules.

    Returns (url, bearer, append_callable) or (None, reason, None) when the seat
    holds no readable bearer -- fail-closed: the verdict stays local, no second
    credential is invented, nothing is read from another machine's store.
    """
    diag = repo_root / "scripts" / "diagnostic"
    try:
        stalls = _load_module("pg_e2e_stalls", diag / "detect-approval-stalls.py")
        organ = _load_module("pg_e2e_organ", diag / "check-degraded-escalations.py")
    except Exception as exc:  # noqa: BLE001 -- reporting must never kill the run
        return None, "dashboard transport modules not loadable: %s" % type(exc).__name__, None
    path, source = organ.resolve_env_file(None)
    values, warning = organ.load_organ_env_file(path, explicit=(source in ("cli", "pointer")))
    if warning:
        print("WARNING: %s" % warning, file=sys.stderr)
    url, bearer = organ.resolve_proxy_config(None, None, values)
    if not bearer:
        return None, "no MCP_PROXY_BEARER reachable (process env or %s)" % path, None

    def post(arguments):
        """One append, with the seat stamped as author (#5041). The remote RSM
        host may refuse that stamp (ROOSYNC_TRUSTED_CALLER_IDS, #4135 -- measured
        22:59Z from this seat): the organ's own fallback applies -- ONE retry
        without `author`, SAME messageId (idempotent, so no double line), and
        the refusal text is never mistaken for a delivery."""
        result = stalls.call_dashboard_tool(arguments, url, bearer, timeout=60.0,
                                            client="pg-e2e-check", return_rejected_text=True)
        if isinstance(result, str):
            if not (arguments.get("author") and organ.author_stamp_refused(result)):
                return False
            retry = {k: v for k, v in arguments.items() if k != "author"}
            result = stalls.call_dashboard_tool(retry, url, bearer, timeout=60.0,
                                                client="pg-e2e-check", return_rejected_text=True)
            if isinstance(result, str):
                return False
        return result is not None

    return url, bearer, post


def build_note(record) -> str:
    v = record["vitest"]
    failures = record["vitest"]["failures"]
    fail_names = ""
    if failures:
        fail_names = " | echecs: " + " ; ".join(f["title"][:80] for f in failures[:5])
    return (
        "[PG-E2E #5274] siege=%s verdict=%s exit=%s | tests total=%s passed=%s failed=%s "
        "| migrations=%s fixture=%s | duree=%.1fs image=%s | record=%s | %s%s"
        % (record["machine"], record["verdict"], record["exit"], v["total"], v["passed"], v["failed"],
           record["migrations"]["applied"], record["fixture_rows"],
           record["duration_ms"] / 1000.0, record["image"], record["out_path"],
           record["reason"], fail_names)
    )


def parse_vitest_report(path: Path, recorder: Recorder) -> None:
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    v = recorder.data["vitest"]
    v["total"] = report.get("numTotalTests")
    v["passed"] = report.get("numPassedTests")
    v["failed"] = report.get("numFailedTests")
    v["pending"] = report.get("numPendingTests")
    for f in report.get("testResults", []):
        short = os.path.basename(f.get("name", ""))
        assertions = f.get("assertionResults", [])
        v["files"].append({"file": short, "status": f.get("status"), "tests": len(assertions)})
        for a in assertions:
            if a.get("status") == "failed":
                messages = a.get("failureMessages") or [""]
                first = recorder.redact(str(messages[0])).splitlines()
                location = re.search(re.escape(short) + r":(\d+):(\d+)", "\n".join(first))
                v["failures"].append({"file": short, "title": a.get("title"),
                                      "message": first[0][:300] if first else "",
                                      "line": int(location.group(1)) if location else None})


def is_transient_pg_startup(returncode, output):
    return returncode != 0 and (
        ("FATAL:" in output and any(state in output for state in ("shutting down", "starting up")))
        or ('connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: No such file or directory' in output)
    )


def classify_vitest(v, minimum=MINIMUM_TOTAL):
    """Classify a measured tally without treating skips or runner errors as green."""
    total, passed, failed, pending = (v.get(k) for k in ("total", "passed", "failed", "pending"))
    if isinstance(failed, int) and failed > 0:
        return "red", f"{failed} test(s) FAILED on a real PostgreSQL", 1
    if (all(type(x) is int for x in (total, passed, failed, pending))
            and total >= minimum and passed == total and failed == 0 and pending == 0
            and v.get("exit") == 0):
        return "green", f"{passed}/{total} tests passed against an ephemeral PG", 0
    return "instrument", (f"unexpected tally: total={total} passed={passed} failed={failed} "
                          f"pending={pending} exit={v.get('exit')} (minimum {minimum}, no skip tolerated)"), 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Daily throwaway-PG run of the opt-in e2e suites (#5274).")
    # git dir of a worktree: <main>/.git/worktrees/<name> -- parents[2] = main checkout
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--out", default=str(Path.home() / ".roo-state-manager" / "pg-e2e" / "last-run.json"))
    ap.add_argument("--image", default=DEFAULT_IMAGE)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-report", action="store_true", help="Write the record only, post nothing.")
    ap.add_argument("--keep-container", action="store_true",
                    help="Debug only: leave the container running. The password is printed to the console, NEVER recorded.")
    ap.add_argument("--expected-total", type=int, default=MINIMUM_TOTAL,
                    help="Minimum number of tests (default 10); skips are never green.")
    ap.add_argument("--pg-url", default=None, help=argparse.SUPPRESS)  # refused on purpose, see below
    args = ap.parse_args(argv)
    if args.expected_total < MINIMUM_TOTAL:
        ap.error(f"--expected-total must be at least {MINIMUM_TOTAL}")

    if args.pg_url:
        # Throwaway credentials only: this job never points at a real database.
        print("REFUSED: --pg-url is not accepted. The suites run against an "
              "ephemeral container only (#5274).", file=sys.stderr)
        return 2

    repo_root = Path(args.repo_root).resolve()
    server = repo_root / "mcps" / "internal" / "servers" / "roo-state-manager"
    fixture = Path(__file__).resolve().parent / "fixtures" / "pg-e2e-conversations.sql"
    out_path = Path(args.out)
    machine = (os.environ.get("COMPUTERNAME") or platform.node() or "unknown").lower()
    started = datetime.now(timezone.utc)
    container = "roo-pg-e2e-%d" % os.getpid()
    rec = Recorder(out_path, args.image, args.port, container, machine, started)
    rec.data["out_path"] = str(out_path)
    password = ""
    exit_code = 2
    vitest_env = None

    rec.log("[pg-e2e] start image=%s port=%d container=%s machine=%s" % (args.image, args.port, container, machine))
    try:
        for p, label in ((server, "server dir"), (fixture, "fixture"),
                         (server / "vitest.config.ci.ts", "vitest ci config"),
                         (server / "node_modules" / "vitest" / "vitest.mjs", "vitest entry (run npm ci in mcps/internal first)")):
            if not p.exists():
                raise RuntimeError("missing prerequisite: %s (%s)" % (p, label))
        if not 1024 <= args.port <= 65535:
            raise RuntimeError("invalid --port %d" % args.port)
        if shutil.which("docker") is None:
            raise RuntimeError("docker CLI not on PATH")
        img = docker(["image", "inspect", args.image, "--format", "{{.Id}}"])
        if img.returncode != 0:
            raise RuntimeError("image not available locally: %s (no silent pull: pin the image on the seat first)" % args.image)

        password = secrets.token_hex(18)
        url = "postgres://postgres:%s@127.0.0.1:%d/unified_store" % (password, args.port)
        rec._secret = url
        rec._password = password
        vitest_env = dict(os.environ)
        vitest_env["ROOSYNC_E2E_PG"] = "1"
        vitest_env["ROOSYNC_E2E_PG_URL"] = url
        run = docker(["run", "-d", "--rm", "--name", container,
                      "-e", "POSTGRES_PASSWORD=" + password, "-e", "POSTGRES_DB=unified_store",
                      "-p", "127.0.0.1:%d:5432" % args.port, args.image], timeout=120)
        if run.returncode != 0:
            raise RuntimeError("docker run failed: %s" % rec.redact(decode(run.stdout) + decode(run.stderr)).strip())
        rec.log("[pg-e2e] container started (password generated in memory, never logged)")

        ready = False
        for _ in range(60):
            probe = docker(["exec", container, "pg_isready", "-U", "postgres", "-q"], timeout=30)
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(1)
        if not ready:
            raise RuntimeError("PostgreSQL never became ready within 60 s")
        # pg_isready answers during the initdb-driven restart window too:
        # measured 23:03Z -- ready OK, then migration 001 died on "FATAL: the
        # database system is shutting down" 5 s in; "starting up" was also
        # observed. Migrations retry on these transient FATAL failures; a SQL
        # error is NEVER retried (that is a finding, not a boot race).
        rec.log("[pg-e2e] pg_isready OK")

        migrations = sorted((server / "migrations").glob("*.sql"), key=lambda p: p.name)
        if not migrations:
            raise RuntimeError("no migrations found under %s" % (server / "migrations"))
        for m in migrations:
            for attempt in range(1, 6):
                r = docker(["exec", "-i", container, "psql", "-U", "postgres", "-d", "unified_store",
                            "-v", "ON_ERROR_STOP=1", "-q"], stdin_path=m)
                combined = rec.redact(decode(r.stdout) + decode(r.stderr))
                if r.returncode == 0:
                    break
                transient = is_transient_pg_startup(r.returncode, combined)
                if not transient or attempt == 5:
                    rec.data["migrations"]["failed"].append(m.name)
                    raise RuntimeError("migration %s failed: %s" % (m.name, combined.strip()))
                rec.log("[pg-e2e] migration %s: transient startup state, retry %d/5" % (m.name, attempt))
                time.sleep(3)
            rec.data["migrations"]["applied"] += 1
        rec.log("[pg-e2e] %d migrations applied, 0 failed" % rec.data["migrations"]["applied"])

        fx = docker(["exec", "-i", container, "psql", "-U", "postgres", "-d", "unified_store",
                     "-v", "ON_ERROR_STOP=1", "-q"], stdin_path=fixture)
        if fx.returncode != 0:
            raise RuntimeError("fixture failed: %s" % rec.redact(decode(fx.stdout) + decode(fx.stderr)).strip())
        cnt = docker(["exec", container, "psql", "-U", "postgres", "-d", "unified_store",
                      "-Atc", "SELECT count(*) FROM conversations"])
        try:
            rec.data["fixture_rows"] = int(decode(cnt.stdout).strip())
        except ValueError:
            raise RuntimeError("fixture row count unreadable: %r" % decode(cnt.stdout)[:120])
        if rec.data["fixture_rows"] != FIXTURE_ROWS:
            raise RuntimeError("fixture row count unexpected: %s (expected %d)" % (rec.data["fixture_rows"], FIXTURE_ROWS))
        rec.log("[pg-e2e] fixture rows = %d" % rec.data["fixture_rows"])

        suites = discover_suites(server)
        rec.log("[pg-e2e] vitest run (%d suites, ci config)" % len(suites))
        with tempfile.TemporaryDirectory(prefix="pg-e2e-") as tmpdir:
            report_path = Path(tmpdir) / "vitest-report.json"
            proc = subprocess.run(
                ["node", "node_modules/vitest/vitest.mjs", "run", "--config", "vitest.config.ci.ts",
                 *suites, "--reporter=json", "--outputFile=" + str(report_path)],
                cwd=str(server), env=vitest_env, capture_output=True, timeout=900)
            rec.data["vitest"]["exit"] = proc.returncode
            out_text = rec.redact(decode(proc.stdout) + decode(proc.stderr))
            if proc.returncode != 0 or not report_path.exists():
                rec.log(out_text[-4000:])
            if not report_path.exists():
                raise RuntimeError("vitest produced no JSON report (exit=%s)" % proc.returncode)
            parse_vitest_report(report_path, rec)

        v = rec.data["vitest"]
        rec.data["verdict"], rec.data["reason"], exit_code = classify_vitest(v, args.expected_total)
        rec.log("[pg-e2e] verdict=%s total=%s passed=%s failed=%s pending=%s"
                % (rec.data["verdict"], v["total"], v["passed"], v["failed"], v["pending"]))
    except subprocess.TimeoutExpired as exc:
        rec.data["reason"] = "timeout: %s" % rec.redact(str(exc.cmd if isinstance(exc.cmd, str) else " ".join(map(str, exc.cmd or []))))
        rec.log("[pg-e2e] INSTRUMENT TIMEOUT: %s" % rec.data["reason"])
        exit_code = 2
    except Exception as exc:  # noqa: BLE001 -- the record is the product, never a traceback alone
        rec.data["verdict"] = "instrument"
        rec.data["reason"] = rec.redact("%s: %s" % (type(exc).__name__, exc))[:600]
        rec.log("[pg-e2e] INSTRUMENT FAILURE: %s" % rec.data["reason"])
        exit_code = 2
    finally:
        if args.keep_container and password:
            print("KeepContainer: %s left running; password = %s" % (container, password))
        else:
            try:
                rm = docker(["rm", "-f", container], timeout=120)
                rec.log("[pg-e2e] container removed (docker rm exit=%s)" % rm.returncode)
            except (OSError, subprocess.SubprocessError) as exc:
                # Docker missing or stuck: the record below must still be saved.
                rec.log("[pg-e2e] container NOT removed: docker rm raised %s" % type(exc).__name__)
        rec.data["exit"] = exit_code
        rec.save()

    # --- report (best-effort, never masks the verdict) -------------------------
    if args.no_report:
        rec.data["dashboard"] = {"posted": False, "error": "no-report"}
    else:
        url, bearer_or_reason, post = read_report_transport(repo_root)
        if post is None:
            rec.data["dashboard"] = {"posted": False, "error": bearer_or_reason}
        else:
            tag = "INFO" if rec.data["exit"] == 0 else "WARN"
            workspace = repo_root.name  # a worktree is not a workspace (#4122)
            if (repo_root / ".git").is_file():
                # .git file -> gitdir: <main>/.git/worktrees/<name>; the main
                # checkout's name is the workspace, not the worktree's.
                try:
                    gitdir = (repo_root / ".git").read_text(encoding="utf-8", errors="replace").split(":", 1)[1].strip()
                    main_root = Path(gitdir).resolve().parents[2]
                    if main_root.name:
                        workspace = main_root.name
                except Exception:  # noqa: BLE001
                    pass
            arguments = {"action": "append", "type": "workspace", "workspace": workspace,
                         "tags": [tag, "pg-e2e"], "content": build_note(rec.data),
                         # #5041: without an explicit author the append is
                         # stamped by the HOST that serves the call (measured
                         # 22:57Z: a post made from po-2028 appeared as
                         # myia-ai-01|roo-extensions). Stamp the seat, keep
                         # the body self-describing.
                         "author": {"machineId": machine, "workspace": workspace},
                         "messageId": "pg-e2e-%s-%s" % (machine, started.strftime("%Y%m%d"))}
            ok = post(arguments)
            rec.data["dashboard"] = {"posted": bool(ok), "error": None if ok else "append failed or rejected (see stderr)"}
            if not ok and rec.data["exit"] == 0:
                rec.data["exit"] = 3
                rec.data["reason"] += " | verdict green but the dashboard report failed"
                exit_code = 3
    rec.save()
    print("")
    print(build_note(rec.data))
    print("record: %s" % out_path)
    return rec.data["exit"]


if __name__ == "__main__":
    sys.exit(main())
