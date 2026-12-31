#!/usr/bin/env python3
"""Names of the RooSync MCP tools, before and after the split of #2190.

The ``roo-state-manager`` MCP is split into two entry points: ``vibesync`` (dashboard,
messages, config, inventory ...) and ``vibe-conversations`` (conversation_browser,
codebase_search, roosync_search ...). Until a seat switches, the tools are called
``mcp__roo-state-manager__<tool>``; after the switch they are called
``mcp__vibesync__<tool>`` or ``mcp__vibe-conversations__<tool>``.

A consumer that names the old form only goes quiet on the day of the switch, with no
error: an agent loses a grant, a hook stops firing, a script skips its step. This module
holds the table of the three prefixes and the parsers used to spot such a consumer:

  * ``parse_frontmatter`` and ``iter_grant_lists`` read the tool grants of the agents and
    the commands (the granularity that matters: a name quoted in a comment grants nothing);
  * ``matcher_covers`` tells whether a hook matcher still fires once the old prefix is dead.

The table is copied from the submodule registry
(``mcps/internal/servers/roo-state-manager/src/tools/registry.ts``,
``VIBESYNC_TOOLS`` / ``CONVERSATION_TOOLS``, #5327); the drift is asserted by
``scripts/testing/python/test_tool_prefix_dual_names.py``.
"""

import os
import re

OLD_PREFIX = "mcp__roo-state-manager__"

NEW_PREFIXES = {
    "mcp__vibesync__": frozenset((
        "roosync_dashboard", "roosync_messages", "roosync_config", "roosync_compare_config",
        "roosync_baseline", "roosync_inventory", "roosync_mcp_management",
        "roosync_harmonization", "roosync_claudish_cascade", "claudish_traffic",
    )),
    "mcp__vibe-conversations__": frozenset((
        "conversation_browser", "codebase_search", "roosync_search", "roosync_indexing",
        "export_data", "roosync_storage_management", "roosync_diagnose", "read_vscode_logs",
    )),
}

SERVER_PREFIX = {
    "roo-state-manager": OLD_PREFIX,
    "vibesync": "mcp__vibesync__",
    "vibe-conversations": "mcp__vibe-conversations__",
}

KNOWN_TOOLS = frozenset().union(*NEW_PREFIXES.values())
NEW_PREFIX_OF = {tool: prefix for prefix, tools in NEW_PREFIXES.items() for tool in tools}

NAME_RE = re.compile(r"mcp__(?P<server>roo-state-manager|vibesync|vibe-conversations)__(?P<tool>[A-Za-z0-9_]+)")
WILDCARD_RE = re.compile(r"mcp__(?P<server>roo-state-manager|vibesync|vibe-conversations)__\*")


def wildcard_prefixes(text):
    """The prefixes granted as a wildcard (a server name followed by ``__*``) found in ``text``."""
    return {SERVER_PREFIX[match.group("server")] for match in WILDCARD_RE.finditer(text)}


def parse_frontmatter(text):
    """The YAML frontmatter of a markdown file as a dict of raw strings, or ``{}``.

    Only the keys the harness needs are read: the value is kept as the raw line, so a
    caller can split a tool list itself.
    """
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            break
    else:
        return {}
    block = {}
    for line in lines[1:index]:
        if not line or line[0] in " \t" or ":" not in line:
            continue
        key, _, value = line.partition(":")
        block[key.strip()] = value.strip()
    return block


def split_grant(value):
    """The items of a grant list (``tools:``, ``allowed-tools:``), commas and spaces."""
    return [item.strip() for item in re.split(r"[,\s]+", value or "") if item.strip()]


