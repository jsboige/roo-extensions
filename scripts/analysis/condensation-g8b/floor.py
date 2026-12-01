#!/usr/bin/env python3
"""#4434 G8b — faithful port of the Summary-leg deterministic floor.

Source of truth: `mcps/internal/servers/roo-state-manager/src/tools/roosync/dashboard.ts`
  truncateWithOmissionMarker  (:7134)  marker budget loop, 4 passes
  truncateToMaxSize           (:7037)  sections first, then blockers, then tail
  truncateBySections          (:6618)  never drops a heading; trims the largest
                                       section, topmost body line first; ties go
                                       to the later section; the document's last
                                       non-blank line is never a candidate
  sliceSuffixToMaxBytes       (:6491)  UTF-8 exact hard cut of the last line
  findBlocagesSection         (:6529)  label contract: only Blocages|Blockers

Parity with the real TypeScript functions is proven by `measure.py parity`
(the mechanically extracted functions run under tsx) and by the golden fixtures
in `fixtures/golden.json`; this port is the dependency-free copy used by the
analysis and by CI.

SCOPE — Summary leg only. The blockers path (`blockerDropRank`) is NOT ported:
any text carrying a Blocages|Blockers heading raises UnsupportedPath instead of
guessing. Measured on the corpus: 0 of 412 published summaries carry such a
heading (report §G8b).

ARM B (option (b) of the report's open choice) is not production code: it is
the same loop with `protect` — named sections stop being candidates while any
unprotected section still has a removable body line. The pick order and byte
accounting are otherwise untouched, so A-vs-B differs in exactly one rule.
"""
import re
import unicodedata

HEADING_RE = re.compile(r"^#{1,6}\s")
BLOCAGES_RE = re.compile(r"^#{1,6}\s*(?:Blocages|Blockers)\b", re.I)
MARKER_RE = re.compile(r"^… (\d+) lignes omises\s*$", re.M)


class UnsupportedPath(Exception):
    """Text takes a production path this port deliberately does not model."""


def byte_len(text):
    return len(text.encode("utf-8"))


def norm_name(name):
    """Accent- and case-folded section name, for the arm-B protect set."""
    return "".join(
        c for c in unicodedata.normalize("NFD", name.casefold())
        if unicodedata.category(c) != "Mn"
    ).strip()


def section_name(heading_line):
    return re.sub(r"^#{1,6}\s*", "", heading_line).strip()


def split_sections(text):
    """[(name, heading_line, body_lines)] for every heading, in order.

    The preamble (lines before the first heading) is returned under name None.
    Body lines exclude the heading and stop at the next heading.
    """
    lines = text.split("\n")
    heads = [i for i, ln in enumerate(lines) if HEADING_RE.match(ln)]
    out = []
    if heads and heads[0] > 0:
        out.append((None, None, lines[: heads[0]]))
    for k, h in enumerate(heads):
        to = heads[k + 1] if k + 1 < len(heads) else len(lines)
        out.append((section_name(lines[h]), lines[h], lines[h + 1: to]))
    return out


def find_blocages_section(lines):
    start = next((i for i, ln in enumerate(lines) if BLOCAGES_RE.match(ln)), -1)
    if start == -1:
        return None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if HEADING_RE.match(lines[i]):
            end = i
            break
    return {"start": start, "end": end}


def slice_suffix_to_max_bytes(text, max_bytes):
    if max_bytes <= 0:
        return ""
    used = 0
    i = len(text)
    while i > 0:
        cp = ord(text[i - 1])
        width = 1 if cp <= 0x7F else 2 if cp <= 0x7FF else 3 if cp <= 0xFFFF else 4
        if used + width > max_bytes:
            break
        used += width
        i -= 1
    return text[i:]


