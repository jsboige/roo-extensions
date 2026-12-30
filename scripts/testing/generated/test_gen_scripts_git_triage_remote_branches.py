"""Unit tests of `scripts/git/triage-remote-branches.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit ba2f1a3de9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path
from unittest.mock import patch

SOURCE = (Path(__file__).resolve().parent / "../../git/triage-remote-branches.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_triage_remote_branches", SOURCE)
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


# _graphql: 19 of 19 modified versions detected
@pytest.fixture
def gh_json():
    return {"data": {"nodes": [{"id": "abc"}]}}


def test_graphql_raises_on_empty_payload_r1(gh_json, monkeypatch):
    monkeypatch.setattr(mod, "run_gh", lambda args: {})
    with pytest.raises(mod.GhError) as excinfo:
        mod._graphql("query", {})

    assert str(excinfo.value) == "GraphQL: reponse sans donnees"


def test_graphql_non_none_variables_are_appended_in_order(monkeypatch):
    seen = []
    def run_gh(args):
        seen.append(list(args))
        return {"data": {"nodes": [{"id": "abc"}]}}
    monkeypatch.setattr(mod, "run_gh", run_gh)
    assert mod._graphql("query { nodes { id } }", {"filter": "abc", "limit": None, "offset": "2"}) == {"nodes": [{"id": "abc"}]}
    assert seen == [["graphql", "-f", "query=query { nodes { id } }", "-f", "filter=abc", "-f", "offset=2"]]


def test_graphql_error_with_message_raises_with_message(monkeypatch):
    monkeypatch.setattr(mod, "run_gh", lambda args: {"errors": [{"message": "bad query"}]})
    with pytest.raises(mod.GhError) as exc:
        mod._graphql("query", {})
    assert str(exc.value) == "GraphQL: bad query"


def test_graphql_error_without_message_shows_the_error_object(monkeypatch):
    monkeypatch.setattr(mod, "run_gh", lambda args: {"errors": [{"type": "NOT_FOUND"}]})
    with pytest.raises(mod.GhError) as exc:
        mod._graphql("query", {})
    assert str(exc.value) == "GraphQL: {'type': 'NOT_FOUND'}"


def test_graphql_data_that_is_not_an_object_is_refused(monkeypatch):
    monkeypatch.setattr(mod, "run_gh", lambda args: {"data": []})
    with pytest.raises(mod.GhError) as exc:
        mod._graphql("query", {})
    assert str(exc.value) == "GraphQL: reponse sans donnees"


# _pr_from_node: 11 of 11 modified versions detected
def test_pr_from_node_returns_complete_pr_with_repository():
    node = {
        "number": 355,
        "state": "open",
        "merged": None,
        "headRefOid": "abc123",
        "headRefName": "feature/x",
        "repository": {"nameWithOwner": "jsboige/claudish"},
    }

    pr = mod._pr_from_node(node)

    assert pr.number == 355
    assert pr.state == "open"
    assert pr.merged is False
    assert pr.head_ref_oid == "abc123"
    assert pr.head_ref_name == "feature/x"
    assert pr.repository == "jsboige/claudish"


def test_pr_from_node_bool_merged_value_is_passed_through():
    node = {
        "number": 5,
        "state": "open",
        "merged": True,
        "headRefOid": "oid",
        "headRefName": "branch",
        "repository": {"nameWithOwner": "owner/repo"},
    }

    pr = mod._pr_from_node(node)

    assert pr.merged is True


# _split_repo: 10 of 10 modified versions detected
def test_split_repo_ok_deep_path():
    assert mod._split_repo("acme/team/api") == ("acme", "team/api")


def test_split_repo_empty_string_message():
    with pytest.raises(mod.GhError) as exc:
        mod._split_repo("")
    assert exc.value.args == ("repo illisible:  (attendu OWNER/NAME)",)


def test_split_repo_both_empty_parts_message():
    with pytest.raises(mod.GhError) as exc:
        mod._split_repo("//")
    assert exc.value.args == ("repo illisible: // (attendu OWNER/NAME)",)


# _tail: 5 of 5 modified versions detected
@pytest.fixture
def empty_outputs():
    return ["", "   ", "  \n\t  ", "\n\n"]


def test_tail_preserves_internal_newlines_and_leading_space():
    assert mod._tail("one\ntwo\nthree\n", 9) == "three"


def test_tail_returns_code_placeholder_for_blank_lines_only(empty_outputs):
    for text in empty_outputs:
        assert mod._tail(text, 5) == "code 5"


# parse_list_heads: 6 of 6 modified versions detected
def test_parse_list_heads_multiline_input():
    assert mod.parse_list_heads("abc123 main\n") == {"main": "abc123"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", {}),
        ("   \n\n", {}),
        ("abc123 main", {"main": "abc123"}),
        ("  abc123   main  ", {"main": "abc123"}),
        ("abc123 main\n", {"main": "abc123"}),
        (
            "abc123 main\n\n  def456 feature/x  \n",
            {"main": "abc123", "feature/x": "def456"},
        ),
        ("abc123 main extra", {"main extra": "abc123"}),
        ("abc123 ", {}),
        ("abc123 \t", {}),
        ("def456 main", {"main": "def456"}),
        (
            "abc123 main\n\ndef456 main\n",
            {"main": "def456"},
        ),
    ],
)
def test_parse_list_heads(text, expected):
    assert mod.parse_list_heads(text) == expected


# read_ref_tip: 6 of 6 modified versions detected
def test_read_ref_tip_returns_sha_of_json_object():
    with patch.object(mod, "run_gh", return_value={"object": {"sha": "abc"}}):
        assert mod.read_ref_tip("acme/api", "main") == "abc"


def test_read_ref_tip_returns_empty_string_without_an_object(monkeypatch):
    calls = []
    monkeypatch.setattr(mod, "run_gh", lambda args: calls.append(list(args)) or {})
    assert mod.read_ref_tip("acme/api", "main") == ""
    assert calls == [["repos/acme/api/git/ref/heads/main"]]


@pytest.mark.parametrize(
    ("branch", "encoded"),
    [
        ("main", "main"),
        ("release/1.0", "release/1.0"),
        ("feature/a.b", "feature/a.b"),
        ("feature/a b", "feature/a%20b"),
        ("feature/?&=", "feature/%3F%26%3D"),
        ("feature/*", "feature/%2A"),
        ("feature/%", "feature/%25"),
        ("feature/#", "feature/%23"),
    ],
)
def test_read_ref_tip_encodes_the_branch_name_in_the_api_path(monkeypatch, branch, encoded):
    """`#` and `%` are legal in a branch name: unencoded, `#2` truncates the call (ref_path)."""
    calls = []

    def run_gh(args):
        calls.append(list(args))
        return {"object": {"sha": "1234"}}

    monkeypatch.setattr(mod, "run_gh", run_gh)

    assert mod.read_ref_tip("acme/api", branch) == "1234"
    assert calls == [["repos/acme/api/git/ref/heads/" + encoded]]


# read_upstream: 29 of 31 modified versions detected
def _mock_gh(gh_result):
    """gh_result: list of JSON payloads, returned in order."""
    with patch.object(mod, "run_gh", side_effect=gh_result):
        return mod.read_upstream("OWNER/NAME")


def _payload(has_next, end_cursor, nodes=None, errors=None, data=None):
    if errors is not None:
        return {"errors": errors}
    return {
        "data": {
            "repository": {
                "refs": {
                    "nodes": nodes or [],
                    "pageInfo": {"hasNextPage": has_next, "endCursor": end_cursor},
                }
            }
        }
    }


def test_read_upstream_graphql_error_wrapped_with_parent():
    mod._graphql = lambda query, variables: (_ for _ in ()).throw(
        mod.GhError("GraphQL: message")
    )
    with pytest.raises(mod.GhError) as excinfo:
        mod.read_upstream("owner/name")
    assert str(excinfo.value) == "amont owner/name: GraphQL: message"


def test_read_upstream_paginierung_second_page():
    first = _payload(True, "CURSOR1", [
        {"name": "main", "target": {"oid": "A"}}
    ])
    second = _payload(False, "CURSOR2", [
        {"name": "feature", "target": {"oid": "B"}}
    ])
    assert _mock_gh([first, second]) == {"main": "A", "feature": "B"}


def test_read_upstream_invalid_end_cursor_raises_wrapped_error():
    first = _payload(True, "not a cursor")
    with pytest.raises(mod.GhError) as exc:
        _mock_gh([first])
    assert str(exc.value) == "amont OWNER/NAME: curseur de page illisible"


def test_read_upstream_passes_owner_name_and_page_cursor_to_each_page(monkeypatch):
    first = _payload(True, "CURSOR1", [
        {"name": "main", "target": {"oid": "A"}}
    ])
    second = _payload(False, None, [
        {"name": "feature", "target": {"oid": "B"}}
    ])
    pages = [first, second]
    asked = []

    def fake_graphql(query, variables):
        asked.append(dict(variables))
        # _graphql renders the inside of "data": the paging loop sees the refs themselves
        return pages[len(asked) - 1]["data"]

    monkeypatch.setattr(mod, "_graphql", fake_graphql)

    assert mod.read_upstream("OWNER/NAME") == {"main": "A", "feature": "B"}
    assert asked == [
        {"owner": "OWNER", "name": "NAME", "after": None},
        {"owner": "OWNER", "name": "NAME", "after": "CURSOR1"},
    ]


def test_read_upstream_a_node_without_target_gives_an_empty_tip():
    page = {
        "data": {
            "repository": {
                "refs": {
                    "nodes": [{"name": "feature"}, {}, {"name": "c", "target": {"oid": "C"}}],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        }
    }
    # a node without target has an empty tip; a node without name is filed under ""
    assert _mock_gh([page]) == {"feature": "", "": "", "c": "C"}


def test_read_upstream_a_page_without_refs_is_not_an_error():
    assert _mock_gh([{"data": {"repository": None}, "errors": []}]) == {}
