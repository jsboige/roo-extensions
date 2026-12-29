"""Unit tests of `scripts/diagnostic/check-degraded-escalations.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 54e9f398ac and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-degraded-escalations.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_degraded_escalations", SOURCE)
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


# inline_scope_entries: 15 of 15 modified versions detected
def _entry(lane="lane", ts="2024-01-01T00:00:00Z", body="", tags=None):
    return {
        "lane": lane,
        "ts": ts,
        "tags": set(tags or ()),
        "body": body,
    }


def test_inline_scope_entries_skips_non_repairs_mentions_and_the_ring():
    declarations = [
        _entry(body="[DEGRADED] mcp muet"),
        # The token is not the first useful token: a mention, not a declaration.
        _entry(body="[tags: other] [REPAIRED] scope: 1"),
        _entry(body="[REPAIRED]"),
        # Our own ring is neither a declaration nor a repair, token first or not.
        _entry(body="[REPAIRED]\nLa portée : 4741 n'est pas une portée lue.",
               tags=["degraded-escalation"]),
    ]
    assert mod.inline_scope_entries(declarations) == []


def test_inline_scope_entries_reports_only_the_repaired_entries():
    entries = [
        _entry(lane="a", ts="2024-01-01T00:00:00Z", body="[DEGRADED] mcp muet"),
        _entry(lane="b", ts="2024-01-02T00:00:00Z",
               body="[REPAIRED]\nLa portée : 4741 n'est pas une portée lue."),
    ]
    result = mod.inline_scope_entries(entries)
    assert [row[0] for row in result] == ["b"]


def test_inline_scope_entries_counts_a_crosspost_once():
    posted = _entry(lane="b", ts="2024-01-02T00:00:00Z",
                    body="[REPAIRED]\nLa portée : 4741 n'est pas une portée lue.")
    entries = [
        posted,
        dict(posted),
        _entry(lane="c", ts="2024-01-03T00:00:00Z",
               body="[REPAIRED]\nLa portée : 4742 n'est pas une portée lue."),
    ]
    result = mod.inline_scope_entries(entries)
    assert [row[0] for row in result] == ["b", "c"]


def test_inline_scope_entries_reports_body_occurrence_without_scoping():
    entry = _entry(
        body=(
            "[REPAIRED]\n"
            "La portée : 4741 n'est pas une portée lue."
        ),
    )
    result = mod.inline_scope_entries([entry])
    assert result == [
        (
            "lane",
            entry["ts"],
            [("portée : 4741 n'est pas une portée lue.", "body")],
            False,
        ),
    ]
