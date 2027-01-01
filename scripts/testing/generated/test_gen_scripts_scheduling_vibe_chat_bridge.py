"""Unit tests of `scripts/scheduling/vibe_chat_bridge.py`, written by a local model, kept by execution.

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

SOURCE = (Path(__file__).resolve().parent / "../../scheduling/vibe_chat_bridge.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_vibe_chat_bridge", SOURCE)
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


# answer_of: 17 of 17 modified versions detected
def test_answer_of_handles_empty_and_non_list_inputs():
    assert mod.answer_of([]) == ""
    assert mod.answer_of(None) == ""
    assert mod.answer_of("not a list") == ""


def test_answer_of_returns_the_last_assistant_message():
    items = [
        {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "first"}]},
        {"type": "message", "role": "user", "content": [{"type": "text", "text": "user"}]},
        {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "second"}]},
    ]
    assert mod.answer_of(items) == "second"


def test_answer_of_skips_the_messages_that_follow_the_answer():
    items = [
        {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "answer"}]},
        {"type": "message", "role": "user", "content": [{"type": "text", "text": "user"}]},
        {"type": "other", "role": "assistant", "content": [{"type": "text", "text": "not a message"}]},
    ]
    assert mod.answer_of(items) == "answer"


# text_of: 16 of 16 modified versions detected
def test_text_of_accepts_plain_string() -> None:
    assert mod.text_of("Hello") == "Hello"
    assert mod.text_of("") == ""


def test_text_of_treats_none_as_empty_text() -> None:
    assert mod.text_of(None) == ""


def test_text_of_concatenates_text_parts() -> None:
    content = [
        {"type": "text", "text": "Hi"},
        {"type": "text", "text": "there"},
    ]
    assert mod.text_of(content) == "Hithere"


def test_text_of_refuses_non_dict_part() -> None:
    content = [{"type": "text", "text": "ok"}, "not a dict"]
    with pytest.raises(mod.BridgeError) as exc_info:
        mod.text_of(content)

    exc = exc_info.value
    assert exc.status == 400
    assert exc.kind == "unsupported_content"
    assert exc.message == "only text content is supported"


def test_text_of_refuses_a_part_that_is_not_text() -> None:
    content = [{"type": "text", "text": "ok"}, {"type": "image_url", "image_url": {"url": "x"}}]
    with pytest.raises(mod.BridgeError) as exc_info:
        mod.text_of(content)

    assert exc_info.value.kind == "unsupported_content"


def test_text_of_a_text_part_without_text_reads_as_empty() -> None:
    content = [{"type": "text"}, {"type": "text", "text": None}, {"type": "text", "text": "late"}]
    assert mod.text_of(content) == "late"
