"""Unit tests of `scripts/diagnostic/session-view.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit ba2f1a3de9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/session-view.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_session_view", SOURCE)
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


# _age_reference_ms: 7 of 7 modified versions detected
def test_age_reference_ms_prefers_updated_at_over_started_at():
    assert mod._age_reference_ms(
        {"updatedAt": 100, "startedAt": 1000}
    ) == 100


def test_age_reference_ms_returns_started_at_when_only_it_is_valid():
    assert mod._age_reference_ms(
        {"statusUpdatedAt": 0, "updatedAt": 0, "startedAt": 1000}
    ) == 1000


def test_age_reference_ms_accepts_small_positive_float():
    assert mod._age_reference_ms(
        {"statusUpdatedAt": 0.1, "updatedAt": 1, "startedAt": 10}
    ) == 0.1


def test_age_reference_ms_ignores_zero_negative_and_non_numeric_values():
    assert mod._age_reference_ms({"statusUpdatedAt": "5", "updatedAt": 0, "startedAt": -3}) is None
    assert mod._age_reference_ms({}) is None


# _format_age: 20 of 21 modified versions detected
def test_format_age_minutes_one_decimal_rounds():
    assert mod._format_age(600000) == "10.0m"
    assert mod._format_age(605000) == "10.1m"


def test_format_age_days_one_decimal_rounds():
    assert mod._format_age(86400000) == "1.0d"
    assert mod._format_age(86450000) == "1.0d"


def test_format_age_negative_is_clamped_to_zero_seconds():
    assert mod._format_age(-1) == "0s"
    assert mod._format_age(-1000) == "0s"


def test_format_age_none_returns_question_mark():
    assert mod._format_age(None) == "?"


@pytest.mark.parametrize(
    ("age_ms", "expected"),
    [
        (0, "0s"), (999, "1s"), (59999, "60s"),  # under a minute: whole seconds
        (60000, "1.0m"), (3599999, "60.0m"),  # under an hour
        (3600000, "1.0h"), (86399999, "24.0h"),  # under a day
        (86400000, "1.0d"), (172800000, "2.0d"),
    ],
)
def test_format_age_changes_unit_at_60_seconds_60_minutes_24_hours(age_ms, expected):
    assert mod._format_age(age_ms) == expected


def test_format_age_divides_by_the_exact_length_of_the_hour_and_of_the_day():
    # 1.05 hour and 1.05 day print as 1.1: a divisor off by one second prints 1.0
    assert mod._format_age(3780000) == "1.1h"
    assert mod._format_age(90720000) == "1.1d"


# load_sessions: 22 of 22 modified versions detected
def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)


def test_load_sessions_records_non_object_json(tmp_path):
    (tmp_path / "array.json").write_text("[]", encoding="utf-8")
    (tmp_path / "value.json").write_text("42", encoding="utf-8")

    records = mod.load_sessions(str(tmp_path))

    assert records == [
        {"__file__": "array.json", "__error__": "not a JSON object", "pid": None},
        {"__file__": "value.json", "__error__": "not a JSON object", "pid": None},
    ]


def test_load_sessions_only_reads_direct_children(tmp_path):
    _write_json(tmp_path / "top.json", {"pid": 1})
    nested = tmp_path / "nested"
    nested.mkdir(parents=True, exist_ok=True)
    _write_json(nested / "child.json", {"pid": 2})

    records = mod.load_sessions(str(tmp_path))

    assert records == [{"pid": 1, "__file__": "top.json"}]


def test_load_sessions_records_invalid_json(tmp_path):
    _write_json(tmp_path / "a.json", {"pid": 1})
    (tmp_path / "c.json").write_text("ignored", encoding="utf-8")
    (tmp_path / "d.json").write_text("{", encoding="utf-8")

    records = mod.load_sessions(str(tmp_path))

    assert records == [
        {"pid": 1, "__file__": "a.json"},
        {
            "__file__": "c.json",
            "__error__": "Expecting value: line 1 column 1 (char 0)",
            "pid": None,
        },
        {"__file__": "d.json", "__error__": "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)", "pid": None},
    ]


def test_load_sessions_skips_a_directory_and_another_file_type_then_goes_on(tmp_path):
    (tmp_path / "a-folder.json").mkdir()  # listed by the directory, not a file
    _write_json(tmp_path / "b.json", {"pid": 1})
    (tmp_path / "c.txt").write_text("{}", encoding="utf-8")

    assert mod.load_sessions(str(tmp_path)) == [{"pid": 1, "__file__": "b.json"}]


def test_load_sessions_an_empty_object_still_gives_its_file(tmp_path):
    (tmp_path / "empty.json").write_text("{}", encoding="utf-8")

    assert mod.load_sessions(str(tmp_path)) == [{"__file__": "empty.json"}]
