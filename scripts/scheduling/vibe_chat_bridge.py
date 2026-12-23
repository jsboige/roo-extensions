#!/usr/bin/env python3
"""vibe_chat_bridge.py - serve the official Mistral Vibe client as a local chat endpoint.

Why: the nb_coder harness (mcps/internal/servers/sk-agent/harness/nb_coder) turns an issue
into a notebook that is executed, gated, independently verified and opened as a PR. Its
producer is any sk-agent agent, i.e. any OpenAI-compatible endpoint. The Vibe plan is only
reachable through Mistral's own client, so this process runs that client in its headless mode
(`vibe -p`), one run per request, and answers in the chat-completions shape.

What it is not: a proxy to api.mistral.ai. The key is never read here, no request is
forged; the official client does the call, on the account's own seat, for our own work.

Contract
- loopback only, `POST /v1/chat/completions`, `GET /v1/models`, `GET /health`;
- text in, text out: a request with `tools` or `stream` is refused (400), never degraded;
- the served model is read back from the run's export: a run served by another model is a
  502 `model_mismatch`, never an answer;
- a conversation whose history is exactly what a previous answer left is continued with
  `--resume` (the provider's prompt cache then serves the history); any other history is
  sent as a transcript in a new session;
- every run leaves one line in the ledger (tokens, outcome, CoursIA issue when the prompt
  names one). No prompt text, no answer text, no key.

Usage
  python scripts/scheduling/vibe_chat_bridge.py --port 8391 --home <VIBE_HOME> --ledger <jsonl>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_MODEL = "mistral-5-0-flash"
DEFAULT_PORT = 8391
DEFAULT_TIME_LIMIT_S = 1400
# A tool call is refused by the client, then the model answers: that needs a few turns.
MAX_TURNS = 4
INFRA = "infrastructure_failure"      # the client's own name for a run that never reached the model
INFRA_PAUSE_S = 5
# The client keeps advertising its core tools even when they are filtered out (measured on
# 3.2.7 with `--disabled-tools '*'`): the instruction is what keeps a run to one turn.
NO_TOOL_RULE = ("Aucun outil n'est utilisable dans cette session. N'appelle jamais d'outil : "
                "réponds directement par le texte demandé.")
HOME_CONFIG = """\
# Written by vibe_chat_bridge.py: a producer that only reads its prompt and answers.
active_model = "{model}"
enable_mcp = false
enable_connectors = false
enable_auto_approve = false
experimental_enable_registry_skills = false
include_project_context = false
enable_update_checks = false
disabled_plugins = ["*"]
disabled_skills = ["*"]

[session_logging]
enabled = true
generate_titles = false
"""
ISSUE_RE = re.compile(r"CoursIA#(\d+)")
RATE_LIMIT_RE = re.compile(r"\b429\b|rate.?limit|too many requests", re.I)
PLAN_RE = re.compile(r"quota|usage limit|plan limit|out of credit|\b402\b", re.I)
SECRET_ENV_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|AUTH", re.I)


class BridgeError(Exception):
    """A request the bridge refuses, or a run that gave no answer."""

    def __init__(self, status: int, kind: str, message: str):
        super().__init__(message)
        self.status, self.kind, self.message = status, kind, message


def text_of(content) -> str:
    """The text of a chat message; anything but text is refused, never dropped."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for part in content:
        if not isinstance(part, dict) or part.get("type") != "text":
            raise BridgeError(400, "unsupported_content", "only text content is supported")
        parts.append(part.get("text") or "")
    return "".join(parts)


def split_messages(messages: list) -> tuple[str, list[tuple[str, str]]]:
    """(system text, [(role, text)...]); the last turn must be the user's."""
    system, turns = [], []
    for m in messages or []:
        role, text = m.get("role"), text_of(m.get("content"))
        if role in ("system", "developer"):
            system.append(text)
        elif role in ("user", "assistant"):
            turns.append((role, text))
        else:
            raise BridgeError(400, "unsupported_role", f"unsupported message role: {role!r}")
    if not turns or turns[-1][0] != "user":
        raise BridgeError(400, "no_user_turn", "the last message must be a user message")
    return "\n\n".join(system), turns


