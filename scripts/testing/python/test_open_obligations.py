#!/usr/bin/env python3
"""Tests for open-obligations.py (#5336 organ 2, detector D1-c).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks them up; the issue criterion runs the same classes
under ``python -m pytest scripts/testing/python/``.

Every fixture is a synthetic transcript in a temporary projects directory, a fake
session registry and a boot file; ``probe_process`` is replaced so no real process is
consulted, and nothing of a real transcript is read. The shapes of the cron tool
records are the ones measured on this seat on 2026-12-29 (compact JSON, result
``Scheduled recurring job <id8> (<cron>) ...``, ``CronDelete`` input key ``id``).
"""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import importlib.util

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "diagnostic", "open-obligations.py"
)
_SPEC = importlib.util.spec_from_file_location("open_obligations", _SCRIPT)
open_obligations = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(open_obligations)
session_ends = open_obligations.session_ends

TICKS = 134389778078512215
NOW_EPOCH = session_ends.to_epoch("2026-12-20T00:00:00Z")
BASE_EPOCH = session_ends.to_epoch("2026-12-11T05:00:00Z")
SID = "f58444d4-1835-404e-b3ee-5e18ef768736"
PROJECT = "d--Dev-demo"
CWD = "D:\\Dev\\demo"
DASHBOARD = "mcp__roo-state-manager__roosync_dashboard"
# #5914 (#2190, step 4): the dashboard is called under the name of the split server too.
DASHBOARD_SPLIT = "mcp__vibesync__roosync_dashboard"
EXPRESSION = "11 11,21 * * *"
PROMPT_SENTINEL = "SENTINEL-PROMPT-NEVER-PRINTED"
JOB = "a6598250"
OTHER = "ef3f1919"
ONE_SHOT = "0s0h07a1"


def _ts(offset):
    return session_ends.iso_from_epoch(BASE_EPOCH + offset)


def _line(record):
    # real transcripts are compact JSON: no space after the colon
    return json.dumps(record, separators=(",", ":"))


def _user(ts, content, sid=SID):
    return _line({"type": "user", "cwd": CWD, "sessionId": sid, "timestamp": ts,
                  "message": {"role": "user", "content": content}})


def _assistant(ts, tools, stop="tool_use", sid=SID, text=None):
    content = [{"type": "tool_use", "id": tool_id, "name": name, "input": payload}
               for tool_id, name, payload in tools]
    if text is not None:
        content.append({"type": "text", "text": text})
    if not content:
        content = [{"type": "text", "text": "ok"}]
    return _line({"type": "assistant", "cwd": CWD, "sessionId": sid, "timestamp": ts,
                  "message": {"role": "assistant", "content": content, "stop_reason": stop}})


def _result(ts, tool_use_id, text, is_error=False, sid=SID):
    block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if is_error:
        block["is_error"] = True
    return _user(ts, [block], sid)


def _create(tool_id, expression=EXPRESSION, recurring=True, sid=SID):
    return _assistant(_ts(10), [(tool_id, "CronCreate", {
        "cron": expression, "prompt": PROMPT_SENTINEL, "recurring": recurring})], sid=sid)


def _create_result(tool_id, job=JOB, expression=EXPRESSION, kind="recurring", offset=11, sid=SID):
    return _result(_ts(offset), tool_id,
                   "Scheduled %s job %s (%s). Next run: Tuesday 30 December at 11:41." % (
                       kind, job, expression), sid=sid)


def _listing(tool_id, text, offset=30, sid=SID):
    lines = [_assistant(_ts(offset), [(tool_id, "CronList", {})], sid=sid)]
    lines.append(_result(_ts(offset + 1), tool_id, text, sid=sid))
    return lines


def _listed(job=JOB, expression=EXPRESSION, kind="recurring"):
    return "%s \u2014 %s (%s) [session-only], next run Dec 30 11:41am: /executor" % (
        job, expression, kind)


