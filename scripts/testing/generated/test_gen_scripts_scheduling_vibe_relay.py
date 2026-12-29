"""Unit tests of `scripts/scheduling/vibe_relay.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 64af3520fd and fails on at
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
from pathlib import Path
from unittest import mock
from unittest.mock import patch

SOURCE = (Path(__file__).resolve().parent / "../../scheduling/vibe_relay.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_vibe_relay", SOURCE)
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


# _joined: 6 of 6 modified versions detected
def test_joined_preserves_non_string_leaf_values_inside_string_lists():
    result = mod._joined(["a", [1], {"k": 2}, None])
    assert result == ["a", [1], {"k": 2}, None]


def test_joined_empty_input_and_empty_values():
    assert mod._joined([]) == ""
    assert mod._joined({}) == {}
    assert mod._joined({"text/plain": []}) == {"text/plain": ""}
    assert mod._joined({"text/plain": [""]}) == {"text/plain": ""}
    assert mod._joined({"text/plain": ["a", []]}) == {"text/plain": ["a", ""]}


# genre_for: 24 of 25 modified versions detected
def test_genre_for_multiple_notebook_kinds_falls_back_to_notebook_python():
    assert mod.genre_for(["a.ipynb", "b.lean.ipynb"]) == "notebook-python"
    assert mod.genre_for(["a.ipynb", "b.csharp.ipynb"]) == "notebook-python"
    assert mod.genre_for(["a.lean.ipynb", "b.csharp.ipynb"]) == "notebook-python"


def test_genre_for_multiple_docs_paths_returns_docs():
    assert mod.genre_for(["a.md", "b.md"]) == "docs"
    assert mod.genre_for(["a.txt", "b.md"]) == "docs"


def test_genre_for_case_insensitive_keyword_detection():
    assert mod.genre_for(["CSharp.ipynb"]) == "notebook-dotnet"
    assert mod.genre_for(["FSharp.ipynb"]) == "notebook-dotnet"
    assert mod.genre_for(["DotNet-CS.ipynb"]) == "notebook-dotnet"
    assert mod.genre_for(["LEAN.ipynb"]) == "notebook-lean"
    assert mod.genre_for(["Python.ipynb"]) == "notebook-python"


# md_table_defects: 11 of 17 modified versions detected
def test_ref_missing_blob_returns_question_mark():
    with mock.patch.object(mod, "blob", return_value=None), \
         mock.patch.object(mod, "run") as m:
        assert mod.md_table_defects('a/table.md', ref='ref') == '?'
        m.assert_not_called()


def test_scan_file_without_ref_no_output_returns_question_mark():
    with mock.patch.object(mod, 'run') as m:
        m.return_value.stdout = 'nothing'
        m.return_value.stderr = 'nothing'
        assert mod.md_table_defects('a/table.md') == '?'
        assert m.call_count == 1


def test_ref_existing_blob_does_not_fail_on_non_zero_exit():
    with mock.patch.object(mod, 'blob', return_value=b''), mock.patch.object(mod, 'run') as m:
        m.return_value.returncode = 1
        m.return_value.stdout = 'Total: 4'
        m.return_value.stderr = 'boom'
        assert mod.md_table_defects('a/table.md', ref='ref') == '4'


# outputs_text: 15 of 19 modified versions detected
def test_outputs_text_empty_notebook():
    nb = {"cells": []}
    assert mod.outputs_text(nb) == ""


def test_outputs_text_text_output_list_and_string():
    nb = {
        "cells": [
            {
                "source": ["x"],
                "outputs": [
                    {"text": ["a"]},
                    {"text": "b"},
                ],
            }
        ]
    }
    assert mod.outputs_text(nb) == "x\na\nb"


# pr_paths: 17 of 25 modified versions detected
@pytest.fixture
def relay_state(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE", str(tmp_path / "relay"))
    return tmp_path / "relay"


def write_memo(relay_state, head, paths):
    memo = os.path.join(str(relay_state), "pr-paths", f"{head}.json")
    os.makedirs(os.path.dirname(memo), exist_ok=True)
    with open(memo, "w", encoding="utf-8") as fh:
        json.dump(paths, fh)
    return memo


class _Process:
    def __init__(self, stdout=None, stderr=None, returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_pr_paths_returns_existing_memo_without_fetching(relay_state, monkeypatch):
    memo = write_memo(relay_state, "deadbeef", ["a.py", "b.py"])
    monkeypatch.setattr(mod, "git", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("git must not run")))

    assert mod.pr_paths(7, "deadbeef") == ["a.py", "b.py"]
    assert os.path.exists(memo)


def test_pr_paths_fetch_called_with_exact_args(relay_state, monkeypatch):
    paths = [f"f{i}.py" for i in range(mod.GH_FILES_CAP)]
    calls = []

    def fake(*a, **kw):
        calls.append(a)
        return _Process("\0".join(paths)) if a[0] == "diff" else (
            _Process("new-head") if a[0] == "rev-parse" else None
        )

    monkeypatch.setattr(mod, "git", fake)
    assert mod.pr_paths(9, "new-head") == paths
    assert calls[0] == ("fetch", "-q", "--no-tags", "origin", "pull/9/head")
    assert calls[1][0] == "diff"
    assert calls[2][0] == "rev-parse"


# registry_migrations: 5 of 8 modified versions detected
def test_registry_migrations_ignores_non_registry_files():
    held = {"scripts/notebook_tools/twin_pairs.d": {1, 2, 3, 4, 5}}
    assert mod.registry_migrations(held) == set()


def test_registry_migrations_detects_pr_touching_more_than_migration_pairs():
    # 26 slugs, one over MIGRATION_PAIRS (25); names not shaped like NNNN-YYYY attestations
    held = {
        f"scripts/notebook_tools/twin_pairs.d/2024-12-01-{chr(ord('a') + i)}.yaml": {1, 2, 3}
        for i in range(26)
    }
    assert mod.registry_migrations(held) == {1, 2, 3}


# review_sheet: 27 of 40 modified versions detected
def cell(cell_type, source, outputs=None):
    c = {'cell_type': cell_type, 'source': source}
    if outputs is not None:
        c['outputs'] = outputs
    return c


def nb(cells):
    return json.dumps({'cells': cells})


@pytest.fixture(autouse=True)
def clean_unseen_total():
    mod.UNSEEN_TOTAL.clear()
    yield
    mod.UNSEEN_TOTAL.clear()


def test_review_sheet_counts_existing_markdown_and_emits_heading(tmp_path):
    main = nb([
        cell('markdown', ['# main']),
        cell('markdown', ['## intro']),
        cell('code', ['print(1)']),
    ])
    new = nb([
        cell('markdown', ['## intro']),
        cell('code', ['print(2)']),
        cell('markdown', ['# main']),
    ])

    sheet = mod.review_sheet(str(tmp_path / 'report.md'), main, new)

    assert sheet == f'### {tmp_path / "report.md"}'
    assert mod.UNSEEN_TOTAL == {}


def test_review_sheet_marks_new_markdown_after_code_and_records_unseen_numbers(tmp_path):
    main = nb([
        cell('markdown', ['# main']),
        cell('code', ['print(42)'], outputs=[{'text': ['42'], 'data': {'text/plain': ['42']}}]),
        cell('markdown', ['## intro']),
    ])
    new = nb([
        cell('code', ['print(99)']),
        cell('markdown', ['See result 99 in report']),
    ])

    path = str(tmp_path / 'report.md')
    sheet = mod.review_sheet(path, main, new)

    assert sheet == (
        f'### {path}\n'
        '- cell 1 (after code cell 0) 23 chars  NUMBERS NOT IN NOTEBOOK: [\'99\']'
        '\n    > See result 99 in report'
    )
    assert mod.UNSEEN_TOTAL[path] == 1


def test_review_sheet_truncates_new_markdown_text_at_700_chars(tmp_path):
    main = nb([cell('code', ['print(1)'])])
    long_text = 'x' * 1000
    new = nb([cell('markdown', [long_text])])

    path = str(tmp_path / 'report.md')
    sheet = mod.review_sheet(path, main, new)

    assert sheet == (
        f'### {path}\n'
        '- cell 0 (no code before) 1000 chars\n'
        '    > ' + 'x' * 700
    )
    assert mod.UNSEEN_TOTAL[path] == 0


# transplant: 24 of 40 modified versions detected
def test_transplant_applies_canonical_insertion_into_noncanonical_main(tmp_path):
    main_t = '[\n  "main"\n]\n'
    canon_main = '[\n  "main"\n]\n'
    canon_new = '[\n  "main",\n  "inserted"\n]\n'
    result = mod.transplant(main_t, canon_main, canon_new)
    assert result == '[\n  "main",\n  "inserted"\n]\n'


def test_transplant_handles_empty_canonical_new(tmp_path):
    main_t = '[\n  "a"\n]\n'
    canon_main = '[\n  "a"\n]\n'
    canon_new = '[]\n'
    result = mod.transplant(main_t, canon_main, canon_new)
    assert result == '[]\n'


# twin_holds: 12 of 14 modified versions detected
@pytest.fixture
def registry(monkeypatch):
    """Two families; the first is a pair, the second is a single file."""
    pairs = {
        'pair': {'family': 'python', 'sides': ['/twin/side-a.yaml', '/twin/side-b.yaml']},
        'single': {'family': 'csharp', 'sides': ['/twin/single.yaml']},
    }
    monkeypatch.setattr(mod, '_TWINS', pairs)


@pytest.fixture
def twins():
    return {
        'slug': {
            'family': 'python',
            'sides': ['scripts/notebook_tools/twin_pairs.d/slug/side1.yaml',
                       'scripts/notebook_tools/twin_pairs.d/slug/side2.yaml'],
        },
        'other': {
            'family': 'python',
            'sides': ['scripts/notebook_tools/twin_pairs.d/other/side1.yaml',
                       'scripts/notebook_tools/twin_pairs.d/other/side2.yaml'],
        },
    }


def test_twin_holds_cached_twin_pairs_used(registry):
    assert mod.twin_holds('/twin/side-a.yaml', {'/twin/side-b.yaml': {1}}) == [1]


def test_twin_holds_attestation_dir(registry):
    held = {f'{mod.TWIN_REGISTRY}/pair/2025-12-31-family.yaml': {7, 8}}
    assert mod.twin_holds('/twin/side-a.yaml', held) == [7, 8]


def test_twin_holds_sibling_attestation_dir_migrations_are_excluded(twins):
    held = {
        'scripts/notebook_tools/twin_pairs.d/slug/2025-12-01.yaml': {1, 2},
    }
    with patch.object(mod, "twin_pairs", return_value=twins), \
         patch.object(mod, "registry_migrations", return_value={1}):
        assert mod.twin_holds('scripts/notebook_tools/twin_pairs.d/slug/side1.yaml', held) == [2]
