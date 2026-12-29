#!/usr/bin/env python3
"""La ligne temoin de la sonnerie doit tenir SEULE sur SA ligne, APRES le
rapport (#5149).

Mesure (06/12, po-2028) : une lane recupere les deux flux de l'organe dans
le meme fichier (`> fichier 2>&1`). Le rapport part sur stdout, mis en
tampon des qu'il est redirige ; la ligne temoin (`ring: …`, ou `ERROR: la
sonnerie N'EST PAS partie …`) part sur stderr, qui ne l'est pas. Elle est
donc ecrite AVANT la derniere tranche du rapport. Deux formes, mesurees
toutes deux depuis po-2024 sur l'organe d'avant le correctif :

- rapport plus long que le tampon de stdout (8192 octets) : la ligne
  temoin se colle au bout d'une ligne du rapport, coupee par le bord du
  tampon — la forme de l'issue, vue pour chaque taille de 63 a 260
  escalades ;
- rapport plus court : rien n'est encore sorti, elle precede tout le
  rapport.

Une lecture ligne par ligne (`grep '^ring:'`) ne voit ni l'une ni l'autre,
et la lane ne peut plus distinguer « sonnerie deja sonnee dans la tranche »
de « sonnerie non partie ».

Le tampon de stdout de l'enfant est FIXE par le driver, à la taille que le
test lui donne. Sa taille par défaut dépend de l'interpréteur et de la
plateforme : 8192 octets sous Python 3.13, 131072 sous 3.14 (le `python3`
du runner de CI). Un fixture bâti sur `io.DEFAULT_BUFFER_SIZE` du processus
de test a cassé en CI sans que le contrat change (revue ai-01, rx#5150) :
ici la garde compare la sortie au tampon RÉEL de l'enfant.

Cette suite fixe le CONTRAT du correctif, AU NIVEAU DES DESCRIPTEURS : un
vrai sous-processus, stdout et stderr dans le MEME tube. Un `redirect_stdout`
sur un `StringIO` ne verrait rien — un `StringIO` n'a pas de tampon.

Aucun reseau, aucune config de siege : le transport est remplace DANS le
processus enfant, `--env-file ""` coupe tout pointeur de siege, et `main`
ne prend pas le verrou (#5019).

Stdlib `unittest` seulement : `unittest discover -s scripts/testing/python`
tourne en CI sur ubuntu.
"""

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")


