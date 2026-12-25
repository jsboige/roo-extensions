#!/usr/bin/env python3
"""test_degraded_escalations_scope_lane.py — portee hors ligne, mesure
d'apres-geste, filtre par lane, nom du cas (#5756, #5178, #5232, #5016 c).

Ces quatre items partagent le meme fichier de l'organe
(`scripts/diagnostic/check-degraded-escalations.py`) et la meme promesse :
l'organe **DIT** ce qu'il mesure, sans changer ce qu'il ferme. Les tests
ci-dessous sont ecrits sur des corps REELS :

* #5756 : le corps du 24/12 18:02:05Z (`myia-po-2025:CoursIA`) — une portee
  ecrite derriere le jeton `[REPAIRED] scope: …`, qui n'est pas lue et ferme
  toute la lane ; le meme texte avec la portee sur SA ligne ;
* #5178 : un `[REPAIRED]` qui ne cite aucune mesure d'apres-geste ;
* #5232 : `--lane machine:workspace` — une lane propre pendant que la
  flotte est en retard, une lane en retard, une lane inconnue ;
* #5016 (c) : le WARN qui nomme LE cas (`portee vide` / `cible hors
  fenetre` / `cible mal formee`).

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

# Le corps REEL du 24/12 18:02:05Z (myia-po-2025:CoursIA), recopie de
# l'issue #5756 : la portee est derriere le jeton, sur SA ligne de jeton.
REAL_INLINE_BODY = ("[REPAIRED] scope: Search-04 Rust #32245 — nouveau "
                    "démarrage du noyau rust réussi")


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
        # jeton). Une citation ailleurs dans le corps est distinguee.
        self.assertIn("sur la ligne du jeton", notices[0])

    def test_a_scope_cited_elsewhere_in_the_body_is_told_apart(self):
        # Une lane qui EXPLIQUE ce qu'une portee faisait cite la portee dans
        # sa prose : l'occurrence n'est pas sur la ligne du jeton. Elle est
        # signalee, mais d'une autre forme — les deux ne se corrigent pas de
        # la meme facon, donc les compteurs les portent separement.
        path = self.two_escalations(
            "cited.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n"
            "la portee precedente etait scope: 00:11Z — elle ne fermait rien\n")
        entries = self.entries_of(path)
        repairs = cde.inline_scope_repairs(entries)
        self.assertEqual(len(repairs), 1, repairs)
        self.assertEqual(repairs[0][2], [("scope: 00:11Z — elle ne fermait rien",
                                          False)])
        notices = cde.inline_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("ecrite ailleurs dans le corps", notices[0])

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

    def test_inline_scope_is_counted_at_the_end_of_the_run(self):
        # Le compteur (#5756 (a)) : ce que la lane compte sur une passe.
        path = self.two_escalations(
            "inline-count.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n" + REAL_INLINE_BODY)
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("portee-hors-ligne=1", out)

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

    def test_closure_without_measurement_is_warned_but_accepted(self):
        path = self.one_escalation(
            "no-measure.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
        closed = cde.unmeasured_closures(entries, escalations)
        self.assertEqual(len(closed), 1, closed)
        self.assertEqual(closed[0][2], 1)
        notices = cde.measurement_notices(entries, escalations)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("fermeture sans mesure", notices[0])
        self.assertIn("a ferme 1 escalade(s)", notices[0])
        # La fermeture reste acceptee : rien n'est rouvert, le code ne bouge
        # pas (0 = plus rien de degrade).
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("fermetures-sans-mesure=1", out)

    def test_closure_with_a_measurement_is_not_warned(self):
        path = self.one_escalation(
            "with-measure.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n"
            "mesure a 2026-11-03T01:50:00Z : 42/42 sondes OK\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
        self.assertEqual(cde.unmeasured_closures(entries, escalations), [])
        self.assertEqual(cde.measurement_notices(entries, escalations), [])
        code, out, _ = self.run_main_capture(path)
        self.assertEqual(code, 0)
        self.assertIn("fermetures-sans-mesure=0", out)

    def test_a_closure_whose_body_is_not_read_is_not_counted(self):
        # Mesure live du 25/12 : le compteur disait 1 537 pour 865 lignes —
        # les fermetures dont le corps du [REPAIRED] n'est pas dans la lecture
        # etaient comptees « sans mesure ». Une lecture absente n'est pas une
        # mesure absente : compteur et lignes portent le meme nombre.
        path = self.one_escalation(
            "body-not-read.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] noyau rust redemarre\n")
        entries = self.entries_of(path)
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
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

    def test_case_named_out_of_window(self):
        self.assertIn("Cas : cible hors fenetre", self.orphan_case("00:11Z"))

    def test_case_named_malformed(self):
        # Une heure hors bornes n'est pas une heure de pose.
        self.assertIn("Cas : cible mal formee", self.orphan_case("25:00Z"))
        # L'instant ISO complet n'est pas lu non plus.
        self.assertIn("Cas : cible mal formee",
                      self.orphan_case("2026-11-03T00:13:00Z"))

    def test_case_named_empty(self):
        # Une valeur qui ne nomme aucune cible et ne ressemble a rien.
        self.assertIn("Cas : portee vide", self.orphan_case("rien"))


if __name__ == "__main__":
    unittest.main()
