#!/usr/bin/env python3
"""test_check_degraded_escalations.py — le contrat de sortie de l'organe #4517.

L'escamotage qu'on teste ici est un escamotage de **code de sortie** : un
automatiseur qui sonne le user ne lit que `$?`. Les cas couvrent donc les
quatre valeurs, et surtout les trois facons de rendre un faux « tout va bien » :
une escalade `[DONE]`-e mais non `[REPAIRED]`, une forme voisine
(`[DEGRADED-FIXED]`), et un dashboard illisible.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "diagnostic" / "check-degraded-escalations.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_degraded_escalations", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
# #4901 (review de la PR #4920) : reference d'origine du lecteur de registre,
# capturee AVANT la neutralisation de classe (setUp) — les tests unitaires du
# lecteur l'exercent telle quelle.
REAL_READ_HKCU = cde.read_hkcu_env_pointer
# Exactement 2 cycles apres un post de 01:00Z (une fixture postee a 00:00Z est
# donc 1 h apres son echeance), derive du defaut de l'organe : la suite suit la
# cadence au lieu de l'epingler — le defaut est epingle par DefaultCadence (#5444).
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")
# `### [<recent>]` dans une fixture : une demi-heure avant NOW, donc toujours
# dans le meme jour UTC que NOW (la tranche des sonneries) et dans le cycle
# courant, quelle que soit la cadence.
RECENT = (datetime.strptime(NOW, "%Y-%m-%dT%H:%M:%SZ")
          - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class EscalationContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # #4901 (review de la PR #4920) : un test de cette classe ne lit JAMAIS
        # la config reelle du siege — variable ORGAN_ENV_FILE du processus, son
        # repli `HKCU\Environment`, ni le fichier par defaut (remplace par un
        # chemin du repertoire temporaire, qui n'existe pas). Neutralises pour
        # TOUTE la classe : ce n'est plus le `--env-file ""` de chaque appel
        # qui porte la garantie. Un test qui a besoin du pointeur le pose
        # lui-meme (patch imbrique : le plus interne gagne) ; les tests du
        # lecteur de registre appellent REAL_READ_HKCU.
        for patcher in (
                mock.patch.dict(os.environ),
                mock.patch.object(cde, "read_hkcu_env_pointer",
                                  return_value=None),
                mock.patch.object(cde, "ORGAN_ENV_FILE",
                                  self.root / "no-seat-default.env")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text.replace("<recent>", RECENT), encoding="utf-8")
        return path

    def run_main(self, *paths):
        argv = []
        for path in paths:
            argv += ["--dashboard-file", str(path)]
        # #4672 : le fichier d'environnement par defaut est celui du siege ;
        # un test ne doit jamais lire la config reelle ni partir en reseau.
        return cde.main(argv + ["--now", NOW, "--env-file", ""])

    def test_clean_dashboard_is_zero(self):
        path = self.dashboard("clean.md", """### [<recent>] a|ws
[tags: DONE]

[DONE] rien de degrade
""")
        self.assertEqual(self.run_main(path), 0)

    def test_open_within_deadline_is_three(self):
        path = self.dashboard("waiting.md", """### [<recent>] a|ws

[DEGRADED] mcp muet
""")
        self.assertEqual(self.run_main(path), 3)

    def test_overdue_without_repair_is_two(self):
        path = self.dashboard("overdue.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        self.assertEqual(self.run_main(path), 2)

    def test_repaired_closes_the_escalation(self):
        path = self.dashboard("repaired.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] a|ws

[REPAIRED] mcp repond, 18 outils
""")
        self.assertEqual(self.run_main(path), 0)

    def test_a_done_never_consecrates_a_degraded_output(self):
        path = self.dashboard("done.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] a|ws

[DONE] cycle termine, travail rendu
""")
        self.assertEqual(self.run_main(path), 2)

    def test_repair_from_another_lane_does_not_close(self):
        path = self.dashboard("foreign.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] b|ws

[REPAIRED] mcp repond
""")
        self.assertEqual(self.run_main(path), 2)

    # --- #4857 : identite de lane normalisee (forme nom vs forme chemin) ---

    def test_repaired_under_cwd_lane_form_closes_the_named_form(self):
        # Incident mesure 21/11 (po-2028) : escalade posee avec workspace
        # explicite (`roo-extensions`), [REPAIRED] poste sans le parametre —
        # lane cwd `d:/dev/roo-extensions`. L'egalite brute laissait
        # l'escalade ouverte jusqu'a la fausse sonnerie d'echeance.
        path = self.dashboard("dual_form.md", """### [2026-11-03T00:00:00.000Z] myia-po-2028|roo-extensions

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|d:/dev/roo-extensions

[REPAIRED] mcp repond
""")
        self.assertEqual(self.run_main(path), 0)

    def test_repaired_under_named_form_closes_the_cwd_form(self):
        # Symetrie du rapprochement : posee sous la forme chemin, fermee
        # sous la forme nom. Le store produit les deux selon l'hote.
        path = self.dashboard("dual_form_rev.md", """### [2026-11-03T00:00:00.000Z] myia-po-2028|d:\\dev\\roo-extensions

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|roo-extensions

[REPAIRED] mcp repond
""")
        self.assertEqual(self.run_main(path), 0)

    def test_lane_identity_ignores_machine_and_workspace_case(self):
        # Le store sert machine-myia-po-2028 ET machine-MYIA-PO-2028.
        path = self.dashboard("case.md", """### [2026-11-03T00:00:00.000Z] MYIA-PO-2028|Roo-Extensions

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|d:/Dev/Roo-Extensions

[REPAIRED] mcp repond
""")
        self.assertEqual(self.run_main(path), 0)

    def test_two_workspaces_of_one_machine_never_close_each_other(self):
        # Le rapprochement s'arrete au dernier segment : CoursIA et
        # roo-extensions sur la meme machine restent etrangers l'un a
        # l'autre — sinon une reparation d'un workspace fermerait
        # l'escalade d'un autre.
        path = self.dashboard("siblings.md", """### [2026-11-03T00:00:00.000Z] myia-po-2028|CoursIA

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|roo-extensions

[REPAIRED] mcp repond
""")
        self.assertEqual(self.run_main(path), 2)

    def test_slugged_lane_form_is_declared_not_silent(self):
        # `d--dev-roo-extensions` : le `-` y est aussi le separateur des
        # noms legitimes (CoursIA-2, roo-extensions lui-meme) — jamais
        # rapprochee par devine. L'organe ne FERME pas sur elle, mais
        # DECLARE la forme vue pour cette machine : la lane sait pourquoi
        # sa fermeture ne prend pas (#4857 critere 3 : jamais en silence).
        path = self.dashboard("slugged.md", """### [2026-11-03T00:00:00.000Z] myia-po-2028|roo-extensions

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|d--dev-roo-extensions

[REPAIRED] mcp repond
""")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(path)
        self.assertEqual(code, 2)
        rendered = out.getvalue()
        self.assertIn("d--dev-roo-extensions", rendered)
        self.assertIn("non rapprochee", rendered)

    def test_mutant_raw_lane_equality_reopens_the_dual_form_case(self):
        # Mutant #4857 : remettre l'egalite brute fait rougir le premier
        # test — sans identite normalisee, la fermeture redevient invisible.
        path = self.dashboard("mutant.md", """### [2026-11-03T00:00:00.000Z] myia-po-2028|roo-extensions

[DEGRADED] mcp muet

### [2026-11-03T01:00:00.000Z] myia-po-2028|d:/dev/roo-extensions

[REPAIRED] mcp repond
""")
        with mock.patch.object(cde, "lane_identity", lambda lane: lane):
            self.assertEqual(self.run_main(path), 2)

    def test_near_miss_tag_is_ignored(self):
        path = self.dashboard("near.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED-FIXED] forme voisine, pas une escalade
""")
        self.assertEqual(self.run_main(path), 0)

    def test_unreadable_dashboard_is_an_instrument_error(self):
        # Un disque qui ne rend rien n'est pas un disque propre.
        self.assertEqual(self.run_main(self.root / "absent.md"), 1)

    def test_deadline_is_derived_from_the_post(self):
        path = self.dashboard("deadline.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        entries, errors = cde.load_entries([path])
        self.assertEqual(errors, [])
        item = cde.collect_escalations(entries, cde.parse_ts(NOW))[0]
        self.assertEqual(item["deadline"], "2026-11-04T00:00:00Z")  # 00:00Z + 2 * 12 h

    def test_cycle_length_is_a_parameter(self):
        path = self.dashboard("cycles.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        entries, _ = cde.load_entries([path])
        item = cde.collect_escalations(entries, cde.parse_ts(NOW),
                                       cycles=1, cycle_hours=4.0)[0]
        self.assertEqual(item["status"], "overdue")

    def test_ring_without_bearer_fails_loudly(self):
        path = self.dashboard("ring.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        code = cde.main(["--dashboard-file", str(path), "--now", NOW, "--ring",
                         "--ring-bearer", "", "--env-file", ""])
        # La sonnerie n'est pas partie : 1, jamais un 2 qui laisserait croire
        # que le user a ete prevenu.
        self.assertEqual(code, 1)

    def test_transport_is_reused_not_copied(self):
        # Le transport vit dans detect-approval-stalls.py : un seul organe.
        self.assertTrue(callable(cde._load_transport()))

    # --- Review #4519 point a : declaration != mention --------------------

    def test_a_done_that_quotes_the_tag_in_prose_is_zero(self):
        # Post REEL du 03/11 (ai-01, [DONE] 16:53Z) : le tag est CITÉ en prose
        # — l'ancien detecteur en faisait une escalade fantome.
        path = self.dashboard("mention-done.md", """### [2026-11-03T00:00:00.000Z] myia-ai-01|roo-extensions
[tags: DONE]

[DONE] c.57 termine. Rappel : la lane po-2026 a poste `[DEGRADED]` mcp muet
sur son dashboard, l'echeance court.
""")
        self.assertEqual(self.run_main(path), 0)

    def test_a_review_that_quotes_the_tag_in_prose_is_zero(self):
        # Post REEL du 03/11 (NanoClaw, review 17:20Z) : meme citation, meme
        # non-escalade.
        path = self.dashboard("mention-review.md", """### [2026-11-03T00:00:00.000Z] myia-po-2026|nanoclaw
[tags: REPLY]

Review rendue : le tag `[DEGRADED]` du post de 16:53 est bien une escalade,
l'organe doit la compter.
""")
        self.assertEqual(self.run_main(path), 0)

    def test_a_tags_line_alone_declares(self):
        # Temoin positif du point a : la ligne [tags: DEGRADED] des posts de
        # production declare, meme sans token ouvrant le corps.
        path = self.dashboard("tags-declares.md", """### [<recent>] a|ws
[tags: DEGRADED]

environnement degrade : jupyter-papermill muet depuis le preflight
""")
        self.assertEqual(self.run_main(path), 3)

    # --- Review #4519 point b : la sonnerie ne ferme pas son alarme -------

    def test_self_ring_does_not_close_its_own_alarm(self):
        # Escalade overdue + le post de sonnerie de la MEME lane (tags
        # ASK-USER/DEGRADED-ESCALATION, tokens litteraux dans le corps comme
        # les anciennes sonneries en contenaient) : toujours SONNERIE DUE, et
        # exactement UNE escalade — le ring n'en ouvre pas une seconde.
        path = self.dashboard("self-ring.md", """### [2026-11-03T00:00:00.000Z] a|ws
[tags: DEGRADED]

[DEGRADED] sk-agent absent

### [<recent>] a|ws
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) non reparee(s). une declaration
[REPAIRED] par la lane fermerait l'escalade. Extrait : sk-agent absent.
""")
        self.assertEqual(self.run_main(path), 2)
        entries, _ = cde.load_entries([path])
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
        self.assertEqual(len(escalations), 1)
        self.assertEqual(escalations[0]["status"], "overdue")

    def test_ring_content_carries_no_declaration_token(self):
        # L'extrait peut citer les tokens en prose ; le texte poste ne doit
        # porter AUCUN token litteral, sinon le prochain run lit la sonnerie
        # comme une reparation.
        item = {"lane": "a|ws", "posted": "2026-11-03T00:00:00Z",
                "deadline": "2026-11-03T08:00:00Z", "status": "overdue",
                "repaired_at": None,
                "excerpt": "escalade `[DEGRADED]` citee puis `[REPAIRED]` en prose"}
        content = cde.build_ring_content([item])
        self.assertIsNone(cde.DECLARATION_TOKEN_RE.search(content), content)

    # --- Review #4519 point c : store PG primaire, miroir degrade ---------

    def run_mirror_main(self, dashboard_dir, extra=()):
        return cde.main(["--dashboard-dir", str(dashboard_dir), "--now", NOW,
                         "--env-file", "", *extra])

    def test_mirror_source_degrades_exit_when_pg_is_configured(self):
        # Store configure (bearer) mais injoignable (loader -> None) : le
        # miroir est lu, son verdict rapporte — mais la mesure est INCOMPLETE,
        # jamais un 0 confiant.
        self.root.joinpath("dashboards").mkdir()
        self.dashboard("dashboards/clean.md", """### [<recent>] a|ws
[tags: DONE]

[DONE] rien de degrade
""")
        original = cde._store_loader
        cde._store_loader = lambda *a, **k: None
        self.addCleanup(setattr, cde, "_store_loader", original)
        code = self.run_mirror_main(self.root / "dashboards",
                                    extra=["--ring-bearer", "test-bearer"])
        self.assertEqual(code, 1)

    def test_stale_mirror_is_an_instrument_error(self):
        # Miroir frais d'aucune valeur : plus recente entree plus vieille qu'un
        # cycle (G: gele, cut #4131) -> erreur d'instrument, pas un 0.
        self.root.joinpath("dashboards").mkdir()
        self.dashboard("dashboards/old.md", """### [2026-11-03T03:00:00.000Z] a|ws
[tags: DONE]

