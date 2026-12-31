#!/usr/bin/env python3
"""Look for our keys in what GitHub shows to everybody: issues, pull requests and comments.

The `secret-scan` gate reads commits, this reads the texts. Two searches, both local (no value
leaves the seat):

  KNOWN  a value of this seat's key files, whatever its shape;
  SHAPE  something that looks like a key: a signed prefix (`sk-`, `ghp_`, a JWT...), a password in a
         connection string, or a bare hex/UUID value written just after a word such as `key`.

    python scripts/security/scan-public-texts.py                      # last 2 days, both repositories
    python scripts/security/scan-public-texts.py --full               # everything (about 450 requests)
    python scripts/security/scan-public-texts.py --secrets-file X.env # another key file

Prints places, names and fingerprints (sha256, 8 hex), never a value. Exit: 0 nothing found, 2 found,
1 incomplete reading or no key file (then nothing found proves nothing).

Not read: the body of a pull request review (GitHub has no repository-wide list) and earlier versions
of an edited text. What to do with a find: docs/harness/reference/public-text-scan.md.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOS = ("jsboige/roo-extensions", "jsboige/jsboige-mcp-servers")
KEY_FILES = ("mcps/internal/servers/roo-state-manager/.env", "mcps/internal/servers/sk-agent/.env",
             "docker/mcp-proxy/.env")
# Other lanes' keys, as `NAME FINGERPRINT` lines: this seat looks for them without holding them.
FINGERPRINT_FILE = Path.home() / ".roo-state-manager/key-fingerprints.txt"
LISTS = (("issue", "issues?state=all&"), ("comment", "issues/comments?"),
         ("review line", "pulls/comments?"))
MIN_KNOWN = 12
PER_PAGE = 100

PLACEHOLDER = re.compile(
    r"votre|your|change[-_]?me|example|exemple|dummy|redacted|masked|placeholder|^(.)\1*$", re.I)
# For shapes only: a real key may hold `1234` by chance, and a known value is never set aside for it.
SAMPLE = re.compile(r"x{4,}|\*{3,}|\.\.\.|0123|1234|abcd|fake", re.I)
DIGEST = re.compile(r"sha-?(?:1|256|512)|hash|digest|empreinte|fingerprint", re.I)
SECRET_WORD = re.compile(r"key|cl[ée]|token|secret|passw|bearer|authorization|credential", re.I)
CONTEXT = 40
RUN = re.compile(r"[^\s\"'`<>()\[\]{},;|\\]{12,}")
CUT = re.compile(r"[=:&?/@]")
# (name, pattern, needs a secret word just before). Every repetition is bounded.
SHAPES = (
    ("prefixed", re.compile(
        r"(?<![A-Za-z0-9_-])(?:sk-[A-Za-z0-9_-]{20,200}|gh[pousr]_[A-Za-z0-9]{30,200}"
        r"|github_pat_[A-Za-z0-9_]{30,200}|hf_[A-Za-z0-9]{30,100}|AIza[A-Za-z0-9_-]{30,60}"
        r"|(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])|xox[abeoprs]-[A-Za-z0-9-]{20,200}"
        r"|GOCSPX-[A-Za-z0-9_-]{20,60}|[0-9]{8,10}:AA[A-Za-z0-9_-]{30,60})"), False),
    ("two-part", re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9]{16}\b"), False),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,2000}\.eyJ[A-Za-z0-9_-]{10,4000}\.[A-Za-z0-9_-]{10}"),
     False),
    ("connection password", re.compile(
        r"\b(?:postgres(?:ql)?|redis|mongodb(?:\+srv)?|mysql|amqps?)://[^\s:/@]{0,60}:([^\s@/]{6,100})@"),
     False),
    ("hex", re.compile(r"\b(?:[0-9a-f]{64}|[0-9A-F]{64}|[0-9a-f]{32}|[0-9A-F]{32})\b(?!\.)"), True),
    ("uuid", re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"), True),
)


def is_word(name, value):
    """A name or a mask, not a key: `sk-agent-streamable-http-rollout`, `postgres://user:<masked>@`."""
    if name == "prefixed":
        return not any(re.search(r"[0-9]", run) for run in re.findall(r"[A-Za-z0-9]{12,}", value))
    return name == "connection password" and re.fullmatch(r"[a-z_-]+|.*[<>«»…${}].*", value) is not None


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def known_values(paths):
    """{value: name} from the key files, read by the masking organ's own loader."""
    spec = importlib.util.spec_from_file_location(
        "redact_local_traces", ROOT / "scripts/security/redact-local-traces.py")
    organ = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(organ)
    args = argparse.Namespace(secrets_file=[str(p) for p in paths], names=None, from_env=None)
    secrets, _, _ = organ.load_secrets(args)
    return {value: name for name, value in secrets
            if len(value) >= MIN_KNOWN and not PLACEHOLDER.search(value)}


def known_fingerprints(path):
    """({fingerprint: name}, unreadable lines) from a file of `NAME FINGERPRINT` lines."""
    marks, bad = {}, 0
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if len(parts) == 2 and re.fullmatch(r"[0-9a-fA-F]{8,64}", parts[1]):
            marks[parts[1][:8].lower()] = parts[0]
        else:
            bad += 1
    return marks, bad


