#!/usr/bin/env python3
"""#5002 — une escalade ouverte cesse d'etre lue quand son archive sort de la
fenetre de 48 h, et l'organe n'en disait rien.

Ce que la sonde de siege a mesure (29/11, store reel) : la declaration
`po2027-degraded-organ-ring-20261125T0808Z` (25/11 08:08Z, jamais `[REPAIRED]`)
vit intacte dans `machine-myia-ai-01-2026-11-26T01-24-40.md` — lisible par le
transport meme de l'organe — mais cette archive est plus vieille que
`DEFAULT_ARCHIVE_WINDOW_HOURS` (48 h) : le verdict ne la voyait plus, sans un
mot. Cout mesure de l'autre cote de la balance : 12 363 archives sur 95
dashboards, dont 12 079 hors fenetre — tout relire est hors de portee, et
`workspace-CoursIA` en porte 2 815 a lui seul.

Cette suite fixe le CONTRAT du correctif : une escalade ouverte dont la
derniere copie lisible est datee ANNONCE sa sortie, pendant le dernier delai de
sonnerie, avec l'archive et l'instant. Le trou lui-meme (aucune trace dans la
fenetre) est caracterise par `test_known_hole_...` : c'est le temoin rouge que
le volet 2 — census des declarations servi par le store, `read` filtre sur le
journal PG — doit faire passer au vert. Ce test devra alors asserter `overdue`.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.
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
        "check_degraded_escalations_window", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
NOW = "2026-11-03T09:00:00Z"        # fenetre 48 h -> coupure 2026-11-01T09:00:00Z
LANE = "a|ws"
KEY = "workspace-ws"


def _iso(text):
    return cde.parse_ts(text).astimezone(timezone.utc)


class WindowExitContract(unittest.TestCase):
    def setUp(self):
        # #4901 : ne JAMAIS lire la config reelle du siege (variable
        # ORGAN_ENV_FILE, repli HKCU\\Environment, fichier par defaut).
        for patcher in (
                mock.patch.dict(os.environ),
                mock.patch.object(cde, "read_hkcu_env_pointer",
                                  return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)
        self.reads = []
        self.archive_reads = []
        self.call = None

    # --- transport store hors-ligne, contrat reel (#4929) -----------------

    def fake_store(self, live, archives=None, files=None):
        """`live` = {cle: [messages]}, `archives` = {cle: [noms]},
        `files` = {nom: [messages]}. Les lectures sont enregistrees ; le
        transport est conserve dans `self.call` pour relire une archive
        explicitement."""
        archives = archives or {}
        files = files or {}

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
            if action == "list":
                body = json.dumps({"success": True,
                                   "dashboards": [{"key": k} for k in live]})
            elif action == "read_archive":
                self.archive_reads.append(arguments)
                name = arguments.get("archiveFile")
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
                self.reads.append(arguments)
                body = json.dumps({
                    "success": True, "action": "read",
                    "data": {"intercom": {"messages": live.get(key, [])}}})
            else:
                return None
            return {"content": [{"type": "text", "text": body}]}

        self.call = call
        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)

    def message(self, ts, tags=None, content="mcp muet", lane=LANE):
        machine, workspace = lane.split("|", 1)
        return {"id": f"m-{ts}", "timestamp": ts,
                "author": {"machineId": machine, "workspace": workspace},
                "content": content, "tags": list(tags or [])}

    def load(self, **kwargs):
        kwargs.setdefault("now", _iso(NOW))
        kwargs.setdefault("window_hours", 8.0)
        entries, errors, _keys = cde.load_entries_from_store(
            None, "bearer", timeout=1.0, **kwargs)
        self.assertEqual(errors, [], errors)
        return entries

    def read_archive_directly(self, name):
        """Ce que le MEME transport rend pour cette archive, sans l'organe."""
        result = self.call(cde.read_archive_arguments_for_key(
            KEY, archive_file=name), None, "bearer", timeout=1.0)
        return cde.entries_from_archive_json(cde.tool_result_text(result))

    # --- la sortie de fenetre se calcule ---------------------------------

    def test_open_declaration_in_a_near_expiry_archive_is_announced(self):
        # Declaration du 01/11 09:30Z, seule copie dans une archive creee a
        # 10:00Z (now - 47 h) : la copie sort le 03/11 a 10:00Z, dans 1 h.
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertEqual(len(items), 1, items)
        item = items[0]
        self.assertEqual(item["status"], "overdue")
        self.assertEqual(item["window_exit"], "2026-11-03T10:00:00Z")
        self.assertEqual(item["archive"], name)
        notices = cde.window_exit_notices(items, _iso(NOW), 8.0)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn(name, notices[0])
        self.assertIn("2026-11-03T10:00:00Z", notices[0])
        self.assertIn("dans 1.0 h", notices[0])
        # Le verdict ne change pas : une escalade qui sort reste due.
        self.assertEqual(cde.verdict(items)[0], 2)

    def test_announcement_is_silent_beyond_the_horizon(self):
        # Archive a now - 10 h : la copie sort a now + 38 h, hors du dernier
        # delai de sonnerie -> datable, mais pas encore annoncee.
        name = "workspace-ws-2026-11-02T23-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertEqual(items[0]["window_exit"], "2026-11-04T23:00:00Z", items)
        self.assertEqual(cde.window_exit_notices(items, _iso(NOW), 8.0), [])

    def test_repaired_escalation_is_not_announced(self):
        # Temoin NEGATIF : un [REPAIRED] posterieur ferme l'escalade ; une
        # fermeture ne s'annonce jamais comme une perte.
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: [self.message("2026-11-02T12:00:00.000Z",
                                            tags=["REPAIRED"])]},
                        {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertEqual([i["status"] for i in items], ["repaired"], items)
        self.assertEqual(cde.window_exit_notices(items, _iso(NOW), 8.0), [])
        # Le RAPPORT a un DEUXIEME site a garder : la ligne `[fenetre de
        # lecture]` (review po-2023 29/11 — le mutant qui retire ce garde
        # laissait la suite verte). Une escalade fermee ne s'annonce pas comme
        # une perte, ni dans l'avis ni dans le rapport.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cde.report(items, *cde.verdict(items), False,
                       window_notices=cde.window_exit_notices(items, _iso(NOW), 8.0))
        self.assertNotIn("[fenetre de lecture]", out.getvalue())

    def test_a_live_copy_removes_the_exit_date(self):
        # Une copie vivante (meme lane, meme poste) ne sort pas a date connue :
        # seule sa condensation future la datetera. Pas d'annonce, donc pas de
        # faux avis.
        name = "workspace-ws-2026-11-01T10-00-00.md"
        declaration = self.message("2026-11-01T09:30:00.000Z", tags=["DEGRADED"])
        self.fake_store({KEY: [declaration]}, {KEY: [name]}, {name: [declaration]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertEqual(len(items), 1, items)          # crossPost dedoublonne
        self.assertIsNone(items[0]["window_exit"], items)
        self.assertIsNone(items[0]["archive"], items)
        self.assertEqual(cde.window_exit_notices(items, _iso(NOW), 8.0), [])

    def test_crossposted_copies_exit_with_the_youngest_archive(self):
        # Deux copies archivees : la plus jeune des archives porte la date de
        # sortie la plus tardive — c'est elle qui garde l'escalade lisible.
        old = "workspace-ws-2026-11-01T10-00-00.md"     # sort a now + 1 h
        young = "global-2026-11-02T03-00-00.md"         # sort a now + 18 h
        declaration = self.message("2026-11-01T09:30:00.000Z", tags=["DEGRADED"])
        self.fake_store({"global": [], KEY: []},
                        {"global": [young], KEY: [old]},
                        {old: [declaration], young: [declaration]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertEqual(len(items), 1, items)
        self.assertEqual(items[0]["window_exit"], "2026-11-04T03:00:00Z", items)
        self.assertEqual(items[0]["archive"], young)

    def test_undated_archive_never_exits(self):
        # `select_recent_archives` relit a chaque passe un nom sans horodatage :
        # la declaration n'a donc pas de sortie datee.
        name = "workspace-ws-sans-date.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        self.assertIsNone(items[0]["window_exit"], items)

    def test_window_disabled_means_no_exit(self):
        # L'archive est LUE (passe archive normale), mais le calcul de sortie
        # est desactive (`0`) : sortie inconnue, donc aucune annonce.
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        entries = self.load()
        items = cde.collect_escalations(entries, _iso(NOW),
                                        archive_window_hours=0)
        self.assertEqual(len(items), 1, items)
        self.assertIsNone(items[0]["window_exit"], items)
        self.assertEqual(cde.window_exit_notices(items, _iso(NOW), 8.0), [])

    # --- la sortie de l'organe -------------------------------------------

    def test_main_warns_and_keeps_its_verdict(self):
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 2)
        self.assertIn("escalade qui sort de la fenetre de lecture", err.getvalue())
        self.assertIn("[fenetre de lecture]", out.getvalue())

    def test_the_notice_travels_with_the_ring_to_the_global_dashboard(self):
        # L'avis ne doit pas rester au stderr de la lane qui lance l'organe :
        # il voyage avec la sonnerie, sur le dashboard global que toutes les
        # lanes lisent a chaque cycle (review po-2023 29/11, point 4).
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        notices = cde.window_exit_notices(items, _iso(NOW), 8.0)
        self.assertEqual(len(notices), 1, notices)
        content = cde.build_ring_content(
            [i for i in items if i["status"] == "overdue"],
            window_notices=notices)
        self.assertIn(name, content)
        self.assertIn("#5002", content)
        # Aucun token de declaration ni de reparation dans la sonnerie : le
        # prochain run la lirait comme la reparation de l'escalade qu'elle
        # sonne (la sonnerie fermerait sa propre alarme).
        self.assertIsNone(cde.DECLARATION_TOKEN_RE.search(content))

    def test_a_set_aside_escalation_exiting_the_window_is_not_named_in_the_ring(self):
        # #5041 : la sonnerie ne nomme aucune escalade rangee a part, avis de
        # sortie compris. L'avis reste sur la sortie de l'organe, qui porte
        # la liste complete.
        name = "workspace-ws-2026-11-01T10-00-00.md"
        defect = ("Isolation sous-agent : deux creations de worktree refusees "
                  "par le harnais au motif que Git resoudrait hors isolation")
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"], content=defect)]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        # Témoin : l'avis existe bien pour cette escalade, il est seulement
        # retenu de la sonnerie.
        self.assertEqual(len(cde.window_exit_notices(items, _iso(NOW), 8.0)), 1)
        self.assertEqual(
            cde.window_exit_notices(items, _iso(NOW), 8.0, repairable_only=True),
            [])
        posted = []

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            if arguments.get("action") != "append":
                return self.call(arguments, url, bearer, timeout=timeout,
                                 **kwargs)
            posted.append(arguments)
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring", "--ring-bearer",
                             "test-bearer", "--env-file", ""])
        self.assertEqual(code, 2, err.getvalue())
        self.assertEqual(len(posted), 1, err.getvalue())
        content = posted[0]["content"]
        self.assertIn("#3345 x1", content)
        for text in (LANE, name, "#5002"):
            self.assertNotIn(text, content, content)
        self.assertIn("escalade qui sort de la fenetre de lecture",
                      err.getvalue())

    def test_json_report_carries_the_exit_fields(self):
        name = "workspace-ws-2026-11-01T10-00-00.md"
        self.fake_store({KEY: []}, {KEY: [name]},
                        {name: [self.message("2026-11-01T09:30:00.000Z",
                                             tags=["DEGRADED"])]})
        items = cde.collect_escalations(self.load(), _iso(NOW))
        notices = cde.window_exit_notices(items, _iso(NOW), 8.0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cde.report(items, *cde.verdict(items), True, window_notices=notices)
        payload = json.loads(out.getvalue())
        self.assertEqual(len(payload["window_exit_notices"]), 1)
        self.assertEqual(payload["escalations"][0]["window_exit"],
                         "2026-11-03T10:00:00Z")

    # --- temoin ROUGE du volet 2 -----------------------------------------

    def test_without_a_census_the_declaration_outside_the_window_stays_invisible(self):
        """Caracterise le PERIPHERIE du trou ferme par le census (#5002).

        La declaration existe, elle n'est pas reparee, et le store la sert —
        mais son archive est plus vieille que la fenetre : l'organe ne lit pas
        ce fichier, ne compte pas l'escalade, et rend « aucune escalade ».

        Ce test est le temoin du RESIDUEL : sans census (siege au build
        anterieur, ou kill-switch `ORGAN_CENSUS=0`), le trou reste ouvert — et
        l'organe le DIT au lieu de se taire. Sa fermeture par le census est
        temoignee dans `test_degraded_escalations_census.py` :
        `test_a_declaration_older_than_the_window_is_listed_overdue`.
        """
        old = "workspace-ws-2026-11-01T08-00-00.md"     # now - 49 h : hors fenetre
        declaration = self.message("2026-11-01T07:30:00.000Z", tags=["DEGRADED"])
        self.fake_store({KEY: []}, {KEY: [old]}, {old: [declaration]})
        self.assertEqual(cde.collect_escalations(self.load(), _iso(NOW)), [])
        # L'organe n'a jamais demande ce fichier...
        self.assertTrue(all(r.get("archiveFile") != old
                            for r in self.archive_reads), self.archive_reads)
        # ...alors que le MEME transport, interroge sur ce fichier, sert une
        # declaration ouverte : l'absence vient du lecteur, pas du store.
        entries = self.read_archive_directly(old)
        self.assertEqual([e["lane"] for e in entries if cde.is_degraded(e)],
                         [LANE])


if __name__ == "__main__":
    unittest.main()
