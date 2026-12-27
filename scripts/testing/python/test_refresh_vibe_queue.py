#!/usr/bin/env python3
"""Unit tests for refresh-vibe-queue.py multi-contract extension (#16472, GO ai-01 17/09).

Covers the pure pieces: hierarchy census parsing, [CLAIMED...] path
extraction (the pre-PR deconfliction gap measured on #16472 fournée 1),
family-level grouping for contract 16472, and payload sanity per contract.
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "refresh_vibe_queue",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "..", "..", "scheduling", "refresh-vibe-queue.py"))
rvq = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rvq)


CENSUS = (
    "\r\n"
    "## MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb\r\n"
    "  [HINT-AS-HEADING] cell 34  L4  Pistes p\xe9dagogiques\r\n"
    "  [HINT-AS-HEADING] cell 51  L2  Astuce\r\n"
    "\r\n"
    "## MyIA.AI.Notebooks/GenAI/Audio/02-Advanced/02-1-Chatterbox-TTS.ipynb\r\n"
    "  [HEADING-IN-LIST] cell 7  L1  # Indice : cout\r\n"
    "\r\n"
    "## MyIA.AI.Notebooks/GenAI/Audio/02-Advanced/clean.ipynb\r\n"
    "\r\n"
    "=== 2/3 notebooks flagged ===\r\n"
)

#: Familles H1 du scanner : hors contrat #16472. Codes a CHIFFRE — c'est
#: precisement ce que la regex historique [A-Z-]+ avalait en silence (6
#: notebooks flagges sans ligne resolue, mesure 18/09 sur 95 flagges).
#: WHATEVER-XYZ : code tout-alpha inconnu — l'ANCIENNE regex l'aurait pris
#: pour un finding contrat (silence sur un code non contracte) ; le pin le
#: rejette : c'est la difference de comportement que ce test doit pincer.
CENSUS_H1 = (
    "## MyIA.AI.Notebooks/GenAI/Audio/02-Advanced/06-1-AudioLDM.ipynb\r\n"
    "  [MULTI-H1] cell 0  L1  6 H1 across cells [0, 27, 27, 27, 27, 27]\r\n"
    "  [H1-DEEP] cell 27  L1  Indice : r\xe9utilisez timed_generate\r\n"
    "\r\n"
    "## MyIA.AI.Notebooks/GenAI/Audio/03-Future/unknown-code.ipynb\r\n"
    "  [WHATEVER-XYZ] cell 3  L1  future detector kind\r\n"
    "\r\n"
    "## MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb\r\n"
    "  [HINT-AS-HEADING] cell 12  L2  Astuce\r\n"
    "  [H1-DEEP] cell 20  L1  Note p\xe9dagogique\r\n"
)


class TestGrainNameReservations(unittest.TestCase):
    def test_existing_worktree_and_reserved_names_are_not_reused(self):
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(os.path.join(root, 'g1-audio'))
            gid, branch, wt = rvq.available_grain_name(
                1, 'audio', 'wt/vibe-', root,
                {'g1-audio-2'}, {'wt/vibe-g1-audio-3'})
            self.assertEqual(gid, 'g1-audio-4')
            self.assertEqual(branch, 'wt/vibe-g1-audio-4')
            self.assertEqual(wt, root.rstrip('/') + '/g1-audio-4')

    def test_free_name_is_unchanged(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(rvq.available_grain_name(1, 'audio', 'wt/vibe-', root, set(), set())[0],
                             'g1-audio')


class TestHierarchyCensus(unittest.TestCase):
    def test_parses_findings_with_crlf_and_skips_unflagged(self):
        found = rvq.parse_hierarchy_census(CENSUS)
        self.assertEqual(
            sorted(found),
            ["MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb",
             "MyIA.AI.Notebooks/GenAI/Audio/02-Advanced/02-1-Chatterbox-TTS.ipynb"])
        self.assertEqual(len(found["MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb"]), 2)
        self.assertIn("[HEADING-IN-LIST] cell 7",
                      found["MyIA.AI.Notebooks/GenAI/Audio/02-Advanced/02-1-Chatterbox-TTS.ipynb"][0])

    def test_summary_line_and_blanks_are_not_findings(self):
        found = rvq.parse_hierarchy_census("=== 0/3 notebooks flagged ===\r\n")
        self.assertEqual(found, {})

    def test_h1_family_findings_are_excluded_not_swallowed(self):
        """Le pin census (18/09) : MULTI-H1/H1-DEEP hors contrat #16472.

        Un notebook H1-only reste hors file (hygiene mecanique) ; un notebook
        mixte garde SES findings contrat. Avant le pin, la regex [A-Z-]+
        droppait ces lignes SANS les distinguer des vraies pertes.
        """
        found = rvq.parse_hierarchy_census(CENSUS_H1)
        self.assertEqual(sorted(found),
                         ["MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb"])
        self.assertEqual(found["MyIA.AI.Notebooks/GenAI/Audio/01-Foundation/01-4-Whisper-Local.ipynb"],
                         ["[HINT-AS-HEADING] cell 12 L2 Astuce"])
        # le tally des exclusions VOIT les codes a chiffre, la regex contrat non
        self.assertTrue(rvq.HIERARCHY_ANY_FINDING.match("  [MULTI-H1] cell 0  L1  x"))
        self.assertFalse(rvq.HIERARCHY_FINDING.match("  [MULTI-H1] cell 0  L1  x"))


class TestClaimedPaths(unittest.TestCase):
    def test_extracts_ipynb_tokens_with_trailing_period(self):
        body = ("[CLAIMED-AMEND] lane myia-po-2027:CoursIA-2 -- paths: "
                "MyIA.AI.Notebooks/GenAI/Image/01-Foundation/01-2-GPT-5-Image-Generation.ipynb, "
                "MyIA.AI.Notebooks/GenAI/Image/04-Applications/04-3-Production-Integration.ipynb.")
        self.assertEqual(
            rvq.claimed_paths([body]),
            {"MyIA.AI.Notebooks/GenAI/Image/01-Foundation/01-2-GPT-5-Image-Generation.ipynb",
             "MyIA.AI.Notebooks/GenAI/Image/04-Applications/04-3-Production-Integration.ipynb"})

    def test_ignores_comments_without_claim_or_paths(self):
        self.assertEqual(rvq.claimed_paths(["[DISPATCH] fourn\xe9e 1, aucun chemin list\xe9"]), set())
        self.assertEqual(rvq.claimed_paths(["paths: MyIA.AI.Notebooks/x.ipynb sans CLAIMED"]), set())
        self.assertEqual(rvq.claimed_paths([]), set())


class TestPlanGrouping(unittest.TestCase):
    FREE = {
        "MyIA.AI.Notebooks/GenAI/Audio/a.ipynb": ["f1"],
        "MyIA.AI.Notebooks/GenAI/Audio/b.ipynb": ["f2"],
        "MyIA.AI.Notebooks/GenAI/Image/c.ipynb": ["f3"],
    }

    def test_contract_16472_groups_by_family_index_2(self):
        bins = rvq.plan(self.FREE, group_idx=2)
        names = sorted(n for n, _ in bins)
        # 1 finding per family < FLOOR -> pockets -> residu non livrable hors file
        self.assertEqual(names, [])
        # group_idx=1 (contrat 15719) : un seul domaine GenAI, meme sort.

    def test_family_bins_reach_floor_together(self):
        free = {p: ["f%d" % i for i in range(6)] for p in self.FREE}
        bins = rvq.plan(free, group_idx=2)
        # Audio (12 findings) conforme ; Image (6 < FLOOR) se VERSE dans Audio
        # (même domaine GenAI, mécanisme #15719) au lieu de rester résidu.
        self.assertEqual([n for n, _ in bins], ["Audio"])
        poured = dict(bins[0][1])
        self.assertIn("MyIA.AI.Notebooks/GenAI/Image/c.ipynb", poured)

    def test_notebook_directly_under_domain_falls_back_to_domain_family(self):
        free = {
            "MyIA.AI.Notebooks/GameTheory/GameTheory-04b-Lean-NashExistence.ipynb":
                ["f%d" % i for i in range(12)],
        }
        bins = rvq.plan(free, group_idx=2)
        # parts[2] = le nom de fichier : le fallback regroupe sous le domaine
        self.assertEqual([n for n, _ in bins], ["GameTheory"])

    def test_density_contract_sizes_grains_of_one_to_two_notebooks(self):
        """"#13410 : unite = notebook, regle de taille propre (dispatch ai-01
        18/09) — grain 1-2 notebooks, jamais le moule findings FLOOR=10."""
        free = {
            "MyIA.AI.Notebooks/GenAI/Audio/a.ipynb": ["density=900/1200"],
            "MyIA.AI.Notebooks/GenAI/Audio/b.ipynb": ["density=800/1200"],
            "MyIA.AI.Notebooks/GenAI/Audio/c.ipynb": ["density=700/1200"],
            "MyIA.AI.Notebooks/QuantConnect/q.ipynb": ["density=600/1200"],
        }
        free["MyIA.AI.Notebooks/GenAI/Image/d.ipynb"] = ["density=500/1200"]
        c = rvq.CONTRACTS[13410]
        bins = rvq.plan(free, floor=c["floor"], max_files=c["max_files"],
                        group_fn=c["family_fn"])
        served = [p for _, ch in bins for p in ch]
        self.assertEqual(sorted(served), sorted(free))  # aucun residu perdu
        for _, ch in bins:
            self.assertGreaterEqual(len(ch), 1)
            self.assertLessEqual(len(ch), 2, "grain densite > 2 notebooks")
            self.assertEqual(len({p.rsplit("/", 1)[0] for p in ch}), 1)


class TestPlanFamine(unittest.TestCase):
    """`--famine` (mandat vibe-burn, 16/10) : en famine prouvee, le residu
    sous plancher qui tient dans max_files devient du carburant voie legere
    (FAMINE_BIN) au lieu d'un WARN hors file. Le regime par defaut — celui du
    feeder, qui appelle l'organe SANS flag — ne change PAS d'un bit."""

    FREE_FAMINE = {
        "MyIA.AI.Notebooks/GenAI/Audio/a.ipynb": ["f1", "f2", "f3"],
        "MyIA.AI.Notebooks/GenAI/Audio/b.ipynb": ["f4", "f5"],
    }

    def test_famine_accepts_sub_floor_residual_as_famine_bin(self):
        bins = rvq.plan(self.FREE_FAMINE, group_idx=2, famine=True)
        self.assertEqual([n for n, _ in bins], [rvq.FAMINE_BIN])
        served = {p for _, ch in bins for p in ch}
        self.assertEqual(served, set(self.FREE_FAMINE))

    def test_default_still_drops_sub_floor_residual(self):
        """"Sans flag, le plancher reste une loi : le meme residu qui devient
        grain en famine reste un WARN hors file (comportement feeder inchange)."""
        self.assertEqual(rvq.plan(self.FREE_FAMINE, group_idx=2), [])

    def test_famine_never_exceeds_max_files(self):
        """Le levier famine cede le plancher, PAS la casquette anti-composite :
        un residu plus large que max_files reste hors file meme en famine."""
        free = {
            "MyIA.AI.Notebooks/GenAI/Audio/f%02d.ipynb" % i: ["x"]
            for i in range(16)
        }
        self.assertEqual(rvq.plan(free, group_idx=2, famine=True), [])

    def test_famine_note_is_invisible_to_payload_paths(self):
        """La note famine s'ajoute APRES le bloc targetPath : payload_paths()
        (utilise par la deconfliction au re-scan) doit rendre les memes cibles
        qu'un payload sans note."""
        payload = rvq.PAYLOAD.format(
            gid="g1-x", base="deadbeef", targets="- p1.ipynb\n- p2.ipynb",
            worktree="D:/wt", branch="wt/mistral-g1-x") + rvq.FAMINE_PAYLOAD_NOTE
        self.assertIn("NOTE FAMINE", payload)
        self.assertEqual(rvq.payload_paths({"payload": payload}),
                         {"p1.ipynb", "p2.ipynb"})


class TestDensityScanNormalization(unittest.TestCase):
    """Le scanner densite joint son repo_root ABSOLU : sans strip, la
    deconfliction ne soustrait rien (333 libres / 0, mesure 18/09) et le
    groupement met toute la file dans la famille "dev"."""

    def test_absolute_prefix_is_stripped(self):
        self.assertEqual(
            rvq._repo_relative(
                "D:/dev/CoursIA-vibe/_scan-queue/MyIA.AI.Notebooks/GenAI/A.ipynb",
                "D:/dev/CoursIA-vibe/_scan-queue"),
            "MyIA.AI.Notebooks/GenAI/A.ipynb")

    def test_already_relative_path_is_untouched(self):
        self.assertEqual(
            rvq._repo_relative("MyIA.AI.Notebooks/GenAI/A.ipynb",
                               "D:/dev/CoursIA-vibe/_scan-queue"),
            "MyIA.AI.Notebooks/GenAI/A.ipynb")

    def test_backslash_and_case_variants(self):
        self.assertEqual(
            rvq._repo_relative(
                "D:\\dev\\CoursIA-vibe\\_scan-queue\\MyIA.AI.Notebooks\\B.ipynb",
                "d:/dev/coursia-vibe/_scan-queue/"),
            "MyIA.AI.Notebooks\\B.ipynb".replace("\\", "/"))


