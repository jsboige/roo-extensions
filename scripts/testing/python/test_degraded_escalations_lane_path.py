#!/usr/bin/env python3
"""test_degraded_escalations_lane_path.py — lanes au nom d'espace = chemin
(#5232, decision ai-01 du 27/12, volet `lane-path-organ`).

Un poste de travail qui n'a pas resolu son espace de travail signe du
repertoire courant de son worktree : `myia-po-2026|D:/Dev/CoursIA-2/.tmp/
33348-review-20261222` (mesure web1 26/12 : 5 identifiants de cette forme sur
73 lus, dont un echu). Ce n'est pas une lane qu'on compte parmi les lanes en
retard. L'organe la signale a part — son compte, l'id du message, le dernier
dossier du chemin — et ne la retire JAMAIS du total : rien ne se ferme en
silence. `--lane machine:<dernier dossier>` la selectionne.

La regle se lit par IDENTITE de lane (`machine|feuille`, #4857) : une lane qui
poste aussi sous sa forme nommee reste une lane conforme.

Ce que ces tests ne changent pas : la fermeture (regle 5 — seul un
`[REPAIRED]` de la meme identite ferme).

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
        "check_degraded_escalations_lane_path", SCRIPT)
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

# La lane echue mesuree le 26/12 (issue #5232) : un dossier de revue date du
# 22/12 comme nom d'espace.
PATH_LANE = "myia-po-2026|D:/Dev/CoursIA-2/.tmp/33348-review-20261222"
PATH_WORKSPACE = "D:/Dev/CoursIA-2/.tmp/33348-review-20261222"
PATH_IDENTITY = "myia-po-2026|33348-review-20261222"
MSG_ID = "po2026-c33348-degraded-1"

# Les deux formes sous lesquelles la mesure du 26/12 a lu un meme espace.
CWD_FORM = "myia-po-2028|d:/dev/roo-extensions"
NAME_FORM = "myia-po-2028|roo-extensions"


class PathNamedLane(unittest.TestCase):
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

    def run_lane(self, path, lane, *flags):
        """(code, stdout, stderr) — `lane` None : passe de flotte."""
        argv = ["--dashboard-file", str(path), "--now", NOW, "--env-file", ""]
        if lane is not None:
            argv += ["--lane", lane]
        argv += list(flags)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(argv)
        return code, out.getvalue(), err.getvalue()

    def entries_of(self, path):
        entries, errors = cde.load_entries([path])
        self.assertEqual(errors, [])
        return entries

    def fleet(self, name, extra=""):
        """La mesure du 26/12 en fixture : une lane en retard (`a|ws`), une
        lane propre (`b|other`), la lane non conforme echue (avec l'id de son
        message), la meme lane sous ses deux formes (seule l'escalade est
        posee sous la forme chemin), et une lane a la forme slugifiee."""
        return self.dashboard(name, (
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
            "[DEGRADED] mcp muet\n\n"
            "### [2026-11-03T13:00:00.000Z] b|other\n\n"
            "[DONE] rien de degrade\n\n"
            f"### [2026-11-03T00:00:00.000Z] {PATH_LANE}\n"
            f"[msg: {MSG_ID}]\n"
            "[tags: DEGRADED]\n\n"
            "[DEGRADED] codebase_search : workspace refuse, chemin de worktree\n\n"
            f"### [2026-11-02T00:00:00.000Z] {CWD_FORM}\n\n"
            "[DEGRADED] mcp muet sur la forme chemin\n\n"
            f"### [2026-11-03T01:00:00.000Z] {NAME_FORM}\n\n"
            "[DONE] cycle termine sous la forme nom\n\n"
            "### [2026-11-03T00:00:00.000Z] myia-po-2023|d--dev-CoursIA\n\n"
            "[DEGRADED] forme slugifiee\n\n"
            + extra))

    def path_lane_only(self, name, posted="2026-11-03T00:00:00.000Z", with_id=False):
        """Une lane propre (`b|other`) et la lane non conforme seule."""
        meta = f"[msg: {MSG_ID}]\n" if with_id else ""
        return self.dashboard(name, (
            "### [2026-11-03T13:00:00.000Z] b|other\n\n"
            "[DONE] rien de degrade\n\n"
            f"### [{posted}] {PATH_LANE}\n"
            f"{meta}[tags: DEGRADED]\n\n"
            "[DEGRADED] codebase_search : workspace refuse, chemin de worktree\n"))

    # --- la regle -------------------------------------------------------

    def test_a_path_workspace_is_recognised_and_a_name_is_not(self):
        for lane in ("m|d:/dev/roo-extensions", "m|D:\\Dev\\CoursIA-2", "m|C:",
                     "m|\\\\server\\share\\ws", "m|/home/user/ws", PATH_LANE):
            with self.subTest(lane=lane):
                self.assertTrue(cde.lane_workspace_is_path(lane))
        # Un nom d'espace, la forme slugifiee (#4857), un espace vide, une
        # lane sans espace : rien de tout cela n'est un chemin.
        for lane in ("m|roo-extensions", "m|CoursIA-2", "m|d--dev-CoursIA",
                     "m|vllm", "m|", "m"):
            with self.subTest(lane=lane):
                self.assertFalse(cde.lane_workspace_is_path(lane))

    def test_the_rule_is_read_by_identity_not_by_the_form_of_the_message(self):
        # Les deux formes de roo-extensions sont UNE lane (#4857) : elle
        # reste conforme. Seule la lane qui ne poste qu'au nom d'espace
        # chemin est non conforme.
        self.assertEqual(
            cde.nonconforming_lane_identities(self.entries_of(self.fleet("identity.md"))),
            {PATH_IDENTITY})

    def test_message_ids_follow_the_deduplication_key(self):
        ids = cde.escalation_message_ids(self.entries_of(self.fleet("ids.md")))
        self.assertEqual(ids[(PATH_LANE, "2026-11-03T00:00:00Z")], MSG_ID)
        # Une declaration sans ligne `[msg: id]` : la cle existe, l'id non.
        self.assertIsNone(ids[("a|ws", "2026-11-03T00:00:00Z")])
        self.assertEqual(len(ids), 4)

    # --- la section a part ----------------------------------------------

    def test_a_path_named_lane_is_listed_in_its_own_section(self):
        code, out, _ = self.run_lane(self.fleet("section.md"), None)
        self.assertEqual(code, 2, out)
        # La lane non conforme n'est plus dans la liste des lanes…
        self.assertNotIn(f"SONNERIE {PATH_LANE}", out)
        # …elle a sa section, avec son compte, l'id du message, l'espace tel
        # qu'il a ete lu et l'alias de selection.
        self.assertIn("[lane non conforme] 1 lane(s) au nom d'espace = "
                      "chemin, 1 escalade(s)", out)
        self.assertIn(f"SONNERIE {PATH_IDENTITY}", out)
        self.assertIn(f"[msg: {MSG_ID}] espace lu : {PATH_WORKSPACE}", out)
        self.assertIn("selection : --lane myia-po-2026:33348-review-20261222",
                      out)
        # La section vient APRES la liste des lanes.
        self.assertLess(out.index("SONNERIE myia-po-2023|d--dev-CoursIA"),
                        out.index("[lane non conforme]"))
        # La lane qui poste sous les deux formes reste dans la liste.
        self.assertIn(f"SONNERIE {CWD_FORM}", out)

    def test_without_a_message_id_the_scope_names_the_post_hour(self):
        # La portee #4746 accepte `scope: <messageId | #NNNN | HH:MMZ>` : sans
        # id lu, la ligne donne l'heure de POSE — la seule forme d'heure lue.
        path = self.path_lane_only("no-id.md")
        code, out, _ = self.run_lane(path, "myia-po-2026:33348-review-20261222")
        self.assertEqual(code, 2, out)
        self.assertIn("[msg: aucun] portee : scope: 00:00Z", out)
        path = self.path_lane_only("with-id.md", with_id=True)
        code, out, _ = self.run_lane(path, "myia-po-2026:33348-review-20261222")
        self.assertEqual(code, 2, out)
        self.assertIn(f"[msg: {MSG_ID}]", out)
        self.assertNotIn("portee : scope:", out)

    # --- le total ne bouge pas, les lanes en retard non plus -------------

    def test_the_total_never_drops_a_path_named_escalation(self):
        code, out, _ = self.run_lane(self.fleet("total.md"), None)
        # 4 echues : a|ws, les deux formes de roo-extensions (une lane), la
        # forme slugifiee — et la lane non conforme.
        self.assertEqual(code, 2, out)
        self.assertIn("4 echeance(s) depassee(s) sans [REPAIRED] — "
                      "overdue=4 waiting=0 repaired=0", out)

    def test_a_path_named_lane_is_not_counted_among_the_late_lanes(self):
        code, out, _ = self.run_lane(self.fleet("late.md"), "b:other")
        self.assertEqual(code, 0, out)
        # Meme total qu'avant (4), mais trois lanes en retard, pas quatre.
        self.assertIn(
            "flotte — 4 echeance(s) depassee(s) sur 5 lane(s) lue(s) ; dont 1 "
            "sur 1 lane(s) non conforme(s) (nom d'espace = chemin) : "
            f"{PATH_IDENTITY} (1) ; en retard : "
            "myia-po-2028|roo-extensions (1), myia-po-2023|d--dev-coursia (1), "
            "a|ws (1)", out)

    def test_the_only_late_lane_being_nonconforming_leaves_no_late_lane(self):
        path = self.path_lane_only("only.md")
        # La flotte rend 2 : l'escalade est due, elle n'est pas retiree.
        code, out, _ = self.run_lane(path, None)
        self.assertEqual(code, 2, out)
        self.assertIn("1 echeance(s) depassee(s) sans [REPAIRED] — "
                      "overdue=1 waiting=0 repaired=0", out)
        # Une lane propre rend 0 ; aucune lane conforme n'est en retard.
        code, out, _ = self.run_lane(path, "b:other")
        self.assertEqual(code, 0, out)
        self.assertIn(
            "flotte — 1 echeance(s) depassee(s) sur 2 lane(s) lue(s) ; dont 1 "
            "sur 1 lane(s) non conforme(s) (nom d'espace = chemin) : "
            f"{PATH_IDENTITY} (1) ; en retard : aucune", out)

    def test_a_waiting_path_named_escalation_adds_no_clause_but_counts_as_read(self):
        # Posee il y a moins de deux cycles : pas d'echeance depassee sur la
        # lane non conforme — la ligne garde sa forme, et la lane compte
        # parmi les lanes lues.
        path = self.path_lane_only("waiting.md", posted="2026-11-03T13:00:00.000Z")
        path = self.dashboard("waiting.md", path.read_text(encoding="utf-8") + (
            "\n### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n"))
        code, out, _ = self.run_lane(path, "b:other")
        self.assertEqual(code, 0, out)
        self.assertIn("flotte — 1 echeance(s) depassee(s) sur 3 lane(s) lue(s) ; "
                      "en retard : a|ws (1)", out)
        self.assertNotIn("non conforme", out)
        # Vue de sa lane : ouverte, dans les delais (3), listee a part.
        code, out, _ = self.run_lane(path, "myia-po-2026:33348-review-20261222")
        self.assertEqual(code, 3, out)
        self.assertIn(f"ouverte  {PATH_IDENTITY}", out)
        self.assertIn("[lane non conforme]", out)

    def test_json_keeps_the_total_and_splits_the_lanes(self):
        path = self.fleet("json.md")
        code, out, _ = self.run_lane(path, "b:other", "--json")
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        lanes = payload["lanes"]
        self.assertEqual(sorted(lanes), [
            "a|ws", "b|other", "myia-po-2023|d--dev-coursia",
            "myia-po-2028|roo-extensions"])
        self.assertEqual(payload["nonconforming_lanes"],
                         {PATH_IDENTITY: {"overdue": 1, "waiting": 0,
                                          "repaired": 0}})
        # Le total de la flotte : les lanes conformes ET les autres.
        self.assertEqual(
            sum(row["overdue"] for row in lanes.values())
            + sum(row["overdue"]
                  for row in payload["nonconforming_lanes"].values()), 4)
        # Sans `--lane`, la sortie machine ne change pas : le total porte
        # l'escalade, aucune cle de resume.
        code, out, _ = self.run_lane(path, None, "--json")
        self.assertEqual(code, 2, out)
        payload = json.loads(out)
        self.assertEqual(payload["totals"]["overdue"], 4)
        self.assertNotIn("lanes", payload)
        self.assertNotIn("nonconforming_lanes", payload)

    # --- `--lane` ---------------------------------------------------------

    def test_lane_selects_a_path_named_lane_by_its_last_folder_and_by_the_full_path(self):
        path = self.fleet("select.md")
        for lane in ("myia-po-2026:33348-review-20261222",
                     PATH_LANE.replace("|", ":")):
            with self.subTest(lane=lane):
                code, out, _ = self.run_lane(path, lane)
                self.assertEqual(code, 2, out)
                self.assertIn(f"SONNERIE {PATH_IDENTITY}", out)
                self.assertIn("1 echeance(s) depassee(s) sans [REPAIRED] — "
                              "overdue=1 waiting=0 repaired=0", out)
                # La ligne de flotte reste celle de la flotte.
                self.assertIn("flotte — 4 echeance(s) depassee(s) sur 5 lane(s) "
                              "lue(s)", out)
        self.assertEqual(
            cde.lane_filter_identity("myia-po-2026:33348-review-20261222"),
            PATH_IDENTITY)
        self.assertEqual(cde.lane_filter_identity(PATH_LANE), PATH_IDENTITY)

    def test_an_intermediate_folder_is_no_alias_and_an_unread_name_stays_unknown(self):
        # Seul le DERNIER dossier est un alias. Le nom de la lane proprietaire
        # (`myia-po-2026:CoursIA-2`) ne designe pas ce chemin : rien de lu ne
        # le porte — erreur d'instrument (1), jamais un 0.
        path = self.fleet("unknown.md")
        for lane in ("myia-po-2026:.tmp",
                     "myia-po-2026:D:/Dev/CoursIA-2/.tmp", "myia-po-2026:CoursIA-2"):
            with self.subTest(lane=lane):
                code, _, err = self.run_lane(path, lane)
                self.assertEqual(code, 1, err)
                self.assertIn("lane inconnue", err)

    def test_without_a_path_named_lane_nothing_changes(self):
        path = self.dashboard("plain.md", (
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n\n"
            "### [2026-11-03T13:00:00.000Z] b|other\n\n[DONE] rien de degrade\n"))
        code, out, _ = self.run_lane(path, None)
        self.assertEqual(code, 2, out)
        self.assertNotIn("lane non conforme", out)
        self.assertIn("SONNERIE a|ws", out)
        code, out, _ = self.run_lane(path, "b:other")
        self.assertEqual(code, 0, out)
        self.assertIn("flotte — 1 echeance(s) depassee(s) sur 2 lane(s) lue(s) ; "
                      "en retard : a|ws (1)", out)
        self.assertNotIn("non conforme", out)

    # --- la fermeture ne change pas --------------------------------------

    def test_only_the_path_identity_closes_a_path_named_escalation(self):
        # Regle 5 : seul un [REPAIRED] de la MEME identite ferme. La lane
        # nommee de la meme machine ne ferme pas l'escalade du chemin —
        # l'organe ne ferme rien en silence.
        path = self.fleet("repair-named.md", (
            "### [2026-11-03T02:00:00.000Z] myia-po-2026|CoursIA-2\n\n"
            "[REPAIRED] tout est repare\n"))
        code, out, _ = self.run_lane(path, "myia-po-2026:33348-review-20261222")
        self.assertEqual(code, 2, out)
        self.assertIn(f"SONNERIE {PATH_IDENTITY}", out)
        # Signe de l'identite exacte : l'escalade se ferme — et la lane reste
        # non conforme, toutes ses entrees portant un chemin.
        path = self.fleet("repair-path.md", (
            f"### [2026-11-03T02:00:00.000Z] {PATH_LANE}\n\n"
            "[REPAIRED] tout est repare\n"))
        code, out, _ = self.run_lane(path, "myia-po-2026:33348-review-20261222")
        self.assertEqual(code, 0, out)
        self.assertIn("[lane non conforme]", out)
        self.assertIn(f"close    {PATH_IDENTITY}", out)


if __name__ == "__main__":
    unittest.main()
