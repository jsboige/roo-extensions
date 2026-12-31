#!/usr/bin/env python3
"""Validate an unelevated administrator package; never execute its contents.

The digest binds the package fields and dry-run report, not the identity of its
producer or the truth of the report. The future runner must independently bind
its protected batch copy to the digest announced before UAC consent.
"""

import argparse
import hashlib
import hmac
import json
import re
import sys
import uuid
from pathlib import Path

# Deliberately empty: additions require a separately reviewed change.
ALLOWED_TASKS = frozenset()
MAX_PACKAGE_BYTES = 131072
# Every repetition is bounded or anchored on a literal: with an open prefix, 2,000 characters of
# "key-key-" took 8 s, and a report may hold 65,536.
SECRET_SHAPE = re.compile(
    r"(?i)(?:(?:key|token|password|secret|credential)"
    r"[a-z0-9_-]{0,64}[\"']?\s*[:=]\s*[\"']?\S|"
    r"\b(?:bearer|basic)(?:\s+|\s*:\s*)\S+|"
    r"\b(?:sk|ghp|gho|ghu|ghs|ghr|github_pat)[-_][A-Za-z0-9_-]{12,}|"
    r"\b(?:AKIA|ASIA|ABIA)[A-Z0-9]{16}\b|\beyJ[A-Za-z0-9_-]{10,2048}\.[A-Za-z0-9_-]{10,8192}\.[A-Za-z0-9_-]{10}|"
    r"-----BEGIN (?:[A-Z ]* )?PRIVATE KEY-----)"
)


class InvalidPackage(ValueError):
    pass


def reject(message):
    raise InvalidPackage(message)


def exact_fields(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        reject("unexpected or missing fields")


def digest_content(package):
    content = {key: package[key] for key in ("version", "id", "gesture", "params")}
    content["dry_run_output"] = package["dry_run"]["output"]
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=True,
                           separators=(",", ":"), allow_nan=False).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def validate(package):
    exact_fields(package, ("version", "id", "gesture", "params", "dry_run"))
    if type(package["version"]) is not int or package["version"] != 1:
        reject("unsupported version")
    try:
        if not isinstance(package["id"], str) or str(uuid.UUID(package["id"])) != package["id"]:
            reject("invalid package id")
    except (ValueError, AttributeError):
        reject("invalid package id")
    if not isinstance(package["gesture"], str):
        reject("invalid gesture")
    if package["gesture"] == "probe":
        exact_fields(package["params"], ())
    elif package["gesture"] == "task-state":
        exact_fields(package["params"], ("task", "state"))
        task, state = package["params"]["task"], package["params"]["state"]
        if (not isinstance(task, str) or task != task.strip() or len(task) > 240
                or not re.fullmatch(r"\\?[A-Za-z0-9_. -]+(?:\\[A-Za-z0-9_. -]+)*", task)
                or task.lstrip("\\").split("\\", 1)[0].casefold() == "microsoft"
                or any(part in (".", "..") for part in task.lstrip("\\").split("\\"))
                or SECRET_SHAPE.search(task) or task not in ALLOWED_TASKS):
            reject("task not permitted")
        if not isinstance(state, str) or state not in ("enabled", "disabled"):
            reject("invalid task state")
    else:
        reject("unknown gesture")
    exact_fields(package["dry_run"], ("output", "sha256"))
    output, digest = package["dry_run"]["output"], package["dry_run"]["sha256"]
    if not isinstance(output, str) or not output.strip() or len(output) > 65536:
        reject("missing or invalid dry-run output")
    # The only free-form field is scanned before JSON escaping, without echoing it.
    if SECRET_SHAPE.search(output):
        reject("secret-shaped value")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        reject("invalid dry-run digest")
    if not hmac.compare_digest(digest, digest_content(package)):
        reject("content differs from dry-run digest")
    return True


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            reject("duplicate JSON field")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.package.open("rb") as source:
            raw = source.read(MAX_PACKAGE_BYTES + 1)
        if len(raw) > MAX_PACKAGE_BYTES:
            reject("package too large")
        package = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=lambda _: reject("invalid JSON constant"))
        validate(package)
    except InvalidPackage as refusal:
        # Every reason is a constant of this file: it names the rule, never the contents.
        print(f"REFUSED: {refusal}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError, ValueError, RecursionError):
        print("REFUSED: unreadable file or malformed JSON", file=sys.stderr)
        return 1
    print("VALID: package structure and digest only; no gesture executed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
