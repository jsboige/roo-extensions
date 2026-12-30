#!/usr/bin/env python3
"""test_collect_open_user_questions.py — le contrat de l'organe #4821 (volet b).

Ce qui est testé ici est le contrat de la directive owner 17/11 : chaque
question de chaque lane, avec son âge, et le signalement de celles qui vivent
hors du global. Les cas couvrent les trois façons de rendre un faux « tout est
consolidé » : une question hors global non signalée, une entrée consolidée
remplacée par une plus ancienne, et un dashboard muet lu comme « zéro
question » (fail-closed, exit 2).

Stdlib `unittest` seulement, sans G: ni réseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu (même famille que
test_check_degraded_escalations.py).
"""

import ast
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "diagnostic" / "collect_open_user_questions.py"


def _load():
    spec = importlib.util.spec_from_file_location("collect_open_user_questions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


couq = _load()
NOW = "2026-11-18T06:00:00Z"


class QuestionsContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *paths, extra=()):
        argv = []
        for path in paths:
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, *extra])
        return code, out.getvalue()

    # --- vue global -------------------------------------------------------

    def test_latest_entry_per_lane_wins(self):
        path = self.dashboard("global.md", """### [2026-11-15T06:00:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (20 j, x) — ancienne

### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — recente
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("Q4", out)
        self.assertNotIn("Q1", out)
        self.assertIn("remplacées par une plus récente de la même lane : 1", out)

    def test_question_ages_parsed(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC #19571) — architecture
- **Q15** (3 days) — numérotation
- **Q-P2023-9** (plafond WSL) — pas d'âge numérique
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("**Q4** — 26 j", out)
        self.assertIn("**Q15** — 3 j", out)
        self.assertIn("âge non porté", out)

    def test_declaration_dual_form(self):
        path = self.dashboard("global.md", """### [2026-11-17T10:00:00.000Z] a|ws

[ASK USER] question au propriétaire (premier token, pas de tags)

### [2026-11-17T11:00:00.000Z] b|ws

prose qui mentionne ASK-USER sans le déclarer — pas une question

### [2026-11-17T12:00:00.000Z] c|ws
[tags: DONE]

[DONE] un rapport qui raconte une ancienne question ASK-USER — pas une question
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("a|ws", out)
        self.assertNotIn("b|ws", out)
        self.assertNotIn("c|ws", out)

    def test_msg_metadata_line_not_body(self):
        path = self.dashboard("global.md", """### [2026-11-17T10:00:00.000Z] a|ws
[tags: ASK-USER]
[msg: abc123]

- **Q1** (2 j, y) — question réelle
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("**Q1** — 2 j", out)

    def test_unparsed_entry_not_fabricated(self):
        path = self.dashboard("global.md", """### [2026-11-17T10:00:00.000Z] a|ws
[tags: ASK-USER]

Deux questions en texte libre sans format Qxx.
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("format non parsé", out)
        self.assertIn("0 question(s)", out)

    def test_entry_age_reported(self):
        path = self.dashboard("global.md", """### [2026-11-16T06:00:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (2 j, y) — question
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("entrée âgée de 2 j", out)

    # --- hors global ------------------------------------------------------

    def test_off_global_flagged_when_not_consolidated(self):
        workspace = self.dashboard("workspace-cia.md", """### [2026-11-15T08:00:00.000Z] m|cia

[ASK USER] plafond WSL pour le déploiement — sans vue global depuis
""")
        code, out = self.run_main(workspace)
        self.assertEqual(code, 0)
        self.assertIn("Hors global", out)
        self.assertIn("m|cia", out)
        self.assertIn("workspace-cia.md", out)

    def test_off_global_covered_by_later_global_view(self):
        workspace = self.dashboard("workspace-cia.md", """### [2026-11-15T08:00:00.000Z] m|cia

[ASK USER] plafond WSL — consolidée depuis
""")
        later = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] m|cia
[tags: ASK-USER]

- **Q-P2023-9** (3 j) — plafond WSL
""")
        code, out = self.run_main(workspace, later)
        self.assertEqual(code, 0)
        self.assertIn("(aucune)", out)
        self.assertIn("Q-P2023-9", out)

    def test_off_global_not_covered_by_older_global_view(self):
        workspace = self.dashboard("workspace-cia.md", """### [2026-11-17T08:00:00.000Z] m|cia

[ASK USER] question posée APRÈS la dernière consolidation
""")
        older = self.dashboard("global.md", """### [2026-11-15T18:23:00.000Z] m|cia
[tags: ASK-USER]

- **Q1** (2 j) — ancienne
""")
        code, out = self.run_main(workspace, older)
        self.assertEqual(code, 0)
        self.assertIn("question posée APRÈS", out)

    def test_plain_interagent_ask_ignored(self):
        workspace = self.dashboard("workspace-x.md", """### [2026-11-17T08:00:00.000Z] m|ws
[tags: ASK]

[ASK] à la lane voisine — pas une question au user
""")
        code, out = self.run_main(workspace)
        self.assertEqual(code, 0)
        self.assertIn("(aucune)", out)
        self.assertNotIn("m|ws", out)

    def test_off_global_split_entry_counts_once_with_its_content(self):
        """Une déclaration découpée hors global reste UNE question au user.

        Le volet 2 recolle les `[PART n/N]` sur l'union vivant + journal du
        `global` ; les tableaux hors global, eux, sont lus entrée par entrée
        dans le balayage. Chaque partie y porte le tag : lues séparément, une
        déclaration en 2 parties comptait 2 fois, avec pour extrait son seul
        marqueur (mesuré en test, 08/12).
        """
        workspace = self.dashboard("workspace-x.md", """### [2026-11-17T08:00:00.000Z] m|ws
[tags: ASK-USER]

**[PART 1/2]**

- **Q1** (1 j, x) — posee hors global, premiere partie

### [2026-11-17T08:00:00.001Z] m|ws
[tags: ASK-USER]

**[PART 2/2]**

- **Q2** (0 j, y) — posee hors global, seconde partie
""")
        code, out = self.run_main(workspace, extra=("--json",))
        self.assertEqual(code, 0)
        data = json.loads(out)
        off = data["off_global"]
        self.assertEqual(len(off), 1)
        self.assertEqual(off[0]["lane"], "m|ws")
        self.assertEqual(off[0]["ts"], "2026-11-17T08:00:00+00:00")
        self.assertTrue(off[0]["excerpt"].startswith("- **Q1**"))
        self.assertNotIn("PART", off[0]["excerpt"])

    def test_off_global_split_cross_post_is_covered_by_its_global_view(self):
        """Même message découpé, cross-posté workspace + global : le global le
        couvre (première partie = identité du message recollé), rien hors
        global — la seconde partie (+1 ms) ne passe pas pour une question
        postée APRÈS la consolidation."""
        workspace = self.dashboard("workspace-x.md", """### [2026-11-17T08:00:00.000Z] m|ws
[tags: ASK-USER]

**[PART 1/2]**

- **Q1** (1 j, x) — premiere partie

### [2026-11-17T08:00:00.001Z] m|ws
[tags: ASK-USER]

**[PART 2/2]**

- **Q2** (0 j, y) — seconde partie
""")
        global_path = self.dashboard("global.md", """### [2026-11-17T08:00:00.000Z] m|ws
[tags: ASK-USER]

**[PART 1/2]**

- **Q1** (1 j, x) — premiere partie

### [2026-11-17T08:00:00.001Z] m|ws
[tags: ASK-USER]

**[PART 2/2]**

- **Q2** (0 j, y) — seconde partie
""")
        code, out = self.run_main(workspace, global_path, extra=("--json",))
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]],
                         ["Q1", "Q2"])
        self.assertEqual(data["off_global"], [])

    # --- contrat de sortie ------------------------------------------------

    def test_clean_zero_questions(self):
        path = self.dashboard("global.md", """### [2026-11-17T08:00:00.000Z] a|ws
[tags: DONE]

[DONE] cycle clos
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("0 question(s)", out)
        self.assertIn("aucune entrée ASK-USER", out)

    def test_unreadable_dashboard_is_two(self):
        code, out = self.run_main(self.root / "absent.md")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")

    def test_json_output(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — architecture
""")
        code, out = self.run_main(path, extra=("--json",))
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["lanes"][0]["lane"], "a|ws")
        self.assertEqual(data["lanes"][0]["questions"][0]["qid"], "Q4")
        self.assertEqual(data["lanes"][0]["questions"][0]["age_days"], 26)

    # --- découverte par défaut (unitaire) ---------------------------------

    def test_default_files_exclude_conflict_copies(self):
        self.dashboard("global.md", "x")
        self.dashboard("workspace-x (1).md", "x")
        self.dashboard("mcp-dashboard.md", "x")
        self.dashboard("machine-po.md", "x")
        names = [p.name for p in couq.default_dashboard_files(self.root)]
        self.assertEqual(names, ["global.md", "machine-po.md"])

    # --- review #4826 : source absente = exit 2, jamais « zero question » ----

    def test_missing_mirror_dir_is_two(self):
        """--mirror sur un répertoire inexistant : la découverte rend [], sans
        erreur de chargement — le défaut exact de la review. Doit rendre 2."""
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--mirror", "--dashboards-dir",
                              str(self.root / "absent"), "--now", NOW])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("absente ou sans dashboard", err.getvalue())

    def test_empty_mirror_dir_is_two(self):
        """Répertoire présent mais sans dashboard : idem, pas un 0 confiant."""
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = couq.main(["--mirror", "--dashboards-dir",
                              str(self.root), "--now", NOW])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")

    def test_default_source_is_store_not_mirror(self):
        """Sans --mirror ni --dashboard-file, la source par défaut est le store
        PG : une panne de transport ne doit PAS être silencieusement absorbée
        en « zero question » par un miroir absent."""
        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            return [], ["store injoignable (test)"]
        original = couq.load_dashboards_from_store
        couq.load_dashboards_from_store = fake_store
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = couq.main(["--dashboards-dir",
                                  str(self.root / "absent"), "--now", NOW])
            self.assertEqual(code, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("repli miroir", err.getvalue())
        finally:
            couq.load_dashboards_from_store = original

    # --- review #4826 : rendu dégradé étiqueté DANS le bloc stdout ----------

    def test_mirror_degraded_label_heads_markdown_block(self):
        """--mirror rend 1 (#5384 : lire le miroir n'est pas une mesure, ai-01
        23/12), mais la sortie markdown porte en TÊTE du bloc stdout le label
        **[SOURCE DÉGRADÉE : <raison>]** (règle 4 degraded-escalation : une
        sortie dégradée ne se rapporte jamais comme un résultat normal). Rouge
        si la ligne disparaît de render_markdown."""
        self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — architecture
""")
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = couq.main(["--mirror", "--dashboards-dir",
                              str(self.root), "--now", NOW])
        self.assertEqual(code, 1)
        self.assertTrue(
            out.getvalue().startswith("**[SOURCE DÉGRADÉE : miroir G:"),
            msg="le label dégradé doit être la première ligne du bloc stdout")
        self.assertIn("**[SOURCE DÉGRADÉE : miroir G: (export derive, "
                      "peut etre stale/vide)]**", out.getvalue())

    def test_store_fallback_degraded_label_heads_markdown_block(self):
        """Store PG injoignable + miroir présent : repli à 1 dégradé (#5384) —
        le bloc stdout porte aussi le label (deuxième chemin dégradé, raison
        distincte)."""
        self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — architecture
""")
        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            return [], ["store injoignable (test)"]
        original = couq.load_dashboards_from_store
        couq.load_dashboards_from_store = fake_store
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                code = couq.main(["--dashboards-dir",
                                  str(self.root), "--now", NOW])
            self.assertEqual(code, 1)
            self.assertTrue(
                out.getvalue().startswith("**[SOURCE DÉGRADÉE : miroir G:"),
                msg="le label dégradé doit être la première ligne du bloc stdout")
            self.assertIn("**[SOURCE DÉGRADÉE : miroir G: (repli — "
                          "store PG illisible)]**", out.getvalue())
        finally:
            couq.load_dashboards_from_store = original

    def test_transport_exception_is_one(self):
        """Une exception de transport (appel qui LÈVE, pas qui rend None) est un
        instrument cassé : exit 1, stdout vide — distinct du 2 (lecture ratée)."""
        def raising_store(url, bearer, timeout=10.0, intercom_limit=500):
            raise ConnectionError("transport mort (test)")
        original = couq.load_dashboards_from_store
        couq.load_dashboards_from_store = raising_store
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = couq.main(["--dashboards-dir",
                                  str(self.root), "--now", NOW])
            self.assertEqual(code, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("exception d'import ou de transport", err.getvalue())
        finally:
            couq.load_dashboards_from_store = original

    def test_import_exception_is_one(self):
        """Lecteur store importable pas (primitives #4517 absentes/cassées) :
        exit 1 également — l'exception d'import ne traverse pas l'organe."""
        original = couq._load_store_reader
        def broken_reader():
            raise ImportError("check-degraded-escalations illisible (test)")
        couq._load_store_reader = broken_reader
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = couq.main(["--dashboards-dir",
                                  str(self.root), "--now", NOW])
            self.assertEqual(code, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("ImportError", err.getvalue())
        finally:
            couq._load_store_reader = original

    # --- #5252 : la resolution du miroir suit $ROOSYNC_SHARED_PATH ----------
    # Constat web2 du 09/12 : le defaut pointait la disposition d'ai-01
    # (G:/Mon Drive/...), absente du siege. Store PG muet (listing au-dela de
    # sa borne) + miroir introuvable => exit 2 SANS JSON, la ou la vue
    # degradee etait attendue. La resolution est desormais celle de l'organe
    # des escalades : variable d'abord, disposition d'ai-01 ensuite.

    MIRROR_FIXTURE = """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — architecture
"""

    def shared_mirror(self):
        """Arborescence de miroir FICTIVE : <tmp>/shared/dashboards/global.md
        (le nom exact compte : `default_dashboard_files` ne lit que global.md
        et machine-*.md)."""
        shared = self.root / "shared"
        dash = shared / "dashboards"
        dash.mkdir(parents=True)
        (dash / "global.md").write_text(self.MIRROR_FIXTURE, encoding="utf-8")
        return shared

    def test_mirror_dir_resolution_follows_shared_path(self):
        """Avec $ROOSYNC_SHARED_PATH : le defaut lit <variable>/dashboards —
        meme resolution que check-degraded-escalations.py (#5252)."""
        shared = self.shared_mirror()
        self.assertEqual(
            couq.resolve_mirror_dashboards_dir({"ROOSYNC_SHARED_PATH": str(shared)}),
            shared / "dashboards")

    def test_mirror_dir_resolution_falls_back_to_default_shared(self):
        """Sans la variable, ou vide : le defaut historique d'ai-01 — une
        variable vide ne vaut pas un repertoire vide."""
        for env in ({}, {"ROOSYNC_SHARED_PATH": ""}):
            with self.subTest(env=env):
                self.assertEqual(couq.resolve_mirror_dashboards_dir(env),
                                 couq.DEFAULT_SHARED / "dashboards")

    def test_mirror_default_reads_shared_path_env(self):
        """Acceptation #5252 : siege sans G: (DEFAULT_SHARED inexistant) et
        $ROOSYNC_SHARED_PATH regle => --mirror rend la vue DEGRADEE (exit 1
        + degraded_source depuis #5384), plus le 2 sans JSON."""
        shared = self.shared_mirror()
        original = couq.DEFAULT_SHARED
        couq.DEFAULT_SHARED = self.root / "no-G"
        try:
            with mock.patch.dict(os.environ,
                                 {"ROOSYNC_SHARED_PATH": str(shared)}), \
                    contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                code = couq.main(["--mirror", "--json", "--now", NOW])
        finally:
            couq.DEFAULT_SHARED = original
        self.assertEqual(code, 1)
        data = json.loads(out.getvalue())
        self.assertEqual(data["degraded_source"],
                         "miroir G: (export derive, peut etre stale/vide)")

    def test_store_fallback_reads_shared_path_env(self):
        """Le constat exact de #5252 : store illisible → le repli miroir
        resout par la variable et rend 1 degrade (#5384), au lieu de 2."""
        shared = self.shared_mirror()
        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            return [], ["store injoignable (test)"]
        original_store = couq.load_dashboards_from_store
        original_shared = couq.DEFAULT_SHARED
        couq.load_dashboards_from_store = fake_store
        couq.DEFAULT_SHARED = self.root / "no-G"
        try:
            with mock.patch.dict(os.environ,
                                 {"ROOSYNC_SHARED_PATH": str(shared)}), \
                    contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                code = couq.main(["--json", "--journal-days", "0", "--now", NOW])
        finally:
            couq.load_dashboards_from_store = original_store
            couq.DEFAULT_SHARED = original_shared
        self.assertEqual(code, 1)
        data = json.loads(out.getvalue())
        self.assertEqual(data["degraded_source"],
                         "miroir G: (repli — store PG illisible)")

    def test_a_degraded_mirror_read_is_exit_one_and_keeps_the_labelled_view(self):
        """#5384 (ai-01, 23/12) : lire le miroir n'est pas une mesure. Les deux
        chemins dégradés rendent 1 — la vue reste SERVIE, étiquetée, sur
        stdout ; en --json le JSON reste pur (degraded_source dans le JSON,
        ligne stderr en markdown). Un store sain rend 0
        (test_main_reads_the_journal_by_default)."""
        self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q4** (26 j, EPIC) — architecture
""")
        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            return [], ["store injoignable (test)"]
        original = couq.load_dashboards_from_store
        couq.load_dashboards_from_store = fake_store
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = couq.main(["--dashboards-dir", str(self.root),
                                  "--now", NOW])
        finally:
            couq.load_dashboards_from_store = original
        self.assertEqual(code, 1)
        self.assertIn("Q4", out.getvalue())
        self.assertTrue(out.getvalue().startswith(
            "**[SOURCE DÉGRADÉE : miroir G:"))
        self.assertIn("DEGRADE", err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out2, \
                contextlib.redirect_stderr(io.StringIO()):
            code2 = couq.main(["--mirror", "--json", "--dashboards-dir",
                               str(self.root), "--now", NOW])
        self.assertEqual(code2, 1)
        self.assertEqual(json.loads(out2.getvalue())["degraded_source"],
                         "miroir G: (export derive, peut etre stale/vide)")

    # --- #4907 : meme resolution du bearer que l'organe des escalades -------
    # Valeurs FAUSSES seulement. Le pointeur ORGAN_ENV_FILE porte un CHEMIN,
    # jamais un secret : aucune valeur lue ne doit passer dans une sortie.
    # Store bouchonne, aucun reseau — l'environnement proxy du siege est retire.

    def store_with_seat_pointer(self, env, extra=()):
        """main() sans drapeau de source (sauf `extra`) : le bearer vient de la
        chaîne par défaut. Rend (code, appels du store, stderr).

        Le lecteur store est un module TENU et son fichier PAR DÉFAUT est un
        faux : le vrai fichier du siège n'est jamais lu, un échec n'imprime que
        des valeurs factices, et le défaut EXISTE (sur la base, `--env-file ""`
        relit le défaut — absent, il rendait le même « aucun bearer » que le
        correctif). Store bouchonné, aucun réseau ; la config proxy ambiante
        du siège est retirée. La lecture du JOURNAL est bouchonnée aussi
        (#5104 volet 2) : elle prendrait sinon le transport réel et ferait
        sortir du réseau d'un test qui n'en a jamais fait."""
        calls = []

        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            calls.append((url, bearer))
            return [{"path": "global", "type": "global", "entries": []}], []

        def fake_journal(organ, url, bearer, now, days=couq.DEFAULT_JOURNAL_DAYS,
                         timeout=30.0, max_pages=None, call=None):
            # Bouchon SERVI et vide : ce test mesure la résolution du bearer,
            # pas le journal — aucun label dégradé ne doit en sortir.
            return [], {"key": "global", "days": days, "served": True,
                        "count": 0, "unserved": []}

        organ = couq._load_store_reader()
        organ.ORGAN_ENV_FILE = self.dashboard(
            "default-4907.env", "MCP_PROXY_BEARER=default-bearer-4907\n")
        for name in ("load_dashboards_from_store", "_load_store_reader",
                     "read_global_journal"):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq.load_dashboards_from_store = fake_store
        couq._load_store_reader = lambda: organ
        couq.read_global_journal = fake_journal
        with mock.patch.dict(os.environ, dict(env)), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            for key in ("MCP_PROXY_BEARER", "MCP_PROXY_URL", "MCP_PROXY_BASE_URL"):
                os.environ.pop(key, None)
            code = couq.main(["--dashboards-dir", str(self.root), "--now", NOW,
                              *extra])
        return code, calls, err.getvalue()

    def test_seat_pointer_is_honoured_without_any_flag(self):
        # Le cas #4907 : sans --env-file, le collecteur lit le fichier designe
        # par ORGAN_ENV_FILE — lui, pas le defaut. Rouge sur la base (b70b5417)
        # : l'ancienne selection l.444-446 ignore le pointeur.
        seat = self.dashboard("seat-4907.env",
                              "MCP_PROXY_BEARER=pointer-bearer-4907\n"
                              "MCP_PROXY_URL=http://127.0.0.1:4907\n")
        code, calls, err = self.store_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(seat)})
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("http://127.0.0.1:4907", "pointer-bearer-4907")])
        self.assertEqual(err, "")

    def test_empty_cli_env_file_disables_the_pointer_too(self):
        # `--env-file ""` = « aucun fichier » : il coupe AUSSI le pointeur,
        # exactement comme dans l'organe (garantie review #4677) — un rejeu
        # explicite ne doit jamais relire la config du siege. Rouge sur la base
        # : `args.env_file if args.env_file else ...` relisait le fichier par
        # defaut.
        seat = self.dashboard("seat-4907.env",
                              "MCP_PROXY_BEARER=pointer-bearer-4907\n")
        code, calls, err = self.store_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(seat)}, ["--env-file", ""])
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("https://mcp-tools.myia.io", None)])
        self.assertEqual(err, "")

    def test_cli_env_file_beats_the_seat_pointer(self):
        # Temoin : --env-file explicite garde la priorite sur le pointeur.
        seat = self.dashboard("seat-4907.env",
                              "MCP_PROXY_BEARER=pointer-bearer-4907\n")
        explicit = self.dashboard("explicit-4907.env",
                                  "MCP_PROXY_BEARER=cli-bearer-4907\n")
        code, calls, err = self.store_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(seat)}, ["--env-file", str(explicit)])
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("https://mcp-tools.myia.io", "cli-bearer-4907")])

    def test_dangling_pointer_warns_with_path_only(self):
        # Pointeur pendouillant : warning qui nomme la variable et le CHEMIN,
        # jamais une valeur — ni celle d'un fichier voisin, ni celle du defaut.
        self.dashboard("neighbour-4907.env",
                       "MCP_PROXY_BEARER=neighbour-bearer-4907\n")
        missing = self.root / "absent-4907.env"
        code, calls, err = self.store_with_seat_pointer(
            {"ORGAN_ENV_FILE": str(missing)})
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("https://mcp-tools.myia.io", None)])
        self.assertIn("ORGAN_ENV_FILE", err)
        self.assertIn(str(missing), err)
        self.assertNotIn("neighbour-bearer-4907", err)
        self.assertNotIn("default-bearer-4907", err)
        self.assertNotIn("MCP_PROXY_BEARER=", err)


class Cp1252Stdout(unittest.TestCase):
    """po-2028, 05/12 23:45Z: one lane's ASK-USER entry carrying U+21D2 made
    the --json view exit 1 (UnicodeEncodeError on a cp1252 pipe) for EVERY
    lane while that entry was its lane's latest. The script must render any
    entry whatever the stdout encoding of the caller."""

    def test_non_cp1252_entry_renders_on_a_cp1252_stdout(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "global.md"
            path.write_text("""### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — reponse attendue ⇒ oui/non
""", encoding="utf-8")
            env = dict(os.environ, PYTHONIOENCODING="cp1252")
            for extra in (["--json"], []):
                with self.subTest(mode=extra or "markdown"):
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPT), "--dashboard-file", str(path),
                         "--now", NOW, *extra],
                        capture_output=True, env=env)
                    self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
                    # Strict decode: a cp1252 stream with errors="replace" would
                    # also exit 0, but turn the arrow into "?" (web2 review).
                    self.assertIn("reponse attendue ⇒ oui/non", proc.stdout.decode("utf-8"))

class WrittenFormatsAndClosures(unittest.TestCase):
    """#5104 — les formats réellement écrits sur le `global` (corpus 07/12).

    Mesures fondatrices : 30 questions lues par l'ancien parseur sur les 21
    entrées du corpus, dont 5 seulement au format canonique ; une entrée de
    2 parties (po-2028:Maintenance) rendue deux fois ; une clôture
    (`[ASK-USER][CLOS]`) comptée « format non parsé » ; un `[REPLY]` taggé
    `ask-user` prenant la place de l'entrée réelle de sa lane.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths, name="global.md"):
        argv = []
        for path in paths or (self.dashboard(name, ""),):
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def test_split_parts_are_rejoined(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**[PART 1/2]**

- **Q1** (10 j, x) — premiere

### [2026-11-17T18:23:00.001Z] a|ws
[tags: ASK-USER]

**[PART 2/2]**

- **Q2** (9 j, y) — seconde
""")
        data = self.data(path)
        self.assertEqual(len(data["lanes"]), 1)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1", "Q2"])
        self.assertEqual(lane["parts"], [2, 2])
        self.assertFalse(lane["parts_orphan"])

    def test_orphan_part_is_declared_not_hidden(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.001Z] a|ws
[tags: ASK-USER]

**[PART 2/2]**

- **Q2** (9 j, y) — seconde
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q2"])
        self.assertTrue(lane["parts_orphan"])
        self.assertTrue(any("orpheline" in w for w in data["warnings"]))

    def test_closure_entry_is_not_an_unparsed_entry(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER][CLOS] a|ws — les 3 questions sont closes (reponses du 16/11).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "closed")
        self.assertEqual(lane["question_count_open"], 0)
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], [])

    def test_tagged_reply_does_not_mask_the_lane(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — la vraie question

### [2026-11-17T19:00:00.000Z] a|ws
[tags: ASK-USER, REPLY]

[REPLY] a|ws: reponse a la lane voisine, pas une question.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["entry_ts"], "2026-11-17T18:23:00+00:00")
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])

    def test_mandate_five_field_format(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1. Remplir les acces dans le coffre** (kdbx, groupe admin) : 4 comptes restent vides.
  - Sans reponse : rien ne bouge.
  - Close quand : les 4 comptes sont remplis.
- **Q2. Facture EPF** : 6 h facturees au lieu de 14 h.
  - Sans reponse : la reclamation reste ouverte.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1", "Q2"])
        self.assertFalse(lane["unparsed_format"])

    def test_numbered_bold_headings(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**1. Double-clic « UAC » sur le raccourci du Bureau.**

**2. Canal d'alerte de la lane — sans reponse depuis 4 j.**
- Ce qui est demande : un canal (ntfy / mail) ou « aucun ».
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["#1", "#2"])
        self.assertEqual(lane["questions"][1]["age_days"], 4)

    def test_h3_qid_heading_and_numbered_fields(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

### Q7 — NOUVELLE (sans reponse depuis 0 j) : l'environnement du poste

1. **Ce qui se passe.** Le jeton n'est pas pose.
2. **Ce qui est demande.** Un jeton en lecture seule, oui/non.
3. **Ce qui arrive sans reponse.** Rien.
4. **Recommandation.** Oui.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q7"])
        self.assertEqual(lane["questions"][0]["age_days"], 0)
        self.assertFalse(lane["unparsed_format"])

    def test_declaration_line_carries_the_question(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] pret au clic — **Q80, collecteur d'evenements Docker** (mandat du 11/11)

**Ce qui se passe** : l'installation demande une fenetre UAC.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q80"])
        self.assertFalse(lane["unparsed_format"])

    def test_close_when_field_does_not_close_the_question(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q21** (2 j) — Compacter le disque : quelle date ? a-oui b-autre c-non. Close quand : le geste est fait.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(lane["questions"][0]["state"], "open")
        self.assertEqual(lane["question_count_open"], 1)

    def test_a_verb_in_past_does_not_close_the_question(self):
        # « po-2028 a repondu que son GPU est pris » dit qui a parle, pas que
        # la question est close (defaut mesure sur Q2 de qdrant).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q2** (112 j) — Le service d'embeddings n'a aucun secours : po-2028 a repondu que son GPU est pris.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(lane["questions"][0]["state"], "open")

    def test_a_closed_question_is_visible_but_not_counted(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (10 j) — premiere, ouverte.
- **Q89 — close le 07/12** : la consigne directe vaut reponse.
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Q89", text)
        self.assertIn("(close)", text)
        self.assertIn("1 question(s) ouverte(s)", text)

    def test_a_closing_word_inside_the_subject_does_not_close_it(self):
        # Revue ai-01 de rx#5188 (07/12), reproductible sur l'ancien code : la
        # marque cherchée librement fermait une question qui PARLE d'un service
        # fermé ou d'une tâche retirée. Elle disparaissait de la vue
        # transversale — la direction coûteuse pour cet organe. La marque ne
        # compte qu'à la tête du sujet ; « Q87 fermée le 06/12 » reste close.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (2 j) — Le service est fermé : faut-il le rouvrir ?
- **Q2** (1 j) — La tâche retirée doit-elle revenir ? Demandé : oui/non
- **Q87 fermée le 06/12** : la consigne directe vaut réponse.
""")
        lane = self.data(path)["lanes"][0]
        states = {q["qid"]: q["state"] for q in lane["questions"]}
        self.assertEqual(states, {"Q1": "open", "Q2": "open", "Q87": "closed"})
        self.assertEqual(lane["question_count_open"], 2)

    def test_closure_in_age_parenthesis_is_recognized(self):
        # #5214 : QID_HEAD_RE retire la parenthese avant CLOSED_HINT_RE. La
        # marque n'y compte qu'en tete, ou en queue apres l'age : jamais un mot
        # de cloture libre, qui pourrait qualifier autre chose que la question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q76** (31 j, close) — clés qui circulent : réponse reçue.
- **Q-PATIENCE** (close 14:10Z) : attente terminée.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            {q["qid"]: q["state"] for q in lane["questions"]},
            {"Q76": "closed", "Q-PATIENCE": "closed"})
        self.assertEqual(lane["questions"][0]["age_days"], 31)
        self.assertEqual(lane["question_count_open"], 0)

    def test_closure_in_age_parenthesis_must_be_at_an_edge(self):
        # Témoin négatif de #5214 : « fermé » décrit un choix, pas Q24.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q24** (12 j, aucun choix fermé) — purger l'ancien jeton de connexion ?
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(lane["questions"][0]["state"], "open")
        self.assertEqual(lane["questions"][0]["age_days"], 12)
        self.assertEqual(lane["question_count_open"], 1)

    def test_closure_on_a_declaration_line_is_recognized(self):
        # Revue NanoClaw de rx#5219 (08/12, reproduction exécutée) : sur les
        # quatre appels de _finish_question, celui de la ligne de déclaration
        # ne transmettait pas la parenthèse — la marque y restait invisible.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] prêt au clic — **Q80, collecteur d'événements Docker** (31 j, close)

**Ce qui se passe** : l'installation demandait une fenêtre UAC.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q80"])
        self.assertEqual(lane["questions"][0]["state"], "closed")
        self.assertEqual(lane["questions"][0]["age_days"], 31)
        self.assertEqual(lane["question_count_open"], 0)

    def test_a_closing_condition_in_parenthesis_does_not_close(self):
        # Même revue : la branche de tête acceptait n'importe quoi après la
        # marque. Une CONDITION (« close quand : 3 votes ») dit QUAND la
        # question se fermera : elle est encore ouverte. La marque de tête
        # exige une date — nue (`14:10Z`), ou après `le` / `depuis`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q21** (close quand : 3 votes) — quelle date ?
- **Q22** (close à la fin du sprint) — quel choix ?
- **Q23** (close après 3 essais) — quelle option ?
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual({q["qid"]: q["state"] for q in lane["questions"]},
                         {"Q21": "open", "Q22": "open", "Q23": "open"})
        self.assertEqual(lane["question_count_open"], 3)

    def test_a_dated_closure_in_parenthesis_is_read_closed(self):
        # Témoin de non-régression du resserrement ci-dessus : la date reste
        # la preuve de la clôture, et la marque nue aussi.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q61** (close le 04/12 12:13Z, sans user) : relais pris par une autre lane.
- **Q62** (fermée depuis 3 j) : réponse user.
- **Q63** (close) : réponse user.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual({q["qid"]: q["state"] for q in lane["questions"]},
                         {"Q61": "closed", "Q62": "closed", "Q63": "closed"})
        self.assertEqual(lane["question_count_open"], 0)

    def test_an_answered_closure_in_parenthesis_is_read_closed(self):
        # #5224 (constat po-2024, 08/12) : une clôture écrite comme une réponse
        # citée — `(0 j ; répondue « OK Go » le 06/12)` — n'entrait ni dans
        # CLOSED_HINT_RE ni dans PAREN_CLOSED_EDGE_RE : la question répondue
        # restait comptée ouverte. Les parenthèses sont celles des cinq lignes
        # du journal (sujets raccourcis) ; la citation de Q-po2023-34 porte un
        # `)`, qui tronquait la parenthèse et faisait fuir `» le 06/12)` dans
        # le sujet.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q-8** (6 j ; répondue « OK me le signaler sur les lanes de la machine ») — Fenêtre d'administration prête. Close quand : la tâche existe.
- **Q-8** (6 j ; répondue « OK me le signaler sur les lanes de la machine ») — Fenêtre d'administration prête. Close quand : la tâche existe.
- **Q-po2023-32** (0 j ; répondue « OK Go » le 06/12) — Reconnecter Claude Code sur po-2023.
- **Q-po2023-33** (0 j ; répondue « OK Go » le 06/12) — Donner le droit `read:project` au compte.
- **Q-po2023-34** (0 j ; répondue « Ok pour a) » le 06/12) — Purger l'identifiant périmé de VS Code (#1422).
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"]) for q in lane["questions"]],
            [("Q-8", "closed", 6), ("Q-8", "closed", 6),
             ("Q-po2023-32", "closed", 0), ("Q-po2023-33", "closed", 0),
             ("Q-po2023-34", "closed", 0)])
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["question_count_closed"], 5)
        self.assertEqual(lane["questions"][4]["excerpt"],
                         "Purger l'identifiant périmé de VS Code (#1422).")
        text = out.getvalue()
        self.assertIn("0 question(s) ouverte(s)", text)
        self.assertEqual(text.count("(close)"), 5)
        self.assertNotIn("» le 06/12)", text)

    def test_an_answered_closure_is_read_on_every_written_form(self):
        # #5224, les trois autres chemins d'appel de _finish_question (le
        # quatrième est celui des cinq lignes du journal) : la parenthèse y
        # est transmise, et chacune des trois regex de tête la capture jusqu'à
        # son vrai `)`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] prêt au clic — **Q80, collecteur d'événements Docker** (2 j ; répondue « Ok pour b) » le 06/12)

