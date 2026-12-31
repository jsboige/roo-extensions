#!/usr/bin/env python3
"""
count-gh-auth-switches.py — Count `gh auth switch|login|logout` commands and classify
`gh auth token` reads in Claude Code session transcripts: the before/after instrument of
the per-process pinned gh identity (#5533).

Issue #5533: all the sessions of one seat share a single active `gh` account (hosts.yml),
so every `gh auth switch` changes it for the other lanes of the seat, and `git` follows
(`credential.https://github.com.helper` = `gh auth git-credential`). Measured by
myia-ai-01:Maintenance on 19/12: 253 `gh auth switch/login/logout` commands over 24 h.
The remedy pins the identity per process (GH_TOKEN set for one process;
`scripts/github/gh-as.sh`, `scripts/github/gh-as.ps1`) instead of switching the seat.
Closure criterion 3 of the issue -- no switch from the migrated lanes over 24 h, "releve
par la methode de Maintenance" -- is this method, made repeatable.

What it reads: shell tool_use blocks (Bash, PowerShell) under
~/.claude/projects/**/*.jsonl, deduplicated by tool_use id (a resumed session re-appends
its prior blocks verbatim).

What it prints: counts and classes, plus project / session / line / timestamp per finding.
NEVER a command text, an account name or anything else cut from a transcript -- a
transcript can legitimately hold a secret that was echoed in its context, so the organ
carries none of it to an output that can be pasted on a dashboard.

An occurrence is an INVOCATION when `gh` sits at a command position (start of a segment,
after `&&`, `;`, `|`, a newline, `$(`, `bash -c '`, `& "C:\\...\\gh.exe"` ...), else a
MENTION (documentation written through a heredoc, a commit message, an echo, a search
pattern). A separator inside a quoted string starts nothing (`grep -E "a|gh auth switch"`
is a mention); `$(` and a backtick still run inside `"..."`, and a string that an envelope
evaluates as a command list (`bash -c 'a && gh auth switch'`) is read as one.

Token reads (`gh auth token`) that execute get an exposure class:
    pinned  — captured for one process: `GH_TOKEN=$(gh auth token -u X) gh ...`,
              `export GH_TOKEN=$(...)`, `$tok = gh auth token ...`, `$env:X = ...`
    piped   — stdout goes to a pipe that does not write the token, or to /dev/null or $null
    argv    — substituted into the argument list of another command
              (`curl -H "Authorization: token $(gh auth token)"`): a command
              substitution, as the issue allows; reported, not a finding
    echo    — displayed or written: echo/printf/Write-Host, `| tee`, `>` to a file
    heredoc — substituted inside an unquoted heredoc body (ends in a file, a body)
    bare    — `gh auth token` is the command: the token reaches the tool result, i.e.
              the transcript

Invocation envelopes recognised statically (`_WRAPPER_RE`): sudo/doas/command/exec/nohup/
time/timeout, env, `sh -c`, `pwsh -Command`, eval, `ssh host …`, `docker exec …`,
xargs, `&`/`!`, leading `if`/`then`. Out of reach of a static classifier, and therefore
limits (never read as proof of absence): indirection through a script file (`bash x.sh`
that runs a switch inside), an interpreter one-liner (`python -c "subprocess.run([...])"`),
a variable holding `gh auth`. The organ only measures `gh auth …` occurrences; an
exposure through `echo "$GH_TOKEN"` / `printenv` / `env` is another class, not counted.
An unreadable file or an unparsable line that mentions tool_use makes the verdict
`incomplete` (exit 3): the count is then a lower bound, never `clean`.

Usage:
    python count-gh-auth-switches.py                          # last 24 h of ~/.claude/projects
    python count-gh-auth-switches.py --since-hours 168        # last 7 days
    python count-gh-auth-switches.py --since-hours 0          # whole history
    python count-gh-auth-switches.py --project roo-extensions # one workspace (substring)
    python count-gh-auth-switches.py --root <dir>             # another projects root
    python count-gh-auth-switches.py --file <session.jsonl>   # one session
    python count-gh-auth-switches.py --json                   # machine-readable output
    python count-gh-auth-switches.py --selftest               # synthetic fixture validation

Exit codes: 0 = no finding, 2 = findings (a switch/login/logout invocation, or a token
read exposed as echo/heredoc/bare), 3 = incomplete (a file or a tool_use line could not
be read; the count is a lower bound), 1 = error.
"""

import argparse
import io
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_FINDINGS = 2
EXIT_INCOMPLETE = 3

DEFAULT_TOOLS = ("Bash", "PowerShell")
COMMAND_KEYS = ("command", "script", "cmd")
MUTATING = ("switch", "login", "logout")
KINDS = ("switch", "login", "logout", "token", "other")
TOKEN_CLASSES = ("pinned", "piped", "argv", "echo", "heredoc", "bare")
UNSAFE_TOKEN_CLASSES = ("echo", "heredoc", "bare")
DISCARDED = ("/dev/null", "$null", "nul")
ECHO_COMMANDS = ("echo", "printf", "write-host", "write-output", "write-debug",
                 "write-verbose", "add-content", "set-content", "out-file", "tee",
                 "tee-object")

GH_AUTH_RE = re.compile(r"(?<![\w.\-])gh(?:\.exe|\.cmd)?[\"']?(?:\s+--?[\w-]+(?:\s+\S+)?)*"
                        r"\s+auth\s+([A-Za-z]+)")
