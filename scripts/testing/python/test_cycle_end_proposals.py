#!/usr/bin/env python3
"""Tests for the D5 section of test_cycle_end.py: proposals nobody decided (#5480).

Meta-analysts put `needs-approval` on every proposal and the scheduled workers
skip that label, so an undecided proposal is seen by nobody. No network.
"""

import contextlib
import importlib.util
import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "..", "scheduling", "test_cycle_end.py")
_spec = importlib.util.spec_from_file_location("test_cycle_end_mod", _SCRIPT)
tce = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tce)

NOW = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
RX, MS = tce.REPOS


def issue(number, days, *labels, now=NOW):
    return {
        "number": number,
        "title": f"proposal {number}",
        "createdAt": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "labels": [{"name": n} for n in labels],
    }


class ListWaitingProposals(unittest.TestCase):

    def test_oldest_first_and_harness_change_is_told_apart(self):
        rows = tce.list_waiting_proposals({
            RX: [issue(1, 5, "needs-approval"),
                 issue(2, 40, "needs-approval", "harness-change")],
            MS: [issue(3, 12, "needs-approval", "bug")],
        }, NOW)
        self.assertEqual([(r["repo"], r["number"], r["age_days"], r["harness_change"]) for r in rows],
                         [(RX, 2, 40, True), (MS, 3, 12, False), (RX, 1, 5, False)])

    def test_three_days_is_the_bound(self):
        rows = tce.list_waiting_proposals(
            {RX: [issue(1, 2, "needs-approval"), issue(2, 3, "needs-approval")]}, NOW)
        self.assertEqual([r["number"] for r in rows], [2])

    def test_a_proposal_behind_another_gate_is_already_decided(self):
        gated = [issue(n, 30, "needs-approval", label)
                 for n, label in enumerate(("deferred", "blocked-on-gate", "frozen"), 1)]
        self.assertEqual(tce.list_waiting_proposals({RX: gated}, NOW), [])

    def test_an_issue_without_the_label_is_not_a_proposal(self):
        self.assertEqual(tce.list_waiting_proposals({RX: [issue(1, 30, "bug")]}, NOW), [])


class ProposalsBlock(unittest.TestCase):

    def test_two_groups_on_two_lines(self):
        rows = tce.list_waiting_proposals({RX: [
            issue(10, 9, "needs-approval"), issue(11, 8, "needs-approval"),
            issue(12, 7, "needs-approval", "harness-change")]}, NOW)
        self.assertEqual(tce.format_proposals_block(rows, "T").split("\n"), [
            "### Propositions sans decision depuis >= 3 j (auto, T) — 3",
            "- sans `harness-change` (2) : roo-extensions#10 (9 j), roo-extensions#11 (8 j)",
            "- `harness-change`, approbation du user requise (1) : roo-extensions#12 (7 j)",
        ])

    def test_empty_is_said(self):
        self.assertTrue(tce.format_proposals_block([], "T").endswith("— 0\n- aucune"))

    def test_the_status_block_carries_it(self):
        old = issue(77, 20, "needs-approval", now=datetime.now(timezone.utc))
        raw = {"number": old["number"], "title": old["title"], "created_at": old["createdAt"],
               "labels": old["labels"]}
        out = io.StringIO()
        with mock.patch.object(tce, "fetch_open_items", lambda repo: [raw] if repo == RX else []), \
                mock.patch.object(tce, "count_prs_delivered_since", lambda *a: 1), \
                mock.patch.object(tce, "list_chantiers", lambda: []), \
                mock.patch("sys.argv", ["test_cycle_end.py", "--status-block"]), \
                contextlib.redirect_stdout(out):
            self.assertEqual(tce.main(), 0)
        self.assertIn("roo-extensions#77 (20 j)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
