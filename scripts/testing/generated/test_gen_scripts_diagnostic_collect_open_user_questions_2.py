"""Unit tests of `scripts/diagnostic/collect_open_user_questions.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 8a33a25cdc and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
Some sections were corrected by hand; their figure was re-measured in the harness
sandbox, on the commit of this file.
"""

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


# _declaration_line_range: 6 of 6 modified versions detected
def test_declaration_line_range_handles_empty_text():
    assert mod._declaration_line_range("") == (0, 0)


def test_declaration_line_range_accepts_case_insensitive_ask_user_token():
    text = "pre\n[ Ask-User ]\nbody\n"
    assert mod._declaration_line_range(text) == (4, 16)


# _is_bold_title: 8 of 10 modified versions detected
def test_is_bold_title_five_characters_is_the_shortest_title():
    assert mod._is_bold_title("**a**") is True
    assert mod._is_bold_title("****") is False


def test_is_bold_title_refuses_a_second_bold_run():
    assert mod._is_bold_title("**a** ") is True
    assert mod._is_bold_title("**a** **") is False
    assert mod._is_bold_title("**a** **b**") is False


# _is_table_header: 4 of 4 modified versions detected
def test_is_table_header_requires_actual_separator_row():
    header = "| Nom |"
    values = "| Alice | 3 |"

    assert mod._is_table_header(header, values) is False


def test_is_table_header_accepts_unpadded_pipes_and_leading_whitespace():
    header = "| Nom | Valeur |"
    separator = "| --- | :---: |"

    assert mod._is_table_header(header, separator) is True
    assert mod._is_table_header(" | Nom | Valeur |", separator) is True
    assert mod._is_table_header(header, "  |---|:--:|  ") is True
    assert mod._is_table_header(header, "| --- | :---: | ") is True


# _is_table_separator: 6 of 6 modified versions detected
@pytest.mark.parametrize(
    "cells",
    [
        ["---"],
        [":--:"],
        [" - - "],
        ["---", ":", " --:"],
    ],
)
def test_is_table_separator_accepts_valid_rows(cells):
    assert mod._is_table_separator(cells) is True


def test_is_table_separator_rejects_all_x_cells():
    assert mod._is_table_separator(["X", "X"]) is False


# _paragraph_age: 5 of 5 modified versions detected
def test_paragraph_age_decimal_label_falls_back_to_integer_floor():
    text = "Âge : 2,3 j."
    assert mod._paragraph_age(text) == 2


def test_paragraph_age_no_label_but_age_in_parenthesis():
    text = "(sans réponse depuis 7 j) : question ouverte."
    assert mod._paragraph_age(text) == 7


# alias_for_lane: 9 of 10 modified versions detected
@pytest.fixture
def aliases():
    return [
        {"machine": "myia-po-2026", "from": "Embeddings"},
        {"machine": "myia-po-2026", "from": "Embedding"},
    ]


def test_alias_for_lane_compares_workspace_without_case(aliases):
    assert mod.alias_for_lane("myia-po-2026|EMBEDDINGS", aliases) is aliases[0]


def test_alias_for_lane_ignores_a_near_spelling():
    lane = "myia-po-2026|Embeddings"
    assert mod.alias_for_lane(
        lane, [{"machine": "myia-po-2026", "from": "embdignings"}]
    ) is None


# answered_items: 8 of 8 modified versions detected
@pytest.fixture
def lines():
    return [
        "Volet 3",
        "Que puis-je faire ?",
        "### Répondue",
        "- Réponse : A",
        "Geste attendu de toi",
        "- Reste à faire : B",
        "**Répondues :**",
        "1. Réponse 1",
        "2. Réponse 2",
        "## Ouvertes",
        "- Ce qui est demandé : X",
        "**Ce qui est demandé**",
        "3. Réponse 3",
        "- Ce qui est demandé :",
        "- Réponse 4",
        "### Répondue",
        "4. Réponse 4",
        "### Répondues",
        "5. Réponse 5",
    ]


def test_answered_items_handles_empty_input_and_partial_rubrics():
    assert mod.answered_items([]) == set()
    assert mod.answered_items(["### Répondue"]) == set()
    assert mod.answered_items(["- Réponse"]) == set()


def test_answered_items_section_ends_at_an_ask_user_line():
    source = [
        "### Répondue",
        "- Réponse 1",
        "## [ASK-USER] lane",
        "- Réponse 2",
    ]
    assert mod.answered_items(source) == {1}


