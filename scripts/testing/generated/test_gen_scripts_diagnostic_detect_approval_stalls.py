"""Unit tests of `scripts/diagnostic/detect-approval-stalls.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.

Extended on 2026-12-28 for #5747: the blocks of adjudicate_state, _norm_ps_fraction,
build_note_id, _windows_rows, build_note_content, liveness_of and scan_session were
added to or written against the code of commit 4dba07b6, and every figure of this
file was measured again on that commit.
"""

import importlib.util
import json
import pytest
import sys
from datetime import datetime, timezone
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/detect-approval-stalls.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_detect_approval_stalls", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()


@pytest.fixture(autouse=True)
def _module_as_loaded():
    """What a test replaces in the module does not outlive the test."""
    before = dict(vars(mod))
    yield
    vars(mod).clear()
    vars(mod).update(before)


# _parse_process_override: 13 of 13 modified versions detected
def test_parse_process_override_none_case_insensitive_after_strip():
    assert mod._parse_process_override("  None ") == []


def test_parse_process_override_uses_question_mark_for_missing_pid():
    assert mod._parse_process_override("@1") == [{"pid": "?", "started": 1.0}]


def test_parse_process_override_blank_chunk_continues_to_next_chunk():
    assert mod._parse_process_override("100@1, , 200@2") == [
        {"pid": "100", "started": 1.0},
        {"pid": "200", "started": 2.0},
    ]


# _rec: 13 of 13 modified versions detected
def test_rec_includes_id_when_mid_is_given():
    mid = "m1"
    payload = mod._rec("user", ["question"], "ts", "u2", mid=mid)
    parsed = json.loads(payload)
    assert parsed["message"]["id"] == mid
    assert parsed["message"]["role"] == "user"


def test_rec_marks_entry_as_sidechain_when_sidechain_is_true():
    payload = mod._rec("assistant", ["answer"], "ts", "u3", sidechain=True)
    parsed = json.loads(payload)
    assert parsed["isSidechain"] is True


def test_rec_preserves_non_ascii_blocks():
    payload = mod._rec("assistant", ["résumé: café"], "ts", "u5")
    assert payload == json.dumps(
        {
            "type": "assistant",
            "uuid": "u5",
            "timestamp": "ts",
            "message": {"role": "assistant", "content": ["résumé: café"]},
        },
        ensure_ascii=False,
    )


# _windows_rows: 23 of 23 modified versions detected
def test_windows_rows_accepts_blank_lines_only_as_empty_table(capsys):
    assert mod._windows_rows("\n  \n\t\n") == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_windows_rows_returns_none_for_unparseable_start_time(capsys):
    stdout = "100|not-a-time\n200|also-bad"
    assert mod._windows_rows(stdout) is None
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "WARNING: 2 process row(s) with an unparseable start time "
        "-- liveness unknown, every wait keeps signalling\n" in captured.err
    )


def test_windows_rows_returns_none_for_printed_output_without_pid_started_row(
    capsys
):
    assert mod._windows_rows("header\nno pipe here") is None
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "WARNING: process enumeration printed output but not one "
        "'pid|started' row -- liveness unknown, every wait keeps signalling\n"
        in captured.err
    )


def test_windows_rows_preserves_all_rows_after_no_pipe_line():
    started = datetime.fromtimestamp(1700000000, timezone.utc).isoformat()
    rows = mod._windows_rows(f"not a row\n100|{started}\n200|{started}")
    assert rows == [
        {"pid": "100", "started": 1700000000.0},
        {"pid": "200", "started": 1700000000.0},
    ]


def test_windows_rows_a_blank_line_before_the_rows_does_not_hide_them():
    started = datetime.fromtimestamp(1700000000, timezone.utc).isoformat()
    assert mod._windows_rows(f"\n  \n4242|{started}\n") == [
        {"pid": "4242", "started": 1700000000.0}
    ]


def test_windows_rows_a_row_with_a_second_pipe_is_unreadable_not_a_crash(capsys):
    assert mod._windows_rows("4242|not-a-time|extra") is None
    captured = capsys.readouterr()
    assert (
        "WARNING: 1 process row(s) with an unparseable start time "
        "-- liveness unknown, every wait keeps signalling\n" in captured.err
    )


def test_windows_rows_the_no_row_warning_starts_at_the_first_column(capsys):
    assert mod._windows_rows("header only") is None
    captured = capsys.readouterr()
    assert captured.err == (
        "WARNING: process enumeration printed output but not one "
        "'pid|started' row -- liveness unknown, every wait keeps signalling\n"
    )


