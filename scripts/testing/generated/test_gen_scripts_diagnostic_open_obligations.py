"""Unit tests of `scripts/diagnostic/open-obligations.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 805a2d4cb1 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import os
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/open-obligations.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_open_obligations", SOURCE)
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


# _has_marker: 10 of 11 modified versions detected
def test_custom_chunk_bytes(tmp_path):
    path = tmp_path / "custom"
    path.write_bytes(b"abc")
    assert mod._has_marker(path, b"abc", chunk_bytes=2) is True


def test_no_match_returns_false(tmp_path):
    path = tmp_path / "nomatch"
    path.write_bytes(b"1234567890")
    assert mod._has_marker(path, b"abc") is False


# _job_id: 7 of 7 modified versions detected
def test_job_id_returns_none_for_empty_inputs():
    assert mod._job_id("") is None
    assert mod._job_id(None) is None


def test_job_id_fallback_accepts_all_digits():
    assert mod._job_id("run 12345678") == "12345678"


def test_job_id_reads_the_scheduled_sentence():
    assert mod._job_id("Scheduled Vibe job a1b2c3d4") == "a1b2c3d4"


# _result_block: 18 of 18 modified versions detected
@pytest.fixture
def content():
    return [
        {"type": "text", "text": "prefix"},
        {"type": "tool_result", "content": [{"type": "text", "text": "answer"}]},
        {"type": "tool_result", "content": "plain"},
    ]


def test_result_block_returns_first_tool_result(content):
    record = {"type": "user", "message": {"content": content}}
    block, text = mod._result_block(record)
    assert block == content[1]
    assert text == "answer"


def test_result_block_returns_none_for_api_error_message():
    record = {
        "type": "user",
        "isApiErrorMessage": True,
        "message": {"content": [{"type": "tool_result"}]},
    }
    block, text = mod._result_block(record)
    assert block is None
    assert text == ""


def test_result_block_returns_none_for_non_dict_message():
    record = {"type": "user", "message": "hello"}
    block, text = mod._result_block(record)
    assert block is None
    assert text == ""


def test_result_block_handles_empty_content_list():
    record = {"type": "user", "message": {"content": []}}
    block, text = mod._result_block(record)
    assert block is None
    assert text == ""


# _text_of: 9 of 9 modified versions detected
def test_text_of_returns_str_unchanged():
    assert mod._text_of("same text") == "same text"


def test_text_of_returns_empty_for_non_list_non_str():
    assert mod._text_of(None) == ""
    assert mod._text_of(42) == ""
    assert mod._text_of({"text": "not a list"}) == ""


def test_text_of_skips_invalid_blocks_and_keeps_empty_strings():
    content = [
        {"text": "keep"},
        "skip",
        None,
        {"other": "skip"},
        {"text": None},
        {"text": ""},
        12,
        {"text": "also keep"},
    ]
    assert mod._text_of(content) == "keep\n\nalso keep"


# reduce_session: 40 of 40 modified versions detected
def make_create(cron_id=None, expression="0 */5 * * *", result_at="2024-01-01T00:00:00",
                result="ok", called_at="2024-01-01T00:00:00", prompt_sha256=None,
                recurring=True):
    return {
        "kind": "create",
        "recurring": recurring,
        "cron_id": cron_id,
        "expression": expression,
        "prompt_sha256": prompt_sha256,
        "at": called_at,
        "result_at": result_at,
        "result": result,
    }


def make_delete_2(cron_id, confirmed=True, at="2024-01-01T00:05:00"):
    return {"kind": "delete", "cron_id": cron_id, "confirmed": confirmed, "at": at}


def test_reduce_session_lists_recurring_creates_and_counts_unconfirmed_deletes():
    events = [
        make_create(cron_id="a", expression="every five minutes",
                    prompt_sha256="sha-a", result="ok",
                    result_at="2024-01-01T00:00:00"),
        {"kind": "delete", "cron_id": "a", "confirmed": False, "at": "2024-01-01T00:01:00"},
        {"kind": "delete", "cron_id": "b", "confirmed": False, "at": "2024-01-01T00:02:00"},
        {"kind": "create", "recurring": False, "cron_id": "one",
         "expression": "one", "prompt_sha256": None,
         "at": "2024-01-01T00:03:00", "result_at": "2024-01-01T00:03:00", "result": "ok"},
    ]

    result = mod.reduce_session(events)

    assert result == {
        "obligations": [{
            "detector": "D1-c",
            "class": "cadence",
            "cron_id": "a",
            "expression": "every five minutes",
            "prompt_sha256": "sha-a",
            "called_at": "2024-01-01T00:00:00",
            "armed_at": "2024-01-01T00:00:00",
            "armed_evidence": "ok",
            "deleted_before_end": False,
            "in_last_list": None,
            "last_list_at": None,
        }],
        "deleted_before_end": [],
        "undetermined": [],
        "one_shots_armed": ["one"],
        "deletes_unconfirmed": 2,
    }


def test_reduce_session_puts_missing_job_id_and_failures_in_undetermined():
    events = [
        make_create(cron_id=None, expression="x", prompt_sha256="sha",
                    result="absent", result_at="2024-01-01T00:00:00"),
        make_create(cron_id=None, expression="y", prompt_sha256="sha",
                    result="error", result_at="2024-01-01T00:00:00"),
        make_create(cron_id=None, expression="z", prompt_sha256="sha",
                    result="other", result_at="2024-01-01T00:00:00"),
    ]

    result = mod.reduce_session(events)

    assert result["obligations"] == []
    assert result["deleted_before_end"] == []
    assert result["one_shots_armed"] == []
    assert result["deletes_unconfirmed"] == 0

    assert result["undetermined"] == [
        {
            "detector": "D1-c",
            "class": "cadence",
            "called_at": "2024-01-01T00:00:00",
            "expression": "x",
            "prompt_sha256": "sha",
            "result": "absent",
            "why": "appel sans resultat (coupure pendant l'appel)",
        },
        {
            "detector": "D1-c",
            "class": "cadence",
            "called_at": "2024-01-01T00:00:00",
            "expression": "y",
            "prompt_sha256": "sha",
            "result": "error",
            "why": "appel en echec, aucun job arme",
        },
        {
            "detector": "D1-c",
            "class": "cadence",
            "called_at": "2024-01-01T00:00:00",
            "expression": "z",
            "prompt_sha256": "sha",
            "result": "other",
            "why": "resultat sans identifiant de job",
        },
    ]


def test_reduce_session_keeps_listed_cron_when_confirmed_delete_follows():
    events = [
        {"kind": "list", "cron_id": "c1", "ids": [{"cron_id": "c1"}],
         "result_at": "2024-01-01T00:00:00"},
        make_create(cron_id="c1", result_at="2024-01-01T00:00:00"),
        make_delete_2("c1", confirmed=True),
    ]

    result = mod.reduce_session(events)

    assert result["obligations"] == []
    assert result["deleted_before_end"] == [
        {
            "detector": "D1-c",
            "class": "cadence",
            "cron_id": "c1",
            "expression": "0 */5 * * *",
            "prompt_sha256": None,
            "called_at": "2024-01-01T00:00:00",
            "armed_at": "2024-01-01T00:00:00",
            "armed_evidence": "ok",
            "deleted_before_end": True,
            "in_last_list": True,
            "last_list_at": "2024-01-01T00:00:00",
        },
    ]
    assert result["undetermined"] == []
    assert result["one_shots_armed"] == []
    assert result["deletes_unconfirmed"] == 0


# transcript_paths: 8 of 8 modified versions detected
def _write_project(tmp_path, project_name, files):
    project_path = tmp_path / project_name
    project_path.mkdir(parents=True, exist_ok=True)
    for filename in files:
        (project_path / filename).write_text("")
    return project_path


def test_transcript_paths_continues_past_non_directory_entries(tmp_path):
    _write_project(tmp_path, "alpha", ["00.jsonl"])
    (tmp_path / "alpha").mkdir(parents=True, exist_ok=True)
    (tmp_path / "not-a-directory").write_text("")

    paths = mod.transcript_paths(tmp_path)

    assert paths == {"00": os.path.join(str(tmp_path), "alpha", "00.jsonl")}


def test_transcript_paths_non_directory_entry_sorted_first_does_not_stop_the_read(tmp_path):
    _write_project(tmp_path, "zz-project", ["abc.jsonl"])
    (tmp_path / "0-note.txt").write_text("")

    paths = mod.transcript_paths(tmp_path)

    assert paths == {"abc": os.path.join(str(tmp_path), "zz-project", "abc.jsonl")}


def test_transcript_paths_error_message_prefix_is_not_altered(tmp_path, monkeypatch):
    def unreadable(_):
        raise OSError("boom")

    monkeypatch.setattr(mod.os, "listdir", unreadable)

    with pytest.raises(RuntimeError, match=r"^cannot read projects directory: boom$"):
        mod.transcript_paths(tmp_path)


def test_transcript_paths_unreadable_project_does_not_stop_the_read(tmp_path, monkeypatch):
    _write_project(tmp_path, "a-broken", [])
    _write_project(tmp_path, "b-fine", ["s1.jsonl"])
    real_listdir = os.listdir

    def listing(path):
        if path == os.path.join(str(tmp_path), "a-broken"):
            raise OSError("refused")
        return real_listdir(path)

    monkeypatch.setattr(mod.os, "listdir", listing)

    assert mod.transcript_paths(tmp_path) == {
        "s1": os.path.join(str(tmp_path), "b-fine", "s1.jsonl")}
