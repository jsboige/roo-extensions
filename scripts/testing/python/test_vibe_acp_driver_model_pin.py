#!/usr/bin/env python3
"""vibe-acp-driver.py --model: the run uses the model asked for, or it does not start.

The Mistral client resolves an unknown or renamed model to its default with a mere
notice, so a pin that is only passed along can be ignored in silence and spend the
plan on the previous generation. These tests run main() against a fake ACP agent
that records every method it receives:

- the environment pin is honoured -> the prompt goes out, the served model is logged;
- the environment is ignored but the session accepts the change -> same outcome;
- the model is not offered -> MODEL_MISMATCH, exit 8, and NO session/prompt;
- the client declares no model -> the run goes on, logged `model=undeclared`;
- without --model the environment and the run are left as they were.
"""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "vibe_acp_driver",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "..", "..", "scheduling", "vibe-acp-driver.py"))
drv = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(drv)

FAKE_AGENT = r'''
import json, os, sys
mode, trace = sys.argv[1], sys.argv[2]
OFFERED = ["old-large", "new-flash"]
current = "old-large"
if mode == "env" and os.environ.get("VIBE_ACTIVE_MODEL") in OFFERED:
    current = os.environ["VIBE_ACTIVE_MODEL"]
def options():
    if mode == "silent":
        return []
    return [{"id": "mode", "currentValue": "auto-approve", "options": []},
            {"id": "model", "currentValue": current,
             "options": [{"value": v, "name": v} for v in OFFERED]}]
for raw in sys.stdin:
    msg = json.loads(raw)
    rid, method = msg.get("id"), msg.get("method")
    with open(trace, "a", encoding="utf-8") as fh:
        fh.write(method + " " + os.environ.get("VIBE_ACTIVE_MODEL", "-") + "\n")
    def send(**body):
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, **body}) + "\n")
        sys.stdout.flush()
    if method == "initialize":
        send(result={"protocolVersion": 1})
    elif method == "session/new":
        send(result={"sessionId": "s-test", "modes": {"currentModeId": "auto-approve"},
                     "configOptions": options()})
    elif method == "session/set_config_option":
        params = msg["params"]
        if mode == "switch" and params["configId"] == "model" and params["value"] in OFFERED:
            current = params["value"]
            send(result={"configOptions": options()})
        else:
            send(error={"code": -32602, "message": "model not offered"})
    elif method == "session/prompt":
        send(result={"stopReason": "end_turn",
                     "usage": {"inputTokens": 7, "outputTokens": 3, "cachedReadTokens": 5}})
'''


class TestModelPin(unittest.TestCase):
    def run_driver(self, mode, model=None):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            agent, trace = os.path.join(tmp, "fake_agent.py"), os.path.join(tmp, "trace.txt")
            with open(agent, "w", encoding="utf-8") as fh:
                fh.write(FAKE_AGENT)
            real_popen = subprocess.Popen
            started = []

            def popen(args, **kw):
                started.append(real_popen([sys.executable, "-u", agent, mode, trace], **kw))
                return started[-1]

            argv = ["vibe-acp-driver.py", "--exe", agent, "--cwd", tmp,
                    "--prompt", "hello", "--timeout", "20"]
            if model:
                argv += ["--model", model]
            env = {k: v for k, v in os.environ.items() if k != "VIBE_ACTIVE_MODEL"}
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(drv.subprocess, "Popen", side_effect=popen), \
                 mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(sys, "argv", argv), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = drv.main()
            for proc in started:
                proc.wait(timeout=10)
            with open(trace, encoding="utf-8") as fh:
                calls = [line.split() for line in fh]
            return rc, out.getvalue(), err.getvalue(), calls

    def methods(self, calls):
        return [c[0] for c in calls]

    def test_environment_pin_is_served(self):
        rc, out, _, calls = self.run_driver("env", "new-flash")
        self.assertEqual(rc, 0)
        self.assertEqual({c[1] for c in calls}, {"new-flash"})
        self.assertNotIn("session/set_config_option", self.methods(calls))
        self.assertIn("mode=auto-approve model=new-flash", out)
        self.assertIn("cached=5 model=new-flash", out)

    def test_session_is_switched_when_the_environment_is_ignored(self):
        rc, out, _, calls = self.run_driver("switch", "new-flash")
        self.assertEqual(rc, 0)
        self.assertLess(self.methods(calls).index("session/set_config_option"),
                        self.methods(calls).index("session/prompt"))
        self.assertIn("cached=5 model=new-flash", out)

    def test_model_not_offered_never_sends_the_prompt(self):
        rc, out, err, calls = self.run_driver("refuse", "newer-flash")
        self.assertEqual(rc, 8)
        self.assertNotIn("session/prompt", self.methods(calls))
        self.assertIn("MODEL_MISMATCH: asked newer-flash, served old-large "
                      "(offered: old-large, new-flash)", err)
        self.assertNotIn("PROMPT_OK", out)

    def test_client_without_a_model_option_still_runs(self):
        rc, out, _, calls = self.run_driver("silent", "new-flash")
        self.assertEqual(rc, 0)
        self.assertNotIn("session/set_config_option", self.methods(calls))
        self.assertIn("model=undeclared", out)

    def test_without_a_pin_nothing_changes(self):
        rc, out, _, calls = self.run_driver("env")
        self.assertEqual(rc, 0)
        self.assertEqual({c[1] for c in calls}, {"-"})
        self.assertNotIn("session/set_config_option", self.methods(calls))
        self.assertIn("model=old-large", out)


if __name__ == "__main__":
    unittest.main()