class TestContracts(unittest.TestCase):
    def test_registry_has_all_active_contracts(self):
        self.assertEqual(sorted(rvq.CONTRACTS),
                         [13410, 15719, 16472, 17636, 17712])

    def test_density_contract_carries_its_own_sizing_rule(self):
        """Moule findings inapplicable (dispatch ai-01 18/09) : 13410 definit
        floor=1 (le notebook est l'unite) et max_files=2 (1,67 fichier/PR)."""
        c = rvq.CONTRACTS[13410]
        self.assertEqual(c["floor"], 1)
        self.assertEqual(c["max_files"], 2)
        for i in (15719, 16472):
            self.assertNotIn("floor", rvq.CONTRACTS[i])
            self.assertNotIn("max_files", rvq.CONTRACTS[i])

    def test_payload_density_carries_editorial_guardrails(self):
        """Incident 02/09 (30/41 accents detruits) : les garde-fous sont du
        payload, pas de la doc peripherique — le run les lit pour s'y tenir."""
        p = rvq.CONTRACTS[13410]["payload"]
        for marker in ("#13410", "pedagogy_density.py", "1200", "LECTURE ANCREE",
                       "UTF-8 sans repli ASCII", "forme liste",
                       "AUCUNE re-execution", "detect_solution_leaks",
                       "JAMAIS fabriquer un chiffre", "CHECKPOINT-COMMIT",
                       "PAS une cible", "AU PLUS UNE cellule"):
            self.assertIn(marker, p, "payload 13410 sans %r" % marker)
        self.assertLessEqual(len(p.encode("utf-8")), 3 * 1024)

    def test_payload_density_forbids_copying_fragile_numbers(self):
        """Concern du mainteneur (CoursIA #29116, tete de #13410, 28/11) : une
        lecture ne recopie ni version, ni empreinte, ni temps, ni tirage non
        seede. « cite tel quel » poussait le worker a recopier la sortie."""
        p = rvq.CONTRACTS[13410]["payload"]
        self.assertNotIn("cite tel quel", p)
        for marker in ("regle C.5", "prochaine re-execution",
                       "scan_quant_classify.py", "MACHINE-DEP"):
            self.assertIn(marker, p, "payload 13410 sans %r" % marker)

    def test_payload_density_never_asks_for_the_threshold(self):
        """#4847 (RX164 a) : le seuil 1200 est classe « PAS une cible » ; le
        payload ne doit plus exiger « ok attendu » (injonction contradictoire
        qui pousse au remplissage)."""
        p = rvq.CONTRACTS[13410]["payload"]
        self.assertNotIn("ok attendu", p.lower())

    def test_payload_hint_carries_contract_essentials(self):
        p = rvq.CONTRACTS[16472]["payload"]
        for marker in ("#16472", "scan_md_hierarchy.py", "demote_md_asides.py",
                       "fix_hint_headings.py", "REASSESSMENT", "update-baseline",
                       "CHECKPOINT-COMMIT"):
            self.assertIn(marker, p, "payload 16472 sans %r" % marker)
        self.assertLessEqual(len(p.encode("utf-8")), 3 * 1024)

    def test_payload_table_keeps_15719_essentials(self):
        p = rvq.CONTRACTS[15719]["payload"]
        for marker in ("#15719", "scan_md_table_syntax.py", "NOOP"):
            self.assertIn(marker, p)

    def test_only_density_contract_uses_the_frozen_branch_prefix(self):
        """Hygiene de prefixe : seul #13410 (famille densite) garde `wt/vibe-`.
        Le prefixe n'a plus de semantique de gel depuis la reouverture 07/10
        (FROZEN_BRANCH_PREFIXES vide dans frozen_campaigns.py) mais reste
        l'identifiant de famille ; un grain non-densite nomme `wt/vibe-*`
        brouille la lecture (mesure 25/09 : grain #16472 parti sur
        `wt/vibe-g2-...`)."""
        self.assertTrue(rvq.CONTRACTS[13410]["branch_prefix"].startswith("wt/vibe-"))
        for i in (15719, 16472, 17636):
            self.assertFalse(
                rvq.CONTRACTS[i]["branch_prefix"].startswith("wt/vibe-"),
                "contrat #%d : un prefixe wt/vibe- le gele en #13410" % i)

    def test_default_issue_selection_serves_every_unfrozen_contract(self):
        """#13410 rouvert cote source le 07/10 (frozen_campaigns.py) : le
        drapeau `frozen` du feeder, pose le 25/09 sous le gel #17040, est
        retire le 19/10 — il privait le refresh de la densite 11 jours apres
        la reouverture. Aucun des quatre contrats historiques n'est gele
        (mesure 25-26/09, garde d'origine : file reconstruite a 121 grains
        dont 120 de #13410 en une nuit — cette garde ne valait que sous gel
        effectif). #17636, arrive GELE le 03/12, est degele le meme jour :
        voir test_prose_contract_is_served_by_default_since_unfreeze."""
        self.assertEqual(rvq.default_issues(), [13410, 15719, 16472, 17636, 17712])
        for issue, c in rvq.CONTRACTS.items():
            self.assertNotIn("frozen", c, "contrat #%d encore gele" % issue)
        self.assertEqual(sorted(rvq.CONTRACTS),
                         [13410, 15719, 16472, 17636, 17712])


class TestProseCountsContract(unittest.TestCase):
    """#17636 : compteurs quantitatifs en prose (classe artifact). La source
    de verite est la MESURE de l'organe (arbitrage ai-01 14/11), pas un grep
    sur le body ; geste = supprimer la mesure, garder le predicat ; unite =
    le FICHIER. Forme du rapport mesuree le 03/12 (2212 compteurs / 606
    fichiers) : une ligne par fichier, bloc d'exemptions en dessous."""

    REPORT = (
        "[ADVISORY] 10 compteur(s) quantitatif(s) en prose, 4 fichier(s) :\n"
        "\n"
        "  MyIA.AI.Notebooks/CaseStudies/README.md  (5)  **6 notebooks, 6 fichiers\n"
        "  MyIA.AI.Notebooks/GameTheory/Dynamics/Dynamics-02.ipynb  (1)  69 cellules\r\n"
        "  MyIA.AI.Notebooks/GenAI/Audio/README.md  (1)  0 fichier\n"
        "  MyIA.AI.Notebooks\\GenAI\\Image\\README.md  (3)  12 cellules\n"
        "\n"
        "Les donnees quantitatives sont tenues par le CI, pas par la prose "
        "(issue #9377).\n"
        "Supprimer la mesure, garder le predicat : `(140 lignes, 0 sorry)` -> "
        "`(0 sorry)`.\n"
        "\n"
        "[ALLOWLIST] 1 exemption(s) motivee(s) de la classe artifact :\n"
        "  MyIA.AI.Notebooks/SymbolicAI/Lean/GOL/conway_lean/README.md  (1)  Gosper Glider Gun\n"
        "    pourquoi : 36 cellules = cellules VIVANTES du canon de Gosper\n"
    )

    def test_parse_reads_the_findings_block_only(self):
        """Le bloc d'exemptions a la MEME forme de ligne que les findings :
        lire au-dela du marqueur semerait un fichier deja exempte. Le chemin
        en separateurs Windows est normalise ; le CRLF est tolere."""
        found = rvq.parse_prose_counts(self.REPORT)
        self.assertEqual(sorted(found), [
            "MyIA.AI.Notebooks/CaseStudies/README.md",
            "MyIA.AI.Notebooks/GameTheory/Dynamics/Dynamics-02.ipynb",
            "MyIA.AI.Notebooks/GenAI/Audio/README.md",
            "MyIA.AI.Notebooks/GenAI/Image/README.md",
        ])

    def test_parse_reports_one_finding_per_file_with_counter_count(self):
        """`floor`/`max_files` du contrat s'entendent en FICHIERS : le nombre
        de compteurs (5 pour CaseStudies) ne doit PAS gonfler le compte de
        findings — il est porte par le resume, lu sur `(n)`."""
        found = rvq.parse_prose_counts(self.REPORT)
        self.assertEqual(found["MyIA.AI.Notebooks/CaseStudies/README.md"],
                         ["5 compteur(s): **6 notebooks, 6 fichiers"])
        self.assertEqual(found["MyIA.AI.Notebooks/GenAI/Image/README.md"],
                         ["3 compteur(s): 12 cellules"])
        self.assertEqual(rvq.n_findings(found), 4)

    def test_parse_of_empty_report_is_empty(self):
        self.assertEqual(rvq.parse_prose_counts(""), {})
        self.assertEqual(rvq.parse_prose_counts(None), {})

    def test_scan_runs_the_organ_and_leaves_notebooks_to_the_coursia_lane(self):
        """La tranche `.ipynb` est tenue par po-2025:CoursIA (#17881) : le
        scanner la soustrait et le DIT (un filtre muet est un angle mort)."""
        seen = {}
        orig_sh = rvq.sh

        def fake_sh(cmd, cwd=None, check=True):
            seen["cmd"], seen["cwd"] = cmd, cwd
            return self.REPORT

        rvq.sh = fake_sh
        try:
            with mock.patch.object(rvq.os.path, "isfile", return_value=True), \
                    redirect_stdout(io.StringIO()) as out:
                found = rvq.scan_prose_counts("D:/wt-scan")
        finally:
            rvq.sh = orig_sh
        self.assertEqual(seen["cwd"], "D:/wt-scan")
        self.assertEqual(seen["cmd"], [
            sys.executable,
            os.path.join("D:/wt-scan", "scripts", "notebook_tools",
                         "check_prose_quantitative_claims.py"),
            "--all", "--class", "artifact", "--root", "MyIA.AI.Notebooks"])
        self.assertEqual(sorted(found), [
            "MyIA.AI.Notebooks/CaseStudies/README.md",
            "MyIA.AI.Notebooks/GenAI/Audio/README.md",
            "MyIA.AI.Notebooks/GenAI/Image/README.md",
        ])
        self.assertIn("1 fichier(s) .ipynb laisses a la tranche carnets",
                      out.getvalue())

    def test_scan_aborts_when_the_organ_is_absent(self):
        """Fail-closed : sans detecteur, aucune file — jamais une file vide
        qui ressemblerait a un stock epuise."""
        calls = []
        orig_sh = rvq.sh
        rvq.sh = lambda cmd, cwd=None, check=True: calls.append(cmd) or ""
        try:
            with mock.patch.object(rvq.os.path, "isfile", return_value=False):
                with self.assertRaises(SystemExit) as ctx:
                    rvq.scan_prose_counts("D:/wt-scan")
        finally:
            rvq.sh = orig_sh
        self.assertIn("detecteur absent", str(ctx.exception))
        self.assertEqual(calls, [])

    def test_prose_contract_entry(self):
        c = rvq.CONTRACTS[17636]
        self.assertIs(c["scan"], rvq.scan_prose_counts)
        self.assertIs(c["payload"], rvq.PAYLOAD_PROSE)
        self.assertEqual(c["group"], 1)
        self.assertEqual(c["floor"], 4)
        self.assertEqual(c["max_files"], 8)
        self.assertEqual(c["branch_prefix"], "wt/mistral-prose-")
        for key in ("family_fn", "concluded_families"):
            self.assertNotIn(key, c)

    def test_prose_contract_is_served_by_default_since_unfreeze(self):
        """#17636 est arrive GELE (03/12, #5101) : garde de claim BLOCKED
        (marqueur « unowned », fail-closed) et perimetre non arbitre. Les
        deux verrous sont leves le meme jour — marqueur ferme (ID
        7389506998), claim `.md` pose (ID 7389507556), mesure
        `check_issue_claim.py 17636 --repo jsboige/CoursIA` -> exit 0 ;
        perimetre arbitre par ai-01:CoursIA (ID 7388351744). Le contrat est
        donc servi par defaut : un drapeau `frozen` revient par une decision
        datee, jamais par un oubli de retrait."""
        self.assertNotIn("frozen", rvq.CONTRACTS[17636])
        self.assertIn(17636, rvq.default_issues())
        for issue in (13410, 15719, 16472, 17712):
            self.assertIn(issue, rvq.default_issues())

    def test_payload_prose_carries_contract_essentials(self):
        """Le run Vibe ne lit que le payload : la source de verite (la mesure,
        pas le grep), le geste, l'interdit de total a la main et le NOOP
        justifie comme reussite y sont, sinon ils n'existent pas."""
        p = rvq.CONTRACTS[17636]["payload"]
        for marker in ("#17636", "check_prose_quantitative_claims.py",
                       "--all --class artifact --root MyIA.AI.Notebooks",
                       "SUPPRIMER la mesure, GARDER le predicat",
                       "Ne JAMAIS remettre un total a la main",
                       "Quantite DU DOMAINE", "NOOP JUSTIFIE",
                       "JAMAIS nbformat.write",
                       "Aucune re-execution n'est due",
                       "--diff origin/main...HEAD --strict",
                       "INTERDIT", "CHECKPOINT-COMMIT"):
            self.assertIn(marker, p, "payload 17636 sans %r" % marker)
        self.assertLessEqual(len(p.encode("utf-8")), 4 * 1024)

    def test_payload_prose_formats_without_key_error(self):
        p = rvq.CONTRACTS[17636]["payload"]
        text = p.format(gid="g1-prose", base="0" * 40,
                        targets="- MyIA.AI.Notebooks/Probas/a.md",
                        worktree="D:/wt/x", branch="wt/mistral-prose-g1")
        self.assertIn("[WAKE-VIBE] g1-prose (prose-counts #17636", text)
        self.assertIn("- MyIA.AI.Notebooks/Probas/a.md", text)

    def test_plan_bins_count_files_not_counters(self):
        """L'unite est le FICHIER : 10 fichiers de 40 compteurs font 2 grains
        de 5 (floor 4 / max_files 8) ; 3 fichiers de 42 compteurs chacun
        restent une poche sous plancher — en occurrences ils auraient passe
        pour une fournee. Le levier `famine` seul les accepte."""
        c = rvq.CONTRACTS[17636]
        free = {"MyIA.AI.Notebooks/Probas/f%d.md" % i: ["%d compteur(s): x" % (40 - i)]
                for i in range(10)}
        free.update({"MyIA.AI.Notebooks/Sudoku/s%d.md" % i: ["42 compteur(s): x"]
                     for i in range(3)})
        with redirect_stdout(io.StringIO()):
            bins = rvq.plan(free, c["group"], floor=c["floor"],
                            max_files=c["max_files"])
            famine = rvq.plan(free, c["group"], floor=c["floor"],
                              max_files=c["max_files"], famine=True)
        self.assertEqual(sorted(name for name, _ in bins),
                         ["Probas-1", "Probas-2"])
        self.assertEqual(sum(len(ch) for _, ch in bins), 10)
        self.assertEqual(sorted(name for name, _ in famine),
                         ["Probas-1", "Probas-2", rvq.FAMINE_BIN])