# build_note_content: 19 of 19 modified versions detected
def _stall(session, age_min, since="00:00:00", sidechain=False):
    return {"project": "proj", "session": session, "tool": "tool", "since": since,
            "command": "cmd", "age_min": age_min, "sidechain": sidechain}


@pytest.fixture
def stalls():
    return [_stall("abcdef12", 7, since="00:05:00"), _stall("abcdef34", 13, sidechain=True)]


def test_session_is_truncated_to_eight_characters():
    note = mod.build_note_content([_stall("x" * 20, 7)], "ws")
    assert "- proj/xxxxxxxx tool" in note


@pytest.mark.parametrize("count", [6, 7, 10])
def test_overflow_line_counts_the_stalls_above_the_note_limit(count):
    note = mod.build_note_content([_stall("abcdef%02d" % i, i + 1) for i in range(count)], "ws")
    assert f"- ... +{count - mod.NOTE_STALL_LINES} autre(s)" in note


def test_sidechain_suffix_is_included_when_true(stalls):
    note = mod.build_note_content(stalls, "ws")
    assert "- proj/abcdef34 [sidechain] tool" in note


def test_overflow_line_is_absent_with_exactly_five_stalls():
    note = mod.build_note_content([_stall("abcdef%02d" % i, i + 1) for i in range(5)], "ws")
    assert "- ... +" not in note
    assert note.count("\n- proj/") == 5


def test_note_ends_with_the_signal_line(stalls):
    note = mod.build_note_content(stalls, "ws")
    assert note.splitlines()[-1] == (
        "Signal best-effort detect-approval-stalls.py (#4243 volet 3) -- "
        "detail: --json ; verdicts executing/abandoned non signales."
    )


def test_note_is_one_line_per_stall_then_the_signal_line():
    note = mod.build_note_content([_stall("abcdef12", 7, since="00:05:00")], "ws")
    assert note == (
        f"[WARN][STALL-DETECTOR] {mod._host()}:ws -- "
        "1 session(s) gellee(s) sur attente d'approbation (plus ancienne: 7 min)\n"
        "- proj/abcdef12 tool depuis 00:05:00: cmd\n"
        "Signal best-effort detect-approval-stalls.py (#4243 volet 3) -- "
        "detail: --json ; verdicts executing/abandoned non signales."
    )


# liveness_of: 13 of 13 modified versions detected
def test_liveness_of_unknown_when_processes_is_none():
    record = {"ts": "2024-01-01T00:00:00Z"}
    assert mod.liveness_of(record, None) == "unknown"


def test_liveness_of_alive_when_a_process_started_before_the_record():
    processes = [{"started": 100}]
    record = {"ts": "2024-01-01T00:00:00Z"}
    assert mod.liveness_of(record, processes) == "alive"


def test_liveness_of_unknown_when_the_timestamp_is_unreadable():
    record = {"ts": "not a date"}
    assert mod.liveness_of(record, [{"started": 100}]) == "unknown"


def test_liveness_of_dead_when_no_process_is_running():
    record = {"ts": "2024-01-01T00:00:00Z"}
    assert mod.liveness_of(record, []) == "dead"


def test_liveness_of_alive_when_a_process_started_exactly_at_the_wait():
    record = {"ts": datetime.fromtimestamp(1700000000, timezone.utc).isoformat()}
    assert mod.liveness_of(record, [{"started": 1700000000.0}]) == "alive"


def test_liveness_of_dead_when_every_process_started_after_the_wait():
    record = {"ts": datetime.fromtimestamp(1700000000, timezone.utc).isoformat()}
    assert mod.liveness_of(record, [{"started": 1700000000.5}]) == "dead"


# load_classified: 7 of 7 modified versions detected
def write_classified(tmp_path: Path, payload) -> Path:
    path = tmp_path / "classified.json"
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return path


def test_load_classified_returns_empty_for_empty_file(tmp_path: Path):
    path = tmp_path / "classified.json"
    path.touch()
    assert mod.load_classified(tmp_path) == {}


def test_load_classified_handles_entries_with_boolean_values(tmp_path: Path):
    write_classified(
        tmp_path,
        {"entries": {"a": True, "b": False}},
    )
    assert mod.load_classified(tmp_path) == {"a": True, "b": False}


