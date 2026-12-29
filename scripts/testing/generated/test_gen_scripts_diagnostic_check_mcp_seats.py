"""Unit tests of `scripts/diagnostic/check-mcp-seats.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 64af3520fd and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-mcp-seats.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_mcp_seats", SOURCE)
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


# disables_by_server: 14 of 14 modified versions detected
def test_empty_entries_returns_empty_dict():
    assert mod.disables_by_server([]) == {}


def test_non_disabling_keys_are_filled_for_every_server():
    entries = [
        {"key": "key-a", "entry": {"disabledMcpServers": ["srv-x"]}},
        {"key": "key-b", "entry": {"disabledMcpServers": ["srv-y"]}},
        {"key": "key-c", "entry": {}},
    ]
    result = mod.disables_by_server(entries)
    assert result == {
        "srv-x": (["key-a"], ["key-b", "key-c"]),
        "srv-y": (["key-b"], ["key-a", "key-c"]),
    }


# normalize_entry: 11 of 15 modified versions detected
def test_normalize_entry_replaces_non_string_cwd_with_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(mod.shutil, "which", lambda command: None)
    entry = {"cwd": None, "command": "node"}
    workspace = tmp_path / "workspace"
    assert mod.normalize_entry(entry, workspace) == {
        "cwd": str(workspace),
        "command": "node",
    }


def test_normalize_entry_keeps_existing_string_cwd():
    workspace = "/workspace"
    entry = {"cwd": "/existing/path", "command": "npm"}
    assert mod.normalize_entry(entry, workspace)["cwd"] == "/existing/path"


def test_normalize_entry_falls_back_to_cmd_extension(monkeypatch):
    monkeypatch.setattr(
        mod.shutil,
        "which",
        lambda command: "/usr/bin/server.cmd" if command.endswith(".cmd") else None,
    )
    result = mod.normalize_entry(
        {"cwd": "/existing", "command": "server"}, "/workspace"
    )
    assert result["command"] == "/usr/bin/server.cmd"


# project_entries: 8 of 8 modified versions detected
@pytest.fixture
def user_config(tmp_path):
    return {
        "projects": {
            "d:/dev/Autre": {"enabled": True},
            "relative/other": {"enabled": True},
        }
    }


def test_only_the_matching_key_is_returned(user_config):
    workspace = "d:/dev/Autre"
    assert mod.project_entries(user_config, workspace) == [
        {"key": "d:/dev/Autre", "entry": {"enabled": True}}
    ]


def test_empty_workspace_matches_empty_key():
    config = {"projects": {"": {"enabled": True}, "d:/dev/A": {"enabled": False}}}
    assert mod.project_entries(config, "") == [
        {"key": "", "entry": {"enabled": True}}
    ]