GH_AS_RE = re.compile(r"(?<![\w.\-])gh-as\.(?:sh|ps1)(?![\w.\-])")
_LEAD_RE = re.compile(r"^[\s\"'`]+")
# Envelopes whose operand is a command list: the string that follows them runs, with
# the separators it carries (`bash -c 'a && gh auth switch'`). Any other quoted string
# is data, and a separator inside it starts nothing (`grep -E "a|gh auth switch"`).
_COMMAND_LIST_ENVELOPES = "|".join((
    r"(?:ba|z|da|k)?sh(?:\.exe)?(?:\s+-{1,2}[\w-]+(?:\s+(?!-)[\w./\\-]+)?)*\s+-\w*c\w*",
    r"(?:pwsh|powershell)(?:\.exe)?(?:\s+-{1,2}[\w-]+(?:\s+(?!-)[\w.]+)?)*"
    r"\s+-(?:Command|EncodedCommand|c|e)",
    r"ssh(?:\s+-{1,2}[\w-]+(?:\s+\S+)?)*\s+\S+",                  # ssh [options] host
    r"docker(?:\s+-{1,2}[\w-]+(?:\s+\S+)?)*\s+exec"
    r"(?:\s+-{1,2}\S+(?:\s+\S+)?)*\s+\S+",                        # docker exec [options] c
    r"cmd(?:\.exe)?\s+/[ck]",
    r"(?:invoke-expression|iex)",
    r"(?:eval|call)",
))
_ENVELOPE_OPERAND_RE = re.compile(r"(?:%s)\s+$" % _COMMAND_LIST_ENVELOPES, re.IGNORECASE)
_WRAPPER_RE = re.compile(
    r"""^(?:
        (?:(?:sudo|doas|command|exec|nohup|time|then|do|else|elif|if|while|until)\s+
           |timeout\s+\S+\s+
           |[&!]\s*)
      | env(?:\s+-{1,2}[\w-]+(?:\s+[\w./\\-]+)?)*\s+
      | (?:%(envelopes)s)\s+
      | xargs(?:\s+-{1,2}[\w-]+(?:\s+\S+)?)*\s+
    )""" % {"envelopes": _COMMAND_LIST_ENVELOPES},
    re.IGNORECASE | re.VERBOSE)
_ASSIGNMENTS_ONLY_RE = re.compile(
    r"^\s*(?:(?:export|local|declare\s+-\w+|readonly)\s+)?"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s\"']*)\s+)*$")
_ASSIGN_OPEN_RE = re.compile(
    r"^\s*(?:(?:export|local|declare\s+-\w+|readonly)\s+)?"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s\"']*)\s+)*"
    r"[A-Za-z_][A-Za-z0-9_]*=[\"']?$")
_PS_ASSIGN_RE = re.compile(r"^\$(?:env:)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*[\"']?$")
_STDOUT_REDIRECT_RE = re.compile(r"(?<![\d<>])>{1,2}(?![&=>])")
_HEREDOC_OPEN_RE = re.compile(
    r"(?<!<)<<(?!<)(-?)\s*(?:(['\"])([^'\"\s]+)\2|([A-Za-z_][A-Za-z0-9_]*))")
_SHELL_CMD_RE = re.compile(
    r"(?:^|[;&|(\s])(?:[\w./\\\-]*[/\\])?(?:bash|sh|zsh|dash|ksh|pwsh|powershell)"
    r"(?:\.exe)?(?=[\s\"']|$)",
    re.IGNORECASE)


def parse_ts(value):
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def command_of(block):
    """Extract the command string from a shell tool_use input, whichever key it uses."""
    payload = block.get("input")
    if not isinstance(payload, dict):
        return None
    for key in COMMAND_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def normalize_project(name):
    """Workspace key of a project directory: a worktree of a workspace folds back into
    it (`<workspace>--claude-worktrees-<wt>`), the key is case-folded (`D:\\Dev` and
    `d:\\Dev` are two spellings of one checkout)."""
    cut = re.search(r"--claude-worktrees-", name, re.IGNORECASE)
    base = name[:cut.start()] if cut else name
    return base.lower()


def heredoc_spans(command):
    """(start, end, kind) of every heredoc body, kind in:
    "shell"   — a shell is fed the heredoc: its body IS a command list, whatever the
                delimiter quoting (`bash <<'EOF'` ... `EOF`);
    "expand"  — unquoted delimiter: the body is data, but `$(...)` inside it is evaluated;
    "literal" — quoted delimiter: the body is data, nothing executes."""
    if "<<" not in command:
        return []
    spans, openers = [], []
    body_kind, terminator, body_start = None, None, 0
    pos = 0
    for line in command.splitlines(keepends=True):
        start, end = pos, pos + len(line)
        pos = end
        text = line.rstrip("\r\n")
        if body_kind is not None:
            if text.strip() == terminator:
                spans.append((body_start, end, body_kind))
                body_kind = None
                if openers:
                    terminator, body_kind = openers.pop(0)
                    body_start = end
            continue
        for match in _HEREDOC_OPEN_RE.finditer(text):
            quoted = match.group(2) is not None
            delim = match.group(3) or match.group(4)
            shell = bool(_SHELL_CMD_RE.search(text[:match.start()]))
            openers.append((delim, "shell" if shell else ("literal" if quoted else "expand")))
        if openers and "\n" in line:
            terminator, body_kind = openers.pop(0)
            body_start = end
    if body_kind is not None:
        spans.append((body_start, len(command), body_kind))
    return spans


