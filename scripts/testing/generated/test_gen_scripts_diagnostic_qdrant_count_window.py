"""Unit tests of `scripts/diagnostic/qdrant-count-window.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4dba07b6c9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
import os
import pytest
import sys
from collections import Counter
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/qdrant-count-window.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_qdrant_count_window", SOURCE)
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


# census_exact_sites: 13 of 15 modified versions detected
@pytest.fixture
def parse():
    def parse(src):
        return mod.census_exact_sites(src)

    return parse


@pytest.fixture
def parse_2():
    def parse_2(src):
        return mod.census_exact_sites(src)
    return parse_2


def test_census_exact_sites_empty_input(parse):
    assert parse("") == []


def test_census_exact_sites_handles_async_exported_and_js_comments(parse_2):
    src = (
        "/* export function a() { exact: true */\n"
        "export async function b() {\n"
        "  const s = 'exact: true';\n"
        "  exact: false\n"
        "  // exact: true\n"
        "}"
    )
    assert parse_2(src) == [
        {"line": 3, "value": True, "function": "b"},
        {"line": 4, "value": False, "function": "b"},
    ]


# log_window: 39 of 40 modified versions detected
@pytest.fixture
def log_dir_2(tmp_path):
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    return tmp_path / "logs"


def write(log_dir_2, name, lines):
    (log_dir_2 / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_returns_unavailable_for_missing_directory():
    result = mod.log_window("/missing", "2024-01-01", "2024-01-31")
    assert result == {
        "available": False,
        "dir": "/missing",
        "files": 0,
        "server_started": Counter(),
        "upsert_failed": Counter(),
        "signatures": Counter(),
    }


def test_counts_signatures_by_key(log_dir_2):
    write(log_dir_2, "roosync-20240101.log", [
        "[2024-01-01 10:00:00] attempt Vérification de la cohérence Qdrant vs Squelettes",
        "[2024-01-01 10:01:00] skipped Vérification Qdrant ignorée",
        "[2024-01-01 10:02:00] result Points Qdrant (machine",
        "[2024-01-01 10:03:00] timeout Qdrant count timeout after 10s",
        "[2024-01-01 10:04:00] error Could not count points for host_os=linux",
    ])
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-01")
    assert result["dated_lines"] == 5
    assert result["signatures"] == Counter({
        "attempt": 1,
        "skipped": 1,
        "result": 1,
        "timeout": 1,
        "error": 1,
    })


def test_out_of_window_lines_are_ignored(log_dir_2):
    write(log_dir_2, "roosync-20240101.log", [
        "[2033-12-31 23:59:59] Server started",
        "[2024-01-01 00:00:00] Server started",
        "[2024-01-01 00:00:00] retry_fail [qdrant_upsert_failed]",
        "[2025-01-02 00:00:00] Server started",
    ])
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-01")
    assert result["dated_lines"] == 2
    assert result["server_started"] == Counter({"2024-01-01": 1})
    assert result["upsert_failed"] == Counter({"2024-01-01": 1})
    assert result["signatures"] == Counter()


def test_multiple_days_accumulate_in_histograms(log_dir_2):
    write(log_dir_2, "roosync-20240101.log", [
        "[2024-01-01 00:00:00] Server started",
        "[2024-01-01 00:00:00] retry_fail [qdrant_upsert_failed]",
    ])
    write(log_dir_2, "roosync-20240102.log", [
        "[2024-01-02 00:00:00] Server started",
        "[2024-01-02 00:00:00] retry_fail [qdrant_upsert_failed]",
    ])
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-02")
    assert result["files"] == 2
    assert result["dated_lines"] == 4
    assert result["server_started"] == Counter({
        "2024-01-01": 1,
        "2024-01-02": 1,
    })
    assert result["upsert_failed"] == Counter({
        "2024-01-01": 1,
        "2024-01-02": 1,
    })
    assert result["signatures"] == Counter()


def test_returns_available_true_for_existing_directory(log_dir_2):
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-02")
    assert result["available"] is True
    assert result["files"] == 0
    assert result["dated_lines"] == 0
    assert result["signatures"] == Counter()


def test_upsert_failed_counter_counts_dated_lines(log_dir_2):
    write(log_dir_2, "roosync-20240101.log", [
        "[2024-01-01 00:00:00] retry_fail [qdrant_upsert_failed]",
        "[2024-01-01 00:01:00] retry_fail [qdrant_upsert_failed]",
        "[2024-01-01 00:02:00] retry_fail [qdrant_upsert_failed]",
    ])
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-01")
    assert result["upsert_failed"] == Counter({"2024-01-01": 3})
    assert result["dated_lines"] == 3


def test_uses_replace_encoding_for_invalid_bytes(log_dir_2):
    (log_dir_2 / "roosync-20240101.log").write_bytes(
        b"[2024-01-01 00:00:00] Server started \xff\n"
    )
    result = mod.log_window(log_dir_2, "2024-01-01", "2024-01-01")
    assert result["dated_lines"] == 1
    assert result["server_started"] == Counter({"2024-01-01": 1})


# read_build: 39 of 40 modified versions detected
@pytest.fixture
def build_root(tmp_path):
    services = tmp_path / "services" / "task-indexer"
    services.mkdir(parents=True)
    (services / "VectorIndexer.js").write_text(
        "// resetCollection\n"
        "function resetCollection() {\n"
        "  const x = exact: true;\n"
        "}\n"
        "\n"
        "// cleanupOldVectors\n"
        "function cleanupOldVectors() {\n"
        "  const y = exact: false;\n"
        "}\n"
        "\n"
        "function countPointsByHostOs() {\n"
        "  const z = exact: false;\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "build-current").write_text("2024-01-01", encoding="utf-8")
    (tmp_path / "2024-01-01" / "services" / "task-indexer").mkdir(parents=True)
    (tmp_path / "2024-01-01" / "services" / "task-indexer" / "VectorIndexer.js").write_text(
        (services / "VectorIndexer.js").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return tmp_path


def test_read_build_missing_compiled_file_raises_error(build_root):
    (build_root / "2024-01-01" / "services" / "task-indexer" / "VectorIndexer.js").unlink()

    with pytest.raises(mod.InstrumentError) as excinfo:
        mod.read_build(build_root)

    expected = (
        "compile introuvable : "
        + os.path.join(
            str(build_root),
            "2024-01-01",
            "services",
            "task-indexer",
            "VectorIndexer.js",
        )
        + " (vintage perimee ?)"
    )
    assert str(excinfo.value) == expected


def test_read_build_accepts_explicit_vintage_and_loads_build_info(build_root):
    vintage_dir = build_root / "2024-02-02" / "services" / "task-indexer"
    vintage_dir.mkdir(parents=True)
    (vintage_dir / "VectorIndexer.js").write_text(
        "// exact: true\n"
        "function countPointsByHostOs() {\n"
        "  const v = exact: false;\n"
        "}\n",
        encoding="utf-8",
    )
    (build_root / "2024-02-02" / "build-info.json").write_text(
        json.dumps(
            {
                "shortSha": "abc",
                "sha": "abcdef",
                "dirty": True,
                "builtAt": "2024-02-02T00:00:00Z",
                "version": "1.2.3",
            }
        ),
        encoding="utf-8",
    )

    result = mod.read_build(build_root, vintage="2024-02-02")

    assert result["vintage"] == "2024-02-02"
    assert result["sourceSha"] == "abc"
    assert result["fullSha"] == "abcdef"
    assert result["dirty"] is True
    assert result["builtAt"] == "2024-02-02T00:00:00Z"
    assert result["version"] == "1.2.3"
    assert result["exact_true"] == 0
    assert result["exact_false"] == 1
    assert result["fix"] == "FIX_PRESENT"
    assert result["guards"] == "GUARDS_NOT_EXACT"
    assert result["guard_detail"] == {
        "resetCollection": "UNKNOWN",
        "cleanupOldVectors": "UNKNOWN",
    }


def test_read_build_replaces_invalid_utf8_and_handles_empty_source(build_root):
    (build_root / "2024-01-01" / "services" / "task-indexer" / "VectorIndexer.js").write_bytes(
        b"const a = \xff\xfe;\n",
    )

    result = mod.read_build(build_root)

    assert result["exact_true"] == 0
    assert result["exact_false"] == 0
    assert result["sites"] == []
    assert result["fix"] == "TARGET_UNKNOWN"
    assert result["guards"] == "GUARDS_NOT_EXACT"
    assert result["guard_detail"] == {
        "resetCollection": "UNKNOWN",
        "cleanupOldVectors": "UNKNOWN",
    }


def test_read_build_all_guards_exact_and_target_fixed(build_root):
    (build_root / "2024-01-01" / "services" / "task-indexer" / "VectorIndexer.js").write_text(
        "function resetCollection() {\n"
        "  const x = exact: true;\n"
        "}\n"
        "function cleanupOldVectors() {\n"
        "  const y = exact: true;\n"
        "}\n"
        "function countPointsByHostOs() {\n"
        "  const z = exact: false;\n"
        "}\n",
        encoding="utf-8",
    )

    result = mod.read_build(build_root)

    assert result["exact_true"] == 2
    assert result["exact_false"] == 1
    assert result["fix"] == "FIX_PRESENT"
    assert result["guards"] == "GUARDS_EXACT"
    assert result["guard_detail"] == {
        "resetCollection": "EXACT",
        "cleanupOldVectors": "EXACT",
    }


# strip_js_comments: 26 of 40 modified versions detected
#   Of the 26: 23 make a test fail; 3 make the tests run forever on the modified
#   version (the harness sandbox stops them and credits the mutant to the test
#   that was running, so they are not detections by an assertion).
def test_strip_js_comments_removes_block_comment_and_keeps_newlines():
    src = "a\n// comment\nb"
    assert mod.strip_js_comments(src) == "a\n\nb"


def test_strip_js_comments_handles_block_comment_at_end_without_closing_delimiter():
    src = "abc /* unterminated"
    assert mod.strip_js_comments(src) == "abc "


def test_strip_js_comments_preserves_quoted_string_with_escaped_quote():
    src = 'a "unterminated b'
    assert mod.strip_js_comments(src) == 'a "unterminated b'


def test_strip_js_comments_handles_empty_line_comment_inside_string_and_preserves_newline():
    src = 'x = "//"; y = 1;'
    assert mod.strip_js_comments(src) == 'x = "//"; y = 1;'
