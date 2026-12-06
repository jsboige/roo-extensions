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

Cette suite fixe le CONTRAT du correctif, AU NIVEAU DES DESCRIPTEURS : un
vrai sous-processus, stdout et stderr dans le MEME tube. Un `redirect_stdout`
sur un `StringIO` ne verrait rien — un `StringIO` n'a pas de tampon.

Aucun reseau, aucune config de siege : le transport est remplace DANS le
processus enfant, `--env-file ""` coupe tout pointeur de siege, et `main`
ne prend pas le verrou (#5019).

Stdlib `unittest` seulement : `unittest discover -s scripts/testing/python`
tourne en CI sur ubuntu.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")

NOW = "2026-11-03T09:00:00Z"

# Le processus enfant charge l'organe et remplace son transport : la sonnerie
# « part » sans qu'aucun appel sorte de la machine. argv : organe, fichier
# d'environnement de siège (jamais lu : inexistant), issue du transport, puis
# les arguments de l'organe.
# L'auteur de la sonnerie est résolu, comme depuis un checkout git. Depuis un
# répertoire hors dépôt, l'organe écrit un WARNING sur stderr juste avant la
# ligne témoin : elle se collerait à la ligne de ce WARNING et non à celle du
# rapport — la forme de l'issue ne serait pas reproduite.
DRIVER = r'''
import importlib.util, json, sys

spec = importlib.util.spec_from_file_location("cde_witness", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

# Un test ne lit JAMAIS la config reelle du siege (#4901).
module.read_hkcu_env_pointer = lambda: None
module.ORGAN_ENV_FILE = sys.argv[2]
module.ring_author = lambda cwd=None: {"machineId": "lane-test", "workspace": "ws"}


def transport(arguments, url, bearer, timeout=10.0, client=None, **_kw):
    if sys.argv[3] == "none":
        return None
    text = json.dumps({"success": True, "action": "append"})
    return {"content": [{"type": "text", "text": text}]}


module._load_transport = lambda: transport
sys.exit(module.main(sys.argv[4:]))
'''


class WitnessLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.driver = self.root / "driver.py"
        self.driver.write_text(DRIVER, encoding="utf-8")

    def dashboard(self, lanes=1):
        """`lanes` escalades ÉCHUES : postées 9 h avant NOW, échéance à +8 h."""
        entries = []
        for index in range(lanes):
            lane = "a|ws" if lanes == 1 else f"lane{index:03d}|ws"
            entries.append(f"### [2026-11-03T00:00:00.000Z] {lane}\n\n"
                           f"[DEGRADED] mcp muet n{index}\n\n")
        path = self.root / f"escalations-{lanes}.md"
        path.write_text("".join(entries), encoding="utf-8")
        return path

    def run_organ(self, lanes=1, transport_result="posted", *extra):
        """Le flux FUSIONNÉ, comme `> fichier 2>&1` l'écrit."""
        env = dict(os.environ)
        # Ni tampon vide (`-u`, PYTHONUNBUFFERED) : le défaut est le contrat.
        env.pop("PYTHONUNBUFFERED", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("ORGAN_ENV_FILE", None)
        argv = [sys.executable, str(self.driver), str(SCRIPT),
                str(self.root / "no-seat-default.env"), transport_result,
                "--dashboard-file", str(self.dashboard(lanes)),
                "--now", NOW, "--ring", "--ring-bearer", "bearer-test",
                "--env-file", "", *extra]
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

    def test_report_longer_than_the_stdout_buffer(self):
        # La forme de l'issue : le rapport depasse le tampon, et stdout a
        # vide un bord MI-LIGNE quand la ligne temoin part — elle se colle au
        # bout de la ligne coupee. Si le bord tombe en debut de ligne (forme
        # voisine, non observee), c'est l'assertion d'ordre qui la voit.
        # Garde du fixture : la sortie depasse deux fois le tampon.
        code, text = self.run_organ(lanes=200)
        self.assertEqual(code, 2)
        self.assertGreater(len(text.encode("utf-8")),
                           2 * io.DEFAULT_BUFFER_SIZE)
        self.assert_witness_after_the_report(
            text,
            "ring: sonnerie ASK-USER postee sur le dashboard global "
            "(200 escalade(s))",
            "200 echeance(s) depassee(s) sans [REPAIRED] — "
            "overdue=200 waiting=0 repaired=0")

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