def _organ_defaults():
    """L'organe charge sans etre execute : l'entree `run_cli` est sous __main__."""
    spec = importlib.util.spec_from_file_location("cde_witness_defaults", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_CDE = _organ_defaults()
# Exactement 2 cycles apres un post de 01:00Z, derive du defaut de l'organe
# (meme convention que test_check_degraded_escalations.py, #5444).
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=_CDE.DEFAULT_CYCLES * _CDE.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")

# Tailles du tampon de stdout de l'enfant, en octets (fixées par le driver).
# 8192 : défaut de Python 3.13, la taille des sièges qui ont mesuré le
# collage. 131072 : défaut de Python 3.14, l'interpréteur du runner de CI.
STDOUT_BUFFER_BYTES = 8192
STDOUT_BUFFER_BYTES_PYTHON_314 = 131072
# Variable d'environnement qui porte cette taille à l'enfant.
STDOUT_BUFFER_ENV = "CDE_WITNESS_STDOUT_BUFFER_BYTES"


def lanes_for(buffer_bytes):
    """Assez de lanes pour que le rapport dépasse deux fois le tampon.

    Compté bas : 100 octets par lane (mesuré : ~130 sur le runner, 26104
    octets pour 200 lanes). La garde du test s'en assure — un rapport qui
    maigrirait échouerait haut, pas en silence.
    """
    return math.ceil((2 * buffer_bytes + 4096) / 100)

# Le processus enfant charge l'organe et remplace son transport : la sonnerie
# « part » sans qu'aucun appel sorte de la machine. argv : organe, fichier
# d'environnement de siège (jamais lu : inexistant), issue du transport, puis
# les arguments de l'organe.
# L'auteur de la sonnerie est résolu, comme depuis un checkout git. Depuis un
# répertoire hors dépôt, l'organe écrit un WARNING sur stderr juste avant la
# ligne témoin : elle se collerait à la ligne de ce WARNING et non à celle du
# rapport — la forme de l'issue ne serait pas reproduite.
DRIVER = r'''
import importlib.util, io, json, os, sys

# Tampon de stdout FIXE par le test : le defaut depend de l'interprete et de
# la plateforme, et le contrat ne doit pas en dependre. detach() deux fois
# laisse les deux couches d'origine sans flux : aucune ne fermera le
# descripteur 1 en dessous du nouveau tampon.
encoding, errors = sys.stdout.encoding, sys.stdout.errors
raw = sys.stdout.detach().detach()
sys.stdout = io.TextIOWrapper(
    io.BufferedWriter(raw, int(os.environ["@@STDOUT_BUFFER_ENV@@"])),
    encoding=encoding, errors=errors)

spec = importlib.util.spec_from_file_location("cde_witness", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

# Un test ne lit JAMAIS la config reelle du siege (#4901).
module.read_hkcu_env_pointer = lambda: None
module.ORGAN_ENV_FILE = sys.argv[2]
# #5232 seat-pass : l'auteur de la sonnerie se donne en argument explicite
# (`--author lane-test:ws`, ajoute par run_organ) — plus de deduction du cwd.


def transport(arguments, url, bearer, timeout=10.0, client=None, **_kw):
    if sys.argv[3] == "none":
        return None
    text = json.dumps({"success": True, "action": "append"})
    return {"content": [{"type": "text", "text": text}]}


module._load_transport = lambda: transport
sys.exit(module.main(sys.argv[4:]))
'''.replace("@@STDOUT_BUFFER_ENV@@", STDOUT_BUFFER_ENV)


class WitnessLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.driver = self.root / "driver.py"
        self.driver.write_text(DRIVER, encoding="utf-8")

    def dashboard(self, lanes=1):
        """`lanes` escalades ÉCHUES : postées à 00:00Z, NOW = leur échéance + 1 h."""
        entries = []
        for index in range(lanes):
            lane = "a|ws" if lanes == 1 else f"lane{index:03d}|ws"
            entries.append(f"### [2026-11-03T00:00:00.000Z] {lane}\n\n"
                           f"[DEGRADED] mcp muet n{index}\n\n")
        path = self.root / f"escalations-{lanes}.md"
        path.write_text("".join(entries), encoding="utf-8")
        return path

    def run_organ(self, lanes=1, transport_result="posted", *extra,
                  stdout_buffer=STDOUT_BUFFER_BYTES):
        """Le flux FUSIONNÉ, comme `> fichier 2>&1` l'écrit.

        `stdout_buffer` : la taille du tampon de stdout de l'enfant, en octets.
        """
        env = dict(os.environ)
        # Ni tampon vide (`-u`, PYTHONUNBUFFERED) : stdout est mis en tampon,
        # à la taille fixée par le driver — c'est le contrat éprouvé.
        env.pop("PYTHONUNBUFFERED", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("ORGAN_ENV_FILE", None)
        env[STDOUT_BUFFER_ENV] = str(stdout_buffer)
        argv = [sys.executable, str(self.driver), str(SCRIPT),
                str(self.root / "no-seat-default.env"), transport_result,
                "--dashboard-file", str(self.dashboard(lanes)),
                "--now", NOW, "--ring", "--ring-bearer", "bearer-test",
                "--author", "lane-test:ws", "--env-file", "", *extra]
        proc = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=str(self.root), env=env, timeout=120)
        return proc.returncode, proc.stdout.decode("utf-8", errors="replace")

    def assert_witness_after_the_report(self, text, witness, verdict):
        lines = text.splitlines()
        # La ligne collee, pas tout le rapport : la fin des lignes qui
        # portent le temoin suffit a voir ou le bord du tampon est tombe.
        holding = [line for line in lines if witness in line]
        self.assertEqual(
            holding, [witness],
            "la ligne temoin n'est pas seule sur sa ligne : "
            f"{[line[-100:] for line in holding]!r}")
        self.assertIn(verdict, lines, f"verdict introuvable : {lines[-12:]!r}")
        self.assertLess(
            lines.index(verdict), lines.index(witness),
            "la ligne temoin precede la fin du rapport")

    def test_short_report_text(self):
        code, text = self.run_organ()
        self.assertEqual(code, 2)
        self.assert_witness_after_the_report(
            text,
            "ring: sonnerie ASK-USER postee sur le dashboard global "
            "(1 escalade(s))",
            "1 echeance(s) depassee(s) sans [REPAIRED] — "
            "overdue=1 waiting=0 repaired=0")

    def assert_long_report(self, lanes, buffer_bytes):
        """La forme de l'issue : le rapport depasse le tampon, et stdout a
        vide un bord MI-LIGNE quand la ligne temoin part — elle se colle au
        bout de la ligne coupee. Si le bord tombe en debut de ligne (forme
        voisine, non observee), c'est l'assertion d'ordre qui la voit.
        Garde du fixture : la sortie depasse deux fois le tampon de l'enfant.
        """
        code, text = self.run_organ(lanes, stdout_buffer=buffer_bytes)
        self.assertEqual(code, 2)
        self.assertGreater(len(text.encode("utf-8")), 2 * buffer_bytes,
                           f"rapport trop court pour {lanes} lanes")
        self.assert_witness_after_the_report(
            text,
            f"ring: sonnerie ASK-USER postee sur le dashboard global "
            f"({lanes} escalade(s))",
            f"{lanes} echeance(s) depassee(s) sans [REPAIRED] — "
            f"overdue={lanes} waiting=0 repaired=0")

    def test_report_longer_than_the_stdout_buffer(self):
        self.assert_long_report(200, STDOUT_BUFFER_BYTES)

    def test_report_longer_than_a_128_kib_buffer(self):
        # Le defaut de Python 3.14 (CI). Un rapport de 200 lanes (26 Ko) ne
        # le franchit pas : sans le vidage, la ligne temoin y precederait tout
        # le rapport. Ici il le depasse deux fois — la forme de l'issue.
        self.assert_long_report(lanes_for(STDOUT_BUFFER_BYTES_PYTHON_314),
                                STDOUT_BUFFER_BYTES_PYTHON_314)

    def test_json_report_stays_one_document(self):
        # Sortie machine : le document JSON d'abord, ENTIER ; la ligne temoin
        # apres lui, seule sur sa ligne — jamais devant ou dans le document.
        code, text = self.run_organ(1, "posted", "--json")
        self.assertEqual(code, 2)
        start = text.index("{")
        payload, end = json.JSONDecoder().raw_decode(text[start:])
        self.assertEqual(payload["exit"], 2)
        after = [line for line in text[start + end:].splitlines() if line]
        self.assertEqual(
            after[:1],
            ["ring: sonnerie ASK-USER postee sur le dashboard global "
             "(1 escalade(s))"],
            f"la ligne temoin n'est pas la premiere ligne apres le JSON : "
            f"{after[:6]!r}")

    def test_failed_ring_witness(self):
        code, text = self.run_organ(transport_result="none")
        self.assertEqual(code, 1)
        self.assert_witness_after_the_report(
            text,
            "ERROR: la sonnerie N'EST PAS partie (transport, borne "
            "900 s) — 1 echeance(s) depassee(s) reste(nt) due(s) ; "
            "relancer au cycle suivant",
            "1 echeance(s) depassee(s) sans [REPAIRED] — "
            "overdue=1 waiting=0 repaired=0")


if __name__ == "__main__":
    unittest.main()
