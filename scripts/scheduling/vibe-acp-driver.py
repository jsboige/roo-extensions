#!/usr/bin/env python3
"""Vibe ACP headless driver — drives vibe-acp.exe (standalone Mistral Vibe CLI,
or the VS Code extension bundle as fallback) over the Zed agent-client-protocol
(ndjson JSON-RPC on stdio).

Lane #3202 (GO user 2026-08-22 via ai-01). The official standalone CLI
(`uv tool install mistral-vibe`, docs.mistral.ai/vibe/code/cli/install-setup)
ships the same ACP server binaries (vibe, vibe-acp, vibe-app-server) and is the
preferred source since 08/10 (user mandate); the VS Code extension bundle is
the legacy fallback. This driver is the missing client:
initialize -> session/new -> session/prompt -> report.

Auth model: vibe-acp.exe consumes the credential store at ~/.vibe, established
once by interactive browser-auth (verified 2026-08-22 extension bundle AND
2026-10-08 standalone CLI 2.26.0: full prompt round-trip headless, stopReason
end_turn, same store — no re-auth needed across the migration).

Usage:
  python vibe-acp-driver.py --cwd D:/CoursIA --prompt "do the thing"
  python vibe-acp-driver.py --cwd D:/CoursIA --prompt-file task.txt --timeout 300
  # WAKE path: dashboard-listener writes the trigger message to a JSON file and
  # start-vibe-worker.ps1 injects its CONTENT into VIBE_WAKE_PAYLOAD (env var
  # avoids quoting issues with markdown). --wake parses that JSON ({content|prompt}).
  python vibe-acp-driver.py --cwd D:/CoursIA --wake

Exit codes:
  0  PROMPT_OK            (LLM round-trip complete)
  2  INITIALIZE_FAILED
  3  SESSION_NEW_FAILED
  4  PROMPT_ERROR         (auth or server error — see stderr)
  5  PROMPT_TIMEOUT
  6  BAD_ARGS / NO_EXE
  7  AGENT_EXITED         (agent process gone before it answered)
  8  MODEL_MISMATCH       (--model asked, another model served: prompt NOT sent)
"""

import argparse
import collections
import glob
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

DEFAULT_TIMEOUT = 300  # 5 min per phase budget for the prompt


def timeout_diagnostics(notifications, t_prompt, timeout):
    """Chronology of session/update notifications for the timeout path.

    One timed-out run must distinguish three causes (TASK ai-01 2026-08-26,
    Vibe volet B): agent still working at the deadline (streaming), API stall
    (long silence before the deadline), or session that never started (zero
    activity). The hint labels the pattern; the measured lines are the evidence.
    """
    counts = collections.Counter()
    last_usage = None
    t_first = t_last = None
    longest_silence = 0.0
    silence_from = silence_to = None
    prev = None
    for t_recv, msg in notifications:
        update = (msg.get("params") or {}).get("update") or {}
        kind = update.get("sessionUpdate") or "non_update"
        counts[kind] += 1
        if kind == "usage_update":
            last_usage = update
        if t_first is None:
            t_first = t_recv
        if prev is not None and t_recv - prev > longest_silence:
            longest_silence = t_recv - prev
            silence_from, silence_to = prev, t_recv
        prev = t_recv
        t_last = t_recv

    activity_total = sum(n for k, n in counts.items() if k != "non_update")
    activity_detail = " ".join(f"{k}={n}" for k, n in counts.most_common())
    deadline = t_prompt + timeout
    lines = [f"=== TIMEOUT DIAGNOSTICS (budget {timeout}s) ==="]
    lines.append(f"activity: {activity_detail or '(none)'}")
    if t_last is None:
        lines.append("timeline: NO session/update ever received")
        hint = ("NO_ACTIVITY — session never started: check auth, MCP connection, "
                "session/new (latency hypothesis is moot)")
    else:
        silence_final = max(0.0, deadline - t_last)
        lines.append(
            f"timeline: first_update=+{t_first - t_prompt:.1f}s "
            f"last_update=+{t_last - t_prompt:.1f}s silence_final={silence_final:.1f}s "
            f"longest_silence={longest_silence:.1f}s"
            + (f" (from +{silence_from - t_prompt:.1f}s to +{silence_to - t_prompt:.1f}s)"
               if silence_to is not None else "")
        )
        if silence_final < min(60.0, timeout * 0.1):
            hint = (f"STREAMING_TO_DEADLINE — activity within {silence_final:.0f}s of "
                    "the deadline: the agent was working; budget/prompt size, not API")
        else:
            hint = (f"STALLED_BEFORE_DEADLINE — no update for {silence_final:.0f}s "
                    "before the deadline: API stall pattern")
    if last_usage is not None:
        lines.append(f"last_usage_update: {json.dumps(last_usage)[:300]}")
    lines.append(f"verdict_hint={hint}")
    return "\n".join(lines)


