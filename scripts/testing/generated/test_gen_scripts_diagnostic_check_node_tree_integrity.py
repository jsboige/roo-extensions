"""Unit tests of `scripts/diagnostic/check-node-tree-integrity.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 90084b7927 and fails on at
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


# locked_version: 11 of 11 modified versions detected
@pytest.fixture
def make_lock():
    def _make(tmp_path, packages=None, raw=None):
        path = tmp_path / "package-lock.json"
        if raw is None:
            path.write_text(
                json.dumps({"packages": packages if packages is not None else {}}),
                encoding="utf-8",
            )
        else:
            path.write_text(raw, encoding="utf-8")
        return path

    return _make


def test_locked_version_missing_entry_returns_none_for_proper_lock(make_lock, tmp_path):
    lock = make_lock(tmp_path, {})
    version, lock_path, origin = mod.locked_version(str(tmp_path), "pkg")

    assert version is None
    assert lock_path == str(lock)
    assert origin == "propre"


def test_locked_version_packages_not_dict_raises_unreadable(make_lock, tmp_path):
    lock = make_lock(tmp_path, ["inexplicable"])
    with pytest.raises(mod.Unreadable) as exc_info:
        mod.locked_version(str(tmp_path), "pkg")

    assert exc_info.value.path == str(lock)
    assert exc_info.value.reason == "champ packages inexploitable (list)"


def test_locked_version_proper_lockfile_reads_version_and_origin(
    make_lock, tmp_path
):
    tree = tmp_path / "app"
    tree.mkdir(parents=True, exist_ok=True)
    lock = make_lock(tree, {"node_modules/pkg": {"version": "1.2.3"}})

    version, lock_path, origin = mod.locked_version(str(tree), "pkg")

    assert version == "1.2.3"
    assert lock_path == str(lock)
    assert origin == "propre"


def test_locked_version_no_lockfile_anywhere_returns_none(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(mod.os.path, "isfile", lambda path: False)
    version, lock_path, origin = mod.locked_version(str(tmp_path), "pkg")

    assert version is None
    assert lock_path is None
    assert origin == "absent"


# parse_range: 20 of 20 modified versions detected
@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("1.2.3", ((1, 2, 3), (1, 2, 3), True)),
        ("  1.2.3  ", ((1, 2, 3), (1, 2, 3), True)),
        ("0.0.0", ((0, 0, 0), (0, 0, 0), True)),
        ("999999999999.999999999999.999999999999",
         ((999999999999, 999999999999, 999999999999),
          (999999999999, 999999999999, 999999999999), True)),
    ],
)
def test_parse_range_exact(spec, expected):
    assert mod.parse_range(spec) == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("^1.2.3", ((1, 2, 3), (2, 0, 0), False)),
        ("  ^1.2.3  ", ((1, 2, 3), (2, 0, 0), False)),
        ("^1.2.999999999999",
         ((1, 2, 999999999999), (2, 0, 0), False)),
    ],
)
def test_parse_range_caret(spec, expected):
    assert mod.parse_range(spec) == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("~1.2.3", ((1, 2, 3), (1, 3, 0), False)),
        ("  ~1.2.3  ", ((1, 2, 3), (1, 3, 0), False)),
        ("~0.0.0", ((0, 0, 0), (0, 1, 0), False)),
        ("~1.999999999999.0",
         ((1, 999999999999, 0), (1, 1000000000000, 0), False)),
    ],
)
def test_parse_range_tilde(spec, expected):
    assert mod.parse_range(spec) == expected


# read_version: 5 of 5 modified versions detected
@pytest.fixture
def package_json(tmp_path):
    path = tmp_path / "package.json"
    path.write_text(json.dumps({"version": "1.2.3"}), encoding="utf-8")
    return path


def test_read_version_rejects_non_string_version(package_json):
    package_json.write_text(json.dumps({"version": 3}), encoding="utf-8")
    with pytest.raises(mod.Unreadable) as exc_info:
        mod.read_version(package_json)

    exc = exc_info.value
    assert exc.path == package_json
    assert exc.reason == "aucune version exploitable (int)"


def test_read_version_accepts_empty_string_version(package_json):
    package_json.write_text(json.dumps({"version": ""}), encoding="utf-8")
    assert mod.read_version(package_json) == ""


# remedy_for: 5 of 5 modified versions detected
@pytest.fixture
def root(tmp_path):
    return tmp_path / "root"


def test_remedy_for_root_tree_is_informative(root):
    assert mod.remedy_for(root, root) == (
        "arbre RACINE — informatif (regle #3009 : vitest n'y tourne pas) ; "
        "reinstaller l'arbre ou mettre le lockfile a jour est une decision du proprietaire du depot"
    )


def test_remedy_for_different_subdirectory_installs_from_lockfile(root):
    tree = root / "packages" / "app"
    tree.mkdir(parents=True)
    assert mod.remedy_for(tree, root) == "reinstaller l'arbre depuis son lockfile (npm ci dans ce repertoire)"


# satisfies: 9 of 9 modified versions detected
def test_satisfies_invalid_or_empty_spec_has_no_verdict():
    assert mod.satisfies("1.2.3", "") is None
    assert mod.satisfies("1.2.3", "not-a-range") is None
    assert mod.satisfies("1.2.3", None) is None


def test_satisfies_tilde_and_exact_ranges():
    assert mod.satisfies("1.2.3", "~1.2.3") is True
    assert mod.satisfies("1.3.0", "~1.2.3") is False
    assert mod.satisfies("1.2.3", "1.2.3") is True
    assert mod.satisfies("1.2.4", "1.2.3") is False