# parent_turn_advanced: 7 of 7 modified versions detected
@pytest.mark.parametrize(
    ("started", "message_id", "parent_turns", "expected"),
    [
        ("2024-01-01T00:00:00Z", "m1", [], False),
        ("2024-01-01T00:00:00Z", "m1", [("2024-01-01T00:00:00Z", "m1")], False),
        ("2024-01-01T00:00:00Z", "m1", [("2024-01-01T00:00:00Z", "m2")], False),
        ("2024-01-01T00:00:00Z", "m1",
         [("2024-01-01T00:00:00Z", "m1"),
          ("2024-01-01T00:00:01Z", "m1")], False),
        ("2024-01-01T00:00:00Z", "m1",
         [("2024-01-01T00:00:01Z", "m1"),
          ("2024-01-01T00:00:02Z", "m1")], False),
        ("2024-01-01T00:00:00Z", "m1",
         [("2024-01-01T00:00:01Z", "m1"),
          ("2024-01-01T00:00:02Z", "m2")], True),
        ("2024-01-01T00:00:00Z", "m1",
         [("2024-01-01T00:00:01Z", "m2"),
          ("2024-01-01T00:00:02Z", "m1")], True),
        ("2024-01-01T00:00:00Z", "m1",
         [("2024-01-01T00:00:01Z", "m1"),
          ("2024-01-01T00:00:02Z", "m3")], True),
    ],
)
def test_parent_turn_advanced(started, message_id, parent_turns, expected):
    assert mod.parent_turn_advanced(started, message_id, parent_turns) is expected


# scan_session: 40 of 40 modified versions detected
def _write(tmp_path, lines):
    path = tmp_path / "session.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for line in lines:
            if isinstance(line, str):
                fh.write(line + "\n")
            else:
                fh.write(json.dumps(line) + "\n")
    return path


def test_scan_session_collects_unterminated_tool_use_and_closes_known_id(tmp_path):
    path = _write(
        tmp_path,
        [
            {"timestamp": "09:00:00", "uuid": "u1", "message": {
                "id": "m1",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": "bash",
                     "input": {"command": "ls"}}
                ],
            }},
            {"timestamp": "09:01:00", "uuid": "u2", "message": {
                "id": "m2",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1",
                     "content": "ok"}
                ],
            }},
            {"timestamp": "09:02:00", "uuid": "u3", "message": {
                "id": "m3",
                "content": [
                    {"type": "tool_use", "id": "t2", "name": "bash",
                     "input": {"command": "curl -sS https://example.invalid"}}
                ],
            }},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert dangling == [
        {
            "line": 3,
            "ts": "09:02:00",
            "tool": "bash",
            "command": "curl -sS https://example.invalid",
            "sidechain": False,
            "message_id": "m3",
        }
    ]
    assert last_ts == "09:02:00"
    assert last_parent_ts == "09:02:00"
    assert parent_turns == []
    assert stats == {"lines": 3, "rewritten_nodes": 0, "shell_tool_use": 2}
    assert last_cwd is None


