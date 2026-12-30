#!/usr/bin/env python3
"""Tests for obligations-report.py (#5336 organ 5, the wiring of /reprise).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks them up; the issue criterion runs the same classes
under ``python -m pytest scripts/testing/python/``.

The runner is NOT an organ: it measures nothing of its own. It runs the three organs
in order and prints the row of ONE lane, so that a session resuming after a restart
reads what the last cut left behind before it reads the channels by hand.

Every fixture is a synthetic transcript in a temporary projects directory, a fake
session registry and a boot file; ``probe_process`` is replaced so no real process is
consulted, and nothing of a real transcript is read. No output may carry the prompt
of a cron, nor the content of a message.
"""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import importlib.util

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    script = os.path.join(_HERE, "..", "..", "diagnostic", filename)
    spec = importlib.util.spec_from_file_location(name, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


obligations_report = _load("obligations_report", "obligations-report.py")
session_ends = obligations_report.open_obligations.session_ends

NOW_EPOCH = session_ends.to_epoch("2026-12-20T00:00:00Z")
BASE_EPOCH = session_ends.to_epoch("2026-12-11T05:00:00Z")
DEAD = "f58444d4-1835-404e-b3ee-5e18ef768736"
NEXT = "457bf572-0000-4000-8000-000000000001"
OTHER = "9b1e07c4-0000-4000-8000-000000000004"
PROJECT = "d--Dev-demo"
CWD = "D:\\Dev\\demo"
OTHER_CWD = "D:\\Dev\\other"
DASHBOARD = "mcp__roo-state-manager__roosync_dashboard"
# #5914 (#2190, step 4): the dashboard is called under the name of the split server too.
DASHBOARD_SPLIT = "mcp__vibesync__roosync_dashboard"
EXPRESSION = "11 11,21 * * *"
PROMPT_SENTINEL = "SENTINEL-PROMPT-NEVER-PRINTED"
DEAD_JOB = "0e93a524"
NEXT_JOB = "e6fe514d"
OTHER_JOB = "9f8e7d6c"
LANE_DEMO = "myia-po-2024:demo"
LANE_OTHER = "myia-po-2024:other"


def _ts(offset):
    return session_ends.iso_from_epoch(BASE_EPOCH + offset)


def _record(kind, ts, content, sid, cwd, stop=None):
    message = {"role": kind, "content": content}
    if stop is not None:
        message["stop_reason"] = stop
    return json.dumps({"type": kind, "cwd": cwd, "sessionId": sid, "timestamp": ts,
                       "message": message}, separators=(",", ":"))


def _user(ts, content, sid, cwd=CWD):
    return _record("user", ts, content, sid, cwd)


def _assistant(ts, tools, sid, cwd=CWD, stop="tool_use", text=None):
    content = [{"type": "tool_use", "id": tool_id, "name": name, "input": payload}
               for tool_id, name, payload in tools]
    if text is not None:
        content.append({"type": "text", "text": text})
    if not content:
        content = [{"type": "text", "text": "ok"}]
    return _record("assistant", ts, content, sid, cwd, stop=stop)


def _result(ts, tool_use_id, text, sid, cwd=CWD):
    return _user(ts, [{"type": "tool_result", "tool_use_id": tool_use_id, "content": text}],
                 sid, cwd)


def _arm(offset, job, sid, cwd=CWD):
    """A CronCreate and its result: the cadence is armed at ``offset + 1``."""
    call = "c%d" % offset
    return [
        _assistant(_ts(offset), [(call, "CronCreate", {
            "cron": EXPRESSION, "prompt": PROMPT_SENTINEL, "recurring": True})], sid, cwd),
        _result(_ts(offset + 1), call,
                "Scheduled recurring job %s (%s). Next run: later." % (job, EXPRESSION), sid, cwd),
    ]


def _dead(sid, offset, job, cwd=CWD):
    """The cadence is armed, a tool call follows, the session dies on it (cut at +20 s)."""
    return ([_user(_ts(offset), "/executor", sid, cwd)] + _arm(offset + 10, job, sid, cwd)
            + [_assistant(_ts(offset + 20), [("t%d" % offset, "Bash", {"command": "dir"})], sid,
                          cwd)])


def _rearmer(sid, offset, job, cwd=CWD, tool=DASHBOARD):
    """A session opened at ``offset`` that re-arms a cadence at ``offset + 11`` and closes
    cleanly: a closure of its own, so organ 2 does not list it as an obligation."""
    done = "d%d" % offset
    return ([_user(_ts(offset), "/reprise", sid, cwd)] + _arm(offset + 10, job, sid, cwd) + [
        _assistant(_ts(offset + 20), [(done, tool, {
            "action": "append", "tags": ["DONE"], "content": "[DONE] cycle clos"})], sid, cwd),
        _result(_ts(offset + 21), done, "ok", sid, cwd),
        _assistant(_ts(offset + 23), [], sid, cwd, stop="end_turn", text="cycle clos"),
    ])


class Fixture(unittest.TestCase):

    def setUp(self):
        self._old_computername = os.environ.get("COMPUTERNAME")
        os.environ["COMPUTERNAME"] = "myia-po-2024"
        self.addCleanup(self._restore_computername)
        self.tmp = tempfile.mkdtemp(prefix="obligations-report-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, "projects")
        self.project_dir = os.path.join(self.projects, PROJECT)
        os.makedirs(self.project_dir)
        self.sessions = os.path.join(self.tmp, "sessions")
        os.makedirs(self.sessions)
        self.boots_file = os.path.join(self.tmp, "boots.txt")
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            handle.write(_ts(60) + "\n")  # a boot 40 s after the first cut
        self.work_dir = os.path.join(self.tmp, "work")
        # each organ loads its own copy of organ 1: no real process is consulted by any
        self._old_probes = [(module.session_ends, module.session_ends.probe_process)
                            for module in (obligations_report.open_obligations,
                                           obligations_report.channel_trace)]
        for module in (obligations_report.open_obligations, obligations_report.channel_trace):
            module.session_ends.probe_process = lambda pid: None
        self.addCleanup(self._restore_probes)

    def _restore_computername(self):
        if self._old_computername is None:
            os.environ.pop("COMPUTERNAME", None)
        else:
            os.environ["COMPUTERNAME"] = self._old_computername

    def _restore_probes(self):
        for module, probe in self._old_probes:
            module.probe_process = probe

    def write_transcript(self, lines, sid):
        path = os.path.join(self.project_dir, sid + ".jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        return path

    def run_report(self, lane=None, since_hours=720):
        return obligations_report.run(
            lane=lane, since_hours=since_hours, work_dir=self.work_dir,
            projects_dir=self.projects, sessions_dir=self.sessions,
            boots_file=self.boots_file, now_epoch=NOW_EPOCH)

    def main(self, extra=()):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--projects-dir", self.projects, "--sessions-dir", self.sessions,
                "--boots-file", self.boots_file, "--work-dir", self.work_dir] + list(extra))
        return code, out.getvalue(), err.getvalue()


class TheLaneRow(Fixture):

    def test_the_row_of_the_lane_of_the_seat_is_printed(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        result = self.run_report(lane=LANE_DEMO)
        self.assertIsNotNone(result["row"])
        row = result["row"]
        self.assertEqual(LANE_DEMO, row["lane"])
        # the end is a cut: the boot of the fixture follows the last record of the dead session
        self.assertEqual(1, row["ends"])
        self.assertEqual(1, row["cuts"])
        self.assertEqual(0, row["ends_cause_unknown"])
        self.assertEqual(0, row["ends_unreadable"])
        self.assertEqual(1, row["obligations"])
        self.assertEqual(1, row["recovered"])
        self.assertEqual(0, row["lost"])
        self.assertEqual(1, row["recovered_same_prompt"])

    def test_an_end_whose_cause_is_not_measured_is_an_end_not_a_cut(self):
        # review of 2026-12-30: an end of session without a follow-up is not always a cut.
        # No boot at all: the cause of the dead session is not measured.
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            handle.write("")
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        result = self.run_report(lane=LANE_DEMO)
        self.assertEqual((1, 0, 1, 0), _ends(result["row"]))
        text = obligations_report.render(result)
        self.assertIn("fins 1 (coupures 0, cause non mesuree 1, fin illisible 0)", text)

    def test_the_lane_is_compared_without_case(self):
        # the OS writes the machine in upper case, the session metadata in lower case
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        result = self.run_report(lane=LANE_DEMO.upper())
        self.assertIsNotNone(result["row"])
        self.assertEqual(LANE_DEMO, result["row"]["lane"])

    def test_a_lane_without_a_cut_is_not_given_a_row(self):
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        result = self.run_report(lane=LANE_DEMO)
        self.assertIsNone(result["row"])
        self.assertIsNotNone(result["view"]["lanes"])

    def test_the_two_intermediate_reports_are_written_for_the_next_organ(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        result = self.run_report(lane=LANE_DEMO)
        with open(result["obligations_path"], "r", encoding="utf-8") as handle:
            obligations = json.load(handle)
        with open(result["traces_path"], "r", encoding="utf-8") as handle:
            traces = json.load(handle)
        self.assertEqual("open-obligations", obligations["organ"])
        self.assertEqual("channel-trace", traces["organ"])

    def test_a_rearm_closed_under_the_split_server_name_still_recovers_the_lane(self):
        # #5914: the closure marker is posted under mcp__vibesync__roosync_dashboard
        # once the seat has switched; the recovery must still be counted.
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB, tool=DASHBOARD_SPLIT), NEXT)
        row = self.run_report(lane=LANE_DEMO)["row"]
        self.assertEqual(1, row["recovered"])
        self.assertEqual(0, row["lost"])


class TheOutput(Fixture):

    def test_the_row_names_the_lane_the_counters_and_the_detector(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        text = obligations_report.render(self.run_report(lane=LANE_DEMO))
        self.assertIn(LANE_DEMO, text)
        self.assertIn("fins 1 (coupures 1, cause non mesuree 0, fin illisible 0)", text)
        self.assertIn("perdues 0", text)
        self.assertIn("D1-c", text)
        self.assertIn("D1-o", text)  # an idea documented, not built

    def test_no_output_carries_the_prompt_of_a_cron(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        result = self.run_report(lane=LANE_DEMO)
        text = obligations_report.render(result)
        self.assertNotIn(PROMPT_SENTINEL, text)
        self.assertNotIn(PROMPT_SENTINEL, json.dumps(result["view"]))

    def test_a_lost_cadence_is_told_to_be_rearmed_before_the_close(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        result = self.run_report(lane=LANE_DEMO)
        self.assertEqual(1, result["row"]["lost"])
        text = obligations_report.render(result)
        self.assertIn("rearmer avant de clore", text)

    def test_an_absent_lane_exits_3_and_is_told_apart_from_nothing_read(self):
        # review of 2026-12-30: exit 2 used to say two things. The other lane has an end in
        # the window, the asked lane has none: the organs READ -- this is not "nothing read".
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--lane", LANE_DEMO, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--work-dir", self.work_dir])
        self.assertEqual(3, code)
        self.assertEqual(obligations_report.EXIT_LANE_ABSENT, code)
        self.assertNotEqual(obligations_report.EXIT_NOTHING_READ, code)
        self.assertIn("absente de la fenetre", out.getvalue())
        self.assertIn("les organes ont lu", out.getvalue())
        # the lanes that were read are named: a wrong lane name is a frequent cause
        self.assertIn("lanes lues dans la fenetre (1) : %s" % LANE_OTHER, out.getvalue())
        self.assertNotIn("rien en vol", out.getvalue())

    def test_an_empty_window_is_said_so_with_the_exit_of_the_absent_lane(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--lane", LANE_DEMO, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--work-dir", self.work_dir])
        self.assertEqual(obligations_report.EXIT_LANE_ABSENT, code)
        self.assertIn("aucune fin de session mesuree dans la fenetre, pour aucune lane",
                      out.getvalue())

    def test_nothing_read_exits_2_and_is_not_the_absent_lane(self):
        # an instrument fails (the projects directory cannot be read): nothing was read.
        # Never exit 3 here: "the lane is absent" would conclude where nothing was measured.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--lane", LANE_DEMO, "--projects-dir", os.path.join(self.tmp, "absent"),
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--work-dir", self.work_dir])
        self.assertEqual(2, code)
        self.assertEqual(obligations_report.EXIT_NOTHING_READ, code)
        self.assertIn("rien n'a ete lu", err.getvalue())
        self.assertNotIn("absente de la fenetre", out.getvalue())

    def test_the_exit_is_0_when_the_lane_was_measured(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        code, out, err = self.main(["--lane", LANE_DEMO])
        self.assertEqual(0, code)
        self.assertIn("retrouvees 1", out)

    def test_a_json_target_in_a_missing_folder_is_refused_before_the_organs_run(self):
        # measured on 2026-12-30 during the replay of the founding case: the organs read
        # the transcripts for two minutes, printed the row, then died on a traceback
        # because the folder of --json did not exist. A usage error is said FIRST.
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        target = os.path.join(self.tmp, "absent-folder", "report.json")
        real_run = obligations_report.run
        calls = []

        def spy(**kwargs):
            calls.append(kwargs)
            return real_run(**kwargs)

        obligations_report.run = spy
        self.addCleanup(setattr, obligations_report, "run", real_run)
        code, out, err = self.main(["--lane", LANE_DEMO, "--json", target])
        self.assertEqual(obligations_report.EXIT_USAGE, code)
        self.assertEqual([], calls)  # nothing was read: two minutes were not spent
        self.assertEqual("", out)
        self.assertIn("le dossier du rapport --json n'existe pas", err)
        self.assertIn("absent-folder", err)  # the name of the folder is said ...
        self.assertNotIn(self.tmp, err)      # ... never the full path

    def test_a_json_report_that_cannot_be_written_is_said_not_a_traceback(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        real_open = open

        def refusing_open(path, *rest, **keywords):
            if os.path.basename(str(path)) == "report.json":
                raise PermissionError(13, "refused by the fixture")
            return real_open(path, *rest, **keywords)

        obligations_report.open = refusing_open  # this module's own calls only
        self.addCleanup(delattr, obligations_report, "open")
        code, out, err = self.main([
            "--lane", LANE_DEMO, "--json", os.path.join(self.tmp, "report.json")])
        self.assertEqual(obligations_report.EXIT_USAGE, code)
        # the row was measured and printed: it stays, the file is said not written
        self.assertIn("retrouvees 1", out)
        self.assertIn("le rapport --json n'a pas ete ecrit", err)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("refused by the fixture", err)

    def test_the_row_announces_the_exit_returned_when_the_json_write_fails(self):
        # review of 2026-12-30: the absent-lane row announced exit 3 BEFORE the --json
        # write; the write failed and the script returned 1. The row is printed after the
        # write and announces the exit returned.
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        events = []

        class Recorder(io.StringIO):
            def write(self, text):
                if text.strip() and "row" not in events:
                    events.append("row")
                return io.StringIO.write(self, text)

        real_open = open

        def refusing_open(path, *rest, **keywords):
            if os.path.basename(str(path)) == "report.json":
                events.append("write")
                raise PermissionError(13, "refused by the fixture")
            return real_open(path, *rest, **keywords)

        obligations_report.open = refusing_open  # this module's own calls only
        self.addCleanup(delattr, obligations_report, "open")
        out, err = Recorder(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--lane", LANE_DEMO, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--work-dir", self.work_dir, "--json", os.path.join(self.tmp, "report.json")])
        self.assertEqual(obligations_report.EXIT_USAGE, code)
        self.assertEqual(["write", "row"], events)  # the announcement comes after the write
        self.assertIn("lanes lues dans la fenetre (1) : %s" % LANE_OTHER, out.getvalue())
        self.assertIn("(exit 1)", out.getvalue())     # the exit returned ...
        self.assertNotIn("(exit 3)", out.getvalue())  # ... not the one the absent lane suggests
        self.assertIn("le rapport --json n'a pas ete ecrit", err.getvalue())

    def test_an_absent_lane_whose_json_report_is_written_still_exits_3(self):
        # the other side of the same rule: the write succeeds, the exit is the absent lane's
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        target = os.path.join(self.tmp, "report.json")
        code, out, err = self.main(["--lane", LANE_DEMO, "--json", target])
        self.assertEqual(obligations_report.EXIT_LANE_ABSENT, code)
        self.assertIn("(exit 3)", out)
        self.assertEqual("", err)
        with open(target, "r", encoding="utf-8") as handle:
            self.assertEqual("lost-work", json.load(handle)["organ"])

    def test_the_default_lane_is_the_lane_of_the_seat(self):
        self.assertEqual("myia-po-2024:demo",
                         obligations_report.default_lane(cwd="D:\\Dev\\demo"))


def _ends(row):
    return tuple(row[key] for key in ("ends", "cuts", "ends_cause_unknown", "ends_unreadable"))


if __name__ == "__main__":
    unittest.main()
