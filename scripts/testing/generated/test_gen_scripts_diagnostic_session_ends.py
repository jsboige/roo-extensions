"""Unit tests of `scripts/diagnostic/session-ends.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 8a33a25cdc and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
Some sections were corrected by hand; their figure was re-measured in the harness
sandbox, on the commit of this file.
"""

import importlib.util
import json
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/session-ends.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_session_ends", SOURCE)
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


# _marker_of: 30 of 31 modified versions detected
@pytest.mark.parametrize(
    "payload",
    [
        {"file_path": "docs/memory/handover-2024.md"},
        {"file_path": "docs\\memory\\handover-2024.md"},
        {"path": "memory/handover-notes.md"},
    ],
)
def test_handover_file_marker(payload):
    for tool_name in ("Write", "Edit"):
        assert mod._marker_of(tool_name, payload) == "handover-file"


def test_calls_without_a_marker_return_none():
    assert mod._marker_of("", {}) is None
    assert mod._marker_of("roosync_dashboard", {}) is None
    assert mod._marker_of("Write", {}) is None
    assert mod._marker_of("Edit", {}) is None
    assert mod._marker_of("Write", {"tags": ["DONE"], "content": "[DONE]"}) is None
    assert mod._marker_of("roosync_dashboard", {"tags": ["DONE"], "content": "[HANDOVER]"}) is None


def test_done_tag_case_insensitive():
    assert mod._marker_of("roosync_dashboard", {"action": "append", "tags": ["dOnE"]}) == "DONE-append"


def test_handover_content_with_non_done_tag_is_not_done_marker():
    payload = {"action": "append", "tags": ["review"], "content": "[HANDOVER] notes"}
    assert mod._marker_of("roosync_dashboard", payload) == "HANDOVER-append"


# _twin_value: 8 of 8 modified versions detected
@pytest.mark.parametrize(
    ("check_result", "expected"),
    [
        ("twinned", True),
        ("not-twinned", False),
        ("", None),
        ("Twinned", None),
        ("twinned ", None),
        ("unknown", None),
        (None, None),
        (True, None),
    ],
)
def test_twin_value(check_result, expected):
    assert mod._twin_value(check_result) is expected


# _workspace_of_cwd: 7 of 8 modified versions detected
def test_workspace_of_cwd_does_not_strip_normal_trailing_characters():
    assert mod._workspace_of_cwd("C:\\Users\\example.com") == "example.com"
    assert mod._workspace_of_cwd("C:\\Users\\example.com\\") == "example.com"
    assert mod._workspace_of_cwd("C:\\Users\\example.com\\\\") == "example.com"
    assert mod._workspace_of_cwd("C:\\Users\\example.com\\..") == ".."


def test_workspace_of_cwd_returns_placeholder_for_non_string_r1():
    assert mod._workspace_of_cwd(None) == "?"
    assert mod._workspace_of_cwd(123) == "?"
    assert mod._workspace_of_cwd(["tmp"]) == "?"
    assert mod._workspace_of_cwd("") == "?"


# alive_session_ids: 19 of 21 modified versions detected
def write_session(tmp_path, name, record):
    path = tmp_path / name
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
    return path


@pytest.fixture
def view_2(monkeypatch):
    class View:
        STATUS_MORT = "mort"

        def probe_process(self, pid):
            return pid

        def classify(self, record, start, now_ms, boot_rest_ms):
            return record.get("status", "live"), start

    monkeypatch.setattr(mod, "_SESSION_VIEW", View())
    return View


def test_alive_session_ids_returns_empty_without_view(monkeypatch, tmp_path):
    monkeypatch.setattr(mod, "_SESSION_VIEW", None)
    write_session(tmp_path, "a.json", {"pid": 1, "sessionId": "s1"})
    assert mod.alive_session_ids(tmp_path, 1000) == set()


def test_alive_session_ids_missing_directory_gives_no_session(tmp_path):
    assert mod.alive_session_ids(tmp_path / "missing", 1000) == set()


def test_alive_session_ids_skips_a_record_whose_pid_is_not_an_integer(tmp_path, view_2):
    write_session(tmp_path, "a.json", {"pid": 1, "sessionId": "s1"})
    write_session(tmp_path, "b.json", {"pid": "1", "sessionId": "s2"})
    write_session(tmp_path, "c.json", {"pid": 3, "sessionId": "s3"})

    assert mod.alive_session_ids(tmp_path, 1000) == {"s1", "s3"}