**Ce qui se passait** : l'installation demandait une fenêtre UAC.

**1. Double-clic « UAC » sur le raccourci du Bureau.** (1 j ; répondue « Ok pour c) »)

**Nouvelle — Q92 : relève de crise disque** (0 j, répondue « Ok pour d) »)
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"]) for q in lane["questions"]],
            [("Q80", "closed", 2), ("#1", "closed", 1), ("Q92", "closed", 0)])
        self.assertEqual(lane["question_count_open"], 0)
        self.assertFalse(lane["unparsed_format"])
        # La parenthèse quitte le sujet des deux regex de titre, entière.
        self.assertEqual([q["excerpt"] for q in lane["questions"][1:]],
                         ["Double-clic « UAC » sur le raccourci du Bureau.",
                          "Nouvelle — Q92 : relève de crise disque"])

    def test_an_answered_closure_needs_the_mark_at_an_edge_and_a_citation(self):
        # Même garde qu'en #5214 : la marque compte collée à l'âge en tête (ou
        # en tête nue) et seulement devant une citation. Les deux premières
        # lignes sont les témoins de l'issue ; les deux suivantes sont réelles
        # (po-2024:Maintenance Q46, po-2025:claudish) — « répond » y est un
        # verbe, « répondues » un pluriel en milieu de parenthèse. La dernière
        # est l'entrée reposée de po-2023 le 08/12 : « approuvée », c'est un GO
        # donné pour un geste qui reste à faire — la question reste ouverte.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q24** (12 j, aucun choix fermé) — purger l'ancien jeton de connexion ?
- **Q37** (sans réponse depuis 4 j) — témoin ouvert
- **Q46** (le `CLAUDE.md` dit encore que po-2026 est hors service depuis le 10/10 ; la machine répond depuis le 24/11 au moins) — merger la PR #451 ?
- **Q47** (registre local = source de vérité ; questions répondues ou sans objet sorties ce cycle) — laquelle reste ?
- **Q48** (3 j ; répondue) — sans citation.
- **Q49** (3 j, pas encore répondue « OK ») — réponse attendue.
- **Q-po2023-34** (3 j) — purge de l'identifiant périmé de VS Code (#1422), approuvée le 06/12 (« Ok pour a) »). Demande : double-clic. Close quand : 0 clé cible.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual({q["qid"]: q["state"] for q in lane["questions"]},
                         {"Q24": "open", "Q37": "open", "Q46": "open",
                          "Q47": "open", "Q48": "open", "Q49": "open",
                          "Q-po2023-34": "open"})
        self.assertEqual(lane["question_count_open"], 7)
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q24", 12), ("Q37", 4), ("Q46", None), ("Q47", None),
                          ("Q48", 3), ("Q49", 3), ("Q-po2023-34", 3)])

    def test_an_answered_closure_reads_the_bare_head_and_any_case(self):
        # #5224, les deux bords de la garde que les cinq lignes du journal
        # n'exercent pas : la marque compte aussi en tête NUE (pas d'âge
        # devant), et la casse est libre, comme `PAREN_CLOSED_EDGE_RE`. Le
        # séparateur `,` est reçu comme le `;` des lignes réelles. (Le sujet de
        # Q50 disait « posée sans âge » : `posée` est une marque de demande, que
        # la garde de la parenthèse lit désormais dans le sujet.)
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q50** (répondue « OK Go ») — écrite sans âge.
- **Q51** (0 j ; Répondue « OK Go ») — casse libre.
- **Q52** (6 j, répondue « OK » le 06/12) — séparateur virgule.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"]) for q in lane["questions"]],
            [("Q50", "closed", None), ("Q51", "closed", 0), ("Q52", "closed", 6)])
        self.assertEqual(lane["question_count_open"], 0)

    def test_an_answered_closure_in_parenthesis_passes_the_same_demand_guard(self):
        # #5224, revue po-2023 sur `6ad972fd` : la garde de demande de #5228 /
        # #5247 ne s'appliquait qu'à la marque en tête du SUJET ; portée par la
        # parenthèse, la même réponse partielle se lisait close. Q61-Q66 sont
        # les lignes de sa table, Q67 la 7ᵉ ligne de #5247 (commentaire
        # `7536458297`). La queue lue est celle de la parenthèse après le `»`,
        # puis le sujet entier (il suit la parenthèse). Un sujet écrit comme une
        # question (Q75) rouvre aussi, comme en tête — le sens peu coûteux.
        # Une clôture par le bord (`(31 j, close)`, Q74) ne passe pas par cette
        # garde.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q61** (0 j ; répondue « OK Go ») — b) reste posé ?
- **Q64** (0 j ; répondue « OK pour a) », b) en attente)
- **Q66** (0 j ; répondue « OK pour a) ») — b) reste posé ?
- **Q67** (0 j ; répondue « Ok pour a) » le 06/12) — b) reste posé ?
- **Q68** (2 j ; répondue « OK pour b) sur po-2027, à étendre »)
- **Q69** (1 j ; répondue « »)
- **Q70** (1 j ; répondue « OK » si le user confirme)
- **Q75** (6 j ; répondue « b ») — purger l'ancien jeton ?
- **Q71** (6 j ; répondue « OK ») — merci
- **Q72** (6 j ; répondue « OK pour a) » par jsboige)
- **Q73** (0 j ; répondue « OK Go » le 06/12) — Reconnecter Claude Code sur po-2023.
- **Q74** (31 j, close) — faut-il purger le jeton ?
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q61", "open"), ("Q64", "open"), ("Q66", "open"),
                          ("Q67", "open"), ("Q68", "open"), ("Q69", "open"),
                          ("Q70", "open"), ("Q75", "open"), ("Q71", "closed"),
                          ("Q72", "closed"), ("Q73", "closed"),
                          ("Q74", "closed")])
        self.assertEqual(lane["question_count_open"], 8)

    def test_an_answered_closure_ignores_a_detached_or_partial_mark(self):
        # #5224 : « répondue » ne ferme que collée à sa citation. « approuvée »
        # est un GO donné pour un geste qui reste à faire — po-2023 a reposé
        # Q-po2023-34 ouverte ; une réponse partielle laisse la question
        # posée ; une date entre la marque et la citation n'est pas lue (sens
        # sûr : la question reste visible). Formes de sonde, aucune réelle
        # sur 60 j de journal et d'archives.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q53** (0 j ; approuvée « Ok pour a) ») — le geste reste à faire.
- **Q54** (6 j ; répondue partiellement « OK pour a) ») — b) reste posé.
- **Q55** (3 j ; répondue à 50 % « OK ») — la moitié reste posée.
- **Q56** (6 j ; répondue le 06/12 « OK ») — date interposée.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual({q["qid"]: q["state"] for q in lane["questions"]},
                         {"Q53": "open", "Q54": "open", "Q55": "open",
                          "Q56": "open"})
        self.assertEqual(lane["question_count_open"], 4)

    def test_an_unclosed_guillemet_stays_an_ordinary_character(self):
        # #5224 : `PAREN_CONTENT` ne change une capture que pour une citation
        # FERMÉE portant un `)`. Un `«` que sa ligne ne ferme pas reste
        # ordinaire — la parenthèse s'arrête à son PREMIER `)`, pas au
        # dernier — et une citation fermée sans marque de clôture sort
        # entière du sujet au lieu d'y laisser sa queue.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q57** (6 j ; « non fermé) — suite (x) — sujet intact.
- **Q58** (3 j ; « choix a) oui ») — sujet sans fuite.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"], q["excerpt"])
             for q in lane["questions"]],
            [("Q57", "open", 6, "suite (x) — sujet intact."),
             ("Q58", "open", 3, "sujet sans fuite.")])
        self.assertEqual(lane["question_count_open"], 2)

    def test_a_closure_word_in_an_unattached_parenthesis_does_not_close(self):
        # Apport po-2024 (c.527, 08/12) : la marque n'est lue qu'au bord d'une
        # parenthèse CAPTURÉE (attachée à l'id, au titre en gras, au titre de
        # déclaration). Écrite dans une parenthèse du titre, elle ne l'est pas
        # — forme mesurée à 0 occurrence sur 60 j, donc pas de correctif. Les
        # deux seules lignes réelles qui s'en approchent sont ouvertes et
        # doivent le rester : « fermé » y qualifie un choix, « fermée » une
        # AUTRE question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**2. Q24 — vieux jeton Microsoft de VS Code sur po-2023 (sans choix fermé depuis 8 j ; tu as demandé le détail le 30/11)**

**3. Q2 (6 j pour la question fermée ; SPOF depuis le 17/08) — le service d'embeddings n'a aucun secours**
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"]) for q in lane["questions"]],
            [("Q24", "open", 8), ("Q2", "open", 6)])
        self.assertEqual(lane["question_count_open"], 2)

    def test_decimal_ages_are_read_at_the_floor(self):
        # Même revue : `0,7 j` se lisait 7 (le repli attrapait le chiffre de
        # queue) et `1.5 j` se lisait sans âge. Forme réelle : 11 occurrences
        # sur 2 461 parenthèses du journal et du store (mesure du 08/12).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q70** (2,3 j) — carnet sans jumeau C#.
- **Q86** (0,7 j) — fenêtre UAC pour redéployer la garde.
- **Q81** (1.0 j) — relève de crise disque.
- **Q17** (1.5 j — ouverte le 05/12) — locataire du GPU 0.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q70", 2), ("Q86", 0), ("Q81", 1), ("Q17", 1)])
        self.assertEqual(lane["question_count_open"], 4)

    def test_a_hex_commit_token_is_not_an_age(self):
        # #5384 : l'entrée ASK-USER de ai-01:LivresAgités citait un commit
        # local — `115029d` se lisait 115 029 jours (5 questions en tête du
        # tri par âge). L'unité `d` collée à un identifiant hexadécimal n'est
        # pas un âge : le nombre est borné à quatre chiffres avant l'unité,
        # et le jeton ne doit être collé à aucun caractère hexadécimal.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q101** (commit local `115029d`) — identifiant entre accents graves.
- **Q102** — #158, commit local `115029d` : hors parenthèse.
- **Q103** (posée le 13/12, commit 115029d) — identifiant nu.
- **Q104** (sha court 976ee55d) — identifiant à lettres hexadécimales.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q101", None), ("Q102", None), ("Q103", None),
                          ("Q104", None)])
        self.assertEqual(lane["question_count_open"], 4)

    def test_short_glued_and_word_unit_ages_are_still_read(self):
        # #5384, l'autre moitié de la garde : les formes réelles restent lues
        # — `3d` collé, `2,3 j` décimal, `4 j` et `10 days` espacés.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q110** (3d) — âge collé.
- **Q111** (2,3 j) — âge décimal au plancher.
- **Q112** (4 j) — âge espacé.
- **Q113** (10 days) — unité anglaise.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q110", 3), ("Q111", 2), ("Q112", 4), ("Q113", 10)])
        self.assertEqual(lane["question_count_open"], 4)

    def test_the_head_and_anywhere_age_expressions_are_bounded_too(self):
        # #5384, seconde PR (ai-01, 23/12) : rx#5667 a borné AGE_TAIL_RE seul.
        # AGE_RE (tête de parenthèse) et AGE_ANYWHERE_RE (`depuis …`) lisaient
        # encore `115029d` — 115 029 jours (revue NanoClaw de rx#5667). Même
        # borne : quatre chiffres au plus avant l'unité. Les formes réelles
        # restent lues.
        self.assertIsNone(couq.parse_age_days("115029d, close"))
        self.assertIsNone(couq.age_in("sans réponse depuis 115029d"))
        self.assertIsNone(couq.age_in("depuis 12345 j"))
        self.assertEqual(couq.parse_age_days("4 j, EPIC"), 4)
        self.assertEqual(couq.age_in("sans réponse depuis 2,3 j"), 2)
        self.assertEqual(couq.age_in("posée il y a 10 days"), 10)
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q120** (115029d, close) — SHA court en tête de parenthèse.
- **Q121** — #158, sans réponse depuis 115029d : SHA court après « depuis ».
- **Q122** (4 j) — forme réelle, en tête de parenthèse.
- **Q123** — relance, sans réponse depuis 2,3 j (forme réelle après « depuis »).
- **Q124** — posée il y a 10 days (forme réelle, unité anglaise).
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q120", None), ("Q121", None), ("Q122", 4),
                          ("Q123", 2), ("Q124", 10)])

    def test_tail_forms_pin_the_decimal_group_and_the_right_boundary(self):
        # #5384, seconde PR, point 2 (ai-01, 23/12) : sans ces quatre formes,
        # retirer le groupe décimal d'AGE_TAIL_RE (`2,3 j` -> 3) ou son `\b`
        # de droite (`3d5` -> 3) laissait la suite verte.
        self.assertEqual(couq.parse_age_days("posée le 01/12, 2,3 j"), 2)
        self.assertEqual(couq.parse_age_days("posée le 01/12, 3d"), 3)
        self.assertIsNone(couq.parse_age_days("vu le 04/12, 3d5"))
        self.assertIsNone(couq.parse_age_days("sha 1d75cdf"))

    def test_date_age_reads_a_calendar_day_without_a_year(self):
        # #5384, point 3 : `(dd/mm)` sans année — l'occurrence la plus récente
        # qui n'est pas dans l'avenir ; un jour d'avance au plus lit 0 (heure
        # locale de la lane). Ni `now`, ni date valide, ni date SEULE : rien.
        now = couq.parse_ts("2027-01-02T06:00:00Z")
        self.assertEqual(couq.date_age("23/12", now), 10)
        self.assertEqual(couq.date_age(" 2/1 ", now), 0)
        self.assertEqual(couq.date_age("03/01", now), 0)
        self.assertIsNone(couq.date_age("29/02", couq.parse_ts("2026-03-01T06:00:00Z")))
        self.assertEqual(couq.date_age("29/02", couq.parse_ts("2028-03-01T06:00:00Z")), 1)
        self.assertIsNone(couq.date_age("32/13", now))
        self.assertIsNone(couq.date_age("31/04", now))
        self.assertIsNone(couq.date_age("23/12", None))
        self.assertIsNone(couq.date_age("23/12, close", now))
        self.assertIsNone(couq.date_age("3 j", now))

    def test_a_date_right_after_the_qid_gives_the_age_and_wins(self):
        # #5384, point 3 (décision user du 23/12, #5057) : une lane garde une
        # entrée fixe et écrit `**Q-<nom>** (23/12) …`. La date donne l'âge et
        # l'emporte sur toute durée écrite plus loin dans la ligne (Q-rouge) ;
        # sans elle, la question était lue sans âge. NOW = 2026-11-18T06:00Z.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q-jaune** (17/11) — posée hier, texte sans durée.
- **Q-rouge** (16/11) — relance : sans réponse depuis 3 j (la date gagne).
- **Q-vert** (18/11) — posée aujourd'hui.
- **Q-bleu** (02/01) — posée en début d'année (année déduite).
- **Q-gris** (32/13) — pas une date : sans réponse depuis 4 j.
| **Q-blanc** (15/11) | demande | suite |
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual({q["qid"]: q["age_days"] for q in lane["questions"]},
                         {"Q-jaune": 1, "Q-rouge": 2, "Q-vert": 0,
                          "Q-bleu": 320, "Q-gris": 4, "Q-blanc": 3})
        # Sans `now` (appel direct d'origine), la lecture est inchangée.
        question = couq.parse_question_line("- **Q-jaune** (17/11) — posée hier.")
        self.assertIsNone(question["age_days"])

    def test_a_decimal_age_with_a_closure_is_read_closed(self):
        # Les deux lectures se rejoignent : avant le groupe décimal,
        # `(2,5 j, close)` restait OUVERTE avec l'âge 5, et `(1.5 j, close)`
        # restait ouverte sans âge.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q76** (2,5 j, close) — clés qui circulent : réponse reçue.
- **Q77** (1.5 j, close) — réponse reçue.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual(
            [(q["qid"], q["state"], q["age_days"]) for q in lane["questions"]],
            [("Q76", "closed", 2), ("Q77", "closed", 1)])
        self.assertEqual(lane["question_count_open"], 0)

    def test_a_copula_before_the_closing_mark_is_read_closed(self):
        # #5199 (constat po-2024, 07/12) : « Q34 est close » était comptée
        # OUVERTE — la marque se lisait collée à l'id, la copule la masquait,
        # et la vue sur-comptait la lane (4 questions écrites, 5 rendues).
        # Forme mesurée sur le global : « est », 10 occurrences ; `a été` et
        # `reste` suivent le même chemin.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**Q34 est close** (pré-vol rendu `0`, build `build-3a84eaf2b0bc37a3` présent sur disque, vérifié 23:4xZ).
- **Q-po2023-35** (0 j) est close : réinstallation du siège faite hors VS Code.
- **Q35 a été fermée le 06/12** : réponse user.
- **Q36 reste close** : réponse user.
- **Q37** (2 j) — ouverte, sans réponse.
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        lane = self.data(path)["lanes"][0]
        states = {q["qid"]: q["state"] for q in lane["questions"]}
        self.assertEqual(states, {"Q34": "closed", "Q-po2023-35": "closed",
                                  "Q35": "closed", "Q36": "closed", "Q37": "open"})
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 4)
        self.assertIn("Q34", out.getvalue())
        self.assertIn("(close)", out.getvalue())
        self.assertIn("1 question(s) ouverte(s)", out.getvalue())

    def test_a_copula_does_not_close_a_negated_or_hedged_question(self):
        # La copule reste collée à la marque, en tête du sujet : ce qui N'EST
        # PAS une clôture déclarée reste ouvert — une question fermée à tort
        # disparaît de la vue, la direction coûteuse (revue ai-01, rx#5188).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q34 reste ouverte** : sans réponse.
- **Q38 n'est pas close** : le geste n'a pas été joué.
- **Q39 semble close** : clôture supposée, non vérifiée.
- **Q40** (25 j) — #20603 fermée sans trancher : garder ou fusionner les carnets ?
- **Q89 — close le 07/12** : forme documentée, inchangée.
""")
        lane = self.data(path)["lanes"][0]
        states = {q["qid"]: q["state"] for q in lane["questions"]}
        self.assertEqual(states, {"Q34": "open", "Q38": "open", "Q39": "open",
                                  "Q40": "open", "Q89": "closed"})
        self.assertEqual(lane["question_count_open"], 4)

    def test_an_answered_mark_at_the_subject_head_is_read_closed(self):
        # #5228 (constat ai-01, 08/12) : la marque s'écrit aussi collée à l'id
        # en tête du sujet — `**Q3 répondue « b »**` — et n'entrait ni dans
        # CLOSED_HINT_RE ni dans PAREN_ANSWERED_RE (#5224, qui lit la
        # parenthèse d'âge). Prévalence mesurée : 1 occurrence réelle (sonde
        # du 08/12 sur le store + le journal : une seule ligne bascule,
        # aucune vue retenue ne change). Les trois témoins de l'issue restent
        # ouverts, et les gardes #5224 tiennent : citation exigée, pas de
        # réponse partielle, pas de marque en milieu de sujet.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q3 répondue « b »** (22/11, en session interactive) : la passe des trois axes a été faite.
- **Q3 n'est pas répondue** : le geste n'a pas été joué.
- **Q38 semble répondue « OK »** : réponse supposée, non vérifiée.
- **Q39 — la question répondue « b » reste à trancher** : marque en milieu de sujet.
- **Q40** (6 j ; répondue partiellement « OK ») — b) reste posé.
- **Q48** (3 j ; répondue) — sans citation.
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q3", "closed"), ("Q3", "open"), ("Q38", "open"),
                          ("Q39", "open"), ("Q40", "open"), ("Q48", "open")])
        self.assertEqual(lane["question_count_open"], 5)
        self.assertEqual(lane["question_count_closed"], 1)
        self.assertEqual(out.getvalue().count("(close)"), 1)
        self.assertIn("5 question(s) ouverte(s)", out.getvalue())

    def test_answered_mark_tail_demand_keeps_the_question_open(self):
        # #5228, revue CHANGES_REQUESTED d'ai-01 (08/12) : `répondue « … »`
        # fermait quelle que soit la suite. Une réponse PARTIELLE sortait de la
        # vue (`répondue « OK pour a) » — b) reste posé : faut-il X ?`), sens
        # dangereux de l'erreur ; une clôture plausible (`par jsboige`,
        # `— merci`) doit rester close. Garde de queue limitée aux marques de
        # demande d'ai-01 : `?`, `reste`, `en attente`, `ouvert(e)`, `posé(e)`,
        # `à trancher`.
        # Le reliquat connu de ce passage (annulée / conditionnelle / rien sur /
        # citation vide / réserve dans la citation) était lu close et consigné
        # en issue de constat (#5247) : il est rouvert depuis, ses six sujets
        # sont rejoués par le test dédié de #5247.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q40** (6 j) répondue « OK pour a) » — b) reste posé : faut-il X ?
- **Q41 répondue « OK pour a) », b) en attente
- **Q43** (6 j) répondue « OK pour a) » par jsboige
- **Q44** (6 j) répondue « OK » — merci
- **Q58 répondue « OK » — reste ouverte en attente de b)
- **Q62 — répondue « b » ?
- **Q65 répondue « OK pour b) sur po-2027, à étendre »
- **Q76 — répondue « OK pour a) » le 08/12, b) reste posé
- **Q60 répondue « OK » si le user confirme
- **Q78 répondue « b » — mais la décision est annulée le 09/12
- **Q61 répondue « non » à a), rien sur b)
- **Q42 répondue « »
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q40", "open"), ("Q41", "open"), ("Q43", "closed"),
                          ("Q44", "closed"), ("Q58", "open"), ("Q62", "open"),
                          ("Q65", "open"), ("Q76", "open"), ("Q60", "open"),
                          ("Q78", "open"), ("Q61", "open"), ("Q42", "open")])
        self.assertEqual(lane["question_count_open"], 10)

    def test_answered_mark_with_a_reserve_keeps_the_question_open(self):
        # #5247 (constat po-2024, 09/12) : après la garde de queue de rx#5238,
        # six lignes du reliquat de po-2027 restaient closes — une question
        # encore ouverte disparaissait de la vue, le sens coûteux de l'erreur.
        # Les six sujets de l'issue, mot pour mot, sur les formes écrites du
        # `global` (titre en gras, Qid en gras et marque hors du gras, ligne
        # nue) : partielle, réserve DANS la citation, conditionnelle, annulée,
        # contradictoire, citation vide.
        # Les clôtures plausibles restent closes : la ligne de #5228, les deux
        # d'ai-01 (attribution, remerciement), une citation qui porte une
        # virgule sans réserve, une réponse double et cohérente (une seconde
        # citation n'est pas une contradiction), et les deux tours concessifs
        # (`sauf si`, `même si`), qui ne conditionnent pas la réponse.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q61 répondue « non » à a), rien sur b)**
- **Q65 répondue « OK pour b) sur po-2027, à étendre »** (3 j)
- **Q60** répondue « OK » si le user confirme
- Q78 répondue « b » — mais la décision est annulée le 09/12
- **Q79 répondue « OK » et « non » : deux réponses contradictoires**
- **Q42 répondue « »**
- **Q3 répondue « b »** (22/11, en session interactive) : la passe des trois axes a été faite.
- **Q43 répondue « OK pour a) » par jsboige**
- **Q44 répondue « OK » — merci**
- **Q45 répondue « oui, merci »**
- **Q46 répondue « OK, fait le 06/12 »**
- **Q47 répondue « non » — sauf si la lane préfère b)**
- **Q48 répondue « oui », même si tardif**
- **Q49 répondue « OK pour a) » et « b) »**
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q61", "open"), ("Q65", "open"), ("Q60", "open"),
                          ("Q78", "open"), ("Q79", "open"), ("Q42", "open"),
                          ("Q3", "closed"), ("Q43", "closed"),
                          ("Q44", "closed"), ("Q45", "closed"),
                          ("Q46", "closed"), ("Q47", "closed"),
                          ("Q48", "closed"), ("Q49", "closed")])
        self.assertEqual(lane["question_count_open"], 6)
        self.assertEqual(lane["question_count_closed"], 8)

    def test_answered_mark_each_reserve_marker_is_exercised(self):
        # #5247, suite : les six sujets de l'issue ne mobilisent qu'un marqueur
        # par classe. Une ligne par autre marqueur de la liste, pour qu'aucun
        # ne soit du code mort — et le contre-témoin du retrait : `retirée` est
        # aussi une marque de clôture (CLOSED_MARK), il ne rouvre que ancré à
        # ce qui a été décidé.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q90 répondue « OK pour a) », rien pour b)**
- **Q91 répondue « OK pour a) » — pas de réponse sur b)**
- **Q92 répondue « oui » sous réserve du pré-vol**
- **Q93 répondue « oui » à condition que la lane X valide**
- **Q94 répondue « OK » — GO conditionnel**
- **Q95 répondue « OK » — à confirmer par le user**
- **Q96 répondue « oui » — le GO est révoqué**
- **Q97 répondue « oui » — l'accord est retiré**
- **Q98 répondue « b » — annulation de la décision le 09/12**
- **Q99 répondue « OK, à vérifier sur po-2028 »**
- **Q88 répondue « non » — retrait de la demande le 08/12**
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q90", "open"), ("Q91", "open"), ("Q92", "open"),
                          ("Q93", "open"), ("Q94", "open"), ("Q95", "open"),
                          ("Q96", "open"), ("Q97", "open"), ("Q98", "open"),
                          ("Q99", "open"), ("Q88", "closed")])
        self.assertEqual(lane["question_count_open"], 10)
        self.assertEqual(lane["question_count_closed"], 1)

    def test_aggregate_line_is_not_a_question(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q82 — dossier illisible** (10 j). Demande : (a) ou (b).
- **Q84 — compacter les VHDX** (9 j). Demande : oui/non.

**Q82 + Q84 = une seule fenetre UAC** : un « oui » groupe suffit.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q82", "Q84"])

    def test_off_global_skips_closures_and_duplicate_ids(self):
        global_path = self.dashboard("global.md", """### [2026-11-01T00:00:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — vieille vue globale
""")
        machine = self.dashboard("machine-a.md", """### [2026-11-17T10:00:00.000Z] b|ws
[tags: ASK-USER]

[ASK-USER][CLOS] b|ws — question close.

### [2026-11-17T11:00:00.000Z] c|ws
[tags: ASK-USER]

- **Q5** (1 j, y) — hors global, cross-postee

### [2026-11-17T11:00:00.000Z] c|ws
[tags: ASK-USER]

