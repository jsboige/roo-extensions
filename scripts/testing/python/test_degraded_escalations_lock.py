#!/usr/bin/env python3
"""test_degraded_escalations_lock.py — le verrou mono-observateur par siege (#5019).

Mesure fondatrice (po-2023, 30/11 00:04Z) : quatre passes du meme siege
lisaient le meme magasin en meme temps, sans aucun verrou dans l'organe. Ces
tests couvrent le contrat pose dans `check-degraded-escalations.py` :

- une passe tient le verrou, une seconde sort en `4` (busy) — jamais `0` ;
- un bail expire chasse un porteur mort (et un vol est atomique) ;
- la liberation ne supprime que SON verrou (jeton), jamais celui d'un vol ;
- le rejeu (--dashboard-file) et --selftest ne verrouillent pas ;
- le fichier de verrou ne porte AUCUN argv, donc aucun bearer.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI.
"""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "diagnostic" / "check-degraded-escalations.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations_lock", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()


class SeatLockHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ["ORGAN_LOCK_DIR"] = str(self.root)
        os.environ.pop("ORGAN_LOCK", None)
        os.environ["COMPUTERNAME"] = "test-seat"

    def path(self):
        return cde.seat_lock_path()

    def test_acquire_then_release_clears_the_file(self):
        token, status = cde.acquire_seat_lock(
            self.path(), ring=True, lease_s=3600)
        self.assertIsNotNone(token)
        self.assertEqual(status["state"], "acquired")
        self.assertTrue(self.path().exists())
        cde.release_seat_lock(self.path(), token)
        self.assertFalse(self.path().exists())

    def test_lock_file_carries_no_argv_and_no_secret(self):
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=3600)
        try:
            data = json.loads(self.path().read_text(encoding="utf-8"))
        finally:
            cde.release_seat_lock(self.path(), token)
        # Une trace SANS argv : un --ring-bearer en ligne de commande ne doit
        # jamais atterrir dans un fichier lisible par tout le siege.
        self.assertNotIn("argv", data)
        self.assertEqual(data["seat"], "test-seat")
        self.assertTrue(data["ring"])
        self.assertIsInstance(data["pid"], int)
        self.assertIn("started_at", data)

    def test_second_pass_is_busy_while_held(self):
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=3600)
        try:
            token2, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=3600)
        finally:
            cde.release_seat_lock(self.path(), token)
        self.assertIsNone(token2)
        self.assertEqual(status["state"], "busy")
        self.assertEqual(status["holder"]["pid"], os.getpid())

    def test_expired_lease_is_stolen(self):
        # Un porteur mort : fichier present, debut plus vieux que le bail.
        self.root.mkdir(parents=True, exist_ok=True)
        now = 1_000_000.0
        self.path().write_text(json.dumps({
            "token": "dead", "pid": 424242, "seat": "test-seat",
            "started_at": cde._utc_iso(now - 7200),
            "started_epoch": now - 7200, "ring": True,
            "interpreter": "x", "script": "x"}), encoding="utf-8")
        token, status = cde.acquire_seat_lock(
            self.path(), ring=False, lease_s=3600, now_epoch=now)
        try:
            self.assertIsNotNone(token)
            self.assertEqual(status["state"], "acquired")
            data = json.loads(self.path().read_text(encoding="utf-8"))
            self.assertNotEqual(data["token"], "dead")
        finally:
            cde.release_seat_lock(self.path(), token)

    def _fresh_holder(self, now, seat="test-seat", pid=424242):
        self.root.mkdir(parents=True, exist_ok=True)
        self.path().write_text(json.dumps({
            "token": "held", "pid": pid, "seat": seat,
            "started_at": cde._utc_iso(now - 60),
            "started_epoch": now - 60, "ring": False,
            "interpreter": "x", "script": "x"}), encoding="utf-8")

    def test_dead_holder_of_this_seat_is_stolen_inside_the_lease(self):
        # ai-01 30/11 : porteur tue a 17:04Z, bail jusqu'a 19:04Z, chaque
        # passe sortait en 4. Un PID mort du MEME siege se reprend tout de suite.
        now = 1_000_000.0
        self._fresh_holder(now)
        with mock.patch.object(cde, "_pid_alive", return_value=False):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=7200, now_epoch=now)
        try:
            self.assertIsNotNone(token)
            self.assertEqual(status["state"], "acquired")
        finally:
            cde.release_seat_lock(self.path(), token)

    def test_live_or_unknown_holder_keeps_the_lease(self):
        now = 1_000_000.0
        for alive in (True, None):
            with self.subTest(alive=alive):
                self._fresh_holder(now)
                with mock.patch.object(cde, "_pid_alive", return_value=alive):
                    token, status = cde.acquire_seat_lock(
                        self.path(), ring=False, lease_s=7200, now_epoch=now)
                self.assertIsNone(token)
                self.assertEqual(status["state"], "busy")

    def test_holder_of_another_seat_is_never_judged_by_local_pid(self):
        # Un PID n'a de sens que sur sa machine : le verrou d'un autre siege
        # (repertoire partage via ORGAN_LOCK_DIR) garde son bail.
        now = 1_000_000.0
        self._fresh_holder(now, seat="other-seat")
        with mock.patch.object(cde, "_pid_alive", return_value=False) as probe:
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=7200, now_epoch=now)
        self.assertIsNone(token)
        self.assertEqual(status["state"], "busy")
        probe.assert_not_called()

    def test_lock_of_a_really_dead_process_is_reclaimed(self):
        # Sans mock : un vrai processus fini, verrou frais a son PID.
        import subprocess
        import sys
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        now = 1_000_000.0
        self._fresh_holder(now, pid=child.pid)
        token, status = cde.acquire_seat_lock(
            self.path(), ring=False, lease_s=7200, now_epoch=now)
        try:
            self.assertEqual(status["state"], "acquired")
        finally:
            cde.release_seat_lock(self.path(), token)

    def test_pid_alive_measures_real_processes(self):
        import subprocess
        import sys
        self.assertIs(cde._pid_alive(os.getpid()), True)
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        self.assertIs(cde._pid_alive(child.pid), False)
        for junk in (None, "x", 0, -5):
            self.assertIsNone(cde._pid_alive(junk))

    def test_release_does_not_delete_a_stolen_lock(self):
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=1.0)
        holder = cde.read_seat_lock(self.path())
        # Un voleur prend le verrou une fois le bail depasse.
        future = holder["started_epoch"] + 10.0
        token2, status = cde.acquire_seat_lock(
            self.path(), ring=False, lease_s=1.0, now_epoch=future)
        self.assertIsNotNone(token2)
        self.assertEqual(status["state"], "acquired")
        # Le perdant ne doit PAS effacer le verrou du gagnant.
        cde.release_seat_lock(self.path(), token)
        self.assertTrue(self.path().exists(),
                        "release d'un jeton perime a efface le verrou du voleur")
        cde.release_seat_lock(self.path(), token2)

    def test_bounded_wait_then_busy(self):
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=3600)
        try:
            token2, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=3600, wait_s=0.001,
                sleep=lambda _s: None)
        finally:
            cde.release_seat_lock(self.path(), token)
        self.assertIsNone(token2)
        self.assertEqual(status["state"], "busy")

    def test_unremovable_stale_lock_does_not_spin(self):
        # Verrou perime mais os.replace refuse (fichier tenu ouvert) : on ne
        # boucle pas a vide — on rend busy avec la raison.
        self.path().write_text(json.dumps({
            "token": "dead", "pid": 424242, "seat": "test-seat",
            "started_at": cde._utc_iso(1.0), "started_epoch": 1.0,
            "ring": False, "interpreter": "x", "script": "x"}), encoding="utf-8")
        with mock.patch.object(cde.os, "replace",
                               side_effect=PermissionError("held open")):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=True, lease_s=10, now_epoch=10000.0)
        self.assertIsNone(token)
        self.assertEqual(status["state"], "busy")
        self.assertIn("stale_unremovable", status)

    def test_unwritable_lock_dir_is_fail_open(self):
        blocker = self.root / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        os.environ["ORGAN_LOCK_DIR"] = str(blocker / "locks")
        token, status = cde.acquire_seat_lock(
            self.path(), ring=False, lease_s=3600)
        self.assertIsNone(token)
        self.assertEqual(status["state"], "unavailable")


class RunCliGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ["ORGAN_LOCK_DIR"] = str(self.root)
        os.environ.pop("ORGAN_LOCK", None)
        os.environ["COMPUTERNAME"] = "test-seat"
        self.main = mock.patch.object(cde, "main", return_value=0)
        self.main_mock = self.main.start()
        self.addCleanup(self.main.stop)

    def lock_file(self):
        return cde.seat_lock_path()

    def test_dashboard_replay_does_not_lock(self):
        self.assertEqual(cde.run_cli(["--dashboard-file", "x.md"]), 0)
        self.main_mock.assert_called_once()
        self.assertFalse(self.lock_file().exists())

    def test_selftest_does_not_lock(self):
        self.assertEqual(cde.run_cli(["--selftest"]), 0)
        self.main_mock.assert_called_once()
        self.assertFalse(self.lock_file().exists())

    def test_no_lock_flag_bypasses(self):
        self.assertEqual(cde.run_cli(["--no-lock"]), 0)
        self.main_mock.assert_called_once()

    def test_env_disable_bypasses(self):
        os.environ["ORGAN_LOCK"] = "0"
        self.assertEqual(cde.run_cli([]), 0)
        self.main_mock.assert_called_once()

    def test_normal_pass_acquires_and_releases(self):
        self.assertEqual(cde.run_cli([]), 0)
        self.main_mock.assert_called_once()
        self.assertFalse(self.lock_file().exists(),
                         "le verrou n'a pas ete libere en fin de passe")

    def test_second_pass_exits_busy_without_running_main(self):
        held, _ = cde.acquire_seat_lock(self.lock_file(), ring=True,
                                        lease_s=3600)
        self.assertIsNotNone(held)
        try:
            self.assertEqual(cde.run_cli([]), cde.LOCK_EXIT_BUSY)
            self.main_mock.assert_not_called()
            self.assertTrue(self.lock_file().exists(),
                            "la passe busy a supprime le verrou du porteur")
        finally:
            cde.release_seat_lock(self.lock_file(), held)

    def test_busy_json_when_requested(self):
        held, _ = cde.acquire_seat_lock(self.lock_file(), ring=True,
                                        lease_s=3600)
        self.assertIsNotNone(held)
        try:
            self.assertEqual(cde.run_cli(["--json"]), cde.LOCK_EXIT_BUSY)
            self.main_mock.assert_not_called()
        finally:
            cde.release_seat_lock(self.lock_file(), held)

    def test_busy_code_is_four_and_unambiguous(self):
        self.assertEqual(cde.LOCK_EXIT_BUSY, 4)
        self.assertNotIn(cde.LOCK_EXIT_BUSY, (0, 1, 2, 3))


if __name__ == "__main__":
    unittest.main()