def _cut_with_cron(sid=SID):
    """invite, the cron is armed, a tool call, the last assistant record stops on tool_use."""
    return [
        _user(_ts(0), "/executor", sid),
        _create("t1", sid=sid),
        _create_result("t1", sid=sid),
        _assistant(_ts(20), [("t2", "Bash", {"command": "dir"})], sid=sid),
    ]


def _done_append(ts, sid=SID, tool=DASHBOARD):
    return _assistant(ts, [("td", tool, {"action": "append", "tags": ["DONE"],
                                          "content": "[DONE] cycle clos"})], sid=sid)


class Fixture(unittest.TestCase):

    def setUp(self):
        self._old_computername = os.environ.get("COMPUTERNAME")
        os.environ["COMPUTERNAME"] = "myia-po-2024"
        self.addCleanup(self._restore_computername)
        self.tmp = tempfile.mkdtemp(prefix="open-obligations-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, "projects")
        self.project_dir = os.path.join(self.projects, PROJECT)
        os.makedirs(self.project_dir)
        self.sessions = os.path.join(self.tmp, "sessions")
        os.makedirs(self.sessions)
        self.boots_file = os.path.join(self.tmp, "boots.txt")
        self.set_boots([BASE_EPOCH + 60])  # a boot 60 s after the last record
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

    def set_boots(self, epochs):
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            for epoch in epochs:
                handle.write(session_ends.iso_from_epoch(epoch) + "\n")

    def write_transcript(self, lines, sid=SID):
        path = os.path.join(self.project_dir, sid + ".jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
        return path

    def write_registry(self, pid, sid=SID):
        with open(os.path.join(self.sessions, "%d.json" % pid), "w", encoding="utf-8") as handle:
            json.dump({"pid": pid, "procStart": str(TICKS), "sessionId": sid, "cwd": CWD,
                       "status": "busy", "statusUpdatedAt": int(NOW_EPOCH * 1000)}, handle)

    def report(self, *extra, now_epoch=NOW_EPOCH):
        argv = ["--projects-dir", self.projects, "--sessions-dir", self.sessions,
                "--boots-file", self.boots_file, "--since-hours", "0"] + list(extra)
        args = open_obligations.build_parser().parse_args(argv)
        return open_obligations.collect(args, now_epoch=now_epoch)

    @staticmethod
    def only(report, key="obligations"):
        return report[key][0] if report[key] else None


class CadenceArmedAtTheCut(Fixture):

    def test_recurring_cron_armed_and_not_deleted_is_one_D1_c_obligation(self):
        self.write_transcript(_cut_with_cron())
        report = self.report()
        self.assertEqual(1, report["counts"]["obligations"])
        line = self.only(report)
        self.assertEqual("D1-c", line["detector"])
        self.assertEqual("cadence", line["class"])
        self.assertEqual(JOB, line["cron_id"])
        self.assertEqual(EXPRESSION, line["expression"])
        self.assertEqual(_ts(10), line["called_at"])
        self.assertEqual(_ts(11), line["armed_at"])
        self.assertEqual("redemarrage", line["cause"])
        self.assertEqual(_ts(20), line["cut_at"])
        self.assertEqual(SID, line["session_id"])
        self.assertEqual("myia-po-2024:demo", line["lane"])
        self.assertFalse(line["deleted_before_end"])
        self.assertIsNone(line["in_last_list"])

    def test_each_line_names_its_detector_and_the_only_built_one_is_D1_c(self):
        self.write_transcript(_cut_with_cron())
        report = self.report()
        self.assertEqual(["D1-c"], report["detectors"]["built"])
        self.assertEqual({"D1-c": 1}, report["counts"]["obligations_by_detector"])
        self.assertTrue(all(line["detector"] == "D1-c" for line in report["obligations"]))
        self.assertIn("D1-o", report["detectors"]["documented_ideas"])

    def test_prompt_and_message_content_are_never_in_the_report(self):
        self.write_transcript(_cut_with_cron() + _listing("t3", _listed(), offset=25))
        report = self.report()
        dumped = json.dumps(report)
        self.assertNotIn(PROMPT_SENTINEL, dumped)
        self.assertNotIn("/executor", dumped)
        self.assertNotIn("Scheduled", dumped)
        self.assertEqual(12, len(report["obligations"][0]["prompt_sha256"]))

    def test_cron_deleted_before_the_end_is_not_an_obligation(self):
        lines = _cut_with_cron()[:-1] + [
            _assistant(_ts(15), [("t3", "CronDelete", {"id": JOB})]),
            _result(_ts(16), "t3", "Successfully deleted %s." % JOB),
        ]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        session = self.only(report, key="sessions")
        self.assertEqual(1, session["cadences_deleted_before_end"])

    def test_delete_whose_result_never_came_leaves_the_cadence_standing(self):
        lines = _cut_with_cron() + [_assistant(_ts(21), [("t3", "CronDelete", {"id": JOB})])]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(1, report["counts"]["obligations"])
        session = self.only(report, key="sessions")
        self.assertEqual(1, session["deletes_unconfirmed"])

    def test_one_shot_is_not_D1_c_and_is_counted_as_not_built(self):
        lines = [
            _user(_ts(0), "/executor"),
            _create("t1", expression="57 8 30 12 *", recurring=False),
            _create_result("t1", job=ONE_SHOT, expression="57 8 30 12 *", kind="one-shot"),
        ]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        self.assertEqual(1, report["counts"]["one_shots_armed_not_built"])
        self.assertTrue(any("D1-o" in spot for spot in report["blind_spots"]))

    def test_recurring_flag_defaults_to_true_when_absent(self):
        lines = [
            _user(_ts(0), "/executor"),
            _assistant(_ts(10), [("t1", "CronCreate", {
                "cron": EXPRESSION, "prompt": PROMPT_SENTINEL})]),
            _create_result("t1"),
        ]
        self.write_transcript(lines)
        self.assertEqual(1, self.report()["counts"]["obligations"])


class WhatIsNotAnObligation(Fixture):

    def test_create_whose_result_never_came_is_listed_not_counted(self):
        lines = [_user(_ts(0), "/executor"), _create("t1")]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        session = self.only(report, key="sessions")
        self.assertEqual(1, len(session["undetermined"]))
        self.assertIn("sans resultat", session["undetermined"][0]["why"])
        self.assertEqual(1, report["counts"]["undetermined"])

    def test_create_in_error_armed_nothing(self):
        lines = [
            _user(_ts(0), "/executor"),
            _create("t1"),
            _result(_ts(11), "t1", "Error: invalid cron expression", is_error=True),
            _assistant(_ts(20), [("t2", "Bash", {"command": "dir"})]),
        ]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        session = self.only(report, key="sessions")
        self.assertEqual(1, len(session["undetermined"]))
        self.assertIn("echec", session["undetermined"][0]["why"])

    def test_error_result_holding_an_8_hex_token_is_not_a_job(self):
        lines = [
            _user(_ts(0), "/executor"),
            _create("t1"),
            _result(_ts(11), "t1", "Error 8fa1c0de: not scheduled", is_error=True),
        ]
        self.write_transcript(lines)
        self.assertEqual(0, self.report()["counts"]["obligations"])

    def test_live_session_is_not_an_end(self):
        path = self.write_transcript(_cut_with_cron())
        self.write_registry(400001)
        session_ends.probe_process = lambda pid: TICKS
        report = self.report("--transcript", path)
        self.assertEqual(0, report["counts"]["sessions_studied"])
        self.assertEqual(0, report["counts"]["obligations"])

    def test_clean_closure_with_an_armed_cadence_is_counted_not_reported(self):
        lines = [
            _user(_ts(0), "/executor"),
            _create("t1"),
            _create_result("t1"),
            _done_append(_ts(20)),
            _result(_ts(21), "td", "ok"),
            _assistant(_ts(23), [], stop="end_turn", text="cycle clos"),
        ]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        self.assertEqual(1, report["counts"]["clean_closures_with_cadence"])
        self.assertTrue(any("fermeture(s) propre(s)" in spot for spot in report["blind_spots"]))

    def test_clean_closure_under_the_split_server_name_is_still_a_clean_closure(self):
        # #5914: the closure marker is posted under mcp__vibesync__roosync_dashboard
        # once the seat has switched; the organ must read it the same.
        lines = [
            _user(_ts(0), "/executor"),
            _create("t1"),
            _create_result("t1"),
            _done_append(_ts(20), tool=DASHBOARD_SPLIT),
            _result(_ts(21), "td", "ok"),
            _assistant(_ts(23), [], stop="end_turn", text="cycle clos"),
        ]
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])
        self.assertEqual(1, report["counts"]["clean_closures_with_cadence"])

    def test_sub_agent_transcript_is_not_a_session(self):
        self.write_transcript([_user(_ts(0), "hello")])
        folder = os.path.join(self.project_dir, SID, "subagents")
        os.makedirs(folder)
        with open(os.path.join(folder, "agent-abc.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(_cut_with_cron()) + "\n")
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])