def _strip_wrappers(text):
    """Remove what can stand between a segment start and its command word: whitespace,
    quotes, `sudo`/`env`/`bash -c '`/`powershell -Command "`/`&`, a leading `if`/`then`.
    What remains starts at the command word."""
    while True:
        stripped = _LEAD_RE.sub("", text)
        match = _WRAPPER_RE.match(stripped)
        if not match:
            return stripped
        text = stripped[match.end():]


def _scan(text):
    """(points, enclosing). `points`: (index, token) of every separator that is active
    where it stands, i.e. every point where a new command can start. Inside '...'
    nothing is active; inside "..." only `$(` and a backtick (`"a $(gh auth token) b"`
    runs, `"a|b"` does not); `$(` and `(` open a command list of their own, closed by
    the matching `)`. A quoted string that an envelope evaluates as a command list
    (`bash -c '...'`, `eval "..."`) is read as one, whatever its quotes. A comment (`#`
    to end of line, `<# ... #>`) is skipped: an apostrophe in it opens nothing.
    `enclosing`: (quote, index) of the data string still open at the end of `text`."""
    points = []
    stack = [("list", None, None)]
    bodies = {start: end for start, end, kind in heredoc_spans(text) if kind != "shell"}
    i, size = 0, len(text)
    while i < size:
        if i in bodies:
            end = bodies[i]
            if text[end - 1:end] == "\n":
                points.append((end - 1, "\n"))
            i = end
            continue
        kind, quote, qopen = stack[-1]
        char = text[i]
        if kind == "data":
            if char == quote:
                stack.pop()
            elif char == "\\" and quote == '"' and text[i + 1:i + 2] in ('`', '$', '"', '\\', '\n'):
                i += 1                            # Bash double-quoted escapes
            elif char == "`" and quote == '"':
                points.append((i, char))
            elif char == "$" and text.startswith("$(", i):
                points.append((i, "$("))
                stack.append(("list", None, None))
                i += 1
        elif char == "#" and (i == 0 or text[i - 1] in " \t\n;|&()"):
            newline = text.find("\n", i)
            if newline < 0:
                break
            i = newline
            continue                              # the newline itself stays a separator
        elif text.startswith("<#", i):
            end = text.find("#>", i + 2)
            if end < 0:
                break
            points.append((end, "#>"))            # opaque: what follows `#>` starts fresh
            i = end + 2
            continue
        elif char == "\\" and text[i + 1:i + 2] in ("'", '"', "\\"):
            i += 1                                # escaped quote outside a data string
        elif char in "'\"":
            if kind == "operand" and char == quote:
                stack.pop()
            elif _ENVELOPE_OPERAND_RE.search(text[:i]):
                stack.append(("operand", char, i))
            else:
                stack.append(("data", char, i))
        elif char == "$" and text.startswith("$(", i):
            points.append((i, "$("))
            stack.append(("list", None, None))
            i += 1
        elif char == "(":
            points.append((i, char))
            stack.append(("list", None, None))
        elif char == ")":
            points.append((i, char))
            if len(stack) > 1 and stack[-1][0] == "list":
                stack.pop()
        elif text.startswith("&&", i) or text.startswith("||", i):
            points.append((i, text[i:i + 2]))
            i += 1
        elif char in ";|\n{}`":
            points.append((i, char))
        i += 1
    kind, quote, qopen = stack[-1]
    return points, ((quote, qopen) if kind == "data" else None)


def _split_points(text):
    return _scan(text)[0]


def _segment(command, start):
    """Raw text of the segment that holds position `start` (from its separator to it)."""
    points = _split_points(command[:start])
    if not points:
        return command[:start]
    return command[points[-1][0] + len(points[-1][1]):start]


def _is_invocation(command, start):
    """True when the `gh` at `start` sits at a command position."""
    points, enclosing = _scan(command[:start])
    seg = _strip_wrappers(
        command[points[-1][0] + len(points[-1][1]):start] if points else command[:start])
    if not seg:
        return True
    if _ASSIGNMENTS_ONLY_RE.match(seg) or _PS_ASSIGN_RE.match(seg):
        return True
    if not seg.endswith(("/", "\\")):
        return False
    # `/usr/bin/gh`, `& "C:\...\`gh.exe"`: the occurrence is the tail of the command
    # word's path -- unless the slash is inside an argument string
    # (`grep -E "src/gh auth switch"`), i.e. the string does not open a command.
    return enclosing is None or not _strip_wrappers(command[:enclosing[1]])


def _substitution_open(command, start):
    """Position of the innermost `$( ` still open at `start` (the `$`), else of the
    innermost odd backtick, else None."""
    stack = []
    for index in range(start):
        char = command[index]
        if char == "(":
            stack.append(index)
        elif char == ")" and stack:
            stack.pop()
    for position in reversed(stack):
        if position > 0 and command[position - 1] == "$":
            return position - 1
    ticks = [m.start() for m in re.finditer("`", command[:start])]
    return ticks[-1] if len(ticks) % 2 == 1 else None


def _first_word(text):
    return text.split(None, 1)[0].strip("\"'").lower() if text.strip() else ""


