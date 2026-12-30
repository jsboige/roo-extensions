#!/usr/bin/env python3
"""test_degraded_escalations_lock.py — le verrou mono-observateur par siege (#5019).

Mesure fondatrice (po-2023, 30/11 00:04Z) : quatre passes du meme siege
lisaient le meme magasin en meme temps, sans aucun verrou dans l'organe. Ces
tests couvrent le contrat pose dans `check-degraded-escalations.py` :

- une passe tient le verrou, une seconde sort en `4` (busy) — jamais `0` ;
- un bail expire chasse un porteur mort (et un vol est atomique) ;
- la liberation ne supprime que SON verrou (jeton), jamais celui d'un vol ;
- le rejeu (--dashboard-file), --selftest et -h/--help ne verrouillent pas ;
- le fichier de verrou ne porte AUCUN argv, donc aucun bearer.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI.
"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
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

    def test_invalid_utf8_lock_is_unreadable(self):
        self.path().write_bytes(b"\xffinvalid")
        self.assertIsNone(cde.read_seat_lock(self.path()))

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

    # --- Suivi #5021, reserve 1 : course entre deux voleurs ---------------

    def write_stale(self):
        self.path().write_text(json.dumps({
            "token": "dead", "pid": 424242, "seat": "test-seat",
            "started_at": cde._utc_iso(1.0), "started_epoch": 1.0,
            "ring": False, "interpreter": "x", "script": "x"}), encoding="utf-8")

    def fresh_payload(self, token):
        return json.dumps({
            "token": token, "pid": 515151, "seat": "test-seat",
            "started_at": cde._utc_iso(9990.0), "started_epoch": 9990.0,
            "ring": True, "interpreter": "x", "script": "x"})

    def racing_replace(self):
        """os.replace qui laisse un AUTRE voleur passer juste avant : il a
        chasse le verrou perime et pose le sien, frais (jeton fresh-A)."""
        real_replace = os.replace
        state = {"raced": False}

        def replace(src, dst):
            if not state["raced"] and str(src) == str(self.path()):
                state["raced"] = True
                os.unlink(src)
                Path(src).write_text(self.fresh_payload("fresh-A"),
                                     encoding="utf-8")
            return real_replace(src, dst)
        return replace

    def leftovers(self):
        return sorted(p.name for p in self.root.iterdir()
                      if ".stale." in p.name)

    def test_steal_race_restores_the_fresh_lock_and_stays_busy(self):
        # B lit le verrou perime « dead » ; A le chasse et pose « fresh-A » ;
        # le os.replace de B deplace alors le verrou FRAIS de A. Avant le
        # suivi, B supprimait ce verrou et acquerait : deux porteurs.
        self.write_stale()
        with mock.patch.object(cde.os, "replace", self.racing_replace()):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=10, now_epoch=10000.0)
        self.assertIsNone(token, "B est devenu un second porteur")
        self.assertEqual(status["state"], "busy")
        self.assertEqual(status["steal_race"], "restored")
        self.assertEqual(status["holder"]["token"], "fresh-A")
        data = json.loads(self.path().read_text(encoding="utf-8"))
        self.assertEqual(data["token"], "fresh-A",
                         "le verrou frais de A n'a pas ete remis en place")
        self.assertEqual(self.leftovers(), [])

    def test_steal_race_never_overwrites_a_third_pass(self):
        # Pendant la remise, une troisieme passe C a pris la place libre : la
        # remise ne doit PAS ecraser son verrou ; elle le signale (lost).
        self.write_stale()
        real_link = os.link

        def link(src, dst):
            Path(dst).write_text(self.fresh_payload("third-C"),
                                 encoding="utf-8")
            return real_link(src, dst)
        with mock.patch.object(cde.os, "replace", self.racing_replace()), \
                mock.patch.object(cde.os, "link", link):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=10, now_epoch=10000.0)
        self.assertIsNone(token)
        self.assertEqual(status["state"], "busy")
        self.assertEqual(status["steal_race"], "lost")
        data = json.loads(self.path().read_text(encoding="utf-8"))
        self.assertEqual(data["token"], "third-C")
        self.assertEqual(self.leftovers(), [])

    # Revues po-2023 et web1 de #5036 : la branche SANS lien dur remplacait
    # par os.replace un verrou pose entre le test d'existence et le deplacement.

    def test_steal_race_without_hard_links_restores_by_exclusive_create(self):
        self.write_stale()

        def link(src, dst):
            raise OSError("hard links not supported")
        with mock.patch.object(cde.os, "replace", self.racing_replace()), \
                mock.patch.object(cde.os, "link", link):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=10, now_epoch=10000.0)
        self.assertIsNone(token)
        self.assertEqual(status["steal_race"], "restored")
        data = json.loads(self.path().read_text(encoding="utf-8"))
        self.assertEqual(data["token"], "fresh-A")
        self.assertEqual(self.leftovers(), [])

    def test_steal_race_without_hard_links_never_overwrites_a_third_pass(self):
        # C arrive apres l'echec du lien dur, juste avant l'ecriture de la
        # remise (os.replace dans l'ancien code, os.open exclusif dans le
        # nouveau) : la remise ne doit pas ecraser son verrou (lost).
        self.write_stale()
        lock = str(self.path())
        state = {"link_failed": False, "c_written": False}
        racing = self.racing_replace()
        real_open = os.open

        def third_pass_arrives():
            if state["link_failed"] and not state["c_written"]:
                state["c_written"] = True
                Path(lock).write_text(self.fresh_payload("third-C"),
                                      encoding="utf-8")

        def link(src, dst):
            state["link_failed"] = True
            raise OSError("hard links not supported")

        def replace(src, dst):
            if str(dst) == lock:
                third_pass_arrives()
            return racing(src, dst)

        def open_(file, flags, *args, **kwargs):
            if str(file) == lock:
                third_pass_arrives()
            return real_open(file, flags, *args, **kwargs)
        with mock.patch.object(cde.os, "replace", replace), \
                mock.patch.object(cde.os, "link", link), \
                mock.patch.object(cde.os, "open", open_):
            token, status = cde.acquire_seat_lock(
                self.path(), ring=False, lease_s=10, now_epoch=10000.0)
        self.assertIsNone(token)
        self.assertEqual(status["steal_race"], "lost")
        data = json.loads(self.path().read_text(encoding="utf-8"))
        self.assertEqual(data["token"], "third-C",
                         "la branche sans lien dur a ecrase le verrou de C")
        self.assertEqual(self.leftovers(), [])

    # --- Suivi #5021, reserve 2 : la liberation ne se tait plus -----------

    def flaky_unlink(self, failures):
        real_unlink = Path.unlink
        state = {"left": failures}

        def unlink(path_self, *args, **kwargs):
            if path_self == self.path() and state["left"] > 0:
                state["left"] -= 1
                raise PermissionError("sharing violation (fichier tenu ouvert)")
            return real_unlink(path_self, *args, **kwargs)
        return unlink

    def test_release_retries_a_refused_unlink(self):
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=3600)
        sleeps = []
        with mock.patch.object(Path, "unlink", self.flaky_unlink(2)), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            released = cde.release_seat_lock(self.path(), token,
                                             sleep=sleeps.append)
        self.assertTrue(released)
        self.assertFalse(self.path().exists())
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(err.getvalue(), "")

    def test_release_that_keeps_failing_says_so(self):
        # Avant le suivi : `except OSError: pass`, verrou laisse en place et
        # aucune trace — toutes les passes du siege rendaient 4 sans le dire.
        token, _ = cde.acquire_seat_lock(self.path(), ring=True, lease_s=3600)
        try:
            with mock.patch.object(Path, "unlink", self.flaky_unlink(99)), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                released = cde.release_seat_lock(
                    self.path(), token, attempts=3, sleep=lambda _s: None)
            self.assertFalse(released)
            self.assertTrue(self.path().exists())
            self.assertIn("NON libere", err.getvalue())
            self.assertIn(str(cde.LOCK_EXIT_BUSY), err.getvalue())
        finally:
            cde.release_seat_lock(self.path(), token)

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

    def test_help_does_not_lock(self):
        # #5258 : un --help ne mesure rien, il n'a rien a serialiser — il ne
        # prend pas le verrou, comme --selftest / --dashboard-file.
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                self.main_mock.reset_mock()
                with mock.patch.object(cde, "acquire_seat_lock",
                                       wraps=cde.acquire_seat_lock) as acquire:
                    self.assertEqual(cde.run_cli([flag]), 0)
                acquire.assert_not_called()
                self.main_mock.assert_called_once_with([flag])

    def test_help_is_served_while_the_lock_is_held(self):
        # #5258, symptome mesure (po-2028, 09/12) : le verrou enveloppe
        # `main`, donc `parse_args` — un `--help` rendait 4 (busy) au lieu de
        # l'aide. Aucun appelant ne doit lire « verrou tenu » pour un --help.
        held, _ = cde.acquire_seat_lock(self.lock_file(), ring=True,
                                        lease_s=3600)
        self.assertIsNotNone(held)
        try:
            for flag in ("-h", "--help"):
                with self.subTest(flag=flag):
                    self.main_mock.reset_mock()
                    self.assertEqual(cde.run_cli([flag]), 0)
                    self.main_mock.assert_called_once_with([flag])
            self.assertTrue(self.lock_file().exists(),
                            "--help a touche au verrou du porteur")
        finally:
            cde.release_seat_lock(self.lock_file(), held)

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


class CrossProcessLock(unittest.TestCase):
    """Suivi #5021, reserve 4 : deux VRAIS processus. Les tests ci-dessus
    tiennent le verrou depuis le processus de test lui-meme
    (`holder.pid == os.getpid()`) ; celui-ci fait tenir le verrou par un
    processus enfant et lance l'organe reel dans un troisieme."""

    CHILD = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('cde_child', sys.argv[1])\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "p = m.seat_lock_path()\n"
        "token, st = m.acquire_seat_lock(p, ring=False, lease_s=3600)\n"
        "print('HELD' if token else 'FAIL ' + str(st.get('state')), flush=True)\n"
        "sys.stdin.readline()\n"
        "print('RELEASED' if m.release_seat_lock(p, token) else 'KEPT', flush=True)\n"
    )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.locks = Path(self.tmp.name) / "locks"
        # Si le verrou ne mordait pas, l'organe reel tournerait : repertoire
        # partage vide, aucun bearer, `--env-file ""` — jamais la config du
        # siege ni le reseau.
        self.env = dict(os.environ, ORGAN_LOCK_DIR=str(self.locks),
                        ROOSYNC_SHARED_PATH=str(Path(self.tmp.name) / "shared"),
                        MCP_PROXY_BEARER="", COMPUTERNAME="xproc-seat",
                        PYTHONIOENCODING="utf-8")
        self.env.pop("ORGAN_LOCK", None)

    def test_second_process_exits_busy_with_the_holder_trace(self):
        child = subprocess.Popen(
            [sys.executable, "-c", self.CHILD, str(SCRIPT)], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            encoding="utf-8")
        try:
            self.assertEqual(child.stdout.readline().strip(), "HELD")
            busy = subprocess.run(
                [sys.executable, str(SCRIPT), "--env-file", ""], env=self.env,
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
            self.assertEqual(busy.returncode, cde.LOCK_EXIT_BUSY, busy.stderr)
            self.assertIn(f"pid {child.pid}", busy.stderr)
            child.stdin.write("\n")
            child.stdin.flush()
            self.assertEqual(child.stdout.readline().strip(), "RELEASED")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=30)
            child.stdin.close()
            child.stdout.close()
        self.assertEqual(list(self.locks.iterdir()), [],
                         "verrou ou tombe laisse apres liberation")

    def test_help_exits_zero_while_the_lock_is_held(self):
        # #5258, mesure fondatrice (po-2028, 09/12 08:14Z) : le meme appel
        # `--help` rendait 4 sous verrou et 0 verrou libre. Un appelant qui
        # sonde l'organe doit lire « l'organe repond » (0), pas « rien n'a
        # ete mesure » (4) pour une passe qui ne mesure rien.
        child = subprocess.Popen(
            [sys.executable, "-c", self.CHILD, str(SCRIPT)], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            encoding="utf-8")
        try:
            self.assertEqual(child.stdout.readline().strip(), "HELD")
            helped = subprocess.run(
                [sys.executable, str(SCRIPT), "--help"], env=self.env,
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
            self.assertEqual(helped.returncode, 0, helped.stderr)
            self.assertIn("usage:", helped.stdout)
            self.assertNotIn("tient le verrou", helped.stderr)
            self.assertEqual(len(list(self.locks.iterdir())), 1,
                             "--help a touche au verrou du porteur")
            child.stdin.write("\n")
            child.stdin.flush()
            self.assertEqual(child.stdout.readline().strip(), "RELEASED")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=30)
            child.stdin.close()
            child.stdout.close()
        self.assertEqual(list(self.locks.iterdir()), [],
                         "verrou ou tombe laisse apres liberation")


if __name__ == "__main__":
    unittest.main()