def test_answered_items_collects_direct_listed_items_under_answered_rubric(lines):
    assert mod.answered_items(lines) == {3, 7, 8, 16, 18}


# close_under_rubric: 4 of 4 modified versions detected
@pytest.mark.parametrize(
    "question",
    [
        {},
        {"state": "open"},
        {"state": "closed", "age": 3, "text": "Q"},
        {"state": "open", "age": None, "text": ""},
        {"state": "closed", "age": 0, "text": "Q", "extra": 1},
        {"state": "open", "age": -1, "text": "Q", "extra": True},
        {"state": "closed", "age": 2.5, "text": "Q", "extra": []},
        {"state": "open", "age": 3, "text": "Q", "extra": {"a": 1}},
    ],
)
def test_close_marks_question_closed(question):
    question = dict(question)
    result = mod.close_under_rubric(question, 3, {3})

    assert result is question
    assert question["state"] == "closed"


def test_answered_index_matches_question():
    question = {"state": "open", "age": 7, "text": "Q"}
    result = mod.close_under_rubric(question, 9, {9})

    assert result["state"] == "closed"


# is_answered_rubric: 6 of 6 modified versions detected
@pytest.mark.parametrize(
    "line",
    [
        "**Répondues** some text",
        "some text",
        "",
        "### Ce qui est demandé",
        "**Pour info**",
        "**Répondues** (détail) suite de texte",
        "Répondue",
    ],
)
def test_is_answered_rubric_false(line):
    assert mod.is_answered_rubric(line) is False


def test_is_answered_rubric_accepts_a_heading_with_a_colon():
    assert mod.is_answered_rubric("### Répondus :") is True


# probe_line: 6 of 6 modified versions detected
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("pr:owner#7", True),
        ("pr:owner/repo#7 merged", True),
        ("issue: owner #7", True),
        ("file: owner", True),
        ("msg: owner", True),
        ("label: owner", True),
        ("  * - > pr: owner", True),
        ("> pr: owner", True),
        ("- pr: owner", True),
        ("* pr: owner", True),
        ("pr:owner", True),
    ],
)
def test_probe_line_returns_true_for_probe_lines(line, expected):
    assert mod.probe_line(line) is expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("> - > - > pr:owner", True),
        ("- * - * - * pr:owner", True),
        ("> - > - > pr:owner", True),
    ],
)
def test_probe_line_handles_mixed_markers(line, expected):
    assert mod.probe_line(line) is expected


# prose_closure: 40 of 40 modified versions detected
def _ask(*tail):
    return "[ASK-USER] lane — sujet, 01/12" + "".join(tail)


def _body_close(*tail):
    """A declaration line carrying the closure label, then the body lines."""
    return ["[ASK-USER] lane — sujet, 01/12 **CLOSE :**"] + list(tail)


def test_prose_closure_stated_on_the_declaration_line_is_accepted():
    lines = [_ask(" — plus aucune question ouverte.")]
    assert mod.prose_closure(lines, (), (), None) is True


def test_prose_closure_stated_in_the_body_under_a_closure_label_is_accepted():
    lines = _body_close("Le coordinateur n'a aucune autre question ouverte.")
    assert mod.prose_closure(lines, (), (), None) is True


def test_prose_closure_without_any_closure_phrase_is_rejected():
    lines = [_ask(" — une question est ouverte."), "Rien de plus pour l'instant."]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_without_a_declaration_line_is_rejected():
    lines = ["**CLOSE :** [ASK-USER] lane — sujet, 01/12",
             "Le coordinateur n'a aucune question ouverte."]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_body_prose_needs_the_closure_label_on_the_declaration():
    lines = ["[ASK-USER] lane — sujet, 01/12",
             "Le voisin n'a aucune autre question ouverte."]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_rejected_by_listed_questions():
    lines = [_ask(" — plus aucune question ouverte.")]
    assert mod.prose_closure(lines, ["open question"], (), None) is False


@pytest.mark.parametrize(
    ("listed", "announced"),
    [(("q",), None), ((), ("q",)), ((), "yes")],
)
def test_prose_closure_body_closure_rejected_by_listed_or_announced(listed, announced):
    lines = _body_close("Le coordinateur n'a aucune autre question ouverte.")
    assert mod.prose_closure(lines, listed, (), announced) is False


