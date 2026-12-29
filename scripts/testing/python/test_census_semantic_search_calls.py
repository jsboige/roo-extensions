#!/usr/bin/env python3
"""Tests of scripts/diagnostic/census-semantic-search-calls.py (#5564).

The fixtures imitate the record shapes of a Claude Code transcript -- user and assistant records,
tool_use and tool_result blocks, a prompt with and without ``turnOrigin``, a background-task
notice, a meta record, a re-written node, a forked tool_use, a side-chain record -- with
synthetic content only.

Run:
    python -m unittest discover -s scripts/testing/python -p "test_census_semantic_search_calls.py"
"""

import contextlib
import datetime
import importlib.util
import io
import itertools
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).resolve().parents[3] / "scripts" / "diagnostic"
          / "census-semantic-search-calls.py")
SPEC = importlib.util.spec_from_file_location("census_semantic_search_calls", SCRIPT)
census = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(census)

SENTINEL = "SENTINELQUERYZEBULONNEVERPRINTED"
PROJECT = "d--Dev-roo-extensions"
OTHER_PROJECT = "d--Dev-vllm"
SESSION = "11111111-2222-3333-4444-555555555555"
AGENT = "agent-abcdef0123456789"
CODEBASE = "mcp__roo-state-manager__codebase_search"
ROOSYNC = "mcp__roo-state-manager__roosync_search"
BROWSER = "mcp__roo-state-manager__conversation_browser"
# #5914 (#2190, step 4): the same three tools under the name of the split server.
CODEBASE_SPLIT = "mcp__vibe-conversations__codebase_search"
ROOSYNC_SPLIT = "mcp__vibe-conversations__roosync_search"
BROWSER_SPLIT = "mcp__vibe-conversations__conversation_browser"

TODAY = datetime.datetime.now(datetime.timezone.utc).date()
DAY = TODAY - datetime.timedelta(days=1)
OLD = TODAY - datetime.timedelta(days=40)
SINCE = TODAY - datetime.timedelta(days=30)

_ids = itertools.count(1)


def uid(prefix):
    return "%s-%05d" % (prefix, next(_ids))


