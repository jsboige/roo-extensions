"""Unit tests of `scripts/diagnostic/census-semantic-search-calls.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.

Extended on 2026-12-28 for #5747: the blocks of locate, summarize_codebase,
target_view and to_datetime were completed against the code of commit 4dba07b6,
and every figure of this file was measured again on that commit.

Extended on 2026-12-29 for #5914: two target_view cases name the same tools under the
name of the split server (mcp__vibe-conversations__), the shape the seats will use
after the split of #2190.
"""

import datetime
import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/census-semantic-search-calls.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_census_semantic_search_calls", SOURCE)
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


# locate: 11 of 12 modified versions detected
@pytest.fixture
def root(tmp_path):
    return tmp_path / "root"


def test_locate_path_below_root_with_one_part(root):
    path = root / "def.jsonl"
    assert mod.locate(path, root) == ("session", "def")


def test_locate_subagent_transcript_with_five_parts(root):
    path = root / "a" / "b" / "c" / "d" / "subagents" / "xyz.jsonl"
    assert mod.locate(path, root) == ("subagent", "d")


def test_locate_subagent_transcript_with_exactly_three_parts(root):
    path = root / "agent-1" / "subagents" / "xyz.jsonl"
    assert mod.locate(path, root) == ("subagent", "agent-1")


def test_locate_path_outside_the_root_is_read_from_the_path_itself(tmp_path):
    root = tmp_path / "root"
    path = tmp_path / "a" / "b" / "subagents" / "xyz.jsonl"
    assert mod.locate(path, root) == ("subagent", "b")


# not_served: 12 of 12 modified versions detected
def test_not_served_tool_value_must_be_exact_string():
    assert mod.not_served({"tool": "codebase_search ", "returned": {"status": "failure"}}) is False
    assert mod.not_served({"tool": "codebase_search", "returned": {"status": "success"}}) is False


def test_not_served_for_any_status_but_lowercase_success():
    assert mod.not_served({"tool": "codebase_search", "returned": {"status": ""}}) is True
    assert mod.not_served({"tool": "codebase_search", "returned": {"status": "Success"}}) is True
    assert mod.not_served({"tool": "codebase_search", "returned": {"status": "success"}}) is False
    assert mod.not_served({"tool": "codebase_search", "returned": {"status": "SUCCESS"}}) is True


# outside_prefix: 16 of 16 modified versions detected
def test_outside_prefix_no_prefix_returns_none():
    assert mod.outside_prefix({"input": {}}) is None
    assert mod.outside_prefix({}) is None
    assert mod.outside_prefix({"input": "not-a-dict"}) is None
    assert mod.outside_prefix({"input": {"directory_prefix": ""}}) is None
    assert mod.outside_prefix({"input": {"directory_prefix": "   "}}) is None
    assert mod.outside_prefix({"input": {"directory_prefix": 12}}) is None


def test_outside_prefix_counts_only_string_paths_outside_prefix():
    record = {
        "input": {"directory_prefix": "/home/user/docs"},
        "returned": {
            "items": [
                {"path": "/home/user/docs/report.pdf"},
                {"path": "/home/user/docs"},
                {"path": "/home/user/other.pdf"},
                {"path": "/home/user/docs"},
                {"path": None},
            ]
        },
    }
    assert mod.outside_prefix(record) == 1


# served_zero: 5 of 5 modified versions detected
def test_served_zero_counts_success_json_with_zero_hits():
    record = {
        "result": {"is_error": False, "parse": "json", "count": 0},
        "tool": mod.TOOL_CODEBASE,
        "n": 0,
        "returned": {"status": "success", "hits": []},
    }
    assert mod.served_zero(record) is True


def test_served_zero_requires_zero_count():
    record = {
        "result": {"is_error": False, "parse": "json", "count": 0},
        "tool": mod.TOOL_CODEBASE,
        "n": 1,
        "returned": {"status": "success", "hits": []},
    }
    assert mod.served_zero(record) is False


