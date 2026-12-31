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

Two levels are reported. A *finding* is what would go quiet: a permission ``allow`` that
dies with the old prefix, a hook matcher that stops firing. A *warning* does not decide
the verdict: a ``deny`` or an ``ask`` of the old name (it goes inert, it silences
nothing), a provider profile that is not active today, a file that cannot be parsed.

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


VERBS = {"allow": "is granted", "deny": "is denied", "ask": "is asked for"}
WILDCARD_VERBS = {"allow": "grants", "deny": "denies", "ask": "asks for"}


def grant_findings(relpath, key, items, section="allow"):
    """``(findings, warnings)`` of one grant list (agents, commands, permissions).

    Only an ``allow`` entry makes something go quiet: a grant that dies with the old
    prefix takes the permission with it. A ``deny`` or an ``ask`` of the old name goes
    inert instead -- nothing is silenced, the entry simply stops applying -- so those
    are warnings. A name no server serves anymore is litter, not a loss: a warning too.
    """
    found = []
    warnings = []
    verb = VERBS.get(section, "is granted")
    for tool in rp.uncovered_old_tools(items):
        found.append("%s (%s): %s%s is %s, %s%s is not"
                     % (relpath, key, rp.OLD_PREFIX, tool, verb, rp.NEW_PREFIX_OF[tool], tool))
    for prefix, granted, total in rp.wildcard_gaps(items):
        if not granted:
            found.append("%s (%s): %s %s* and not %s*"
                         % (relpath, key, WILDCARD_VERBS.get(section, "grants"),
                            rp.OLD_PREFIX, prefix))
        else:
            found.append("%s (%s): %s %s* and only %d of the %d tools of %s*"
                         % (relpath, key, WILDCARD_VERBS.get(section, "grants"),
                            rp.OLD_PREFIX, granted, total, prefix))
    _old, new = rp.tool_grants(items)
    for prefix, tool in new:
        if tool not in rp.NEW_PREFIXES[prefix]:
            found.append("%s (%s): %s%s cannot resolve, %s is not a tool of that server"
                         % (relpath, key, prefix, tool, tool))
    for name in rp.dead_grants(items):
        warnings.append("%s (%s): %s %s, a name no server serves anymore"
                        % (relpath, key, WILDCARD_VERBS.get(section, "grants"), name))
    return found, warnings


def repo_findings(repo_root):
    """``(findings, warnings)`` over the grants of the repository agents and commands."""
    found = []
    warnings = []
    for relpath, key, items in rp.iter_grant_lists(repo_root):
        lines, notes = grant_findings(relpath, key, items)
        found.extend(lines)
        warnings.extend(notes)
    return found, warnings


