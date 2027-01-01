"""Unit tests of `scripts/diagnostic/config-view.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/config-view.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_config_view", SOURCE)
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


# _command_words: 16 of 16 modified versions detected
def test_command_words_empty_quote_is_a_word():
    assert mod._command_words("echo ''") == ["echo", "''"]


def test_command_words_double_quote_opened_after_argument():
    assert mod._command_words('echo "hello world') == [
        'echo', '"hello world'
    ]


def test_command_words_letter_x_is_not_a_quote():
    assert mod._command_words("echo X world") == ["echo", "X", "world"]


# _plain_basename: 13 of 13 modified versions detected
@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("hook.js", "hook.js"),
        ("Hook.JS", "hook.js"),
        ("scripts/hooks/guard-x.js", "guard-x.js"),
        ("C:\\scripts\\hook.js", "hook.js"),
        ("C:/scripts/$VARIABLE/hook.js", "hook.js"),
        ("<<repo>>/hooks/hook.js", "hook.js"),
        ("hooks/<<repo>>/hook.js", "hook.js"),
        ("hooks/${VARIABLE}/hook.js", "hook.js"),
        ("hooks/$VARIABLE/hook.js", "hook.js"),
    ],
)
def test_plain_basename_accepts_plain_names(token, expected):
    assert mod._plain_basename(token) == expected


def test_plain_basename_reference_segment_continues_to_next_segment():
    assert mod._plain_basename("hooks/$VARIABLE/a b.js") is None


def test_plain_basename_drive_segment_continues_to_next_segment():
    assert mod._plain_basename("C:/scripts/a b.js") is None


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("", None),
        ("/", None),
        ("hook.js/", None),
        ("hooks/", None),
        ("hooks/<<repo>>/", None),
        ("hooks/$VARIABLE/", None),
        ("hooks/${VARIABLE}/", None),
        ("hooks/a b.js", None),
        ("hooks/a.b-c/d e.js", None),
        ("hooks/a b/directory.js", None),
        ("C:/scripts/hooks/guard-x.js", "guard-x.js"),
        ("C:hooks/guard-x.js", None),
        ("hooks/<<repo>>/guard-x.js", "guard-x.js"),
        ("hooks/$VARIABLE/guard-x.js", "guard-x.js"),
        ("hooks/${VARIABLE}/guard-x.js", "guard-x.js"),
        ("hooks/./guard-x.js", "guard-x.js"),
        ("hooks/../guard-x.js", "guard-x.js"),
        ("hooks/a b/directory.js", None),
    ],
)
def test_plain_basename_accepts_and_rejects_tokens(token, expected):
    assert mod._plain_basename(token) == expected


# _script_basenames: 7 of 7 modified versions detected
def test_script_basenames_single_script():
    assert mod._script_basenames("hook guard-x.js") == ["guard-x.js"]


def test_script_basenames_value_of_a_long_option_is_not_published():
    assert mod._script_basenames("hook --cle=VALEUR.js guard-x.js") == ["guard-x.js"]
    assert mod._script_basenames("hook --reporter=x.js guard-x.js") == ["guard-x.js"]


def test_script_basenames_word_after_a_long_option_is_not_published():
    assert mod._script_basenames("hook --cle '' guard-x.js") == ["guard-x.js"]


# _unquoted: 13 of 13 modified versions detected
def test_unquoted_mixed_quotes_are_not_stripped():
    assert mod._unquoted('"hello') == '"hello'
    assert mod._unquoted("'hello") == "'hello"
    assert mod._unquoted("hello'") == "hello'"
    assert mod._unquoted("hello\"") == 'hello"'
    assert mod._unquoted("'hello'") == "hello"


def test_unquoted_single_character_words_are_unchanged():
    assert mod._unquoted('"') == '"'
    assert mod._unquoted("'") == "'"
    assert mod._unquoted("x") == "x"


def test_unquoted_two_character_quoted_word_is_stripped():
    assert mod._unquoted('""') == ""
    assert mod._unquoted("''") == ""


def test_unquoted_letter_x_is_not_a_quote():
    assert mod._unquoted("XX") == "XX"
