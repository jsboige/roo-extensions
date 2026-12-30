#!/usr/bin/env python3
"""Tests for lost-work.py (#5336 organ 4, detector D1-c).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks them up; the issue criterion runs the same classes
under ``python -m pytest scripts/testing/python/``.

Two kinds of input, as the organ meets them:

* ``Chain`` — synthetic transcripts of two lanes, run through organ 2
  (open-obligations.py), then organ 3 (channel-trace.py), then organ 4 over their two
  JSON reports: the chain is exercised as it runs;
* ``View`` — hand-written reports: organ 4 is a view, it must count what it is given
  and say what it was not given, never invent a measure.

Nothing of a real transcript is read, and no output may carry the prompt of a cron.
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
lost_work = _load("lost_work", "lost-work.py")
session_ends = open_obligations.session_ends

NOW_EPOCH = session_ends.to_epoch("2026-12-20T00:00:00Z")
BASE_EPOCH = session_ends.to_epoch("2026-12-11T05:00:00Z")
DEAD = "f58444d4-1835-404e-b3ee-5e18ef768736"
NEXT = "457bf572-0000-4000-8000-000000000001"
SECOND = "d669c21a-0000-4000-8000-000000000002"
THIRD = "dac49639-0000-4000-8000-000000000003"
OTHER = "9b1e07c4-0000-4000-8000-000000000004"
NEXT_OF_SECOND = "6c5f1a2e-0000-4000-8000-000000000005"
NEXT_OF_THIRD = "0d7e3b9c-0000-4000-8000-000000000006"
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
SECOND_JOB = "72d3d5e7"
THIRD_JOB = "a1b2c3d4"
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
        self.tmp = tempfile.mkdtemp(prefix="lost-work-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, "projects")
        self.project_dir = os.path.join(self.projects, PROJECT)
        os.makedirs(self.project_dir)
        self.sessions = os.path.join(self.tmp, "sessions")
        os.makedirs(self.sessions)
        self.boots_file = os.path.join(self.tmp, "boots.txt")
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            handle.write(_ts(60) + "\n")  # a boot 40 s after the first cut
        # each organ loads its own copy of organ 1: no real process is consulted by any
        self._old_probes = [(module.session_ends, module.session_ends.probe_process)
                            for module in (open_obligations, channel_trace)]
        for module in (open_obligations, channel_trace):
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

    def write_json(self, name, document):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        return path

    def view(self, obligations_path, traces_path, extra=()):
        args = lost_work.build_parser().parse_args(
            ["--obligations", obligations_path, "--traces", traces_path] + list(extra))
        return lost_work.collect(args, now_epoch=NOW_EPOCH)

    def chain(self, obligations_extra=()):
        """organ 2 over the fixtures, organ 3 over organ 2's report, organ 4 over both."""
        census = ["--projects-dir", self.projects, "--sessions-dir", self.sessions,
                  "--boots-file", self.boots_file, "--since-hours", "0"]
        args = open_obligations.build_parser().parse_args(census + list(obligations_extra))
        obligations_path = self.write_json(
            "obligations.json", open_obligations.collect(args, now_epoch=NOW_EPOCH))
        args = channel_trace.build_parser().parse_args(
            ["--obligations", obligations_path] + census)
        traces_path = self.write_json(
            "traces.json", channel_trace.collect(args, now_epoch=NOW_EPOCH))
        return self.view(obligations_path, traces_path)

    @staticmethod
    def lane_of(report, lane):
        return [line for line in report["lanes"] if line["lane"] == lane][0]


