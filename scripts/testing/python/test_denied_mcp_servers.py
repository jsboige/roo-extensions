#!/usr/bin/env python3
"""test_denied_mcp_servers.py — #6089 : la coupe sur INTENTION doit se dire.

`deniedMcpServers` est une cle de SETTINGS (les trois scopes que le client
lit : `<ws>/.claude/settings.local.json`, `<ws>/.claude/settings.json`,
`~/.claude/settings.json`). Elle coupe un serveur MCP sur un siege, sur
intention — pour liberer de la memoire, typiquement.

Avant ce changement, AUCUN des quatre lecteurs de l'etat MCP ne connaissait
la cle : un serveur coupe se lisait « configure et qui ne repond pas » (donc
casse) ou « configure, fin de la mesure » (donc va bien). Les trois organes
que la cle concernait sont testes ici :

  - `check-mcp-seats.py`    : le serveur coupe a son ETAT (« coupe sur
                              intention »), avec le fichier qui le dit ; ce
                              n'est PAS une absence mesuree, donc pas un
                              exit 2 ;
  - `check-deny-fallback.py`: un repli coupe donne FALLBACK-DISABLED-SEAT avec
                              le fichier nomme (et non « muet ») ;
  - `verify-fleet-manifest.py` : un serveur REQUIS coupe est une erreur.

Le test d'entree de l'issue : sur un home temporaire et un projet
temporaire, la cle ABSENTE donne la reponse d'aujourd'hui, octet pour octet
(les GOLDEN ci-dessous sont la sortie capturee AVANT le changement, sur la
machine de reference) ; la cle PRESENTE donne l'etat ci-dessus.

Stdlib `unittest` seulement. Le `HOME`/`USERPROFILE` du processus enfant est
redirige vers le home temporaire : aucun script ne lit la config reelle de
la machine qui fait tourner la CI (cf. `test_check_deny_fallback.py`).
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DIAG = Path(__file__).resolve().parents[2] / "diagnostic"
SHARED = DIAG / "denied_mcp_servers.py"
SEATS = DIAG / "check-mcp-seats.py"
DENY = DIAG / "check-deny-fallback.py"
FLEET = DIAG / "verify-fleet-manifest.py"

# Serveur MCP factice : repond a initialize puis tools/list, comme celui du
# selftest de `check-deny-fallback.py`.
FAKE_SERVER = """
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
            "protocolVersion": "2024-11-24", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-papermill", "version": "1.0"}}}), flush=True)
    elif msg.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
            "tools": [{"name": "execute_notebook"}, {"name": "read_notebook"}]}}), flush=True)
