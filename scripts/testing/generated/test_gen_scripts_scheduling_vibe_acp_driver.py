"""Unit tests of `scripts/scheduling/vibe-acp-driver.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 805a2d4cb1 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../scheduling/vibe-acp-driver.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_vibe_acp_driver", SOURCE)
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


# model_config: 15 of 15 modified versions detected
@pytest.fixture
def session_result():
    return {
        "configOptions": [
            {"id": "other", "options": [{"value": "a"}]},
            {
                "id": "model",
                "currentValue": "gpt",
                "options": [
                    {"value": "base"},
                    {"value": ""},
                    {"value": None},
                    {"value": "pro"},
                    {"value": "pro"},
                    {"value": 7},
                    {"label": "ignored"},
                ],
            },
        ]
    }


def test_model_config_group_without_options():
    assert mod.model_config(
        {"configOptions": [{"id": "model"}]}
    ) == ("model", None, [])


def test_model_config_returns_model_option(session_result):
    assert mod.model_config(session_result) == (
        "model",
        "gpt",
        ["base", "pro", "pro", 7],
    )


# resolve_session_cwd: 15 of 15 modified versions detected
@pytest.fixture
def dirs(tmp_path):
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)
    (tmp_path / "grain").mkdir(parents=True, exist_ok=True)
    (tmp_path / "quoted").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_body_recopying_marker_is_ignored(tmp_path):
    workspace = str(tmp_path / "workspace")
    grain = str(tmp_path / "grain")
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "grain").mkdir(parents=True, exist_ok=True)

    prompt = (
        "The contract uses provenance: idle-picker.\n"
        "worktree: " + workspace + "\n"
        "provenance: idle-picker\n"
        "worktree: " + grain + "\n"
    )

    assert mod.resolve_session_cwd(workspace, prompt) == grain


def test_stripped_worktree_token_that_is_not_a_directory_warns_and_falls_back(
    dirs, capsys
):
    workspace = str(dirs / "workspace")
    missing = str(dirs / "missing")
    prompt = f"worktree: {missing}"

    assert mod.resolve_session_cwd(workspace, prompt) == workspace
    captured = capsys.readouterr()
    assert "WARN: payload worktree not a directory: %r" % missing in captured.err
    assert "contract block carries no usable" not in captured.err


def test_worktree_token_keeps_its_first_character_in_the_warning(dirs, capsys):
    workspace = str(dirs / "workspace")
    prompt = "worktree: X:/no/such/dir"

    assert mod.resolve_session_cwd(workspace, prompt) == workspace
    captured = capsys.readouterr()
    assert "WARN: payload worktree not a directory: 'X:/no/such/dir'" in captured.err


def test_empty_contract_block_warns_without_payload_worktree_warning(dirs, capsys):
    workspace = str(dirs / "workspace")
    prompt = "provenance: idle-picker"

    assert mod.resolve_session_cwd(workspace, prompt) == workspace
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        "WARN: idle-picker contract block carries no usable `worktree:` line"
    ]


# timeout_diagnostics: 38 of 40 modified versions detected
def _timeline_line(output: str) -> str:
    return next(line for line in output.splitlines() if line.startswith("timeline:"))


def test_timeout_diagnostics_empty_notifications():
    notifications = []
    t_prompt = 1000.0
    timeout = 30.0

    output = mod.timeout_diagnostics(notifications, t_prompt, timeout)

    assert output == (
        "=== TIMEOUT DIAGNOSTICS (budget 30.0s) ===\n"
        "activity: (none)\n"
        "timeline: NO session/update ever received\n"
        "verdict_hint=NO_ACTIVITY — session never started: check auth, MCP connection, "
        "session/new (latency hypothesis is moot)"
    )


def test_timeout_diagnostics_longest_silence_and_non_update_counts():
    notifications = [
        (1000.0, {"params": {"update": {"sessionUpdate": "non_update"}}}),
        (1001.0, {"params": {"update": {"sessionUpdate": "non_update"}}}),
        (1030.0, {"params": {"update": {"sessionUpdate": "usage_update"}}}),
        (1031.0, {"params": {"update": {"sessionUpdate": "non_update"}}}),
        (1060.0, {"params": {"update": {"sessionUpdate": "non_update"}}}),
    ]

    output = mod.timeout_diagnostics(notifications, 1000.0, 30.0)

    assert "activity: non_update=4 usage_update=1" in output
    assert "first_update=+0.0s last_update=+60.0s silence_final=0.0s " in output
    assert "longest_silence=29.0s (from +1.0s to +30.0s)" in output
    assert "verdict_hint=STREAMING_TO_DEADLINE" in output
    assert "last_usage_update: {\"sessionUpdate\": \"usage_update\"}" in output


def test_timeout_diagnostics_zero_silence_final_is_not_streaming():
    notifications = [
        (
            1000.0,
            {
                "params": {
                    "update": {
                        "sessionUpdate": "usage_update",
                        "detail": "x" * 500,
                    }
                }
            },
        )
    ]

    output = mod.timeout_diagnostics(notifications, 1000.0, 0.0)
    line = _timeline_line(output)

    assert "silence_final=0.0s" in line
    assert "longest_silence=0.0s" in line
    assert "verdict_hint=STALLED_BEFORE_DEADLINE" in output
    assert "STREAMING_TO_DEADLINE" not in output


def test_timeout_diagnostics_usage_update_without_update_params():
    notifications = [
        (1000.0, {"sessionUpdate": "usage_update", "token": 5}),
    ]

    output = mod.timeout_diagnostics(notifications, 1000.0, 30.0)

    assert "activity: non_update=1" in output
    assert "first_update=+0.0s last_update=+0.0s silence_final=30.0s " in output
    assert "longest_silence=0.0s" in output
    assert (
        "verdict_hint=STALLED_BEFORE_DEADLINE — no update for 30s before the deadline: "
        "API stall pattern"
    ) in output
    assert "last_usage_update: " not in output


def test_timeout_diagnostics_long_last_usage_truncated_to_300_chars():
    notifications = [
        (
            1000.0,
            {
                "params": {
                    "update": {
                        "sessionUpdate": "usage_update",
                        "detail": "x" * 500,
                    }
                }
            },
        )
    ]

    output = mod.timeout_diagnostics(notifications, 1000.0, 30.0)

    assert 'last_usage_update: {"sessionUpdate": "usage_update", "detail": "x' in output
    assert output.count("x") == 255
    assert "verdict_hint=STALLED_BEFORE_DEADLINE" in output