class Chain(Fixture):

    def test_two_lanes_one_recovered_one_lost(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        report = self.chain()
        self.assertEqual("lost-work", report["organ"])
        self.assertEqual(5336, report["issue"])
        self.assertEqual([LANE_DEMO, LANE_OTHER], [line["lane"] for line in report["lanes"]])
        self.assertEqual((2, 2, 1, 1, 0, 0), _counts(report["totals"]))
        # both ends are cuts: the boot of the fixture follows each dead session
        self.assertEqual((2, 2, 0, 0), _ends(report["totals"]))
        self.assertEqual({"count": 1, "median": 3591.0, "max": 3591.0, "min": 3591.0},
                         report["totals"]["delay_to_recovery_seconds"])
        self.assertEqual({"D1-c": 2}, report["totals"]["by_detector"])
        self.assertEqual(1, report["totals"]["recovered_same_prompt"])

    def test_a_rearm_session_closed_under_the_split_server_name_still_recovers_the_lane(self):
        # #5914: the closure marker is posted under mcp__vibesync__roosync_dashboard
        # once the seat has switched; the recovery must still be counted.
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB, tool=DASHBOARD_SPLIT), NEXT)
        report = self.chain()
        self.assertEqual((1, 1, 1, 0, 0, 0), _counts(self.lane_of(report, LANE_DEMO)))
        self.assertEqual(1, report["totals"]["recovered_same_prompt"])

    def test_each_lane_carries_its_own_verdicts_and_detector(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        self.write_transcript(_dead(OTHER, 0, OTHER_JOB, OTHER_CWD), OTHER)
        report = self.chain()
        demo = self.lane_of(report, LANE_DEMO)
        self.assertEqual((1, 1, 1, 0, 0, 0), _counts(demo))
        self.assertEqual(3591.0, demo["delay_to_recovery_seconds"]["median"])
        self.assertEqual({"D1-c": 1}, demo["by_detector"])
        self.assertEqual(1, demo["recovered_same_prompt"])
        other = self.lane_of(report, LANE_OTHER)
        self.assertEqual((1, 1, 0, 1, 0, 0), _counts(other))
        self.assertEqual({"count": 0, "median": None, "max": None, "min": None},
                         other["delay_to_recovery_seconds"])

    def test_the_rearm_of_another_lane_does_not_recover_this_one(self):
        # the session that re-arms belongs to the other workspace (other lane)
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB, OTHER_CWD), NEXT)
        report = self.chain()
        self.assertEqual((1, 1, 0, 1, 0, 0), _counts(self.lane_of(report, LANE_DEMO)))

    def test_the_delay_is_taken_over_the_recoveries_of_the_lane(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        self.write_transcript(_dead(SECOND, 10000, SECOND_JOB), SECOND)
        self.write_transcript(_rearmer(NEXT_OF_SECOND, 10100, "5c4b3a2f"), NEXT_OF_SECOND)
        self.write_transcript(_dead(THIRD, 20000, THIRD_JOB), THIRD)
        self.write_transcript(_rearmer(NEXT_OF_THIRD, 20500, "6d7e8f90"), NEXT_OF_THIRD)
        report = self.chain()
        self.assertEqual(1, len(report["lanes"]))
        self.assertEqual((1, 3, 3, 0, 0, 0), _counts(report["totals"]))
        # ends at +20, +10020 and +20020 ; rearms at +3611, +10111 and +20511. Only the first
        # end is a cut: the one boot of the fixture follows it. The other two die with no boot
        # within the window: their cause is not measured, they are ends, not cuts.
        self.assertEqual((3, 1, 2, 0), _ends(report["totals"]))
        self.assertEqual({"count": 3, "median": 491.0, "max": 3591.0, "min": 91.0},
                         report["totals"]["delay_to_recovery_seconds"])

    def test_an_indeterminate_end_is_neither_a_cut_nor_a_verdict(self):
        filler = [_result(_ts(30 + i), "x%d" % i, "x" * 120, DEAD) for i in range(1, 80)]
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB) + filler, DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        # organ 2 runs with organ 1's read cap: the end of the dead session is indeterminate
        report = self.chain(["--max-bytes", "2048", "--window-start-bytes", "1024"])
        self.assertEqual((0, 1, 0, 0, 1, 0), _counts(report["totals"]))
        self.assertEqual((1, 0, 0, 1), _ends(report["totals"]))
        self.assertEqual(0, report["window"]["hours"] or 0)

    def test_an_end_without_a_cadence_is_an_end_not_always_a_cut(self):
        self.write_transcript(_dead(DEAD, 0, DEAD_JOB), DEAD)
        self.write_transcript(_rearmer(NEXT, 3600, NEXT_JOB), NEXT)
        # a session of the demo lane that dies without arming anything, and with no boot after
        # it: its cause is not measured. It is an end of session, not a cut.
        self.write_transcript(
            [_user(_ts(40000), "/worker", SECOND),
             _assistant(_ts(40020), [("t40", "Bash", {"command": "dir"})], SECOND)], SECOND)
        report = self.chain()
        demo = self.lane_of(report, LANE_DEMO)
        self.assertEqual((1, 1, 1, 0, 0, 0), _counts(demo))
        self.assertEqual((2, 1, 1, 0), _ends(demo))


