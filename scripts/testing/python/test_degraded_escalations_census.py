#!/usr/bin/env python3
"""#5002 — le census du journal : la declaration que la fenetre de 48 h ne
pouvait plus voir redevient lisible, SANS re-poster.

Ce que la sonde a mesure (29/11, store reel) : la declaration
`po2027-degraded-organ-ring-20261125T0808Z` (25/11 08:08Z, jamais
`[REPAIRED]`) vit intacte dans `machine-myia-ai-01-2026-11-26T01-24-40.md`, et
dans le JOURNAL PG (`tags=['DEGRADED','WARN']`, archivee le 26/11). La fenetre
de lecture de l'organe s'arretait a 48 h : la declaration en sortait, sans un
mot, et la lane la re-posait a la main.

Le census est la lecture du journal par tags ou l'organe voit les
declarations ET les reparations de n'importe quel age, lu cle par cle (un
appel global depassait le plafond de sortie de 300 000 caracteres du serveur)
et seulement quand le serveur annonce qu'il lit aussi le jeton de tete du
corps (`leadingTokens`). Le store ne decide de rien : les closures restent
resolues par la logique unique de l'organe.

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
TRUNCATION = "\n\n[...]\n\n--- OUTPUT TRUNCATED AT 300000 CHARACTERS ---"
# Ce que l'hote RSM colle APRES le marqueur (mesure 29/11, store reel).
FOOTERS = ('\n\n[NOTIF] 1 message(s) non lu(s) en inbox. a:ws. Use '
           'roosync_messages action:"inbox".\n\n[\u23f1 roosync_dashboard 33ms]')
T2 = "2026-11-01T08:00:00.000Z"
T3 = "2026-11-02T10:00:00.000Z"


class Raw(str):
    """Texte brut rendu tel quel par le faux store (sortie tronquee)."""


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
        os.environ.pop("ORGAN_CENSUS_PAGING", None)
        os.environ.pop("ORGAN_CENSUS_SCALED_BUDGET", None)
        self.census_calls = []
        self.archive_reads = []

    # --- store hors-ligne ------------------------------------------------

    def fake_store(self, live=None, archives=None, files=None, census=_DEFAULT,
                   census_by_key=None):
        """`census` : l'enveloppe servie (dict) ; une chaine = un rejet
        serveur ; `Raw` = un texte rendu tel quel ; `MUTE` = le store ne
        repond pas ; `_DEFAULT` = census servi mais vide. `census_by_key`
        surcharge la reponse pour une cle precise."""
        live = live or {}
        archives = archives or {}
        files = files or {}
        census_by_key = census_by_key or {}
        state = {"census": (self.census_envelope([]) if census is _DEFAULT
                            else census)}

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            kind = arguments.get("type")
            if kind == "machine":
                key = "machine-" + str(arguments.get("machineId"))
            elif kind == "workspace":
                key = "workspace-" + str(arguments.get("workspace"))
            else:
                key = "global"
            if action == "census":
                self.census_calls.append(arguments)
                payload = census_by_key.get(key, state["census"])
                if callable(payload):
                    payload = payload(arguments)
                if payload is MUTE:
                    return None
                if isinstance(payload, Raw):
                    return {"content": [{"type": "text", "text": str(payload)}]}
                if isinstance(payload, str):
                    return payload
                body = json.dumps(payload)
                return {"content": [{"type": "text", "text": body}]}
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

    def census_envelope(self, messages, leading_tokens=True):
        envelope = {"success": True, "action": "census", "messages": messages,
                    "pgCensusWindow": "complete"}
        if leading_tokens:
            envelope["leadingTokens"] = True
        return envelope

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
        self.assertEqual(payload["census"]["keys"], 1)
        self.assertEqual(payload["census"]["unserved"], [])
        self.assertEqual(payload["totals"]["overdue"], 1)

    # --- cle par cle : jamais un appel global (mesure 29/11) ---------------

    def test_the_census_is_read_once_per_listed_key_with_its_identity(self):
        # Un appel global faisait 300 075 caracteres et le serveur le tronquait
        # a 300 000 : chaque cle listee est lue avec SON identite, la meme que
        # le `read`, et aucun appel ne part sans cle.
        self.fake_store({"global": [], "machine-m1": [], KEY: []})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        identities = sorted(
            (c.get("type"), c.get("machineId") or "", c.get("workspace") or "")
            for c in self.census_calls)
        self.assertEqual(identities, [("global", "", ""),
                                      ("machine", "m1", ""),
                                      ("workspace", "", "ws")])
        self.assertIn("cle par cle", out)

    def test_a_truncated_census_is_unserved_and_keeps_the_verdict(self):
        # La reponse coupee au plafond n'est plus du JSON, mais l'instrument
        # n'est pas casse : la cle est NOMMEE non servie, pas de exit 1, et la
        # sonnerie reste possible sur tous les sieges.
        truncated = Raw(json.dumps(self.census_envelope(
            [self.message(OLD, tags=["DEGRADED"])]))[:80] + TRUNCATION)
        self.fake_store({KEY: []}, {}, {}, census=truncated)
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn("census du journal non servi", err)
        self.assertIn(KEY, err)
        self.assertIn("tronque au plafond", err)
        self.assertNotIn("enveloppe inexploitable", err)

    def test_the_marker_inside_a_served_message_is_not_a_truncation(self):
        # Temoin NEGATIF : un message qui CITE le marqueur (ce ticket en
        # parle) dans une enveloppe complete reste servi.
        declaration = self.message(OLD, tags=["DEGRADED"],
                                   content="mcp muet" + TRUNCATION)
        self.fake_store({KEY: []}, {}, {},
                        census=self.census_envelope([declaration]))
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertNotIn("non servi", err)

    def test_one_mute_key_keeps_the_other_keys_declarations(self):
        # Une cle muette sur deux : la declaration de l'autre cle sonne, et
        # la cle muette est nommee - jamais « aucune declaration ».
        other = "workspace-other"
        declaration = self.message(OLD, tags=["DEGRADED"], lane="b|other")
        self.fake_store({KEY: [], other: []}, {}, {},
                        census_by_key={KEY: MUTE,
                                       other: self.census_envelope([declaration])})
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("b|other", out)
        self.assertIn(f"{KEY} (transport muet)", err)
        self.assertIn("PARTIEL", out)

    def test_a_census_blind_to_leading_tokens_is_not_served(self):
        # Mesure 29/11 : 97 reparations sur 215 n'ont que le jeton de tete.
        # Un serveur qui ne lit que la colonne tags rendrait la declaration
        # taguee sans la reparation non taguee qui la ferme : la sonnerie
        # serait fausse. Sans l'annonce `leadingTokens`, la passe s'arrete,
        # le census est NON servi et le verdict reste celui de la fenetre.
        declaration = self.message(OLD, tags=["DEGRADED"])
        self.fake_store({"global": [], KEY: []}, {}, {},
                        census=self.census_envelope([declaration],
                                                    leading_tokens=False))
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.census_calls), 1, self.census_calls)
        self.assertIn("census du journal non servi", err)
        self.assertIn("jeton de tete", err)
        self.assertNotIn("SONNERIE", out)

    def test_a_malformed_key_names_itself_in_the_instrument_error(self):
        self.fake_store({KEY: []}, {}, {}, census=Raw("pas du json"))
        code, out, err = self.run_main()
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"census: enveloppe inexploitable ({KEY} :", err)

    def test_the_time_budget_names_the_keys_left_unread(self):
        # Un store qui ralentit ne doit pas immobiliser le cycle : passe le
        # budget, les cles restantes sont NOMMEES, rien n'est appele pour elles.
        # depart, garde de la 1re cle, puis le budget est passe.
        ticks = iter([0.0, 0.0] + [61.0] * 10)
        calls = []

        def call(arguments, url, bearer, timeout=10.0, return_rejected_text=False):
            calls.append(arguments)
            return {"content": [{"type": "text",
                                 "text": json.dumps(self.census_envelope([]))}]}

        entries, report = cde.read_journal_census(
            call, "u", "b", keys=["global", "workspace-a", "workspace-b"],
            time_budget=60.0, clock=lambda: next(ticks))
        self.assertEqual(entries, [])
        self.assertEqual(len(calls), 1, calls)
        self.assertFalse(report["served"], report)
        self.assertEqual(len(report["unserved"]), 1, report)
        self.assertIn("2 cle(s) non lue(s)", report["unserved"][0])
        self.assertIn("workspace-a", report["unserved"][0])
        self.assertIn("workspace-b", report["unserved"][0])

    # --- le budget se derive du nombre de cles -----------------------------

    def timed_reader(self, seconds_per_call, response=None):
        """Faux store dont chaque appel du census avance l'horloge de
        `seconds_per_call`. `response(arguments)` rend la reponse brute
        (None = transport muet) ; par defaut, un census servi et vide."""
        now = [0.0]
        calls = []

        def call(arguments, url, bearer, timeout=10.0, return_rejected_text=False):
            calls.append(arguments)
            now[0] += seconds_per_call
            if response is not None:
                return response(arguments)
            return {"content": [{"type": "text",
                                 "text": json.dumps(self.census_envelope([]))}]}

        return call, calls, (lambda: now[0])

    def test_the_budget_is_2_5_s_per_key_with_a_60_s_floor(self):
        self.assertEqual(cde.census_time_budget(3), 60.0)
        self.assertEqual(cde.census_time_budget(24), 60.0)
        self.assertEqual(cde.census_time_budget(95), 237.5)

    def test_a_slow_seat_reads_every_key_within_the_derived_budget(self):
        # Mesure 29/11 hors LAN : 60 s fixes laissaient 14 a 19 cles sur 95
        # non lues. 40 cles a 1,6 s = 64 s : au-dela des 60 s, dans les 100 s
        # du budget derive - toutes les cles sont lues.
        keys = [f"workspace-{i}" for i in range(40)]
        call, calls, clock = self.timed_reader(1.6)
        _, report = cde.read_journal_census(call, "u", "b", keys=keys,
                                            clock=clock)
        self.assertEqual(len(calls), 40, report)
        self.assertTrue(report["served"], report)

    def test_the_budget_kill_switch_restores_the_fixed_60_s(self):
        os.environ["ORGAN_CENSUS_SCALED_BUDGET"] = "0"
        self.assertEqual(cde.census_time_budget(95), 60.0)
        keys = [f"workspace-{i}" for i in range(40)]
        call, calls, clock = self.timed_reader(1.6)
        _, report = cde.read_journal_census(call, "u", "b", keys=keys,
                                            clock=clock)
        # 38 cles lues (60,8 s apres la 38e), les 2 suivantes nommees.
        self.assertEqual(len(calls), 38, report)
        self.assertFalse(report["served"], report)
        self.assertIn("2 cle(s) non lue(s), budget de 60 s epuise",
                      report["unserved"][0])

    def test_a_dead_store_is_still_bounded_by_the_derived_budget(self):
        # Un timeout de 10 s par cle muette : la passe s'arrete apres 24
        # appels (240 s > 237,5 s), jamais 95 × 10 s.
        keys = [f"workspace-{i}" for i in range(95)]
        call, calls, clock = self.timed_reader(10.0, response=lambda a: None)
        _, report = cde.read_journal_census(call, "u", "b", keys=keys,
                                            clock=clock)
        self.assertEqual(len(calls), 24, len(calls))
        self.assertFalse(report["served"], report)
        self.assertIn("71 cle(s) non lue(s)", report["unserved"][-1])


    # --- une cle plus lourde que le plafond se lit en pages ----------------

    def truncated_page(self, messages, cut_inside):
        """Page telle que le serveur la rend : JSON indente, coupe DANS la
        ligne `cut_inside`, marqueur, puis les pieds de page de l'hote."""
        body = json.dumps(self.census_envelope(messages), indent=2)
        cut = body.index(f'"id": "{cut_inside}"') + 12
        return Raw(body[:cut] + TRUNCATION + FOOTERS)

    def test_the_host_footers_after_the_marker_are_still_a_truncation(self):
        # Mesure 29/11 : `[NOTIF] ...` et `[⏱ roosync_dashboard NNms]` suivent
        # le marqueur ; ancre en fin de texte sans eux, la troncature n'etait
        # plus reconnue -> erreur d'instrument, exit 1 sur chaque siege.
        truncated = Raw(json.dumps(self.census_envelope(
            [self.message(OLD, tags=["DEGRADED"])]))[:80] + TRUNCATION + FOOTERS)
        self.fake_store({KEY: []}, {}, {}, census=truncated)
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn("tronque au plafond", err)
        self.assertIn("aucune ligne complete nouvelle en page 1", err)
        self.assertNotIn("enveloppe inexploitable", err)
        self.assertEqual(len(self.census_calls), 1, self.census_calls)

    def test_the_marker_followed_by_prose_is_not_a_truncation(self):
        # Temoin NEGATIF du motif : seuls des pieds de page `[...]` peuvent
        # suivre le marqueur ; de la prose apres lui n'est pas une coupure.
        self.assertIsNotNone(cde._CENSUS_TRUNCATED.search("x" + TRUNCATION + FOOTERS))
        self.assertIsNone(cde._CENSUS_TRUNCATED.search(
            "x" + TRUNCATION + "\n\nla suite du corps du message"))

    def test_a_heavy_key_is_read_in_pages_and_closes_across_them(self):
        # La declaration de a|ws est en page 1, sa reparation en page 2 : elle
        # est fermee. Celle de b|x, ligne frontiere des deux pages, n'est
        # comptee qu'une fois et sonne.
        first = self.message(OLD, tags=["DEGRADED"], identifier="m-1")
        boundary = self.message(T2, tags=["DEGRADED"], lane="b|x",
                                identifier="m-2")
        repair = self.message(T3, tags=["REPAIRED"],
                              content="[REPAIRED] mcp muet revenu",
                              identifier="m-3")
        page1 = self.truncated_page([first, boundary, repair], "m-3")
        page2 = self.census_envelope([boundary, repair])
        self.fake_store({KEY: []}, {}, {},
                        census_by_key={KEY: lambda a: page2 if a.get("since") else page1})
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertEqual(len(self.census_calls), 2, self.census_calls)
        self.assertNotIn("since", self.census_calls[0])
        self.assertEqual(self.census_calls[1]["since"], T2)
        rings = [line for line in out.splitlines() if line.startswith("SONNERIE")]
        self.assertEqual(len([r for r in rings if "b|x" in r]), 1, out)
        self.assertFalse([r for r in rings if LANE in r], out)
        self.assertIn(f"lue(s) en pages : {KEY} (2)", out)
        self.assertNotIn("non servi", err)

    def test_a_page_that_brings_nothing_new_names_the_key(self):
        # Le serveur rend la meme page a chaque `since` : la cle est NOMMEE
        # non servie a la 2e page, ses lignes ne comptent pas, pas de boucle.
        first = self.message(OLD, tags=["DEGRADED"], identifier="m-1")
        other = self.message(T2, tags=["DEGRADED"], identifier="m-2")
        page1 = self.truncated_page([first, other], "m-2")
        self.fake_store({KEY: []}, {}, {}, census_by_key={KEY: page1})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.census_calls), 2, self.census_calls)
        self.assertIn("aucune ligne complete nouvelle en page 2", err)
        self.assertNotIn("SONNERIE", out)

    def test_a_missing_last_page_leaves_the_key_unserved(self):
        # Jamais une liste plus courte : sans sa derniere page, la cle est non
        # servie et la declaration de la page 1 ne sonne pas sur le census.
        first = self.message(OLD, tags=["DEGRADED"], identifier="m-1")
        other = self.message(T2, tags=["DEGRADED"], identifier="m-2")
        page1 = self.truncated_page([first, other], "m-2")
        self.fake_store({KEY: []}, {}, {},
                        census_by_key={KEY: lambda a: MUTE if a.get("since") else page1})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"{KEY} (transport muet, page 2)", err)
        self.assertNotIn("SONNERIE", out)

    def test_the_paging_kill_switch_keeps_one_call(self):
        os.environ["ORGAN_CENSUS_PAGING"] = "0"
        first = self.message(OLD, tags=["DEGRADED"], identifier="m-1")
        other = self.message(T2, tags=["DEGRADED"], identifier="m-2")
        self.fake_store({KEY: []}, {}, {},
                        census_by_key={KEY: self.truncated_page([first, other], "m-2")})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.census_calls), 1, self.census_calls)
        self.assertIn("tronque au plafond", err)
        self.assertNotIn("SONNERIE", out)

    def endless_pages(self):
        """Une cle dont chaque page est tronquee et apporte une ligne neuve :
        la pagination ne finit jamais d'elle-meme."""
        served = []

        def page(arguments):
            served.append(arguments.get("since"))
            n = len(served)
            row = self.message(f"2026-11-01T08:{n:02d}:00.000Z",
                               tags=["DEGRADED"], identifier=f"m-{n}")
            cut = self.message(f"2026-11-01T09:{n:02d}:00.000Z",
                               tags=["DEGRADED"], identifier=f"c-{n}")
            return self.truncated_page([row, cut], f"c-{n}")

        return page

    def test_a_key_that_never_ends_stops_at_the_page_cap(self):
        # Temoin de la borne CENSUS_MAX_PAGES (remarque web1 sur #5014) : la
        # cle est NOMMEE non servie, ses lignes ne comptent pas.
        self.fake_store({KEY: []}, {}, {},
                        census_by_key={KEY: self.endless_pages()})
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.census_calls), cde.CENSUS_MAX_PAGES,
                         len(self.census_calls))
        self.assertIn(f"{cde.CENSUS_MAX_PAGES} pages sans fin", err)
        self.assertNotIn("SONNERIE", out)

    def test_the_budget_stops_a_key_between_two_pages(self):
        # 4 s par page sur une cle sans fin : passe 60 s apres la 16e page,
        # avant la borne de 20 pages - la cle est nommee, la passe s'arrete.
        page = self.endless_pages()

        def response(arguments):
            return {"content": [{"type": "text", "text": str(page(arguments))}]}

        call, calls, clock = self.timed_reader(4.0, response=response)
        entries, report = cde.read_journal_census(call, "u", "b", keys=[KEY],
                                                  clock=clock)
        self.assertEqual(entries, [])
        self.assertEqual(len(calls), 16, len(calls))
        self.assertFalse(report["served"], report)
        self.assertIn("budget de 60 s epuise en page 16", report["unserved"][0])

    # --- #5104 : une lecture bornee, pour un appelant a horizon date --------

    def test_since_bounds_the_first_page_and_paging_keeps_bounding(self):
        # Sans `since`, la premiere page relit TOUT le journal : sur le tag
        # `ask-user` du `global` (3 297 rangees, 54 jours) cela depasse la
        # borne de 20 pages (mesure web2, 08/12). Avec une borne, la fenetre
        # tient en quelques pages ; les pages suivantes restent bornees par le
        # curseur, jamais par la borne de depart.
        boundary = self.message(T2, tags=["ASK-USER"], identifier="m-2")
        repair = self.message(T3, tags=["ASK-USER"], identifier="m-3")
        page1 = self.truncated_page([boundary, repair], "m-3")
        page2 = self.census_envelope([boundary, repair])

        def call(arguments, url, bearer, timeout=10.0, return_rejected_text=False):
            self.census_calls.append(arguments)
            if arguments.get("since") == T2:
                # Enveloppe complete : le store la serialise, comme fake_store.
                body = json.dumps(page2)
            else:
                body = str(page1)
            return {"content": [{"type": "text", "text": body}]}

        entries, report = cde.read_journal_census(
            call, "u", "b", keys=[KEY], since="2026-11-01T00:00:00Z")
        self.assertEqual(self.census_calls[0]["since"], "2026-11-01T00:00:00Z")
        self.assertEqual(self.census_calls[1]["since"], T2)
        self.assertEqual(len(self.census_calls), 2, self.census_calls)
        self.assertTrue(report["served"], report)
        self.assertEqual(len(entries), 2)
        self.assertEqual(report["paged"], {KEY: 2})

    def test_an_explicit_page_cap_bounds_the_read(self):
        # 30 jours d'ASK-USER = 21 pages : l'appelant relève le plafond, la
        # cle n'est plus « non servie » par defaut.
        calls = []

        def call(arguments, url, bearer, timeout=10.0, return_rejected_text=False):
            calls.append(arguments)
            n = len(calls)
            if n < 3:
                row = self.message(f"2026-11-01T08:0{n}:00.000Z",
                                   tags=["ASK-USER"], identifier=f"m-{n}")
                cut = self.message(f"2026-11-01T09:0{n}:00.000Z",
                                   tags=["ASK-USER"], identifier=f"c-{n}")
                return {"content": [{"type": "text",
                                     "text": str(self.truncated_page([row, cut], f"c-{n}"))}]}
            return {"content": [{"type": "text",
                                 "text": json.dumps(self.census_envelope([]))}]}

        _, report = cde.read_journal_census(call, "u", "b", keys=[KEY], max_pages=1)
        self.assertEqual(len(calls), 1, len(calls))
        self.assertFalse(report["served"])
        self.assertIn("1 pages sans fin", report["unserved"][0])

        calls.clear()
        entries, report = cde.read_journal_census(call, "u", "b", keys=[KEY],
                                                  max_pages=5)
        self.assertEqual(len(calls), 3, len(calls))
        self.assertTrue(report["served"], report)
        self.assertEqual(len(entries), 2)
        self.assertEqual(report["paged"], {KEY: 3})


if __name__ == "__main__":
    unittest.main()