- **Q5** (1 j, y) — hors global, cross-postee
""")
        data = self.data(global_path, machine)
        off = data["off_global"]
        self.assertEqual(len(off), 1)
        self.assertEqual(off[0]["lane"], "c|ws")

    def test_unparsed_entry_is_announced_in_the_header(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — une question ouverte. Detail au registre de la lane.
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("format non parsé", text)
        self.assertIn("non parsée", text)
        self.assertIn("unparsed_lanes", json.dumps(
            self.data(path), ensure_ascii=False))


    def test_digitless_qid_and_concern_id_are_parsed(self):
        # #5104 defaut A, mesure sur le global du 07/12 : `Q-GOOGLE` (id sans
        # chiffre) et `C-30393` (Concern) rendaient `parsed: null` — la question
        # existait chez la lane et disparaissait de la vue transversale.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q-GOOGLE — refaire la connexion Google de votre compte** (posée le 15/11 vers 15:20Z, sans réponse depuis 2 j)
- **C-30393 — le carnet « 16m »** (votre Concern du 04/11, sans réponse depuis 13 j)
- **Q18. Purger les copies** (7 j)
""")
        lane = self.data(path)["lanes"][0]
        got = {q["qid"]: q["age_days"] for q in lane["questions"]}
        self.assertEqual(got, {"Q-GOOGLE": 2, "C-30393": 13, "Q18": 7})
        self.assertFalse(lane["unparsed_format"])

    def test_digitless_qid_with_head_age_keeps_its_real_id(self):
        # Variante mesuree : l'age en TETE etait bien lu, mais l'id rendu etait
        # fabrique (`~Q-GOOGLE — refaire la co`), donc la question ne pouvait
        # pas etre rapprochee de son id chez la lane.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q-GOOGLE — refaire la connexion Google** (0 j, posée le 07/12)
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q-GOOGLE"])
        self.assertEqual(lane["questions"][0]["age_days"], 0)

    def test_escalation_ring_does_not_take_a_lane_place(self):
        # #5104 defaut B mesure : `[ASK-USER][DEGRADED-ESCALATION] …, taggee
        # `ask-user`, etait lue comme la declaration de la lane et, etant plus
        # ancienne, masquait sa vraie entree : la vue montrait la sonnerie.
        path = self.dashboard("global.md", """### [2026-11-17T08:00:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER][DEGRADED-ESCALATION] 60 escalade(s) ouverte(s) — sonnerie, pas une question.

### [2026-11-17T09:00:00.000Z] a|ws
[tags: ASK-USER]

- **Q18** (7 j) — purger les copies a identifiants.
""")
        lane = self.data(path)["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q18"])
        self.assertEqual(lane["entry_ts"], "2026-11-17T09:00:00+00:00")

    def test_generic_caps_header_tagged_ask_user_is_not_a_question(self):
        # La liste enumerée d'en-tetes laissait passer `[URGENT][DISK]` et
        # `[WS-INSTALL-REFUSED]` : le cross-post prenait la place de l'entree
        # de la lane. Un jeton d'identifiant entre crochets reste une question.
        kinds = [couq.question_kind({"body": body, "tags": ["ask-user"]})
                 for body in ("[URGENT][DISK] ai-01 — mur daté sur F:",
                              "[WS-INSTALL-REFUSED] mcps/internal stale")]
        self.assertEqual(kinds, [None, None])
        self.assertEqual(
            couq.question_kind({"body": "[Q18] purger les copies",
                                "tags": ["ask-user"]}),
            "question")
        self.assertEqual(
            couq.question_kind({"body": "[ASK-USER][Q18] purger les copies",
                                "tags": ["ASK-USER"]}),
            "question")


    def test_part_marker_after_ask_user_header_keeps_the_declaration(self):
        # Revue ai-01 du 08/12 sur la tete 968929b9 : le second jeton
        # `[PART n/N]` etait rejete par le test du second crochet, donc la
        # declaration fragmentee d'une lane disparaissait entierement.
        for body in ("[ASK-USER][PART 1/2] myia-x:ws — Q1. a (2 j)",
                     "[ASK-USER][PART 2/2] myia-x:ws — Q2. b (1 j)"):
            self.assertEqual(
                couq.question_kind({"body": body, "tags": ["ASK-USER"]}),
                "question", body)

    def test_lowercase_cross_post_header_is_not_a_question(self):
        # Meme revue : le `re.I` de l'ancienne liste enumerée avait disparu,
        # donc `[done]`, `[Reply]` ou `[Ack]` tagges `ask-user` redevenaient
        # des questions.
        for body in ("[done] reply", "[Reply] x", "[Ack] recu"):
            self.assertIsNone(
                couq.question_kind({"body": body, "tags": ["ask-user"]}), body)

    # ---- #5104 volet 3 — les 15 declarations rendues « non parsees » -------

    def test_numbered_list_prefix_on_read_forms(self):
        # Mesure (corpus 08/12) : 21 questions de 3 lanes rendues « non
        # parsees » pour un simple numero de liste devant une forme deja lue
        # (`### 1. Q-…` po-2023:Argumentum, `1. **QID (age)** — …`
        # po-2024:CoursIA-2, `1. **QID (age)** — …` po-2026:vllm).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

### 1. Q-2026-12-07-2 — la derniere etape v2.0.0 (ouverte le 07/12, 1 j sans reponse)

1. **Q-SWNAV (#27839)** — 6 poches orphelines, serie SemanticWeb
2. **Q-DSA (3 j)** — hub DataScienceWithAgents mi-migre
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]],
                         ["Q-2026-12-07-2", "Q-SWNAV", "Q-DSA"])
        self.assertEqual([q["age_days"] for q in lane["questions"]], [1, None, 3])
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], [])

    def test_numbered_bold_name_and_tail_age_forms(self):
        # Mesure : `1. **#23276** — …` (po-2028:CoursIA-2, 5 questions) et
        # `2) #27076 — … (8 j)` (po-2023:CoursIA-2, 4 questions). Le nom en
        # gras n'est ni un Qid ni un libelle de champ ; l'age clos la ligne.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

1. **#23276** — Rotation du mot de passe Google du carnet Colab
2. **PATH machine `dotnet`** — GO donne, 1 fenetre UAC attendue
3) Jumeau C# 03j — solveur LP pur-BCL, sans lib externe (2 j)
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 3)
        self.assertEqual(lane["questions"][0]["qid"], "#23276")
        self.assertTrue(lane["questions"][0]["excerpt"].startswith("#23276 — Rotation"))
        self.assertNotIn("  ", lane["questions"][0]["excerpt"])  # un seul espace
        self.assertTrue(lane["questions"][1]["qid"].startswith("~PATH machine"))
        self.assertEqual(lane["questions"][2]["age_days"], 2)
        self.assertFalse(lane["unparsed_format"])

    def test_bold_title_with_a_declared_tail_age(self):
        # Mesure (ai-01:Epita) : titre sans identifiant, age declare APRES le
        # gras — `… ?** Sans reponse depuis 2 j`. Sans cette lecture, la
        # declaration restait « non parsee ».
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**A7 — une GitHub App en lecture seule pour les machines EPITA ?** Sans reponse depuis 2 j (posee le 05/12).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertEqual(lane["questions"][0]["age_days"], 2)
        self.assertTrue(lane["questions"][0]["qid"].startswith("~A7"))
        self.assertFalse(lane["unparsed_format"])

    def test_bold_title_with_a_declared_decimal_tail_age(self):
        # Integration rx#5219 x volet 3 (essai de fusion po-2028 et fusion a
        # blanc po-2024, 08/12) : `AGE_ANYWHERE_RE` accepte la forme decimale
        # depuis rx#5219 (`2,3 j`, 11 occurrences mesurees sur le store). Le
        # site lisait le groupe avec un `int()` nu — une seule ligne de cette
        # forme faisait tomber le collecteur entier (ValueError, exit 1), sans
        # marqueur de conflit : la ligne vivait dans une zone fusionnee seule.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**A7 — une GitHub App a creer ?** Sans reponse depuis 2,3 j (posee le 05/12).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["age_days"] for q in lane["questions"]], [2])
        self.assertEqual([q["state"] for q in lane["questions"]], ["open"])
        self.assertFalse(lane["unparsed_format"])

    def test_volet_3_forms_transmit_the_closure_of_their_age_parenthesis(self):
        # #5214 (rx#5219, fusionnee la premiere) lit la cloture au bord de la
        # parenthese d'age — `(31 j, close)` — mais seulement celle que la
        # forme TRANSMET a `_finish_question`. Mesure po-2024 sur l'arbre
        # fusionne (08/12) : les chemins du volet 3 ne la transmettaient pas —
        # lu ouvert, ou pas lu du tout pour `(8 j, close)`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

1. **Q-2026-12-07-1 (12 j, close)** — la premiere, citee close
2. **#23276** — Rotation du mot de passe Google du carnet Colab (31 j, close)
3) #27076 — texte McSherry a relire (8 j, close)
4. **Nouvelle — Q92 : un hub mutualise ?** (0 j, close)
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(sorted((q["qid"], q["age_days"], q["state"])
                                for q in lane["questions"]),
                         [("#23276", 31, "closed"), ("#27076", 8, "closed"),
                          ("Q-2026-12-07-1", 12, "closed"),
                          ("Q92", 0, "closed")])
        self.assertFalse(lane["unparsed_format"])

    def test_numbered_tail_age_still_requires_an_age_parenthesis(self):
        # Garde : l'elargissement a la cloture (`(8 j, close)`) n'ouvre pas
        # toute parenthese finale — un delai cite n'est pas un age de question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

1) Jumeau C# 03j — solveur LP pur-BCL, sans lib externe (2 j)
2) Rotation du mot de passe — a faire dans la fenetre (8 j de delai)
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["age_days"] for q in lane["questions"]], [2])

    def test_declaration_carried_question_reads_the_closure_of_its_age_parenthesis(self):
        # Meme mesure, chemin « la declaration est la question » : le Qid unique
        # hors gras, sa parenthese d'age porte la cloture.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — Q-po2028-19 **etendue** (12 j, close)
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"], q["state"]) for q in lane["questions"]],
                         [("Q-po2028-19", 12, "closed")])
        self.assertFalse(lane["unparsed_format"])

    def test_every_finish_question_call_transmits_the_parenthesis(self):
        # Revue ai-01 du 08/12 (ordre de fusion) : rx#5219 lit la cloture au
        # bord de la parenthese d'age ; un appel de `_finish_question` SANS
        # `paren=` perd le correctif #5214 sur son chemin. Garde structurelle :
        # chaque appel du module transmet la parenthese.
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == "_finish_question"]
        self.assertTrue(calls)
        missing = [node.lineno for node in calls
                   if not any(keyword.arg == "paren" for keyword in node.keywords)]
        self.assertEqual(missing, [])

    def test_declaration_carries_a_single_unbolded_qid(self):
        # Forme (i) — mesure : `[ASK-USER] po-2028:vllm — Q-po2028-19
        # **etendue** (remplace l'entree du 04/12)`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — Q-po2028-19 **etendue** (remplace l'entree du 04/12)

- Ce qui est demande : (a) garder, (b) retirer.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q-po2028-19"])
        self.assertFalse(lane["unparsed_format"])

    def test_declaration_is_not_a_question_for_an_announced_block(self):
        # Garde : une declaration qui annonce >= 2 questions ouvertes reste
        # une declaration (bloc consolide), meme si elle nomme un Qid.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 3 questions ouvertes (Q1, Q2 et Q3), detail ci-dessous

- **Q1** (2 j) — la premiere
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])

    def test_declaration_carries_the_question_in_one_paragraph(self):
        # Forme (ii) — mesure : l'entree tient en un paragraphe, les champs du
        # mandat sont sur la ligne meme (po-2025:roo-extensions, web2).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — installation RSM bloquee (07/12). Demande : une fenetre UAC de 10 s. Sans reponse : le siege reste bloque. Recommandation : la fenetre maintenant.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertTrue(lane["questions"][0]["qid"].startswith("~"))
        self.assertFalse(lane["unparsed_format"])

    def test_declaration_carries_the_question_when_fields_are_below(self):
        # Forme (iii) — mesure : `**[ASK-USER] po-2024 — une fenetre UAC de
        # ~10 s…**` puis les champs, AUCUNE question listee.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — une fenetre UAC de ~10 s pour remettre a niveau le poste

**Ce qui se passe** : l'installation est refusee sans fenetre.
**Ce qui est demande** : ouvrir la fenetre une fois.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertFalse(lane["unparsed_format"])

    def test_declaration_with_only_service_fields_stays_unparsed(self):
        # Negatif : des champs de service ne font pas une question. Le signal
        # « non parse » reste leve — une declaration qui n'annonce rien ne se
        # lit pas comme une question inventee.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — relais du coordinateur, rien a faire de ton cote.

**Pour information** : deux postes ont redemarre.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertTrue(lane["unparsed_format"])

    # ---- Volet 5 : la question écrite en PARAGRAPHE sous la déclaration ----
    # Mesure du 13/12 (web1, vue du global) : deux entrées annoncent « 1
    # question ouverte » et sont lues 0, rendues « non parsées ». La question
    # tient en un paragraphe placé SOUS la déclaration, ses champs de mandat
    # en ligne ; ni la déclaration ni une ligne listée ne la portent.

    def test_paragraph_under_the_declaration_is_read(self):
        # Mesure (po-2025:CoursIA, 12/12 02:20Z) : déclaration d'une ligne,
        # puis UN paragraphe — sujet en tête, champs en ligne, pas d'âge.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 12/12 — 1 question ouverte, sans réponse depuis moins d'un jour.

Un commit local est prêt ; son identité d'auteur comporte une adresse personnelle. Demande : qui signe le commit. Sans réponse : rien n'est publié. Recommandation : une adresse de lane. Échéance : aucune. Close quand : le commit est signé.

Lane: a|ws
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"], [])
        self.assertNotIn("a|ws", data["declaration_note_lanes"])
        self.assertEqual(lane["question_count_open"], 1)
        question = lane["questions"][0]
        self.assertTrue(question["qid"].startswith("~Un commit local"), question)
        self.assertEqual(question["state"], "open")
        # La lane ne porte pas d'âge : rien n'est fabriqué.
        self.assertIsNone(question["age_days"])
        md = couq.render_markdown(data)
        self.assertIn("- âge non porté — Un commit local est prêt", md)
        self.assertNotIn("non parsée", md)

    def test_paragraph_with_choices_and_a_labelled_age_is_read(self):
        # Mesure (ai-01:CoursIA, 12/12 18:15Z) : le paragraphe porte un choix
        # en forme fermée et un âge ÉTIQUETÉ (`Âge : 0 j.`), que `age_in` ne
        # lit pas (ni préfixe, ni parenthèse).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte, ajoutée au registre vivant.

Z23 — Les sessions cloud ouvrent depuis le 11/12 plus de PR que les lanes locales. Choix : (a) les garder ouvertes ; (b) les fermer. Recommandation : (b). Sans réponse : elles restent ouvertes. Close quand : tu écris (a) ou (b). Âge : 0 j.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"], [])
        self.assertEqual(lane["question_count_open"], 1)
        question = lane["questions"][0]
        self.assertTrue(question["qid"].startswith("~Z23"), question)
        self.assertEqual(question["state"], "open")
        self.assertEqual(question["age_days"], 0)

    def test_paragraph_age_reads_the_age_in_form_first(self):
        # Les deux âges écrits : celui que lit `age_in` l'emporte.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

Une fenêtre UAC de 10 s, sans réponse depuis 4 j. Demande : une fenêtre. Recommandation : tout de suite. Âge : 9 j.
""")
        data = self.data(path)
        self.assertEqual(data["lanes"][0]["questions"][0]["age_days"], 4)

    def test_paragraph_is_not_read_without_an_announced_count(self):
        # Garde : sans compte annoncé, la lane ne dit pas ce qui est une
        # question — le paragraphe n'est pas lu (l'état d'avant le volet).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — relais du coordinateur, pour mémoire.

La question d'hier demandait une fenêtre UAC ; sans réponse le siège serait resté bloqué, et la recommandation en a été donnée.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertTrue(lane["unparsed_format"])

    def test_paragraph_with_a_single_mandate_family_is_not_read(self):
        # Garde : un seul champ du mandat en ligne, c'est du texte.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte ce cycle.

Une fenêtre UAC de 10 s est nécessaire. Sans réponse : le siège reste bloqué.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 1 question(s) ouverte(s), 0 lue(s)"])

    def test_paragraph_is_not_read_once_the_announced_count_is_listed(self):
        # Mesure (ai-01:LivresAgités, 13/12) : 4 annoncées, 4 listées, et deux
        # « gestes » en paragraphe. L'entrée est saine : les paragraphes ne
        # sont pas lus et aucune note ne se lève — la lecture ÉGALE l'annonce,
        # la rendre sous « lecture diffère » serait un mot plus fort que la
        # mesure.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **2 questions ouvertes.**

**Geste 1 — 10 j — le message aux deux voisins.** Trois formulations prêtes. Sans réponse : rien ne part. Close quand : le message est envoyé.

- **Q1** (2 j) — la première
- **Q2** (3 j) — la seconde
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1", "Q2"])
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"], [])
        self.assertNotIn("a|ws", data["declaration_note_lanes"])

    def test_paragraph_reading_stops_at_the_announced_count(self):
        # Borne connue : la lane dit une question ouverte et écrit deux
        # paragraphes de mandat — le premier est lu, le second ne l'est pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

Première question. Demande : un avis. Sans réponse : rien ne bouge. Recommandation : (a).

Seconde question. Demande : un second avis. Sans réponse : rien ne bouge. Recommandation : (b).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]],
                         ["~Première question. Deman"])
        self.assertEqual(lane["declaration_notes"], [])

    def test_paragraph_reads_a_closure_at_the_edge_of_its_age_parenthesis(self):
        # #5214, même règle pour le paragraphe : la clôture se lit au bord de
        # la parenthèse d'âge — `(4 j, close)` ferme, elle n'ouvre pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

Un commit local est prêt ; son identité d'auteur comporte une adresse personnelle. Demande : qui signe le commit. Sans réponse : rien n'est publié. Recommandation : une adresse de lane (4 j, close).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertEqual(lane["questions"][0]["state"], "closed")
        self.assertEqual(lane["questions"][0]["age_days"], 4)
        self.assertEqual(lane["question_count_open"], 0)
        # Une question close n'est pas une question ouverte : l'écart se rend.
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 1 question(s) ouverte(s), 0 lue(s)"])

    def test_a_prose_closure_is_not_reopened_by_a_mandate_paragraph(self):
        # Garde : une clôture en prose annonce 0 — un paragraphe de mandat ne
        # rouvre pas ce que l'entrée vient de fermer.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — plus aucune question ouverte au 06/12 (reponses du 05/12).

La question Q1 demandait une fenêtre UAC ; sans réponse le siège serait resté bloqué, et la recommandation en a été appliquée.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertEqual(lane["status"], "closed")
        self.assertFalse(lane["unparsed_format"])

    def test_a_mandate_field_line_is_not_a_paragraph_question(self):
        # Mesure (po-2026:hermes-agent, 13/12) : le champ `5. *Échéance* :
        # aucune. *Close quand* : …` porte deux familles — c'est un champ, il
        # décrit la question listée, il n'en fait pas une seconde.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

- **Q1** (0 j) — qui fusionne la PR ?

1. *Ce qui se passe* : la PR ne change que des documents.
2. *Échéance* : aucune. *Close quand* : la PR est fusionnée.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_listed_question_line_is_not_read_again_as_a_paragraph(self):
        # Garde : une question LISTÉE qui porte ses champs en ligne est une
        # ligne listée — le paragraphe ne la lit pas une seconde fois.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

- **Q1** (0 j) — qui fusionne la PR ? Sans réponse : elle reste ouverte. Recommandation : (b).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_table_row_is_not_read_again_as_a_paragraph(self):
        # Garde : même règle pour la rangée de tableau (volet 4).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

| **Q1** (0 j) | oui/non : qui fusionne la PR ? Sans réponse : elle reste ouverte. Recommandation : (b). |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_the_declaration_line_is_not_read_as_a_paragraph(self):
        # Garde : une déclaration de bloc qui résume le mandat (deux familles
        # en ligne) reste une déclaration — elle n'est pas lue comme question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes. Sans réponse : les cycles continuent. Recommandation : répondre aux deux.

- **Q1** (2 j) — la première
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_lowercase_declaration_line_is_not_read_as_a_paragraph(self):
        # Garde (mutation M10, 13/12) : l'en-tête de service reconnaît
        # `[ASK-USER]` en majuscules (`OTHER_HEADER_RE`), pas la déclaration en
        # minuscules — c'est `ASK_USER_LINE_RE` (insensible à la casse) qui la
        # tient hors du paragraphe.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ask-user] a|ws — 2 questions ouvertes. Sans réponse : les cycles continuent. Recommandation : répondre aux deux.

- **Q1** (2 j) — la première
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_table_header_is_not_read_as_a_paragraph_question(self):
        # Garde (revue indépendante du 13/12, C3 ; 4 entrées d'archives
        # `| # | Ce qui se passe | … |`) : l'en-tête d'un tableau et sa rangée
        # de séparation sont de la STRUCTURE — pas une question. La rangée de
        # valeurs, elle, n'est pas une ligne de service ; ici elle ne porte pas
        # le mandat, elle n'est pas lue non plus.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

| Sujet | Demande | Sans réponse | Recommandation |
|---|---|---|---|
| Rotation du mot de passe | oui/non | reste faible | (b) |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 1 question(s) ouverte(s), 0 lue(s)"])

    def test_a_table_row_closing_the_entry_is_read_without_raising(self):
        # Dernière ligne de l'entrée : `_table_cells(None)` n'a pas de suite —
        # la rangée ne lève pas (trouvé par le corpus d'archives le 13/12, pas
        # par la suite) et se lit par le chemin du paragraphe.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

| Rotation du mot de passe | oui/non | reste faible | Sans réponse : le service reste faible. Recommandation : (b). |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        question = lane["questions"][0]
        self.assertEqual(question["qid"], "~| Rotation du mot de pas")
        self.assertTrue(question["excerpt"].startswith("Rotation du mot de passe"))
        self.assertEqual(question["state"], "open")

    def test_a_table_row_with_two_qids_is_still_read_as_one_paragraph(self):
        # L'autre bord de la garde d'en-tête (M18) : une rangée de VALEURS
        # n'est pas de la structure. Refusée par `parse_table_row` (deux Qid),
        # elle reste la question écrite en paragraphe.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

| Sujet | Demande | Sans réponse | Recommandation |
|---|---|---|---|
| **Q-1** + **Q-2** | 19 j et 51 j | sans réponse, aucune ne redémarre. | Reco : une fenêtre pour les deux. |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertTrue(lane["questions"][0]["qid"].startswith("~| Q-1 + Q-2"))
        self.assertEqual(lane["questions"][0]["state"], "open")

    def test_a_line_that_ends_with_a_colon_introduces_it_is_not_a_question(self):
        # Garde (revue indépendante du 13/12, F3) : une ligne qui finit par
        # deux points annonce ce qui suit — le corpus en porte une.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

**Les questions, une ligne chacune** (âge, ce qui est demandé, reco) :

- **Q1** (2 j) — la première
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_an_intercom_tag_line_is_not_a_paragraph_question(self):
        # Garde (revue indépendante du 13/12, C8) : un en-tête intercom
        # (`[DONE] …`) décrit ce qui est fait, il ne pose pas une question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

- **Q1** (2 j) — la première

[DONE] Q0 traité : sans réponse du user, la recommandation (b) a été appliquée.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_single_mandate_family_with_a_closed_form_is_read(self):
        # M19 (revue indépendante du 13/12, C5) : une seule famille
        # (`sans réponse`) ET une demande en forme fermée (`oui/non`) — la
        # règle de `carries_inline_mandate`, ici épinglée sur un paragraphe.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.

Une fenêtre UAC de 10 s est nécessaire : oui/non. Sans réponse : le siège reste bloqué.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertEqual(lane["questions"][0]["state"], "open")
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        self.assertFalse(lane["unparsed_format"])

    def test_a_line_held_entirely_in_bold_is_a_title_not_a_question(self):
        # Garde (revue indépendante du 13/12) : un titre tout en gras annonce
        # une liste — po-2024:CoursIA 29/10.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

**Ce qui demande une décision simple (oui/non)**

- **Q1** (2 j) — la première
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_line_that_describes_the_registry_format_is_not_a_question(self):
        # Garde (revue indépendante du 13/12, F3) : la phrase qui DÉCRIT le
        # format du registre porte les familles du mandat et n'est pas une
        # question (3 entrées d'archives). Les deux formes, pour que chaque
        # garde tombe séparément.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

Chaque entrée porte, dans le registre : ce qui est demandé, ce qui arrive sans réponse, la recommandation de la lane et le critère de mort.

Pour chaque question : ce qui est demandé · ma recommandation · ce qui se passe sans réponse.

- **Q1** (2 j) — la première
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 2 question(s) ouverte(s), 1 lue(s)"])

    def test_a_listed_closed_question_does_not_take_the_paragraph_room(self):
        # M14 (a) : la borne croit les questions listées OUVERTES — une listée
        # close n'en consomme pas (ai-01:CoursIA 31/10).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **1 question ouverte** (Q153 répondue « Go » et sortie).

La méthode est proposée. Demande : un avis sur le mode de dépôt. Sans réponse : rien n'est déposé.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]],
                         ["Q153", "~La méthode est proposée."])
        self.assertEqual({q["qid"]: q["state"] for q in lane["questions"]},
                         {"Q153": "closed", "~La méthode est proposée.": "open"})
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        # La borne, directement : une listée OUVERTE prend la place, une
        # listée close ne la prend pas, `not_reposted` la retire.
        lines = ["[ASK-USER] a|ws — 1 question ouverte.",
                 "La méthode est proposée. Demande : un avis. Sans réponse : rien n'est déposé."]
        self.assertEqual(couq.paragraph_questions(lines, [{"state": "open"}], 1), [])
        self.assertEqual(len(couq.paragraph_questions(lines, [{"state": "closed"}], 1)), 1)
        self.assertEqual(couq.paragraph_questions(lines, [], 1, not_reposted=1), [])

    def test_the_paragraph_room_ignores_the_questions_the_entry_does_not_repost(self):
        # M14 (b) : l'entrée dit ne pas reposter les autres ouvertes — ces 22
        # ne sont pas de la place (po-2027:CoursIA 08/12, fixture B14).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 23 questions ouvertes ; cette entrée ne reposte donc pas les 22 autres.

- **Q44** (2 j) — la première

Contexte : sans réponse du user, la recommandation de la lane tient.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q44"])
        self.assertEqual(lane["declaration_notes"],
                         ["l'entrée ne reposte pas 22 autre(s) question(s) : 1 lue(s) ici",
                          "annonce 23 question(s) ouverte(s), 1 lue(s)"])

    def test_a_declaration_that_states_the_closure_leaves_no_paragraph_room(self):
        # Garde (fixture de revue B13, 13/12) : la déclaration dit « plus
        # aucune question ouverte ici » ; le compte de 30 vient d'AILLEURS
        # (l'entrée précédente) — le paragraphe de contexte n'est pas une
        # question de cette entrée.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — plus aucune question ouverte ici ; les 30 autres ouvertes sont dans l'entrée précédente.

La demande d'hier portait sur une fenêtre UAC ; sans réponse le siège serait resté bloqué, et la recommandation en a été suivie.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["questions"], [])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["announced_open"], 30)
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 30 question(s) ouverte(s), 0 lue(s)"])

    def test_prose_closure_reads_as_closed(self):
        # Mesure (ai-01:Argumentum, 06/12) : « plus aucune question ouverte »
        # sans jeton `[CLOS]` — lu « non parse » avant ce volet.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — plus aucune question ouverte au 06/12 (reponses du 05/12).

Pour information : les deux PRs sont fusionnees.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "closed")
        self.assertEqual(lane["closure"], "prose")
        self.assertEqual(lane["question_count_open"], 0)
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], [])

    def test_prose_closure_is_refused_by_a_listed_question(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — plus aucune question ouverte depuis le 06/12 ? Non, celle-ci reste :

- **Q7** (2 j) — la question qui reste
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "open")
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q7"])

    def test_prose_closure_is_refused_by_a_demand_field(self):
        # Le cas mesure : « 1 poste attend un redemarrage, 0 question
        # ouverte » — la demande existe, l'entree ne se ferme pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 poste attend un redemarrage, 0 question ouverte.

**Ce qui est demande** : redemarrer le poste quand tu passes.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "open")
        self.assertEqual(len(lane["questions"]), 1)
        self.assertEqual(lane["declaration_notes"],
                         ["déclare 0 question ouverte mais porte une demande : "
                          "1 question(s) lue(s)"])

    def test_prose_closure_is_refused_by_an_affirmative_open(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 0 question ouverte nouvelle, mais les 3 anciennes restent ouvertes.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])

    def test_prose_closure_reads_aucune_autre_question_ouverte(self):
        # Mesure (po-2025:claudish, 08/12) : la declaration porte le libelle
        # `**CLOSE : …**`, le corps dit « n'a aucune autre question ouverte »
        # — la cloture restait « non parse ».
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - **CLOSE : le relais est repondu.**

Cette question sort des questions ouvertes ; la ligne du resume de condensation est perimee.
Le coordinateur a|ws n'a **aucune autre question ouverte**, donc pas d'autre entree.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "closed")
        self.assertEqual(lane["closure"], "prose")
        self.assertEqual(data["unparsed_lanes"], [])

    def test_body_prose_closure_without_a_label_does_not_close(self):
        # La meme phrase dans le corps d'une entree SANS libelle de cloture
        # peut citer l'etat du voisin : elle ne ferme rien.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - etat des questions ouvertes.

Le coordinateur a|ws n'a **aucune autre question ouverte** ; la question ci-dessous reste.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])

    def test_prose_closure_does_not_absorb_aucune_nouvelle_question(self):
        # « aucune NOUVELLE question ouverte » ne dit pas que les anciennes
        # sont closes : le mot n'est pas absorbe, la cloture ne s'applique pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — aucune nouvelle question ouverte ce cycle.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])

    def test_prose_closure_does_not_erase_the_question_it_just_read(self):
        # Revue independante du 08/12 (F1) : la declaration porte la question
        # ET la cloture — `questions = []` effacait la question lue.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - plus aucune question ouverte ; Q18 : la memoire GPU tient 14 Go depuis 2 j.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertEqual(lane["status"], "open")
        self.assertEqual(lane["question_count_open"], 1)

    def test_prose_closure_is_refused_by_an_announced_count(self):
        # F1, second cas : l'entree annonce 30 questions ouvertes ailleurs —
        # elle ne ferme pas son propre ensemble.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - plus aucune question ouverte ici ; les 30 autres ouvertes sont dans l entree precedente.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["announced_open"], 30)
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 30 question(s) ouverte(s), 0 lue(s)"])

    def test_prose_closure_is_refused_by_an_inline_demand(self):
        # F2 : le champ de demande ecrit SUR la declaration, pas en tete de
        # ligne — la cloture etait acceptee alors que la lane demande oui/non.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - plus aucune question ouverte ; ce qui est demande : (a) redemarrer, (b) attendre.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertTrue(lane["unparsed_format"])

    def test_body_closure_is_refused_by_a_demand_written_mid_line(self):
        # Revue independante du 08/12, 2e passe : la cloture lue dans le corps
        # (`**CLOSE : …**` + « aucune autre question ouverte ») acceptait une
        # demande ecrite ailleurs dans le corps, hors tete de ligne — elle doit
        # la refuser, comme le chemin de la declaration.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - **CLOSE : le relais est repondu.**

Cette question sort des questions ouvertes.
Le coordinateur a|ws n'a aucune autre question ouverte, donc pas d'autre entree.
Et ce qui est demande : (a) garder le relais, (b) le retirer.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertTrue(lane["unparsed_format"])

    def test_body_closure_is_refused_by_a_question_mark_in_the_body(self):
        # Revue ai-01 du 08/12 (CHANGES_REQUESTED) : libelle de cloture dans le
        # corps + cloture en prose parlant d'un tiers + question posee en prose
        # se lisait CLOSE — sur `main` la meme forme restait visible (« non
        # parsee »). Une question encore ouverte qui disparait est le sens
        # couteux de l'erreur. Quand la cloture vient du corps, un `?` sur une
        # ligne du corps qui n'est pas la declaration la refuse. Le corps de la
        # vraie cloture de po-2025:claudish (test ci-dessus) n'en porte aucun.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - **CLOSE : le relais est repondu.**

Le coordinateur a|ws n'a aucune autre question ouverte, donc pas d'autre entree.
De mon cote, faut-il renommer le relais en relais-2 ?
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], ["a|ws"])

    def test_declaration_prose_closure_is_refused_by_a_question_mark_on_the_line(self):
        # Revue web2 du 08/12 (COMMENTED sur rx#5225) : la garde `?` ne couvrait
        # que la cloture lue dans le corps. Une cloture ecrite SUR la ligne de
        # declaration suivie d'une question (« plus aucune question ouverte ;
        # dois-je reposter ? ») se lisait CLOSE — mesure sur la tete 63ed2502 :
        # closure=True, questions=[], unparsed=False. Sur `main`, la meme forme
        # restait « non parse », donc VISIBLE : la fermer la faisait disparaitre.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - plus aucune question ouverte ; dois-je reposter ?
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], ["a|ws"])

    def test_declaration_prose_closure_is_refused_by_a_question_mark_in_the_body(self):
        # #5898 (28/12) : la garde du `?` ne couvrait que la cloture lue dans
        # le corps. Une cloture ecrite SUR la ligne de declaration, suivie
        # d'une question posee plus bas, se lisait CLOSE — l'entree
        # disparaissait des questions ouvertes. Une question fermee a tort
        # disparait de la vue : la direction couteuse. La ligne de declaration
        # garde sa propre garde (test ci-dessus) ; le corps garde la sienne.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws - plus aucune question ouverte.

Faut-il renommer le module ?
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertIsNone(lane["closure"])
        self.assertEqual(lane["status"], "open")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(data["unparsed_lanes"], ["a|ws"])

    def test_clos_sub_line_is_cited_closed_not_counted(self):
        # Mesure (web2:roo-extensions, 08/12) : `[ASK-USER][CLOS] Q25 — …,
        # close le 08/12` sur une sous-ligne. Lue par la regle du Qid unique,
        # elle repassait OUVERTE (2 pour 1 annoncee).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte ce cycle.

- **Q26** (2 j) — la question restante
[ASK-USER][CLOS] Q25 — remise a niveau du siege, close le 08/12 (7/7 CI).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q26", "open"), ("Q25", "closed")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 1)
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_question_announced_then_listed_counts_once(self):
        # Mesure (po-2023:vllm, 08/12) : `**1 question ouverte (Q18), aucune
        # reponse user.**` sur la declaration, puis `- **Q18 (1 j)** — …`.
        # Deux lectures pour une question — l'ecart que le compte annonce
        # rendait visible.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **1 question ouverte (Q18), aucune reponse user.** Entree reposee apres condensation.

- **Q18 (1 j, posee 07/12 09:37Z)** — GPU 0 : la memoire tenue bloque la reprise
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q18"])
        self.assertEqual(lane["questions"][0]["age_days"], 1)
        self.assertEqual(lane["declaration_notes"], [])

    def test_announced_count_is_confronted_with_the_read(self):
        # Le signal « non parse » ne se leve que quand AUCUNE question n'est
        # reconnue (constat web2) : une declaration lue a moitie se voit par
        # l'ecart de compte, elle ne se tait pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 3 questions ouvertes ce cycle.

- **Q1** (2 j) — la seule listee
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 3 question(s) ouverte(s), 1 lue(s)"])
        self.assertIn("a|ws", data["declaration_note_lanes"])
        self.assertTrue(any("annonce 3 question(s)" in w for w in data["warnings"]))
        md = couq.render_markdown(data)
        self.assertIn("la lecture diffère de ce que la lane annonce", md)
        self.assertIn("écart de lecture : annonce 3", md)

    def test_an_over_read_is_signalled_not_hidden(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte au 06/12.

- **Q1** (2 j) — la premiere
- **Q2** (3 j) — la seconde
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 2)
        self.assertEqual(lane["declaration_notes"],
                         ["2 question(s) lue(s) pour 1 annoncée(s) — écart à examiner"])

    def test_announced_count_reads_number_words(self):
        # Mesure (po-2025:Maintenance, 04/12) : « **Deux questions ouvertes** ».
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **Deux questions ouvertes** au registre local.

- **Q1** (2 j) — la premiere
- **Q2** (3 j) — la seconde
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 2)
        self.assertEqual(lane["declaration_notes"], [])

    def test_announced_count_reads_through_emphasis_and_other_questions(self):
        # Mesure (ai-01:CoursIA-2, 07/12) : « les **30 autres** ouvertes sont
        # restituees en bloc ci-dessous » — 1 question neuve lue, 30 annoncees.
        # Volet 4 : la rangée de GROUPE est lue aussi (une question par issue
        # de la deuxième cellule) — 2 lues pour 30 annoncees. L'écart reste
        # affiché ; la lecture est partielle, elle ne se tait pas.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question neuve ; les **30 autres** ouvertes sont restituees ci-dessous

## Q-30662 — la question neuve

| Groupe | Questions (issues) | Age |
|---|---|---|
| **A** | panel humain — #20222 | 0 j |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q-30662", "#20222"])
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 30 question(s) ouverte(s), 2 lue(s)"])

    def test_announced_count_reads_decisions_and_points(self):
        # Mesure (po-2023:Maintenance, 08/12) : « **3 decisions ouvertes** »
        # puis des titres `### 1. … (2 j)` non lus. Sans le nom « decisions »,
        # le garde ne voyait pas le compte : la declaration etait lue comme
        # UNE question et le signal « non parse » se taisait.
        # Volet 4 : le titre numéroté de section est lu (T3) — 1 lue pour 3
        # annoncées ; l'écart reste affiché, la lecture n'est pas complète.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **3 decisions ouvertes, aucune reponse, aucune close.**

### 1. Paquet UAC pret (2 j) — une seule fenetre pour trois gestes
1. **Ce qui se passe** : deux copies ne sont pas en service.
2. **Demande** : go UAC.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["questions"][0]["age_days"], 2)
        self.assertEqual(lane["declaration_notes"],
                         ["annonce 3 question(s) ouverte(s), 1 lue(s)"])

    def test_an_entry_that_does_not_repost_the_others_says_so(self):
        # Mesure (po-2027:CoursIA, 08/12) : la derniere entree ne reposte que
        # la nouvelle, « ne reposte donc pas les 22 autres ». L'organe ne les
        # invente pas : il dit qu'elles manquent ici.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — une question nouvelle (Q65) ; cette entree ne reposte donc pas les 22 autres.

**Q65 (0 j) — la nouvelle.** la serie 02-ML-Cours passe ou non au format canonique.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q65"])
        self.assertEqual(lane["declaration_notes"],
                         ["l'entrée ne reposte pas 22 autre(s) question(s) : 1 lue(s) ici"])

    def test_question_without_identifier_renders_without_id_column(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

3) Jumeau C# 03j — solveur LP pur-BCL, sans lib externe (2 j)
""")
        data = self.data(path)
        self.assertTrue(data["lanes"][0]["questions"][0]["qid"].startswith("~"))
        md = couq.render_markdown(data)
        self.assertIn("- 2 j — Jumeau C# 03j", md)
        self.assertNotIn("~Jumeau", md)


