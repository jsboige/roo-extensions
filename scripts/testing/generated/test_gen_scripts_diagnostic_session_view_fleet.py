"""Unit tests of `scripts/diagnostic/session-view-fleet.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4dba07b6c9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import datetime
import importlib.util
import json
import os
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/session-view-fleet.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_session_view_fleet", SOURCE)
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


# _format_sessions: 5 of 5 modified versions detected
@pytest.fixture
def counts():
    return {
        mod._STATUS_KEYS[0]: 12,
        mod._STATUS_KEYS[1]: 3,
        mod._STATUS_KEYS[2]: 7,
        mod._STATUS_KEYS[3]: 2,
    }


def test_format_sessions_empty_input():
    assert mod._format_sessions({}) == "?"


def test_format_sessions_accepts_extra_keys(counts):
    extra = dict(counts)
    extra["unused"] = 99
    assert mod._format_sessions(extra) == "12/3/7/2"


# _format_workspaces: 8 of 8 modified versions detected
def test_format_workspaces_defaults_to_limit_3():
    workspaces = ["a", "b", "c", "d"]
    assert mod._format_workspaces(workspaces) == "a, b, c +1"


@pytest.mark.parametrize(
    ("workspaces", "expected"),
    [
        ([], "-"),
        (["a"], "a"),
        (["a", "b"], "a, b"),
        (["a", "b", "c"], "a, b, c"),
        (["a", "b", "c", "d"], "a, b, c +1"),
    ],
)
def test_format_workspaces_default_limit_is_three(workspaces, expected):
    assert mod._format_workspaces(workspaces) == expected


# _parse_generated_at: 7 of 9 modified versions detected
@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        None,
        123,
        "not-a-time",
        "2023-01-02T03:04:05Z garbage",
    ],
)
def test_parse_generated_at_invalid(value):
    assert mod._parse_generated_at(value) is None


def test_parse_generated_at_only_z_suffix_is_replaced(monkeypatch):
    monkeypatch.setattr(mod, "datetime", datetime)
    monkeypatch.setattr(mod.datetime, "datetime", datetime.datetime)
    monkeypatch.setattr(mod.datetime, "timezone", datetime.timezone)
    # If line 7 required the suffix "XXZ", this input would not be converted to
    # "+00:00" and would become unparseable.
    assert mod._parse_generated_at("2023-01-02T03:04:05Z") == 1672628645.0


def test_parse_generated_at_invalid_returns_none():
    assert mod._parse_generated_at("not-a-date") is None
    assert mod._parse_generated_at("2023-01-02T03:04:05X") is None
    assert mod._parse_generated_at("2023-13-01T00:00:00Z") is None


# build_json: 26 of 26 modified versions detected
@pytest.fixture
def rows():
    return [
        {
            "id": "m1",
            "state": "frais",
            "path": "/etc/m1",
        },
        {
            "id": "m2",
            "state": "en-retard",
            "path": "/etc/m2",
        },
        {
            "id": "m3",
            "state": "absent",
            "path": "/etc/m3",
        },
        {
            "id": "m4",
            "state": "illisible",
            "path": "/etc/m4",
        },
        {
            "id": "m5",
            "state": "en-retard",
            "path": "/etc/m5",
        },
    ]


def test_build_json_summary_counts(rows):
    result = mod.build_json(rows, 30, "2024-01-01T00:00:00Z")
    assert result["summary"] == {
        "machines": 5,
        "frais": 1,
        "enRetard": 2,
        "absent": 1,
        "illisible": 1,
    }


def test_build_json_enumerates_states(rows):
    result = mod.build_json(rows, 30, "2024-01-01T00:00:00Z")
    assert result["machines"] == [
        {"id": "m1", "state": "frais"},
        {"id": "m2", "state": "en-retard"},
        {"id": "m3", "state": "absent"},
        {"id": "m4", "state": "illisible"},
        {"id": "m5", "state": "en-retard"},
    ]


def test_build_json_metadata():
    max_age_minutes = 42
    now_iso = "2024-01-01T00:00:00Z"
    result = mod.build_json([], max_age_minutes, now_iso)
    assert result["view"] == "session-view-fleet"
    assert result["generatedAt"] == now_iso
    assert result["maxAgeMinutes"] == max_age_minutes


# read_machine: 33 of 40 modified versions detected
@pytest.fixture
def state_dir(tmp_path):
    return tmp_path / "state"


@pytest.fixture
def state_dir_2(tmp_path):
    return str(tmp_path)


@pytest.fixture
def state_dir_3(tmp_path):
    return str(tmp_path)


def test_read_machine_absent_returns_default_row(state_dir):
    row = mod.read_machine(str(state_dir), "m1", now_s=1000.0, max_age_s=60)
    assert row["machine"] == "m1"
    assert row["path"] == os.path.join(str(state_dir), "m1.json")
    assert row["state"] == mod.STATE_ABSENT
    assert row["ageSeconds"] is None
    assert row["generatedAt"] is None
    assert row["counts"] is None
    assert row["workspaces"] == []
    assert row["error"] is None


def test_read_machine_non_object_json_returns_illisible(state_dir_2):
    path = os.path.join(state_dir_2, "m5.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump([1, 2], handle)

    row = mod.read_machine(state_dir_2, "m5", 1_700_000_000, 1000)

    assert row["state"] == "illisible"
    assert row["error"] == "not a JSON object"


def test_read_machine_unparseable_generated_at_returns_illisible(state_dir_2):
    path = os.path.join(state_dir_2, "m6.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"generatedAt": "not-a-date", "counts": {}, "sessions": []}, handle)

    row = mod.read_machine(state_dir_2, "m6", 1_700_000_000, 1000)

    assert row["state"] == "illisible"
    assert row["error"] == "missing or unparseable generatedAt"


def test_read_machine_broken_json_error_is_json_message(state_dir_3):
    path = os.path.join(state_dir_3, "m5.json")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{not json")

    row = mod.read_machine(state_dir_3, "m5", 1_700_000_000, 1000)

    assert row["state"] == "illisible"
    assert row["ageSeconds"] is None
    assert row["error"] == "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"


def test_read_machine_workspaces_deduplicates_and_sorts(state_dir_3):
    path = os.path.join(state_dir_3, "m8.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "generatedAt": "2024-01-01T00:00:00+00:00",
                "sessions": [
                    {"workspace": "zeta"},
                    {"workspace": "alpha"},
                    {"workspace": "zeta"},
                    {"workspace": ""},
                    {"workspace": 42},
                    {"workspace": None},
                    {"other": "ignored"},
                    "not-a-dict",
                ],
            },
            handle,
        )

    row = mod.read_machine(state_dir_3, "m8", 1_700_000_000, 1000)

    assert row["state"] == "frais"
    assert row["workspaces"] == ["alpha", "zeta"]
    assert row["error"] is None


def test_read_machine_negative_age_is_clamped_to_zero(state_dir_3):
    path = os.path.join(state_dir_3, "m9.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "generatedAt": "2025-01-01T00:00:00+00:00",
                "counts": {"active": 1, "repos-recent": 0, "repos-old": 0, "mortals": 0},
            },
            handle,
        )

    row = mod.read_machine(state_dir_3, "m9", 1_700_000_000, 1000)

    assert row["state"] == "frais"
    assert row["ageSeconds"] == 0.0
    assert row["generatedAt"] == "2025-01-01T00:00:00+00:00"
    assert row["error"] is None


# render_table: 22 of 23 modified versions detected
@pytest.fixture
def rows_bis():
    return [
        {
            "machine": "MACHINE",
            "state": mod.STATE_FRAIS,
            "ageSeconds": 5,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": ["w1", "w2", "w3", "w4"],
        },
        {
            "machine": "MACHINE",
            "state": mod.STATE_EN_RETARD,
            "ageSeconds": None,
            "counts": {"actif": 0, "repos-recent": 0, "repos-ancien": 0, "mort": 0},
            "workspaces": [],
        },
    ]


def test_render_table_long_machine_is_truncated_by_format():
    rows_bis = [
        {
            "machine": "x" * 30,
            "state": mod.STATE_FRAIS,
            "ageSeconds": 0,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": ["z" * 30],
        }
    ]
    table = mod.render_table(rows_bis, 0)
    assert table.split("\n")[2].startswith("x" * 16)
    assert table.split("\n")[2].endswith("z" * 19)


def test_render_table_summary_counts(rows_bis):
    rows_bis = [
        {
            "machine": "m",
            "state": mod.STATE_ABSENT,
            "ageSeconds": 1,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": [],
        },
        {
            "machine": "m",
            "state": mod.STATE_ILLISIBLE,
            "ageSeconds": 1,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": [],
        },
        {
            "machine": "m",
            "state": mod.STATE_EN_RETARD,
            "ageSeconds": 1,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": [],
        },
        {
            "machine": "m",
            "state": mod.STATE_FRAIS,
            "ageSeconds": 1,
            "counts": {"actif": 1, "repos-recent": 2, "repos-ancien": 3, "mort": 4},
            "workspaces": [],
        },
    ]
    table = mod.render_table(rows_bis, 1000)
    assert table.split("\n")[-1] == (
        "4 machines: 1 frais, 3 en retard/absent/illisible "
        "(seuil de fraicheur: 1000 min)"
    )


def test_render_table_header_names_are_exact(rows_bis):
    table = mod.render_table(rows_bis, 30)
    lines = table.split("\n")
    assert lines[0] == (
        "MACHINE          ETAT       FRAICHEUR  "
        "SESSIONS a/rr/ra/m WORKSPACES"
    )
    assert lines[1] == "-" * len(lines[0])
