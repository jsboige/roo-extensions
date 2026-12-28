"""Bounded inline repair scope parsing (#5874)."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

path = Path(__file__).resolve().parents[2] / "diagnostic" / "check-degraded-escalations.py"
spec = importlib.util.spec_from_file_location("degraded_5874", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_inline_scope_closes_only_named_escalation():
    repair = {"body": "[REPAIRED] scope: #32245"}
    first = {"body": "[DEGRADED] #31574", "ts": datetime(2026, 11, 2, 23, 25, tzinfo=timezone.utc)}
    second = {"body": "[DEGRADED] #32245", "ts": datetime(2026, 11, 3, 0, 13, tzinfo=timezone.utc)}
    assert not module.repair_closes(repair, first)
    assert module.repair_closes(repair, second)


def test_dedicated_line_takes_priority():
    repair = {"body": "[REPAIRED] scope: #32245\nscope: #31574"}
    assert module.repair_scope(repair)[0] == {"#31574"}


def test_inline_requires_immediate_marker_and_recognized_value():
    for body in ("[REPAIRED] fixed, scope: #32245", "[REPAIRED] scope: invalid", "[REPAIRED] scope: 25:42Z", "[REPAIRED] scope: 2026-12-28T20:00:00Z", "[REPAIRED] scope: the migration2026 is complete", "[REPAIRED] scope: migration2026", "[REPAIRED] scope: v2.2026abc"):
        assert not module.repair_scope({"body": body})[2]
    for body in ("[REPAIRED] **portée:** 00:13Z", "[REPAIRED] - scope: #32245", "[REPAIRED] scope: msg-12345678"):
        assert module.repair_scope({"body": body})[2]


def test_fenced_example_is_not_interpreted_as_scope():
    body = "[REPAIRED] fixed\n```\n[REPAIRED] scope: #32245\n```"
    assert not module.repair_scope({"body": body})[2]


def test_inline_id_and_time_match_only_their_targets():
    target = {"id": "msg-12345678", "body": "[DEGRADED]", "ts": datetime(2026, 11, 3, 0, 13, tzinfo=timezone.utc)}
    other = {"id": "msg-87654321", "body": "[DEGRADED]", "ts": datetime(2026, 11, 3, 0, 14, tzinfo=timezone.utc)}
    longer = {"id": "msg-12345678x", "body": "[DEGRADED]", "ts": datetime(2026, 11, 3, 0, 15, tzinfo=timezone.utc)}
    for scope in ("msg-12345678", "00:13Z"):
        repair = {"body": f"[REPAIRED] scope: {scope}"}
        assert module.repair_closes(repair, target)
        assert not module.repair_closes(repair, other)
    assert not module.repair_closes({"body": "[REPAIRED] scope: msg-12345678x"}, target)
    assert module.repair_closes({"body": "[REPAIRED] scope: msg-12345678x"}, longer)
