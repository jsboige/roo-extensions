#!/usr/bin/env python3
"""Replayable codebase_search probe, through the same MCP interface a seat uses (#4879).

Starts a fresh roo-state-manager child over stdio, from the same entry as a session
host (``build-current`` -> vintage, else ``build/index.js``). It sends ``initialize``,
then one ``tools/call codebase_search`` per case, one after the other. Three separate
things are scored for each case:

  transport  a JSON-RPC answer came back before the client timeout;
  relevance  the expected repo-relative path is in the top 5 (known-answer cases only);
  latency    the wall time stayed within the case budget.

A classified deadline answer (``qdrant_backend_slow`` and the stalled phase) means the
transport worked and the latency failed. It is never read as a relevance verdict.
Snippets are never printed: only paths, counts and the resolution diagnostic.

Cases live in ``codebase-search-probe-cases.json`` next to this file (``--cases``
overrides it). ``${REPO}`` in a workspace stands for this checkout. A case whose
workspace does not exist on this seat is reported ``skipped``.

This is not a load test: each case makes one call, and the cases run one after the
other. Exit codes: 0 every case that ran passed; 1 a case failed; 2 instrument failure
(child would not start or initialize, invalid cases file, or no case ran).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_CASES = HERE / "codebase-search-probe-cases.json"
# Above the server's own deadline (CODEBASE_SEARCH_DEADLINE_MS, 50 s by default), so a
# stalled server answers with its classified deadline before the client gives up.
CLIENT_TIMEOUT_S = 90
TOP_N = 5


def load_client():
    """Reuse the stdio JSON-RPC client of the known-answer probe (McpChild)."""
    spec = importlib.util.spec_from_file_location(
        "probe_semantic_known_answer", HERE / "probe-semantic-known-answer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def norm(path: str) -> str:
    return path.replace("\\", "/").casefold()


def diagnostic(payload: dict) -> dict:
    """The resolution facts that separate a slow backend from a wrong collection."""
    cm = payload.get("content_match") if isinstance(payload.get("content_match"), dict) else {}
    writer = payload.get("collection_writer")
    out = {
        "collection": payload.get("collection"),
        "resolved_by": payload.get("collection_resolved_by"),
        "writer_status": writer.get("status") if isinstance(writer, dict) else writer,
        "liveness_ratio": cm.get("liveness_ratio"),
        "unprobed_candidates": cm.get("unprobed_candidates"),
        "served_build": payload.get("served_build"),
        "coverage_pending": payload.get("coverage_pending"),
        "phase": payload.get("phase"),
        "deadline_ms": payload.get("deadline_ms"),
    }
    return {k: v for k, v in out.items() if v is not None}


def score(case: dict, elapsed_ms: int, payload: dict | None) -> dict:
    """Score one observation. ``payload`` is None when no JSON-RPC answer came back."""
    received = isinstance(payload, dict)
    status = payload.get("status") if received else None
    results = payload.get("results") if received and status == "success" else None
    paths = [norm(r.get("file_path", "")) for r in (results or []) if isinstance(r, dict)]
    expected = case.get("expected")
    # Relevance is judged on a successful answer only: a classified deadline or an error
    # carries no results, and "not in the top 5" would then mislabel the axis.
    relevant = (norm(expected) in paths[:TOP_N]) if expected and status == "success" else None
    timely = elapsed_ms <= case["budget_ms"]
    return {
        "id": case["id"],
        "transport": received,
        "status": status,
        "relevant_top5": relevant,
        "timely": timely,
        "elapsed_ms": elapsed_ms,
        "budget_ms": case["budget_ms"],
        "top5": paths[:TOP_N],
        "diagnostic": diagnostic(payload) if received else {},
        "pass": received and status == "success" and timely and relevant is not False,
    }


def load_cases(path: Path, overrides: dict[str, str]) -> list[dict]:
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        missing = [k for k in ("id", "query", "workspace", "budget_ms") if k not in case]
        if missing or not isinstance(case["budget_ms"], int) or case["budget_ms"] <= 0:
            raise ValueError(f"invalid case {case.get('id')!r}: missing={missing}")
        ws = overrides.get(case["id"], case["workspace"])
        case["workspace"] = ws.replace("${REPO}", str(REPO))
    return cases


def call(child, mod, case: dict) -> tuple[int, dict | None, str | None]:
    """One tools/call. Returns (elapsed_ms, payload or None, transport error class)."""
    args = {"query": case["query"], "workspace": case["workspace"], "limit": TOP_N}
    t0 = time.monotonic()
    try:
        result = child.rpc("tools/call", {"name": "codebase_search", "arguments": args},
                           CLIENT_TIMEOUT_S)
    except TimeoutError:
        return round((time.monotonic() - t0) * 1000), None, "TimeoutError"
    except RuntimeError as exc:
        elapsed = round((time.monotonic() - t0) * 1000)
        if str(exc).startswith("tools/call:"):  # JSON-RPC error: an answer did come back
            return elapsed, {"status": "jsonrpc_error"}, None
        return elapsed, None, "ChildExited"
    elapsed = round((time.monotonic() - t0) * 1000)
    text = "".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
    payload = mod.parse_embedded_json(text)
    return elapsed, payload if isinstance(payload, dict) else {"status": "unparsed"}, None


def start_child(mod, rsm_dir: Path):
    entry, cwd = mod.resolve_child(rsm_dir)
    child = mod.McpChild(entry, cwd)
    try:
        child.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "probe-codebase-search", "version": "1"}},
                  mod.INIT_TIMEOUT_S)
        child.notify("notifications/initialized", {})
    except BaseException:
        child.close()  # main() never receives this child: close it here or it outlives the probe
        raise
    return child


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    ap.add_argument("--only", action="append", default=[], help="case id to run (repeatable)")
    ap.add_argument("--workspace-for", action="append", default=[], metavar="ID=PATH",
                    help="override the workspace of one case on this seat")
    ap.add_argument("--rsm-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        overrides = dict(item.split("=", 1) for item in args.workspace_for)
        cases = load_cases(args.cases, overrides)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"instrument": "fail", "error": type(exc).__name__, "detail": str(exc)[:200]}))
        return 2
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    mod = load_client()
    # Absolute: the child runs with cwd=rsm_dir, so a relative entry would be resolved twice.
    rsm_dir = (args.rsm_dir or mod.DEFAULT_RSM_DIR).resolve()
    child, failed, ran = None, False, 0
    try:
        for case in cases:
            if not Path(case["workspace"]).is_dir():
                print(json.dumps({"id": case["id"], "skipped": "workspace absent on this seat"}))
                continue
            if child is None:
                try:
                    child = start_child(mod, rsm_dir)
                except (OSError, TimeoutError, RuntimeError) as exc:
                    print(json.dumps({"instrument": "fail", "error": type(exc).__name__,
                                      "detail": str(exc)[:200]}))
                    return 2
            elapsed, payload, terr = call(child, mod, case)
            row = score(case, elapsed, payload)
            if terr:
                row["transport_error"] = terr
                child.close()  # a timed-out child may still be busy: never reuse it
                child = None
            ran += 1
            failed |= not row["pass"]
            print(json.dumps(row, ensure_ascii=False))
    finally:
        if child is not None:
            child.close()
    if ran == 0:  # nothing measured (unknown --only id, or every workspace absent): never a 0
        print(json.dumps({"instrument": "fail", "error": "NoCaseRan", "detail": "no case ran on this seat"}))
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
