"""Unit tests of `scripts/diagnostic/probe-hermes-liveness.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.

Extended on 2026-12-28 for #5747: the block of _parse_epoch was completed against
the code of commit 4dba07b6, and every figure of this file was measured again on
that commit.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/probe-hermes-liveness.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_probe_hermes_liveness", SOURCE)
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


# _error_len_of: 7 of 7 modified versions detected
@pytest.mark.parametrize(
    ("error_col", "expected"),
    [
        (None, 0),
        ("", 0),
        (0, 0),
        (False, 0),
    ],
)
def test_error_len_of_returns_zero_when_error_col_is_falsy(error_col, expected):
    assert mod._error_len_of({"anything": "ignored"}, error_col) == expected


@pytest.mark.parametrize(
    ("error_col", "value", "expected"),
    [
        ("error_col", None, 0),
        ("error_col", "", 0),
        ("error_col", "   ", 0),
        ("error_col", "  hello  ", 5),
        ("error_col", "0", 1),
        ("error_col", " 0 ", 1),
        ("error_col", "hello", 5),
    ],
)
def test_error_len_of_measures_stripped_value(error_col, value, expected):
    assert mod._error_len_of({error_col: value}, error_col) == expected


# _extract_jobs: 13 of 13 modified versions detected
def test_extract_jobs_empty_list_returns_empty_list():
    assert mod._extract_jobs([]) == []


def test_extract_jobs_dict_with_empty_jobs_list_returns_empty_list():
    assert mod._extract_jobs({"jobs": []}) == []


def test_extract_jobs_dict_with_jobs_object_sets_ids():
    assert mod._extract_jobs(
        {"jobs": {"one": {"cmd": "x"}, "two": {"cmd": "y"}}}
    ) == [
        {"id": "one", "cmd": "x"},
        {"id": "two", "cmd": "y"},
    ]


def test_extract_jobs_non_list_or_dict_returns_empty_list():
    assert mod._extract_jobs("nope") == []
    assert mod._extract_jobs(None) == []
    assert mod._extract_jobs(42) == []


# _job_label: 7 of 7 modified versions detected
def test_job_label_ignores_non_string_values():
    job = {
        "name": 7,
        "title": ["not", "a", "string"],
        "slug": {"key": "still not a string"},
    }
    assert mod._job_label(job) == ""


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ({}, ""),
        ({"name": ""}, ""),
        ({"title": "  "}, ""),
        ({"slug": "\t"}, ""),
        ({"name": 12, "title": None, "slug": False}, ""),
        ({"name": "  Hermes  ", "title": "ignored", "slug": "ignored"}, "Hermes"),
        ({"name": "  ", "title": "  Edge Case  ", "slug": "ignored"}, "Edge Case"),
        ({"name": "  ", "title": "  ", "slug": "  Last  "}, "Last"),
        ({"name": "A" * 61, "title": "Fallback"}, "A" * 60),
        ({"name": "  " + "A" * 61, "title": "Fallback"}, "A" * 60),
        ({"name": "  " + "A" * 60, "title": "Fallback"}, "A" * 60),
        ({"name": "x" * 61, "title": "y" * 61, "slug": "z" * 61}, "x" * 60),
        ({"name": 1, "title": 2, "slug": 3}, ""),
        ({"name": "Name", "title": "Title", "slug": "Slug"}, "Name"),
        ({"name": "  ", "title": "Title", "slug": "Slug"}, "Title"),
        ({"name": "  ", "title": "  ", "slug": "Slug"}, "Slug"),
    ],
)
def test_job_label_prefers_name_title_slug_and_trims(job, expected):
    assert mod._job_label(job) == expected


# _parse_epoch: 13 of 13 modified versions detected
@pytest.mark.parametrize(
    "value,expected",
    [
        ("2023-01-01T00:00:00Z", 1672531200.0),
        ("2023-01-01T00:00:00+00:00", 1672531200.0),
        ("2023-01-01T00:00:00", 1672531200.0),
        (
            "2023-01-01T00:00:00+01:00",
            1672531200.0 - 3600.0,
        ),
        (
            "2023-01-01T00:00:00-05:00",
            1672531200.0 + 5 * 3600.0,
        ),
        ("2023-01-01", 1672531200.0),
        ("   2023-01-01T00:00:00Z   ", 1672531200.0),
        ("2023-13-01T00:00:00Z", None),
        ("not-a-date", None),
    ],
)
def test_parse_epoch_iso(value, expected):
    assert mod._parse_epoch(value) == expected


def test_parse_epoch_float_millisecond_threshold():
    assert mod._parse_epoch(1e11) == 1e11
    assert mod._parse_epoch(1e11 + 1) == 1e8 + 0.001


def test_parse_epoch_milliseconds_text():
    assert mod._parse_epoch("1700000000000") == 1700000000.0
    assert mod._parse_epoch("1700000000000.5") == 1700000000.0005


def test_parse_epoch_day_alone_followed_by_z():
    assert mod._parse_epoch("2023-01-01Z") == 1672531200.0