"""

# La sortie d today's seat, cle ABSENTE, octet pour octet (capturee avant le
# changement, sur la meme machine). Les chemins du home/project temporaires
# sont normalises en <TMP> : seul le chemin change d'un run a l'autre.
GOLDEN = {
    "seats": (0, '{\n  "workspace": "<TMP>/ws",\n  "handshake": true,\n  "records": [\n    {\n      "server": "jupyter-papermill",\n      "declared": true,\n      "sources": [\n        "~/.claude.json mcpServers",\n        ".mcp.json"\n      ],\n      "disabled": false,\n      "verdict": "LIVE",\n      "detail": "handshake OK — fake-papermill, 2 outil(s)"\n    }\n  ],\n  "live": [\n    "jupyter-papermill"\n  ],\n  "dead": [],\n  "disabled": [],\n  "stale_disables": [],\n  "ambiguous_disables": [],\n  "disabled_declared": [],\n  "requested_unmatched": [],\n  "errors": []\n}\n'),
    "deny": (0, '[\n  {\n    "tool": "NotebookEdit",\n    "mcp_server": "jupyter-papermill",\n    "rule": "harnais-tightening.md §2 (NotebookEdit deny → MCP maison, pas de fallback)",\n    "workspace": "<TMP>/ws",\n    "notebooks": ">=1",\n    "source": ".mcp.json",\n    "status": "ok",\n    "detail": "handshake OK — fake-papermill, 2 outil(s)"\n  }\n]\n'),
    "fleet": (0, '{\n  "machine": "myia-test",\n  "workspace": "<TMP>/ws",\n  "config": "<TMP>/home/.claude.json",\n  "manifest": "<TMP>/manifest.json",\n  "findings": [],\n  "errors": 0,\n  "warns": 0\n}\n'),
}


def _read_shared():
    """Le lecteur partage, charge par chemin (son nom a un tiret ? non, mais le
    module n'est pas un package : on l'importe comme les autres scripts)."""
    spec = importlib.util.spec_from_file_location("denied_mcp_servers", SHARED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_seat(root, denied=False, denied_form="serverName"):
    """Un siege de reference : home + projet + manifeste.

    denied=False -> la cle est absente partout (la reponse d'aujourd'hui).
    denied=True  -> la cle est presente dans le scope LOCAL du projet.
    denied_form  -> "serverName" (lisible) ou "serverCommand" (forme rapportee
                     comme non lue).
    """
    home = root / "home"
    ws = root / "ws"
    (home / ".claude").mkdir(parents=True)
    (ws / ".claude").mkdir(parents=True)
    fake = root / "fake_mcp_server.py"
    fake.write_text(FAKE_SERVER, encoding="utf-8")
    entry = {"type": "stdio", "command": sys.executable,
             "args": [str(fake).replace("\\", "/")]}
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"deny": ["NotebookEdit"]}}), encoding="utf-8")
    (ws / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (ws / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"jupyter-papermill": entry}, "projects": {}}),
        encoding="utf-8")
    (ws / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"jupyter-papermill": entry}}), encoding="utf-8")
    # Un notebook dans le workspace : sans lui, la sonde deny-sans-repli
    # s'arrete en NOT-REQUIRED et ne mesure jamais le repli.
    (ws / "test.ipynb").write_text("{}", encoding="utf-8")
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({
        "fleet_common": {"required": ["jupyter-papermill"], "allowed": [], "retired": []},
        "machines": {"myia-test": {}},
    }), encoding="utf-8")
    if denied:
        (ws / ".claude" / "settings.local.json").write_text(json.dumps({
            "deniedMcpServers": [{denied_form: "jupyter-papermill"
                                  if denied_form == "serverName"
                                  else ["node", "server.js"]}]
        }), encoding="utf-8")
    return home, ws, manifest


def normalize(text, root):
    """Le chemin temporaire sort de la comparaison ; le reste est compare tel quel.

    La comparaison est multi-OS : la suite python tourne aussi sur ubuntu (job
    CI statique). Les fins de ligne et les separateurs de chemin sont donc
    normalises, et la sortie est decodee en UTF-8 explicitement (le locale
    d'un runner n'est pas celui du developpeur).
    """
    raw = str(root)
    lowered = raw.lower()
    for variant in {raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\"),
                    lowered, lowered.replace("\\", "/")}:
        text = text.replace(variant, "<TMP>")
    text = text.replace("\\\\", "/")  # separateur echappe dans un JSON
    text = text.replace("\\", "/")     # separateur brut
    text = text.replace("\r\n", "\n")
    return text


def run_script(script, args, home, root):
    """Lance un script avec un HOME temporaire (le siege est simule)."""
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    proc = subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, env=env, timeout=180)
    out = proc.stdout.decode("utf-8", errors="replace")
    return proc.returncode, normalize(out, root)


def capture(root, denied=False, denied_form="serverName"):
    """Les trois reponses d'un siege, denies ou pas."""
    home, ws, manifest = build_seat(root, denied=denied, denied_form=denied_form)
    seats = run_script(SEATS, ["--workspace", str(ws), "--json"], home, root)
    deny = run_script(DENY, ["--workspace", str(ws), "--json"], home, root)
    fleet = run_script(FLEET, ["--config", str(home / ".claude.json"),
                               "--manifest", str(manifest),
                               "--machine", "myia-test",
                               "--workspace", str(ws), "--json"], home, root)
    return {"seats": seats, "deny": deny, "fleet": fleet}


