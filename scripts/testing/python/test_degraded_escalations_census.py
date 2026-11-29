#!/usr/bin/env python3
"""#5002 — le census du journal : la declaration que la fenetre de 48 h ne
pouvait plus voir redevient lisible, SANS re-poster.

Ce que la sonde a mesure (29/11, store reel) : la declaration
`po2027-degraded-organ-ring-20261125T0808Z` (25/11 08:08Z, jamais
`[REPAIRED]`) vit intacte dans `machine-myia-ai-01-2026-11-26T01-24-40.md`, et
dans le JOURNAL PG (`tags=['DEGRADED','WARN']`, archivee le 26/11). La fenetre
de lecture de l'organe s'arretait a 48 h : la declaration en sortait, sans un
mot, et la lane la re-posait a la main.

Le census est la lecture du journal par tags : une requete (mesure : 136 307
lignes, 193-373 ms, 700 lignes marquees) ou l'organe voit les declarations ET
les reparations de n'importe quel age. Le store ne decide de rien : les
closures restent resolues par la logique unique de l'organe.

Stdlib `unittest` seulement, sans G: ni reseau.
"""

import contextlib
import importlib.util
import io
import json
import os
import unittest
from datetime import timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "diagnostic" / "check-degraded-escalations.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations_census", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
NOW = "2026-11-05T09:00:00Z"        # fenetre 48 h -> coupure 2026-11-03T09:00:00Z
LANE = "a|ws"
KEY = "workspace-ws"
OLD = "2026-11-01T07:30:00.000Z"     # 4 jours avant now : hors fenetre depuis longtemps

MUTE = object()                      # le store ne repond pas
_DEFAULT = object()                  # census servi, vide


def _iso(text):
    return cde.parse_ts(text).astimezone(timezone.utc)


