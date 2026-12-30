"""Unit tests of `scripts/diagnostic/collect_open_user_questions.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 805a2d4cb1 and fails on at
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
from unittest.mock import MagicMock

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


# _carried_paren: 6 of 6 modified versions detected
def test_carried_paren_returns_attached_when_supplied():
    attached = "(9 j)"
    text = "(7 j)"
    assert mod._carried_paren(text, attached) == attached


def test_carried_paren_ignores_ageless_paren_after_age():
    assert mod._carried_paren("(7 j) and (close)") == "7 j"


# closure_citation: 9 of 9 modified versions detected
def test_closure_citation_returns_none_without_exactly_one_question_id():
    assert mod.closure_citation("[ASK-USER][CLOS] — close le 08/12") is None
    assert mod.closure_citation(
        "[ASK-USER][CLOS] Q25 — close, Q26 — close le 08/12"
    ) is None


def test_closure_citation_accepts_concern_id_as_single_question_id():
    line = "[ASK-USER][CLOS] C-30393 — Concern, close le 08/12"
    result = mod.closure_citation(line)
    assert result["qid"] == "C-30393"
    assert result["age_days"] is None
    assert result["state"] == "closed"


def test_closure_citation_needs_the_header_first():
    assert mod.closure_citation("X[ASK-USER][CLOS] Q25 — relance, close le 08/12") is None


# declaration_carries_the_question: 27 of 27 modified versions detected
def test_below_fields_need_an_unlisted_qid_when_questions_are_listed():
    line = "[ASK-USER] po-2024 — une fenêtre UAC de ~10 s."
    assert mod.declaration_carries_the_question(
        line,
        [{"qid": "Q-1"}],
        ["Ce qui se passe : …", "Ce qui est demandé : …"],
    ) is None


def test_unlisted_qid_subject_keeps_qid_in_excerpt():
    line = "[ASK-USER] po-2028:vllm — Q-po2028-19 **étendue**"
    assert mod.declaration_carries_the_question(line, [], [""]) == {
        "qid": "Q-po2028-19",
        "age_days": None,
        "excerpt": "Q-po2028-19 étendue",
        "state": "open",
    }


def test_inline_mandate_without_qid_uses_full_remainder():
    line = (
        "[ASK-USER] po-2024 — "
        "une fenêtre UAC de ~10 s, "
        "sans réponse depuis 3 j, "
        "ce qui est demandé."
    )
    assert mod.declaration_carries_the_question(line, [], [""]) == {
        "qid": "~po-2024 — une fenêtre UA",
        "age_days": 3,
        "excerpt": (
            "po-2024 — une fenêtre UAC de ~10 s, sans réponse depuis 3 j, "
            "ce qui est demandé."
        ),
        "state": "open",
    }


def test_below_fields_describing_another_question_are_rejected():
    line = "[ASK-USER] po-2024 — une fenêtre UAC de ~10 s."
    assert mod.declaration_carries_the_question(
        line,
        [],
        [
            "Q17-A close (décision régie : (b)) — reste Q17-B : …",
            "Ce qui se passe : …",
            "Ce qui est demandé : …",
        ],
    ) == {
        "qid": "~po-2024 — une fenêtre UA",
        "age_days": None,
        "excerpt": "po-2024 — une fenêtre UAC de ~10 s.",
        "state": "open",
    }


def test_below_closed_field_stays_non_parsed():
    line = "[ASK-USER] po-2024 — une fenêtre UAC de ~10 s."
    assert mod.declaration_carries_the_question(
        line,
        [],
        ["Ce qui se passe : …", "Ce qui est demand[ée] sans action : …"],
    ) is None


def test_declaration_announcing_two_questions_is_not_one_of_them():
    line = "[ASK-USER] po-2028:vllm — 2 questions ouvertes, dont Q-po2028-19"
    assert mod.declaration_carries_the_question(line, [], [""]) is None


def test_two_field_blocks_below_describe_several_questions():
    line = "[ASK-USER] po-2024 — une fenêtre UAC de ~10 s."
    assert mod.declaration_carries_the_question(
        line,
        [],
        ["Ce qui se passe : …", "Ce qui se passe : …", "Ce qui est demandé : …"],
    ) is None


def test_fields_below_a_closed_title_stay_non_parsed():
    line = "[ASK-USER] po-2024 — une fenêtre UAC de ~10 s (6 j, close)"
    assert mod.declaration_carries_the_question(
        line,
        [],
        ["Ce qui se passe : …", "Ce qui est demandé : …"],
    ) is None


def test_another_header_after_the_tag_is_not_the_question():
    line = "[ASK-USER] [REPLY-USER] po-2028:vllm — Q-po2028-19"
    assert mod.declaration_carries_the_question(line, [], [""]) is None


# parse_declaration_line: 14 of 15 modified versions detected
def test_parse_declaration_line_closes_on_answered_parenthesis():
    line = "[ASK-USER] — **Q81, machine** (6 j ; répondue « OK »)"
    result = mod.parse_declaration_line(line)

    assert result is not None
    assert result["qid"] == "Q81"
    assert result["age_days"] == 6
    assert result["state"] == "closed"


def test_parse_declaration_line_returns_question_with_attached_closure():
    line = "[ASK-USER] — **Q80, collecteur Docker** (31 j, close)"
    result = mod.parse_declaration_line(line)

    assert result is not None
    assert result["qid"] == "Q80"
    assert result["age_days"] == 31
    assert result["state"] == "closed"
    assert result["excerpt"] == "Q80, collecteur Docker  (31 j, close)"


# read_pinned_from_store: 6 of 6 modified versions detected
@pytest.fixture
def pinned_json():
    return json.dumps({
        "success": True,
        "pinnedWindow": "ok",
        "pinned": [
            {
                "lane": "m1|w1",
                "updatedAt": "2024-01-01T00:00:00Z",
                "machine": "m1",
                "workspace": "w1",
                "content": "question 1",
            },
        ],
    })


@pytest.fixture
def pinned_organ_2(pinned_json):
    organ = MagicMock()
    organ.read_arguments_for_key.return_value = {
        "type": "read",
        "machineId": "m1",
        "workspace": "w1",
    }
    organ.tool_result_text.return_value = pinned_json
    return organ


def test_read_pinned_from_store_none_result_is_unserved_not_empty(
    pinned_organ_2,
):
    pinned_organ_2.tool_result_text.return_value = None
    call_mock = MagicMock(return_value=None)

    report = mod.read_pinned_from_store(
        pinned_organ_2,
        call_mock,
        "http://example.invalid/",
        None,
    )

    call_mock.assert_called_once_with(
        {
            "type": "read",
            "machineId": "m1",
            "workspace": "w1",
            "section": "pinned",
        },
        "http://example.invalid/",
        None,
        timeout=10.0,
    )
    assert report == {
        "served": False,
        "reason": "lecture store muette",
        "entries": [],
        "unread": [],
    }


def test_read_pinned_from_store_parses_the_tool_result(pinned_organ_2, monkeypatch):
    report = {"served": True, "reason": None, "entries": [], "unread": []}
    parser = MagicMock(return_value=report)
    monkeypatch.setattr(mod, "pinned_from_store_json", parser)
    call = MagicMock(return_value=object())

    assert mod.read_pinned_from_store(
        pinned_organ_2,
        call,
        "http://example.invalid/",
        None,
    ) is report
    parser.assert_called_once_with(pinned_organ_2, pinned_organ_2.tool_result_text.return_value)


# without_part_marker: 11 of 12 modified versions detected
@pytest.mark.parametrize(
    "body",
    [
        "",
        "\n\n\n",
        "  \n   \n  \n",
        "[msg: someone]\n\n",
        "   [tags: a]\n  \n",
        "prefix\n[reply-to: x]\n\n",
        "prefix\n[msg: x]\n\n",
        "prefix\n[ack: y]\n\n",
        "prefix\n[tags: z]\n\n",
    ],
)
def test_without_part_marker_removes_empty_and_meta_lines_before_marker(body):
    assert mod.without_part_marker(body) == ""


def test_without_part_marker_part_marker_requires_spaces_inside_brackets():
    body = "**[PART 1 / 1]**\nbody\n"
    assert mod.without_part_marker(body) == "body"


def test_without_part_marker_keeps_the_line_breaks_of_the_part():
    body = "**[PART 1 / 1]**\nfirst\nsecond\n"
    assert mod.without_part_marker(body) == "first\nsecond"


def test_without_part_marker_keeps_the_first_character_of_the_part():
    body = "**[PART 1 / 1]**\nX marks the spot\n"
    assert mod.without_part_marker(body) == "X marks the spot"


def test_without_part_marker_blank_line_before_the_marker_does_not_stop_the_read():
    body = "\n**[PART 1 / 1]**\nbody\n"
    assert mod.without_part_marker(body) == "body"
