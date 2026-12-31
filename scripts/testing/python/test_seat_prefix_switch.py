#!/usr/bin/env python3
"""Tests of the switch-readiness checker of #5914.

The checker answers, for one seat, whether an agent, a command or a hook still reaches a
RooSync tool once the seat serves the split names of #2190 only. A checker that never
says "not ready" would let a seat switch blind, so the negative cases are the point here:
a grant list that hides the new name in a comment, a wildcard grant of the old prefix, a
matcher that only spells the old names.

    python3 -m unittest discover -s scripts/testing/python
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

DIAGNOSTIC = (Path(__file__).resolve().parents[2] / "diagnostic").resolve()
if str(DIAGNOSTIC) not in sys.path:
    sys.path.insert(0, str(DIAGNOSTIC))

import rsm_prefixes as rp  # noqa: E402


def _load_script():
    path = DIAGNOSTIC / "check-seat-prefix-switch.py"
    spec = importlib.util.spec_from_file_location("check_seat_prefix_switch", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


seat = _load_script()


AGENT_BOTH = """---
name: worker
description: a worker
tools: Read, mcp__roo-state-manager__roosync_dashboard, mcp__vibesync__roosync_dashboard
model: sonnet
---
body
"""

AGENT_OLD_ONLY = """---
name: worker
description: a worker
tools: Read, mcp__roo-state-manager__roosync_dashboard
model: sonnet
---
# the split name mcp__vibesync__roosync_dashboard is only quoted in a comment
"""

COMMAND_BOTH = """---
description: coordinate
allowed-tools: Read, mcp__roo-state-manager__*, mcp__vibesync__*, mcp__vibe-conversations__*
---
body
"""

COMMAND_OLD_WILDCARD = """---
description: coordinate
allowed-tools: Read, mcp__roo-state-manager__*
---
body
"""


def write_repo(root, agent, command):
    agents = os.path.join(root, ".claude", "agents")
    commands = os.path.join(root, ".claude", "commands")
    os.makedirs(agents, exist_ok=True)
    os.makedirs(commands, exist_ok=True)
    for name, text in (("worker.md", agent), ("coordinate.md", command)):
        folder = agents if name == "worker.md" else commands
        with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
            handle.write(text)


class RuleTest(unittest.TestCase):
    def test_the_table_is_the_one_of_the_dual_names_test(self):
        self.assertEqual(rp.OLD_PREFIX, "mcp__roo-state-manager__")
        self.assertIn("roosync_dashboard", rp.NEW_PREFIXES["mcp__vibesync__"])
        self.assertIn("codebase_search", rp.NEW_PREFIXES["mcp__vibe-conversations__"])
        self.assertEqual(rp.NEW_PREFIX_OF["roosync_search"], "mcp__vibe-conversations__")

    def test_frontmatter_grant_list_is_read_item_by_item(self):
        items = rp.split_grant(rp.parse_frontmatter(AGENT_OLD_ONLY)["tools"])
        self.assertEqual(items, ["Read", "mcp__roo-state-manager__roosync_dashboard"])

    def test_a_tool_granted_under_the_old_prefix_only_is_reported(self):
        old, new = rp.tool_grants(["mcp__roo-state-manager__roosync_dashboard"])
        self.assertEqual(rp.missing_new_names(old, new), ["roosync_dashboard"])

    def test_a_tool_granted_under_both_prefixes_is_covered(self):
        old, new = rp.tool_grants(["mcp__roo-state-manager__roosync_dashboard",
                                   "mcp__vibesync__roosync_dashboard"])
        self.assertEqual(rp.missing_new_names(old, new), [])

    def test_a_matcher_naming_the_old_tool_goes_silent(self):
        covered, _detail = rp.matcher_covers_tool("mcp__roo-state-manager__roosync_dashboard",
                                                  "roosync_dashboard")
        self.assertFalse(covered)

    def test_a_matcher_naming_both_tools_still_fires(self):
        covered, _detail = rp.matcher_covers_tool(
            "mcp__roo-state-manager__roosync_dashboard|mcp__vibesync__roosync_dashboard",
            "roosync_dashboard")
        self.assertTrue(covered)

    def test_a_catch_all_matcher_fires_on_everything(self):
        self.assertTrue(rp.matcher_covers_tool("", "roosync_dashboard")[0])
        self.assertTrue(rp.matcher_covers_prefix(None)[0])

    def test_an_old_prefix_wildcard_matcher_covers_no_split_server(self):
        self.assertTrue(rp.old_names_of_matcher("mcp__roo-state-manager__.*")[1])
        self.assertFalse(rp.matcher_covers_prefix("mcp__roo-state-manager__.*")[0])

    def test_a_matcher_of_the_prefix_list_covers_both_servers(self):
        self.assertTrue(rp.matcher_covers_prefix("mcp__(roo-state-manager|vibesync|vibe-conversations)__*")[0])


class RepositoryTest(unittest.TestCase):
    def test_a_ready_repository_has_no_finding_and_names_one_of_each(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            found = seat.repo_findings(root)
            self.assertEqual(found, [])
            agent, command, _hook = seat.survivors(root, {})
            self.assertEqual(agent, ".claude/agents/worker.md (tools) keeps mcp__vibesync__roosync_dashboard")
            self.assertEqual(command, ".claude/commands/coordinate.md (allowed-tools) keeps "
                                      "mcp__vibe-conversations__*")

    def test_a_grant_list_hiding_the_new_name_in_a_comment_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_OLD_ONLY, COMMAND_BOTH)
            found = seat.repo_findings(root)
            self.assertEqual(len(found), 1)
            self.assertIn(".claude/agents/worker.md (tools)", found[0])
            self.assertIn("mcp__vibesync__roosync_dashboard is not", found[0])

    def test_an_old_wildcard_grant_without_the_two_new_ones_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_OLD_WILDCARD)
            found = seat.repo_findings(root)
            self.assertEqual(sorted(found), [
                ".claude/commands/coordinate.md (allowed-tools): grants mcp__roo-state-manager__* "
                "and not mcp__vibe-conversations__*",
                ".claude/commands/coordinate.md (allowed-tools): grants mcp__roo-state-manager__* "
                "and not mcp__vibesync__*",
            ])

    def test_a_command_of_the_configs_folder_is_read(self):
        # .claude/configs/commands holds the templates deployed to .claude/commands: a grant
        # list there is as real as one in .claude/commands.
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            folder = os.path.join(root, ".claude", "configs", "commands")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "deployed.md"), "w", encoding="utf-8") as handle:
                handle.write(COMMAND_OLD_WILDCARD)
            found = seat.repo_findings(root)
            self.assertTrue(any(".claude/configs/commands/deployed.md" in line for line in found),
                            found)
            agent, command, _hook = seat.survivors(root, {})
            self.assertEqual(command, ".claude/commands/coordinate.md (allowed-tools) keeps "
                                      "mcp__vibe-conversations__*")


class SettingsTest(unittest.TestCase):
    def test_a_clean_seat_settings_has_no_finding(self):
        settings = {"permissions": {"allow": ["Bash(powershell:*)"]},
                    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "node x.js"}]}]}}
        self.assertEqual(seat.settings_findings(settings), [])

    def test_an_old_wildcard_permission_is_reported(self):
        settings = {"permissions": {"allow": ["mcp__roo-state-manager__*"]}}
        found = seat.settings_findings(settings)
        self.assertEqual(len(found), 2)
        self.assertIn("permissions.allow", found[0])

    def test_a_hook_matcher_naming_the_old_tool_is_reported(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": "mcp__roo-state-manager__roosync_dashboard",
             "hooks": [{"command": "node hook.js"}]}]}}
        found = seat.settings_findings(settings)
        self.assertEqual(len(found), 1)
        self.assertIn("does not fire on mcp__vibesync__roosync_dashboard", found[0])

    def test_a_hook_matcher_of_the_prefix_list_is_not_reported(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": "mcp__vibesync__.*|mcp__vibe-conversations__.*|mcp__roo-state-manager__.*",
             "hooks": [{"command": "node hook.js"}]}]}}
        self.assertEqual(seat.settings_findings(settings), [])

    def test_a_catch_all_hook_is_the_survivor_a_switched_seat_keeps(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": None, "hooks": [{"command": 'node "D:/roo-extensions/scripts/hooks/echo-loop-counter.js"'}]},
            {"matcher": "Bash", "hooks": [{"command": "node guard.js"}]}]}}
        _agent, _command, hook = seat.survivors(os.path.join(tempfile.gettempdir(), "no-repo-5914"),
                                                [("settings.json", settings)])
        self.assertIn("hooks.PreToolUse", hook)
        self.assertIn("echo-loop-counter.js", hook)

    def test_report_is_not_ready_when_the_seat_matcher_dies(self):
        settings = json.loads('{"hooks": {"PreToolUse": [{"matcher": "mcp__roo-state-manager__.*", '
                              '"hooks": [{"command": "node h.js"}]}]}}')
        result = seat.report(os.path.join(tempfile.gettempdir(), "no-repo-5914"), "settings.json", settings)
        self.assertFalse(result["ready"])
        self.assertIn("NOT READY", seat.render(result))

    def test_the_project_settings_of_the_checkout_are_read(self):
        # Claude Code reads .claude/settings.json and .claude/settings.local.json of the
        # project on top of the machine's: a grant or a matcher written there wins over
        # the seat's own file, so the checker has to read them too.
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            folder = os.path.join(root, ".claude")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "settings.local.json"), "w", encoding="utf-8") as handle:
                json.dump({"permissions": {"allow": ["mcp__roo-state-manager__roosync_dashboard"]}}, handle)
            result = seat.report(root, "settings.json", {"permissions": {"allow": []}})
            self.assertFalse(result["ready"])
            self.assertTrue(any(".claude/settings.local.json" in line for line in result["findings"]),
                            result["findings"])

    def test_a_clean_project_settings_leaves_the_seat_ready(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            result = seat.report(root, "settings.json", {"permissions": {"allow": []}})
            self.assertTrue(result["ready"], result["findings"])

    def test_a_provider_profile_of_the_seat_is_read(self):
        # A seat that switches provider keeps one settings file per provider and swaps
        # the active one in place of settings.json: a permission written in a profile is
        # live as soon as the seat switches to that provider.
        with tempfile.TemporaryDirectory() as home:
            active = os.path.join(home, "settings.json")
            with open(active, "w", encoding="utf-8") as handle:
                json.dump({"permissions": {"allow": []}}, handle)
            with open(os.path.join(home, "settings.anthropic.json"), "w", encoding="utf-8") as handle:
                json.dump({"permissions": {"allow": ["mcp__roo-state-manager__roosync_dashboard"]}}, handle)
            with open(os.path.join(home, "settings.json.backup-20260101"), "w", encoding="utf-8") as handle:
                json.dump({"permissions": {"allow": ["mcp__roo-state-manager__roosync_dashboard"]}}, handle)
            result = seat.report(os.path.join(tempfile.gettempdir(), "no-repo-5914"), active,
                                 {"permissions": {"allow": []}})
            self.assertFalse(result["ready"])
            self.assertTrue(any("settings.anthropic.json" in line for line in result["findings"]),
                            result["findings"])
            # the backup is inert: it is not read
            self.assertFalse(any("backup" in line for line in result["findings"]), result["findings"])


if __name__ == "__main__":
    unittest.main()