class View(Fixture):

    def setUp(self):
        super().setUp()
        self.obligations_path = self.write_json("obligations.json", _obligations_doc())
        self.traces_path = self.write_json("traces.json", _traces_doc())

    def test_hand_written_reports_are_summed_per_lane(self):
        report = self.view(self.obligations_path, self.traces_path)
        self.assertEqual((1, 4, 2, 1, 0, 1), _counts(report["totals"]))
        delay = report["totals"]["delay_to_recovery_seconds"]
        self.assertEqual({"count": 2, "median": 200.0, "max": 300.0, "min": 100.0}, delay)
        first, second = report["lanes"]
        self.assertEqual("m:a", first["lane"])
        self.assertEqual((1, 3, 2, 1, 0, 0), _counts(first))
        self.assertEqual({"D1-c": 2, "D1-o": 1}, first["by_detector"])
        # of the two recovered, one is attested by the rearm of the SAME cadence
        self.assertEqual(1, first["recovered_same_prompt"])
        self.assertEqual(1, report["totals"]["recovered_same_prompt"])
        self.assertEqual("m:b", second["lane"])
        self.assertEqual((0, 1, 0, 0, 0, 1), _counts(second))
        self.assertEqual({"D1-c": 1}, second["by_detector"])

    def test_only_a_measured_restart_is_a_cut_the_other_ends_are_counted_apart(self):
        # review of 2026-12-30: an end of session without a follow-up is not always a cut.
        # m:a: one restart (a cut) + one end of unknown cause ; m:b: one end of unknown
        # cause + one unreadable end ; the clean closure of m:b is none of the three.
        report = self.view(self.obligations_path, self.traces_path)
        first, second = report["lanes"]
        self.assertEqual((2, 1, 1, 0), _ends(first))
        self.assertEqual((2, 0, 1, 1), _ends(second))
        self.assertEqual((4, 1, 2, 1), _ends(report["totals"]))
        # the three populations add up to the ends, on every row
        for line in report["lanes"] + [report["totals"]]:
            self.assertEqual(line["ends"],
                             line["cuts"] + line["ends_cause_unknown"] + line["ends_unreadable"],
                             line.get("lane", "totals"))

    def test_the_table_names_the_ends_of_session_and_the_cuts_apart(self):
        report = self.view(self.obligations_path, self.traces_path)
        table = lost_work.render_table(report, top=0)
        self.assertIn("ends of session 4 (cuts measured 1, cause not measured 2, "
                      "unreadable end 1)", table)

    def test_a_cause_this_organ_does_not_know_is_an_end_of_unknown_cause(self):
        # a cause organ 1 does not name must not break the invariant: every end falls in
        # exactly one of the three populations (cuts measured, cause not measured, unreadable)
        doc = _obligations_doc()
        doc["sessions"].append(_session("m:a", "cause-a-venir"))
        path = self.write_json("obligations-unknown.json", doc)
        report = self.view(path, self.traces_path)
        first = [line for line in report["lanes"] if line["lane"] == "m:a"][0]
        self.assertEqual((3, 1, 2, 0), _ends(first))
        for line in report["lanes"] + [report["totals"]]:
            self.assertEqual(line["ends"],
                             line["cuts"] + line["ends_cause_unknown"] + line["ends_unreadable"],
                             line.get("lane", "totals"))

    def test_every_obligation_is_exactly_one_of_the_four_states(self):
        report = self.view(self.obligations_path, self.traces_path)
        for line in report["lanes"] + [report["totals"]]:
            self.assertEqual(line["obligations"], line["recovered"] + line["lost"]
                             + line["indeterminate"] + line["untraced"], line.get("lane", "totals"))

    def test_an_untraced_obligation_is_not_read_as_lost(self):
        report = self.view(self.obligations_path, self.traces_path)
        blind = "\n".join(report["blind_spots"])
        self.assertIn("3 tracees, 4 listees", blind)

    def test_the_blind_spots_of_both_organs_are_kept_once_and_the_view_names_itself(self):
        report = self.view(self.obligations_path, self.traces_path)
        self.assertEqual(1, report["blind_spots"].count("angle mort commun"))
        self.assertEqual(1, report["blind_spots"].count("angle mort de l'organe 2"))
        self.assertEqual(1, report["blind_spots"].count("angle mort de l'organe 3"))
        self.assertIn("ne mesure rien de lui-meme", report["blind_spots"][-1])

    def test_the_window_is_the_one_of_organ_2(self):
        report = self.view(self.obligations_path, self.traces_path)
        self.assertEqual({"hours": 720, "measured_at": "2026-12-19T10:00:00.000Z",
                          "traces_measured_at": "2026-12-19T10:05:00.000Z"}, report["window"])
        self.assertEqual(["D1-c"], report["detectors"]["built"])
        self.assertEqual(["D1-o", "D3"], report["detectors"]["documented_ideas"])

    def test_missing_report_exits_2(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lost_work.main([
                "--obligations", os.path.join(self.tmp, "absent.json"),
                "--traces", self.traces_path])
        self.assertEqual(2, code)
        self.assertIn("error:", err.getvalue())

    def test_a_report_of_another_organ_exits_2(self):
        for arguments in ([self.traces_path, self.traces_path],
                          [self.obligations_path, self.obligations_path]):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = lost_work.main(["--obligations", arguments[0], "--traces", arguments[1]])
            self.assertEqual(2, code)
            self.assertIn("error:", err.getvalue())

    def test_a_report_that_is_not_json_exits_2(self):
        path = os.path.join(self.tmp, "not-json.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lost_work.main(["--obligations", path, "--traces", self.traces_path])
        self.assertEqual(2, code)

    def test_json_on_stdout_exit_0(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = lost_work.main([
                "--obligations", self.obligations_path, "--traces", self.traces_path,
                "--json", "-"])
        self.assertEqual(0, code)
        self.assertEqual("lost-work", json.loads(out.getvalue())["organ"])

    def test_table_names_the_detector_the_lanes_and_the_states_without_content(self):
        report = self.view(self.obligations_path, self.traces_path)
        table = lost_work.render_table(report, top=0)
        for expected in ("720 h", "m:a", "m:b", "recovered", "untraced", "D1-c 2", "D1-o 1",
                         "200 s"):
            self.assertIn(expected, table)
        self.assertNotIn(PROMPT_SENTINEL, table)
        self.assertNotIn(PROMPT_SENTINEL, json.dumps(report))

    def test_a_window_without_limit_is_said_so(self):
        document = _obligations_doc()
        document["window_hours"] = 0
        table = lost_work.render_table(self.view(self.write_json("o0.json", document),
                                                 self.traces_path))
        self.assertIn("window: no limit", table)


def _counts(line):
    return tuple(line[key] for key in ("cuts", "obligations", "recovered", "lost", "indeterminate",
                                       "untraced"))


def _ends(line):
    return tuple(line[key] for key in ("ends", "cuts", "ends_cause_unknown", "ends_unreadable"))


def _obligation(lane, detector="D1-c"):
    return {"detector": detector, "class": "cadence", "session_id": "s", "lane": lane,
            "workspace": lane.split(":")[1], "cause": "inconnue", "cut_at": "2026-12-18T00:00:00.000Z",
            "cron_id": "0e93a524", "expression": "11 11,21 * * *",
            # never copied by the organ: a view carries ids, not content
            "prompt": PROMPT_SENTINEL}


def _session(lane, cause="inconnue"):
    return {"session_id": "s", "lane": lane, "workspace": lane.split(":")[1], "cause": cause}


def _trace(lane, calibration, lost_for=None, attested="same-prompt"):
    return {"detector": "D1-c", "lane": lane, "verdict": {"recovered": "carried", "lost": "orphan"}[
        calibration], "calibration_class": calibration, "lost_for_seconds": lost_for,
        "rearm_attested_by": attested,
        # never copied by the organ either
        "rearm_prompt": PROMPT_SENTINEL}


def _obligations_doc():
    return {
        "organ": "open-obligations", "issue": 5336, "schema": 1,
        "measured_at": "2026-12-19T10:00:00.000Z", "machine": "m", "window_hours": 720,
        "detectors": {"built": ["D1-c"], "documented_ideas": ["D1-o", "D3"]},
        "sessions": [_session("m:a", "redemarrage"), _session("m:a"), _session("m:b"),
                     _session("m:b", "fermeture-propre"), _session("m:b", "indeterminee")],
        "obligations": [_obligation("m:a"), _obligation("m:a", "D1-o"), _obligation("m:a"),
                        _obligation("m:b")],
        "blind_spots": ["angle mort commun", "angle mort de l'organe 2"],
    }


def _traces_doc():
    return {
        "organ": "channel-trace", "issue": 5336, "schema": 1,
        "measured_at": "2026-12-19T10:05:00.000Z", "machine": "m",
        "traces": [_trace("m:a", "recovered", 300.0), _trace("m:a", "lost"),
                   _trace("m:a", "recovered", 100.0, "other-cadence")],
        "blind_spots": ["angle mort de l'organe 3", "angle mort commun"],
    }


if __name__ == "__main__":
    unittest.main()
