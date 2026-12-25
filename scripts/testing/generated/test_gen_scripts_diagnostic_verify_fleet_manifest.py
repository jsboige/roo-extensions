"""Unit tests of `scripts/diagnostic/verify-fleet-manifest.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4c2ed14890 and fails on at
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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/verify-fleet-manifest.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_verify_fleet_manifest", SOURCE)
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


# connector_names: 4 of 4 modified versions detected
@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        ({}, set()),
        ({"claudeAiMcpEverConnected": []}, set()),
        ({"claudeAiMcpEverConnected": None}, set()),
        ({"claudeAiMcpEverConnected": {}}, set()),
        ({"claudeAiMcpEverConnected": ["a", "b"]}, {"a", "b"}),
        ({"claudeAiMcpEverConnected": ["a", 1, None, "a"]}, {"a"}),
        ({"claudeAiMcpEverConnected": {"a": 1, "b": 2}}, {"a", "b"}),
        ({"other": [], "claudeAiMcpEverConnected": ["only"]}, {"only"}),
    ],
)
def test_connector_names(cfg, expected):
    assert mod.connector_names(cfg) == expected


# parse_disables: 5 of 5 modified versions detected
@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({}, []),
        ({"disabledMcpServers": None}, []),
        ({"disabledMcpServers": []}, []),
        ({"disabledMcpServers": ["alpha"]}, ["alpha"]),
        ({"disabledMcpServers": ["alpha", "beta"]}, ["alpha", "beta"]),
        ({"disabledMcpServers": {}}, []),
        ({"disabledMcpServers": {"alpha": "reason", "beta": "reason"}}, ["alpha", "beta"]),
    ],
)
def test_parse_disables_accepts_a_list_or_a_dict(entry, expected):
    assert mod.parse_disables(entry) == expected


def test_parse_disables_returns_a_fresh_list_for_a_list_input():
    entry = {"disabledMcpServers": ["alpha"]}
    result = mod.parse_disables(entry)
    result.append("extra")
    assert entry["disabledMcpServers"] == ["alpha"]


# project_server_names: 12 of 12 modified versions detected
def _write_mcp_json(workspace, content):
    (workspace / ".mcp.json").write_text(content, encoding="utf-8")


def test_project_server_names_reads_the_workspace_mcp_json(tmp_path):
    _write_mcp_json(tmp_path, json.dumps({"mcpServers": {"alpha": {"url": "a"}, "beta": {"url": "b"}}}))
    assert mod.project_server_names(str(tmp_path)) == {"alpha", "beta"}


@pytest.mark.parametrize("content", ["{not json", "[]", '{"mcpServers": ["alpha"]}'])
def test_project_server_names_is_empty_on_a_malformed_file(tmp_path, content):
    _write_mcp_json(tmp_path, content)
    assert mod.project_server_names(str(tmp_path)) == set()


@pytest.mark.parametrize("path", [None, 123, ""])
def test_project_server_names_is_empty_without_a_path(path):
    assert mod.project_server_names(path) == set()


# resolve_expectations: 8 of 8 modified versions detected
def test_resolve_expectations_without_manifest_or_machine_entry():
    assert mod.resolve_expectations({}, None) == {"required": [], "allowed": [], "retired": []}


def test_resolve_expectations_machine_entry_replaces_only_its_own_lists():
    manifest = {"fleet_common": {"required": ["a"], "allowed": ["x"], "retired": ["old"]}}

    assert mod.resolve_expectations(manifest, {"required": ["b"]}) == {
        "required": ["b"],
        "allowed": ["x"],
        "retired": ["old"],
    }


# scan_config: 13 of 18 modified versions detected
def test_scan_config_of_an_empty_config(tmp_path):
    assert mod.scan_config({}, "proj") == (set(), set(), set(), [], [], set())


def test_scan_config_scopes_installs_to_the_verified_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the two project paths are relative: nothing is read from the real tree
    cfg = {
        "mcpServers": {"userA": {}},
        "projects": {
            "proj": {"mcpServers": {"projOnly": {}}},
            "other": {"mcpServers": {"otherOnly": {}}},
        },
    }

    installs, scoped, disables, ghosts, uninstalled, user = mod.scan_config(cfg, "proj")

    assert installs == {"userA", "projOnly", "otherOnly"}
    assert scoped == {"userA", "projOnly"}
    assert disables == set()
    assert ghosts == []
    assert uninstalled == []
    assert user == {"userA"}