class TestTellcContract(unittest.TestCase):
    """#17712, modalites ai-01 26/09 : citations "Tell c." hors .ipynb,
    hors docs/, hors .claude/ — une PR par famille, retrait uniquement en
    commentaire # ou docstring, fixtures/chaines/regex intouchables."""

    def test_tellc_family_classification(self):
        """Chemins mesures sur main 55e867960d : le QC vit sous
        MyIA.AI.Notebooks/QuantConnect/ et fast_lane_registry.py sous
        scripts/ci/ — une classification par segments n'exprime pas ces
        familles metier."""
        cases = {
            "scripts/notebook_tools/detect_morphology.py": "notebook_tools",
            "scripts/tests/test_fast_lane.py": "tests",
            "tests/test_something.py": "tests",
            "scripts/ci/fast_lane_registry.py": "b0-ci-organs",
            "scripts/ci/check_hr_substitution.py": "b0-ci-organs",
            "scripts/ci/tests/test_check_hr_substitution.py": "b0-ci-organs",
            "scripts/check_unaddressed_nits.py": "b0-ci-organs",
            "scripts/livecoding_video_pipeline.py": "b0-ci-organs",
            "scripts/fallacy_detection/regenerate_argumentum_snapshot.py": "b0-ci-organs",
            "MyIA.AI.Notebooks/QuantConnect/projects/FuturesTrend/main_carver13.py": "qc",
            "MyIA.AI.Notebooks/QuantConnect/ML-Training-Pipeline/scripts/tests/test_hmm_regime_vol.py": "qc",
            "MyIA.AI.Notebooks/GameTheory/cooperative_games/assistance_games.py": "notebooks-support",
            "MyIA.AI.Notebooks/IIT/ICT-Series/ict/sae_traces.py": "notebooks-support",
            "MyIA.AI.Notebooks/GenAI/Audio/04-Applications/v4/prosody_lab/bakeoff_large/SETUP.md": "notebooks-support",
        }
        for path, family in cases.items():
            self.assertEqual(rvq.tellc_family(path), family, path)

    def test_scan_tellc_excludes_ipynb_docs_claude(self):
        raw = (
            "scripts/notebook_tools/detect_x.py:12:# Tell c. #123\n"
            "MyIA.AI.Notebooks/GenAI/Audio/a.ipynb:5:Tell c. #9\n"
            "docs/foo.md:3:Tell c. #8\n"
            ".claude/bar.md:2:Tell c. #7\n"
            "MyIA.AI.Notebooks/QuantConnect/q.py:40:s = \"Tell c. #11\"\n"
        )
        orig = rvq.sh
        rvq.sh = lambda cmd, cwd=None, check=True: raw
        try:
            found = rvq.scan_tellc_citations("D:/wt")
        finally:
            rvq.sh = orig
        self.assertEqual(sorted(found),
                         ["MyIA.AI.Notebooks/QuantConnect/q.py",
                          "scripts/notebook_tools/detect_x.py"])
        self.assertEqual(found["scripts/notebook_tools/detect_x.py"],
                         ["L12 # Tell c. #123"])

    def test_tellc_contract_entry(self):
        c = rvq.CONTRACTS[17712]
        self.assertIs(c["scan"], rvq.scan_tellc_citations)
        self.assertIs(c["family_fn"], rvq.tellc_family)
        self.assertEqual(c["floor"], 1)
        self.assertEqual(c["branch_prefix"], "wt/mistral-tellc-")
        self.assertEqual(c["concluded_families"],
                         {"qc", "tests", "notebook_tools", "notebooks-support"})
        self.assertNotIn("frozen", c)
        self.assertFalse(c["branch_prefix"].startswith("wt/vibe-"),
                         "un prefixe wt/vibe- gele #17712 en #13410")

    def test_concluded_families_subtract_only_closed_families(self):
        """End-of-life 08/10 (+ notebooks-support 11/10) : les familles
        conclues sortent de la file, une famille vivante survit. Chemins
        classes par test_tellc_family."""
        free = {
            "scripts/tests/test_a.py": ["f1"],
            "scripts/notebook_tools/detect_b.py": ["f2"],
            "MyIA.AI.Notebooks/QuantConnect/projects/Fut/c.py": ["f3"],
            "MyIA.AI.Notebooks/GameTheory/cooperative_games/assistance_games.py": ["f4"],
            "scripts/ci/fast_lane_registry.py": ["f5"],
        }
        filtered = rvq.subtract_concluded_families(free, rvq.CONTRACTS[17712])
        self.assertEqual(sorted(filtered), ["scripts/ci/fast_lane_registry.py"])

    def test_concluded_families_no_key_leaves_contract_untouched(self):
        """Le non-effet sur un contrat SANS la cle protege #15719/#16472/
        #13410 d'une regression future — rien d'autre que la lecture ne le
        garantit aujourd'hui. Contrat AVEC la cle mais sans family_fn :
        intact aussi (garde du call-site)."""
        free = {"MyIA.AI.Notebooks/GenAI/Audio/a.ipynb": ["f1"]}
        for issue in (15719, 16472, 13410):
            self.assertIs(rvq.subtract_concluded_families(free, rvq.CONTRACTS[issue]), free)
        contract = dict(rvq.CONTRACTS[17712])
        contract.pop("family_fn")
        self.assertIs(rvq.subtract_concluded_families(free, contract), free)

    def test_payload_tellc_carries_contract_essentials(self):
        p = rvq.CONTRACTS[17712]["payload"]
        for marker in ("#17712", "docstring", "fixture", "python -m pytest",
                       "NOOP JUSTIFIE", "CHECKPOINT-COMMIT", "Grain:", "paths:"):
            self.assertIn(marker, p, "payload 17712 sans %r" % marker)
        self.assertLessEqual(len(p.encode("utf-8")), 3 * 1024)

    def test_plan_family_fn_groups_by_family_not_segments(self):
        """La famille qc UNIFIE des fichiers que aucun segment ne rapproche
        (FuturesTrend vs ML-Training-Pipeline) : si grain_key retombait sur
        l'axe par segment, le bin se nommerait QuantConnect — pas qc. La poche
        notebooks-support (2 < floor) reste hors file, jamais versee."""
        free = {
            "scripts/notebook_tools/a.py": ["f%d" % i for i in range(12)],
            "scripts/notebook_tools/b.py": ["g%d" % i for i in range(12)],
            "MyIA.AI.Notebooks/QuantConnect/projects/FuturesTrend/main.py":
                ["h%d" % i for i in range(12)],
            "MyIA.AI.Notebooks/QuantConnect/ML-Training-Pipeline/scripts/tests/test_hmm.py":
                ["i%d" % i for i in range(12)],
            "MyIA.AI.Notebooks/GameTheory/support.py": ["j1", "j2"],
        }
        bins = rvq.plan(free, floor=10, group_fn=rvq.tellc_family)
        self.assertEqual([n for n, _ in bins], ["notebook_tools", "qc"])
        served = {p for _, ch in bins for p in ch}
        self.assertEqual(served, set(free) - {"MyIA.AI.Notebooks/GameTheory/support.py"})

    def test_plan_group_fn_bounds_pour_to_family(self):
        """Le versement suit family_fn : une poche sous plancher ne se verse
        JAMAIS chez une famille voisine, meme quand leurs segments
        coïncident — sinon la PR melangerait deux familles, interdit par les
        modalites #17712. Fixture synthetic : a/x.py et b/x.py partagent le
        segment[1] "x" — c'est precisement la collision que le garde doit
        fermer."""
        def fam(p):
            return "A" if p.startswith("a/") else "B"
        free = {
            "a/x.py": ["f%d" % i for i in range(12)],
            "b/x.py": ["g%d" % i for i in range(2)],
        }
        bins = rvq.plan(free, floor=10, group_fn=fam)
        self.assertEqual([n for n, _ in bins], ["A"])
        self.assertNotIn("b/x.py", {p for _, ch in bins for p in ch})


def listed_pr(number, ref, title="t", sha=None):
    """One entry of GET /pulls, reduced to the fields the organ reads."""
    return {"number": number, "title": title, "head": {"ref": ref, "sha": sha or "%040x" % number}}


class TestOpenPrs(unittest.TestCase):
    """Mesure 17/10 11:10Z : pool GraphQL flotte epuise ~1 h -> `gh pr list
    --json` leve SystemExit -> organ exit 1, file non rafraichie (famine
    artificielle pendant la fenetre). Liste par REST, fichiers par git : ces
    tests gardent la collecte exacte et la fail-closed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = os.path.join(tmp.name, "state", "open-pr-paths.json")
        patch = mock.patch.object(rvq, "PR_PATHS_CACHE", self.cache)
        patch.start()
        self.addCleanup(patch.stop)

    def _run(self, pages, diffs=None, fetch=""):
        """open_prs over a fake gh/git; diffs: {pr number: changed paths or exception}."""
        self.calls = []
        by_sha = {p["head"]["sha"]: diffs[p["number"]]
                  for page in pages for p in page if diffs and p["number"] in diffs}

        def fake_sh(cmd, cwd=None, check=True):
            self.calls.append(cmd)
            if cmd[:2] == ["gh", "api"] and "/pulls?state=open" in cmd[2]:
                return json.dumps(pages[int(cmd[2].rsplit("=", 1)[1]) - 1])
            answer = fetch if "fetch" in cmd else by_sha[cmd[-1].rsplit("...", 1)[1]]
            if isinstance(answer, BaseException):
                raise answer
            return answer if isinstance(answer, str) else "".join(p + "\0" for p in answer)
        with mock.patch.object(rvq, "sh", fake_sh):
            return rvq.open_prs("example/repo", "C:/clone")

    def _diffed(self):
        return [c[-1] for c in self.calls if "diff" in c]

    def test_every_open_pr_holds_its_files_whatever_its_title(self):
        held, branches = self._run(
            [[listed_pr(11, "wt/keep", "fix(x,#15719): table"),
              listed_pr(12, "wt/other", "chore: hors contrat")]],
            {11: ["MyIA.AI.Notebooks/GenAI/\u00e9t\u00e9 1.ipynb"], 12: ["outside/contract.md"]})
        self.assertEqual(held, {"MyIA.AI.Notebooks/GenAI/\u00e9t\u00e9 1.ipynb": 11,
                                "outside/contract.md": 12})
        self.assertEqual(branches, {"wt/keep", "wt/other"})
        self.assertEqual([c[2] for c in self.calls if c[0] == "gh"],
                         ["repos/example/repo/pulls?state=open&per_page=100&page=1"],
                         "un appel par page, aucun par PR, jamais GraphQL")

    def test_later_listing_pages_and_huge_prs_are_read_whole(self):
        """#32023 (8527 fichiers) : GET /pulls/N/files s'arrete a 3000."""
        first = [listed_pr(n, "b%d" % n) for n in range(1, 101)]
        diffs = {n: ["one/%d.md" % n] for n in range(1, 101)}
        diffs[101] = ["d/%d.yaml" % i for i in range(8527)]
        held, branches = self._run([first, [listed_pr(101, "huge")]], diffs)
        self.assertEqual(len(held), 100 + 8527)
        self.assertEqual(held["d/8526.yaml"], 101)
        self.assertIn("huge", branches)

    def test_the_diff_counts_both_sides_of_a_rename_against_a_fresh_main(self):
        self._run([[listed_pr(1, "a")]], {1: ["x.md"]})
        fetch, diff = self.calls[1:]
        self.assertEqual(fetch[-3:], ["origin", "main", "%040x" % 1])
        self.assertIn("--no-write-fetch-head", fetch)
        self.assertIn("--no-renames", diff)
        self.assertEqual(diff[-1], "origin/main...%040x" % 1)

    def test_malformed_listing_fails_closed(self):
        no_sha = listed_pr(1, "wt/g")
        del no_sha["head"]["sha"]
        for page in ({}, [{}], [None], [no_sha], [listed_pr(1, "")],
                     [listed_pr("1", "wt/g", sha="a" * 40)]):
            with self.subTest(page=page), self.assertRaises(ValueError), \
                    mock.patch.object(rvq, "sh", return_value=json.dumps(page)):
                rvq.open_prs("example/repo", "C:/clone")

    def test_an_unreadable_pr_fails_closed(self):
        prs = [[listed_pr(1, "a"), listed_pr(2, "b")]]
        with self.assertRaises(SystemExit):
            self._run(prs, {1: ["one.md"], 2: SystemExit("bad object")})
        with self.assertRaises(SystemExit):
            self._run(prs, {1: ["one.md"], 2: ["two.md"]}, fetch=SystemExit("no route"))

    def test_only_a_moved_head_is_read_again_and_a_closed_pr_is_forgotten(self):
        self._run([[listed_pr(1, "a"), listed_pr(2, "b"), listed_pr(3, "c")]],
                  {1: ["one.md"], 2: ["two.md"], 3: []})
        held, _ = self._run([[listed_pr(1, "a", sha="f" * 40), listed_pr(3, "c")]], {1: ["moved.md"]})
        self.assertEqual(held, {"moved.md": 1})
        self.assertEqual(self._diffed(), ["origin/main..." + "f" * 40])
        self.assertEqual(rvq._read_pr_paths(), {"f" * 40: ["moved.md"], "%040x" % 3: []})
        self._run([[listed_pr(1, "a", sha="f" * 40), listed_pr(3, "c")]])
        self.assertEqual([c[0] for c in self.calls], ["gh"])

    def test_a_damaged_cache_is_read_again(self):
        for text in ("{", "[]", json.dumps({"%040x" % 1: [None]})):
            os.makedirs(os.path.dirname(self.cache), exist_ok=True)
            with io.open(self.cache, "w", encoding="utf-8") as fh:
                fh.write(text)
            with self.subTest(text=text):
                held, _ = self._run([[listed_pr(1, "a")]], {1: ["one.md"]})
                self.assertEqual(held, {"one.md": 1})


class TestDefaultQueueAnchoring(unittest.TestCase):
    """Friction c.150/c.151 : le default --queue etait relatif au cwd — un run
    depuis D:/dev/CoursIA ecrivait la file au mauvais repo pendant que le
    feeder (repoRoot derive de $PSScriptRoot) lisait l'ancienne. Le default
    doit suivre le meme ancrage que le feeder : le repo qui porte LE SCRIPT."""

    def test_default_queue_is_absolute_and_script_anchored(self):
        # Ancrage calcule INDEPENDAMMENT depuis ce fichier de test :
        # scripts/testing/python -> scripts -> repo root.
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        expected = os.path.join(repo_root, "outputs", "vibe", "feeder-queue.json")
        self.assertTrue(os.path.isabs(rvq.DEFAULT_QUEUE),
                        "le default doit etre absolu, pas relatif au cwd")
        self.assertEqual(rvq.DEFAULT_QUEUE, expected)

    def test_default_queue_survives_a_cwd_change(self):
        """Le defaut ne doit rien au cwd : chdir vers un tempdir distinct ne
        change pas la valeur (le bug historique : la valeur ETAIT le cwd)."""
        before = rvq.DEFAULT_QUEUE
        original = os.getcwd()
        tmp = tempfile.mkdtemp(prefix="rvq-cwd-")
        try:
            os.chdir(tmp)
            # Recalcule la derivation comme le ferait un import dans ce cwd :
            # le chemin du script ne bouge pas, le default non plus.
            recomputed = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.abspath(rvq.__file__)))),
                "outputs", "vibe", "feeder-queue.json")
            self.assertEqual(before, recomputed)
            self.assertNotIn(tmp, before)
        finally:
            os.chdir(original)
            os.rmdir(tmp)


