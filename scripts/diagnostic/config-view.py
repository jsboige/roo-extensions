#!/usr/bin/env python3
r"""config-view.py — publish a masked per-machine config snapshot (#3833, step 4 / #603 case 17).

Each seat extracts, from the same local files the MachineConfigCollector reads
(``~/.claude.json`` top-level mcpServers, ``~/.claude/settings.json`` env /
permissions / top-level toggles), ONE small JSON snapshot written atomically to
``$ROOSYNC_SHARED_PATH/config-view/<machine>.json``. The aggregated reader
(config-view-fleet.py) turns those snapshots into the fleet config view and a
consensus drift verdict (#603 cases 17-18).

THE WHITELIST IS THE MASK. Only explicitly allow-listed keys are ever copied,
and a value additionally survives only if its key fails the secret-deny
pattern (KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL/HEADER/AUTH). ``ANTHROPIC_CUSTOM_HEADERS``
or any future ``*_API_KEY`` setting therefore cannot leak even if someone later
widens the whitelist by mistake: the deny pattern runs after it.

What is published (all non-secret by construction):

* ``mcpServers``      — sorted NAMES of the top-level ``~/.claude.json`` servers
* ``env``             — allow-listed settings env keys (model ids, compaction
  window, tool-search flag, timeouts...). ``ANTHROPIC_BASE_URL`` is published
  observe-only (reportable, never canon — #4347).
* ``permissions``     — ``mode`` + ``deny`` tool list (fleet-harmonized, #3657)
* ``model``, ``outputStyle``, ``effortLevel`` — top-level identity keys
* ``flags``           — disableBundledSkills / disableClaudeAiConnectors /
  disableRemoteControl / disableWorkflows / syncClaudeAiSkills /
  syncClaudeAiPlugins booleans
* ``hooks``           — the WIRED hooks of the seat, as (event, matcher, script
  basenames) — #6033 condition 6. NEVER the raw command: it carries local
  paths, and a seat may wire anything. A file NAME is not a value. Basenames
  are lower-cased (the deployer folds case); a matcher outside the tool-name
  pattern alphabet, or an event that is not an identifier, is not copied.
  A published name matches ``[\w.-]+`` — and so does EVERY segment of the
  path that carries it: a token whose directory holds anything else
  (``--cle=dossier/VALEUR.js``) is an argument with a value, not a script
  name: it is dropped, value and all. The word that follows a long option
  (``--cle VALEUR.js``) is that option's argument: dropped too.
  The key is ABSENT when ``settings.json`` could not be read: hooks not
  measured, never "no hook wired".

Not published: the raw hook commands (local paths, machine-specific noise),
``modelSettings`` (v2 candidate), anything under project entries of
``~/.claude.json``, every secret-bearing value. Absence of an allow-listed key
is published as absence (presence/absence IS drift signal: a seat missing
``ENABLE_TOOL_SEARCH`` has drifted exactly like one with a wrong value).

``--dry-run`` (default) prints the payload, writes nothing; ``--write``
overwrites the one state file atomically (tmp + os.replace, same pattern as
session-view.py). No dashboard append: quiet per-machine channel, per #3833.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import sys
import tempfile

DEFAULT_SUBDIR = "config-view"
# 1.1.0 (#6033): the ``hooks`` section joins the payload.
SCHEMA_VERSION = "1.1.0"

# --- the whitelist ---------------------------------------------------------
# Values are copied verbatim ONLY for these env keys (harmonization-canon
# adjacent surface, #3545: model ids, windows, flags, timeouts).
ENV_VALUE_WHITELIST = frozenset({
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_FABLE_MODEL",
    "ANTHROPIC_CUSTOM_MODEL_OPTION",
    "ANTHROPIC_BASE_URL",  # observe-only (reportable, never canon) — #4347
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
    "CLAUDE_CODE_MAX_CONTEXT_TOKENS",
    "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "ENABLE_TOOL_SEARCH",
})
# Any env key ENDING with one of these is also copied (timeouts are plain
# numbers; harmonization canon allows env.*_TIMEOUT).
ENV_SUFFIX_WHITELIST = ("_TIMEOUT", "_TIMEOUT_MS")

# Belt and braces: after the whitelist, a key matching this pattern is still
# dropped. A future whitelist widening that admits e.g. ANTHROPIC_CUSTOM_HEADERS
# or *_API_KEY stays inert.
SECRET_DENY_PATTERN = re.compile(
    r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|HEADER|AUTH", re.IGNORECASE
)

# Top-level settings booleans published under ``flags``.
FLAG_KEYS = (
    "disableBundledSkills",
    "disableClaudeAiConnectors",
    "disableRemoteControl",
    "disableWorkflows",
    "syncClaudeAiSkills",
    "syncClaudeAiPlugins",
)

# Top-level settings scalar identity keys published verbatim.
IDENTITY_KEYS = ("model", "outputStyle", "effortLevel")

# A hook command names the scripts it runs; only their FILE NAMES are
# published (#6033 condition 6). A token ending in one of these extensions is a
# script; its basename is its last path segment. Case-insensitive, and the
# basename is lower-cased: the deployer compares hook commands lower-cased
# (Ensure-FleetHooks, Get-CommandSignature), so a wired ``GUARD-X.JS`` is the
# same hook as ``guard-x.js`` — the reader must not report it missing.
SCRIPT_TOKEN_PATTERN = re.compile(
    r"[^\s\"']+\.(?:js|mjs|cjs|py|ps1|sh|cmd|bat)", re.IGNORECASE
)

# A published script name is a plain file name: letters, digits, ``_``, ``.``
# and ``-``. A token that ends in a script extension but carries anything else
# is an ARGUMENT with a value (``--cle=VALEUR.js``, ``--reporter=x.js,``), not
# a script name: publishing it would publish the value (review of #6038).
SCRIPT_NAME_PATTERN = re.compile(r"[\w.-]+")

# The SAME name check applies to EVERY segment of the path that carries the
# script: the basename alone cannot see the directory that holds the value
# (``--cle=dossier/VALEUR.js`` cuts to ``valeur.js``). A leading drive
# (``C:``) is the only segment allowed to leave the plain-name alphabet.
DRIVE_SEGMENT_PATTERN = re.compile(r"[A-Za-z]:")

# Un segment qui REFERENCES une valeur n'en est pas une : le placeholder du
# gabarit (``<<repo>>``) et une variable d'environnement (``$VAR``,
# ``${VAR}``). Le nom publie reste le DERNIER segment, qui doit etre un nom
# de fichier : une reference en debut de chemin ne publie rien.
REFERENCE_SEGMENT_PATTERN = re.compile(
    r"(?:<<[A-Za-z0-9_-]+>>|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*)"
)

# A long option takes the next word as its argument: in ``--cle VALEUR.js``
# the value is a file name too, and a file name is not a value to publish.
LONG_OPTION_PATTERN = re.compile(r"--[A-Za-z][A-Za-z0-9-]*")

# A hook EVENT is a plain identifier (PreToolUse, SessionStart...). Anything
# else is not a hook event a settings file carries; it is dropped rather than
# copied — an arbitrary key could carry a local path.
EVENT_NAME_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9]*")

# A MATCHER is a tool-name pattern (Bash, Write|Edit, Agent|Task, mcp__.*). It
# is display-only (never judged); one that leaves that alphabet (a path, a
# sentence) is published as the fixed placeholder — the value never leaves.
MATCHER_PATTERN = re.compile(r"[A-Za-z0-9_|.*^$: -]+")
MATCHER_OTHER = "<other>"


def _command_words(command):
    """The words of a command: whitespace separates, quotes group."""
    words = []
    current = []
    quote = None
    for char in command:
        if quote:
            current.append(char)
            if char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
            current.append(char)
            continue
        if char.isspace():
            if current:
                words.append("".join(current))
                current = []
            continue
        current.append(char)
    if current:
        words.append("".join(current))
    return words


def _unquoted(word):
    """The word without its surrounding quotes."""
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'":
        return word[1:-1]
    return word


def _plain_basename(token):
    """The lower-cased file name of a script token, or ``None``.

    EVERY segment of the token must be a plain name: the basename alone
    cannot tell ``--cle=dossier/VALEUR.js`` (an argument with a value) from
    ``scripts/hooks/guard-x.js`` (a script). A leading drive (``C:``) and a
    REFERENCE segment (``<<repo>>``, ``$VAR``) are allowed — neither is a
    value.
    """
    parts = token.replace("\\", "/").split("/")
    for index, part in enumerate(parts):
        if index == 0 and DRIVE_SEGMENT_PATTERN.fullmatch(part):
            continue
        if REFERENCE_SEGMENT_PATTERN.fullmatch(part):
            continue
        if not SCRIPT_NAME_PATTERN.fullmatch(part):
            return None
    basename = parts[-1].lower()
    return basename or None


def _script_basenames(command):
    """The basenames of the scripts a hook command runs. Never the command.

    A hook command carries the local path of its script — and, in principle,
    whatever a seat wired. Only the file names leave the seat, lower-cased
    (the deployer's own comparison folds case) — and only those that ARE file
    names: a token like ``--cle=VALEUR.js`` is an argument with a value, and
    its value never leaves the seat. The word that follows a long option is
    that option's argument: it never leaves the seat either.
    """
    names = set()
    words = _command_words(command)
    for index, word in enumerate(words):
        if index and LONG_OPTION_PATTERN.fullmatch(_unquoted(words[index - 1])):
            continue
        for token in SCRIPT_TOKEN_PATTERN.findall(word):
            basename = _plain_basename(token)
            if basename:
                names.add(basename)
    return sorted(names)


def _as_list(value):
    """The deployer wraps both hook levels in ``@(...)``: a lone object is
    one entry, not a malformed section. Anything else non-list is empty."""
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return value
    return []


def _collect_hooks(settings):
    """The wired hooks of a seat: (event, matcher, script basenames).

    The template's ``__hooks_semantics__`` note is not a hook list and is
    skipped. A hook whose command names no script (a prompt, an http call) is
    published with an empty script list — the absence is the signal.
    """
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return []
    entries = []
    for event, matchers in sorted(hooks.items()):
        if (not isinstance(event, str) or event.startswith("__")
                or not EVENT_NAME_PATTERN.fullmatch(event)):
            continue
        for item in _as_list(matchers):
            if not isinstance(item, dict):
                continue
            matcher = item.get("matcher")
            if not isinstance(matcher, str) or matcher == "*":
                # "*", "" and an omitted matcher all mean "every tool" (the
                # deployer's own reading): one spelling is published.
                matcher = ""
            elif not MATCHER_PATTERN.fullmatch(matcher):
                matcher = MATCHER_OTHER
            scripts = set()
            for hook in _as_list(item.get("hooks")):
                if not isinstance(hook, dict):
                    continue
                command = hook.get("command")
                if isinstance(command, str):
                    scripts.update(_script_basenames(command))
            entries.append({
                "event": event,
                "matcher": matcher,
                "scripts": sorted(scripts),
            })
    return entries


def _env_key_allowed(key):
    if not isinstance(key, str) or not key:
        return False
    whitelisted = key in ENV_VALUE_WHITELIST or key.endswith(ENV_SUFFIX_WHITELIST)
    return whitelisted and not SECRET_DENY_PATTERN.search(key)


def collect_config(claude_json_path, settings_path):
    """Read the two local files and build the masked ``config`` payload.
    Missing files yield empty sections (an absence the fleet reader can see),
    never an error: a seat without ~/.claude.json still publishes its state."""
    config = {
        "mcpServers": [],
        "env": {},
        "permissions": {},
        "flags": {},
    }
    for key in IDENTITY_KEYS:
        config[key] = None

    try:
        with open(claude_json_path, "r", encoding="utf-8-sig") as handle:
            claude_json = json.load(handle)
        if isinstance(claude_json, dict):
            servers = claude_json.get("mcpServers")
            if isinstance(servers, dict):
                config["mcpServers"] = sorted(
                    str(name) for name in servers.keys()
                )
    except (OSError, ValueError):
        pass  # absent or unreadable: publish the absence

    try:
        with open(settings_path, "r", encoding="utf-8-sig") as handle:
            settings = json.load(handle)
    except (OSError, ValueError):
        settings = None
    if isinstance(settings, dict):
        env = settings.get("env")
        if isinstance(env, dict):
            for key, value in env.items():
                if _env_key_allowed(key) and isinstance(value, (str, int, float, bool)):
                    config["env"][key] = value
        permissions = settings.get("permissions")
        if isinstance(permissions, dict):
            mode = permissions.get("mode")
            if isinstance(mode, str):
                config["permissions"]["mode"] = mode
            deny = permissions.get("deny")
            if isinstance(deny, list):
                config["permissions"]["deny"] = sorted(
                    str(item) for item in deny if isinstance(item, (str, int))
                )
        for key in IDENTITY_KEYS:
            value = settings.get(key)
            if isinstance(value, str):
                config[key] = value
        for key in FLAG_KEYS:
            value = settings.get(key)
            if isinstance(value, bool):
                config["flags"][key] = value
        # Published only when settings.json was READ: an unreadable file
        # leaves the key absent, and the reader reports the hooks NOT
        # MEASURED instead of claiming every canonical hook missing.
        config["hooks"] = _collect_hooks(settings)
    return config


def build_payload(machine, config, now_iso):
    return {
        "machine": machine,
        "generatedAt": now_iso,
        "schemaVersion": SCHEMA_VERSION,
        "config": config,
    }


def write_state_file(shared_path, subdir, machine, payload):
    """Atomically overwrite ``<shared_path>/<subdir>/<machine>.json``.
    Returns the written path."""
    target_dir = os.path.join(shared_path, subdir)
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, f"{machine}.json")
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".config-view-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp_path, target)  # atomic on the same volume
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return target


def build_parser():
    parser = argparse.ArgumentParser(
        prog="config-view.py",
        description=(
            "Publish a masked per-machine config snapshot (mcp server names, "
            "allow-listed settings env keys, permissions, identity keys, "
            "feature flags, wired hooks as event / matcher / script names) "
            "to $ROOSYNC_SHARED_PATH/%s/<machine>.json. "
            "The whitelist is the mask: no secret-bearing value is ever "
            "copied, and a secret-deny pattern runs after the whitelist." % DEFAULT_SUBDIR
        ),
        epilog="Default mode without --dry-run/--write is dry-run: print only.",
    )
    parser.add_argument("--claude-json",
                        default=os.path.expanduser("~/.claude.json"),
                        help="Claude Code config (default: ~/.claude.json)")
    parser.add_argument("--settings",
                        default=os.path.expanduser("~/.claude/settings.json"),
                        help="Claude Code settings (default: ~/.claude/settings.json)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the payload, write nothing (default behaviour)")
    parser.add_argument("--write", action="store_true",
                        help="overwrite the per-machine state file under the shared path")
    parser.add_argument("--shared-path",
                        default=os.environ.get("ROOSYNC_SHARED_PATH"),
                        help="shared state root (default: $ROOSYNC_SHARED_PATH)")
    parser.add_argument("--subdir", default=DEFAULT_SUBDIR,
                        help="subfolder under the shared path (default: %(default)s)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.dry_run and args.write:
        parser.error("--dry-run and --write are mutually exclusive")
    if not args.dry_run and not args.write:
        args.dry_run = True  # default: print only

    if args.write and not args.shared_path:
        print("error: --write requires --shared-path or $ROOSYNC_SHARED_PATH", file=sys.stderr)
        return 1

    machine = os.environ.get("COMPUTERNAME",
                             socket.gethostname() or "unknown").lower()
    config = collect_config(args.claude_json, args.settings)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    payload = build_payload(machine, config, now_iso)

    print(json.dumps(payload, indent=2, ensure_ascii=False))

    if args.write:
        target = write_state_file(args.shared_path, args.subdir, machine, payload)
        print(f"wrote {target}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
