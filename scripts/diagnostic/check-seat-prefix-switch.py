#!/usr/bin/env python3
"""#5914 — is this seat ready to switch the RooSync tools to their split names (#2190)?

Step 4 of #2190 splits the ``roo-state-manager`` MCP into ``vibesync`` and
``vibe-conversations``. A seat that switches serves the new names only: an agent, a
command or a hook that still names the old prefix goes quiet, with no error. This script
answers, read-only, whether that would happen here.

Two surfaces are read:

  * the grants of the repository agents and commands (``tools:`` and ``allowed-tools:``
    lists, each item taken on its own -- a name quoted in a comment grants nothing, so the
    file-level test ``test_tool_prefix_dual_names.py`` cannot see it);
  * the seat's ``settings.json``: the permission entries and the hook matchers that name
    the old prefix (a matcher is a regex on the tool name: ``mcp__roo-state-manager__.*``
    stops firing the day the seat serves ``mcp__vibesync__*``).

It also names, when the three are found, one agent, one command and one hook that a
switched seat keeps using a RooSync tool: the three elements the closing criterion of
#5914 asks to show working after the switch.

Exit: 0 ready, 3 at least one element would go quiet.

    python scripts/diagnostic/check-seat-prefix-switch.py [--settings PATH] [--repo PATH] [--json]
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rsm_prefixes as rp  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXIT_READY = 0
EXIT_NOT_READY = 3


def grant_findings(relpath, key, items):
    """Findings of one grant list (agents, commands, permissions)."""
    found = []
    old, new = rp.tool_grants(items)
    for tool in rp.missing_new_names(old, new):
        found.append("%s (%s): %s%s is granted, %s%s is not"
                     % (relpath, key, rp.OLD_PREFIX, tool, rp.NEW_PREFIX_OF[tool], tool))
    wildcards = rp.wildcard_prefixes(" ".join(items))
    if rp.OLD_PREFIX in wildcards:
        for prefix in sorted(rp.NEW_PREFIXES):
            if prefix not in wildcards:
                found.append("%s (%s): grants %s* and not %s*" % (relpath, key, rp.OLD_PREFIX, prefix))
    for prefix, tool in new:
        if tool not in rp.NEW_PREFIXES[prefix]:
            found.append("%s (%s): %s%s cannot resolve, %s is not a tool of that server"
                         % (relpath, key, prefix, tool, tool))
    return found


def repo_findings(repo_root):
    """Findings over the grants of the repository agents and commands."""
    found = []
    for relpath, key, items in rp.iter_grant_lists(repo_root):
        for line in grant_findings(relpath, key, items):
            found.append(line)
    return found


def settings_findings(settings, label="settings.json"):
    """Findings over the permissions and the hook matchers of one settings file."""
    found = []
    permissions = settings.get("permissions") or {}
    for section in ("allow", "deny", "ask"):
        items = permissions.get(section) or []
        for line in grant_findings(label, "permissions." + section, items):
            found.append(line)
    hooks = settings.get("hooks") or {}
    for event in sorted(hooks):
        for entry in hooks.get(event) or []:
            matcher = entry.get("matcher")
            tools, loose = rp.old_names_of_matcher(matcher)
            for tool in tools:
                covered, detail = rp.matcher_covers_tool(matcher, tool)
                if not covered:
                    found.append("%s (hooks.%s): %s does not fire on %s%s"
                                 % (label, event, detail, rp.NEW_PREFIX_OF[tool], tool))
            if loose:
                covered, detail = rp.matcher_covers_prefix(matcher)
                if not covered:
                    found.append("%s (hooks.%s): %s" % (label, event, detail))
    return found


def project_settings_paths(repo_root):
    """The settings files of the repository that override the machine-level ones.

    Claude Code reads ``.claude/settings.json`` (project level) and
    ``.claude/settings.local.json`` (project level, local) on top of the machine's
    ``~/.claude/settings.json``. A permission or a hook matcher written there wins over
    the machine's: it is read even though it is not part of the seat's own file.
    """
    return [os.path.join(str(repo_root), ".claude", name)
            for name in ("settings.json", "settings.local.json")]


def seat_settings_paths(settings_path):
    """The settings files of the seat: the active one and its provider profiles.

    A seat that switches provider keeps one file per provider (``settings.anthropic.json``,
    ``settings.claudish.json``) and swaps the active one in place of ``settings.json``.
    A permission written in a profile is therefore live: it is read as soon as the seat
    switches to that provider. The backups (``.backup-``/``.bak-``) are inert and are left
    out.
    """
    paths = [settings_path]
    folder = os.path.dirname(os.path.abspath(settings_path))
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return paths
    for name in names:
        if not name.startswith("settings.") or not name.endswith(".json"):
            continue
        if ".backup-" in name or ".bak-" in name:
            continue
        path = os.path.join(folder, name)
        if path not in paths:
            paths.append(path)
    return paths


def read_settings(path):
    """The parsed settings of a file, or ``None`` when it is absent or unreadable."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None