def test_alive_session_ids_skips_an_unreadable_record(tmp_path, view_2):
    (tmp_path / "a.json").write_text("", encoding="utf-8")
    write_session(tmp_path, "b.json", {"pid": 2, "sessionId": "s2"})

    assert mod.alive_session_ids(tmp_path, 1000) == {"s2"}


# decide_cause: 31 of 32 modified versions detected
def test_decide_cause_alive_returns_open_before_anything():
    assert mod.decide_cause(
        alive=True,
        twin=None,
        store_frozen=False,
        capped=False,
        closure=None,
        has_timestamp=False,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("ouverte", None)


def test_decide_cause_twinned_top_returns_indeterminate_top_twin():
    assert mod.decide_cause(
        alive=False,
        twin=True,
        store_frozen=False,
        capped=False,
        closure=None,
        has_timestamp=False,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("indeterminee", "sommet-jumeau")


def test_decide_cause_no_timestamp_returns_indeterminate_illisible():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure=None,
        has_timestamp=False,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("indeterminee", "transcript-illisible")


def test_decide_cause_no_closure_and_capped_returns_indeterminate_window():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=True,
        closure=None,
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("indeterminee", "fenetre-de-lecture-insuffisante")


def test_decide_cause_clean_closure_returns_proper_closure():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure={"clean": True, "invites_after": 0, "work_tools_after": 0},
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("fermeture-propre", None)


def test_decide_cause_frozen_store_with_unchecked_twin_returns_indeterminate():
    assert mod.decide_cause(
        alive=False,
        twin=None,
        store_frozen=True,
        capped=False,
        closure={"clean": False, "invites_after": 0, "work_tools_after": 0},
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("indeterminee", "fin-figee-store")


def test_decide_cause_boot_gap_within_window_returns_redemarrage():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure={"clean": False, "invites_after": 0, "work_tools_after": 0},
        has_timestamp=True,
        boot_gap=1,
        boot_window_seconds=1,
    ) == ("redemarrage", None)


@pytest.mark.parametrize(
    ("boot_gap", "boot_window_seconds", "expected"),
    [
        (1, 0, ("inconnue", "sans-marqueur")),
        (2, 1, ("inconnue", "sans-marqueur")),
    ],
)
def test_decide_cause_boot_gap_outside_window_without_closure(boot_gap, boot_window_seconds, expected):
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure=None,
        has_timestamp=True,
        boot_gap=boot_gap,
        boot_window_seconds=boot_window_seconds,
    ) == expected


def test_decide_cause_invites_after_marker_returns_unknown_reason():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure={"clean": False, "invites_after": 1, "work_tools_after": 0},
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("inconnue", "invite-apres-marqueur")


def test_decide_cause_work_tools_after_marker_returns_unknown_reason():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure={"clean": False, "invites_after": 0, "work_tools_after": 1},
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("inconnue", "travail-apres-marqueur")


def test_decide_cause_empty_closure_without_end_turn_returns_unknown_reason():
    assert mod.decide_cause(
        alive=False,
        twin=False,
        store_frozen=False,
        capped=False,
        closure={"clean": False, "invites_after": 0, "work_tools_after": 0},
        has_timestamp=True,
        boot_gap=None,
        boot_window_seconds=0,
    ) == ("inconnue", "arret-sans-end_turn")


# evaluate_closure: 27 of 32 modified versions detected
def test_evaluate_closure_counts_invites_assistants_and_work_tools_after_marker():
    parsed = {
        "markers": [("start_turn", 0), ("end_turn", 5), ("DONE", 10)],
        "invites": [0, 5, 15, 25],
        "assistants": [
            (0, "end_turn", []),
            (5, "start_turn", ["Edit"]),
            (10, "end_turn", ["Bash"]),
            (15, "start_turn", ["Bash"]),
            (25, "end_turn", ["Write"]),
        ],
    }

    assert mod.evaluate_closure(parsed) == {
        "marker": "DONE",
        "marker_ts": "1970-01-01T00:00:10.000Z",
        "invites_after": 2,
        "assistants_after": 2,
        "work_tools_after": 2,
        "last_stop_after": "end_turn",
        "clean": False,
    }


def test_evaluate_closure_counts_work_tool_stop_after_marker():
    parsed = {
        "markers": [("start_turn", 0), ("end_turn", 5), ("DONE", 10)],
        "invites": [],
        "assistants": [
            (0, "end_turn", []),
            (5, "start_turn", ["Edit"]),
            (11, "end_turn", ["Bash"]),
        ],
    }

    assert mod.evaluate_closure(parsed) == {
        "marker": "DONE",
        "marker_ts": "1970-01-01T00:00:10.000Z",
        "invites_after": 0,
        "assistants_after": 1,
        "work_tools_after": 1,
        "last_stop_after": "end_turn",
        "clean": False,
    }


def test_evaluate_closure_counts_invites_after_latest_marker_not_previous():
    parsed = {
        "markers": [("start_turn", 0), ("end_turn", 5), ("DONE", 10)],
        "invites": [0, 5, 10, 11],
        "assistants": [],
    }

    assert mod.evaluate_closure(parsed) == {
        "marker": "DONE",
        "marker_ts": "1970-01-01T00:00:10.000Z",
        "invites_after": 1,
        "assistants_after": 0,
        "work_tools_after": 0,
        "last_stop_after": None,
        "clean": False,
    }


# read_boots_file: 6 of 6 modified versions detected
def write_boots(tmp_path, lines):
    path = tmp_path / "boots.json"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_read_boots_file_returns_empty_list_for_blank_file(tmp_path):
    path = write_boots(tmp_path, ["", "\n", "  \t\n"])
    assert mod.read_boots_file(path) == []


def test_read_boots_file_sorts_and_keeps_duplicate_epochs(tmp_path):
    path = write_boots(
        tmp_path,
        [
            "2024-01-01T01:00:00Z",
            "2024-01-01T00:00:00+01:00",
            "2024-01-01T00:00:00Z",
            "2024-01-01T00:00:00Z",
        ],
    )
    assert mod.read_boots_file(path) == [
        1704063600.0, 1704067200.0, 1704067200.0, 1704070800.0]


# read_head_first_ts: 9 of 15 modified versions detected
def make_record(timestamp, **fields):
    record = {"timestamp": timestamp, "level": "info"}
    record.update(fields)
    return json.dumps(record, separators=(",", ":"))


def test_read_head_first_ts_keeps_the_earliest_timestamp(tmp_path):
    path = tmp_path / "transcript.jsonl"
    path.write_bytes(
        (
            make_record("2024-01-03T00:00:00Z")
            + "\n[]\nnull\n"
            + make_record("2024-01-01T00:00:00Z")
            + "\n"
            + make_record("2024-01-02T00:00:00Z")
            + "\n"
        ).encode()
    )

    assert mod.read_head_first_ts(path) == 1704067200.0


def test_read_head_first_ts_returns_none_without_a_readable_record(tmp_path):
    path = tmp_path / "transcript.jsonl"
    path.write_bytes(b"[]\nnull\nnot a record\n")

    assert mod.read_head_first_ts(path) is None


def test_read_head_first_ts_accepts_non_utc_offset_including_hour_offset(tmp_path):
    path = tmp_path / "transcript.jsonl"
    payload = (
        make_record("2024-01-01T00:00:00+00:30")
        + "\n"
        + make_record("2024-01-01T00:00:00-05:00")
    ).encode()
    path.write_bytes(payload)

    assert mod.read_head_first_ts(path) == 1704065400.0


# read_tail_lines: 8 of 10 modified versions detected
@pytest.fixture
def tmp_file(tmp_path: Path) -> Path:
    path = tmp_path / "log.txt"
    path.write_bytes(b"a\nb\nc\nd\n")
    return path


def test_window_covering_the_whole_file_keeps_every_line(tmp_file: Path) -> None:
    assert mod.read_tail_lines(tmp_file, 8, 8) == [b"a", b"b", b"c", b"d", b""]
    assert mod.read_tail_lines(tmp_file, 8, 20) == [b"a", b"b", b"c", b"d", b""]


def test_window_starting_at_a_line_start_drops_that_first_line(tmp_file: Path) -> None:
    assert mod.read_tail_lines(tmp_file, 8, 4) == [b"d", b""]


def test_window_starting_inside_a_line_drops_the_fragment(tmp_file: Path) -> None:
    assert mod.read_tail_lines(tmp_file, 8, 5) == [b"c", b"d", b""]


# render_table: 38 of 40 modified versions detected
@pytest.fixture
def report(tmp_path):
    path = tmp_path / "report.json"
    path.write_text(json.dumps({
        "organ": "ACME",
        "machine": "M1",
        "measured_at": "2025-01-01T00:00:00",
        "counts": {
            "sessions": 10,
            "by_cause": {
                mod.CAUSE_OUVERTE: 2,
                mod.CAUSE_FERMETURE_PROPRE: 3,
                mod.CAUSE_REDEMARRAGE: 1,
            },
            "indeterminee_by_reason": {"config": 1, "other": 2},
            "inconnue_by_reason": {"unknown": 1},
        },
        "lanes": [
            {
                "lane": "longer-lane-name",
                "sessions": 5,
                "by_cause": {mod.CAUSE_OUVERTE: 1},
            },
        ],
        "blind_spots": ["no agent", "agent offline"],
        "sessions": [
            {
                "last_ts": "2025-01-01T00:00:00Z",
                "session_id": "aaaaaaaa",
                "workspace": "very-long-workspace",
                "cause": mod.CAUSE_OUVERTE,
                "reason": "booted",
                "boot_gap_seconds": 10.5,
            },
            {
                "last_ts": None,
                "session_id": None,
                "workspace": None,
                "cause": mod.CAUSE_INDETERMINEE,
                "reason": None,
                "boot_gap_seconds": None,
            },
        ],
    }))
    return json.loads(path.read_text())


def test_render_table_empty_blind_spots_and_lanes(report):
    empty = {
        "organ": "ACME",
        "machine": "M1",
        "measured_at": "2025-01-01T00:00:00",
        "counts": {
            "sessions": 0,
            "by_cause": {},
            "indeterminee_by_reason": {},
            "inconnue_by_reason": {},
        },
        "lanes": [],
        "blind_spots": [],
        "sessions": [],
    }
    lines = mod.render_table(empty)
    assert "causes: ouverte 0 | fermeture-propre 0 | indeterminee 0 | redemarrage 0 | inconnue 0" in lines
    assert "  - " not in lines
    assert "sessions (latest first, 0 of 0):" in lines


def test_render_table_full_report(report):
    lines = mod.render_table(report)
    assert lines == "\n".join([
        "ACME - M1 - measured 2025-01-01T00:00:00 - 10 sessions",
        "causes: ouverte 2 | fermeture-propre 3 | indeterminee 0 | redemarrage 1 | inconnue 0",
        "indeterminee: config 1, other 2",
        "inconnue: unknown 1",
        "",
        "lanes:",
        "  %-40s %8s %9s %10s %9s %8s %8s" % (
            "lane", "sessions", "ouverte", "fermeture", "indet.", "redem.", "inconnue"),
        "  %-40s %8d %9d %10d %9d %8d %8d" % (
            "longer-lane-name", 5, 1, 0, 0, 0, 0),
        "",
        "blind spots:",
        "  - no agent",
        "  - agent offline",
        "",
        "sessions (latest first, 2 of 2):",
        "  %-22s %-8s %-20s %-14s %-28s %7s" % (
            "last_ts", "session", "workspace", "cause", "reason", "gap_s"),
        "  %-22s %-8s %-20s %-14s %-28s %7s" % (
            "2025-01-01T00:00:00Z", "aaaaaaaa", "very-long-workspace", "ouverte", "booted", "10"),
        "  %-22s %-8s %-20s %-14s %-28s %7s" % (
            "-", "", "?", "indeterminee", "-", "-"),
    ])


# scan_transcript: 9 of 12 modified versions detected
#   Of the 9: 5 make a test fail; 4 make the tests run forever on the modified
#   version (the harness sandbox stops them and credits the mutant to the test
#   that was running, so they are not detections by an assertion).
def test_scan_transcript_grows_to_max_bytes_without_marker(tmp_path):
    path = tmp_path / "transcript.jsonl"
    data = b"not a record\n" * 200
    path.write_bytes(data)
    parsed, window, capped = mod.scan_transcript(path, len(data), 4, 16)
    assert window == 16
    assert capped is True
    assert parsed == {"last_record": None, "markers": [], "invites": [],
                      "assistants": [], "cwd": None}


def test_scan_transcript_returns_empty_without_records(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_bytes(b"not a record\n")
    parsed, window, capped = mod.scan_transcript(path, path.stat().st_size, 1024, 1024)
    assert window == 1024
    assert capped is False
    assert parsed == {"last_record": None, "markers": [], "invites": [],
                      "assistants": [], "cwd": None}
