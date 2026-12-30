#!/usr/bin/env python3
"""Tests for channel-trace.py (#5336 organ 3, detector D1-c).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks them up; the issue criterion runs the same classes
under ``python -m pytest scripts/testing/python/``.

The fixtures are synthetic transcripts of ONE lane: a dead session whose cadence was
armed at the cut, then the sessions that follow it. The obligations report is produced
by organ 2 itself (open-obligations.py) over the same fixtures, so the chain
organ 2 -> organ 3 is exercised as it runs.

The rules decided here are the calibration's: R1-c (a cadence is ``recovered`` when a
rearm is attested after the cut, ``lost`` otherwise) and R1-c-chrono (the proof lives
in the NEXT session of the lane; a session already running at the cut is not the next
one).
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


open_obligations = _load("open_obligations", "open-obligations.py")
channel_trace = _load("channel_trace", "channel-trace.py")
session_ends = open_obligations.session_ends

TICKS = 134389778078512215
NOW_EPOCH = session_ends.to_epoch("2026-12-20T00:00:00Z")
BASE_EPOCH = session_ends.to_epoch("2026-12-11T05:00:00Z")
DEAD = "f58444d4-1835-404e-b3ee-5e18ef768736"
NEXT = "457bf572-0000-4000-8000-000000000001"
CONCURRENT = "d669c21a-0000-4000-8000-000000000002"
LATER = "dac49639-0000-4000-8000-000000000003"
PROJECT = "d--Dev-demo"
CWD = "D:\\Dev\\demo"
DASHBOARD = "mcp__roo-state-manager__roosync_dashboard"
# #5914 (#2190, step 4): the dashboard is called under the name of the split server too.
DASHBOARD_SPLIT = "mcp__vibesync__roosync_dashboard"
EXPRESSION = "43 */2 * * *"
PROMPT_SENTINEL = "SENTINEL-PROMPT-NEVER-PRINTED"
DEAD_JOB = "0b0aefdd"
NEXT_JOB = "e6fe514d"
LATER_JOB = "72d3d5e7"
ONE_SHOT = "0s0h07a1"


def _ts(offset):
    return session_ends.iso_from_epoch(BASE_EPOCH + offset)


def _line(record):
    return json.dumps(record, separators=(",", ":"))


def _user(ts, content, sid):
    return _line({"type": "user", "cwd": CWD, "sessionId": sid, "timestamp": ts,
                  "message": {"role": "user", "content": content}})


def _assistant(ts, tools, stop="tool_use", sid=DEAD, text=None):
    content = [{"type": "tool_use", "id": tool_id, "name": name, "input": payload}
               for tool_id, name, payload in tools]
    if text is not None:
        content.append({"type": "text", "text": text})
    if not content:
        content = [{"type": "text", "text": "ok"}]
    return _line({"type": "assistant", "cwd": CWD, "sessionId": sid, "timestamp": ts,
                  "message": {"role": "assistant", "content": content, "stop_reason": stop}})


def _result(ts, tool_use_id, text, sid):
    return _user(ts, [{"type": "tool_result", "tool_use_id": tool_use_id, "content": text}], sid)


def _arm(offset, job, sid, recurring=True, expression=EXPRESSION, prompt=PROMPT_SENTINEL):
    """A CronCreate and its result, at ``offset`` seconds from the base."""
    kind = "recurring" if recurring else "one-shot"
    return [
        _assistant(_ts(offset), [("c%d" % offset, "CronCreate", {
            "cron": expression, "prompt": prompt, "recurring": recurring})], sid=sid),
        _result(_ts(offset + 1), "c%d" % offset,
                "Scheduled %s job %s (%s). Next run: later." % (kind, job, expression), sid),
    ]


def _dead_session(sid=DEAD, offset=0):
    """The cadence is armed, a tool call follows, the session dies on it (cut at +20 s)."""
    return [_user(_ts(offset), "/executor", sid)] + _arm(offset + 10, DEAD_JOB, sid) + [
        _assistant(_ts(offset + 20), [("t2", "Bash", {"command": "dir"})], sid=sid)]


def _closed_session(sid, offset, tool=DASHBOARD):
    """A session opened at ``offset`` that ends cleanly a few seconds later."""
    return [
        _user(_ts(offset), "/reprise", sid),
        _assistant(_ts(offset + 20), [("td", tool, {"action": "append", "tags": ["DONE"],
                                                    "content": "[DONE] cycle clos"})], sid=sid),
        _result(_ts(offset + 21), "td", "ok", sid),
        _assistant(_ts(offset + 23), [], stop="end_turn", sid=sid, text="cycle clos"),
    ]


def _rearm_session(sid, offset, job, expression=EXPRESSION, prompt=PROMPT_SENTINEL,
                   tool=DASHBOARD):
    """A later session that re-arms a cadence and closes cleanly: a closure of its own,
    so organ 2 does not list it as an obligation."""
    done = "d%d" % offset
    return ([_user(_ts(offset), "/reprise", sid)]
            + _arm(offset + 10, job, sid, expression=expression, prompt=prompt)
            + [_assistant(_ts(offset + 20), [(done, tool, {
                "action": "append", "tags": ["DONE"], "content": "[DONE] cycle clos"})], sid=sid),
               _result(_ts(offset + 21), done, "ok", sid),
               _assistant(_ts(offset + 23), [], sid=sid, stop="end_turn", text="cycle clos")])


class Fixture(unittest.TestCase):

    def setUp(self):
        self._old_computername = os.environ.get("COMPUTERNAME")
        os.environ["COMPUTERNAME"] = "myia-po-2024"
        self.addCleanup(self._restore_computername)
        self.tmp = tempfile.mkdtemp(prefix="channel-trace-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, "projects")
        self.project_dir = os.path.join(self.projects, PROJECT)
        os.makedirs(self.project_dir)
        self.sessions = os.path.join(self.tmp, "sessions")
        os.makedirs(self.sessions)
        self.boots_file = os.path.join(self.tmp, "boots.txt")
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            handle.write(_ts(60) + "\n")  # a boot 40 s after the cut
        self._old_probe = session_ends.probe_process
        session_ends.probe_process = lambda pid: None
        self.addCleanup(self._restore_probe)

    def _restore_computername(self):
        if self._old_computername is None:
            os.environ.pop("COMPUTERNAME", None)
        else:
            os.environ["COMPUTERNAME"] = self._old_computername

    def _restore_probe(self):
        session_ends.probe_process = self._old_probe

    def write_transcript(self, lines, sid):
        path = os.path.join(self.project_dir, sid + ".jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        return path

    def trace(self, *extra):
        """organ 2 over the fixtures, then organ 3 over organ 2's report."""
        obligations_path = os.path.join(self.tmp, "obligations.json")
        args = open_obligations.build_parser().parse_args([
            "--projects-dir", self.projects, "--sessions-dir", self.sessions,
            "--boots-file", self.boots_file, "--since-hours", "0"])
        with open(obligations_path, "w", encoding="utf-8") as handle:
            json.dump(open_obligations.collect(args, now_epoch=NOW_EPOCH), handle)
        args = channel_trace.build_parser().parse_args([
            "--obligations", obligations_path, "--projects-dir", self.projects,
            "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
            "--since-hours", "0"] + list(extra))
        return channel_trace.collect(args, now_epoch=NOW_EPOCH)

    @staticmethod
    def of(report, sid):
        return [line for line in report["traces"] if line["session_id"] == sid][0]


