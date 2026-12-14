#!/usr/bin/env python3
"""test_replay_4434_status_variant.py — the --status-variant contract of replay-4434.py.

#4434 line 143: the status prompt is the last condensation factor the factorial
A/B never varied. The instrument must be able to swap the generateStatusUpdate
prompt pair for a registered variant while keeping every measured dimension
comparable: the STRUCTURE block (the 8 canonical sections sections_of() scores),
the budget-line placeholder filled mechanically from STATUS_SECTION_WORD_BUDGETS,
and the user-template placeholders fill_prompts substitutes. A variant flag given
for the other leg is a hard error, so an operator can never unknowingly replay
production against production and publish a false null.

Stdlib unittest only, no G: and no network: fixtures are synthetic archives and a
synthetic dashboard.ts. `unittest discover -s scripts/testing/python` runs in CI
on ubuntu.
"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[2] / "analysis" / "replay-4434.py"

# Synthetic dashboard.ts: both pass functions with realistic template literals.
# generateStatusUpdate carries the placeholders fill_prompts substitutes and the
# budget-line join; STATUS_SECTION_WORD_BUDGETS feeds those lines.
DASHBOARD_TS = """export const STATUS_SECTION_WORD_BUDGETS = [
  { name: 'Résumé', budget: 120, hint: 'en tête' },
  { name: 'Blocages structurels', budget: 80 },
] as const;

async function generateLLMSummary(messages: IntercomMessage[]): Promise<LLMCallResult> {
  const systemPrompt = `Tu es un expert en synthèse.

FORMAT :
## Résumé des ${messages.length} messages archivés

### Thèmes principaux
### Actions et résultats
### Décisions et métriques`;
  const userPrompt = `${messages.length} messages retirés du dashboard à synthétiser :

${messagesContent}

Résume ces messages archivés.`;
  return { content: null, stats: null };
}

async function generateStatusUpdate(key: string, status: string, msgs: Msg[]): Promise<LLMCallResult> {
  const systemPrompt = `Statut du dashboard ${dashboardKey} au ${lastDate}.
${statusBudgetPromptLines().join('\\n')}

### Résumé
### État des systèmes
### Décisions actées
### Blocages structurels
### Livrables récents
### En cours
### Métriques de référence
### Patterns appris`;
  const userPrompt = `**Statut précédent :**
${previousStatus}

**${allMessages.length} messages intercom (dont ${archivedCount} seront archivés, ${allMessages.length - archivedCount} conservés) :**
${messagesContent}

Mets à jour le statut. Date de référence : ${lastDate}.`;
  return { content: null, stats: null };
}
"""


def _load():
    spec = importlib.util.spec_from_file_location("replay_4434", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def make_archive(
    directory: Path,
    filename: str,
    key: str,
    archived_at: str,
    status_block: str,
    msgs: list = None,
    status_outcome: str = "ok-with-fallback",
) -> str:
    """Write one synthetic status-leg archive; returns its filename."""
    body_msgs = msgs if msgs is not None else [
        ("2026-11-16T22:00:00.000Z", "myia-po-2024|roo-extensions", "rapport de cycle factice"),
    ]
    msg_lines = "\n\n".join(
        f"### [{ts}] {author}\n\n{content}" for ts, author, content in body_msgs
    )
    text = (
        "---\n"
        f"type: archive\noriginalKey: {key}\narchivedAt: '{archived_at}'\n"
        f"messageCount: {len(body_msgs)}\nllmGenerated: true\nstatusUpdated: true\n"
        f"statusOutcome: {status_outcome}\nsummaryOutcome: ok\n"
        "statusFallbackModel: deepseek-v4-flash\nsummaryFallbackModel: deepseek-v4-flash\n"
        "---\n\n"
        f"# Archive : {key}\n\n---\n\n"
        f"## Statut avant condensation (#3962)\n\n{status_block}\n\n---\n\n"
        f"{msg_lines}\n"
    )
    _write(directory / filename, text)
    return filename


class StatusVariantContractTest(unittest.TestCase):
    """Registered --status-variant pairs keep every measured dimension comparable."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _load()

    def test_variant_keeps_structure_and_placeholders(self):
        prod_sys, prod_usr = self.mod.extract_templates(DASHBOARD_TS)
        canonical = [name for name, _rx in self.mod.SECTION_RES]
        for name, (v_sys, v_usr) in self.mod.STATUS_PROMPT_VARIANTS.items():
            with self.subTest(variant=name):
                # same 8 canonical headings sections_of() scores, same order
                self.assertEqual(self.mod.sections_of(v_sys), canonical)
                # budget lines still injected mechanically from dashboard.ts
                self.assertIn("${statusBudgetPromptLines().join('\\n')}", v_sys)
                self.assertIn("${dashboardKey}", v_sys)
                self.assertIn("${lastDate}", v_sys)
                # user placeholders fill_prompts replaces
                for ph in (
                    "${allMessages.length - archivedCount}",
                    "${allMessages.length}",
                    "${archivedCount}",
                    "${previousStatus}",
                    "${messagesContent}",
                    "${lastDate}",
                ):
                    self.assertIn(ph, v_usr)
                self.assertNotEqual(v_sys, prod_sys)  # it IS a wording variation
                self.assertNotEqual(v_usr, prod_usr)

    def test_variant_keeps_requirement_markers(self):
        v_sys, _v_usr = self.mod.STATUS_PROMPT_VARIANTS["reworded"]
        for marker in (
            "LAST-KNOWN-STATE",          # #1502 doctrine
            "SILENCE ≠ OBSOLESCENCE",    # inverse principle
            "ÉTATS GITHUB NON-SOURCÉS (#3771)",
            "REFUTE",                    # blocker-line lifecycle markers
            "RÉSOLU",
            "#4434",                     # blocker overflow archive
            "≤ 25 mots",
            "~600 mots",
            "~4 200 caractères",
            "INTERDICTION D'EXTRAPOLER",
            "Les 8 sections",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, v_sys)

    def test_variant_fills_like_production(self):
        msgs = [
            ("2026-12-13T01:00:00.000Z", "myia-po-2024|roo-extensions", "message un"),
        ]
        status = "## Résumé\n- ancien statut\n## Blocages structurels\n- aucun"
        budget_lines = self.mod.extract_budget_lines(DASHBOARD_TS)
        v_sys, v_usr = self.mod.STATUS_PROMPT_VARIANTS["reworded"]
        system, user, last_date = self.mod.fill_prompts(
            v_sys, v_usr, budget_lines, "global", status, msgs
        )
        self.assertNotIn("${", system)
        self.assertNotIn("${", user)
        self.assertEqual(last_date, "2026-12-13T01:00:00.000Z")
        self.assertIn("## [global] — État au 2026-12-13T01:00:00.000Z", system)
        self.assertIn("- Résumé : ≤ 120 mots (en tête)", system)
        self.assertIn("- Blocages structurels : ≤ 80 mots", system)
        self.assertIn("**Statut précédent (à faire évoluer, pas à réécrire) :**\n## Résumé", user)
        self.assertIn("1 messages intercom — 1 vont être archivés, 0 restent en place", user)
        self.assertIn("message un", user)


