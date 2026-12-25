#!/usr/bin/env python3
"""
test_agent_frontmatter.py — agent definitions of this repo (#5089 G5).

Claude Code's agent loader is lenient: on 03/12 it loaded agent files whose
frontmatter PyYAML and js-yaml both reject (an unquoted ": " inside
`description:`, review of rx#5093), and `task-planner.md` had carried the same
defect on main unnoticed. A passing canary therefore proves nothing about the
frontmatter. The same sweep found 10 project agents pinned on `model: opus`: any
call that does not pass `model` explicitly (always-sonnet-subagent rule) would be
served by native Opus.

Cases, over `.claude/agents/**` (project tree) and `.claude/configs/agents/**`
(canonical source of the global tree):
  - YAML       : every file that opens with `---` has a frontmatter that
                 yaml.safe_load parses into a mapping with `name` and `description`.
  - MODEL      : every such file pins `model:` to an ALLOWED value: the alias
                 `sonnet` or `haiku`, a served OpenAI id `cx@gpt-...`, or the
                 local id of `muse`, `vllm-myia@swift-1.5-27b` (the named
                 global agents). Anything else fails: premium native roles
                 (`opus`, `fable`, full `claude-opus-*` ids, `opusplan`),
                 `inherit` (the leak by inheritance the rule exists to close),
                 and typos such as `sonnett`. An unrecognized pin is no pin
                 (review of rx#5097).
  - RESERVED   : no project agent is named `sol`, `terra`, `luna` or `muse`. Those names
                 belong to the global tree; a project agent of the same name would
                 mask the global definition and reopen the leak.
Files without frontmatter are skipped: Claude Code does not load them as agents.
A UTF-8 BOM before the opening `---` does not count as "no frontmatter": such a
file is read and checked like the others (a-posteriori review of rx#5097: with
`utf-8`, the BOM survived as U+FEFF, the file was skipped, and a disallowed
`model:` in it escaped the guard). Whether the loader itself accepts the BOM is
not established; checking the file anyway errs on the safe side.
Measured on 03/12 (Claude Code 2.1.283, myia-ai-01): the session's agent list had
neither `intercom-compactor` nor `sddd-router`, the two project files without one.
"""

import re
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - CI installs PyYAML explicitly
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_TREE = REPO_ROOT / ".claude" / "agents"
CANONICAL_TREE = REPO_ROOT / ".claude" / "configs" / "agents"
ALLOWED_ALIASES = {"sonnet", "haiku"}
SERVED_OPENAI_ID = re.compile(r"cx@gpt-[0-9][0-9A-Za-z.\-]*")
# One exact id, not a `vllm-myia@` prefix: a second local model is a decision, not a typo.
SERVED_LOCAL_IDS = {"vllm-myia@swift-1.5-27b"}
RESERVED_GLOBAL_NAMES = {"sol", "terra", "luna", "muse"}


def _is_allowed_pin(value):
    return bool(
        value in ALLOWED_ALIASES
        or value in SERVED_LOCAL_IDS
        or SERVED_OPENAI_ID.fullmatch(value)
    )


def _agent_files():
    files = []
    for tree in (PROJECT_TREE, CANONICAL_TREE):
        if tree.is_dir():
            files.extend(sorted(tree.rglob("*.md")))
    return files


def _frontmatter(path):
    """Return the frontmatter text, or None when the file does not open with `---`."""
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None
    body = text[4:]
    end = body.find("\n---")
    if end < 0:
        raise AssertionError(f"{path}: frontmatter opened with --- but never closed")
    return body[:end]


@unittest.skipUnless(yaml, "PyYAML not installed")
class AgentFrontmatterTests(unittest.TestCase):

    def setUp(self):
        self.files = _agent_files()
        self.assertTrue(self.files, "no agent file found: the guard would be a silent green void")

    def _parsed(self):
        for path in self.files:
            fm = _frontmatter(path)
            if fm is None:
                continue
            yield path, fm

    def test_frontmatter_is_valid_yaml_with_name_and_description(self):
        for path, fm in self._parsed():
            with self.subTest(agent=str(path.relative_to(REPO_ROOT))):
                try:
                    data = yaml.safe_load(fm)
                except yaml.YAMLError as exc:
                    self.fail(f"invalid YAML frontmatter: {str(exc).splitlines()[0]}")
                self.assertIsInstance(data, dict)
                self.assertIsInstance(data.get("name"), str)
                self.assertIsInstance(data.get("description"), str)

    def test_model_pin_is_on_the_allowlist(self):
        for path, fm in self._parsed():
            with self.subTest(agent=str(path.relative_to(REPO_ROOT))):
                data = yaml.safe_load(fm)
                model = data.get("model")
                self.assertIsInstance(model, str, "model: must be pinned explicitly")
                value = model.strip()
                self.assertTrue(
                    _is_allowed_pin(value),
                    f"model: {value!r} is not an allowed pin (sonnet, haiku, cx@gpt-..., vllm-myia@swift-1.5-27b)",
                )

    def test_project_tree_does_not_mask_reserved_global_names(self):
        for path in self.files:
            if CANONICAL_TREE in path.parents:
                continue
            with self.subTest(agent=str(path.relative_to(REPO_ROOT))):
                self.assertNotIn(path.stem.lower(), RESERVED_GLOBAL_NAMES)
                fm = _frontmatter(path)
                if fm is not None:
                    name = str(yaml.safe_load(fm).get("name", "")).lower()
                    self.assertNotIn(name, RESERVED_GLOBAL_NAMES)


class AllowedPinTests(unittest.TestCase):
    """The allowlist itself: green on the pins in use must not mean green on anything."""

    def test_pins_in_use_are_allowed(self):
        for value in ("sonnet", "haiku", "cx@gpt-6.1-terra", "vllm-myia@swift-1.5-27b"):
            with self.subTest(value=value):
                self.assertTrue(_is_allowed_pin(value))

    def test_other_pins_are_refused(self):
        for value in ("opus", "inherit", "sonnett", "vllm-myia@other", "vllm-myia@swift-1.5-27b-x", "swift-1.5-27b"):
            with self.subTest(value=value):
                self.assertFalse(_is_allowed_pin(value))


class FrontmatterReaderTests(unittest.TestCase):
    """The reader itself, independent of the agent trees of the day."""

    def _read(self, raw):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.md"
            path.write_bytes(raw)
            return _frontmatter(path)

    def test_bom_prefixed_frontmatter_is_read_not_skipped(self):
        fm = self._read("\ufeff---\nname: x\nmodel: opus\n---\nbody\n".encode("utf-8"))
        self.assertEqual(fm, "name: x\nmodel: opus")

    def test_crlf_frontmatter_is_read(self):
        self.assertEqual(self._read(b"---\r\nname: x\r\n---\r\n"), "name: x")

    def test_file_without_frontmatter_is_skipped(self):
        self.assertIsNone(self._read(b"# heading only\n"))


if __name__ == "__main__":
    unittest.main()