class Volet4TablesAndHeadings(unittest.TestCase):
    """#5104 volet 4 — la forme tableau et la forme « titre + champs ».

    Corpus figé du 10/12 (561 lignes de tableau mesurées) : 134 lignes
    porteuses de questions — l'IDENTIFIANT en première cellule
    (`| Q19 | … |`, po-2024:roo-extensions 03/12, 7 rangées ; `| **Q4**
    (49 j) | … |`, po-2028:CoursIA 10/12, 22 rangées) ou le GROUPE en
    première cellule, une LETTRE seule, les issues dans la deuxième et l'âge
    dans une cellule pure (`| **A** | … — #20222, #10355, #17578 | 0 j | … |`,
    ai-01:CoursIA-2 07/12, 7 rangées = 22 issues). Les 427 autres restent à
    zéro : 397 sans cellule d'âge (suivi d'issues Epita/nanoclaw) et 30 qui
    portent un âge de WORKTREE, pas d'attente user (po-2024|Maintenance,
    26 rangées ; po-2023|Maintenance, 4) — l'âge est ce qui dit « question
    user en attente », pas les issues ni un chemin.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths, name="global.md"):
        argv = []
        for path in paths or (self.dashboard(name, ""),):
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    # --- T1 : le Qid en première cellule ---------------------------------

    def test_table_qid_row_is_read(self):
        # Mesure (po-2024:roo-extensions, 03/12) : 7 rangées sans âge, une
        # question par rangée — le registre du siège est un tableau.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q19 | oui/non : remettre le worker | la capacite de cycle | non, sans reponse |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q19"])
        self.assertIsNone(lane["questions"][0]["age_days"])
        self.assertFalse(lane["unparsed_format"])

    def test_table_bold_qid_row_reads_its_parenthesis_age(self):
        # Mesure (po-2028:CoursIA, 10/12) : l'âge vit dans la parenthèse
        # attachée au Qid gras, comme sur la forme à puce.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q (âge) | Demandé | Morte si |
|---|---|---|
| **Q4** (49 j) | EPIC #19571 : (a) serveur HTTP | réponse |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                         [("Q4", 49)])

    def test_table_qid_row_transmits_the_closure_of_its_parenthesis(self):
        # La garde AST exige `paren=` sur chaque `_finish_question` (rx#5219) ;
        # ce test prouve que la rangée de tableau l'UTILISE : une clôture au
        # bord de la parenthèse d'âge ferme la question citée, elle ne
        # sur-compte plus la lane.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| **Q3** (6 j, close) | garder ou couper | réponse |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q3", "closed")])
        self.assertEqual(lane["question_count_closed"], 1)

    def test_table_qid_row_transmits_the_parenthesis_attached_to_its_qid(self):
        # Review po-2028 de rx#5279 (B2, 10/12) : la parenthèse ATTACHÉE au Qid
        # de la première cellule se transmet comme sur la forme à puce.
        # `(close)`, `(close le 10/12)` ne portent pas d'âge — seuls, ils
        # n'étaient pas retenus, et la première cellule n'entre pas dans le
        # sujet : la rangée rouvrait une question close (`main` ne la lit pas).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q (âge) | Demandé | Morte si |
|---|---|---|
| **Q63** (close) | garder le cache | réponse |
| **Q64** (close le 10/12) | garder l'alias | réponse |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q63", "closed"), ("Q64", "closed")])
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["question_count_closed"], 2)

    def test_table_recap_row_with_two_qids_reads_nothing(self):
        # La rangée récapitulative (`| Q32 + Q29 | … |`) ne pose rien — même
        # règle que le titre en gras à plusieurs Qids.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q32 + Q29 | une seule fenetre UAC | réponse |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)
        self.assertTrue(lane["unparsed_format"])

    def test_table_header_and_separator_rows_read_nothing(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Groupe | Questions (issues) | Age | Close quand (resume) |
|---|---|---|---|
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)

    # --- T2 : le groupe en première cellule ------------------------------

    def test_table_group_row_reads_one_question_per_issue(self):
        # Mesure (ai-01:CoursIA-2, 07/12) : 7 rangées A→G = 22 issues pour
        # 30 questions annoncées ; la rangée H n'a pas de ref.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Groupe | Questions (issues) | Age | Close quand (resume) |
|---|---|---|---|
| **A** | panel humain et annotation externe — #20222, #10355, #17578 | 0 j | un panel designé |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]],
                         ["#20222", "#10355", "#17578"])
        self.assertEqual([q["age_days"] for q in lane["questions"]], [0, 0, 0])

    def test_table_group_row_without_a_reference_reads_nothing(self):
        # Mesure (ai-01:CoursIA-2, 07/12) : la rangée H porte « aucune » —
        # pas de ref, pas de question.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| **H** | aucune | 0 j | — |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)

    def test_issue_tracking_row_without_an_age_cell_reads_nothing(self):
        # Mesure (Epita/nanoclaw, 41 rangées, 0 question) : les issues en
        # première cellule d'un tableau de SUIVI ne sont pas des questions —
        # c'est l'âge pur qui dit l'attente user.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| #21527 | (b) compte ou GitHub App dédiés | réponse |
| 12345 | titre du ticket | fait |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)

    def test_worktree_tracking_row_with_an_age_cell_reads_nothing(self):
        # Mesure (po-2024|Maintenance 26 rangées + po-2023:Maintenance 4,
        # toutes à zéro) : l'âge de la colonne est l'âge du WORKTREE, pas
        # l'âge d'une question user. Sans ce refus, 30 questions fantômes.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| CoursIA-3 | 18/11 06:32Z | 19 j | non relevé ici |
| wt-29714 | 7,67 j | CoursIA-2 | |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)

    # --- T3 : le titre numéroté de section -------------------------------

    def test_numbered_heading_with_a_paren_age_is_read(self):
        # Mesure (po-2023:Maintenance, 08/12) : la forme « titre + champs » —
        # le titre porte l'âge, les champs numérotés en gras décrivent.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

### 1. Paquet UAC pret (2 j) — une seule fenetre pour trois gestes
1. **Ce qui se passe** : deux copies ne sont pas en service.
2. **Demande** : go UAC.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertTrue(lane["questions"][0]["qid"].startswith("~"))
        self.assertEqual(lane["questions"][0]["age_days"], 2)

    def test_numbered_heading_with_a_qid_is_read(self):
        # Mesure (po-2023:Maintenance, 08/12) : `### 2. Redémarrage de
        # po-2028 (Q31, GO du 06/12) — fenêtre reprise` — le Qid dans le
        # titre suffit, sans âge.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

### 2. Redémarrage de po-2028 (Q31, GO du 06/12) — fenêtre reprise
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q31"])

    def test_numbered_heading_reads_approximate_ages(self):
        # Mesure (po-2025:roo-extensions, 05/12) : 7 titres `## 0.` à `## 6.`,
        # `< 1 j` vaut 0, `~7 j` vaut 7.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

## 0. Relancer la lane — sans réponse depuis < 1 j
## 6. Clôturer les reliquats — sans réponse depuis ~7 j
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["age_days"] for q in lane["questions"]], [0, 7])

    def test_service_rubric_numbered_headings_are_not_read(self):
        # Mesure (web2 et ai-01, 08/12) : sans Qid ni âge, le titre numéroté
        # est une rubrique — l'heure d'un run (`21:21 → 22:40`) n'est pas un
        # âge, et « Ce qui se passe » reste un libellé de champ.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

### 1. Démarrer W3SVC (service web complet)
### 2. Rapport du cycle (MESURÉ le 02/12, 21:21 → 22:40)
### 3. Ce qui se passe (MESURÉ le 02/12, lecture seule)
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(lane["question_count_open"], 0)

    # --- F3 : le libellé de champ numéroté -------------------------------

    def test_numbered_field_labels_are_refused_even_bolded(self):
        # Mesure (ai-01:CoursIA-2, 08/12) : 5 champs numérotés EN GRAS lus
        # comme 5 questions pour 1 question annoncée. Le numéro vit DANS le
        # gras (`**1. Ce qui se passe.**`) ou devant (`1. **Ce qui est
        # passé** — …`, F3 volet 3) ; le verbe sujet inversé (po-2023:vllm,
        # 06/12 : « Ce que recommande cette lane ») aussi.
        for line in (
            "**1. Ce qui se passe.** La PR #30715 porte une réserve.",
            "**4. Ce que la lane recommande.** (a) — l'override nommé.",
            "**4. Ce que recommande cette lane.** (a) recompter.",
            "1. **Ce qui est passé** — deux copies ne sont pas en service.",
            "**5. Échéance / critère de mort.** Aucune date.",
        ):
            self.assertIsNone(couq.parse_question_line(line), line)

    def test_declaration_with_numbered_fields_carries_the_single_question(self):
        # Mesure (ai-01:CoursIA-2, 08/12) : « 1 question ouverte, 0 close »
        # — les 5 champs refusés, la déclaration porte la question : 1 lue
        # pour 1 annoncée, aucun écart. Avant le volet 4 : 5 lues pour 1.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] myia-ai-01:CoursIA-2 — 08/12, 20 h 35Z — **1 question ouverte, 0 close.**

**1. Ce qui se passe.** La PR #30715 porte une réserve restée sans levée.
**2. Ce qui est demandé.** (a) le coordinateur poste : `[OVERRIDE] lane`.
**3. Ce qui arrive sans réponse.** #30715 reste non fusionnable.
**4. Ce que la lane recommande.** (a) — l'override nommé est le geste prévu.
**5. Échéance / critère de mort.** Aucune date.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 1)
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        self.assertFalse(lane["unparsed_format"])

    # --- prose ⊕ tableau : une question citée deux fois ------------------

    def test_prose_mention_of_a_listed_table_question_counts_once(self):
        # Mesure (po-2028:CoursIA, 10/12) : « **Fait neuf sur Q9** : … » en
        # prose au-dessus du tableau qui LISTE Q9 — 23 lues pour 22 annoncées
        # sans la garde ; la rangée porte l'âge et le champ demandé. La
        # garde joue au Qid : la rangée reste, la mention s'efface devant
        # elle.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

**Fait neuf sur Q9** : les créneaux proposés à ai-01 sont jeu. 10/12.

| Q (âge) | Demandé | Morte si |
|---|---|---|
| **Q4** (49 j) | EPIC #19571 : (a) serveur HTTP | réponse |
| **Q9** (37 j) | qui signe la revue humaine nommée | acte signé |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q4", "Q9"])
        self.assertEqual(lane["questions"][1]["age_days"], 37)
        self.assertEqual(lane["declaration_notes"], [])

    def test_two_questions_sharing_an_id_outside_a_table_stay_two(self):
        # Mesure (myia-web2, 09/12) : `1. **Q23 a**` / `2. **Q23 b**` — deux
        # sous-questions d'un même identifiant HORS tableau. La déduplication
        # prose/tableau ne joue qu'en présence d'une rangée de tableau : sans
        # tableau, rien ne se soustrait, le compte de la lane ne change pas.
        # Review indépendante (10/12) : ce fixture n'épingle que le COMPTE
        # (2). Les deux lignes rendent le MÊME Qid (`Q23` — le suffixe
        # ` a` / ` b` n'est pas retenu) et il n'y a pas de tableau : la garde
        # n'y est jamais exercée. Son comportement — plusieurs lignes de
        # prose du même Qid face à une rangée de tableau, toutes deux
        # absorbées — est épinglé par
        # `test_two_prose_mentions_of_a_table_question_are_both_absorbed`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

1. **Q23 a** — la premiere moitie
2. **Q23 b** — la seconde moitie
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual(len(lane["questions"]), 2)

    def test_two_prose_mentions_of_a_table_question_are_both_absorbed(self):
        # Review indépendante (10/12) : la déduplication prose/tableau joue au
        # Qid, pas à la PAIRE — deux lignes de prose du MÊME identifiant
        # face à une rangée de tableau sont TOUTES DEUX soustraites (le Qid
        # reste porté par la rangée). Le comportement est mesuré ici — la
        # perte reste SIGNALEE par la note d'écart (« annonce N, lue(s) M »).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

2 questions ouvertes

**Q9** — une relance en prose
**Q9** — une seconde relance en prose
| **Q9** | le champ demande | 2 j | une reponse ecrite |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q9"])
        # L'écart reste visible : annonce 2, 1 lue.
        self.assertTrue(lane["declaration_notes"], "l'ecart doit rester signale")

    def test_closure_line_in_prose_wins_over_the_open_table_row(self):
        # Review po-2028 de rx#5279 (B1, 10/12) — RÉGRESSION par rapport à
        # `main`, qui lit la ligne de clôture seule : la garde prose ⊕ tableau
        # absorbait la LIGNE DE CLÔTURE et laissait la rangée, ouverte. Une
        # question répondue redevient ouverte — le sens coûteux de l'erreur.
        # La clôture l'emporte : la rangée s'efface devant elle, une seule
        # lecture, fermée.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q | Demandé | Âge |
|---|---|---|
| Q9 | Garder X ? | 3 j |

**Q9 CLOSE le 10/12** — répondu par le user (décision (a)).
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q9", "closed")])
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["question_count_closed"], 1)

    def test_open_prose_mention_is_still_absorbed_by_the_table_row(self):
        # Témoin de la garde ci-dessus : seule une ligne de CLÔTURE l'emporte
        # sur la rangée. Une ligne de prose OUVERTE du même Qid (un fait neuf,
        # une relance) s'efface toujours devant la rangée qui la liste.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q | Demandé | Âge |
|---|---|---|
| Q9 | Garder X ? | 3 j |

**Fait neuf sur Q9** — relance du 10/12.
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"], q["age_days"])
                          for q in lane["questions"]],
                         [("Q9", "open", 3)])

    def test_closure_on_the_declaration_line_wins_over_the_open_table_row(self):
        # Même régression que ci-dessus par l'AUTRE garde (mesurée le 10/12
        # sur la tête `93435534`) : les rangées entrent dans `listed`, la
        # déclaration qui FERME s'effaçait devant la rangée, qui rouvrait la
        # question — `main` lit la clôture seule. Deux graphies : le `CLOSE`
        # en gras sur la ligne de déclaration, et la sous-ligne `[CLOS]`.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **Q9 CLOSE le 10/12** — répondu par le user (a).

| Q | Demandé | Âge |
|---|---|---|
| Q9 | Garder X ? | 3 j |

### [2026-11-17T18:24:00.000Z] b|ws
[tags: ASK-USER]

[ASK-USER] b|ws — mise a jour du registre.

[ASK-USER][CLOS] Q9 — close le 10/12, repondu par le user (a).

| Q | Demandé | Âge |
|---|---|---|
| Q9 | Garder X ? | 3 j |
""")
        data = self.data(path)
        self.assertEqual(len(data["lanes"]), 2)
        for lane in data["lanes"]:
            with self.subTest(lane=lane["lane"]):
                self.assertEqual([(q["qid"], q["state"])
                                  for q in lane["questions"]],
                                 [("Q9", "closed")])
                self.assertEqual(lane["question_count_open"], 0)

    def test_declaration_closure_does_not_close_a_bullet_listed_question(self):
        # Frontière du correctif, MESURÉE sur `main` et conservée : hors
        # tableau, la déclaration reste une annonce (garde du volet 3), son
        # état ne change pas. Ce test épingle la frontière, pas une règle du
        # volet 4.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — **Q9 CLOSE le 10/12** — répondu par le user (a).

- **Q9 (3 j)** — Garder X ?
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q9", "open")])

    def test_a_closed_row_wins_over_an_open_row_of_the_same_qid(self):
        # Forme multi-PART plausible (la PART 1 liste la question, la PART 2
        # marque la clôture) : deux rangées du même Qid, une ouverte, une
        # close. La clôture l'emporte — la question ne redevient pas ouverte.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q | Demandé | Âge |
