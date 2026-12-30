"""Unit tests of `scripts/diagnostic/check-degraded-escalations.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 805a2d4cb1 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-degraded-escalations.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_degraded_escalations", SOURCE)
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


# _human_age: 11 of 11 modified versions detected
@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "il y a 0 s"),
        (1, "il y a 1 s"),
        (89, "il y a 89 s"),
        (90, "il y a 2 min"),
        (5399, "il y a 90 min"),
        (5400, "il y a 1.5 h"),
        (36000, "il y a 10.0 h"),
        (35999.9, "il y a 10.0 h"),
        (36000.0, "il y a 10.0 h"),
        (6_480_000, "il y a 1800.0 h"),
    ],
)
def test_human_age_matches_duration_and_rounding(seconds, expected):
    assert mod._human_age(seconds) == expected


def test_human_age_clamps_negative_seconds_to_zero():
    assert mod._human_age(-30) == "il y a 0 s"


# _seat_slug: 7 of 7 modified versions detected
def test_seat_slug_falls_back_to_hardcoded_seat(monkeypatch):
    monkeypatch.delenv("COMPUTERNAME", raising=False)
    monkeypatch.delenv("HOSTNAME", raising=False)
    assert mod._seat_slug() == "seat"
    assert mod._seat_slug("") == "seat"
    assert mod._seat_slug(None) == "seat"


def test_seat_slug_only_separators_falls_back_to_seat():
    assert mod._seat_slug("///") == "seat"


def test_seat_slug_keeps_the_first_letter_of_a_seat_name():
    assert mod._seat_slug("XPS-01") == "XPS-01"


# nonconforming_item_note: 8 of 8 modified versions detected
@pytest.fixture
def item():
    return {
        "lane": "  machine:sub/  |  /a/b/roo-extensions  ",
        "posted": "2024-01-02T03:04:05+01:00",
    }


def test_message_ids_none_is_treated_as_empty(item):
    assert mod.nonconforming_item_note(item, None) == mod.nonconforming_item_note(item)


def test_colon_in_machine_part_is_kept_in_the_selection():
    item = {
        "lane": "machine: 02|posted",
        "posted": "2024-01-02T03:04:05+01:00",
    }
    note = mod.nonconforming_item_note(item)
    assert note == (
        "[msg: aucun] portee : scope: 03:04Z "
        "espace lu : posted ; "
        "selection : --lane machine: 02:posted"
    )


# scope_marker_text: 17 of 17 modified versions detected
def test_dedicated_scope_lines_are_joined_when_there_are_several():
    body = "scope: alpha\nportée: beta\n"
    assert mod.scope_marker_text(body) == "alpha\nbeta"


def test_immediate_scope_accepts_full_identifier_form():
    body = "[REPAIRED] scope: ESC-2025-0142\n"
    assert mod.scope_marker_text(body) == "ESC-2025-0142"


def test_immediate_scope_rejects_seconds_and_bad_targets():
    body = "[REPAIRED] scope: 15:24:54Z\n"
    assert mod.scope_marker_text(body) == ""

    for bad in ("25:00Z", "15:24", "2025-01-02T15:24:00Z"):
        assert mod.scope_marker_text(f"[REPAIRED] scope: {bad}\n") == ""


@pytest.mark.parametrize("identifier", ["A12_3456", "X12_3456", "12_3456X"])
def test_shortest_identifier_keeps_its_edge_letters(identifier):
    assert mod.scope_marker_text("[REPAIRED] scope: %s\n" % identifier) == identifier


def test_identifier_one_sign_shorter_is_refused():
    assert mod.scope_marker_text("[REPAIRED] scope: A12_345\n") == ""
