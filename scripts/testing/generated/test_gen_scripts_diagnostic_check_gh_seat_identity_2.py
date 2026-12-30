"""Unit tests of `scripts/diagnostic/check-gh-seat-identity.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-gh-seat-identity.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_gh_seat_identity", SOURCE)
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


# identity_is_own: 11 of 11 modified versions detected
def test_identity_is_own_accepts_app_login_and_bot_forms_case_insensitively() -> None:
    seat_row = {"seat": "alice", "appLogin": "BobApp"}
    assert mod.identity_is_own(seat_row, "alice") is True
    assert mod.identity_is_own(seat_row, "bobapp") is True
    assert mod.identity_is_own(seat_row, "BobApp[bot]") is True
    assert mod.identity_is_own(seat_row, "BOBAPP[BOT]") is True


def test_identity_is_own_rejects_empty_and_none_identity_login() -> None:
    seat_row = {"seat": "alice", "appLogin": "bob"}
    assert mod.identity_is_own(seat_row, "") is False
    assert mod.identity_is_own(seat_row, None) is False


# remote_app_cell: 15 of 15 modified versions detected
def test_remote_app_cell_no_activity_measured_returns_non_mesure():
    assert mod.remote_app_cell(
        activity={},
        activity_readable=True,
        app_slug="acme",
        repos=["repo"],
        activity_measured=False,
    ) == "non-mesure"


def test_remote_app_cell_unreadable_activity_returns_illisible():
    assert mod.remote_app_cell(
        activity={},
        activity_readable=False,
        app_slug="acme",
        repos=["repo"],
        activity_measured=True,
    ) == "illisible"


def test_remote_app_cell_no_app_returns_sans_app():
    assert mod.remote_app_cell(
        activity={},
        activity_readable=True,
        app_slug=None,
        repos=["repo"],
        activity_measured=True,
    ) == "sans-app"


def test_remote_app_cell_activity_not_a_mapping_does_not_crash():
    assert mod.remote_app_cell(None, True, "App", ["Repo"]) == "actif:0/1"


def test_remote_app_cell_counts_the_repos_where_the_robot_was_active():
    # both lookups are made in lowercase: the login GitHub writes, and the repo of the table
    activity = {"repo": {"acme[bot]": 3}, "other": {"someone-else": 5}}
    assert mod.remote_app_cell(activity, True, "Acme", ["repo", "other"]) == "actif:1/2"


def test_remote_app_cell_accepts_the_plain_slug_and_ignores_a_zero_count():
    activity = {"r1": {"acme": 2}, "r2": {"acme": 0}, "r3": {"someone-else": 9}}
    assert mod.remote_app_cell(activity, True, "acme", ["r1", "r2", "r3"]) == "actif:1/3"


def test_remote_app_cell_without_repos_gives_zero_of_zero():
    assert mod.remote_app_cell({}, True, "acme", []) == "actif:0/0"


def test_remote_app_cell_not_measured_comes_first_then_unreadable_then_no_app():
    assert mod.remote_app_cell(None, False, None, [], activity_measured=False) == "non-mesure"
    assert mod.remote_app_cell(None, False, None, []) == "illisible"
