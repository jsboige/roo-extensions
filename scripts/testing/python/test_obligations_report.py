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
        self.assertEqual(1, row["cuts"])
        self.assertEqual(1, row["obligations"])
        self.assertEqual(1, row["recovered"])
        self.assertEqual(0, row["lost"])
        self.assertEqual(1, row["recovered_same_prompt"])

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
        self.assertIn("cuts 1", text)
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

    def test_a_lane_without_a_measure_is_said_so(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = obligations_report.main([
                "--lane", LANE_DEMO, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--work-dir", self.work_dir])
        self.assertEqual(2, code)
        self.assertIn("aucune coupe mesuree", out.getvalue())
        self.assertNotIn("rien en vol", out.getvalue())

    def test_the_exit_is_0_when_the_lane_was_measured(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        code, out, err = self.main(["--lane", LANE_DEMO])
        self.assertEqual(0, code)
        self.assertIn("retrouvees 1", out)

    def test_the_default_lane_is_the_lane_of_the_seat(self):
        self.assertEqual("myia-po-2024:demo",
                         obligations_report.default_lane(cwd="D:\\Dev\\demo"))


if __name__ == "__main__":
    unittest.main()