class DeniedServersReader(unittest.TestCase):
    """Le lecteur partage : une seule lecture pour les trois organes."""

    def _read(self, payload, source="settings.json"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            ws = root / "ws"
            (home / ".claude").mkdir(parents=True)
            (ws / ".claude").mkdir(parents=True)
            path = ws / ".claude" / source
            path.write_text(json.dumps(payload), encoding="utf-8")
            return _read_shared().read_denied_servers(str(ws), home=home)

    def test_the_key_absent_denies_nothing(self):
        state = self._read({"permissions": {"deny": ["NotebookEdit"]}})
        self.assertEqual(state, {"denied": {}, "unreadable": [], "errors": []})

    def test_a_server_name_entry_is_read_and_its_file_named(self):
        state = self._read({"deniedMcpServers": [{"serverName": "jupyter-papermill"}]})
        self.assertEqual(list(state["denied"]), ["jupyter-papermill"])
        self.assertEqual(state["unreadable"], [])
        self.assertTrue(state["denied"]["jupyter-papermill"][0].endswith("settings.json"))

    def test_an_entry_of_another_form_is_reported_never_ignored(self):
        state = self._read({"deniedMcpServers": [
            {"serverCommand": ["node", "srv.js"]},
            {"serverUrl": "https://example.test/mcp"},
        ]})
        self.assertEqual(state["denied"], {})
        self.assertEqual(sorted(item["form"] for item in state["unreadable"]),
                         ["serverCommand", "serverUrl"])
        for item in state["unreadable"]:
            self.assertTrue(item["source"].endswith("settings.json"))

    def test_an_unreadable_file_is_an_error_not_a_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            ws = root / "ws"
            (home / ".claude").mkdir(parents=True)
            (ws / ".claude").mkdir(parents=True)
            (ws / ".claude" / "settings.json").write_text("{ not json", encoding="utf-8")
            state = _read_shared().read_denied_servers(str(ws), home=home)
        self.assertEqual(state["denied"], {})
        self.assertEqual(len(state["errors"]), 1)


class DeniedServersEntryTest(unittest.TestCase):
    """Le test d'entree de l'issue : la cle absente ne change rien."""

    def test_the_key_absent_gives_todays_answer_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = capture(Path(tmp))
        for organ in ("seats", "deny", "fleet"):
            self.assertEqual(got[organ], GOLDEN[organ],
                             f"{organ} : la reponse a change sans la cle")


class DeniedServersChangeTheAnswer(unittest.TestCase):
    """La cle presente : chaque organ dit la coupe, avec le fichier qui la dit."""

    def _capture(self, denied_form="serverName"):
        with tempfile.TemporaryDirectory() as tmp:
            return capture(Path(tmp), denied=True, denied_form=denied_form)

    def test_the_seats_probe_calls_it_a_deliberate_cut_not_a_failure(self):
        code, out = self._capture()["seats"]
        report = json.loads(out)
        # Pas une absence MESUREE : le serveur n'a pas demarre parce que
        # personne ne l'a demande. Exit 0, et pas de main dans le DEAD.
        self.assertEqual(code, 0)
        self.assertEqual(report["dead"], [])
        record = report["records"][0]
        self.assertEqual(record["verdict"], "DENIED")
        self.assertTrue(record["denied"])
        self.assertTrue(record["denied_by"][0].endswith("settings.local.json"))
        self.assertIn("deniedMcpServers", record["detail"])
        self.assertEqual(report["denied"], ["jupyter-papermill"])

    def test_the_text_output_names_the_cut_servers(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, ws, _ = build_seat(Path(tmp), denied=True)
            code, out = run_script(SEATS, ["--workspace", str(ws)], home, Path(tmp))
        self.assertEqual(code, 0)
        self.assertIn("coupes sur intention (deniedMcpServers) : jupyter-papermill", out)

    def test_the_deny_probe_reports_a_cut_fallback_not_a_deaf_one(self):
        code, out = self._capture()["deny"]
        record = json.loads(out)[0]
        # FALLBACK-DISABLED-SEAT : la capacite est bloquee (exit 2), mais la
        # raison est « coupe sur intention », fichier nomme.
        self.assertEqual(code, 2)
        self.assertEqual(record["status"], "disabled-seat")
        self.assertIn("REFUSE par deniedMcpServers", record["detail"])
        self.assertTrue(record["denied_by"][0].endswith("settings.local.json"))

    def test_the_fleet_probe_makes_a_denied_required_server_an_error(self):
        code, out = self._capture()["fleet"]
        report = json.loads(out)
        self.assertEqual(code, 2)
        codes = [f["code"] for f in report["findings"]]
        self.assertEqual(codes, ["REQUIRED_DENIED"])
        self.assertEqual(report["findings"][0]["severity"], "error")
        self.assertIn("settings.local.json", report["findings"][0]["detail"])

    def test_an_entry_of_another_form_is_reported_by_every_organ(self):
        got = self._capture(denied_form="serverCommand")
        seats = json.loads(got["seats"][1])
        deny = json.loads(got["deny"][1])
        fleet = json.loads(got["fleet"][1])
        # Le serveur n'est pas coupe (on ne sait pas QUEL serveur la forme
        # designe), mais l'entree est rapportee partout : jamais en silence.
        self.assertEqual(seats["records"][0]["verdict"], "LIVE")
        self.assertEqual(seats["denied_unreadable"][0]["form"], "serverCommand")
        self.assertEqual(deny[0]["denied_unreadable"][0]["form"], "serverCommand")
        self.assertEqual([f["code"] for f in fleet["findings"]],
                         ["DENIED_ENTRY_UNREADABLE"])

    def test_the_selftest_does_not_depend_on_the_cuts_of_the_seat(self):
        # Le siege qui coupe `jupyter-papermill` dans son home est justement
        # celui que #6089 vise : le selftest de la sonde doit y rester vert.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".claude").mkdir()
            (root / ".claude" / "settings.json").write_text(json.dumps(
                {"deniedMcpServers": [{"serverName": "jupyter-papermill"}]}),
                encoding="utf-8")
            code, out = run_script(DENY, ["--selftest"], root, root)
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