def at(day, second):
    return "%sT10:%02d:%02d.000Z" % (day.isoformat(), second // 60, second % 60)


def assistant(when, use_id, name, inp, **extra):
    entry = {"type": "assistant", "uuid": uid("a"), "sessionId": SESSION, "timestamp": when,
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": use_id, "name": name, "input": inp}]}}
    entry.update(extra)
    return entry


def result(when, use_id, text, is_error=False, **extra):
    block = {"type": "tool_result", "tool_use_id": use_id,
             "content": [{"type": "text", "text": text}]}
    if is_error:
        block["is_error"] = True
    entry = {"type": "user", "uuid": uid("r"), "sessionId": SESSION, "timestamp": when,
             "message": {"role": "user", "content": [block]}}
    entry.update(extra)
    return entry


def invite(when, origin="human", text="continue"):
    """A prompt record; ``origin=None`` imitates an older transcript without ``turnOrigin``."""
    entry = {"type": "user", "uuid": uid("p"), "sessionId": SESSION, "timestamp": when,
             "message": {"role": "user", "content": text}}
    if origin is not None:
        entry["turnOrigin"] = origin
    return entry


def notice(when, origin="task_notification"):
    entry = invite(when, origin, text="")
    entry["message"]["content"] = [{"type": "text", "text":
                                    "<task-notification><task-id>b1</task-id>done</task-notification>"}]
    return entry


def meta(when):
    return {"type": "user", "uuid": uid("m"), "sessionId": SESSION, "timestamp": when, "isMeta": True,
            "message": {"role": "user", "content": [
                {"type": "text", "text": "<system-reminder>meta</system-reminder>"}]}}


def codebase_output(paths, footer="1.5", relevance="good", supplement_from=None, design=None):
    results = []
    for position, p in enumerate(paths):
        item = {"file_path": p, "score": 0.6, "relevance": relevance, "snippet": "s"}
        if supplement_from is not None and position >= supplement_from:
            item["index"] = "supplement"
        results.append(item)
    obj = {"status": "success", "query": "x", "workspace": "D:/Dev/x", "workspace_source": "explicit",
           "collection": "ws-a",
           "collection_variants": [{"name": "ws-a", "points": 400}, {"name": "ws-b", "points": 500}],
           "variant_selection": {"flipped_from_largest": True},
           "collection_writer": {"status": "fresh", "writer": "seat-x:ws"},
           "coverage_pending": True, "supplement": {"index": "grep"},
           "results_count": len(paths), "results": results}
    if design:
        obj["not_indexed_by_design"] = {"files": sum(design.values()), "kinds": design}
    return json.dumps(obj) + "\n[⏱ codebase_search %ss]" % footer


def roosync_output(tasks, mode="semantic", human=0):
    return json.dumps({
        "fallback_used": mode != "semantic", "original_search_mode": "semantic",
        "actual_search_mode": mode,
        "current_machine": {"results_count": len(tasks), "unique_tasks": len(tasks),
                            "recall_budget": {"candidates_fetched": 30,
                                              "candidates_after_filter": len(tasks)},
                            "authorship_bins": {"human_passages": human}},
        "cross_machine_analysis": {"machines_found": 1},
        "results": [{"taskId": t, "task_title": "t", "workspace": "roo-extensions",
                     "host_os": "win32", "best_score": 0.7, "chunks": [{"relative_time": "2 d"}]}
                    for t in tasks],
    }) + "\n[⏱ roosync_search 29.0s]"


def session_lines():
    r1_input = {"action": "semantic", "search_query": "semantic search recall investigation",
                "workspace": "roo-extensions"}
    search_r1 = assistant(at(DAY, 11), "r1", ROOSYNC, r1_input)
    return [
        # turn 1 — a scheduled prompt; the meta record and the task notice must not end the turn
        invite(at(DAY, 0), "scheduled"),
        assistant(at(DAY, 1), "c1", CODEBASE,
                  {"query": "census tool use transcripts", "workspace": "D:/Dev/x", "limit": 10}),
        result(at(DAY, 2), "c1", codebase_output(["scripts/diagnostic/scan.py", "tests/scan.test.ts"],
                                                  supplement_from=1)),
        meta(at(DAY, 3)),
        assistant(at(DAY, 4), "rd1", "Read", {"file_path": "D:\\Dev\\x\\scripts\\diagnostic\\scan.py"}),
        notice(at(DAY, 5)),
        assistant(at(DAY, 6), "g1", "Grep", {"pattern": "tool_use", "output_mode": "files_with_matches"}),
        result(at(DAY, 7), "g1", "Found 3 files"),
        result(at(DAY, 8), "nope", "a result without its call"),
        # turn 2 — the returned task is not used: a Grep follows
        invite(at(DAY, 10), "human"),
        search_r1,
        result(at(DAY, 12), "r1", roosync_output(["abc123"])),
        assistant(at(DAY, 13), "g2", "Grep", {"pattern": "recall", "path": "scripts"}),
        dict(search_r1),
        assistant(at(DAY, 14), "r1", ROOSYNC, r1_input),
        result(at(DAY, 15), "c1", codebase_output(["scripts/diagnostic/scan.py"])),
        # turn 3 — two search calls; the first result is opened with the conversation browser
        invite(at(DAY, 20), "scheduled"),
        assistant(at(DAY, 21), "r2", ROOSYNC,
                  {"action": "semantic", "search_query":
                   "recherche sémantique des appels de recherche dans le journal",
                   "workspace": "roo-extensions"}),
        result(at(DAY, 22), "r2", roosync_output(["def456"], human=3)),
        assistant(at(DAY, 23), "v1", BROWSER, {"action": "view", "task_id": "def456#3"}),
        assistant(at(DAY, 24), "c3", CODEBASE,
                  {"query": "second search in the same turn", "directory_prefix": "docs"}),
        result(at(DAY, 25), "c3", codebase_output(["docs/guide.md", "src/other.ts"])),
        assistant(at(DAY, 26), "rd3", "Read", {"file_path": "docs/guide.md"}),
        # turns 4 to 6 — error, zero result, text mode (out of scope), text-match-only code result
        invite(at(DAY, 30), "human"),
        assistant(at(DAY, 31), "c-err", CODEBASE, {"query": "error case"}),
        result(at(DAY, 32), "c-err", "Error: Qdrant unreachable", is_error=True),
        invite(at(DAY, 40), "human"),
        assistant(at(DAY, 41), "c-zero", CODEBASE, {"query": "nothing matches this", "directory_prefix": "src"}),
        result(at(DAY, 42), "c-zero", codebase_output([], design={".ps1": 718, "hidden-dir": 170})),
        invite(at(DAY, 50), "scheduled"),
        assistant(at(DAY, 51), "r-text", ROOSYNC, {"action": "text", "search_query": "literal needle"}),
        result(at(DAY, 52), "r-text", roosync_output(["abc123"], mode="text")),
        assistant(at(DAY, 53), "c-text", CODEBASE, {"query": "text only match result", "workspace": "D:/Dev/x"}),
        result(at(DAY, 54), "c-text", codebase_output(["docs/text.md"], relevance="text-match")),
        # turn 7 — older transcript: no turnOrigin, the first tag of a notice decides
        invite(at(DAY, 60), None),
        assistant(at(DAY, 61), "c-plain", CODEBASE, {"query": SENTINEL}),
        result(at(DAY, 62), "c-plain", "plain text, not JSON"),
        invite(at(DAY, 63), None, text="<task-notification>legacy notice</task-notification>"),
        assistant(at(DAY, 64), "gl1", "Glob", {"pattern": "**/census.py"}),
        # turn 8 — stamped before --since: excluded
        invite(at(DAY, 70), "human"),
        assistant(at(OLD, 0), "c-old", CODEBASE, {"query": "out of window"}),
        result(at(OLD, 1), "c-old", codebase_output(["old.py"])),
        # a side-chain search inside the session transcript
        assistant(at(DAY, 200), "c-side", CODEBASE, {"query": "sidechain search", "workspace": "D:/Dev/x"},
                  isSidechain=True),
        result(at(DAY, 201), "c-side", codebase_output(["src/side.ts"]), isSidechain=True),
        # another record type that carries a tool_use shape: not a message
        {"type": "tools-used", "uuid": uid("t"), "sessionId": SESSION, "timestamp": at(DAY, 210),
         "tools": [{"type": "tool_use", "id": "ghost", "name": CODEBASE, "input": {"query": "ghost"}}]},
    ]


def agent_lines():
    return [
        invite(at(DAY, 300), "human"),
        assistant(at(DAY, 301), "c-agent", CODEBASE, {"query": "sub agent query", "workspace": "D:/Dev/x"}),
        result(at(DAY, 302), "c-agent", codebase_output(["docs/x.md"], footer="0.8")),
    ]


def write(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


EXPECTED_PROPOSALS = {
    "c1": "RESULTAT-UTILISE", "r1": "AUTRE-CHEMIN", "r2": "RESULTAT-UTILISE", "c3": "RESULTAT-UTILISE",
    "c-err": "ERREUR", "c-zero": "ZERO-RESULTAT", "c-plain": "ILLISIBLE", "c-side": "SANS-SUITE",
    "c-agent": "SANS-SUITE", "c-text": "SANS-SUITE",
}


class FixtureTestCase(unittest.TestCase):
    """One synthetic projects directory, read once with the ``roo-extensions`` filter."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="census-test-")
        cls.root = Path(cls._tmp.name)  # stands for ~/.claude/projects
        project = cls.root / PROJECT
        write(project / (SESSION + ".jsonl"), session_lines())
        write(project / SESSION / "subagents" / (AGENT + ".jsonl"), agent_lines())
        stale = project / "99999999-0000-0000-0000-000000000000.jsonl"
        write(stale, [invite(at(DAY, 0)), assistant(at(DAY, 1), "c-stale", CODEBASE, {"query": "stale"}),
                      result(at(DAY, 2), "c-stale", codebase_output(["a.py"]))])
        before = datetime.datetime.combine(SINCE - datetime.timedelta(days=1), datetime.time.min,
                                           tzinfo=datetime.timezone.utc).timestamp()
        os.utime(stale, (before, before))
        write(cls.root / OTHER_PROJECT / (SESSION + ".jsonl"),
              [invite(at(DAY, 0)), assistant(at(DAY, 1), "c-other", CODEBASE, {"query": "other project"}),
               result(at(DAY, 2), "c-other", codebase_output(["b.py"])),
               assistant(at(DAY, 3), "g9", "Grep", {"pattern": "b"})])
        # window 12: the fixture turns are shorter, the bound is exercised by its own tests
        cls.calls, cls.summary, cls.stats = census.run(cls.root, ["roo-extensions"], SINCE, TODAY, 12,
                                                       seat="seat-test")
        cls.by_id = {call["id"]: call for call in cls.calls}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()


class CensusTestCase(FixtureTestCase):

    def test_every_call_is_listed_once_with_its_scope(self):
        self.assertEqual(sorted(self.by_id), sorted(list(EXPECTED_PROPOSALS) + ["r-text"]))
        self.assertEqual(self.summary["calls_total"], 11)
        self.assertEqual(self.summary["calls_in_scope"], 10)
        self.assertEqual(self.summary["sessions"], 1)
        self.assertEqual(self.summary["subagent_calls"], 2)
        self.assertEqual(self.summary["by_tool_and_mode"],
                         {"codebase_search:semantic": 8, "roosync_search:semantic": 2, "roosync_search:text": 1})
        self.assertEqual(self.stats["files"], 2)

    def test_proposals(self):
        for use_id, proposal in EXPECTED_PROPOSALS.items():
            self.assertEqual(self.by_id[use_id]["proposal"], proposal, use_id)
        self.assertEqual(self.summary["by_proposal"], {
            "ERREUR": 1, "ILLISIBLE": 1, "ZERO-RESULTAT": 1, "RESULTAT-UTILISE": 3,
            "AUTRE-CHEMIN": 1, "SANS-SUITE": 3})

    def test_a_notice_or_a_meta_record_does_not_end_the_turn(self):
        call = self.by_id["c1"]
        self.assertEqual(call["turn"], 1)
        self.assertEqual([f["tool"] for f in call["followups"]], ["Read", "Grep"])
        self.assertEqual(call["followups"][0]["target"], "file=" + "D:\\Dev\\x\\scripts\\diagnostic\\scan.py")
        self.assertEqual(call["locating_after"], 2)
        self.assertEqual(call["touched"], ["scripts/diagnostic/scan.py"])
        self.assertEqual(self.stats["invites"], 9)
        self.assertEqual(self.stats["legacy_prompts"], 1)

    def test_a_legacy_notice_is_decided_by_its_first_tag(self):
        call = self.by_id["c-plain"]
        self.assertEqual(call["turn"], 7)
        self.assertEqual([f["tool"] for f in call["followups"]], ["Glob"])
        self.assertEqual(call["turn_origin"], "inconnu")

    def test_task_item_opened_with_the_conversation_browser(self):
        self.assertEqual(self.by_id["r2"]["touched"], ["def456"])
        self.assertEqual(self.by_id["r2"]["query_profile"]["lang"], "fr")
        self.assertEqual(self.by_id["r2"]["turn_origin"], "scheduled")

    def test_two_search_calls_in_one_turn(self):
        self.assertEqual(self.by_id["r2"]["search_rank_in_turn"], 1)
        self.assertEqual(self.by_id["r2"]["search_calls_in_turn"], 2)
        self.assertEqual(self.by_id["c3"]["search_rank_in_turn"], 2)
        self.assertEqual(self.by_id["c3"]["search_calls_in_turn"], 2)
        self.assertEqual(self.by_id["c-text"]["search_rank_in_turn"], 1)
        self.assertEqual(self.by_id["c-text"]["search_calls_in_turn"], 1)
        self.assertIsNone(self.by_id["r-text"]["search_rank_in_turn"])
        self.assertEqual(self.by_id["c3"]["touched"], ["docs/guide.md"])
        self.assertEqual(self.by_id["c3"]["items_outside_prefix"], 1)
        self.assertEqual([f["tool"] for f in self.by_id["r2"]["followups"]],
                         ["conversation_browser", "codebase_search", "Read"])
        self.assertEqual(self.summary["multi_call_turns"], 1)
        self.assertEqual(self.summary["calls_before_first_invite"], 1)

    def test_result_fields(self):
        call = self.by_id["c1"]
        c1_text = codebase_output(["scripts/diagnostic/scan.py", "tests/scan.test.ts"], supplement_from=1)
        self.assertEqual(call["result"], {"is_error": False, "parse": "json",
                                          "chars": len(c1_text), "footer_s": 1.5})
        self.assertEqual(call["duration_ms"], 1000)
        self.assertEqual(call["n"], 2)
        self.assertEqual(call["returned"]["collection_variants"], ["ws-a", "ws-b"])
        self.assertEqual(call["returned"]["flipped_from_largest"], True)
        self.assertEqual(call["returned"]["coverage_pending"], True)
        self.assertEqual(call["returned"]["writer"], "seat-x:ws")
        self.assertEqual([it["path"] for it in call["returned"]["items"]],
                         ["scripts/diagnostic/scan.py", "tests/scan.test.ts"])
        self.assertEqual(call["returned"]["items"][1]["index"], "supplement")
        self.assertEqual(call["returned"]["status"], "success")
        self.assertIsNone(call["items_outside_prefix"])
        self.assertEqual(call["input"], {"query": "census tool use transcripts", "workspace": "D:/Dev/x",
                                         "limit": 10})
        self.assertTrue(call["workspace_explicit"])
        self.assertFalse(call["directory_prefix"])
        self.assertEqual(call["query_profile"]["lang"], "en")
        self.assertEqual(call["week"], "%d-W%02d" % (DAY.isocalendar()[0], DAY.isocalendar()[1]))

    def test_error_zero_result_and_text_mode(self):
        self.assertTrue(self.by_id["c-err"]["result"]["is_error"])
        self.assertIsNone(self.by_id["c-err"]["returned"])
        self.assertEqual(self.by_id["c-zero"]["n"], 0)
        self.assertTrue(self.by_id["c-zero"]["directory_prefix"])
        self.assertEqual(self.by_id["r-text"]["mode_requested"], "text")
        self.assertEqual(self.by_id["r-text"]["returned"]["returned_mode"], "text")
        self.assertFalse(self.by_id["r-text"]["in_scope"])
        self.assertEqual(self.summary["errors"], 1)
        self.assertEqual(self.summary["zero_result"], 1)
        self.assertEqual(self.summary["zero_with_directory_prefix"], 1)
        self.assertEqual(self.summary["fallback_true"], 0)
        self.assertEqual(self.summary["codebase_not_served"], 0)
        self.assertEqual(self.stats["unreadable_timestamps"], 0)
        self.assertEqual({c["seat"] for c in self.calls}, {"seat-test"})
        self.assertEqual(self.summary["seat"], "seat-test")
        self.assertEqual(self.summary["followup_window"], 12)

    def test_rewritten_forked_and_duplicate_records_count_once(self):
        self.assertEqual(self.stats["rewritten_nodes"], 1)
        self.assertEqual(self.stats["uuid_collisions"], 0)
        self.assertEqual(self.stats["forked_uses"], 1)
        self.assertEqual(self.stats["duplicate_results"], 1)
        self.assertEqual(self.stats["orphan_results"], 1)
        self.assertEqual(self.by_id["r1"]["search_calls_in_turn"], 1)

    def test_sub_agent_side_chain_and_excluded_records(self):
        self.assertEqual(self.by_id["c-agent"]["origin"], "subagent")
        self.assertEqual(self.by_id["c-agent"]["session"], SESSION)
        self.assertEqual(self.by_id["c-agent"]["result"]["footer_s"], 0.8)
        self.assertEqual(self.by_id["c-side"]["origin"], "subagent")
        for absent in ("c-old", "c-stale", "c-other", "ghost"):
            self.assertNotIn(absent, self.by_id)

    def test_summary_of_the_returned_items(self):
        self.assertEqual(self.summary["codebase_items"], 7)
        self.assertEqual(self.summary["codebase_test_items"], 1)
        self.assertEqual(self.summary["codebase_multi_variant"], 6)
        self.assertEqual(self.summary["codebase_flipped_variant"], 6)
        self.assertEqual(self.summary["codebase_coverage_pending"], 6)
        self.assertEqual(self.summary["relevance_labels"], {"good": 6, "text-match": 1})
        self.assertEqual(self.summary["index_origin"], {"main": 6, "supplement": 1})
        self.assertEqual(self.summary["codebase_status"], {"success": 6})
        self.assertEqual(self.summary["codebase_text_match_only"], 1)
        self.assertEqual(self.summary["codebase_not_indexed_by_design"], {".ps1": 718, "hidden-dir": 170})
        self.assertEqual(self.summary["directory_prefix_items"], 2)
        self.assertEqual(self.summary["directory_prefix_items_outside"], 1)
        self.assertEqual(self.summary["roosync_human_passages"], 3)
        self.assertEqual(self.summary["roosync_result_hosts"], {"win32": 2})
        self.assertEqual(self.summary["roosync_median_duration_ms"], 1000)
        self.assertEqual(self.summary["roosync_max_duration_ms"], 1000)
        self.assertEqual(self.summary["by_query_lang"], {"en": 9, "fr": 1})
        self.assertEqual(self.summary["workspace_explicit"], 6)
        self.assertEqual(self.summary["directory_prefix"], 2)
        self.assertEqual(self.summary["median_duration_ms"], 1000)
        self.assertEqual(self.summary["p90_footer_s"], 29.0)
        self.assertEqual(self.summary["by_turn_origin"], {"scheduled": 4, "human": 4, "inconnu": 1, "none": 1})

    def test_project_filter(self):
        calls, _, _ = census.run(self.root, [], SINCE, TODAY, 12)
        other = {call["id"]: call for call in calls}["c-other"]
        self.assertEqual(other["origin"], "session")
        self.assertEqual(other["proposal"], "AUTRE-CHEMIN")


class EdgeCaseTestCase(unittest.TestCase):
    """Late result, result in a later file, uuid collision, unreadable file, untrusted labels."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="census-edge-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write_project(self, files):
        for filename, entries in files.items():
            write(self.root / PROJECT / filename, entries)

    def test_a_late_result_is_read_again(self):
        entries = [invite(at(DAY, 0), "human"),
                   assistant(at(DAY, 1), "c-late", CODEBASE, {"query": "late result"})]
        entries += [assistant(at(DAY, 2), "gl-%02d" % i, "Grep", {"pattern": "p%d" % i}) for i in range(13)]
        entries += [assistant(at(DAY, 3), "rd-late", "Read", {"file_path": "docs/late.md"}),
                    invite(at(DAY, 4), "human"),
                    result(at(DAY, 5), "c-late", codebase_output(["docs/late.md"]))]
        self.write_project({SESSION + ".jsonl": entries})
        # whole turn (default): the Read sits 14 calls after the search, beyond a 12-call window
        calls, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        call = calls[0]
        self.assertEqual(call["n"], 1)
        self.assertEqual([f["tool"] for f in call["followups"]], ["Grep"] * 13 + ["Read"])
        self.assertEqual(call["touched"], ["docs/late.md"])
        self.assertEqual(call["proposal"], "RESULTAT-UTILISE")

    def test_a_result_written_into_a_later_file_closes_its_call(self):
        self.write_project({
            SESSION + ".jsonl": [
                invite(at(DAY, 0), "human"),
                assistant(at(DAY, 1), "c-split", CODEBASE, {"query": "split call"}),
            ],
            "22222222-0000-0000-0000-000000000000.jsonl": [
                result(at(DAY, 5), "c-split", codebase_output(["docs/split.md"])),
            ],
        })
        calls, summary, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 12)
        self.assertEqual([c["id"] for c in calls], ["c-split"])
        self.assertEqual(calls[0]["n"], 1)
        self.assertEqual(calls[0]["proposal"], "SANS-SUITE")
        self.assertEqual(stats["orphan_results"], 0)

    def test_a_uuid_repeated_with_another_content_is_counted(self):
        first = assistant(at(DAY, 1), "c-one", CODEBASE, {"query": "first"})
        second = assistant(at(DAY, 2), "c-two", CODEBASE, {"query": "second"})
        second["uuid"] = first["uuid"]
        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "human"), first, second,
            result(at(DAY, 3), "c-one", codebase_output(["a.py"])),
        ]})
        calls, _, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 12)
        self.assertEqual([c["id"] for c in calls], ["c-one"])
        self.assertEqual(stats["rewritten_nodes"], 1)
        self.assertEqual(stats["uuid_collisions"], 1)

    def test_a_file_that_cannot_be_read_whole_is_counted(self):
        self.write_project({SESSION + ".jsonl": [invite(at(DAY, 0), "human")]})
        (self.root / PROJECT / "33333333-0000-0000-0000-000000000000.jsonl").mkdir()
        calls, _, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 12)
        self.assertEqual(stats["files"], 1)
        self.assertEqual(stats["unreadable_files"], 1)

    def test_window_zero_leaves_no_follow_up(self):
        self.write_project({SESSION + ".jsonl": session_lines()})
        calls, _, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 0)
        by_id = {c["id"]: c for c in calls}
        self.assertEqual(by_id["c1"]["followups"], [])
        self.assertEqual(by_id["c1"]["touched"], [])
        self.assertEqual(by_id["c1"]["proposal"], "SANS-SUITE")

    def test_summary_keys_never_carry_a_raw_string(self):
        roosync = json.dumps({
            "status": "SENTINELSTATUS", "actual_search_mode": "SENTINELMODE",
            "current_machine": {"results_count": 1, "recall_budget": {}, "authorship_bins": {}},
            "results": [{"taskId": "t", "task_title": "t", "workspace": "w",
                         "host_os": "SENTINELHOST/with space", "best_score": 0.7, "chunks": []}],
        })
        codebase = json.dumps({
            "status": "SENTINELSTATUS", "results_count": 1,
            "results": [{"file_path": "a.py", "score": 0.5, "relevance": "SENTINELREL"}],
            "not_indexed_by_design": {"kinds": {"/SENTINEL KIND": 3, ".ps1": 718}},
        })
        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "SENTINELORIGIN"),
            assistant(at(DAY, 1), "r-weird", ROOSYNC, {"action": "semantic", "search_query": "weird labels"}),
            result(at(DAY, 2), "r-weird", roosync),
            assistant(at(DAY, 3), "r-unknown-action", ROOSYNC,
                      {"action": "SENTINELACTION", "search_query": "unknown action"}),
            result(at(DAY, 4), "r-unknown-action", roosync_output(["t1"], mode="text")),
            invite(at(DAY, 10), "human"),
            assistant(at(DAY, 11), "c-weird", CODEBASE, {"query": "weird code labels"}),
            result(at(DAY, 12), "c-weird", codebase),
        ]})
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = census.main(["--root", str(self.root), "--project", "roo-extensions",
                                "--since", SINCE.isoformat(), "--until", TODAY.isoformat()])
        self.assertEqual(code, 0)
        self.assertNotIn("SENTINEL", printed.getvalue())
        _, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 12)
        self.assertEqual(summary["by_tool_and_mode"],
                         {"roosync_search:semantic": 1, "roosync_search:other": 1, "codebase_search:semantic": 1})
        self.assertEqual(summary["by_turn_origin"], {"other": 1, "human": 1})
        self.assertEqual(summary["by_returned_mode"], {"other": 1, "semantic": 1})
        self.assertEqual(summary["codebase_status"], {"other": 1})
        self.assertEqual(summary["relevance_labels"], {"other": 1})
        self.assertEqual(summary["roosync_result_hosts"], {"other": 1})
        self.assertEqual(summary["codebase_not_indexed_by_design"], {".ps1": 718, "other": 3})
        self.assertNotIn("SENTINEL", json.dumps(summary))

    def test_the_whole_turn_is_read_by_default(self):
        # the returned item is opened 14 locating calls later: out of reach of a 12-call window
        entries = [invite(at(DAY, 0), "human"),
                   assistant(at(DAY, 1), "c-far", CODEBASE, {"query": "far target"}),
                   result(at(DAY, 2), "c-far", codebase_output(["docs/far.md"]))]
        entries += [assistant(at(DAY, 3 + i), "step-%02d" % i, "Grep", {"pattern": "p%d" % i})
                    for i in range(14)]
        entries.append(assistant(at(DAY, 30), "rd-far", "Read", {"file_path": "docs/far.md"}))
        self.write_project({SESSION + ".jsonl": entries})
        calls, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        self.assertEqual(summary["followup_window"], "whole-turn")
        self.assertEqual(len(calls[0]["followups"]), 15)
        self.assertEqual(calls[0]["touched"], ["docs/far.md"])
        self.assertEqual(calls[0]["proposal"], "RESULTAT-UTILISE")
        bounded, bounded_summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY, 12)
        self.assertEqual(bounded_summary["followup_window"], 12)
        self.assertEqual(len(bounded[0]["followups"]), 12)
        self.assertEqual(bounded[0]["touched"], [])
        self.assertEqual(bounded[0]["proposal"], "AUTRE-CHEMIN")

    def test_a_search_the_tool_did_not_serve_is_an_error(self):
        def output(status):
            return json.dumps({"status": status, "message": "m", "results_count": 0, "results": []}) + \
                "\n[⏱ codebase_search 1.2s]"

        self.write_project({SESSION + ".jsonl": [
            # rendered by the tool with isError: false
            invite(at(DAY, 0), "human"),
            assistant(at(DAY, 1), "c-missing", CODEBASE, {"query": "collection gone"}),
            result(at(DAY, 2), "c-missing", output("collection_not_found")),
            invite(at(DAY, 10), "human"),
            assistant(at(DAY, 11), "c-embed", CODEBASE, {"query": "embeddings down"}),
            result(at(DAY, 12), "c-embed", output("embedding_unreachable"), is_error=True),
            invite(at(DAY, 20), "human"),
            assistant(at(DAY, 21), "c-zero", CODEBASE, {"query": "served but empty"}),
            result(at(DAY, 22), "c-zero", codebase_output([])),
            invite(at(DAY, 30), "human"),
            assistant(at(DAY, 31), "r-empty", ROOSYNC, {"action": "semantic", "search_query": "no task"}),
            result(at(DAY, 32), "r-empty", roosync_output([])),
            invite(at(DAY, 40), "human"),
            assistant(at(DAY, 41), "c-nostatus", CODEBASE, {"query": "a status the tool does not name"}),
            result(at(DAY, 42), "c-nostatus", output("SENTINELSTATUS")),
        ]})
        calls, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        by_id = {c["id"]: c for c in calls}
        self.assertFalse(by_id["c-missing"]["result"]["is_error"])
        self.assertEqual(by_id["c-missing"]["proposal"], "ERREUR")
        self.assertEqual(by_id["c-embed"]["proposal"], "ERREUR")
        self.assertEqual(by_id["c-nostatus"]["proposal"], "ERREUR")
        self.assertEqual(by_id["c-zero"]["proposal"], "ZERO-RESULTAT")
        self.assertEqual(by_id["r-empty"]["proposal"], "ZERO-RESULTAT")
        self.assertEqual(summary["codebase_not_served"], 3)
        self.assertEqual(summary["by_proposal"], {"ERREUR": 3, "ZERO-RESULTAT": 2})
        # the searches that did not run are neither errors of the transport nor zero results
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["zero_result"], 2)
        self.assertEqual(summary["codebase_status"],
                         {"collection_not_found": 1, "embedding_unreachable": 1, "success": 1, "other": 1})
        self.assertNotIn("SENTINEL", json.dumps(summary))

    def test_a_response_without_a_success_status_is_not_a_served_zero(self):
        def output(obj):
            return json.dumps(obj) + "\n[⏱ codebase_search 0.9s]"

        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "human"),
            assistant(at(DAY, 1), "c-nostatus", CODEBASE, {"query": "no status at all"}),
            result(at(DAY, 2), "c-nostatus", output({"results_count": 0, "results": []})),
            assistant(at(DAY, 3), "c-badstatus", CODEBASE, {"query": "status is not a string"}),
            result(at(DAY, 4), "c-badstatus", output({"status": 7, "results_count": 0, "results": []})),
            invite(at(DAY, 10), "human"),
            assistant(at(DAY, 11), "r-zero", ROOSYNC, {"action": "semantic", "search_query": "roosync zero"}),
            result(at(DAY, 12), "r-zero", roosync_output([])),
        ]})
        calls, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        by_id = {c["id"]: c for c in calls}
        # undecided: neither ERREUR nor a served zero -- the proposal follows served()
        # (ai-01 review of rx#5578, P2: a missing status still came out ZERO-RESULTAT)
        self.assertFalse(census.served(by_id["c-nostatus"]))
        self.assertEqual(by_id["c-nostatus"]["proposal"], "INDECIS")
        self.assertEqual(by_id["c-badstatus"]["proposal"], "INDECIS")
        self.assertEqual(summary["by_proposal"], {"INDECIS": 2, "ZERO-RESULTAT": 1})
        self.assertEqual(summary["codebase_not_served"], 0)
        self.assertEqual(summary["zero_result"], 1)
        self.assertEqual(summary["codebase_status"], {"none": 1, "other": 1})

    def test_the_seat_is_the_local_computer_name_by_default(self):
        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "human"),
            assistant(at(DAY, 1), "c-seat", CODEBASE, {"query": "seat"}),
            result(at(DAY, 2), "c-seat", codebase_output(["a.py"])),
        ]})
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2026"}):
            calls, summary, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
            self.assertEqual(census.default_seat(), "myia-po-2026")
        self.assertEqual(calls[0]["seat"], "myia-po-2026")
        self.assertEqual(summary["seat"], "myia-po-2026")
        # without COMPUTERNAME the host name is read
        with mock.patch.dict(os.environ, {"COMPUTERNAME": ""}), \
                mock.patch.object(census.platform, "node", return_value="Host-Example"):
            self.assertEqual(census.default_seat(), "host-example")
        # a name that is not a plain short token is not stamped at all
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "seat with space"}):
            _, unnamed, _ = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        self.assertIsNone(unnamed["seat"])

    def test_a_record_without_a_readable_timestamp_is_counted(self):
        def unstamped_call(use_id):
            entry = assistant(at(DAY, 1), use_id, CODEBASE, {"query": "no timestamp"})
            del entry["timestamp"]
            return entry

        misstamped = assistant(at(DAY, 2), "c-misstamped", CODEBASE, {"query": "bad timestamp"})
        misstamped["timestamp"] = "not a date"
        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "human"), unstamped_call("c-unstamped"), misstamped,
            assistant(at(DAY, 3), "c-dated", CODEBASE, {"query": "dated call"}),
            result(at(DAY, 4), "c-dated", codebase_output(["a.py"])),
        ]})
        calls, _, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        self.assertEqual([c["id"] for c in calls], ["c-dated"])
        self.assertEqual(stats["unreadable_timestamps"], 2)
        # the counts of the files are summed
        self.write_project({"22222222-0000-0000-0000-000000000000.jsonl": [unstamped_call("c-other-file")]})
        _, _, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        self.assertEqual(stats["files"], 2)
        self.assertEqual(stats["unreadable_timestamps"], 3)
        # a dated record outside the window is skipped as before, not counted
        self.write_project({SESSION + ".jsonl": [
            invite(at(DAY, 0), "human"),
            assistant(at(OLD, 0), "c-old", CODEBASE, {"query": "out of window"}),
            result(at(OLD, 1), "c-old", codebase_output(["old.py"])),
        ]})
        _, _, stats = census.run(self.root, ["roo-extensions"], SINCE, TODAY)
        self.assertEqual(stats["unreadable_timestamps"], 1)