def history_key(model: str, system: str, turns: list[tuple[str, str]]) -> str:
    return hashlib.sha256(
        json.dumps([model, system, turns], ensure_ascii=False).encode("utf-8")).hexdigest()


def transcript(turns: list[tuple[str, str]]) -> str:
    """A history the client cannot resume, as one prompt that states what it is."""
    if len(turns) == 1:
        return turns[0][1]
    label = {"user": "UTILISATEUR", "assistant": "TOI (réponse déjà donnée)"}
    past = "\n\n".join(f"### {label[r]}\n{t}" for r, t in turns[:-1])
    return (f"Échange déjà tenu dans cette conversation :\n\n{past}\n\n"
            f"### Message auquel tu réponds maintenant\n{turns[-1][1]}")


def child_env(home: Path) -> dict:
    """The seat's environment without its secrets; MISTRAL_API_KEY is the client's own."""
    env = {k: v for k, v in os.environ.items()
           if k == "MISTRAL_API_KEY" or not SECRET_ENV_RE.search(k)}
    env["VIBE_HOME"] = str(home)
    return env


def answer_of(items) -> str:
    """The text of the run's last assistant message."""
    for item in reversed(items if isinstance(items, list) else []):
        if item.get("type") == "message" and item.get("role") == "assistant":
            return "".join(c.get("text") or "" for c in item.get("content") or []
                           if c.get("type") == "text")
    return ""


class VibeRunner:
    """Runs the official client once and returns {text, model, usage, outcome, ...}."""

    def __init__(self, vibe: str, home: Path, workdir: Path, thinking: str, time_limit: int):
        self.vibe, self.home, self.workdir = vibe, home, workdir
        self.thinking, self.time_limit = thinking, time_limit

    def command(self, out: Path, model: str, session: str, resume: bool) -> list[str]:
        cmd = [self.vibe, "--workdir", str(self.workdir),
               "--prompt-file", str(out / "prompt.md"),
               "--system-prompt-file", str(out / "system.md"),
               "--disabled-tools", "*", "--approval-policy", "ask",
               "--max-turns", str(MAX_TURNS), "--time-limit", str(self.time_limit),
               "--output", "json", "--output-dir", str(out / "run")]
        # model and thinking are fixed when a session is born; the client refuses to change them
        return cmd + (["--resume", session] if resume else
                      ["--session-id", session, "--model", model, "--thinking", self.thinking])

    def run(self, system: str, prompt: str, model: str, session: str, resume: bool) -> dict:
        with tempfile.TemporaryDirectory(prefix="vibe-bridge-") as tmp:
            out = Path(tmp)
            (out / "run").mkdir()
            (out / "prompt.md").write_text(prompt, encoding="utf-8", newline="\n")
            (out / "system.md").write_text(f"{system}\n\n{NO_TOOL_RULE}".strip() + "\n",
                                           encoding="utf-8", newline="\n")
            try:
                p = subprocess.run(self.command(out, model, session, resume),
                                   capture_output=True, stdin=subprocess.DEVNULL,
                                   env=child_env(self.home), timeout=self.time_limit + 60)
            except subprocess.TimeoutExpired:
                raise BridgeError(504, "timeout",
                                  f"the client outlived its {self.time_limit}s limit") from None
            stderr = p.stderr.decode("utf-8", "replace").strip()
            export = out / "run" / "export.json"
            if not export.is_file():
                raise BridgeError(502, "no_export", f"rc={p.returncode}: {stderr[-400:]}")
            rec = json.loads(export.read_text(encoding="utf-8"))
            try:
                items = json.loads(p.stdout.decode("utf-8", "replace") or "[]")
            except ValueError:
                items = []
            return {"rc": p.returncode, "text": answer_of(items),
                    "model": (rec.get("config") or {}).get("active_model"),
                    "outcome": rec.get("outcome"), "stop_reason": rec.get("stop_reason"),
                    "error": rec.get("error"), "usage": rec.get("usage") or {},
                    "stderr": stderr[-400:]}


