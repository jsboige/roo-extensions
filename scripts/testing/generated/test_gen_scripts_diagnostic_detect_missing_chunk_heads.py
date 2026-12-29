"""Unit tests of `scripts/diagnostic/detect-missing-chunk-heads.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/detect-missing-chunk-heads.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_detect_missing_chunk_heads", SOURCE)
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


# fold_points: 34 of 34 modified versions detected
def test_fold_points_backfills_missing_task_id_and_total_chunks():
    points = [
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 0, "task_id": "task-1", "total_chunks": 3}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 1}},
    ]
    groups = {}
    mod.fold_points(points, groups)

    assert groups["chunk-a"]["task_id"] == "task-1"
    assert groups["chunk-a"]["total_chunks"] == 3
    assert groups["chunk-a"]["present"] == 2


def test_fold_points_fills_missing_task_id_and_total_chunks_from_later_points():
    """
    A later valid point can supply missing metadata for an existing record.
    """
    points = [
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 2}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 1,
                     "task_id": "task-1", "total_chunks": 4}},
    ]
    groups = {}
    result = mod.fold_points(points, groups)

    assert result["chunk-a"] == {
        "original_chunk_id": "chunk-a",
        "task_id": "task-1",
        "total_chunks": 4,
        "min_index": 1,
        "max_index": 2,
        "present": 2,
    }


def test_fold_points_ignores_invalid_points_without_altering_valid_groups():
    """
    Invalid points are skipped, including missing payload and bad types.
    Note: True is an int in Python, so it is accepted as an index.
    """
    points = [
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 0}, "junk": True},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": "bad"}},
        {"payload": {"original_chunk_id": 7, "chunk_index": 1}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 1.5}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": True}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": None}},
        {"payload": {"original_chunk_id": "chunk-a", "chunk_index": 2}},
        {"payload": None, "original_chunk_id": "missing"},
        {"original_chunk_id": "missing"},
        {"payload": {"original_chunk_id": "chunk-b", "chunk_index": 0}},
        {"payload": {"chunk_index": 0}},
    ]
    groups = {}
    result = mod.fold_points(points, groups)

    assert result["chunk-a"]["min_index"] == 0
    assert result["chunk-a"]["max_index"] == 2
    assert result["chunk-a"]["present"] == 3
    assert result["chunk-b"]["present"] == 1


# load_env: 18 of 21 modified versions detected
@pytest.fixture
def write_env_file(tmp_path):
    def _write(lines):
        path = tmp_path / "env"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    return _write


def test_load_env_skips_empty_comment_and_invalid_lines(write_env_file):
    path = write_env_file([
        "",
        "   ",
        "# comment",
        "  # indented comment",
        "no-equals",
        "QDRANT_URL=http://example.com",
        "QDRANT_API_KEY=secret",
        "QDRANT_COLLECTION_NAME=collection",
    ])

    env = mod.load_env(path)

    assert env == {
        "QDRANT_URL": "http://example.com",
        "QDRANT_API_KEY": "secret",
        "QDRANT_COLLECTION_NAME": "collection",
    }


def test_load_env_replaces_bad_utf8_bytes_and_reads_all_lines(tmp_path):
    path = tmp_path / "env"
    path.write_bytes(
        b"QDRANT_URL=http://example.com\n"
        b"QDRANT_API_KEY=secret\n"
        b"QDRANT_COLLECTION_NAME=collection\n"
        b"\xff\xfe"
    )

    env = mod.load_env(str(path))

    assert env == {
        "QDRANT_URL": "http://example.com",
        "QDRANT_API_KEY": "secret",
        "QDRANT_COLLECTION_NAME": "collection",
    }


def test_load_env_keeps_single_quotes_inside_double_quoted_value(write_env_file):
    path = write_env_file([
        'QDRANT_URL="http://example.com/?a=1&b=2"',
        "QDRANT_API_KEY=secret",
        "QDRANT_COLLECTION_NAME=collection",
    ])

    env = mod.load_env(path)

    assert env["QDRANT_URL"] == 'http://example.com/?a=1&b=2'


def test_load_env_strips_surrounding_double_quotes(write_env_file):
    path = write_env_file([
        'QDRANT_URL="XX"',
        "QDRANT_API_KEY=secret",
        "QDRANT_COLLECTION_NAME=collection",
    ])

    env = mod.load_env(path)

    assert env["QDRANT_URL"] == "XX"


# split_filter: 27 of 27 modified versions detected
def test_split_filter_empty_scope():
    assert mod.split_filter({}) == {
        "must": [{"key": "chunk_index", "range": {"gte": 1}}],
        "must_not": [{"is_empty": {"key": "original_chunk_id"}}],
    }


def test_split_filter_with_task_and_since():
    assert mod.split_filter({"task": "task_2", "since": 17}) == {
        "must": [
            {"key": "chunk_index", "range": {"gte": 1}},
            {"key": "task_id", "match": {"value": "task_2"}},
            {"key": "timestamp", "range": {"gte": 17}},
        ],
        "must_not": [{"is_empty": {"key": "original_chunk_id"}}],
    }
