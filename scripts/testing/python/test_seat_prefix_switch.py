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

AGENT_BLOCK_LIST = """---
name: worker
description: a worker
tools:
  - Read
  - mcp__roo-state-manager__roosync_dashboard
model: sonnet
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

    def test_the_body_of_the_file_is_not_frontmatter(self):
        # A "tools:" line of the body neither replaces the grant list nor adds one.
        body = AGENT_OLD_ONLY + "\ntools: mcp__roo-state-manager__roosync_dashboard, mcp__vibesync__*\n"
        self.assertEqual(rp.parse_frontmatter(body), rp.parse_frontmatter(AGENT_OLD_ONLY))
        self.assertNotIn("allowed-tools", rp.parse_frontmatter(
            "---\nname: worker\n---\nallowed-tools: mcp__roo-state-manager__*\n"))

    def test_a_tool_granted_under_the_old_prefix_only_is_reported(self):
        self.assertEqual(rp.uncovered_old_tools(["mcp__roo-state-manager__roosync_dashboard"]),
                         ["roosync_dashboard"])

    def test_a_tool_granted_under_both_prefixes_is_covered(self):
        self.assertEqual(rp.uncovered_old_tools(["mcp__roo-state-manager__roosync_dashboard",
                                                 "mcp__vibesync__roosync_dashboard"]), [])

    def test_a_matcher_naming_the_old_tool_goes_silent(self):
        silent, error = rp.matcher_silent_tools("mcp__roo-state-manager__roosync_dashboard")
        self.assertIsNone(error)
        self.assertEqual(silent, ["roosync_dashboard"])

    def test_a_matcher_naming_both_tools_still_fires(self):
        silent, _error = rp.matcher_silent_tools(
            "mcp__roo-state-manager__roosync_dashboard|mcp__vibesync__roosync_dashboard")
        self.assertEqual(silent, [])

    def test_a_catch_all_matcher_fires_on_everything(self):
        self.assertEqual(rp.matcher_silent_tools("")[0], [])
        self.assertEqual(rp.matcher_silent_tools(None)[0], [])
        self.assertTrue(rp.matcher_fires_on("", "mcp__vibesync__roosync_dashboard"))
        # "*" is the harness's own spelling of "every tool", and not a valid regex
        self.assertEqual(rp.matcher_silent_tools("*"), ([], None))
        self.assertTrue(rp.matcher_fires_on("*", "mcp__vibesync__roosync_dashboard"))

    def test_an_old_prefix_wildcard_matcher_goes_silent_on_every_tool(self):
        silent, error = rp.matcher_silent_tools("mcp__roo-state-manager__.*")
        self.assertIsNone(error)
        self.assertEqual(len(silent), len(rp.KNOWN_TOOLS))

    def test_a_matcher_of_the_prefix_list_covers_both_servers(self):
        silent, _error = rp.matcher_silent_tools("mcp__(roo-state-manager|vibesync|vibe-conversations)__*")
        self.assertEqual(silent, [])

    def test_a_matcher_of_an_alternation_is_read_as_a_regex(self):
        # The old prefix is not written literally here: a matcher that names the old
        # server inside a group still fires on it today, and the tools of the OTHER
        # split server stop matching the day the seat serves the split names.
        silent, _error = rp.matcher_silent_tools("mcp__(roo-state-manager|vibesync)__*")
        self.assertIn("conversation_browser", silent)
        self.assertNotIn("roosync_dashboard", silent)

    def test_a_matcher_that_never_fires_on_the_old_names_is_silent_on_nothing(self):
        silent, _error = rp.matcher_silent_tools("mcp__vibesync__.*")
        self.assertEqual(silent, [])

    def test_an_invalid_regex_is_reported(self):
        silent, error = rp.matcher_silent_tools("mcp__roo-state-manager__(")
        self.assertEqual(silent, [])
        self.assertIn("not a valid regex", error)

    def test_a_grant_list_written_as_a_yaml_block_list_is_read(self):
        # A list written as a block is a list: reading it as empty would hide the grants
        # the check is looking for.
        value = rp.parse_frontmatter(AGENT_BLOCK_LIST)["tools"]
        self.assertEqual(rp.split_grant(value),
                         ["Read", "mcp__roo-state-manager__roosync_dashboard"])

    def test_a_new_wildcard_covers_the_old_grant(self):
        # mcp__vibesync__* grants every tool of vibesync, the one the old name served.
        items = ["mcp__roo-state-manager__roosync_dashboard", "mcp__vibesync__*"]
        self.assertEqual(rp.uncovered_old_tools(items), [])
        self.assertEqual(rp.wildcard_gaps(items), [])

    def test_the_old_wildcard_covered_by_every_new_tool_is_not_reported(self):
        # Every tool named under the new prefixes: the old wildcard has nothing left to
        # grant that the new names do not.
        items = ["mcp__roo-state-manager__*"]
        items += [prefix + tool
                  for prefix, tools in rp.NEW_PREFIXES.items() for tool in sorted(tools)]
        self.assertEqual(rp.uncovered_old_tools(items), [])
        self.assertEqual(rp.wildcard_gaps(items), [])

    def test_the_old_wildcard_alone_leaves_both_servers_uncovered(self):
        gaps = rp.wildcard_gaps(["mcp__roo-state-manager__*"])
        self.assertEqual([prefix for prefix, _granted, _total in gaps],
                         sorted(rp.NEW_PREFIXES))


class RepositoryTest(unittest.TestCase):
    def test_a_ready_repository_has_no_finding_and_names_one_of_each(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            self.assertEqual(seat.repo_findings(root), ([], []))
            agent, command, _hook = seat.survivors(root, {})
            self.assertEqual(agent, ".claude/agents/worker.md (tools) keeps mcp__vibesync__roosync_dashboard")
            self.assertEqual(command, ".claude/commands/coordinate.md (allowed-tools) keeps "
                                      "mcp__vibe-conversations__*")

    def test_a_grant_list_hiding_the_new_name_in_a_comment_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_OLD_ONLY, COMMAND_BOTH)
            found, _warnings = seat.repo_findings(root)
            self.assertEqual(len(found), 1)
            self.assertIn(".claude/agents/worker.md (tools)", found[0])
            self.assertIn("mcp__vibesync__roosync_dashboard is not", found[0])

    def test_an_old_wildcard_grant_without_the_two_new_ones_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_OLD_WILDCARD)
            found, _warnings = seat.repo_findings(root)
            self.assertEqual(sorted(found), [
                ".claude/commands/coordinate.md (allowed-tools): grants mcp__roo-state-manager__* "
                "and not mcp__vibe-conversations__*",
                ".claude/commands/coordinate.md (allowed-tools): grants mcp__roo-state-manager__* "
                "and not mcp__vibesync__*",
            ])

    def test_a_grant_of_a_name_no_server_serves_is_a_warning(self):
        # The six messaging wrappers of #625 are gone: a grant of one grants nothing,
        # before or after the switch. It is litter to remove, not a loss.
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            settings = {"permissions": {"allow": ["mcp__roo-state-manager__roosync_read_inbox"]}}
            found, warnings = seat.settings_findings(settings)
            self.assertEqual(found, [])
            self.assertEqual(len(warnings), 1)
            self.assertIn("a name no server serves anymore", warnings[0])

    def test_a_command_of_the_configs_folder_is_read(self):
        # .claude/configs/commands holds the templates deployed to .claude/commands: a grant
        # list there is as real as one in .claude/commands.
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            folder = os.path.join(root, ".claude", "configs", "commands")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "deployed.md"), "w", encoding="utf-8") as handle:
                handle.write(COMMAND_OLD_WILDCARD)
            found, _warnings = seat.repo_findings(root)
            self.assertTrue(any(".claude/configs/commands/deployed.md" in line for line in found),
                            found)
            agent, command, _hook = seat.survivors(root, {})
            self.assertEqual(command, ".claude/commands/coordinate.md (allowed-tools) keeps "
                                      "mcp__vibe-conversations__*")


class SettingsTest(unittest.TestCase):
    def test_a_clean_seat_settings_has_no_finding(self):
        settings = {"permissions": {"allow": ["Bash(powershell:*)"]},
                    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "node x.js"}]}]}}
        self.assertEqual(seat.settings_findings(settings), ([], []))

    def test_an_old_wildcard_permission_is_reported(self):
        settings = {"permissions": {"allow": ["mcp__roo-state-manager__*"]}}
        found, _warnings = seat.settings_findings(settings)
        self.assertEqual(len(found), 2)
        self.assertIn("permissions.allow", found[0])

    def test_a_hook_matcher_naming_the_old_tool_is_reported(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": "mcp__roo-state-manager__roosync_dashboard",
             "hooks": [{"command": "node hook.js"}]}]}}
        found, _warnings = seat.settings_findings(settings)
        self.assertEqual(len(found), 1)
        self.assertIn("does not fire on mcp__vibesync__roosync_dashboard", found[0])

    def test_a_deny_of_the_old_name_is_a_warning_and_not_a_finding(self):
        # A deny goes inert on the day of the switch: it silences nothing.
        settings = {"permissions": {"deny": ["mcp__roo-state-manager__roosync_dashboard"]}}
        found, warnings = seat.settings_findings(settings)
        self.assertEqual(found, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("is denied", warnings[0])

    def test_an_ask_of_the_old_name_is_a_warning_and_not_a_finding(self):
        settings = {"permissions": {"ask": ["mcp__roo-state-manager__roosync_dashboard"]}}
        found, warnings = seat.settings_findings(settings)
        self.assertEqual(found, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("is asked for", warnings[0])

    def test_a_hook_entry_without_a_command_does_not_crash(self):
        # A hook entry with no command at all: the checker must say what it can, not die,
        # and a hook that runs nothing is not a survivor.
        settings = {"hooks": {"PreToolUse": [{"matcher": None}]}}
        found, _warnings = seat.settings_findings(settings)
        self.assertEqual(found, [])
        agent, command, hook = seat.survivors(os.path.join(tempfile.gettempdir(), "no-repo-5914"),
                                              [("settings.json", settings)])
        self.assertIsNone(agent)
        self.assertIsNone(command)
        self.assertIsNone(hook)

    def test_a_malformed_hook_entry_is_reported_and_not_read(self):
        settings = {"hooks": {"PreToolUse": ["not an object"]}}
        found, warnings = seat.settings_findings(settings)
        self.assertEqual(found, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("not an object", warnings[0])

    def test_a_hook_matcher_of_the_prefix_list_is_not_reported(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": "mcp__vibesync__.*|mcp__vibe-conversations__.*|mcp__roo-state-manager__.*",
             "hooks": [{"command": "node hook.js"}]}]}}
        self.assertEqual(seat.settings_findings(settings), ([], []))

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

    def test_a_settings_file_is_read_with_a_byte_order_mark_and_refused_when_not_an_object(self):
        with tempfile.TemporaryDirectory() as home:
            path = os.path.join(home, "settings.json")
            with open(path, "wb") as handle:
                handle.write(b'\xef\xbb\xbf{"permissions": {"allow": []}}')
            self.assertEqual(seat.read_settings(path), ("ok", {"permissions": {"allow": []}}))
            with open(path, "wb") as handle:
                handle.write(b"[]")
            self.assertEqual(seat.read_settings(path), ("unreadable", None))

    def test_a_clean_project_settings_leaves_the_seat_ready(self):
        with tempfile.TemporaryDirectory() as root:
            write_repo(root, AGENT_BOTH, COMMAND_BOTH)
            result = seat.report(root, "settings.json", {"permissions": {"allow": []}})
            self.assertTrue(result["ready"], result["findings"])

    def test_a_provider_profile_of_the_seat_is_read(self):
        # A seat that switches provider keeps one settings file per provider and swaps
        # the active one in place of settings.json: a permission written in a profile is
        # live as soon as the seat switches to that provider. It is not active today, so
        # it is reported as a warning rather than deciding the verdict.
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
            self.assertTrue(result["ready"], result["findings"])
            self.assertTrue(any("settings.anthropic.json" in line for line in result["warnings"]),
                            result["warnings"])
            # the backup is inert: it is not read
            self.assertFalse(any("backup" in line for line in result["warnings"]), result["warnings"])

    def test_a_settings_file_that_cannot_be_parsed_is_reported(self):
        # A file the checker cannot read is a hole in the check, not a clean seat.
        with tempfile.TemporaryDirectory() as home:
            active = os.path.join(home, "settings.json")
            with open(os.path.join(home, "settings.claudish.json"), "w", encoding="utf-8") as handle:
                handle.write("{not json")
            result = seat.report(os.path.join(tempfile.gettempdir(), "no-repo-5914"), active,
                                 {"permissions": {"allow": []}})
            self.assertTrue(any("cannot be parsed" in line for line in result["warnings"]),
                            result["warnings"])


if __name__ == "__main__":
    unittest.main()
