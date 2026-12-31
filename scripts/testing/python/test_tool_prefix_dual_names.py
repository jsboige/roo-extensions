#!/usr/bin/env python3
"""#5914 — a RooSync tool is never named under the old prefix only.

Step 4 of #2190 splits the roo-state-manager MCP into two entry points. A tool of that
server is called ``mcp__roo-state-manager__<tool>`` today and, once a seat has switched,
``mcp__vibesync__<tool>`` (dashboard, messages, config, inventory ...) or
``mcp__vibe-conversations__<tool>`` (conversation_browser, codebase_search, roosync_search ...).
A consumer that names the old form only goes quiet on the day of the switch, with no
error: an agent loses a grant, a hook stops counting, a script skips its step.

The rule, on every file git tracks in this repository:

  * a tool of this server named under the old prefix is also named under the prefix of the
    server that will serve it;
  * a wildcard grant ``mcp__roo-state-manager__*`` is followed by both new wildcards;
  * a tool named under a new prefix is one its server serves — the other server's name is
    a call that can never resolve;
  * a name that is not a tool of this server (a fixture of the short name, such as
    ``mcp__roo-state-manager__Grep``) is left alone.

The submodule (mcps/internal) repeats the rule for roosync-indexing.tool.ts on its side.

unittest style: the static CI job runs ``python3 -m unittest discover -s scripts/testing/python``.
"""

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

# The prefix table and the grant-list parsers are shared with the seat checker of #5914
# (scripts/diagnostic/check-seat-prefix-switch.py): one table, read by both.
DIAGNOSTIC = (REPO_ROOT / "scripts" / "diagnostic").resolve()
if str(DIAGNOSTIC) not in sys.path:
    sys.path.insert(0, str(DIAGNOSTIC))

import rsm_prefixes as rp  # noqa: E402

OLD_PREFIX = rp.OLD_PREFIX

# Copy of the submodule registry (servers/roo-state-manager/src/tools/registry.ts,
# VIBESYNC_TOOLS / CONVERSATION_TOOLS, #5327). The drift test below fails when the two differ.
NEW_PREFIXES = rp.NEW_PREFIXES
SERVER_PREFIX = rp.SERVER_PREFIX
KNOWN_TOOLS = rp.KNOWN_TOOLS
NEW_PREFIX_OF = rp.NEW_PREFIX_OF

_NAME_RE = rp.NAME_RE
_WILDCARD_RE = rp.WILDCARD_RE

# Files where the old name is a dated record, not a consumer: rewriting them would falsify
# the record. An exemption must still be needed (test_every_exemption_is_still_needed).
EXEMPT = {
    "docs/audit/archive/INVESTIGATION_SUMMARY_572.md":
        "dated audit record of #572: names the tool as it was called that day",
}


def violations(text):
    """Rule breaches of one file, as a sorted list of ``(line, message)``."""
    found = []
    old_only = {}     # tool -> first line, named under the old prefix
    new_named = {}    # (prefix, tool) -> first line, named under a new prefix
    old_wildcard = None
    new_wildcards = set()
    for match in _NAME_RE.finditer(text):
        prefix = SERVER_PREFIX[match.group("server")]
        tool = match.group("tool")
        line = text.count("\n", 0, match.start()) + 1
        if prefix == OLD_PREFIX:
            if tool in KNOWN_TOOLS:
                old_only.setdefault(tool, line)
        else:
            new_named.setdefault((prefix, tool), line)
    for match in _WILDCARD_RE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        if match.group("server") == "roo-state-manager":
            old_wildcard = line if old_wildcard is None else old_wildcard
        else:
            new_wildcards.add(SERVER_PREFIX[match.group("server")])
    for tool, line in old_only.items():
        prefix = NEW_PREFIX_OF[tool]
        if (prefix, tool) not in new_named:
            found.append((line, "%s%s is named under the old prefix only: also name %s%s"
                                % (OLD_PREFIX, tool, prefix, tool)))
    if old_wildcard is not None:
        for prefix in sorted(NEW_PREFIXES):
            if prefix not in new_wildcards:
                found.append((old_wildcard, "%s* is granted under the old prefix only: also grant %s*"
                                            % (OLD_PREFIX, prefix)))
    for (prefix, tool), line in new_named.items():
        if tool not in NEW_PREFIXES[prefix]:
            found.append((line, "%s%s cannot resolve: %s is not a tool of the %s server"
                                % (prefix, tool, tool, prefix[len("mcp__"):-2])))
    found.sort()
    return found