def _kind(relpath):
    """``agent`` or ``command`` for a grant-list path, or ``None``.

    ``.claude/configs/agents`` and ``.claude/configs/commands`` hold the templates that are
    deployed to ``.claude/agents`` and ``.claude/commands``: they are the same kind of file.
    """
    path = relpath.replace(".claude/configs/", ".claude/")
    if path.startswith(".claude/commands/"):
        return "command"
    if path.startswith(".claude/agents/"):
        return "agent"
    return None


def survivors(repo_root, settings_list):
    """One agent, one command and one hook a switched seat still uses a RooSync tool with.

    A candidate is kept when its list grants, or its matcher fires on, a RooSync tool under
    a new prefix or through a new wildcard -- the names the seat serves after the switch.
    """
    agent = command = None
    for relpath, key, items in rp.iter_grant_lists(repo_root):
        new = sorted(rp.wildcard_prefixes(" ".join(items)) & set(rp.NEW_PREFIXES))
        _old, named = rp.tool_grants(items)
        if not new and not named:
            continue
        keeps = "%s*" % new[0] if new else "%s%s" % named[0]
        line = "%s (%s) keeps %s" % (relpath, key, keeps)
        kind = _kind(relpath)
        if kind == "command" and command is None:
            command = line
        elif kind == "agent" and agent is None:
            agent = line
    names = [prefix + tool for prefix, tools in rp.NEW_PREFIXES.items() for tool in tools]
    candidates = []
    for label, settings in settings_list:
        for event in sorted(settings.get("hooks") or {}):
            for entry in (settings.get("hooks") or {}).get(event) or []:
                matcher = entry.get("matcher")
                if not (matcher or "").strip():
                    hits = names
                else:
                    hits = [name for name in names
                            if rp.matcher_covers_tool(matcher, name.split("__")[-1])[0]]
                if not hits:
                    continue
                scripts = " ".join(item.get("command", "") for item in entry.get("hooks") or [])
                script = os.path.basename(scripts.replace("\\", "/").replace('"', " ").split()[-1])
                named_old = rp.OLD_PREFIX in (matcher or "")
                # a hook that names RooSync tools outranks a catch-all; a PreToolUse one outranks the rest
                rank = (0 if named_old else 1, 0 if event == "PreToolUse" else 1)
                candidates.append((rank, "%s hooks.%s matcher=%r fires on %d RooSync tool(s), e.g. %s (%s)"
                                   % (label, event, matcher, len(hits), hits[0], script)))
    hook = min(candidates)[1] if candidates else None
    return agent, command, hook


def report(repo_root, settings_path, settings):
    """The readiness of a seat: the repository grants, the seat settings and the project ones."""
    repo = repo_findings(repo_root)
    seat = []
    seat_settings = [(os.path.basename(settings_path), settings)]
    seat.extend(settings_findings(settings, os.path.basename(settings_path)))
    active = os.path.abspath(settings_path)
    for path in seat_settings_paths(settings_path):
        if os.path.abspath(path) == active:
            continue
        content = read_settings(path)
        if content is None:
            continue
        label = os.path.basename(path)
        seat_settings.append((label, content))
        seat.extend(settings_findings(content, label))
    project = []
    project_settings = []
    for path in project_settings_paths(repo_root):
        content = read_settings(path)
        if content is None:
            continue
        label = os.path.relpath(path, str(repo_root)).replace("\\", "/")
        project_settings.append((label, content))
        project.extend(settings_findings(content, label))
    agent, command, hook = survivors(repo_root, seat_settings + project_settings)
    return {
        "repo_root": repo_root,
        "settings_path": settings_path,
        "ready": not repo and not seat and not project,
        "findings": repo + seat + project,
        "survivors": {"agent": agent, "command": command, "hook": hook},
    }


def render(result):
    lines = ["#5914 — switch readiness of this seat (read-only)", ""]
    lines.append("Repository: %s" % result["repo_root"])
    lines.append("Settings:   %s" % result["settings_path"])
    lines.append("")
    if result["findings"]:
        lines.append("## Would go quiet after the switch (%d)" % len(result["findings"]))
        lines.extend("  - " + line for line in result["findings"])
    else:
        lines.append("## Nothing would go quiet after the switch")
    lines.append("")
    lines.append("## One of each a switched seat keeps using (closing criterion of #5914)")
    for label in ("agent", "command", "hook"):
        value = (result["survivors"] or {}).get(label)
        lines.append("  %-7s: %s" % (label, value or "none found"))
    lines.append("")
    lines.append("Verdict: %s" % ("READY" if result["ready"] else "NOT READY"))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--settings", default=os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
                        help="the seat's settings.json (default: ~/.claude/settings.json)")
    parser.add_argument("--repo", default=REPO_ROOT, help="the roo-extensions checkout")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    settings = {}
    if os.path.isfile(args.settings):
        try:
            with open(args.settings, "rb") as handle:
                settings = json.loads(handle.read().decode("utf-8", "replace"))
        except (OSError, ValueError) as error:
            print("cannot read %s: %s" % (args.settings, error), file=sys.stderr)
            return EXIT_NOT_READY
    else:
        print("settings.json absent: %s (seat part skipped)" % args.settings, file=sys.stderr)
    result = report(args.repo, args.settings, settings)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return EXIT_READY if result["ready"] else EXIT_NOT_READY


if __name__ == "__main__":
    sys.exit(main())
