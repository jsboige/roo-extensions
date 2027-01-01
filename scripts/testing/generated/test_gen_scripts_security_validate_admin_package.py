"""Unit tests of `scripts/security/validate-admin-package.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit b5a6660f36 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../security/validate-admin-package.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_validate_admin_package", SOURCE)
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


# unique_object: 4 of 4 modified versions detected
def test_unique_object_accepts_empty_string_key():
    assert mod.unique_object([("", "value")]) == {"": "value"}


def test_unique_object_rejects_duplicate_last_field():
    with pytest.raises(mod.InvalidPackage) as exc:
        mod.unique_object([("a", 1), ("b", 2), ("b", 3)])
    assert exc.value.args == ("duplicate JSON field",)
