"""Unit tests of `scripts/diagnostic/probe-semantic-known-answer.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 64af3520fd and fails on at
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
from types import SimpleNamespace

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/probe-semantic-known-answer.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_probe_semantic_known_answer", SOURCE)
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


# _phrase_needles: 7 of 7 modified versions detected
@pytest.mark.parametrize(
    "phrase",
    [
        "hello",
        "",
        "plain words",
        "a.b",
        "a\\b",
        "tab\there",
        "quote",
        "double\"quote",
        "backslash",
        "éé",
        "日本語",
        "café",
        "tab\tand\\quote\"and\"é",
        "a\nb\"c\\d\\\u0041",
    ],
)
def test_phrase_needles_returns_exact_expected_needles(phrase):
    needles = mod._phrase_needles(phrase)

    assert isinstance(needles, tuple)
    assert len(needles) == len(set(needles))

    expected = {phrase}
    for ensure_ascii in (False, True):
        expected.add(json.dumps(phrase, ensure_ascii=ensure_ascii)[1:-1])

    assert set(needles) == expected


def test_phrase_needles_empty_phrase_returns_single_empty_needle():
    assert mod._phrase_needles("") == ("",)


# _short_index_error: 8 of 8 modified versions detected
def test_error_group1_can_contain_newlines_in_middle():
    assert mod._short_index_error("**Erreur:**\n a\n b") == "a"


def test_newline_in_non_error_input_is_collapsed():
    assert mod._short_index_error("plain\nmessage") == "plain message"


# corpus_files: 22 of 26 modified versions detected
def _write(path: Path, name: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    p = path / name
    p.touch()
    return p


def test_corpus_files_accepts_direct_and_nested_layout(tmp_path):
    root = tmp_path / "projets"
    direct = _write(root, "a.jsonl")
    nested = _write(root / "h", "b.jsonl")
    sessions = mod.corpus_files(root)

    assert sessions == sorted([direct, nested])


def test_corpus_files_non_session_count_counts_all_excluded_not_one(tmp_path):
    root = tmp_path / "projets"
    _write(root / "memory", "journal.jsonl")
    _write(root / "memory" / "sub", "journal.jsonl")
    _write(root / "deep" / "x", "a.jsonl")
    _write(root / "deep" / "y", "b.jsonl")
    _write(root / "subagents", "agent.jsonl")

    with pytest.raises(RuntimeError) as exc:
        mod.corpus_files(root)

    message = str(exc.value)
    assert "1 fichier(s) de sous-agent ecarte(s)" in message
    assert "4 fichier(s) hors layout de session ecarte(s)" in message


# index_source: 7 of 7 modified versions detected
@pytest.mark.parametrize(
    ("conv", "expected"),
    [
        ({}, "claude-code"),
        ({"source": None}, "claude-code"),
        ({"source": ""}, "claude-code"),
        ({"source": "roo"}, "roo"),
        ({"source": "  roo  "}, "claude-code"),
        ({"source": 1}, "claude-code"),
        ({"source": "claude-code"}, "claude-code"),
        ({"source": "Roo"}, "claude-code"),
        ({"source": "roo", "other": "value"}, "roo"),
        ({"source": 0, "other": "value"}, "claude-code"),
        ({"source": "roo", "other": 0}, "roo"),
    ],
)
def test_index_source_returns_expected(conv, expected):
    assert mod.index_source(conv) == expected


def test_index_source_requires_exact_lowercase_roo():
    assert mod.index_source({"source": "roo"}) == "roo"
    assert mod.index_source({"source": "ROO"}) == "claude-code"
    assert mod.index_source({"source": "Roo"}) == "claude-code"
    assert mod.index_source({"source": "xxroo"}) == "claude-code"
    assert mod.index_source({"source": "rooxx"}) == "claude-code"


# parse_embedded_json: 6 of 9 modified versions detected
def test_parse_embedded_json_parses_valid_json_from_text():
    text = 'content\n{"ok": true, "n": 3}\n'
    assert mod.parse_embedded_json(text) == {"ok": True, "n": 3}


def test_parse_embedded_json_accepts_text_without_braces_inside():
    text = '{"a": 1, "b": [1, 2, 3], "c": null}'
    assert mod.parse_embedded_json(text) == {"a": 1, "b": [1, 2, 3], "c": None}


# parse_index_result: 29 of 30 modified versions detected
@pytest.fixture
def markdown_success():
    return (
        "# Indexation sémantique terminée\n"
        "Le texte a été indexé.\n\n"
        "**Chunks indexés:** 12\n"
        "**Raison:** le contexte était clair\n"
    )


def test_parse_index_result_markdown_requires_both_markers(markdown_success):
    without_header = markdown_success.replace(
        "# Indexation sémantique terminée", "Autre titre"
    )
    assert mod.parse_index_result(without_header) is None

    without_chunks = markdown_success.replace("**Chunks indexés:** 12", "Aucun chunk")
    assert mod.parse_index_result(without_chunks) is None

    error_markdown = "# Erreur d'indexation\n**Chunks indexés:** 0"
    assert mod.parse_index_result(error_markdown) is None


def test_parse_index_result_markdown_success_without_reason_and_empty_input(
    markdown_success,
):
    assert mod.parse_index_result(markdown_success) == {
        "success": True,
        "form": "markdown",
        "chunks_indexed": 12,
        "reason": "le contexte était clair",
    }

    text_without_reason = markdown_success.split("**Raison:**")[0].rstrip() + "\n"
    assert mod.parse_index_result(text_without_reason) == {
        "success": True,
        "form": "markdown",
        "chunks_indexed": 12,
    }

    assert mod.parse_index_result("") is None


def test_parse_index_result_accepts_extra_json_fields_and_whitespace(
    markdown_success,
):
    payload = {"success": True, "extra": "valeur", "chunksIndexed": 9}
    text = "md\n" + json.dumps(payload, ensure_ascii=False) + "\n"
    assert mod.parse_index_result(text) == {
        "success": True,
        "extra": "valeur",
        "form": "json",
        "chunksIndexed": 9,
        "chunks_indexed": 9,
    }


def test_parse_index_result_embedded_json_without_chunks_indexed_is_accepted(markdown_success):
    payload = {"success": True, "other": "valeur"}
    text = "md\n" + json.dumps(payload) + "\n"
    assert mod.parse_index_result(text) == {
        "success": True,
        "other": "valeur",
        "form": "json",
    }


# phase_verify: 36 of 40 modified versions detected
@pytest.fixture
def child():
    return SimpleNamespace(call_tool=lambda *args, **kwargs: None)


def test_phase_verify_semantic_pass_within_top_5(child):
    raw = json.dumps({
        "current_machine": {"results_count": 12, "unique_tasks": 40},
        "cross_machine_analysis": {"machines_found": 3},
        "actual_search_mode": "semantic",
        "results": [
            {"taskId": "task-other", "best_score": 0.1},
            {"taskId": "task-hit", "best_score": 0.9},
        ],
    })
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    assert mod.phase_verify(child, "task-hit", "phrase", out) is True
    assert out["rank"] == 2
    assert out["search"]["results_count"] == 12
    assert out["search"]["unique_tasks"] == 40
    assert out["search"]["machines_found"] == 3
    assert out["search"]["mode"] == "semantic"
    assert out["search"]["degraded"] is False
    assert out["search"]["top"] == [
        {"rank": 1, "taskId": "task-other", "score": 0.1},
        {"rank": 2, "taskId": "task-hit", "score": 0.9},
    ]


def test_phase_verify_degraded_by_actual_search_mode(child):
    raw = json.dumps({
        "current_machine": {"results_count": 12, "unique_tasks": 40},
        "cross_machine_analysis": {"machines_found": 3},
        "actual_search_mode": "text",
        "semantic_degraded": False,
        "fallback_used": False,
        "results": [
            {"taskId": "task-hit", "best_score": 0.99}
        ],
    })
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    with pytest.raises(mod.DegradedSearch, match="NON semantique"):
        mod.phase_verify(child, "task-hit", "phrase", out)
    assert out["search"]["mode"] == "text"
    assert out["search"]["degraded"] is True


def test_phase_verify_degraded_by_semantic_degraded_flag(child):
    raw = json.dumps({
        "current_machine": {"results_count": 12, "unique_tasks": 40},
        "cross_machine_analysis": {"machines_found": 3},
        "actual_search_mode": "semantic",
        "semantic_degraded": True,
        "fallback_used": False,
        "results": [
            {"taskId": "task-hit", "best_score": 0.99}
        ],
    })
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    with pytest.raises(mod.DegradedSearch, match="NON semantique"):
        mod.phase_verify(child, "task-hit", "phrase", out)
    assert out["search"]["mode"] == "semantic"
    assert out["search"]["degraded"] is True


def test_phase_verify_degraded_by_fallback_used_flag(child):
    raw = json.dumps({
        "current_machine": {"results_count": 12, "unique_tasks": 40},
        "cross_machine_analysis": {"machines_found": 3},
        "actual_search_mode": "semantic",
        "semantic_degraded": False,
        "fallback_used": True,
        "results": [
            {"taskId": "task-hit", "best_score": 0.99}
        ],
    })
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    with pytest.raises(mod.DegradedSearch, match="fallback_used=True"):
        mod.phase_verify(child, "task-hit", "phrase", out)
    assert out["search"]["mode"] == "semantic"
    assert out["search"]["degraded"] is True


def test_phase_verify_top_5_boundary_inclusive(child):
    raw = json.dumps({
        "current_machine": {"results_count": 5, "unique_tasks": 5},
        "cross_machine_analysis": {"machines_found": 1},
        "actual_search_mode": "semantic",
        "results": [
            {"taskId": f"task-{i}", "best_score": 1 - i * 0.1}
            for i in range(1, 6)
        ],
    })
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    assert mod.phase_verify(child, "task-5", "phrase", out) is True
    assert out["rank"] == 5
    assert out["search"]["top"] == [
        {"rank": 1, "taskId": "task-1", "score": 0.9},
        {"rank": 2, "taskId": "task-2", "score": 0.8},
        {"rank": 3, "taskId": "task-3", "score": 0.7},
        {"rank": 4, "taskId": "task-4", "score": 0.6},
        {"rank": 5, "taskId": "task-5", "score": 0.5},
    ]


def test_phase_verify_unparsable_keeps_raw_head_truncated_to_400(child):
    raw = "x" * 400 + "!"
    child.call_tool = lambda *args, **kwargs: raw
    out = {}
    with pytest.raises(RuntimeError, match="non parsable"):
        mod.phase_verify(child, "task-hit", "phrase", out)
    assert out["search_raw_head"] == raw[:400]


def test_phase_verify_empty_results(child):
    payload = {
        "current_machine": {"results_count": 0, "unique_tasks": 0},
        "cross_machine_analysis": {"machines_found": 0},
        "actual_search_mode": "semantic",
        "results": [],
    }
    child.call_tool = lambda *args, **kwargs: json.dumps(payload)
    out = {}
    assert mod.phase_verify(child, "task-hit", "phrase", out) is False
    assert out["search"]["results_count"] == 0
    assert out["search"]["machines_found"] == 0
    assert out["search"]["top"] == []
    assert out["rank"] is None
