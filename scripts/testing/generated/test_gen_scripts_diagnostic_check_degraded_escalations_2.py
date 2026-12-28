"""Unit tests of `scripts/diagnostic/check-degraded-escalations.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 8a33a25cdc and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from datetime import datetime, timedelta, timezone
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


# declaration_window_exits: 21 of 22 modified versions detected
def make_entry_4(lane="live", ts=0, archive="archive",
               archive_at=None, body="[DEGRADED] mcp muet", tags=None):
    entry = {"lane": lane, "ts": ts, "tags": tags or [],
             "archive": archive, "body": body}
    if archive_at is not None:
        entry["archive_at"] = archive_at
    return entry


def test_equal_archive_timestamps_do_not_replace_archive():
    ordered = [
        make_entry_4(lane="live", ts=0, archive="first",
                   archive_at=datetime(2024, 1, 1, tzinfo=timezone.utc)),
        make_entry_4(lane="live", ts=0, archive="second",
                   archive_at=datetime(2024, 1, 1, tzinfo=timezone.utc)),
    ]
    assert mod.declaration_window_exits(ordered, 1) == {
        ("live", 0): (datetime(2024, 1, 1, 1,
                                tzinfo=timezone.utc), "first")
    }


def test_live_marker_does_not_expire_when_only_archive_copy_is_dated():
    ordered = [
        make_entry_4(lane="live", ts=0, archive="live",
                   body="[DEGRADED] mcp muet"),
        make_entry_4(lane="live", ts=0, archive="dated",
                   archive_at=datetime(2024, 1, 1, tzinfo=timezone.utc)),
    ]
    assert mod.declaration_window_exits(ordered, 1) == {}


def test_window_zero_returns_empty_without_reading_declarations():
    ordered = [
        make_entry_4(body="[DEGRADED] mcp muet",
                   archive_at=datetime(2024, 1, 1, tzinfo=timezone.utc)),
    ]
    assert mod.declaration_window_exits(ordered, 0) == {}


# degraded_declarations: 8 of 9 modified versions detected
@pytest.fixture
def entry():
    def make(body, lane="lane", ts="ts", tags=None):
        entry = {"body": body, "lane": lane, "ts": ts}
        if tags is None:
            entry["tags"] = []
        else:
            entry["tags"] = tags
        return entry

    return make


def test_degraded_declarations_ignores_its_own_ring_tag(entry):
    first = entry("[DEGRADED] mcp muet", tags=["degraded-escalation"])
    second = entry("[tags: degraded]", tags=["degraded-escalation", "degraded"])

    assert mod.degraded_declarations([first, second]) == []


def test_degraded_declarations_deduplicates_same_lane_and_ts(entry):
    first = entry("[tags: degraded]", tags=["degraded"])
    second = entry("[tags: degraded]", tags=["degraded"])
    third = entry("[tags: degraded]", tags=["degraded"], lane="lane", ts="other")

    result = mod.degraded_declarations([first, second, third])

    assert result == [(0, first), (2, third)]


# escalation_lines: 40 of 40 modified versions detected
def _item(**kwargs):
    item = {
        "status": "overdue",
        "lane": "lane",
        "posted": "posted",
        "deadline": "deadline",
        "excerpt": "excerpt",
    }
    item.update(kwargs)
    return item


def test_escalation_lines_excerpt_truncated_to_120_characters():
    item = {
        "status": "waiting",
        "lane": "lane",
        "posted": "posted",
        "deadline": "deadline",
        "excerpt": "x" * 150,
    }
    assert mod.escalation_lines(item)[1] == "         " + "x" * 120


def test_escalation_lines_overdue_reader_defect():
    item = _item(reader_defect=True)
    assert mod.escalation_lines(item) == [
        "A-PART   lane                                   postee posted echeance deadline",
        "         excerpt [panne du lecteur de l'organe (exit 1)]",
    ]


def test_escalation_lines_lane_label_and_note():
    item = _item()
    assert mod.escalation_lines(item, lane_label="lane2", note="note") == [
        "SONNERIE lane2                                  postee posted echeance deadline",
        "         note",
        "         excerpt",
    ]


def test_escalation_lines_unreconciled_repairs_only_when_not_repaired():
    item = _item(unreconciled_repairs=["re1", "re2"])
    assert mod.escalation_lines(item) == [
        "SONNERIE lane                                   postee posted echeance deadline",
        "         excerpt",
        "         [lane non rapprochee] [REPAIRED] vu(s) sous re1, re2 — "
        "forme slugifiee, non rapprochable ; re-poster avec workspace explicite",
    ]

    item["status"] = "repaired"
    assert mod.escalation_lines(item) == [
        "close    lane                                   postee posted echeance deadline",
        "         excerpt",
    ]


def test_escalation_lines_window_exit_only_when_not_repaired():
    item = _item(window_exit="2026-01-01", archive="archive")
    assert mod.escalation_lines(item) == [
        "SONNERIE lane                                   postee posted echeance deadline",
        "         excerpt",
        "         [fenetre de lecture] derniere copie : archive archive ; "
        "sortie a 2026-01-01 — sans [REPAIRED] ni re-post, plus lue ni sonnee "
        "ensuite (#5002)",
    ]

    item["status"] = "repaired"
    assert mod.escalation_lines(item) == [
        "close    lane                                   postee posted echeance deadline",
        "         excerpt",
    ]


def test_escalation_lines_defect_suffix_is_appended_after_excerpt():
    item = _item(status="overdue", known_defect="hotel", excerpt="abc")
    assert mod.escalation_lines(item) == [
        "A-PART   lane                                   postee posted echeance deadline",
        "         abc [defaut connu de l'hote hotel]",
    ]


# lane_summary: 19 of 19 modified versions detected
@pytest.fixture
def entries():
    return [
        {"lane": "m1|d:/dev/roo-extensions"},
        {"lane": "m1|roo-extensions"},
        {"lane": "m2|clean"},
        {"lane": "m1|"},
        {"lane": "m3|  spaced  "},
    ]


@pytest.fixture
def escalations():
    return [
        {"lane": "m1|d:/dev/roo-extensions", "status": "overdue"},
        {"lane": "m1|roo-extensions", "status": "waiting"},
        {"lane": "m1|roo-extensions", "status": "repaired"},
        {"lane": "m2|clean", "status": "overdue"},
        {"lane": "m3|  spaced  ", "status": "waiting"},
    ]


def test_lane_summary_counts_statuses_by_lane_identity(entries, escalations):
    summary = mod.lane_summary(entries, escalations)

    assert summary["m1"] == {"overdue": 0, "waiting": 0, "repaired": 0}
    assert summary["m1|roo-extensions"] == {"overdue": 1, "waiting": 1, "repaired": 1}
    assert summary["m2|clean"] == {"overdue": 1, "waiting": 0, "repaired": 0}
    assert summary["m3|spaced"] == {"overdue": 0, "waiting": 1, "repaired": 0}


def test_lane_summary_detects_overdue_initial_zero():
    summary = mod.lane_summary([], [{"lane": "m|leaf", "status": "overdue"}])

    assert summary == {"m|leaf": {"overdue": 1, "waiting": 0, "repaired": 0}}


# measurement_notices_for: 4 of 4 modified versions detected
def _make_unmeasured(entries):
    return [
        (lane, moment, count)
        for lane, moment, count in entries
    ]


def test_measurement_notices_for_keeps_closure_exactly_at_since():
    since = datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc)
    unmeasured = _make_unmeasured([
        ("exact", since, 4),
    ])

    notices = mod.measurement_notices_for(unmeasured, since=since)

    assert len(notices) == 1
    assert notices[0] == mod.measurement_notice("exact", since, 4)


def test_measurement_notices_for_excludes_closure_one_second_before_since():
    since = datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc)
    before = since - timedelta(seconds=1)
    unmeasured = _make_unmeasured([
        ("one-second-before", before, 9),
    ])

    assert mod.measurement_notices_for(unmeasured, since=since) == []


# scope_inline_occurrences: 11 of 14 modified versions detected
def test_scope_inline_occurrences_token_form_on_repaired_line():
    body = "[REPAIRED] scope: 2025-01-01T00:00:00Z"
    assert mod.scope_inline_occurrences(body) == [
        ("scope: 2025-01-01T00:00:00Z", "token")
    ]


def test_scope_inline_occurrences_decorated_form_with_four_spaces():
    body = "    scope: 2025-01-01T00:00:00Z"
    assert mod.scope_inline_occurrences(body) == [
        ("scope: 2025-01-01T00:00:00Z", "decorated")
    ]


# workspace_form_slugged: 10 of 10 modified versions detected
def test_workspace_form_slugged_false_for_empty_lane():
    assert mod.workspace_form_slugged("") is False


def test_workspace_form_slugged_true_for_a_double_dash_in_the_workspace_part():
    assert mod.workspace_form_slugged("lane|roo-extensions|d--dev") is True
