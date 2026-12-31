#!/usr/bin/env python3
"""test_degraded_escalations_seat_pass.py — une passe complete par siege et par 24 h (#5232 volet seat-pass).

Proposition myia-ai-01:claudish du 29/12 00:41Z, critere de fermeture : deux
lanes d'un siege lancent l'organe a moins d'une heure d'intervalle ; la
deuxieme rend le resultat de la premiere en moins de 5 s, avec son heure et son
code de sortie ; le global porte une seule sonnerie pour ce jour avec le bon
auteur.

Contrat couvert ici :

- la memoire vit A COTE du verrou du siege, un fichier par siege ;
- une passe demandee moins de 24 h apres la passe complete rend le resultat
  stocke SANS lire le magasin ni prendre le verrou, et le rendu DIT l'heure de
  la mesure, la lane qui l'a faite et le code de sortie — un resultat en
  memoire ne passe jamais pour une mesure du moment (en-tete, pied de sortie,
  stderr, cle `memo` en JSON) ;
- `--force` refait une passe ; `--lane`, `--now`, `--no-lock`, le rejeu et une
  mesure degradee ne lisent ni n'ecrivent la memoire ;
- `--ring` n'est servi par la memoire que si la passe stockee a deja traite la
  sonnerie (posted / deduplicated / muted, ou sortie differente de 2) ; sinon
  la passe est refaite, pour que la sonnerie du jour parte une fois, signee
  par `--author` (ou `--lane`), jamais deduite du repertoire courant.

Stdlib `unittest` seulement, sans reseau ni G: (le magasin est remplace par
`_store_loader`, le transport par `_load_transport`) : la decouverte CI
`unittest discover -s scripts/testing/python` tourne.
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations_seat_pass", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()

MEASURED_AT = "2026-12-29T12:00:00.000000Z"
LANE = "myia-po-2028:roo-extensions"
REPORT_TEXT = ("1 echeance(s) depassee(s) sans [REPAIRED] — "
               "overdue=1 waiting=0 repaired=0\n")
ESCALATION_DOC = "### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n"


def record(**overrides):
    base = {
        "schema": cde.PASS_MEMO_SCHEMA,
        "seat": "test-seat",
        "measured_at": MEASURED_AT,
        "measured_epoch": time.time() - 600.0,
        "lane": LANE,
        "exit": 2,
        "reason": "1 echeance(s) depassee(s) sans [REPAIRED]",
        "ring": {"requested": False, "outcome": "not-requested"},
        "text": REPORT_TEXT,
        "json": {"exit": 2, "reason": "x", "totals": {}, "escalations": []},
    }
    base.update(overrides)
    return base


class _SeatCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ["ORGAN_LOCK_DIR"] = str(self.root / "locks")
        os.environ["COMPUTERNAME"] = "test-seat"
        os.environ["ORGAN_CENSUS"] = "0"
        os.environ.pop("ORGAN_LOCK", None)
        for key in ("MCP_PROXY_BEARER", "MCP_PROXY_URL", "MCP_PROXY_BASE_URL",
                    cde.ORGAN_ENV_POINTER):
            os.environ.pop(key, None)
        for patcher in (mock.patch.object(cde, "read_hkcu_env_pointer",
                                          return_value=None),
                        mock.patch.object(cde, "ORGAN_ENV_FILE",
                                          self.root / "absent.env")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def store_memo(self, **overrides):
        cde.write_seat_pass(cde.seat_pass_path(), record(**overrides))

    def patch_main(self, value=0):
        patcher = mock.patch.object(cde, "main", return_value=value)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started


class MemoLocationAndFile(_SeatCase):
    def test_memo_lives_next_to_the_seat_lock(self):
        lock = cde.seat_lock_path()
        memo = cde.seat_pass_path()
        self.assertEqual(lock.parent, memo.parent)
        self.assertEqual(memo.parent, self.root / "locks")
        self.assertTrue(lock.name.endswith(".lock"))
        self.assertTrue(memo.name.endswith(".last-pass.json"))
        self.assertIn("test-seat", memo.name)
        self.assertNotEqual(lock, memo)

    def test_write_read_roundtrip_and_corruption_is_unreadable(self):
        path = cde.seat_pass_path()
        self.assertIsNone(cde.read_seat_pass(path))  # absent
        self.assertTrue(cde.write_seat_pass(path, record()))
        self.assertEqual(cde.read_seat_pass(path)["lane"], LANE)
        path.write_text("{pas du json", encoding="utf-8")
        self.assertIsNone(cde.read_seat_pass(path))
        path.write_text("[]", encoding="utf-8")
        self.assertIsNone(cde.read_seat_pass(path))
        # Aucun fichier temporaire ne survit a l'ecriture.
        self.assertEqual([p.name for p in path.parent.iterdir()],
                         [path.name])

    def test_invalid_utf8_pass_is_unreadable(self):
        path = self.root / "invalid-pass.json"
        path.write_bytes(b"\xffinvalid")
        self.assertIsNone(cde.read_seat_pass(path))

    def test_usable_window_is_24_hours_and_same_seat(self):
        now = time.time()
        self.assertTrue(cde.seat_pass_usable(record(measured_epoch=now - 60),
                                             now_epoch=now))
        self.assertTrue(cde.seat_pass_usable(
            record(measured_epoch=now - 23.9 * 3600), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(measured_epoch=now - 24.1 * 3600), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(seat="autre-siege", measured_epoch=now - 60), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(measured_epoch=now + 3600), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(exit=1, measured_epoch=now - 60), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(schema=99, measured_epoch=now - 60), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(
            record(text=None, measured_epoch=now - 60), now_epoch=now))
        self.assertFalse(cde.seat_pass_usable(None, now_epoch=now))

    def test_ring_request_is_satisfied_only_when_the_stored_pass_handled_it(self):
        self.assertTrue(cde.seat_pass_ring_satisfied(record(), want_ring=False))
        for outcome in ("posted", "deduplicated", "muted"):
            self.assertTrue(cde.seat_pass_ring_satisfied(
                record(ring={"requested": True, "outcome": outcome}),
                want_ring=True), outcome)
        for outcome in ("not-requested", "failed", "no-bearer", "not-due",
                        "skipped-lane", None):
            self.assertFalse(cde.seat_pass_ring_satisfied(
                record(ring={"requested": True, "outcome": outcome}),
                want_ring=True), outcome)
        self.assertFalse(cde.seat_pass_ring_satisfied(
            record(ring=None), want_ring=True))
        # Rien a sonner quand la sortie n'est pas 2 : la memoire sert.
        self.assertTrue(cde.seat_pass_ring_satisfied(
            record(exit=0, ring={"requested": True, "outcome": "not-due"}),
            want_ring=True))
        self.assertTrue(cde.seat_pass_ring_satisfied(
            record(exit=3, ring={"requested": False, "outcome": "not-requested"}),
            want_ring=True))

    def test_pass_memo_eligible_is_a_complete_store_pass_only(self):
        args = types.SimpleNamespace(now=None, no_lock=False)
        self.assertTrue(cde.pass_memo_eligible(args, "store", False, [], None))
        self.assertFalse(cde.pass_memo_eligible(args, "mirror", False, [], None))
        self.assertFalse(cde.pass_memo_eligible(args, "replay", False, [], None))
        self.assertFalse(cde.pass_memo_eligible(args, "store", True, [], None))
        self.assertFalse(cde.pass_memo_eligible(args, "store", False, ["err"], None))
        self.assertFalse(cde.pass_memo_eligible(args, "store", False, [], "a|ws"))
        self.assertFalse(cde.pass_memo_eligible(
            types.SimpleNamespace(now="2026-12-29T00:00:00Z", no_lock=False),
            "store", False, [], None))
        self.assertFalse(cde.pass_memo_eligible(
            types.SimpleNamespace(now=None, no_lock=True),
            "store", False, [], None))


class ServeStoredPass(_SeatCase):
    def test_text_rendering_names_time_lane_and_exit_code(self):
        out, err = io.StringIO(), io.StringIO()
        code = cde.serve_stored_pass(record(), out=out, err=err,
                                     now_epoch=time.time())
        self.assertEqual(code, 2)
        text = out.getvalue()
        first = text.splitlines()[0]
        self.assertIn("RESULTAT EN MEMOIRE", first)
        self.assertIn(MEASURED_AT, first)
        self.assertIn(LANE, first)
        self.assertIn("sortie 2", first)
        self.assertIn("PAS une mesure du moment", first)
        self.assertIn(REPORT_TEXT.strip(), text)
        self.assertIn("RESULTAT EN MEMOIRE", text.splitlines()[-1])
        self.assertIn("pas une mesure du moment", text.splitlines()[-1])
        self.assertIn("resultat en memoire", err.getvalue())
        self.assertIn(MEASURED_AT, err.getvalue())
        self.assertIn(LANE, err.getvalue())

    def test_an_undeclared_lane_is_said_not_invented(self):
        out, err = io.StringIO(), io.StringIO()
        cde.serve_stored_pass(record(lane=None), out=out, err=err)
        self.assertIn("(lane non declaree)", out.getvalue())
        self.assertNotIn("None", out.getvalue())

    def test_json_rendering_adds_a_memo_block(self):
        out, err = io.StringIO(), io.StringIO()
        code = cde.serve_stored_pass(record(), as_json=True, out=out, err=err)
        self.assertEqual(code, 2)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["exit"], 2)
        self.assertEqual(payload["escalations"], [])
        memo = payload["memo"]
        self.assertEqual(memo["served"], "stored")
        self.assertEqual(memo["measured_at"], MEASURED_AT)
        self.assertEqual(memo["measured_lane"], LANE)
        self.assertEqual(memo["exit"], 2)
        self.assertIn("PAS une mesure du moment", memo["note"])

    def test_ring_not_satisfied_returns_none_without_printing(self):
        out, err = io.StringIO(), io.StringIO()
        code = cde.serve_stored_pass(record(), want_ring=True, out=out, err=err)
        self.assertIsNone(code)
        self.assertEqual(out.getvalue(), "")
        code = cde.serve_stored_pass(
            record(ring={"requested": True, "outcome": "posted"}),
            want_ring=True, out=out, err=err)
        self.assertEqual(code, 2)
        self.assertIn("deja traitee", err.getvalue())
        self.assertIn("posted", err.getvalue())


class CliServesFromMemory(_SeatCase):
    def test_second_lane_is_served_in_under_5_seconds_with_time_and_exit(self):
        self.store_memo()
        main = self.patch_main()
        out, err = io.StringIO(), io.StringIO()
        started = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.run_cli([])
        elapsed = time.monotonic() - started
        self.assertEqual(code, 2)
        main.assert_not_called()
        self.assertLess(elapsed, 5.0)
        self.assertIn(f"mesure du {MEASURED_AT} par {LANE}", out.getvalue())
        self.assertIn("sortie 2", out.getvalue())
        self.assertIn("pas une mesure du moment", err.getvalue())
        self.assertFalse(cde.seat_lock_path().exists(),
                         "servir la memoire a pris ou laisse un verrou")

    def test_json_second_call_serves_the_stored_machine_payload(self):
        self.store_memo()
        main = self.patch_main()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.run_cli(["--json"])
        self.assertEqual(code, 2)
        main.assert_not_called()
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["memo"]["measured_lane"], LANE)
        self.assertEqual(payload["memo"]["measured_at"], MEASURED_AT)
        self.assertEqual(payload["exit"], 2)

    def test_stale_memo_is_not_served(self):
        self.store_memo(measured_epoch=time.time() - 24.1 * 3600)
        main = self.patch_main()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cde.run_cli([]), 0)
        main.assert_called_once()

    def test_nondefault_measurement_options_neither_read_nor_write_memo(self):
        options = {
            "cycles": ("--cycles", "1"),
            "cycle_hours": ("--cycle-hours", "1"),
            "archive_window_hours": ("--archive-window-hours", "9999"),
            "archive_time_budget": ("--archive-time-budget", "1"),
            "archive_hard_ceiling": ("--archive-hard-ceiling", "1"),
            "second_retry_budget": ("--second-retry-budget", "1"),
            "dashboard_dir": ("--dashboard-dir", "other"),
        }
        self.store_memo()
        for name, argv in options.items():
            with self.subTest(option=name):
                args = cde._peek_lock_args(list(argv))
                self.assertFalse(cde.default_measurement_options(args))
                self.assertFalse(cde.pass_memo_eligible(args, "store", False, [], None))
                with mock.patch.object(cde, "main", return_value=0) as main:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(cde.run_cli(list(argv)), 0)
                    main.assert_called_once_with(list(argv))

    def test_force_runs_a_new_pass(self):
        self.store_memo()
        main = self.patch_main()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cde.run_cli(["--force"]), 0)
        main.assert_called_once_with(["--force"])

    def test_lane_now_and_no_lock_never_hit_the_memo(self):
        self.store_memo()
        for argv in (["--lane", "a:ws"], ["--now", "2026-12-29T00:00:00Z"],
                     ["--no-lock"]):
            with self.subTest(argv=argv):
                main = self.patch_main()
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cde.run_cli(argv), 0)
                main.assert_called_once()

    def test_ring_is_served_only_when_the_stored_pass_already_rang(self):
        self.store_memo(ring={"requested": True, "outcome": "posted"})
        main = self.patch_main()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            code = cde.run_cli(["--ring"])
        self.assertEqual(code, 2)
        main.assert_not_called()
        self.assertIn("deja traitee", err.getvalue())

    def test_ring_after_a_plain_pass_runs_a_signed_pass(self):
        self.store_memo()  # passe stockee sans --ring (outcome not-requested)
        main = self.patch_main()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cde.run_cli(["--ring"]), 0)
        main.assert_called_once_with(["--ring"])

    def test_invalid_author_is_not_served_from_memory(self):
        # `--author` explicite mais mal forme : passe par main, qui le refuse
        # en 1 — jamais un repli silencieux sur la memoire ou sur l'hote.
        self.store_memo()
        main = self.patch_main()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cde.run_cli(["--author", "pas-une-lane"]), 0)
        main.assert_called_once()


class CompletePassWritesTheMemo(_SeatCase):
    """Passe de store simulee (magasin et transport remplaces) : le resultat
    est retenu, la deuxieme lane le lit sans toucher au magasin, et la
    sonnerie du jour part UNE fois, signee de son auteur explicite."""

    def setUp(self):
        super().setUp()
        self.envfile = self.root / "seat.env"
        self.envfile.write_text(
            "MCP_PROXY_BEARER=test-bearer\n"
            "MCP_PROXY_BASE_URL=http://127.0.0.1:9\n", encoding="utf-8")
        self.dashboard = self.root / "escalation.md"
        self.dashboard.write_text(ESCALATION_DOC, encoding="utf-8")
        self.store_calls = []
        self.transport_calls = []

        def fake_store(url, bearer, **kwargs):
            self.store_calls.append(bearer)
            entries, errors = cde.load_entries([self.dashboard])
            return entries, errors, ["key"]

        def fake_transport(arguments, url, bearer, timeout=10.0, client=None,
                           **_kw):
            self.transport_calls.append(arguments)
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        self.fake_store = fake_store
        for patcher in (mock.patch.object(cde, "_store_loader", fake_store),
                        mock.patch.object(cde, "_load_transport",
                                          return_value=fake_transport)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        started = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.run_cli(argv)
        return code, out.getvalue(), err.getvalue(), time.monotonic() - started

    def test_store_pass_memo_second_lane_cheap_and_one_ring_a_day(self):
        # 1) Ligne 1 du siege : passe complete, signee par --author.
        code, out, err, _ = self.run_cli(
            ["--env-file", str(self.envfile), "--author", LANE])
        self.assertEqual(code, 2, err)
        self.assertEqual(len(self.store_calls), 1)
        memo_path = cde.seat_pass_path()
        self.assertTrue(memo_path.exists())
        stored = cde.read_seat_pass(memo_path)
        self.assertEqual(stored["seat"], "test-seat")
        self.assertEqual(stored["lane"], LANE)
        self.assertEqual(stored["exit"], 2)
        self.assertEqual(stored["ring"],
                         {"requested": False, "outcome": "not-requested"})
        self.assertEqual(stored["json"]["exit"], 2)
        self.assertIn("overdue=1", stored["text"])
        self.assertTrue(stored["measured_at"].endswith("Z"))
        self.assertFalse(cde.seat_lock_path().exists())

        # 2) Ligne 2 du siege, 0 lecture du magasin : le resultat de la 1re.
        cde._store_loader = lambda *a, **k: self.fail(
            "la deuxieme lane a relu le magasin au lieu de la memoire")
        code, out, err, elapsed = self.run_cli([])
        self.assertEqual(code, 2)
        self.assertEqual(out.count("RESULTAT EN MEMOIRE"), 2,
                         "en-tete et pied de sortie doivent le dire")
        self.assertIn(stored["measured_at"], out)
        self.assertIn(LANE, out)
        self.assertIn("sortie 2", out)
        self.assertIn("pas une mesure du moment", err)
        self.assertLess(elapsed, 5.0)

        # 3) --json : le document machine servi porte le bloc memo.
        code, out, err, _ = self.run_cli(["--json"])
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["memo"]["measured_lane"], LANE)
        self.assertEqual(payload["memo"]["measured_at"], stored["measured_at"])

        # 4) --ring demande : la passe stockee n'avait pas sonne -> passe
        # neuve, sonnerie signee --author ; une seule sonnerie au total.
        cde._store_loader = self.fake_store
        code, out, err, _ = self.run_cli(
            ["--ring", "--ring-bearer", "test-bearer", "--author", LANE])
        self.assertEqual(code, 2, err)
        self.assertEqual(len(self.transport_calls), 1)
        self.assertEqual(self.transport_calls[0]["author"],
                         {"machineId": "myia-po-2028",
                          "workspace": "roo-extensions"})
        stored = cde.read_seat_pass(memo_path)
        self.assertEqual(stored["ring"], {"requested": True,
                                          "outcome": "posted"})

        # 5) Une autre lane demande --ring dans l'heure : servie par la
        # memoire, aucune seconde sonnerie.
        cde._store_loader = lambda *a, **k: self.fail(
            "un --ring deja traite ne doit pas relire le magasin")
        code, out, err, elapsed = self.run_cli(
            ["--ring", "--ring-bearer", "test-bearer", "--author", "autre:ws"])
        self.assertEqual(code, 2)
        self.assertEqual(len(self.transport_calls), 1)
        self.assertIn("deja traitee", err)
        self.assertIn("RESULTAT EN MEMOIRE", out)
        self.assertLess(elapsed, 5.0)

    def test_nondefault_options_do_not_replace_existing_memo(self):
        self.store_memo()
        original = cde.seat_pass_path().read_bytes()
        options = [
            ["--cycles", "1"], ["--cycle-hours", "1"],
            ["--archive-window-hours", "9999"], ["--archive-time-budget", "1"],
            ["--archive-hard-ceiling", "1"], ["--second-retry-budget", "1"],
            ["--dashboard-dir", str(self.root)],
        ]
        for option in options:
            with self.subTest(option=option):
                before = len(self.store_calls)
                self.run_cli(["--env-file", str(self.envfile)] + option)
                self.assertEqual(len(self.store_calls), before + 1)
                self.assertEqual(cde.seat_pass_path().read_bytes(), original)

    def test_replay_never_writes_the_memo(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cde.main(["--dashboard-file", str(self.dashboard),
                      "--now", "2026-11-05T00:00:00Z", "--env-file", ""])
        self.assertFalse(cde.seat_pass_path().exists())

    def test_force_runs_a_new_store_pass_even_with_a_fresh_memo(self):
        self.run_cli(["--env-file", str(self.envfile), "--author", LANE])
        self.assertEqual(len(self.store_calls), 1)
        code, out, err, _ = self.run_cli(
            ["--force", "--env-file", str(self.envfile), "--author", LANE])
        self.assertEqual(code, 2, err)
        self.assertEqual(len(self.store_calls), 2)


class TwoProcessesOneSeat(_SeatCase):
    """Critere de fermeture au niveau des PROCESSUS : deux invocations du meme
    siege a moins d'une heure ; la deuxieme rend le resultat de la premiere en
    moins de 5 s, avec son heure et son code de sortie — sans magasin, sans
    reseau, sans bearer."""

    DRIVER = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('cde_driver', sys.argv[1])\n"
        "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
        "module.read_hkcu_env_pointer = lambda: None\n"
        "module.ORGAN_ENV_FILE = sys.argv[2]\n"
        "module._store_loader = lambda *a, **k: ([], [], ['key'])\n"
        "sys.exit(module.run_cli(sys.argv[3:]))\n"
    )

    def setUp(self):
        super().setUp()
        self.driver = self.root / "driver.py"
        self.driver.write_text(self.DRIVER, encoding="utf-8")
        self.envfile = self.root / "seat.env"
        self.envfile.write_text(
            "MCP_PROXY_BEARER=test-bearer\n"
            "MCP_PROXY_BASE_URL=http://127.0.0.1:9\n", encoding="utf-8")
        self.child_env = dict(
            os.environ,
            ORGAN_LOCK_DIR=str(self.root / "locks"),
            COMPUTERNAME="xproc-seat",
            ORGAN_CENSUS="0",
            PYTHONIOENCODING="utf-8",
            PYTHONDONTWRITEBYTECODE="1")
        for key in ("ORGAN_LOCK", "MCP_PROXY_BEARER", "MCP_PROXY_URL",
                    "MCP_PROXY_BASE_URL", cde.ORGAN_ENV_POINTER):
            self.child_env.pop(key, None)
        os.environ["COMPUTERNAME"] = "xproc-seat"

    def test_cached_output_survives_cp1252_redirect(self):
        cde.write_seat_pass(cde.seat_pass_path(), record(
            seat="xproc-seat", text="stored character ᵉ ⇒\n",
            json={"exit": 2, "reason": "ᵉ ⇒"}))
        env = self.child_env.copy()
        env["PYTHONIOENCODING"] = "cp1252"
        for extra in ([], ["--json"]):
            with self.subTest(extra=extra):
                output = self.root / "redirected.out"
                with output.open("wb") as out:
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPT), "--author", LANE, *extra],
                        env=env, stdout=out, stderr=subprocess.PIPE, timeout=30)
                self.assertEqual(proc.returncode, 2, proc.stderr.decode("utf-8", "replace"))
                text = output.read_bytes().decode("utf-8")
                self.assertIn("ᵉ ⇒", text)
                if extra:
                    self.assertEqual(json.loads(text)["exit"], 2)

    def test_second_process_returns_the_first_result_in_under_5_seconds(self):
        first = subprocess.run(
            [sys.executable, str(self.driver), str(SCRIPT),
             str(self.root / "absent.env"), "--env-file", str(self.envfile),
             "--author", "lane-one:ws"],
            env=self.child_env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(first.returncode, 0, first.stderr)
        memo = cde.read_seat_pass(cde.seat_pass_path())
        self.assertIsNotNone(memo, "la passe complete n'a pas ete retenue")
        self.assertEqual(memo["lane"], "lane-one:ws")
        self.assertEqual(memo["exit"], 0)

        started = time.monotonic()
        second = subprocess.run(
            [sys.executable, str(SCRIPT), "--env-file", "",
             "--author", "lane-two:ws"],
            env=self.child_env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)
        elapsed = time.monotonic() - started
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertLess(elapsed, 5.0)
        self.assertIn("RESULTAT EN MEMOIRE", second.stdout)
        self.assertIn("lane-one:ws", second.stdout)
        self.assertIn(memo["measured_at"], second.stdout)
        self.assertIn("sortie 0", second.stdout.splitlines()[0])
        self.assertIn("PAS une mesure du moment", second.stdout.splitlines()[0])
        self.assertIn("resultat en memoire", second.stderr)
        self.assertFalse(cde.seat_lock_path().exists())


if __name__ == "__main__":
    unittest.main()
