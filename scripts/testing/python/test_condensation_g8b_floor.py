#!/usr/bin/env python3
"""test_condensation_g8b_floor.py — the #4434 G8b Summary-floor port.

floor.py claims to be a byte-exact copy of the production floor
(truncateWithOmissionMarker and friends in dashboard.ts). The witness is
fixtures/golden.json: synthetic inputs whose expected outputs were produced by
the REAL TypeScript functions (make_fixtures.py, run on a populated submodule).
Stdlib unittest only; no node, no network, no dashboard text.
"""

import ast
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PKG = ROOT / "scripts" / "analysis" / "condensation-g8b"


def load(name):
    spec = importlib.util.spec_from_file_location(f"g8b_{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


floor = load("floor")
measure = load("measure")

GOLDEN = json.loads((PKG / "fixtures" / "golden.json").read_text(encoding="utf-8"))
CASES = GOLDEN["cases"]
PARITY = [c for c in CASES if c["expect"] == "parity"]
ETATS = floor.norm_name("États transverses")
# Tail path / hard cut: the output is not the input minus whole lines.
NOT_LINE_PATH = {"hard_cut_single_line", "skeleton_over_cap_tail_path", "budget_zero_empty_body",
                 "tiny_cap_marker_over_cap"}


def dropped_per_section(text, cap, protect=()):
    _, line_sec = measure.line_sections(text)
    _, dropped = floor.floor_plan(text, cap, protect)
    per = {}
    for i in dropped or []:
        per[line_sec[i]] = per.get(line_sec[i], 0) + 1
    return per


class GoldenParity(unittest.TestCase):
    def test_goldens_carry_a_source_fingerprint(self):
        self.assertEqual(len(GOLDEN["source"]["sha256"]), 64)
        self.assertTrue(GOLDEN["node"].startswith("v") and len(GOLDEN["node"]) >= 6)
        self.assertEqual(len(PARITY), 15)
        self.assertEqual(set(GOLDEN["source"]["spans"]), {
            "sliceSuffixToMaxBytes", "findBlocagesSection", "blockersMaxShare", "blockerDropRank",
            "REFUTE_RESOLU_MARKER_RE", "truncateBySections", "truncateToMaxSize", "truncateWithOmissionMarker"})

    def test_port_matches_the_typescript_floor_byte_for_byte(self):
        for c in PARITY:
            with self.subTest(case=c["id"]):
                self.assertIsNone(c["ts_error"])
                self.assertEqual(floor.truncate_with_omission_marker(c["text"], c["cap"]), c["ts_out"])

    def test_blocages_heading_is_refused_not_guessed(self):
        for c in CASES:
            if c["expect"] == "unsupported":
                with self.assertRaises(floor.UnsupportedPath):
                    floor.truncate_with_omission_marker(c["text"], c["cap"])
                self.assertIn("lignes omises", c["ts_out"])  # production took the blockers path

    def test_goldens_exercise_every_ported_path(self):
        ids = {c["id"] for c in PARITY}
        for needed in ("under_cap", "exact_cap", "cap_minus_one", "tie_later_section_pays", "last_line_protected",
                       "trailing_blank_lines", "preamble_segment", "digit_transition_two_passes", "utf8_byte_budget",
                       "one_heading_tail_path", "no_heading_tail_path", *NOT_LINE_PATH):
            self.assertIn(needed, ids)
        self.assertEqual({c["id"] for c in PARITY if floor.floor_plan(c["text"], c["cap"])[1] is None}, NOT_LINE_PATH)

    def test_dropped_set_rebuilds_the_output_and_the_marker(self):
        for c in PARITY:
            out, dropped = floor.floor_plan(c["text"], c["cap"])
            if dropped is None:
                continue
            with self.subTest(case=c["id"]):
                lines = c["text"].split("\n")
                marker, body = floor.body_of(out)
                self.assertEqual(body, "\n".join(ln for i, ln in enumerate(lines) if i not in set(dropped)))
                self.assertEqual(marker, (len(dropped) or None))


class ArmBInvariants(unittest.TestCase):
    """Option (b) — États transverses pays last. One rule changes, the rest holds."""

    def test_protected_section_pays_less_and_the_others_pay_more(self):
        for c in PARITY:
            if c["id"] in NOT_LINE_PATH:
                continue
            with self.subTest(case=c["id"]):
                da = dropped_per_section(c["text"], c["cap"])
                db = dropped_per_section(c["text"], c["cap"], {ETATS})
                self.assertLessEqual(db.get(ETATS, 0), da.get(ETATS, 0))
                self.assertGreaterEqual(sum(db.values()) - db.get(ETATS, 0), sum(da.values()) - da.get(ETATS, 0))

    def test_cap_and_headings_hold_under_protection(self):
        for c in PARITY:
            if c["id"] in NOT_LINE_PATH:
                continue
            a = floor.truncate_with_omission_marker(c["text"], c["cap"])
            b = floor.truncate_with_omission_marker(c["text"], c["cap"], {ETATS})
            if floor.byte_len(a) <= c["cap"]:
                self.assertLessEqual(floor.byte_len(b), c["cap"], c["id"])
            heads_a = sum(1 for ln in a.split("\n") if floor.HEADING_RE.match(ln))
            heads_b = sum(1 for ln in b.split("\n") if floor.HEADING_RE.match(ln))
            self.assertEqual(heads_a, heads_b, c["id"])

    def test_protection_is_a_no_op_under_the_cap(self):
        text = next(c for c in PARITY if c["id"] == "under_cap")["text"]
        self.assertEqual(floor.truncate_with_omission_marker(text, 4096, {ETATS}), text)


def summary_message(stamp):
    """One published system summary, archive-shaped (H3 sections only)."""
    return "\n".join([
        f"### [{stamp}] system|system", "",
        f"**CONDENSATION-SUMMARY** - {stamp}", "",
        "### Thèmes principaux", "- thème stable, sans état à surveiller.",
        "### Actions et résultats", "- [DONE] action livrée.",
        "### Décisions et métriques", "- une décision.",
        "### États transverses", "- registre : question Q-po204-9 toujours ouverte.",
    ]) + "\n"


def archive_file(arch, key, stamp):
    name = f"{key}-{stamp[:10]}T{stamp[11:13]}-{stamp[14:16]}-{stamp[17:19]}.md"
    Path(arch, name).write_text(summary_message(stamp), encoding="utf-8")


class CorpusWindow(unittest.TestCase):
    """#4434 G9 — `--until` and `--exclude-id` cut the G8b corpus of 56 again."""

    STAMPS = ("2026-11-26T08:00:00.000Z", "2026-11-28T10:00:00.000Z", "2026-11-29T09:00:00.000Z")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.arch = Path(self.tmp.name, "archives")
        self.arch.mkdir()
        for stamp in self.STAMPS:
            archive_file(self.arch, "workspace-vllm", stamp)
        self.out = Path(self.tmp.name, "corpus.json")

    def corpus(self, *extra):
        argv = ["corpus", "--arch", str(self.arch), "--since", "2026-11-27",
                "--min-bytes", "10", "--out", str(self.out), *extra]
        with contextlib.redirect_stdout(io.StringIO()):
            measure.main(argv)
        return json.loads(self.out.read_text(encoding="utf-8"))

    def test_until_bounds_the_window_and_keeps_the_stamp_it_names(self):
        n, seen = measure.published_summaries(self.arch, "2026-11-27")
        self.assertEqual((n, sorted(ts for _k, ts in seen)), (2, [self.STAMPS[1], self.STAMPS[2]]))
        n, seen = measure.published_summaries(self.arch, "2026-11-27", "2026-11-28T10-00-00")
        self.assertEqual((n, [ts for _k, ts in seen]), (1, [self.STAMPS[1]]))

    def test_exclude_id_leaves_one_complete_summary_out(self):
        full = self.corpus()
        self.assertEqual(len(full["complete"]), 2)
        self.assertNotIn("excluded_id", full["complete_rejected"])
        cut = self.corpus("--until", "2026-11-29T09-00-00", "--exclude-id", f"workspace-vllm@{self.STAMPS[1]}")
        self.assertEqual([c["id"] for c in cut["complete"]], [f"workspace-vllm@{self.STAMPS[2]}"])
        self.assertEqual(cut["complete_rejected"], {"excluded_id": 1})
        self.assertEqual(cut["unique_summaries"], full["unique_summaries"])


class ProtectFlag(unittest.TestCase):
    """`--protect` names the arm-B sections; parity has no default, run does."""

    def test_semicolon_list_is_normalized(self):
        self.assertEqual(measure.parse_protect(None), set())
        self.assertEqual(measure.parse_protect(" ; "), set())
        self.assertEqual(measure.parse_protect("États transverses"), {ETATS})
        self.assertEqual(measure.parse_protect("Thèmes principaux; états transverseS"),
                         {"themes principaux", ETATS})

    def test_run_guards_the_section_the_g9_head_guards(self):
        self.assertEqual(measure.parse_protect(measure.PROTECT_DEFAULT), {ETATS})


class Analysis(unittest.TestCase):
    def test_state_families_are_the_g8a_ones(self):
        def fam_block(path):
            src = Path(path).read_text(encoding="utf-8")
            for node in ast.parse(src).body:
                if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "STATE_FAMILIES" for t in node.targets):
                    return ast.get_source_segment(src, node)
            return None

        g8a = fam_block(PKG.parent / "condensation-g8a" / "metrics.py")
        mine = fam_block(PKG / "measure.py")
        # Same assignment text on both sides: a family added to one without the
        # other would make the two measurements incomparable.
        self.assertIsNotNone(g8a)
        self.assertIsNotNone(mine)
        self.assertEqual(" ".join(g8a.split()), " ".join(mine.split()))

    def test_scratch_guard(self):
        # #5554: the refused path must not hang on where the checkout lives. A
        # worktree under <repo>/.tmp/ carries a ".tmp" part in PKG itself, which
        # ensure_scratch accepts by design. Build a path no scratch rule covers:
        # under the filesystem root, without a ".tmp" part, outside the temp dir.
        outside = Path(Path(tempfile.gettempdir()).resolve().anchor, "g8b-not-scratch", "corpus.json")
        self.assertNotIn(".tmp", outside.parts)
        self.assertRaises(SystemExit, measure.ensure_scratch, outside)
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(str(measure.ensure_scratch(Path(d) / "x.json")).lower().startswith(
                str(Path(d).resolve()).lower()))

    def test_simulate_counts_what_each_arm_drops(self):
        states = [f"- fenêtre UAC n°{i} : " + "état vivant, à surveiller. " * 6 for i in range(3)]
        others = [f"- [DONE] a{i:02d} " + "courte. " * 6 for i in range(8)]
        text = "\n".join([
            "## Résumé des 3 messages archivés", "",
            "### Thèmes principaux", *others, "",
            "### Actions et résultats", *others, "",
            "### Décisions et métriques", *others, "",
            "### États transverses", *states,
        ])
        size = floor.byte_len(text)
        res = measure.simulate(text, 1.5, {ETATS})
        self.assertEqual(res["cap"], size // 1.5)
        self.assertEqual(res["before"][ETATS], 3)
        self.assertGreaterEqual(res["A"]["per"][ETATS]["lines"], 1)   # États pays first
        self.assertGreaterEqual(res["A"]["state_dropped"], 1)
        self.assertEqual(res["B"]["per"].get(ETATS, {}).get("lines", 0), 0)
        self.assertEqual(res["B"]["state_dropped"], 0)
        self.assertGreaterEqual(res["B"]["non_state_dropped"], res["A"]["non_state_dropped"])
        s = measure.summarize([res], ETATS)
        self.assertEqual(s["A"]["section_emptied"], 0)
        self.assertEqual(s["B"]["zero_state_lost"], 1)
        self.assertEqual(s["n"], 1)

    def test_spearman(self):
        self.assertAlmostEqual(measure.spearman([1, 2, 3], [10, 20, 30]), 1.0)
        self.assertAlmostEqual(measure.spearman([1, 2, 3], [30, 20, 10]), -1.0)
        self.assertAlmostEqual(measure.spearman([1, 1, 2], [5, 5, 7]), 1.0)


if __name__ == "__main__":
    unittest.main()
