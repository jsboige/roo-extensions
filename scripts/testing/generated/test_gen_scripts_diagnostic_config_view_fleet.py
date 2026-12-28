"""Unit tests of `scripts/diagnostic/config-view-fleet.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4dba07b6c9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
import os
import pytest
import re
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/config-view-fleet.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_config_view_fleet", SOURCE)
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


# _deny_entries: 7 of 7 modified versions detected
def test_deny_entries_returns_set_of_string_entries():
    config = {
        "permissions": {
            "deny": ["entry-a", "entry-b", 7, None, {"entry-c"}]
        }
    }
    assert mod._deny_entries(config) == frozenset({"entry-a", "entry-b"})


def test_deny_entries_missing_deny_is_empty_set():
    assert mod._deny_entries({"permissions": {}}) == frozenset()


def test_deny_entries_missing_permissions_is_empty_set():
    assert mod._deny_entries({}) == frozenset()


# _deny_missing_by_entry: 7 of 7 modified versions detected
def test_all_rows_judged_by_inclusion_counts_missing_per_entry():
    rows = [
        {"machine": "m1", "denyMissingCanon": ["a", "b"]},
        {"machine": "m2", "denyMissingCanon": ["b"]},
    ]
    assert mod._deny_missing_by_entry(rows) == {"a": ["m1"], "b": ["m1", "m2"]}


def test_only_rows_with_inclusion_rule_are_judged():
    rows = [
        {"machine": "m1", "denyMissingCanon": ["a"]},
        {"machine": "m2", "other": ["a"]},
        {"machine": "m3", "denyMissingCanon": ["a", "a"]},
    ]
    assert mod._deny_missing_by_entry(rows) == {"a": ["m1", "m3", "m3"]}


# _display_value: 6 of 6 modified versions detected
def test_display_value_returns_plain_strings():
    assert mod._display_value("car") == "car"
    assert mod._display_value(1) == "1"
    assert mod._display_value(3.5) == "3.5"
    assert mod._display_value(True) == "True"
    assert mod._display_value(None) == "None"


def test_display_value_joins_nested_tuple_items():
    assert mod._display_value(("car", "truck")) == "[car, truck]"
    assert mod._display_value((1, 2, 3)) == "[1, 2, 3]"
    assert mod._display_value(()) == "[]"


# _format_drift: 8 of 8 modified versions detected
def test_empty_keys_returns_dash():
    assert mod._format_drift([]) == "-"


def test_custom_limit_applied():
    assert mod._format_drift(["a", "b", "c"], limit=2) == "a, b +1"


def test_single_key_with_custom_limit_has_no_suffix():
    assert mod._format_drift(["only"], limit=1) == "only"


# _hashable: 5 of 5 modified versions detected
def test_hashable_converts_empty_and_nonempty_lists_to_tuples():
    assert mod._hashable([]) == ()
    assert mod._hashable([1, 2]) == (1, 2)
    assert mod._hashable([1, "x", None]) == (1, "x", None)


def test_hashable_converts_empty_and_sorted_nested_dicts():
    assert mod._hashable({}) == ()
    assert mod._hashable({"b": 1, "a": 2}) == (("a", 2), ("b", 1))
    assert mod._hashable({"z": 1, "a": 2, "m": 3}) == (
        ("a", 2),
        ("m", 3),
        ("z", 1),
    )


# _judged_values: 19 of 19 modified versions detected
def test_env_ignores_observe_only_keys_and_hashes_list_and_dict():
    config = {
        "env": {
            "ANTHROPIC_BASE_URL": "https://example.invalid",
            "ANTHROPIC_CUSTOM_MODEL_OPTION": {"x": [1, 2]},
            "ANTHROPIC_MODEL": "claude",
            "ANTHROPIC_DEFAULT_MODEL": "claude",
            "ANTHROPIC_DEFAULT_MODEL_NAME": ["a", "b"],
            "OTHER_KEY": {"z": 1, "a": 2},
        },
        "permissions": {"mode": "strict", "deny": ["x", "a", "m"]},
        "outputStyle": "json",
        "effortLevel": 2,
        "flags": {"verbose": True, "num": 3},
    }

    assert mod._judged_values(config) == {
        "env:ANTHROPIC_MODEL": "claude",
        "env:ANTHROPIC_DEFAULT_MODEL": "claude",
        "env:ANTHROPIC_DEFAULT_MODEL_NAME": ("a", "b"),
        "env:OTHER_KEY": (("a", 2), ("z", 1)),
        "permissions:mode": "strict",
        "permissions:deny": ("a", "m", "x"),
        "outputStyle": "json",
        "effortLevel": 2,
        "flag:verbose": True,
        "flag:num": 3,
    }


def test_judged_keys_do_not_include_model_and_non_string_flag_keys_are_skipped():
    config = {
        "env": {"ANTHROPIC_MODEL": "claude"},
        "permissions": {"mode": "strict", "deny": ["a"]},
        "model": "ignored",
        "outputStyle": "json",
        "effortLevel": 5,
        "flags": {"verbose": True, 1: "not-a-flag"},
    }

    assert mod._judged_values(config) == {
        "env:ANTHROPIC_MODEL": "claude",
        "permissions:mode": "strict",
        "permissions:deny": ("a",),
        "outputStyle": "json",
        "effortLevel": 5,
        "flag:verbose": True,
    }


# build_json: 37 of 37 modified versions detected
def _call(rows, **kwargs):
    return mod.build_json(
        rows,
        {"a": ["a1"], "b": ["b1"]},
        {"value": ["v1", "v2"]},
        2,
        30,
        "2025-01-01T00:00:00Z",
        deny_judged_by="inclusion",
        **kwargs,
    )


def _row(machine, state, deny=None):
    row = {"machine": machine, "state": state}
    if deny is not None:
        row["denyMissingCanon"] = deny
    return row


def test_build_json_json_output_is_valid_and_has_all_top_level_keys(tmp_path):
    rows = [{"machine": "m1", "state": "FRAIS", "path": "/a", "denyMissingCanon": []}]
    drift = {}
    split = {}

    result = mod.build_json(rows, drift, split, 1, 1, "now", "inclusion")
    payload = json.dumps(result)

    assert set(json.loads(payload)) == {"view", "generatedAt", "maxAgeMinutes",
                                        "summary", "splits", "machines"}
    assert re.search(r'"view": "config-view-fleet"', payload)
    assert re.search(r'"generatedAt": "now"', payload)
    assert re.search(r'"maxAgeMinutes": 1', payload)


def test_build_json_inclusion_missing_canon_and_split_values(tmp_path):
    rows = [
        {"machine": "m1", "state": "FRAIS", "path": "/a",
         "denyMissingCanon": ["entry1", "entry2"]},
        {"machine": "m2", "state": "FRAIS", "path": "/b",
         "denyMissingCanon": ["entry1"]},
    ]
    drift = {"m1": ["d"], "m2": []}
    split = {"k": [("v1", ["m1"]), ("v2", ["m2"]), ("v3", ["m1", "m2"])]}

    result = mod.build_json(
        rows, drift, split, 1, 5, "now", deny_judged_by="inclusion"
    )

    assert result["summary"]["denyMissingCanon"] == {"entry1": ["m1", "m2"],
                                                     "entry2": ["m1"]}
    assert result["splits"]["k"] == [
        {"value": "v1", "machines": ["m1"]},
        {"value": "v2", "machines": ["m2"]},
        {"value": "v3", "machines": ["m1", "m2"]},
    ]


def test_build_json_path_field_is_omitted_from_machine_entries_r1(tmp_path):
    rows = [{"machine": "m1", "state": "FRAIS", "path": "/a",
             "denyMissingCanon": [], "extra": 1}]
    drift = {"m1": []}
    split = {}

    result = mod.build_json(rows, drift, split, 1, 1, "now", "inclusion")

    assert result["machines"] == [
        {"machine": "m1", "state": "FRAIS", "denyMissingCanon": [],
         "extra": 1, "driftKeys": []}
    ]


def test_build_json_summary_counts_each_state_once():
    rows = [_row("m1", mod.STATE_FRAIS), _row("m2", mod.STATE_EN_RETARD),
            _row("m3", mod.STATE_ABSENT), _row("m4", mod.STATE_ILLISIBLE)]
    out = _call(rows)
    summary = out["summary"]
    assert summary["machines"] == 4
    assert summary["frais"] == 1
    assert summary["enRetard"] == 1
    assert summary["absent"] == 1
    assert summary["illisible"] == 1
    assert summary["driftQuorum"] == 2
    assert summary["driftingMachines"] == 2
    assert summary["denyJudgedBy"] == "inclusion"
    assert summary["denyMissingCanon"] is None
    assert summary["splitKeys"] == ["value"]


# load_deny_canon: 9 of 9 modified versions detected
def _write(tmp_path, value):
    path = tmp_path / "deny.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


# Passes on every modified version of the function (none of the nine changes
# what a missing template yields): kept for the behaviour, it detects nothing.
def test_load_deny_canon_returns_none_for_missing_template(tmp_path):
    assert mod.load_deny_canon(tmp_path / "missing.json") is None


def test_load_deny_canon_ignores_other_payload_keys(tmp_path):
    payload = {
        "permissions": {"deny": ["a", "b"]},
        "extra": {"permissions": {"deny": ["z"]}},
    }
    path = _write(tmp_path, payload)
    assert mod.load_deny_canon(path) == frozenset({"a", "b"})


# read_machine: 33 of 38 modified versions detected
@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_FRAIS", "FRAIS")
    monkeypatch.setattr(mod, "STATE_EN_RETARD", "EN_RETARD")
    monkeypatch.setattr(mod, "STATE_ABSENT", "ABSENT")
    monkeypatch.setattr(mod, "STATE_ILLISIBLE", "ILLISIBLE")
    return tmp_path


def write_snapshot(state_dir, machine, payload):
    path = state_dir / f"{machine}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_read_machine_missing_file_returns_absent(state_dir):
    row = mod.read_machine(state_dir, "m1", 1000, 300)
    assert row == {
        "machine": "m1",
        "path": os.path.join(str(state_dir), "m1.json"),
        "state": "ABSENT",
        "ageSeconds": None,
        "generatedAt": None,
        "config": None,
        "error": None,
        "chosenKeys": [],
    }


def test_read_machine_invalid_json_is_illisible_with_error(state_dir):
    path = write_snapshot(state_dir, "m1", "{")
    row = mod.read_machine(state_dir, "m1", 1000, 300)
    assert row["state"] == "ILLISIBLE"
    assert row["path"] == str(path)
    assert row["error"] == "not a JSON object"
    assert row["ageSeconds"] is None
    assert row["generatedAt"] is None


def test_read_machine_unparseable_generated_at_is_illisible(state_dir):
    write_snapshot(
        state_dir,
        "m1",
        {"generatedAt": "not-a-date", "config": {}},
    )
    row = mod.read_machine(state_dir, "m1", 1735689600, 300)
    assert row["state"] == "ILLISIBLE"
    assert row["error"] == "missing or unparseable generatedAt"
    assert row["ageSeconds"] is None
    assert row["generatedAt"] is None
    assert row["config"] is None
    assert row["chosenKeys"] == []


def test_read_machine_missing_config_object_is_illisible(state_dir):
    write_snapshot(
        state_dir,
        "m1",
        {"generatedAt": "2024-01-01T00:00:00+00:00"},
    )
    row = mod.read_machine(state_dir, "m1", 1735689599, 300)
    assert row["state"] == "ILLISIBLE"
    assert row["error"] == "missing config object"
    assert row["config"] is None


def test_read_machine_breaking_open_error_is_illisible_with_error(state_dir):
    # A folder cannot be opened as a file on any platform. A file made unreadable
    # with chmod 000 would stay readable on Windows and for root.
    os.mkdir(state_dir / "m1.json")
    row = mod.read_machine(state_dir, "m1", 1735689599, 300)
    assert row["state"] == "ILLISIBLE"
    assert row["error"] is not None
    assert row["error"] != ""
    assert row["ageSeconds"] is None
    assert row["config"] is None


def test_read_machine_en_retard_keeps_config_and_uses_chosen_keys(state_dir):
    write_snapshot(
        state_dir,
        "m1",
        {
            "generatedAt": "2024-01-01T00:00:00+00:00",
            "config": {"k": "v"},
        },
    )
    row = mod.read_machine(state_dir, "m1", 1735689601, 300)
    assert row["state"] == "EN_RETARD"
    assert row["config"] == {"k": "v"}
    assert row["chosenKeys"] == []
    assert row["error"] is None
