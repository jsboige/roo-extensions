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
  - MODEL      : every such file pins `model:` explicitly, and never on a premium
                 native role (`opus`, `fable`) nor on `inherit` (the leak by
                 inheritance the rule exists to close).
  - RESERVED   : no project agent is named `sol`, `terra` or `luna`. Those names
                 belong to the global tree; a project agent of the same name would
                 mask the global definition and reopen the leak.
Files without frontmatter are not loaded as agents by Claude Code and are skipped.
"""

import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - CI installs PyYAML explicitly
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_TREE = REPO_ROOT / ".claude" / "agents"
CANONICAL_TREE = REPO_ROOT / ".claude" / "configs" / "agents"
FORBIDDEN_MODELS = {"opus", "fable", "inherit"}
RESERVED_GLOBAL_NAMES = {"sol", "terra", "luna"}


def _agent_files():
    files = []
    for tree in (PROJECT_TREE, CANONICAL_TREE):
        if tree.is_dir():
            files.extend(sorted(tree.rglob("*.md")))
    return files


def _frontmatter(path):
    """Return the frontmatter text, or None when the file does not open with `---`."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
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

    def test_model_is_pinned_and_never_premium_or_inherited(self):
        for path, fm in self._parsed():
            with self.subTest(agent=str(path.relative_to(REPO_ROOT))):
                data = yaml.safe_load(fm)
                model = data.get("model")
                self.assertIsInstance(model, str, "model: must be pinned explicitly")
                self.assertTrue(model.strip(), "model: must not be empty")
                self.assertNotIn(model.strip().lower(), FORBIDDEN_MODELS)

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


if __name__ == "__main__":
    unittest.main()