def words(text):
    """The pieces of a text that may be a whole key, with and without the punctuation around them."""
    pieces = set()
    for run in RUN.findall(text):
        pieces.update((run, *CUT.split(run)))
        first = CUT.search(run)
        if first:
            pieces.add(run[first.end():])
    pieces |= {piece.strip(".*_-!~") for piece in pieces}
    return {piece for piece in pieces if len(piece) >= MIN_KNOWN}


def look(text, known, marks=None):
    """[(kind, name, fingerprint)] for one text, each value once."""
    text = text or ""
    held = [v for v in known if v in text]
    found = {fingerprint(v): ("KNOWN", known[v]) for v in held}
    if marks:
        for fp in {fingerprint(word) for word in words(text)} & set(marks):
            found.setdefault(fp, ("KNOWN", marks[fp]))
    for name, pattern, needs_word in SHAPES:
        for match in pattern.finditer(text):
            value = match.group(match.lastindex or 0)
            if PLACEHOLDER.search(value) or SAMPLE.search(value) or is_word(name, value):
                continue
            if any(value in v or v in value for v in held):
                continue
            before = text[max(0, match.start() - CONTEXT):match.start()]
            if needs_word and (not SECRET_WORD.search(before) or DIGEST.search(before)):
                continue
            found.setdefault(fingerprint(value), ("SHAPE", name))
    return [(kind, name, fp) for fp, (kind, name) in found.items()]


def gh_page(path, attempts=3, wait=20, limit=120):
    """One page of the GitHub API, or None."""
    gh = shutil.which("gh")
    if not gh:
        return None
    for attempt in range(attempts):
        try:
            run = subprocess.run([gh, "api", path], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=limit)
            if run.returncode == 0:
                return json.loads(run.stdout)
        except (subprocess.TimeoutExpired, ValueError):
            pass
        if attempt + 1 < attempts:
            time.sleep(wait)
    return None


def scan(repos, known, since, page=None, marks=None):
    """(finds, texts read, pages lost). A lost page ends its list: the next ones cannot be trusted."""
    page = page or gh_page
    finds, texts, lost = [], 0, 0
    window = f"since={since}&" if since else ""
    for repo in repos:
        for kind, path in LISTS:
            number = 1
            while True:
                rows = page(f"repos/{repo}/{path}{window}sort=created&direction=asc"
                            f"&per_page={PER_PAGE}&page={number}")
                if not isinstance(rows, list):
                    lost += 1
                    print(f"[LOST] {repo} {kind} page {number}")
                    break
                for row in rows:
                    texts += 1
                    text = f"{row.get('title') or ''}\n{row.get('body') or ''}"
                    finds += [(row.get("html_url", "?"), *hit) for hit in look(text, known, marks)]
                if len(rows) < PER_PAGE:
                    break
                number += 1
    return finds, texts, lost


def main(argv=None):
    parser = argparse.ArgumentParser(description="Look for keys in public GitHub texts.")
    parser.add_argument("--repo", action="append", help="OWNER/NAME, repeatable")
    parser.add_argument("--days", type=float, default=2, help="texts changed in the last N days (2)")
    parser.add_argument("--full", action="store_true", help="every text, whatever its date")
    parser.add_argument("--secrets-file", action="append", help="NAME=VALUE file, repeatable")
    parser.add_argument("--fingerprints-file", help=f"NAME FINGERPRINT file ({FINGERPRINT_FILE})")
    parser.add_argument("--print-fingerprints", action="store_true",
                        help="print this seat's NAME FINGERPRINT lines, read nothing else")
    args = parser.parse_args(argv)
    if args.days <= 0:
        parser.error("--days must be above 0")  # a window in the future reads nothing and looks clean
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    files = args.secrets_file or [str(ROOT / f) for f in KEY_FILES if (ROOT / f).is_file()]
    known = {}
    if files:
        try:
            known = known_values(files)
        except Exception as exc:  # the type only: a loader's message may quote what it read
            print(f"[INSTRUMENT] key file unreadable: {type(exc).__name__}")
    if args.print_fingerprints:
        print("\n".join(sorted(f"{name} {fingerprint(value)}" for value, name in known.items())))
        return 0 if known else 1
    marks, bad = {}, 0
    listed = args.fingerprints_file or (FINGERPRINT_FILE if FINGERPRINT_FILE.is_file() else None)
    if listed:
        try:
            marks, bad = known_fingerprints(listed)
        except (OSError, ValueError) as exc:
            bad = 1
            print(f"[INSTRUMENT] fingerprint file unreadable: {type(exc).__name__}")
    since = None
    if not args.full:
        since = (datetime.now(timezone.utc) - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    finds, texts, lost = scan(args.repo or REPOS, known, since, marks=marks)
    for url, kind, name, fp in finds:
        print(f"[{kind}] {name} {fp} {url}")
    print(f"{texts} texts read ({'all' if args.full else 'since ' + since}), {len(known)} known values, "
          f"{len(marks)} fingerprints ({bad} lines unread), {len(finds)} finds, {lost} lists cut short")
    if finds:
        return 2
    if lost or bad or not known:
        print("[INSTRUMENT] incomplete: this is not a clean result")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
