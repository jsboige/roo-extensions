"""Unit tests of `scripts/diagnostic/rsm_prefixes.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit b5a6660f36 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/rsm_prefixes.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_rsm_prefixes", SOURCE)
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


# covered_new: 5 of 5 modified versions detected
@pytest.fixture
def grants():
    return {
        "new_tools": {},
        "new_wildcards": set(),
    }


def test_covered_new_empty_input(grants):
    assert mod.covered_new(grants) == {
        "mcp__vibesync__": set(),
        "mcp__vibe-conversations__": set(),
    }


def test_covered_new_drops_a_name_the_server_does_not_serve(grants):
    grants["new_tools"] = {
        "mcp__vibesync__": ["roosync_dashboard", "roosync_dashboard", "roosync_indexing"],
    }

    assert mod.covered_new(grants) == {
        "mcp__vibesync__": {"roosync_dashboard"},
        "mcp__vibe-conversations__": set(),
    }


def test_covered_new_a_wildcard_grants_every_tool_of_the_server(grants):
    grants["new_wildcards"] = {"mcp__vibesync__"}

    assert mod.covered_new(grants) == {
        "mcp__vibesync__": {
            "roosync_dashboard", "roosync_messages", "roosync_config", "roosync_compare_config",
            "roosync_baseline", "roosync_inventory", "roosync_mcp_management",
            "roosync_harmonization", "roosync_claudish_cascade", "claudish_traffic",
        },
        "mcp__vibe-conversations__": set(),
    }


# dead_grants: 7 of 7 modified versions detected
def test_dead_grants_handles_empty_input():
    assert mod.dead_grants([]) == []


def test_dead_grants_keeps_only_the_names_no_server_serves():
    # Adjacent constants: a name no server serves is never spelled whole in a tracked file
    # (scripts/testing/python/test_tool_prefix_dual_names.py reads every one of them).
    dead = "mcp__vibesync__" "mystery_tool"
    items = ["not a name", "mcp__vibesync__roosync_messages", dead]
    assert mod.dead_grants(items) == [dead]


# grant_coverage: 8 of 9 modified versions detected
def test_grant_coverage_empty_list():
    assert mod.grant_coverage([]) == {
        "old_tools": set(),
        "old_wildcard": False,
        "new_tools": {},
        "new_wildcards": set(),
    }


def test_grant_coverage_new_prefixes_and_wildcards():
    items = [
        "mcp__vibesync__roosync_dashboard",
        "mcp__vibesync__roosync_messages",
        "mcp__vibe-conversations__conversation_browser",
        "mcp__vibe-conversations__roosync_indexing",
        "mcp__vibesync__*roosync_messages",
        "mcp__vibe-conversations__*conversation_browser",
    ]
    assert mod.grant_coverage(items) == {
        "old_tools": set(),
        "old_wildcard": False,
        "new_tools": {
            "mcp__vibesync__": {"roosync_messages", "roosync_dashboard"},
            "mcp__vibe-conversations__": {"conversation_browser", "roosync_indexing"},
        },
        "new_wildcards": {
            "mcp__vibesync__",
            "mcp__vibe-conversations__",
        },
    }


# matches_everything: 4 of 4 modified versions detected
@pytest.mark.parametrize(
    "matcher",
    [
        "",
        "   ",
        "  *  ",
        "\t*\n",
        "*",
    ],
)
def test_matches_everything_returns_true_for_absent_empty_or_star(matcher):
    assert mod.matches_everything(matcher) is True


@pytest.mark.parametrize("matcher", ["tool", "*tool", "tool*", " *tool* ", "* tool *"])
def test_matches_everything_returns_false_for_other_matchers(matcher):
    assert mod.matches_everything(matcher) is False


# tool_grants: 11 of 11 modified versions detected
def test_tool_grants_does_not_stop_on_ignored_items():
    items = [
        "mcp__roo-state-manager__roosync_dashboard",
        "not a name",
        "mcp__vibesync__roosync_messages",
    ]
    old, new = mod.tool_grants(items)
    assert old == ["roosync_dashboard"]
    assert new == [("mcp__vibesync__", "roosync_messages")]


def test_tool_grants_does_not_stop_on_unknown_old_server_tool():
    items = [
        "mcp__roo-state-manager__unknown_tool",
        "mcp__roo-state-manager__roosync_messages",
    ]
    old, new = mod.tool_grants(items)
    assert old == ["roosync_messages"]
    assert new == []