class Witnesses(Fixture):

    def test_last_cron_list_after_the_create_witnesses_the_cadence(self):
        self.write_transcript(_cut_with_cron() + _listing("t3", _listed(), offset=25))
        line = self.only(self.report())
        self.assertIs(line["in_last_list"], True)
        self.assertEqual(_ts(26), line["last_list_at"])

    def test_last_cron_list_without_the_cadence_says_absent(self):
        self.write_transcript(_cut_with_cron() + _listing("t3", _listed(OTHER), offset=25))
        line = self.only(self.report())
        self.assertIs(line["in_last_list"], False)

    def test_cron_list_before_the_create_is_no_witness(self):
        self.write_transcript(_listing("t0", "No scheduled jobs.", offset=5) + _cut_with_cron())
        line = self.only(self.report())
        self.assertIsNone(line["in_last_list"])
        self.assertIsNone(line["last_list_at"])

    def test_a_cadence_read_but_no_longer_listed_and_deleted_in_plain_sight(self):
        lines = _cut_with_cron()[:-1] + [
            _assistant(_ts(15), [("t3", "CronDelete", {"id": JOB})]),
            _result(_ts(16), "t3", "Successfully deleted %s." % JOB),
        ] + _listing("t4", "No scheduled jobs.", offset=25)
        self.write_transcript(lines)
        report = self.report()
        self.assertEqual(0, report["counts"]["obligations"])


