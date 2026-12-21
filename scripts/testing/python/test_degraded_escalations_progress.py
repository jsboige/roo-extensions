#!/usr/bin/env python3
"""L'organe des escalades etait SILENCIEUX jusqu'a son verdict.

Mesure (03/12, siege po-2025, store PG reel) : la passe de store enchaîne une
lecture par dashboard ET par archive de condensation dans la fenetre de 48 h —
870 appels en 900 s (1 `list`, 98 `read`, 771 `read_archive`), duree unitaire
0,6 a 1,2 s, **maximum 5,5 s, ZERO appel au-dela de la borne de 10 s**. La passe
est donc bornee appel par appel, mais lasts des dizaines de minutes, et
l'organe n'imprimait rien avant son verdict : un garde externe borne a 150 s
concluait « blocage sur un appel dashboard sans borne interne » — un defaut
inexistant, pointe vers la mauvaise piste.

Ce suite fixe le CONTRAT du correctif :
- le journal part sur stderr (bandeau + une ligne par dashboard + resume) ;
- `--no-progress` le rend muet ;
- le journal ne change NI le verdict NI le code de sortie.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.
"""

import contextlib
import importlib.util
import io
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
        "check_degraded_escalations_progress", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
# Exactement 2 cycles apres un post de 01:00Z, derive du defaut de l'organe
# (meme convention que test_check_degraded_escalations.py, #5444).
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")
PREFIX = "[organ]"


class ProgressJournal(unittest.TestCase):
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

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *paths, **kwargs):
        argv = []
        for path in paths:
            argv += ["--dashboard-file", str(path)]
        argv += ["--now", NOW, "--env-file", ""]
        if kwargs.get("no_progress"):
            argv.append("--no-progress")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = cde.main(argv)
        return code, stderr.getvalue()

    def clean_dashboard(self):
        return self.dashboard("clean.md", """### [2026-11-03T08:00:00.000Z] a|ws
[tags: DONE]

[DONE] rien de degrade
""")

    def overdue_dashboard(self):
        return self.dashboard("overdue.md", """### [2026-11-03T00:00:00.000Z] a|ws

[DEGRADED] mcp muet
""")

    def test_journal_emits_banner_and_summary(self):
        code, err = self.run_main(self.clean_dashboard())
        self.assertEqual(code, 0)
        self.assertIn(PREFIX, err)
        self.assertIn("debut", err)
        self.assertIn("fin", err)

    def test_no_progress_silences_the_journal(self):
        code, err = self.run_main(self.clean_dashboard(), no_progress=True)
        self.assertEqual(code, 0)
        self.assertNotIn(PREFIX, err)

    def test_journal_does_not_change_the_verdict(self):
        clean_code, _ = self.run_main(self.clean_dashboard())
        overdue_code, _ = self.run_main(self.overdue_dashboard())
        self.assertEqual(clean_code, 0)
        self.assertEqual(overdue_code, 2)

    def test_heartbeat_names_the_dashboard_and_its_rank(self):
        progress = cde.RunProgress()
        progress.reset(enabled=True)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            progress.dashboards_found(3)
            progress.dashboard_start("workspace-ws", 1, 3)
            progress.archive_read()
            progress.dashboard_start("global", 2, 3)
            progress.summary()
        text = stderr.getvalue()
        self.assertIn("listing lu — 3 dashboard(s)", text)
        self.assertIn("dashboard 1/3 workspace-ws", text)
        self.assertIn("dashboard 2/3 global", text)
        # Le resume porte le bilan de la passe.
        self.assertIn("2/3 dashboard(s) parcourus", text)
        self.assertIn("1 archive(s) lue(s)", text)

    def test_replay_summary_counts_the_files_it_was_given(self):
        # En rejeu il n'y a pas de listing : `dashboards_found` n'est jamais
        # appele, et le resume imprimait « 0/0 dashboard(s) parcourus » sur
        # un fichier sain — un bilan faux. Les fichiers donnes SONT la passe.
        code, err = self.run_main(self.clean_dashboard())
        self.assertEqual(code, 0)
        self.assertIn("rejeu — 1 fichier(s) dashboard dans la passe", err)
        self.assertIn("fin — 1/1 dashboard(s) parcourus", err)
        self.assertNotIn("0/0 dashboard(s)", err)
        # Deux fichiers donnes = deux dashboard parcourus, quoi qu'ils portent.
        code, err = self.run_main(self.clean_dashboard(),
                                  self.dashboard("overdue.md",
                                                 "### [2026-11-03T00:00:00.000Z] a|ws\n\n"
                                                 "[DEGRADED] mcp muet\n"))
        self.assertEqual(code, 2)
        self.assertIn("fin — 2/2 dashboard(s) parcourus", err)

    def test_disabled_progress_writes_nothing(self):
        progress = cde.RunProgress()
        progress.reset(enabled=False)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            progress.dashboards_found(3)
            progress.dashboard_start("workspace-ws", 1, 3)
            progress.archive_read()
            progress.summary()
        self.assertEqual(stderr.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