[DONE] rien de degrade
""")
        code = self.run_mirror_main(self.root / "dashboards",
                                    extra=["--ring-bearer", ""])
        self.assertEqual(code, 1)

    def test_default_read_without_bearer_cannot_verdict_on_the_mirror(self):
        # #4650, le faux verdict du 11/11 : sans bearer, le miroir IMPLICITE
        # n'est plus ecrit depuis #4131 (`gdriveSkipped`). Ici il est FRAIS et
        # porte une escalade echue — un 2 ferait sonner le user sur une source
        # morte. L'instrument doit dire qu'il ne sait pas (1), pas verdict.
        self.root.joinpath("dashboards").mkdir()
        self.dashboard("dashboards/overdue.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet

### [<recent>] b|ws

[DONE] rien de degrade
""")
        with mock.patch.dict(os.environ, {"ROOSYNC_SHARED_PATH": str(self.root),
                                          "MCP_PROXY_BEARER": ""}):
            code = cde.main(["--now", NOW, "--env-file", ""])
        # Tueur : sur 92688ada ce chemin rend 2 (verdict confiant sur le miroir).
        self.assertEqual(code, 1)

    def test_explicit_dashboard_dir_without_bearer_keeps_its_verdict(self):
        # Contre-temoin : seule la lecture IMPLICITE degrade (#4650). Un
        # --dashboard-dir explicite reste un rejeu lisible sans bearer, verdict
        # inchange — meme escalade echue, meme miroir frais -> 2.
        self.root.joinpath("dashboards").mkdir()
        self.dashboard("dashboards/overdue.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet

### [<recent>] b|ws

[DONE] rien de degrade
""")
        code = self.run_mirror_main(self.root / "dashboards",
                                    extra=["--ring-bearer", ""])
        self.assertEqual(code, 2)

    def test_replay_file_has_no_freshness_ceiling(self):
        # --dashboard-file = rejeu forensic : des donnees vieilles restent
        # lisibles, le plafond ne s'applique qu'au miroir.
        path = self.dashboard("old-replay.md", """### [2026-11-02T03:00:00.000Z] a|ws
[tags: DONE]

[DONE] rien de degrade
""")
        self.assertEqual(self.run_main(path), 0)

    def test_store_keys_are_parsed_fail_closed(self):
        # Un listing illisible ne se sert jamais comme « zero dashboard » :
        # fail-closed vers None (repli miroir), jamais vers une liste vide.
        self.assertIsNone(cde.store_keys_from_listing(None))
        self.assertIsNone(cde.store_keys_from_listing({"content": []}))
        self.assertIsNone(cde.store_keys_from_listing(
            {"content": [{"type": "text", "text": "not json"}]}))
        keys = cde.store_keys_from_listing(
            {"content": [{"type": "text", "text":
                          '{"success": true, "dashboards": [{"key": "global"}, '
                          '{"key": "machine-x"}, {"key": "workspace-y"}]}'}]})
        self.assertEqual(keys, ["global", "machine-x", "workspace-y"])
        self.assertEqual([cde.type_from_key(k) for k in keys],
                         ["global", "machine", "workspace"])

    def test_conflict_copy_key_is_skipped_only_when_canonical_is_listed(self):
        # Mesure 03/12 (web2) : un fichier de conflit DriveFS
        # `machine-po-2025 (1)` dans le listing store faisait echouer son
        # `read` (« introuvable ») et sortait les deux organes en echec. La
        # cle canonique porte le contenu : la copie est ecartee...
        listing = ('{"success": true, "dashboards": [{"key": "machine-po-2025"}, '
                   '{"key": "machine-po-2025 (1)"}, {"key": "global"}]}')
        self.assertEqual(cde.store_keys_from_listing(
            {"content": [{"type": "text", "text": listing}]}),
            ["machine-po-2025", "global"])
        # ...mais SEULEMENT si la canonique est la. Une copie seule peut etre
        # la seule matiere : la garder rend son echec visible (fail-closed).
        lone = ('{"success": true, "dashboards": [{"key": "machine-po-2025 (1)"}]}')
        self.assertEqual(cde.store_keys_from_listing(
            {"content": [{"type": "text", "text": lone}]}),
            ["machine-po-2025 (1)"])

    # --- Review Hermes 04/11 : bornes de la lecture store ----------------

    # Pieds de page REELS que l'hote RSM ajoute apres l'enveloppe (releve
    # 11/11 ai-01, #4517 reouverte) : un `json.loads` du texte entier leve.
    RSM_TRAILERS = ("\n[NOTIF] 3 message(s) non lu(s) en inbox. myia-ai-01:roo-extensions. "
                    "Use roosync_messages action:\"inbox\".\n\n[⏱ roosync_dashboard 478ms]")
    HOST_MACHINE = "myia-host"

    def fake_store(self, dashboards, keys=None, structured=None, raw=None,
                   trailer="", archives=None, archive_files=None,
                   archive_raw=None, archive_listing_raw=None,
                   archive_rejected=None):
        """Transport store hors-ligne : {id: texte intercom}, `keys` = listing
        (cles PREFIXEES machine-/workspace-, comme le vrai store). Enregistre
        les arguments `read` dans self.reads pour les assertions par-cle.

        `structured` = {id: [messages]} : servi quand l'appelant demande
        `format: json`, comme le vrai store (#4517, review ai-01 04/11). Un
        dashboard present dans `dashboards` seulement est servi en markdown,
        ce qui exerce aussi le repli.

        `raw` = {id: texte} : servi TEL QUEL pour `format: json`, pour exercer
        une enveloppe en echec (`success: false`) ou une forme inattendue --
        le serveur reel les rend sans `isError` (review ai-01 04/11, SHOULD-1).

        #4643 : `archives` = {id: [noms]} (listing read_archive ; un dashboard
        absent est un dashboard SANS archive — reponse legitime `[]`, pas un
        echec) ; `archive_files` = {nom: [messages]} (fichier servi en
        enveloppe archiveData, comme le serveur reel) ; `archive_raw` =
        {nom: texte} servi tel quel (enveloppe en echec) ;
        `archive_listing_raw` = texte servi pour TOUT listing illisible ;
        `archive_rejected` = {nom: texte} : rejet serveur isError — le texte
        est rendu UNIQUEMENT avec l'opt-in return_rejected_text (contrat
        transport #4643, c.6823202164), None sinon (fail-closed). Les appels
        read_archive sont enregistres dans self.archive_reads.

        Fidele au serveur reel (#4517 reouverte 11/11) : un `read` machine lit
        `machineId` et, sans lui, sert le dashboard machine de l'HOTE
        (`args.machineId ?? getLocalMachineId()`, dashboard.ts) -- `machine`
        est ignore. `trailer` est ajoute apres CHAQUE reponse, comme les pieds
        de page `[NOTIF]`/`[⏱]` de l'hote.
        """
        if keys is None:
            keys = list(dashboards)
        self.reads = []
        self.archive_reads = []

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if arguments.get("action") == "list":
                body = json.dumps({"success": True,
                                   "dashboards": [{"key": k} for k in keys]})
            elif arguments.get("action") == "read_archive":
                self.archive_reads.append(arguments)
                if arguments.get("type") == "machine":
                    ident = arguments.get("machineId") or self.HOST_MACHINE
                else:
                    ident = arguments.get("workspace") or "global"
                name = arguments.get("archiveFile")
                if name is None:
                    if archive_listing_raw is not None:
                        body = archive_listing_raw
                    else:
                        body = json.dumps({
                            "success": True, "action": "read_archive",
                            "key": ident,
                            "archives": (archives or {}).get(ident, [])})
                elif archive_rejected is not None and name in archive_rejected:
                    # Contrat transport #4643 : rejet isError — texte rendu
                    # UNIQUEMENT avec l'opt-in, None sinon.
                    return (archive_rejected[name]
                            if return_rejected_text else None)
                elif archive_raw is not None and name in archive_raw:
                    body = archive_raw[name]
                else:
                    messages = (archive_files or {}).get(name, [])
                    body = json.dumps({
                        "success": True, "action": "read_archive",
                        "archiveData": {"key": ident,
                                        "archivedAt": "2026-11-03T04:00:00.001Z",
                                        "messageCount": len(messages),
                                        "messages": messages}})
            elif arguments.get("action") == "read":
                self.reads.append(arguments)
                if arguments.get("type") == "machine":
                    ident = arguments.get("machineId") or self.HOST_MACHINE
                else:
                    ident = arguments.get("workspace") or "global"
                if raw is not None and arguments.get("format") == "json" \
                        and ident in raw:
                    body = raw[ident]
                elif structured is not None and arguments.get("format") == "json":
                    body = json.dumps({
                        "success": True, "action": "read",
                        "data": {"intercom": {"messages": structured.get(ident, [])}},
                    })
                else:
                    body = dashboards.get(ident, "")
            else:
                return None
            return {"content": [{"type": "text", "text": body + trailer}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)

    def message(self, ts, tags=None, content="rien de degrade",
                lane=("a", "ws")):
        """Un message STORE tel que le sert `data.intercom.messages[]`."""
        return {"id": f"m-{ts}", "timestamp": ts,
                "author": {"machineId": lane[0], "workspace": lane[1]},
                "content": content, "tags": list(tags or [])}

    def run_store_main(self):
        return cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                         "--env-file", ""])

    def entry(self, ts, lane="a|ws", body="[DONE] rien de degrade"):
        return f"### [{ts}] {lane}\n\n{body}\n"

    def exhausted_budget(self):
        """#4951 : budget dont le temps immobile depasse deja le plafond."""
        budget = cde.ArchivePassBudget(0.5, 0)
        budget.start()
        budget.stalled_s = 1.0
        return budget

    def test_store_read_addresses_each_dashboard_by_id(self):
        # Reserve Hermes (trouvee en implementant) : un read type=workspace
        # SANS `workspace` renvoie le dashboard du siege — N dashboards
        # workspace lisaient N fois le meme. Chaque cle doit porter son id.
        self.fake_store({
            "global": self.entry("2026-11-03T00:30:00.000Z", "g|ws"),
            "myia-x": self.entry("2026-11-03T00:40:00.000Z", "m|ws"),
            "y": self.entry("2026-11-03T00:50:00.000Z", "w|ws"),
        }, keys=["global", "machine-myia-x", "workspace-y"])
        code = self.run_store_main()
        self.assertEqual(code, 0)
        by_type = {(r.get("type"), r.get("machineId"), r.get("workspace"))
                   for r in self.reads}
        self.assertIn(("global", None, None), by_type)
        self.assertIn(("machine", "myia-x", None), by_type)
        self.assertIn(("workspace", None, "y"), by_type)

    def test_store_window_not_covered_fails_closed(self):
        # Review ai-01 04/11 : la garde ne vaut que pour une lecture TRONQUEE.
        # `intercom_limit` entrees lues, toutes posterieures au debut de
        # fenetre (01:00Z) -> la plus ancienne a pu etre coupee -> exit 1.
        crowded = "".join(
            self.entry(f"2026-11-03T0{8 - i // 60}:{i % 60:02d}:00.000Z")
            for i in range(200))
        self.fake_store({"y": crowded})
        code = self.run_store_main()
        self.assertEqual(code, 1)

    def test_sparse_dashboard_is_covered_not_flagged(self):
        # Le faux positif reproche par la review : 4 entrees recentes sur un
        # dashboard calme — rien n'a ete tronque, la mesure est complete -> 0.
        sparse = "".join(self.entry(f"2026-11-03T0{h}:30:00.000Z")
                         for h in (5, 6, 7, 8))
        self.fake_store({"y": sparse})
        code = self.run_store_main()
        self.assertEqual(code, 0)

    def test_unrecognized_header_is_surfaced_not_silent(self):
        # Reserve Hermes 2 : un entree au format derive (#### au lieu de ###)
        # etait invisible — ni entree, ni erreur. Elle est desormais signalee.
        self.fake_store({"y": self.entry("2026-11-03T00:30:00.000Z")
                         + "#### [2026-11-03T00:31:00.000Z] ghost|ws\n"})
        code = self.run_store_main()
        self.assertEqual(code, 1)

    def test_wake_claude_header_is_not_flagged(self):
        # Review ai-01 04/11 : `## [WAKE-CLAUDE] myia-po-2023` est une forme
        # LEGITIME du dashboard (wake-claude-routing.md) — pas un entete
        # d'entree derive. Le motif ne vise que les crochets horodates.
        self.fake_store({"y": self.entry("2026-11-03T00:30:00.000Z")
                         + "## [WAKE-CLAUDE] myia-po-2023\n"})
        code = self.run_store_main()
        self.assertEqual(code, 0)

    def test_store_clean_covered_dashboard_is_zero(self):
        # Temoin positif : store lu, fenetre couverte (entree plus vieille que
        # le debut de fenetre), contenu propre -> 0 par le chemin store.
        self.fake_store({"y": self.entry("2026-11-03T00:30:00.000Z")})
        code = self.run_store_main()
        self.assertEqual(code, 0)

    # --- Review ai-01 04/11 (MUST) : la declaration par l'API est vue ------

    def test_store_json_tags_declaration_is_flagged(self):
        # Critere de fermeture du MUST : un `append(tags=["DEGRADED"])`, corps
        # en prose, relu par le chemin store PAR DEFAUT, doit sonner. Avant,
        # le `read` markdown ne portait aucune ligne `[tags: ...]` -- exit 0,
        # silence, pour la forme que le harnais documente.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]})
        self.assertEqual(self.run_store_main(), 2)

    def test_store_json_repaired_tag_closes(self):
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"]),
            self.message("2026-11-03T02:00:00.000Z", tags=["REPAIRED"])]})
        self.assertEqual(self.run_store_main(), 0)

    # --- #4517 reouverte 11/11 : pieds de page RSM et parametre machineId --

    def test_listing_behind_rsm_trailers_is_parsed(self):
        # Avant : `Extra data` -> None -> « store injoignable » -> miroir G:.
        listing = ('{"success": true, "dashboards": [{"key": "global"}, '
                   '{"key": "workspace-y"}]}' + self.RSM_TRAILERS)
        self.assertEqual(cde.store_keys_from_listing(
            {"content": [{"type": "text", "text": listing}]}),
            ["global", "workspace-y"])
        # Contre-temoin : un texte qui ne COMMENCE pas par du JSON reste
        # illisible (fail-closed), pieds de page ou non.
        self.assertIsNone(cde.store_keys_from_listing(
            {"content": [{"type": "text", "text": "## Intercom" + self.RSM_TRAILERS}]}))

    def test_store_json_behind_rsm_trailers_is_parsed(self):
        body = json.dumps({"success": True, "data": {"intercom": {"messages": [
            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]}}})
        entries = cde.entries_from_store_json(body + self.RSM_TRAILERS)
        self.assertEqual(len(entries), 1)
        # Le markdown d'un hote ancien reste « pas du JSON » -> repli legitime.
        self.assertIsNone(cde.entries_from_store_json("## Intercom" + self.RSM_TRAILERS))

    def test_repaired_behind_rsm_trailers_closes_by_the_store(self):
        # Le cas mesure : [REPAIRED] present dans le store, pieds de page sur
        # chaque reponse. Avant : repli miroir, exit 1 (bearer configure) --
        # et exit 2 sans bearer, sur une escalade fermee.
        self.fake_store({}, keys=["workspace-y"], trailer=self.RSM_TRAILERS,
                        structured={"y": [
                            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"]),
                            self.message("2026-11-03T02:00:00.000Z", tags=["REPAIRED"])]})
        self.assertEqual(self.run_store_main(), 0)

    def test_overdue_behind_rsm_trailers_still_rings(self):
        # Contre-temoin : lire a travers les pieds de page ne doit pas rendre
        # muet -- une escalade vraiment ouverte et echue sonne toujours.
        self.fake_store({}, keys=["workspace-y"], trailer=self.RSM_TRAILERS,
                        structured={"y": [
                            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]})
        self.assertEqual(self.run_store_main(), 2)

    def test_repaired_on_another_machine_dashboard_closes(self):
        # `machine` etait ignore par le serveur : chaque cle machine-* relisait
        # le dashboard de l'HOTE, et un [REPAIRED] poste sur machine-myia-x
        # restait invisible -> exit 2 sur une escalade fermee.
        self.fake_store({}, keys=["global", "machine-myia-x"], structured={
            "global": [self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])],
            "myia-x": [self.message("2026-11-03T02:00:00.000Z", tags=["REPAIRED"])],
            self.HOST_MACHINE: []})
        self.assertEqual(self.run_store_main(), 0)
        machine_reads = [r for r in self.reads if r.get("type") == "machine"]
        self.assertEqual([r.get("machineId") for r in machine_reads], ["myia-x"])
        self.assertNotIn("machine", machine_reads[0])

    def test_store_json_prose_without_tags_stays_clean(self):
        # Temoin NEGATIF : la meme prose sans le tag n'est pas une escalade.
        # Sans lui, « reparer le MUST » pourrait se satisfaire de tout sonner.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z",
                         content="mcp muet, je regarde")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_store_json_body_tags_line_still_declares(self):
        # Review ai-01 04/11 (SHOULD-2) : `scripts/diagnostic/README.md:226`
        # documente la declaration « par la ligne `[tags: ... DEGRADED ...]` »
        # ecrite DANS le corps. `append` ne derive pas les tags du contenu
        # (`dashboard.ts:8194`), donc cette forme n'a AUCUN tag dans son champ.
        # Avant ce correctif elle declarait par le miroir et se taisait par le
        # JSON -- une declaration qui produit le silence, sur le chemin devenu
        # le defaut. Corps repris mot pour mot de la review.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=[],
                         content="[tags: DEGRADED]\n\nmcp muet, je regarde")]})
        self.assertEqual(self.run_store_main(), 2)

    def test_store_json_body_tags_line_with_other_tag_stays_clean(self):
        # Temoin NEGATIF de SHOULD-2 : lire aussi les tags du corps ne doit pas
        # transformer toute ligne `[tags: ...]` en escalade.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=[],
                         content="[tags: DONE]\n\nrien de casse")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_store_json_repaired_line_in_body_closes(self):
        # L'union vaut aussi pour la reparation : sans elle, la forme
        # documentee n'aurait regagne que la moitie de son sens -- elle
        # ouvrirait sans jamais pouvoir fermer.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"]),
            self.message("2026-11-03T02:00:00.000Z", tags=[],
                         content="[tags: REPAIRED]\n\ntout est revenu")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_store_json_failed_envelope_is_an_instrument_error(self):
        # Review ai-01 04/11 (SHOULD-1) : `handleRead` rend `{success:false}`
        # SANS `isError` quand le store est inaccessible (`dashboard.ts:7542`),
        # le dashboard absent (`:7573`) ou la section invalide (`:7602`). Ce
        # n'est pas du markdown : exit 0 ferait dire « aucune escalade » a une
        # lecture qui n'a jamais eu lieu.
        self.fake_store({}, keys=["workspace-y"], raw={
            "y": json.dumps({"success": False, "error": "store inaccessible"})})
        self.assertEqual(self.run_store_main(), 1)

    def test_store_json_malformed_envelope_is_an_instrument_error(self):
        # Meme famille, forme inattendue : `data` sans `intercom` n'est pas une
        # reponse exploitable, donc pas un dashboard propre non plus.
        self.fake_store({}, keys=["workspace-y"], raw={
            "y": json.dumps({"success": True, "data": {}})})
        self.assertEqual(self.run_store_main(), 1)

    def test_store_json_bad_timestamp_is_an_instrument_error(self):
        # Review ai-01 04/11 (NIT) : un horodatage non-chaine levait un
        # AttributeError HORS du `except ValueError` de l'appelant -- une trace
        # au lieu du message d'erreur d'instrument.
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            dict(self.message("2026-11-03T00:30:00.000Z"), timestamp=17)]})
        self.assertEqual(self.run_store_main(), 1)

    def test_store_asks_for_the_json_source(self):
        # La source, pas son rendu : sans `format: json` le store repond le
        # markdown derive, qui ne porte pas les tags.
        self.fake_store({}, keys=["workspace-y"], structured={"y": []})
        self.run_store_main()
        self.assertTrue(self.reads)
        self.assertTrue(all(r.get("format") == "json" for r in self.reads))

    # --- Cas symetrique : miroir, corps precede de metadonnees ------------

    def test_first_token_after_meta_lines_is_seen(self):
        # Le miroir serialise `[msg: id]` AVANT le corps (dashboard.ts:2899) :
        # une declaration en premier token n'etait jamais vue par ce chemin.
        body = ("### [2026-11-03T00:30:00.000Z] a|ws\n"
                "[msg: m-1]\n[reply-to: m-0]\n\n[DEGRADED] mcp muet\n")
        entries = cde.parse_entries(body)
        self.assertTrue(cde.is_degraded(entries[0]))

    def test_tags_line_with_trailing_text_is_parsed(self):
        body = "### [2026-11-03T00:30:00.000Z] a|ws\n[tags: DEGRADED] (relu)\n"
        entries = cde.parse_entries(body)
        self.assertIn("degraded", entries[0]["tags"])

    def test_header_inside_fence_is_not_flagged(self):
        # Un exemple de format cite dans un bloc de code n'est pas une entree
        # invisible (revue ai-01 04/11, note non bloquante).
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "```\n#### [2026-11-03T00:31:00.000Z] ghost|ws\n```\n")
        self.assertEqual(cde.unrecognized_headers(text), [])

    def test_header_inside_tilde_fence_is_not_flagged(self):
        # Le NIT reste ouvert apres #4544 : seul ``` toggle le suivi de bloc.
        # Un exemple cite dans un bloc ~~~ etait scanne -> faux positif.
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "~~~\n#### [2026-11-03T00:31:00.000Z] ghost|ws\n~~~\n")
        self.assertEqual(cde.unrecognized_headers(text), [])

    def test_backtick_line_inside_tilde_block_does_not_desync(self):
        # CommonMark : un bloc ~~~ ne se clot pas par ```. L'ancien toggle
        # voyait ce ``` OUVRIR un bloc fantome -> le VRAI entete proche qui
        # suivait etait laisse en « dans le bloc » (faux negatif). Ici :
        # l'exemple cite reste invisible, le vrai entete est signale.
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "~~~\n```python\n#### [2026-11-03T00:31:00.000Z] cite|ws\n~~~\n"
                "#### [2026-11-03T00:32:00.000Z] ghost|ws\n")
        self.assertEqual(cde.unrecognized_headers(text),
                         ["#### [2026-11-03T00:32:00.000Z] ghost|ws"])

    def test_backtick_fence_still_closes_on_backtick(self):
        # Temoin de non-regression : le chemin ``` seul reste correct, y
        # compris avec une ligne ~~~ en contenu du bloc.
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "```\n~~~\n#### [2026-11-03T00:31:00.000Z] cite|ws\n```\n"
                "#### [2026-11-03T00:32:00.000Z] ghost|ws\n")
        self.assertEqual(cde.unrecognized_headers(text),
                         ["#### [2026-11-03T00:32:00.000Z] ghost|ws"])

    def test_short_backtick_line_does_not_close_a_triple_fence(self):
        # Grain #4517 (spec c.6651348721) : apres #4556, une ligne d'UN seul
        # backtick fermait un bloc ``` -- donc du CONTENU legitime (une
        # citation d'inline code) cloturait le bloc. Ce qui suivait etait
        # rescanne, et un en-tete cite produisait un faux positif. CommonMark :
        # la cloture doit etre au moins aussi longue que l'ouverture.
        # Tueur : sur main, `cite` est signale et `ghost` ne l'est pas.
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "```\n`\n#### [2026-11-03T00:31:00.000Z] cite|ws\n```\n"
                "#### [2026-11-03T00:32:00.000Z] ghost|ws\n")
        self.assertEqual(cde.unrecognized_headers(text),
                         ["#### [2026-11-03T00:32:00.000Z] ghost|ws"])

    def test_short_tilde_line_does_not_close_a_longer_tilde_fence(self):
        # Meme regle pour ~~~ : une ouverture de 4 tildes n'est pas fermee par
        # une ligne de 3. Le defaut n'etait pas propre au backtick.
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "~~~~\n~~~\n#### [2026-11-03T00:31:00.000Z] cite|ws\n~~~~\n"
                "#### [2026-11-03T00:32:00.000Z] ghost|ws\n")
        self.assertEqual(cde.unrecognized_headers(text),
                         ["#### [2026-11-03T00:32:00.000Z] ghost|ws"])

    def test_longer_closing_fence_still_closes(self):
        # Temoin de non-regression : le sens « plus longue » reste accepte,
        # sinon le correctif rendrait les blocs insortables et ferait
        # disparaitre de vrais en-tetes (faux negatif).
        text = ("### [2026-11-03T00:30:00.000Z] a|ws\n\n"
                "```\n#### [2026-11-03T00:31:00.000Z] cite|ws\n`````\n"
                "#### [2026-11-03T00:32:00.000Z] ghost|ws\n")
        self.assertEqual(cde.unrecognized_headers(text),
                         ["#### [2026-11-03T00:32:00.000Z] ghost|ws"])

    def test_ring_id_is_stable_within_a_day(self):
        item = {"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"}
        self.assertEqual(cde.build_ring_id([item], now=1750000000),
                         cde.build_ring_id([item], now=1750000100))
        self.assertNotEqual(cde.build_ring_id([item], now=1750000000),
                            cde.build_ring_id([item], now=1750100000))

    # --- Review #4677 : la sonnerie de N sieges ne fait qu'UNE entree --------

    def test_ring_id_is_the_same_on_every_seat(self):
        # La regle demande a CHAQUE lane de sonner sur un exit 2. Avec l'hote
        # dans la cle, deux sieges postaient deux entrees ; sans lui, le
        # serveur reconnait l'id et n'ecrit qu'une fois.
        item = {"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"}
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-AI-01",
                                          "HOSTNAME": "MYIA-AI-01"}):
            on_ai01 = cde.build_ring_id([item], now=1750000000)
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2028",
                                          "HOSTNAME": "MYIA-PO-2028"}):
            on_po2028 = cde.build_ring_id([item], now=1750000000)
        # Tueur : sur cb812aff les deux ids different par l'hote.
        self.assertEqual(on_ai01, on_po2028)
        self.assertNotIn("MYIA", on_ai01)

    def test_ring_id_ignores_the_order_of_the_lot(self):
        a = {"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"}
        b = {"lane": "b|ws", "posted": "2026-11-03T00:00:00Z"}
        self.assertEqual(cde.build_ring_id([a, b], now=1750000000),
                         cde.build_ring_id([b, a], now=1750000000))
        # Temoin : un lot different garde un id different.
        self.assertNotEqual(cde.build_ring_id([a, b], now=1750000000),
                            cde.build_ring_id([a], now=1750000000))

    # --- #4896, decision coordinateur option (b) : nouveaute par lane --------
    #
    # Sur cb812aff, `build_ring_id` empreinte le LOT : toute escalade neuve
    # change l'id -> une lane qui re-escalade a chaque cycle re-sonne le user
    # toutes les 30 min pour une cause deja sonnee (mesure #4896 : 5 sonneries
    # en ~5 h le 23/11). La decision (b) : la nouveaute se juge PAR LANE au
    # sein de la tranche de 24 h courante, sur les sonneries DEJA VUES dans
    # les entrees lues (le dashboard global fait partie du store — aucune
    # lecture supplementaire). Un lot qui RETRECIT ne sonne jamais ; le
    # lendemain, tout ce qui reste echu re-sonne (comportement actuel garde).

    # Tranche de reference des fixtures : le debut de la tranche de 24 h qui
    # contient l'instant `now` des tests ci-dessous.
    SLICE0 = 1750000000 // 86400 * 86400

    def ring_entries_for(self, lanes, at_epoch, body="- a|ws — degrade depuis "
                                                        "2026-11-03T00:00:00Z"):
        """Entrees-sonneries a la forme du store : tag RING_TAG + id de
        sonnerie + corps listant les lanes (forme ecrite par
        `build_ring_content`), a l'instant epoch `at_epoch`."""
        entries = []
        for lane in lanes:
            ring_id = cde.build_ring_id(
                [{"lane": lane, "posted": "fixed"}], now=at_epoch)
            entries.append({
                "ts": datetime.fromtimestamp(at_epoch, tz=timezone.utc),
                "lane": lane,
                "tags": {cde.RING_TAG},
                "body": body,
                "id": ring_id,
            })
        return entries

    def test_same_lane_reescalation_same_slice_does_not_ring(self):
        # La lane A a deja ete sonnee dans la tranche courante ; elle
        # re-escalade 30 min plus tard. Tueur : sur cb812aff, le lot a change
        # donc l'id aussi -> deuxieme sonnerie. Decision (b) : aucune.
        overdue_a = [{"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen = self.ring_entries_for(["a|ws"], self.SLICE0 + 1800)
        now_same_slice = self.SLICE0 + 3600
        self.assertEqual(
            cde.build_ring_id(overdue_a, now=now_same_slice,
                              seen_ring_entries=seen),
            None)

    def test_new_lane_in_the_same_slice_rings(self):
        # Une lane ABSENTE des sonneries de la tranche devient echue : elle
        # sonne (decision (b), regle 1 : la nouveaute se juge par lane).
        overdue_new = [{"lane": "b|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen = self.ring_entries_for(["a|ws"], self.SLICE0 + 1800)
        now_same_slice = self.SLICE0 + 3600
        ring_id = cde.build_ring_id(overdue_new, now=now_same_slice,
                                    seen_ring_entries=seen)
        self.assertIsNotNone(ring_id)

    def test_shrinking_batch_does_not_ring(self):
        # Le lot A+B a ete sonne ; A est repare, B reste echu. Le lot RETRECIT :
        # aucune sonnerie (decision (b), regle 2).
        overdue_b = [{"lane": "b|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen = self.ring_entries_for(
            ["a|ws", "b|ws"], self.SLICE0 + 1800,
            body="- a|ws — degrade depuis 2026-11-03T00:00:00Z\n"
                 "- b|ws — degrade depuis 2026-11-03T00:00:00Z")
        now_same_slice = self.SLICE0 + 3600
        self.assertEqual(
            cde.build_ring_id(overdue_b, now=now_same_slice,
                              seen_ring_entries=seen),
            None)

    def test_next_slice_rings_what_remains_overdue(self):
        # Le lendemain (nouvelle tranche), tout ce qui reste echu re-sonne —
        # le comportement actuel est CONSERVE (decision (b), regle 3).
        overdue_b = [{"lane": "b|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen = self.ring_entries_for(
            ["a|ws", "b|ws"], self.SLICE0 + 1800,
            body="- a|ws — degrade depuis 2026-11-03T00:00:00Z\n"
                 "- b|ws — degrade depuis 2026-11-03T00:00:00Z")
        now_next_day = self.SLICE0 + 86400 + 3600
        ring_id = cde.build_ring_id(overdue_b, now=now_next_day,
                                    seen_ring_entries=seen)
        self.assertIsNotNone(ring_id)
        # Et l'id porte la tranche du jour, pas celle de la veille.
        self.assertIn(str(now_next_day // 86400), ring_id)

    def test_ring_decision_is_seat_independent(self):
        # #4677 garde : deux sieges qui lisent le MEME etat (meme lot echu,
        # memes sonneries deja vues) calculent la MEME decision — avec ou sans
        # sonnerie, et le meme id quand il sonne. Aucun hote dans la cle.
        overdue = [{"lane": "b|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen = self.ring_entries_for(["a|ws"], self.SLICE0 + 1800)
        now_same_slice = self.SLICE0 + 3600
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-AI-01",
                                          "HOSTNAME": "MYIA-AI-01"}):
            ai01_id = cde.build_ring_id(overdue, now=now_same_slice,
                                        seen_ring_entries=seen)
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2028",
                                          "HOSTNAME": "MYIA-PO-2028"}):
            po2028_id = cde.build_ring_id(overdue, now=now_same_slice,
                                          seen_ring_entries=seen)
        self.assertIsNotNone(ai01_id)
        self.assertEqual(ai01_id, po2028_id)
        self.assertNotIn("MYIA", ai01_id)

    def test_seen_ring_entries_by_id_not_lane_only(self):
        # Les sonneries deja vues se reconnaissent a leur ID (`degraded-…-`)
        # OU a leur tag RING_TAG — une sonnerie dont l'id est illisible reste
        # comptee par son tag, sinon elle re-sonnerait sa lane (repli auteur :
        # le champ lane de l'entree).
        overdue_x = [{"lane": "x|ws", "posted": "2026-11-03T00:00:00Z"}]
        seen_tag_only = [{
            "ts": datetime.fromtimestamp(self.SLICE0 + 1800, tz=timezone.utc),
            "lane": "x|ws",
            "tags": {cde.RING_TAG},
            "body": "",  # aucune lane listee dans le corps : repli auteur
            "id": None,
        }]
        self.assertEqual(
            cde.build_ring_id(overdue_x, now=self.SLICE0 + 3600,
                              seen_ring_entries=seen_tag_only),
            None)

    def test_host_defect_added_to_unchanged_repairable_does_not_ring(self):
        # #4730 conserve sous la decision (b) : le lot reparable n'a pas
        # bouge (lane A deja sonnee), un defaut d'hote s'ajoute — pas de
        # sonnerie pour le defaut d'hote (hors de portee de toute lane).
        overdue = [{"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"},
                   {"lane": "h|ws", "posted": "2026-11-03T02:00:00Z",
                    "known_defect": "#3345"}]
        seen = self.ring_entries_for(["a|ws"], self.SLICE0 + 1800)
        self.assertEqual(
            cde.build_ring_id(overdue, now=self.SLICE0 + 3600,
                              seen_ring_entries=seen),
            None)

    def test_reader_defect_added_to_unchanged_repairable_does_not_ring(self):
        # #4729 conserve pareillement : une escalade de lecteur qui s'ajoute
        # ne re-sonne pas le jour ou la dette de service n'a pas bouge.
        overdue = [{"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"},
                   {"lane": "r|ws", "posted": "2026-11-03T02:00:00Z",
                    "reader_defect": True}]
        seen = self.ring_entries_for(["a|ws"], self.SLICE0 + 1800)
        self.assertEqual(
            cde.build_ring_id(overdue, now=self.SLICE0 + 3600,
                              seen_ring_entries=seen),
            None)

    def test_without_seen_entries_the_behaviour_is_unchanged(self):
        # Compat : sans `seen_ring_entries` (appel existant, ex. selftest),
        # l'id garde la forme empreinte-du-lot + tranche — le test
        # `test_ring_id_is_stable_within_a_day` et ses voisins restent la loi.
        item = {"lane": "a|ws", "posted": "2026-11-03T00:00:00Z"}
        self.assertEqual(cde.build_ring_id([item], now=1750000000),
                         cde.build_ring_id([item], now=1750000000,
                                           seen_ring_entries=[]))

    def ring_through_fake_append(self, envelope):
        """main() --ring sur une escalade echue, append bouchonne qui rend
        `envelope` sous la forme du serveur (JSON indente de 2, comme
        `JSON.stringify(result, null, 2)`, puis le pied de page de l'hote) ;
        rend (code, appels, stderr)."""
        path = self.dashboard("ring-envelope.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        calls = []

        def call(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            calls.append(arguments)
            return {"content": [{"type": "text", "text":
                                 json.dumps(envelope, indent=2)
                                 + "\n[roosync_dashboard 12ms]"}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--ring", "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        return code, calls, err.getvalue()

    def ring_main_with_seen(self, seen_file_text, declaration="[DEGRADED] mcp muet"):
        """`main() --ring` avec, en PLUS du fichier d'escalade, le contenu
        `seen_file_text` (sonneries deja vues) dans un deuxieme fichier ;
        rend (code, appels transport, stderr)."""
        escalade = self.dashboard("ring-escalade.md",
                                  f"""### [2026-11-03T00:00:00.000Z] a|ws

{declaration}
""")
        seen_file = self.dashboard("ring-seen.md", seen_file_text)
        calls = []

        def call(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            calls.append(arguments)
            return {"content": [{"type": "text", "text":
                                 json.dumps({"success": True,
                                             "action": "append"}, indent=2)
                                 + "\n[roosync_dashboard 12ms]"}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-file", str(escalade),
                             "--dashboard-file", str(seen_file),
                             "--now", NOW, "--ring",
                             "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        return code, calls, err.getvalue()

    def test_main_ring_is_muted_when_lane_already_ringed_in_slice(self):
        # E2E (#4896) : la lane a|ws a deja ete sonnee une demi-heure avant
        # NOW (meme tranche) — une escalade echue de la meme lane ne doit rien
        # poster : exit 2, zero appel transport, message explicite.
        seen = """### [<recent>] a|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement degrade non reparee(s) dans les delais
- a|ws — degrade depuis 2026-11-03T00:00:00Z, echeance 2026-11-03T08:00:00Z depassee : mcp muet
"""
        code, calls, err = self.ring_main_with_seen(seen)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertIn("deja sonnee", err)
        self.assertNotIn("postee sur le dashboard global", err)

    def muted_ring_on_degraded_mirror(self):
        """`main() --ring` sur le MIROIR alors que PG est configure (bearer
        pose, store injoignable : source degradee) : escalade echue de a|ws +
        sonnerie deja vue pour a|ws dans la tranche (donc mutee).
        Rend (code, appels transport, stderr)."""
        self.root.joinpath("dashboards").mkdir()
        self.dashboard("dashboards/workspace-a.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        self.dashboard("dashboards/global.md", """### [<recent>] a|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement degrade non reparee(s) dans les delais
- a|ws — degrade depuis 2026-11-03T00:00:00Z, echeance 2026-11-03T08:00:00Z depassee : mcp muet
""")
        calls = []

        def call(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            calls.append(arguments)
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        for name, value in (("_load_transport", lambda: call),
                            ("_store_loader", lambda *a, **k: None)):
            original = getattr(cde, name)
            setattr(cde, name, value)
            self.addCleanup(setattr, cde, name, original)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-dir", str(self.root / "dashboards"),
                             "--now", NOW, "--env-file", "", "--ring",
                             "--ring-bearer", "test-bearer"])
        return code, calls, err.getvalue()

    def test_muted_ring_on_degraded_source_exits_one(self):
        # Suivi #5021 : la branche « mutee » rendait 2 AVANT le controle de
        # source degradee — un 2 consacre sur le miroir G: alors que PG est
        # configure. Tueur : sur 545c5a4c ce chemin rend 2. Le contre-temoin
        # non degrade (meme mutisme, exit 2) est
        # test_main_ring_is_muted_when_lane_already_ringed_in_slice.
        code, calls, err = self.muted_ring_on_degraded_mirror()
        self.assertEqual(code, 1, err)
        self.assertEqual(calls, [], "une sonnerie mutee ne poste rien")
        self.assertIn("deja sonnee", err)
        self.assertIn("mesure incomplete", err)

    def test_main_ring_fires_for_a_new_lane(self):
        # E2E contre-temoin : la sonnerie vue couvre b|ws (pas a|ws) — a|ws
        # est NEUVE dans la tranche, elle sonne.
        seen = """### [<recent>] b|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement degrade non reparee(s) dans les delais
- b|ws — degrade depuis 2026-11-03T00:00:00Z, echeance 2026-11-03T08:00:00Z depassee : autre panne
"""
        code, calls, err = self.ring_main_with_seen(seen)
        self.assertEqual(code, 2)
        self.assertEqual([c["action"] for c in calls], ["append"])
        self.assertIn("postee sur le dashboard global", err)

    def test_main_ring_still_fires_without_seen(self):
        # Contre-temoin de regression : sans aucune sonnerie vue (fichier vu
        # vide), le comportement d'origine sonne.
        code, calls, err = self.ring_main_with_seen("")
        self.assertEqual(code, 2)
        self.assertEqual([c["action"] for c in calls], ["append"])

    HOST_DEFECT = ("[DEGRADED] Isolation sous-agent : deux creations de "
                   "worktree refusees par le harnais au motif que Git "
                   "resoudrait hors isolation")

    def test_main_ring_is_muted_by_a_summary_read_in_mirror_format(self):
        # #5041 : un lot sans panne reparable sonne une fois par tranche. Le
        # resume deja lu arrive du miroir, `[msg: ...]` et `[tags: ...]` EN
        # TETE du corps : il est reconnu a son en-tete, rien n'est poste.
        seen = """### [<recent>] x|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] aucune panne reparable en retard ; 1 escalade(s) rangee(s) a part (1 defaut connu de l'hote : #3345 x1, 0 panne du lecteur).
Liste complete, extrait par extrait : la sortie de l'organe (pas ce message).
"""
        code, calls, err = self.ring_main_with_seen(
            seen, declaration=self.HOST_DEFECT)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [], err)
        self.assertIn("deja sonnee", err)

    def test_main_ring_fires_after_a_legacy_mixed_ring_rang_the_set_aside_lane(self):
        # Transition : une sonnerie d'AVANT #5041 nommait le range a part
        # sous un en-tete de section. Ces lanes ne comptent pas comme sonnees
        # -- une panne reparable qui survient ensuite sur l'une d'elles sonne.
        seen = """### [<recent>] x|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement degrade non reparee(s) dans les delais, sur 1 lane(s) ; 1 autre(s) rangee(s) a part : defaut connu de l'hote, qu'aucune lane ne peut reparer.
- c|ws — degrade depuis 2026-11-03T00:00:00Z, echeance 2026-11-03T08:00:00Z depassee : autre panne
Rangees a part -- defaut connu de l'hote (toujours ouvertes, rien n'est declare repare) :
- a|ws — degrade depuis 2026-11-02T22:00:00Z, echeance 2026-11-03T06:00:00Z depassee : [#3345] Isolation sous-agent
"""
        code, calls, err = self.ring_main_with_seen(seen)
        self.assertEqual(code, 2)
        self.assertEqual([c["action"] for c in calls], ["append"], err)
        self.assertIn("postee sur le dashboard global", err)

    def test_main_ring_posts_the_summary_when_a_set_aside_lane_was_rung_for_a_repair(self):
        # Revue ai-01 du 02/12 sur #5069 : la lane a|ws a ete sonnee plus tot
        # dans la tranche pour une panne reparable (depuis reparee) ; il lui
        # reste un defaut connu de l'hote, et AUCUN resume n'a ete poste. Le
        # filtre par lane eteignait ce resume : il part.
        seen = """### [<recent>] a|ws
[msg: degraded-escalation-abc123def456-1]
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement degrade non reparee(s) dans les delais, sur 1 lane(s).
- a|ws — degrade depuis 2026-11-02T22:00:00Z, echeance 2026-11-03T06:00:00Z depassee : autre panne
"""
        code, calls, err = self.ring_main_with_seen(
            seen, declaration=self.HOST_DEFECT)
        self.assertEqual(code, 2)
        self.assertEqual([c["action"] for c in calls], ["append"], err)
        self.assertIn("postee sur le dashboard global", err)
        # C'est bien le resume qui part : il ne nomme aucune escalade rangee
        # a part.
        self.assertTrue(calls[0]["content"].startswith(cde.RING_APART_HEADLINE),
                        calls[0]["content"])
        self.assertNotIn("a|ws", calls[0]["content"])

    def test_deduplicated_ring_counts_as_delivered(self):
        # Un second siege sonne le meme lot le meme jour : le serveur rend
        # `deduplicated: true` sans rien ecrire. La sonnerie EXISTE : exit 2,
        # pas le 1 d'une sonnerie non partie — et la sortie dit qu'aucune
        # entree neuve n'a ete ecrite.
        code, calls, err = self.ring_through_fake_append(
            {"success": True, "action": "append", "deduplicated": True})
        self.assertEqual(code, 2)
        self.assertEqual([c["action"] for c in calls], ["append"])
        self.assertIn("deja presente", err)
        self.assertNotIn("postee sur le dashboard global", err)

    def test_first_ring_of_the_day_is_reported_as_posted(self):
        # Contre-temoin : sans le drapeau, la sortie garde « postee ».
        code, calls, err = self.ring_through_fake_append(
            {"success": True, "action": "append"})
        self.assertEqual(code, 2)
        self.assertEqual(len(calls), 1)
        self.assertIn("postee sur le dashboard global", err)
        self.assertNotIn("deja presente", err)

    # --- Review #4677 : `--ring-bearer ""` veut dire « aucun bearer » --------

    def test_explicit_empty_bearer_masks_environment_and_file(self):
        with mock.patch.dict(os.environ, {"MCP_PROXY_BEARER": "ambient"}):
            # Tueur : sur cb812aff la chaine de `or` rend "ambient".
            self.assertIsNone(cde.resolve_proxy_config(
                None, "", {"MCP_PROXY_BEARER": "from-file"})[1])
            # Temoins : l'argument ABSENT laisse parler l'environnement ; un
            # argument non vide gagne.
            self.assertEqual(cde.resolve_proxy_config(
                None, None, {"MCP_PROXY_BEARER": "from-file"})[1], "ambient")
            self.assertEqual(cde.resolve_proxy_config(
                None, "cli", {"MCP_PROXY_BEARER": "from-file"})[1], "cli")
        with mock.patch.dict(os.environ, {"MCP_PROXY_BEARER": ""}):
            self.assertEqual(cde.resolve_proxy_config(
                None, None, {"MCP_PROXY_BEARER": "from-file"})[1], "from-file")
            self.assertIsNone(cde.resolve_proxy_config(
                None, "", {"MCP_PROXY_BEARER": "from-file"})[1])

    def test_explicit_empty_bearer_never_publishes_under_an_ambient_bearer(self):
        # Le cas dangereux, au niveau de main() : un shell qui exporte un vrai
        # bearer, une suite qui passe `--ring-bearer ""`. Sur cb812aff la
        # publication etait appelee avec le bearer ambiant.
        path = self.dashboard("ring-ambient.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        rings = []
        original = cde.publish_ring
        cde.publish_ring = lambda *a, **k: rings.append(a) or "posted"
        self.addCleanup(setattr, cde, "publish_ring", original)
        with mock.patch.dict(os.environ, {"MCP_PROXY_BEARER": "ambient",
                                          "MCP_PROXY_URL": "http://127.0.0.1:1"}), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--ring", "--ring-bearer", "", "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertEqual(rings, [])
        self.assertIn("sans bearer", err.getvalue())

    # --- #4901 : pointeur de siege ORGAN_ENV_FILE ---------------------------
    # Valeurs FAUSSES seulement. Le pointeur porte un CHEMIN, jamais un secret :
    # aucune valeur lue ne doit passer dans une sortie.

    def ring_with_seat_pointer(self, env, extra_argv=()):
        """main() --ring sur une escalade echue, SANS --env-file : le bearer
        vient donc de la chaine par defaut (pointeur du siege). Sonnerie
        captee, aucun reseau ; la config proxy ambiante du siege est retiree
        pour que le test ne lise jamais la vraie."""
        path = self.dashboard("ring-pointer.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")
        rings = []
        original = cde.publish_ring
        cde.publish_ring = lambda *a, **k: rings.append(a) or "posted"
        self.addCleanup(setattr, cde, "publish_ring", original)
        with mock.patch.dict(os.environ, dict(env)), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            for key in ("MCP_PROXY_BEARER", "MCP_PROXY_URL", "MCP_PROXY_BASE_URL"):
                os.environ.pop(key, None)
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--ring", *extra_argv])
        return code, rings, err.getvalue()

    def test_resolve_env_file_precedence(self):
        # --env-file > ORGAN_ENV_FILE > defaut du lanceur compagnon.
        # Le repli registre est masque : ce test unitaire ne doit jamais
        # toucher le HKCU\Environment reel du siege.
        default = str(cde.ORGAN_ENV_FILE)
        with mock.patch.object(cde, "read_hkcu_env_pointer", return_value=None):
            self.assertEqual(cde.resolve_env_file("/cli.env", {"ORGAN_ENV_FILE": "/seat.env"}),
                             ("/cli.env", "cli"))
            self.assertEqual(cde.resolve_env_file("", {"ORGAN_ENV_FILE": "/seat.env"}),
                             (None, "cli"))
            self.assertEqual(cde.resolve_env_file(None, {"ORGAN_ENV_FILE": " /seat.env "}),
                             ("/seat.env", "pointer"))
            self.assertEqual(cde.resolve_env_file(None, {"ORGAN_ENV_FILE": "   "}),
                             (default, "default"))
            self.assertEqual(cde.resolve_env_file(None, {}), (default, "default"))

    def test_class_setup_masks_every_seat_source(self):
        # La garantie ne depend plus du `--env-file ""` de chaque appel :
        # variable de processus retiree, lecteur de registre neutralise,
        # fichier par defaut remplace par un chemin temporaire. Mesure sur ce
        # siege : sans le setUp, le contrat est rouge (le defaut est le chemin
        # reel) ; sur un siege au pointeur pose, la variable et le lecteur le
        # sont aussi.
        self.assertNotIn(cde.ORGAN_ENV_POINTER, os.environ)
        self.assertIsNone(cde.read_hkcu_env_pointer())
        default = cde.ORGAN_ENV_FILE
        self.assertEqual(Path(default).parent, self.root)
        self.assertFalse(Path(default).exists())
        self.assertEqual(cde.resolve_env_file(None, {}), (str(default), "default"))

    def test_seat_pointer_is_honoured_without_any_flag(self):
        # Le cas #4901 : la commande canonique, sans drapeau, trouve le bearer
        # du siege designe par ORGAN_ENV_FILE — et ne l'imprime pas.
        seat = self.dashboard("seat-4901.env", "MCP_PROXY_BEARER=pointer-bearer-4901\n")
        code, rings, err = self.ring_with_seat_pointer({"ORGAN_ENV_FILE": str(seat)})
        self.assertEqual(code, 2)
        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0][2], "pointer-bearer-4901")
        self.assertNotIn("pointer-bearer-4901", err)

    def test_cli_env_file_beats_the_seat_pointer(self):
        seat = self.dashboard("seat-4901.env", "MCP_PROXY_BEARER=pointer-bearer-4901\n")
        explicit = self.dashboard("explicit-4901.env", "MCP_PROXY_BEARER=cli-bearer-4901\n")
        code, rings, err = self.ring_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(seat)}, ["--env-file", str(explicit)])
        self.assertEqual(code, 2)
        self.assertEqual(rings[0][2], "cli-bearer-4901")

    def test_empty_cli_env_file_disables_the_pointer_too(self):
        # `--env-file ""` = « aucun fichier » : il coupe AUSSI le pointeur,
        # sinon un rejeu explicite relirait la config du siege.
        seat = self.dashboard("seat-4901.env", "MCP_PROXY_BEARER=pointer-bearer-4901\n")
        code, rings, err = self.ring_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(seat)}, ["--env-file", ""])
        self.assertEqual(code, 1)
        self.assertEqual(rings, [])
        self.assertIn("sans bearer", err)
        self.assertIn("ORGAN_ENV_FILE", err)

    def test_dangling_pointer_exits_one_and_prints_no_value(self):
        # Un pointeur vers un fichier absent : sortie 1, et le warning nomme la
        # variable a corriger — jamais une valeur (un fichier voisin porte un
        # faux bearer, qui ne doit pas passer dans la sortie).
        self.dashboard("neighbour-4901.env", "MCP_PROXY_BEARER=neighbour-bearer-4901\n")
        missing = self.root / "absent-4901.env"
        code, rings, err = self.ring_with_seat_pointer({"ORGAN_ENV_FILE": str(missing)})
        self.assertEqual(code, 1)
        self.assertEqual(rings, [])
        self.assertIn("ORGAN_ENV_FILE", err)
        self.assertIn(str(missing), err)
        self.assertIn("introuvable", err)
        self.assertNotIn("neighbour-bearer-4901", err)
        self.assertNotIn("MCP_PROXY_BEARER=", err)

    # --- #4901 suite : repli registre HKCU\Environment (lecture seule) ------
    # Une session OUVERTE avant la pose du pointeur (instance VS Code demarree
    # avant le setx) n'a pas ORGAN_ENV_FILE dans son environnement de
    # processus, alors que le registre porte deja le CHEMIN. Relecture
    # lecture-seule, chemin seulement, valeurs FAUSSES.

    def test_resolve_env_file_hkcu_fallback_when_process_env_missing(self):
        # Le repli registre rend la source "pointer" (CONTRAT partage avec les
        # autres outils de la flotte qui testent `source == "pointer"` — un
        # label distinct les dechirerait silencieusement).
        with mock.patch.object(cde, "read_hkcu_env_pointer",
                                return_value=r"C:\fake\seat-4901b.env") as reader:
            self.assertEqual(cde.resolve_env_file(None, {}),
                             (r"C:\fake\seat-4901b.env", "pointer"))
            reader.assert_called_once()

    def test_resolve_env_file_process_pointer_wins_over_hkcu(self):
        with mock.patch.object(cde, "read_hkcu_env_pointer",
                                return_value=r"C:\fake\other-4901b.env") as reader:
            self.assertEqual(
                cde.resolve_env_file(None, {"ORGAN_ENV_FILE": "/seat.env"}),
                ("/seat.env", "pointer"))
            reader.assert_not_called()

    def test_resolve_env_file_cli_forms_bypass_hkcu(self):
        with mock.patch.object(cde, "read_hkcu_env_pointer",
                                return_value=r"C:\fake\other-4901b.env") as reader:
            self.assertEqual(cde.resolve_env_file("/cli.env", {}), ("/cli.env", "cli"))
            self.assertEqual(cde.resolve_env_file("", {}), (None, "cli"))
            reader.assert_not_called()

    def test_resolve_env_file_hkcu_absent_falls_to_default(self):
        default = str(cde.ORGAN_ENV_FILE)
        with mock.patch.object(cde, "read_hkcu_env_pointer", return_value=None):
            self.assertEqual(cde.resolve_env_file(None, {}), (default, "default"))

    def test_read_hkcu_env_pointer_without_winreg_is_none(self):
        with mock.patch.object(cde, "winreg", None):
            self.assertIsNone(REAL_READ_HKCU())

    def test_read_hkcu_env_pointer_reads_path_read_only(self):
        opened = {}

        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class FakeWinreg:
            HKEY_CURRENT_USER = 0x80000001
            KEY_READ = 0x20000

            @staticmethod
            def OpenKey(root, subkey, reserved, access):
                opened["subkey"] = subkey
                opened["access"] = access
                return FakeKey()

            @staticmethod
            def QueryValueEx(key, name):
                opened["name"] = name
                return (r"C:\fake\seat-4901b.env", 1)

        with mock.patch.object(cde, "winreg", FakeWinreg):
            self.assertEqual(REAL_READ_HKCU(), r"C:\fake\seat-4901b.env")
        self.assertEqual(opened["subkey"], "Environment")
        self.assertEqual(opened["name"], "ORGAN_ENV_FILE")
        self.assertEqual(opened["access"], FakeWinreg.KEY_READ)

    def test_read_hkcu_env_pointer_missing_value_is_none(self):
        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class FakeWinreg:
            HKEY_CURRENT_USER = 0x80000001
            KEY_READ = 0x20000

            @staticmethod
            def OpenKey(root, subkey, reserved, access):
                return FakeKey()

            @staticmethod
            def QueryValueEx(key, name):
                raise FileNotFoundError("value absente")

        with mock.patch.object(cde, "winreg", FakeWinreg):
            self.assertIsNone(REAL_READ_HKCU())

    def test_read_hkcu_env_pointer_blank_value_is_none(self):
        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class FakeWinreg:
            HKEY_CURRENT_USER = 0x80000001
            KEY_READ = 0x20000

            @staticmethod
            def OpenKey(root, subkey, reserved, access):
                return FakeKey()

            @staticmethod
            def QueryValueEx(key, name):
                return ("   ", 1)

        with mock.patch.object(cde, "winreg", FakeWinreg):
            self.assertIsNone(REAL_READ_HKCU())

    def test_hkcu_pointer_honoured_without_any_flag(self):
        # e2e : sans --env-file, sans variable dans l'environnement de
        # processus (efface) — le pointeur du registre porte le bearer du
        # siege. Rien ne fuit dans la sortie.
        seat = self.dashboard("seat-hkcu-4901b.env",
                              "MCP_PROXY_BEARER=hkcu-bearer-4901b\n")
        path = self.dashboard("ring-hkcu-4901b.md",
                              "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
                              "[DEGRADED] mcp muet\n")
        rings = []
        original = cde.publish_ring
        cde.publish_ring = lambda *a, **k: rings.append(a) or "posted"
        self.addCleanup(setattr, cde, "publish_ring", original)
        with mock.patch.object(cde, "read_hkcu_env_pointer",
                                return_value=str(seat)), \
                mock.patch.dict(os.environ, {}, clear=True), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--ring"])
        self.assertEqual(code, 2)
        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0][2], "hkcu-bearer-4901b")
        self.assertNotIn("hkcu-bearer-4901b", err)

    def test_hkcu_pointer_dangling_warns_and_exits_one(self):
        # Un pointeur de registre vers un fichier absent : warning explicite
        # (le siege a declare une config qu'on ne trouve pas), sortie 1,
        # aucune valeur dans la sortie.
        missing = self.root / "absent-hkcu-4901b.env"
        path = self.dashboard("ring-hkcu-dangle.md",
                              "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
                              "[DEGRADED] mcp muet\n")
        rings = []
        original = cde.publish_ring
        cde.publish_ring = lambda *a, **k: rings.append(a) or "posted"
        self.addCleanup(setattr, cde, "publish_ring", original)
        with mock.patch.object(cde, "read_hkcu_env_pointer",
                                return_value=str(missing)), \
                mock.patch.dict(os.environ, {}, clear=True), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--ring"])
        self.assertEqual(code, 1)
        self.assertEqual(rings, [])
        self.assertIn("WARNING", err.getvalue())
        self.assertIn("introuvable", err.getvalue())
        self.assertIn(str(missing), err.getvalue())

    # --- #4643 : la condensation ne doit plus aveugler l'organe -------------

    def test_archived_repaired_closes_the_live_escalation(self):
        # Le cas mesure du 10/11 : [REPAIRED] 17:32Z consomme par la
        # condensation de 21:00Z -- avant #4643, sonnerie 23:54Z sur une
        # escalade fermee depuis 6 h 22.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_files={"workspace-y-2026-11-03T04-00-00.md": [
                self.message("2026-11-03T02:00:00.000Z",
                             content="[REPAIRED] tout est revenu")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_archived_escalation_still_rings(self):
        # Sens symetrique (cas du 03/11) : l'ESCALADE archivee quitte le vif
        # -- elle doit continuer a sonner, pas disparaitre en faux negatif.
        self.fake_store(
            {}, keys=["workspace-y"], structured={"y": []},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_files={"workspace-y-2026-11-03T04-00-00.md": [
                self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]})
        self.assertEqual(self.run_store_main(), 2)

    def test_archive_listing_failure_is_an_instrument_error(self):
        # « Je ne vois pas les archives » EST l'angle mort : jamais servi comme
        # « aucune archive » (exit 0 confiant) ni comme sonnerie aveugle.
        self.fake_store({}, keys=["workspace-y"], structured={"y": []},
                        archive_listing_raw="## pas du json")
        self.assertEqual(self.run_store_main(), 1)

    def test_ring_cancelled_on_partial_measure(self):
        # W3 (review #4655) : un --ring du alors qu'un instrument est illisible
        # ne part PAS — la fenêtre aveugle peut cacher le [REPAIRED] qui
        # fermerait l'escalade mesurée ; un faux réveil coûte une intervention
        # humaine. Exit 1, le cycle suivant re-sonnera sur une lecture complète.
        # Preuve : publish_ring JAMAIS appelé (l'annulation précède le transport).
        self.fake_store({}, keys=["workspace-y"], structured={"y": [
            self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]},
                        archive_listing_raw="## pas du json")
        rings = []
        original = cde.publish_ring
        cde.publish_ring = lambda *a, **k: rings.append(a) or True
        self.addCleanup(setattr, cde, "publish_ring", original)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring",
                             "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertEqual(rings, [])
        self.assertIn("ANNULEE", err.getvalue())

    def test_archive_file_failure_is_an_instrument_error(self):
        # Une archive de la fenetre ILLISIBLE n'est pas sautee en silence :
        # elle aurait pu porter le [REPAIRED] qui ferme l'escalade vivante.
        self.fake_store(
            {}, keys=["workspace-y"], structured={
                "y": [self.message("2026-11-03T00:30:00.000Z",
                                   tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_raw={"workspace-y-2026-11-03T04-00-00.md":
                         json.dumps({"success": False,
                                     "error": "fichier absent"})})
        self.assertEqual(self.run_store_main(), 1)

    def test_crossposted_declaration_counts_once(self):
        # crossPost (global + machine + workspace) : meme auteur, meme
        # horodatage -- UNE escalade, pas trois (mesure 11/11 : la sonnerie
        # comptait chaque echeance N fois).
        msg = self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])
        self.fake_store({}, keys=["global", "machine-m", "workspace-w"],
                        structured={"global": [msg], "m": [msg], "w": [msg]})
        self.assertEqual(self.run_store_main(), 2)
        entries, errors, keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW))
        self.assertEqual(errors, [])
        self.assertEqual(keys, ["global", "machine-m", "workspace-w"])
        escalations = cde.collect_escalations(entries, cde.parse_ts(NOW))
        self.assertEqual(len(escalations), 1, escalations)

    def test_old_archive_outside_window_is_not_read(self):
        # La fenetre (48 h par defaut) borne le cout : une archive d'un mois
        # n'est pas relue -- l'assertion porte sur les appels EMIS, la seule
        # preuve qu'elle n'a pas servie.
        self.fake_store(
            {}, keys=["workspace-y"], structured={"y": []},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md",
                            "workspace-y-2026-10-01T00-00-00.md"]},
            archive_files={"workspace-y-2026-10-01T00-00-00.md": [
                self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]})
        self.assertEqual(self.run_store_main(), 0)
        file_reads = [a["archiveFile"] for a in self.archive_reads
                      if a.get("archiveFile")]
        self.assertEqual(file_reads, ["workspace-y-2026-11-03T04-00-00.md"])

    def test_archive_window_zero_disables_archive_reads(self):
        self.fake_store({}, keys=["workspace-y"], structured={"y": []},
                        archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]})
        code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                         "--archive-window-hours", "0", "--env-file", ""])
        self.assertEqual(code, 0)
        self.assertEqual(self.archive_reads, [])

    def test_undated_archive_name_is_still_read(self):
        # Impossible de prouver qu'un nom sans horodatage est vieux : il est
        # lu (couverture conservatrice -- l'angle mort est l'archive non lue).
        self.fake_store(
            {}, keys=["workspace-y"], structured={"y": []},
            archives={"y": ["workspace-y-sans-date.md"]},
            archive_files={"workspace-y-sans-date.md": [
                self.message("2026-11-03T00:30:00.000Z", tags=["DEGRADED"])]})
        self.assertEqual(self.run_store_main(), 2)

    def test_archive_read_addresses_machine_dashboards_by_machine_id(self):
        # #4647 vaut pour les DEUX lecteurs : un read_archive machine sans
        # machineId servirait le dashboard machine de l'HOTE.
        self.fake_store({}, keys=["machine-m"], structured={},
                        archives={"m": ["machine-m-2026-11-03T04-00-00.md"]})
        self.run_store_main()
        machine_calls = [a for a in self.archive_reads
                         if a.get("type") == "machine"]
        # Listing PUIS fichier : deux appels, tous deux adresses par machineId.
        self.assertEqual([a.get("machineId") for a in machine_calls],
                         ["m", "m"])
        for call in machine_calls:
            self.assertNotIn("machine", call)

    # --- #4643 rouverte 14/11 : la fermeture sort de la fenetre AVANT
    # l'escalade (copie crossPostee), l'organe sonne une escalade fermee ------

    def test_closure_archived_before_the_window_still_closes(self):
        # Cas mesure par ai-01 le 14/11 : l'escalade de 02:35Z est crossPostee
        # sur global et sur le dashboard machine, sa fermeture de 06:32Z ne vit
        # que sur le workspace de la lane. La fenetre de 48 h s'applique aux
        # DEUX cotes : la fermeture archivee sort du champ avant la copie de
        # l'escalade, et l'organe classe `overdue` une escalade fermee depuis
        # deux jours. Temoin : sur l'organe sans seconde passe, ce test rend 2.
        self.fake_store(
            {}, keys=["global", "workspace-ws"],
            structured={"global": [], "ws": []},
            archives={"global": ["global-2026-11-03T04-00-00.md"],
                      "ws": ["workspace-ws-2026-10-31T04-00-00.md"]},
            archive_files={
                "global-2026-11-03T04-00-00.md": [
                    self.message("2026-10-30T00:30:00.000Z",
                                 tags=["DEGRADED"])],
                "workspace-ws-2026-10-31T04-00-00.md": [
                    self.message("2026-10-30T02:00:00.000Z",
                                 content="[REPAIRED] revenu")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_second_pass_does_not_resurrect_old_escalations(self):
        # La seconde passe ne retient que les FERMETURES : un [DEGRADED] hors
        # fenetre d'une AUTRE lane ne doit pas ressusciter comme echeance --
        # ce serait echanger un faux positif contre un deluge de faux positifs.
        self.fake_store(
            {}, keys=["global", "workspace-ws"],
            structured={"global": [], "ws": []},
            archives={"global": ["global-2026-11-03T04-00-00.md"],
                      "ws": ["workspace-ws-2026-10-31T04-00-00.md"]},
            archive_files={
                "global-2026-11-03T04-00-00.md": [
                    self.message("2026-10-30T00:30:00.000Z",
                                 tags=["DEGRADED"])],
                "workspace-ws-2026-10-31T04-00-00.md": [
                    self.message("2026-10-30T01:00:00.000Z", tags=["DEGRADED"],
                                 lane=("b", "ws")),
                    self.message("2026-10-30T02:00:00.000Z",
                                 content="[REPAIRED] revenu")]})
        self.assertEqual(self.run_store_main(), 0)

    def test_second_pass_budget_exhaustion_is_an_instrument_error(self):
        # Budget #4661 epuise avant la seconde passe : erreur d'instrument
        # (l'appelant sort en 1), JAMAIS la conclusion `overdue`. Preuve : la
        # fonction ne lit RIEN et rend l'erreur nommant le budget.
        entries = cde.parse_entries(self.entry(
            "2026-10-30T00:30:00.000Z", "a|ws", "[DEGRADED] store injoignable"))
        calls = []

        def call(*args, **kwargs):
            calls.append(args)
            return None

        closures, errors = cde.second_pass_old_closures(
            entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
            call, "u", "b", 1.0, archive_budget=self.exhausted_budget())
        self.assertEqual(closures, [])
        self.assertEqual(calls, [])
        self.assertTrue(any("budget" in error for error in errors), errors)

    def test_second_pass_is_silent_without_open_pre_window_escalation(self):
        # Aucune escalade ouverte anterieure a la fenetre : la passe ne lit
        # rien (pas de relance des archives anciennes pour rien).
        entries = cde.parse_entries(self.entry(
            "2026-11-02T00:30:00.000Z", "a|ws", "[DEGRADED] recent"))

        def call(*args, **kwargs):
            raise AssertionError("aucun appel d'archive attendu")

        closures, errors = cde.second_pass_old_closures(
            entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
            call, "u", "b", 1.0, archive_budget=cde.ArchivePassBudget(0, 0))
        self.assertEqual((closures, errors), ([], []))

    def _second_pass_rejecting(self, message):
        """Seconde passe sur UNE archive anterieure a la fenetre, que le
        serveur rejette avec `message` (forme exacte de handleReadArchive)."""
        entries = cde.parse_entries(self.entry(
            "2026-10-30T00:30:00.000Z", "a|ws", "[DEGRADED] store injoignable"))
        name = "workspace-ws-2026-10-31T04-00-00.md"

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True, "archives": [name]})}]}
            return {"content": [{"type": "text", "text": json.dumps({
                "success": False, "action": "read_archive",
                "key": "workspace-ws", "type": "workspace",
                "message": message.format(name=name)})}]}

        return cde.second_pass_old_closures(
            entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
            call, "u", "b", 1.0, archive_budget=cde.ArchivePassBudget(0, 0))

    def test_second_pass_names_an_unreadable_archive_as_unreadable(self):
        # #4981 : 88 des 103 erreurs du 28/11 venaient de la seconde passe,
        # libellees « enveloppe archive inexploitable » alors que le serveur
        # disait « illisible sur ce siège » (jsboige-mcp-servers#1983).
        closures, errors = self._second_pass_rejecting(
            "Archive '{name}' introuvable [fichier listé mais illisible sur "
            "ce siège : stat ok, lecture ENOENT — contenu non servi par le "
            "client de synchronisation, pas une absence]")
        self.assertEqual(closures, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ILLISIBLE sur le miroir du serveur", errors[0])
        self.assertIn("(seconde passe)", errors[0])
        self.assertIn("pas une absence", errors[0])
        self.assertNotIn("ABSENTE", errors[0])
        self.assertNotIn("inexploitable", errors[0])

    def test_second_pass_names_an_absent_archive_as_absent(self):
        closures, errors = self._second_pass_rejecting(
            "Archive '{name}' introuvable")
        self.assertEqual(closures, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ABSENTE du miroir du serveur", errors[0])
        self.assertIn("(seconde passe)", errors[0])
        self.assertNotIn("ILLISIBLE", errors[0])
        self.assertNotIn("inexploitable", errors[0])

    # --- #4981 (web1, 29/11) : « introuvable » portant une fenetre PG partielle
    #
    # `read_archive` sert depuis PG un lot qui manque au miroir ; il ne dit
    # « introuvable » que si PG ne tient pas le lot -- ou n'a pas repondu sur
    # CETTE lecture (archiveGapNote, dashboard.ts). Mesure web1 29/11 : exit 1
    # vers 01:18Z sur cette reponse, la meme archive servie par PG a 01:39Z,
    # passe complete au cycle suivant. L'organe ne relancait que sur un
    # transport MUET : reponse valide, classee « ABSENTE du miroir » sans
    # relance -- une lecture sur ~1 150 annulait la sonnerie.

    PG_NAME = "workspace-y-2026-11-03T04-00-00.md"
    PG_GAP_TIMEOUT_NOTE = (" [FENÊTRE PARTIELLE : le store PG n'a pas répondu "
                           "à temps — seuls les fichiers locaux sont listés]")
    PG_GAP_ERROR_NOTE = (" [FENÊTRE PARTIELLE : lecture PG en échec — seuls "
                         "les fichiers locaux sont listés]")
    PG_NOCAP_NOTE = (" [FENÊTRE LOCALE : ce siège n'a pas de capacité PG — "
                     "seuls ses fichiers locaux sont listés]")
    # ARCHIVE_UNREADABLE_NOTE (jsboige-mcp-servers#1983) — le serveur l'EMPILE
    # avec la note de fenetre, derriere la tete « introuvable ».
    PG_UNREADABLE_NOTE = (" [fichier listé mais illisible sur ce siège : stat "
                          "ok, lecture ENOENT — contenu non servi par le client "
                          "de synchronisation, pas une absence]")

    def archive_failure_reply(self, name, note="", key="workspace-y"):
        """Enveloppe d'echec EXACTE de handleReadArchive (branche ENOENT) :
        `success:false`, le motif dans `message`, jamais `isError`."""
        return json.dumps({
            "success": False, "action": "read_archive", "key": key,
            "type": "workspace",
            "message": f"Archive '{name}' introuvable{note}"})

    def archive_served_reply(self, key, messages):
        """Enveloppe servie depuis PG (readArchiveFromPg)."""
        return json.dumps({
            "success": True, "action": "read_archive", "key": key,
            "type": "workspace", "pgArchiveWindow": "complete",
            "archiveData": {"key": key, "archivedAt": "2026-11-03T04:00:00.001Z",
                            "messageCount": len(messages),
                            "messages": messages},
            "message": f"Archive lue depuis PG ({len(messages)} messages)"})

    def _archive_reply_sequence(self, name, replies):
        """Par-dessus un `fake_store` pose : les lectures DU fichier `name`
        rendent `replies` dans l'ordre (texte brut), la derniere ensuite.
        Rend le journal des lectures."""
        inner = cde._load_transport()
        reads = []

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if (arguments.get("action") == "read_archive"
                    and arguments.get("archiveFile") == name):
                reads.append(arguments["archiveFile"])
                index = min(len(reads), len(replies)) - 1
                return {"content": [{"type": "text", "text": replies[index]}]}
            return inner(arguments, url, bearer, timeout=timeout, client=client,
                         return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        return reads

    def _pg_gap_window(self, replies):
        """Fenetre avec UN dashboard vivant portant une escalade non fermee,
        dont l'archive se lit selon `replies`."""
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": [self.PG_NAME]})
        return self._archive_reply_sequence(self.PG_NAME, replies)

    def _window_errors(self):
        _entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW))
        return errors

    def test_window_pg_gap_is_retried_and_the_repaired_is_read(self):
        # La relance sert le lot depuis PG : le [REPAIRED] qu'il porte ferme
        # l'escalade vivante, la passe n'a plus d'erreur. Sans la relance
        # (organe d'avant), meme scenario -> exit 1.
        reads = self._pg_gap_window([
            self.archive_failure_reply(self.PG_NAME, self.PG_GAP_TIMEOUT_NOTE),
            self.archive_served_reply("workspace-y", [self.message(
                "2026-11-03T01:00:00.000Z", content="[REPAIRED] revenu")])])
        self.assertEqual(self.run_store_main(), 0)
        self.assertEqual(len(reads), 2, reads)

    def test_window_persistent_pg_gap_is_named_unproven_never_absent(self):
        reply = self.archive_failure_reply(self.PG_NAME, self.PG_GAP_ERROR_NOTE)
        reads = self._pg_gap_window([reply])
        # Verdict inchange : une fenetre non lue reste une lecture partielle.
        self.assertEqual(self.run_store_main(), 1)
        self.assertEqual(len(reads), 2, reads)  # bornee : UNE relance
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("archive NON LUE", errors[0])
        self.assertIn("fenetre PG partielle", errors[0])
        self.assertIn("relance bornee : sans succes", errors[0])
        self.assertIn(self.PG_NAME, errors[0])
        self.assertIn("mesure partielle", errors[0])
        # Jamais la classe c.458 : l'absence n'a pas ete etablie.
        self.assertNotIn("ABSENTE", errors[0])
        self.assertNotIn("transport non en cause", errors[0])

    def test_window_retry_verdict_wins_once_pg_answers(self):
        # La relance dit « introuvable » SANS la note : PG a repondu et ne
        # tient pas le lot -- le second essai a etabli l'absence (c.458).
        reads = self._pg_gap_window([
            self.archive_failure_reply(self.PG_NAME, self.PG_GAP_TIMEOUT_NOTE),
            self.archive_failure_reply(self.PG_NAME)])
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ABSENTE du miroir du serveur", errors[0])
        self.assertNotIn("NON LUE", errors[0])
        self.assertEqual(len(reads), 2, reads)

    def test_window_plain_absence_is_not_retried(self):
        # Deterministe (PG a repondu : pas de lot) — aucune relance, le
        # classement c.458 et son unique lecture sont conserves.
        reads = self._pg_gap_window(
            [self.archive_failure_reply(self.PG_NAME)])
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ABSENTE du miroir du serveur", errors[0])
        self.assertEqual(len(reads), 1, reads)

    def test_window_pg_gap_without_pg_capacity_is_not_retried(self):
        # « FENÊTRE LOCALE » : le siege n'a pas de capacite PG, relancer ne
        # peut rien changer — pas une cause transitoire.
        reads = self._pg_gap_window(
            [self.archive_failure_reply(self.PG_NAME, self.PG_NOCAP_NOTE)])
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ABSENTE du miroir du serveur", errors[0])
        self.assertNotIn("NON LUE", errors[0])
        self.assertEqual(len(reads), 1, reads)

    def test_window_plain_unreadable_is_not_retried(self):
        # Classe ILLISIBLE sans silence de PG (verdict ai-01 28/11 : le client de
        # synchronisation du serveur ne sert pas le contenu, deterministe) — une
        # seule lecture, libelle d'ai-01 conserve.
        reads = self._pg_gap_window([
            self.archive_failure_reply(self.PG_NAME, self.PG_UNREADABLE_NOTE)])
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ILLISIBLE sur le miroir du serveur", errors[0])
        self.assertNotIn("ABSENTE", errors[0])
        self.assertEqual(len(reads), 1, reads)

    def test_window_unreadable_with_pg_gap_is_retried(self):
        # Le serveur garde la tete « introuvable » et EMPILE les notes : la
        # classe ILLISIBLE portant une fenetre PG partielle est donc relancee
        # elle aussi (PG a pu se taire sur CETTE lecture) ; servie -> lue.
        reads = self._pg_gap_window([
            self.archive_failure_reply(
                self.PG_NAME,
                self.PG_UNREADABLE_NOTE + self.PG_GAP_TIMEOUT_NOTE),
            self.archive_served_reply("workspace-y", [self.message(
                "2026-11-03T01:00:00.000Z", content="[REPAIRED] revenu")])])
        self.assertEqual(self.run_store_main(), 0)
        self.assertEqual(len(reads), 2, reads)

    def test_window_unreadable_with_pg_gap_stays_unreadable(self):
        # Encore en echec : classe ILLISIBLE conservee (le fichier present prime
        # sur le silence de PG), verdict inchange.
        reply = self.archive_failure_reply(
            self.PG_NAME, self.PG_UNREADABLE_NOTE + self.PG_GAP_ERROR_NOTE)
        reads = self._pg_gap_window([reply])
        self.assertEqual(self.run_store_main(), 1)
        self.assertEqual(len(reads), 2, reads)
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("ILLISIBLE sur le miroir du serveur", errors[0])
        self.assertNotIn("ABSENTE", errors[0])
        self.assertNotIn("NON LUE", errors[0])

    def test_pg_gap_retry_is_not_attempted_once_the_budget_is_spent(self):
        calls = []

        def call(*args, **kwargs):
            calls.append(args)
            return None

        text = self.archive_failure_reply(
            "a.md", self.PG_GAP_TIMEOUT_NOTE)
        served, note = cde.archive_text_after_pg_gap_retry(
            call, "workspace-y", "a.md", text, "u", "b", 1.0,
            budget=self.exhausted_budget())
        self.assertEqual((served, calls), (text, []))
        self.assertEqual(note, "non tentee : budget d'archives epuise")

    def test_pg_gap_signature_survives_a_console_without_accents(self):
        # La note du serveur porte un E circonflexe ; une sortie console cp1252
        # le perd (mesure web1 29/11 : « FENETRE PARTIELLE » dans le journal).
        transient = cde.archive_pg_gap_is_transient
        self.assertTrue(transient(
            "Archive 'a.md' introuvable" + self.PG_GAP_TIMEOUT_NOTE))
        self.assertTrue(transient(
            "Archive 'a.md' introuvable [FENETRE PARTIELLE : le store PG n'a "
            "pas repondu a temps]"))
        self.assertFalse(transient("Archive 'a.md' introuvable"))
        self.assertFalse(transient(
            "Archive 'a.md' introuvable" + self.PG_NOCAP_NOTE))
        self.assertFalse(transient(
            "Archive 'a.md' introuvable [FENETRE LOCALE : pas de capacite PG]"))

    def _second_pass_pg_gap(self, replies):
        """Seconde passe sur UNE archive anterieure a la fenetre, dont les
        lectures rendent `replies` dans l'ordre."""
        entries = cde.parse_entries(self.entry(
            "2026-10-30T00:30:00.000Z", "a|ws", "[DEGRADED] store injoignable"))
        name = "workspace-ws-2026-10-31T04-00-00.md"
        reads = []

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True, "archives": [name]})}]}
            reads.append(arguments["archiveFile"])
            index = min(len(reads), len(replies)) - 1
            return {"content": [{"type": "text", "text": replies[index]}]}

        closures, errors = cde.second_pass_old_closures(
            entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
            call, "u", "b", 1.0, archive_budget=cde.ArchivePassBudget(0, 0))
        return closures, errors, reads

    def test_second_pass_pg_gap_is_retried_and_the_closure_read(self):
        name = "workspace-ws-2026-10-31T04-00-00.md"
        closures, errors, reads = self._second_pass_pg_gap([
            self.archive_failure_reply(name, self.PG_GAP_TIMEOUT_NOTE,
                                       key="workspace-ws"),
            self.archive_served_reply("workspace-ws", [self.message(
                "2026-10-30T02:00:00.000Z", content="[REPAIRED] revenu")])])
        self.assertEqual(errors, [], errors)
        self.assertEqual(len(closures), 1, closures)
        self.assertEqual(len(reads), 2, reads)

    def test_second_pass_persistent_pg_gap_is_named_unproven_never_absent(self):
        name = "workspace-ws-2026-10-31T04-00-00.md"
        closures, errors, reads = self._second_pass_pg_gap([
            self.archive_failure_reply(name, self.PG_GAP_ERROR_NOTE,
                                       key="workspace-ws")])
        self.assertEqual(closures, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("archive NON LUE (seconde passe)", errors[0])
        self.assertIn("relance bornee : sans succes", errors[0])
        self.assertNotIn("ABSENTE", errors[0])
        self.assertEqual(len(reads), 2, reads)

    # --- #4981 (web1, constat 2 du 29/11) : en seconde passe, une coque qui
    # porte la note « FENÊTRE PARTIELLE » n'est pas une coque etablie.
    #
    # Le serveur ne colle la note a « frontmatter manquant » que s'il a cherche
    # le lot dans PG et que PG s'est tu sur CETTE lecture (dashboard.ts,
    # ArchiveHuskError + archiveGapNote). Le WARN « coque vide, rien a lire »
    # rendait un verdict confiant sur une lecture non faite : relance une fois,
    # puis mesure partielle. Une coque SANS note reste le WARN d'avant.

    HUSK_TEXT = ("Error: Format archive invalide: frontmatter manquant dans "
                 "G:\Mon Drive\RooSync\dashboards\archives\\"
                 "workspace-ws-2026-10-31T04-00-00.md")

    def _second_pass_reads(self, replies):
        """Seconde passe sur UNE archive anterieure a la fenetre ; la n-ieme
        lecture du fichier rend `replies[n]` (la derniere ensuite) :
        ("rejet", texte) = rejet isError (le transport rend une str),
        ("texte", texte) = enveloppe JSON servie."""
        entries = cde.parse_entries(self.entry(
            "2026-10-30T00:30:00.000Z", "a|ws", "[DEGRADED] store injoignable"))
        name = "workspace-ws-2026-10-31T04-00-00.md"
        reads = []

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True, "archives": [name]})}]}
            reads.append(arguments["archiveFile"])
            kind, text = replies[min(len(reads), len(replies)) - 1]
            if kind == "rejet":
                return text
            return {"content": [{"type": "text", "text": text}]}

        with contextlib.redirect_stderr(io.StringIO()) as err:
            closures, errors = cde.second_pass_old_closures(
                entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
                call, "u", "b", 1.0,
                archive_budget=cde.ArchivePassBudget(0, 0))
        return closures, errors, reads, err.getvalue()

    def test_second_pass_husk_with_pg_gap_is_retried_and_the_closure_read(self):
        closures, errors, reads, _err = self._second_pass_reads([
            ("rejet", self.HUSK_TEXT + self.PG_GAP_TIMEOUT_NOTE),
            ("texte", self.archive_served_reply("workspace-ws", [self.message(
                "2026-10-30T02:00:00.000Z", content="[REPAIRED] revenu")]))])
        self.assertEqual(errors, [], errors)
        self.assertEqual(len(closures), 1, closures)
        self.assertEqual(len(reads), 2, reads)

    def test_second_pass_persistent_husk_with_pg_gap_is_a_partial_measure(self):
        closures, errors, reads, err = self._second_pass_reads([
            ("rejet", self.HUSK_TEXT + self.PG_GAP_ERROR_NOTE)])
        self.assertEqual(closures, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("coque NON ETABLIE (seconde passe)", errors[0])
        self.assertIn("relance bornee : sans succes", errors[0])
        self.assertIn("mesure partielle", errors[0])
        # constat 3 : la note du serveur reste lisible dans le libelle.
        self.assertIn("lecture PG en échec", errors[0])
        self.assertNotIn("non bloquant", err)
        self.assertEqual(len(reads), 2, reads)

    def test_second_pass_husk_without_note_after_retry_is_established(self):
        # La relance tranche : PG a repondu et ne tient pas le lot -> coque
        # etablie, le WARN non bloquant d'avant.
        closures, errors, reads, err = self._second_pass_reads([
            ("rejet", self.HUSK_TEXT + self.PG_GAP_TIMEOUT_NOTE),
            ("rejet", self.HUSK_TEXT)])
        self.assertEqual((closures, errors), ([], []))
        self.assertIn("non bloquant", err)
        self.assertEqual(len(reads), 2, reads)

    def test_second_pass_envelope_husk_with_pg_gap_is_a_partial_measure(self):
        # Couche JSON : enveloppe success:false (rejet non-isError).
        envelope = json.dumps({
            "success": False,
            "error": self.HUSK_TEXT + self.PG_GAP_TIMEOUT_NOTE})
        closures, errors, reads, err = self._second_pass_reads([
            ("texte", envelope)])
        self.assertEqual(closures, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("coque NON ETABLIE (seconde passe)", errors[0])
        self.assertIn("relance bornee : sans succes", errors[0])
        self.assertNotIn("non bloquant", err)
        self.assertEqual(len(reads), 2, reads)

    def test_second_pass_plain_husk_is_still_a_warning_without_retry(self):
        closures, errors, reads, err = self._second_pass_reads([
            ("rejet", self.HUSK_TEXT)])
        self.assertEqual((closures, errors), ([], []))
        self.assertIn("non bloquant", err)
        self.assertEqual(len(reads), 1, reads)

    # --- #4981 (web1, constat 3 du 29/11) : les notes du serveur arrivent en
    # QUEUE du message ; `detail[:120]` les coupait et le libelle ILLISIBLE
    # taisait un silence de PG. Verdict inchange, libelle exact.

    def test_unreadable_label_names_the_pg_silence(self):
        detail = ("enveloppe archive en echec (Archive "
                  "'workspace-ws-2026-10-31T04-00-00.md' introuvable"
                  + self.PG_UNREADABLE_NOTE + self.PG_GAP_TIMEOUT_NOTE + ")")
        label = cde.archive_window_unreadable_error(
            "workspace-ws", "workspace-ws-2026-10-31T04-00-00.md", detail,
            second_pass=True)
        self.assertIn("ILLISIBLE", label)
        self.assertIn("n'a pas répondu à temps", label)
        self.assertIn("PG s'est tu aussi", label)

    def test_unreadable_label_without_pg_note_does_not_name_pg(self):
        detail = ("enveloppe archive en echec (Archive 'a.md' introuvable"
                  + self.PG_UNREADABLE_NOTE + ")")
        label = cde.archive_window_unreadable_error("workspace-ws", "a.md",
                                                    detail)
        self.assertIn("ILLISIBLE", label)
        self.assertNotIn("PG s'est tu", label)

    def test_detail_excerpt_keeps_the_notes_beyond_the_head(self):
        excerpt = cde.archive_detail_excerpt("x" * 300 + self.PG_GAP_TIMEOUT_NOTE)
        self.assertTrue(excerpt.startswith("x" * 120), excerpt)
        self.assertNotIn("x" * 121, excerpt)
        self.assertIn("[...]", excerpt)
        self.assertIn("FENÊTRE PARTIELLE", excerpt)
        # Sans note : la tete seule, comme avant.
        self.assertEqual(cde.archive_detail_excerpt("y" * 300), "y" * 120)
        short = "Archive 'a.md' introuvable" + self.PG_GAP_ERROR_NOTE
        self.assertEqual(cde.archive_detail_excerpt(short), short)

    # --- #4981 (po-2024, 30/11) : le LISTING a fenetre PG partielle
    #
    # La lecture relancait sa fenetre (#5004) ; le listing non. Un listing
    # rendu `pgArchiveWindow: timeout|error` ne nomme que les fichiers locaux
    # (archiveGapNote, dashboard.ts) : les lots servis par PG manquent a la
    # fenetre, et la passe se disait COMPLETE (web1, constat 1 du 29/11) --
    # un [REPAIRED] dans un lot non liste etait perdu, l'escalade fermee
    # restait « overdue ».

    PG_NAME_B = "workspace-y-2026-11-03T05-00-00.md"

    def archive_listing_reply(self, names, window=None, key="workspace-y"):
        """Enveloppe EXACTE du listing de handleReadArchive : `success:true`,
        `archives`, et `pgArchiveWindow` quand PG a repondu."""
        payload = {"success": True, "action": "read_archive", "key": key,
                   "type": "workspace", "archives": list(names),
                   "message": f"{len(names)} archive(s) trouvee(s)"}
        if window is not None:
            payload["pgArchiveWindow"] = window
        return json.dumps(payload)

    def _archive_listing_sequence(self, replies):
        """Par-dessus un `fake_store` pose : chaque LISTING d'archives rend
        `replies` dans l'ordre (texte brut), la derniere ensuite. Rend le
        journal des listings."""
        inner = cde._load_transport()
        listings = []

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if (arguments.get("action") == "read_archive"
                    and "archiveFile" not in arguments):
                listings.append(arguments)
                index = min(len(listings), len(replies)) - 1
                return {"content": [{"type": "text", "text": replies[index]}]}
            return inner(arguments, url, bearer, timeout=timeout, client=client,
                         return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        return listings

    def _listing_gap_window(self, replies):
        """Fenetre avec UN dashboard vivant portant une escalade non fermee.
        Le lot PG-only (sans fichier local) porte son [REPAIRED] ; le listing
        rend `replies`."""
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": [self.PG_NAME, self.PG_NAME_B]},
            archive_files={self.PG_NAME_B: [self.message(
                "2026-11-03T01:00:00.000Z", content="[REPAIRED] revenu")]})
        return self._archive_listing_sequence(replies)

    def test_window_listing_pg_gap_is_retried_and_the_pg_only_lot_read(self):
        # Premier listing : PG muet, fichier local seul. Relance : fenetre
        # complete, le lot servi par PG est nomme — son [REPAIRED] ferme
        # l'escalade vivante, la passe n'a plus d'erreur.
        listings = self._listing_gap_window([
            self.archive_listing_reply([self.PG_NAME], "timeout"),
            self.archive_listing_reply([self.PG_NAME, self.PG_NAME_B],
                                       "complete")])
        self.assertEqual(self.run_store_main(), 0)
        self.assertEqual(len(listings), 2, listings)
        self.assertEqual(self._window_errors(), [])

    def test_window_persistent_listing_pg_gap_is_a_partial_measure(self):
        # PG muet aux deux listings : le lot servi par PG n'est jamais nomme.
        # La passe lit ce qui est liste mais se declare PARTIELLE (exit 1).
        # Sans la garde, meme scenario -> exit 2 « overdue » : une escalade
        # fermee sonnee sur une fenetre aveugle, dite complete.
        listings = self._listing_gap_window(
            [self.archive_listing_reply([self.PG_NAME], "error")])
        self.assertEqual(self.run_store_main(), 1)
        self.assertEqual(len(listings), 2, listings)  # bornee : UNE relance
        errors = self._window_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("listing des archives a fenetre PG partielle", errors[0])
        self.assertIn("toujours partielle apres relance bornee", errors[0])
        self.assertIn("mesure partielle", errors[0])
        self.assertNotIn("(seconde passe)", errors[0])

    def test_window_listing_without_pg_capacity_is_not_retried(self):
        # « FENÊTRE LOCALE » : siege sans capacite PG, deterministe — ni
        # relance ni erreur : le classement d'avant la garde est conserve.
        listings = self._listing_gap_window(
            [self.archive_listing_reply([self.PG_NAME], "no-url")])
        self.assertEqual(self.run_store_main(), 2)
        self.assertEqual(len(listings), 1, listings)

    def test_window_listing_without_window_declaration_is_not_retried(self):
        # Serveur qui ne declare pas `pgArchiveWindow` : indistinguable d'une
        # fenetre complete — une seule lecture, aucun geste.
        listings = self._listing_gap_window(
            [self.archive_listing_reply([self.PG_NAME])])
        self.assertEqual(self.run_store_main(), 2)
        self.assertEqual(len(listings), 1, listings)

    def test_listing_gap_retry_is_not_attempted_once_the_budget_is_spent(self):
        # #4951 : le budget est demande AVANT la relance — une passe a bout de
        # budget s'arrete de toute facon, un listing de plus n'achete rien.
        calls = []

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            calls.append(arguments)
            return {"content": [{"type": "text", "text": self.archive_listing_reply(
                [self.PG_NAME], "timeout")}]}

        listing = call(cde.read_archive_arguments_for_key("workspace-y"), "u", "b", 1.0)
        names, note = cde.archive_listing_after_pg_gap_retry(
            call, "workspace-y", listing, "u", "b", 1.0,
            budget=self.exhausted_budget())
        self.assertEqual((names, calls[1:]), ([self.PG_NAME], []))
        self.assertEqual(note, "relance non tentee : budget d'archives epuise")

    def _second_pass_listing_pg_gap(self, listings):
        """Seconde passe sur UNE escalade anterieure a la fenetre, dont les
        LISTINGS rendent `listings` dans l'ordre ; l'archive nommee porte la
        fermeture."""
        entries = cde.parse_entries(self.entry(
            "2026-10-30T00:30:00.000Z", "a|ws", "[DEGRADED] store injoignable"))
        name = "workspace-ws-2026-10-31T04-00-00.md"
        served = []

        def call(arguments, url, bearer, timeout=10.0, **kwargs):
            if "archiveFile" not in arguments:
                served.append("listing")
                index = min(sum(1 for s in served if s == "listing"),
                            len(listings)) - 1
                return {"content": [{"type": "text", "text": listings[index]}]}
            return {"content": [{"type": "text", "text": json.dumps({
                "success": True, "action": "read_archive", "key": "workspace-ws",
                "archiveData": {"key": "workspace-ws",
                                "archivedAt": "2026-10-31T04:00:00.001Z",
                                "messageCount": 1, "messages": [self.message(
                                    "2026-10-30T02:00:00.000Z", lane=("a", "ws"),
                                    content="[REPAIRED] revenu")]}})}]}

        closures, errors = cde.second_pass_old_closures(
            entries, ["workspace-ws"], cde.parse_ts("2026-11-01T09:00:00Z"),
            call, "u", "b", 1.0, archive_budget=cde.ArchivePassBudget(0, 0))
        return closures, errors, served

    def test_second_pass_listing_pg_gap_is_retried_and_the_closure_read(self):
        name = "workspace-ws-2026-10-31T04-00-00.md"
        closures, errors, served = self._second_pass_listing_pg_gap([
            self.archive_listing_reply([], "timeout", key="workspace-ws"),
            self.archive_listing_reply([name], "complete", key="workspace-ws")])
        self.assertEqual(errors, [], errors)
        self.assertEqual(len(closures), 1, closures)
        self.assertEqual(served.count("listing"), 2, served)

    def test_second_pass_persistent_listing_pg_gap_is_a_partial_measure(self):
        closures, errors, served = self._second_pass_listing_pg_gap(
            [self.archive_listing_reply([], "error", key="workspace-ws")])
        self.assertEqual(closures, [])
        self.assertEqual(served.count("listing"), 2, served)  # UNE relance
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("listing des archives a fenetre PG partielle", errors[0])
        self.assertIn("(seconde passe)", errors[0])
        self.assertIn("mesure partielle", errors[0])

    def test_lane_workspace_path_resolves_to_its_leaf(self):
        # Le champ workspace d'une lane est tantot un nom, tantot un chemin.
        self.assertEqual(
            cde.lane_workspace_keys("m|d:/dev/roo-extensions",
                                    ["workspace-roo-extensions"]),
            ["workspace-roo-extensions"])
        self.assertEqual(
            cde.lane_workspace_keys("m|CoursIA", ["workspace-coursia"]),
            ["workspace-coursia"])
        self.assertEqual(cde.lane_workspace_keys("sans-separateur", ["x"]), [])

    # --- #4643 (dispatch ai-01 12/11) : budget, coques vides, denominateur --

    # --- #4951 : le budget d'archives mesure le TEMPS IMMOBILISE ------------

    def _timed_store(self, names, sleep_s=0.02, muted_names=()):
        """Transport store minimal : chaque lecture d'archive DORT `sleep_s`.

        C'est la DUREE de la passe que ces tests mesurent, pas son resultat —
        `fake_store` ne dort pas, il ne peut donc pas distinguer un budget
        mural d'un budget de temps immobile. Rend le journal des lectures.
        """
        calls = {"files": []}

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                payload = {"success": True, "action": "read",
                           "data": {"intercom": {"messages": [
                               self.message("2026-11-03T08:00:00.000Z",
                                            content="[DONE] cycle normal")]}}}
                return {"content": [{"type": "text",
                                     "text": json.dumps(payload)}]}
            name = arguments.get("archiveFile")
            if name is None:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True, "action": "read_archive", "key": "x",
                     "archives": names})}]}
            time.sleep(sleep_s)
            calls["files"].append(name)
            if name in muted_names:
                return None
            return {"content": [{"type": "text", "text": json.dumps({
                "success": True, "action": "read_archive",
                "archiveData": {"key": "x", "messages": []}})}]}

        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        return calls

    def test_healthy_slow_archive_pass_skips_nothing(self):
        # #4951 critere 1. Mesure motivante : 765 lectures, p50 1141 ms,
        # p95 1844 ms sur po-2026:CoursIA-3 le 27/11 — une passe SAINE prend
        # 873 s et depassait le budget mural de 900 s en fin de course. Transpose
        # ici : 4 lectures de 20 ms avec un budget de 10 ms. Tueur : sur le code
        # d'avant #4951 (budget mural), la 1re lecture consomme le budget et les
        # 3 suivantes sont sautees -> `errors` non vide. Apres, une lecture qui
        # rend du contenu ne consomme RIEN : les 4 sont lues, zero erreur.
        names = [f"workspace-x-2026-11-03T04-0{i}-00.md" for i in range(4)]
        calls = self._timed_store(names)
        _entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW), window_hours=8.0,
            archive_window_hours=48.0, archive_time_budget=0.01,
            archive_hard_ceiling=0)
        self.assertEqual(errors, [], errors)
        self.assertEqual(calls["files"], names)

    def test_muted_archive_reads_still_hit_the_budget(self):
        # #4951 critere 2 / #4661 : la passe BLOQUEE reste bornee. 68 timeouts
        # read_archive de 10 s sequentiels sur un G: gele (929 s) sont
        # transposes en lectures muettes de 20 ms (+ relance). Le temps immobile
        # epuise le budget, les archives restantes sont sautees, la fenetre est
        # declaree partiellement aveugle — erreur d'instrument, jamais un
        # verdict confiant sur une mesure partielle.
        names = [f"workspace-x-2026-11-03T04-0{i}-00.md" for i in range(6)]
        calls = self._timed_store(names, muted_names=names)
        # #4958 : la pause de la 2e relance (30 s) est annulee ici ; la 3e
        # tentative reste jouee — elle est temoignee juste apres.
        pause_patch = mock.patch.object(cde, "STORE_SECOND_RETRY_PAUSE_S", 0.0)
        pause_patch.start()
        self.addCleanup(pause_patch.stop)
        _entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW), window_hours=8.0,
            archive_window_hours=48.0, archive_time_budget=0.01,
            archive_hard_ceiling=0)
        self.assertTrue(any("budget d'archives" in err for err in errors),
                        errors)
        # Lectures LOGIQUES, pas appels physiques : depuis #4958 une lecture
        # muette vaut 3 appels (essai, relance, 2e relance). Comparer les
        # appels au nombre d'archives ne dit plus rien (mesure po-2024).
        logical = set(calls["files"])
        self.assertLess(len(logical), len(names), calls["files"])
        self.assertEqual(len(calls["files"]), 3 * len(logical), calls["files"])

    def test_second_spaced_retry_is_charged_to_the_archive_stall(self):
        # #4951 x #4958 (mesure po-2024 sur l'arbre fusionne des deux PR) : la
        # 2e relance fait partie de la lecture logique muette — pause et essai
        # compris. Sans cette charge, une lecture muette de bout en bout
        # immobilisait ~95 s muraux dont ~55 s seuls comptes. Horloge PILOTEE
        # (comme `twice_muted_store`) : chaque essai muet « dure » 10 s, la
        # pause vaut sa constante — UNE lecture logique immobilise donc
        # 10 + 10 + PAUSE + 10 s. Budget 40 s : il tient les deux premiers
        # essais (20 s), pas la lecture entiere (60 s).
        names = [f"workspace-x-2026-11-03T04-0{i}-00.md" for i in range(2)]
        reads = []
        real_monotonic = cde.time.monotonic
        clock = {"extra": 0.0}

        def monotonic():
            return real_monotonic() + clock["extra"]

        def sleep(seconds):
            clock["extra"] += seconds

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                payload = {"success": True, "action": "read",
                           "data": {"intercom": {"messages": [
                               self.message("2026-11-03T08:00:00.000Z",
                                            content="[DONE] cycle normal")]}}}
                return {"content": [{"type": "text",
                                     "text": json.dumps(payload)}]}
            name = arguments.get("archiveFile")
            if name is None:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True, "action": "read_archive", "key": "x",
                     "archives": names})}]}
            reads.append(name)
            cde.time.sleep(10.0)  # essai muet : 10 s sur l'horloge pilotee
            return None

        created = []
        real_budget = cde.ArchivePassBudget

        class RecordingBudget(real_budget):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created.append(self)

        clock_patch = mock.patch.object(cde, "time", mock.Mock(
            wraps=cde.time, monotonic=monotonic, sleep=sleep))
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        budget_patch = mock.patch.object(
            cde, "ArchivePassBudget", RecordingBudget)
        budget_patch.start()
        self.addCleanup(budget_patch.stop)
        original = cde._load_transport
        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", original)
        _entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW), window_hours=8.0,
            archive_window_hours=48.0, archive_time_budget=40.0,
            archive_hard_ceiling=0)
        self.assertEqual(len(created), 1)
        self.assertAlmostEqual(created[0].stalled_s, 60.0, delta=1.0)
        # La lecture ENTIERE (60 s) depasse le budget : la 2e archive est
        # sautee et l'erreur d'instrument le dit.
        self.assertEqual(sorted(set(reads)), [names[0]], reads)
        self.assertEqual(len(reads), 3, reads)  # essai + relance + 2e relance
        self.assertTrue(any("budget d'archives" in err for err in errors),
                        errors)

    def test_hard_ceiling_terminates_a_slow_but_progressing_pass(self):
        # Le plafond mural est le dernier recours : une passe qui PROGRESSE
        # (aucun temps immobile a opposer) mais dont chaque lecture est lente
        # finit quand meme. Il ne doit jamais juger une passe lente — son defaut
        # est large (3600 s, 2,6x le pire cas mesure au p95 partout) — mais il
        # est le seul frein quand le budget de temps immobile est desactive.
        names = [f"workspace-x-2026-11-03T04-0{i}-00.md" for i in range(6)]
        calls = self._timed_store(names)
        _entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW), window_hours=8.0,
            archive_window_hours=48.0, archive_time_budget=0,
            archive_hard_ceiling=0.01)
        self.assertTrue(any("plafond mural" in err for err in errors), errors)
        self.assertLess(len(calls["files"]), len(names), calls["files"])

    def test_default_archive_budget_covers_measured_healthy_pass(self):
        # Item 1 du dispatch #4643 : 120 s epuisait le budget au bout de 3 min
        # d'une passe SAINE ; une passe complete mesuree prend 669 s. Depuis
        # #4951 le budget ne mesure plus que le TEMPS IMMOBILISE, qui est
        # exactement ce que #4661 a mesure (68 timeouts x 10 s = 680 s) : le
        # defaut doit toujours le couvrir, sinon la passe bloquee n'est plus
        # bornee au bon endroit.
        self.assertGreaterEqual(cde.DEFAULT_ARCHIVE_TIME_BUDGET_S, 669.0)
        # Et le plafond mural doit couvrir le pire cas mesure d'une passe saine
        # sur siege distant quand TOUTES les lectures tombent au p95 (765 x
        # 1844 ms = 1411 s), sinon il rejouerait #4951 sous un autre nom.
        self.assertGreaterEqual(cde.DEFAULT_ARCHIVE_HARD_CEILING_S, 2 * 1411.0)

    def test_fresh_archive_husk_rejection_is_a_partial_measure(self):
        # #4796 (incident po-2024 16/11 16:22Z) : l'archive fraiche de 16:16Z
        # (18 messages, dont le [REPAIRED] 12:31Z) rejetee « frontmatter
        # manquant » etait exemptee comme coque vide — le run rendait exit 2
        # (sonnerie fantome) sur une mesure privee de la fermeture. Depuis un
        # siege, le vide ne prouve pas la coque (placeholder DriveFS encore
        # vide) : lecture partielle, comme un dashboard illisible — exit 1,
        # erreur nommant le fichier. Tueur : sur le code d'avant #4796, ce
        # test rend 2.
        husk_text = ("Error: Format archive invalide: frontmatter manquant "
                     "dans G:\\Mon Drive\\RooSync\\dashboards\\archives\\"
                     "workspace-y-2026-11-03T04-00-00.md")
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_rejected={"workspace-y-2026-11-03T04-00-00.md": husk_text})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("mesure partielle", err.getvalue())
        self.assertIn("workspace-y-2026-11-03T04-00-00.md", err.getvalue())
        # Le rejet deterministe ne se relance pas : une seule lecture.
        file_reads = [a for a in self.archive_reads if a.get("archiveFile")]
        self.assertEqual(len(file_reads), 1)

    def test_fresh_archive_husk_envelope_failure_is_a_partial_measure(self):
        # #4796, couche JSON : une enveloppe en echec (success: false, rejet
        # non-isError) portant la signature husk suit le meme contrat que la
        # couche transport — lecture partielle dans la fenetre, jamais le
        # WARN d'avant qui rendait un verdict confiant (exit 2) sur le reste.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_raw={"workspace-y-2026-11-03T04-00-00.md": json.dumps({
                "success": False,
                "error": "Format archive invalide: frontmatter manquant dans "
                         "G:\\Mon Drive\\...\\workspace-y-2026-11-03T04-00-00.md"})})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("mesure partielle", err.getvalue())

    def test_out_of_window_husk_is_still_not_an_instrument_error(self):
        # #4643 -> #4796 : l'exemption coque ne survit que HORS fenetre
        # (seconde passe, archives anterieures a la coupure) — la une coque
        # ne peut plus masquer une fermeture de la fenetre lue. WARN non
        # bloquant, verdict selon le reste : l'escalade vivante non fermee
        # reste due (exit 2). AUCUNE relance (le rejet est deterministe,
        # 7 ms mesures post-gel, c.6823202164).
        husk_text = ("Error: Format archive invalide: frontmatter manquant "
                     "dans G:\\Mon Drive\\RooSync\\dashboards\\archives\\"
                     "workspace-ws-2026-10-31T04-00-00.md")
        self.fake_store(
            {}, keys=["workspace-ws"],
            structured={"ws": [self.message("2026-10-30T00:30:00.000Z",
                                            tags=["DEGRADED"])]},
            archives={"ws": ["workspace-ws-2026-10-31T04-00-00.md"]},
            archive_rejected={"workspace-ws-2026-10-31T04-00-00.md": husk_text})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 2)
        self.assertIn("coque", err.getvalue())
        # Un rejet isError ne se relance PAS : une seule lecture de FICHIER
        # (self.archive_reads inclut aussi les appels de listing).
        file_reads = [a for a in self.archive_reads if a.get("archiveFile")]
        self.assertEqual(len(file_reads), 1)

    def test_out_of_window_fallback_archive_husk_warns_not_exit_one(self):
        # #4804 : la famille `-fallback.md` (dashboard.ts l.6777/l.6864,
        # 38 archives en 14 jours, census c.5852733240) ne se datait pas —
        # une `-fallback` rejetee « frontmatter manquant » restait « de la
        # fenetre » A VIE (exit 1 a chaque passage ; mesure po-2024 :
        # global-2026-11-07T16-06-11-fallback.md, 9 jours, etiquetee « de
        # la fenetre »). Datee, une `-fallback` hors fenetre suit la
        # seconde passe : WARN coque non bloquant, verdict selon le reste
        # (exit 2 sur l'escalade vivante non fermee). Tueur : sur
        # b5e77f4d, ce test rend 1.
        husk_text = ("Error: Format archive invalide: frontmatter manquant "
                     "dans G:\\Mon Drive\\RooSync\\dashboards\\archives\\"
                     "workspace-ws-2026-10-31T04-00-00-fallback.md")
        self.fake_store(
            {}, keys=["workspace-ws"],
            structured={"ws": [self.message("2026-10-30T00:30:00.000Z",
                                            tags=["DEGRADED"])]},
            archives={"ws": ["workspace-ws-2026-10-31T04-00-00-fallback.md"]},
            archive_rejected={
                "workspace-ws-2026-10-31T04-00-00-fallback.md": husk_text})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 2)
        self.assertIn("coque", err.getvalue())

    def test_in_window_fallback_archive_husk_still_partial_measure(self):
        # #4804, reciproque : une `-fallback` DANS la fenetre rejetee husk
        # reste une mesure partielle (exit 1) — le correctif date les noms,
        # il n'exempte pas les archives recentes (#4796 tient).
        husk_text = ("Error: Format archive invalide: frontmatter manquant "
                     "dans G:\\Mon Drive\\RooSync\\dashboards\\archives\\"
                     "workspace-y-2026-11-03T04-00-00-fallback.md")
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00-fallback.md"]},
            archive_rejected={
                "workspace-y-2026-11-03T04-00-00-fallback.md": husk_text})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("mesure partielle", err.getvalue())

    def test_undatable_name_husk_is_reported_as_such(self):
        # #4804 : un nom qui reste NON DATABLE apres le correctif (aucune
        # famille connue) est signale « non datable », jamais « de la
        # fenetre » — le rapport ne pretend plus une appartenance qu'il ne
        # peut pas etablir. Verdict inchange : exit 1, impossible de prouver
        # l'anciennete d'un nom sans horodatage.
        husk_text = ("Error: Format archive invalide: frontmatter manquant "
                     "dans G:\\Mon Drive\\RooSync\\dashboards\\archives\\"
                     "workspace-y-legacy-no-timestamp.md")
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-legacy-no-timestamp.md"]},
            archive_rejected={"workspace-y-legacy-no-timestamp.md": husk_text})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("non datable", err.getvalue())
        self.assertNotIn("de la fenetre", err.getvalue())

    def test_fallback_archive_names_are_dated(self):
        # #4804, unites : `archive_name_stamp` date la famille `-fallback`
        # (format ecrit par dashboard.ts l.6864, deja date cote serveur par
        # countRecentFallbackArchives l.6777) ; `select_recent_archives`
        # rend une vieille `-fallback` a son age — elle SORT de la fenetre
        # lue, une recente y reste.
        self.assertEqual(
            cde.archive_name_stamp("global-2026-11-07T16-06-11-fallback.md"),
            cde.parse_ts("2026-11-07T16:06:11Z"))
        self.assertEqual(
            cde.archive_name_stamp(
                "workspace-roo-extensions-2026-11-10T21-00-47.md"),
            cde.parse_ts("2026-11-10T21:00:47Z"))
        now = cde.parse_ts("2026-11-03T09:00:00Z")
        kept = cde.select_recent_archives(
            ["workspace-y-2026-11-02T04-00-00-fallback.md",
             "workspace-y-2026-10-31T04-00-00-fallback.md"],
            now, window_hours=48)
        self.assertEqual(kept, ["workspace-y-2026-11-02T04-00-00-fallback.md"])

    def test_other_iserror_rejection_is_instrument_error(self):
        # #4643 : tout rejet isError SANS la signature coque reste une erreur
        # d'instrument — « rejet serveur » dans les erreurs, exit 1.
        self.fake_store(
            {}, keys=["workspace-y"], structured={"y": []},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_rejected={"workspace-y-2026-11-03T04-00-00.md":
                              "Error: something else entirely (EACCES)"})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("rejet serveur", err.getvalue())
        file_reads = [a for a in self.archive_reads if a.get("archiveFile")]
        self.assertEqual(len(file_reads), 1)  # pas de relance non plus

    def test_transport_rejected_text_from_verbatim_envelope(self):
        # Le helper du transport rend le texte de l'enveloppe isError VERBATIM
        # mesuree par ai-01 (c.6823202164) — le selftest et l'organe parlent
        # exactement la forme que le serveur produit, pas une forme reinventee.
        spec = importlib.util.spec_from_file_location(
            "das_verbatim", Path(cde.__file__).parent / "detect-approval-stalls.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        envelope = {
            "_meta": {"durationMs": 7, "toolName": "roosync_dashboard"},
            "content": [{"type": "text", "text":
                         "Error: Format archive invalide: frontmatter "
                         "manquant dans G:\\Mon Drive\\...md"}],
            "isError": True,
        }
        text = module.rejected_text_from_result(envelope)
        self.assertIsNotNone(text)
        self.assertIn(cde.ARCHIVE_HUSK_SIGNATURE, text.lower())
        # Pas isError -> None : le helper ne classify que les rejets.
        self.assertIsNone(module.rejected_text_from_result(
            {"content": [{"type": "text", "text": "Error: mais pas isError"}]}))

    def test_muted_archive_read_recovers_on_retry(self):
        # Items 2+3 : lecture MUETTE (None du transport) = timeout client
        # sporadique (5 releves sur des archives saines de 32-39 Ko). UNE
        # relance a timeout etendu tranche : ici l'archive SAINE servie a la
        # relance porte le [REPAIRED] qui ferme l'escalade vivante (exit 0).
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_files={"workspace-y-2026-11-03T04-00-00.md": [
                self.message("2026-11-03T03:00:00.000Z",
                             content="[REPAIRED] tout est revenu")]})
        inner = cde._load_transport()
        muted = set()
        archive_timeouts = []

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            name = arguments.get("archiveFile")
            if name and name not in muted:
                muted.add(name)
                archive_timeouts.append(timeout)
                return None  # premier essai : timeout client (transport muet)
            if name:
                archive_timeouts.append(timeout)
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        self.assertEqual(self.run_store_main(), 0)
        # Le premier essai au timeout client, la relance au timeout ETENDU —
        # la relance ne concerne QUE la lecture muette, jamais un rejet.
        self.assertEqual(archive_timeouts,
                         [10.0, cde.STORE_READ_RETRY_TIMEOUT_S])

    # --- 2e relance ESPACEE (escalade web2-degraded-organ-20261125) --------
    # Temoins : web2 25/11, deux archives muettes A TRAVERS essai (10 s) et
    # relance (45 s), le meme fichier servi en 213-240 ms deux minutes plus
    # tard ; ai-01 18/11, idem, servies en 154 ms juste apres. La relance
    # unique rendait exit 1 (mesure partielle, sonnerie annulee) sur une
    # panne qui n'etait pas la lecture.

    def twice_muted_store(self, budget_s=None, clock_step=0.0,
                          two_archives=False):
        """Chaque archive du dashboard y porte le [REPAIRED] ; elle est MUETTE
        a ses deux premiers essais, servie au troisieme. `two_archives` : une
        seconde archive, mutee pareil — deux lectures muettes dans la passe.

        Le temps est PILOTE : `time.sleep` n'attend pas, il avance une
        horloge et la pause posee est recueillie ; `time.monotonic` rend
        l'horloge reelle decalee de ces pauses, plus `clock_step` secondes
        par lecture — un transport fake dure 0 s reelle, sur une horloge
        vraie le budget ne pourrait jamais s'epuiser.

        Rend l'etat : `archive_timeouts` (timeout de CHAQUE essai, par nom
        d'archive), `sleeps`."""
        first = "workspace-y-2026-11-03T04-00-00.md"
        second = "workspace-y-2026-11-03T04-30-00.md"
        repaired = [self.message("2026-11-03T03:00:00.000Z",
                                 content="[REPAIRED] tout est revenu")]
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DEGRADED"])]},
            archives={"y": [first, second] if two_archives else [first]},
            archive_files={first: repaired, second: repaired})
        inner = cde._load_transport()
        state = {"archive_timeouts": {}, "sleeps": []}
        real_monotonic = cde.time.monotonic
        clock = {"extra": 0.0, "reads": 0}

        def monotonic():
            clock["reads"] += 1
            return real_monotonic() + clock["extra"] + clock["reads"] * clock_step

        def sleep(seconds):
            state["sleeps"].append(seconds)
            clock["extra"] += seconds

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            name = arguments.get("archiveFile")
            if name:
                tries = state["archive_timeouts"].setdefault(name, [])
                tries.append(timeout)
                if len(tries) <= 2:
                    return None  # essai PUIS relance : transport muet
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        self.addCleanup(setattr, cde, "_load_transport", inner)
        clock_patch = mock.patch.object(cde, "time", mock.Mock(
            wraps=cde.time, monotonic=monotonic, sleep=sleep))
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        if budget_s is not None:
            budget_patch = mock.patch.object(
                cde, "STORE_SECOND_RETRY_BUDGET_S", budget_s)
            budget_patch.start()
            self.addCleanup(budget_patch.stop)
        return state

    def test_second_spaced_retry_recovers_a_twice_muted_read(self):
        # Essai muet -> relance muette -> PAUSE -> 2e relance servie : la
        # mesure est COMPLETE (exit 0), l'escalation est fermee par
        # l'[REPAIRED] de l'archive. Sans 2e relance : exit 1.
        state = self.twice_muted_store()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.run_store_main()
        self.assertEqual(code, 0)
        self.assertEqual(state["archive_timeouts"],
                         {"workspace-y-2026-11-03T04-00-00.md": [
                             10.0, cde.STORE_READ_RETRY_TIMEOUT_S,
                             cde.STORE_SECOND_RETRY_TIMEOUT_S]})
        # La pause est VRAIMENT posee, de la valeur de la constante —
        # l'espacement est le correctif, pas un detail.
        self.assertEqual(state["sleeps"], [cde.STORE_SECOND_RETRY_PAUSE_S])
        self.assertIn("2e relance 1 (1 recuperee(s), 0 sans budget", err.getvalue())

    def test_second_retry_is_disabled_by_a_zero_budget(self):
        # Budget 0 = comportement d'avant : deux essais, lecture muette,
        # mesure partielle (exit 1) — et le refus est COMPTE, sans quoi
        # l'exit 1 ne dirait pas pourquoi la lecture est restee muette.
        state = self.twice_muted_store(budget_s=0.0)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.run_store_main()
        self.assertEqual(code, 1)
        self.assertEqual(state["archive_timeouts"],
                         {"workspace-y-2026-11-03T04-00-00.md": [
                             10.0, cde.STORE_READ_RETRY_TIMEOUT_S]})
        self.assertEqual(state["sleeps"], [])
        self.assertIn("2e relance 0 (0 recuperee(s), 1 desactivee",
                      err.getvalue())

    def test_second_retry_budget_option_disables_the_second_retry(self):
        # #4961 : l'interrupteur d'exploitation, sans editer le script.
        state = self.twice_muted_store()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", "", "--json",
                             "--second-retry-budget", "0"])
        self.assertEqual(code, 1)
        self.assertEqual(state["sleeps"], [])
        tel = json.loads(out.getvalue())["read_telemetry"]
        self.assertEqual(tel["second_retried"], 0)
        self.assertEqual(tel["second_skipped"], 1)
        self.assertEqual(tel["second_disabled"], 1)
        self.assertEqual(tel["second_exhausted"], 0)
        self.assertIn("1 desactivee", err.getvalue())

    def test_second_retry_budget_exhausted_is_not_counted_as_disabled(self):
        state = self.twice_muted_store(
            two_archives=True, clock_step=1.0,
            budget_s=cde.STORE_SECOND_RETRY_PAUSE_S + 2.0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                      "--env-file", "", "--json"])
        tel = json.loads(out.getvalue())["read_telemetry"]
        self.assertEqual(tel["second_exhausted"], 1)
        self.assertEqual(tel["second_disabled"], 0)
        self.assertIn("1 budget epuise", err.getvalue())

    def test_second_retry_budget_is_charged_at_its_real_cost(self):
        # Le budget se paie d'AVANCE et se consomme au REEL (pause + essai).
        # Ici : deux archives muettes, un budget qui tient une pause + 2 s,
        # et 1 s par lecture d'horloge — un essai en consomme plusieurs,
        # donc la 2e archive en est refusee. Le sens ne depend pas de
        # l'ORDRE de lecture : ce qu'on compte, c'est UNE pause posee, UNE
        # archive servie au 3e essai, UNE archive restee a deux essais.
        state = self.twice_muted_store(
            two_archives=True, clock_step=1.0,
            budget_s=cde.STORE_SECOND_RETRY_PAUSE_S + 2.0)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.run_store_main()
        self.assertEqual(code, 1)  # une archive est restee muette
        tries = sorted(len(v) for v in state["archive_timeouts"].values())
        self.assertEqual(tries, [2, 3])
        self.assertEqual(state["sleeps"], [cde.STORE_SECOND_RETRY_PAUSE_S])
        self.assertIn("2e relance 1 (1 recuperee(s), 1 budget epuise",
                      err.getvalue())

    def test_a_budget_refusal_never_sleeps(self):
        # Un refus de budget ne paie PAS la pause : une passe sans budget de
        # 2e relance garde exactement le rythme d'avant.
        state = self.twice_muted_store(budget_s=0.0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.run_store_main()
        self.assertEqual(state["sleeps"], [])

    def test_read_telemetry_carries_the_second_retry_counters(self):
        # Les compteurs de la 2e relance sont dans le JSON, pas seulement en
        # stderr : un exit 1 sous charge se diagnostique sans rejouer la passe.
        self.twice_muted_store()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", "", "--json"])
        self.assertEqual(code, 0)
        tel = json.loads(out.getvalue())["read_telemetry"]
        self.assertEqual(tel["retried"], 1)          # la relance unique
        self.assertEqual(tel["recovered"], 0)        # ...est restee muette
        self.assertEqual(tel["second_retried"], 1)
        self.assertEqual(tel["second_recovered"], 1)
        self.assertEqual(tel["second_skipped"], 0)
        self.assertEqual(tel["failed"], 2)           # les deux essais muets restent comptes

    def test_a_healthy_run_renders_the_same_line_as_before(self):
        # Sans mute, la ligne stderr est byte-a-byte celle d'avant : la 2e
        # relance ne laisse aucune trace sur une passe saine.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DONE"])]},
            archives={"y": []})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.run_store_main()
        self.assertEqual(code, 0)
        self.assertNotIn("2e relance", err.getvalue())

    # --- #4729 : relance generalisee + telemetrie des lectures store ------

    def test_muted_list_read_retries_once(self):
        # Defaut ai-01 14/11 12:02Z : le LISTING initial muet (timeout client
        # « The read operation timed out ») declarait le store injoignable ->
        # repli miroir -> exit 1 sans mesure, alors que le store repondait
        # (appends MCP de la meme fenetre). Une relance tranche : la passe
        # store complete a lieu, pas de repli miroir.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DONE"])]})
        inner = cde._load_transport()
        muted_list = [True]

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if arguments.get("action") == "list" and muted_list[0]:
                muted_list[0] = False
                return None  # premier essai : timeout client sur le listing
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 0)
        self.assertNotIn("miroir", err.getvalue())
        self.assertIn("relances 1 (1 recuperee(s))", err.getvalue())

    def test_muted_live_read_retries_once(self):
        # La lecture VIVANTE muette se relance aussi : sans relance, le
        # dashboard etait compte illisible -> exit 1 (mesure partielle) sur
        # un timeout client sporadique. Ici : premier essai muet, relance
        # saine, exit 0 sans erreur d'instrument.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DONE"])]},
            archives={"y": []})
        inner = cde._load_transport()
        muted = set()

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if (arguments.get("action") == "read"
                    and arguments.get("workspace") == "y"
                    and "y" not in muted):
                muted.add("y")
                return None  # timeout client sporadique sur le vif
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.run_store_main()
        self.assertEqual(code, 0)
        self.assertNotIn("illisible", err.getvalue())

    def test_read_telemetry_in_json_and_stderr(self):
        # Piste 2 : les CHIFFRES de lecture accompagnent le verdict — un
        # exit 1 sous charge se diagnostique apres coup (lent vs mort),
        # sans rejouer la passe.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DONE"])]},
            archives={"y": []})
        inner = cde._load_transport()
        muted = [True]

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if arguments.get("action") == "read" and muted[0]:
                muted[0] = False
                return None
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", "", "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(out.getvalue())
        tel = doc["read_telemetry"]
        # listing + lecture vive (2 essais) + listing d'archives
        self.assertGreaterEqual(tel["calls"], 4)
        self.assertEqual(tel["retried"], 1)
        self.assertEqual(tel["recovered"], 1)
        self.assertEqual(tel["failed"], 1)  # l'essai muet reste compte
        self.assertIn("telemetrie lectures store", err.getvalue())

    def test_muted_read_names_its_phase(self):
        # #4729 recidive (18/11) : 2 archives muettes A TRAVERS premier essai
        # + relance, meme archive servie en 154 ms juste apres — l'organe
        # doit dire QUELLE phase MCP a muet la lecture, pas seulement
        # « sans contenu ». Le transport remplit la telemetrie de defaut ;
        # l'organe l'agrege (json + stderr) et la relance reste unique.
        self.fake_store(
            {}, keys=["workspace-y"],
            structured={"y": [self.message("2026-11-03T00:30:00.000Z",
                                           tags=["DONE"])]},
            archives={"y": []})
        inner = cde._load_transport()
        muted = [True]

        def call(arguments, url, bearer, timeout=10.0, client="x",
                 return_rejected_text=False, telemetry=None):
            if arguments.get("action") == "read" and muted[0]:
                muted[0] = False
                if telemetry is not None:
                    telemetry["failure"] = {
                        "phase": "lecture", "exception": "TimeoutError",
                        "elapsed_ms": 10017.3}
                return None
            return inner(arguments, url, bearer, timeout=timeout,
                         client=client, return_rejected_text=return_rejected_text,
                         telemetry=telemetry)

        cde._load_transport = lambda: call
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", "", "--json"])
        self.assertEqual(code, 0)
        tel = json.loads(out.getvalue())["read_telemetry"]
        self.assertEqual(tel["failed"], 1)
        self.assertEqual(tel["muted_by_phase"], {"lecture": 1})
        self.assertEqual(tel["muted_exceptions"], {"lecture:TimeoutError": 1})
        self.assertEqual(tel["muted_phase_max_ms"], {"lecture": 10017.3})
        self.assertEqual(tel["muted_no_phase"], 0)
        self.assertIn("muets par phase : lecturex1", err.getvalue())

    def test_read_telemetry_slow_classification(self):
        # Unite pure : seuil SLOW et percentiles rendent les chiffres qui
        # distinguent « store lent » de « store mort ».
        tel = cde.ReadTelemetry(slow_s=0.010)
        tel.observe(0.001, {"content": []})
        tel.observe(0.020, {"content": []})
        tel.observe(0.030, None)
        tel.mark_retry()
        tel.observe(0.050, {"content": []})
        tel.mark_recovered()
        snap = tel.snapshot()
        self.assertEqual(snap["calls"], 4)
        self.assertEqual(snap["ok"], 3)
        self.assertEqual(snap["slow"], 3)
        self.assertEqual(snap["failed"], 1)
        self.assertEqual(snap["retried"], 1)
        self.assertEqual(snap["recovered"], 1)
        self.assertEqual(snap["p50_ms"], 30.0)
        self.assertEqual(snap["p95_ms"], 50.0)
        self.assertEqual(snap["max_ms"], 50.0)
        self.assertEqual(snap["slow_threshold_s"], 0.010)

    def test_store_error_denominator_counts_dashboards(self):
        # Item 3 : en source store, paths restait vide — le rapport disait
        # « 1 dashboard(s) illisible(s) sur 0 ». Le denominateur est le
        # nombre de dashboards lus (cles du listing).
        self.fake_store(
            {}, keys=["workspace-a", "workspace-b", "workspace-y"],
            structured={"a": [], "b": [], "y": []},
            archives={"y": ["workspace-y-2026-11-03T04-00-00.md"]},
            archive_raw={"workspace-y-2026-11-03T04-00-00.md": json.dumps({
                "success": False, "error": "fichier absent"})})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = cde.main(["--now", NOW, "--ring-bearer", "test-bearer",
                             "--env-file", ""])
        self.assertEqual(code, 1)
        self.assertIn("sur 3", err.getvalue())

    # --- #4746 : un [REPAIRED] peut NOMMER son escalade (portee optionnelle) --

    # Lane a DEUX escalades, comme ai-01:roo-extensions le 15/11 : A = le
    # conteneur sk-agent :8100 (#4741, 23:25Z), B = review_pr (#4742,
    # 00:13Z). Les deux sont echues a NOW (defaut 2 x 5 h). Sur la base, le
    # premier [REPAIRED] de la lane ferme A ET B — c'est le defaut mesure.
    TWO_ESCALATIONS = """### [2026-11-02T23:25:00.000Z] a|ws

[DEGRADED] conteneur sk-agent :8100, trois plugins absents (#4741)

### [2026-11-03T00:13:00.000Z] a|ws

[DEGRADED] review_pr en timeout 30 s (#4742)

{repair}
"""

    def two_escalations(self, name, repair):
        return self.dashboard(name, self.TWO_ESCALATIONS.format(repair=repair))

    def statuses(self, path):
        entries, errors = cde.load_entries([path])
        self.assertEqual(errors, [])
        return {item["posted"]: item["status"]
                for item in cde.collect_escalations(entries,
                                                    cde.parse_ts(NOW))}

    def test_scoped_repair_closes_only_the_named_escalation(self):
        # Critere de fermeture #4746 : le marqueur `scope:` porte la
        # reference d'issue de B. B est close, A reste due. Tueur : sur la
        # base, les deux sortent « repaired » -> exit 0 (une reparation non
        # faite consacree).
        path = self.two_escalations(
            "scoped-issue.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond en 26,7 s\nscope: #4742\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "repaired"})
        self.assertEqual(self.run_main(path), 2)

    def test_scoped_repair_by_escalation_time_closes_only_that_one(self):
        # Forme `HH:MMZ` dans la VALEUR du marqueur (forme francaise
        # `portée:` couverte ici) : l'heure de POSE de l'escalade, pas
        # l'heure de la reparation. 00:13Z nomme B ; A (23:25Z) reste due.
        path = self.two_escalations(
            "scoped-time.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] escalade reparee, 26,7 s mesurees\nportée: 00:13Z\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "repaired"})
        self.assertEqual(self.run_main(path), 2)

    def test_scoped_repair_by_message_id_closes_only_that_one(self):
        # Forme messageId : la VALEUR du marqueur porte l'id du message B.
        # Aucun marqueur texte (ni #ref ni HH:MMZ) — la portee vient de l'id.
        self.fake_store({}, keys=["workspace-w"], structured={"w": [
            dict(self.message("2026-11-02T23:25:00.000Z", tags=["DEGRADED"],
                              content="conteneur sk-agent :8100 (#4741)"),
                 id="msg-aaaaaaaa1111"),
            dict(self.message("2026-11-03T00:13:00.000Z", tags=["DEGRADED"],
                              content="review_pr en timeout 30 s"),
                 id="msg-bbbbbbbb2222"),
            dict(self.message("2026-11-03T01:45:00.000Z", tags=["REPAIRED"],
                              content="scope: msg-bbbbbbbb2222 review_pr"),
                 id="msg-cccccccc3333")]})
        self.assertEqual(self.run_store_main(), 2)
        entries, errors, _keys = cde.load_entries_from_store(
            "http://x", "b", now=cde.parse_ts(NOW))
        self.assertEqual(errors, [])
        statuses = {item["posted"]: item["status"]
                    for item in cde.collect_escalations(
                        entries, cde.parse_ts(NOW))}
        self.assertEqual(statuses, {"2026-11-02T23:25:00Z": "overdue",
                                    "2026-11-03T00:13:00Z": "repaired"})

    def test_scoped_repair_naming_no_known_escalation_closes_nothing(self):
        # Fail-visible : une portee qui ne correspond a aucune escalade ne
        # ferme RIEN (l'escalade reste due au cycle suivant). Fermer « tout »
        # par defaut est exactement le defaut #4746.
        path = self.two_escalations(
            "scoped-unknown.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] autre chose\nscope: #9999\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "overdue"})
        self.assertEqual(self.run_main(path), 2)

    def test_marker_inside_fenced_block_is_not_a_scope(self):
        # Review ai-01 16/11 (#4779) : un `scope:` cite DANS un exemple de
        # code (bloc fenced) n'est pas une declaration de portee. Sur la
        # tete ce0b5825, la ligne du bloc etait lue comme marqueur : B
        # seulement reparait, A passait overdue (exit 2) — l'inverse d'une
        # declaration de lane. Avec le strip, ce post ne scope RIEN : les
        # deux escalades restent repaired et l'organe sort 0.
        path = self.two_escalations(
            "fenced-scope.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] modele de post pour la doc :\n"
            "```\n"
            "scope: #4742\n"
            "```\n"
            "lane rouverte, tout est repare\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "repaired",
            "2026-11-03T00:13:00Z": "repaired"})
        self.assertEqual(self.run_main(path), 0)

    def test_marker_after_fenced_block_still_scopes(self):
        # Precision du strip, dans les deux sens : le faux scope cite dans
        # le bloc (`portée: 23:25Z`) est ignore, et le marqueur REEL qui
        # suit le bloc (`scope: 00:13Z`) scope toujours. Strip trop agressif
        # -> les deux overdue (A n'est plus overdue, il serait repaired) ;
        # strip absent -> A est repaired aussi (deux portees lues).
        path = self.two_escalations(
            "fenced-then-marker.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond en 26,7 s\n"
            "```\n"
            "portée: 23:25Z\n"
            "```\n"
            "scope: 00:13Z\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "repaired"})
        self.assertEqual(self.run_main(path), 2)

    def test_prose_quoting_time_and_issue_without_marker_closes_the_lane(self):
        # Review ai-01 15/11 (le cas des 27 escalades reversed) : un
        # `[REPAIRED]` SANS marqueur, dont la prose cite une heure et une
        # issue, reste une declaration de LANE et ferme tout. La prose cite
        # ici 04:52Z (aucune heure de pose) et #4731 (aucun corps) : sur la
        # tete 9867af6d, ce post etait scope par prose et ne nommait RIEN —
        # les deux escalades passaient overdue.
        path = self.two_escalations(
            "prose-unscoped.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] servi firsthand a 04:52Z, lever #4731 pris — "
            "lane rouverte\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "repaired",
            "2026-11-03T00:13:00Z": "repaired"})
        self.assertEqual(self.run_main(path), 0)

    def test_unscoped_repair_still_closes_every_preceding_escalation(self):
        # Non-regression du contrat d'origine : un [REPAIRED] SANS portee
        # reste une declaration de LANE et ferme toutes ses escalades
        # anterieures. La visibilite le dit des que N >= 2.
        path = self.two_escalations(
            "unscoped.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] tout est revenu, 18 outils\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "repaired",
            "2026-11-03T00:13:00Z": "repaired"})
        entries, _ = cde.load_entries([path])
        notices = cde.repair_notices(
            cde.collect_escalations(entries, cde.parse_ts(NOW)))
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("a fermé 2 escalade(s)", notices[0])
        self.assertIn("2026-11-02T23:25:00Z", notices[0])
        self.assertIn("2026-11-03T00:13:00Z", notices[0])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--env-file", ""])
        self.assertEqual(code, 0)
        self.assertIn(notices[0], out.getvalue())

    def test_a_single_closure_prints_no_notice(self):
        # La ligne est reservee au cas qui aveugle la lane : N >= 2. Une
        # fermeture unique n'a rien a signaler.
        path = self.dashboard("single.md", """### [2026-11-03T00:13:00.000Z] a|ws

[DEGRADED] review_pr en timeout

### [2026-11-03T01:45:00.000Z] a|ws

[REPAIRED] review_pr repond
""")
        entries, _ = cde.load_entries([path])
        self.assertEqual(cde.repair_notices(
            cde.collect_escalations(entries, cde.parse_ts(NOW))), [])

    # --- #4990 : une portee qui ne nomme rien le DIT (et ne ferme rien) -----

    def test_scope_at_event_time_warns_and_still_closes_nothing(self):
        # Cas mesure po-2028 26-28/11 : la portee porte l'heure de
        # l'EVENEMENT (00:11Z) alors que l'escalade B est POSEE a 00:13Z.
        # Rien n'est ferme (#4746 inchange) ; l'organe imprime une ligne
        # « portee sans cible ». Tueur : sur la base, aucune ligne — la lane
        # croit avoir ferme et decouvre la SONNERIE deux jours plus tard.
        path = self.two_escalations(
            "scoped-event-time.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: 00:11Z\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "overdue"})
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("portee sans cible", notices[0])
        self.assertIn("scope=00:11Z", notices[0])
        self.assertIn("2026-11-03T01:45:00Z", notices[0])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--env-file", ""])
        self.assertEqual(code, 2)
        self.assertIn(notices[0], out.getvalue())

    def test_orphan_notice_names_the_readable_escalations_of_the_lane(self):
        # Mesure po-2028 28/11 : 130 lignes « portee sans cible » sur une
        # passe (comptees sur le log entier), et la lane ne pouvait pas
        # repondre a « laquelle poster ? ».
        # Le WARN nomme les escalades LUES de la lane, avec leur etat.
        path = self.two_escalations(
            "scoped-readable.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: 00:11Z\n")
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        # #5016 (c) : la ligne nomme LE cas qui s'applique — ici une cible
        # bien formee que rien de lu ne porte. L'assertion est EXACTE
        # (review rx#5816) : un `assertIn` laissait passer un cas en trop.
        self.assertEqual(notices[0].split("Cas : ", 1)[1].split(" ;", 1)[0],
                         "cible hors fenetre")
        self.assertIn(
            "escalades lues de la lane : 2026-11-03T00:13:00Z (ouverte, "
            "scope: 00:13Z), 2026-11-02T23:25:00Z (ouverte, scope: 23:25Z)",
            notices[0])

    def test_orphan_notice_marks_the_closed_escalations_of_the_lane(self):
        # Une escalade deja close par un AUTRE [REPAIRED] de la lane reste
        # lisible : le WARN la marque « closee », pour que la lane ne la
        # re-cible pas.
        path = self.two_escalations(
            "scoped-closed-listed.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] B est revenue\nscope: #4742\n\n"
            "### [2026-11-03T02:45:00.000Z] a|ws\n\n"
            "[REPAIRED] une autre panne\nscope: 07:07Z\n")
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("2026-11-03T00:13:00Z (closee, scope: 00:13Z)", notices[0])
        self.assertIn("2026-11-02T23:25:00Z (ouverte, scope: 23:25Z)", notices[0])

    def test_orphan_notice_gives_the_scope_form_the_organ_reads(self):
        # Cas rapporte par po-2025:claudish 03/12 (RAPPORTE, non rejoue ici) :
        # escalade de `myia-po-2028|CoursIA-3` posee a 15:24:54.762Z, portee
        # ecrite `15:24:54Z` — meme minute. Rien ne matche : `15:24`
        # est suivi de `:`, `24:54Z` est precede de `:`. Rien n'est ferme
        # (#4746 inchange), et le WARN donnait la pose en ISO complet — la
        # forme que la lane venait de recopier. Tueur : sur la base, le WARN
        # ne porte ni `scope: 00:13Z` ni la mention des secondes.
        self.assertEqual(cde.SCOPE_TIME_RE.findall("15:24:54Z"), [])
        self.assertEqual(cde.SCOPE_TIME_RE.findall("15:24Z"),
                         [("15", "24")])
        path = self.two_escalations(
            "scoped-with-seconds.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: 00:13:00Z\n")
        self.assertEqual(self.statuses(path), {
            "2026-11-02T23:25:00Z": "overdue",
            "2026-11-03T00:13:00Z": "overdue"})
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("scope=00:13:00Z", notices[0])
        self.assertIn("2026-11-03T00:13:00Z (ouverte, scope: 00:13Z)",
                      notices[0])
        self.assertIn(
            "portee ecrite avec des secondes (00:13:00) : NON lue, la forme "
            "attendue est HH:MMZ", notices[0])

    def test_orphan_notice_says_nothing_of_seconds_for_a_plain_scope(self):
        # La mention des secondes ne vient QUE pour une portee qui en porte :
        # un `scope: 00:11Z` sans cible garde son libelle d'origine.
        path = self.two_escalations(
            "scoped-plain-no-seconds-hint.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: 00:11Z\n")
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertNotIn("secondes", notices[0])

    def test_scope_naming_its_escalation_prints_no_orphan_notice(self):
        # La bonne heure (celle de POSE de B) nomme B : rien a signaler.
        path = self.two_escalations(
            "scoped-pose-time.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: 00:13Z\n")
        entries, _ = cde.load_entries([path])
        self.assertEqual(cde.orphan_scope_notices(entries), [])

    def test_unscoped_repair_prints_no_orphan_notice(self):
        # Sans marqueur, un [REPAIRED] est une declaration de lane : il ne
        # peut pas etre « sans cible ».
        path = self.two_escalations(
            "unscoped-no-orphan.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] tout est revenu\n")
        entries, _ = cde.load_entries([path])
        self.assertEqual(cde.orphan_scope_notices(entries), [])

    def test_scope_naming_another_lanes_escalation_is_an_orphan(self):
        # La portee ne se lit que dans la LANE du [REPAIRED] : nommer
        # l'escalade d'une autre lane ne ferme rien, et l'organe le dit.
        path = self.two_escalations(
            "scoped-other-lane.md",
            "### [2026-11-03T01:45:00.000Z] b|ws\n\n"
            "[REPAIRED] review_pr repond\nscope: #4742\n")
        entries, _ = cde.load_entries([path])
        notices = cde.orphan_scope_notices(entries)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("b|ws", notices[0])

    def test_json_payload_carries_scope_notices(self):
        path = self.two_escalations(
            "scoped-json.md",
            "### [2026-11-03T01:45:00.000Z] a|ws\n\n"
            "[REPAIRED] autre chose\nscope: #9999\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cde.main(["--dashboard-file", str(path), "--now", NOW,
                             "--env-file", "", "--json"])
        self.assertEqual(code, 2)
        notices = json.loads(out.getvalue())["scope_notices"]
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("scope=#9999", notices[0])


class ReaderDefectSetAside(unittest.TestCase):
    """#4729 (GO c.7032224803) : la panne du LECTEUR de l'organe (exit 1 --
    lecteur PG absent, bearer absent du processus) est rangie a part comme
    les defauts d'hote #4730 : ouverte, visible, due -- mais le compteur
    principal ne compte que la dette de service. Le motif se lit sur le
    CODE (citation litterale de exit 1 / du script + famille du lecteur),
    jamais sur la prose."""

    FIXTURE = (
        "### [2026-11-02T22:00:00.000Z] myia-j|ws\n\n"
        "[DEGRADED] Instrument check-degraded-escalations.py : rc=1, "
        "lecteur PG non configure dans ce siege\n\n"
        "### [2026-11-02T22:30:00.000Z] myia-k|ws\n\n"
        "[DEGRADED] Pile vLLM injoignable : modeles en 500 depuis 6 h\n"
    )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = cde.parse_ts(NOW)
        path = self.root / "reader.md"
        path.write_text(self.FIXTURE, encoding="utf-8")
        self.entries, errors = cde.load_entries([path])
        assert not errors, errors
        self.items = cde.collect_escalations(self.entries, self.now)
        self.by_lane = {i["lane"]: i for i in self.items}

    def test_real_post_paraphrases_are_classified(self):
        # Textes paraphrases des posts reels du 19/11 : CoursIA 12:57Z,
        # EPITA 17:48Z, claudish, po-2027:roo-extensions 11:17Z.
        for text in (
            "check-degraded-escalations.py rc=1, lecteur PG non configure",
            "Le controle retourne 1 : le processus ne lit pas PG, "
            "`MCP_PROXY_Bearer` absent du shell",
            "check-degraded-escalations.py ne lit pas PG sur ai-01:claudish "
            "et signale son miroir perime",
            "Instrument check-degraded-escalations.py sur myia-po-2027 : "
            "deux passes completes terminent exit 1, aucun verdict opposable",
            # Posts reels du 20/11 (review ai-01) : chemin B durci, sans
            # code de sortie litteral.
            "Le lecteur G: est absent sur ai-01 ; les dashboards s'ecrivent "
            "en PG seul ; echeance de l'organe, verifier l'acces en lecture",
            "la lecture de l'organe des escalades par le proxy RSM d'ai-01 "
            "(store-absent)",
        ):
            self.assertTrue(cde.classify_reader_defect(text), repr(text))

    def test_service_degradations_are_not_classified(self):
        for text in (
            "PG down : l'export exit 1, le store ne repond plus",  # service
            "le runner Docker exit 1, image miroir relancee",  # service
            "rc=1 du build CI, tests casses",
            "l'organe a sonne 30 echeances ce matin",
            # Review ai-01 20/11 : instrument sain cite, panne de service
            # rapportee, « lecteur » d'autre chose.
            "check-degraded-escalations.py a sonne 30 echeances ce matin, "
            "tout va bien",
            "L'organe de controle a detecte : PG down, export en echec",
            "le lecteur de videos rend exit 1",
            "migration pgadmin terminee, rc=15",  # « pg » dans « pgadmin »
            "",
        ):
            self.assertFalse(cde.classify_reader_defect(text), repr(text))

    def test_only_service_stays_in_the_main_counter(self):
        # Le critere de fin du GO : l'escalade d'instrument est due comme
        # l'autre (exit 2, statut overdue), mais seule la dette de service
        # porte l'empreinte de sonnerie.
        self.assertEqual(self.by_lane["myia-j|ws"]["status"], "overdue")
        self.assertEqual(self.by_lane["myia-k|ws"]["status"], "overdue")
        self.assertIs(self.by_lane["myia-j|ws"]["reader_defect"], True)
        self.assertIs(self.by_lane["myia-k|ws"]["reader_defect"], False)
        self.assertEqual(
            cde.verdict(self.items),
            (2, "2 echeance(s) depassee(s) sans [REPAIRED], "
                "1 panne(s) du lecteur de l'organe"))
        self.assertEqual(
            cde.build_ring_id(self.items, now=1750000000),
            cde.build_ring_id([self.by_lane["myia-k|ws"]], now=1750000000))

    def test_ring_names_the_remedy_and_keeps_items_visible(self):
        ring = cde.build_ring_content(self.items)
        self.assertIn("1 rangee(s) a part : panne du lecteur", ring)
        self.assertIn("--env-file", ring)  # le remede est nomme
        self.assertNotIn("[lecteur] Instrument check-degraded-escalations", ring)
        self.assertNotIn("myia-j|ws", ring)
        self.assertIn("Pile vLLM", ring)  # la dette de service reste visible
        self.assertFalse(cde.DECLARATION_TOKEN_RE.search(ring), ring)

    def test_json_totals_carry_the_subcount(self):
        out = io.StringIO()
        cde.report(self.items, *cde.verdict(self.items), True, stream=out)
        totals = json.loads(out.getvalue())["totals"]
        self.assertEqual(totals["overdue"], 2)
        self.assertEqual(totals["overdue_reader_defect"], 1)
        self.assertEqual(totals["overdue_known_defect"], 0)

    def test_mutant_without_classification_goes_red(self):
        # Critere de fin du GO : retirer la classification (marqueurs vides)
        # doit changer les observables -- sinon les temoins ci-dessus ne
        # testent rien.
        saved = (cde.READER_DEFECT_EXIT_MARKERS,
                 cde.READER_DEFECT_READER_MARKERS,
                 cde.READER_DEFECT_READ_FAILURE_MARKERS,
                 cde.READER_DEFECT_ORGAN_NAMES,
                 cde.READER_DEFECT_STORE_MARKERS)
        try:
            cde.READER_DEFECT_EXIT_MARKERS = ()
            cde.READER_DEFECT_READER_MARKERS = ()
            cde.READER_DEFECT_READ_FAILURE_MARKERS = ()
            cde.READER_DEFECT_ORGAN_NAMES = ()
            cde.READER_DEFECT_STORE_MARKERS = ()
            self.assertFalse(cde.classify_reader_defect(
                "check-degraded-escalations.py rc=1, lecteur PG absent"))
            mutant = cde.collect_escalations(self.entries, self.now)
            by_lane = {i["lane"]: i for i in mutant}
            self.assertIs(by_lane["myia-j|ws"]["reader_defect"], False)
            self.assertEqual(
                cde.verdict(mutant),
                (2, "2 echeance(s) depassee(s) sans [REPAIRED]"))
            self.assertNotEqual(
                cde.build_ring_id(mutant, now=1750000000),
                cde.build_ring_id(self.items, now=1750000000))
        finally:
            (cde.READER_DEFECT_EXIT_MARKERS,
             cde.READER_DEFECT_READER_MARKERS,
             cde.READER_DEFECT_READ_FAILURE_MARKERS,
             cde.READER_DEFECT_ORGAN_NAMES,
             cde.READER_DEFECT_STORE_MARKERS) = saved
        self.assertTrue(cde.classify_reader_defect(
            "organe rc=1, lecteur PG absent"))

    def test_selftest_passes(self):
        # Review ai-01 20/11 : sans ce temoin, une regression du selftest
        # embarque (#4834) revient sans que la suite ne la voie.
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--selftest"],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0,
                         f"stdout={proc.stdout[-500:]!r} "
                         f"stderr={proc.stderr[-500:]!r}")

    def test_host_defect_takes_precedence_over_reader_mention(self):
        # Un post qui releve des DEUX familles reste compte une seule fois,
        # en defaut d'hote (la famille la plus forte).
        both = dict(self.by_lane["myia-j|ws"],
                    known_defect="#3345")
        self.assertEqual(
            cde.verdict([both, self.by_lane["myia-k|ws"]]),
            (2, "2 echeance(s) depassee(s) sans [REPAIRED], "
                "dont 1 sur defaut connu de l'hote"))
        ring = cde.build_ring_content([both, self.by_lane["myia-k|ws"]])
        self.assertNotIn("[lecteur]", ring)  # jamais double-rangi
        # #5041 : le defaut d'hote (famille la plus forte) est un compte par
        # classe, sans ligne ni extrait ; la panne reparable garde sa ligne.
        self.assertIn("(#3345 x1)", ring)
        self.assertNotIn("myia-j|ws", ring)
        self.assertIn("- myia-k|ws — degrade depuis", ring)