class Population(Fixture):

    def test_obligations_are_listed_latest_cut_first_with_their_cause(self):
        self.write_transcript(_cut_with_cron(), sid=SID)
        older = "73aaa423-0000-4000-8000-000000000001"
        lines = [
            _user(session_ends.iso_from_epoch(BASE_EPOCH - 86400), "/executor", older),
            _create("t1", sid=older),
            _create_result("t1", job=OTHER, sid=older),
        ]
        # shift the older session one day back
        shifted = []
        for line in lines:
            record = json.loads(line)
            record["timestamp"] = session_ends.iso_from_epoch(
                session_ends.to_epoch(record["timestamp"]) - 86400)
            shifted.append(_line(record))
        self.write_transcript(shifted, sid=older)
        self.set_boots([BASE_EPOCH + 60, BASE_EPOCH - 86400 + 60])
        report = self.report()
        self.assertEqual(2, report["counts"]["obligations"])
        self.assertEqual([SID, older], [line["session_id"] for line in report["obligations"]])
        self.assertEqual({"redemarrage": 2}, report["counts"]["obligations_by_cause"])

    def test_an_indeterminate_end_is_counted_as_an_end_apart_never_as_a_cut(self):
        # review of 2026-12-30: the end used to be called "neither counted as an end nor
        # dropped". Organ 4 counts it in ``ends`` (apart, as ``ends_unreadable``); the
        # obligation is listed with its reason and counted, never dropped.
        filler = [_result(_ts(30 + i), "x%d" % i, "x" * 120) for i in range(1, 80)]
        self.write_transcript(_cut_with_cron() + filler)
        report = self.report("--max-bytes", "2048", "--window-start-bytes", "1024")
        session = self.only(report, key="sessions")
        self.assertEqual("indeterminee", session["cause"])
        self.assertEqual("fenetre-de-lecture-insuffisante", session["reason"])
        line = self.only(report)
        self.assertEqual("indeterminee", line["cause"])
        self.assertEqual("fenetre-de-lecture-insuffisante", line["reason"])
        self.assertEqual(1, report["counts"]["obligations"])
        self.assertEqual({"indeterminee": 1}, report["counts"]["obligations_by_cause"])
        spot = [item for item in report["blind_spots"] if "fin indeterminee" in item]
        self.assertEqual(1, len(spot))
        self.assertIn("comptee comme fin de session", spot[0])
        self.assertNotIn("ni comptees comme fin de session", spot[0])

    def test_window_keeps_only_the_sessions_ended_inside_it(self):
        self.write_transcript(_cut_with_cron())
        report = self.report("--since-hours", "48")
        self.assertEqual(0, report["counts"]["sessions_studied"])
        report = self.report("--since-hours", "48", now_epoch=BASE_EPOCH + 3600)
        self.assertEqual(1, report["counts"]["sessions_studied"])

    def test_transcript_restriction_reads_only_the_named_file(self):
        self.write_transcript(_cut_with_cron())
        other = "73aaa423-0000-4000-8000-000000000002"
        path = self.write_transcript(_cut_with_cron(sid=other), sid=other)
        report = self.report("--transcript", path)
        self.assertEqual(1, report["counts"]["sessions_studied"])
        self.assertEqual(other, self.only(report)["session_id"])

    def test_session_ends_report_is_reused_instead_of_a_new_census(self):
        self.write_transcript(_cut_with_cron())
        fresh = self.report()
        organ_one = os.path.join(self.tmp, "session-ends.json")
        namespace = open_obligations._census_namespace(open_obligations.build_parser().parse_args([
            "--projects-dir", self.projects, "--sessions-dir", self.sessions,
            "--boots-file", self.boots_file, "--since-hours", "0"]))
        with open(organ_one, "w", encoding="utf-8") as handle:
            json.dump(session_ends.census(namespace, now_epoch=NOW_EPOCH), handle)
        reused = self.report("--session-ends", organ_one)
        self.assertEqual(fresh["obligations"], reused["obligations"])
        self.assertIn("session-ends report", reused["source"])
        self.assertEqual("census of organ 1, run here", fresh["source"])

    def test_unreadable_session_ends_report_exits_2(self):
        missing = os.path.join(self.tmp, "absent.json")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = open_obligations.main([
                "--projects-dir", self.projects, "--sessions-dir", self.sessions,
                "--boots-file", self.boots_file, "--session-ends", missing])
        self.assertEqual(2, code)
        self.assertIn("error:", err.getvalue())


class Rendering(Fixture):

    def test_table_prints_ids_timestamps_and_expressions_only(self):
        self.write_transcript(_cut_with_cron() + _listing("t3", _listed(), offset=25))
        report = self.report()
        table = open_obligations.render_table(report, top=0)
        self.assertIn("D1-c", table)
        self.assertIn(JOB, table)
        self.assertIn(EXPRESSION, table)
        self.assertIn("listed " + _ts(26), table)
        self.assertNotIn(PROMPT_SENTINEL, table)

    def test_json_on_stdout_and_exit_0(self):
        self.write_transcript(_cut_with_cron())
        out = io.StringIO()
        with redirect_stdout(out):
            code = open_obligations.main([
                "--projects-dir", self.projects, "--sessions-dir", self.sessions,
                "--boots-file", self.boots_file, "--since-hours", "0", "--json", "-"])
        self.assertEqual(0, code)
        report = json.loads(out.getvalue())
        self.assertEqual("open-obligations", report["organ"])
        self.assertEqual(5336, report["issue"])
        self.assertEqual(1, report["counts"]["obligations"])


if __name__ == "__main__":
    unittest.main()