|---|---|---|
| Q9 | Garder X ? | 3 j |
| **Q9** (close) | garder Y | — |
""")
        data = self.data(path)
        lane = data["lanes"][0]
        self.assertEqual([(q["qid"], q["state"]) for q in lane["questions"]],
                         [("Q9", "closed")])
        self.assertEqual(lane["question_count_open"], 0)


class JournalView(unittest.TestCase):
    """#5104 volet 2 — la vue survit à une condensation du `global`.

    Mesure fondatrice (08/12, ce siège) : 6 lanes dans la vue vivante, 62 dans
    les 7 derniers jours du journal ; l'entrée `ask-user` du `global` pèse
    3 297 rangées sur 54 jours, dont 911 sur 7 jours (9 pages de 300 Ko) — la
    fenêtre de 30 jours proposée en commentaire demande 21 pages, au-delà du
    plafond de 20 de la primitive. La lecture est donc bornée par
    `--journal-days`, et un journal non servi étiquette la vue au lieu de la
    présenter comme complète.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def entry(self, ts, lane, body, tags=("ask-user",)):
        # Les tags sont en MINUSCULES : `entries_from_messages` (serveur) et
        # `tags_from_text` (miroir) les normalisent tous deux — la fixture
        # reproduit la sortie de ces primitives, pas le texte brut.
        return {"ts": couq.parse_ts(ts), "lane": lane, "body": body,
                "id": None, "tags": {t.lower() for t in tags}}

    def census_envelope(self, rows):
        """Rangées census, forme SERVEUR (`timestamp` ISO, `author`), telle que
        `entries_from_messages` les lit — pas la forme interne des entrées."""
        return {"content": [{"type": "text", "text": json.dumps({
            "success": True, "action": "census", "key": "global",
            "type": "global", "messageCount": len(rows),
            "pgCensusWindow": "complete", "leadingTokens": True,
            "messages": rows})}]}

    def journal_reader(self, entries, served=True, count=None, pages=None,
                       reason=None, instrument_error=None):
        """Bouchon de la lecture du journal : rend les entrées et un rapport
        dont les bornes réellement demandées sont observables."""
        calls = []

        def fake(organ, url, bearer, now, days=couq.DEFAULT_JOURNAL_DAYS,
                 timeout=30.0, max_pages=None, call=None):
            calls.append({"days": days, "timeout": timeout, "max_pages": max_pages,
                          "organ": organ, "now": now})
            report = {"key": "global", "days": days, "served": served,
                      "count": len(entries) if count is None else count,
                      "unserved": [] if served else ["global (test)"]}
            if pages:
                report["paged"] = {"global": pages}
            if reason:
                report["reason"] = reason
            if instrument_error:
                report["instrument_error"] = instrument_error
            return entries, report

        return fake, calls

    def test_a_condensed_entry_stays_in_the_view(self):
        boards = [{"path": "global", "type": "global", "entries": [
            self.entry("2026-12-08T04:00:00.000Z", "a|live", "- **Q1** (1 j) — vivante")]}]
        journal = [self.entry("2026-12-06T00:30:00.000Z", "b|condensed",
                              "- **Q23** (7 j) — condensee")]
        data = couq.collect(boards, couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=(journal, {"served": True, "days": 7, "count": 1}))
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|live", "b|condensed"])
        self.assertEqual([l["source"] for l in data["lanes"]], ["live", "journal"])
        self.assertEqual(data["lanes"][1]["questions"][0]["qid"], "Q23")
        self.assertEqual(data["journal"]["lanes_restored"], 1)
        self.assertEqual(data["superseded_entries"], 0)
        self.assertEqual(data["warnings"], [])
        text = couq.render_markdown(data)
        self.assertIn("Journal du global : 1 rangée(s) archivée(s) lue(s), horizon 7 j", text)
        self.assertIn("1 lane(s) lue(s) au journal", text)
        self.assertIn("b|condensed", text)
        self.assertNotIn("VUE VIVANTE SEULE", text)

    def test_the_live_entry_of_a_lane_beats_its_older_journal_entry(self):
        live = self.entry("2026-12-08T04:00:00.000Z", "a|ws", "- **Q1** (0 j) — vivante")
        older = self.entry("2026-12-05T04:00:00.000Z", "a|ws", "- **Q9** (3 j) — ancienne")
        data = couq.collect([{"path": "global", "type": "global", "entries": [live]}],
                            couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=([older], {"served": True, "days": 7}))
        lane = data["lanes"][0]
        self.assertEqual(lane["source"], "live")
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])

    def test_a_newer_journal_entry_beats_the_live_one(self):
        # La condensation archive un message et le store le sert encore dans le
        # vif ; un repost plus récent, déjà condensé, ne doit pas être masqué.
        live = self.entry("2026-12-08T01:00:00.000Z", "a|ws", "- **Q1** (0 j) — ancienne")
        newer = self.entry("2026-12-08T04:30:00.000Z", "a|ws", "- **Q23** (0 j) — recente")
        data = couq.collect([{"path": "global", "type": "global", "entries": [live]}],
                            couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=([newer], {"served": True, "days": 7}))
        lane = data["lanes"][0]
        self.assertEqual(lane["source"], "journal")
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q23"])

    def test_superseded_counts_live_replacements_only(self):
        entries = [
            self.entry("2026-12-08T04:00:00.000Z", "a|ws", "- **Q1** (0 j) — recente"),
            self.entry("2026-12-08T03:00:00.000Z", "a|ws", "- **Q2** (0 j) — ancienne"),
        ]
        # Ordre du store : la plus ancienne d'abord.
        journal = [self.entry(f"2026-12-07T0{i}:00:00.000Z", "a|ws",
                              f"- **Q1{i}** (1 j) — archivee") for i in range(5)]
        data = couq.collect([{"path": "global", "type": "global",
                              "entries": list(reversed(entries))}],
                            couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=(journal, {"served": True, "days": 7}))
        self.assertEqual(data["superseded_entries"], 1, data["superseded_entries"])

    def test_split_parts_of_a_condensed_entry_are_rejoined(self):
        journal = [
            self.entry("2026-12-06T00:30:00.000Z", "a|ws",
                       "**[PART 1/2]**\n\n- **Q1** (2 j) — premiere"),
            self.entry("2026-12-06T00:30:00.001Z", "a|ws",
                       "**[PART 2/2]**\n\n- **Q2** (1 j) — seconde"),
        ]
        data = couq.collect([], couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=(journal, {"served": True, "days": 7}))
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1", "Q2"])
        self.assertEqual(lane["parts"], [2, 2])
        self.assertFalse(lane["parts_orphan"])

    def test_a_live_orphan_part_does_not_mask_the_complete_journal_family(self):
        """Revue #5104 (IMPORTANT 1) : la condensation archive [PART 1/2] et
        laisse [PART 2/2] dans le vif. Recollé à part, le vif rend une
        orpheline horodatée +1 ms qui GAGNAIT sur la famille complète du
        journal — Q1 disparaissait de la vue."""
        live_orphan = self.entry("2026-12-08T04:00:00.001Z", "a|ws",
                                 "**[PART 2/2]**\n\n- **Q2** (1 j) — seconde")
        live_orphan["id"] = "m-part2"
        journal = [
            self.entry("2026-12-08T04:00:00.000Z", "a|ws",
                       "**[PART 1/2]**\n\n[ASK-USER] a:ws — 2 questions\n\n"
                       "- **Q1** (2 j) — premiere"),
            self.entry("2026-12-08T04:00:00.001Z", "a|ws",
                       "**[PART 2/2]**\n\n- **Q2** (1 j) — seconde"),
        ]
        journal[0]["id"] = "m-part1"
        journal[1]["id"] = "m-part2"  # déjà servi par le vif : dédupliqué
        data = couq.collect([{"path": "global", "type": "global",
                              "entries": [live_orphan]}],
                            couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=(journal, {"served": True, "days": 7}))
        self.assertEqual(len(data["lanes"]), 1, data["lanes"])
        lane = data["lanes"][0]
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1", "Q2"])
        self.assertEqual(lane["parts"], [2, 2])
        self.assertFalse(lane["parts_orphan"])
        self.assertEqual(lane["source"], "journal")

    def test_a_same_timestamp_journal_pair_keeps_the_last_store_row(self):
        """Revue #5104 (IMPORTANT 3) : le census est trié created_at ASC, id
        ASC ; deux déclarations au MÊME horodatage se départagent dans cet
        ordre — la dernière rangée du store gagne, pas la première."""
        journal = [self.entry("2026-12-08T04:00:00.000Z", "a|ws",
                              "- **Q1** (0 j) — premiere"),
                   self.entry("2026-12-08T04:00:00.000Z", "a|ws",
                              "- **Q2** (0 j) — seconde")]
        data = couq.collect([], couq.parse_ts("2026-12-08T05:00:00Z"),
                            journal=(journal, {"served": True, "days": 7}))
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]], ["Q2"])

    def test_the_journal_budget_covers_a_slow_paged_read(self):
        """Revue #5104 (IMPORTANT 2) : 8 s/page × 10 pages > le plancher de
        60 s hérité de la primitive, qui JETAIT les pages déjà lues. Le budget
        est dimensionné sur la lecture demandée."""
        organ = couq._load_store_reader()
        self.assertTrue(organ.census_paging_enabled())
        clock = {"t": 0.0}

        def transport(arguments, url, bearer, timeout=10.0,
                      return_rejected_text=False):
            clock["t"] += 8.0
            return self.census_envelope([])

        entries, report = couq.read_global_journal(
            organ, "u", "b", couq.parse_ts("2026-12-08T05:00:00Z"),
            days=7, call=transport)
        self.assertGreaterEqual(report["time_budget"],
                                organ.CENSUS_MAX_PAGES * 30.0)
        self.assertLessEqual(report["time_budget"], couq.JOURNAL_BUDGET_MAX_S)
        self.assertTrue(report["served"], report)
        self.assertEqual(clock["t"], 8.0)

        # Et la lecture paginée qui dépassait le plancher : 10 pages de 8 s,
        # dernière page complète — avant le correctif, 0 entrée rendue.
        def slow_paged(arguments, url, bearer, timeout=10.0,
                       return_rejected_text=False):
            clock["t"] += 8.0
            page = slow_paged.calls
            slow_paged.calls += 1
            if page < 9:
                row = json.dumps(
                    {"id": f"m-{page}",
                     "timestamp": f"2026-12-08T04:00:{page:02d}.000Z",
                     "author": {"machineId": "a", "workspace": "ws"},
                     "content": "- **Q1** (0 j) — archivee",
                     "tags": ["ASK-USER"]}, ensure_ascii=False)
                return {"content": [{"type": "text", "text":
                    '{"success": true, "action": "census", "key": "global",'
                    ' "messages": [' + row + ','
                    + ' --- OUTPUT TRUNCATED AT 300000 CHARACTERS ---'}]}
            return self.census_envelope([])

        slow_paged.calls = 0
        clock["t"] = 0.0
        budget = min(couq.JOURNAL_BUDGET_MAX_S, organ.CENSUS_MAX_PAGES * 30.0)
        entries, report = organ.read_journal_census(
            slow_paged, "u", "b", timeout=30.0, tags=couq.JOURNAL_TAGS,
            keys=["global"], since="2026-12-01T00:00:00Z", max_pages=12,
            time_budget=budget, clock=lambda: clock["t"])
        self.assertTrue(report["served"], report)
        self.assertEqual(report["paged"], {"global": 10})
        self.assertEqual(len(entries), 9)

    def test_an_unserved_journal_is_labelled_and_keeps_exit_zero(self):
        fake, _ = self.journal_reader([], served=False,
                                      reason="1 cle(s) sur 1 non servie(s) : global (test)")
        data = couq.collect(
            [{"path": "global", "type": "global",
              "entries": [self.entry("2026-12-08T04:00:00.000Z", "a|ws",
                                     "- **Q1** (0 j) — vivante")]}],
            couq.parse_ts("2026-12-08T05:00:00Z"), journal=fake(
                None, "u", "b", couq.parse_ts("2026-12-08T05:00:00Z")))
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertTrue(any("journal du global non servi" in w for w in data["warnings"]))
        note = couq.journal_degraded_note(data["journal"])
        self.assertIn("vue vivante seule", note)
        self.assertIn("horizon 7 j", note)
        text = couq.render_markdown(data)
        self.assertIn("**[VUE VIVANTE SEULE :", text)
        self.assertNotIn("Journal du global :", text)

    def test_a_served_journal_has_no_degraded_note(self):
        self.assertIsNone(couq.journal_degraded_note(None))
        self.assertIsNone(couq.journal_degraded_note({"served": True}))

    def test_the_default_days_is_seven_and_zero_disables_the_read(self):
        self.assertEqual(couq.DEFAULT_JOURNAL_DAYS, 7)
        self.assertIn("ask-user", couq.JOURNAL_TAGS)
        self.assertIn("ask user", couq.JOURNAL_TAGS)

    def test_read_global_journal_bounds_the_first_page(self):
        organ = couq._load_store_reader()
        calls = []
        transport_calls = []

        def transport(arguments, url, bearer, timeout=10.0,
                      return_rejected_text=False):
            # Le timeout réellement transmis est observé (revue NIT 4) : sans
            # lui, un repli à 10 s/page passerait inaperçu.
            transport_calls.append({"arguments": arguments, "timeout": timeout})
            return {"content": [{"type": "text", "text": json.dumps({
                "success": True, "action": "census", "key": "global",
                "type": "global", "messageCount": 1,
                "pgCensusWindow": "complete", "leadingTokens": True,
                "messages": [{
                    "id": "m-1", "timestamp": "2026-12-08T04:00:00.000Z",
                    "author": {"machineId": "a", "workspace": "ws"},
                    "content": "- **Q1** (0 j) — archivee",
                    "tags": ["ASK-USER"]}]})}]}

        entries, report = couq.read_global_journal(
            organ, "u", "b", couq.parse_ts("2026-12-08T05:00:00Z"),
            days=7, max_pages=12, call=transport)
        self.assertEqual(len(transport_calls), 1, transport_calls)
        self.assertEqual([c["timeout"] for c in transport_calls], [30.0])
        transport_calls = [c["arguments"] for c in transport_calls]
        self.assertEqual(transport_calls[0]["action"], "census")
        self.assertEqual(transport_calls[0]["type"], "global")
        self.assertEqual(transport_calls[0]["since"],
                         "2026-12-01T05:00:00.000+00:00")
        self.assertEqual(sorted(transport_calls[0]["tags"]),
                         sorted(couq.JOURNAL_TAGS))
        self.assertEqual(report["since"], transport_calls[0]["since"])
        self.assertEqual(report["days"], 7)
        self.assertTrue(report["served"], report)
        self.assertEqual(report["count"], 1)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["census"])
        self.assertEqual(entries[0]["lane"], "a|ws")

    def test_read_global_journal_without_horizon_reads_the_whole_journal(self):
        organ = couq._load_store_reader()
        seen = {}

        def transport(arguments, url, bearer, timeout=10.0,
                      return_rejected_text=False):
            seen["since"] = arguments.get("since")
            seen["tags"] = arguments["tags"]
            return {"content": [{"type": "text", "text": json.dumps({
                "success": True, "action": "census", "key": "global",
                "type": "global", "messageCount": 0,
                "pgCensusWindow": "complete", "leadingTokens": True,
                "messages": []})}]}

        entries, report = couq.read_global_journal(
            organ, "u", "b", couq.parse_ts("2026-12-08T05:00:00Z"),
            days=None, call=transport)
        self.assertIsNone(seen["since"])
        self.assertIsNone(report["since"])
        self.assertIsNone(report["days"])
        self.assertTrue(report["served"], report)
        self.assertEqual(entries, [])

    # --- le chemin main(), store bouchonné (aucun réseau) -------------------

    def run_main_with_store(self, journal, extra=()):
        organ = couq._load_store_reader()
        for name in ("_load_store_reader", "load_dashboards_from_store",
                     "read_global_journal"):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq._load_store_reader = lambda: organ
        couq.load_dashboards_from_store = (
            lambda url, bearer, timeout=10.0, intercom_limit=500:
                ([{"path": "global", "type": "global", "entries": [
                    self.entry("2026-11-18T05:00:00.000Z", "a|live",
                               "- **Q1** (0 j) — vivante")]}], []))
        fake, calls = self.journal_reader(journal)
        couq.read_global_journal = fake
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--now", NOW, *extra])
        return code, out.getvalue(), err.getvalue(), calls

    def test_main_an_unserved_journal_json_keeps_stdout_pure_and_warns_stderr(self):
        fake, calls = self.journal_reader(
            [], served=False, instrument_error="global : reponse census non-JSON")
        organ = couq._load_store_reader()
        for name in ("_load_store_reader", "read_global_journal",
                     "load_dashboards_from_store"):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq._load_store_reader = lambda: organ
        couq.read_global_journal = fake
        couq.load_dashboards_from_store = (
            lambda url, bearer, timeout=10.0, intercom_limit=500:
                ([{"path": "global", "type": "global", "entries": []}], []))
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--now", NOW, "--json"])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        data = json.loads(out.getvalue())  # stdout reste du JSON pur
        self.assertFalse(data["journal"]["served"])
        self.assertTrue(any("reponse census non-JSON" in w
                            for w in data["warnings"]), data["warnings"])
        self.assertIn("VUE VIVANTE SEULE", err.getvalue())
        self.assertIn("reponse census non-JSON", err.getvalue())

    def test_main_reads_the_journal_by_default(self):
        code, out, err, calls = self.run_main_with_store(
            [self.entry("2026-11-16T00:30:00.000Z", "b|condensed",
                        "- **Q23** (7 j) — condensee")], ["--json"])
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["days"], 7)
        self.assertIsNone(calls[0]["max_pages"])
        data = json.loads(out)
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|live", "b|condensed"])
        self.assertEqual(data["journal"]["lanes_restored"], 1)
        self.assertEqual(err, "")

    def test_main_journal_days_zero_disables_the_read(self):
        code, out, err, calls = self.run_main_with_store(
            [], ["--journal-days", "0", "--json"])
        self.assertEqual(code, 0, out + err)
        self.assertEqual(calls, [])
        data = json.loads(out)
        self.assertNotIn("journal", data)
        self.assertEqual(err, "")

    def test_main_journal_days_and_page_cap_are_forwarded(self):
        code, out, err, calls = self.run_main_with_store(
            [], ["--journal-days", "30", "--journal-max-pages", "40"])
        self.assertEqual(code, 0, out + err)
        self.assertEqual(calls[0]["days"], 30)
        self.assertEqual(calls[0]["max_pages"], 40)

    def test_main_an_unserved_journal_stays_exit_zero_and_says_so(self):
        fake, calls = self.journal_reader([], served=False,
                                          reason="global (journal PG non servi : timeout)")
        organ = couq._load_store_reader()
        for name in ("_load_store_reader", "read_global_journal",
                     "load_dashboards_from_store"):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq._load_store_reader = lambda: organ
        couq.read_global_journal = fake
        couq.load_dashboards_from_store = (
            lambda url, bearer, timeout=10.0, intercom_limit=500:
                ([{"path": "global", "type": "global", "entries": []}], []))
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--now", NOW])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        self.assertIn("VUE VIVANTE SEULE", out.getvalue())
        self.assertIn("VUE VIVANTE SEULE", err.getvalue())
        self.assertIn("journal PG non servi : timeout", err.getvalue())

    def test_main_rejects_a_negative_journal_horizon(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--journal-days", "-1", "--now", NOW])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("--journal-days", err.getvalue())

    def test_main_rejects_a_zero_page_cap(self):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--journal-max-pages", "0", "--now", NOW])
        self.assertEqual(code, 2)
        self.assertIn("--journal-max-pages", err.getvalue())


class PinnedBlocks(unittest.TestCase):
    """#5148 — les blocs épinglés du `global` entrent dans la vue des questions.

    Le bloc est vivant par construction (rangée de journal née archivée, que la
    condensation ne réécrit ni n'archive — ms#2097) : une lane qui y range son
    registre doit rester lisible, et le registre reste UN SEUL état — le bloc
    et l'entrée d'intercom d'une même lane ne font pas deux vues (contrainte
    de web2 du 06/12 : intercom, blocs et hors-global ne dérivent pas en
    trois listes).

    Aucun réseau ici : les blocs sont construits comme le serveur les sert
    (`lane`, `machine`, `workspace`, `content`, `updatedAt`) et lus par la
    primitive partagée `entries_from_messages`.
    """

    PINNED_NOW = "2026-12-12T20:00:00Z"
    REGISTRY = "[ASK-USER] a|ws — 1 question\n\n- **Q1** (2 j) — un registre épinglé"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.organ = couq._load_store_reader()

    def block(self, machine, workspace, content, updated_at):
        """Un bloc, sous la forme que le serveur sert (`toPinnedView`)."""
        return {"lane": f"{machine}:{workspace}", "machine": machine,
                "workspace": workspace, "content": content,
                "updatedAt": updated_at, "bytes": len(content.encode("utf-8")),
                "stale": False, "ageDays": 0}

    def served(self, blocks):
        """Le rapport de la lecture, tel que le lecteur le rend."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": True, "action": "read", "key": "global", "type": "global",
            "pinned": blocks, "pinnedCount": len(blocks)}))
        self.assertTrue(report["served"], report)
        return report

    def live_entry(self, ts, lane, body):
        return {"ts": couq.parse_ts(ts), "lane": lane, "body": body,
                "id": None, "tags": {"ask-user"}}

    def board(self, entries=(), pinned=None):
        board = {"path": "global", "type": "global", "entries": list(entries)}
        if pinned is not None:
            board["pinned"] = pinned
        return board

    def view(self, boards):
        return couq.collect(boards, couq.parse_ts(self.PINNED_NOW))

    # --- le bloc entre dans la vue -----------------------------------------

    def test_a_pinned_block_with_an_ask_user_entry_is_rendered(self):
        """Le critère de l'issue : un bloc épinglé portant une entrée ASK-USER
        est rendu par le collecteur avec ses questions."""
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        lane = data["lanes"][0]
        self.assertEqual(lane["source"], "pinned")
        self.assertEqual([q["qid"] for q in lane["questions"]], ["Q1"])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(data["pinned"]["declarations"], 1)
        self.assertEqual(data["pinned"]["lanes"], 1)
        text = couq.render_markdown(data)
        self.assertIn("a|ws (bloc épinglé du", text)
        self.assertIn("**Q1**", text)
        self.assertIn("Blocs épinglés du global", text)

    def test_the_block_and_the_entry_of_a_lane_are_one_view(self):
        """Le bloc plus récent que l'entrée remplace l'entrée — une seule
        lane, une seule liste."""
        live = self.live_entry("2026-12-10T10:00:00Z", "a|ws",
                               "[ASK-USER] a|ws — 1 question\n\n- **Q9** (4 j) — ancienne")
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board([live], report)])
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertEqual(data["lanes"][0]["source"], "pinned")
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]], ["Q1"])
        self.assertEqual(data["superseded_entries"], 1)

    def test_a_newer_entry_wins_over_an_older_block(self):
        """La lane a republié après son bloc : c'est l'entrée, plus récente,
        qui fait l'état."""
        live = self.live_entry("2026-12-12T19:00:00Z", "a|ws",
                               "[ASK-USER] a|ws — 1 question\n\n- **Q2** (0 j) — recente")
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board([live], report)])
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertEqual(data["lanes"][0]["source"], "live")
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]], ["Q2"])

    def test_a_block_without_the_ask_user_token_is_not_a_declaration(self):
        """Un bloc peut porter autre chose qu'un registre (handover, lane
        arrêtée) : il n'entre pas dans la vue, et le compte le dit — aucun
        format de bloc n'est imposé."""
        report = self.served([self.block(
            "a", "ws", "Handover en attente du user — la lane ne repart pas",
            "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual(data["lanes"], [])
        self.assertEqual(data["pinned"]["count"], 1)
        self.assertEqual(data["pinned"]["declarations"], 0)

    def test_an_unreadable_declaration_is_reported_not_skipped(self):
        """Un bloc qui annonce des questions sans ligne reconnue reste visible
        comme « format non parsé » (le même traitement qu'une entrée)."""
        report = self.served([self.block(
            "a", "ws", "[ASK-USER] a|ws — 2 questions\n\nDeux questions en texte libre.",
            "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertTrue(data["lanes"][0]["unparsed_format"])
        self.assertIn("format non parsé", couq.render_markdown(data))

    def test_a_block_that_cannot_be_read_is_counted_not_skipped(self):
        """Un bloc sans horodatage ne se lit pas : il est compté, avec son
        motif — jamais sauté en silence."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": True, "pinned": [
                {"lane": "a:ws", "machine": "a", "workspace": "ws",
                 "content": "[ASK-USER] a|ws"}]}))
        self.assertTrue(report["served"], report)
        self.assertEqual(report["entries"], [])
        self.assertEqual(len(report["unread"]), 1)
        data = self.view([self.board(pinned=report)])
        self.assertEqual(data["lanes"], [])
        self.assertTrue(any("bloc épinglé illisible" in w for w in data["warnings"]))

    def unreadable(self, machine):
        """Un bloc que le lecteur ne peut pas lire : pas d'horodatage."""
        return {"lane": f"{machine}:ws", "machine": machine, "workspace": "ws",
                "content": "[ASK-USER] " + machine + "|ws"}

    def pinned_summary(self, data):
        text = couq.render_markdown(data)
        return next(line for line in text.splitlines()
                    if "Blocs épinglés du global" in line)

    def test_an_unreadable_block_shows_its_reason_in_the_markdown(self):
        """Revue ai-01 de rx#5353 : la ligne de synthèse disait « 1 lu(s),
        0 retenu(s)… 1 sans jeton ASK-USER » d'un bloc ILLISIBLE — lu alors
        qu'il ne l'était pas, et sans son motif, qui ne vivait que dans
        `warnings` (JSON). Le motif se lit sur la ligne."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": True, "pinned": [self.unreadable("a")]}))
        line = self.pinned_summary(self.view([self.board(pinned=report)]))
        self.assertIn("0 lu(s)", line)
        self.assertIn("1 illisible(s), non lu(s) : a:ws : horodatage absent", line)
        self.assertNotIn("sans jeton ASK-USER", line)

    def test_the_summary_counts_the_unread_apart_from_the_read(self):
        """Un bloc lu sans registre et un bloc illisible : deux écarts, deux
        comptes — l'illisible n'entre ni dans « lu(s) » ni dans « sans jeton
        ASK-USER »."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": True, "pinned": [
                self.block("a", "ws", "Handover en attente du user",
                           "2026-12-12T18:00:00.000Z"),
                self.unreadable("b")]}))
        line = self.pinned_summary(self.view([self.board(pinned=report)]))
        self.assertIn("1 lu(s)", line)
        self.assertIn("1 sans jeton ASK-USER", line)
        self.assertIn("1 illisible(s), non lu(s) : b:ws : horodatage absent", line)

    # --- #5863 — le bloc sans jeton nomme sa lane ---------------------------

    def test_a_block_without_the_token_names_its_lane(self):
        """#5863 : « 3 sans jeton ASK-USER » ne dit pas à une lane si elle est
        l'un des trois — la lane lue sans son jeton est nommée, sur la ligne
        de synthèse du markdown et en JSON (`pinned.without_token`)."""
        report = self.served([self.block(
            "a", "ws", "Handover en attente du user — la lane ne repart pas",
            "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual(data["pinned"]["without_token"], ["a|ws"])
        self.assertEqual(data["pinned"]["declarations"], 0)
        self.assertEqual(data["lanes"], [])
        line = self.pinned_summary(data)
        self.assertIn("1 sans jeton ASK-USER", line)
        self.assertIn("non lu comme tel) : a|ws", line)

    def test_a_block_with_the_token_is_not_named(self):
        """Un bloc qui porte le jeton est une déclaration : sa lane n'entre
        pas dans `without_token`, et la ligne ne dit aucun écart."""
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual(data["pinned"]["without_token"], [])
        self.assertEqual(data["pinned"]["declarations"], 1)
        self.assertNotIn("sans jeton ASK-USER", couq.render_markdown(data))

    def test_only_the_lanes_without_the_token_are_named(self):
        """La forme réelle du 27/12 (po-2024, 15:25Z) : un bloc qui porte le
        jeton, deux qui ne le portent pas — `## ASK-USER — …` sans crochets
        (le jeton est entre crochets) et un titre en gras sans jeton. Seules
        les lanes des deux derniers sont nommées, dans l'ordre du tableau
        servi ; la première reste une déclaration."""
        report = self.served([
            self.block("po", "ws", self.REGISTRY.replace("a|ws", "po|ws"),
                       "2026-12-12T18:00:00.000Z"),
            self.block("p28", "CoursIA",
                       "## ASK-USER — p28:CoursIA\n\n- **Q1** (2 j) — sans crochets",
                       "2026-12-12T18:00:00.000Z"),
            self.block("ai", "webui",
                       "**ai:webui — 1 question ouverte (27/12)**\n\n- **Q1** (0 j) — gras",
                       "2026-12-12T18:00:00.000Z")])
        data = self.view([self.board(pinned=report)])
        self.assertEqual(data["pinned"]["without_token"],
                         ["p28|CoursIA", "ai|webui"])
        self.assertEqual(data["pinned"]["declarations"], 1)
        self.assertEqual([l["lane"] for l in data["lanes"]], ["po|ws"])
        line = self.pinned_summary(data)
        self.assertIn("3 lu(s)", line)
        self.assertIn("2 sans jeton ASK-USER (pas un registre, non lu comme "
                      "tel) : p28|CoursIA ; ai|webui", line)
        self.assertNotIn("po|ws", line)

    # --- la trace du bloc dans le journal -----------------------------------

    def trace(self, ts, lane, body, identifier=None, tags=("PINNED",)):
        """La rangée de JOURNAL que laisse l'écriture d'un bloc, par la
        primitive RÉELLE du census, depuis la forme serveur
        (`writeRooSyncPinnedBlock`, ms#2097) : née archivée, tag `PINNED`,
        id `<machine>:<workspace>:pinned-<horodatage>-<aléa>`, horodatée à
        l'instant de l'écriture — celui que la vue épinglée sert pour le bloc.
        `identifier` donné masque la marque de l'id ; `tags=()` la retire."""
        machine, workspace = lane.split("|")
        row = {"timestamp": ts,
               "author": {"machineId": machine, "workspace": workspace},
               "content": body, "tags": list(tags)}
        if identifier is None:
            stamp = couq.parse_ts(ts).strftime("%Y-%m-%dT%H%M%S")[:16]
            row["id"] = f"{machine}:{workspace}:pinned-{stamp}-k3f9"
        elif identifier:
            row["id"] = identifier
        return self.organ.census_entries([row])[0]

    def journal(self, entries):
        return entries, {"key": "global", "days": 7, "served": True,
                         "count": len(entries), "unserved": []}

    def test_a_block_wins_over_its_own_journal_trace(self):
        """Cas A (revue ai-01 de rx#5353) : l'écriture du bloc a laissé une
        rangée de journal au même horodatage. Le census la sert dès que le
        bloc porte le jeton ASK-USER (balise OU jeton de tête) ; au tri
        (vivant < bloc < journal, puis `>=` garde la dernière) elle passait
        devant le bloc : la lane se lisait « journal », `pinned.lanes` à 0."""
        written = "2026-12-12T18:00:00.000Z"
        report = self.served([self.block("a", "ws", self.REGISTRY, written)])
        data = couq.collect([self.board(pinned=report)],
                            couq.parse_ts(self.PINNED_NOW),
                            journal=self.journal(
                                [self.trace(written, "a|ws", self.REGISTRY)]))
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertEqual(data["lanes"][0]["source"], "pinned")
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]], ["Q1"])
        self.assertEqual(data["pinned"]["lanes"], 1)
        self.assertEqual(data["journal"]["pinned_traces_dropped"], 1)

    def test_a_rewritten_block_wins_over_both_of_its_traces(self):
        """Cas B : le bloc a été réécrit — deux rangées de trace, la dernière
        à l'horodatage de la tête. Même perte, même correctif."""
        first, head = "2026-12-11T09:00:00.000Z", "2026-12-12T18:00:00.000Z"
        report = self.served([self.block("a", "ws", self.REGISTRY, head)])
        data = couq.collect([self.board(pinned=report)],
                            couq.parse_ts(self.PINNED_NOW),
                            journal=self.journal([
                                self.trace(first, "a|ws", self.REGISTRY),
                                self.trace(head, "a|ws", self.REGISTRY)]))
        self.assertEqual([l["lane"] for l in data["lanes"]], ["a|ws"])
        self.assertEqual(data["lanes"][0]["source"], "pinned")
        self.assertEqual(data["pinned"]["lanes"], 1)
        self.assertEqual(data["journal"]["pinned_traces_dropped"], 2)

    def test_a_removed_block_is_not_listed_from_its_journal_trace(self):
        """Cas C : le propriétaire a retiré son bloc (rangée de tête à
        contenu vide, que la vue épinglée ne sert pas). La trace de
        l'ancien bloc restait lisible 7 jours au journal : le registre retiré
        se lisait encore ouvert. Une déclaration ARCHIVÉE d'une autre lane —
        une entrée d'intercom, sans marque de trace — reste servie."""
        report = self.served([])
        other = self.live_entry("2026-12-12T08:00:00Z", "b|ws",
                                "[ASK-USER] b|ws — 1 question\n\n- **Q7** (1 j) — archivee")
        data = couq.collect([self.board(pinned=report)],
                            couq.parse_ts(self.PINNED_NOW),
                            journal=self.journal([
                                self.trace("2026-12-12T18:00:00.000Z", "a|ws",
                                           self.REGISTRY),
                                dict(other, id="b:ws:ic-4d10", census=True)]))
        self.assertEqual([l["lane"] for l in data["lanes"]], ["b|ws"])
        self.assertEqual(data["lanes"][0]["source"], "journal")
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]], ["Q7"])
        self.assertEqual(data["journal"]["pinned_traces_dropped"], 1)
        self.assertNotIn("a|ws", couq.render_markdown(data))

    def test_each_trace_mark_alone_is_enough(self):
        """Les deux marques demandées par la revue, chacune suffisante :
        l'id (`:pinned-`) quand la balise manque, la balise `PINNED` quand
        l'id ne porte pas la marque."""
        written = "2026-12-12T18:00:00.000Z"
        report = self.served([self.block("a", "ws", self.REGISTRY, written)])
        for label, row in (("id sans balise",
                            self.trace(written, "a|ws", self.REGISTRY, tags=())),
                           ("balise sans marque d'id",
                            self.trace(written, "a|ws", self.REGISTRY,
                                       identifier="a:ws:ic-7f21"))):
            with self.subTest(label):
                data = couq.collect([self.board(pinned=report)],
                                    couq.parse_ts(self.PINNED_NOW),
                                    journal=self.journal([row]))
                self.assertEqual(data["lanes"][0]["source"], "pinned")
                self.assertEqual(data["journal"]["pinned_traces_dropped"], 1)

    def test_no_trace_dropped_leaves_the_report_as_it_was(self):
        """Sans trace, le rapport du journal ne gagne pas la clé : un lecteur
        ancien de `--json` y trouve ce qu'il y trouvait."""
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])
        data = couq.collect([self.board(pinned=report)],
                            couq.parse_ts(self.PINNED_NOW), journal=self.journal([]))
        self.assertNotIn("pinned_traces_dropped", data["journal"])

    def test_an_unserved_pinned_view_no_longer_falls_back_on_a_trace(self):
        """Limite mesurée du correctif : vue épinglée non servie (PG muet)
        et journal servi — la trace du bloc ne sert plus de repli. La lane
        n'est pas dans la vue, et la vue le DIT : le label « blocs épinglés
        non lus » est en tête du bloc markdown."""
        unserved = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": False, "pinnedWindow": "timeout"}))
        data = couq.collect([self.board(pinned=unserved)],
                            couq.parse_ts(self.PINNED_NOW),
                            journal=self.journal([self.trace(
                                "2026-12-12T18:00:00.000Z", "a|ws",
                                self.REGISTRY)]))
        self.assertEqual(data["lanes"], [])
        self.assertFalse(data["pinned"]["served"])
        self.assertEqual(data["journal"]["pinned_traces_dropped"], 1)
        self.assertIn("**[BLOCS ÉPINGLÉS NON LUS :", couq.render_markdown(data))

    def census_envelope(self, rows):
        """Rangées census, forme SERVEUR, telle que `entries_from_messages`
        les lit."""
        return {"content": [{"type": "text", "text": json.dumps({
            "success": True, "action": "census", "key": "global",
            "type": "global", "messageCount": len(rows),
            "pgCensusWindow": "complete", "leadingTokens": True,
            "messages": rows})}]}

    def test_main_keeps_the_block_as_the_state_when_the_journal_holds_its_trace(self):
        """De bout en bout, par la VRAIE lecture du journal (le census, sa
        primitive d'entrées) : le transport sert la trace du bloc en forme
        serveur, `main` rend la lane depuis son bloc."""
        written = "2026-12-12T18:00:00.000Z"
        payload = {"success": True, "action": "read", "key": "global",
                   "type": "global", "pinned": [
                       {"lane": "a:ws", "machine": "a", "workspace": "ws",
                        "content": self.REGISTRY, "updatedAt": written}],
                   "pinnedCount": 1}
        store_calls = []
        store = self.store_transport(store_calls, payload)

        def transport(arguments, url, bearer, timeout=10.0,
                      return_rejected_text=False):
            if arguments.get("action") == "census":
                return self.census_envelope([{
                    "id": "a:ws:pinned-2026-12-12T18000-k3f9",
                    "timestamp": written,
                    "author": {"machineId": "a", "workspace": "ws"},
                    "content": self.REGISTRY, "tags": ["PINNED"]}])
            return store(arguments, url, bearer, timeout, return_rejected_text)

        real = couq._load_store_reader()
        self.addCleanup(setattr, couq, "_load_store_reader",
                        getattr(couq, "_load_store_reader"))
        couq._load_store_reader = lambda: self.FakeOrgan(real, transport)
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = couq.main(["--now", self.PINNED_NOW])
        self.assertEqual(code, 0)
        self.assertEqual(store_calls[0]["action"], "list", store_calls)
        self.assertIn("a|ws (bloc épinglé du", out.getvalue())
        self.assertNotIn("a|ws (entrée du", out.getvalue())

    # --- une vue épinglée non servie se dit ---------------------------------

    def test_an_unserved_pinned_view_is_labelled_and_keeps_exit_zero(self):
        """PG muet, hôte sans moitié PG, hôte antérieur à la section : la vue
        est étiquetée, le code de sortie ne bouge pas — jamais « aucun bloc »."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": False, "pinnedWindow": "timeout",
            "message": "PostgreSQL n'a pas répondu (timeout)"}))
        self.assertFalse(report["served"])
        self.assertIn("timeout", report["reason"])
        data = self.view([self.board(pinned=report)])
        self.assertFalse(data["pinned"]["served"])
        self.assertTrue(any("blocs épinglés du global non lus" in w
                            for w in data["warnings"]))
        text = couq.render_markdown(data)
        self.assertIn("**[BLOCS ÉPINGLÉS NON LUS :", text)

    def test_a_host_without_the_section_is_not_served_either(self):
        """Un hôte antérieur à ms#2097 répond `success:false` sans
        `pinnedWindow` : le motif est dans le message."""
        report = couq.pinned_from_store_json(self.organ, json.dumps({
            "success": False,
            "message": "action=read ne sert que les sections v3"}))
        self.assertFalse(report["served"])
        self.assertIn("sections v3", report["reason"])

    def test_no_pinned_block_leaves_the_markdown_unchanged(self):
        """Une flotte sans bloc (l'état d'aujourd'hui) rend le même markdown
        qu'avant : la lecture ne change rien quand elle n'a rien à dire."""
        live = self.live_entry("2026-12-11T18:23:00Z", "a|ws",
                               "[ASK-USER] a|ws — 1 question\n\n- **Q4** (26 j) — EPIC")
        without = couq.render_markdown(self.view([self.board([live])]))
        with_empty = couq.render_markdown(self.view([
            self.board([live], {"served": True, "reason": None, "entries": [],
                                "unread": []})]))
        self.assertEqual(without, with_empty)

    def test_the_file_channels_do_not_read_pinned(self):
        """Un bloc vit dans le journal PostgreSQL : ni le miroir ni
        `--dashboard-file` ne le portent (comme le journal)."""
        path = self.root / "global.md"
        path.write_text("### [2026-12-11T18:23:00.000Z] a|ws\n[tags: ASK-USER]\n\n"
                        "- **Q4** (26 j, EPIC) — architecture\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = couq.main(["--dashboard-file", str(path), "--now",
                               self.PINNED_NOW])
        self.assertEqual(code, 0)
        self.assertNotIn("ÉPINGLÉS", out.getvalue())
        self.assertNotIn("ÉPINGLÉS", err.getvalue())

    # --- la lecture du store -----------------------------------------------

    class FakeOrgan:
        """Le lecteur store réel, avec un transport bouchonné."""

        def __init__(self, real, transport):
            self._real = real
            self._transport = transport

        def __getattr__(self, name):
            return getattr(self._real, name)

        def _load_transport(self):
            return self._transport

    def store_transport(self, calls, pinned_payload):
        def transport(arguments, url, bearer, timeout=10.0,
                      return_rejected_text=False):
            calls.append(dict(arguments))
            if arguments.get("action") == "list":
                text = json.dumps({"success": True,
                                   "dashboards": [{"key": "global"}]})
            elif arguments.get("section") == "pinned":
                text = json.dumps(pinned_payload)
            else:
                text = json.dumps({
                    "success": True, "action": "read", "key": "global",
                    "type": "global", "messageCount": 1,
                    "data": {"intercom": {"messages": [{
                        "id": "m-1", "timestamp": "2026-12-12T19:00:00.000Z",
                        "author": {"machineId": "b", "workspace": "ws"},
                        "content": "[ASK-USER] b|ws — 1 question\n\n"
                                   "- **Q2** (0 j) — intercom",
                        "tags": ["ASK-USER"]}]}}})
            return {"content": [{"type": "text", "text": text}]}
        return transport

    def test_the_store_reads_the_pinned_section_of_the_global(self):
        """Un appel de plus, sur le même transport, avec l'IDENTIFICATION du
        `read` vivant (type) et la seule section changée."""
        calls = []
        payload = {"success": True, "action": "read", "key": "global",
                   "type": "global", "pinned": [
                       {"lane": "a:ws", "machine": "a", "workspace": "ws",
                        "content": "[ASK-USER] a|ws — 1 question\n\n"
                                   "- **Q1** (2 j) — un registre épinglé",
                        "updatedAt": "2026-12-12T18:00:00.000Z"}],
                   "pinnedCount": 1}
        real = couq._load_store_reader()
        for name in ("_load_store_reader",):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq._load_store_reader = lambda: self.FakeOrgan(
            real, self.store_transport(calls, payload))
        boards, errors = couq.load_dashboards_from_store("u", "b")
        self.assertEqual(errors, [])
        pinned_calls = [c for c in calls if c.get("section") == "pinned"]
        self.assertEqual(len(pinned_calls), 1, calls)
        self.assertEqual(pinned_calls[0]["type"], "global")
        self.assertEqual(pinned_calls[0]["action"], "read")
        self.assertTrue(boards[0]["pinned"]["served"])
        self.assertEqual(len(boards[0]["pinned"]["entries"]), 1)
        self.assertEqual(boards[0]["pinned"]["entries"][0]["lane"], "a|ws")
        # L'intercom du `global` est toujours lu : les deux lectures coexistent.
        self.assertEqual([e["lane"] for e in boards[0]["entries"]], ["b|ws"])

    def test_main_renders_a_pinned_block_with_its_questions(self):
        """Le critère de l'issue, de bout en bout : fixture, aucun MCP."""
        report = self.served([self.block("a", "ws", self.REGISTRY,
                                         "2026-12-12T18:00:00.000Z")])

        def fake_store(url, bearer, timeout=10.0, intercom_limit=500):
            return [self.board(pinned=report)], []

        def fake_journal(organ, url, bearer, now, days=couq.DEFAULT_JOURNAL_DAYS,
                         timeout=30.0, max_pages=None, call=None):
            return [], {"key": "global", "days": days, "served": True,
                        "count": 0, "unserved": []}

        for name in ("load_dashboards_from_store", "read_global_journal"):
            self.addCleanup(setattr, couq, name, getattr(couq, name))
        couq.load_dashboards_from_store = fake_store
        couq.read_global_journal = fake_journal
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = couq.main(["--now", self.PINNED_NOW])
        self.assertEqual(code, 0)
        self.assertIn("a|ws (bloc épinglé du", out.getvalue())
        self.assertIn("**Q1**", out.getvalue())


class QuestionText(unittest.TestCase):
    """roo-extensions #5295 — `question_text` : le texte brut de chaque
    question, tel que le parseur de la déclaration la délimite.

    L'organe ne lit AUCUNE sonde de mort : il rend le texte pour que l'action
    `user_questions` du RSM y applique la seule grammaire des sondes (un
    parseur par grammaire — décision `myia-ai-01` du 12/12). Champ additif de
    la sortie `--json` : un lecteur ancien l'ignore, le bloc markdown ne
    l'imprime pas.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths, name="global.md"):
        argv = []
        for path in paths or (self.dashboard(name, ""),):
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def test_a_question_text_stops_at_the_next_question(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
  - Demandé : oui / non.
- **Q2** (4 j, y) — seconde question
  - Demandé : a / b.
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["question_text"] for q in questions], [
            "- **Q1** (3 j, x) — premiere question\n- Demandé : oui / non.",
            "- **Q2** (4 j, y) — seconde question\n- Demandé : a / b.",
        ])

    def test_the_last_question_text_runs_to_the_end_of_the_entry(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
  - Demandé : oui / non.
  - Sans réponse : rien ne bouge.
""")
        [question] = self.data(path)["lanes"][0]["questions"]
        self.assertEqual(question["question_text"].splitlines(), [
            "- **Q1** (3 j, x) — premiere question",
            "- Demandé : oui / non.",
            "- Sans réponse : rien ne bouge.",
        ])

    # --- roo-extensions #5509, volet 1 : une sonde n'appartient qu'à sa
    # question (point 4 de ms#2170, décision `myia-ai-01` du 18/12) ---------

    RUBRIC_AFTER_LAST_QUESTION = """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
  - Demandé : oui / non.
%s
- ms#2232 attend sa relecture.
- pr:owner/repo#12 merged
"""

    def test_the_last_question_text_stops_at_a_foreign_rubric(self):
        # Témoin du cas (i) de ms#2170 : les lignes écrites après la dernière
        # question, sous une rubrique étrangère, ne sont plus rattachées à
        # cette question — une sonde écrite là ne se lit plus comme la sienne.
        # Les trois formes de titre mesurées sur le `global` (18/12 : 29
        # titres dans la queue d'une question, 773 entrées).
        for rubric in ("**Pour info**", "### Pour info",
                       "**Pour info (relevé du jour)** :"):
            with self.subTest(rubric=rubric):
                path = self.dashboard("global.md",
                                      self.RUBRIC_AFTER_LAST_QUESTION % rubric)
                [question] = self.data(path)["lanes"][0]["questions"]
                self.assertEqual(question["question_text"].splitlines(), [
                    "- **Q1** (3 j, x) — premiere question",
                    "- Demandé : oui / non.",
                ])

    def test_a_rubric_between_two_questions_ends_the_text_there(self):
        # Même défaut, entre deux questions : la rubrique n'est le texte
        # d'aucune des deux — le cas (i) n'est pas propre à la dernière.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