class TestPrintConflicts(unittest.TestCase):
    """--print-conflicts : le conflict set des semis voie legere (17/10).

    Le semis #19241 du 16/10 listait les PRs tenues A LA MAIN -> g1 a
    duplique #21032 (1 run paye sur du deja tenu). Le mode exporte
    held/claims/branches en JSON et sort AVANT le scan : un numero hors
    CONTRACTS doit passer sans KeyError, sans scan-wt, sans ecriture de
    file. Toute commande non-gh seen = le mode a continue trop loin.
    """

    def _fake_sh(self, seen):
        def fake_sh(cmd, cwd=None, check=True):
            line = " ".join(cmd)
            seen.append(line)
            # Lot 7b (#4150) : liste REST (1 page courte), fichiers par git.
            if line.startswith("gh pr list"):
                raise AssertionError("la jambe GraphQL ne doit plus exister (lot 7b)")
            if "/pulls?" in line:
                return json.dumps([
                    listed_pr(21032, "wt/mistral-trad-g1",
                              "chore(translations,#19241): mlnet re-cle"),
                    listed_pr(21155, "wt/mistral-trad-g2-trad-search",
                              "chore(translations,#19241): lot search"),
                ])
            if line.startswith("git -C ") and " fetch " in line:
                return ""
            if line.endswith("origin/main...%040x" % 21032):
                return "translations/mlnet/mlnet.csv\0"
            if line.endswith("origin/main...%040x" % 21155):
                return "translations/search/search.csv\0"
            if "/comments?" in line:
                return json.dumps([
                    {"body": "[CLAIMED-AMEND] fournee\npaths:\n"
                             "MyIA.AI.Notebooks/GenAI/Audio/a.ipynb."}])
            raise AssertionError(
                "commande inattendue sous --print-conflicts "
                "(le mode doit sortir avant le scan): %s" % line)
        return fake_sh

    def test_exports_union_conflict_set_and_exits_before_scan(self):
        seen = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = mock.patch.object(rvq, "PR_PATHS_CACHE", os.path.join(tmp.name, "paths.json"))
        cache.start()
        self.addCleanup(cache.stop)
        old_sh, old_argv = rvq.sh, sys.argv
        rvq.sh = self._fake_sh(seen)
        sys.argv = ["refresh-vibe-queue.py", "--print-conflicts",
                    "--issue", "19241"]
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                rvq.main()
        finally:
            rvq.sh, sys.argv = old_sh, old_argv
        out = json.loads(buf.getvalue().strip())
        # Les deux PRs citant l'umbrella tiennent leurs fichiers (anti-#21032)
        self.assertEqual(out["held"]["translations/mlnet/mlnet.csv"], 21032)
        self.assertEqual(out["held"]["translations/search/search.csv"], 21155)
        # Le claim sans PR est exporte au meme titre que les PRs ouvertes
        self.assertIn("MyIA.AI.Notebooks/GenAI/Audio/a.ipynb", out["claims"])
        # Les branches ouvertes aussi : un semis ne doit pas bruler un nom vif
        self.assertIn("wt/mistral-trad-g1", out["branches"])
        # Union d'office : 1 liste REST + 1 fetch comments par contrat actif.
        expected_issues = sorted(set([19241]) | set(rvq.default_issues()))
        self.assertEqual(sum(1 for c in seen if "/pulls?" in c), 1)
        self.assertEqual(
            sum(1 for c in seen if "/comments?" in c),
            len(expected_issues))


class TestIssueClaimsFailures(unittest.TestCase):
    def test_unreadable_comments_refuse_deconfliction(self):
        for response in ("", "not json", "{}", '[null]', '[{}]', '[{"body": 123}]'):
            with self.subTest(response=response), mock.patch.object(
                    rvq, "sh", return_value=response):
                with self.assertRaises(ValueError):
                    rvq.issue_claims("example/repo", [123])

    def test_empty_list_is_a_valid_absence(self):
        with mock.patch.object(rvq, "sh", return_value="[]"):
            self.assertEqual(rvq.issue_claims("example/repo", [123]), set())

    def test_failed_command_with_valid_json_is_not_accepted(self):
        result = mock.Mock(returncode=1, stdout='[]', stderr='failed')
        with mock.patch.object(rvq.subprocess, 'run', return_value=result):
            with self.assertRaises(SystemExit):
                rvq.issue_claims("example/repo", [123])

    def test_failed_second_page_does_not_return_partial_claims(self):
        first = json.dumps([{"body": "[CLAIMED] paths: held.md"}] * 100)
        with mock.patch.object(rvq, "sh", side_effect=[first, ""]):
            with self.assertRaises(ValueError):
                rvq.issue_claims("example/repo", [123])


class TestClaimExpiry(unittest.TestCase):
    """Un [CLAIMED ...] paths: sans PR ne retient ses chemins qu'une fenetre.

    Mesure po-2025 du 04/12 12:19Z : 156 commentaires de claim, 398 chemins
    distincts retenus par un claim sans PR. Un chemin est tenu si au moins un
    de ses claims est dans la fenetre : l'age qui decide est celui du claim le
    plus RECENT. Par cet age : <= 1 j : 14 | 1-7 j : 0 | 7-14 j : 10 | > 14 j :
    374. La bande 7-14 j n'est donc PAS vide : la fenetre de 7 j libere 384
    chemins (374 + 10), pas seulement les plus vieux.
    """

    NOW = datetime(2026, 12, 4, 8, 21, tzinfo=timezone.utc)

    @classmethod
    def _at(cls, days):
        return (cls.NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _issue_claims(self, comments, **kwargs):
        with mock.patch.object(rvq, "sh", return_value=json.dumps(comments)):
            return rvq.issue_claims("example/repo", [13410],
                                    now=self.NOW.timestamp(), **kwargs)

    def test_default_window_is_seven_days(self):
        self.assertEqual(rvq.CLAIM_MAX_AGE_DAYS, 7)

    def test_claim_older_than_the_window_is_released(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: old.ipynb", "created_at": self._at(30)}]), set())

    def test_claim_inside_the_window_holds(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: fresh.ipynb", "created_at": self._at(3)}]),
            {"fresh.ipynb"})

    def test_boundary_is_strictly_older_than_the_window(self):
        for days, expected in ((rvq.CLAIM_MAX_AGE_DAYS, {"edge.ipynb"}),
                               (rvq.CLAIM_MAX_AGE_DAYS + 1.0 / 86400, set())):
            with self.subTest(days=days):
                self.assertEqual(self._issue_claims([
                    {"body": "[CLAIMED] paths: edge.ipynb",
                     "created_at": self._at(days)}]), expected)

    def test_fresh_claim_keeps_a_path_also_claimed_long_ago(self):
        released = set()
        held = self._issue_claims([
            {"body": "[CLAIMED] paths: both.ipynb", "created_at": self._at(40)},
            {"body": "[CLAIMED] paths: both.ipynb", "created_at": self._at(0.5)}],
            expired=released)
        self.assertEqual(held, {"both.ipynb"})
        self.assertEqual(released, set())

    def test_comment_without_a_date_is_honoured(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: undated.ipynb"},
            {"body": "[CLAIMED] paths: empty.ipynb", "created_at": ""}]),
            {"undated.ipynb", "empty.ipynb"})

    def test_unreadable_date_is_honoured(self):
        for created in ("yesterday", 1234567890, "2026-13-45T00:00:00Z"):
            with self.subTest(created=created):
                self.assertEqual(self._issue_claims([
                    {"body": "[CLAIMED] paths: odd.ipynb", "created_at": created}]),
                    {"odd.ipynb"})

    def test_future_dated_claim_is_honoured(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: clock.ipynb", "created_at": self._at(-2)}]),
            {"clock.ipynb"})

    def test_naive_date_is_read_as_utc(self):
        stamp = (self.NOW - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%S")
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: naive.ipynb", "created_at": stamp}]), set())

    def test_window_of_zero_honours_every_claim(self):
        for window in (0, -1, None):
            with self.subTest(window=window):
                self.assertEqual(self._issue_claims([
                    {"body": "[CLAIMED] paths: forever.ipynb",
                     "created_at": self._at(97)}], max_age_days=window),
                    {"forever.ipynb"})

    def test_expired_collector_names_the_released_paths_only(self):
        released = set()
        self._issue_claims([
            {"body": "[CLAIMED] paths: gone.ipynb, alone.ipynb",
             "created_at": self._at(30)},
            {"body": "[CLAIMED] paths: gone.ipynb", "created_at": self._at(2)}],
            expired=released)
        self.assertEqual(released, {"alone.ipynb"})

    def _export(self, argv_extra, held=None):
        def fake_sh(cmd, cwd=None, check=True):
            line = " ".join(cmd)
            if "/pulls?" in line:
                return "[]"
            if "/comments?" in line:
                return json.dumps([
                    {"body": "[CLAIMED] paths: MyIA.AI.Notebooks/GenAI/old.ipynb",
                     "created_at": "2026-08-29T10:00:00Z"}])
            raise AssertionError("commande inattendue sous --print-conflicts: %s" % line)

        old_sh, old_argv = rvq.sh, sys.argv
        rvq.sh = fake_sh
        sys.argv = ["refresh-vibe-queue.py", "--print-conflicts", "--issue", "1"] + argv_extra
        buf = io.StringIO()
        patch = mock.patch.object(rvq, "open_prs", return_value=(held or {}, set()))
        try:
            with redirect_stdout(buf):
                patch.start()
                rvq.main()
        finally:
            patch.stop()
            rvq.sh, sys.argv = old_sh, old_argv
        return json.loads(buf.getvalue().strip())

    def test_print_conflicts_exports_only_the_claims_inside_the_window(self):
        self.assertNotIn("MyIA.AI.Notebooks/GenAI/old.ipynb",
                         self._export([])["claims"])

    def test_print_conflicts_window_zero_restores_the_previous_behaviour(self):
        self.assertIn("MyIA.AI.Notebooks/GenAI/old.ipynb",
                      self._export(["--claim-max-age-days", "0"])["claims"])

    def test_print_conflicts_names_the_paths_the_window_releases(self):
        """R2 : le chemin de diagnostic applique la fenetre — il doit le dire."""
        exported = self._export([])
        self.assertIn("MyIA.AI.Notebooks/GenAI/old.ipynb", exported["released"])
        self.assertNotIn("MyIA.AI.Notebooks/GenAI/old.ipynb", exported["claims"])

    def test_print_conflicts_does_not_promise_a_path_an_open_pr_still_holds(self):
        """R3 : un claim expire ne libere pas un chemin tenu par une PR."""
        exported = self._export([], held={"MyIA.AI.Notebooks/GenAI/old.ipynb": 42})
        self.assertIn("MyIA.AI.Notebooks/GenAI/old.ipynb", exported["released"])
        self.assertNotIn("MyIA.AI.Notebooks/GenAI/old.ipynb", exported["released_and_free"])

    def test_a_claim_renewed_by_an_edit_keeps_its_path(self):
        """R4 : un claim rafraichi garde `created_at` et perdrait son chemin."""
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: renewed.ipynb",
             "created_at": self._at(30), "updated_at": self._at(1)}]),
            {"renewed.ipynb"})

    def test_unreadable_updated_at_falls_back_to_created_at(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: odd.ipynb", "created_at": self._at(30),
             "updated_at": "yesterday"}]), set())

    def test_updated_at_older_than_created_at_is_ignored(self):
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: stale.ipynb", "created_at": self._at(30),
             "updated_at": self._at(40)}]), set())

    def test_a_claim_without_creation_date_stays_honoured(self):
        """Fail-closed : `created_at` illisible reste honore, meme rafraichi."""
        self.assertEqual(self._issue_claims([
            {"body": "[CLAIMED] paths: undated.ipynb", "updated_at": self._at(1)}]),
            {"undated.ipynb"})

    def _run_main(self, held=None):
        queue_dir = tempfile.mkdtemp()
        payload_dir = tempfile.mkdtemp()
        queue = os.path.join(queue_dir, "feeder-queue.json")
        with io.open(queue, "w", encoding="utf-8") as fh:
            fh.write('{"grains": []}')
        contract = {'scan': lambda _: {}, 'branch_prefix': 'wt/',
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}
        windows = []

        def fake_issue_claims(slug, issues, now=None,
                              max_age_days=rvq.CLAIM_MAX_AGE_DAYS, expired=None):
            windows.append(max_age_days)
            if expired is not None:
                expired.add("MyIA.AI.Notebooks/released.ipynb")
            return set()

        out = io.StringIO()
        try:
            with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', queue,
                                                '--issue', '1', '--dry-run',
                                                '--wt-root', os.path.join(queue_dir, 'wt')]), \
                 mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
                 mock.patch.object(rvq.tempfile, 'gettempdir', return_value=payload_dir), \
                 mock.patch.object(rvq, 'fresh_base', return_value='base'), \
                 mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
                 mock.patch.object(rvq, 'open_prs', return_value=(held or {}, set())), \
                 mock.patch.object(rvq, 'issue_claims', side_effect=fake_issue_claims), \
                 mock.patch.object(rvq, 'merged_branches', return_value=set()), \
                 mock.patch.object(rvq, 'plan', return_value=[]), \
                 redirect_stdout(out):
                rvq.main()
        finally:
            os.unlink(queue)
            os.rmdir(queue_dir)
            os.rmdir(payload_dir)
        return windows, out.getvalue()

    def test_main_passes_the_window_and_names_what_it_releases(self):
        windows, output = self._run_main()
        self.assertEqual(windows, [7.0])
        self.assertIn("non honorés : 1 chemin(s)", output)
        self.assertIn("de nouveau planifiables) : 1 chemin(s)", output)

    def test_main_does_not_promise_a_path_an_open_pr_still_holds(self):
        """R3 : le nombre affiche « de nouveau planifiables » exclut les chemins
        qu'une PR ouverte tient encore."""
        _windows, output = self._run_main(
            held={"MyIA.AI.Notebooks/released.ipynb": 42})
        self.assertIn("non honorés : 1 chemin(s)", output)
        self.assertIn("de nouveau planifiables) : 0 chemin(s)", output)


