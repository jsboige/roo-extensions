"""Unit tests of `scripts/diagnostic/count-gh-auth-switches.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 805a2d4cb1 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
import sys
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/count-gh-auth-switches.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_count_gh_auth_switches", SOURCE)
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


# _direct_exposure: 39 of 40 modified versions detected
def test_pipe_inside_heredoc_body_is_not_an_exposure():
    assert mod._direct_exposure("bash <<'EOF'\ngh auth switch | grep x\nEOF\n", 0) == "bare"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("echo 'gh auth switch'", "bare"),
        ("echo 'gh auth switch' | grep x", "piped"),
        ("echo 'gh auth switch' | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y", "piped"),
        ("echo 'gh auth switch' > file", "echo"),
        ("echo 'gh auth switch' | cat", "piped"),
        ("echo 'gh auth switch' > /dev/null", "piped"),
        ("echo 'gh auth switch' | tee", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | /dev/null", "piped"),
        ("echo 'gh auth switch' | grep x | tee -a log", "echo"),
        ("echo 'gh auth switch' | grep x | tee -a log | grep y", "echo"),
        ("echo 'gh auth switch' | grep x | tee -a log | grep y | grep z", "echo"),
        ("echo 'gh auth switch' | grep x | tee -a log | grep y | grep z | grep w", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q | grep p", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q | grep p | tee file", "echo"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q | grep p | grep o", "piped"),
        ("echo 'gh auth switch' | grep x | grep y | grep z | grep w | grep v | grep u | grep t | grep s | grep r | grep q | grep p | grep o | tee file", "echo"),
        ("echo 'gh auth switch' |tee file", "echo"),
        ("echo 'gh auth switch' | grep x |tee file", "echo"),
        ("| tee file", "echo"),
        ("echo a; echo 'gh auth switch' > file; echo b", "bare"),
    ],
)
def test_quoted_operand_is_data(command, expected):
    assert mod._direct_exposure(command, 0) == expected


# _is_invocation: 21 of 22 modified versions detected
def test_is_invocation_after_command_word_path():
    command = "/usr/bin/gh auth switch"
    start = command.index("gh")
    assert mod._is_invocation(command, start) is True


def test_is_invocation_after_path_inside_argument_string():
    command = "grep -E \"src/gh auth switch\""
    start = command.index("gh")
    assert mod._is_invocation(command, start) is False


def test_is_invocation_after_assignment():
    command = "gh=$(echo hi); gh auth switch"
    start = command.index("gh", command.index("gh=") + 3)
    assert mod._is_invocation(command, start) is True


def test_is_invocation_after_heredoc_expand():
    command = "cat <<EOF\ngrep \"gh auth switch\"\nEOF"
    start = command.index("gh")
    assert mod._is_invocation(command, start) is False


def test_is_invocation_after_assignments_only():
    command = "FOO=bar gh auth switch"
    assert mod._is_invocation(command, command.index("gh")) is True


# _substitution_open: 23 of 24 modified versions detected
def test_substitution_open_innermost_paren_substitution():
    command = "a $(b $(c))"
    assert mod._substitution_open(command, 10) == 2


def test_substitution_open_no_paren_substitution_uses_open_backtick_r1():
    command = "`x"
    assert mod._substitution_open(command, 2) == 0


def test_substitution_open_balanced_parens_then_backticks_r1():
    command = "$(`x`)"
    assert mod._substitution_open(command, 5) == 0


def test_substitution_open_paren_without_dollar_not_matched():
    assert mod._substitution_open("((", 2) is None


def test_substitution_open_three_backticks_leave_one_open():
    assert mod._substitution_open("```", 3) == 2


# command_of: 4 of 4 modified versions detected
def test_command_of_returns_command_value_when_command_key_is_nonempty_string():
    assert mod.command_of({"input": {"command": "  git status  "}}) == "  git status  "


def test_command_of_ignores_empty_and_blank_command_values_and_falls_through():
    assert mod.command_of({"input": {"command": "", "script": "   ", "cmd": "fallback"}}) == "fallback"


# heredoc_spans: 30 of 32 modified versions detected
def test_heredoc_spans_empty_input_returns_empty():
    assert mod.heredoc_spans("") == []


def test_heredoc_spans_expand_body_with_content():
    assert mod.heredoc_spans("echo hi\n<<EOF\r\nbar\n") == [(15, 19, "expand")]


def test_heredoc_spans_body_ends_at_its_terminator():
    assert mod.heredoc_spans("cat <<EOF\nbar\nEOF\necho hi\n") == [(10, 18, "expand")]


def test_heredoc_spans_shell_fed_body_is_a_command_list():
    assert mod.heredoc_spans("bash <<'EOF'\ngh auth switch | grep x\nEOF\necho hi\n") == [
        (13, 41, "shell")
    ]


def test_heredoc_spans_quoted_delimiter_is_literal():
    assert mod.heredoc_spans("cat <<'EOF'\nbar\nEOF\necho hi\n") == [(12, 20, "literal")]


def test_heredoc_spans_two_bodies_opened_on_one_line():
    assert mod.heredoc_spans("cat <<A <<B\nx\nA\ny\nB\n") == [
        (12, 16, "expand"),
        (16, 20, "expand"),
    ]


def test_heredoc_spans_line_starting_like_the_terminator_is_body():
    assert mod.heredoc_spans("cat <<EOF\nEOFX\nEOF\necho hi\n") == [(10, 19, "expand")]