def _direct_exposure(command, end):
    """The read is the command: what collects its stdout -- a pipe, a redirect, nothing.

    A pipe whose target writes or displays the stream (`| tee file`, `| Out-File x`,
    `| Set-Content x`, any stage of the pipeline) is an echo exposure: the token lands
    on disk or in the transcript. A pipe to /dev/null or $null is piped like a redirect.
    """
    rest = command[end:]
    points = _split_points(rest)
    if points and points[0][1] == "|":
        stage = rest[points[0][0] + 1:]
        while True:
            cuts = _split_points(stage)
            piece = stage[:cuts[0][0]] if cuts else stage
            if _first_word(_strip_wrappers(piece)) in ECHO_COMMANDS:
                return "echo"
            if cuts and cuts[0][1] == "|":
                stage = stage[cuts[0][0] + 1:]
                continue
            break
        return "piped"
    tail = rest[:points[0][0]] if points else rest
    redirect = _STDOUT_REDIRECT_RE.search(tail)
    if redirect:
        target = tail[redirect.end():].strip().strip("\"'").lower()
        return "piped" if target in DISCARDED else "echo"
    return "bare"


def _token_exposure(command, match, invocation):
    """Exposure class of one executed `gh auth token` read, None when it does not
    execute (text in a quoted string, a body, a message)."""
    start = match.start()
    raw_seg = _segment(command, start)
    if not invocation:
        if _substitution_open(command, start) is None:
            return None
    seg = _strip_wrappers(raw_seg)
    if seg:
        if _first_word(seg) in ECHO_COMMANDS:
            return "echo"
        if _ASSIGN_OPEN_RE.match(seg) or _PS_ASSIGN_RE.match(seg):
            return "pinned"
        return "argv"
    seg_start = start - len(raw_seg)
    if seg_start > 0 and command[seg_start - 1] == "(":
        # the read opens just after `$(` or `@(` (capture), or after a plain `(`
        for skip in (2, 1):
            if skip == 2 and (seg_start < 2 or command[seg_start - 2] not in "$@"):
                continue
            head = _strip_wrappers(_segment(command, seg_start - skip))
            if _ASSIGN_OPEN_RE.match(head) or _PS_ASSIGN_RE.match(head):
                return "pinned"
            if skip == 2:
                return "echo" if _first_word(head) in ECHO_COMMANDS else "argv"
            break
    return _direct_exposure(command, match.end())


def analyze_command(command, tool="Bash"):
    """Every `gh auth <sub>` occurrence of one shell command -> list of dicts
    {sub, invocation, exposure}; exposure is set for executed token reads only."""
    if "auth" not in command.lower():
        return []
    if (tool or "").lower() == "powershell":
        # a backslash escapes nothing in PowerShell: `"C:\dir\"` is a complete string
        command = re.sub(r"\\(?=['\"`$\\])", "/", command)
    spans = heredoc_spans(command)
    out = []
    for match in GH_AUTH_RE.finditer(command):
        sub = match.group(1).lower()
        heredoc = next((kind for s, e, kind in spans if s <= match.start() < e), None)
        invocation, exposure = False, None
        if heredoc == "literal":
            pass                                   # data: nothing executes
        elif heredoc == "expand":
            if sub == "token":                     # `$(gh auth token ...)` inside a body
                invocation, exposure = True, "heredoc"
        else:                                      # no heredoc, or a heredoc fed to a shell
            invocation = _is_invocation(command, match.start())
            if sub == "token":
                exposure = _token_exposure(command, match, invocation)
        out.append({"sub": sub, "invocation": invocation, "exposure": exposure})
    return out


def scan_file(path, tools, since_dt=None, seen_ids=None):
    """Scan one session JSONL. Returns (records, stats): a record per in-window shell
    command that carries at least one `gh auth` occurrence or a `gh-as` call."""
    tools_lower = {t.lower() for t in tools}
    own_ids = seen_ids is None
    if own_ids:
        seen_ids = set()
    records = []
    stats = {"tool_use_lines": 0, "commands": 0, "duplicates": 0, "no_ts": 0,
             "unparseable_lines": 0}
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            if '"tool_use"' not in line:
                continue
            stats["tool_use_lines"] += 1
            try:
                entry = json.loads(line)
            except ValueError:
                stats["unparseable_lines"] += 1
                continue
            if not isinstance(entry, dict):
                continue
            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if (not isinstance(block, dict) or block.get("type") != "tool_use"
                        or not block.get("id")):
                    continue
                if (block.get("name") or "").lower() not in tools_lower:
                    continue
                command = command_of(block)
                if not command:
                    continue
                tid = block["id"]
                if tid in seen_ids:
                    stats["duplicates"] += 1
                    continue
                seen_ids.add(tid)
                ts = entry.get("timestamp")
                stamp = parse_ts(ts)
                if since_dt is not None and (stamp is None or stamp < since_dt):
                    if stamp is None:
                        stats["no_ts"] += 1
                    continue
                stats["commands"] += 1
                occurrences = analyze_command(command, block.get("name")) if "gh" in command.lower() else []
                uses_gh_as = "gh-as." in command and bool(GH_AS_RE.search(command))
                if not occurrences and not uses_gh_as:
                    continue
                records.append({
                    "tool_use_id": tid,
                    "line": lineno,
                    "ts": ts if isinstance(ts, str) else None,
                    "day": ts[:10] if isinstance(ts, str) and ts else "",
                    "tool": block.get("name"),
                    "occurrences": occurrences,
                    "gh_as": uses_gh_as,
                })
    return records, stats