def find_vibe_acp(explicit: str) -> str:
    """Locate vibe-acp.exe: explicit path, else standalone CLI, else extension.

    Discovery order (CLI migration, user mandate 08/10):
      1. explicit --exe (unchanged, strongest operator intent);
      2. `vibe-acp` on PATH (uv tool install / pip install mistral-vibe);
      3. uv default location (~/.local/bin — `uv tool install` on Windows);
      4. newest mistral VS Code extension dir (legacy source, kept as
         fallback so machines without the standalone CLI keep working).
    The standalone CLI (2.26.0) is maintained and survives the extension
    uninstall; the extension bundle (1.23.0) is a stale binary source.
    Same credential store either way (~/.vibe, measured 08/10: full
    headless round-trip on the CLI binary with pre-existing auth).
    """
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        return ""
    exe = shutil.which("vibe-acp")
    if exe and os.path.isfile(exe):
        return exe
    uv_default = os.path.expandvars(r"%USERPROFILE%\.local\bin\vibe-acp.exe")
    if os.path.isfile(uv_default):
        return uv_default
    pattern = os.path.expandvars(
        r"%USERPROFILE%\.vscode\extensions\mistralai.mistral-vibe-code-*"
    )
    candidates = []
    for ext_dir in glob.glob(pattern):
        exe = os.path.join(ext_dir, "bin", "vibe-acp.exe")
        if os.path.isfile(exe):
            candidates.append(exe)
    # getmtime, not lexicographic max: "0.9.0" > "0.10.0" as strings.
    return max(candidates, key=os.path.getmtime) if candidates else ""


_CONTRACT_MARKER = "provenance: idle-picker"


def resolve_session_cwd(cli_cwd: str, prompt_text: str) -> str:
    """Session cwd for session/new: the grain worktree named by the payload.

    session/new WALKS its cwd, and `--cwd` is the WORKSPACE. That workspace
    accumulates nested worktrees (`.claude/worktrees/*`), so the walk is
    unbounded in the thing it scans: measured 2026-09-12, D:/dev/CoursIA held
    ~3.2M entries (2.4M of them under `.claude/worktrees`, 127 registered
    worktrees) and session/new never answered — 45 s silent, then 180 s, then
    330 s, no error, no notification, no reply. The driver's 30 s budget turned
    that into SESSION_NEW_FAILED:null and the lane lost every run for 13 h.

    The grain payload carries the worktree on a stable line (`worktree: <path>`),
    emitted by the queue template in refresh-vibe-queue.py (#3609) — 12k entries
    for the same repository, and session/new answers in 3.5 s. The feeder relays
    the payload verbatim: it does not inject the line, so the coverage of this
    resolution is exactly the grains cut by that organ. A historical or
    hand-written grain without the line falls back to cli_cwd (and the workspace
    walk above). Falling back when the line is absent or the path does not exist
    keeps manual runs (`--prompt`, `--cwd`) working exactly as before.

    The line is only authoritative where its PRODUCER owns it. The idle-picker
    composes `titre + corps d'issue (jusqu'a 4000 car.) + son propre bloc`, so
    the body sits BEFORE the contract — and a body merely *documenting* the
    format (`worktree: D:/dev/CoursIA`, an existing directory) would win the
    first-match scan and hand session/new back the 3.75M-entry workspace, with
    no WARN, since the path exists. The producer therefore delimits its block
    with a provenance marker, and when that marker is present only the block is
    scanned. Payloads without it (grains) keep the historical resolution.
    """
    region = prompt_text
    # rfind: the picker APPENDS its block, so the last marker is the producer's.
    # A body recopying the marker stays before it and cannot become the contract.
    idx = prompt_text.lower().rfind(_CONTRACT_MARKER)
    if idx != -1:
        region = prompt_text[idx:]
    for line in region.splitlines():
        # One contract: `worktree:`. No producer in the repo emits a `cwd:` line
        # in a payload, and accepting one made any grain prose line that looks
        # like `cwd: <existing dir>` a silent session redirect.
        m = re.match(r"\s*worktree\s*:\s*(\S+)", line, re.IGNORECASE)
        if not m:
            continue
        candidate = m.group(1).strip().strip("\"'")
        if os.path.isdir(candidate):
            return candidate
        print(f"WARN: payload worktree not a directory: {candidate!r}", file=sys.stderr)
    if idx != -1:
        # A contract block that names no usable worktree is malformed, not
        # "absent": say so, rather than falling back silently to the workspace.
        print("WARN: idle-picker contract block carries no usable `worktree:` line", file=sys.stderr)
    return cli_cwd


