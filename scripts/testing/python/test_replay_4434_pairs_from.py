#!/usr/bin/env python3
"""test_replay_4434_pairs_from.py — the --pairs-from contract of replay-4434.py.

#5385: --seed fixes the permutation of the eligible corpus, not the corpus.
Dashboards archive continuously, so on a live store two runs of the same seed
no longer draw the same pairs once the eligible corpus has grown in between
(measured 14/12: eligible 3034 -> 3037 in 28 min, 6 of 6 pairs replaced).
--pairs-from <run.json> replays exactly the archive_in / archive_out pairs of
a previous run's output, in its order; an archive gone from the store is an
explicit exit 2 before any call is paid.

The three closure criteria of the issue, each covered here:
  1. two runs of the same --pairs-from on a store that grew in between replay
     the same archive_in;
  2. the corpus N -> N+3 case is unit-tested (same seed: the pair set moves;
     --pairs-from: it does not);
  3. the real scope of --seed is written in the docstring.

Stdlib unittest only, no G: and no network: fixtures are synthetic archives and a
synthetic dashboard.ts; the live-mode runs replace call_primary with a counter.
`unittest discover -s scripts/testing/python` runs in CI on ubuntu.
"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "analysis" / "replay-4434.py"

# Synthetic dashboard.ts: both pass functions with realistic template literals
# (same fixture as test_replay_4434_status_variant.py — readable on both legs).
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

STATUS_BLOCK = (
    "## Résumé\n- ancien statut\n## État des systèmes\n- x\n"
    "## Décisions actées\n- y\n## Blocages structurels\n- aucun"
)
MSGS_T = [
    ("2026-10-31T22:00:00.000Z", "myia-po-2024|roo-extensions",
     "contenu un assez long pour passer le filtre de taille minimale du flux"),
    ("2026-10-31T22:30:00.000Z", "myia-ai-01|roo-extensions",
     "contenu deux assez long pour passer le filtre de taille minimale du flux"),
]


def _load():
    spec = importlib.util.spec_from_file_location("replay_4434_pairs_from", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def make_archive(directory, filename, key, archived_at, msgs, extra_msgs=None,
                 status_block=STATUS_BLOCK) -> str:
    """Write one synthetic archive readable on both legs; returns its filename."""
    body = list(msgs) + list(extra_msgs or [])
    msg_lines = "\n\n".join(
        f"### [{ts}] {author}\n\n{content}" for ts, author, content in body
    )
    text = (
        "---\n"
        f"type: archive\noriginalKey: {key}\narchivedAt: '{archived_at}'\n"
        f"messageCount: {len(body)}\nllmGenerated: true\nstatusUpdated: true\n"
        f"statusOutcome: ok-with-fallback\nsummaryOutcome: ok\n"
        f"statusFallbackModel: deepseek-v4-flash\nsummaryFallbackModel: deepseek-v4-flash\n"
        "---\n\n"
        f"# Archive : {key}\n\n---\n\n"
        f"## Statut avant condensation (#3962)\n\n{status_block}\n\n---\n\n"
        f"{msg_lines}\n"
    )
    _write(directory / filename, text)
    return filename


def condense_summary_msg(posted_ts: str, names_archive: str, n: int) -> tuple:
    """A CONDENSATION-SUMMARY system message as archived in T+1."""
    content = (
        f"[msg: system:system:ic-x]\n\n**CONDENSATION-SUMMARY** - {posted_ts}\n\n"
        f"## Résumé des {n} messages archivés\n\n"
        "### Thèmes principaux\n- thème factice\n\n"
        "### Actions et résultats\n- [DONE] action factice\n\n"
        "### Décisions et métriques\n- métrique factice\n\n"
        f"{n} messages archivés dans `archive/{names_archive}`\n"
        f"{n} messages conservés (plus récents)\n"
    )
    return posted_ts, "system|system", content


def add_pair(archive_dir, key: str, minute: int) -> tuple:
    """Archive T of `key` and its T+1 — one pair eligible on both legs."""
    fn_t = f"{key}-2026-11-01T00-{minute:02d}-00.md"
    fn_t1 = f"{key}-2026-11-02T00-{minute:02d}-00.md"
    make_archive(archive_dir, fn_t, key, f"2026-11-01T00:{minute:02d}:05.000Z", MSGS_T)
    summary_msg = condense_summary_msg(f"2026-11-01T00:{minute:02d}:06.000Z", fn_t, len(MSGS_T))
    make_archive(archive_dir, fn_t1, key, f"2026-11-02T00:{minute:02d}:05.000Z", MSGS_T,
                 extra_msgs=[summary_msg])
    return fn_t, fn_t1


class PairsFromContractTest(unittest.TestCase):
    """--pairs-from replays the reference pairs whatever the store became."""

    N0 = 12       # keys of the store the reference run draws from
    N_ADDED = 3   # keys the store gains between the reference run and the replay

    @classmethod
    def setUpClass(cls):
        cls.mod = _load()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.archive_dir = self.base / "dashboards" / "archive"
        self.archive_dir.mkdir(parents=True)
        self.ts_path = self.base / "dashboard.ts"
        _write(self.ts_path, DASHBOARD_TS)
        self._next_key = 0
        self._grow(self.N0)

    def _grow(self, k: int) -> None:
        """k new keys arrive in the store (one eligible pair each)."""
        for _ in range(k):
            add_pair(self.archive_dir, f"workspace-k{self._next_key:02d}", self._next_key)
            self._next_key += 1

    def _run(self, out_name, extra=(), n=6, leg="status", dry=True):
        """One replay-4434.py run on the store as it is now.

        Returns (rc, output JSON or None when nothing was written, the console
        log, the number of calls that reached call_primary). A live-mode run
        never leaves the process: call_primary is replaced by a counter."""
        out_path = self.base / out_name
        argv = [
            "replay-4434.py", "--shared-state", str(self.base),
            "--dashboard-ts", str(self.ts_path), "--out", str(out_path),
            "--min-bytes", "0", "--max-bytes", "999999", "--min-sections", "0",
        ]
        if n is not None:
            argv.insert(1, str(n))
        if leg != "status":
            argv += ["--leg", leg]
        argv += ["--dry-run"] if dry else ["--base-url", "http://127.0.0.1:9/x", "--api-key", "x"]
        argv += list(extra)
        paid = []
        saved_argv, saved_call = sys.argv, self.mod.call_primary
        self.mod.call_primary = lambda *a, **k: paid.append(1)
        log = io.StringIO()
        try:
            sys.argv = argv
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                rc = self.mod.main()
        finally:
            sys.argv = saved_argv
            self.mod.call_primary = saved_call
        data = json.loads(out_path.read_text(encoding="utf-8")) if out_path.is_file() else None
        return rc, data, log.getvalue(), paid

    def _reference(self, name="ref.json", leg="status"):
        """A first arm: its output is what --pairs-from will replay."""
        rc, ref, log, _ = self._run(name, leg=leg)
        self.assertEqual(rc, 0, log)
        return ref

    def test_seed_fixes_the_permutation_not_the_pair_set(self):
        """The reported defect: corpus N -> N+3, same seed, same n, other pairs."""
        rc, before, log, _ = self._run("before.json")
        self.assertEqual(rc, 0, log)
        self.assertEqual(before["selection"]["eligible_pairs"], self.N0)
        self._grow(self.N_ADDED)
        rc, after, log, _ = self._run("after.json")
        self.assertEqual(rc, 0, log)
        self.assertEqual(after["selection"]["eligible_pairs"], self.N0 + self.N_ADDED)
        self.assertEqual(after["selection"]["seed"], before["selection"]["seed"])
        drawn_before = [r["archive_in"] for r in before["pairs"]]
        drawn_after = [r["archive_in"] for r in after["pairs"]]
        self.assertEqual(len(drawn_before), 6)
        replaced = len(set(drawn_after) - set(drawn_before))
        self.assertGreater(replaced, 0, "the same seed drew the very same pairs on a grown store")

    def test_pairs_from_replays_the_reference_pairs_on_a_store_that_grew(self):
        """Criterion 1: same --pairs-from, store grown in between, same archive_in."""
        ref = self._reference()
        ref_path = str(self.base / "ref.json")
        ref_in = [r["archive_in"] for r in ref["pairs"]]
        ref_out = [r["archive_out"] for r in ref["pairs"]]

        def sizes(rows):
            return [(r["in_bytes"], r["system_prompt_bytes"], r["user_prompt_bytes"]) for r in rows]

        # the reference order is a shuffle, not the store's: the replay keeps it
        self.assertNotEqual(ref_in, sorted(ref_in))
        replays = []
        for step, out_name in enumerate(("grown.json", "grown-again.json"), 1):
            self._grow(self.N_ADDED)
            rc, data, log, paid = self._run(out_name, ["--pairs-from", ref_path], n=None)
            with self.subTest(step=step):
                self.assertEqual(rc, 0, log)
                self.assertEqual(paid, [])
                self.assertIn("pairs-from=", log)
                self.assertEqual([r["archive_in"] for r in data["pairs"]], ref_in)
                self.assertEqual([r["archive_out"] for r in data["pairs"]], ref_out)
                self.assertEqual(sizes(data["pairs"]), sizes(ref["pairs"]))
                self.assertEqual(data["selection"]["eligible_pairs"], self.N0 + step * self.N_ADDED)
                self.assertEqual(data["selection"]["n_selected"], len(ref_in))
                self.assertEqual(data["leg"], ref["leg"])
            replays.append([r["archive_in"] for r in data["pairs"]])
        self.assertEqual(replays[0], replays[1])

    def test_pairs_from_does_not_consult_the_seed_or_the_filters(self):
        ref = self._reference()
        ref_path = str(self.base / "ref.json")
        # --max-bytes 1 now excludes the whole corpus; the reference pairs still replay
        rc, data, _, _ = self._run(
            "unfiltered.json", ["--pairs-from", ref_path, "--seed", "7", "--max-bytes", "1"], n=None
        )
        self.assertEqual(rc, 0)
        self.assertEqual(data["selection"]["eligible_pairs"], 0)
        self.assertEqual([r["archive_in"] for r in data["pairs"]],
                         [r["archive_in"] for r in ref["pairs"]])
        self.assertIsNone(data["selection"]["seed"])
        self.assertEqual(data["selection"]["pairs_from"], ref_path)

    def test_archive_gone_from_the_store_is_exit_2_before_any_call(self):
        ref = self._reference()
        ref_path = str(self.base / "ref.json")
        for which in ("archive_in", "archive_out"):
            with self.subTest(deleted=which):
                victim = ref["pairs"][0][which]
                victim_path = self.archive_dir / victim
                saved_text = victim_path.read_text(encoding="utf-8")
                victim_path.unlink()
                try:
                    rc, data, log, paid = self._run(
                        "gone.json", ["--pairs-from", ref_path], n=None, dry=False
                    )
                finally:
                    _write(victim_path, saved_text)
                self.assertEqual(rc, 2)
                self.assertIn(f"{victim} is gone from the store", log)
                self.assertEqual(paid, [])   # not one call was paid
                self.assertIsNone(data)      # and nothing was written

    def test_pair_that_no_longer_reads_is_exit_2_before_any_call(self):
        """Both archives are still there, but T+1 lost its status block."""
        ref = self._reference()
        fn_in, fn_out = ref["pairs"][1]["archive_in"], ref["pairs"][1]["archive_out"]
        path_out = self.archive_dir / fn_out
        _write(path_out, path_out.read_text(encoding="utf-8").replace(STATUS_BLOCK, ""))
        rc, data, log, paid = self._run(
            "unreadable.json", ["--pairs-from", str(self.base / "ref.json")], n=None, dry=False
        )
        self.assertEqual(rc, 2)
        self.assertIn(f"pair 2: {fn_in} / {fn_out} no longer read as a status pair", log)
        self.assertEqual(paid, [])
        self.assertIsNone(data)

    def test_run_of_the_other_leg_is_exit_2_naming_the_leg(self):
        ref = self._reference("ref-summary.json", leg="summary")
        ref_path = str(self.base / "ref-summary.json")
        rc, data, log, paid = self._run("wrong-leg.json", ["--pairs-from", ref_path], n=None, dry=False)
        self.assertEqual(rc, 2)
        self.assertIn("a summary-leg run — replay it with --leg summary", log)
        self.assertEqual(paid, [])
        self.assertIsNone(data)
        # on its own leg, the replay keeps the pairs and their feed on a grown store
        self._grow(self.N_ADDED)
        rc, data, log, _ = self._run("summary-replay.json", ["--pairs-from", ref_path],
                                     n=None, leg="summary")
        self.assertEqual(rc, 0, log)
        self.assertEqual([r["archive_in"] for r in data["pairs"]],
                         [r["archive_in"] for r in ref["pairs"]])
        self.assertEqual([r["feed_bytes"] for r in data["pairs"]],
                         [r["feed_bytes"] for r in ref["pairs"]])

    def test_file_that_is_not_a_replay_output_is_exit_2(self):
        cases = [
            ("not-json", "not json at all", "not readable as JSON"),
            ("no-leg", json.dumps({"pairs": [{"archive_in": "a.md", "archive_out": "b.md"}]}),
             "not a replay-4434 output (no 'leg' / 'pairs')"),
            ("no-pairs", json.dumps({"leg": "status"}), "not a replay-4434 output"),
            ("empty", json.dumps({"leg": "status", "pairs": []}), "holds no pair"),
        ]
        for name, text, expected in cases:
            with self.subTest(file=name):
                bad = self.base / f"{name}.json"
                _write(bad, text)
                rc, data, log, paid = self._run(f"out-{name}.json", ["--pairs-from", str(bad)],
                                                 n=None, dry=False)
                self.assertEqual(rc, 2)
                self.assertIn(expected, log)
                self.assertEqual(paid, [])
                self.assertIsNone(data)

    def test_explicit_n_must_equal_the_number_of_rows(self):
        """n has a cost meaning: a value that would be ignored is refused."""
        ref = self._reference()
        ref_path = str(self.base / "ref.json")
        rc, data, log, _ = self._run("same-n.json", ["--pairs-from", ref_path], n=len(ref["pairs"]))
        self.assertEqual(rc, 0, log)
        self.assertEqual(len(data["pairs"]), len(ref["pairs"]))
        rc, data, log, paid = self._run("other-n.json", ["--pairs-from", ref_path],
                                        n=len(ref["pairs"]) - 1, dry=False)
        self.assertEqual(rc, 2)
        self.assertIn("n is not consulted", log)
        self.assertEqual(paid, [])
        self.assertIsNone(data)

    def test_docstring_states_the_real_scope_of_the_seed(self):
        """Criterion 3."""
        doc = self.mod.__doc__
        self.assertIn("--seed fixes the PERMUTATION of the eligible corpus, not the corpus", doc)
        self.assertIn("--pairs-from <run.json> replays exactly the archive_in / archive_out pairs", doc)


if __name__ == "__main__":
    unittest.main()