def scan_target(target, tools, since_hours=None, project=None, as_json=False, top=None):
    """target: file or directory. Returns (report, findings)."""
    if target.is_file():
        paths, root = [target], target.parent
    else:
        paths, root = sorted(target.rglob("*.jsonl")), target
    since_dt = None
    if since_hours:
        since_dt = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    needle = project.lower() if project else None

    report = {
        "root": str(root), "files": 0, "tool_use_lines": 0, "commands": 0,
        "duplicates": 0, "no_ts": 0, "commands_with_gh_auth": 0,
        "commands_with_switch": 0, "commands_with_mutating": 0, "gh_as_commands": 0,
        "unreadable_files": 0, "unparseable_lines": 0,
        "by_kind": {kind: 0 for kind in KINDS},
        "invocations": {kind: 0 for kind in KINDS},
        "token_reads": {name: 0 for name in TOKEN_CLASSES},
        "by_project": {}, "by_day": {},
    }
    findings = []
    seen_ids = set()
    started = time.monotonic()

    for path in paths:
        name = path.relative_to(root).parts[0] if len(path.relative_to(root).parts) > 1 \
            else path.parent.name
        if needle and needle not in normalize_project(name):
            continue
        try:
            records, stats = scan_file(path, tools, since_dt, seen_ids)
        except OSError as err:
            report["unreadable_files"] += 1
            print("ERROR reading %s: %s" % (path, err), file=sys.stderr)
            continue
        report["files"] += 1
        for key in ("tool_use_lines", "commands", "duplicates", "no_ts",
                    "unparseable_lines"):
            report[key] += stats[key]
        key = normalize_project(name)
        bucket = report["by_project"].setdefault(
            key, {"switch": 0, "login": 0, "logout": 0, "token_reads": 0, "gh_as": 0})
        for record in records:
            subs = [occ["sub"] for occ in record["occurrences"]]
            if subs:
                report["commands_with_gh_auth"] += 1
            if record["gh_as"]:
                report["gh_as_commands"] += 1
                bucket["gh_as"] += 1
            switched = False
            for occ in record["occurrences"]:
                sub = occ["sub"]
                report["by_kind"][sub if sub in KINDS else "other"] += 1
                if occ["invocation"]:
                    report["invocations"][sub if sub in KINDS else "other"] += 1
                day = report["by_day"].setdefault(
                    record["day"], {"switch": 0, "login": 0, "logout": 0})
                if sub == "token" and occ["exposure"]:
                    report["token_reads"][occ["exposure"]] += 1
                    bucket["token_reads"] += 1
                if sub in MUTATING and occ["invocation"]:
                    bucket[sub] += 1
                    day[sub] += 1
                    switched = switched or sub == "switch"
                    findings.append({
                        "kind": sub, "exposure": None, "ts": record["ts"],
                        "day": record["day"], "project": key, "session": path.stem,
                        "line": record["line"], "tool": record["tool"]})
                elif (sub == "token" and occ["exposure"] in UNSAFE_TOKEN_CLASSES):
                    findings.append({
                        "kind": "token", "exposure": occ["exposure"], "ts": record["ts"],
                        "day": record["day"], "project": key, "session": path.stem,
                        "line": record["line"], "tool": record["tool"]})
            if switched:
                report["commands_with_switch"] += 1
            if any(sub in MUTATING and occ["invocation"]
                   for sub, occ in zip(subs, record["occurrences"])):
                report["commands_with_mutating"] += 1

    findings.sort(key=lambda f: (f["ts"] or "", f["session"], f["line"]), reverse=True)
    report["findings"] = len(findings)
    report["mentions"] = sum(report["by_kind"].values()) - sum(report["invocations"].values())
    report["incomplete"] = bool(report["unreadable_files"] or report["unparseable_lines"])
    report["elapsed_s"] = round(time.monotonic() - started, 1)
    report["since_hours"] = since_hours if since_dt else None
    report["since"] = since_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if since_dt else None
    if not as_json:
        for finding in findings[:top]:
            print("  %s  %-7s %-8s %-40s session=%s line=%s" % (
                finding["ts"] or "-", finding["kind"],
                finding["exposure"] or "-", finding["project"], finding["session"][:8],
                finding["line"]))
    return report, findings[:top] if as_json else findings