def model_config(session_result):
    """`(id, current, offered)` of the session's model option, or None.

    `session/new` returns `configOptions`, one entry of which describes the model.
    None means the client declares no such option: unknown, not wrong.
    """
    for opt in (session_result or {}).get("configOptions") or []:
        if isinstance(opt, dict) and opt.get("id") == "model":
            offered = [o.get("value") for o in opt.get("options") or []
                       if isinstance(o, dict) and o.get("value")]
            return opt["id"], opt.get("currentValue"), offered
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Drive Mistral Vibe headless via ACP")
    ap.add_argument("--exe", default="", help="Path to vibe-acp.exe (auto-discovered if empty)")
    ap.add_argument("--cwd", required=True, help="Working directory for the session")
    ap.add_argument("--prompt", default="", help="Prompt text")
    ap.add_argument("--prompt-file", default="", help="Read prompt from file")
    ap.add_argument("--wake", action="store_true",
                    help="Take the prompt from VIBE_WAKE_PAYLOAD (set by start-vibe-worker.ps1 on a [WAKE-VIBE])")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Prompt budget in seconds")
    ap.add_argument("--model", default="",
                    help="Model id to pin for this session; another served model ends the run "
                         "before the prompt is sent (exit 8)")
    ap.add_argument("--dry-run", action="store_true", help="Print the invocation, do not run")
    args = ap.parse_args()

    exe = find_vibe_acp(args.exe)
    if not exe:
        print("ERROR: vibe-acp.exe not found (no --exe, no extension match)", file=sys.stderr)
        return 6
    if not os.path.isdir(args.cwd):
        print(f"ERROR: --cwd does not exist: {args.cwd}", file=sys.stderr)
        return 6

    if args.prompt_file:
        with open(args.prompt_file, encoding="utf-8") as f:
            prompt_text = f.read().strip()
    else:
        prompt_text = args.prompt.strip()
    wake_payload = os.environ.get("VIBE_WAKE_PAYLOAD", "")
    # Contract (start-vibe-worker.ps1:180): the env var holds the payload CONTENT
    # (not its path). A path is tolerated as a secondary contract for manual runs.
    if not prompt_text and args.wake and wake_payload:
        raw = ""
        if os.path.isfile(wake_payload):
            with open(wake_payload, encoding="utf-8") as f:
                raw = f.read()
        elif wake_payload.lstrip().startswith("{"):
            raw = wake_payload
        if raw:
            try:
                payload = json.loads(raw)
                prompt_text = payload.get("content", payload.get("prompt", "")).strip()
            except (json.JSONDecodeError, AttributeError):
                prompt_text = ""
    if not prompt_text:
        if args.wake:
            print(f"ERROR: --wake but VIBE_WAKE_PAYLOAD unusable: {wake_payload!r}", file=sys.stderr)
        print("ERROR: no prompt (--prompt, --prompt-file, or VIBE_WAKE_PAYLOAD)", file=sys.stderr)
        return 6

    session_cwd = resolve_session_cwd(args.cwd, prompt_text)
    if session_cwd != args.cwd:
        print(f"session cwd: {session_cwd} (grain worktree, from payload — NOT {args.cwd})")

    if args.dry_run:
        print(f"DRY-RUN exe={exe}")
        print(f"DRY-RUN cwd={session_cwd}")
        print(f"DRY-RUN WORKSPACE_PATH={os.path.abspath(args.cwd)}")
        print(f"DRY-RUN timeout={args.timeout}s")
        print(f"DRY-RUN model={args.model or '(client default)'}")
        print(f"DRY-RUN prompt ({len(prompt_text)} chars): {prompt_text[:200]}")
        return 0

    # #5870 — the Vibe client launches its roo-state-manager MCP server from
    # ~/.vibe/config.toml with `cwd` = the server package folder. mcp-wrapper.cjs
    # forwards `WORKSPACE_PATH: process.env.WORKSPACE_PATH || originalCwd`, so
    # without this variable the default workspace is the server's own folder and
    # an append that names no `workspace` lands on `workspace-roo-state-manager`
    # (measured 27/12: seven grain reports there, author myia-po-2025). The
    # worker takes its workspace from its environment — `--cwd`, the workspace
    # root — never from the session cwd (a grain worktree) nor the model's memory.
    child_env = dict(os.environ)
    child_env["WORKSPACE_PATH"] = os.path.abspath(args.cwd)

    # The client resolves an unknown or renamed `active_model` to its default with
    # a mere notice, so the pin goes through the environment AND is checked against
    # what session/new declares, below.
    if args.model:
        child_env["VIBE_ACTIVE_MODEL"] = args.model

    proc = subprocess.Popen(
        [exe],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=session_cwd,
        env=child_env,
    )
    lines = queue.Queue()
    # Always read this through list(): the stderr_reader thread below can outlive
    # proc.kill(), because kill() reaps only the direct child -- a descendant
    # holding the inherited stderr handle keeps the pipe open and the thread
    # appending. Iterating a deque that is being appended to raises
    # "RuntimeError: deque mutated during iteration", which turns a classified
    # exit code into a traceback. Measured (2026-09-14): the mutation lands after
    # 35 597 iterations when a descendant holds the pipe, never without one.
    stderr_tail = collections.deque(maxlen=40)

    def reader():
        for line in proc.stdout:
            lines.put(line.rstrip())

    def stderr_reader():
        # Drain stderr or the child blocks once the OS pipe buffer fills.
        for line in proc.stderr:
            stderr_tail.append(line.rstrip())

    reader_thread = threading.Thread(target=reader, daemon=True)
    reader_thread.start()
    threading.Thread(target=stderr_reader, daemon=True).start()
    agent_exit = {}

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def fs_resolve(path):
        """Resolve an agent-supplied path, refusing anything outside the session worktree.

        The driver runs unattended: an agent asking to read C:/Users/.../.env
        or to write outside the working copy must be refused, not served.
        Declaring the fs capability is not handing over the filesystem.

        The root is `session_cwd` (the grain worktree when the payload names
        one), not `--cwd`: rooting on `--cwd` served relative paths OUTSIDE the
        worktree -- silently, in the very tree the payload forbids writing --
        and refused absolute paths INTO it. Same root as `Popen(cwd=...)` and
        `session/new`, so "the run operates in the worktree" stays one decision.
        """
        root = os.path.realpath(session_cwd)
        full = os.path.realpath(os.path.join(root, path))
        if full != root and not full.startswith(root + os.sep):
            raise PermissionError(f"path outside session worktree ({root}): {path}")
        return full

    def answer_fs_request(msg, method):
        """Serve the two fs methods we advertise in clientCapabilities.

        `initialize` declares fs.readTextFile/writeTextFile; before this the
        driver implemented neither, so the agent fell back to shell and burned
        the prompt's command budget on `cat`/`sed`. Measured ai-01 2026-08-29:
        16 read + 14 write requests across 12 runs, all refused -32601.
        """
        params = msg.get("params") or {}
        try:
            full = fs_resolve(params.get("path") or "")
            if method == "fs/read_text_file":
                with io.open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                # ACP allows a 1-based line window; absent means the whole file.
                line, limit = params.get("line"), params.get("limit")
                if line is not None or limit is not None:
                    rows = text.splitlines(keepends=True)
                    start = max(0, (line or 1) - 1)
                    rows = rows[start:start + limit] if limit else rows[start:]
                    text = "".join(rows)
                result = {"content": text}
            else:
                parent = os.path.dirname(full)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with io.open(full, "w", encoding="utf-8", newline=chr(10)) as fh:
                    fh.write(params.get("content") or "")
                result = {}
        except (PermissionError, OSError, ValueError) as exc:
            send({"jsonrpc": "2.0", "id": msg["id"],
                  "error": {"code": -32602, "message": f"{method}: {exc}"}})
            print(f"fs refused: {method} {params.get('path')!r} — {exc}",
                  file=sys.stderr)
            return
        # Trace symetrique de "permission granted" : sans elle, un log sans
        # "fs refused" ne distingue pas "servi" de "jamais demande".
        if method.endswith("read_text_file"):
            size = len(result.get("content", ""))
        else:
            size = len(params.get("content") or "")
        print(f"fs served: {method} {params.get('path')!r} {size}c", file=sys.stderr)
        send({"jsonrpc": "2.0", "id": msg["id"], "result": result})

    def answer_request(msg):
        """Repondre a une requete ENTRANTE de l'agent.

        ACP est bidirectionnel : l'agent nous envoie des requetes (method + id),
        au premier rang desquelles session/request_permission avant d'executer un
        outil. Une requete laissee sans reponse bloque l'agent DEFINITIVEMENT --
        il attend notre reponse pendant que nous attendons la sienne. Signature
        mesuree : last_update fige juste apres les tool_call, puis silence
        jusqu'au deadline (ai-01 2026-08-29 : 3 tool_call -> mort a T+9.0s).
        """
        method = msg.get("method")
        if method in ("fs/read_text_file", "fs/write_text_file"):
            answer_fs_request(msg, method)
            return
        if method == "session/request_permission":
            options = ((msg.get("params") or {}).get("options")) or []
            pick = None
            for kind in ("allow_always", "allow_once"):
                pick = next((o for o in options if o.get("kind") == kind), None)
                if pick:
                    break
            if pick is None and options:
                pick = options[0]
            if pick:
                result = {"outcome": {"outcome": "selected",
                                      "optionId": pick.get("optionId")}}
                # Trace d'audit : le driver tourne sans surveillance, chaque
                # autorisation accordee doit rester lisible dans le log.
                print(f"permission granted: req_id={msg.get('id')} "
                      f"kind={pick.get('kind')} option={pick.get('optionId')}",
                      file=sys.stderr)
            else:
                result = {"outcome": {"outcome": "cancelled"}}
                print("permission request had no options — cancelled",
                      file=sys.stderr)
            send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            return
        # Toute autre requete entrante : repondre une erreur plutot que de
        # laisser l'agent attendre indefiniment.
        send({"jsonrpc": "2.0", "id": msg["id"],
              "error": {"code": -32601, "message": f"method not handled: {method}"}})
        print(f"unhandled inbound request: {method}", file=sys.stderr)

    def recv_response(rid, timeout):
        deadline = time.time() + timeout
        notifications = []
        while time.time() < deadline:
            try:
                line = lines.get(timeout=0.3)
            except queue.Empty:
                # A dead agent never answers. Without this check the driver sat
                # out the whole budget -- 6000 s for a prompt -- holding the
                # feeder's single worker slot (po-2025 2026-11-28, g4-gametheory-2:
                # vibe-acp gone, driver alive until killed by hand).
                if proc.poll() is None:
                    continue
                # Let the reader hand over what it read before EOF, then stop
                # once the queue is really empty. Bounded: a descendant holding
                # stdout open keeps the reader alive (see stderr_tail above).
                reader_thread.join(timeout=2)
                if not lines.empty():
                    continue
                agent_exit["rc"] = proc.returncode
                agent_exit["at"] = time.time()
                print(f"agent exited rc={proc.returncode} while waiting for id={rid}",
                      file=sys.stderr)
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            # ORDRE CRITIQUE : le champ "method" discrimine AVANT l'id.
            # L'agent numerote ses propres requetes dans un espace d'ids
            # DISJOINT du notre : sa 3e requete porte id=3, exactement comme
            # notre session/prompt. Tester l'id en premier fait passer une
            # requete entrante pour notre reponse -> KeyError 'result'.
            # Mesure ai-01 2026-08-29 : A1-1 (3 permissions) plante, A1-2
            # (1 permission) passe. Un message porteur de "method" est une
            # requete ou une notification, jamais une reponse.
            if msg.get("method"):
                if msg.get("id") is not None:
                    answer_request(msg)
                notifications.append((time.time(), msg))
                continue
            if msg.get("id") == rid:
                return msg, notifications
            notifications.append((time.time(), msg))
        return None, notifications

    t0 = time.time()

    send({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}},
        },
    })
    # 300 s, not 120 (measured 2026-12-28, po-2025): the tick's /usage probe answered initialize
    # in 19 s by hand, then met INITIALIZE_FAILED: null at 07:36Z, 07:51Z and 08:45Z while a
    # dozen build processes held the host -- the agent did not answer inside 120 s, and the tick
    # held every launch on a plan it could not read. 120 s, not 30 (incident 2026-10-19): 9
    # dispatches of the day died at exactly the 30 s mark with INITIALIZE_FAILED: null -- the
    # agent never answered initialize (uv-shim cold start under machine load; baseline 17-18/10:
    # 0 failures on 9 runs).
    init, _ = recv_response(1, 300)
    if not init or "result" not in init:
        tail = " | ".join(list(stderr_tail)[-6:])[-400:]
        print(f"INITIALIZE_FAILED: {json.dumps(init)[:400]}"
              + (f" | agent stderr tail: {tail}" if tail else ""),
              file=sys.stderr)
        proc.kill()
        return 2

    # mcpServers is a required field (pydantic); empty list lets the user-level
    # config.toml servers load (verified behavior 2026-08-22).
    send({
        "jsonrpc": "2.0", "id": 2, "method": "session/new",
        "params": {"cwd": session_cwd, "mcpServers": []},
    })
    # 90 s, not 30: session/new BLOCKS on the session's MCP servers starting up.
    #
    # Two distinct events the same night (13/09) -- they are not one measurement:
    #  - probe run, 23:00Z, cwd = the grain worktree: initialize answered in 2.0 s,
    #    session/new in 22.4 s (75 % of the old 30 s budget), then the session
    #    reported "MCP servers failed to connect: playwright: ExceptionGroup;
    #    searxng: Timed out while waiting for response to ClientRequest (15.0 s)".
    #    That run DID answer: it measures the latency the budget must absorb, it
    #    does not prove 30 s insufficient.
    #  - the scheduled run of the same night: SESSION_NEW_FAILED:null, no reply at
    #    all, and no session/new duration measured for it -- so 30 s is not proven
    #    to be its cause. What is established is that "no reply" and "too slow"
    #    share one signature here, which is exactly why the failure path below now
    #    prints the notifications and the server's stderr. The raise buys headroom
    #    over the 22.4 s measured; it does not claim a diagnosis it never had.
    # 300 s, not 90 (measured 2026-12-28, po-2025 08:42:36Z): under the load of a dozen build
    # processes the session answered initialize and did not finish session/new inside 90 s --
    # `npx @playwright/mcp`, one of the session's config.toml servers, was still starting 2 min
    # 16 s in, and the tick held every launch on an unreadable plan.
    sess, notifications = recv_response(2, 300)
    if not sess or "result" not in sess:
        detail = "no reply within budget" if sess is None else json.dumps(sess)[:400]
        print(f"SESSION_NEW_FAILED: {detail}", file=sys.stderr)
        for _ts, msg in notifications:
            print(f"notify: {json.dumps(msg)[:300]}", file=sys.stderr)
        for line in list(stderr_tail):
            print(f"stderr: {line[:200]}", file=sys.stderr)
        proc.kill()
        return 3
    session_id = sess["result"].get("sessionId", "?")
    declared = model_config(sess["result"])
    served = declared[1] if declared else None
    if args.model and declared and served != args.model:
        # Second chance before giving up: ask the open session for the model.
        send({"jsonrpc": "2.0", "id": 5, "method": "session/set_config_option",
              "params": {"sessionId": session_id, "configId": declared[0],
                         "value": args.model}})
        changed, _ = recv_response(5, 30)
        refreshed = model_config((changed or {}).get("result"))
        served = refreshed[1] if refreshed else served
    print(f"session: {session_id} mode={sess['result'].get('modes', {}).get('currentModeId', '?')} "
          f"model={served or 'undeclared'}")
    if args.model and declared and served != args.model:
        # A run on the wrong generation spends the plan for nothing: stop here,
        # before the first prompt token.
        print(f"MODEL_MISMATCH: asked {args.model}, served {served} "
              f"(offered: {', '.join(declared[2]) or 'none'})", file=sys.stderr)
        proc.kill()
        return 8

    t_prompt = time.time()
    send({
        "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
        "params": {"sessionId": session_id,
                   "prompt": [{"type": "text", "text": prompt_text}]},
    })
    resp, notifications = recv_response(3, args.timeout)
    elapsed = time.time() - t0

    mcp_failures = []
    final_text = []
    for _ts, msg in notifications:
        update = (msg.get("params") or {}).get("update") or {}
        content = update.get("content") or {}
        if isinstance(content, list):
            # ACP session/update may send content as a list of typed blocks
            # (e.g. [{"type": "text", "text": "..."}]) instead of a plain dict.
            text = "".join(
                block.get("text", "") for block in content if isinstance(block, dict)
            )
        else:
            text = content.get("text", "")
        if "failed to connect" in text:
            mcp_failures.append(text[:200])
        if update.get("sessionUpdate") == "agent_message_chunk" and text:
            final_text.append(text)
    last_usage = None
    for _ts, msg in notifications:
        upd = (msg.get("params") or {}).get("update") or {}
        if upd.get("sessionUpdate") == "usage_update":
            last_usage = upd

    verdict_extra = ""
    if mcp_failures:
        verdict_extra = f" mcp_failures={len(mcp_failures)}"
        for failure in mcp_failures:
            print(f"mcp failure: {failure}", file=sys.stderr)

    try:
        send({"jsonrpc": "2.0", "id": 4, "method": "session/close",
              "params": {"sessionId": session_id}})
        time.sleep(0.5)
    except (BrokenPipeError, OSError):
        pass
    proc.kill()

    if resp is None and agent_exit:
        print(f"AGENT_EXITED rc={agent_exit['rc']} "
              f"after {agent_exit['at'] - t_prompt:.1f}s of a {args.timeout}s prompt budget",
              file=sys.stderr)
        for line in list(stderr_tail):
            print(f"stderr: {line[:200]}", file=sys.stderr)
        return 7
    if resp is None:
        print(f"PROMPT_TIMEOUT after {args.timeout}s", file=sys.stderr)
        print(timeout_diagnostics(notifications, t_prompt, args.timeout), file=sys.stderr)
        for line in list(stderr_tail):
            print(f"stderr: {line[:200]}", file=sys.stderr)
        return 5
    error = resp.get("error")
    if error:
        print(f"PROMPT_ERROR code={error.get('code')} message={error.get('message')} "
              f"data={json.dumps(error.get('data'))[:400]}", file=sys.stderr)
        for line in list(stderr_tail):
            print(f"stderr: {line[:200]}", file=sys.stderr)
        return 4

    usage = (resp.get("result") or {}).get("usage") or {}
    cost = (last_usage or {}).get("cost") or {}
    print(f"PROMPT_OK elapsed={elapsed:.1f}s stop={resp['result'].get('stopReason')} "
          f"tokens_in={usage.get('inputTokens')} tokens_out={usage.get('outputTokens')} "
          f"cached={usage.get('cachedReadTokens')} model={served or 'undeclared'} "
          f"cost={cost.get('amount')} {cost.get('currency')}{verdict_extra}")
    answer = "".join(final_text).strip()
    if answer:
        print(f"answer: {answer[:500]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
