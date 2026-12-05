#!/usr/bin/env python3
"""Tests for check-gh-seat-identity.py (#4150, option b).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up. Everything runs against a fake ``gh``
patched on the organ's single seam: no network, no token, nothing written
outside a temp dir.
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "diagnostic", "check-gh-seat-identity.py",
)
_SPEC = importlib.util.spec_from_file_location("check_gh_seat_identity", _SCRIPT)
organ = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(organ)

NOW_ISO = "2026-12-04T22:59:49Z"
REPO_A = "jsboige/roo-extensions"
REPO_B = "jsboige/jsboige-mcp-servers"

CORE_HEADERS = {
    "X-RateLimit-Limit": "5000",
    "X-RateLimit-Remaining": "735",
    "X-RateLimit-Used": "4265",
    "X-RateLimit-Resource": "core",
    "X-RateLimit-Reset": "1796425986",
}
GRAPHQL_HEADERS = {
    "X-RateLimit-Limit": "5000",
    "X-RateLimit-Remaining": "4387",
    "X-RateLimit-Used": "613",
    "X-RateLimit-Resource": "graphql",
    "X-RateLimit-Reset": "1796427150",
}

RATE_LIMITED_HEADERS = dict(CORE_HEADERS, **{"X-RateLimit-Remaining": "0", "X-RateLimit-Used": "5000"})

_REASONS = {200: "OK", 403: "Forbidden", 404: "Not Found", 500: "Internal Server Error"}


def _write(login, push=True, admin=False):
    return {"login": login, "permissions": {"pull": True, "push": push, "admin": admin}}


def _collab(login):
    """A read-only collaborator: invited, but `push` is false."""
    return {"login": login, "permissions": {"pull": True, "push": False, "admin": False}}


class FakeGh:
    """Answers the three shapes of `gh` the organ calls, and records them all."""

    def __init__(self, identity="jsboige", accounts=None, holders=None, apps=(),
                 core=None, graphql=None, identity_rc=0, unrunnable=False, app_errors=()):
        self.identity = identity
        self.identity_rc = identity_rc
        self.accounts = dict(accounts or {})
        self.holders = dict(holders or {})
        self.apps = set(apps)
        self.app_errors = set(app_errors)
        self.core = core if core is not None else CORE_HEADERS
        self.graphql = graphql if graphql is not None else GRAPHQL_HEADERS
        self.unrunnable = unrunnable
        self.calls = []

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _raw(status, headers, body):
        lines = ["HTTP/2.0 %d %s" % (status, _REASONS[status])]
        for key, value in headers.items():
            lines.append("%s: %s" % (key, value))
        lines.append("")
        lines.append(body)
        err = "" if status < 400 else "gh: %s (HTTP %d)" % (_REASONS[status], status)
        return (1 if status >= 400 else 0), "\n".join(lines), err

    def _get(self, path):
        if path.startswith("users/"):
            login = path[len("users/"):]
            answer = self.accounts.get(login)
            if answer == "error":
                return self._raw(500, self.core, '{"message":"Server Error"}')
            if answer == "ratelimited":
                return self._raw(403, RATE_LIMITED_HEADERS,
                                 '{"message":"API rate limit exceeded"}')
            if answer is None:
                return self._raw(404, self.core, '{"message":"Not Found"}')
            return self._raw(200, self.core, '{"login":"%s"}' % login)
        if "/collaborators?" in path:
            repo = path.split("/collaborators?")[0][len("repos/"):]
            page = int(path.rsplit("page=", 1)[1])
            listing = self.holders.get(repo)
            if listing is None:
                return self._raw(403, self.core, '{"message":"Must have push access"}')
            chunk = listing[(page - 1) * organ.PER_PAGE: page * organ.PER_PAGE]
            return self._raw(200, self.core, json.dumps(chunk))
        if path.startswith("apps/"):
            slug = path[len("apps/"):]
            if slug in self.app_errors:
                return self._raw(403, RATE_LIMITED_HEADERS,
                                 '{"message":"API rate limit exceeded"}')
            status = 200 if slug in self.apps else 404
            return self._raw(status, self.core, '{"slug":"%s"}' % slug)
        raise AssertionError("unexpected path %r" % path)

    # -- the seam ---------------------------------------------------------

    def __call__(self, args):
        args = list(args)
        self.calls.append(args)
        if self.unrunnable:
            return organ.GH_UNRUNNABLE, "", "gh could not be launched: not found"
        if args[:3] == ["api", "user", "--jq"]:
            if self.identity_rc != 0:
                return 1, "", "gh: To get started with GitHub CLI, run: gh auth login"
            return 0, self.identity + "\n", ""
        if args[:2] == ["api", "graphql"]:
            code, out, err = self._raw(
                self.graphql.get("status", 200), self.graphql, '{"data":{"viewer":{}}}'
            )
            self.graphql.pop("status", None)
            return code, out, err
        if args[:2] == ["api", "-i"]:
            return self._get(args[2])
        raise AssertionError("unexpected gh call %r" % args)

    # -- assertions helpers -----------------------------------------------

    def paths(self):
        return [call[2] for call in self.calls if call[:2] == ["api", "-i"]]

    def graphql_calls(self):
        return [call for call in self.calls if call[:2] == ["api", "graphql"]]


class _Case(unittest.TestCase):
    """Common harness: temp manifest, patched seam and COMPUTERNAME."""

    COMPUTERNAME = "MYIA-PO-2023"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.manifest = os.path.join(self.root, "fleet-manifest.json")

    def tearDown(self):
        self._tmp.cleanup()

    def _write_manifest(self, names):
        with open(self.manifest, "w", encoding="utf-8") as handle:
            json.dump({"machines": {name: {} for name in names}}, handle)

    def _run(self, fake, *extra, computername=None, hostname="ci-runner"):
        out, err = io.StringIO(), io.StringIO()
        env = {"COMPUTERNAME": self.COMPUTERNAME if computername is None else computername}
        with mock.patch.object(organ, "gh_exec", fake), \
                mock.patch.dict(os.environ, env), \
                mock.patch.object(organ.socket, "gethostname", return_value=hostname), \
                redirect_stdout(out), redirect_stderr(err):
            code = organ.main(["--now", NOW_ISO, *extra])
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def _row(out, seat):
        """The table row of one seat, split in columns."""
        for line in out.splitlines():
            if line.startswith(seat + " "):
                return line.split()
        raise AssertionError("no row for %s in:\n%s" % (seat, out))


class LocalSeatTest(_Case):

    def test_own_account_with_rights_is_ready_exit_0(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 0)
        self.assertEqual(self._row(out, "myia-po-2023")[1:],
                         ["existe", "2/2", "absent", "propre", "pret"])

    def test_signed_under_the_shared_account_is_a_lane_action(self):
        fake = FakeGh(
            identity="jsboige",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertIn("partagee", out)
        self.assertIn("1 lane (myia-po-2023)", out)

    def test_absent_account_is_a_user_gesture(self):
        fake = FakeGh(
            identity="jsboige",
            accounts={},
            holders={REPO_A: [_write("jsboige")], REPO_B: [_write("jsboige")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertEqual(self._row(out, "myia-po-2023")[1:3], ["absent", "0/2"])
        self.assertIn("1 geste-user (myia-po-2023)", out)

    def test_account_with_rights_on_one_repo_only_is_a_user_gesture(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("jsboige")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertIn("1/2", out)
        self.assertIn("geste-user", out)

    def test_read_only_collaborator_does_not_count_as_a_right(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_collab("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertIn("1/2", out)

    def test_admin_flag_counts_as_a_right(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023", push=False, admin=True)],
                     REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 0)

    def test_login_case_is_not_a_verdict(self):
        fake = FakeGh(
            identity="MyIA-PO-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("MyIA-po-2023")], REPO_B: [_write("MYIA-PO-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 0)
        self.assertIn("2/2", out)

    def test_app_column_reports_the_app_under_the_slug(self):
        fake = FakeGh(
            identity="jsboige",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [], REPO_B: []},
            apps={"coursia-lane-myia-po-2023"},
        )
        _, out, _ = self._run(fake)
        self.assertIn("existe    0/2       existe", out)
        self.assertIn("apps/coursia-lane-myia-po-2023", " ".join(fake.paths()))

    def test_no_app_skips_the_app_calls(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        _, out, _ = self._run(fake, "--no-app")
        self.assertFalse([p for p in fake.paths() if p.startswith("apps/")])
        self.assertIn("ignore", out)


class UnmeasurableTest(_Case):
    """A failed measurement never borrows the exit code of a measured verdict."""

    def test_unauthenticated_gh_is_exit_2(self):
        fake = FakeGh(identity_rc=1)
        code, _, err = self._run(fake)
        self.assertEqual(code, 2)
        self.assertIn("cannot resolve the gh identity", err)

    def test_unrunnable_gh_is_exit_2(self):
        fake = FakeGh(unrunnable=True)
        code, _, err = self._run(fake)
        self.assertEqual(code, 2)
        self.assertIn("cannot resolve the gh identity", err)

    def test_unreadable_collaborator_list_is_illisible_not_zero_rights(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: None, REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertIn("illisible", out)
        self.assertNotIn("0/2", out)
        self.assertNotIn("1/2", out)
        self.assertIn("1 illisible (myia-po-2023)", out)

    def test_account_lookup_error_is_illisible(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": "error"},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertIn("illisible", out)

    def test_unreadable_app_lookup_is_illisible_not_ready(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
            app_errors={"coursia-lane-myia-po-2023"},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        self.assertEqual(self._row(out, "myia-po-2023")[1:],
                         ["existe", "2/2", "illisible", "propre", "illisible"])
        self.assertIn("1 illisible (myia-po-2023)", out)

    def test_rate_limited_account_lookup_is_illisible_not_absent(self):
        fake = FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": "ratelimited"},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
        )
        code, out, _ = self._run(fake)
        self.assertEqual(code, 1)
        row = self._row(out, "myia-po-2023")
        self.assertEqual(row[1], "illisible")   # a 403 with remaining 0 is not "absent"
        self.assertEqual(row[-1], "illisible")
        self.assertIn("0 geste-user", out)

    def test_missing_manifest_is_exit_2(self):
        fake = FakeGh(identity="jsboige")
        code, _, err = self._run(fake, "--fleet", "--manifest",
                                 os.path.join(self.root, "absent.json"))
        self.assertEqual(code, 2)
        self.assertIn("cannot read fleet manifest", err)

    def test_manifest_without_machines_is_exit_2(self):
        self._write_manifest([])
        fake = FakeGh(identity="jsboige")
        code, _, err = self._run(fake, "--fleet", "--manifest", self.manifest)
        self.assertEqual(code, 2)
        self.assertIn("empty roster", err)

    def test_no_local_seat_and_no_seat_argument_is_exit_2(self):
        fake = FakeGh(identity="jsboige")
        code, _, err = self._run(fake, computername="", hostname="")
        self.assertEqual(code, 2)
        self.assertIn("cannot resolve the local seat", err)


class FleetTest(_Case):

    def _fake(self, **overrides):
        holders = {
            REPO_A: [_write("myia-ai-01"), _write("myia-po-2023"), _write("MyIA-Web1")],
            REPO_B: [_write("myia-ai-01"), _write("myia-po-2023"), _write("MyIA-Web1")],
        }
        params = dict(
            identity="jsboige",
            accounts={"myia-ai-01": True, "myia-po-2023": True, "myia-web1": True},
            holders=holders,
        )
        params.update(overrides)
        return FakeGh(**params)

    def test_one_row_per_manifest_machine_with_remote_identities_na(self):
        self._write_manifest(["myia-po-2023", "myia-po-2024", "myia-web1"])
        fake = self._fake(identity="myia-po-2023")
        code, out, _ = self._run(fake, "--fleet", "--manifest", self.manifest)
        self.assertEqual(code, 1)
        rows = [line for line in out.splitlines() if line.startswith("myia-")]
        self.assertEqual([row.split()[0] for row in rows],
                         ["myia-po-2023", "myia-po-2024", "myia-web1"])
        self.assertEqual(self._row(out, "myia-web1")[4], "n/a")  # remote seat
        self.assertIn("3 sieges : 2 pret, 1 geste-user (myia-po-2024)", out)

    def test_local_seat_identity_is_measured_once_in_fleet_mode(self):
        self._write_manifest(["myia-po-2023", "myia-po-2024"])
        fake = self._fake(identity="myia-po-2023")
        code, out, _ = self._run(fake, "--fleet", "--manifest", self.manifest)
        self.assertEqual(code, 1)  # myia-po-2024 still needs its account
        self.assertEqual(self._row(out, "myia-po-2023")[1:],
                         ["existe", "2/2", "absent", "propre", "pret"])

    def test_host_name_names_the_local_seat_without_computername(self):
        # Linux/WSL/CI: no COMPUTERNAME, the host name's first label is the
        # seat, so its identity is still measured (here: shared -> lane).
        self._write_manifest(["myia-po-2023", "myia-ai-01"])
        fake = self._fake(identity="jsboige")
        code, out, _ = self._run(fake, "--fleet", "--manifest", self.manifest,
                                 computername="", hostname="MYIA-PO-2023.lan")
        self.assertEqual(code, 1)
        self.assertEqual(self._row(out, "myia-po-2023")[4:], ["partagee", "lane"])
        self.assertEqual(self._row(out, "myia-ai-01")[4], "n/a")

    def test_fleet_without_any_local_seat_name_is_exit_2_not_ready(self):
        # Review of #5123: with no name for the local seat, a seat signed in
        # under a shared identity would have read "pret" and exit 0.
        self._write_manifest(["myia-po-2023", "myia-ai-01"])
        fake = self._fake(identity="jsboige")
        code, out, err = self._run(fake, "--fleet", "--manifest", self.manifest,
                                   computername="", hostname="")
        self.assertEqual(code, 2)
        self.assertIn("cannot resolve the local seat", err)
        self.assertNotIn(" pret", out)

    def test_a_local_name_outside_the_roster_says_no_identity_was_compared(self):
        # Second review pass on #5123: a host name that is not a roster id
        # (CI runner, renamed laptop) measures no identity; exit 0 stays within
        # its documented promise, but the gap is said, not silent.
        self._write_manifest(["myia-po-2023", "myia-ai-01"])
        code, out, err = self._run(self._fake(), "--fleet", "--manifest", self.manifest,
                                   "--json", computername="", hostname="ci-runner")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["localSeat"], "ci-runner")
        self.assertFalse(payload["localSeatMeasured"])
        self.assertEqual({row["identite"] for row in payload["seats"]}, {"n/a"})
        self.assertIn("is not among the measured seats", err)

    def test_a_measured_local_seat_is_flagged_and_no_note_is_printed(self):
        self._write_manifest(["myia-po-2023", "myia-ai-01"])
        code, out, err = self._run(self._fake(identity="myia-po-2023"), "--fleet",
                                   "--manifest", self.manifest, "--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["localSeatMeasured"])
        self.assertNotIn("not among the measured seats", err)

    def test_rights_are_read_once_per_repo_not_once_per_seat(self):
        self._write_manifest(["myia-po-2023", "myia-po-2024", "myia-web1"])
        fake = self._fake()
        self._run(fake, "--fleet", "--manifest", self.manifest)
        collab_calls = [p for p in fake.paths() if "/collaborators?" in p]
        self.assertEqual(len(collab_calls), 2)
        # 3 constant calls + 1 users + 1 app per seat = 11 REST calls, no more.
        self.assertEqual(len(fake.paths()), 2 + 3 * 2 + 0)
        self.assertFalse([p for p in fake.paths() if "/permission" in p])

    def test_machines_argument_overrides_the_roster_without_fleet(self):
        fake = self._fake(identity="myia-po-2023")
        code, out, _ = self._run(fake, "--machines", "myia-po-2023,myia-ai-01")
        self.assertEqual(code, 0)
        rows = [line for line in out.splitlines() if line.startswith("myia-")]
        self.assertEqual(len(rows), 2)

    def test_all_seats_ready_is_exit_0(self):
        self._write_manifest(["myia-po-2023", "myia-ai-01"])
        fake = self._fake(identity="myia-po-2023")
        code, out, _ = self._run(fake, "--fleet", "--manifest", self.manifest)
        self.assertEqual(code, 0)
        self.assertIn("2 sieges : 2 pret", out)

    def test_one_unreadable_seat_keeps_the_fleet_not_ready(self):
        self._write_manifest(["myia-po-2023", "myia-po-2024"])
        fake = self._fake(accounts={"myia-po-2023": True, "myia-po-2024": "error"})
        code, out, _ = self._run(fake, "--fleet", "--manifest", self.manifest)
        self.assertEqual(code, 1)
        self.assertIn("1 illisible (myia-po-2024)", out)


class QuotaTest(_Case):

    def _ready_fake(self, **kwargs):
        return FakeGh(
            identity="myia-po-2023",
            accounts={"myia-po-2023": True},
            holders={REPO_A: [_write("myia-po-2023")], REPO_B: [_write("myia-po-2023")]},
            **kwargs,
        )

    def test_zero_graphql_call_by_default(self):
        fake = self._ready_fake()
        code, _, _ = self._run(fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.graphql_calls(), [])

    def test_core_cell_read_from_the_response_headers(self):
        fake = self._ready_fake()
        code, out, _ = self._run(fake)
        self.assertEqual(code, 0)
        self.assertIn("core     remaining 735/5000  used 4265", out)

    def test_probe_adds_one_graphql_call_and_its_cell(self):
        fake = self._ready_fake()
        code, out, _ = self._run(fake, "--probe")
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.graphql_calls()), 1)
        self.assertIn("graphql  remaining 4387/5000  used 613", out)

    def test_cells_and_flags_in_json(self):
        fake = self._ready_fake()
        code, out, _ = self._run(fake, "--probe", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["identity"], "myia-po-2023")
        self.assertEqual(payload["measuredAt"], NOW_ISO)
        self.assertEqual([cell["resource"] for cell in payload["cells"]], ["core", "graphql"])
        self.assertTrue(payload["seats"][0]["accountExists"])
        self.assertNotIn("coreCell", payload["seats"][0])

    def test_headers_without_rate_limit_give_no_cell(self):
        fake = self._ready_fake(core={})
        code, out, _ = self._run(fake)
        self.assertEqual(code, 0)
        self.assertNotIn("remaining", out)

    def test_log_appends_one_json_line_per_run(self):
        log = os.path.join(self.root, "quota.jsonl")
        fake = self._ready_fake()
        self._run(fake, "--log", log, "--probe")
        self._run(fake, "--log", log, "--probe")
        with open(log, "r", encoding="utf-8") as handle:
            lines = [json.loads(line) for line in handle if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["identity"], "myia-po-2023")
        self.assertEqual([cell["resource"] for cell in lines[0]["cells"]], ["core", "graphql"])

    def test_unwritable_log_is_exit_2(self):
        fake = self._ready_fake()
        code, _, err = self._run(fake, "--log", os.path.join(self.root, "no", "dir", "l.jsonl"))
        self.assertEqual(code, 2)
        self.assertIn("cannot write the log", err)


class ParsingTest(unittest.TestCase):

    def test_split_response_reads_status_headers_and_body(self):
        raw = (
            "HTTP/2.0 200 OK\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "X-RateLimit-Resource: graphql\r\n"
            "\r\n"
            '{"data":{"viewer":{"login":"jsboige"}}}\r\n'
        )
        status, headers, body = organ.split_response(raw)
        self.assertEqual(status, 200)
        self.assertEqual(headers["x-ratelimit-resource"], "graphql")
        self.assertEqual(json.loads(body)["data"]["viewer"]["login"], "jsboige")

    def test_split_response_without_answer_is_none(self):
        status, headers, body = organ.split_response("")
        self.assertIsNone(status)
        self.assertEqual(headers, {})
        self.assertEqual(body, "")

    def test_gh_api_reports_stderr_when_nothing_came_back(self):
        with mock.patch.object(organ, "gh_exec", return_value=(1, "", "gh: network down")):
            status, _, body = organ.gh_api("users/x")
        self.assertIsNone(status)
        self.assertEqual(body, "gh: network down")

    def test_unrunnable_gh_is_reported_not_raised(self):
        with mock.patch("subprocess.run", side_effect=OSError("no gh")):
            code, _, err = organ.gh_exec(["api", "user"])
        self.assertEqual(code, organ.GH_UNRUNNABLE)
        self.assertIn("could not be launched", err)

    def test_reset_epoch_renders_utc_iso(self):
        cell = organ.cell_from_headers(CORE_HEADERS)
        self.assertEqual(cell["resetIso"], "2026-12-04T23:13:06Z")

    def test_write_holders_follows_pagination(self):
        first_page = [_write("user-%d" % index) for index in range(organ.PER_PAGE)]
        second_page = [_write("late-write"), _collab("late-read")]
        pages = [first_page, second_page]

        def fake_exec(args):
            page = int(args[2].rsplit("page=", 1)[1])
            body = json.dumps(pages[page - 1])
            return 0, "HTTP/2.0 200 OK\n\n" + body, ""

        with mock.patch.object(organ, "gh_exec", fake_exec):
            holders = organ.write_holders(REPO_A)
        self.assertEqual(len(holders), organ.PER_PAGE + 1)
        self.assertIn("late-write", holders)
        self.assertNotIn("late-read", holders)

    def test_write_holders_unreadable_is_none(self):
        with mock.patch.object(
            organ, "gh_exec",
            return_value=(1, "HTTP/2.0 403 Forbidden\n\n{\"message\":\"no\"}", "gh: 403"),
        ):
            self.assertIsNone(organ.write_holders(REPO_A))

    def test_write_holders_non_json_is_none(self):
        with mock.patch.object(
            organ, "gh_exec", return_value=(0, "HTTP/2.0 200 OK\n\nnot json", ""),
        ):
            self.assertIsNone(organ.write_holders(REPO_A))


if __name__ == "__main__":
    unittest.main()