class CommandLineTestCase(FixtureTestCase):

    def run_cli(self, root, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = census.main(["--root", str(root), "--project", "roo-extensions",
                                "--since", SINCE.isoformat(), "--until", TODAY.isoformat()] + list(extra))
        return code, out.getvalue()

    def test_default_output_prints_counts_only(self):
        code, out = self.run_cli(self.root)
        self.assertEqual(code, 0)
        self.assertIn("in scope (semantic) 10", out)
        self.assertIn("RESULTAT-UTILISE", out)
        self.assertIn("unreadable timestamps: 0", out)
        self.assertIn("follow-up read after each search call: the whole turn", out)
        self.assertIn("codebase_search not served: 0", out)
        self.assertNotIn(SENTINEL, out)
        self.assertNotIn("census tool use transcripts", out)
        self.assertNotIn("scan.py", out)

    def test_table_prints_the_cut_query(self):
        code, out = self.run_cli(self.root, "--table", "--query-chars", "9")
        self.assertEqual(code, 0)
        self.assertIn(SENTINEL[:9], out)
        self.assertNotIn(SENTINEL[9:], out)
        self.assertIn("census to", out)
        self.assertNotIn("census tool", out)

    def test_out_writes_the_full_records(self):
        out_dir = Path(self._tmp.name) / "out"
        code, _ = self.run_cli(self.root, "--out", str(out_dir), "--seat", "myia-po-2026")
        self.assertEqual(code, 0)
        lines = (out_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 11)
        self.assertEqual(json.loads(lines[0])["id"], "c1")
        self.assertEqual({json.loads(line)["seat"] for line in lines}, {"myia-po-2026"})
        written = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(written["issue"], 5564)
        self.assertEqual(written["summary"]["calls_in_scope"], 10)
        self.assertEqual(written["summary"]["seat"], "myia-po-2026")
        self.assertEqual(written["summary"]["followup_window"], "whole-turn")
        self.assertEqual(written["window"], "whole-turn")

    def test_window_bounds_the_follow_up_and_is_written_as_given(self):
        out_dir = Path(self._tmp.name) / "out-window"
        code, _ = self.run_cli(self.root, "--out", str(out_dir), "--window", "12")
        self.assertEqual(code, 0)
        written = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(written["window"], 12)
        self.assertEqual(written["summary"]["followup_window"], 12)

    def test_the_default_seat_of_the_cli_is_the_local_computer_name(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2026"}):
            code, out = self.run_cli(self.root)
        self.assertEqual(code, 0)
        self.assertIn("seat: myia-po-2026", out)

    def test_a_seat_name_that_is_not_a_plain_token_is_refused(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(SystemExit) as raised:
            census.main(["--root", str(self.root), "--project", "roo-extensions",
                         "--seat", "seat/with slash"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("nom de siège attendu", out.getvalue())

    def test_exit_2_when_nothing_is_measured(self):
        missing = Path(self._tmp.name) / "absent"
        code, out = self.run_cli(missing)
        self.assertEqual(code, 2)
        self.assertIn("unreadable", out)
        empty = Path(self._tmp.name) / "empty"
        empty.mkdir()
        code, out = self.run_cli(empty)
        self.assertEqual(code, 2)
        self.assertIn("nothing measured", out)

    def test_exit_2_when_since_is_after_until(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = census.main(["--root", str(self.root), "--project", "roo-extensions",
                                "--since", TODAY.isoformat(), "--until", SINCE.isoformat()])
        self.assertEqual(code, 2)
        self.assertIn("--since is after --until", out.getvalue())

    def test_out_overwrites_the_previous_files(self):
        out_dir = Path(self._tmp.name) / "out-overwrite"
        out_dir.mkdir()
        (out_dir / "calls.jsonl").write_text("stale\n", encoding="utf-8")
        code, _ = self.run_cli(self.root, "--out", str(out_dir))
        self.assertEqual(code, 0)
        lines = (out_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 11)


class HelpersTestCase(unittest.TestCase):

    def test_short_name(self):
        self.assertEqual(census.short_name(CODEBASE), "codebase_search")
        self.assertEqual(census.short_name("Read"), "Read")
        self.assertEqual(census.short_name(None), "")

    def test_parse_json_output_strips_the_footer(self):
        obj, footer = census.parse_json_output('{"a": 1}\n[⏱ codebase_search 1.5s]\n')
        self.assertEqual(obj, {"a": 1})
        self.assertEqual(footer, 1.5)
        obj, footer = census.parse_json_output("no json here")
        self.assertIsNone(obj)
        self.assertIsNone(footer)

    def test_is_invite(self):
        self.assertTrue(census.is_invite({"turnOrigin": "scheduled"}, "x"))
        self.assertTrue(census.is_invite({"turnOrigin": "human"}, "x"))
        self.assertTrue(census.is_invite({}, "find the census script"))
        self.assertFalse(census.is_invite({"turnOrigin": "task_notification"}, ""))
        self.assertFalse(census.is_invite({"turnOrigin": "peer"}, ""))
        self.assertFalse(census.is_invite({"isMeta": True}, "x"))
        self.assertFalse(census.is_invite({}, "<task-notification>done"))
        self.assertFalse(census.is_invite({}, "  <system-reminder>r</system-reminder>"))

    def test_touches(self):
        item = {"path": "scripts/diagnostic/scan.py"}
        self.assertTrue(census.touches(item, {"file": "D:/x/scripts/diagnostic/scan.py"}))
        self.assertTrue(census.touches(item, {"file": "D:\\x\\scripts\\diagnostic\\scan.py"}))
        self.assertFalse(census.touches(item, {"file": "D:/x/scripts/diagnostic/other.py"}))
        self.assertTrue(census.touches(item, {"glob_tail": "/scan.py"}))
        self.assertFalse(census.touches(item, {"glob_tail": ".py"}))
        self.assertTrue(census.touches(item, {"command": "python scripts/Diagnostic/scan.py --x"}))
        self.assertFalse(census.touches(item, {"command": "git status"}))
        self.assertTrue(census.touches({"task": "abc123"}, {"task": "abc123#2"}))
        self.assertFalse(census.touches({"task": "abc123"}, {"task": "abc12"}))

    def test_query_profile(self):
        self.assertEqual(census.query_profile("recherche des appels de recherche"),
                         {"lang": "fr", "keywords": 5, "french_stopwords": 2})
        self.assertEqual(census.query_profile("census of the search calls")["lang"], "en")
        self.assertEqual(census.query_profile("")["lang"], "aucun-mot")

    def test_dates_are_read_in_utc(self):
        self.assertEqual(census.to_date("2026-12-01T23:30:00-02:00"), datetime.date(2026, 12, 2))
        self.assertEqual(census.to_date("2026-12-01T23:30:00Z"), datetime.date(2026, 12, 1))
        self.assertEqual(census.to_date("2026-12-01T23:30:00"), datetime.date(2026, 12, 1))
        self.assertIsNone(census.to_date("not a date"))
        self.assertIsNone(census.to_date(None))
        self.assertEqual(census.delta_ms("2026-12-01T23:30:00-02:00", "2026-12-02T01:30:01Z"), 1000)

    def test_malformed_footer_is_not_a_reading(self):
        obj, footer = census.parse_json_output('{"a": 1}\n[⏱ tool 1..5s]')
        self.assertEqual(obj, {"a": 1})
        self.assertIsNone(footer)

    def test_categories_bucket_unknown_values(self):
        self.assertEqual(census.cat("good", census.RELEVANCE_LABELS), "good")
        self.assertEqual(census.cat("SENTINEL", census.RELEVANCE_LABELS), "other")
        self.assertEqual(census.cat(None, census.RELEVANCE_LABELS), "none")
        self.assertEqual(census.token("myia-po-2026-win32-x64"), "myia-po-2026-win32-x64")
        self.assertEqual(census.token("C:/Users/secret"), "other")
        self.assertEqual(census.token(""), "other")
        self.assertEqual(census.token(None), "none")
        self.assertEqual(census.design_kinds({".ps1": 718, "/bad key": 3, "x": "n"}),
                         {".ps1": 718, "other": 3})

    def test_cap_keeps_the_head_of_a_long_value(self):
        self.assertEqual(len(census.cap("x" * 1000)), census.VALUE_CHARS + 1)
        self.assertEqual(census.cap("short"), "short")

    def test_seat_names_are_plain_tokens(self):
        self.assertEqual(census.seat_token("MYIA-PO-2026"), "myia-po-2026")
        self.assertEqual(census.seat_token(" seat-x "), "seat-x")
        self.assertIsNone(census.seat_token("seat with space"))
        self.assertIsNone(census.seat_token("C:/seat"))
        self.assertIsNone(census.seat_token(""))
        self.assertIsNone(census.seat_token(None))
        self.assertIsNone(census.seat_token("x" * 41))


def rename_tools(value, replacements):
    """Replace the tool names of a fixture, everywhere they appear (#5914)."""
    if isinstance(value, str):
        return replacements.get(value, value)
    if isinstance(value, list):
        return [rename_tools(item, replacements) for item in value]
    if isinstance(value, dict):
        return {key: rename_tools(item, replacements) for key, item in value.items()}
    return value


class SplitNamesTestCase(unittest.TestCase):
    """#5914: the three search tools called under the name of the split server (#2190).

    The census reads the short name of a tool, so the same session must give the same
    census under the historical name and under the name the seats will use after the split.
    """

    REPLACEMENTS = {CODEBASE: CODEBASE_SPLIT, ROOSYNC: ROOSYNC_SPLIT, BROWSER: BROWSER_SPLIT}

    def _root(self, replacements):
        tmp = tempfile.TemporaryDirectory(prefix="census-split-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        project = root / PROJECT
        write(project / (SESSION + ".jsonl"), rename_tools(session_lines(), replacements))
        write(project / SESSION / "subagents" / (AGENT + ".jsonl"), rename_tools(agent_lines(), replacements))
        return root

    def test_the_census_of_the_split_names_equals_the_census_of_the_historical_name(self):
        reference = self._root({})
        split = self._root(self.REPLACEMENTS)
        _, want, _ = census.run(reference, ["roo-extensions"], SINCE, TODAY, 12, seat="seat-test")
        _, got, _ = census.run(split, ["roo-extensions"], SINCE, TODAY, 12, seat="seat-test")
        self.assertGreater(want["calls_total"], 0)
        self.assertEqual(got, want)

    def test_the_short_name_is_the_same_under_both_names(self):
        self.assertEqual(census.short_name(CODEBASE_SPLIT), census.short_name(CODEBASE))
        self.assertEqual(census.short_name(ROOSYNC_SPLIT), census.short_name(ROOSYNC))
        self.assertEqual(census.short_name(BROWSER_SPLIT), census.short_name(BROWSER))


if __name__ == "__main__":
    unittest.main()
