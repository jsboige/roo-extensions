"""Unit tests of `scripts/diagnostic/check-deny-fallback.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-deny-fallback.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_deny_fallback", SOURCE)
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


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return workspace


# notebook_count_bounded: 17 of 17 modified versions detected
@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        (".claude/other", 1),
        (".git/sub", 0),
        ("node_modules/sub", 0),
        (".tmp", 0),
        (".claude/worktrees/sub", 0),
    ],
)
def test_notebook_count_bounded(workspace, folder, expected):
    (workspace / folder).mkdir(parents=True)
    (workspace / folder / "notebook.ipynb").touch()
    assert mod.notebook_count_bounded(workspace) == expected


# project_entries: 12 of 12 modified versions detected
def test_project_entries_splits_managed_and_foreign_entries_of_the_workspace():
    config = {
        "projects": {
            "D:\\dev\\ws": {"someOtherField": True},
            "d:/dev/ws": {"allowedTools": ["a"]},
            "d:/dev/ws/": {"hasTrustDialogAccepted": True},
            "d:/dev/ws/extra": {"enabledMcpjsonServers": ["x"]},
        }
    }

    assert mod.project_entries(config, "d:/dev/ws") == (
        [
            ("d:/dev/ws", {"allowedTools": ["a"]}),
            ("d:/dev/ws/", {"hasTrustDialogAccepted": True}),
        ],
        [
            ("D:\\dev\\ws", {"someOtherField": True}),
        ],
    )


def test_project_entries_skips_other_workspaces_and_keeps_scanning():
    config = {
        "projects": {
            "d:/dev/not": {"allowedTools": ["a"]},
            "d:/dev/ws": {"hasTrustDialogAccepted": True},
            "d:/dev/other": {"allowedTools": ["b"]},
        }
    }
    assert mod.project_entries(config, "d:/dev/ws") == (
        [("d:/dev/ws", {"hasTrustDialogAccepted": True})],
        [],
    )


# resolve_server: 17 of 18 modified versions detected
def test_resolve_server_skips_a_project_entry_that_is_not_a_dict(tmp_path):
    ws = tmp_path / "ws"
    user_config = {
        "projects": {str(ws): "not-a-dict"},
        "mcpServers": {"server": {"command": "from-user"}},
    }
    entry, source = mod.resolve_server(ws, user_config, "server", [])
    assert entry == {"command": "from-user"}
    assert source == "~/.claude.json mcpServers"


def test_resolve_server_prefers_the_project_entry_when_there_is_no_mcp_json(tmp_path):
    ws = tmp_path / "ws"
    user_config = {
        "projects": {str(ws): {"mcpServers": {"server": {"command": "from-project"}}, "allowedTools": []}},
        "mcpServers": {"server": {"command": "from-user"}},
    }
    errors = []
    entry, source = mod.resolve_server(ws, user_config, "server", errors)
    assert entry == {"command": "from-project"}
    assert source == f"~/.claude.json projects[{ws}].mcpServers"
    assert errors == []


def test_resolve_server_reads_the_workspace_mcp_json_first(workspace):
    _write(workspace / ".mcp.json", {"mcpServers": {"server": {"command": "from-workspace"}}})
    user_config = {
        "projects": {str(workspace): {"mcpServers": {"server": {"command": "from-project"}}, "allowedTools": []}},
        "mcpServers": {"server": {"command": "from-user"}},
    }
    entry, source = mod.resolve_server(workspace, user_config, "server", [])
    assert entry == {"command": "from-workspace"}
    assert source == ".mcp.json"


# seat_disabled_servers: 4 of 4 modified versions detected
def test_seat_disabled_servers_reports_a_foreign_entry_as_ignored():
    user_config = {
        "projects": {
            "d:/ws": {"disabledMcpServers": ["srv-f"]},
            "D:\\ws": {"enabledMcpjsonServers": ["srv-e"], "disabledMcpServers": ["srv-m"]},
        }
    }
    effective, ignored = mod.seat_disabled_servers(user_config, "d:/ws")
    assert effective == ["srv-m"]
    assert ignored == {"srv-f": "d:/ws"}


def test_seat_disabled_servers_skips_non_dict_entries_and_missing_projects():
    user_config = {
        "projects": {
            "D:\\ws": "not-a-dict",
            "d:/ws": {"allowedTools": ["x"], "disabledMcpServers": ["srv-m"]},
        }
    }
    assert mod.seat_disabled_servers(user_config, "d:/ws") == (["srv-m"], {})
    assert mod.seat_disabled_servers({}, "d:/ws") == ([], {})


# settings_deny_entries: 18 of 18 modified versions detected
@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(mod.Path, "home", lambda: home)
    return home


def test_settings_deny_entries_joins_the_three_scopes_in_order(home):
    workspace = home / "workspace"
    _write(home / ".claude" / "settings.json", {"permissions": {"deny": ["a"]}})
    _write(workspace / ".claude" / "settings.json", {"permissions": {"deny": ["b"]}})
    _write(workspace / ".claude" / "settings.local.json", {"permissions": {"deny": ["c"]}})
    assert mod.settings_deny_entries(workspace) == (["a", "b", "c"], [])


def test_settings_deny_entries_records_error_for_non_json_file(home):
    workspace = home / "workspace"
    unreadable = workspace / ".claude" / "settings.json"
    unreadable.parent.mkdir(parents=True)
    unreadable.write_text("plain text", encoding="utf-8")
    assert mod.settings_deny_entries(workspace) == (
        None,
        [f"illisible: {unreadable} (Expecting value: line 1 column 1 (char 0))"],
    )


# tool_is_denied: 7 of 7 modified versions detected
@pytest.mark.parametrize(
    ("entries", "tool", "expected"),
    [
        ([], "shell", False),
        (["shell"], "shell", True),
        (["shell"], "shellx", False),
        (["shell"], "shel", False),
        (["shellx"], "shell", False),
        (["shell", "shellx"], "shell", True),
        (["shellx", "shell"], "shell", True),
        (["shell", "shellx"], "shel", False),
        (["shellx", "shell"], "shell(", False),
        (["Tool"], "Tool", True),
        (["Tool()"], "Tool", True),
    ],
)
def test_tool_is_denied(entries, tool, expected):
    assert mod.tool_is_denied(entries, tool) is expected