class TestMergedBranchesRest(unittest.TestCase):
    """Lot 7b (#4150) : merged_branches passe en REST — `state=merged`
    n'existe pas côté REST : state=closed + filtre merged_at. Une PR fermée
    NON mergée ne livre pas la branche (elle serait re-semee, #3755)."""

    def _fake(self, rows):
        def fake(cmd, cwd=None, check=True):
            self.assertIn("state=closed", cmd[-1])
            self.assertIn("head=jsboige:wt/g&per_page=100", cmd[-1])
            return json.dumps(rows)
        return fake

    def test_merged_at_present_delivers_branch(self):
        with mock.patch.object(rvq, "sh", self._fake(
                [{"number": 1, "merged_at": "2026-11-01T00:00:00Z", "head": {"ref": "wt/g"}}])):
            self.assertEqual(rvq.merged_branches("jsboige/CoursIA", ["wt/g"]),
                             {"wt/g"})

    def test_closed_not_merged_does_not_deliver(self):
        with mock.patch.object(rvq, "sh", self._fake(
                [{"number": 1, "merged_at": None, "head": {"ref": "wt/g"}}])):
            self.assertEqual(rvq.merged_branches("jsboige/CoursIA", ["wt/g"]),
                             set())

    def test_newer_closed_pr_does_not_hide_older_merge(self):
        with mock.patch.object(rvq, "sh", self._fake([
                {"number": 2, "merged_at": None, "head": {"ref": "wt/g"}},
                {"number": 1, "merged_at": "2026-10-01T00:00:00Z", "head": {"ref": "wt/g"}}])):
            self.assertEqual(rvq.merged_branches("jsboige/CoursIA", ["wt/g"]),
                             {"wt/g"})

    def test_empty_answer_is_warn_not_deliver(self):
        with mock.patch.object(rvq, "sh", self._fake([])):
            self.assertEqual(rvq.merged_branches("jsboige/CoursIA", ["wt/g"]),
                             set())

    def test_rows_of_another_branch_refuse_refresh(self):
        """GitHub ignores an unqualified head filter and returns every closed PR."""
        rows = [{"number": 9, "merged_at": "2026-12-01T00:00:00Z",
                 "head": {"ref": "fix/other"}}]
        with mock.patch.object(rvq, "sh", self._fake(rows)):
            with self.assertRaises(ValueError):
                rvq.merged_branches("jsboige/CoursIA", ["wt/g"])

    def test_unreadable_answer_refuses_refresh(self):
        with mock.patch.object(rvq, "sh", return_value="not json"):
            with self.assertRaises(ValueError):
                rvq.merged_branches("jsboige/CoursIA", ["wt/g"])
    def test_merge_on_a_later_page_delivers_branch(self):
        """100 PR fermées non mergées ne doivent pas masquer un merge ancien."""
        calls = []

        def pages(cmd, cwd=None, check=True):
            calls.append(cmd[-1])
            if "page=2" in cmd[-1]:
                return json.dumps([{"number": 1, "merged_at": "2026-10-01T00:00:00Z", "head": {"ref": "wt/g"}}])
            return json.dumps([
                {"number": i, "merged_at": None, "head": {"ref": "wt/g"}} for i in range(2, 102)])

        with mock.patch.object(rvq, "sh", pages):
            self.assertEqual(rvq.merged_branches("jsboige/CoursIA", ["wt/g"]),
                             {"wt/g"})
        self.assertEqual(len(calls), 2)
        self.assertIn("page=1", calls[0])
        self.assertIn("page=2", calls[1])

    def test_invalid_json_shape_refuses_refresh(self):
        for response in ('', '{}', '[null]', '[{}]'):
            with self.subTest(response=response), mock.patch.object(rvq, 'sh', return_value=response):
                with self.assertRaises(ValueError):
                    rvq.merged_branches('jsboige/CoursIA', ['wt/g'])

    def test_failed_second_page_refuses_partial_lookup(self):
        first = json.dumps([{"number": i, "merged_at": None, "head": {"ref": "wt/g"}} for i in range(100)])
        with mock.patch.object(rvq, 'sh', side_effect=[first, '']):
            with self.assertRaises(ValueError):
                rvq.merged_branches('jsboige/CoursIA', ['wt/g'])

    def test_failed_command_cannot_masquerade_as_empty_list(self):
        failure = mock.Mock(returncode=1, stdout='[]', stderr='lookup failed')
        with mock.patch.object(rvq.subprocess, 'run', return_value=failure):
            with self.assertRaises(SystemExit):
                rvq.merged_branches('jsboige/CoursIA', ['wt/g'])


