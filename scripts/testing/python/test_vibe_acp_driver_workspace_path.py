#!/usr/bin/env python3
"""vibe-acp-driver.py — the Vibe child gets its workspace through WORKSPACE_PATH (#5870).

The Vibe client launches its roo-state-manager MCP server from ~/.vibe/config.toml
with `cwd` = the server package folder (`roo-state-manager`); mcp-wrapper.cjs
forwards `WORKSPACE_PATH: process.env.WORKSPACE_PATH || originalCwd`. Without the
variable the server's default workspace is its own folder and an append that
names no `workspace` lands on `workspace-roo-state-manager` instead of the
workspace dashboard (measured 27/12: seven grain reports there). The driver
hands the child the workspace root given by --cwd, even when the session cwd is
a grain worktree:

- the Popen env carries WORKSPACE_PATH = the --cwd workspace (absolute, existing);
- an inherited WORKSPACE_PATH (stale env from the caller) is replaced;
- the session cwd stays the payload's grain worktree (unchanged behaviour);
- --dry-run prints the variable and starts no client.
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
import json, sys
for raw in sys.stdin:
    msg = json.loads(raw)
    rid, method = msg.get("id"), msg.get("method")
    def send(**body):
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, **body}) + "\n")
        sys.stdout.flush()
    if method == "initialize":
        send(result={"protocolVersion": 1})
    elif method == "session/new":
        send(result={"sessionId": "s-test", "modes": {"currentModeId": "auto-approve"},
                     "configOptions": []})
    elif method == "session/prompt":
        send(result={"stopReason": "end_turn",
                     "usage": {"inputTokens": 1, "outputTokens": 1}})
'''


class TestWorkspacePath(unittest.TestCase):
    def run_driver(self, prompt, inherited=None, dry_run=False):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            workspace = os.path.join(tmp, "CoursIA")
            grain = os.path.join(tmp, "g113-symbolicai-semanticweb-4")
            os.makedirs(workspace)
            os.makedirs(grain)
            agent = os.path.join(tmp, "fake_agent.py")
            with open(agent, "w", encoding="utf-8") as fh:
                fh.write(FAKE_AGENT)
            real_popen = subprocess.Popen
            started = []

            def popen(args, **kw):
                started.append({"env": dict(kw.get("env") or {}), "cwd": kw.get("cwd")})
                started[-1]["proc"] = real_popen([sys.executable, "-u", agent], **kw)
                return started[-1]["proc"]

            text = prompt.format(grain=grain.replace("\\", "/"))
            argv = ["vibe-acp-driver.py", "--exe", agent, "--cwd", workspace,
                    "--prompt", text, "--timeout", "20"]
            if dry_run:
                argv.append("--dry-run")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("VIBE_ACTIVE_MODEL", "WORKSPACE_PATH")}
            if inherited is not None:
                env["WORKSPACE_PATH"] = inherited
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(drv.subprocess, "Popen", side_effect=popen), \
                 mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(sys, "argv", argv), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = drv.main()
            for s in started:
                s["proc"].wait(timeout=10)
            return rc, out.getvalue(), err.getvalue(), started, workspace, grain

    def test_the_child_receives_the_workspace_root(self):
        prompt = "grain densite\nworktree: {grain}\n"
        rc, out, err, started, workspace, grain = self.run_driver(prompt)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["env"].get("WORKSPACE_PATH"),
                         os.path.abspath(workspace))

    def test_a_stale_inherited_value_is_replaced(self):
        stale = os.path.join("D:", "dev", "roo-extensions", "mcps", "internal",
                             "servers", "roo-state-manager")
        prompt = "grain densite\nworktree: {grain}\n"
        rc, out, err, started, workspace, grain = self.run_driver(prompt, inherited=stale)
        self.assertEqual(rc, 0, err)
        self.assertEqual(started[0]["env"].get("WORKSPACE_PATH"),
                         os.path.abspath(workspace))

    def test_the_session_cwd_stays_the_grain_worktree(self):
        prompt = "grain densite\nworktree: {grain}\n"
        rc, out, err, started, workspace, grain = self.run_driver(prompt)
        self.assertEqual(rc, 0, err)
        self.assertEqual(os.path.abspath(grain),
                         os.path.abspath(started[0]["cwd"]))
        self.assertNotEqual(os.path.abspath(started[0]["cwd"]),
                            os.path.abspath(workspace))

    def test_dry_run_names_the_variable_and_starts_nothing(self):
        rc, out, err, started, workspace, grain = self.run_driver(
            "grain densite\nworktree: {grain}\n", dry_run=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(started, [])
        self.assertIn(f"DRY-RUN WORKSPACE_PATH={os.path.abspath(workspace)}", out)


if __name__ == "__main__":
    unittest.main()
