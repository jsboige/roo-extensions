#!/usr/bin/env python3
"""La sonnerie a SA propre borne : elle est le seul appel qui ECRIT.

Mesures (03/12, flotte) :
- lecture : po-2025, 870 appels en 900 s, 0,6 a 1,2 s l'unite, **maximum
  5,5 s, ZERO appel au-dela de la borne de 10 s** ; un append de dashboard
  reel sur ce siege : 2,4 s ;
- ecriture : 14 timeouts sur la passe `--ring` de po-2027 ; sur po-2025
  (19:40Z), 2 timeouts `tools-call` a 10 010 ms et 10 128 ms, puis AUCUN
  code rendu : l'organe ne sort qu'en 0/1/2/3/4, et le -1 observe ne peut
  venir que d'un arret externe (un python arrete par Stop-Process porte le
  code Windows 0xFFFFFFFF, lu -1 par PowerShell). La duree REELLE d'une
  ecriture lente n'est mesuree nulle part : la borne de 10 s l'a toujours
  coupee avant — 90 s est un choix borne, pas une mesure.

Les deux chemins partageaient la meme borne (10 s). La dette, elle,
disparaissait derriere l'echec de sonnerie (exit 1) alors que la mesure
sortait AVANT.

Ce suite fixe le CONTRAT du correctif :
- l'ecriture de la sonnerie a sa propre borne (`--ring-write-timeout`) ;
- les lectures gardent la leur (`--ring-timeout`) ;
- un echec de sonnerie ne fait pas disparaitre la dette : le compte est dans
  l'EIGNE, et le JSON garde le verdict (exit 2) meme quand le processus sort 1.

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
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_degraded_escalations_ring_write", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
NOW = "2026-11-03T09:00:00Z"


class RingWriteBound(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # #4901 : un test ne lit JAMAIS la config reelle du siege.
        for patcher in (
                mock.patch.dict(os.environ),
                mock.patch.object(cde, "read_hkcu_env_pointer",
                                  return_value=None),
                mock.patch.object(cde, "ORGAN_ENV_FILE",
                                  self.root / "no-seat-default.env")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)
        self.calls = []

    def dashboard(self):
        """Une escalade ECHUE (postee 9 h avant NOW, echeance a +8 h)."""
        path = self.root / "escalation.md"
        path.write_text(
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n",
            encoding="utf-8")
        return path

    def transport(self, result):
        def call(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            self.calls.append((arguments, timeout))
            return result
        return call

    def run_main(self, *extra):
        argv = ["--dashboard-file", str(self.dashboard()),
                "--now", NOW, "--ring", "--ring-bearer", "bearer-test",
                "--env-file", ""]
        argv += list(extra)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cde, "_load_transport",
                               return_value=self.transport("posted")), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cde.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_the_write_has_its_own_bound(self):
        code, _out, _err = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(len(self.calls), 1)
        _arguments, timeout = self.calls[0]
        self.assertEqual(timeout, cde.DEFAULT_RING_WRITE_TIMEOUT_S)
        # La lecture garde la sienne : deux bornes, deux durees.
        self.assertNotEqual(cde.DEFAULT_RING_WRITE_TIMEOUT_S,
                            cde.DEFAULT_RING_TIMEOUT_S)

    def test_the_write_bound_is_settable(self):
        code, _out, _err = self.run_main("--ring-write-timeout", "42")
        self.assertEqual(code, 2)
        self.assertEqual(self.calls[0][1], 42.0)

    def test_a_failed_ring_reports_the_debt_and_still_exits_1(self):
        self.transport_result = None
        argv = ["--dashboard-file", str(self.dashboard()),
                "--now", NOW, "--ring", "--ring-bearer", "bearer-test",
                "--env-file", ""]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cde, "_load_transport",
                               return_value=self.transport(None)), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cde.main(argv)
        self.assertEqual(code, 1)
        self.assertIn("N'EST PAS partie", err.getvalue())
        # La dette ne disparait pas derriere l'echec de sonnerie.
        self.assertIn("1 echeance(s) depassee(s)", err.getvalue())

    def test_the_json_keeps_the_verdict_when_the_ring_fails(self):
        argv = ["--dashboard-file", str(self.dashboard()),
                "--now", NOW, "--ring", "--ring-bearer", "bearer-test",
                "--env-file", "", "--json"]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cde, "_load_transport",
                               return_value=self.transport(None)), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cde.main(argv)
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        # Le rapport sort AVANT la tentative de sonnerie : le verdict reste.
        self.assertEqual(payload["exit"], 2)
        self.assertEqual(payload["totals"]["overdue"], 1)


if __name__ == "__main__":
    unittest.main()
