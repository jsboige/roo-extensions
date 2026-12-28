#!/usr/bin/env python3
"""test_degraded_escalations_scope_lane.py — portee hors ligne, mesure
d'apres-geste, filtre par lane, nom du cas (#5756, #5178, #5232, #5016 c).

Ces quatre items partagent le meme fichier de l'organe
(`scripts/diagnostic/check-degraded-escalations.py`) et la meme promesse :
l'organe **DIT** ce qu'il mesure, sans changer ce qu'il ferme. Les tests
ci-dessous sont ecrits sur des corps REELS :

* #5756 : le corps du 24/12 18:02:05Z (`myia-po-2025:CoursIA`) — une portee
  ecrite derriere le jeton `[REPAIRED] scope: …`, qui n'est pas lue et ferme
  toute la lane ; le meme texte avec la portee sur SA ligne ; une portee
  placee DERRIERE une decoration que la lecture refuse (review rx#5816) ;
* #5178 : un `[REPAIRED]` qui ne cite aucune mesure d'apres-geste, et les
  DEUX ecritures de l'heure que la mesure doit lire (`HH:MMZ` et l'instant
  ISO) ;
* #5232 : `--lane machine:workspace` — une lane propre pendant que la
  flotte est en retard, une lane en retard, une lane inconnue ;
* #5016 (c) : le WARN qui nomme LE cas (`portee vide` / `texte libre sans
  cible` / `cible mal formee` / `cible hors fenetre`).

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.
"""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations_scope_lane", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()

# Deux cycles apres la pose des escalades (cadence par defaut de l'organe) :
# NOW = 2026-11-04T01:00:00Z. Les escalades des 02/11 et du 03/11 sont donc
# echues, une pose du 03/11 13:00Z ne l'est pas.
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")

# La forme de la mesure (#5178) est ANNONCEE le 23/12 01:32Z : une fermeture
# posee AVANT cette date ne mesure pas l'adoption de la forme — elle est
# COMPTEE, elle ne porte pas de ligne (review rx#5816, 25/12 : 865 lignes
# par passe complete, sur des messages que personne ne peut plus corriger).
NOW_DEC = "2026-12-25T01:00:00Z"

# Le corps REEL du 24/12 18:02:05Z (myia-po-2025:CoursIA), recopie de
# l'issue #5756 : la portee est derriere le jeton, sur SA ligne de jeton.
REAL_INLINE_BODY = ("[REPAIRED] scope: Search-04 Rust #32245 — nouveau "
                    "démarrage du noyau rust réussi")

# Les six formes que la mesure doit lire (review rx#5816, 25/12) : les
# quatre dernieres n'etaient PAS lues — une lane qui obeit mot pour mot a
# l'avertissement etait avertie au passage suivant.
MEASURE_FORMS = (
    "mesure a 2026-12-25T18:05:00Z : 42/42 sondes OK",
    "mesuré à 2026-12-25T18:05Z : 42/42 sondes OK",
    "mesure a 18:05Z : 42/42 sondes OK",
    "mesuré à 18:05Z : 42/42 sondes OK",
    "mesuré à 18:05 UTC : 42/42 sondes OK",
    "mesurée à 2026-12-25T18:05:00Z : 42/42",
)


class ScopeLaneContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Un test ne lit jamais la config reelle du siege ni ne part en
        # reseau (meme garantie que la suite de l'organe).
        for patcher in (
                mock.patch.dict(os.environ),
                mock.patch.object(cde, "read_hkcu_env_pointer",
                                  return_value=None),
                mock.patch.object(cde, "ORGAN_ENV_FILE",
                                  self.root / "no-seat-default.env")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)

    # --- outils -------------------------------------------------------

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *args):
        argv = []
        for path in args:
            argv += ["--dashboard-file", str(path)]
        return cde.main(argv + ["--now", NOW, "--env-file", ""])

    def run_main_capture(self, *args):
        """(code, stdout, stderr) — le WARN #5756/#4990 sort sur stdout."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.run_main(*args)
        return code, out.getvalue(), err.getvalue()

    def run_main_capture_at(self, now, *args):
        argv = []
        for path in args:
            argv += ["--dashboard-file", str(path)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(argv + ["--now", now, "--env-file", ""])
        return code, out.getvalue(), err.getvalue()

    def entries_of(self, path):
        entries, errors = cde.load_entries([path])
        self.assertEqual(errors, [])
        return entries

    def statuses(self, path):
        entries = self.entries_of(path)
        return {item["posted"]: item["status"]
                for item in cde.collect_escalations(entries,
                                                    cde.parse_ts(NOW))}

    # --- #5756 : une portee ecrite HORS de sa ligne --------------------

    def two_escalations(self, name, repair):
        """Deux escalades de la lane `a|ws` (Lean-09 puis Search-04 Rust) et
        la reparation `repair`."""
        return self.dashboard(name, (
            "### [2026-11-02T23:25:00.000Z] a|ws\n\n"
            "[DEGRADED] Lean-09 : trois réponses fournisseur vides (#31574)\n\n"
            "### [2026-11-03T00:13:00.000Z] a|ws\n\n"
            "[DEGRADED] Search-04 Rust #32245 : le noyau rust ne répond pas\n\n"
            + repair + "\n"))

    def test_inline_scope_is_warned_and_still_closes_the_whole_lane(self):
        # Le cas REEL du 24/12 18:02:05Z : la portee est derriere le jeton.
        # Elle n'est pas lue (`scoped: false`) — le comportement ne change
        # pas — mais l'organe le DIT (#5756 (a)).
        path = self.two_escalations(
            "inline.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n" + REAL_INLINE_BODY)
        entries = self.entries_of(path)
        repaired = [entry for entry in entries if cde.is_repaired(entry)]
        self.assertEqual(len(repaired), 1)
        refs, times, scoped = cde.repair_scope(repaired[0])
        # La lecture ne change pas : la portee n'est pas lue.
        self.assertFalse(scoped)
        self.assertEqual(refs, set())
        self.assertEqual(times, set())
        # Le comportement ne change pas non plus : la lane entierement fermee.
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "repaired",
            "2026-11-03T00:13:00Z": "repaired"})
        notices = cde.inline_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("portee ecrite hors de sa ligne", notices[0])
        self.assertIn("NON LUE", notices[0])
        self.assertIn("scope: Search-04 Rust #32245", notices[0])
        self.assertIn("ferme toute la lane", notices[0])
        # La forme COMPTE : ecrite sur la ligne du jeton — c'est la forme
        # mesuree du 24/12 (la lane a voulu ecrire sa portee derriere le
        # jeton).
        self.assertIn("sur la ligne du jeton", notices[0])
        # La forme est etiquette dans la structure, pas dans le texte.
        repairs = cde.inline_scope_repairs(entries)
        self.assertEqual(len(repairs), 1, repairs)
        self.assertEqual(repairs[0][2], [
            ("scope: Search-04 Rust #32245 — nouveau démarrage du noyau rust "
             "réussi", "token")])

    def test_a_scope_cited_elsewhere_in_the_body_is_counted_not_lined(self):
        # Une lane qui EXPLIQUE ce qu'une portee faisait cite la portee dans
        # sa prose : l'occurrence n'est pas sur la ligne du jeton. Elle est
        # COMPTEE (forme `body`) mais elle ne donne PAS de ligne : une
        # citation ne se corrige pas comme une portee derriere le jeton, et
        # une ligne par ecriture ferait des centaines de lignes par passe
        # (review rx#5816, 25/12).
        path = self.two_escalations(
            "cited.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n"
            "la portee precedente etait scope: 00:11Z — elle ne fermait rien\n")
        entries = self.entries_of(path)
        repairs = cde.inline_scope_repairs(entries)
        self.assertEqual(len(repairs), 1, repairs)
        self.assertEqual(repairs[0][2], [("scope: 00:11Z — elle ne fermait rien",
                                          "body")])
        self.assertEqual(cde.inline_scope_notices(entries), [])
        # Le compte reste : la forme est visible dans le rapport.
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("1 dans le corps", out)

    def test_scope_on_its_own_line_is_read_and_not_warned(self):
        # Le MEME texte, la portee sur SA ligne : elle est lue, elle scope,
        # seule l'escalade nommee est fermee — et rien n'est signale.
        path = self.two_escalations(
            "own-line.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] Search-04 Rust #32245 — nouveau démarrage du noyau "
            "rust réussi\nscope: Search-04 Rust #32245\n")
        entries = self.entries_of(path)
        repaired = [entry for entry in entries if cde.is_repaired(entry)]
        refs, times, scoped = cde.repair_scope(repaired[0])
        self.assertTrue(scoped)
        self.assertIn("#32245", refs)
        self.assertEqual(cde.inline_scope_notices(entries), [])
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "repaired"})

    def test_a_repair_that_also_has_a_read_scope_is_not_told_it_closes_the_lane(self):
        # Review rx#5816 (25/12) : un corps qui porte EN OUTRE une ligne de
        # portee LUE ne ferme pas toute la lane. L'avertir « ferme toute la
        # lane » serait FAUX : la lane qui le croit repose une escalade qui
        # n'a pas ete fermee. Ces cas sont comptes a part, sans ligne.
        path = self.two_escalations(
            "both.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau relancé, hors scope: la migration\n"
            "scope: 18:02Z\n")
        entries = self.entries_of(path)
        repaired = [entry for entry in entries if cde.is_repaired(entry)]
        refs, times, scoped = cde.repair_scope(repaired[0])
        self.assertTrue(scoped)
        # Aucune ligne « ferme toute la lane ».
        self.assertEqual(cde.inline_scope_notices(entries), [])
        # Le cas n'est pas non plus compte comme « hors ligne » : il est
        # compte A PART.
        self.assertEqual(cde.inline_scope_repairs(entries), [])
        with_marker = cde.inline_scope_with_marker(entries)
        self.assertEqual(len(with_marker), 1, with_marker)
        self.assertEqual(with_marker[0][2],
                         [("scope: la migration", "token")])
        # Les deux escalades restent ouvertes : la portee lue (`18:02Z`) ne
        # nomme aucune d'elles — l'echeance reste due (2).
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 2, out)
        self.assertIn("portee-lue=1", out)

    def test_a_decorated_scope_line_is_counted_as_its_own_form(self):
        # Une portee SEULE sur sa ligne, derriere une decoration que la
        # lecture refuse (review rx#5816, 25/12) : elle n'est pas lue, mais
        # c'est une portee VOULUE — pas une citation. Troisieme forme,
        # comptee a part, sans ligne.
        for label, body in (
                ("indent", "    scope: 18:02Z"),
                ("puce", "- scope: 18:02Z"),
                ("citation", "> scope: 18:02Z"),
                ("code", "`scope: 18:02Z`"),
                ("emphase", "**scope:** 18:02Z")):
            with self.subTest(form=label):
                path = self.two_escalations(
                    f"deco-{label}.md",
                    "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
                    "[REPAIRED] noyau relancé\n" + body + "\n")
                entries = self.entries_of(path)
                repaired = [entry for entry in entries if cde.is_repaired(entry)]
                # La decoration n'est PAS lue.
                self.assertFalse(cde.repair_scope(repaired[0])[2])
                repairs = cde.inline_scope_repairs(entries)
                self.assertEqual(len(repairs), 1, repairs)
                self.assertEqual(repairs[0][2][0][1], "decorated")
                # Aucun avertissement « ferme toute la lane » : la forme
                # est comptee, pas signalee.
                self.assertEqual(cde.inline_scope_notices(entries), [])

    def test_inline_scope_is_counted_at_the_end_of_the_run(self):
        # Le compteur (#5756 (a)) : ce que la lane compte sur une passe.
        path = self.two_escalations(
            "inline-count.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n" + REAL_INLINE_BODY)
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("portee-hors-ligne=1", out)
        self.assertIn("1 sur la ligne du jeton", out)

    def test_prose_without_a_value_is_not_a_scope(self):
        # Une prose qui parle de portee sans VALEUR n'est pas une portee
        # (decision du 25/12, troisieme tiret) : rien n'est signale.
        path = self.two_escalations(
            "prose.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] le noyau rust a demarre ; la portee a ete lue\n")
        entries = self.entries_of(path)
        self.assertEqual(cde.inline_scope_notices(entries), [])

    def test_a_marker_without_a_value_is_not_counted(self):
        # Un `scope:` sans valeur n'est pas une portee : ni lue, ni comptee.
        path = self.two_escalations(
            "empty-marker.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] le noyau rust a demarre\nscope:\n")
        entries = self.entries_of(path)
        self.assertEqual(cde.inline_scope_notices(entries), [])
        self.assertEqual(cde.inline_scope_repairs(entries), [])

    # --- #5178 : une fermeture sans mesure d'apres-geste ----------------

    def one_escalation(self, name, repair):
        return self.dashboard(name, (
            "### [2026-11-03T00:13:00.000Z] a|ws\n\n"
            "[DEGRADED] Search-04 Rust #32245 : le noyau rust ne répond pas\n\n"
            + repair + "\n"))

    def one_escalation_december(self, name, repair):
        """Le meme scenario, pose APRES l'annonce de la forme (23/12)."""
        return self.dashboard(name, (
            "### [2026-12-24T00:13:00.000Z] a|ws\n\n"
            "[DEGRADED] Search-04 Rust #32245 : le noyau rust ne repond pas\n\n"
            + repair + "\n"))

    def test_closure_without_measurement_is_warned_but_accepted(self):
        path = self.one_escalation_december(
            "no-measure.md",
            "### [2026-12-24T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW_DEC))
        closed = cde.unmeasured_closures(entries, escalations)
        self.assertEqual(len(closed), 1, closed)
        self.assertEqual(closed[0][2], 1)
        notices = cde.measurement_notices(entries, escalations)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("fermeture sans mesure", notices[0])
        self.assertIn("a ferme 1 escalade(s)", notices[0])
        # La forme exacte et un exemple (review rx#5816, 25/12).
        self.assertIn("mesure a <heure UTC> : <valeur>", notices[0])
        self.assertIn("mesure a 18:05Z : 42/42 sondes OK", notices[0])
        # La fermeture reste acceptee : rien n'est rouvert, le code ne bouge
        # pas (0 = plus rien de degrade).
        code, out, _ = self.run_main_capture_at(NOW_DEC, path)
        self.assertEqual(code, 0)
        self.assertIn("fermetures-sans-mesure=1", out)
        self.assertIn("dont 1 depuis 2026-12-23", out)

    def test_closure_before_the_form_is_counted_but_not_lined(self):
        # La forme n'existait pas quand cette fermeture a ete ecrite :
        # l'avertir ne mesurerait aucune adoption, et 865 lignes par passe
        # complete noyent le rapport (review rx#5816, 25/12). Le compteur
        # garde le total ; la ligne, elle, ne parle que des fermetures
        # postees depuis l'ANNONCE de la forme.
        path = self.one_escalation(
            "no-measure-old.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
        self.assertEqual(len(cde.unmeasured_closures(entries, escalations)), 1)
        self.assertEqual(cde.measurement_notices(entries, escalations), [])
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("fermetures-sans-mesure=1", out)
        self.assertIn("dont 0 depuis 2026-12-23", out)
        self.assertNotIn("WARN fermeture sans mesure", out)

    def test_every_measure_form_of_the_table_is_read(self):
        # Review rx#5816 (25/12) : les DEUX ecritures de l'heure et les DEUX
        # orthographes du mot. Une lane qui obeit mot pour mot a l'avertissement
        # (`HH:MMZ`, la forme que la PORTEE lui a apprise) doit etre lue au
        # passage suivant.
        for line in MEASURE_FORMS:
            with self.subTest(line=line):
                self.assertIsNotNone(cde.MESURE_RE.search(line))
        # Une ligne qui ne cite pas de mesure n'est pas une mesure.
        self.assertIsNone(cde.MESURE_RE.search("le noyau rust a demarre"))
        self.assertIsNone(cde.MESURE_RE.search("mesure a 18:05 : 42/42"))

    def test_closure_with_a_measurement_is_not_warned(self):
        path = self.one_escalation_december(
            "with-measure.md",
            "### [2026-12-24T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n"
            "mesure a 2026-12-24T01:50:00Z : 42/42 sondes OK\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW_DEC))
        self.assertEqual(cde.unmeasured_closures(entries, escalations), [])
        self.assertEqual(cde.measurement_notices(entries, escalations), [])
        code, out, _ = self.run_main_capture_at(NOW_DEC, path)
        self.assertEqual(code, 0)
        self.assertIn("fermetures-sans-mesure=0", out)

    def test_closure_with_the_short_hour_form_is_not_warned(self):
        # La forme que l'avertissement cite mot pour mot.
        path = self.one_escalation_december(
            "with-measure-short.md",
            "### [2026-12-24T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n"
            "mesure a 18:05Z : 42/42 sondes OK\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW_DEC))
        self.assertEqual(cde.unmeasured_closures(entries, escalations), [])

    def test_a_closure_whose_body_is_not_read_is_not_counted(self):
        # Mesure live du 25/12 : le compteur disait 1 537 pour 865 lignes —
        # les fermetures dont le corps du [REPAIRED] n'est pas dans la lecture
        # etaient comptees « sans mesure ». Une lecture absente n'est pas une
        # mesure absente : compteur et lignes portent le meme nombre.
        path = self.one_escalation_december(
            "body-not-read.md",
            "### [2026-12-24T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW_DEC))
        self.assertEqual(len(cde.unmeasured_closures(entries, escalations)), 1)
        # Sans le corps du [REPAIRED] dans la lecture : rien n'est compte.
        only_escalation = [entry for entry in entries
                           if not cde.is_repaired(entry)]
        self.assertEqual(
            cde.unmeasured_closures(only_escalation, escalations), [])
        self.assertEqual(
            len(cde.measurement_notices(entries, escalations)),
            sum(count for _, _, count
                in cde.unmeasured_closures(entries, escalations)))

    def test_json_carries_both_measurement_figures(self):
        path = self.one_escalation_december(
            "json-measure.md",
            "### [2026-12-24T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        argv = ["--dashboard-file", str(path), "--now", NOW_DEC,
                "--env-file", "", "--json"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(argv)
        self.assertEqual(code, 0, out.getvalue())
        totals = json.loads(out.getvalue())["totals"]
        self.assertEqual(totals["closures_without_measurement"], 1)
        self.assertEqual(totals["closures_without_measurement_since"], 1)
        self.assertEqual(totals["measure_form_announced"], "2026-12-23")

    # --- #5232 : le filtre par lane -------------------------------------

    def two_lanes(self, name):
        """Une lane en retard (`a|ws`) et une lane propre (`b|other`)."""
        return self.dashboard(name, (
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
            "[DEGRADED] mcp muet\n\n"
            "### [2026-11-03T13:00:00.000Z] b|other\n\n"
            "[DONE] rien de degrade\n"))

    def test_fleet_is_overdue_but_the_clean_lane_is_zero(self):
        path = self.two_lanes("fleet.md")
        # Sans l'option : la flotte, exit 2.
        self.assertEqual(self.run_main(path), 2)
        # Avec l'option : la sortie et le code ne derivent QUE de la lane.
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--lane", "b:other"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(argv)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("overdue=0", out.getvalue())
        # La lane qui filtre voit quand meme les echeances des autres : une
        # ligne, pas la flotte entiere.
        self.assertIn("flotte — 1 echeance(s) depassee(s) sur 2 lane(s) lue(s) ; "
                      "en retard : a|ws (1)", out.getvalue())

    def test_without_the_option_no_fleet_line_is_added(self):
        # Sans l'option, rien ne change : pas de ligne `flotte —`.
        path = self.two_lanes("fleet-plain.md")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(path)
        self.assertEqual(code, 2)
        self.assertNotIn("flotte —", out.getvalue())

    def test_overdue_lane_is_two(self):
        path = self.two_lanes("fleet2.md")
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--lane", "a:ws"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(argv)
        self.assertEqual(code, 2, out.getvalue())

    def test_unknown_lane_is_an_instrument_error_not_a_zero(self):
        # Un nom que RIEN de lu ne porte : erreur d'instrument (sortie 1),
        # jamais un 0 qui dirait « lane propre » sur une lane jamais lue.
        path = self.two_lanes("fleet3.md")
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--lane", "z:unknown"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cde.main(argv)
        self.assertEqual(code, 1)
        self.assertIn("lane inconnue", err.getvalue())

    def test_json_carries_the_fleet_summary_only_with_the_lane_option(self):
        path = self.two_lanes("fleet4.md")
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--lane", "b:other", "--json"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(argv)
        self.assertEqual(code, 0, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertIn("lanes", payload)
        self.assertEqual(payload["lanes"]["a|ws"]["overdue"], 1)
        self.assertEqual(payload["lanes"]["b|other"]["overdue"], 0)
        # Sans l'option : rien ne change — pas de cle `lanes`.
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--json"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(argv)
        self.assertEqual(code, 2, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertNotIn("lanes", payload)

    def test_lane_filter_reduces_to_the_same_identity_as_the_reader(self):
        # `machine:workspace` et `machine|workspace` designent la meme lane.
        self.assertEqual(cde.lane_filter_identity("b:other"),
                         cde.lane_identity("b|other"))
        self.assertEqual(cde.lane_filter_identity("B:Other"),
                         cde.lane_identity("b|other"))

    def test_a_lane_filter_never_posts_the_apart_summary(self):
        # Review rx#5816 (25/12) : le resume « a part » ne nomme aucune lane
        # et son empreinte est une constante par tranche — un passage filtre
        # le posterait avec le compte de la seule lane filtree, puis
        # eteindrait le resume de la FLOTTE pour la tranche. Il appartient a
        # la passe de flotte (sans --lane).
        path = self.dashboard("apart.md", (
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
            "[DEGRADED] defaut connu #3345, worktree refuse\n"))
        transport = mock.patch.object(
            cde, "_load_transport",
            side_effect=AssertionError("rien ne doit etre poste"))
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", "",
                "--lane", "a:ws", "--ring", "--ring-bearer", "bearer-de-test"]
        out, err = io.StringIO(), io.StringIO()
        with transport, contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cde.main(argv)
        # L'echeance reste due (2) ; rien n'est poste, et ce n'est pas un
        # echec d'instrument (le transport n'a meme pas ete appele).
        self.assertEqual(code, 2, err.getvalue())
        self.assertIn("rien n'est poste depuis un filtre de lane",
                      err.getvalue())
        self.assertNotIn("sonnerie ASK-USER postee", out.getvalue())

    # --- #5016 (c) : le WARN nomme LE cas -------------------------------

    def orphan_case(self, scope_value):
        path = self.two_escalations(
            "case.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] reponse\nscope: " + scope_value + "\n")
        entries = self.entries_of(path)
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        return notices[0]

    def case_of(self, notice):
        """Le cas nomme par le WARN — UN seul."""
        return notice.split("Cas : ", 1)[1].split(" ;", 1)[0]

    def test_case_named_out_of_window(self):
        self.assertEqual(self.case_of(self.orphan_case("00:11Z")),
                         "cible hors fenetre")

    def test_case_named_malformed(self):
        # Une heure hors bornes n'est pas une heure de pose.
        self.assertEqual(self.case_of(self.orphan_case("25:00Z")),
                         "cible mal formee")
        # L'instant ISO complet n'est pas lu non plus — et il ne parle PAS
        # aussi de fenetre : UN seul cas par valeur (review rx#5816).
        self.assertEqual(self.case_of(self.orphan_case("2026-11-03T00:13:00Z")),
                         "cible mal formee")

    def test_case_named_empty(self):
        # Une valeur VIDE : le cas « portee vide » (et non « texte libre »).
        self.assertEqual(cde.scope_case(""), "portee vide")
        self.assertEqual(cde.scope_case("   "), "portee vide")
        path = self.dashboard("case-vide.md", (
            "### [2026-11-02T23:25:00.000Z] a|ws\n\n"
            "[DEGRADED] Lean-09 : trois réponses fournisseur vides (#31574)\n\n"
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] reponse\nscope:   "))
        entries = self.entries_of(path)
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertEqual(self.case_of(notices[0]), "portee vide")

    def test_free_text_is_not_an_empty_scope(self):
        # Review rx#5816 (25/12) : du texte libre n'est pas une portee vide.
        # Le tableau du 05/12 (#5016) : 46 des 66 formes sont du texte libre,
        # 0 portee vide.
        for value in ("Papermill", "fetch", "le noyau du serveur web"):
            with self.subTest(value=value):
                self.assertEqual(cde.scope_case(value),
                                 "texte libre sans cible")
                self.assertEqual(self.case_of(self.orphan_case(value)),
                                 "texte libre sans cible")


if __name__ == "__main__":
    unittest.main()
