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

    A list written as a YAML block (``tools:`` then one ``- item`` per line) is read as
    the comma-separated items: a grant list written that way is a grant list, and reading
    it as empty would hide the very grants the check is looking for.
    """
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            # the body is not frontmatter: a "tools:" line down there grants nothing
            lines = lines[:index]
            break
    else:
        return {}
    block = {}
    index = 1
    while index < len(lines):
        line = lines[index]
        if not line or line[0] in " \t" or ":" not in line:
            index += 1
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value:
            block[key] = value
            index += 1
            continue
        items = []
        index += 1
        while index < len(lines):
            item = lines[index].strip()
            if not item.startswith("- "):
                break
            items.append(item[2:].strip())
            index += 1
        block[key] = ", ".join(items)
    return block


def split_grant(value):
    """The items of a grant list (``tools:``, ``allowed-tools:``), commas and spaces."""
    return [item.strip() for item in re.split(r"[,\s]+", value or "") if item.strip()]


def iter_grant_lists(repo_root):
    """``(relpath, key, items)`` of every tool grant of the agents and the commands.

    The agents are ``.claude/agents/**/*.md`` and ``.claude/configs/agents/*.md`` (the
    ``tools:`` key), the commands are ``.claude/commands/*.md`` and
    ``.claude/configs/commands/*.md`` (the ``allowed-tools:`` key), the skills are
    ``.claude/skills/**/SKILL.md`` and ``.claude/configs/skills/**/SKILL.md`` (the
    ``allowed-tools:`` key).
    """
    patterns = (
        (os.path.join(".claude", "agents"), "tools"),
        (os.path.join(".claude", "configs", "agents"), "tools"),
        (os.path.join(".claude", "commands"), "allowed-tools"),
        (os.path.join(".claude", "configs", "commands"), "allowed-tools"),
        (os.path.join(".claude", "skills"), "allowed-tools"),
        (os.path.join(".claude", "configs", "skills"), "allowed-tools"),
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

    A name that is not one of the eighteen served tools is ignored too: the split servers
    only advertise those, so a grant of another name lets nothing through -- neither
    today under the old prefix nor after the switch.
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


def dead_grants(items):
    """The RooSync names of a grant list that no server serves anymore.

    The six messaging wrappers of #625 and the five redirect-only tools are gone from the
    advertised list: a grant of one of them lets nothing through, neither today under the
    old prefix nor after the switch. They are not a loss on the day of the switch -- they
    are litter to remove when the seat is deployed.
    """
    dead = []
    for item in items:
        match = NAME_RE.fullmatch(item)
        if not match:
            continue
        if match.group("tool") in KNOWN_TOOLS:
            continue
        dead.append(item)
    return sorted(set(dead))


def grant_coverage(items):
    """What a grant list grants, split by prefix.

    ``old_tools`` are the tools named one by one under the old prefix, ``old_wildcard``
    tells whether the old prefix is granted as a wildcard, ``new_tools`` maps a new
    prefix to the tools named one by one under it and ``new_wildcards`` holds the new
    prefixes granted as a wildcard.
    """
    old_tools, new_names = tool_grants(items)
    wildcards = wildcard_prefixes(" ".join(items))
    new_tools = {}
    for prefix, tool in new_names:
        new_tools.setdefault(prefix, set()).add(tool)
    return {
        "old_tools": set(old_tools),
        "old_wildcard": OLD_PREFIX in wildcards,
        "new_tools": new_tools,
        "new_wildcards": {prefix for prefix in wildcards if prefix in NEW_PREFIXES},
    }


def covered_new(grants):
    """The tools each new prefix grants, wildcards included.

    A name given under the wrong server grants nothing: it is not one of the tools that
    server serves.
    """
    covered = {}
    for prefix, tools in NEW_PREFIXES.items():
        named = grants["new_tools"].get(prefix, set())
        if prefix in grants["new_wildcards"]:
            covered[prefix] = set(tools)
        else:
            covered[prefix] = {tool for tool in named if tool in tools}
    return covered


def uncovered_old_tools(items):
    """The tools granted one by one under the old prefix that no new grant covers.

    A new grant covers a tool when it names it, or when it grants the wildcard of the
    server that serves it: ``mcp__vibesync__*`` covers every tool of ``vibesync``.
    """
    grants = grant_coverage(items)
    covered = covered_new(grants)
    uncovered = set()
    for tool in grants["old_tools"]:
        if tool not in covered.get(NEW_PREFIX_OF[tool], set()):
            uncovered.add(tool)
    return sorted(uncovered)


def wildcard_gaps(items):
    """The new servers the wildcard grant of the old prefix leaves uncovered.

    ``(prefix, granted, total)`` per server that the old wildcard grants and that no new
    grant covers entirely.
    """
    grants = grant_coverage(items)
    if not grants["old_wildcard"]:
        return []
    covered = covered_new(grants)
    gaps = []
    for prefix, tools in sorted(NEW_PREFIXES.items()):
        granted = len(covered.get(prefix, set()))
        if granted < len(tools):
            gaps.append((prefix, granted, len(tools)))
    return gaps


def matches_everything(matcher):
    """An absent, an empty or a ``*`` matcher: the harness fires the hook on every tool."""
    return (matcher or "").strip() in ("", "*")


def matcher_fires_on(matcher, tool_name):
    """Does the hook ``matcher`` fire on the tool named ``tool_name``?

    A matcher is a regex the harness applies to the full tool name. The tool name is
    matched literally here: what matters is whether the regex selects it.
    """
    if matches_everything(matcher):
        return True
    text = matcher.strip()
    try:
        return re.search(text, tool_name) is not None
    except re.error:
        return False


def matcher_silent_tools(matcher):
    """``(tools, error)`` — the tools a matcher fires on today and would stop firing on.

    A matcher fires today on ``mcp__roo-state-manager__<tool>``; after the switch the same
    tool is served as ``mcp__vibesync__<tool>`` or ``mcp__vibe-conversations__<tool>``. The
    matcher is silent for a tool when it selects the old name and not the new one --
    whatever its shape: a literal name, a wildcard, an alternation, a character group.
    An empty matcher and ``*`` fire on everything and are silent on nothing. ``error`` is
    the message of an invalid regex, and the tools are then unknown.
    """
    if matches_everything(matcher):
        return [], None
    text = matcher.strip()
    silent = []
    for tool in sorted(KNOWN_TOOLS):
        try:
            fires_today = re.search(text, OLD_PREFIX + tool) is not None
            fires_after = re.search(text, NEW_PREFIX_OF[tool] + tool) is not None
        except re.error:
            return [], "matcher %r is not a valid regex" % text
        if fires_today and not fires_after:
            silent.append(tool)
    return silent, None
