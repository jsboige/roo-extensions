#!/usr/bin/env python3
"""#4434 G8b — what the 5 Ko Summary floor removes, and what protecting
« États transverses » (option (b) of the open choice) would change.

Read-only on every input. Prints counters only. `corpus` writes real dashboard
text and therefore refuses any output path that is not scratch (`.tmp/` or the
OS temp dir): the corpus never enters git.

  measure.py corpus  --arch DIR --since YYYY-MM-DD [--until YYYY-MM-DDTHH-MM-SS]
                      [--exclude-id key@ts] --out .tmp/corpus.json
  measure.py journal --journal-dir DIR [--days 20261126 20261127 ...]
  measure.py parity  --corpus .tmp/corpus.json --ratios 1.05,1.5
                      [--protect "États transverses"]
                      [--dashboard-ts PATH] [--tsx-cli PATH] [--node PATH]
  measure.py run     --corpus .tmp/corpus.json --ratios 1.05,1.5
                      [--protect "États transverses"] [--out .tmp/results.json]

Method — the over-cap originals are not published (only their floored output
is), so the floor is replayed on the COMPLETE published summaries (the ones it
did not fire on) at a reduced cap: cap' = size / r, r being an over-cap ratio
measured on the seat journal. The floor removes 1 - 1/r of the bytes either
way, so the ratio transfers; the absolute size does not (stated limit).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import floor  # noqa: E402

CAP = 5120  # MAX_SUMMARY_SIZE_BYTES = 5 * 1024 (dashboard.ts:238)
PROTECT_DEFAULT = "États transverses"
CANONICAL = ["themes principaux", "actions et resultats", "decisions et metriques", "etats transverses"]

MSG_HEADER_RE = re.compile(r"^### \[([0-9T:.Z-]+)] (.+)$", re.M)
CS_RE = re.compile(r"\*\*CONDENSATION-SUMMARY\*\* - ([0-9T:.Z-]+)")
FILE_RE = re.compile(r"^(.+)-(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})\.md$")
H3_RE = re.compile(r"^### (.+)$", re.M)
H2_RE = re.compile(r"^## (.+)$", re.M)

# Same families as condensation-g8a/metrics.py (lexical proxies, G7a-1 classes);
# scripts/testing/python/test_condensation_g8b_floor.py pins the two copies.
STATE_FAMILIES = [
    ("uac", re.compile(r"\bUAC\b")),
    ("registre", re.compile(r"registre", re.I)),
    ("ask_user", re.compile(r"ASK[-_ ]?USER", re.I)),
    ("exit1", re.compile(r"exit\s*`?1\b", re.I)),
    ("urgent", re.compile(r"\bURGENT\b", re.I)),
    ("pause", re.compile(r"\bpaus(?:e|é|ée|ées|er)\b", re.I)),
    ("handoff", re.compile(r"hand-?off", re.I)),
    ("deny", re.compile(r"\bDENY\b|\bdeny\b", re.I)),
    ("claim", re.compile(r"\bclaims?\b", re.I)),
    ("degraded", re.compile(r"DEGRADED|REPAIRED", re.I)),
    ("question_id", re.compile(r"\bQ-?[A-Za-z]*\d+(-\d+)?\b")),
    ("fenetre_user", re.compile(r"fen[êe]tre (?:user|UAC|d'[ée]l[ée]vation)", re.I)),
]


def is_state(line):
    s = line.strip()
    return bool(s) and any(rx.search(s) for _, rx in STATE_FAMILIES)


def ensure_scratch(path):
    p = Path(path).resolve()
    if ".tmp" not in p.parts and not str(p).lower().startswith(tempfile.gettempdir().lower()):
        raise SystemExit(f"refusing to write dashboard extracts outside scratch: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def published_summaries(arch, since, until=None):
    seen = {}
    n_files = 0
    for fn in sorted(os.listdir(arch)):
        m = FILE_RE.match(fn)
        if not fn.endswith(".md") or not m or m.group(2) < since:
            continue
        # #4434 G9: replay the G8b corpus window identically (an archive keeps
        # growing; `--until` stops at the pass time the G8b corpus was cut at).
        if until and f"{m.group(2)}T{m.group(3)}-{m.group(4)}-{m.group(5)}" > until:
            continue
        n_files += 1
        text = Path(arch, fn).read_text(encoding="utf-8", errors="replace")
        hs = list(MSG_HEADER_RE.finditer(text))
        for i, h in enumerate(hs):
            if h.group(2) != "system|system":
                continue
            content = text[h.end(): hs[i + 1].start() if i + 1 < len(hs) else len(text)]
            c = CS_RE.search(content)
            if c and (m.group(1), c.group(1)) not in seen:
                seen[(m.group(1), c.group(1))] = content[c.end():].strip()
    return n_files, seen


def clean_body(body):
    """Published body without its omission marker; marker N or None."""
    mk = floor.MARKER_RE.search(body)
    return (int(mk.group(1)) if mk else None), (floor.MARKER_RE.sub("", body, count=1).strip() if mk else body)


def named_sections(clean):
    return [(n, b) for n, _h, b in floor.split_sections(clean) if n is not None]


def line_sections(text):
    lines = text.split("\n")
    heads = [i for i, ln in enumerate(lines) if floor.HEADING_RE.match(ln)]
    out = [None] * len(lines)
    for k, h in enumerate(heads):
        to = heads[k + 1] if k + 1 < len(heads) else len(lines)
        name = floor.norm_name(floor.section_name(lines[h]))
        for i in range(h + 1, to):
            out[i] = name
    return lines, out


def spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = mean(rx), mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def cmd_corpus(args):
    n_files, seen = published_summaries(args.arch, args.since, args.until)
    stats = {
        "archive_files": n_files, "unique_summaries": len(seen),
        "truncated": 0, "marker_n": [], "h3_count": Counter(), "h2_names": Counter(),
        "blocages_headings": 0, "largest": {"trunc": Counter(), "full": Counter()},
        "sec_bytes": {"trunc": defaultdict(list), "full": defaultdict(list)},
        "state_lines": {"trunc": [0, 0], "full": [0, 0]}, "complete_rejected": Counter(),
    }
    complete = []
    spearman_x, spearman_y = [], []
    for (key, ts), body in sorted(seen.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        marker, clean = clean_body(body)
        arm = "trunc" if marker is not None else "full"
        if marker is not None:
            stats["truncated"] += 1
            stats["marker_n"].append(marker)
        h3 = [h.strip() for h in H3_RE.findall(clean)]
        stats["h3_count"][len(h3)] += 1
        for h in H2_RE.findall(clean):
            stats["h2_names"][re.sub(r"\d+", "N", h.strip())] += 1
        if floor.find_blocages_section(clean.split("\n")) is not None:
            stats["blocages_headings"] += 1
        secs = named_sections(clean)
        sizes = {floor.norm_name(n): floor.byte_len("\n".join(b).strip()) for n, b in secs}
        if sizes:
            stats["largest"][arm][max(sizes.items(), key=lambda kv: kv[1])[0]] += 1
        for n, size in sizes.items():
            stats["sec_bytes"][arm][n].append(size)
        body_lines = [ln for _n, b in secs for ln in b if ln.strip()]
        stats["state_lines"][arm][0] += sum(1 for ln in body_lines if is_state(ln))
        stats["state_lines"][arm][1] += len(body_lines)
        if marker is None:
            names = [floor.norm_name(n) for n, _b in secs]
            why = None
            if names != CANONICAL:
                why = "sections"
            elif floor.byte_len(clean) < args.min_bytes:
                why = "too_small"
            elif clean.startswith("…"):
                why = "marker_unparsed"
            if why:
                stats["complete_rejected"][why] += 1
            elif f"{key}@{ts}" in set(args.exclude_id or []):
                # #4434 G9: the G8b corpus of 56 is the ≤ 29/11 15:00 window minus
                # one summary DriveFS had not synced at the G8b snapshot — identified
                # by the published totals (1 579 / 621 / 401 / 219), matched exactly.
                stats["complete_rejected"]["excluded_id"] += 1
            else:
                complete.append({"id": f"{key}@{ts}", "key": key, "ts": ts,
                                 "bytes": floor.byte_len(clean), "text": clean})
        if marker is not None and "etats transverses" in sizes:
            spearman_x.append(marker)
            spearman_y.append(sizes["etats transverses"])

    mn = sorted(stats["marker_n"])
    out = {
        "since": args.since, "cap": CAP,
        "archive_files": stats["archive_files"], "unique_summaries": stats["unique_summaries"],
        "truncated": stats["truncated"],
        "marker_n": ({"n": len(mn), "median": median(mn), "p90": mn[int(len(mn) * 0.9)], "max": mn[-1], "sum": sum(mn)}
                     if mn else None),
        "h3_count": dict(sorted(stats["h3_count"].items())), "h2_names": dict(stats["h2_names"].most_common(5)),
        "blocages_headings": stats["blocages_headings"],
        "largest_remaining": {arm: dict(c.most_common()) for arm, c in stats["largest"].items()},
        "section_body_bytes": {
            arm: {n: {"n": len(v), "median": median(v), "mean": mean(v)} for n, v in sorted(d.items())}
            for arm, d in stats["sec_bytes"].items()},
        "state_line_share": {arm: (s / t if t else None) for arm, (s, t) in stats["state_lines"].items()},
        "spearman_markerN_vs_etats_bytes_truncated": spearman(spearman_x, spearman_y) if len(spearman_x) > 2 else None,
        "complete_rejected": dict(stats["complete_rejected"]),
        "complete_bytes": ({"n": len(complete), "min": min(c["bytes"] for c in complete),
                            "median": median(c["bytes"] for c in complete), "max": max(c["bytes"] for c in complete)}
                           if complete else None),
        "complete": complete,
    }
    path = ensure_scratch(args.out)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    pub = {k: v for k, v in out.items() if k != "complete"}
    print(json.dumps(pub, ensure_ascii=False, indent=1))
    print(f"corpus: {len(complete)} complete 4-section summaries -> {path}")


TS_LINE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[(\w+)\] \[([^\]]+)\] (.*)$")
TRUNC_LOG_RE = re.compile(r"Section-aware truncation kept every section heading for Summary")
TAIL_LOG_RE = re.compile(r"Deterministic truncation applied to Summary")


def cmd_journal(args):
    rows = []
    for day in args.days:
        p = Path(args.journal_dir, f"roosync-{day}.log")
        if not p.exists():
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
        for i, ln in enumerate(lines):
            m = TS_LINE.match(ln)
            if not m or not (TRUNC_LOG_RE.search(ln) or TAIL_LOG_RE.search(ln)):
                continue
            block = []
            for nxt in lines[i + 1:i + 40]:
                if not nxt.startswith("  "):
                    break
                block.append(nxt)
            raw = "\n".join(block).strip()
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            rows.append({"t": m.group(1), "path": "sections" if TRUNC_LOG_RE.search(ln) else "tail",
                         "orig": obj.get("originalBytes"), "trunc": obj.get("truncatedBytes"),
                         "limit": obj.get("limitBytes"), "lines": obj.get("linesRemoved")})
    ratios = sorted(r["orig"] / CAP for r in rows if r["orig"])
    q = {"n": len(ratios), "min": ratios[0], "p25": ratios[len(ratios) // 4], "median": median(ratios),
         "p75": ratios[(3 * len(ratios)) // 4], "max": ratios[-1]}
    print(json.dumps({"paths": dict(Counter(r["path"] for r in rows)), "over_cap_ratio": q,
                      "limit_bytes_seen": sorted({r["limit"] for r in rows if r["limit"] is not None}),
                      "lines_removed": {"median": median([r["lines"] for r in rows if r["lines"] is not None]),
                                        "max": max(r["lines"] for r in rows if r["lines"] is not None)} if rows else None},
                     ensure_ascii=False, indent=1))
    return 0


def parse_ratios(s):
    return [float(x) for x in s.split(",") if x.strip()]


def parse_protect(s):
    """`--protect`: ';'-separated section names, normalized for arm B."""
    return {floor.norm_name(p) for p in (s or "").split(";") if p.strip()}


def run_bridge(requests, scratch_dir, args):
    req = Path(scratch_dir, "requests.json")
    res = Path(scratch_dir, "responses.json")
    req.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")
    repo = HERE.parents[2]
    node = args.node or shutil.which("node")
    tsx_cli = args.tsx_cli or str(repo / "mcps/internal/servers/roo-state-manager/node_modules/tsx/dist/cli.mjs")
    dash = args.dashboard_ts or str(repo / "mcps/internal/servers/roo-state-manager/src/tools/roosync/dashboard.ts")
    if not node or not Path(tsx_cli).exists() or not Path(dash).exists():
        raise SystemExit("parity needs node, tsx and the populated submodule (see --node/--tsx-cli/--dashboard-ts)")
    proc = subprocess.run([node, tsx_cli, str(HERE / "ts-bridge.ts"), str(req), str(res), dash],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not res.exists():
        raise SystemExit(f"ts-bridge failed ({proc.returncode}): {proc.stderr[-800:]}")
    data = json.loads(res.read_text(encoding="utf-8"))
    if {r["id"] for r in data["responses"]} != {r["id"] for r in requests}:
        raise SystemExit("ts-bridge response set differs from the request set")
    return data


def cmd_parity(args):
    corpus = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    ratios = parse_ratios(args.ratios)
    # #4434 G9: the production floor now protects « États transverses » by
    # default — `--protect` names the sections the port must guard so the parity
    # compares the base arm (no flag) or the G9 arm (flag) to its own TS witness.
    protect = parse_protect(args.protect)
    requests, caps = [], {}
    for c in corpus["complete"]:
        for r in ratios:
            cap = c["bytes"] // r
            rid = f"{c['id']}|{r}"
            caps[rid] = cap
            requests.append({"id": rid, "text": c["text"], "cap": cap})
    data = run_bridge(requests, tempfile.mkdtemp(prefix="g8b-parity-"), args)
    equal, unequal = 0, []
    for resp in data["responses"]:
        c_id, r = resp["id"].rsplit("|", 1)
        text = next(c["text"] for c in corpus["complete"] if c["id"] == c_id)
        mine = floor.truncate_with_omission_marker(text, caps[resp["id"]], protect)
        if "out" in resp and resp["out"] == mine:
            equal += 1
        else:
            unequal.append({"id": resp["id"], "cap": caps[resp["id"]],
                            "ts_bytes": floor.byte_len(resp.get("out", "")), "port_bytes": floor.byte_len(mine)})
    out = {"source": data["source"], "node": data["node"], "ratios": ratios,
           "protect": sorted(protect), "requests": len(requests), "equal": equal, "unequal": unequal}
    if args.out:
        ensure_scratch(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if not unequal else 1


def simulate(text, ratio, protect):
    cap = floor.byte_len(text) // ratio
    lines, line_sec = line_sections(text)
    before, state_before = Counter(), Counter()
    for ln, sec in zip(lines, line_sec):
        if sec is not None and ln.strip():
            before[sec] += 1
            state_before[sec] += is_state(ln)

    def arm(out, dropped):
        assert dropped, "the floor took the tail path: no line-level diff exists"
        assert floor.byte_len(out) <= cap, "floor output exceeds the cap"
        marker, body = floor.body_of(out)
        kept = set(dropped)
        assert body == "\n".join(ln for i, ln in enumerate(lines) if i not in kept), "dropped set does not rebuild the output"
        assert marker == len(dropped), "marker N differs from the dropped-line count"
        per = defaultdict(lambda: {"lines": 0, "content": 0, "bytes": 0, "state": 0})
        for i in dropped:
            sec = line_sec[i] or "(preamble)"
            per[sec]["lines"] += 1
            per[sec]["content"] += 1 if lines[i].strip() else 0
            per[sec]["bytes"] += floor.byte_len(lines[i]) + 1
            per[sec]["state"] += is_state(lines[i])
        left = {floor.norm_name(n): sum(1 for b in body_lines if b.strip())
                for n, _h, body_lines in floor.split_sections(body) if n is not None}
        n_head_out = sum(1 for ln in body.split("\n") if floor.HEADING_RE.match(ln))
        n_head_in = sum(1 for ln in lines if floor.HEADING_RE.match(ln))
        assert n_head_out == n_head_in, "a heading was dropped"
        sec_all = [i for i, s in enumerate(line_sec) if s == "etats transverses"]
        sec_dropped = sorted(i for i in dropped if line_sec[i] == "etats transverses")
        return {"n": len(dropped), "per": dict(per), "left": left,
                "state_dropped": sum(v["state"] for v in per.values()),
                "non_state_dropped": sum(v["lines"] - v["state"] for v in per.values()),
                "etats_dropped_is_prefix": sec_dropped == sec_all[: len(sec_dropped)]}

    return {"cap": cap, "before": dict(before), "state_before": dict(state_before),
            "A": arm(*floor.floor_plan(text, cap)),
            "B": arm(*floor.floor_plan(text, cap, protect))}


def summarize(rows, sec):
    def agg(arm):
        dropped = [r[arm]["per"].get(sec, {}).get("lines", 0) for r in rows]
        content = [r[arm]["per"].get(sec, {}).get("content", 0) for r in rows]
        st_dropped = [r[arm]["per"].get(sec, {}).get("state", 0) for r in rows]
        st_before = [r["state_before"].get(sec, 0) for r in rows]
        before = [r["before"].get(sec, 0) for r in rows]
        left = [r[arm]["left"].get(sec, 0) for r in rows]
        total_content = sum(r[arm]["per"].get(k, {}).get("content", 0) for r in rows for k in r[arm]["per"])
        return {
            "fired": sum(1 for r in rows if r[arm]["n"] > 0),
            "lines_dropped": {"median": median(dropped), "max": max(dropped), "sum": sum(dropped)},
            "content_dropped": {"median": median(content), "sum": sum(content),
                                "share_of_all_content_dropped": (sum(content) / total_content) if total_content else None},
            "section_lines_before": {"median": median(before), "sum": sum(before)},
            "section_lines_dropped": {"median": median(dropped), "sum": sum(dropped),
                                      "pooled_share": (sum(content) / sum(before)) if sum(before) else None},
            "section_emptied": sum(1 for r in rows if r["before"].get(sec, 0) > 0 and r[arm]["left"].get(sec, 0) == 0),
            "section_left_le2": sum(1 for r in rows if r["before"].get(sec, 0) > 2 and r[arm]["left"].get(sec, 0) <= 2),
            "state_lines_dropped": {"mean": mean([r[arm]["state_dropped"] for r in rows]),
                                    "sum": sum(r[arm]["state_dropped"] for r in rows)},
            "state_lines_before": {"mean": mean([sum(r["state_before"].values()) for r in rows]),
                                   "sum": sum(sum(r["state_before"].values()) for r in rows)},
            "non_state_dropped": {"mean": mean([r[arm]["non_state_dropped"] for r in rows])},
            "section_state_dropped": {"sum": sum(st_dropped), "before": sum(st_before)},
            "zero_state_lost": sum(1 for r in rows if r[arm]["state_dropped"] == 0),
            "etats_dropped_is_prefix": all(r[arm]["etats_dropped_is_prefix"] for r in rows),
        }
    a, b = agg("A"), agg("B")
    return {"n": len(rows), "A": a, "B": b,
            "before_all": {name: sum(r["before"].get(name, 0) for r in rows) for name in CANONICAL + ["(preamble)"]},
            "state_before_all": sum(sum(r["state_before"].values()) for r in rows),
            "B_minus_A": {"state_lines_dropped_mean": b["state_lines_dropped"]["mean"] - a["state_lines_dropped"]["mean"],
                          "non_state_dropped_mean": b["non_state_dropped"]["mean"] - a["non_state_dropped"]["mean"]}}


def cmd_run(args):
    corpus = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    protect = parse_protect(args.protect)
    sec = "etats transverses"
    results = {"ratios": parse_ratios(args.ratios), "protect": sorted(protect), "n_complete": len(corpus["complete"]), "per_ratio": {}}
    print(f"{'r':>5} {'n':>3} | {'A:ÉT content med/sum':>21} {'share':>6} {'ÉT pooled':>9} {'emptied':>7} "
          f"{'state lost mean':>15} {'0 state lost':>12} | {'B:state lost':>12} {'B cut ÉT':>8} {'other B-A':>9}")
    for r in results["ratios"]:
        rows = [simulate(c["text"], r, protect) for c in corpus["complete"]]
        s = summarize(rows, sec)
        s["other_sections"] = {
            arm: {name: {"median": median([row[arm]["per"].get(name, {}).get("content", 0) for row in rows]),
                         "sum": sum(row[arm]["per"].get(name, {}).get("content", 0) for row in rows)}
                  for name in CANONICAL if name != sec}
            for arm in ("A", "B")}
        s["B_cut_protected"] = sum(1 for row in rows if row["B"]["per"].get(sec, {}).get("content", 0) > 0)
        s["A_cut_protected"] = sum(1 for row in rows if row["A"]["per"].get(sec, {}).get("content", 0) > 0)
        results["per_ratio"][str(r)] = s
        a, b = s["A"], s["B"]
        print(f"{r:5.2f} {s['n']:3d} | {a['content_dropped']['median']:>9}/{a['content_dropped']['sum']:<11} "
              f"{(a['content_dropped']['share_of_all_content_dropped'] or 0):6.2f} "
              f"{(a['section_lines_dropped']['pooled_share'] or 0):9.2f} "
              f"{a['section_emptied']:7d} {a['state_lines_dropped']['mean']:15.2f} {a['zero_state_lost']:12d} | "
              f"{b['state_lines_dropped']['mean']:12.2f} {s['B_cut_protected']:8d} "
              f"{s['B_minus_A']['non_state_dropped_mean']:+9.2f}")
        ba = s["before_all"]
        tot = sum(ba.values()) or 1
        print(f"        body lines before: {ba} | ÉT base share {ba[sec] / tot:.2f} | prefix A={a['etats_dropped_is_prefix']} "
              f"B={b['etats_dropped_is_prefix']} | state lines {s['state_before_all']} lost A {a['state_lines_dropped']['sum']} "
              f"B {b['state_lines_dropped']['sum']} | ÉT state lines {a['section_state_dropped']['before']} lost A "
              f"{a['section_state_dropped']['sum']} B {b['section_state_dropped']['sum']}")
    if args.out:
        ensure_scratch(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("corpus")
    p.add_argument("--arch", required=True)
    p.add_argument("--since", default="2026-11-26")
    p.add_argument("--until", default=None,
                   help="inclusive upper bound on the archive stamp, YYYY-MM-DDTHH-MM-SS")
    p.add_argument("--min-bytes", type=int, default=1024)
    p.add_argument("--exclude-id", action="append",
                   help="complete summary to leave out (<key>@<ts>); repeatable")
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_corpus)
    p = sub.add_parser("journal")
    p.add_argument("--journal-dir", required=True)
    p.add_argument("--days", nargs="+", default=["20261126", "20261127", "20261128", "20261129"])
    p.set_defaults(fn=cmd_journal)
    for name in ("parity", "run"):
        p = sub.add_parser(name)
        p.add_argument("--corpus", required=True)
        p.add_argument("--ratios", required=True)
        p.add_argument("--out")
        if name == "parity":
            p.add_argument("--protect", default="")
            p.add_argument("--dashboard-ts")
            p.add_argument("--tsx-cli")
            p.add_argument("--node")
        else:
            p.add_argument("--protect", default=PROTECT_DEFAULT)
        p.set_defaults(fn=cmd_parity if name == "parity" else cmd_run)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