class CensusContract(unittest.TestCase):
    def setUp(self):
        for patcher in (
                mock.patch.dict(os.environ),
                mock.patch.object(cde, "read_hkcu_env_pointer",
                                  return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)
        os.environ.pop("ORGAN_CENSUS", None)
        self.census_calls = []
        self.archive_reads = []

    # --- store hors-ligne ------------------------------------------------

    def fake_store(self, live=None, archives=None, files=None, census=_DEFAULT):
        """`census` : l'enveloppe servie (dict) ; une chaine = un rejet
        serveur ; `MUTE` = le store ne repond pas ; `_DEFAULT` = census servi
        mais vide."""
        live = live or {}
        archives = archives or {}
        files = files or {}
        state = {"census": (self.census_envelope([]) if census is _DEFAULT
                            else census)}

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            if action == "census":
                self.census_calls.append(arguments)
                payload = state["census"]
                if payload is MUTE:
                    return None
                if isinstance(payload, str):
                    return payload
                body = json.dumps(payload)
                return {"content": [{"type": "text", "text": body}]}
            kind = arguments.get("type")
            if kind == "machine":
                key = "machine-" + str(arguments.get("machineId"))
            elif kind == "workspace":
                key = "workspace-" + str(arguments.get("workspace"))
            else:
                key = "global"
            if action == "list":
                body = json.dumps({"success": True,
                                   "dashboards": [{"key": k} for k in live]})
            elif action == "read_archive":
                name = arguments.get("archiveFile")
                if name is not None:
                    self.archive_reads.append(name)
                if name is None:
                    body = json.dumps({"success": True,
                                       "archives": archives.get(key, [])})
                else:
                    messages = files.get(name, [])
                    body = json.dumps({
                        "success": True, "action": "read_archive",
                        "archiveData": {"key": key, "messageCount": len(messages),
                                        "messages": messages}})
            elif action == "read":
                body = json.dumps({
                    "success": True, "action": "read",
                    "data": {"intercom": {"messages": live.get(key, [])}}})
            else:
                return None
            return {"content": [{"type": "text", "text": body}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        return call

    def message(self, ts, tags=None, content="mcp muet", lane=LANE,
                identifier="m-1"):
        machine, workspace = lane.split("|", 1)
        return {"id": identifier, "timestamp": ts,
                "author": {"machineId": machine, "workspace": workspace},
                "content": content, "tags": list(tags or [])}

    def census_envelope(self, messages):
        return {"success": True, "action": "census", "messages": messages,
                "pgCensusWindow": "complete"}

    def run_main(self, extra_args=()):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             *extra_args])
        return code, out.getvalue(), err.getvalue()

    # --- le census ramene ce que la fenetre ne voyait plus ----------------

    def test_a_declaration_older_than_the_window_is_listed_overdue(self):
        # L'archive qui la porte est hors fenetre : l'organe ne la lit pas.
        # Le census, lui, la rend — l'escalade est due, sans re-poster.
        old = "workspace-ws-2026-11-01T08-00-00.md"
        declaration = self.message(OLD, tags=["DEGRADED"], identifier="decl-1")
        self.fake_store({KEY: []}, {KEY: [old]}, {old: [declaration]},
                        census=self.census_envelope([declaration]))
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("SONNERIE", out)
        self.assertIn(LANE, out)
        self.assertEqual(len(self.census_calls), 1, self.census_calls)
        self.assertEqual(self.census_calls[0]["action"], "census")
        self.assertEqual(sorted(self.census_calls[0]["tags"]),
                         ["degraded", "repaired"])

    def test_the_archive_outside_the_window_is_never_asked_for(self):
        # Le census ne remplace pas la lecture : la passe d'archives garde sa
        # fenetre, et le fichier hors fenetre n'est toujours pas demande —
        # c'est le JOURNAL qui rend la declaration.
        old = "workspace-ws-2026-11-01T08-00-00.md"
        declaration = self.message(OLD, tags=["DEGRADED"])
        self.fake_store({KEY: []}, {KEY: [old]}, {old: [declaration]},
                        census=self.census_envelope([declaration]))
        self.run_main()
        self.assertNotIn(old, self.archive_reads, self.archive_reads)

    def test_the_census_is_not_read_twice(self):
        declaration = self.message(OLD, tags=["DEGRADED"])
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([declaration]))
        self.run_main()
        self.assertEqual(len(self.census_calls), 1, self.census_calls)

    def test_a_census_declaration_never_leaves_the_reading(self):
        # Le journal n'a pas de fenetre : sa copie ne sortira jamais de la
        # lecture, donc aucune date de sortie a annoncer.
        declaration = self.message(OLD, tags=["DEGRADED"])
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([declaration]))
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertNotIn("fenetre de lecture", out + err)

    def test_a_repair_in_the_census_closes_an_old_declaration(self):
        # Temoin NEGATIF : la fermeture vient de la logique unique de l'organe,
        # pas du store. Une declaration du 01/11, fermee par un [REPAIRED] du
        # 02/11 que la fenetre ne voyait plus : elle n'est plus due.
        declaration = self.message(OLD, tags=["DEGRADED"], identifier="decl-1")
        repair = self.message("2026-11-02T10:00:00.000Z", tags=["REPAIRED"],
                               content="[REPAIRED] mcp muet revenu", identifier="rep-1")
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([declaration, repair]))
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("SONNERIE", out)

    # --- le census non servi ne fait pas rougir l'organe -----------------

    def test_a_server_that_refuses_the_census_keeps_the_verdict(self):
        # Rollout : un siege au build anterieur refuse l'action. L'organe le
        # DIT et garde son verdict — pas de exit 1 de rollout.
        self.fake_store({KEY: []}, {}, {},
                        census="Error: Invalid arguments: action census")
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn("census du journal non servi", err)
        self.assertIn("NON servi", out)

    def test_a_store_that_cannot_serve_the_census_keeps_the_verdict(self):
        # PG muet sur le census (`success:false` + fenetre) : meme contrat.
        self.fake_store({KEY: []}, {}, {},
                        census={"success": False, "action": "census",
                                "pgCensusWindow": "timeout",
                                "message": "journal PG muet"})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn("journal PG non servi", err)

    def test_a_mute_census_keeps_the_verdict(self):
        self.fake_store({KEY: []}, {}, {}, census=MUTE)
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn("transport muet", err)

    def test_a_served_but_malformed_census_is_an_instrument_error(self):
        # `success:true` sans messages[] : l'instrument est casse, la mesure
        # est partielle — exit 1, comme une enveloppe d'archive inexploitable.
        self.fake_store({KEY: []}, {}, {},
                        census={"success": True, "action": "census"})
        code, out, err = self.run_main()
        self.assertEqual(code, 1, out + err)
        self.assertIn("census: enveloppe inexploitable", err)

    def test_the_kill_switch_stops_the_census_call(self):
        os.environ["ORGAN_CENSUS"] = "0"
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([]))
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.census_calls, [], self.census_calls)
        self.assertIn("desactive", out)

    # --- la sortie JSON porte le census ----------------------------------

    def test_json_report_carries_the_census(self):
        declaration = self.message(OLD, tags=["DEGRADED"])
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([declaration]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cde.main(["--now", NOW, "--ring-bearer", "test-bearer", "--json"])
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["census"]["served"], payload["census"])
        self.assertEqual(payload["census"]["count"], 1)
        self.assertEqual(payload["totals"]["overdue"], 1)


if __name__ == "__main__":
    unittest.main()
