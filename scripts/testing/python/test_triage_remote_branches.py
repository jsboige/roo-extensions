#!/usr/bin/env python3
"""Tests for triage-remote-branches.py (#5947).

unittest style, so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up. Everything runs against recorded
answers: a fake `gh` serves the GraphQL pages, a fake `git` serves the bundle
steps. No network, no token, nothing written outside a temp dir.
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "git", "triage-remote-branches.py",
)
_SPEC = importlib.util.spec_from_file_location("triage_remote_branches", _SCRIPT)
organ = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(organ)

REPO = "jsboige/claudish"
UPSTREAM = "jsboige/roo-extensions"


def _pr(number, state, merged=False, head="aaa", name="wt/x", repository=None):
    node = {"number": number, "state": state, "merged": merged,
            "headRefOid": head, "headRefName": name}
    if repository:
        node["repository"] = {"nameWithOwner": repository}
    return node


def _node(name, tip, prs=None, total=None):
    return {
        "name": name,
        "target": {"oid": tip},
        "associatedPullRequests": {
            "totalCount": total if total is not None else len(prs or []),
            "nodes": prs or [],
        },
    }


def _repo_payload(nodes, default="main", is_fork=False, parent=None, has_next=False, cursor=None):
    return {
        "repository": {
            "defaultBranchRef": {"name": default},
            "isFork": is_fork,
            "parent": {"nameWithOwner": parent} if parent else None,
            "refs": {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
            },
        }
    }


class FakeGh:
    """Answers the shapes of `gh api` the script calls, and records them."""

    def __init__(self, pages=None, upstream_pages=None, fail_page=None,
                 deep_pages=None, ref_tips=None):
        self.pages = list(pages or [])
        self.upstream_pages = list(upstream_pages or [])
        self.fail_page = fail_page
        self.deep_pages = deep_pages or {}
        self.ref_tips = ref_tips or {}
        self.calls = []
        self.deleted = []
        self._branch_calls = 0
        self._upstream_calls = 0

    def __call__(self, args, timeout=120):
        self.calls.append(list(args))
        if args and args[0] == "graphql":
            query = ""
            for index, item in enumerate(args):
                if item == "-f" and index + 1 < len(args) and args[index + 1].startswith("query="):
                    query = args[index + 1][len("query="):]
            variables = {}
            for index, item in enumerate(args):
                if item.startswith("-f") and index + 1 < len(args):
                    key, _, value = args[index + 1].partition("=")
                    variables[key] = value
            if "associatedPullRequests(first:50)" in query:
                branch = variables.get("branch", "")
                return {"data": self.deep_pages.get(branch, {
                    "repository": {"ref": {"associatedPullRequests": {"totalCount": 0, "nodes": []}}},
                })}
            if "associatedPullRequests" not in query:
                return self._upstream()
            return self._branch()
        if "-X" in args and "DELETE" in args:
            self.deleted.append(args[-1])
            return {}
        if "/git/ref/heads/" in args[0]:
            branch = args[0].split("/git/ref/heads/", 1)[1]
            return {"object": {"sha": self.ref_tips.get(branch, "")}}
        raise AssertionError("appel gh inattendu: %r" % (args,))

    def _branch(self):
        index = self._branch_calls
        self._branch_calls += 1
        if self.fail_page is not None and index == self.fail_page:
            raise organ.GhError("page %d: boom" % (index + 1))
        if index >= len(self.pages):
            raise organ.GhError("page %d: plus de pages" % (index + 1))
        return {"data": self.pages[index]}

    def _upstream(self):
        index = self._upstream_calls
        self._upstream_calls += 1
        if index >= len(self.upstream_pages):
            raise organ.GhError("amont: plus de pages")
        return {"data": self.upstream_pages[index]}


class FakeGit:
    """git -C ... : bundle verify et list-heads peuvent etre faits echouer.

    `create` ecrit un fichier (pour que le test puisse relire ce qui reste
    sur le disque) et note les octets recus sur l'entree standard.
    """

    def __init__(self, verify_ok=True, heads=None, list_heads_ok=True):
        self.verify_ok = verify_ok
        self.heads = heads or {}
        self.list_heads_ok = list_heads_ok
        self.calls = []
        self.stdin = []

    def __call__(self, args, local_repo=".", timeout=300, stdin_bytes=None):
        self.calls.append(list(args))
        self.stdin.append(stdin_bytes)
        if "create" in args:
            path = args[args.index("create") + 1]
            with open(path, "wb") as handle:
                handle.write(b"fake-bundle")
        if "verify" in args:
            return (0, "ok", "") if self.verify_ok else (1, "", "bundle corrupt")
        if "list-heads" in args:
            if not self.list_heads_ok:
                return (1, "", "list-heads refuse")
            text = "".join("%s %s\n" % (sha, ref) for ref, sha in self.heads.items())
            return (0, text, "")
        return (0, "", "")


class ClassTest(unittest.TestCase):
    """Chaque classe a une reponse enregistree (#5947)."""

    def _classify(self, nodes, **kwargs):
        meta = kwargs.pop("meta", organ.RepoMeta(default_branch="main"))
        branch = organ.Branch(nodes["name"], nodes["target"]["oid"],
                              [organ.PullRequest(p["number"], p["state"], p["merged"],
                                                 p["headRefOid"], p["headRefName"],
                                                 (p.get("repository") or {}).get("nameWithOwner", ""))
                               for p in nodes["associatedPullRequests"]["nodes"]])
        return organ.classify_branch(branch, meta, kwargs.pop("keep", []),
                                     kwargs.pop("upstream", {}), kwargs.pop("repo", ""))

    def test_default_branch_is_protected(self):
        klass, proof, _ = self._classify(_node("main", "tip1"), meta=organ.RepoMeta(default_branch="main"))
        self.assertEqual(klass, organ.CLASS_PROTECTED)
        self.assertIn("default", proof)

    def test_keep_pattern_is_protected(self):
        klass, proof, _ = self._classify(_node("release/2.0", "tip1"), keep=["release/*"])
        self.assertEqual(klass, organ.CLASS_PROTECTED)
        self.assertIn("keep:release/*", proof)

    def test_open_pull_request(self):
        node = _node("wt/open", "tip2", [_pr(12, "OPEN")])
        klass, proof, number = self._classify(node)
        self.assertEqual(klass, organ.CLASS_OPEN)
        self.assertEqual(number, 12)
        self.assertIn("#12", proof)

    def test_fork_mirror(self):
        node = _node("feature", "tip3")
        meta = organ.RepoMeta(default_branch="main", is_fork=True, parent=UPSTREAM)
        klass, proof, _ = self._classify(node, meta=meta, upstream={"feature": "tip3"})
        self.assertEqual(klass, organ.CLASS_MIRROR)
        self.assertIn(UPSTREAM, proof)

    def test_fork_with_other_tip_is_not_mirror(self):
        node = _node("feature", "tip3")
        meta = organ.RepoMeta(default_branch="main", is_fork=True, parent=UPSTREAM)
        klass, _proof, _ = self._classify(node, meta=meta, upstream={"feature": "other"})
        self.assertNotEqual(klass, organ.CLASS_MIRROR)

    def test_delivered_when_head_is_exactly_the_tip(self):
        node = _node("wt/done", "tip4", [_pr(21, "MERGED", merged=True, head="tip4")])
        klass, proof, number = self._classify(node)
        self.assertEqual(klass, organ.CLASS_DELIVERED)
        self.assertEqual(number, 21)
        self.assertIn("merged", proof)

    def test_moved_when_the_tip_moved_after_the_merge(self):
        node = _node("wt/done", "tip5", [_pr(22, "MERGED", merged=True, head="old-tip")])
        klass, proof, number = self._classify(node)
        self.assertEqual(klass, organ.CLASS_MOVED)
        self.assertEqual(number, 22)
        self.assertIn("tip5", proof)

    def test_closed_without_merge(self):
        node = _node("wt/closed", "tip6", [_pr(23, "CLOSED", merged=False)])
        klass, proof, number = self._classify(node)
        self.assertEqual(klass, organ.CLASS_CLOSED)
        self.assertEqual(number, 23)
        self.assertIn("closed", proof)

    def test_no_pull_request(self):
        klass, proof, number = self._classify(_node("lonely", "tip7"))
        self.assertEqual(klass, organ.CLASS_NO_PR)
        self.assertIsNone(number)
        self.assertIn("no pull request", proof)

    def test_open_wins_over_merged(self):
        node = _node("wt/both", "tip8", [_pr(31, "MERGED", merged=True, head="old"), _pr(32, "OPEN")])
        klass, _proof, number = self._classify(node)
        self.assertEqual(klass, organ.CLASS_OPEN)
        self.assertEqual(number, 32)

    def test_the_proof_names_the_repository_that_carries_the_pull_request(self):
        """Sur un fork, la PR peut venir du depot amont : c'est LUI qui est nomme."""
        node = _node("up29/first-event-watchdog", "tip10",
                     [_pr(355, "CLOSED", merged=False, repository="MadAppGang/claudish")])
        klass, proof, number = self._classify(node, repo=REPO)
        self.assertEqual(klass, organ.CLASS_CLOSED)
        self.assertEqual(number, 355)
        self.assertIn("(MadAppGang/claudish)", proof)
        self.assertNotIn(REPO, proof)

    def test_the_proof_falls_back_on_the_repository_of_the_branch(self):
        node = _node("wt/closed", "tip6", [_pr(23, "CLOSED", merged=False)])
        _klass, proof, _number = self._classify(node, repo=REPO)
        self.assertIn("(%s)" % REPO, proof)


class ReadTest(unittest.TestCase):
    """Lecture : pages, pannes, manifeste."""

    def test_counts_and_manifest(self):
        pages = [_repo_payload([
            _node("main", "t1"),
            _node("wt/open", "t2", [_pr(41, "OPEN")]),
            _node("wt/done", "t3", [_pr(42, "MERGED", merged=True, head="t3")]),
        ])]
        fake = FakeGh(pages=pages)
        with tempfile.TemporaryDirectory() as tmp:
            manifest = os.path.join(tmp, "manifest.tsv")
            out = io.StringIO()
            with mock.patch.object(organ, "run_gh", fake), redirect_stdout(out):
                code = organ.main(["--repo", REPO, "--manifest", manifest])
            self.assertEqual(code, organ.EXIT_OK)
            body = open(manifest, encoding="utf-8").read()
        self.assertIn("wt/open", body)
        self.assertIn(organ.CLASS_DELIVERED, body)
        self.assertIn("1", out.getvalue())

    def test_a_failing_page_is_named_and_the_exit_is_not_a_success(self):
        pages = [
            _repo_payload([_node("main", "t1")], has_next=True, cursor="CUR1"),
            _repo_payload([_node("wt/x", "t2")]),
        ]
        fake = FakeGh(pages=pages, fail_page=1)
        err = io.StringIO()
        with mock.patch.object(organ, "run_gh", fake), redirect_stderr(err):
            code = organ.main(["--repo", REPO])
        self.assertEqual(code, organ.EXIT_UNREADABLE)
        self.assertIn("ILLISIBLE", err.getvalue())

    def test_a_truncated_pr_list_is_read_deeper(self):
        node = _node("wt/many", "t1", [_pr(1, "OPEN")], total=11)
        pages = [_repo_payload([node])]
        deep = {"refs/heads/wt/many": {"repository": {"ref": {"associatedPullRequests": {
            "totalCount": 11,
            "nodes": [_pr(1, "OPEN")] + [_pr(i, "CLOSED") for i in range(2, 12)],
        }}}}}
        fake = FakeGh(pages=pages, deep_pages=deep)
        with mock.patch.object(organ, "run_gh", fake):
            meta, branches, unreadable = organ.read_branches(REPO)
        self.assertEqual(unreadable, [])
        self.assertEqual(len(branches[0].prs), 11)

    def test_the_query_asks_for_the_repository_of_each_pull_request(self):
        """La preuve doit nommer le depot QUI PORTE la PR : la requete le
        demande, et le noeud est lu."""
        pages = [_repo_payload([
            _node("up29/first-event-watchdog", "t1",
                  [_pr(355, "CLOSED", merged=False, repository="MadAppGang/claudish")]),
        ])]
        fake = FakeGh(pages=pages)
        with mock.patch.object(organ, "run_gh", fake):
            meta, branches, unreadable = organ.read_branches(REPO)
        self.assertEqual(unreadable, [])
        queries = " ".join(item for call in fake.calls for item in call)
        self.assertIn("repository{nameWithOwner}", queries)
        self.assertEqual(branches[0].prs[0].repository, "MadAppGang/claudish")


class ApplyTest(unittest.TestCase):
    """--apply : les quatre gardes de la revue du 29/12 (ai-01)."""

    def _rows(self):
        return [organ.Row("wt/done", "tip9", 51, organ.CLASS_DELIVERED, "pr#51 merged head=tip9")]

    def _heads(self, sha="tip9", branch="wt/done"):
        return {"refs/triage/%s" % branch: sha}

    def _run_apply(self, rows, git, gh):
        """Applique dans un dossier temporaire : rien n'est ecrit dans le depot."""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(organ, "run_git", git), \
                    mock.patch.object(organ, "run_gh", gh):
                return organ.apply_deletions(rows, REPO, tmp)

    def test_apply_deletes_nothing_when_the_bundle_does_not_verify(self):
        rows = self._rows()
        git = FakeGit(verify_ok=False)
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        results = self._run_apply(rows, git, gh)
        self.assertEqual(gh.deleted, [])
        self.assertFalse(results[0]["deleted"])
        self.assertIn("bundle verify", results[0]["reason"])

    def test_apply_deletes_when_the_bundle_verifies_and_the_tip_matches(self):
        rows = self._rows()
        git = FakeGit(verify_ok=True, heads=self._heads())
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        results = self._run_apply(rows, git, gh)
        self.assertTrue(results[0]["deleted"])
        self.assertEqual(len(gh.deleted), 1)
        self.assertIn("wt/done", gh.deleted[0])

    def test_apply_refuses_when_the_tip_moved(self):
        rows = self._rows()
        git = FakeGit(verify_ok=True, heads=self._heads())
        gh = FakeGh(ref_tips={"wt/done": "other-tip"})
        results = self._run_apply(rows, git, gh)
        self.assertEqual(gh.deleted, [])
        self.assertIn("tip deplace", results[0]["reason"])

    def test_apply_refuses_when_the_bundle_holds_another_sha(self):
        """Un bundle VALIDE d'un autre depot : le SHA ne vaut pas le tip lu."""
        rows = self._rows()
        git = FakeGit(verify_ok=True, heads=self._heads(sha="sha-d-autre-depot"))
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        results = self._run_apply(rows, git, gh)
        self.assertEqual(gh.deleted, [])
        self.assertFalse(results[0]["deleted"])
        self.assertIn("SHA du bundle", results[0]["reason"])

    def test_apply_refuses_when_the_branch_is_absent_from_the_bundle(self):
        rows = self._rows()
        git = FakeGit(verify_ok=True, heads={})
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        results = self._run_apply(rows, git, gh)
        self.assertEqual(gh.deleted, [])
        self.assertIn("absent du bundle", results[0]["reason"])

    def test_one_bundle_serves_the_whole_batch(self):
        """Un seul fichier pour tout le lot : `a/b` et `a_b` ne se marchent plus dessus."""
        rows = [organ.Row("a/b", "tipA", 61, organ.CLASS_DELIVERED, "pr#61"),
                organ.Row("a_b", "tipB", 62, organ.CLASS_DELIVERED, "pr#62")]
        git = FakeGit(verify_ok=True, heads={"refs/triage/a/b": "tipA",
                                             "refs/triage/a_b": "tipB"})
        gh = FakeGh(ref_tips={"a/b": "tipA", "a_b": "tipB"})
        results = self._run_apply(rows, git, gh)
        creates = [call for call in git.calls if "create" in call]
        self.assertEqual(len(creates), 1)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(entry["deleted"] for entry in results))
        self.assertEqual(results[0]["bundle"], results[1]["bundle"])
        self.assertEqual(len(gh.deleted), 2)

    def test_an_unreadable_list_blocks_every_deletion(self):
        """Garde 1 : une liste illisible non vide interdit TOUTE suppression."""
        pages = [
            _repo_payload([_node("main", "t1")], has_next=True, cursor="CUR1"),
            _repo_payload([_node("wt/x", "t2")]),
        ]
        fake = FakeGh(pages=pages, fail_page=1)
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(organ, "run_gh", fake), redirect_stderr(err):
                code = organ.main(["--repo", REPO, "--apply", "--bundle-dir", tmp])
        self.assertEqual(code, organ.EXIT_APPLY_INCOMPLETE)
        self.assertEqual(fake.deleted, [])
        self.assertIn("SUPPRESSION REFUSEE", err.getvalue())

    def test_a_hash_in_a_branch_name_is_escaped_in_the_url(self):
        rows = [organ.Row("fix#2", "tipH", 63, organ.CLASS_DELIVERED, "pr#63")]
        git = FakeGit(verify_ok=True, heads={"refs/triage/fix#2": "tipH"})
        gh = FakeGh(ref_tips={"fix%232": "tipH"})
        results = self._run_apply(rows, git, gh)
        self.assertTrue(results[0]["deleted"])
        self.assertEqual(len(gh.deleted), 1)
        self.assertIn("fix%232", gh.deleted[0])
        self.assertNotIn("fix#2", gh.deleted[0])

    def test_apply_needs_a_bundle_dir(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = organ.main(["--repo", REPO, "--apply"])
        self.assertEqual(code, organ.EXIT_USAGE)
        self.assertIn("--bundle-dir", err.getvalue())

    def test_two_runs_leave_two_readable_backups(self):
        """Revue ai-01 du 29/12 : un second passage n'ecrase pas la sauvegarde
        du premier. Les DEUX bundles restent lisibles."""
        rows = self._rows()
        stamps = iter(["RUN1", "RUN2"])
        git = FakeGit(verify_ok=True, heads=self._heads())
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(organ, "utc_stamp", lambda: next(stamps)), \
                    mock.patch.object(organ, "run_git", git), \
                    mock.patch.object(organ, "run_gh", gh):
                first = organ.apply_deletions(rows, REPO, tmp)
                second = organ.apply_deletions(rows, REPO, tmp)
            bundles = [entry["bundle"] for entry in first + second]
            self.assertEqual(len(set(bundles)), 2)
            for path in bundles:
                self.assertTrue(os.path.exists(path), path)
        self.assertTrue(first[0]["deleted"])
        self.assertTrue(second[0]["deleted"])
        self.assertEqual(len(gh.deleted), 2)

    def test_an_existing_bundle_path_is_refused(self):
        """Un chemin deja pris est refuse : rien n'est ecrase, rien n'est
        supprime."""
        rows = self._rows()
        git = FakeGit(verify_ok=True, heads=self._heads())
        gh = FakeGh(ref_tips={"wt/done": "tip9"})
        with tempfile.TemporaryDirectory() as tmp:
            path = organ.bundle_path(tmp, REPO, "FIXED")
            with open(path, "wb") as handle:
                handle.write(b"ancienne sauvegarde")
            with mock.patch.object(organ, "utc_stamp", lambda: "FIXED"), \
                    mock.patch.object(organ, "run_git", git), \
                    mock.patch.object(organ, "run_gh", gh):
                results = organ.apply_deletions(rows, REPO, tmp)
            with open(path, "rb") as handle:
                kept = handle.read()
        self.assertEqual(gh.deleted, [])
        self.assertFalse(results[0]["deleted"])
        self.assertIn("deja existant", results[0]["reason"])
        self.assertEqual(kept, b"ancienne sauvegarde")

    def test_a_batch_longer_than_the_windows_limit_goes_through_stdin(self):
        """35 000 caracteres de refs ne passent pas sous Windows (32 767) : les
        refs vont par l'entree standard, en octets."""
        rows = [organ.Row("wt/%s" % ("n" * 120 + str(i)), "tip%d" % i, 100 + i,
                          organ.CLASS_DELIVERED, "pr#%d" % (100 + i))
                for i in range(300)]
        naive = sum(len("refs/triage/%s" % row.name) for row in rows)
        self.assertGreater(naive, 32767)
        git = FakeGit(verify_ok=True, heads={})
        gh = FakeGh()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(organ, "run_git", git), \
                    mock.patch.object(organ, "run_gh", gh):
                organ.apply_deletions(rows, REPO, tmp)
        creates = [index for index, call in enumerate(git.calls) if "create" in call]
        self.assertEqual(len(creates), 1)
        argv = git.calls[creates[0]]
        self.assertLess(sum(len(part) for part in argv), 32767)
        self.assertIn("--stdin", argv)
        payload = git.stdin[creates[0]]
        self.assertIsInstance(payload, bytes)
        self.assertNotIn(b"\r", payload)
        self.assertEqual(len(payload.decode("utf-8").strip().splitlines()), 300)
        fetches = [index for index, call in enumerate(git.calls) if "fetch" in call]
        self.assertEqual(len(fetches), 1)
        self.assertIn("--stdin", git.calls[fetches[0]])


if __name__ == "__main__":
    unittest.main()
