#!/usr/bin/env python3
"""La sonnerie a SA propre borne : elle est le seul appel qui ECRIT.

Mesures (03/12, flotte) :
- lecture : po-2025, 870 appels en 900 s, 0,6 a 1,2 s l'unite, **maximum
  5,5 s, ZERO appel au-dela de la borne de 10 s** ; sur un store sain, un
  append de dashboard mesure UNE fois par lane : 2,4 s (PG 838 ms) et 3,4 s
  (ecriture 2,8 s, PG 1,07 s) ;
- ecriture lente, timeouts : po-2027, 14 timeouts sur sa passe `--ring` ;
  sur po-2025 (19:40Z), 2 timeouts `tools-call` a 10 010 ms et 10 128 ms,
  puis AUCUN code rendu : l'organe ne sort qu'en 0/1/2/3/4, et le -1 observe
  ne peut venir que d'un arret externe (un python arrete par Stop-Process
  porte le code Windows 0xFFFFFFFF, lu -1 par PowerShell) ;
- ecriture lente, MESUREE (rapportee par maintenance-46, premiere main sur
  po-2025, 30/10, PG de flotte mort ; non retrouvee dans les journaux
  locaux) : UN append a dure 670 832 ms et a rendu. Une borne a 90 s
  l'aurait coupee : 900 s est un choix place AU-DESSUS de cette seule
  mesure, pas une mesure.

Les deux chemins partageaient la meme borne (10 s). La dette, elle,
disparaissait derriere l'echec de sonnerie (exit 1) alors que la mesure
sortait AVANT.

Ce suite fixe le CONTRAT du correctif :
- l'ecriture de la sonnerie a sa propre borne (`--ring-write-timeout`) ;
- les lectures gardent la leur (`--ring-timeout`) ;
- la borne par defaut reste au-dessus de la seule ecriture lente mesuree ;
- un echec de sonnerie ne fait pas disparaitre la dette : le compte est dans
  la LIGNE, et le JSON garde le verdict (exit 2) meme quand le processus sort 1.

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
        "check_degraded_escalations_ring_write", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
# Exactement 2 cycles apres un post de 01:00Z, derive du defaut de l'organe
# (meme convention que test_check_degraded_escalations.py, #5444).
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")

# Le transport rend le dict JSON-RPC du resultat MCP sur un succes ; une CHAINE
# n'apparait que sur un rejet `isError` demande explicitement
# (`return_rejected_text=True`, detect-approval-stalls.py), et `publish_ring` la
# lit comme un echec. Une sentinelle texte valait tant que rien ne lisait le
# resultat (rx#5110) ; elle est fausse depuis le repli de rx#5113.
POSTED = {"content": [{"type": "text", "text": json.dumps(
    {"success": True, "action": "append"})}]}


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
        """Une escalade ECHUE (postee a 00:00Z, NOW = son echeance + 1 h)."""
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
                               return_value=self.transport(POSTED)), \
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

    def test_the_default_bound_sits_above_the_measured_slow_write(self):
        # Une borne sous la seule ecriture lente mesuree (670 832 ms, rendue)
        # couperait une sonnerie qui aboutit. Condition necessaire seulement :
        # une ecriture plus lente que la borne reste coupee, et la borne ne
        # dit rien de la chaine de proxy entre l'organe et le store.
        self.assertGreater(cde.DEFAULT_RING_WRITE_TIMEOUT_S,
                           cde.MEASURED_SLOWEST_APPEND_S)
        # Une passe saine ne doit pas survivre au bail de son propre verrou :
        # plafond mural de la passe + la borne d'ecriture restent sous le
        # bail (7200 s), sinon une autre passe reprendrait le verrou pendant
        # que la sonnerie attend encore. Non suffisant : la phase hors
        # archives n'est pas sous le plafond mural.
        self.assertLess(cde.DEFAULT_ARCHIVE_HARD_CEILING_S
                        + cde.DEFAULT_RING_WRITE_TIMEOUT_S,
                        cde.DEFAULT_LOCK_LEASE_S)

    def test_the_write_bound_is_settable(self):
        code, _out, _err = self.run_main("--ring-write-timeout", "42")
        self.assertEqual(code, 2)
        self.assertEqual(self.calls[0][1], 42.0)

    def test_a_non_exploitable_write_bound_falls_back_to_the_default(self):
        # 0 coupe toute reponse, -5 est illisible pour le transport, nan/inf
        # ne bornent rien : aucun de ces quatre n'est une borne. Le defaut
        # s'applique, et le WARNING va sur stderr — `parser.error` sortirait 2,
        # qui est le code de « echeance due ».
        for value in ("0", "-5", "nan", "inf"):
            with self.subTest(value=value):
                self.calls.clear()
                code, out, err = self.run_main("--ring-write-timeout", value)
                self.assertEqual(code, 2)
                self.assertEqual(self.calls[0][1],
                                 cde.DEFAULT_RING_WRITE_TIMEOUT_S)
                self.assertIn("--ring-write-timeout", err)
                self.assertIn("WARNING", err)
                # stdout porte le rapport : le WARNING n'y entre jamais.
                self.assertNotIn("WARNING", out)

    def test_a_non_exploitable_read_bound_falls_back_too(self):
        # La borne de LECTURE suit la meme regle (le contrat est commun) :
        # le drapeau est nomme dans le WARNING, preuve que le clamp a couru.
        code, _out, err = self.run_main("--ring-timeout", "0")
        self.assertEqual(code, 2)
        self.assertIn("--ring-timeout", err)
        self.assertIn(f"defaut {cde.DEFAULT_RING_TIMEOUT_S:g} s", err)
        # Et l'ecriture n'a pas herite du clamp de lecture : sa propre borne
        # reste son propre defaut.
        self.assertEqual(self.calls[0][1], cde.DEFAULT_RING_WRITE_TIMEOUT_S)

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