def test_scan_session_skips_invalid_lines_and_non_shell_tools(tmp_path):
    path = _write(
        tmp_path,
        [
            "not json",
            "[1, 2]",
            {"cwd": "/x", "timestamp": "09:00:00"},
            {"timestamp": "09:01:00", "uuid": "u1", "isSidechain": True,
             "message": {"id": "m1", "content": [
                 {"type": "tool_use", "id": "t1", "name": "git",
                  "input": {"command": "git status"}}
             ]}},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert dangling == []
    assert last_ts == "09:01:00"
    assert last_parent_ts == "09:00:00"
    assert parent_turns == []
    assert stats == {"lines": 4, "rewritten_nodes": 0, "shell_tool_use": 0}
    assert last_cwd == "/x"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def test_scan_session_collects_the_turns_of_main_assistant_records_only(tmp_path):
    path = _write(
        tmp_path,
        [
            {"type": "assistant", "timestamp": _iso(1700000000), "uuid": "a1",
             "message": {"id": "m1", "content": "thinking"}},
            {"type": "assistant", "timestamp": _iso(1700000060), "uuid": "s1",
             "isSidechain": True, "message": {"id": "side-1", "content": "sub"}},
            {"type": "assistant", "timestamp": "not a date", "uuid": "a2",
             "message": {"id": "m2", "content": "thinking"}},
            {"type": "assistant", "timestamp": _iso(1700000120), "uuid": "a3",
             "message": "no id here"},
            {"type": "user", "timestamp": _iso(1700000180), "uuid": "u1",
             "message": {"id": "m4", "content": "hello"}},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert parent_turns == [
        (datetime.fromtimestamp(1700000000, timezone.utc), "m1"),
        (datetime.fromtimestamp(1700000120, timezone.utc), None),
    ]


def test_scan_session_keeps_reading_after_a_message_that_is_not_a_dict(tmp_path):
    path = _write(
        tmp_path,
        [
            {"timestamp": "2026-12-27T10:00:00Z", "uuid": "u0", "message": "tool_use"},
            {"timestamp": "2026-12-27T10:05:00Z", "uuid": "u1", "message": {
                "id": "m1",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "ls"}}
                ],
            }},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert [d["line"] for d in dangling] == [2]
    assert last_ts == "2026-12-27T10:05:00Z"
    assert stats["lines"] == 2


def test_scan_session_keeps_reading_after_a_content_that_is_not_a_list(tmp_path):
    path = _write(
        tmp_path,
        [
            {"timestamp": "2026-12-27T10:00:00Z", "uuid": "u0",
             "message": {"id": "m0", "content": "tool_use"}},
            {"timestamp": "2026-12-27T10:05:00Z", "uuid": "u1", "message": {
                "id": "m1",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "ls"}}
                ],
            }},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert [d["line"] for d in dangling] == [2]
    assert last_ts == "2026-12-27T10:05:00Z"


def test_scan_session_a_tool_outside_the_watch_list_does_not_stop_the_message(
    tmp_path
):
    path = _write(
        tmp_path,
        [
            {"timestamp": "2026-12-27T10:00:00Z", "uuid": "u1", "message": {
                "id": "m1",
                "content": [
                    {"type": "tool_use", "id": "t0", "name": "Read",
                     "input": {"file_path": "x"}},
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "ls"}},
                ],
            }},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert [d["tool"] for d in dangling] == ["Bash"]
    assert stats["shell_tool_use"] == 1


def test_scan_session_only_a_tool_result_closes_a_pending_tool_use(tmp_path):
    path = _write(
        tmp_path,
        [
            {"timestamp": "2026-12-27T10:00:00Z", "uuid": "u1", "message": {
                "id": "m1",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": "Bash",
                     "input": {"command": "ls"}},
                    {"type": "text", "tool_use_id": "t1", "text": "still waiting"},
                ],
            }},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert [d["line"] for d in dangling] == [1]


def test_scan_session_a_sidechain_tool_use_is_flagged(tmp_path):
    path = _write(
        tmp_path,
        [
            {"timestamp": "2026-12-27T10:00:00Z", "uuid": "u1", "isSidechain": True,
             "message": {"id": "m1", "content": [
                 {"type": "tool_use", "id": "t1", "name": "Bash",
                  "input": {"command": "ls"}}
             ]}},
        ],
    )
    dangling, last_ts, last_parent_ts, parent_turns, stats, last_cwd = mod.scan_session(
        path, ["bash"]
    )
    assert dangling[0]["sidechain"] is True
    assert last_ts == "2026-12-27T10:00:00Z"
    assert last_parent_ts is None


# adjudicate_state: 14 of 14 modified versions detected
def _wait(ts="2026-12-27T10:00:00Z", tool="Bash", command="ls"):
    return {"ts": ts, "tool": tool, "command": command}


def _markers(*values):
    """Aware datetimes, the form the log-tool-start journal hands to the index."""
    return [datetime.fromisoformat(value.replace("Z", "+00:00")) for value in values]


def test_adjudicate_state_without_journal_the_wait_is_suspected():
    assert mod.adjudicate_state(_wait(), "s1", None) == "waiting-suspected"


@pytest.mark.parametrize("hook_index", [{}, {("s1", "Bash", "ls"): []}])
def test_adjudicate_state_without_a_marker_for_this_call_the_wait_is_suspected(
    hook_index
):
    assert mod.adjudicate_state(_wait(), "s1", hook_index) == "waiting-suspected"


@pytest.mark.parametrize(
    "marker", ["2026-12-27T10:00:00Z", "2026-12-27T10:00:00.500Z",
               "2026-12-27T10:05:00Z"]
)
def test_adjudicate_state_marker_at_or_after_the_tool_use_means_executing(marker):
    hook_index = {("s1", "Bash", "ls"): _markers(marker)}
    assert mod.adjudicate_state(_wait(), "s1", hook_index) == "executing"


def test_adjudicate_state_a_marker_earlier_than_the_tool_use_only_keeps_the_wait():
    hook_index = {("s1", "Bash", "ls"): _markers("2026-12-27T09:59:59.500Z")}
    assert mod.adjudicate_state(_wait(), "s1", hook_index) == "waiting-suspected"


def test_adjudicate_state_one_late_marker_among_early_ones_means_executing():
    hook_index = {("s1", "Bash", "ls"): _markers(
        "2026-12-27T09:59:00Z", "2026-12-27T10:00:30Z")}
    assert mod.adjudicate_state(_wait(), "s1", hook_index) == "executing"


@pytest.mark.parametrize(
    ("session_id", "tool", "command"),
    [("s2", "Bash", "ls"), ("s1", "PowerShell", "ls"), ("s1", "Bash", "git status")],
)
def test_adjudicate_state_marker_of_another_call_does_not_count(
    session_id, tool, command
):
    hook_index = {(session_id, tool, command): _markers("2026-12-27T10:00:00Z")}
    assert mod.adjudicate_state(_wait(), "s1", hook_index) == "waiting-suspected"


def test_adjudicate_state_an_unreadable_tool_use_ts_never_means_executing():
    hook_index = {("s1", "Bash", "ls"): _markers("2026-12-27T10:00:00Z")}
    assert mod.adjudicate_state(_wait(ts="not a date"), "s1", hook_index) == (
        "waiting-suspected"
    )


# _norm_ps_fraction: 3 of 3 modified versions detected
@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("2026-12-27T16:12:34.1234567", "2026-12-27T16:12:34.123456"),
        ("2026-12-27T16:12:34.1234567890", "2026-12-27T16:12:34.123456"),
        ("2026-12-27T16:12:34.123456", "2026-12-27T16:12:34.123456"),
        ("2026-12-27T16:12:34.123", "2026-12-27T16:12:34.123"),
        ("2026-12-27T16:12:34.1", "2026-12-27T16:12:34.1"),
        ("2026-12-27T16:12:34", "2026-12-27T16:12:34"),
        ("20261227T161234", "20261227T161234"),
    ],
)
def test_norm_ps_fraction_keeps_at_most_six_fraction_digits(printed, expected):
    assert mod._norm_ps_fraction(printed) == expected