**Pour info**
- pr:owner/repo#12 merged
- **Q2** (4 j, y) — seconde question
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["question_text"] for q in questions], [
            "- **Q1** (3 j, x) — premiere question",
            "- **Q2** (4 j, y) — seconde question",
        ])

    def test_field_lines_are_not_rubrics(self):
        # Les lignes de champ du mandat restent dans le texte de leur question
        # : une puce, une numérotation, un gras suivi de son texte, une fin
        # par deux points — aucune n'est un titre (mesuré le 18/12 : 47
        # lignes finissant par deux points dans la queue d'une question, les
        # champs du mandat presque toutes).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
  - Ce qui se passe : le hub tourne sur une image du 16/12.
  1. **Ce qui est demandé** :
  **Ce qui arrive sans réponse** : rien ne bouge.
  - Pour info : le registre suit.
  Faits sans question user (prose du cycle) :
  - **Une phrase entière en gras.** suivie de sa fin : elle reste un champ.
""")
        [question] = self.data(path)["lanes"][0]["questions"]
        self.assertEqual(question["question_text"].count("\n"), 6)

    def test_a_field_written_as_a_standalone_title_ends_the_text(self):
        # Un libellé de champ écrit comme un titre (tout en gras, rien
        # derrière) est lu comme une rubrique : la règle d'écriture dit
        # « une sonde s'écrit directement sous sa question » (page d'usage).
        # Une sonde écrite dessous est comptée orpheline, jamais perdue en
        # silence.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
**Ce qui est demandé**
- (a) ou (b).
- pr:owner/repo#12 merged
""")
        [lane] = self.data(path)["lanes"]
        [question] = lane["questions"]
        self.assertEqual(question["question_text"],
                         "- **Q1** (3 j, x) — premiere question")
        self.assertEqual(lane["unattached_probes"], {"lost": 0, "orphan": 1})

    def test_a_probe_under_a_foreign_rubric_is_counted_orphan(self):
        # La sonde détachée du cas (i) ne disparaît pas : elle est comptée,
        # et dite dans `warnings` — que l'action `user_questions` du RSM
        # relaie telle quelle.
        path = self.dashboard("global.md", self.RUBRIC_AFTER_LAST_QUESTION
                              % "**Pour info**")
        data = self.data(path)
        [lane] = data["lanes"]
        self.assertEqual(lane["unattached_probes"], {"lost": 0, "orphan": 1})
        [warning] = [w for w in data["warnings"] if "sonde" in w]
        self.assertEqual(warning, "a|ws : 1 ligne(s) de sonde rattachée(s) à "
                         "aucune question lue — 1 orpheline(s), 0 perdue(s) "
                         "d'une question absorbée (entrée du "
                         "2026-11-17T18:23:00+00:00)")

    def test_a_probe_between_the_declaration_and_the_first_question_is_orphan(
            self):
        # Cas (iii) de ms#2170 : une sonde écrite entre la ligne de
        # déclaration et la première question n'appartient à aucune.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.
- msg:ask-user-a-ws-20261209 replied
- **Q1** (3 j, x) — premiere question
""")
        [lane] = self.data(path)["lanes"]
        self.assertEqual(lane["unattached_probes"], {"lost": 0, "orphan": 1})
        self.assertNotIn("msg:ask-user-a-ws-20261209",
                         lane["questions"][0]["question_text"])

    def test_a_probe_of_a_bullet_absorbed_by_a_table_row_is_counted_lost(self):
        # Cas (ii) de ms#2170 : la question posée en puce avec sa sonde, puis
        # reprise en rangée de tableau, ne garde que sa rangée. La sonde de
        # la puce est comptée perdue — plus jamais sans signal.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q9** (3 j) — un choix
  - pr:owner/repo#9 merged
| Q (âge) | Demandé |
|---|---|
| **Q9** (3 j) | a / b |
""")
        [lane] = self.data(path)["lanes"]
        [question] = lane["questions"]
        self.assertEqual(question["question_text"], "| **Q9** (3 j) | a / b |")
        self.assertEqual(lane["unattached_probes"], {"lost": 1, "orphan": 0})

    def test_a_probe_directly_under_its_question_raises_no_signal(self):
        # La forme mesurée sur le `global` (po-2024:CoursIA, 16/12) : la
        # sonde ouvre la ligne juste sous sa question, les champs suivent.
        # Ni clé, ni avertissement : le champ n'existe que sur un écart.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.
- **Q-SLOT-32501** (0 j) — Où ranger le carnet (issue #32501) ?
- issue:owner/repo#32501 closed
- Ce qui se passe : trois carnets annexes existent déjà.
- Demandé : un choix, (a), (b) ou (c).
""")
        data = self.data(path)
        [lane] = data["lanes"]
        self.assertNotIn("unattached_probes", lane)
        self.assertEqual(data["warnings"], [])
        self.assertEqual(lane["questions"][0]["question_text"].splitlines()[1],
                         "- issue:owner/repo#32501 closed")

    def test_a_probe_line_outside_the_grammar_is_still_counted(self):
        # Le signal porte sur la LIGNE, pas sur sa grammaire : `pr:owner#7
        # merged` est hors grammaire (lu `probe-malformed` par le RSM), la
        # ligne reste une sonde écrite — et rattachée à personne ici.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.
- pr:owner#7 merged
- **Q1** (3 j, x) — premiere question
""")
        [lane] = self.data(path)["lanes"]
        self.assertEqual(lane["unattached_probes"], {"lost": 0, "orphan": 1})

    def test_a_closed_entry_raises_no_probe_signal(self):
        # Une entrée close ne porte aucune question ouverte : une ligne de
        # sonde qui y traîne ne dit rien, elle n'est pas comptée.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER][CLOS] a|ws — plus aucune question ouverte.
- pr:owner/repo#12 merged
""")
        [lane] = self.data(path)["lanes"]
        self.assertNotIn("unattached_probes", lane)

    def test_a_foreign_line_without_the_form_of_a_title_does_not_cut(self):
        # Borne du cas (i), mesurée le 18/12 : seul un TITRE arrête le texte.
        # Une ligne étrangère sans forme de titre (une phrase finissant par
        # deux points) ne coupe pas — une sonde écrite dessous reste dans le
        # texte de la question qui précède, et n'est pas comptée. C'est le
        # sens sûr (la question ne peut que perdre une sonde), et la règle
        # d'écriture de la page d'usage le couvre : rien entre une question
        # et sa sonde.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 1 question ouverte.
- **Q1** (3 j, x) — premiere question
Pour memoire, sans objet pour le registre :
- pr:owner/repo#12 merged
""")
        [lane] = self.data(path)["lanes"]
        [question] = lane["questions"]
        self.assertEqual(question["question_text"].splitlines(), [
            "- **Q1** (3 j, x) — premiere question",
            "Pour memoire, sans objet pour le registre :",
            "- pr:owner/repo#12 merged",
        ])
        self.assertNotIn("unattached_probes", lane)

    def test_a_probe_under_a_table_is_attached_to_the_last_row_and_not_counted(
            self):
        # Borne mesurée le 18/12 : une sonde écrite sous un tableau entre
        # dans le texte de la dernière rangée — elle est rattachée, donc
        # non comptée — et l'action `user_questions` du RSM ne donne à la
        # grammaire que la rangée : la sonde n'y est pas lue. Une question
        # posée en tableau ne porte pas de sonde (page d'usage).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.
| Q (âge) | Demandé |
|---|---|
| **Q4** (49 j) | a / b |
| **Q5** (2 j) | a / b |

pr:owner/repo#12 merged
""")
        [lane] = self.data(path)["lanes"]
        questions = lane["questions"]
        self.assertEqual([q["qid"] for q in questions], ["Q4", "Q5"])
        self.assertEqual(questions[0]["question_text"],
                         "| **Q4** (49 j) | a / b |")
        self.assertEqual(questions[1]["question_text"].splitlines(), [
            "| **Q5** (2 j) | a / b |",
            "pr:owner/repo#12 merged",
        ])
        self.assertNotIn("unattached_probes", lane)

    def test_a_paragraph_question_keeps_its_line_in_the_reading_order(self):
        # #5104 volet 5 + #5295 : le paragraphe est lu APRÈS la boucle des
        # lignes ; il se replace à sa ligne, sinon `question_text` (qui court
        # jusqu'à l'index suivant) lui donnerait le texte de la question
        # listée en dessous — et le rendrait après elle dans l'ordre de lecture.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] a|ws — 2 questions ouvertes.

Le relais expire. Demande : oui/non. Sans réponse : le service tombe.
- **Q7** (3 j, x) — seconde question
  - Demande : a / b.
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["qid"] for q in questions],
                         ["~Le relais expire. Demand", "Q7"])
        self.assertEqual(questions[0]["question_text"],
                         "Le relais expire. Demande : oui/non. "
                         "Sans réponse : le service tombe.")
        self.assertEqual(questions[1]["question_text"].splitlines(), [
            "- **Q7** (3 j, x) — seconde question",
            "- Demande : a / b.",
        ])

    def test_a_probe_line_under_the_question_is_in_its_text(self):
        # La forme de sonde que lit l'action du RSM (ms#2159) : une ligne qui
        # OUVRE par le préfixe, tolérée sous une puce. L'organe ne la lit pas —
        # il la rend, dans le texte de la question qui la précède.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — activer le login par tunnel : oui / non ?
  - pr:owner/repo#12 merged
- **Q2** (4 j, y) — seconde question
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["qid"] for q in questions], ["Q1", "Q2"])
        self.assertEqual(questions[0]["question_text"].splitlines()[-1],
                         "- pr:owner/repo#12 merged")
        self.assertNotIn("pr:owner/repo#12 merged", questions[1]["question_text"])

    def test_table_rows_share_their_line_only(self):
        # Une rangée ne porte qu'une ligne : les questions d'un groupe (une
        # par issue) ont toutes pour texte la rangée qui les pose.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

| Q (âge) | Demandé | Morte si |
|---|---|---|
| **Q4** (49 j) | EPIC #19571 : (a) serveur HTTP | réponse |
| **A** | panel humain — #20222, #10355 | 0 j |
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["qid"] for q in questions], ["Q4", "#20222", "#10355"])
        self.assertEqual(questions[0]["question_text"],
                         "| **Q4** (49 j) | EPIC #19571 : (a) serveur HTTP | réponse |")
        self.assertEqual(questions[1]["question_text"], questions[2]["question_text"])
        self.assertTrue(questions[2]["question_text"].startswith("| **A** |"))

    def test_metadata_lines_and_fenced_code_stay_out_of_the_text(self):
        # Le texte est ce que le parseur a LU : ni les lignes de métadonnées,
        # ni l'intérieur d'un clauseau de code (une sonde en exemple n'en est
        # pas une).
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]
[msg: ask-user-a-ws-20261209]

- **Q1** (3 j, x) — premiere question

```
pr:owner/repo#12 merged
```

- **Q2** (4 j, y) — seconde question
""")
        questions = self.data(path)["lanes"][0]["questions"]
        self.assertEqual([q["question_text"] for q in questions],
                         ["- **Q1** (3 j, x) — premiere question",
                          "- **Q2** (4 j, y) — seconde question"])

    def test_a_question_carried_by_the_declaration_line_starts_there(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

[ASK-USER] pret au clic — **Q80, collecteur d'evenements Docker** (mandat du 11/11)

**Ce qui se passe** : l'installation demande une fenetre UAC.
""")
        [question] = self.data(path)["lanes"][0]["questions"]
        self.assertEqual(question["question_text"], "\n".join([
            "[ASK-USER] pret au clic — **Q80, collecteur d'evenements Docker** (mandat du 11/11)",
            "**Ce qui se passe** : l'installation demande une fenetre UAC.",
        ]))

    def test_a_split_entry_is_read_on_its_rejoined_body(self):
        # Les parties d'un même append se recollent AVANT la lecture : une
        # sonde ouvrant la partie 2 appartient à la dernière question de la 1.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

**[PART 1/2]**

- **Q1** (10 j, x) — premiere

### [2026-11-17T18:23:00.001Z] a|ws
[tags: ASK-USER]

**[PART 2/2]**

  - pr:owner/repo#12 merged
""")
        [question] = self.data(path)["lanes"][0]["questions"]
        self.assertEqual(question["question_text"].splitlines()[-1],
                         "- pr:owner/repo#12 merged")

    def test_the_private_line_index_never_leaves_the_organ(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW, "--json"])
        self.assertEqual(code, 0)
        self.assertNotIn(couq.QUESTION_LINE_KEY, out.getvalue())
        [question] = json.loads(out.getvalue())["lanes"][0]["questions"]
        self.assertEqual(sorted(question),
                         ["age_days", "excerpt", "qid", "question_text", "state"])

    def test_the_markdown_block_does_not_print_the_texts(self):
        # Le bloc markdown reste la vue courte : le texte n'élargit que le JSON.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK-USER]

- **Q1** (3 j, x) — premiere question
  - champ-visible-en-json-seulement
