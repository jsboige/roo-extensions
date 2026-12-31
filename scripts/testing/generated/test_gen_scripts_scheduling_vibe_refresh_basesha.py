"""Unit tests of `scripts/scheduling/vibe-refresh-basesha.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 7c05a5a752 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../scheduling/vibe-refresh-basesha.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_vibe_refresh_basesha", SOURCE)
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


# prose_walls: 9 of 9 modified versions detected
def test_prose_walls_ignores_table_blocks_even_when_long():
    table = "| " + "a" * 2500 + " |"
    text = (
        "a" * 2001 + "\n\n"
        + table + "\n\n"
        + "| " + "b" * 2000 + " |"
    )
    assert mod.prose_walls(text) == [2001]


def test_prose_walls_handles_empty_and_crlf_input():
    assert mod.prose_walls("") == []
    assert mod.prose_walls("\r\n\r\n") == []
    assert mod.prose_walls("\r".join("x" * 2001)) == [2001]


def test_prose_walls_excludes_block_that_is_exactly_two_thousand_characters():
    assert mod.prose_walls("a" * 2000) == []


def test_prose_walls_excludes_a_long_block_that_contains_a_single_table_row():
    block = ("a" * 2000 + "\n" + "| col |\n")
    assert mod.prose_walls(block) == []


# target_of: 11 of 11 modified versions detected
@pytest.fixture
def base_grain():
    return {
        "targetPath": None,
        "payload": "",
    }


def test_target_of_handles_missing_payload(base_grain):
    grain = base_grain
    del grain["payload"]
    grain["targetPath"] = "missing/payload"
    assert mod.target_of(grain) == "missing/payload"


def test_target_of_returns_stripped_value_for_third_pattern_with_exact_spelling(base_grain):
    grain = base_grain
    grain["payload"] = "aérer le mur de texte de document/basesha/11 uniquement"
    assert mod.target_of(grain) == "document/basesha/11"


def test_target_of_explicit_empty_string_falls_back_to_payload(base_grain):
    grain = base_grain
    grain["targetPath"] = ""
    grain["payload"] = "aération mécanique de document/basesha/13 uniquement"
    assert mod.target_of(grain) == "document/basesha/13"


def test_target_of_first_pattern_matches_on_a_later_line(base_grain):
    grain = base_grain
    grain["payload"] = "some text\naerer le mur de texte de document/basesha/9 (paragraphe)"
    assert mod.target_of(grain) == "document/basesha/9"


def test_target_of_removes_the_backticks_and_nothing_else(base_grain):
    grain = base_grain
    grain["payload"] = "aérer le mur de texte de `Xdocument/basesha/15` uniquement"
    assert mod.target_of(grain) == "Xdocument/basesha/15"
