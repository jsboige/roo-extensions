#!/usr/bin/env python3
"""Tests for session-ends.py (#5336 organ 1).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks them up; the issue criterion runs the same classes
under ``python -m pytest scripts/testing/python/``.

Every fixture is a synthetic transcript in a temporary projects directory, a fake
session registry and a boot file; ``probe_process`` is replaced so no real process
is consulted, and nothing of a real transcript is read.

Fixtures of the issue: a transcript cut by a reboot, one closed cleanly, one
without a closure marker, the shape of the founding case (handover file, then work,
reboot 54 s later), and a session frozen on a twinned stored top -> INDÉTERMINÉE.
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
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "diagnostic", "session-ends.py"
)
_SPEC = importlib.util.spec_from_file_location("session_ends", _SCRIPT)
session_ends = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(session_ends)

TICKS = 134389778078512215  # plausible win32 FILETIME ticks
NOW = "2026-12-20T00:00:00Z"
NOW_EPOCH = session_ends.to_epoch(NOW)
BASE_EPOCH = session_ends.to_epoch("2026-12-11T05:00:00Z")
SID = "f58444d4-1835-404e-b3ee-5e18ef768736"
PROJECT = "d--Dev-demo"
TASK_ID = "claude-%s--%s" % (PROJECT, SID)
CWD = "D:\\Dev\\demo"
HANDOVER_PATH = "C:/Users/u/.claude/projects/p/memory/handover-myia-po-2024.md"
SENTINEL = "SENTINEL-MESSAGE-CONTENT-NEVER-PRINTED"
DASHBOARD = "mcp__roo-state-manager__roosync_dashboard"
# #5914 (#2190, step 4): the dashboard is called under the name of the split server too.
DASHBOARD_SPLIT = "mcp__vibesync__roosync_dashboard"


def _ts(offset):
    return session_ends.iso_from_epoch(BASE_EPOCH + offset)


def _line(record):
    # real transcripts are compact JSON: no space after the colon
    return json.dumps(record, separators=(",", ":"))


def _user(ts, content="go", **extra):
    record = {"type": "user", "cwd": CWD, "sessionId": SID, "timestamp": ts,
              "message": {"role": "user", "content": content}}
    record.update(extra)
    return _line(record)


def _tool_result(ts, text="ok"):
    return _user(ts, [{"type": "tool_result", "tool_use_id": "t1", "content": text}])


def _assistant(ts, stop="end_turn", tools=None, text=None):
    content = [{"type": "tool_use", "name": name, "input": payload} for name, payload in (tools or [])]
    if text is not None:
        content.append({"type": "text", "text": text})
    if not content:
        content = [{"type": "text", "text": "ok"}]
    return _line({"type": "assistant", "cwd": CWD, "sessionId": SID, "timestamp": ts,
                  "message": {"role": "assistant", "content": content, "stop_reason": stop}})


def _done_append(ts):
    return _assistant(ts, "tool_use", [(DASHBOARD, {"action": "append", "tags": ["DONE"],
                                                     "content": "[DONE] cycle clos"})])


def _cut_transcript():
    """invite, two tool calls, the last assistant record stops on tool_use."""
    return [
        _user(_ts(0)),
        _assistant(_ts(10), "tool_use", [("Bash", {"command": "dir"})]),
        _tool_result(_ts(11)),
        _assistant(_ts(20), "tool_use", [("Edit", {"file_path": "D:/x.py"})]),
    ]


def _clean_transcript():
    return [
        _user(_ts(0)),
        _done_append(_ts(10)),
        _tool_result(_ts(11)),
        _assistant(_ts(13), "end_turn", text="cycle clos"),
    ]


class Fixture(unittest.TestCase):

    def setUp(self):
        self._old_computername = os.environ.get("COMPUTERNAME")
        os.environ["COMPUTERNAME"] = "myia-po-2024"
        self.addCleanup(self._restore_computername)
        self.tmp = tempfile.mkdtemp(prefix="session-ends-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, "projects")
        self.project_dir = os.path.join(self.projects, PROJECT)
        os.makedirs(self.project_dir)
        self.sessions = os.path.join(self.tmp, "sessions")
        os.makedirs(self.sessions)
        self.boots_file = os.path.join(self.tmp, "boots.txt")
        self.set_boots([])
        # no real process is consulted: every registry pid reads as gone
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

    def write_frozen(self, entries, name="frozen.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"probe": "frozen-session-ends (#5266)", "frozen_all_1h": entries}, handle)
        return path

    @staticmethod
    def frozen_entry(last_msg_ts, header_last_ts, machine_id="myia-po-2024", task_id=TASK_ID):
        return {"task_id": task_id, "machine_id": machine_id, "harness": "claude",
                "workspace": "d:/Dev/demo", "active": False, "msg_count": 3, "rows": 3,
                "max_seq": 2, "contiguous": True, "header_last_ts": header_last_ts,
                "last_msg_ts": last_msg_ts, "lag_days": 0.1}

    def _argv(self, *extra):
        return ["--projects-dir", self.projects, "--sessions-dir", self.sessions,
                "--boots-file", self.boots_file] + list(extra)

    def report(self, *extra):
        args = session_ends.build_parser().parse_args(self._argv(*extra))
        return session_ends.census(args, now_epoch=NOW_EPOCH)

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = session_ends.main(self._argv(*extra))
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def only(report):
        sessions = report["sessions"]
        assert len(sessions) == 1, [s["session_id"] for s in sessions]
        return sessions[0]


class HelpersTest(unittest.TestCase):
    """Pure helpers: timestamps, row identity, invites, boots."""

    def test_to_epoch_accepts_wevtutil_fraction_and_z(self):
        seven = session_ends.to_epoch("2026-12-18T08:28:57.2995564Z")
        three = session_ends.to_epoch("2026-12-18T08:28:57.299Z")
        self.assertLess(abs(seven - three), 0.001)

    def test_to_epoch_rejects_garbage(self):
        with self.assertRaises(ValueError):
            session_ends.to_epoch("not a timestamp")

    def test_iso_round_trip(self):
        self.assertEqual("2026-12-11T05:00:54.000Z", _ts(54))
        self.assertIsNone(session_ends.iso_from_epoch(None))

    def test_extract_content_truncates_like_the_detector(self):
        text = session_ends.extract_content("x" * 1000)
        self.assertEqual(403, len(text))
        self.assertTrue(text.startswith("x" * 200))
        self.assertTrue(text.endswith("x" * 200))
        self.assertIn("...", text)

    def test_extract_content_tool_result_first_then_text(self):
        content = [{"type": "text", "text": "answer"},
                   {"type": "tool_result", "content": [{"type": "text", "text": "42"}]}]
        self.assertEqual("[tool_result] Result: 42\n\nanswer",
                         session_ends.extract_content(content))
        self.assertEqual("", session_ends.extract_content([{"type": "tool_use", "name": "Bash"}]))

    def test_is_invite(self):
        self.assertTrue(session_ends.is_invite({"type": "user", "message": {"content": "go"}}))
        self.assertTrue(session_ends.is_invite(
            {"type": "user", "message": {"content": [{"type": "text", "text": "go"}]}}))
        self.assertFalse(session_ends.is_invite(
            {"type": "user", "isMeta": True, "message": {"content": "wake"}}))
        self.assertFalse(session_ends.is_invite(
            {"type": "user", "isCompactSummary": True, "message": {"content": "summary"}}))
        self.assertFalse(session_ends.is_invite(
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}))
        self.assertFalse(session_ends.is_invite({"type": "assistant", "message": {}}))

    def test_next_boot_after(self):
        boots = [100.0, 200.0, 300.0]
        self.assertEqual(200.0, session_ends.next_boot_after(boots, 150.0))
        self.assertIsNone(session_ends.next_boot_after(boots, 300.0))
        self.assertIsNone(session_ends.next_boot_after([], 150.0))

    def test_boot_verdict(self):
        self.assertEqual("historique-absent", session_ends.boot_verdict_for(1.0, [], None, None, 300))
        self.assertEqual("aucun-boot-apres", session_ends.boot_verdict_for(1.0, [0.5], None, None, 300))
        self.assertEqual("dans-fenetre", session_ends.boot_verdict_for(1.0, [55.0], 55.0, 54.0, 300))
        self.assertEqual("hors-fenetre", session_ends.boot_verdict_for(1.0, [400.0], 400.0, 399.0, 300))

    def test_query_boot_events_unreadable_is_unknown_never_empty(self):
        original = session_ends.subprocess.run

        def boom(*args, **kwargs):
            raise OSError("no wevtutil")

        session_ends.subprocess.run = boom
        try:
            self.assertEqual((None, False), session_ends.query_boot_events())
        finally:
            session_ends.subprocess.run = original


class CauseTest(Fixture):
    """One synthetic transcript per cause."""

    def test_reboot_cut_is_redemarrage_with_the_gap(self):
        self.write_transcript(_cut_transcript())
        self.set_boots([BASE_EPOCH + 20 + 54])
        session = self.only(self.report())
        self.assertEqual("redemarrage", session["cause"])
        self.assertIsNone(session["reason"])
        self.assertAlmostEqual(54.0, session["boot_gap_seconds"], places=2)
        self.assertEqual("tool_use", session["last_stop_reason"])
        self.assertIsNone(session["closure"])
        self.assertEqual(_ts(0), session["first_ts"])
        self.assertEqual(_ts(20), session["last_ts"])
        self.assertEqual("demo", session["workspace"])
        self.assertEqual("dans-fenetre", session["boot_verdict"])

    def test_founding_case_shape_is_not_a_clean_closure(self):
        # handover file written, then the session keeps working (no new invite),
        # last stop on tool_use, reboot 54 s after the last record (#5336, 11/12)
        self.write_transcript([
            _user(_ts(0)),
            _assistant(_ts(10), "tool_use", [("Write", {"file_path": HANDOVER_PATH})]),
            _tool_result(_ts(11)),
            _assistant(_ts(60), "tool_use", [("Bash", {"command": "build"})]),
            _tool_result(_ts(61)),
            _assistant(_ts(90), "tool_use", [("Edit", {"file_path": "D:/x.py"})]),
        ])
        self.set_boots([BASE_EPOCH + 90 + 54])
        session = self.only(self.report())
        self.assertEqual("redemarrage", session["cause"])
        self.assertEqual("handover-file", session["closure"]["marker"])
        self.assertEqual(0, session["closure"]["invites_after"])
        self.assertEqual(2, session["closure"]["work_tools_after"])
        self.assertFalse(session["closure"]["clean"])

    def test_done_append_then_boot_within_window_is_still_clean(self):
        # a clean handover followed by a reboot 46 s later (measured: 0e52fbcb)
        self.write_transcript(_clean_transcript())
        self.set_boots([BASE_EPOCH + 13 + 46])
        session = self.only(self.report())
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertTrue(session["closure"]["clean"])
        self.assertAlmostEqual(46.0, session["boot_gap_seconds"], places=2)

    def test_done_append_under_the_split_server_name_is_a_clean_closure(self):
        # #5914: after the split (#2190) the dashboard append arrives as
        # mcp__vibesync__roosync_dashboard — the closure marker must still be read.
        self.write_transcript([
            _user(_ts(0)),
            _assistant(_ts(10), "tool_use", [(DASHBOARD_SPLIT, {"action": "append", "tags": ["DONE"],
                                                                  "content": "[DONE] cycle clos"})]),
            _tool_result(_ts(11)),
            _assistant(_ts(13), "end_turn", text="cycle clos"),
        ])
        self.set_boots([BASE_EPOCH + 13 + 46])
        session = self.only(self.report())
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertTrue(session["closure"]["clean"])
        self.assertEqual("DONE-append", session["closure"]["marker"])

    def test_handover_append_marker(self):
        self.write_transcript([
            _user(_ts(0)),
            _assistant(_ts(10), "tool_use", [(DASHBOARD, {"action": "append", "tags": ["HANDOVER"],
                                                           "content": "[HANDOVER] lane rendue"})]),
            _tool_result(_ts(11)),
            _assistant(_ts(13), "end_turn", text="rendue"),
        ])
        session = self.only(self.report())
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertEqual("HANDOVER-append", session["closure"]["marker"])

    def test_handover_file_marker(self):
        self.write_transcript([
            _user(_ts(0)),
            _assistant(_ts(10), "tool_use", [("Edit", {"file_path": HANDOVER_PATH})]),
            _tool_result(_ts(11)),
            _assistant(_ts(13), "end_turn", text="rendue"),
        ])
        session = self.only(self.report())
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertEqual("handover-file", session["closure"]["marker"])

    def test_boot_far_after_a_clean_closure_is_not_a_reboot(self):
        self.write_transcript(_clean_transcript())
        self.set_boots([BASE_EPOCH + 13 + 7200])
        session = self.only(self.report())
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertEqual("hors-fenetre", session["boot_verdict"])

    def test_boot_after_window_is_not_a_reboot(self):
        self.write_transcript(_cut_transcript())
        self.set_boots([BASE_EPOCH + 20 + 419])
        session = self.only(self.report())
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("sans-marqueur", session["reason"])
        self.assertEqual("hors-fenetre", session["boot_verdict"])

    def test_no_marker_no_boot(self):
        self.write_transcript(_cut_transcript())
        self.set_boots([BASE_EPOCH - 86400])  # a history exists, no boot after the last record
        session = self.only(self.report())
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("sans-marqueur", session["reason"])
        self.assertEqual("aucun-boot-apres", session["boot_verdict"])

    def test_boot_history_absent_never_reads_as_no_reboot(self):
        # an empty boot file is an unknown history, not "no boot happened"
        self.write_transcript(_cut_transcript())
        with open(self.boots_file, "w", encoding="utf-8"):
            pass
        report = self.report()
        session = self.only(report)
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("sans-marqueur", session["reason"])
        self.assertEqual("historique-absent", session["boot_verdict"])
        self.assertIsNone(report["boots"]["source"])
        self.assertTrue(any("no boot history" in line for line in report["blind_spots"]))

    def test_boot_history_file_must_hold_timestamps(self):
        with open(self.boots_file, "w", encoding="utf-8") as handle:
            handle.write("not a timestamp\n")
        code, out, err = self.run_main()
        self.assertEqual(2, code)
        self.assertIn("not an ISO-8601 timestamp", err)

    def test_invite_after_marker(self):
        self.write_transcript(_clean_transcript() + [_user(_ts(30), "next cycle"), _assistant(_ts(31), "end_turn")])
        session = self.only(self.report())
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("invite-apres-marqueur", session["reason"])
        self.assertEqual(1, session["closure"]["invites_after"])

    def test_work_after_marker_without_invite(self):
        self.write_transcript(_clean_transcript() + [
            _assistant(_ts(30), "tool_use", [("Bash", {"command": "more"})]),
            _tool_result(_ts(31)),
            _assistant(_ts(33), "end_turn", text=""),
        ])
        session = self.only(self.report())
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("travail-apres-marqueur", session["reason"])

    def test_marker_without_end_turn_after_it(self):
        self.write_transcript([
            _user(_ts(0)),
            _assistant(_ts(10), "tool_use", [("Write", {"file_path": HANDOVER_PATH})]),
            _tool_result(_ts(11)),
        ])
        session = self.only(self.report())
        self.assertEqual("inconnue", session["cause"])
        self.assertEqual("arret-sans-end_turn", session["reason"])
        self.assertIsNone(session["closure"]["last_stop_after"])

    def test_live_process_is_ouverte(self):
        self.write_transcript(_cut_transcript())
        with open(os.path.join(self.sessions, "400001.json"), "w", encoding="utf-8") as handle:
            json.dump({"pid": 400001, "procStart": str(TICKS), "sessionId": SID, "cwd": CWD,
                       "status": "busy", "statusUpdatedAt": int(NOW_EPOCH * 1000)}, handle)
        session_ends.probe_process = lambda pid: TICKS
        session = self.only(self.report())
        self.assertEqual("ouverte", session["cause"])
        self.assertIsNone(session["reason"])

    def test_pid_reused_by_another_process_is_not_alive(self):
        self.write_transcript(_cut_transcript())
        with open(os.path.join(self.sessions, "400001.json"), "w", encoding="utf-8") as handle:
            json.dump({"pid": 400001, "procStart": str(TICKS), "sessionId": SID,
                       "status": "busy", "statusUpdatedAt": int(NOW_EPOCH * 1000)}, handle)
        session_ends.probe_process = lambda pid: TICKS + 5_000_000
        self.assertNotEqual("ouverte", self.only(self.report())["cause"])

    def test_window_cap_without_marker_is_indeterminee(self):
        filler = [_tool_result(_ts(i), "x" * 120) for i in range(1, 80)]
        self.write_transcript(_cut_transcript() + filler)
        session = self.only(self.report("--max-bytes", "2048", "--window-start-bytes", "1024"))
        self.assertEqual("indeterminee", session["cause"])
        self.assertEqual("fenetre-de-lecture-insuffisante", session["reason"])

    def test_window_grows_until_the_marker(self):
        # marker further than the first window, file under the cap: read whole file
        filler = [_tool_result(_ts(100 + i), "x" * 120) for i in range(80)]
        self.write_transcript(_clean_transcript() + filler + [_assistant(_ts(300), "end_turn")])
        session = self.only(self.report("--max-bytes", "65536", "--window-start-bytes", "1024"))
        self.assertEqual("fermeture-propre", session["cause"])


class StoreFrozenTest(Fixture):
    """Twinned stored top (#5266): INDÉTERMINÉE, counted apart, never « coupée »."""

    def _twinned(self):
        # two assistant rows with one identity (role, timestamp, empty detector content)
        twin_ts = _ts(40)
        self.write_transcript([
            _user(_ts(0)),
            _assistant(twin_ts, "tool_use", [("Bash", {"command": "a"})]),
            _assistant(twin_ts, "tool_use", [("Bash", {"command": "b"})]),
            _tool_result(_ts(41)),
            _assistant(_ts(60), "tool_use", [("Edit", {"file_path": "D:/x.py"})]),
        ])
        return twin_ts

    def test_twinned_top_is_indeterminee_never_redemarrage(self):
        twin_ts = self._twinned()
        self.set_boots([BASE_EPOCH + 60 + 49])
        frozen = self.write_frozen([self.frozen_entry(twin_ts, _ts(60))])
        report = self.report("--store-frozen", frozen)
        session = self.only(report)
        self.assertEqual("indeterminee", session["cause"])
        self.assertEqual("sommet-jumeau", session["reason"])
        self.assertTrue(session["store"]["frozen"])
        self.assertIs(session["store"]["top_twin"], True)
        self.assertEqual("twinned", session["store"]["top_twin_check"])
        # counted apart, with its reason
        self.assertEqual(1, report["counts"]["by_cause"]["indeterminee"])
        self.assertEqual({"sommet-jumeau": 1}, report["counts"]["indeterminee_by_reason"])
        self.assertEqual(0, report["counts"]["by_cause"]["redemarrage"])

    def test_same_transcript_without_the_probe_reads_redemarrage(self):
        twin_ts = self._twinned()
        self.set_boots([BASE_EPOCH + 60 + 49])
        report = self.report()
        self.assertEqual("redemarrage", self.only(report)["cause"])
        self.assertTrue(any("not evaluated" in line for line in report["blind_spots"]))

    def test_single_top_leaves_the_transcript_verdict(self):
        self.write_transcript(_cut_transcript())
        self.set_boots([BASE_EPOCH + 20 + 54])
        frozen = self.write_frozen([self.frozen_entry(_ts(10), _ts(20))])
        session = self.only(self.report("--store-frozen", frozen))
        self.assertEqual("redemarrage", session["cause"])
        self.assertIs(session["store"]["top_twin"], False)
        self.assertEqual("not-twinned", session["store"]["top_twin_check"])

    def test_two_rows_with_different_identities_are_not_twinned(self):
        # two rows at the stored top, but not the same row: the writer's anchor is unique
        top_ts = _ts(10)
        done = (DASHBOARD, {"action": "append", "tags": ["DONE"], "content": "[DONE] cycle clos"})
        self.write_transcript([
            _user(_ts(0)),
            _assistant(top_ts, "tool_use", [done], text="first"),
            _assistant(top_ts, "tool_use", [done], text="second"),
            _tool_result(_ts(11)),
            _assistant(_ts(13), "end_turn"),
        ])
        frozen = self.write_frozen([self.frozen_entry(top_ts, _ts(13))])
        session = self.only(self.report("--store-frozen", frozen))
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertIs(session["store"]["top_twin"], False)
        self.assertEqual("not-twinned", session["store"]["top_twin_check"])

    def _pad_after(self, count=60):
        """Append ``count`` tool results after everything: the stored top ends far from EOF."""
        with open(os.path.join(self.project_dir, SID + ".jsonl"), "a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(_tool_result(_ts(100 + i), "x" * 200) for i in range(count)) + "\n")
        return 100 + count - 1

    def test_frozen_top_beyond_the_read_budget_gives_no_reboot_verdict(self):
        twin_ts = self._twinned()
        last = self._pad_after()
        self.set_boots([BASE_EPOCH + last + 49])
        frozen = self.write_frozen([self.frozen_entry(twin_ts, _ts(last))])
        report = self.report("--store-frozen", frozen, "--twin-scan-max-bytes", "1024",
                             "--twin-chunk-bytes", "512")
        session = self.only(report)
        self.assertEqual("indeterminee", session["cause"])
        self.assertEqual("fin-figee-store", session["reason"])
        self.assertEqual("out-of-budget", session["store"]["top_twin_check"])
        self.assertEqual(0, report["counts"]["by_cause"]["redemarrage"])
        self.assertEqual({"fin-figee-store": 1}, report["counts"]["indeterminee_by_reason"])
        self.assertIn("beyond the read budget 1", report["blind_spots"][0])

    def test_clean_closure_stands_on_a_frozen_end(self):
        self.write_transcript(_clean_transcript())
        self._pad_after()
        self.set_boots([BASE_EPOCH + 13 + 46])
        frozen = self.write_frozen([self.frozen_entry(_ts(10), _ts(13))])
        session = self.only(self.report("--store-frozen", frozen,
                                        "--twin-scan-max-bytes", "1024", "--twin-chunk-bytes", "512"))
        self.assertEqual("fermeture-propre", session["cause"])
        self.assertEqual("out-of-budget", session["store"]["top_twin_check"])

    def test_frozen_entry_of_another_seat_is_listed_indeterminee(self):
        self.write_transcript(_clean_transcript())
        other = self.frozen_entry("2026-12-19T10:00:00.000Z", "2026-12-19T11:00:00.000Z",
                                  machine_id="myia-po-2026",
                                  task_id="claude-d--Dev-claudish--09c559c5-0000-0000-0000-000000000000")
        frozen = self.write_frozen([other])
        report = self.report("--store-frozen", frozen)
        by_id = {s["session_id"][:8]: s for s in report["sessions"]}
        self.assertEqual("fermeture-propre", by_id[SID[:8]]["cause"])
        self.assertEqual("indeterminee", by_id["09c559c5"]["cause"])
        self.assertEqual("fin-figee-store", by_id["09c559c5"]["reason"])
        self.assertEqual("myia-po-2026", by_id["09c559c5"]["machine"])
        self.assertEqual("store-frozen", by_id["09c559c5"]["source"])
        self.assertEqual(2, report["counts"]["sessions"])

    def test_frozen_local_entry_without_transcript(self):
        entry = self.frozen_entry("2026-12-19T10:00:00.000Z", "2026-12-19T11:00:00.000Z",
                                  task_id="claude-%s--6adeafde-0000-0000-0000-000000000000" % PROJECT)
        frozen = self.write_frozen([entry])
        session = self.only(self.report("--store-frozen", frozen))
        self.assertEqual("indeterminee", session["cause"])
        self.assertEqual("fin-figee-store", session["reason"])
        self.assertEqual("store-frozen", session["source"])

    def test_live_session_on_a_frozen_end_stays_ouverte(self):
        twin_ts = self._twinned()
        frozen = self.write_frozen([self.frozen_entry(twin_ts, _ts(60))])
        with open(os.path.join(self.sessions, "400001.json"), "w", encoding="utf-8") as handle:
            json.dump({"pid": 400001, "procStart": str(TICKS), "sessionId": SID,
                       "status": "idle", "statusUpdatedAt": int(NOW_EPOCH * 1000)}, handle)
        session_ends.probe_process = lambda pid: TICKS
        session = self.only(self.report("--store-frozen", frozen))
        self.assertEqual("ouverte", session["cause"])
        self.assertIsNone(session["store"]["top_twin"])  # not checked: no end to read


class StoreListTest(Fixture):
    """conversation_browser list dump: sessions of other seats."""

    def _store_list(self):
        path = os.path.join(self.tmp, "list.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"conversations": [{
                "taskId": "claude-c--dev-roo-extensions--7e1b69d0-9977-4168-8b85-95718f25dda2",
                "source": "claude", "firstUserMessage": SENTINEL,
                "metadata": {"createdAt": "2026-12-15T11:07:50.313Z",
                             "lastActivity": "2026-12-19T23:24:03.981Z", "messageCount": 2981,
                             "totalSize": 114443968, "workspace": "c:/dev/roo-extensions",
                             "workspaceShort": "roo-extensions", "machineId": "myia-web1"}}],
                "pagination": {"page": 1, "per_page": 10, "total_count": 1}}, handle)
        return path

    def test_store_session_of_another_seat_is_indeterminee(self):
        self.write_transcript(_clean_transcript())
        report = self.report("--store-list", self._store_list())
        other = [s for s in report["sessions"] if s["source"] == "store"]
        self.assertEqual(1, len(other))
        self.assertEqual("indeterminee", other[0]["cause"])
        self.assertEqual("siege-sans-transcript", other[0]["reason"])
        self.assertEqual("myia-web1", other[0]["machine"])
        self.assertEqual("roo-extensions", other[0]["workspace"])
        self.assertEqual(114443968, other[0]["size_bytes"])
        self.assertEqual(1, report["counts"]["by_cause"]["indeterminee"])
        self.assertEqual({"siege-sans-transcript": 1}, report["counts"]["indeterminee_by_reason"])

    def test_local_transcript_is_not_duplicated_by_the_store_list(self):
        self.write_transcript(_clean_transcript())
        path = os.path.join(self.tmp, "list-local.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"conversations": [{"taskId": TASK_ID, "source": "claude",
                                          "firstUserMessage": SENTINEL,
                                          "metadata": {"machineId": "myia-po-2024"}}]}, handle)
        report = self.report("--store-list", path)
        self.assertEqual(1, report["counts"]["sessions"])
        self.assertEqual("transcript", report["sessions"][0]["source"])

    def test_since_hours_keeps_recent_sessions_only(self):
        self.write_transcript(_clean_transcript())
        report = self.report("--store-list", self._store_list(), "--since-hours", "48")
        # the fixture transcript ends on 2026-12-11, the store session was active on 2026-12-19
        self.assertEqual(1, report["counts"]["sessions"])
        self.assertEqual("store", report["sessions"][0]["source"])