def selftest():
    """Synthetic fixtures pin the classifier, the dedupe, the time window and the exit
    contract. Every assertion is a behaviour a seat reads in the report."""
    from contextlib import redirect_stderr, redirect_stdout
    # -- classifier ---------------------------------------------------------
    def subs(command):
        return [(o["sub"], o["invocation"], o["exposure"]) for o in analyze_command(command)]

    guarded = ('gh auth switch --user someone >/dev/null 2>&1; '
               '[ "$(gh api user --jq .login)" = "someone" ] && gh issue comment 1')
    assert subs(guarded) == [("switch", True, None)], subs(guarded)
    assert subs('cd "/d/x" && gh auth switch --user a && gh pr create') == \
        [("switch", True, None)]
    assert subs('bash -c \'gh auth switch --user a && gh auth login\'') == \
        [("switch", True, None), ("login", True, None)]
    assert subs('& "C:\\Program Files\\GitHub CLI\\gh.exe" auth switch --user a') == \
        [("switch", True, None)]
    assert subs('if ! gh auth login --with-token; then echo ko; fi') == \
        [("login", True, None)]
    # mentions: documentation, messages, a quoted heredoc body
    assert subs('echo "gh auth switch --user a is forbidden"') == [("switch", False, None)]
    assert subs("git commit -m 'docs: drop gh auth switch'") == [("switch", False, None)]
    assert subs("gh pr create --body \"$(cat <<'EOF'\nrun gh auth switch --user a\nEOF\n)\"") \
        == [("switch", False, None)]
    assert subs("python - <<'PY'\nprint('gh auth token')\nPY") == [("token", False, None)]
    # a heredoc fed to a shell is a command list
    assert subs("bash <<'EOF'\ngh auth switch --user a\nEOF") == [("switch", True, None)]
    # other subcommands are counted, never findings
    assert subs("gh auth status") == [("status", True, None)]
    # token reads: exposure classes
    pinned = [
        'GH_TOKEN=$(gh auth token --user a) gh api user',
        'export GH_TOKEN=$(gh auth token --user a --hostname github.com) && curl -s x',
        'GH_TOKEN="$(gh auth token -u a 2>/dev/null)" gh api repos/o/r',
        'token="$(env -u GH_TOKEN gh auth token --user "$a" 2>/dev/null)"',
        '$tok = gh auth token --user a',
        '$lines = @(& gh auth token --user $a 2>$null)',
        '$env:GH_TOKEN = gh auth token --user a',
        '$t = (gh auth token --user a)',
    ]
    for command in pinned:
        assert subs(command) == [("token", True, "pinned")], (command, subs(command))
    assert subs('curl -s -H "Authorization: token $(gh auth token)" https://x') == \
        [("token", True, "argv")]
    assert subs('echo "$(gh auth token --user a)"') == [("token", True, "echo")]
    assert subs('Write-Host "tok: $(gh auth token --user a)"') == [("token", True, "echo")]
    assert subs("cat <<EOF > /tmp/x\nGH_TOKEN=$(gh auth token --user a) gh api user\nEOF") \
        == [("token", True, "heredoc")]
    assert subs("gh auth token") == [("token", True, "bare")]
    assert subs("gh auth token --user a 2>$null") == [("token", True, "bare")]
    assert subs("gh auth token --user a | gh auth login --with-token") == \
        [("token", True, "piped"), ("login", True, None)]
    assert subs("gh auth token --user a > $null") == [("token", True, "piped")]
    assert subs("gh auth token --user a > tok.txt") == [("token", True, "echo")]
    assert subs("gh auth token --user a | tee /tmp/tok") == [("token", True, "echo")]
    assert subs("gh auth token --user a | base64 | tee /tmp/tok") == [("token", True, "echo")]
    assert subs("gh auth token --user a | Tee-Object -FilePath tok.txt") == \
        [("token", True, "echo")]
    assert subs("gh auth status; echo 'the token is never printed'") == [("status", True, None)]
    assert subs("echo gh auth token --user a") == [("token", False, None)]
    # envelopes that run the command they carry: eval, ssh host, docker exec, xargs
    assert subs('eval "gh auth switch --user a"') == [("switch", True, None)]
    assert subs("ssh host gh auth switch --user a") == [("switch", True, None)]
    assert subs("ssh -p 22 -o StrictHostKeyChecking=no host gh auth login") == \
        [("login", True, None)]
    assert subs("docker exec -it c gh auth switch --user a") == [("switch", True, None)]
    assert subs("docker exec -e TOK=1 --user root c gh auth login") == \
        [("login", True, None)]
    assert subs("printf 'a\\n' | xargs gh auth switch --user a") == [("switch", True, None)]
    assert subs('cmd /c "gh auth switch --user a"') == [("switch", True, None)]
    assert subs('iex "gh auth login --with-token"') == [("login", True, None)]
    # an option with a value before the flag does not hide the command list
    assert subs('powershell -NoProfile -ExecutionPolicy Bypass -Command "a; gh auth switch"') \
        == [("switch", True, None)]
    assert subs("bash -o pipefail -c 'a; gh auth login'") == [("login", True, None)]

    # a separator inside a quoted string starts nothing (#5837): a search pattern, an
    # escaped backtick and a message are mentions
    assert subs('git -C $R grep -n -I -E "gh-worker-guard|gh auth token|guard-credential" '
                'origin/main -- f 2>&1 | sed s/x/y/ | cut -c1-80') == [("token", False, None)]
    assert subs('grep -n -E "gh-as|gh auth switch" f') == [("switch", False, None)]
    assert subs('grep -n -E "(gh auth switch|gh auth login)" f') == \
        [("switch", False, None), ("login", False, None)]
    assert subs(r'echo "remplace \`gh auth switch\` par gh-as.sh" > note.md') == \
        [("switch", False, None)]
    # Escaped quotes and literal heredoc bodies must not shift later quote state.
    for command, expected in (
        (r'echo "\""; gh auth switch --user x', True),
        (r'echo \"; gh auth switch --user x', True),
        (r"echo \'; gh auth switch --user x", True),
        (r'echo "x\"; gh auth switch --user x"', False),
        ("cat <<'EOF'\nl'autre\nEOF\ngh auth switch --user x", True),
    ):
        assert subs(command) == [("switch", expected, None)], (command, subs(command))
    assert subs("echo '\\'; gh auth switch --user x") == [("switch", True, None)]
    assert subs('Write-Host "hello"; gh auth switch --user x') == [("switch", True, None)]
    # the same characters end a string under PowerShell, where a backslash escapes nothing
    path_ps = 'Set-Location "C:\\dir\\"; gh auth switch --user x'
    assert [o["invocation"] for o in analyze_command(path_ps, "PowerShell")] == [True]
    assert [o["invocation"] for o in analyze_command(path_ps, "Bash")] == [False]
    # a comment's apostrophe or quote opens nothing: the next line still runs
    assert subs("# don't touch the seat\ngh auth switch --user x") == [("switch", True, None)]
    assert subs("echo hi # it's fine\ngh auth switch --user x") == [("switch", True, None)]
    assert subs('<# don\'t "x\n#> gh auth login') == [("login", True, None)]
    # witnesses: the same separators outside quotes, inside `$(`, or in a quoted
    # command list (`bash -c '...'`, `cmd /c "..."`) still start a command
    assert subs("gh auth switch --user x") == [("switch", True, None)]
    assert subs('bash -c "cd x; gh auth switch"') == [("switch", True, None)]
    assert subs('echo "a $(gh auth token) b"') == [("token", True, "echo")]
    assert subs('grep -n -E "gh auth switch" f && gh auth switch --user a') == \
        [("switch", False, None), ("switch", True, None)]
    assert subs("bash -c 'grep -E \"a|gh auth switch\" f; gh auth login'") == \
        [("switch", False, None), ("login", True, None)]
    assert subs('gh auth token --user "a;b" | grep x') == [("token", True, "piped")]
    assert subs('gh auth token | grep "x|y" | Out-File t') == [("token", True, "echo")]
    # the path heuristic (`…/gh`) reads a slash inside a quoted argument as a mention
    assert subs('/usr/bin/gh auth switch --user a') == [("switch", True, None)]
    assert subs('grep -E "src/gh auth switch" f') == [("switch", False, None)]
    literal_path = ('powershell -NoProfile -Command "Get-Content -LiteralPath '
                    '\'C:\\x\\gh auth switch\'"')
    assert subs(literal_path) == [("switch", False, None)]

    # -- transcript walk ----------------------------------------------------
    def node(uuid, ts, tool, tid, name, command):
        return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": ts,
                           "message": {"role": "assistant", "content": [
                               {"type": "tool_use", "id": tid, "name": name,
                                "input": {tool: command}}]}})

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    old = "2026-01-01T00:00:00.000Z"
    lines = [
        node("u1", now, "command", "t1", "Bash", "gh auth switch --user a"),
        node("u2", now, "script", "t2", "PowerShell", "gh auth switch --user a"),
        node("u3", now, "command", "t3", "Bash", "GH_TOKEN=$(gh auth token -u a) gh api user"),
        node("u4", now, "command", "t4", "Bash", "bash scripts/github/gh-as.sh a api user"),
        node("u5", old, "command", "t5", "Bash", "gh auth switch --user a"),
        node("u6", now, "file_path", "t6", "Read", {"x": "gh auth switch"}),
        # resume copy of u1: same tool_use id, counted once
        node("u1", now, "command", "t1", "Bash", "gh auth switch --user a"),
        node("u7", None, "command", "t7", "Bash", "gh auth logout"),
    ]
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        seat = Path(tmp) / "projects"
        (seat / "d--Dev-demo").mkdir(parents=True)
        (seat / "d--Dev-demo" / "s1.jsonl").write_text("\n".join(lines) + "\n",
                                                       encoding="utf-8")
        (seat / "d--Dev-demo--claude-worktrees-wt-1").mkdir(parents=True)
        (seat / "d--Dev-demo--claude-worktrees-wt-1" / "s2.jsonl").write_text(
            node("u8", now, "command", "t8", "Bash", "gh auth switch --user b") + "\n",
            encoding="utf-8")

        def run(*extra):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["--root", str(seat), *extra])
            return code, out.getvalue()

        # default window: last 24 h -> t5 (old) and t7 (no timestamp) are out
        code, text = run()
        assert code == EXIT_FINDINGS, (code, text)
        assert "switch=3" in text and "logout=0" in text, text
        assert "commands with a switch: 3" in text, text
        assert "pinned=1" in text and "argv=0" in text, text
        assert "d--dev-demo=3" in text, text          # the worktree folds into its workspace
        assert "gh-as" in text and "1" in text, text
        assert "someone" not in text and "gh auth switch --user" not in text, text

        code, text = run("--since-hours", "0")
        assert code == EXIT_FINDINGS and "switch=4" in text and "logout=1" in text, text

        code, text = run("--json")
        payload = json.loads(text)
        assert payload["report"]["by_kind"]["switch"] == 3, payload
        assert payload["report"]["commands"] == 5, payload
        assert payload["report"]["duplicates"] == 1, payload
        assert len(payload["findings"]) == 3, payload
        assert set(payload["findings"][0]) == {
            "kind", "exposure", "ts", "day", "project", "session", "line", "tool"}, payload

        code, text = run("--project", "other")
        assert code == EXIT_CLEAN and "clean" in text, text

    # what could not be read must never read as clean: an unparsable tool_use line or an
    # unreadable file yields the distinct `incomplete` verdict (exit 3)
    with tempfile.TemporaryDirectory() as tmp:
        seat = Path(tmp) / "projects"
        (seat / "d--Dev-incomplete").mkdir(parents=True)
        (seat / "d--Dev-incomplete" / "s.jsonl").write_text(
            '{"type":"assistant","message":{"content":[{"type":"tool_use"\n',
            encoding="utf-8")
        (seat / "d--Dev-mixed").mkdir(parents=True)
        (seat / "d--Dev-mixed" / "s.jsonl").write_text(
            node("u1", now, "command", "t1", "Bash", "gh auth switch --user a") + "\n"
            + '{"type":"assistant","message":{"content":[{"type":"tool_use"\n',
            encoding="utf-8")
        (seat / "d--Dev-unreadable").mkdir(parents=True)
        (seat / "d--Dev-unreadable" / "dir.jsonl").mkdir()

        def run2(*extra):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main(["--root", str(seat), *extra])
            return code, out.getvalue()

        code, text = run2("--project", "incomplete")
        assert code == EXIT_INCOMPLETE and "RESULT: incomplete" in text, (code, text)
        assert "RESULT: clean" not in text, text
        code, text = run2("--project", "mixed")
        assert code == EXIT_FINDINGS and "INCOMPLETE: 0 unreadable file(s), 1 unparsable" in text, \
            (code, text)
        code, text = run2("--project", "unreadable")
        assert code == EXIT_INCOMPLETE and "1 unreadable file(s)" in text, (code, text)
        code, payload = run2("--json", "--project", "incomplete")
        assert json.loads(payload)["report"]["incomplete"] is True, payload

    print("selftest OK: guarded switch, wrappers and sub-shells count as invocations;")
    print("             heredocs, echoes, messages and quoted search patterns are mentions")
    print("             (a separator inside quotes starts nothing); token reads split")
    print("             into pinned / piped / argv / echo / heredoc / bare (| tee is")
    print("             echo); eval, ssh, docker exec, cmd /c, iex and xargs count as")
    print("             envelopes; resume copies count once; the window and --project")
    print("             filter hold; an unreadable file or line gives the incomplete")
    print("             verdict (exit 3); no command text reaches the output.")
    return EXIT_CLEAN