class TestQueueBootstrap(unittest.TestCase):
    """Reject invalid queues without destroying the last preserved backup.

    Recovery requires reconciling stored reservations before rebuilding: an
    invalid queue cannot safely be interpreted as an empty queue.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "feeder-queue.json")

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def _write(self, text):
        with io.open(self.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def test_failed_worktree_list_does_not_create_or_checkout(self):
        failure = mock.Mock(returncode=1, stdout='', stderr='worktree list failed')
        with mock.patch.object(rvq.subprocess, 'run', return_value=failure) as run:
            with self.assertRaises(SystemExit):
                rvq.ensure_scan_wt('repo', 'base', os.path.join(self.dir, 'scan'))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ['git', '-C', 'repo', 'worktree', 'list'])
        self.assertEqual(os.listdir(self.dir), [])

    def test_absent_queue_fails_closed(self):
        with self.assertRaises(OSError):
            rvq.load_queue(self.path)

    def test_fresh_seat_without_queue_or_backup_starts_empty(self):
        self.assertEqual(rvq.load_or_bootstrap_queue(self.path), {"grains": []})
        self.assertEqual(os.listdir(self.dir), [])

    def test_absent_queue_beside_backup_refuses(self):
        backup = b'{"grains":[{"id":"reserved","branch":"wt/reserved"}]}'
        with open(self.path + ".bak", "wb") as fh:
            fh.write(backup)
        with self.assertRaises(FileNotFoundError):
            rvq.load_or_bootstrap_queue(self.path)
        with open(self.path + ".bak", "rb") as fh:
            self.assertEqual(fh.read(), backup)
        self.assertFalse(os.path.exists(self.path))

    def test_blank_queue_without_backup_still_refuses(self):
        for text in ('', '  \r\n', '{}'):
            with self.subTest(text=text):
                self._write(text)
                with self.assertRaises(ValueError):
                    rvq.load_or_bootstrap_queue(self.path)
                self.assertFalse(os.path.exists(self.path + ".bak"))

    def test_main_on_fresh_seat_reaches_the_scan(self):
        class Reached(Exception):
            pass
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path]), \
             mock.patch.object(rvq, 'fresh_base', side_effect=Reached) as fresh_base:
            with self.assertRaises(Reached):
                rvq.main()
            fresh_base.assert_called_once()
        self.assertEqual(os.listdir(self.dir), [])

    def test_main_on_fresh_seat_publishes_without_backup(self):
        contract = {'scan': lambda _: {'free.ipynb': ['x']}, 'branch_prefix': 'wt/',
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--issue', '1', '--wt-root', os.path.join(self.dir, 'wt')]), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()), \
             mock.patch.object(rvq, 'plan', return_value=[('x', {'free.ipynb': ['x']})]), \
             redirect_stdout(io.StringIO()):
            rvq.main()
        self.assertEqual(sorted(os.listdir(self.dir)), ['feeder-queue.json'])
        self.assertEqual(len(rvq.load_queue(self.path)['grains']), 1)

    def test_main_refuses_absent_queue_beside_backup_before_scan(self):
        backup = b'{"grains":[{"id":"reserved","branch":"wt/reserved"}]}'
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(backup)
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path]), \
             mock.patch.object(rvq, 'fresh_base') as fresh_base:
            with self.assertRaises(FileNotFoundError):
                rvq.main()
            fresh_base.assert_not_called()
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), backup)

    # -- Publication guards (#4946): the queue changes DURING the scan. --------

    RESERVED = b'{"grains":[{"id":"reserved","branch":"wt/reserved"}]}'

    def _main_with_scan_hook(self, during_scan):
        """Run main() on one free finding; `during_scan` fires inside the scan."""
        contract = {'scan': lambda _: {'free.ipynb': ['x']}, 'branch_prefix': 'wt/',
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}

        def planning(*_args, **_kwargs):
            during_scan()
            return [('x', {'free.ipynb': ['x']})]

        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--issue', '1', '--wt-root', os.path.join(self.dir, 'wt')]), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()), \
             mock.patch.object(rvq, 'plan', side_effect=planning), \
             redirect_stdout(out):
            rvq.main()
        return out.getvalue()

    def test_main_refuses_queue_loaded_then_vanished_without_backup(self):
        """A seat that published once has a queue and no .bak: losing the queue
        mid-scan must not pass for a fresh seat and drop its reservations."""
        with open(self.path, 'wb') as fh:
            fh.write(self.RESERVED)
        with self.assertRaisesRegex(FileNotFoundError, 'vanished during the scan'):
            self._main_with_scan_hook(lambda: os.remove(self.path))
        self.assertEqual(os.listdir(self.dir), [])

    def test_main_refuses_queue_vanished_beside_backup_at_publication(self):
        with open(self.path, 'wb') as fh:
            fh.write(self.RESERVED)
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(self.RESERVED)
        with self.assertRaises(FileNotFoundError):
            self._main_with_scan_hook(lambda: os.remove(self.path))
        self.assertFalse(os.path.exists(self.path))
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), self.RESERVED)

    def test_main_refuses_backup_appearing_beside_a_fresh_seat(self):
        """Fresh seat at load, then a .bak shows up mid-scan: another writer
        published -- the empty start is no longer safe."""
        def another_writer():
            with open(self.path + '.bak', 'wb') as fh:
                fh.write(self.RESERVED)
        with self.assertRaisesRegex(FileNotFoundError, 'beside its .bak'):
            self._main_with_scan_hook(another_writer)
        self.assertFalse(os.path.exists(self.path))

    def test_main_refuses_queue_turned_invalid_keeping_backup_bytes(self):
        with open(self.path, 'wb') as fh:
            fh.write(self.RESERVED)
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(self.RESERVED)
        for torn in ('', '{"grains":[', '{"grains":[null]}'):
            with self.subTest(torn=torn):
                def tear(text=torn):
                    self._write(text)
                with self.assertRaisesRegex(ValueError, 'became invalid'):
                    self._main_with_scan_hook(tear)
                with open(self.path + '.bak', 'rb') as fh:
                    self.assertEqual(fh.read(), self.RESERVED)
                with io.open(self.path, encoding='utf-8', newline='') as fh:
                    self.assertEqual(fh.read(), torn)
                self._write(self.RESERVED.decode('utf-8'))

    OTHER = b'{"grains":[{"id":"other","branch":"wt/other"}]}'

    def _another_writer_publishes(self):
        with open(self.path, 'wb') as fh:
            fh.write(self.OTHER)

    def test_main_refuses_queue_rewritten_during_scan_keeping_its_bytes(self):
        """The feeder consumes a grain mid-scan: republishing the loaded view
        would bring the grain back. Nothing is written, .bak included."""
        with open(self.path, 'wb') as fh:
            fh.write(self.RESERVED)
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(self.RESERVED)
        with self.assertRaisesRegex(ValueError, 'changed during the scan'):
            self._main_with_scan_hook(self._another_writer_publishes)
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), self.OTHER)
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), self.RESERVED)
        self.assertEqual(sorted(os.listdir(self.dir)),
                         ['feeder-queue.json', 'feeder-queue.json.bak'])

    def test_main_refuses_queue_created_during_scan_on_fresh_seat(self):
        with self.assertRaisesRegex(ValueError, 'changed during the scan'):
            self._main_with_scan_hook(self._another_writer_publishes)
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), self.OTHER)
        self.assertEqual(os.listdir(self.dir), ['feeder-queue.json'])

    def test_publication_message_names_the_backup_only_when_rotated(self):
        fresh = self._main_with_scan_hook(lambda: None)
        self.assertNotIn('precedent conserve en .bak', fresh)
        self.assertIn('siege neuf, aucun precedent', fresh)
        self.assertFalse(os.path.exists(self.path + '.bak'))
        rotated = self._main_with_scan_hook(lambda: None)
        self.assertIn('precedent conserve en .bak', rotated)
        self.assertTrue(os.path.exists(self.path + '.bak'))

    def test_invalid_queues_fail_closed_preserving_backup(self):
        backup = b'{"grains":[{"id":"reserved","branch":"wt/reserved"}]}'
        with open(self.path + ".bak", "wb") as fh:
            fh.write(backup)
        for text in ('', '  \r\n', '{"grains":[', '[1,2]', '{}',
                     '{"grains":[null]}', '{"grains":["invalid"]}'):
            with self.subTest(text=text):
                self._write(text)
                with self.assertRaises(ValueError):
                    rvq.load_queue(self.path)
                self.assertFalse(rvq.preserve_previous(self.path, text))
                with open(self.path + ".bak", "rb") as fh:
                    self.assertEqual(fh.read(), backup)

    def test_main_refuses_corrupt_queue_before_scan_and_preserves_backup(self):
        backup = b'{"grains":[{"id":"reserved","branch":"wt/reserved"}]}'
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(backup)
        self._write('{"grains":[')
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path]), \
             mock.patch.object(rvq, 'fresh_base') as fresh_base:
            with self.assertRaises(ValueError):
                rvq.main()
            fresh_base.assert_not_called()
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), backup)
        with io.open(self.path, encoding='utf-8') as fh:
            self.assertEqual(fh.read(), '{"grains":[')

    def test_main_rejects_unreadable_recovery_manifest_before_scan(self):
        self._write('{"grains":[]}')
        manifest = os.path.join(self.dir, 'quarantine.json')
        with open(manifest, 'w', encoding='utf-8') as fh:
            fh.write('{broken')
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--recovery-manifest', manifest, '--dry-run']), \
             mock.patch.object(rvq, 'fresh_base') as fresh_base:
            with self.assertRaises(ValueError):
                rvq.main()
            fresh_base.assert_not_called()

    def test_inspect_backup_never_scans_or_writes(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        with open(self.path + '.bak', 'w', encoding='utf-8') as fh:
            json.dump({'grains': [grain]}, fh)
        output = io.StringIO()
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--inspect-backup']), \
             mock.patch.object(rvq, 'fresh_base') as base, \
             mock.patch.object(rvq, 'ensure_scan_wt') as scan, \
             mock.patch.object(rvq, 'sh') as command, \
             mock.patch.object(rvq, 'publish_text') as publish, redirect_stdout(output):
            rvq.main()
            base.assert_not_called()
            scan.assert_not_called()
            command.assert_not_called()
            publish.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), {'grains': 1, 'paths': 1})
        self.assertFalse(os.path.exists(self.path))

    def test_simulated_backup_load_fails_closed_when_backup_invalid(self):
        self._write('')
        with open(self.path + '.bak', 'w', encoding='utf-8') as fh:
            fh.write('{broken')
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--simulate-backup', '--dry-run']), \
             mock.patch.object(rvq, 'fresh_base') as fresh_base:
            with self.assertRaises(ValueError):
                rvq.main()
            fresh_base.assert_not_called()

    def test_simulated_backup_reserves_targets_without_writing_queue(self):
        self._write('')
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- Folder/Held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        with open(self.path + '.bak', 'w', encoding='utf-8') as fh:
            json.dump({'grains': [grain]}, fh)
        contract = {'scan': lambda _: {'folder\\held.ipynb': ['x'], 'free.ipynb': ['y']}}
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--simulate-backup', '--dry-run', '--issue', '1']), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()) as merged, \
             mock.patch.object(rvq, 'keepable', return_value=([], [])) as keepable, \
             mock.patch.object(rvq, 'plan', return_value=[]) as plan, \
             mock.patch.object(rvq, 'publish_text') as publish:
            rvq.main()
            self.assertEqual(merged.call_args.args[1], {'wt/g1'})
            self.assertEqual(merged.call_count, 1)
            self.assertEqual(keepable.call_args.args[0]['grains'], [grain])
            self.assertEqual(plan.call_args.args[0], {'free.ipynb': ['y']})
            publish.assert_not_called()
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), b'')

    def test_recovery_manifest_cannot_be_used_for_publication(self):
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--recovery-manifest', 'missing.json']), \
             mock.patch.object(rvq, 'fresh_base') as fresh_base:
            with self.assertRaisesRegex(ValueError, 'dry-run only'):
                rvq.main()
            fresh_base.assert_not_called()

    def test_dry_run_main_excludes_reserved_targets_from_plan(self):
        self._write('{"grains":[]}')
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- Folder/Held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        manifest = os.path.join(self.dir, 'quarantine.json')
        rvq.create_recovery_manifest(manifest, {'grains': [grain]})
        contract = {'scan': lambda _: {'folder\\held.ipynb': ['x'], 'free.ipynb': ['y']}}
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--recovery-manifest', manifest, '--dry-run', '--issue', '1']), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()), \
             mock.patch.object(rvq, 'plan', return_value=[]) as plan, \
             mock.patch.object(rvq, 'publish_text') as publish:
            rvq.main()
            self.assertEqual(plan.call_args.args[0], {'free.ipynb': ['y']})
            publish.assert_not_called()

    def test_dry_run_main_passes_reserved_names_to_allocator(self):
        self._write('{"grains":[]}')
        grain = {'id': 'g1-x', 'branch': 'wt/g1-x', 'worktree': 'D:/vibe/g1-x',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1-x\nbranch: wt/g1-x\n'}
        manifest = os.path.join(self.dir, 'quarantine.json')
        rvq.create_recovery_manifest(manifest, {'grains': [grain]})
        contract = {'scan': lambda _: {'free.ipynb': ['x']}, 'branch_prefix': 'wt/',
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--recovery-manifest', manifest, '--dry-run', '--issue', '1']), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()), \
             mock.patch.object(rvq, 'plan', return_value=[('x', {'free.ipynb': ['x']})]), \
             mock.patch.object(rvq, 'available_grain_name', wraps=rvq.available_grain_name) as allocator, \
             mock.patch.object(rvq, 'publish_text') as publish:
            rvq.main()
            args = allocator.call_args.args
            self.assertIn('g1-x', args[4])
            self.assertIn('wt/g1-x', args[5])
            self.assertIn('D:/vibe/g1-x', args[6])
            publish.assert_not_called()

    def test_main_refuses_unreadable_claims_without_publishing(self):
        original = b'{"grains":[]}'
        backup = b'{"grains":[{"id":"reserved"}]}'
        with open(self.path, 'wb') as fh:
            fh.write(original)
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(backup)
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path]), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'sh', return_value=''), \
             mock.patch.object(rvq, 'publish_text') as publish:
            with self.assertRaises(ValueError):
                rvq.main()
            publish.assert_not_called()
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), original)
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), backup)

    def test_main_refuses_unreadable_merged_lookup_without_publishing(self):
        original = b'{"grains":[{"id":"g1","branch":"wt/g1"}]}'
        backup = b'{"grains":[{"id":"reserved"}]}'
        with open(self.path, 'wb') as fh:
            fh.write(original)
        with open(self.path + '.bak', 'wb') as fh:
            fh.write(backup)
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path]), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'sh', return_value=''), \
             mock.patch.object(rvq, 'publish_text') as publish:
            with self.assertRaises(ValueError):
                rvq.main()
            publish.assert_not_called()
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), original)
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), backup)

    def test_recovery_conflicts_cover_identity_and_windows_path_aliases(self):
        original = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                    'payload': 'targetPath:\n- Folder/Held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        manifest = rvq.recovery_reservations({'grains': [original]})
        def candidate(gid='g2', branch='wt/g2', worktree='D:/vibe/g2', target='Other.ipynb'):
            return {'id': gid, 'branch': branch, 'worktree': worktree,
                    'payload': 'targetPath:\n- %s\nworktree: %s\nbranch: %s\n' % (target, worktree, branch)}
        self.assertFalse(rvq.recovery_conflicts(candidate(), manifest))
        for grain in (candidate(gid='g1'), candidate(branch='wt/g1'),
                      candidate(worktree='d:\\VIBE\\g1'), candidate(target='folder\\held.ipynb')):
            with self.subTest(grain=grain):
                self.assertTrue(rvq.recovery_conflicts(grain, manifest))

    def test_reserved_targets_are_excluded_case_insensitively(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- Folder/Held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        manifest = rvq.recovery_reservations({'grains': [grain]})
        free = {'folder\\held.ipynb': ['x'], 'folder/free.ipynb': ['y']}
        self.assertEqual(rvq.exclude_recovery_targets(free, manifest),
                         {'folder/free.ipynb': ['y']})

    def test_reserved_worktree_alias_cannot_be_reissued(self):
        gid, branch, wt = rvq.available_grain_name(
            1, 'x', 'wt/', 'D:/vibe', set(), set(), {'d:\\VIBE\\g1-x'})
        self.assertEqual((gid, branch, wt), ('g1-x-2', 'wt/g1-x-2', 'D:/vibe/g1-x-2'))

    def test_recovery_manifest_round_trips_all_reservations(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        path = os.path.join(self.dir, 'quarantine.json')
        rvq.create_recovery_manifest(path, {'grains': [grain]})
        self.assertEqual(rvq.read_recovery_manifest(path), rvq.recovery_reservations({'grains': [grain]}))

    def test_recovery_manifest_reader_rejects_truncated_or_inconsistent_data(self):
        path = os.path.join(self.dir, 'quarantine.json')
        for data in ('', '{"version":1', '{"version":1,"grains":[],"paths":["missing"]}',
                     '{"version":2,"grains":[],"paths":[]}'):
            with self.subTest(data=data):
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(data)
                with self.assertRaises(ValueError):
                    rvq.read_recovery_manifest(path)

    def test_recovery_manifest_is_created_once_without_overwrite(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        path = os.path.join(self.dir, 'quarantine.json')
        rvq.create_recovery_manifest(path, {'grains': [grain]})
        with open(path, 'rb') as fh:
            before = fh.read()
        with self.assertRaises(FileExistsError):
            rvq.create_recovery_manifest(path, {'grains': [grain]})
        with open(path, 'rb') as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(json.loads(before)['paths'], ['held.ipynb'])

    def test_failed_manifest_publication_leaves_no_partial_final_file(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        path = os.path.join(self.dir, 'quarantine.json')
        with mock.patch.object(rvq.os, 'link', side_effect=OSError('publication failed')):
            with self.assertRaises(OSError):
                rvq.create_recovery_manifest(path, {'grains': [grain]})
        self.assertFalse(os.path.exists(path))
        self.assertFalse(any(name.endswith('.tmp') for name in os.listdir(self.dir)))

    def test_recovery_reserves_every_backup_grain_and_its_targets(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        manifest = rvq.recovery_reservations({'grains': [grain]})
        self.assertEqual(manifest['grains'], [grain])
        self.assertEqual(manifest['paths'], ['held.ipynb'])
        self.assertEqual(manifest['version'], 1)

    def test_recovery_rejects_payload_identity_mismatch(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1'}
        for worktree, branch in [('D:/vibe/other', 'wt/g1'),
                                 ('D:/vibe/g1', 'wt/other')]:
            payload = 'targetPath:\n- held.ipynb\nworktree: %s\nbranch: %s\n' % (worktree, branch)
            with self.subTest(worktree=worktree, branch=branch), self.assertRaises(ValueError):
                rvq.recovery_reservations({'grains': [{**grain, 'payload': payload}]})

    def test_recovery_refuses_unidentifiable_grain(self):
        valid = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        for field in ('id', 'branch', 'worktree', 'payload'):
            broken = dict(valid)
            broken[field] = ''
            with self.subTest(field=field), self.assertRaises(ValueError):
                rvq.recovery_reservations({'grains': [broken]})

    def test_recovery_rejects_targets_outside_repository(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1'}
        for target in ('../outside.ipynb', 'dir/../../outside.ipynb',
                       'D:/outside.ipynb', '/outside.ipynb', 'C:relative.ipynb'):
            payload = 'targetPath:\n- %s\nworktree: D:/vibe/g1\nbranch: wt/g1\n' % target
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'invalid target path'):
                rvq.recovery_reservations({'grains': [{**grain, 'payload': payload}]})

    def test_recovery_rejects_empty_target_alongside_valid_target(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\n- \nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        with self.assertRaisesRegex(ValueError, 'invalid target block'):
            rvq.recovery_reservations({'grains': [grain]})

    def test_recovery_rejects_duplicate_reservation_identities(self):
        first = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1',
                 'payload': 'targetPath:\n- held.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'}
        for gid, branch, worktree in [('g1', 'wt/g2', 'D:/vibe/g2'),
                                      ('g2', 'wt/g1', 'D:/vibe/g2'),
                                      ('g2', 'wt/g2', 'd:\\VIBE\\g1')]:
            second = {'id': gid, 'branch': branch, 'worktree': worktree,
                      'payload': 'targetPath:\n- other.ipynb\nworktree: %s\nbranch: %s\n' % (worktree, branch)}
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, 'Duplicate recovery'):
                rvq.recovery_reservations({'grains': [first, second]})

    def test_recovery_rejects_ambiguous_target_blocks(self):
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': 'D:/vibe/g1'}
        for payload in ('targetPath note:\n- fake.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n',
                        'worktree: D:/vibe/g1\nbranch: wt/g1\ntargetPath:\n- held.ipynb\n',
                        'targetPath:\n- held.ipynb\nother: surprise\nworktree: D:/vibe/g1\nbranch: wt/g1\n',
                        'targetPath:\n- held.ipynb\ntargetPath:\n- other.ipynb\nworktree: D:/vibe/g1\nbranch: wt/g1\n'):
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, 'target block'):
                rvq.recovery_reservations({'grains': [{**grain, 'payload': payload}]})

    def test_inflight_backup_target_is_excluded_from_new_candidates(self):
        grain = {"id": "reserved", "branch": "wt/reserved", "worktree": self.dir,
                 "payload": "targetPath:\n- held.ipynb\nworktree: x\n"}
        with open(self.path + '.bak', 'w', encoding='utf-8') as fh:
            json.dump({"grains": [grain]}, fh)
        old = rvq.load_queue(self.path + '.bak')
        with mock.patch.object(rvq, 'sh', side_effect=['1', '']):
            keep, _ = rvq.keepable(old, 'base', set())
        kept_paths = set().union(*(rvq.payload_paths(g) for g in keep))
        candidates = {'held.ipynb': ['finding'], 'free.ipynb': ['finding']}
        free = {p: f for p, f in candidates.items() if p not in kept_paths}
        self.assertEqual(keep, [grain])
        self.assertEqual(set(free), {'free.ipynb'})

    def test_simulated_backup_inflight_grain_stays_quarantined(self):
        self._write('')
        grain = {'id': 'g1', 'branch': 'wt/g1', 'worktree': self.dir,
                 'payload': 'targetPath:\n- held.ipynb\nworktree: %s\nbranch: wt/g1\n' % self.dir}
        with open(self.path + '.bak', 'w', encoding='utf-8') as fh:
            json.dump({'grains': [grain]}, fh)
        contract = {'scan': lambda _: {'held.ipynb': ['x']}}
        output = io.StringIO()
        with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', self.path,
                                            '--simulate-backup', '--dry-run', '--issue', '1']), \
             mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
             mock.patch.object(rvq, 'fresh_base', return_value='base'), \
             mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
             mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
             mock.patch.object(rvq, 'issue_claims', return_value=set()), \
             mock.patch.object(rvq, 'merged_branches', return_value=set()), \
             mock.patch.object(rvq, 'sh', side_effect=['1', '']), \
             mock.patch.object(rvq, 'publish_text') as publish, redirect_stdout(output):
            rvq.main()
            publish.assert_not_called()
        self.assertIn('aucun finding libre', output.getvalue())
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), b'')

    def test_unreadable_worktree_is_not_classified_as_empty(self):
        # The invariant is "unreadable is never empty": such a grain must not be
        # dropped as delivered. It used to raise ValueError, which took the whole
        # reseed down with it (measured 03/12: one grain on a rewritten base
        # meant no queue at all). Keeping the grain preserves the invariant and
        # lets the other 54 grains through.
        grain = {"id": "reserved", "branch": "wt/reserved", "worktree": self.dir}
        with mock.patch.object(rvq, 'sh', side_effect=['', '']):
            keep, dropped = rvq.keepable({"grains": [grain]}, 'base', {'wt/reserved'})
        self.assertEqual(keep, [grain])
        self.assertEqual(dropped, [])

    def test_failed_git_status_cannot_release_a_reservation(self):
        grain = {"id": "reserved", "branch": "wt/reserved", "worktree": self.dir}
        success = mock.Mock(returncode=0, stdout='0\n', stderr='')
        failure = mock.Mock(returncode=1, stdout='', stderr='git status failed')
        with mock.patch.object(rvq.subprocess, 'run', side_effect=[success, failure]):
            with self.assertRaises(SystemExit):
                rvq.keepable({"grains": [grain]}, 'base', {'wt/reserved'})

    # --- cibles toutes tenues : un grain en vol que le relais refusera (03/12) ---
    # Mesure : 7 des 20 grains de la file etaient dans cet etat (24 cibles
    # tenues, 9 epinglees, 4 jumelées). Le relais livre depuis SON arbre, donc
    # l'arbre du grain reste en avance pour toujours et keepable() le
    # re-dispatchait a chaque tick pour zero PR possible.

    @staticmethod
    def _inflight_grain(targets, gid='g-held'):
        listing = '\n'.join('- %s' % t for t in targets)
        return {'id': gid, 'branch': 'wt/%s' % gid, 'worktree': 'D:/vibe/%s' % gid,
                'payload': 'targetPath:\n%s\nworktree: D:/vibe/%s\nbranch: wt/%s\n'
                           % (listing, gid, gid)}

    def test_grain_whose_targets_are_all_held_leaves_the_queue(self):
        grain = self._inflight_grain(['a/one.ipynb', 'a/two.ipynb'])
        held = {'a/one.ipynb': 30001, 'a/two.ipynb': 30002}
        with mock.patch.object(rvq, 'sh', side_effect=['1', '']), \
             mock.patch.object(rvq.os.path, 'isdir', return_value=True):
            keep, dropped = rvq.keepable({'grains': [grain]}, 'base', set(), held)
        self.assertEqual((keep, dropped), ([], ['g-held']))

    def test_partially_held_grain_stays(self):
        grain = self._inflight_grain(['a/one.ipynb', 'a/two.ipynb'])
        with mock.patch.object(rvq, 'sh', side_effect=['1', '']), \
             mock.patch.object(rvq.os.path, 'isdir', return_value=True):
            keep, dropped = rvq.keepable({'grains': [grain]}, 'base', set(),
                                         {'a/one.ipynb': 30001})
        self.assertEqual((keep, dropped), ([grain], []))

    def test_grain_without_targets_is_not_dropped_by_held(self):
        grain = {'id': 'g-blind', 'branch': 'wt/g-blind', 'worktree': 'D:/vibe/g-blind'}
        with mock.patch.object(rvq, 'sh', side_effect=['1', '']), \
             mock.patch.object(rvq.os.path, 'isdir', return_value=True):
            keep, dropped = rvq.keepable({'grains': [grain]}, 'base', set(),
                                         {'a/one.ipynb': 30001})
        self.assertEqual((keep, dropped), ([grain], []))

    def test_held_absent_keeps_the_previous_behaviour(self):
        grain = self._inflight_grain(['a/one.ipynb'])
        with mock.patch.object(rvq, 'sh', side_effect=['1', '']), \
             mock.patch.object(rvq.os.path, 'isdir', return_value=True):
            keep, dropped = rvq.keepable({'grains': [grain]}, 'base', set())
        self.assertEqual((keep, dropped), ([grain], []))

    def test_valid_queue_is_returned_unchanged(self):
        payload = {"_comment": "x", "grains": [{"id": "g1"}]}
        self._write(json.dumps(payload))
        self.assertEqual(rvq.load_queue(self.path), payload)

    def test_blank_previous_never_erases_a_good_backup(self):
        """A 0-byte queue must not rotate nothing over the last known-good .bak."""
        with io.open(self.path + ".bak", "w", encoding="utf-8", newline="\n") as fh:
            fh.write("KEEP-ME")
        self.assertFalse(rvq.preserve_previous(self.path, ""))
        with io.open(self.path + ".bak", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "KEEP-ME")

    def test_non_blank_previous_rotates_into_bak(self):
        self._write("OLD")
        self.assertTrue(rvq.preserve_previous(self.path, '{"grains":[]}'))
        with io.open(self.path + ".bak", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), '{"grains":[]}')

    def test_rotation_preserves_crlf_and_utf8_bytes(self):
        original = '{\r\n  "_comment": "réservé",\r\n  "grains": []\r\n}\r\n'.encode('utf-8')
        with open(self.path, 'wb') as fh:
            fh.write(original)
        with io.open(self.path, encoding='utf-8', newline='') as fh:
            previous = fh.read()
        self.assertTrue(rvq.preserve_previous(self.path, previous))
        with open(self.path + '.bak', 'rb') as fh:
            self.assertEqual(fh.read(), original)

    def test_publish_text_leaves_no_temporary_behind(self):
        rvq.publish_text(self.path, "NEW")
        with io.open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "NEW")
        self.assertEqual(sorted(os.listdir(self.dir)), ["feeder-queue.json"])

    def test_publish_text_replaces_atomically_not_truncating(self):
        self._write("OLD")
        rvq.publish_text(self.path, "NEW")
        self.assertEqual(sorted(os.listdir(self.dir)), ["feeder-queue.json"])
        with io.open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "NEW")


class TestDispatchedPaths(unittest.TestCase):
    """A dispatched grain has left the queue but has no PR yet (#4946, 30/11).

    Its files were in no conflict set, so a refresh re-planned them while Vibe
    was still working them. The payload the feeder writes at dispatch is the
    reservation.
    """

    NOW = 1_800_000_000.0

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def _payload(self, gid, targets, age_hours=1.0, raw=None):
        path = os.path.join(self.dir, "vibe-feeder-payload-%s.json" % gid)
        content = ("Grain %s\ntargetPath:\n%s\nworktree: D:/vibe/%s\nbranch: wt/vibe-%s\n"
                   "- recipe bullet, not a target\n"
                   % (gid, "\n".join("- %s" % t for t in targets), gid, gid))
        with io.open(path, "w", encoding="utf-8") as fh:
            fh.write(raw if raw is not None else
                     json.dumps({"timestamp": "t", "author": "a", "content": content}))
        stamp = self.NOW - age_hours * 3600
        os.utime(path, (stamp, stamp))

    def test_recent_dispatch_reserves_its_targets(self):
        self._payload("g41-ml-8", ["a.ipynb", "b.ipynb"])
        paths, ids = rvq.dispatched_paths({"grains": []}, self.dir, now=self.NOW)
        self.assertEqual(paths, {"a.ipynb", "b.ipynb"})
        self.assertEqual(ids, ["g41-ml-8"])

    def test_dispatch_older_than_the_window_is_released(self):
        self._payload("g1-old", ["old.ipynb"], age_hours=rvq.DISPATCH_WINDOW_HOURS + 1)
        self.assertEqual(rvq.dispatched_paths({"grains": []}, self.dir, now=self.NOW),
                         (set(), []))

    def test_grain_back_in_the_queue_does_not_reserve_its_own_files(self):
        self._payload("g37-ml-4", ["requeued.ipynb"])
        queue = {"grains": [{"id": "g37-ml-4"}]}
        self.assertEqual(rvq.dispatched_paths(queue, self.dir, now=self.NOW), (set(), []))

    def test_unreadable_payload_and_foreign_files_are_skipped(self):
        self._payload("g9-broken", [], raw="{not json")
        with io.open(os.path.join(self.dir, "other.json"), "w", encoding="utf-8") as fh:
            fh.write('{"content": "targetPath:\\n- foreign.ipynb\\n"}')
        self._payload("g2-ok", ["ok.ipynb"])
        self.assertEqual(rvq.dispatched_paths({"grains": []}, self.dir, now=self.NOW),
                         ({"ok.ipynb"}, ["g2-ok"]))

    def test_absent_payload_dir_reserves_nothing(self):
        missing = os.path.join(self.dir, "absent")
        self.assertEqual(rvq.dispatched_paths({"grains": []}, missing, now=self.NOW),
                         (set(), []))

    def test_main_does_not_replan_a_dispatched_notebook(self):
        queue_dir = tempfile.mkdtemp()
        queue = os.path.join(queue_dir, "feeder-queue.json")
        with io.open(queue, "w", encoding="utf-8") as fh:
            fh.write('{"grains": []}')
        self._payload("g42-ml-9", ["sent.ipynb"], age_hours=0.1)
        os.utime(os.path.join(self.dir, "vibe-feeder-payload-g42-ml-9.json"), None)
        contract = {'scan': lambda _: {'sent.ipynb': ['x'], 'free.ipynb': ['x']},
                    'branch_prefix': 'wt/',
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}
        planned = []

        def planning(free, *_args, **_kwargs):
            planned.append(set(free))
            return []

        try:
            with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', queue,
                                                '--issue', '1', '--dry-run',
                                                '--wt-root', os.path.join(queue_dir, 'wt')]), \
                 mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
                 mock.patch.object(rvq.tempfile, 'gettempdir', return_value=self.dir), \
                 mock.patch.object(rvq, 'fresh_base', return_value='base'), \
                 mock.patch.object(rvq, 'ensure_scan_wt', return_value='scan'), \
                 mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
                 mock.patch.object(rvq, 'issue_claims', return_value=set()), \
                 mock.patch.object(rvq, 'merged_branches', return_value=set()), \
                 mock.patch.object(rvq, 'plan', side_effect=planning), \
                 redirect_stdout(io.StringIO()) as out:
                rvq.main()
        finally:
            os.unlink(queue)
            os.rmdir(queue_dir)
        self.assertEqual(planned, [{'free.ipynb'}])
        self.assertIn('g42-ml-9', out.getvalue())


class KeepableWorktreeProbe(unittest.TestCase):
    """An unresolvable base must not abort the reseed (measured 03/12).

    Four in-flight grains carried a base commit that no longer exists in the
    shared repo (origin/main rewritten): `rev-list <base>..HEAD` exits non-zero
    and, before the fallback, the whole reseed died with "Invalid revision
    range" — no queue, no supply. The probe now measures against origin/main
    and, when even that is unreadable, keeps the grain.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        os.rmdir(self.dir)

    def _grain(self):
        return {"id": "g1-x", "worktree": self.dir, "branch": "wt/vibe-g1-x"}

    def test_unreachable_base_falls_back_to_origin_main(self):
        refs = []

        def fake_sh(cmd, cwd=None, check=True):
            if "rev-list" in cmd:
                ref = cmd[-1].split("..")[0]
                refs.append(ref)
                return "" if ref == "deadbeef" else "1\n"
            return ""

        with mock.patch.object(rvq, "sh", fake_sh):
            keep, dropped = rvq.keepable({"grains": [self._grain()]}, "deadbeef", set())

        self.assertEqual([g["id"] for g in keep], ["g1-x"])
        self.assertEqual(refs, ["deadbeef", "origin/main"])

    def test_unreadable_worktree_keeps_the_grain_instead_of_raising(self):
        def fake_sh(cmd, cwd=None, check=True):
            return ""

        with mock.patch.object(rvq, "sh", fake_sh):
            keep, dropped = rvq.keepable({"grains": [self._grain()]}, "base", set())

        self.assertEqual([g["id"] for g in keep], ["g1-x"])
        self.assertEqual(dropped, [])

    def test_delivered_clean_worktree_is_still_dropped(self):
        def fake_sh(cmd, cwd=None, check=True):
            return "0\n" if "rev-list" in cmd else ""

        with mock.patch.object(rvq, "sh", fake_sh):
            keep, dropped = rvq.keepable({"grains": [self._grain()]}, "base",
                                         {"wt/vibe-g1-x"})

        self.assertEqual(keep, [])
        self.assertEqual(dropped, ["g1-x"])


# Spec reelle (CRLF du checkout Windows, imbrication `measures[].sides.<lang>`).
PINNED_SPEC = (
    '- name: "Metajeux-05 Temoins Impossibilite"\r\n'
    '  family: "GameTheory (Metajeux)"\r\n'
    '  python: MyIA.AI.Notebooks/GameTheory/Metajeux/Metajeux-05-Temoins-Impossibilite-Python.ipynb\r\n'
    '  csharp: MyIA.AI.Notebooks/GameTheory/Metajeux/Metajeux-05-Temoins-Impossibilite-CSharp.ipynb\r\n'
    '  rust: MyIA.AI.Notebooks/GameTheory/Metajeux/Metajeux-05-Temoins-Impossibilite-Rust.ipynb\r\n'
    '  measures:\r\n'
    '    - id: permutaedre_ordres_stricts\r\n'
    '      sides:\r\n'
    '        python:\r\n'
    '          cell: 2\r\n'
    '        rust:\r\n'
    '          cell: 2\r\n'
)
PINNED = {'MyIA.AI.Notebooks/GameTheory/Metajeux/Metajeux-05-Temoins-Impossibilite-%s.ipynb' % side
          for side in ('Python', 'CSharp', 'Rust')}
PINNED_PY = 'MyIA.AI.Notebooks/GameTheory/Metajeux/Metajeux-05-Temoins-Impossibilite-Python.ipynb'


class TestUnderivableTargets(unittest.TestCase):
    """Cibles qu'AUCUN grain ne peut livrer : carnet epingle par une spec
    rust_conformance (un insert de cellule decale les indices epingles) et
    traduction `_en` derivee (garde #10332). Mesure 03/12 : g42/g44 Metajeux-05
    (31 -> 41 cellules) et g30 Complexity-03f (24 -> 26) ont chacun consomme un
    run Vibe pour zero PR possible — le relais refuse (`pinned_spec`)."""

    @staticmethod
    def _registry(root, files):
        d = os.path.join(root, 'scripts', 'notebook_tools', 'rust_conformance.d')
        os.makedirs(d)
        for name, text in files.items():
            with io.open(os.path.join(d, name), 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)

    def test_registry_yields_the_three_twins_not_the_measure_sides(self):
        with tempfile.TemporaryDirectory() as root:
            self._registry(root, {'metajeux-05.yaml': PINNED_SPEC, 'notes.md': 'hors registre'})
            self.assertEqual(rvq.pinned_notebooks(root), PINNED)

    def test_missing_registry_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                rvq.pinned_notebooks(root)

    def test_registry_without_a_pinned_notebook_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            self._registry(root, {'empty.yaml': '- name: "sans jumeaux"\n  measures: []\n'})
            with self.assertRaises(ValueError):
                rvq.pinned_notebooks(root)

    def test_density_contract_drops_pinned_and_derived_keeps_the_rest(self):
        free = {'pinned.ipynb': ['x'], 'MyIA_en.ipynb': ['x'], 'free.ipynb': ['x']}
        self.assertEqual(rvq.subtract_underivable(free, {'cell_inserts': True}, {'pinned.ipynb'}),
                         {'free.ipynb': ['x']})
        # l'entree n'est pas mutee
        self.assertEqual(len(free), 3)

    def test_in_place_contract_keeps_pinned_and_drops_derived(self):
        free = {'pinned.ipynb': ['x'], 'MyIA_en.ipynb': ['x']}
        self.assertEqual(rvq.subtract_underivable(free, {}, {'pinned.ipynb'}),
                         {'pinned.ipynb': ['x']})

    def test_only_the_density_contract_inserts_cells(self):
        self.assertEqual([i for i, c in rvq.CONTRACTS.items() if c.get('cell_inserts')], [13410])

    def test_main_subtracts_before_planning(self):
        derived = 'MyIA.AI.Notebooks/GenAI/CaseStudies/Recipe-Maker/receipe_maker_en.ipynb'
        free = 'MyIA.AI.Notebooks/GenAI/CaseStudies/Recipe-Maker/receipe_maker.ipynb'
        contract = {'scan': lambda _: {PINNED_PY: ['x'], derived: ['x'], free: ['x']},
                    'branch_prefix': 'wt/vibe-', 'cell_inserts': True,
                    'payload': 'targetPath:\n{targets}\nworktree: {worktree}\nbranch: {branch}\n'}
        planned = []

        def planning(free_, *_args, **_kwargs):
            planned.append(set(free_))
            return []

        with tempfile.TemporaryDirectory() as payload_dir, \
                tempfile.TemporaryDirectory() as queue_dir, \
                tempfile.TemporaryDirectory() as scan_wt:
            queue = os.path.join(queue_dir, 'feeder-queue.json')
            with io.open(queue, 'w', encoding='utf-8') as fh:
                fh.write('{"grains": []}')
            self._registry(scan_wt, {'metajeux-05.yaml': PINNED_SPEC})
            with mock.patch.object(sys, 'argv', ['refresh-vibe-queue', '--queue', queue,
                                                '--issue', '1', '--dry-run',
                                                '--wt-root', os.path.join(queue_dir, 'wt')]), \
                 mock.patch.object(rvq, 'CONTRACTS', {1: contract}), \
                 mock.patch.object(rvq.tempfile, 'gettempdir', return_value=payload_dir), \
                 mock.patch.object(rvq, 'fresh_base', return_value='base'), \
                 mock.patch.object(rvq, 'ensure_scan_wt', return_value=scan_wt), \
                 mock.patch.object(rvq, 'open_prs', return_value=({}, set())), \
                 mock.patch.object(rvq, 'issue_claims', return_value=set()), \
                 mock.patch.object(rvq, 'merged_branches', return_value=set()), \
                 mock.patch.object(rvq, 'plan', side_effect=planning), \
                 redirect_stdout(io.StringIO()) as out:
                rvq.main()
        self.assertEqual(planned, [{free}])
        self.assertIn('cibles non livrables soustraites: 2 fichier(s)', out.getvalue())


LONG = "resultat d'une demonstration, " * 5


def code(cid, source="run()", text=LONG, **output):
    out = output or {"output_type": "stream", "text": [text]}
    return {"cell_type": "code", "id": cid, "source": [source], "outputs": [out]}


def markdown(source):
    return {"cell_type": "markdown", "source": [source]}


class TestUncoveredOutputs(unittest.TestCase):
    """#13410 (25/12) : 31 des 55 grains en file n'avaient aucune sortie a lire ;
    le worker y reecrivait des lectures existantes et perdait leurs chiffres."""

    def uncovered(self, *cells):
        return rvq.uncovered_outputs({"cells": list(cells)})

    def test_output_followed_by_a_section_or_nothing_has_no_reading(self):
        self.assertEqual(self.uncovered(code("a"), markdown("## Section"), code("b")), ["a", "b"])

    def test_markdown_right_after_is_a_reading(self):
        self.assertEqual(self.uncovered(code("a"), markdown("**Lecture** : ..."),
                                        code("b"), markdown("### Ce que montre la table")), [])

    def test_exercises_are_never_listed(self):
        self.assertEqual(self.uncovered(
            code("a", source="# Exercice 1 -- a completer"), markdown("## S"),
            code("b", source="-- Exercice 3 : le lemme"), markdown("## S"),
            markdown("### Exercice 2 — dispersion"), code("c"), markdown("## S"),
            code("d"), markdown("### Exercice 4")), ["d"])

    def test_environment_timing_setup_and_errors_are_not_listed(self):
        self.assertEqual(self.uncovered(
            code("env", text=".NET 10.0.15 -- bibliotheque standard seule, aucun paquet NuGet, aucun reseau"),
            markdown("## S"),
            code("time", text="Sweep termine : 640/640 simulations (32 graines) en 5.1 s (0.01 s/sim, ~0.1 min)"),
            markdown("## S"),
            code("setup", text="Helper charge"), markdown("## S"),
            code("err", output_type="error", ename="E", evalue=LONG, traceback=[])), [])

    def test_a_section_that_discusses_the_output_is_its_reading(self):
        """25/12, essai g62 : « ## 4. Confronter ... » citait deja les
        coefficients et le grain a ecrit un doublon."""
        ols = "OLS bien specifie : T = +0.111 | V = +0.481 | T x V = +2.959 " + LONG
        self.assertEqual(self.uncovered(
            code("nums", text=ols),
            markdown("## 4. Confronter\n\nLa regression donne +0,111 puis +2,959."),
            code("ref", output_type="display_data", data={"image/png": "xx"}),
            markdown("## 7. Acte 1\n\nLe tableau et les barres racontent la même chose."),
            code("one", text=ols), markdown("## 5. Suite\n\nOn repart de 0,111 seul."),
            code("ex", text=ols), markdown("## Exercice 2 — la sortie +0,111 et +2,959")),
            ["one", "ex"])

    def test_setup_cells_and_progress_bars_are_not_listed(self):
        self.assertEqual(self.uncovered(
            code("imp", source="import dio\nprint(dio.A)",
                 text="organe charge depuis : Causalite\n  force_fort=1.0, force_faible=0.05, seuil_F_Staiger_Stock=10.0\n"),
            markdown("## S"),
            {"cell_type": "code", "id": "fit", "source": ["scm = fit(d)"], "outputs": [
                # les morceaux stderr commencent par \r et se colleraient a stdout
                {"output_type": "stream", "name": "stderr",
                 "text": ["\rFitting node Y: 100%|##########| 3/3 [00:00<00:00, 117it/s]"]},
                {"output_type": "stream", "name": "stdout",
                 "text": ["SCM inversible fitte (0.03s) :\n  V ~ distribution empirique | T ~ lineaire"
                          " + bruit | Y ~ polynomial deg 2 + bruit\n"]}]},
            markdown("## S"),
            code("ready", text="Estimateurs prets : moyenne, ecart-type, covariance, correlation,"
                               " moindres carres, 2SLS partitionne."),
            markdown("## S"),
            code("lean", source="-- preambule\nimport Utility.Basic\nopen Utility",
                 text="import Utility.Basic / open Utility -- echo du REPL, " * 4),
            markdown("## S"),
            code("loaded", text="organe charge depuis : Causalite\n  DAG vrai : [('C', 'X'), ('X', 'M'), ('M', 'Y')]\n"
                                "  alpha PC par defaut : 0.05 | seuil : 0.1\n"),
            markdown("## S")), [])

    def test_decor_does_not_hide_the_next_section(self):
        """#5770, releve du 25/12 : un filet en tete de cellule valait lecture."""
        for opening in ("---", "***", "* * *", "<!-- note -->", "<!--\nnote\n-->",
                        "![f](f.png)", "<img src=f.png>", '<a id="s2"></a>'):
            self.assertEqual(self.uncovered(code("a"), markdown(opening + "\n\n## Section")),
                             ["a"], opening)
            self.assertEqual(self.uncovered(code("a"), markdown(opening)), ["a"], opening)
            self.assertEqual(self.uncovered(code("a"), markdown(opening + "\n\n**Lecture** : ...")),
                             [], opening)
        self.assertEqual(self.uncovered(code("a"), markdown("***Lecture*** : ...")), [])

    def test_a_figure_needs_a_reading_even_without_text(self):
        self.assertEqual(self.uncovered(
            code("fig", output_type="display_data", data={"image/png": "xx"})), ["fig"])

    def test_only_the_last_of_a_run_of_code_cells(self):
        self.assertEqual(self.uncovered(code("a"), code("b"), markdown("## S")), ["b"])

    def test_stock_keeps_floor_notebooks_and_outputs_to_read(self):
        with tempfile.TemporaryDirectory() as wt:
            os.makedirs(os.path.join(wt, "scripts", "notebook_tools"))
            io.open(os.path.join(wt, "scripts", "notebook_tools", "pedagogy_density.py"), "w").close()
            os.makedirs(os.path.join(wt, "MyIA.AI.Notebooks", "Probas"))
            for name, cells in (("gap", [code("x1"), markdown("## S"), code("x2")]),
                                ("read", [code("y1"), markdown("lecture")]),
                                ("done", [code("z1"), markdown("lecture")])):
                with io.open(os.path.join(wt, "MyIA.AI.Notebooks", "Probas", name + ".ipynb"),
                             "w", encoding="utf-8") as fh:
                    json.dump({"cells": cells}, fh)
            entry = lambda n, d: {"path": "MyIA.AI.Notebooks/Probas/%s.ipynb" % n,
                                  "density": d, "code_cells": 2}
            # « read » est sous le plancher sans sortie a lire, « gap » au-dessus
            # avec deux sorties a lire, « done » au-dessus et complet
            report = {"below_threshold": [entry("read", 900)],
                      "ok": [entry("gap", 2400), entry("done", 2400)]}
            with mock.patch.object(rvq, "sh", return_value=json.dumps(report)), \
                 redirect_stdout(io.StringIO()) as out:
                found = rvq.scan_pedagogy_density(wt)
        self.assertEqual(sorted(found), ["MyIA.AI.Notebooks/Probas/gap.ipynb",
                                         "MyIA.AI.Notebooks/Probas/read.ipynb"])
        self.assertIn("3 carnets juges, 1 sous le plancher, 2 retenus", out.getvalue())
        read = found.pop("MyIA.AI.Notebooks/Probas/read.ipynb")
        self.assertTrue(read[0].startswith(rvq.FLOOR_MARK))
        self.assertFalse(found["MyIA.AI.Notebooks/Probas/gap.ipynb"][0].startswith(rvq.FLOOR_MARK))
        self.assertEqual(rvq.uncovered_lines(found), "* gap.ipynb : x1, x2")
        payload = rvq.CONTRACTS[13410]["payload"].format(
            gid="g1", base="b", targets="- MyIA.AI.Notebooks/Probas/gap.ipynb",
            worktree="wt", branch="br", cells=rvq.uncovered_lines(found))
        self.assertIn("* gap.ipynb : x1, x2", payload)
        # la liste des cellules n'est pas lue comme une cible
        self.assertEqual(rvq.payload_paths({"payload": payload}),
                         {"MyIA.AI.Notebooks/Probas/gap.ipynb"})


class TestFloorGrains(unittest.TestCase):
    """#13410 (25/12) : la file visait les sorties sans lecture de carnets deja
    au-dessus du plancher et ignorait les carnets sous le plancher dont chaque
    sortie a une lecture courte."""

    @staticmethod
    def finding(ids="", floor=True):
        return [(rvq.FLOOR_MARK if floor else "")
                + "density=800/1200 cellules=9 sans-lecture=" + ids]

    def test_pinned_floor_notebook_stays_for_an_in_place_rewrite(self):
        free = {"pinned.ipynb": self.finding(), "other.ipynb": self.finding("a", floor=False)}
        self.assertEqual(list(rvq.subtract_underivable(
            free, {"cell_inserts": True}, {"pinned.ipynb", "other.ipynb"})), ["pinned.ipynb"])

    def test_each_floor_notebook_gets_its_own_gesture(self):
        lines = rvq.floor_lines({"d/add.ipynb": self.finding("a,b"),
                                 "d/pinned.ipynb": self.finding("c"),
                                 "d/read.ipynb": self.finding()}, {"d/pinned.ipynb"}).split("\n")
        self.assertEqual(lines[0], "* add.ipynb : reecriture, et une lecture a ajouter apres : a, b")
        self.assertIn("pinned.ipynb : reecriture seule, AUCUNE cellule ajoutee", lines[1])
        self.assertNotIn(" c", lines[1].split("ajoutee")[1])
        self.assertEqual(lines[2], "* read.ipynb : reecriture seule, aucune cellule ajoutee")

    def test_floor_grains_lead_the_queue_in_dispatch_order(self):
        base = "MyIA.AI.Notebooks/"
        stock = {base + "Probas/Causalite/gap.ipynb": self.finding("x1", floor=False),
                 base + "GameTheory/low.ipynb": self.finding(),
                 base + "ML/ApprentissageParRenforcement/low.ipynb": self.finding(),
                 base + "Probas/Fondations/low-a.ipynb": self.finding(),
                 base + "Probas/Fondations/low-b.ipynb": self.finding()}
        contract = dict(rvq.CONTRACTS[13410], scan=lambda _: stock, cell_inserts=False)
        with tempfile.TemporaryDirectory() as payload_dir, \
                tempfile.TemporaryDirectory() as queue_dir:
            queue = os.path.join(queue_dir, "feeder-queue.json")
            with io.open(queue, "w", encoding="utf-8") as fh:
                fh.write('{"grains": []}')
            with mock.patch.object(sys, "argv", ["refresh-vibe-queue", "--queue", queue,
                                                 "--issue", "13410",
                                                 "--wt-root", os.path.join(queue_dir, "wt")]), \
                 mock.patch.object(rvq, "CONTRACTS", {13410: contract}), \
                 mock.patch.object(rvq.tempfile, "gettempdir", return_value=payload_dir), \
                 mock.patch.object(rvq, "fresh_base", return_value="base"), \
                 mock.patch.object(rvq, "ensure_scan_wt", return_value=queue_dir), \
                 mock.patch.object(rvq, "open_prs", return_value=({}, set())), \
                 mock.patch.object(rvq, "issue_claims", return_value=set()), \
                 mock.patch.object(rvq, "merged_branches", return_value=set()), \
                 redirect_stdout(io.StringIO()):
                rvq.main()
            with io.open(queue, encoding="utf-8") as fh:
                grains = json.load(fh)["grains"]
        targets = [sorted(rvq.payload_paths(g)) for g in grains]
        # Probas/Causalite/gap is above the floor: no grain, it cannot be delivered
        self.assertEqual(targets, [[base + "Probas/Fondations/low-a.ipynb"],
                                   [base + "Probas/Fondations/low-b.ipynb"],
                                   [base + "ML/ApprentissageParRenforcement/low.ipynb"],
                                   [base + "GameTheory/low.ipynb"]])
        self.assertEqual([bool(g.get("plancher")) for g in grains], [True] * 4)
        self.assertIn("reecrire les lectures", grains[0]["payload"])


if __name__ == "__main__":
    unittest.main()

