"""Unit tests of `scripts/scheduling/refresh-vibe-queue.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4dba07b6c9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
import pytest
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SOURCE = (Path(__file__).resolve().parent / "../../scheduling/refresh-vibe-queue.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_refresh_vibe_queue", SOURCE)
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


# _cell_output: 26 of 26 modified versions detected
def test_cell_output_concatenates_plain_text_and_ignores_stderr():
    cell = {
        "outputs": [
            {"output_type": "tool", "name": "stdout", "data": {"text/plain": "plain"}},
            {"output_type": "tool", "name": "stderr", "data": {"text/plain": "ignored"}},
            {"output_type": "tool", "name": "stdout", "text": "direct"},
        ]
    }
    assert mod._cell_output(cell) == ("plain" + "direct", False)


def test_cell_output_error_output_returns_empty_without_reading_text():
    cell = {
        "outputs": [
            {"output_type": "tool", "text": "before"},
            {"output_type": "error", "name": "stderr", "text": "error"},
        ]
    }
    assert mod._cell_output(cell) == ("", False)


def test_cell_output_image_output_marks_rich_without_text():
    cell = {
        "outputs": [
            {"output_type": "tool", "data": {"image/png": "b64", "text/plain": "before"}},
            {"output_type": "tool", "data": {"text/plain": "after"}},
        ]
    }
    assert mod._cell_output(cell) == ("before" + "after", True)


def test_cell_output_html_table_marks_rich_even_without_text():
    cell = {
        "outputs": [
            {"output_type": "tool", "data": {"text/html": "<table>"}},
            {"output_type": "tool", "data": {"text/html": "plain-ish"}},
        ]
    }
    assert mod._cell_output(cell) == ("", True)


# _is_listed_pr: 10 of 10 modified versions detected
@pytest.mark.parametrize(
    "p,expected",
    [
        ({"head": {"ref": "refs/heads/main", "sha": "a" * 40}, "number": 1}, True),
        (
            {"head": {"ref": "refs/heads/main", "sha": "A" * 40}, "number": 1},
            False,
        ),
        (
            {"head": {"ref": "refs/heads/main", "sha": "a" * 40}, "number": 0},
            True,
        ),
        (
            {"head": {"ref": "refs/heads/main", "sha": "a" * 40}, "number": -1},
            True,
        ),
        (
            {"head": {"ref": "refs/heads/main", "sha": "a" * 40}, "number": 1.0},
            False,
        ),
        (
            {"head": {"ref": "refs/heads/main", "sha": "a" * 40}, "number": "1"},
            False,
        ),
        ({"head": {"ref": "refs/heads/main", "sha": "a" * 39}, "number": 1}, False),
        ({"head": {"ref": "refs/heads/main", "sha": "a" * 41}, "number": 1}, False),
        (
            {"head": {"ref": "refs/heads/main", "sha": "g" + "a" * 39}, "number": 1},
            False,
        ),
        ({"head": {"ref": "", "sha": "a" * 40}, "number": 1}, False),
        ({"head": {"ref": None, "sha": "a" * 40}, "number": 1}, False),
        ({"head": {"sha": "a" * 40}, "number": 1}, False),
        ({"head": {"ref": 123, "sha": "a" * 40}, "number": 1}, False),
        ({"head": [], "number": 1}, False),
        ({"head": "abc", "number": 1}, False),
        ({"head": None, "number": 1}, False),
        ({"head": {"ref": "main", "sha": 123}, "number": 1}, False),
        ({"head": {"ref": 1, "sha": "a" * 40}, "number": 1}, False),
        ({"head": {"ref": "main", "sha": None}, "number": 1}, False),
        ([], False),
        (None, False),
        ("not-a-dict", False),
        ({"head": {"ref": "main", "sha": "a" * 40}}, False),
    ],
)
def test_is_listed_pr(p, expected):
    assert mod._is_listed_pr(p) is expected


def test_is_listed_pr_empty_dict_is_not_listed():
    assert mod._is_listed_pr({}) is False


# _numbers: 8 of 10 modified versions detected
def test_numbers_two_digit_integer_is_ignored():
    assert mod._numbers("27") == set()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("", set()),
        ("abc", set()),
        ("12", set()),
        ("123", {"123"}),
        ("12345", {"12345"}),
        ("12,5", {"12.5"}),
        ("3,1415", {"3.1415"}),
        ("1.000", {"1.000"}),
        ("2023", {"2023"}),
        ("12.5 et 13", {"12.5"}),
        ("12.5 et 123", {"12.5", "123"}),
        ("123 et 345", {"123", "345"}),
        ("123 et 345 et 12.5", {"12.5", "123", "345"}),
        ("1,234", {"1.234"}),
        ("123.456", {"123.456"}),
        ("12,34 et 123", {"12.34", "123"}),
        ("abc 123abc", {"123"}),
        ("abc 123abc.456", {"123", "456"}),
    ],
)
def test_numbers_matches_specification(text, expected):
    assert mod._numbers(text) == expected


# _parse_stamp: 6 of 7 modified versions detected
def test_parse_stamp_rejects_non_string_values():
    assert mod._parse_stamp(20240102) is None
    assert mod._parse_stamp(["2024-01-02T03:04:05Z"]) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-01-02T03:04:05+02:00", datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=2)))),
        ("2024-01-02T03:04:05Z", datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc)),
        (" 2024-01-02T03:04:05Z ", datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc)),
        (
            "2024-01-02T03:04:05",
            datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        ),
        (
            "2024-01-02 03:04:05",
            datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        ),
    ],
)
def test_parse_stamp_returns_aware_utc_datetime(value, expected):
    assert mod._parse_stamp(value) == expected


# _prose_lines: 5 of 5 modified versions detected
def test_prose_lines_removes_html_comments_and_blank_lines():
    cell = {"source": "  <!-- hidden -->\n\n# Title\n<!-- note -->\n\nLine\n"}
    assert mod._prose_lines(cell) == ["# Title", "Line"]


def test_prose_lines_keeps_decor_like_prose_that_is_not_exact_line():
    cell = {"source": "![a](b)\ntext\n---\ntext\n"}
    assert mod._prose_lines(cell) == ["text", "text"]


# parse_queue: 8 of 8 modified versions detected
def test_parse_queue_returns_valid_object_with_grains_list():
    result = mod.parse_queue(json.dumps({"grains": [{"id": "a"}]}))
    assert result == {"grains": [{"id": "a"}]}


def test_parse_queue_rejects_grains_not_a_list():
    with pytest.raises(ValueError) as exc:
        mod.parse_queue('{"grains": "abc"}')
    assert exc.value.args == (
        "Invalid queue: expected an object containing a list of grain objects",
    )


# scan_md_table: 15 of 15 modified versions detected
@pytest.fixture
def script_file(tmp_path):
    script = tmp_path / "scripts" / "notebook_tools" / "scan_md_table_syntax.py"
    script.parent.mkdir(parents=True)
    script.touch()
    return script


def test_scan_md_table_raises_when_script_is_missing(tmp_path):
    with pytest.raises(SystemExit) as exc_info:
        mod.scan_md_table(tmp_path)

    assert exc_info.value.code == (
        "detecteur absent: %s"
        % (tmp_path / "scripts" / "notebook_tools"
           / "scan_md_table_syntax.py")
    )


def test_scan_md_table_calls_script_with_json_flag_and_notebook_name(script_file, tmp_path):
    def fake_sh(cmd, cwd=None, check=True):
        assert cmd == [
            "python",
            str(tmp_path / "scripts" / "notebook_tools" / "scan_md_table_syntax.py"),
            "--json",
            "MyIA.AI.Notebooks",
        ]
        return json.dumps({"files": [{"path": "x", "findings": []}]})

    with patch.object(mod, "sh", side_effect=fake_sh), patch.object(
        mod.sys, "executable", "python"
    ):
        result = mod.scan_md_table(tmp_path)

    assert result == {}


def test_scan_md_table_normalizes_backslash_path_without_slash_r2(script_file, tmp_path):
    def fake_sh(cmd, cwd=None, check=True):
        return json.dumps(
            {"files": [{"path": "A\\B\\note.md", "findings": [{"line": 1, "type": "bad"}]}]}
        )

    with patch.object(mod, "sh", side_effect=fake_sh):
        result = mod.scan_md_table(tmp_path)

    assert result == {"A/B/note.md": [{"line": 1, "type": "bad"}]}


# split_domain: 7 of 7 modified versions detected
def test_split_domain_empty_input():
    assert mod.split_domain({}) == [{}]


def test_split_domain_ties_sorted_by_path():
    files = {
        "b.py": ["x", "y"],
        "a.py": ["x", "y"],
        "c.py": ["x"],
    }
    assert mod.split_domain(files, max_files=2) == [
        {"a.py": ["x", "y"], "c.py": ["x"]},
        {"b.py": ["x", "y"]},
    ]
