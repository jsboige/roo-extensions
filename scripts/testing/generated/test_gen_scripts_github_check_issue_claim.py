"""Unit tests of `scripts/github/check_issue_claim.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 4c2ed14890 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../github/check_issue_claim.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_issue_claim", SOURCE)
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


# _legacy_same_machine: 8 of 8 modified versions detected
@pytest.mark.parametrize(
    ("claim_lane", "agent", "expected"),
    [
        ("myia-po-2026", "myia-po-2026:roo-extensions", True),
        ("myia-po-2026:roo-extensions", "myia-po-2026", True),
        ("myia-po-2026", "myia-po-2026", True),
        ("myia-po-2026", "other:roo-extensions", False),
        ("myia-po-2026:roo-extensions", "myia-po-2026:other", False),
        # An empty workspace suffix counts as no suffix.
        ("myia-po-2026:", "myia-po-2026:", True),
        ("myia-po-2026:", "other:extensions", False),
        # The machine name is compared without case.
        ("myia-po-2026", "MYIA-PO-2026:roo-extensions", True),
        ("myia-po-2026:roo-extensions", "MYIA-PO-2026", True),
        ("myia-po-2026:roo-extensions", "MYIA-PO-2026:other", False),
        (":roo-extensions", ":other", False),
    ],
)
def test_legacy_same_machine(claim_lane, agent, expected):
    assert mod._legacy_same_machine(claim_lane, agent) is expected


# run_gh: 6 of 6 modified versions detected
def test_run_gh_raises_on_nonzero_exit_when_check_is_true(monkeypatch):
    monkeypatch.setattr(mod, "_gh_exec", lambda args: (1, "", "boom"))

    with pytest.raises(RuntimeError) as exc_info:
        mod.run_gh(["auth", "status"])

    assert str(exc_info.value) == "gh auth status failed (exit 1): boom"


def test_run_gh_does_not_raise_when_check_is_false(monkeypatch):
    monkeypatch.setattr(mod, "_gh_exec", lambda args: (1, "", "boom"))

    assert mod.run_gh(["auth", "status"], check=False) == ""