class OutputTest(Fixture):

    def test_table_and_json_never_carry_message_content(self):
        self.write_transcript([
            _user(_ts(0), SENTINEL),
            _done_append(_ts(10)),
            _tool_result(_ts(11), SENTINEL),
            _assistant(_ts(13), "end_turn", text=SENTINEL),
        ])
        list_path = os.path.join(self.tmp, "list.json")
        with open(list_path, "w", encoding="utf-8") as handle:
            json.dump({"conversations": [{
                "taskId": "claude-c--Dev-demo--7e1b69d0-9977-4168-8b85-95718f25dda2",
                "firstUserMessage": SENTINEL,
                "metadata": {"machineId": "myia-web1", "lastActivity": NOW,
                             "workspace": SENTINEL, "workspaceShort": "x"}}]}, handle)
        json_path = os.path.join(self.tmp, "report.json")
        code, out, err = self.run_main("--top", "0", "--json", json_path, "--store-list", list_path)
        self.assertEqual(0, code, err)
        self.assertNotIn(SENTINEL, out)
        self.assertNotIn(CWD, out)          # no full path
        with open(json_path, "r", encoding="utf-8") as handle:
            dumped = handle.read()
        self.assertNotIn(SENTINEL, dumped)
        self.assertNotIn(CWD, dumped)
        self.assertIn("fermeture-propre", out)
        self.assertIn("blind spots:", out)

    def test_json_on_stdout(self):
        self.write_transcript(_cut_transcript())
        self.set_boots([BASE_EPOCH + 20 + 54])
        code, out, err = self.run_main("--json", "-")
        self.assertEqual(0, code, err)
        report = json.loads(out)
        self.assertEqual("session-ends", report["organ"])
        self.assertEqual(5, len(report["counts"]["by_cause"]))  # every cause seeded
        self.assertEqual(1, report["counts"]["by_cause"]["redemarrage"])
        self.assertEqual({}, report["counts"]["indeterminee_by_reason"])

    def test_lane_summary_groups_machine_and_workspace(self):
        self.write_transcript(_clean_transcript())
        self.write_transcript(_cut_transcript(), sid="6adeafde-0000-0000-0000-000000000000")
        report = self.report()
        self.assertEqual(2, report["counts"]["sessions"])
        self.assertEqual(1, len(report["lanes"]))
        self.assertEqual("myia-po-2024:demo", report["lanes"][0]["lane"])
        self.assertEqual(2, report["lanes"][0]["sessions"])

    def test_unreadable_projects_dir_measures_nothing(self):
        code, out, err = self.run_main("--projects-dir", os.path.join(self.tmp, "nope"))
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("cannot read projects directory", err)

    def test_malformed_store_input_measures_nothing(self):
        path = os.path.join(self.tmp, "bad.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([], handle)
        code, out, err = self.run_main("--store-frozen", path)
        self.assertEqual(2, code)
        self.assertIn("not a JSON object", err)
        code, out, err = self.run_main("--store-list", path)
        self.assertEqual(2, code)
        self.assertIn("no conversations[] array", err)

    def test_sub_agent_transcripts_are_not_sessions(self):
        self.write_transcript(_clean_transcript())
        sub_dir = os.path.join(self.project_dir, SID, "subagents")
        os.makedirs(sub_dir)
        with open(os.path.join(sub_dir, "agent-1.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(_cut_transcript()) + "\n")
        report = self.report()
        self.assertEqual(1, report["counts"]["sessions"])
        self.assertTrue(any("sub-agent transcripts excluded" in line for line in report["blind_spots"]))


if __name__ == "__main__":
    unittest.main()