def _plan_by_sections(text, max_size_bytes, protect):
    """(output, dropped line indexes) — or (None, None) when the caller must
    fall back. `protect` holds normalized section names trimmed last (arm B)."""
    lines = text.split("\n")
    heading_idx = [i for i, ln in enumerate(lines) if HEADING_RE.match(ln)]
    if len(heading_idx) < 2:
        return None, None
    if find_blocages_section(lines) is not None:
        raise UnsupportedPath("text carries a Blocages|Blockers heading")

    last_idx = len(lines) - 1
    while last_idx > 0 and lines[last_idx].strip() == "":
        last_idx -= 1
    keep = [True] * len(lines)
    size = byte_len(text)

    segments = []

    def push(from_, to, name):
        end = min(to, last_idx)
        seg_bytes = 0
        for i in range(from_, end):
            seg_bytes += byte_len(lines[i]) + 1
        if end > from_:
            segments.append({"next": from_, "to": end, "bytes": seg_bytes, "name": name})

    if heading_idx[0] > 0:
        push(0, heading_idx[0], None)
    for k, h in enumerate(heading_idx):
        to = heading_idx[k + 1] if k + 1 < len(heading_idx) else len(lines)
        push(h + 1, to, norm_name(section_name(lines[h])))

    wanted = set(protect)
    while size > max_size_bytes:
        candidates = [s for s in segments if s["next"] < s["to"]]
        if not candidates:
            return None, None  # the protected skeleton alone is over the cap
        pool = [s for s in candidates if s["name"] not in wanted] if wanted else candidates
        if not pool:
            pool = candidates
        pick = pool[0]
        for s in pool[1:]:
            if s["bytes"] >= pick["bytes"]:
                pick = s
        cost = byte_len(lines[pick["next"]]) + 1
        keep[pick["next"]] = False
        pick["next"] += 1
        pick["bytes"] -= cost
        size -= cost

    dropped = [i for i, k in enumerate(keep) if not k]
    return "\n".join(ln for ln, k in zip(lines, keep) if k), dropped


def truncate_by_sections(text, max_size_bytes, protect=()):
    return _plan_by_sections(text, max_size_bytes, protect)[0]


def _plan_to_max_size(text, max_size_bytes, protect):
    if byte_len(text) <= max_size_bytes:
        return text, []
    out, dropped = _plan_by_sections(text, max_size_bytes, protect)
    if out is not None:
        return out, dropped

    lines = text.split("\n")
    if find_blocages_section(lines) is not None:
        raise UnsupportedPath("text carries a Blocages|Blockers heading")

    # Keep lines from the end (most recent) until we fit.
    result, start = "", None
    for i in range(len(lines) - 1, -1, -1):
        candidate = "\n".join(lines[i:])
        if byte_len(candidate) > max_size_bytes:
            break
        result, start = candidate, i
    if not result:
        # Hard cut of the last line: not the input minus whole lines.
        return slice_suffix_to_max_bytes(lines[-1] if lines else "", max_size_bytes), None
    return result, list(range(start))


def truncate_to_max_size(text, max_size_bytes, protect=()):
    return _plan_to_max_size(text, max_size_bytes, protect)[0]


def floor_plan(text, max_size_bytes, protect=()):
    """(output, dropped line indexes of `text`).

    dropped is None when the output is not the input minus whole lines (tail
    path with a hard cut); empty when nothing was dropped.
    """
    if byte_len(text) <= max_size_bytes:
        return text, []
    original_lines = len(text.split("\n"))
    removed = 0
    truncated, dropped = text, []
    for _ in range(4):
        marker = f"… {removed} lignes omises"
        marker_bytes = byte_len(marker + "\n")
        nxt, dr = _plan_to_max_size(text, max(0, max_size_bytes - marker_bytes), protect)
        next_removed = original_lines - len(nxt.split("\n"))
        truncated, dropped = nxt, dr
        if next_removed == removed:
            break
        removed = next_removed
    if removed == 0:
        return truncated, dropped
    return f"… {removed} lignes omises\n{truncated}", dropped


def truncate_with_omission_marker(text, max_size_bytes, protect=()):
    return floor_plan(text, max_size_bytes, protect)[0]


def body_of(truncated_with_marker):
    """(marker N or None, output body without the marker line)."""
    mk = MARKER_RE.search(truncated_with_marker)
    if not mk:
        return None, truncated_with_marker
    return int(mk.group(1)), truncated_with_marker[mk.end():].lstrip("\n")
