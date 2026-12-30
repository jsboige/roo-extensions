"""Unit tests of `scripts/diagnostic/check-node-tree-integrity.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit ba2f1a3de9 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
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


# _check_tree: 40 of 40 modified versions detected
def _write_2(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
        fh.write("\n")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "tree"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _write_pkg(path, version):
    _write_2(path, {"version": version})


def test_check_tree_ok_with_matching_runner_and_lock(tree):
    _write_2(tree / "package.json", {"dependencies": {"vitest": "^1.2.3"}})
    _write_2(tree / "node_modules" / "vitest" / "package.json", {"version": "1.2.3"})
    _write_2(
        tree / "node_modules" / "@vitest" / "runner" / "package.json", {"version": "1.2.3"}
    )
    _write_2(
        tree / "package-lock.json", {"packages": {"node_modules/vitest": {"version": "1.2.3"}}}
    )

    result = mod._check_tree(str(tree))

    assert result["state"] == "OK"
    assert result["finding"] is False
    assert result["installed"] == "1.2.3"
    assert result["runner"] == "1.2.3"
    assert result["locked"] == "1.2.3"
    assert result["declared"] == "^1.2.3"
    assert result["lockfile"] == str(tree / "package-lock.json")
    assert result["lockfile_origin"] == "propre"
    assert result["detail"] == "vitest 1.2.3 / runner 1.2.3 / verrouille 1.2.3"


def test_check_tree_pair_mismatch_and_drift(tree):
    _write_2(tree / "package.json", {"dependencies": {"vitest": "^1.2.3"}})
    _write_2(tree / "node_modules" / "vitest" / "package.json", {"version": "1.2.3"})
    _write_2(
        tree / "node_modules" / "@vitest" / "runner" / "package.json", {"version": "1.2.4"}
    )
    _write_2(
        tree / "package-lock.json", {"packages": {"node_modules/vitest": {"version": "1.3.0"}}}
    )

    result = mod._check_tree(str(tree))

    assert result["state"] == "PAIR-MISMATCH"
    assert result["finding"] is True
    assert result["installed"] == "1.2.3"
    assert result["runner"] == "1.2.4"
    assert result["locked"] == "1.3.0"
    assert result["detail"] == (
        "vitest installe 1.2.3 mais @vitest/runner resolu 1.2.4 (paire non interchangeable)"
        " ; installe 1.2.3 != verrouille 1.3.0 (arbre non reproductible)"
    )


def test_check_tree_drift_without_runner(tree):
    _write_2(tree / "package.json", {"dependencies": {"vitest": "^1.2.3"}})
    _write_2(tree / "node_modules" / "vitest" / "package.json", {"version": "1.2.3"})
    _write_2(
        tree / "package-lock.json", {"packages": {"node_modules/vitest": {"version": "1.3.0"}}}
    )

    result = mod._check_tree(str(tree))

    assert result["state"] == "DRIFT"
    assert result["finding"] is True
    assert result["runner"] is None
    assert result["locked"] == "1.3.0"
    assert result["detail"] == "installe 1.2.3 != verrouille 1.3.0 (arbre non reproductible)"


def test_check_tree_out_of_scope_has_no_extra_fields(tree):
    _write_2(tree / "package.json", {"dependencies": {}})

    result = mod._check_tree(str(tree))

    assert result == {
        "tree": str(tree),
        "state": "OUT-OF-SCOPE",
        "detail": "vitest non declare -> arbre hors sujet",
        "finding": False,
    }


def test_check_tree_optional_block_wins_over_dev_and_dependencies(tree):
    """The three blocks are merged in the order dependencies, devDependencies,
    optionalDependencies: the last one that declares vitest gives the range."""
    _write_2(
        tree / "package.json",
        {
            "dependencies": {"vitest": "^1.2.3"},
            "devDependencies": {"vitest": "~1.2.3"},
            "optionalDependencies": {"vitest": "1.2.3"},
        },
    )
    _write_pkg(tree / "node_modules" / "vitest" / "package.json", "1.2.3")

    result = mod._check_tree(str(tree))

    assert result["declared"] == "1.2.3"
    assert result["state"] == "OK"
    assert result["finding"] is False
    assert result["detail"] == "vitest 1.2.3 / runner n/a / verrouille n/a"


def test_check_tree_dev_block_wins_over_dependencies_and_gives_the_range(tree):
    _write_2(
        tree / "package.json",
        {
            "dependencies": {"vitest": "1.2.3"},
            "devDependencies": {"vitest": "~2.0.0"},
        },
    )
    _write_pkg(tree / "node_modules" / "vitest" / "package.json", "1.2.3")

    result = mod._check_tree(str(tree))

    assert result["declared"] == "~2.0.0"
    assert result["state"] == "UNSATISFIED"
    assert result["finding"] is True
    assert result["detail"] == "installe 1.2.3 hors de la plage declaree ~2.0.0"


def test_check_tree_no_install_returns_no_install_dict(tree):
    _write_2(tree / "package.json", {"dependencies": {"vitest": "^1.2.3"}})
    _write_2(
        tree / "package-lock.json", {"packages": {"node_modules/vitest": {"version": "1.2.3"}}}
    )

    result = mod._check_tree(str(tree))
    assert result == {
        "tree": str(tree),
        "state": "NO-INSTALL",
        "detail": "vitest declare (^1.2.3) mais absent de node_modules",
        "finding": False,
    }


def test_check_tree_dep_block_not_object_raises_with_package_json_path(tree):
    _write_2(tree / "package.json", {"devDependencies": ["not-a-dict"]})

    with pytest.raises(mod.Unreadable) as exc:
        mod._check_tree(str(tree))

    assert exc.value.path == str(tree / "package.json")
    assert exc.value.reason == "champ devDependencies inexploitable (list)"


# read_json: 6 of 6 modified versions detected
@pytest.fixture
def json_file(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps({"key": "value"}), encoding="utf-8")
    return path


def test_read_json_returns_object(json_file):
    assert mod.read_json(str(json_file)) == {"key": "value"}


def test_read_json_rejects_json_value(tmp_path):
    path = tmp_path / "number.json"
    path.write_text("12", encoding="utf-8")
    with pytest.raises(mod.Unreadable) as exc_info:
        mod.read_json(str(path))
    assert exc_info.value.reason == "n'est pas un objet JSON (int)"


def test_read_json_rejects_invalid_json(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(mod.Unreadable) as exc_info:
        mod.read_json(str(path))
    assert exc_info.value.path == str(path)
    assert exc_info.value.reason.startswith("illisible (")