class RearmInTheNextSession(Fixture):

    def test_a_rearm_in_the_next_session_of_the_lane_is_carried(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        report = self.trace()
        line = self.of(report, DEAD)
        self.assertEqual("carried", line["verdict"])
        self.assertEqual("recovered", line["calibration_class"])
        self.assertEqual(NEXT, line["next_session_id"])
        self.assertEqual(NEXT, line["rearm_session_id"])
        self.assertEqual(NEXT_JOB, line["rearm_cron_id"])
        self.assertEqual(_ts(3611), line["rearm_at"])
        self.assertEqual(3591.0, line["lost_for_seconds"])
        self.assertEqual(1, line["sessions_examined"])
        self.assertEqual("session", line["channel"])
        self.assertEqual(1, report["counts"]["carried"])

    def test_no_later_session_makes_the_cadence_an_orphan(self):
        self.write_transcript(_dead_session(), DEAD)
        report = self.trace()
        line = self.of(report, DEAD)
        self.assertEqual("orphan", line["verdict"])
        self.assertEqual("lost", line["calibration_class"])
        self.assertIsNone(line["next_session_id"])
        self.assertIsNone(line["lost_for_seconds"])
        self.assertEqual(0, line["sessions_examined"])
        self.assertEqual(1, report["counts"]["orphan"])

    def test_a_next_session_that_arms_nothing_leaves_the_cadence_an_orphan(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_closed_session(NEXT, 3600), NEXT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("orphan", line["verdict"])
        self.assertEqual(NEXT, line["next_session_id"])
        self.assertEqual(1, line["sessions_examined"])

    def test_a_rearm_session_closed_under_the_split_server_name_stays_a_clean_closure(self):
        # #5914: the closure marker is posted under mcp__vibesync__roosync_dashboard
        # once the seat has switched; the rearm session must not become an obligation.
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_rearm_session(NEXT, 3600, NEXT_JOB, tool=DASHBOARD_SPLIT), NEXT)
        report = self.trace()
        self.assertEqual(1, report["counts"]["obligations"])
        self.assertEqual(1, report["counts"]["carried"])

    def test_a_session_already_running_at_the_cut_is_not_the_next_one(self):
        # R1-c-chrono: the concurrent session starts before the cut and arms a cadence after it
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(
            [_user(_ts(-3600), "/worker", CONCURRENT)] + _arm(7100, LATER_JOB, CONCURRENT),
            CONCURRENT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("orphan", line["verdict"])
        self.assertIsNone(line["next_session_id"])
        self.assertEqual(0, line["sessions_examined"])

    def test_the_earliest_rearm_wins_whichever_later_session_carries_it(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(
            [_user(_ts(7200), "/reprise", CONCURRENT)] + _arm(9000, LATER_JOB, CONCURRENT),
            CONCURRENT)
        self.write_transcript(_arm(8010, NEXT_JOB, NEXT), NEXT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("carried", line["verdict"])
        self.assertEqual(CONCURRENT, line["next_session_id"])
        self.assertEqual(NEXT, line["rearm_session_id"])
        self.assertEqual(_ts(8011), line["rearm_at"])
        self.assertEqual(7991.0, line["lost_for_seconds"])
        self.assertEqual(2, line["sessions_examined"])

    def test_a_one_shot_in_the_next_session_is_not_a_rearm(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_arm(3610, ONE_SHOT, NEXT, recurring=False), NEXT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("orphan", line["verdict"])
        self.assertEqual(1, line["sessions_examined"])

    def test_a_cron_created_before_the_cut_in_a_later_session_is_not_read(self):
        # cannot happen for real (a session does not create before it starts); the
        # trace still refuses a rearm stamped before the cut
        self.write_transcript(_dead_session(), DEAD)
        report = self.trace()
        index = {NEXT: [{"cron_id": NEXT_JOB, "expression": EXPRESSION, "armed_at": _ts(5)}]}
        obligation = report["traces"][0]
        obligation = dict(obligation)
        obligation["workspace"] = "demo"
        sessions = [{"session_id": NEXT, "workspace": "demo", "first_ts": _ts(3600)}]
        line = channel_trace.trace_obligation(obligation, index, {"demo": sessions})
        self.assertEqual("orphan", line["verdict"])

    def test_the_report_names_the_detector_on_every_line(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        report = self.trace()
        self.assertTrue(all(line["detector"] == "D1-c" for line in report["traces"]))
        self.assertNotIn(PROMPT_SENTINEL, json.dumps(report))

    def test_the_rearm_of_the_same_cadence_is_attested_by_its_prompt(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        report = self.trace()
        line = self.of(report, DEAD)
        self.assertEqual("carried", line["verdict"])
        self.assertEqual("same-prompt", line["rearm_attested_by"])
        self.assertEqual(1, report["counts"]["carried_same-prompt"])
        self.assertEqual(0, report["counts"]["carried_other-cadence"])

    def test_a_cadence_of_another_prompt_attests_the_lane_only(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(
            _arm(3610, NEXT_JOB, NEXT, expression="*/5 * * * *", prompt="OTHER-PROMPT"), NEXT)
        report = self.trace()
        line = self.of(report, DEAD)
        self.assertEqual("carried", line["verdict"])
        self.assertEqual("other-cadence", line["rearm_attested_by"])
        self.assertEqual(1, report["counts"]["carried_other-cadence"])
        self.assertTrue(any("meme lane" in spot for spot in report["blind_spots"]))

    def test_the_rearm_of_the_same_cadence_wins_over_an_earlier_other_one(self):
        self.write_transcript(_dead_session(), DEAD)
        # an earlier session of the lane arms another cadence
        self.write_transcript(
            _arm(2000, "aaaa1111", CONCURRENT, expression="*/5 * * * *", prompt="OTHER-PROMPT"),
            CONCURRENT)
        # the next session re-arms the same cadence
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("same-prompt", line["rearm_attested_by"])
        self.assertEqual(NEXT, line["rearm_session_id"])
        self.assertEqual(3591.0, line["lost_for_seconds"])

    def test_the_median_of_the_recoveries_is_the_true_median(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_rearm_session(NEXT, 3600, NEXT_JOB), NEXT)
        # a second cut of the lane, rearmed 91 s later
        self.write_transcript(_dead_session(sid=LATER, offset=10000), LATER)
        self.write_transcript(_rearm_session(CONCURRENT, 10100, "5c4b3a2f"), CONCURRENT)
        report = self.trace()
        self.assertEqual(2, report["counts"]["carried"])
        # delays 3591 s and 91 s: the median is their mean, not the upper one
        self.assertEqual(1841.0, report["counts"]["recovered_delay_seconds_median"])
        self.assertEqual(3591.0, report["counts"]["recovered_delay_seconds_max"])


class OtherEnds(Fixture):

    def test_an_indeterminate_end_is_neither_carried_nor_orphan(self):
        filler = [_result(_ts(30 + i), "x%d" % i, "x" * 120, DEAD) for i in range(1, 80)]
        self.write_transcript(_dead_session() + filler, DEAD)
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        # organ 2 runs with organ 1's read cap: the end of the dead session is indeterminate
        obligations_path = os.path.join(self.tmp, "obligations-capped.json")
        args = open_obligations.build_parser().parse_args([
            "--projects-dir", self.projects, "--sessions-dir", self.sessions,
            "--boots-file", self.boots_file, "--since-hours", "0",
            "--max-bytes", "2048", "--window-start-bytes", "1024"])
        with open(obligations_path, "w", encoding="utf-8") as handle:
            json.dump(open_obligations.collect(args, now_epoch=NOW_EPOCH), handle)
        args = channel_trace.build_parser().parse_args([
            "--obligations", obligations_path, "--projects-dir", self.projects,
            "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
            "--since-hours", "0"])
        report = channel_trace.collect(args, now_epoch=NOW_EPOCH)
        line = self.of(report, DEAD)
        self.assertEqual("indeterminee", line["cause"])
        self.assertEqual("indetermine", line["verdict"])
        self.assertEqual("undetermined", line["calibration_class"])
        self.assertEqual(0, line["sessions_examined"])
        self.assertEqual(1, report["counts"]["indetermine"])
        self.assertEqual(report["counts"]["obligations"],
                         report["counts"]["carried"] + report["counts"]["orphan"]
                         + report["counts"]["indetermine"])

    def test_a_session_of_another_workspace_is_not_the_next_one(self):
        self.write_transcript(_dead_session(), DEAD)
        other = [line.replace(CWD.replace("\\", "\\\\"), "D:\\\\Dev\\\\other")
                 for line in _arm(3610, NEXT_JOB, NEXT)]
        self.write_transcript(other, NEXT)
        line = self.of(self.trace(), DEAD)
        self.assertEqual("orphan", line["verdict"])
        self.assertEqual(0, line["sessions_examined"])


class Inputs(Fixture):

    def test_missing_obligations_report_exits_2(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = channel_trace.main([
                "--obligations", os.path.join(self.tmp, "absent.json"),
                "--projects-dir", self.projects, "--sessions-dir", self.sessions])
        self.assertEqual(2, code)
        self.assertIn("error:", err.getvalue())

    def test_a_file_that_is_not_an_obligations_report_exits_2(self):
        path = os.path.join(self.tmp, "other.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"hello": "world"}, handle)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = channel_trace.main([
                "--obligations", path, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions])
        self.assertEqual(2, code)

    def test_json_on_stdout_exit_0_and_table_without_content(self):
        self.write_transcript(_dead_session(), DEAD)
        self.write_transcript(_arm(3610, NEXT_JOB, NEXT), NEXT)
        obligations_path = os.path.join(self.tmp, "obligations.json")
        args = open_obligations.build_parser().parse_args([
            "--projects-dir", self.projects, "--sessions-dir", self.sessions,
            "--boots-file", self.boots_file, "--since-hours", "0"])
        with open(obligations_path, "w", encoding="utf-8") as handle:
            json.dump(open_obligations.collect(args, now_epoch=NOW_EPOCH), handle)
        out = io.StringIO()
        with redirect_stdout(out):
            code = channel_trace.main([
                "--obligations", obligations_path, "--projects-dir", self.projects,
                "--sessions-dir", self.sessions, "--boots-file", self.boots_file,
                "--since-hours", "0", "--json", "-"])
        self.assertEqual(0, code)
        report = json.loads(out.getvalue())
        self.assertEqual("channel-trace", report["organ"])
        self.assertEqual(5336, report["issue"])
        table = channel_trace.render_table(report, top=0)
        self.assertIn("carried", table)
        self.assertIn(NEXT_JOB, table)
        self.assertNotIn(PROMPT_SENTINEL, table)


if __name__ == "__main__":
    unittest.main()