def check_run(run: dict, model: str) -> None:
    """Raise unless the run is an answer of the requested model."""
    if run["model"] != model and (run["model"] or run["outcome"] == "finished"):
        raise BridgeError(502, "model_mismatch",
                          f"asked for {model}, the client ran {run['model']}")
    detail = f"{run['outcome']} / {run['stop_reason']} / {run['error']} / {run['stderr']}"
    if run["outcome"] != "finished":
        if PLAN_RE.search(detail):
            raise BridgeError(429, "plan_exhausted", detail)
        if RATE_LIMIT_RE.search(detail):
            raise BridgeError(429, "rate_limited", detail)
        if run["outcome"] == "time_limit" or "time_limit" in str(run["stop_reason"]):
            raise BridgeError(504, "timeout", detail)
        raise BridgeError(502, "run_failed", detail)
    if not run["text"].strip():
        raise BridgeError(502, "empty_answer", detail)


class Bridge:
    def __init__(self, runner, models: list[str], ledger: Path | None, max_parallel: int):
        self.runner, self.models, self.ledger = runner, models, ledger
        self._slots = threading.BoundedSemaphore(max_parallel)
        self._lock = threading.Lock()
        self._sessions: dict[str, str] = {}

    def _record(self, **fields) -> None:
        if self.ledger is None:
            return
        line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           **fields}, ensure_ascii=False)
        with self._lock, open(self.ledger, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")

    def complete(self, body: dict) -> dict:
        model = body.get("model")
        if model not in self.models:
            raise BridgeError(404, "unknown_model", f"served models: {', '.join(self.models)}")
        if body.get("stream"):
            raise BridgeError(400, "unsupported", "streaming is not supported")
        if body.get("tools") or body.get("functions"):
            raise BridgeError(400, "unsupported", "tool calls are not supported")
        system, turns = split_messages(body.get("messages"))
        with self._lock:
            # popped, not read: a session continued once no longer holds this history, so a
            # second branch from the same point must start its own session
            session = self._sessions.pop(history_key(model, system, turns[:-1]), None)
        resume = session is not None
        session = session or str(uuid.uuid4())
        prompt = turns[-1][1] if resume else transcript(turns)
        issue = ISSUE_RE.search("\n".join(t for _, t in turns))
        entry = {"issue": int(issue.group(1)) if issue else None, "model": model,
                 "session": session, "resumed": resume, "prompt_chars": len(prompt)}
        t0, run, failure = time.monotonic(), {}, None
        try:
            with self._slots:
                t0 = time.monotonic()
                run = self.runner.run(system, prompt, model, session, resume)
                if run["outcome"] == INFRA and not run["usage"]:
                    # the client stopped before any model turn (two clients starting on a new home, measured
                    # 2026-12-22): nothing was spent, one more try in a session of its own
                    entry["infra_retry"] = True
                    time.sleep(INFRA_PAUSE_S)
                    session = entry["session"] = str(uuid.uuid4())
                    entry["resumed"], prompt = False, transcript(turns)
                    run = self.runner.run(system, prompt, model, session, False)
            check_run(run, model)
        except BridgeError as exc:
            failure = exc.kind
            raise
        except Exception as exc:
            failure = type(exc).__name__
            raise
        finally:
            self._record(**entry, seconds=round(time.monotonic() - t0, 1), failure=failure,
                         outcome=run.get("outcome"), usage=run.get("usage"),
                         answer_chars=len(run.get("text") or ""))
        with self._lock:
            self._sessions[history_key(model, system,
                                       [*turns, ("assistant", run["text"])])] = session
        usage = run["usage"]
        return {"id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion",
                "created": int(time.time()), "model": run["model"],
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": run["text"]}}],
                "usage": {"prompt_tokens": usage.get("input_tokens", 0),
                          "completion_tokens": usage.get("output_tokens", 0),
                          "total_tokens": usage.get("total_tokens", 0),
                          "prompt_tokens_details":
                              {"cached_tokens": usage.get("cached_input_tokens", 0)}}}


def make_handler(bridge: Bridge):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _local(self) -> bool:
            # a web page can reach a loopback port: through a rebound name it carries that name,
            # directly it carries an Origin (no API client sends one)
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if host in ("127.0.0.1", "localhost") and not self.headers.get("Origin"):
                return True
            self.close_connection = True      # the unread body must not be parsed as a next request
            self._send(403, {"error": {"message": "loopback only", "type": "forbidden"}})
            return False

        def do_GET(self):
            if not self._local():
                return
            if self.path == "/health":
                self._send(200, {"status": "ok", "models": bridge.models})
            elif self.path == "/v1/models":
                self._send(200, {"object": "list", "data": [
                    {"id": m, "object": "model", "owned_by": "mistral-vibe"}
                    for m in bridge.models]})
            else:
                self._send(404, {"error": {"message": "not found", "type": "not_found"}})

        def do_POST(self):
            if not self._local():
                return
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path != "/v1/chat/completions":
                self._send(404, {"error": {"message": "not found", "type": "not_found"}})
                return
            try:
                self._send(200, bridge.complete(json.loads(raw.decode("utf-8"))))
            except BridgeError as exc:
                self._send(exc.status, {"error": {"message": exc.message, "type": exc.kind,
                                                  "code": exc.kind}})
            except ValueError as exc:
                self._send(400, {"error": {"message": str(exc), "type": "bad_request"}})

        def log_message(self, fmt, *args):
            sys.stderr.write(f"{datetime.now(timezone.utc):%H:%M:%SZ} {fmt % args}\n")

    return Handler


def prepare_home(home: Path, model: str) -> None:
    """A client home that loads no MCP server, no skill and no fleet instructions.

    The seat's own ~/.vibe is never read nor written: its AGENTS.md asks for dashboard and
    inbox reads that a producer must not do on every request."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(HOME_CONFIG.format(model=model), encoding="utf-8",
                                      newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--home", type=Path, required=True, help="dedicated VIBE_HOME, never ~/.vibe")
    ap.add_argument("--ledger", type=Path, default=None, help="JSONL, one line per run")
    ap.add_argument("--model", action="append", default=None,
                    help=f"served model alias, repeatable (default: {DEFAULT_MODEL})")
    ap.add_argument("--thinking", default="high")
    ap.add_argument("--time-limit", type=int, default=DEFAULT_TIME_LIMIT_S)
    ap.add_argument("--max-parallel", type=int, default=2)
    args = ap.parse_args(argv)
    home = args.home.resolve()
    if home == (Path.home() / ".vibe").resolve():
        ap.error("--home must be a dedicated directory, not the seat's ~/.vibe")
    vibe = shutil.which("vibe")
    if not vibe:
        ap.error("the vibe client is not on PATH")
    models = args.model or [DEFAULT_MODEL]
    prepare_home(home, models[0])
    workdir = home / "empty-workdir"
    workdir.mkdir(exist_ok=True)
    if args.ledger:
        args.ledger.parent.mkdir(parents=True, exist_ok=True)
    runner = VibeRunner(vibe, home, workdir, args.thinking, args.time_limit)
    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port),
        make_handler(Bridge(runner, models, args.ledger, args.max_parallel)))
    print(f"vibe chat bridge on 127.0.0.1:{args.port}, models {models}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
