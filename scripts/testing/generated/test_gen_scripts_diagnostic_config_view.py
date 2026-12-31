"""Unit tests of `scripts/diagnostic/config-view.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 7c05a5a752 and fails on at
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


# _as_list: 5 of 5 modified versions detected
def test_as_list_accepts_any_list_object():
    class CustomList(list):
        pass

    value = CustomList("a")
    assert mod._as_list(value) == value


@pytest.mark.parametrize(
    "value",
    [None, True, False, 0, "foo", b"foo", object()],
)
def test_as_list_empty_for_non_container(value):
    assert mod._as_list(value) == []


def test_as_list_accepts_empty_dict_as_single_entry():
    assert mod._as_list({}) == [{}]


# _env_key_allowed: 10 of 10 modified versions detected
def test_env_key_allowed_rejects_keys_outside_the_whitelist():
    assert mod._env_key_allowed("ANTHROPIC_BASE_URL_DEBUG") is False
    assert mod._env_key_allowed("ANTHROPIC_BASE_URL_TIMEOUTS") is False
    assert mod._env_key_allowed("ANTHROPIC_BASE_URL_MAX_TOKENS") is False
    assert mod._env_key_allowed("ANTHROPIC_BASE_URL_MAX_CONTEXT_TOKENS") is False


def test_env_key_allowed_accepts_safe_suffix_keys():
    for key in [
        "ANTHROPIC_123_TIMEOUT",
        "ANTHROPIC_123_TIMEOUT_MS",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW_TIMEOUT",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW_TIMEOUT_MS",
        "ENABLE_TOOL_SEARCH_TIMEOUT",
        "ENABLE_TOOL_SEARCH_TIMEOUT_MS",
    ]:
        assert mod._env_key_allowed(key) is True


def test_env_key_allowed_rejects_non_strings_and_the_empty_key():
    for key in [None, 1, 1.5, b"ANTHROPIC_BASE_URL", ("ANTHROPIC_BASE_URL",)]:
        assert mod._env_key_allowed(key) is False
    assert mod._env_key_allowed("") is False


def test_env_key_allowed_drops_an_allowed_suffix_when_the_key_names_a_secret():
    # The suffix alone is not enough: the deny pattern has the last word.
    assert mod._env_key_allowed("MY_SECRET_TIMEOUT") is False
    assert mod._env_key_allowed("SESSION_TOKEN_TIMEOUT_MS") is False
    assert mod._env_key_allowed("ANTHROPIC_CUSTOM_HEADERS_TIMEOUT") is False
