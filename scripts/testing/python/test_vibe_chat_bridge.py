#!/usr/bin/env python3
"""Unit tests for vibe_chat_bridge.py: the Vibe client served as a local chat endpoint.

A stand-in client (a small script run as a real child process) replaces `vibe`, so what is
tested is the whole path: HTTP request -> child process -> export read back -> HTTP answer.
No network, no model call.
"""

import contextlib
import http.client
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "vibe_chat_bridge",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "..", "..", "scheduling", "vibe_chat_bridge.py"))
br = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(br)

MODEL = "mistral-5-0-flash"

# Writes what it was called with, then plays the scenario of <home>/scenario.json.
FAKE_CLIENT = '''
import json, os, sys, time
a = sys.argv[1:]
opt = lambda n: a[a.index(n) + 1] if n in a else None
home = os.environ["VIBE_HOME"]
sc = json.load(open(os.path.join(home, "scenario.json"), encoding="utf-8"))
call = {"argv": a, "env": sorted(os.environ),
        "prompt": open(opt("--prompt-file"), encoding="utf-8").read(),
        "system": open(opt("--system-prompt-file"), encoding="utf-8").read()}
with open(os.path.join(home, "calls.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(call) + "\\n")
if sc.get("infra_first") and sum(1 for _ in open(os.path.join(home, "calls.jsonl"), encoding="utf-8")) <= sc["infra_first"]:
    json.dump({"outcome": "infrastructure_failure", "error": "session store busy"},
              open(os.path.join(opt("--output-dir"), "export.json"), "w", encoding="utf-8"))
    sys.exit(1)
time.sleep(sc.get("sleep", 0))
if sc.get("stderr"):
    sys.stderr.write(sc["stderr"])
if sc.get("export", True):
    json.dump({"config": {"active_model": sc.get("model", "%s")}, "outcome": sc.get("outcome", "finished"),
               "stop_reason": sc.get("stop_reason"), "error": sc.get("error"),
               "usage": {"input_tokens": 100, "output_tokens": 7, "cached_input_tokens": 60, "total_tokens": 107}},
              open(os.path.join(opt("--output-dir"), "export.json"), "w", encoding="utf-8"))
items = [{"type": "message", "role": "user", "content": [{"type": "text", "text": "the question"}]},
         {"type": "message", "role": "assistant", "content": [{"type": "text", "text": "draft"}]},
         {"type": "message", "role": "assistant", "content": [{"type": "text", "text": sc.get("text", "réponse")}]}]
sys.stdout.buffer.write(json.dumps(items, ensure_ascii=False).encode("utf-8"))
sys.exit(sc.get("rc", 0))
''' % MODEL


class FakeClientRunner(br.VibeRunner):
    """The real runner, with the stand-in script in place of the client binary."""

    def command(self, *args):
        cmd = super().command(*args)
        return [sys.executable, self.vibe, *cmd[1:]]


class BridgeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "fake_vibe.py").write_text(FAKE_CLIENT, encoding="utf-8")
        self.ledger = self.home / "ledger.jsonl"
        self.play()
        runner = FakeClientRunner(str(self.home / "fake_vibe.py"), self.home, self.home, "high", 30)
        self.bridge = br.Bridge(runner, [MODEL], self.ledger, 2)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), br.make_handler(self.bridge))
        self.server.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def play(self, **scenario):
        (self.home / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")

    def request(self, method, path, body=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=60)
        headers = {"Host": host} if host else {}
        c.request(method, path, body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode(), headers)
        r = c.getresponse()
        out = json.loads(r.read().decode("utf-8"))
        c.close()
        return r.status, out

    def ask(self, *messages, **extra):
        return self.request("POST", "/v1/chat/completions",
                            {"model": MODEL, "messages": [{"role": r, "content": t} for r, t in messages], **extra})

    def calls(self):
        p = self.home / "calls.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def lines(self):
        return [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines()]


class Answers(BridgeCase):
    def test_last_assistant_message_and_usage_come_back(self):
        status, out = self.ask(("system", "rules"), ("user", "bonjour"))
        self.assertEqual(status, 200)
        self.assertEqual(out["choices"][0]["message"], {"role": "assistant", "content": "réponse"})
        self.assertEqual(out["model"], MODEL)
        self.assertEqual(out["usage"]["prompt_tokens"], 100)
        self.assertEqual(out["usage"]["completion_tokens"], 7)
        self.assertEqual(out["usage"]["prompt_tokens_details"], {"cached_tokens": 60})
        call = self.calls()[0]
        self.assertEqual(call["prompt"], "bonjour")
        self.assertTrue(call["system"].startswith("rules\n"))

    def test_model_and_thinking_are_pinned_on_the_command_line(self):
        self.ask(("user", "a"))
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], MODEL)
        self.assertEqual(argv[argv.index("--thinking") + 1], "high")
        self.assertEqual(argv[argv.index("--disabled-tools") + 1], "*")
        self.assertEqual(argv[argv.index("--approval-policy") + 1], "ask")

    def test_same_history_resumes_the_session_with_the_new_turn_only(self):
        self.ask(("user", "a"))
        status, _ = self.ask(("user", "a"), ("assistant", "réponse"), ("user", "b"))
        self.assertEqual(status, 200)
        first, second = self.calls()
        sid = first["argv"][first["argv"].index("--session-id") + 1]
        self.assertEqual(second["argv"][second["argv"].index("--resume") + 1], sid)
        self.assertEqual(second["prompt"], "b")
        self.assertNotIn("--model", second["argv"])      # the client refuses to change it

    def test_second_branch_from_the_same_point_starts_its_own_session(self):
        self.ask(("user", "a"))
        self.ask(("user", "a"), ("assistant", "réponse"), ("user", "b"))
        self.ask(("user", "a"), ("assistant", "réponse"), ("user", "c"))
        third = self.calls()[2]
        self.assertNotIn("--resume", third["argv"])
        self.assertIn("### UTILISATEUR\na", third["prompt"])
        self.assertTrue(third["prompt"].endswith("c"))

    def test_edited_history_or_other_system_text_is_sent_as_a_transcript(self):
        self.ask(("system", "s1"), ("user", "a"))
        self.ask(("system", "s1"), ("user", "a"), ("assistant", "autre"), ("user", "b"))
        self.ask(("system", "s2"), ("user", "a"), ("assistant", "réponse"), ("user", "b"))
        for call in self.calls()[1:]:
            self.assertNotIn("--resume", call["argv"])
            self.assertIn("TOI (réponse déjà donnée)", call["prompt"])


