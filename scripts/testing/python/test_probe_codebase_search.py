"""Offline tests of the codebase_search probe scoring (no service is contacted)."""

import importlib.util
import contextlib
import io
import json
import tempfile
import types
import unittest
from pathlib import Path

PROBE = Path(__file__).resolve().parents[2] / "diagnostic" / "probe-codebase-search.py"
spec = importlib.util.spec_from_file_location("probe_codebase_search", PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

CASE = {"id": "k", "query": "q", "workspace": "w", "expected": "scripts/git/x.py", "budget_ms": 20000}


def success(*paths, **extra):
    return {"status": "success", "results": [{"file_path": p, "snippet": "SECRET-SNIPPET"} for p in paths],
            **extra}


class ScoreTests(unittest.TestCase):
    def test_known_answer_in_top5_within_budget_passes(self):
        row = probe.score(CASE, 4000, success("docs\\a.md", "scripts\\git\\x.py"))
        self.assertTrue(row["pass"])
        self.assertTrue(row["relevant_top5"])

    def test_wrong_path_is_a_relevance_failure_not_a_transport_failure(self):
        row = probe.score(CASE, 4000, success("docs/a.md"))
        self.assertTrue(row["transport"])
        self.assertFalse(row["relevant_top5"])
        self.assertFalse(row["pass"])

    def test_expected_at_rank_six_does_not_count(self):
        row = probe.score(CASE, 4000, success("a", "b", "c", "d", "e", "scripts/git/x.py"))
        self.assertFalse(row["relevant_top5"])

    def test_classified_deadline_is_transport_ok_latency_fail_and_names_the_phase(self):
        payload = {"status": "qdrant_backend_slow", "phase": "content_match_fallback", "deadline_ms": 50000}
        row = probe.score({**CASE, "expected": None, "budget_ms": 50000}, 50012, payload)
        self.assertTrue(row["transport"])
        self.assertFalse(row["timely"])
        self.assertIsNone(row["relevant_top5"])
        self.assertEqual(row["diagnostic"]["phase"], "content_match_fallback")
        self.assertFalse(row["pass"])

    def test_known_answer_deadline_gives_no_relevance_verdict(self):
        payload = {"status": "qdrant_backend_slow", "phase": "vector_search", "deadline_ms": 50000}
        row = probe.score(CASE, 50012, payload)
        self.assertTrue(row["transport"])
        self.assertIsNone(row["relevant_top5"])
        self.assertFalse(row["pass"])

    def test_missing_answer_is_a_transport_failure(self):
        row = probe.score(CASE, 90000, None)
        self.assertFalse(row["transport"])
        self.assertEqual(row["diagnostic"], {})
        self.assertFalse(row["pass"])

    def test_right_answer_too_late_fails_on_latency_only(self):
        row = probe.score(CASE, 20001, success("scripts/git/x.py"))
        self.assertTrue(row["relevant_top5"])
        self.assertFalse(row["timely"])
        self.assertFalse(row["pass"])

    def test_snippets_never_reach_the_output(self):
        row = probe.score(CASE, 4000, success("scripts/git/x.py"))
        self.assertNotIn("SECRET-SNIPPET", json.dumps(row))

    def test_resolution_diagnostic_is_extracted(self):
        payload = success("scripts/git/x.py", collection="ws-1", collection_resolved_by="content-match",
                          collection_writer={"status": "claimed"}, served_build="build-1",
                          content_match={"liveness_ratio": 0.48, "unprobed_candidates": 1})
        diag = probe.score(CASE, 4000, payload)["diagnostic"]
        self.assertEqual(diag["writer_status"], "claimed")
        self.assertEqual(diag["liveness_ratio"], 0.48)
        self.assertEqual(diag["unprobed_candidates"], 1)


class ChildLifecycleTests(unittest.TestCase):
    def test_child_is_closed_when_initialize_fails(self):
        made = []

        class FakeChild:
            def __init__(self, entry, cwd):
                self.closed = False
                made.append(self)

            def rpc(self, method, params, timeout_s):
                raise TimeoutError(method)

            def notify(self, method, params):
                pass

            def close(self):
                self.closed = True

        mod = types.SimpleNamespace(resolve_child=lambda d: (Path("entry"), Path("cwd")),
                                    McpChild=FakeChild, INIT_TIMEOUT_S=1)
        with self.assertRaises(TimeoutError):
            probe.start_child(mod, Path("."))
        self.assertEqual(len(made), 1)
        self.assertTrue(made[0].closed)

    def test_no_case_ran_is_an_instrument_failure(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = probe.main(["--only", "no-such-case"])
        self.assertEqual(code, 2)
        self.assertIn("NoCaseRan", out.getvalue())


class CasesFileTests(unittest.TestCase):
    def write(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, f)
        f.close()
        return Path(f.name)

    def test_repo_token_and_override_are_resolved(self):
        path = self.write({"cases": [dict(CASE, workspace="${REPO}"), dict(CASE, id="o", workspace="X")]})
        cases = probe.load_cases(path, {"o": "D:/elsewhere"})
        self.assertEqual(cases[0]["workspace"], str(probe.REPO))
        self.assertEqual(cases[1]["workspace"], "D:/elsewhere")

    def test_a_case_without_budget_is_rejected(self):
        bad = {k: v for k, v in CASE.items() if k != "budget_ms"}
        with self.assertRaises(ValueError):
            probe.load_cases(self.write({"cases": [bad]}), {})

    def test_the_shipped_cases_file_is_valid(self):
        cases = probe.load_cases(probe.DEFAULT_CASES, {})
        self.assertTrue(any(c.get("expected") for c in cases), "at least one known-answer case")


if __name__ == "__main__":
    unittest.main()