# build_note_id: 9 of 9 modified versions detected
MONDAY = 1702857600  # 2023-12-18T00:00:00Z -- a day starts here
DAY = 86400


def test_build_note_id_same_day_and_same_stalls_give_one_id():
    stalls = [_stall("abcdef12", 7, since="00:05:00")]
    assert mod.build_note_id(stalls, now=MONDAY + 90) == mod.build_note_id(
        stalls, now=MONDAY + 23 * 3600 + 1800
    )


def test_build_note_id_the_next_day_rolls_the_id():
    stalls = [_stall("abcdef12", 7, since="00:05:00")]
    assert mod.build_note_id(stalls, now=MONDAY) != mod.build_note_id(
        stalls, now=MONDAY + DAY
    )


def test_build_note_id_is_host_digest_and_day_number():
    stalls = [_stall("abcdef12", 7, since="00:05:00"), _stall("abcdef34", 3)]
    # f36bb781b934 = md5("abcdef12:00:05:00"), first 12 hex
    assert mod.build_note_id(stalls[:1], now=MONDAY + 5 * 3600) == (
        "stall-detector-%s-f36bb781b934-19709" % mod._host()
    )
    # two stalls: "abcdef12:00:05:00|abcdef34:00:00:00"
    assert mod.build_note_id(stalls, now=MONDAY + 5 * 3600) == (
        "stall-detector-%s-ffefab8788f3-19709" % mod._host()
    )


def test_build_note_id_without_stalls_still_has_an_id():
    # d41d8cd98f00 = md5(""), first 12 hex
    assert mod.build_note_id([], now=MONDAY + 5 * 3600) == (
        "stall-detector-%s-d41d8cd98f00-19709" % mod._host()
    )


def test_build_note_id_a_stall_seen_at_another_time_is_another_stall():
    early = [_stall("abcdef12", 7, since="00:05:00")]
    later = [_stall("abcdef12", 7, since="00:06:00")]
    assert mod.build_note_id(early, now=MONDAY) != mod.build_note_id(
        later, now=MONDAY
    )


def test_build_note_id_the_age_of_the_wait_does_not_change_the_id():
    young = [_stall("abcdef12", 7, since="00:05:00")]
    older = [_stall("abcdef12", 59, since="00:05:00")]
    assert mod.build_note_id(young, now=MONDAY) == mod.build_note_id(
        older, now=MONDAY
    )