# summarize_codebase: 40 of 40 modified versions detected
def test_summarize_codebase_keeps_metadata_and_capped_message(tmp_path):
    obj = {
        "status": "ok",
        "message": "x" * 400,
        "collection_resolved_by": "agent",
        "workspace": "/work",
        "workspace_source": "env",
        "collection": "c",
        "coverage_pending": True,
        "results_count": 7,
        "results": [],
    }

    result = mod.summarize_codebase(obj)

    assert result["status"] == "ok"
    assert result["message"] == ("x" * 300) + "…"
    assert result["resolved_by"] == "agent"
    assert result["returned_mode"] == "semantic"
    assert result["workspace"] == "/work"
    assert result["workspace_source"] == "env"
    assert result["collection"] == "c"
    assert result["coverage_pending"] is True
    assert result["n"] == 7
    assert result["items"] == []


def test_summarize_codebase_uses_fallback_values_and_design_counts():
    obj = {
        "not_indexed_by_design": {
            "kinds": {
                "a": 2,
                "b": True,
                "bad key": 1,
                "c": "3",
                "d": 4,
                "e": 5,
            }
        },
        "variant_selection": {"flipped_from_largest": "main"},
        "collection_writer": {"writer": "w", "status": "done"},
        "supplement": {"hits": 3},
        "results_count": "no",
        "results": [{"file_path": "p", "score": 0.5, "relevance": 1}],
    }

    result = mod.summarize_codebase(obj)

    assert result["flipped_from_largest"] == "main"
    assert result["writer"] == "w"
    assert result["writer_status"] == "done"
    assert result["supplement_hits"] == 3
    assert result["not_indexed_by_design"] == {"a": 2, "d": 4, "e": 5, "other": 1}
    assert result["n"] == 1
    assert result["items"] == [
        {"path": "p", "score": 0.5, "relevance": 1, "index": "main", "lines": None}
    ]


def test_summarize_codebase_handles_variants_and_non_dict_results():
    variants = [
        {"name": "one"},
        "bad",
        {"name": None},
        {"name": "two"},
    ]

    results = [
        {"file_path": "a", "score": 1, "relevance": 0.1, "index": "main", "lines": [1]},
        "not a dict",
        None,
        {"file_path": "b", "score": 2, "relevance": 0.2, "lines": [2]},
    ]

    obj = {
        "collection_variants": variants,
        "results": results,
        "results_count": 4,
    }

    result = mod.summarize_codebase(obj)

    assert result["collection_variants"] == ["one", None, "two"]
    assert result["n"] == 4
    assert result["items"] == [
        {
            "path": "a",
            "score": 1,
            "relevance": 0.1,
            "index": "main",
            "lines": [1],
        },
        {
            "path": "b",
            "score": 2,
            "relevance": 0.2,
            "index": "main",
            "lines": [2],
        },
    ]


def test_summarize_codebase_keeps_the_index_a_result_declares():
    obj = {"results": [{"file_path": "p", "index": "supplement"}]}

    result = mod.summarize_codebase(obj)

    assert result["items"] == [
        {"path": "p", "score": None, "relevance": None, "index": "supplement", "lines": None}
    ]
    assert result["n"] == 1


# target_view: 40 of 40 modified versions detected
def test_target_view_non_dict_input_returns_empty_view_and_match():
    view, match = mod.target_view("mcp__roo-state-manager__codebase_search", None)

    assert view == {"tool": "codebase_search", "target": ""}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": None}


def test_target_view_grep_without_extension_sets_no_file():
    view, match = mod.target_view("mcp__roo-state-manager__Grep", {"pattern": "def f", "path": "scripts"})

    assert view == {"tool": "Grep", "target": "pattern=def f"}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": None}


def test_target_view_conversation_browser_uses_first_task_id_and_action():
    view, match = mod.target_view(
        "mcp__roo-state-manager__conversation_browser",
        {"task_id": "task-1", "conversation_id": "task-2", "action": "open"},
    )

    assert view == {
        "tool": "conversation_browser",
        "target": "action=open task=task-1",
    }
    assert match == {"file": None, "glob_tail": None, "task": "task-1", "command": None}


def test_target_view_generic_tool_uses_action_and_first_non_action_string():
    view, match = mod.target_view(
        "mcp__roo-state-manager__SomeTool",
        {"action": "do", "skip": 123, "note": "hello", "empty": ""},
    )

    assert view == {"tool": "SomeTool", "target": "action=do hello"}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": None}