class VariantLegGuardTest(unittest.TestCase):
    """A variant flag for the other leg must fail loudly, not silently no-op."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _load()

    def _run_main(self, argv):
        saved = sys.argv
        try:
            sys.argv = argv
            with contextlib.redirect_stderr(io.StringIO()):
                return self.mod.main()
        finally:
            sys.argv = saved

    def test_summary_variant_on_status_leg_is_exit_2(self):
        with self.assertRaises(SystemExit) as cm:
            self._run_main(["replay-4434.py", "--dry-run", "--summary-variant", "reworded"])
        self.assertEqual(cm.exception.code, 2)

    def test_status_variant_on_summary_leg_is_exit_2(self):
        with self.assertRaises(SystemExit) as cm:
            self._run_main(
                ["replay-4434.py", "--dry-run", "--leg", "summary",
                 "--status-variant", "reworded"]
            )
        self.assertEqual(cm.exception.code, 2)


class StatusVariantDryRunTest(unittest.TestCase):
    """Dry-run on synthetic archives: the arm is recorded and really differs."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _load()
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.base = base
        archive_dir = base / "dashboards" / "archive"
        archive_dir.mkdir(parents=True)
        status_t = (
            "## Résumé\n- ancien statut\n## État des systèmes\n- x\n"
            "## Décisions actées\n- y\n## Blocages structurels\n- aucun"
        )
        status_t1 = status_t + "\n## Livrables récents\n- z"
        make_archive(
            archive_dir, "global-2026-11-17T01-00-00.md", "global",
            "2026-11-17T01:00:05.000Z", status_t,
        )
        make_archive(
            archive_dir, "global-2026-11-18T01-00-00.md", "global",
            "2026-11-18T01:00:05.000Z", status_t1,
        )
        cls.ts_path = base / "dashboard.ts"
        _write(cls.ts_path, DASHBOARD_TS)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _main(self, out_name, extra):
        out_path = self.base / out_name
        argv = [
            "replay-4434.py", "1", "--dry-run",
            "--shared-state", str(self.base),
            "--dashboard-ts", str(self.ts_path),
            "--out", str(out_path),
            "--min-bytes", "0", "--max-bytes", "999999", "--min-sections", "0",
            *extra,
        ]
        saved = sys.argv
        try:
            sys.argv = argv
            rc = self.mod.main()
        finally:
            sys.argv = saved
        self.assertEqual(rc, 0)
        return json.loads(out_path.read_text(encoding="utf-8"))

    def test_dry_run_records_arm_and_changes_the_prompt(self):
        prod = self._main("prod.json", [])
        var = self._main("var.json", ["--status-variant", "reworded"])
        self.assertEqual(prod["leg"], "status")
        self.assertIsNone(prod["params"]["status_variant"])
        self.assertEqual(var["params"]["status_variant"], "reworded")
        self.assertEqual(len(var["pairs"]), 1)
        self.assertEqual(var["pairs"][0]["mode"], "dry-run")
        # same archive pair, same status input, same budget lines: only the
        # prompt wording (and therefore its byte count) moves
        self.assertEqual(var["pairs"][0]["archive_in"], prod["pairs"][0]["archive_in"])
        self.assertNotEqual(
            var["pairs"][0]["user_prompt_bytes"], prod["pairs"][0]["user_prompt_bytes"]
        )
        self.assertNotEqual(
            var["pairs"][0]["system_prompt_bytes"], prod["pairs"][0]["system_prompt_bytes"]
        )


if __name__ == "__main__":
    unittest.main()