""")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(["--dashboard-file", str(path), "--now", NOW])
        self.assertEqual(code, 0)
        self.assertIn("premiere question", out.getvalue())
        self.assertNotIn("champ-visible-en-json-seulement", out.getvalue())


class Volet6ClosedAfterParenAndNewCount(unittest.TestCase):
    """#5104 volet 6 — deux lectures fausses mesurées sur la vue du 15/12.

    (D) Une question que l'entrée DIT close était rendue OUVERTE
    (myia-po-2028:vllm, 14/12 23:49Z) : `[ASK-USER] … — **0 question ouverte,
    1 close.** Entrée retirée : Q-gh-jeton (ouverte le 12/12, sans réponse
    depuis 3 j) est close — …`. Le mot de champ « sans réponse » vit DANS la
    parenthèse d'âge : FIELD_TAIL_RE coupait le sujet avant la marque « est
    close », et la branche `Qid (paren) copula marque` de CLOSED_HINT_RE était
    morte. La parenthèse attachée au Qid se saute désormais avant la coupe.

    (A) « N question(s) nouvelle(s) » n'était pas un compte annoncé : à défaut
    de compte « ouvert », `announced_open` rendait None, la lecture des
    paragraphes (volet 5) s'arrêtait là, et la question restait HORS de la vue
    (myia-ai-01:CoursIA, 15/12 01:02Z, Z30). Le compte des nouvelles en tient
    lieu SEULEMENT quand aucun compte « ouvert » n'est écrit, et jamais sous sa
    forme zéro (« aucune question nouvelle » ne dit pas combien restent
    ouvertes)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths, name="global.md"):
        argv = []
        for path in paths or (self.dashboard(name, ""),):
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def lane(self, text):
        return self.data(self.dashboard("global.md",
                                        "### [2026-11-17T18:23:00.000Z] a|ws\n"
                                        "[tags: ASK-USER]\n\n" + text))["lanes"][0]

    # --- (D) la marque de clôture écrite après la parenthèse attachée -------

    def test_the_measured_po2028_entry_is_read_closed(self):
        lane = self.lane("[ASK-USER] myia-po-2028:vllm — 15/12 ~23:49Z — "
                         "**0 question ouverte, 1 close.** Entrée retirée : "
                         "Q-gh-jeton (ouverte le 12/12, sans réponse depuis 3 j) "
                         "est close — `gh auth status` mesuré ce cycle : compte "
                         "lu, id rendu. Aucune question nouvelle.")
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["question_count_closed"], 1)
        [question] = lane["questions"]
        self.assertEqual(question["qid"], "Q-gh-jeton")
        self.assertEqual(question["state"], "closed")
        self.assertEqual(question["age_days"], 3)
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_field_word_inside_the_paren_does_not_hide_the_marks(self):
        cases = {
            "Q1 (2 j, sans réponse depuis 2 j) est close": "closed",
            "Q2 (1 j, sans réponse) a été fermée le 06/12": "closed",
            "Q3 (0 j, sans réponse) est retirée": "closed",
            "Q4 (0 j, sans réponse) est répondue « OK Go »": "closed",
            # la garde #5228/#5247 vit dans la suite : une réponse partielle
            # ne ferme pas, même quand le sujet commence après la parenthèse.
            "Q5 (0 j, sans réponse) est répondue « OK pour a) » — b) reste posé ?":
                "open",
            # les formes négatives ou conditionnelles restent OUVERTES — la
            # direction coûteuse est la question close lue ouverte, mais une
            # ouverte qui disparaît de la vue l'est autant.
            "Q6 (2 j, sans réponse depuis 2 j) n'est pas close": "open",
            "Q7 (2 j, sans réponse depuis 2 j) reste ouverte": "open",
            "Q8 (2 j, sans réponse depuis 2 j) semble close": "open",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                lane = self.lane("[ASK-USER] a|ws — entrée retirée : " + text)
                [question] = lane["questions"]
                self.assertEqual(question["state"], expected)

    def test_a_text_without_a_leading_qid_paren_is_unchanged(self):
        # La coupe au premier champ reste ce qu'elle était partout ailleurs.
        self.assertEqual(couq._finish_question("Q9", None,
                                               "Q9 — sans réponse depuis 4 j — close quand : "
                                               "réponse écrite")["state"], "open")
        self.assertEqual(couq._finish_question("Q10", None,
                                               "Q10 (12 j, aucun choix fermé) — le choix reste "
                                               "à trancher")["state"], "open")

    def test_a_bullet_line_with_the_same_shape_still_reads_closed(self):
        # La forme à puce retire déjà la tête (QID_HEAD_RE) : le volet ne la
        # change pas, la parenthèse seule portait la marque.
        lane = self.lane("[ASK-USER] a|ws — une question close.\n\n"
                         "- **Q11 (3 j, sans réponse depuis 3 j)** est close")
        self.assertEqual(lane["questions"][0]["state"], "closed")

    # --- (A) « N question(s) nouvelle(s) » : le compte de secours ------------

    def test_the_measured_ai01_paragraph_is_read(self):
        lane = self.lane("[ASK-USER] myia-ai-01:CoursIA — 15/12 01:05Z — "
                         "**relevé du registre vivant : 38 réponses "
                         "enregistrées et relayées aux lanes.**\n\n"
                         "**1 question nouvelle (Z30)** — *Ce qui se passe* : "
                         "le Doc n'est plus régénéré. *Demandé* : accepter la "
                         "page d'autorisation (oui / plus tard). *Sans réponse* : "
                         "relevés en lecture seule, Doc figé. *Reco* : oui. "
                         "*Close quand* : un export DOCX réussit.")
        self.assertEqual(lane["announced_open"], 1)
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["question_count_open"], 1)
        [question] = lane["questions"]
        self.assertEqual(question["state"], "open")
        self.assertEqual(question["qid"], "~1 question nouvelle (Z30")
        self.assertIn("un export DOCX réussit", question["question_text"])

    def test_new_counts_in_digits_and_words(self):
        for text, expected in {
            "2 questions nouvelles": 2,
            "1 question nouvelle (Q-SIG)": 1,
            "une question nouvelle": 1,
            "deux questions nouvelles": 2,
            "1 question neuve": 1,
            "Entrée reposée : 2 questions nouvelles (a, b).": 2,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(couq.announced_open(text), expected)

    def test_zero_new_counts_are_not_an_open_count(self):
        # « aucune question nouvelle » n'annonce pas zéro OUVERTE : lire 0
        # inventerait une note « déclare 0 question ouverte » sur une entrée
        # qui n'a rien déclaré de tel.
        for text in ("aucune question nouvelle",
                     "Aucune question nouvelle, aucune close.",
                     "0 question nouvelle",
                     "aucune question neuve",
                     "Pas de question nouvelle.",
                     "Fait neuf, sans question nouvelle."):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))
        lane = self.lane("[ASK-USER] a|ws — **1 question ouverte.** Aucune "
                         "question nouvelle.\n\n"
                         "- **Q1** (3 j, x) — toujours ouverte")
        self.assertEqual(lane["announced_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])

    def test_an_open_count_still_wins_over_a_new_count(self):
        # Formes mesurées : « 3 questions + 2 gestes. Entrée reposée : deux
        # questions nouvelles » (ai-01:LivresAgités, 09/12), « Incident : 2
        # questions nouvelles, 1 toujours ouverte » (po-2025:claudish, 11/12) :
        # le compte de nouvelles n'est PAS le total des ouvertes.
        self.assertEqual(couq.announced_open(
            "3 questions + 2 gestes. Entrée reposée : deux questions nouvelles "
            "(Google Drive, mises à jour automatiques)"), None)
        lane = self.lane("[ASK-USER] a|ws — **1 question ouverte, 2 questions "
                         "nouvelles.**\n\n- **Q1** (0 j, x) — la nouvelle")
        self.assertEqual(lane["announced_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        # Le conditionnel ne compte pas quand un compte ouvert existe.
        self.assertEqual(couq.announced_open(
            "2 questions ouvertes ; reposera si une question neuve apparaît."), 2)

    def test_a_new_count_beside_its_listed_questions_does_not_over_read(self):
        lane = self.lane("[ASK-USER] a|ws — **1 question nouvelle (Q-SIG)** ; "
                         "le reste inchangé.\n\n"
                         "- **Q-SIG** (0 j) — la nouvelle. Demandé : (a) ou (b).")
        self.assertEqual(lane["announced_open"], 1)
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["questions"][0]["qid"], "Q-SIG")
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_zero_new_count_does_not_unlock_a_paragraph(self):
        # Sans compte « ouvert » et avec « aucune question nouvelle », la
        # lecture des paragraphes reste arrêtée (comportement d'avant).
        lane = self.lane("[ASK-USER] a|ws — Aucune question nouvelle.\n\n"
                         "Texte de suivi. Demandé : (a) ou (b). Sans réponse : "
                         "rien ne bouge.")
        self.assertIsNone(lane["announced_open"])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])

    # --- (A, revue ai-01 du 18/12) une mention CONDITIONNELLE n'annonce rien --

    def test_a_conditional_mention_is_not_an_announcement(self):
        # Fixture de la revue (6402489609). Sur `main` : aucune question,
        # entrée non parsée. Sans la garde, `announced_open` valait 1 : le
        # conditionnel ouvrait une place et la ligne de suivi remontait comme
        # demande utilisateur, l'entrée « parsée ».
        lane = self.lane("[ASK-USER] a|ws — On ne repostera que si une question "
                         "neuve apparaît.\n\n"
                         "Piste de suivi. Demandé : (a) ou (b). Sans réponse : "
                         "rien ne bouge.")
        self.assertIsNone(lane["announced_open"])
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["declaration_notes"], [])

    def test_conditional_forms_do_not_count(self):
        for text in (
                "reposera si une question neuve apparaît.",
                "On ne repostera que si une question neuve apparaît.",
                "reposée au cas où une question nouvelle apparaîtrait.",
                "Rien ne change, à moins qu'une question nouvelle ne survienne.",
                "Pourvu qu'une question nouvelle apparaisse, l'entrée revient.",
                "Reposté à condition qu'une question nouvelle soit posée.",
                "L'entrée revient en cas d'une question nouvelle.",
                "Dans l'hypothèse d'une question nouvelle, l'entrée revient.",
                "Reposée, le cas échéant, avec une question nouvelle.",
                "La lane ouvrirait une question nouvelle.",
                "Il n'y aurait une question nouvelle que sur ta demande.",
                "Reposée quand une question nouvelle apparaît.",
                "Reposée dès qu'une question nouvelle apparaît.",
                "L'entrée revient lorsqu'une question nouvelle est posée.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))
        # Et en chiffres, sur la ligne de déclaration : même garde.
        for text in (
                "[ASK-USER] a|ws — repostée si 1 question nouvelle apparaît.",
                "[ASK-USER] a|ws — la lane ouvrirait 2 questions nouvelles.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))

    def test_assertive_sentences_are_still_announcements(self):
        # La direction coûteuse : une vraie annonce ne doit pas disparaître.
        for text, expected in {
                # `cas` seul n'est pas une condition ; `sauf` annonce celle-là
                "Dans ce cas, une question nouvelle (Q1)": 1,
                "sans clôture, sauf une question nouvelle (Q1)": 1,
                # une condition posée dans une phrase ANTÉRIEURE ne retire rien
                "S'il le faut, je relance. Une question nouvelle (Q1)": 1,
                "On ne repostera que si une question neuve apparaît. "
                "Deux questions nouvelles (Q1, Q2)": 2,
                "Rien ne change, à moins d'une réponse ; une question nouvelle "
                "(Q1)": 1,
                # rien ne se lit APRÈS le compte : un titre porte souvent un « si »
                "Une question nouvelle (Q1) — faut-il y aller si D: descend ?": 1,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(couq.announced_open(text), expected)

    def test_a_conditional_rule_line_does_not_hide_the_announcement_below(self):
        # Le cas positif du volet, sous une ligne de règle conditionnelle.
        lane = self.lane("[ASK-USER] a|ws — On ne repostera que si une question "
                         "neuve apparaît.\n\n"
                         "**1 question nouvelle (Z31)** — *Ce qui se passe* : "
                         "le Doc n'est plus régénéré. *Demandé* : accepter la "
                         "page d'autorisation (oui / plus tard). *Sans réponse* : "
                         "relevés en lecture seule, Doc figé. *Close quand* : un "
                         "export DOCX réussit.")
        self.assertEqual(lane["announced_open"], 1)
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["questions"][0]["state"], "open")
        self.assertIn("un export DOCX réussit", lane["questions"][0]["question_text"])

    def test_a_still_open_total_is_read_in_the_announcement_sentence_only(self):
        # Forme mesurée (po-2025:claudish, 11/12) : le compte « toujours
        # ouverte » suit le compte de nouvelles DANS la phrase — inchangé.
        self.assertIsNone(couq.announced_open(
            "Incident Sonnet de la nuit : 2 questions nouvelles, 1 toujours "
            "ouverte (Terra)"))
        # Note de la revue (non bloquant) : un « reste ouvert » d'une phrase
        # ULTÉRIEURE n'est pas un total — il neutralisait une vraie annonce.
        self.assertEqual(couq.announced_open(
            "Une question nouvelle. Le ticket reste ouvert."), 1)
        self.assertEqual(couq.announced_open(
            "Une question nouvelle ; le ticket reste ouvert."), 1)
        self.assertEqual(couq.announced_open(
            "**1 question nouvelle (Z30)**\nLe ticket reste ouvert."), 1)
        # L'entrée mesurée (ai-01:LivresAgités, 09/12) : six mots séparent le
        # total nu du début de la ligne, et « reste ouverte » vit bien plus bas
        # (Geste 2). Sur cette entrée saine, la borne ci-dessus sans le total
        # nu lu levait la note « 4 lues pour 2 annoncées ».
        header = ("[ASK-USER] myia-ai-01:LivresAgités — 09/12 02:45Z — "
                  "**3 questions + 2 gestes.** Entrée reposée : deux questions "
                  "nouvelles (Google Drive, mises à jour automatiques) ; le "
                  "reste est inchangé.")
        self.assertIsNone(couq.announced_open(header))
        lane = self.lane(
            header + "\n\n"
            "- **Q-Drive — Google Drive rend mon dépôt illisible : que fais-tu "
            "?** *(nouvelle, forme fermée)*\n\n"
            "- **Q1. Le message aux clientes — tu l'envoies ?** *(posée le "
            "03/12, 6 j)*\n\n"
            "- **Q2. Claudish : quel modèle, quel accès pour la production ?** "
            "*(posée le 06/12, 3 j)*\n\n"
            "- **Q4. Les mises à jour automatiques de WordPress : je les laisse "
            "?** *(nouvelle)*\n\n"
            "**Geste 2 — approuver le serveur MCP** à l'ouverture de session : "
            "sans ce clic, une escalade de ma lane reste ouverte.")
        self.assertIsNone(lane["announced_open"])
        self.assertEqual(lane["question_count_open"], 4)
        self.assertEqual(lane["declaration_notes"], [])

    # --- (A, revue indépendante du 18/12) trois P3 traités ---------------------

    def test_a_noun_in_rait_is_not_a_conditional(self):
        # Revue indépendante du 18/12 (6404162975) : le suffixe `rait` lisait
        # un NOM comme un conditionnel, et l'annonce disparaissait. Une phrase
        # affirmative reste une annonce.
        for text in (
                "Suite au retrait d'une question nouvelle (Q1)",
                "L'extrait d'une question nouvelle (Q1)",
                "le portrait d'une question nouvelle (Q1)",
                "l'attrait d'une question nouvelle (Q1)",
                "l'esprit distrait d'une question nouvelle (Q1)",
                # un récit à l'imparfait n'est pas un conditionnel
                "il restait une question nouvelle (Q1)",
                "la lane comptait une question nouvelle (Q1)",
        ):
            with self.subTest(text=text):
                self.assertEqual(couq.announced_open(text), 1)

    def test_the_conditional_is_read_on_the_verb_stem(self):
        # Radicaux reconnus : voyelle + r — le 1er groupe (`compterait`),
        # `suffirait`, `s'agirait` —, voyelle + dr — `prendrait`, `faudrait`,
        # `vaudrait` —, irréguliers listés (`mettrait`, `pourrait`…), personnes
        # en -s / -ions. Chaque forme porte un compte « question(s) nouvelle(s) ».
        for text in (
                "Il suffirait d'une question nouvelle.",
                "il faudrait une question nouvelle (Q1)",
                "la lane en compterait 2 questions nouvelles.",
                "il s'agirait d'une question nouvelle (Q1)",
                "la lane mettrait 2 questions nouvelles.",
                "la lane prendrait 2 questions nouvelles.",
                "la lane en verrait 2 questions nouvelles.",
                "il vaudrait une question nouvelle (Q1)",
                "je reposerais 2 questions nouvelles.",
                "nous reposerions 2 questions nouvelles.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))
        # Un verbe hors liste est lu comme une annonce : la question reste
        # visible (direction assumée).
        self.assertEqual(couq.announced_open(
            "la lane battrait une question nouvelle (Q1)"), 1)

    def test_a_bare_total_is_read_on_the_declaration_line_only(self):
        # Revue indépendante du 18/12 : un total nu CITÉ dans le corps (« la
        # note du 09/12 disait … ») est l'état d'un autre jour, pas le total
        # de l'entrée.
        self.assertEqual(couq.announced_open(
            "[ASK-USER] a|ws — 18/12 05:00Z — entrée reposée.\n"
            "La note du 09/12 disait 3 questions + 2 gestes.\n"
            "Une question nouvelle (Q1)"), 1)
        # Mesure du 18/12 (1 650 déclarations) : les 82 totaux nus sont sur la
        # ligne de déclaration — 80 en première ligne, 2 sous un filet `-----`.
        for text in (
                "[ASK-USER] a|ws — 09/12 02:45Z — **3 questions + 2 gestes.**\n"
                "Entrée reposée : deux questions nouvelles (Google Drive) ; le "
                "reste est inchangé.",
                "-----\n[ASK-USER] a|ws — 3 questions + 2 gestes.\n"
                "Entrée reposée : deux questions nouvelles (a, b).",
        ):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))

    def test_a_still_open_mention_with_its_own_subject_is_not_a_total(self):
        # Revue indépendante du 18/12 : dans la même phrase, un « reste
        # ouvert » qui a un SUJET à lui n'est le total de rien.
        for text, expected in {
                "Une question nouvelle, le ticket reste ouvert.": 1,
                "2 questions nouvelles, le ticket est toujours ouvert.": 2,
                "1 question nouvelle (Q1), le geste reste ouvert.": 1,
                "1 question nouvelle (Q1), qui reste ouverte.": 1,
                "2 questions nouvelles, elles restent ouvertes (Q1, Q2).": 2,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(couq.announced_open(text), expected)
        # Les renvois sans sujet restent des totals (forme mesurée : « , 1
        # toujours ouverte », po-2025:claudish, 11/12).
        for text in (
                "Incident Sonnet de la nuit : 2 questions nouvelles, 1 toujours "
                "ouverte (Terra)",
                "1 question nouvelle (Q1), le reste reste ouvert.",
                "1 question nouvelle (Q1), les autres restent ouvertes.",
                "**1 question nouvelle (Z30)** — reste ouverte",
                "1 question nouvelle (Q1), Q2 reste ouverte.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(couq.announced_open(text))


class Volet7TitledDeclarationsAndAnsweredQuestions(unittest.TestCase):
    """#5104 volet 7 — une entrée « non parsée » et cinq écarts annoncées/lues
    mesurés sur la vue vivante du 20/12.

    (1) La déclaration sous un TITRE ATX (`## [ASK-USER] <lane> — <sujet>, …`)
       et le numéro de champ entre parenthèses (`**(1) Ce qui se passe.**`) :
       la question que le titre porte restait « non parsée ». Le titre d'une
       vue consolidée (plusieurs blocs de champs) et un titre qui s'ouvre sur
       une marque de clôture ne deviennent pas une question pour autant.

    (2) Les items que la lane range sous une rubrique « Répondues », et la
       réponse datée en tête d'un Qid (`Q34 — répondue le 15/12`), sont lus
       closes : la question répondie comptait ouverte — d'où quatre des cinq
       écarts « N lues pour M annoncées ». Le cinquième (2 annoncées, 1 lue)
       vient de l'entrée : un item opaque pour deux questions personnelles,
       que l'organe ne déplie pas — l'écart reste rendu."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths):
        argv = []
        for path in paths or (self.dashboard("global.md", ""),):
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def lane(self, text, tags="[tags: ASK-USER]"):
        return self.data(self.dashboard(
            "global.md", "### [2026-11-17T18:23:00.000Z] a|ws\n" + tags
            + "\n\n" + text))["lanes"][0]

    @staticmethod
    def states(lane):
        return [(question["qid"], question["state"]) for question in lane["questions"]]

    # --- (1) la déclaration titrée et le numéro entre parenthèses -----------

    def test_parenthesised_field_numbers_let_the_title_question_be_read(self):
        # Trois graphies mesurées le 20/12 (`global` 30 j : 28 lignes, 5
        # entrées) : le numéro seul, autour du gras, dans le gras. La première
        # est l'unique entrée « non parsée » de la vue vivante du 20/12
        # (myia-po-2023:CoursIA-2, 14/12).
        for first, second in (
                ("**(1) Ce qui se passe.**", "**(2) Ce qui est demandé.**"),
                ("(1) **Ce qui se passe** :", "(2) **Ce qui est demandé** :"),
                ("(1) Ce qui se passe :", "(2) Ce qui est demandé :")):
            with self.subTest(first=first):
                lane = self.lane(
                    "[ASK-USER] a|ws — #12 : la forme demandée entre en conflit "
                    "avec une garde\n\n"
                    + first + " Une migration déplace un registre ; une garde "
                    "du dépôt l'interdit.\n\n"
                    + second + " Choisir :\n\n"
                    "- a) relever la borne ;\n"
                    "- b) accepter un résultat partiel ;\n"
                    "- c) autre chose.\n\n"
                    "**(3) Ce qui arrive sans réponse.** La PR reste rouge.\n"
                    "**(4) Ce que la lane recommande.** a).\n"
                    "**(5) Échéance.** Aucune.\n\n"
                    "*Comment vérifier qu'elle est morte* : une réponse (a/b/c) "
                    "sur ce fil.")
                self.assertFalse(lane["unparsed_format"])
                self.assertEqual(lane["question_count_open"], 1)
                [question] = lane["questions"]
                self.assertTrue(question["qid"].startswith("~a|ws"))
                self.assertEqual(question["state"], "open")
                self.assertEqual(lane["declaration_notes"], [])

    def test_a_field_number_in_parentheses_is_still_a_field(self):
        # Le numéro entre parenthèses ne fait pas de la ligne une question :
        # elle coupait le texte de la question précédente comme un champ.
        self.assertTrue(couq.FIELD_LABEL_RE.match("(1) Ce qui se passe : un fait"))
        self.assertTrue(couq.FIELD_LABEL_RE.match("**(2) Ce qui est demandé.** oui"))
        self.assertTrue(couq.FIELD_LABEL_RE.match("- (3) Sans réponse. Rien ne bouge."))
        # Gardes : une question numérotée entre parenthèses reste une question.
        self.assertFalse(couq.FIELD_LABEL_RE.match("(1) Q4 (2 j) — un sujet"))
        self.assertFalse(couq.FIELD_LABEL_RE.match("1. Q4 : un sujet ?"))

    def test_the_atx_declaration_carries_its_title_question(self):
        # myia-po-2028:CoursIA-2, 16/12 — `## [ASK-USER] …` : sous un titre, le
        # jeton n'était jamais la déclaration, avec ou sans le tag.
        for tags in ("[tags: ASK-USER]", "[tags: ASK]", "[tags: ask-user, info]"):
            with self.subTest(tags=tags):
                lane = self.lane(
                    "## [ASK-USER] a|ws — un sujet, 17/11 ~01:05Z, ouverte "
                    "depuis 0 j.\n\n"
                    "**Ce qui se passe.** Un document manque au gisement.\n"
                    "**Ce qui est demandé.** Le déposer, ou répondre « laisser ».\n"
                    "**Ce qui arrive sans réponse.** La mention reste.\n"
                    "**Recommandation.** Déposer si tu y as accès.\n"
                    "**Échéance.** Aucune ; close quand le document est présent.",
                    tags=tags)
                self.assertFalse(lane["unparsed_format"])
                [question] = lane["questions"]
                self.assertTrue(question["qid"].startswith("~a|ws"))
                self.assertEqual(question["state"], "open")
                self.assertEqual(question["age_days"], 0)
                self.assertEqual(lane["declaration_notes"], [])

    def test_question_kind_reads_the_token_under_an_atx_title(self):
        def kind(body, tags=()):
            return couq.question_kind({"body": body, "tags": set(tags)})

        self.assertEqual(kind("## [ASK-USER] a|ws — 1 question ouverte"), "question")
        self.assertEqual(kind("### [ASK USER] a|ws — 1 question ouverte"), "question")
        self.assertEqual(kind("### [ASK-USER][CLOS] a|ws — 0 question ouverte"),
                         "closure")
        # Un second jeton entre crochets reste une sonnerie, un cross-post.
        self.assertIsNone(kind("### [ASK-USER][URGENT] a|ws — sonnerie", ("ask-user",)))
        # Le chemin du tag garde sa lecture : sous un titre, `[ASK]` en
        # premier jeton n'était un en-tête pour aucune garde (ai-01:vllm,
        # 15/12, 6 questions) — retirer le `#` de la tête les lui faisait
        # rencontrer, et l'entrée disparaissait.
        self.assertEqual(kind("### [ASK][ASK-USER] a|ws — questions ouvertes au user",
                              ("ask", "ask-user")), "question")

    def test_a_tagged_atx_ring_is_not_a_declaration(self):
        # #5565 (P3, revue pré-merge de rx#5553) : le volet 7 a rendu un anneau
        # ATX tagué `ask-user` (`### [ASK-USER][DEGRADED-ESCALATION] …`) non
        # déclaration — avant, le chemin du tag le lisait « question ». La lane
        # retombe alors sur son entrée de registre : l'anneau ne la masque plus.
        ring = ("### [ASK-USER][DEGRADED-ESCALATION] a|ws — sonnerie d'escalade "
                "(17/11)\n\n"
                "Un service est dégradé ; rien à demander au user.")
        self.assertIsNone(couq.question_kind(
            {"body": "[tags: ASK-USER]\n\n" + ring, "tags": {"ask-user"}}))
        self.assertIsNone(couq.question_kind({"body": ring, "tags": set()}))
        # Seul anneau de l'entrée : la lane n'apparaît pas comme question.
        lane_data = self.data(self.dashboard(
            "global.md", "### [2026-11-17T18:23:00.000Z] a|ws\n"
            "[tags: ASK-USER]\n\n" + ring))
        self.assertEqual(lane_data["lanes"], [])
        self.assertEqual(lane_data["unparsed_lanes"], [])

    def test_an_atx_closure_is_read_as_a_closure(self):
        lane = self.lane("### [ASK-USER][CLOS] a|ws — 0 question ouverte "
                         "(17/11 15:12Z)", tags="[tags: ASK]")
        self.assertEqual(lane["status"], "closed")
        self.assertEqual(lane["closure"], "token")
        self.assertFalse(lane["unparsed_format"])

    def test_a_consolidated_view_title_is_not_a_question(self):
        # myia-po-2027:roo-extensions, 29/11 — sept questions en blocs de
        # champs que l'organe ne lit pas : le titre lu « une question portée
        # par le titre » leur faisait perdre le signal « non parsé ».
        lane = self.lane(
            "# [ASK-USER] Vue consolidée des questions ouvertes — a|ws\n\n"
            "### 1. Premier sujet : (a) ou (b) ?\n"
            "- **Ce qui se passe :** un fait.\n"
            "- **Ce qui est demandé :** (a) garder ; (b) un autre nom.\n\n"
            "### 2. Second sujet : oui ou non ?\n"
            "- **Ce qui se passe :** un autre fait.\n"
            "- **Ce qui est demandé :** oui/non.")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])
        self.assertEqual(lane["question_count_open"], 0)

    def test_a_title_opening_on_a_closure_mark_is_not_a_question(self):
        # myia-po-2023:vllm, 06/12 — « Q1-A close (…) — reste Q1-B : … » : lu
        # comme UNE question close, il masquait Q1-B, qui reste posée.
        lane = self.lane(
            "## [ASK-USER] Q1-A close (décision régie : (b)) — reste Q1-B : "
            "le point qui fait échouer une tâche sur deux\n\n"
            "**1. Ce qui se passe.** Un fait mesuré.\n"
            "**2. Ce qui est demandé.** Une option : (1) changer de modèle ; "
            "(2) rendre de la mémoire à la machine ; (3) ne rien changer.\n"
            "**3. Sans réponse.** Les tâches continuent d'échouer.\n"
            "**4. Ce que recommande cette lane.** (1).\n"
            "**5. Échéance et critère de mort.** Close quand l'option est écrite.")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])

    def test_a_title_over_two_field_blocks_is_not_a_question_either(self):
        # Mesuré en posant la garde : le chemin hérité du volet 3 lisait de
        # même l'en-tête d'une vue à deux questions (23/11 et 15/12) comme une
        # question de titre — une lecture fausse, désormais « non parsé ».
        lane = self.lane(
            "[ASK-USER] a|ws, 17/11 09:10Z. Ce sont les questions ouvertes de "
            "la lane.\n\n"
            "**Z30 (ouverte, 8 h) — premier sujet.**\n"
            "- *Ce qui se passe :* un fait.\n"
            "- *Demandé :* oui ou plus tard.\n"
            "- *Close quand :* un export réussit.\n\n"
            "**Z31 (nouvelle) — second sujet**\n"
            "- *Ce qui se passe :* un autre fait.\n"
            "- *Demandé :* (a) tu fusionnes ; (b) on relit mercredi.\n"
            "- *Close quand :* la fusion est faite.")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])

    def test_two_demand_opener_lines_refuse_the_title_question(self):
        # #5565 (P3, revue pré-merge de rx#5553) : `field_blocks` compte les
        # lignes ouvertes par « demandé » — « Ce qui est demandé : » ET
        # « Demandé en clair : » = deux blocs, le titre n'est plus une
        # question : l'entrée est « non parsée ». Sens sûr, épinglé ici.
        lane = self.lane(
            "## [ASK-USER] a|ws — un sujet à trancher\n\n"
            "**Ce qui se passe.** Un fait.\n"
            "**Ce qui est demandé.** Répondre oui ou non.\n"
            "**Demandé en clair :** oui = on garde, non = on retire.\n"
            "**Échéance.** Aucune.")
        self.assertTrue(lane["unparsed_format"])
        self.assertEqual(lane["questions"], [])
        # Un seul bloc : la question du titre est lue.
        lane = self.lane(
            "## [ASK-USER] a|ws — un sujet à trancher\n\n"
            "**Ce qui se passe.** Un fait.\n"
            "**Ce qui est demandé.** Répondre oui ou non.\n"
            "**Échéance.** Aucune.")
        self.assertFalse(lane["unparsed_format"])
        self.assertEqual(lane["question_count_open"], 1)

    # --- (2) la rubrique « Répondues » ---------------------------------------

    ANSWERED_ENTRY = ("## [ASK-USER] a|ws — 0 question ouverte (17/11 15:12Z)\n\n"
                      "**Ouvertes : aucune.**\n\n")

    def test_items_under_an_answered_rubric_are_read_closed(self):
        # myia-ai-01:Argumentum, 18/12 — « déclare 0 question ouverte, 1 lue ».
        # Les graphies mesurées le 20/12 (`global` 30 j : 17 rubriques).
        for rubric in ("**Répondues :**", "**Répondues** :", "### Répondues",
                       "### Répondue", "**Répondues le 17/11** :",
                       "**Répondues** (relevé c1, relayées par la coordination, "
                       "17/11) :", "**Repondues, et ce qu'il en est fait :**",
                       "**Répondues, travail restant côté flotte — rien à faire "
                       "de votre côté**"):
            with self.subTest(rubric=rubric):
                lane = self.lane(self.ANSWERED_ENTRY + rubric + "\n"
                                 "- Q1 (2 j) — un sujet : réponse donnée en "
                                 "direct, la suite est décidée.\n"
                                 "- Q2 (1 j) — un autre sujet, réponse donnée "
                                 "aussi.")
                self.assertEqual(lane["question_count_open"], 0)
                self.assertEqual(lane["question_count_closed"], 2)
                self.assertEqual(lane["declaration_notes"], [])
                # visibles, avec leur âge et leur texte
                self.assertEqual([(q["qid"], q["age_days"]) for q in lane["questions"]],
                                 [("Q1", 2), ("Q2", 1)])

    def test_an_answered_rubric_written_as_a_sentence_closes_its_items(self):
        # #5999, 30/12 : les quatre écarts de la vue vivante — po-2025:
        # Maintenance (8 lues pour 1), po-2028:CoursIA (6 pour 2), po-2026:
        # CoursIA (3 pour 0), po-2025:…-Min2 (3 pour 1).
        for rubric in ("**Répondues** — closes sur le `global`.",
                       "Répondues le 17/11 (réponses du 17/11 21:49Z, relais "
                       "`c0457-file`) :",
                       "**Répondues le 17/11 — option (b) « laisser » pour les "
                       "deux** : réponse du user, mot pour mot : « On laisse ». "
                       "Conséquence commune : aucun chiffre n'est repris.",
                       "**Répondues le 17/11 à 23:10Z** (« OK pour tes recos », "
                       "relayé), faites le 18/11 :"):
            with self.subTest(rubric=rubric):
                lane = self.lane(
                    "[ASK-USER] a|ws — 18/11 — **1 question ouverte**\n\n"
                    "**Q1** (17/11) — un sujet à trancher ?\n\n"
                    + rubric + "\n"
                    "- **Q2** → (a) : liens corrigés, relus.\n"
                    "- Q3 (posée le 12/11) — un article : laissé.")
                self.assertEqual(self.states(lane), [
                    ("Q1", "open"), ("Q2", "closed"), ("Q3", "closed")])
                self.assertEqual(lane["declaration_notes"], [])

    def test_a_sentence_about_answers_does_not_close_what_follows(self):
        # Le pluriel, aucune question nommée, une liste juste dessous : sans
        # l'une des trois conditions, l'item reste ouvert.
        for lead in ("Répondue par la lane voisine, à confirmer :",
                     "Répondues en partie, le reste est dessous :",
                     "Répondues avec Q9 le 17/11, il reste :",
                     "Non répondues à ce jour :",
                     "Répondues hier, voir plus haut.\nLa suivante attend :"):
            with self.subTest(lead=lead):
                lane = self.lane("[ASK-USER] a|ws — 1 question ouverte\n\n"
                                 + lead + "\n- **Q1** (2 j) — un sujet posé ?")
                self.assertIn(("Q1", "open"), self.states(lane))

    def test_the_rubric_stops_at_the_next_rubric(self):
        lane = self.lane(
            "[ASK-USER] a|ws — 17/11 22:13Z — 2 questions ouvertes ; 1 répondue "
            "ce soir (Q1).\n\n"
            "**Répondues le 17/11** :\n"
            "- **Q1 — un sujet** : « oui » → fait, relu. Close.\n\n"
            "**Ouvertes** :\n"
            "- **Q2** (12 j) — un sujet\n"
            "- **Q3** (2 j) — un autre")
        self.assertEqual(self.states(lane), [("Q1", "closed"), ("Q2", "open"),
                                             ("Q3", "open")])
        self.assertEqual(lane["declaration_notes"], [])

    def test_the_rubric_stops_at_the_first_line_that_is_not_a_list_item(self):
        # po-2026:Embeddings, 06/12 — « **Geste attendu de toi (Q2) :** … »
        # sous « Repondues, et ce qu'il en est fait » : le geste du user reste
        # visible parmi les ouvertes, et l'écart avec le « 0 question ouverte »
        # de l'entrée reste rendu.
        lane = self.lane(
            "**[ASK-USER] a|ws — 0 question ouverte ; les 2 ont été répondues "
            "le 17/11.** Il reste UN geste de ton côté.\n\n"
            "**Repondues, et ce qu'il en est fait :**\n"
            "- **Q1** (3 j) : fait.\n"
            "- **Q2** (2 j) : rien d'écrit aujourd'hui.\n"
            "**Geste attendu de toi (Q2) :** dans une fenêtre de l'éditeur, "
            "panneau des réglages, décocher une option, puis redémarrer.\n\n"
            "Aucune nouvelle question.")
        self.assertEqual(self.states(lane),
                         [("Q1", "closed"), ("Q2", "closed"), ("Q2", "open")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["declaration_notes"],
                         ["déclare 0 question ouverte, 1 question(s) lue(s) — "
                          "écart à examiner"])

    def test_a_partially_answered_rubric_closes_nothing(self):
        for rubric in ("**Répondue partiellement :**", "**Répondues en partie :**",
                       "**Non répondues :**", "**Réponses attendues :**"):
            with self.subTest(rubric=rubric):
                lane = self.lane("[ASK-USER] a|ws — 1 question ouverte\n\n"
                                 + rubric + "\n- Q1 (2 j) — une moitié reste posée.")
                self.assertEqual(self.states(lane), [("Q1", "open")])

    def test_the_rubric_matcher_reads_any_heading_that_starts_with_answered(self):
        # #5565 (P3, revue pré-merge de rx#5553) : le matcher est « commence
        # par répond » moins `partiel|en partie` — « Répondues ou non : » ouvre
        # la rubrique et ferme ses items jusqu'au titre suivant. Limite connue,
        # épinglée : la rubrique reste la déclaration de la lane.
        lane = self.lane(
            "## [ASK-USER] a|ws — 0 question ouverte\n\n"
            "**Répondues ou non :**\n"
            "- Q1 (2 j) — un sujet dont la réponse reste à vérifier.")
        self.assertEqual(self.states(lane), [("Q1", "closed")])

    def test_nested_sub_bullets_under_the_rubric_are_closed_too(self):
        # #5565 (P3) : les items de liste IMBRIQUÉS sous la rubrique sont des
        # items comme les autres (`LISTED_LINE_RE`) — une sous-question encore
        # ouverte posée sous un item répondu est lue close jusqu'au titre
        # suivant. Épinglé : limite connue, à trancher au cas par cas.
        lane = self.lane(
            "## [ASK-USER] a|ws — 0 question ouverte\n\n"
            "**Répondues :**\n"
            "- Q1 (2 j) — répondue en direct.\n"
            "  - Q2 (1 j) — une sous-question restée ouverte ?")
        self.assertEqual(self.states(lane), [("Q1", "closed"), ("Q2", "closed")])
        # Le titre suivant referme la rubrique : la puce qui suit reste ouverte.
        lane = self.lane(
            "## [ASK-USER] a|ws — 0 question ouverte\n\n"
            "**Répondues :**\n"
            "- Q1 (2 j) — répondue en direct.\n"
            "  - Q2 (1 j) — sous-question.\n\n"
            "**Ouvertes** :\n"
            "- Q3 (1 j) — une vraie ouverte.")
        self.assertEqual(self.states(lane),
                         [("Q1", "closed"), ("Q2", "closed"), ("Q3", "open")])

    def test_table_rows_under_an_answered_rubric_are_read_closed(self):
        lane = self.lane(self.ANSWERED_ENTRY + "**Répondues le 17/11** :\n"
                         "| **Q1** (2 j) | un sujet : réponse donnée. |\n"
                         "| **Q2** (1 j) | un autre sujet : réponse donnée. |")
        self.assertEqual(lane["question_count_open"], 0)
        self.assertEqual(lane["question_count_closed"], 2)
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_rubric_item_carries_no_tail_guard(self):
        # po-2024:MyIA, 19/12 — l'entrée annonce elle-même les deux questions
        # répondues (5 ouvertes) : « Si ce n'est pas ce que tu voulais,
        # réponds “Q1 b” » est une porte de sortie, pas une question rouverte.
        # Sur les 15 items basculés du corpus, les 3 qui portent une marque
        # de la garde de queue (#5228) sont de cette sorte (« chantier ouvert »,
        # « restent refusés »).
        lane = self.lane(
            "[ASK-USER] a|ws — 17/11 22:13Z — **5 questions ouvertes ; 2 "
            "répondues ce soir (Q1, Q2).**\n\n"
            "**Répondues le 17/11** :\n"
            "- **Q1 — un sujet** : « oui » → fait, relu. Close.\n"
            "- **Q2 — un autre sujet** : lue comme (a) d'après ta consigne du "
            "jour. Si ce n'est pas ce que tu voulais, réponds « Q2 b » et rien "
            "ne sera retiré.\n\n"
            "**Ouvertes** :\n"
            "- **Q3** (12 j) — un sujet\n"
            "- **Q4** (2 j) — un autre\n"
            "- **Q5** (0 j) — un autre\n"
            "- **Q6** (2 j) — un autre\n"
            "- **Q7** (0 j) — un autre")
        self.assertEqual(self.states(lane),
                         [("Q1", "closed"), ("Q2", "closed"), ("Q3", "open"),
                          ("Q4", "open"), ("Q5", "open"), ("Q6", "open"),
                          ("Q7", "open")])
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_rubric_item_does_not_erase_an_open_row_of_the_same_qid(self):
        # #5565 (P2, revue pré-merge de rx#5553) : la clôture de rubrique
        # passait AVANT la dé-duplication — lue close, l'item de rubrique
        # entrait dans `closed_off_table` et effaçait la rangée OUVERTE du
        # même Qid : l'entrée annonçait « 1 question ouverte », l'organe en
        # lisait 0. La clôture de rubrique passe désormais APRÈS la
        # dé-duplication : devant la rangée, l'item est une mention comme une
        # autre, la rangée reste et garde son état.
        # La rubrique suit le tableau : une rubrique placée AVANT le tableau
        # gouverne les rangées (elles sont des items de liste sous elle,
        # `test_table_rows_under_an_answered_rubric_are_read_closed`).
        lane = self.lane(
            "[ASK-USER] a|ws — 17/11 : 1 question ouverte ; 1 répondue "
            "(ancien volet).\n\n"
            "| Qid | Âge | Sujet |\n"
            "|---|---|---|\n"
            "| **Q1** (2 j) | 2 j | un sujet encore ouvert : répondre oui/non. |\n\n"
            "**Répondues le 17/11** :\n"
            "- **Q1** (3 j) — l'ancien volet : réponse donnée en direct.")
        self.assertEqual(self.states(lane), [("Q1", "open")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 0)
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_rubric_row_does_not_erase_an_open_row_of_the_same_qid(self):
        # Même défaut, rangée des deux côtés : la rangée close par la rubrique
        # n'efface plus la rangée ouverte du même Qid — les deux restent, comme
        # les deux lectures hors tableau qui coexistent déjà.
        lane = self.lane(
            "[ASK-USER] a|ws — 17/11 : 1 question ouverte.\n\n"
            "| Qid | Âge | Sujet |\n"
            "|---|---|---|\n"
            "| **Q1** (2 j) | 2 j | un sujet encore ouvert. |\n\n"
            "**Répondues le 17/11** :\n"
            "| **Q1** (3 j) | 3 j | l'ancien volet : réponse donnée. |")
        self.assertEqual(self.states(lane), [("Q1", "open"), ("Q1", "closed")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 1)

    # --- (2) la réponse datée en tête du Qid ---------------------------------

    def test_a_dated_answer_at_the_head_of_the_qid_closes_the_question(self):
        # myia-po-2023:roo-extensions, 15/12 — 2 lues pour 1 annoncée : l'entrée
        # dit la question répondue et sortie des ouvertes.
        lane = self.lane(
            "[ASK-USER] a|ws — 17/11 : une question ouverte, une réponse reçue.\n\n"
            "**Q33** (8 j) — un premier sujet. Demandé : lancer le contrôle ou "
            "répondre « go ». Sans réponse : le cycle continue. Recommandation : "
            "faire le geste ; pas d'échéance.\n\n"
            "**Q34 — répondue le 15/11**, par le mainteneur : « accord donné, "
            "prévoir un geste mutualisé ». La question sort des ouvertes ; le "
            "geste, lui, reste à préparer avec la lane de coordination.")
        self.assertEqual(self.states(lane), [("Q33", "open"), ("Q34", "closed")])
        self.assertEqual(lane["declaration_notes"], [])

    def test_a_dated_answer_at_the_head_has_no_tail_guard(self):
        # #5565 (P3, revue pré-merge de rx#5553) : la réponse datée en tête du
        # Qid ferme la question QUELLE QUE SOIT la suite — pas de garde de
        # queue (#5228/#5247), qui ne joue que sur la réponse CITÉE. La
        # réutiliser n'est pas gratuit : la seule fermeture réelle du corpus
        # (Q34, test précédent) porte « reste à préparer » en queue, que le
        # `\breste\b` de ANSWERED_TAIL_DEMAND_RE rouvrirait. Sens accepté : une
        # réponse datée en tête = la lane dit la question répondue ; une
        # réponse partielle se dit en milieu de sujet (test suivant, reste
        # ouverte).
        for line in (
                "**Q34 — répondue le 15/11**, en partie : il reste à préparer "
                "le geste.",
                "**Q2 (3 j) — répondue le 15/11** : reste ouvert le volet b).",
                "**Q3 — répondue le 15/11** si le user confirme la relance.",
                "**Q4 — répondue le 15/11** — la décision est annulée."):
            with self.subTest(line=line):
                lane = self.lane("[ASK-USER] a|ws — 17/11\n\n" + line)
                [question] = lane["questions"]
                self.assertEqual(question["state"], "closed")

    def test_a_dated_answer_in_the_middle_of_the_subject_closes_nothing(self):
        # Mesuré le 20/12 (`global` 30 j) : les trois autres lignes portant la
        # forme restent ouvertes — la marque y est en milieu de sujet.
        for line in ("- **Q1** (3 j) — Geste restant d'une question répondue le "
                     "06/11 : refaire le contrôle.",
                     "- **Q2** (2 j) — était déjà répondue le 19/10, rappel "
                     "seulement.",
                     "- **Q3** (1 j) — la lane a répondu le 12/11 que le "
                     "service repartait.",
                     "- **Q4** (6 j ; répondue le 06/11 « OK ») — un sujet."):
            with self.subTest(line=line):
                lane = self.lane("[ASK-USER] a|ws — 17/11\n\n" + line)
                [question] = lane["questions"]
                self.assertEqual(question["state"], "open")

    # --- la vue vivante du 20/12 ---------------------------------------------

    def test_the_unparsed_lane_and_the_read_gaps_leave_the_view(self):
        # Une entrée « non parsée » (la forme (1)) et un écart « 0 annoncée,
        # N lues » lu par l'organe : plus ni l'un ni l'autre.
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] a|ws
[tags: ASK]

[ASK-USER] a|ws — #12 : la forme demandée entre en conflit avec une garde

**(1) Ce qui se passe.** Une migration déplace un registre ; une garde du dépôt l'interdit.
**(2) Ce qui est demandé.** Choisir : a) relever la borne ; b) accepter un résultat partiel ; c) autre chose.
**(3) Ce qui arrive sans réponse.** La PR reste rouge.
**(4) Ce que la lane recommande.** a).
**(5) Échéance.** Aucune.

*Comment vérifier qu'elle est morte* : une réponse (a/b/c) sur ce fil.

### [2026-11-17T18:20:00.000Z] b|ws
[tags: ASK-USER]

## [ASK-USER] b|ws — 0 question ouverte (17/11 15:12Z)

**Ouvertes : aucune.**

**Répondues :**
- Q1 (2 j) — un sujet : réponse donnée en direct.
- Q2 (1 j) — un autre sujet, réponse donnée aussi.

### [2026-11-17T18:10:00.000Z] c|ws
[tags: ASK]

## [ASK-USER] c|ws — un sujet, 17/11 ~01:05Z, ouverte depuis 0 j.

**Ce qui se passe.** Un document manque au gisement.
**Ce qui est demandé.** Le déposer, ou répondre « laisser ».
**Échéance.** Aucune ; close quand le document est présent.
""")
        data = self.data(path)
        self.assertEqual(data["unparsed_lanes"], [])
        self.assertEqual(data["declaration_note_lanes"], [])
        self.assertEqual([(lane["lane"], lane["question_count_open"])
                          for lane in data["lanes"]],
                         [("a|ws", 1), ("b|ws", 0), ("c|ws", 1)])
        self.assertEqual(data["warnings"], [])


class SeatGestures(unittest.TestCase):
    """#5412, option (a) — bloc « gestes de siège ».

    Un geste demandé par plusieurs lanes d'un même siège sort en une ligne
    (les lanes en attente + l'unique geste qui les ferme toutes) ; une demande
    isolée n'y sort pas — elle reste dans la section de sa lane. La famille
    est devinée par mots-clés et la sortie le dit (`family_source`), le format
    d'entrée ne bouge pas."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *paths, extra=()):
        argv = []
        for path in paths:
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", NOW, *extra])
        return code, out.getvalue()

    def data(self, *paths):
        code, out = self.run_main(*paths, extra=("--json",))
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_one_seat_gesture_requested_by_two_lanes_is_one_line(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:00:00.000Z] myia-po-2028|CoursIA
[tags: ASK-USER]

- **Q1** (2 j) — reconnecter GitHub sur le siège : le jeton est invalide

### [2026-11-17T18:05:00.000Z] myia-po-2028|CoursIA-2
[tags: ASK-USER]

- **Q2** (1 j) — gh auth login refusé sur ce siège
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertIn("## Gestes de siège (heuristique par mots-clés", out)
        gesture_lines = [line for line in out.splitlines()
                         if line.startswith("- **myia-po-2028 —")]
        self.assertEqual(len(gesture_lines), 1)
        line = gesture_lines[0]
        self.assertIn("identifiants GitHub / git", line)
        self.assertIn("2 lane(s)", line)
        self.assertIn("`myia-po-2028|CoursIA` (Q1)", line)
        self.assertIn("`myia-po-2028|CoursIA-2` (Q2)", line)
        self.assertIn("reconnecter l'identité GitHub du siège", line)
        # La vue consolidée garde ses questions, et la famille GitHub passe
        # avant « jeton » (Q1 parle d'un jeton).
        self.assertIn("**Q1**", out)
        self.assertIn("**Q2**", out)
        [group] = self.data(path)["seat_gestures"]
        self.assertEqual((group["seat"], group["family"], group["lane_count"],
                          group["question_count"]),
                         ("myia-po-2028", "github", 2, 2))
        self.assertEqual(group["family_source"], "keywords-heuristic")

    def test_an_isolated_request_is_not_a_seat_gesture(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:23:00.000Z] myia-po-2028|CoursIA
[tags: ASK-USER]

- **Q1** (2 j) — donner un clic UAC pour le lanceur
- **Q2** (1 j) — second clic à donner sur la même machine
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertNotIn("## Gestes de siège", out)
        self.assertIn("Q1", out)
        self.assertIn("Q2", out)
        self.assertEqual(self.data(path)["seat_gestures"], [])

    def test_the_same_gesture_on_two_seats_is_not_grouped(self):
        path = self.dashboard("global.md", """### [2026-11-17T18:00:00.000Z] myia-po-2027|CoursIA
[tags: ASK-USER]

- **Q1** (2 j) — reconnecter GitHub sur le siège

### [2026-11-17T18:05:00.000Z] myia-po-2028|CoursIA
[tags: ASK-USER]

- **Q2** (1 j) — reconnecter GitHub sur le siège
""")
        code, out = self.run_main(path)
        self.assertEqual(code, 0)
        self.assertNotIn("## Gestes de siège", out)
        self.assertEqual(self.data(path)["seat_gestures"], [])


class Volet8QidAlias(unittest.TestCase):
    """#5810 — la tête d'identifiant admet un ALIAS.

    Mesuré sur le `global` (myia-po-2023:vllm, entrée du 22/12) :
    `**Q19 / Z16 — répondue le 21/12**` — la réponse datée collée à
    l'identifiant n'était plus « en tête » (l'alias sortait de la tête) :
    la question était lue OUVERTE alors que son entrée la dit répondue
    (2 lues pour 1 annoncée). Avec ` + `, la ligne était prise pour un
    récapitulatif de plusieurs questions et la question SORTAIT DE LA VUE
    sans rien dire.

    Un alias est un jeton qui n'est PAS un Qid (`Z16`) : un titre à DEUX
    Qid (`**Q82 + Q84 + … = une fenêtre UAC**`) reste un récapitulatif et
    ne pose aucune question (famille hors périmètre, cf. l'issue).

    Une ligne du tableau de l'issue par test. La garde de la note d'écart
    est vérifiée sur la ligne SANS date : l'écart y est réel (2 lues pour
    1 annoncée) — la note doit toujours s'allumer.
    """

    NOW_5810 = "2026-12-23T06:00:00Z"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def dashboard(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def data(self, *paths):
        argv = []
        for path in paths:
            argv += ["--dashboard-file", str(path)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(argv + ["--now", self.NOW_5810, "--json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def entry(self, second_line=None, declaration=None, body=None):
        """L'entrée de la lane mesurée : Q18 ouverte + la seconde ligne."""
        if declaration is None:
            declaration = ("[ASK-USER] myia-po-2023:vllm — 22/12 : une question "
                           "ouverte, une répondue.")
        if body is None:
            body = ("- **Q18 (ouverte depuis le 07/12, 16 j)** — La carte de "
                    "l'embedder occupe 13 428 Mio, au-dessus du seuil.\n"
                    "- " + second_line + " : le coordinateur rapporte la réponse "
                    "« Ok pour a) » sur le Doc du mainteneur.\n")
        path = self.dashboard("global.md", (
            "### [2026-12-22T19:51:50.000Z] myia-po-2023|vllm\n"
            "[tags: ASK-USER]\n\n" + declaration + "\n\n" + body))
        return self.data(path)["lanes"][0]

    @staticmethod
    def states(lane):
        return [(question["qid"], question["state"])
                for question in lane["questions"]]

    # --- une ligne du tableau de l'issue par test --------------------------

    def test_the_measured_line_is_read_closed_and_keeps_its_alias(self):
        # Ligne RÉELLE du 22/12 (`po2023-vllm-ask-20261222t1955z`) : l'écart
        # « 2 lues pour 1 annoncées » venait de l'organe, pas de l'entrée.
        lane = self.entry("**Q19 / Z16 — répondue le 21/12**")
        self.assertEqual(self.states(lane), [("Q18", "open"), ("Q19", "closed")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 1)
        self.assertEqual(lane["announced_open"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        # L'alias est conservé : la question porte le PREMIER identifiant,
        # l'alias reste lisible dans son texte.
        [question] = [q for q in lane["questions"] if q["qid"] == "Q19"]
        self.assertIn("Z16", question["question_text"])
        self.assertIn("Z16", question["excerpt"])

    def test_the_qid_alone_is_unchanged(self):
        # Ligne 2 du tableau : rien à changer, la réponse datée en tête ferme
        # déjà la question.
        lane = self.entry("**Q19 — répondue le 21/12**")
        self.assertEqual(self.states(lane), [("Q18", "open"), ("Q19", "closed")])
        self.assertEqual(lane["declaration_notes"], [])

    def test_the_parenthesised_alias_is_unchanged(self):
        # Ligne 3 du tableau : `Q19 (Z16)` — l'alias en parenthèse.
        lane = self.entry("**Q19 (Z16) — répondue le 21/12**")
        self.assertEqual(self.states(lane), [("Q18", "open"), ("Q19", "closed")])
        self.assertEqual(lane["declaration_notes"], [])

    def test_the_plus_alias_stays_in_the_view(self):
        # Ligne 4 du tableau : AVANT le correctif, Q19 était ABSENTE de la
        # vue (prise pour un récapitulatif) — la question sortait sans rien
        # dire. Elle y reste, close.
        lane = self.entry("**Q19 + Z16 — répondue le 21/12**")
        self.assertEqual(self.states(lane), [("Q18", "open"), ("Q19", "closed")])
        self.assertEqual(lane["question_count_open"], 1)
        self.assertEqual(lane["question_count_closed"], 1)
        self.assertEqual(lane["declaration_notes"], [])
        [question] = [q for q in lane["questions"] if q["qid"] == "Q19"]
        self.assertIn("Z16", question["question_text"])

    def test_an_alias_without_a_date_closes_nothing(self):
        # Ligne 5 du tableau : l'alias seul ne ferme pas — sans date, la
        # question reste ouverte, et l'écart est RÉEL : la note d'écart doit
        # toujours s'allumer (garde inchangée).
        lane = self.entry("**Q19 / Z16 — répondue**")
        self.assertEqual(self.states(lane), [("Q18", "open"), ("Q19", "open")])
        self.assertEqual(lane["question_count_open"], 2)
        self.assertEqual(lane["announced_open"], 1)
        self.assertEqual(lane["declaration_notes"],
                         ["2 question(s) lue(s) pour 1 annoncée(s) — écart à examiner"])

    # --- les gardes voisines ----------------------------------------------

    def test_a_title_with_two_qids_stays_a_recapitulation(self):
        # Famille hors périmètre (volet 4) : un titre qui nomme DEUX Qids
        # reste un récapitulatif et ne pose aucune question.
        lane = self.entry("**Q82 + Q84 + … = une seule fenêtre UAC**")
        self.assertEqual(self.states(lane), [("Q18", "open")])
        self.assertEqual(lane["question_count_open"], 1)

    def test_the_alias_in_a_titled_declaration_is_read_closed(self):
        # Chemin de la DÉCLARATION : le titre en gras porte l'alias.
        lane = self.entry(
            declaration=("[ASK-USER] myia-po-2023:vllm — **Q19 / Z16 — "
                         "répondue le 21/12** : le coordinateur rapporte la "
                         "réponse « Ok pour a) »."),
            body="")
        self.assertEqual(self.states(lane), [("Q19", "closed")])
        self.assertEqual(lane["question_count_closed"], 1)
        self.assertEqual(lane["declaration_notes"], [])

    def test_the_head_admits_an_alias_but_not_a_second_qid(self):
        # La tête : l'alias entre, un second Qid n'entre pas (le titre à
        # deux Qids reste un récapitulatif).
        self.assertTrue(couq.CLOSED_HINT_RE.search("/ Z16 — répondue le 21/12"))
        self.assertTrue(couq.CLOSED_HINT_RE.search(
            "Q19 / Z16 — répondue le 21/12"))
        self.assertTrue(couq.CLOSED_HINT_RE.search(
            "Q19 + Z16 — répondue le 21/12"))
        self.assertFalse(couq.CLOSED_HINT_RE.search(
            "Q19 / Q84 — répondue le 21/12"))
        self.assertFalse(couq.CLOSED_HINT_RE.search(
            "Q19 / C-42 — répondue le 21/12"))
        # Le récapitulatif garde son refus.
        self.assertTrue(couq.RECAP_NEXT_QID_RE.match("+ Q84 + …"))


class LaneAliases(unittest.TestCase):
    """#5836 — alias de lanes renommées (décision ai-01 du 26/12, option (b)).

    Mesure fondatrice : `myia-po-2026|Embeddings` (journal du 22/12, 5
    questions ouvertes) restait une lane vivante à côté de `myia-po-2026|vllm`
    (live du 26/12, close) après le renommage du workspace. La table
    versionnée `lane-aliases.json` porte `machine`, `from`, `to`, `since` :
    les deux clés fusionnent sous `to`, la plus récente gagne, la sortie le
    nomme (`renommée depuis …`), et une entrée postée sous l'ancienne clé
    APRÈS `since` est signalée — une session tourne encore sous l'ancien nom.
    """

    SINCE = "2026-12-22T19:45:21Z"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def entry(self, ts, lane, body, tags=("ask-user",)):
        return {"ts": couq.parse_ts(ts), "lane": lane, "body": body,
                "id": None, "tags": {t.lower() for t in tags}}

    def table(self, rows, name="aliases.json"):
        path = self.root / name
        path.write_text(json.dumps({"version": 1, "aliases": rows},
                                   ensure_ascii=False), encoding="utf-8")
        return path

    def aliases(self, rows):
        aliases, errors = couq.load_lane_aliases(str(self.table(rows)))
        self.assertEqual(errors, [])
        return aliases

    def po2026_aliases(self):
        return self.aliases([{"machine": "myia-po-2026", "from": "Embeddings",
                              "to": "vllm", "since": self.SINCE}])

    def board(self, entries):
        return [{"path": "global", "type": "global", "entries": entries}]

    def test_a_renamed_key_merges_under_the_new_name(self):
        boards = self.board([
            self.entry("2026-12-22T18:01:45.973Z", "myia-po-2026|Embeddings",
                       "- **Q-P2026-3** (1 j) — ancienne question ouverte"),
            self.entry("2026-12-26T09:30:08.800Z", "myia-po-2026|vllm",
                       "[ASK-USER][CLOS] myia-po-2026|vllm — 0 question ouverte"),
        ])
        data = couq.collect(boards, couq.parse_ts("2026-12-27T10:00:00Z"),
                            aliases=self.po2026_aliases())
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|vllm"])
        lane = data["lanes"][0]
        self.assertEqual(lane["status"], "closed")
        self.assertEqual(lane["entry_ts"], "2026-12-26T09:30:08.800000+00:00")
        self.assertEqual(lane["renamed_from"], ["Embeddings"])
        self.assertEqual(data["lane_aliases"]["applied"], [{
            "machine": "myia-po-2026", "from": "Embeddings", "to": "vllm",
            "since": "2026-12-22T19:45:21+00:00", "entries": 1}])
        self.assertEqual(data["lane_aliases"]["late_entries"], [])
        self.assertEqual(data["warnings"], [])
        text = couq.render_markdown(data)
        self.assertIn("renommée depuis Embeddings", text)
        self.assertIn("myia-po-2026|Embeddings → myia-po-2026|vllm "
                      "(1 entrée(s) repliée(s))", text)
        self.assertNotIn("ancienne clé", text)

    def test_the_most_recent_entry_wins_across_the_two_keys(self):
        boards = self.board([
            self.entry("2026-12-22T18:01:45.973Z", "myia-po-2026|Embeddings",
                       "- **Q-P2026-3** (1 j) — ancienne question"),
            self.entry("2026-12-23T08:00:00.000Z", "myia-po-2026|vllm",
                       "- **Q-NEW** (1 j) — question du nouveau nom"),
        ])
        data = couq.collect(boards, couq.parse_ts("2026-12-23T10:00:00Z"),
                            aliases=self.po2026_aliases())
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|vllm"])
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]],
                         ["Q-NEW"])
        self.assertEqual(data["lanes"][0]["renamed_from"], ["Embeddings"])

    def test_a_key_not_in_the_table_is_unchanged(self):
        boards = self.board([
            self.entry("2026-12-22T18:01:45.973Z", "myia-po-2026|Embeddings",
                       "- **Q1** (1 j) — question"),
            self.entry("2026-12-22T18:05:00.000Z", "myia-po-2026|CoursIA",
                       "- **Q2** (1 j) — question"),
            self.entry("2026-12-22T18:06:00.000Z", "myia-po-2025|vllm",
                       "- **Q3** (1 j) — question"),
        ])
        data = couq.collect(boards, couq.parse_ts("2026-12-23T00:00:00Z"),
                            aliases=self.po2026_aliases())
        by_lane = {l["lane"]: l for l in data["lanes"]}
        self.assertEqual(sorted(by_lane), ["myia-po-2025|vllm",
                                           "myia-po-2026|CoursIA",
                                           "myia-po-2026|vllm"])
        # Hors table (ou autre siège) : la clé reste telle quelle, sans nom
        # de renommage.
        self.assertNotIn("renamed_from", by_lane["myia-po-2026|CoursIA"])
        self.assertNotIn("renamed_from", by_lane["myia-po-2025|vllm"])
        self.assertEqual(by_lane["myia-po-2025|vllm"]["questions"][0]["qid"],
                         "Q3")
        # La clé de la table est bien repliée sous `to`.
        self.assertEqual(by_lane["myia-po-2026|vllm"]["questions"][0]["qid"],
                         "Q1")
        self.assertEqual(by_lane["myia-po-2026|vllm"]["renamed_from"],
                         ["Embeddings"])
        self.assertEqual(data["lane_aliases"]["applied"][0]["entries"], 1)
        self.assertEqual(len(data["lane_aliases"]["applied"]), 1)

    def test_an_entry_after_since_under_the_old_key_is_reported(self):
        boards = self.board([
            self.entry("2026-12-23T10:00:00.000Z", "myia-po-2026|Embeddings",
                       "- **Q-OLD** (1 j) — repostée sous l'ancienne clé"),
            self.entry("2026-12-26T09:30:08.800Z", "myia-po-2026|vllm",
                       "[ASK-USER][CLOS] myia-po-2026|vllm — 0 question ouverte"),
        ])
        data = couq.collect(boards, couq.parse_ts("2026-12-27T10:00:00Z"),
                            aliases=self.po2026_aliases())
        # Repliée (la plus récente des deux gagne), mais pas en silence.
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|vllm"])
        self.assertEqual(data["lane_aliases"]["late_entries"], [{
            "lane": "myia-po-2026|Embeddings",
            "ts": "2026-12-23T10:00:00+00:00",
            "since": "2026-12-22T19:45:21+00:00",
            "merged_into": "myia-po-2026|vllm"}])
        self.assertEqual(data["lane_aliases"]["applied"][0]["entries"], 1)
        self.assertEqual(len(data["warnings"]), 1)
        self.assertIn("myia-po-2026|Embeddings", data["warnings"][0])
        self.assertIn("une session tourne encore sous l'ancien nom",
                      data["warnings"][0])
        text = couq.render_markdown(data)
        self.assertIn("⚠ 1 entrée(s) postée(s) sous une ancienne clé", text)
        self.assertIn("renommée vers `myia-po-2026|vllm`", text)

    def test_a_late_entry_under_the_old_key_still_wins_when_most_recent(self):
        boards = self.board([
            self.entry("2026-12-23T08:00:00.000Z", "myia-po-2026|vllm",
                       "- **Q-NEW** (1 j) — question du nouveau nom"),
            self.entry("2026-12-23T10:00:00.000Z", "myia-po-2026|Embeddings",
                       "- **Q-OLD** (1 j) — repostée sous l'ancienne clé"),
        ])
        data = couq.collect(boards, couq.parse_ts("2026-12-23T12:00:00Z"),
                            aliases=self.po2026_aliases())
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|vllm"])
        self.assertEqual([q["qid"] for q in data["lanes"][0]["questions"]],
                         ["Q-OLD"])
        self.assertEqual(len(data["lane_aliases"]["late_entries"]), 1)

    def test_the_shipped_table_is_valid_and_holds_the_first_row(self):
        aliases, errors = couq.load_lane_aliases()
        self.assertEqual(errors, [])
        row = next((a for a in aliases if a["machine"] == "myia-po-2026"
                    and a["from"].casefold() == "embeddings"
                    and a["to"].casefold() == "vllm"), None)
        self.assertIsNotNone(row)
        self.assertEqual(row["since"], couq.parse_ts(self.SINCE))

    def test_the_loader_reports_a_bad_row_and_serves_the_others(self):
        path = self.table([
            {"machine": "MYIA-PO-2026", "from": "a", "to": "b",
             "since": "2026-12-22T19:45:21Z"},
            {"machine": "myia-po-2026", "from": "x", "to": "y"},
            {"machine": "myia-po-2026", "from": "x", "to": "x",
             "since": "2026-12-22T19:45:21Z"},
            {"machine": "myia|po", "from": "x", "to": "y",
             "since": "2026-12-22T19:45:21Z"},
            {"machine": "myia-po-2026", "from": "x", "to": "y",
             "since": "n/a"},
        ])
        aliases, errors = couq.load_lane_aliases(str(path))
        self.assertEqual(len(aliases), 1)
        self.assertEqual(aliases[0]["machine"], "myia-po-2026")
        self.assertEqual(len(errors), 4)
        self.assertEqual(couq.load_lane_aliases(""), ([], []))
        missing, errors = couq.load_lane_aliases(str(self.root / "absent.json"))
        self.assertEqual(missing, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("introuvable", errors[0])

    def test_main_reads_the_aliases_file_flag(self):
        path = self.root / "global.md"
        path.write_text("""### [2026-12-22T18:01:45.973Z] myia-po-2026|Embeddings
[tags: ASK-USER]

- **Q-P2026-3** (1 j) — ancienne question

### [2026-12-26T09:30:08.800Z] myia-po-2026|vllm
[tags: ASK-USER]

[ASK-USER][CLOS] myia-po-2026|vllm — 0 question ouverte
""", encoding="utf-8")
        aliases_path = self.table([{"machine": "myia-po-2026",
                                    "from": "Embeddings", "to": "vllm",
                                    "since": self.SINCE}])
        base = ["--dashboard-file", str(path), "--now", "2026-12-27T10:00:00Z",
                "--json"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(base + ["--aliases-file", str(aliases_path)])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|vllm"])
        self.assertEqual(data["lane_aliases"]["applied"][0]["entries"], 1)
        # Valeur vide = aucune table : l'ancienne clé reste une lane à part.
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = couq.main(base + ["--aliases-file", ""])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual([l["lane"] for l in data["lanes"]],
                         ["myia-po-2026|Embeddings", "myia-po-2026|vllm"])
        self.assertNotIn("lane_aliases", data)


if __name__ == "__main__":
    unittest.main()
