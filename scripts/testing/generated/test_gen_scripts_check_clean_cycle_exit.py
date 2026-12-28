"""Unit tests of `scripts/check_clean_cycle_exit.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../check_clean_cycle_exit.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_clean_cycle_exit", SOURCE)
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


@pytest.fixture
def git(monkeypatch):
    """Answer run_git locally. `answers` maps a git subcommand to (rc, out, err)."""
    calls, answers = [], {}

    def fake_run_git(args, cwd=None, timeout=None):
        calls.append((list(args), cwd, timeout))
        return answers[args[0]]

    monkeypatch.setattr(mod, "run_git", fake_run_git)
    return calls, answers


# classify_fetch_failure: 10 of 10 modified versions detected
def test_classify_fetch_failure_404_is_repository_not_found():
    err = "fatal: the requested url returned error: 404"
    assert mod.classify_fetch_failure(1, err) == "depot introuvable"


def test_classify_fetch_failure_timeout_label_needs_rc_124():
    assert mod.classify_fetch_failure(1, "timeout") == "echec git (code 1, stderr non restitue)"


def test_classify_fetch_failure_timeout():
    assert mod.classify_fetch_failure(124, "timeout") == "delai depasse (60 s)"


# get_default_branch: 13 of 20 modified versions detected
HEAD_QUERY = ["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"]
MASTER_QUERY = ["show-ref", "--verify", "--quiet", "refs/heads/master"]


def test_get_default_branch_is_master_when_master_exists(git):
    calls, answers = git
    answers["symbolic-ref"] = (1, "", "")
    answers["show-ref"] = (0, "", "")
    assert mod.get_default_branch(Path("repo")) == "master"
    assert [(args, cwd) for args, cwd, _ in calls] == [(HEAD_QUERY, Path("repo")), (MASTER_QUERY, Path("repo"))]


def test_get_default_branch_is_main_when_master_is_absent(git):
    calls, answers = git
    answers["symbolic-ref"] = (1, "", "")
    answers["show-ref"] = (1, "", "")
    assert mod.get_default_branch(Path("repo")) == "main"
    assert [(args, cwd) for args, cwd, _ in calls] == [(HEAD_QUERY, Path("repo")), (MASTER_QUERY, Path("repo"))]


# get_toplevel: 5 of 5 modified versions detected
def test_get_toplevel_returns_none_when_git_fails(git, tmp_path):
    _, answers = git
    answers["rev-parse"] = (124, "", "timeout")
    assert mod.get_toplevel(tmp_path) is None


def test_get_toplevel_strips_surrounding_whitespace(git, tmp_path):
    calls, answers = git
    answers["rev-parse"] = (0, "  /repo \n", "")
    assert mod.get_toplevel(tmp_path) == Path("/repo")
    assert calls == [(["rev-parse", "--show-toplevel"], tmp_path, None)]


# is_repository: 9 of 9 modified versions detected
def test_is_repository_false_when_git_fails(git, tmp_path):
    calls, answers = git
    answers["rev-parse"] = (1, "", "fatal: not a git repository")
    assert mod.is_repository(tmp_path) is False
    assert calls == [(["rev-parse", "--is-inside-work-tree"], tmp_path, None)]


def test_is_repository_accepts_output_with_surrounding_whitespace(git, tmp_path):
    calls, answers = git
    answers["rev-parse"] = (0, "  true  \n", "")
    assert mod.is_repository(tmp_path) is True
    assert calls == [(["rev-parse", "--is-inside-work-tree"], tmp_path, None)]


# is_submodule_or_descendant: 7 of 7 modified versions detected
def test_is_submodule_or_descendant_matches_each_submodule_path():
    submodules = ["mcps", "mcps/internal", "tools", "a/b"]
    for submodule in submodules:
        assert mod.is_submodule_or_descendant(submodule, submodules) is True


def test_is_submodule_or_descendant_needs_a_path_boundary():
    assert mod.is_submodule_or_descendant("mcps", ["mcps"]) is True
    assert mod.is_submodule_or_descendant("mcps/module", ["mcps"]) is True
    assert mod.is_submodule_or_descendant("mcps2", ["mcps"]) is False