class Refusals(BridgeCase):
    def refused(self, status, kind, got):
        self.assertEqual((got[0], got[1]["error"]["type"]), (status, kind))

    def test_requests_the_bridge_cannot_honour_never_reach_the_client(self):
        self.refused(400, "unsupported", self.ask(("user", "a"), stream=True))
        self.refused(400, "unsupported", self.ask(("user", "a"), tools=[{"type": "function"}]))
        self.refused(400, "no_user_turn", self.ask(("user", "a"), ("assistant", "b")))
        self.refused(400, "unsupported_role", self.ask(("tool", "x"), ("user", "a")))
        self.refused(404, "unknown_model", self.ask(("user", "a"), model="mistral-large-4-0"))
        self.refused(400, "unsupported_content", self.request("POST", "/v1/chat/completions", {
            "model": MODEL, "messages": [{"role": "user", "content": [{"type": "image_url"}]}]}))
        self.refused(400, "bad_request", self.request("POST", "/v1/chat/completions", b"{not json"))
        self.assertEqual(self.calls(), [])

    def test_another_model_served_is_an_error_not_an_answer(self):
        self.play(model="mistral-large-4-0")
        self.refused(502, "model_mismatch", self.ask(("user", "a")))

    def test_failed_runs_carry_their_cause(self):
        for scenario, status, kind in (
                ({"outcome": "failed", "error": "HTTP 429 Too Many Requests"}, 429, "rate_limited"),
                ({"outcome": "failed", "error": "usage limit reached"}, 429, "plan_exhausted"),
                ({"outcome": "time_limit"}, 504, "timeout"),
                ({"outcome": "failed", "error": "boom"}, 502, "run_failed"),
                ({"text": "  "}, 502, "empty_answer"),
                ({"export": False, "rc": 3, "stderr": "no login"}, 502, "no_export")):
            with self.subTest(kind=kind):
                self.play(**scenario)
                self.refused(status, kind, self.ask(("user", "a")))
                self.assertEqual(self.lines()[-1]["failure"], kind)

    def test_a_run_that_never_reached_the_model_is_tried_once_more(self):
        with mock.patch.object(br, "INFRA_PAUSE_S", 0):
            self.play(infra_first=1)
            self.assertEqual(self.ask(("user", "a"))[0], 200)
            first, second = self.calls()
            self.assertNotEqual(*(c["argv"][c["argv"].index("--session-id") + 1] for c in (first, second)))
            self.assertTrue(self.lines()[0]["infra_retry"])
            self.play(infra_first=9)
            self.refused(502, "run_failed", self.ask(("user", "b")))       # named as it is, not as another model
            self.assertEqual(len(self.calls()), 4)

    def test_a_resumed_session_lost_to_the_client_restarts_with_its_history(self):
        with mock.patch.object(br, "INFRA_PAUSE_S", 0):
            self.ask(("user", "a"))
            self.play(infra_first=2)
            self.assertEqual(self.ask(("user", "a"), ("assistant", "réponse"), ("user", "b"))[0], 200)
        self.assertEqual(self.calls()[1]["prompt"], "b")
        self.assertNotIn("--resume", self.calls()[2]["argv"])
        self.assertIn("### UTILISATEUR\na", self.calls()[2]["prompt"])

    def test_a_failed_run_is_not_a_history_to_resume(self):
        self.play(outcome="failed", error="boom", text="demi-réponse")
        self.ask(("user", "a"))
        self.play()
        self.ask(("user", "a"), ("assistant", "demi-réponse"), ("user", "b"))
        self.assertNotIn("--resume", self.calls()[1]["argv"])

    def test_client_that_outlives_its_limit_is_killed(self):
        self.play(sleep=20)
        self.bridge.runner.time_limit = -58             # the runner waits time_limit + 60 s
        self.refused(504, "timeout", self.ask(("user", "a")))

    def test_only_loopback_host_names_are_served(self):
        self.assertEqual(self.request("GET", "/health", host="evil.example:80")[0], 403)
        self.assertEqual(self.request("POST", "/v1/chat/completions", {}, host="evil.example")[0], 403)
        self.assertEqual(self.request("GET", "/health", host="localhost:1")[0], 200)
        self.assertEqual(self.request("GET", "/v1/models")[1]["data"][0]["id"], MODEL)

    def test_a_web_page_cannot_post_nor_smuggle_a_request_in_a_refused_body(self):
        body = json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "a"}]})
        inner = (f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                 f"Content-Length: {len(body)}\r\n\r\n{body}")
        for headers in ("Host: 127.0.0.1\r\nOrigin: https://evil.example", "Host: evil.example"):
            with self.subTest(headers=headers), \
                    socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=60) as s:
                s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\n{headers}\r\n"
                          f"Content-Length: {len(inner)}\r\n\r\n{inner}".encode())
                got = b""
                with contextlib.suppress(ConnectionError):     # closed with our body unread: a reset is fine
                    while chunk := s.recv(65536):
                        got += chunk
                self.assertEqual(got.count(b"HTTP/1.1 "), 1)
                self.assertIn(b" 403 ", got)
        self.assertEqual(self.calls(), [])


class Privacy(BridgeCase):
    def test_client_sees_its_own_key_and_no_other_secret(self):
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "x", "ZAI_API_KEY": "x", "GH_TOKEN": "x",
                                          "SOME_PASSWORD": "x", "PLAIN": "x"}):
            self.ask(("user", "a"))
        env = {k.upper() for k in self.calls()[0]["env"]}
        self.assertIn("MISTRAL_API_KEY", env)
        self.assertIn("PLAIN", env)
        self.assertFalse(env & {"ZAI_API_KEY", "GH_TOKEN", "SOME_PASSWORD"})

    def test_ledger_names_the_issue_and_holds_no_content(self):
        self.play(text="contenu-de-la-reponse")
        self.ask(("system", "texte-systeme"), ("user", "Issue CoursIA#33484 texte-du-prompt"))
        line = self.lines()[0]
        self.assertEqual((line["issue"], line["failure"], line["outcome"]), (33484, None, "finished"))
        self.assertEqual(line["usage"]["total_tokens"], 107)
        raw = self.ledger.read_text(encoding="utf-8")
        for secret in ("contenu-de-la-reponse", "texte-systeme", "texte-du-prompt"):
            self.assertNotIn(secret, raw)


class Home(unittest.TestCase):
    def test_seat_home_is_refused_and_a_dedicated_one_is_written(self):
        with mock.patch.object(sys, "stderr"), self.assertRaises(SystemExit):
            br.main(["--home", str(Path.home() / ".vibe")])
        with tempfile.TemporaryDirectory() as tmp:
            br.prepare_home(Path(tmp) / "h", MODEL)
            text = (Path(tmp) / "h" / "config.toml").read_text(encoding="utf-8")
            self.assertIn(f'active_model = "{MODEL}"', text)
            self.assertIn("enable_mcp = false", text)
            self.assertIn("enable_auto_approve = false", text)


if __name__ == "__main__":
    unittest.main()
