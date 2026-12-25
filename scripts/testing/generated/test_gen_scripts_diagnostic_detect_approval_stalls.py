"""Unit tests of `scripts/diagnostic/detect-approval-stalls.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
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


# _windows_rows: 20 of 23 modified versions detected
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


# build_note_content: 18 of 19 modified versions detected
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


# liveness_of: 12 of 13 modified versions detected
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


# scan_session: 29 of 40 modified versions detected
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