def test_target_view_glob_reads_a_pattern_given_as_an_object():
    view, match = mod.target_view(
        "mcp__roo-state-manager__Glob",
        {"pattern": {"value": "src/"}, "notebook_path": "ignored"},
    )

    assert view == {"tool": "Glob", "target": "pattern=src/"}
    assert match == {"file": None, "glob_tail": "src/", "task": None, "command": None}


def test_target_view_bash_uses_the_command():
    view, match = mod.target_view("mcp__roo-state-manager__Bash", {"command": "x" * 15})

    assert view == {"tool": "Bash", "target": "command=" + "x" * 15}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": "x" * 15}


def test_target_view_powershell_keeps_an_empty_command():
    view, match = mod.target_view(
        "mcp__roo-state-manager__PowerShell",
        {"command": "", "file_path": "ignored"},
    )

    assert view == {"tool": "PowerShell", "target": "command="}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": ""}


def test_target_view_file_tools_name_the_file_and_match_on_it():
    view, match = mod.target_view(
        "mcp__roo-state-manager__Read", {"file_path": "src/a.py", "command": "ignored"}
    )

    assert view == {"tool": "Read", "target": "file=src/a.py"}
    assert match == {"file": "src/a.py", "glob_tail": None, "task": None, "command": None}


def test_target_view_file_tools_read_the_notebook_path_when_there_is_no_file():
    view, match = mod.target_view(
        "mcp__roo-state-manager__NotebookEdit", {"notebook_path": "nb/c.ipynb", "file_path": ""}
    )

    assert view == {"tool": "NotebookEdit", "target": "file=nb/c.ipynb"}
    assert match["file"] == "nb/c.ipynb"


# #5914: the same tools under the name of the split server (#2190, step 4) — the short name
# is read the same way, so the census counts them the same way.
def test_target_view_reads_the_tool_under_the_split_server_name():
    view, match = mod.target_view(
        "mcp__vibe-conversations__codebase_search", {"query": "q", "limit": 3}
    )

    assert view == {"tool": "codebase_search", "target": "q"}
    assert match == {"file": None, "glob_tail": None, "task": None, "command": None}


def test_target_view_reads_the_conversation_browser_under_the_split_server_name():
    view, match = mod.target_view(
        "mcp__vibe-conversations__conversation_browser",
        {"action": "view", "task_id": "def456#3"},
    )

    assert view == {"tool": "conversation_browser", "target": "action=view task=def456#3"}
    assert match == {"file": None, "glob_tail": None, "task": "def456#3", "command": None}


# text_of: 9 of 9 modified versions detected
def test_text_of_empty_string():
    assert mod.text_of("") == ""


def test_text_of_blocks_skips_non_string_texts_and_non_dicts():
    content = [
        {"text": "one"},
        {"text": 42},
        {"text": None},
        {"text": "two"},
        {"content": "ignored"},
        "ignored",
        None,
        7,
        {"text": "three"},
    ]
    assert mod.text_of(content) == "one\ntwo\nthree"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, ""),
        (42, ""),
        ({"text": "ignored"}, ""),
        (("not", "a list"), ""),
    ],
)
def test_text_of_non_string_non_list_returns_empty(content, expected):
    assert mod.text_of(content) == expected


# to_datetime: 9 of 9 modified versions detected
@pytest.fixture
def utc():
    return datetime.timezone.utc


def test_to_datetime_handles_z_suffix_and_whitespace():
    moment = datetime.datetime(2024, 2, 1, 3, 4, 5)
    assert mod.to_datetime("  2024-02-01T03:04:05Z  ") == moment.replace(tzinfo=datetime.timezone.utc)
    assert mod.to_datetime("  2024-02-01T03:04:05z  ") == moment.replace(tzinfo=datetime.timezone.utc)


def test_to_datetime_handles_offset_without_colon(utc):
    moment = datetime.datetime(2024, 2, 1, 3, 4, 5)
    assert mod.to_datetime("2024-02-01T03:04:05+0130") == (moment - datetime.timedelta(hours=1, minutes=30)).replace(tzinfo=utc)


def test_to_datetime_reads_a_day_alone_followed_by_z(utc):
    assert mod.to_datetime("2024-02-01Z") == datetime.datetime(2024, 2, 1, tzinfo=utc)
    assert mod.to_datetime("2024-02-01z") == datetime.datetime(2024, 2, 1, tzinfo=utc)
