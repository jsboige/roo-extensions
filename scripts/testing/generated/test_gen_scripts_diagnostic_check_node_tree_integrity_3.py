"""Unit tests of `scripts/diagnostic/check-node-tree-integrity.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 7c05a5a752 and fails on at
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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-node-tree-integrity.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_node_tree_integrity", SOURCE)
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


# discover_trees: 11 of 11 modified versions detected
@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text("{}")
    internal = root / "mcps" / "internal"
    internal.mkdir(parents=True)
    (internal / "a").mkdir(parents=True, exist_ok=True)
    (internal / "a" / "package.json").write_text("{}")
    (internal / "b").mkdir(parents=True, exist_ok=True)
    (internal / "b" / "package.json").write_text("{}")
    return root


def test_discover_trees_empty_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    assert mod.discover_trees(root) == []


def test_discover_trees_root_package_json_is_not_required_for_internal_trees(tree):
    (tree / "package.json").unlink()
    assert mod.discover_trees(tree) == [
        str(tree / "mcps" / "internal" / "a"),
        str(tree / "mcps" / "internal" / "b"),
    ]


# find_up: 4 of 4 modified versions detected
@pytest.fixture
def tree_bis(tmp_path):
    a = tmp_path / "a"
    a.mkdir(parents=True, exist_ok=True)
    b = a / "b"
    b.mkdir(parents=True, exist_ok=True)
    c = b / "c"
    c.mkdir(parents=True, exist_ok=True)
    (a / "pkg.json").write_text("{}")
    (b / "node_modules").mkdir(parents=True, exist_ok=True)
    (b / "node_modules" / "dep.json").write_text("{}")
    (c / "local.json").write_text("{}")
    return tmp_path, a, b, c


def test_find_up_returns_first_existing_file_ascending(tree_bis):
    _, a, b, c = tree_bis
    result = mod.find_up(c, "pkg.json")
    assert result == str(a / "pkg.json")


def test_find_up_honours_real_filesystem(tree_bis):
    _, a, b, c = tree_bis
    assert mod.find_up(c, "pkg.json") == str(a / "pkg.json")
    assert mod.find_up(c, "local.json") == str(c / "local.json")
    assert mod.find_up(c, "nope.json") is None


# governing_lockfile: 17 of 17 modified versions detected
@pytest.fixture
def empty_dir(tmp_path):
    os.makedirs(tmp_path, exist_ok=True)
    return tmp_path


def test_own_lockfile_is_returned_when_tree_has_one(empty_dir):
    tree = empty_dir / "tree"
    os.makedirs(tree)
    (tree / "package-lock.json").write_text("{}", encoding="utf-8")

    lock, reason = mod.governing_lockfile(tree)

    assert lock == os.path.abspath(tree / "package-lock.json")
    assert reason == "propre"


def test_missing_lockfile_walks_to_filesystem_root(empty_dir):
    lock, reason = mod.governing_lockfile(empty_dir / "tree")

    assert lock is None
    assert reason == "absent"


def test_foreign_lockfile_is_rejected_when_workspaces_is_empty_array(empty_dir):
    workspaces_root = empty_dir / "workspaces"
    tree = workspaces_root / "tree"
    os.makedirs(tree)
    (workspaces_root / "package-lock.json").write_text(
        "{}", encoding="utf-8"
    )
    (workspaces_root / "package.json").write_text(
        json.dumps({"workspaces": []}), encoding="utf-8"
    )

    lock, reason = mod.governing_lockfile(tree)

    assert lock is None
    assert reason == "lockfile etranger ecarte"


def test_foreign_lockfile_is_retained_when_workspaces_is_non_empty_array(empty_dir):
    workspaces_root = empty_dir / "workspaces"
    tree = workspaces_root / "tree"
    os.makedirs(tree)
    (workspaces_root / "package-lock.json").write_text(
        "{}", encoding="utf-8"
    )
    (workspaces_root / "package.json").write_text(
        json.dumps({"workspaces": ["app"]}), encoding="utf-8"
    )

    lock, reason = mod.governing_lockfile(tree)

    assert lock == os.path.abspath(workspaces_root / "package-lock.json")
    assert reason == "racine workspaces"