class RuleTest(unittest.TestCase):
    def test_old_only_is_a_violation(self):
        found = violations("tools: Read, mcp__roo-state-manager__roosync_dashboard\n")
        self.assertEqual(found, [(1, "mcp__roo-state-manager__roosync_dashboard is named under the old "
                                     "prefix only: also name mcp__vibesync__roosync_dashboard")])

    def test_both_names_pass(self):
        text = ("tools: mcp__roo-state-manager__codebase_search, mcp__vibesync__roosync_dashboard,\n"
                "  mcp__vibe-conversations__codebase_search, mcp__vibesync__roosync_dashboard\n")
        self.assertEqual(violations(text), [])

    def test_wrong_server_never_resolves(self):
        # adjacent string constants: the source of this test never spells the wrong name
        wrong = "mcp__vibesync__" "roosync_search"
        found = violations("mcp__roo-state-manager__roosync_search\n" + wrong + "\n")
        self.assertEqual(found, [
            (1, "mcp__roo-state-manager__roosync_search is named under the old prefix only: also name "
                "mcp__vibe-conversations__roosync_search"),
            (2, wrong + " cannot resolve: roosync_search is not a tool of the vibesync server"),
        ])

    def test_a_fixture_of_the_short_name_is_left_alone(self):
        self.assertEqual(violations("mcp__roo-state-manager__Grep mcp__roo-state-manager__SomeTool\n"), [])

    def test_wildcard_grant_needs_both_new_wildcards(self):
        found = violations("allowed-tools: mcp__roo-state-manager__*, mcp__vibesync__*\n")
        self.assertEqual(found, [(1, "mcp__roo-state-manager__* is granted under the old prefix only: "
                                     "also grant mcp__vibe-conversations__*")])

    def test_new_prefix_only_passes(self):
        self.assertEqual(violations("mcp__vibe-conversations__roosync_indexing mcp__vibesync__roosync_dashboard\n"), [])

    def test_line_number_is_the_first_old_name(self):
        found = violations("x\ny\n  'mcp__roo-state-manager__read_vscode_logs'\n")
        self.assertEqual(found, [(3, "mcp__roo-state-manager__read_vscode_logs is named under the old prefix "
                                     "only: also name mcp__vibe-conversations__read_vscode_logs")])


def tracked_files():
    """Paths git tracks in this checkout, or SkipTest outside a git checkout."""
    try:
        completed = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise unittest.SkipTest("git not runnable: %s" % exc)
    if completed.returncode != 0:
        raise unittest.SkipTest("git ls-files failed: %s"
                                % completed.stderr.decode("utf-8", "replace").strip())
    return [name for name in completed.stdout.decode("utf-8").split("\0") if name]


def read_text(relpath):
    """Text of a tracked file, or None for a binary, a gitlink, or a file absent from this checkout."""
    path = os.path.join(str(REPO_ROOT), relpath)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        data = handle.read()
    if b"\0" in data:
        return None
    return data.decode("utf-8", "replace")


class RepositoryTest(unittest.TestCase):
    def test_no_tracked_file_names_a_tool_under_the_old_prefix_only(self):
        breaches = []
        for relpath in tracked_files():
            if relpath in EXEMPT:
                continue
            text = read_text(relpath)
            if not text or "mcp__" not in text:
                continue
            for line, message in violations(text):
                breaches.append("%s:%d: %s" % (relpath, line, message))
        self.assertEqual(breaches, [], "\n" + "\n".join(breaches) + "\n")

    def test_every_exemption_is_still_needed(self):
        for relpath, reason in EXEMPT.items():
            text = read_text(relpath)
            self.assertIsNotNone(text, "exempt file absent: %s" % relpath)
            self.assertTrue(violations(text),
                            "exemption no longer needed, remove it: %s (%s)" % (relpath, reason))

    def test_no_grant_list_names_a_tool_under_the_old_prefix_only(self):
        # The rule above is about the text of a file: a grant list passes it when the new
        # name is quoted anywhere in the same file, even in a comment. A grant list grants
        # what it lists, so each item is checked on its own.
        breaches = []
        for relpath, key, items in rp.iter_grant_lists(REPO_ROOT):
            old, new = rp.tool_grants(items)
            for tool in rp.missing_new_names(old, new):
                breaches.append("%s (%s): %s%s is granted, %s%s is not"
                                % (relpath, key, OLD_PREFIX, tool, NEW_PREFIX_OF[tool], tool))
            wildcards = rp.wildcard_prefixes(" ".join(items))
            if OLD_PREFIX in wildcards:
                for prefix in sorted(NEW_PREFIXES):
                    if prefix not in wildcards:
                        breaches.append("%s (%s): grants %s* and not %s*"
                                        % (relpath, key, OLD_PREFIX, prefix))
        self.assertEqual(breaches, [], "\n" + "\n".join(breaches) + "\n")


REGISTRY = "mcps/internal/servers/roo-state-manager/src/tools/registry.ts"


def registry_sets(text):
    """(vibesync, conversations) tool sets of the submodule registry, or None if not its shape."""
    sets = []
    for name in ("VIBESYNC_TOOLS", "CONVERSATION_TOOLS"):
        match = re.search(r"const %s = new Set\(\[(.*?)\]\)" % name, text, re.DOTALL)
        if not match:
            return None
        sets.append(frozenset(re.findall(r"'([A-Za-z0-9_]+)'", match.group(1))))
    return tuple(sets)


class RegistryDriftTest(unittest.TestCase):
    def test_table_matches_the_submodule_registry(self):
        path = os.path.join(str(REPO_ROOT), REGISTRY)
        if not os.path.isfile(path):
            self.skipTest("submodule not checked out: %s" % REGISTRY)
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8", "replace")
        sets = registry_sets(text)
        self.assertIsNotNone(sets, "registry.ts no longer has the two `new Set([...])` blocks: re-derive the table")
        self.assertEqual(sets, (NEW_PREFIXES["mcp__vibesync__"], NEW_PREFIXES["mcp__vibe-conversations__"]))


if __name__ == "__main__":
    unittest.main()
