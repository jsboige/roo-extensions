"""Unit tests of `scripts/diagnostic/check-gh-seat-identity.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4c2ed14890 and fails on at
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


@pytest.fixture
def github(monkeypatch):
    """Answer gh_api locally, so that no test calls `gh`. `answers` maps a path to (status, headers, body)."""
    calls, answers = [], {}

    def fake_gh_api(path):
        calls.append(path)
        return answers.get(path, (404, {}, "not found"))

    monkeypatch.setattr(mod, "gh_api", fake_gh_api)
    return calls, answers


# measure_account: 8 of 8 modified versions detected
@pytest.mark.parametrize(
    ("status", "label"),
    [
        (200, "ACCOUNT_EXISTS"),
        (404, "ACCOUNT_ABSENT"),
        (201, "UNREADABLE"),
    ],
)
def test_measure_account_labels_the_status(github, status, label):
    calls, answers = github
    answers["users/octocat"] = (status, {"x-ratelimit-remaining": "1"}, "")

    assert mod.measure_account("octocat") == (getattr(mod, label), {"x-ratelimit-remaining": "1"})
    assert calls == ["users/octocat"]


# measure_seat: 15 of 21 modified versions detected
def test_measure_seat_is_unreadable_when_a_repository_is(github):
    _, answers = github
    answers["users/alice"] = (200, {}, "")

    result = mod.measure_seat("alice", {"a/repo": None, "b/repo": None}, None)

    assert result["droits"] == mod.UNREADABLE
    assert result["rightsCount"] == 0
    assert result["rightsTotal"] == 2
    assert result["accountExists"] is True


def test_measure_seat_of_an_unknown_account_without_repository(github):
    result = mod.measure_seat("bob", {}, None)

    assert result["droits"] == "0/0"
    assert result["rightsCount"] == 0
    assert result["rightsTotal"] == 0
    assert result["accountExists"] is False


@pytest.mark.parametrize(
    ("seat", "holders", "droits"),
    [
        ("alice", {"a/repo": {"bob"}, "b/repo": set()}, "0/2"),
        ("Alice", {"a/repo": {"alice"}, "b/repo": {"bob"}}, "1/2"),
        ("alice", {"a/repo": {"alice"}, "b/repo": {"alice", "bob"}}, "2/2"),
    ],
)
def test_measure_seat_counts_the_repositories_where_the_seat_can_write(github, seat, holders, droits):
    result = mod.measure_seat(seat, holders, None)

    assert result["droits"] == droits
    assert result["rightsCount"] == int(droits.split("/")[0])
    assert result["rightsTotal"] == 2


# render_cells: 12 of 12 modified versions detected
def _cell(resource, remaining, limit, used, reset):
    return {"resource": resource, "remaining": remaining, "limit": limit, "used": used, "resetIso": reset}


@pytest.mark.parametrize(
    ("cells", "expected"),
    [
        ([], ""),
        (
            [_cell("cpu", 5, 10, 5, "2024-01-02T03:04:05Z")],
            "  cpu      remaining 5/10  used 5  reset 2024-01-02T03:04:05Z",
        ),
        ([_cell("mem", 0, 0, 0, None)], "  mem      remaining 0/0  used 0  reset ?"),
        ([_cell("disk", 1, 100, 99, "")], "  disk     remaining 1/100  used 99  reset ?"),
        (
            [
                _cell("a", 10, 100, 90, "2025-01-01T00:00:00Z"),
                _cell("abcdef", 1, 2, 1, "2025-01-01T00:00:00Z"),
            ],
            "  a        remaining 10/100  used 90  reset 2025-01-01T00:00:00Z\n"
            "  abcdef   remaining 1/2  used 1  reset 2025-01-01T00:00:00Z",
        ),
        (
            [{}, _cell("r", 3, 7, 4, "2025-01-01T00:00:00Z")],
            "  r        remaining 3/7  used 4  reset 2025-01-01T00:00:00Z",
        ),
        (
            [_cell("long-resource", 1, 2, 1, "2025-01-01T00:00:00Z")],
            "  long-resource remaining 1/2  used 1  reset 2025-01-01T00:00:00Z",
        ),
    ],
)
def test_render_cells(cells, expected):
    assert mod.render_cells(cells) == expected


# render_summary: 16 of 16 modified versions detected
def test_render_summary_counts_all_verdicts():
    rows = [
        {"verdict": "pret", "seat": "a"},
        {"verdict": "pret", "seat": "b"},
        {"verdict": "geste-user", "seat": "c"},
        {"verdict": "lane", "seat": "d"},
        {"verdict": "illisible", "seat": "e"},
    ]
    assert mod.render_summary(rows) == (
        "5 sieges : 2 pret, 1 geste-user (c), 0 hors-canal, 1 lane (d), "
        "1 illisible (e)"
    )


def test_render_summary_multiple_seats_joined_with_comma_space():
    rows = [
        {"verdict": "illisible", "seat": "a"},
        {"verdict": "lane", "seat": "b"},
        {"verdict": "geste-user", "seat": "c"},
        {"verdict": "geste-user", "seat": "d"},
        {"verdict": "geste-user", "seat": "e"},
    ]
    assert mod.render_summary(rows) == (
        "5 sieges : 0 pret, 3 geste-user (c, d, e), 0 hors-canal, 1 lane (b), "
        "1 illisible (a)"
    )


# seat_verdict: 21 of 21 modified versions detected
@pytest.fixture
def valid_row():
    return {
        "compte": "ok",
        "droits": "ok",
        "app": "ok",
        "accountExists": True,
        "rightsCount": 1,
        "rightsTotal": 1,
        "notReadyRepos": [],
        "seat": "A1",
    }


def test_seat_verdict_illisible_on_unreadable_app():
    row = {"compte": "ok", "droits": "ok", "app": "illisible"}
    assert mod.seat_verdict(row) == "illisible"


def test_seat_verdict_hors_canal_when_account_missing_and_no_channel(valid_row):
    # Decision of 23/12/2026: no account is created anymore, so an absent
    # account is no longer a pending gesture of the user (#4150).
    valid_row["accountExists"] = False
    valid_row["notReadyRepos"] = ["a/repo"]
    assert mod.seat_verdict(valid_row, "A1") == "hors-canal"


def test_seat_verdict_geste_user_when_an_existing_account_lacks_rights(valid_row):
    valid_row["notReadyRepos"] = ["a/repo"]
    assert mod.seat_verdict(valid_row, "A1") == "geste-user"


def test_seat_verdict_lane_on_mismatched_login(valid_row):
    assert mod.seat_verdict(valid_row, "A2") == "lane"


def test_seat_verdict_pret_on_case_insensitive_login(valid_row):
    assert mod.seat_verdict(valid_row, "a1") == "pret"