class DefaultCadence(unittest.TestCase):
    """Le cycle par defaut de l'organe : une DECISION epinglee (#5444).

    Le 15/12 la flotte est passee de 4 h a 5 h (mandat user, rx#5440) ; l'organe
    gardait 4 h en dur et sa sonnerie tombait a 1,6 cycle d'un executeur. Le
    defaut suit la cadence des EXECUTEURS (argument :
    docs/harness/reference/degraded-escalation.md, section « Défauts »). Chaque
    temoin rougit au prochain changement de cadence : la valeur se change en un
    endroit conscient, jamais par oubli.
    """

    POSTED = "2026-12-15T00:00:00.000Z"

    def setUp(self):
        # Meme neutralisation du siege que le contrat de sortie : jamais la
        # config reelle du siege, jamais le reseau (#4901).
        EscalationContract.setUp(self)

    def replay(self, now):
        """Rejeu d'UNE escalade postee a POSTED, sans --cycle-hours ni --cycles."""
        path = EscalationContract.dashboard(
            self, "escalation.md",
            f"### [{self.POSTED}] a|ws\n\n[DEGRADED] mcp muet\n")
        with contextlib.redirect_stdout(io.StringIO()):
            return cde.main(["--dashboard-file", str(path), "--now", now,
                             "--env-file", "", "--no-progress"])

    def test_default_is_the_executor_cadence(self):
        # La source unique de la cadence des executeurs est la table de
        # /executor : une expression par poste, « po-2023 41 10,20 | … »
        # (garde de la ligne du coordinateur : coordinator-cadence-single-source).
        skill = (SCRIPT.parents[2] / ".claude" / "skills" / "executor"
                 / "SKILL.md").read_text(encoding="utf-8")
        grid = {seat: (minute, hours.split(",")) for seat, minute, hours
                in re.findall(r"(po-\d{4}|web\d) (\d{1,2}) (\d{1,2}(?:,\d{1,2})*)(?= \||\n)",
                              skill)}
        self.assertEqual(
            sorted(grid), ["po-2023", "po-2024", "po-2025", "po-2026",
                           "po-2027", "po-2028", "web1", "web2"],
            "une expression par poste dans la table de SKILL.md")
        # Etalee : jamais deux postes a la meme minute de la journee.
        starts = [(hour, minute) for minute, hours in grid.values() for hour in hours]
        self.assertEqual(len(starts), len(set(starts)), "deux postes au meme depart")
        # Un cycle = 24 h divisees par le nombre de passes du jour. Les ecarts
        # sont inegaux (10 h puis 14 h), leur somme sur DEUX cycles est toujours
        # la meme : c'est elle que l'echeance promet.
        for seat, (_minute, hours) in grid.items():
            with self.subTest(seat=seat):
                self.assertEqual(24 / len(hours), cde.DEFAULT_CYCLE_HOURS)
        self.assertEqual(cde.DEFAULT_CYCLE_HOURS, 12.0)

    def test_help_shows_the_default(self):
        out = io.StringIO()
        # argparse replie a la largeur du terminal : largeur fixee pour que le
        # texte attendu ne depende pas du terminal qui lance la suite.
        with mock.patch.dict(os.environ, {"COLUMNS": "80"}):
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                cde.main(["--help"])
        self.assertEqual(stop.exception.code, 0)
        # argparse replie l'aide a la largeur du terminal : la comparaison
        # porte sur le texte a blancs normalises.
        help_text = " ".join(out.getvalue().split())
        self.assertIn("--cycle-hours CYCLE_HOURS duree d'un cycle en heures "
                      "(defaut 12, cadence des executeurs de la flotte : deux passes par jour)",
                      help_text)

    def test_replay_rings_at_two_new_cycles_not_at_ten_hours(self):
        # Critere de fermeture de #5444 : poste a T, l'escalade atteint le 2 a
        # T + 2 x (cycle par defaut), pas a l'echeance de l'ancienne cadence.
        posted = datetime(2026, 12, 15, tzinfo=timezone.utc)
        two_cycles = timedelta(
            hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
        self.assertEqual(two_cycles, timedelta(hours=24))

        def at(delta):
            return (posted + delta).strftime("%Y-%m-%dT%H:%M:%SZ")

        second = timedelta(seconds=1)
        # 10 h = deux cycles de l'ANCIENNE cadence : plus une echeance.
        self.assertEqual(self.replay(at(timedelta(hours=10) - second)), 3)
        self.assertEqual(self.replay(at(timedelta(hours=10))), 3)
        self.assertEqual(self.replay(at(timedelta(hours=10) + second)), 3)
        # Due des la seconde qui suit deux cycles, pas avant.
        self.assertEqual(self.replay(at(two_cycles - second)), 3)
        self.assertEqual(self.replay(at(two_cycles)), 3)
        self.assertEqual(self.replay(at(two_cycles + second)), 2)

    def test_mirror_staleness_follows_the_cycle(self):
        # Le seuil du miroir gele est d'UN cycle, du meme defaut : une entree
        # de 11,5 h etait deja perimee sous 5 h, elle est fraiche sous 12 h.
        now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
        cycle = timedelta(hours=cde.DEFAULT_CYCLE_HOURS)
        half = timedelta(minutes=30)
        self.root.joinpath("dashboards").mkdir()

        def mirror(age, *extra):
            stamp = (now - age).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            EscalationContract.dashboard(
                self, "dashboards/clean.md",
                f"### [{stamp}] a|ws\n[tags: DONE]\n\n[DONE] rien de degrade\n")
            with contextlib.redirect_stdout(io.StringIO()):
                return cde.main(["--dashboard-dir", str(self.root / "dashboards"),
                                 "--now", now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "--env-file", "", "--ring-bearer", "",
                                 "--no-progress", *extra])

        self.assertEqual(mirror(cycle - half), 0)
        self.assertEqual(mirror(cycle + half), 1)
        # Le drapeau --cycle-hours porte le seuil : a 3 h, 3 h 15 est perimee
        # et 2 h 45 fraiche (sinon le seuil serait reste a 12 h).
        three = ("--cycle-hours", "3")
        self.assertEqual(mirror(timedelta(hours=2, minutes=45), *three), 0)
        self.assertEqual(mirror(timedelta(hours=3, minutes=15), *three), 1)

    def test_lock_lease_sits_between_the_archive_ceiling_and_one_cycle(self):
        # Bail du verrou (#5019) : au-dessus du plafond mural d'une passe
        # d'archives (une passe lente mais vivante n'est pas volee), sous UN
        # cycle (un porteur mort ne rend pas l'echeance muette au-dela).
        self.assertEqual(cde.DEFAULT_LOCK_LEASE_S, 7200.0)
        self.assertLess(cde.DEFAULT_ARCHIVE_HARD_CEILING_S,
                        cde.DEFAULT_LOCK_LEASE_S)
        self.assertLess(cde.DEFAULT_LOCK_LEASE_S, cde.DEFAULT_CYCLE_HOURS * 3600)

    def test_archive_window_covers_the_deadline_and_the_daily_re_ring(self):
        # 48 h = 2 cycles d'echeance + la re-sonnerie quotidienne (#4643).
        horizon = cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS + 24
        self.assertLessEqual(horizon, cde.DEFAULT_ARCHIVE_WINDOW_HOURS)

    def test_the_docs_say_what_the_code_says(self):
        root = SCRIPT.parents[2]
        hours = f"{cde.DEFAULT_CYCLE_HOURS:g}"

        def read(*parts):
            return root.joinpath(*parts).read_text(encoding="utf-8")

        rule = read(".claude", "configs", "rules", "degraded-escalation.md")
        reference = read("docs", "harness", "reference", "degraded-escalation.md")
        readme = read("scripts", "diagnostic", "README.md")
        organ = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(f"`2 cycles × {hours} h`", rule)
        self.assertIn(f"**2 cycles × {hours} h** = "
                      f"{cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS:g} h",
                      reference)
        self.assertIn(f"défaut 2 × {hours} h", readme)
        self.assertIn(f"--cycle-hours {hours}", organ)
        for text in (organ, reference, readme):
            self.assertIn(f"sous un cycle de {hours} h", text)


if __name__ == "__main__":
    unittest.main()