def build_parser():
    parser = argparse.ArgumentParser(
        description="Count gh auth switch/login/logout commands and classify gh auth "
                    "token reads in Claude Code transcripts, without printing any "
                    "command text (#5533).")
    parser.add_argument("--root", type=Path,
                        help="scan this directory recursively (default: ~/.claude/projects)")
    parser.add_argument("--file", type=Path, help="scan a single session JSONL")
    parser.add_argument("--since-hours", type=float, default=24.0,
                        help="only shell commands emitted within this window "
                             "(default: 24; 0 = whole history)")
    parser.add_argument("--project", default=None, metavar="SUBSTR",
                        help="keep the project directories whose name contains SUBSTR "
                             "(case-insensitive)")
    parser.add_argument("--tools", default=",".join(DEFAULT_TOOLS),
                        help="comma-separated tool names to watch (default: Bash,PowerShell)")
    parser.add_argument("--top", type=int, default=50,
                        help="keep only the N newest findings (default: 50)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--selftest", action="store_true",
                        help="run synthetic fixture validation and exit")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.selftest:
        return selftest()

    if args.file:
        target = args.file.resolve()
    else:
        target = (args.root or Path.home() / ".claude" / "projects").resolve()
    if not target.exists():
        print("error: target not found: %s" % target, file=sys.stderr)
        return EXIT_ERROR

    tools = [t.strip() for t in args.tools.split(",") if t.strip()] or list(DEFAULT_TOOLS)
    since = args.since_hours if args.since_hours and args.since_hours > 0 else None
    report, findings = scan_target(target, tools, since, args.project,
                                   as_json=args.json, top=args.top)

    if args.json:
        print(json.dumps({"target": str(target), "tools": tools, "report": report,
                          "findings": findings}, ensure_ascii=False, indent=2))
    else:
        window = ("last %g h" % since) if since else "whole history"
        print("scanned %d file(s), %d shell command(s) under %s [duplicates skipped: %d, "
              "without timestamp: %d], window: %s%s, in %ss" % (
            report["files"], report["commands"], report["root"], report["duplicates"],
            report["no_ts"], window, " (since %s)" % report["since"] if since else "",
            report["elapsed_s"]))
        kinds = ", ".join("%s=%d" % (kind, report["by_kind"][kind]) for kind in KINDS)
        calls = ", ".join("%s=%d" % (kind, report["invocations"][kind]) for kind in KINDS)
        print("gh auth occurrences: %s   (mentions, not executed: %d)" % (kinds, report["mentions"]))
        print("invocations: %s   commands with a switch: %d, with switch/login/logout: %d" % (
            calls, report["commands_with_switch"], report["commands_with_mutating"]))
        reads = ", ".join("%s=%d" % (name, report["token_reads"][name]) for name in TOKEN_CLASSES)
        print("token reads by exposure: %s" % reads)
        print("gh-as calls (scripts/github/gh-as.sh|.ps1): %d" % report["gh_as_commands"])
        ranked = sorted(report["by_project"].items(),
                        key=lambda item: -(item[1]["switch"] + item[1]["login"]
                                           + item[1]["logout"]))
        if any(v["switch"] + v["login"] + v["logout"] for _, v in ranked):
            print("switch/login/logout invocations per project: %s" % ", ".join(
                "%s=%d" % (name, v["switch"] + v["login"] + v["logout"])
                for name, v in ranked if v["switch"] + v["login"] + v["logout"]))
        total = report["findings"]
        unread = report["unreadable_files"] + report["unparseable_lines"]
        if total:
            affected = report["invocations"]["switch"] + report["invocations"]["login"] \
                + report["invocations"]["logout"]
            suffix = ""
            if report["incomplete"]:
                suffix = (" -- INCOMPLETE: %d unreadable file(s), %d unparsable line(s); "
                          "the count is a lower bound" % (
                              report["unreadable_files"], report["unparseable_lines"]))
            print("RESULT: %d finding(s) -- %d switch/login/logout invocation(s), "
                  "%d exposed token read(s)%s" % (total, affected, total - affected, suffix))
        elif report["incomplete"]:
            print("RESULT: incomplete -- %d unreadable file(s), %d unparsable tool_use "
                  "line(s): the window could not be fully read, so it is not clean"
                  % (report["unreadable_files"], report["unparseable_lines"]))
        else:
            print("RESULT: clean -- no switch/login/logout invocation and no exposed "
                  "token read in the window")

    if report["findings"]:
        return EXIT_FINDINGS
    return EXIT_INCOMPLETE if report["incomplete"] else EXIT_CLEAN


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
