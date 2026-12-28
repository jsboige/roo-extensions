"""Unit tests of `scripts/diagnostic/collect_open_user_questions.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.

Extended on 2026-12-28 for #5747: the blocks of gesture_family and seat_of were
completed against the code of commit 4dba07b6, and every figure of this file was
measured again on that commit.
"""

import datetime
import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/collect_open_user_questions.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_collect_open_user_questions", SOURCE)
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


# gesture_family: 7 of 7 modified versions detected
def test_gesture_family_negation_does_not_carry_to_a_later_keyword():
    assert mod.gesture_family("pas de redémarrage il y a une heure, mais un jeton github") == (
        "github", "identifiants GitHub / git",
        "reconnecter l'identité GitHub du siège (ex. `gh auth login`, ou le jeton du siège)")


def test_gesture_family_second_keyword_counts_when_the_first_is_negated():
    assert mod.gesture_family("pas d'UAC, le double-clic est requis") == (
        "uac", "UAC / clic",
        "un seul clic UAC sur le siège (les demandes du siège batchées ensemble)")


def test_gesture_family_a_negated_keyword_alone_gives_nothing():
    assert mod.gesture_family("pas d'UAC, le redémarrage est requis") is None


@pytest.mark.parametrize(
    ("spaces", "expected"),
    [
        (8, None),
        (9, ("uac", "UAC / clic",
             "un seul clic UAC sur le siège (les demandes du siège batchées ensemble)")),
    ],
)
def test_gesture_family_a_negation_counts_up_to_twelve_characters_back(spaces, expected):
    # The keyword starts 4 + spaces characters in. The twelve characters read before it
    # still hold "sans" when spaces is 8, and lose it when spaces is 9.
    assert mod.gesture_family("sans" + " " * spaces + "UAC") == expected


# is_pinned_trace: 10 of 10 modified versions detected
def test_pinned_id_pattern_is_checked_with_substring():
    assert mod.is_pinned_trace({"id": "prefix:pinned-suffix", "tags": []}) is True


def test_tags_containing_pinned_substring_is_sufficient():
    assert mod.is_pinned_trace({"id": "machine:workspace:ic-123", "tags": ["pinned"]}) is True


# load_dashboards: 9 of 9 modified versions detected
def test_load_dashboards_replaces_invalid_utf8(tmp_path):
    file = tmp_path / "replacement.md"
    file.write_bytes(b"### [2024-01-02T10:00:00Z] global\n\xff\n")

    boards, errors = mod.load_dashboards([file])
    assert errors == []
    assert boards == [
        {
            "path": str(file),
            "type": "workspace",
            "entries": [
                {
                    "ts": datetime.datetime(
                        2024, 1, 2, 10, 0, 0, tzinfo=datetime.timezone.utc
                    ),
                    "lane": "global",
                    "tags": set(),
                    "body": "�",
                }
            ],
        }
    ]


def test_load_dashboards_continues_after_unreadable_file(tmp_path):
    unreadable = tmp_path / "unreadable.md"
    valid = tmp_path / "valid.md"
    valid.write_text("### [2024-01-02T10:00:00Z] workspace\nbody", encoding="utf-8")

    boards, errors = mod.load_dashboards([unreadable, valid])

    assert len(boards) == 1
    assert boards[0]["path"] == str(valid)
    assert len(errors) == 1
    assert errors[0].startswith(f"{unreadable}: ")


# part_marker: 7 of 7 modified versions detected
def test_part_marker_skips_metadata_line_before_marker():
    body = "[tags: x]\n**[PART 3/2]**"
    assert mod.part_marker(body) == (3, 2)


def test_part_marker_skips_multiple_metadata_lines_before_marker():
    body = "[msg: someone]\n[tags: x]\n**[PART 2/4]**"
    assert mod.part_marker(body) == (2, 4)


# pinned_degraded_note: 7 of 7 modified versions detected
LABEL = (
    "blocs épinglés du global non lus "
    "({reason}) — une lane qui y range son registre n'est pas dans cette vue"
)


def test_pinned_degraded_note_served_true_returns_none():
    assert mod.pinned_degraded_note({"served": True}) is None


def test_pinned_degraded_note_falsy_served_returns_label():
    expected = LABEL.format(reason="partial")
    assert mod.pinned_degraded_note({"served": False, "reason": "partial"}) == expected
    assert mod.pinned_degraded_note({"served": 0, "reason": "partial"}) == expected
    assert mod.pinned_degraded_note({"served": "", "reason": "partial"}) == expected
    assert mod.pinned_degraded_note({"served": [], "reason": "partial"}) == expected
    assert mod.pinned_degraded_note({"served": {}, "reason": "partial"}) == expected


def test_pinned_degraded_note_reason_empty_dict_returns_fallback():
    expected = LABEL.format(reason="sans motif")
    assert mod.pinned_degraded_note({"reason": {}, "served": False}) == expected


# seat_of: 8 of 9 modified versions detected
def test_seat_of_with_int_like_lane():
    assert mod.seat_of(123) == "123"


def test_seat_of_lstrip_strips_all_leading_tildes():
    assert mod.seat_of("~~Machine A") == "machine a"
    assert mod.seat_of("~~Machine A:lane-1") == "machine a"
    assert mod.seat_of("~~Machine A|lane-1") == "machine a"


def test_seat_of_strips_a_leading_tilde_and_no_other_character():
    assert mod.seat_of("XMachine A") == "xmachine a"


def test_seat_of_the_separator_tried_first_cuts_even_when_the_other_comes_earlier():
    assert mod.seat_of("machine:a|b") == "machine:a"


# type_from_name: 13 of 13 modified versions detected
@pytest.mark.parametrize(
    "name,expected",
    [
        ("global.md", "global"),
        ("machine-1.md", "machine"),
        ("machine-2.md", "machine"),
        ("machine-foo.md", "machine"),
        ("workspace.md", "workspace"),
        ("other.md", "workspace"),
    ],
)
def test_type_from_name(name, expected):
    assert mod.type_from_name(name) == expected


def test_type_from_name_global_without_md_extension():
    assert mod.type_from_name("global") == "global"