def settings_findings(settings, label="settings.json"):
    """``(blocking, warnings)`` over the permissions and the hook matchers of one file."""
    blocking = []
    warnings = []
    permissions = settings.get("permissions") or {}
    for section in ("allow", "deny", "ask"):
        items = permissions.get(section) or []
        lines, notes = grant_findings(label, "permissions." + section, items, section)
        if section == "allow":
            blocking.extend(lines)
        else:
            warnings.extend(lines)
        warnings.extend(notes)
    hooks = settings.get("hooks") or {}
    for event in sorted(hooks):
        for entry in hooks.get(event) or []:
            if not isinstance(entry, dict):
                warnings.append("%s (hooks.%s): an entry is not an object, it is not read" % (label, event))
                continue
            matcher = entry.get("matcher")
            silent, error = rp.matcher_silent_tools(matcher)
            if error:
                blocking.append("%s (hooks.%s): %s" % (label, event, error))
                continue
            if not silent:
                continue
            first = silent[0]
            others = len(silent) - 1
            blocking.append("%s (hooks.%s): matcher %r does not fire on %s%s, the name the seat "
                            "will serve%s"
                            % (label, event, matcher, rp.NEW_PREFIX_OF[first], first,
                               "" if not others else " (nor on %d other RooSync tool(s))" % others))
    return blocking, warnings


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
    """``(status, content)`` of a settings file: ``absent``, ``unreadable`` or ``ok``.

    A file whose JSON is not an object holds no permission and no hook that can be read:
    it is ``unreadable``. A byte order mark, which Windows PowerShell 5.1 writes, is not.
    """
    if not os.path.isfile(path):
        return "absent", None
    try:
        with open(path, "rb") as handle:
            content = json.loads(handle.read().decode("utf-8-sig", "replace"))
    except (OSError, ValueError):
        return "unreadable", None
    return ("ok", content) if isinstance(content, dict) else ("unreadable", None)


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
    A hook with no command is not kept: a hook that runs nothing is not a survivor.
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
                if not isinstance(entry, dict):
                    continue
                matcher = entry.get("matcher")
                hits = [name for name in names if rp.matcher_fires_on(matcher, name)]
                if not hits:
                    continue
                scripts = " ".join(item.get("command", "") if isinstance(item, dict) else ""
                                   for item in entry.get("hooks") or [])
                tokens = scripts.replace("\\", "/").replace('"', " ").split()
                if not tokens:
                    # a hook with no command does nothing: it is not a survivor
                    continue
                script = os.path.basename(tokens[-1])
                # a hook that names RooSync tools outranks a catch-all; a PreToolUse one outranks the rest
                rank = (0 if rp.OLD_PREFIX in (matcher or "") else 1, 0 if event == "PreToolUse" else 1)
                where = " (%s)" % script if script else ""
                candidates.append((rank, "%s hooks.%s matcher=%r fires on %d RooSync tool(s), e.g. %s%s"
                                   % (label, event, matcher, len(hits), hits[0], where)))
    hook = min(candidates)[1] if candidates else None
    return agent, command, hook


def report(repo_root, settings_path, settings):
    """The readiness of a seat: the repository grants, the seat settings and the project ones.

    ``findings`` are what would go quiet; ``warnings`` are reported but do not decide the
    verdict: an entry of a provider profile that is not active today, a ``deny`` or an
    ``ask`` of the old name, a file that cannot be parsed.
    """
    findings, warnings = repo_findings(repo_root)
    seat_settings = [(os.path.basename(settings_path), settings)]
    blocking, notes = settings_findings(settings, os.path.basename(settings_path))
    findings.extend(blocking)
    warnings.extend(notes)
    active = os.path.abspath(settings_path)
    for path in seat_settings_paths(settings_path):
        if os.path.abspath(path) == active:
            continue
        label = os.path.basename(path)
        status, content = read_settings(path)
        if status == "absent":
            continue
        if status == "unreadable":
            warnings.append("%s: cannot be parsed, its grants could not be verified" % label)
            continue
        seat_settings.append((label, content))
        # a profile is swapped in place of settings.json: it is not active today, so it
        # does not decide the verdict -- but it goes live the day the seat uses it.
        blocking, notes = settings_findings(content, label)
        warnings.extend(blocking)
        warnings.extend(notes)
    project_settings = []
    for path in project_settings_paths(repo_root):
        label = os.path.relpath(path, str(repo_root)).replace("\\", "/")
        status, content = read_settings(path)
        if status == "absent":
            continue
        if status == "unreadable":
            warnings.append("%s: cannot be parsed, its grants could not be verified" % label)
            continue
        project_settings.append((label, content))
        blocking, notes = settings_findings(content, label)
        findings.extend(blocking)
        warnings.extend(notes)
    agent, command, hook = survivors(repo_root, seat_settings + project_settings)
    return {
        "repo_root": repo_root,
        "settings_path": settings_path,
        "ready": not findings,
        "findings": findings,
        "warnings": warnings,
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
    if result.get("warnings"):
        lines.append("## Warnings (%d, the verdict does not depend on them)" % len(result["warnings"]))
        lines.extend("  - " + line for line in result["warnings"])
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
    status, settings = read_settings(args.settings)
    if status == "unreadable":
        print("cannot read %s: not a JSON object" % args.settings, file=sys.stderr)
        return EXIT_NOT_READY
    if status == "absent":
        print("settings.json absent: %s (seat part skipped)" % args.settings, file=sys.stderr)
        settings = {}
    result = report(args.repo, args.settings, settings)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return EXIT_READY if result["ready"] else EXIT_NOT_READY


if __name__ == "__main__":
    sys.exit(main())