def iter_grant_lists(repo_root):
    """``(relpath, key, items)`` of every tool grant of the agents and the commands.

    The agents are ``.claude/agents/**/*.md`` and ``.claude/configs/agents/*.md`` (the
    ``tools:`` key), the commands are ``.claude/commands/*.md`` and
    ``.claude/configs/commands/*.md`` (the ``allowed-tools:`` key).
    """
    patterns = (
        (os.path.join(".claude", "agents"), "tools"),
        (os.path.join(".claude", "configs", "agents"), "tools"),
        (os.path.join(".claude", "commands"), "allowed-tools"),
        (os.path.join(".claude", "configs", "commands"), "allowed-tools"),
    )
    for folder, key in patterns:
        base = os.path.join(str(repo_root), folder)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            for filename in sorted(filenames):
                if not filename.endswith(".md"):
                    continue
                path = os.path.join(dirpath, filename)
                try:
                    with open(path, "rb") as handle:
                        text = handle.read().decode("utf-8", "replace")
                except OSError:
                    continue
                value = parse_frontmatter(text).get(key)
                if not value:
                    continue
                relpath = os.path.relpath(path, str(repo_root)).replace("\\", "/")
                yield relpath, key, split_grant(value)


def tool_grants(items):
    """The RSM tool names of a grant list, split into ``(old, new)`` per tool.

    ``old`` holds the names given under the old prefix, ``new`` the ones given under a
    new prefix. A tool of another server is not RSM and is ignored.
    """
    old, new = [], []
    for item in items:
        match = NAME_RE.fullmatch(item)
        if not match:
            continue
        server, tool = match.group("server"), match.group("tool")
        if tool not in KNOWN_TOOLS:
            continue
        if server == "roo-state-manager":
            old.append(tool)
        else:
            new.append((SERVER_PREFIX[server], tool))
    return old, new


def missing_new_names(old_tools, new_names):
    """The tools granted under the old prefix that no new grant covers."""
    covered = {tool for _prefix, tool in new_names}
    return sorted({tool for tool in old_tools if tool not in covered})


def old_names_of_matcher(matcher):
    """``(tools, prefixes)`` named under the old prefix by a hook matcher.

    ``tools`` holds the tools written out by name after the old prefix, ``prefixes`` is
    True when the matcher names the old prefix without a known tool behind it (a wildcard
    or a sub-pattern such as ``mcp__roo-state-manager__.*``).
    """
    text = matcher or ""
    tools, loose = [], False
    for match in re.finditer(re.escape(OLD_PREFIX), text):
        tail = re.match(r"([A-Za-z0-9_]+)", text[match.end():])
        if tail and tail.group(1) in KNOWN_TOOLS:
            tools.append(tail.group(1))
        else:
            loose = True
    return tools, loose


def matcher_covers_tool(matcher, tool):
    """``(covered, detail)`` — does ``matcher`` still fire on ``tool`` once it moved server?"""
    text = (matcher or "").strip()
    if not text:
        return True, "matcher empty: the hook runs on every tool"
    candidate = NEW_PREFIX_OF[tool] + tool
    try:
        hit = re.search(text, candidate) is not None
    except re.error:
        return False, "matcher %r is not a valid regex" % text
    if hit:
        return True, "matcher %r also matches %s" % (text, candidate)
    return False, "matcher %r does not match %s, the tool the seat will serve" % (text, candidate)


def matcher_covers_prefix(matcher):
    """``(covered, detail)`` — does ``matcher`` still fire on the tools of both split servers?"""
    text = (matcher or "").strip()
    if not text:
        return True, "matcher empty: the hook runs on every tool"
    try:
        hits = {prefix: [tool for tool in sorted(tools) if re.search(text, prefix + tool)]
                for prefix, tools in NEW_PREFIXES.items()}
    except re.error:
        return False, "matcher %r is not a valid regex" % text
    missing = [prefix for prefix, tools in hits.items() if not tools]
    if missing:
        return False, ("matcher %r fires on no tool of %s, the server that will serve the "
                       "old tools" % (text, ", ".join(sorted(missing))))
    return True, ("matcher %r still fires on %d tool(s) of each split server"
                  % (text, min(len(found) for found in hits.values())))