def test_prose_closure_body_closure_rejected_by_a_body_demand_field():
    lines = _body_close("Le coordinateur n'a aucune autre question ouverte.",
                        "Et ce qui est demandé : (a) …")
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_body_closure_rejected_by_a_question_mark_in_the_body():
    lines = _body_close("Le coordinateur n'a aucune question ouverte. Faut-il renommer ?")
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_body_closure_rejected_by_a_positive_open_question_in_body():
    lines = _body_close("Le coordinateur n'a aucune question ouverte.",
                        "Les questions restent ouvertes.")
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_declaration_line_closure_is_refused_by_a_body_question_mark():
    # Inverse le 28/12 (#5898) : la garde du `?` vaut pour les DEUX closures.
    # Elle etait bornee a la closure lue dans le corps ; la closure ecrite sur
    # la ligne de declaration laissait passer un `?` pose plus bas.
    lines = [_ask(" : plus aucune question ouverte."),
             "Le coordinateur n'a aucune question ouverte. Faut-il renommer ?"]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_rejected_by_positive_open_question_in_body():
    lines = [_ask(" — plus aucune question ouverte."),
             "Les questions restent ouvertes."]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_declaration_tail_question_mark_rejected_when_stated_on_line():
    lines = [_ask(" : plus aucune question ouverte ; dois-je reposter ?")]
    assert mod.prose_closure(lines, (), (), None) is False


def test_prose_closure_body_demand_rejected_when_stated_on_declaration_line():
    lines = [_ask(" : plus aucune question ouverte. Et ce qui est demandé : (a) …")]
    assert mod.prose_closure(lines, (), (), None) is False


# renamed_from_for_lane: 13 of 13 modified versions detected
def test_other_machine_or_other_to_is_ignored():
    aliases = [
        {"machine": "myia-fr-2026", "from": "Other", "to": "embeddings"},
        {"machine": "myia-po-2026", "from": "Other", "to": "Other"},
    ]
    assert mod.renamed_from_for_lane("myia-po-2026|Embeddings", aliases) == []


def test_aliases_must_be_non_empty():
    assert mod.renamed_from_for_lane(
        "myia-po-2026|Embeddings", []
    ) == []
    assert mod.renamed_from_for_lane(
        "myia-po-2026|Embeddings", None
    ) == []


def test_empty_workspace_after_separator_returns_empty():
    aliases = [
        {"machine": "myia-po-2026", "from": "Old", "to": ""},
    ]
    assert mod.renamed_from_for_lane(
        "myia-po-2026|", aliases
    ) == []


def test_renamed_from_for_lane_lists_old_names_sorted_ignoring_case():
    aliases = [
        {"machine": "myia-po-2026", "from": "Zeta", "to": "Embeddings"},
        {"machine": "myia-po-2026", "from": "Alpha", "to": "embeddings"},
        {"machine": "myia-po-2026", "from": "Beta", "to": "Other"},
    ]
    assert mod.renamed_from_for_lane("myia-po-2026|EMBEDDINGS", aliases) == ["Alpha", "Zeta"]


# split_lane: 7 of 9 modified versions detected
def test_split_lane_colon_separator_before_pipe():
    assert mod.split_lane("myia-po-2026:Workspace") == (
        "myia-po-2026", ":", "Workspace"
    )


def test_split_lane_no_separator():
    assert mod.split_lane("embeddings") == ("embeddings", "", "")


def test_split_lane_double_separator_keeps_extra_part_as_workspace():
    assert mod.split_lane("myia-po-2026|Embeddings|extra") == (
        "myia-po-2026", "|", "Embeddings|extra"
    )


# text_end: 7 of 8 modified versions detected
@pytest.fixture
def lines_bis():
    return [
        "Q1 ?",
        "détail 1",
        "- Ce qui est demandé :",
        "Q2 ?",
        "Q3 ?",
        "### Répondues",
        "Q4 ?",
    ]


def test_text_end_returns_title_before_next_question(lines_bis):
    assert mod.text_end(lines_bis, 0, [10]) == 5


def test_text_end_ignores_questions_at_or_before_start(lines_bis):
    assert mod.text_end(lines_bis, 0, [0, 3]) == 3
    assert mod.text_end(lines_bis, 3, [3, 5]) == 5


def test_text_end_empty_lines(lines_bis):
    assert mod.text_end([], 0, []) == 0
