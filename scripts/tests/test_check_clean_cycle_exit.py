#!/usr/bin/env python3
"""
test_check_clean_cycle_exit.py — tests unitaires et integration pour #3776.

Couvre chaque verdict de l'organe :
  - PASS             : clone propre, sur branche par defaut, a jour de l'upstream, sans untracked.
  - WRONG_BRANCH     : HEAD sur une branche secondaire.
  - DETACHED         : HEAD detache sur un commit isole.
  - UNBORN           : depot neuf sans commit.
  - NO_UPSTREAM      : branche locale sans remote.
  - BEHIND           : HEAD en arriere d'un commit sur origin/main.
  - AHEAD            : HEAD en avance d'un commit non pousse.
  - DIVERGED         : HEAD et upstream ont des commits distincts.
  - DIRTY_TRACKED    : fichier suivi modifie, staged ou unstaged.
  - UNTRACKED        : chemins non suivis ; couvrent espaces et Unicode.
  - SUBMODULE_DRIFT  : submodule au mauvais SHA alors qu'il est propre en interne.
  - SUBMODULE_DIRTY  : submodule au bon SHA mais avec modifs internes.
  - NON_PEUPLE       : submodule sans checkout (absent ou vide) — PAS un drift
                       (review #3778) : classe unpopulated, verdict PASS.
  - NOT_REPOSITORY   : chemin qui n'est pas un depot git.

Chaque test cree un depot temporaire, place les fixtures necessaires,
execute l'organe, puis verifie le verdict exact.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import List
from unittest import mock

# Permet l'import depuis scripts/
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import check_clean_cycle_exit
from check_clean_cycle_exit import (
    collect_state,
    main,
    parse_porcelain_z,
    render_human,
    VERDICTS_PASS,
    VERDICT_WRONG_BRANCH,
    VERDICT_DETACHED,
    VERDICT_UNBORN,
    VERDICT_NO_UPSTREAM,
    VERDICT_BEHIND,
    VERDICT_AHEAD,
    VERDICT_DIVERGED,
    VERDICT_DIRTY_TRACKED,
    VERDICT_UNTRACKED,
    VERDICT_SUBMODULE_DRIFT,
    VERDICT_SUBMODULE_DIRTY,
    VERDICT_NOT_REPOSITORY,
)


GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "tester",
           "GIT_AUTHOR_EMAIL": "tester@example.com", "GIT_COMMITTER_NAME": "tester",
           "GIT_COMMITTER_EMAIL": "tester@example.com"}


def git(args: List[str], cwd: Path, check: bool = True, env: dict = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env or GIT_ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} dans {cwd} a echoue : {proc.stderr or proc.stdout}"
        )
    return proc


def init_repo(path: Path, default_branch: str = "main") -> None:
    """Initialise un depot git avec une branche par defaut donnee, plus un origin fake.

    Le fake origin est essentiel pour tester BEHIND/AHEAD/DIVERGED sans reseau.
    """
    git(["init", "--initial-branch", default_branch], cwd=path)
    git(["config", "user.email", "tester@example.com"], cwd=path)
    git(["config", "user.name", "tester"], cwd=path)
    git(["config", "commit.gpgsign", "false"], cwd=path)
    # Un fichier + commit pour eviter UNBORN
    (path / "README.md").write_text("seed\n", encoding="utf-8")
    git(["add", "README.md"], cwd=path)
    git(["commit", "-m", "initial"], cwd=path)
    # Creer un bare remote comme upstream (path sibling, jamais un suffixe de path)
    remote = path.parent / (path.name + ".remote.git")
    remote.mkdir()
    git(["init", "--bare", "--initial-branch", default_branch], cwd=remote)
    git(["remote", "add", "origin", str(remote)], cwd=path)
    git(["push", "-u", "origin", default_branch], cwd=path)
    # Forcer origin/HEAD (necessaire pour symbolic-ref resolution sur certains git)
    git(["remote", "set-head", "origin", default_branch], cwd=path)


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def sibling(path: Path, suffix: str) -> Path:
    """Retourne un chemin sibling (meme parent) avec le suffixe donne.

    `Path.with_suffix` mute l'extension et casse sur certains noms ;
    on utilise toujours le repertoire parent pour les fixtures.
    """
    return path.parent / (path.name + suffix)


class TestParsePorcelainZ(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(parse_porcelain_z(""), [])

    def test_modified(self):
        out = " M README.md\x00"
        entries = parse_porcelain_z(out)
        self.assertEqual(entries, [" M README.md"])

    def test_staged_only(self):
        out = "M  staged.txt\x00"
        self.assertEqual(parse_porcelain_z(out), ["M  staged.txt"])

    def test_rename(self):
        out = "R  old\x00new\x00"
        self.assertEqual(parse_porcelain_z(out), ["R  new"])


class TestNotRepository(unittest.TestCase):
    def test_non_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_NOT_REPOSITORY)
            self.assertFalse(state["ready_for_close"])


class TestUnborn(unittest.TestCase):
    def test_empty_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fresh"
            p.mkdir()
            git(["init", "--initial-branch", "main"], cwd=p, check=False)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_UNBORN)


class TestPass(unittest.TestCase):
    def test_clean_synced(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "clean"
            p.mkdir()
            init_repo(p, default_branch="main")
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS, msg=json.dumps(state, indent=2))
            self.assertTrue(state["ready_for_close"])
            self.assertEqual(state["branch"], "main")
            self.assertEqual(state["ahead"], 0)
            self.assertEqual(state["behind"], 0)


class TestStash(unittest.TestCase):
    def test_stash_is_informational(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "stashed"
            p.mkdir()
            init_repo(p)
            write(p / "README.md", "changed\n")
            git(["stash"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS)
            self.assertTrue(state["ready_for_close"])
            self.assertIn({"kind": "stash", "count": 1}, state["signals"])
            self.assertIn("stash", render_human(state))
            self.assertEqual(main(["--path", str(p), "--json"]), 0)

    def test_no_stash_no_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nostash"
            p.mkdir()
            init_repo(p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS)
            self.assertFalse([s for s in state["signals"] if s["kind"] == "stash"])

    def test_stash_list_failure_is_an_instrument_error(self):
        """Un echec de `git stash list` ne se lit pas « zero stash » (suite #4713)."""
        real_run_git = check_clean_cycle_exit.run_git

        def failing_stash_list(args, cwd=None, **kwargs):
            if args == ["stash", "list"]:
                return 128, "", "fatal: simulated failure"
            return real_run_git(args, cwd=cwd, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "stashfail"
            p.mkdir()
            init_repo(p)
            with mock.patch.object(check_clean_cycle_exit, "run_git", side_effect=failing_stash_list):
                self.assertIsNone(check_clean_cycle_exit.count_stashes(p))
                state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS)
            self.assertFalse([s for s in state["signals"] if s["kind"] == "stash"])
            self.assertIn("git stash list a echoue dans le depot principal.", state["errors"])
            self.assertIn("git stash list a echoue", render_human(state))


class TestWrongBranch(unittest.TestCase):
    def test_on_feature_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "rb"
            p.mkdir()
            init_repo(p, default_branch="main")
            git(["checkout", "-b", "feature/x"], cwd=p)
            git(["push", "-u", "origin", "feature/x"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_WRONG_BRANCH)
            self.assertEqual(state["branch"], "feature/x")
            self.assertEqual(state["default_branch"], "main")


class TestDetached(unittest.TestCase):
    def test_detached_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dh"
            p.mkdir()
            init_repo(p, default_branch="main")
            sha = git(["rev-parse", "HEAD"], cwd=p).stdout.strip()
            git(["checkout", "--detach", sha], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_DETACHED)


class TestNoUpstream(unittest.TestCase):
    def test_local_branch_no_upstream(self):
        """Une branche egale a la default branch mais sans upstream tracking.

        On cree une nouvelle branche locale portant le nom de la branche par
        defaut (par exemple 'main'), sans la pusher, pour obtenir le verdict
        NO_UPSTREAM sans declencher WRONG_BRANCH.
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "local"
            p.mkdir()
            init_repo(p, default_branch="main")
            # Casser le tracking de main : detacher l'upstream
            git(["branch", "--unset-upstream", "main"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_NO_UPSTREAM)
            self.assertEqual(state["branch"], "main")
            self.assertEqual(state["default_branch"], "main")


class TestBehind(unittest.TestCase):
    def test_remote_has_extra_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "behind"
            p.mkdir()
            init_repo(p, default_branch="main")
            remote = sibling(p, ".remote.git")
            # Ajouter un commit sur origin directement via le bare remote
            work = sibling(p, ".work")
            work.mkdir()
            git(["clone", str(remote), str(work)], cwd=work)
            write(work / "extra.md", "from upstream\n")
            git(["add", "extra.md"], cwd=work)
            git(["commit", "-m", "upstream commit"], cwd=work)
            git(["push", "origin", "main"], cwd=work)
            # Note : on laisse `work` etre nettoyee par le TemporaryDirectory,
            # shutil.rmtree echoue sur les .git/objects read-only sous Windows.
            # Le clone de test doit fetcher pour voir le commit distant
            git(["fetch", "origin"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_BEHIND)
            self.assertEqual(state["behind"], 1)


def push_upstream_commit(p: Path) -> None:
    """Pousse un commit sur le bare remote de `p` depuis un clone tiers, sans fetch dans `p`."""
    remote = sibling(p, ".remote.git")
    work = sibling(p, ".work")
    work.mkdir()
    git(["clone", str(remote), str(work)], cwd=work)
    write(work / "extra.md", "from upstream\n")
    git(["add", "extra.md"], cwd=work)
    git(["commit", "-m", "upstream commit"], cwd=work)
    git(["push", "origin", "main"], cwd=work)


class TestUpstreamRefresh(unittest.TestCase):
    """Friction web2 (02/12) : sans fetch, @{u} est perime et PASS masque un retard."""

    def test_stale_tracking_ref_is_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "stale"
            p.mkdir()
            init_repo(p, default_branch="main")
            push_upstream_commit(p)
            work = sibling(p, ".work")
            git(["tag", "v-upstream"], cwd=work)
            git(["push", "origin", "v-upstream"], cwd=work)
            # Aucun fetch manuel : l'organe doit le faire lui-meme.
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_BEHIND, msg=json.dumps(state, indent=2))
            self.assertEqual(state["behind"], 1)
            self.assertEqual(state["upstream_refresh"], "fetched")
            # La branche locale n'a pas bouge.
            self.assertEqual(git(["rev-list", "--count", "HEAD"], cwd=p).stdout.strip(), "1")
            # Seule la ref de suivi a bouge : ni FETCH_HEAD, ni tag suivi.
            self.assertFalse((p / ".git" / "FETCH_HEAD").exists())
            self.assertEqual(git(["tag", "-l"], cwd=p).stdout.strip(), "")

    def test_no_fetch_keeps_last_known_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nofetch"
            p.mkdir()
            init_repo(p, default_branch="main")
            push_upstream_commit(p)
            state = collect_state(p, refresh=False)
            self.assertEqual(state["verdict"], VERDICTS_PASS)
            self.assertEqual(state["upstream_refresh"], "skipped")
            self.assertEqual(main(["--path", str(p), "--no-fetch"]), 0)
            self.assertEqual(main(["--path", str(p)]), 1)

    def test_fetch_failure_is_a_warning_not_a_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "unreachable"
            p.mkdir()
            init_repo(p, default_branch="main")
            git(["remote", "set-url", "origin", str(sibling(p, ".missing.git"))], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS)
            self.assertEqual(state["upstream_refresh"], "failed")
            sigs = [s for s in state["signals"] if s["kind"] == "upstream_not_refreshed"]
            self.assertEqual(len(sigs), 1)
            self.assertIn("WARN upstream_not_refreshed", render_human(state))

    def _reason_for_fetch_error(self, rc: int, message: str):
        """(reason, state) quand le fetch rend (rc, "", message) ; le reste de git est reel."""
        real_run_git = check_clean_cycle_exit.run_git

        def failing_fetch(args, cwd=None, **kwargs):
            if args and args[0] == "fetch":
                return rc, "", message
            return real_run_git(args, cwd=cwd, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "redact"
            p.mkdir()
            init_repo(p, default_branch="main")
            with mock.patch.object(check_clean_cycle_exit, "run_git", side_effect=failing_fetch):
                state = collect_state(p)
        reason = [s for s in state["signals"]
                  if s["kind"] == "upstream_not_refreshed"][0]["reason"]
        return reason, state

    def test_fetch_failure_reason_never_echoes_stderr(self):
        """Re-review #5073 : un masquage par motif laisse passer les formes scp-like et les
        guillemets ; le motif n'est fait que de libelles fixes, rien du stderr."""
        cases = [
            ("fatal: unable to access 'https://user:s3cret@example.invalid/r.git/': "
             "Could not resolve host: example.invalid", "hote introuvable"),
            ("fatal: unable to access 'https://example.invalid/r.git?access_token=s3cret': "
             "Failed to connect to example.invalid port 443", "remote injoignable"),
            ("fatal: Authentication failed for 'https://user:p/s3cret@example.invalid/r.git/'",
             "authentification refusee"),
            ("ERROR: Repository not found.\nfatal: Could not read from remote repository "
             "git@example.invalid:org/r.git?token=s3cret", "depot introuvable"),
            ("fatal: unable to access 'https://user:se\"cr\"et-s3cret@example.invalid/r.git/'",
             "echec git (code 128, stderr non restitue)"),
            ("ssh: user@example.invalid:path?token=s3cret something odd",
             "echec git (code 128, stderr non restitue)"),
            # HTTP status lines and the ssh key refusal, as git/curl/ssh print them
            ("fatal: unable to access 'https://example.invalid/r.git/?t=s3cret': "
             "The requested URL returned error: 403", "authentification refusee"),
            ("fatal: unable to access 'https://example.invalid/r.git/?t=s3cret': "
             "The requested URL returned error: 404", "depot introuvable"),
            ("git@example.invalid: Permission denied (publickey).\n"
             "fatal: Could not read from remote repository.", "authentification refusee"),
            # third re-review of #5073: no cause guessed from a local or incidental match
            ("error: cannot lock ref 'refs/remotes/origin/main': Unable to create "
             "'C:/x/.git/refs/remotes/origin/main.lock': Permission denied s3cret.invalid",
             "echec git (code 128, stderr non restitue)"),
            ("fatal: unable to access 'https://example.invalid/404/s3cret/r.git/': "
             "SSL certificate problem: unable to get local issuer certificate",
             "echec git (code 128, stderr non restitue)"),
            ("fatal: not a git repository (or any of the parent directories): .git",
             "echec git (code 128, stderr non restitue)"),
        ]
        for message, label in cases:
            with self.subTest(message=message):
                reason, state = self._reason_for_fetch_error(128, message)
                self.assertEqual(reason, f"git fetch origin : {label}")
                self.assertEqual(state["verdict"], VERDICTS_PASS)
                for out in (reason, json.dumps(state), render_human(state)):
                    self.assertNotIn("s3cret", out)
                    self.assertNotIn("example.invalid", out)

    def test_fetch_timeout_reaches_the_signal(self):
        """Le delai depasse suit tout le chemin : signal, WARN, verdict sur la vue connue."""
        reason, state = self._reason_for_fetch_error(124, "timeout")
        self.assertEqual(
            reason, f"git fetch origin : delai depasse ({check_clean_cycle_exit.FETCH_TIMEOUT_S} s)")
        self.assertEqual(state["upstream_refresh"], "failed")
        self.assertEqual(state["verdict"], VERDICTS_PASS)
        self.assertIn("WARN upstream_not_refreshed", render_human(state))

    def test_remote_given_as_url_is_not_echoed(self):
        """`branch.<b>.remote` peut etre une URL : elle ne sort pas dans le motif."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "urlremote"
            p.mkdir()
            init_repo(p, default_branch="main")
            git(["config", "branch.main.remote",
                 "https://user:s3cret@127.0.0.1:9/missing.git"], cwd=p)
            reason = check_clean_cycle_exit.refresh_upstream(p, "main")
            self.assertEqual(reason[0], "failed")
            self.assertNotIn("s3cret", reason[1])
            self.assertTrue(reason[1].startswith("git fetch <url> : "), reason[1])

    def test_fetch_timeout_is_reported_within_the_bound(self):
        # Un vrai git dont le petit-fils (l'alias lance un shell qui dort) survit au
        # kill et garde les tubes ouverts, comme un helper de transport bloque.
        # subprocess.run(timeout=1) relisait ces tubes sous Windows : 8 s au lieu de 1.
        # Le petit-fils garde aussi comme CWD le dossier passe : sous Windows Server
        # 2019, un dossier qui tient le CWD d'un process vivant ne se retire pas
        # (WinError 145/32/5 a la sortie d'un `with TemporaryDirectory`, mesure web1).
        # Le dossier passe n'est donc pas un dossier que le test supprime ; l'alias
        # en `-c` n'a besoin d'aucun depot.
        started = time.monotonic()
        rc, out, err = check_clean_cycle_exit.run_git(
            ["-c", "alias.hang=!sleep 8", "hang"],
            cwd=Path(tempfile.gettempdir()), timeout=1)
        elapsed = time.monotonic() - started
        self.assertEqual((rc, out, err), (124, "", "timeout"))
        self.assertLess(elapsed, 5, f"borne de 1 s : retour en {elapsed:.1f} s")


class TestAhead(unittest.TestCase):
    def test_local_has_unpushed_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ahead"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "local.md", "local work\n")
            git(["add", "local.md"], cwd=p)
            git(["commit", "-m", "local commit"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_AHEAD)
            self.assertEqual(state["ahead"], 1)


class TestDiverged(unittest.TestCase):
    def test_diverged_branches(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "divg"
            p.mkdir()
            init_repo(p, default_branch="main")
            remote = sibling(p, ".remote.git")

            # Commit local avance
            write(p / "local.md", "local\n")
            git(["add", "local.md"], cwd=p)
            git(["commit", "-m", "local advance"], cwd=p)

            # Commit cote remote via clone
            work = sibling(p, ".work")
            work.mkdir()
            git(["clone", str(remote), str(work)], cwd=work)
            write(work / "remote.md", "remote\n")
            git(["add", "remote.md"], cwd=work)
            git(["commit", "-m", "remote advance"], cwd=work)
            git(["push", "origin", "main"], cwd=work)
            # Note : on laisse `work` etre nettoyee par le TemporaryDirectory,
            # shutil.rmtree echoue sur les .git/objects read-only sous Windows.

            # Fetch dans le clone de test, sans merge
            git(["fetch", "origin"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_DIVERGED)


class TestDirtyTracked(unittest.TestCase):
    def test_modified_tracked_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dirty"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "README.md", "modified\n")
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_DIRTY_TRACKED)

    def test_staged_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "staged"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "new.md", "new\n")
            git(["add", "new.md"], cwd=p)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_DIRTY_TRACKED)


class TestUntracked(unittest.TestCase):
    def test_simple_untracked(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "untracked"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "scratch.txt", "junk")
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_UNTRACKED)
            self.assertEqual(state["signals"][0]["kind"], "untracked")
            self.assertIn("scratch.txt", state["signals"][0]["paths"])

    def test_untracked_with_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "untracked-space"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "mon fichier capture.txt", "playwright artifact")
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_UNTRACKED)
            self.assertIn("mon fichier capture.txt", state["signals"][0]["paths"])

    def test_untracked_unicode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "untracked-unicode"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "synthese-épreuve-α.txt", "résumé")
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICT_UNTRACKED)
            self.assertIn("synthese-épreuve-α.txt", state["signals"][0]["paths"])

    def test_untracked_paths_not_exposed_in_human(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "human"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "secret-content.bin", "binary data")
            text = render_human(collect_state(p))
            # Le verdict et le nombre sont visibles, le contenu ne l'est pas.
            self.assertIn("UNTRACKED", text)
            self.assertIn("1 chemin(s)", text)
            self.assertNotIn("binary data", text)


class TestSubmodule(unittest.TestCase):
    def _make_submodule(self, parent: Path) -> Path:
        sub = sibling(parent, ".submod")
        sub.mkdir()
        git(["init", "--initial-branch", "main"], cwd=sub)
        git(["config", "user.email", "tester@example.com"], cwd=sub)
        git(["config", "user.name", "tester"], cwd=sub)
        write(sub / "sub.md", "submodule seed\n")
        git(["add", "sub.md"], cwd=sub)
        git(["commit", "-m", "sub initial"], cwd=sub)
        return sub

    def test_submodule_drift_clean_internal(self):
        """Submodule propre en interne mais sur un SHA different du gitlink parent.

        On ajoute le submodule (ce qui pose un gitlink = SHA_A), puis on
        cree un commit directement dans le checkout du submodule (p/ext),
        ce qui avance le HEAD du submodule sans toucher au gitlink parent.
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub-drift"
            p.mkdir()
            init_repo(p, default_branch="main")
            sub = self._make_submodule(p)
            git(["-c", "protocol.file.allow=always", "submodule", "add", str(sub), "ext"], cwd=p)
            git(["commit", "-m", "add submodule"], cwd=p)
            git(["push", "origin", "main"], cwd=p)
            # Avancer le submodule directement dans p/ext (sans toucher au
            # gitlink parent). Cela cree un commit orphelin du point de vue
            # du parent, mais valide du point de vue du submodule.
            ext = p / "ext"
            write(ext / "sub2.md", "submodule advance\n")
            git(["add", "sub2.md"], cwd=ext)
            git(["commit", "-m", "sub advance"], cwd=ext)
            new_sha = git(["rev-parse", "HEAD"], cwd=ext).stdout.strip()
            self.assertNotEqual(new_sha, "")
            state = collect_state(p)
            sub_states = [s for s in state["submodules"] if s["path"] == "ext"]
            self.assertEqual(len(sub_states), 1, msg=json.dumps(state, indent=2))
            self.assertTrue(sub_states[0]["drift"])
            self.assertFalse(sub_states[0]["dirty"])
            self.assertEqual(state["verdict"], VERDICT_SUBMODULE_DRIFT)

    def test_submodule_stash_is_reported_with_its_path(self):
        """Un stash DANS un submodule est signale avec son chemin, sans changer le verdict (suite #4713)."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub-stash"
            p.mkdir()
            init_repo(p, default_branch="main")
            sub = self._make_submodule(p)
            git(["-c", "protocol.file.allow=always", "submodule", "add", str(sub), "ext"], cwd=p)
            git(["commit", "-m", "add submodule"], cwd=p)
            git(["push", "origin", "main"], cwd=p)
            ext = p / "ext"
            write(ext / "sub.md", "stashed change\n")
            git(["stash"], cwd=ext)
            state = collect_state(p)
            self.assertEqual(state["verdict"], VERDICTS_PASS, msg=json.dumps(state, indent=2))
            self.assertIn({"kind": "stash", "count": 1, "path": "ext"}, state["signals"])
            self.assertNotIn({"kind": "stash", "count": 1}, state["signals"])
            self.assertIn("dans ext", render_human(state))

    def test_submodule_dirty_internal(self):
        """Submodule au bon gitlink, mais avec une modification non commitee a l'interieur."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub-dirty"
            p.mkdir()
            init_repo(p, default_branch="main")
            sub = self._make_submodule(p)
            git(["-c", "protocol.file.allow=always", "submodule", "add", str(sub), "ext"], cwd=p)
            git(["commit", "-m", "add submodule"], cwd=p)
            git(["push", "origin", "main"], cwd=p)
            # Modifier un fichier dans le CHECKOUT du submodule (p/ext),
            # pas dans la source (sub). Le submodule reste sur le bon SHA,
            # mais son worktree est maintenant dirty.
            ext = p / "ext"
            write(ext / "sub.md", "internal edit\n")
            state = collect_state(p)
            sub_states = [s for s in state["submodules"] if s["path"] == "ext"]
            self.assertEqual(len(sub_states), 1, msg=json.dumps(state, indent=2))
            self.assertFalse(sub_states[0]["drift"])
            self.assertTrue(sub_states[0]["dirty"])
            self.assertEqual(state["verdict"], VERDICT_SUBMODULE_DIRTY)

    def test_submodule_nested_path_dirty_not_double_reported(self):
        """#3776 W2 — submodule au chemin imbrique (ex. `mcps/internal`) :
        l'ancien filtre premier-segment ne le dedoublonnait pas -> le dirty
        interne donnait AUSSI un dirty_tracked du parent, et le verdict
        basculait sur DIRTY_TRACKED (40 > SUBMODULE_DIRTY 35).
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub-nested"
            p.mkdir()
            init_repo(p, default_branch="main")
            sub = self._make_submodule(p)
            git(["-c", "protocol.file.allow=always", "submodule", "add", str(sub), "nested/ext"], cwd=p)
            git(["commit", "-m", "add nested submodule"], cwd=p)
            git(["push", "origin", "main"], cwd=p)
            ext = p / "nested" / "ext"
            write(ext / "sub.md", "internal edit\n")
            state = collect_state(p)
            sub_states = [s for s in state["submodules"] if s["path"] == "nested/ext"]
            self.assertEqual(len(sub_states), 1, msg=json.dumps(state, indent=2))
            self.assertTrue(sub_states[0]["dirty"])
            dirty_signals = [s for s in state["signals"] if s["kind"] == "dirty_tracked"]
            self.assertEqual(dirty_signals, [], msg=json.dumps(state, indent=2))
            self.assertEqual(state["verdict"], VERDICT_SUBMODULE_DIRTY)

    def test_submodule_nested_path_untracked_not_exposed(self):
        """#3776 W2 — untracked DANS un submodule au chemin imbrique : le
        submodule ne le porte pas (son dirty = suivis uniquement) et le parent
        ne doit pas l'exposer non plus -> verdict PASS, pas UNTRACKED.
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub-nested-untracked"
            p.mkdir()
            init_repo(p, default_branch="main")
            sub = self._make_submodule(p)
            git(["-c", "protocol.file.allow=always", "submodule", "add", str(sub), "nested/ext"], cwd=p)
            git(["commit", "-m", "add nested submodule"], cwd=p)
            git(["push", "origin", "main"], cwd=p)
            write(p / "nested" / "ext" / "new-file.md", "untracked inside\n")
            state = collect_state(p)
            untracked_signals = [s for s in state["signals"] if s["kind"] == "untracked"]
            self.assertEqual(untracked_signals, [], msg=json.dumps(state, indent=2))
            self.assertEqual(state["verdict"], VERDICTS_PASS)


class TestSubmoduleUnpopulated(unittest.TestCase):
    """Review #3778 : un submodule non peuple n'est PAS un drift.

    Deux formes, meme classification `unpopulated` :
      - repertoire ABSENT (clone sans --recurse-submodules) ;
      - repertoire EXISTANT mais VIDE (gitlink pose via update-index
        --cacheinfo + mkdir vide) : `git -C` remonte alors au PARENT et
        rend son HEAD — le piege #3454. Pre-fix, cette forme rendait un
        SUBMODULE_DRIFT permanent sur toute machine sans externes peuples.
    """

    def _repo_with_bare_gitlink(self, p: Path, create_empty_dir: bool) -> None:
        """Depot parent dont l'index porte un gitlink `ext` sans checkout."""
        init_repo(p, default_branch="main")
        sub = sibling(p, ".submod")
        sub.mkdir()
        git(["init", "--initial-branch", "main"], cwd=sub)
        git(["config", "user.email", "tester@example.com"], cwd=sub)
        git(["config", "user.name", "tester"], cwd=sub)
        write(sub / "sub.md", "submodule seed\n")
        git(["add", "sub.md"], cwd=sub)
        git(["commit", "-m", "sub initial"], cwd=sub)
        sub_sha = git(["rev-parse", "HEAD"], cwd=sub).stdout.strip()
        # Poser le gitlink SANS `submodule add` : l'etat d'un clone partiel
        # qui a recupere l'index mais aucun checkout de submodule.
        git(["update-index", "--add", "--cacheinfo", f"160000,{sub_sha},ext"], cwd=p)
        if create_empty_dir:
            (p / "ext").mkdir()
        git(["commit", "-m", "gitlink without checkout"], cwd=p)
        git(["push", "origin", "main"], cwd=p)

    def _assert_unpopulated(self, p: Path) -> None:
        state = collect_state(p)
        sub_states = [s for s in state["submodules"] if s["path"] == "ext"]
        self.assertEqual(len(sub_states), 1, msg=json.dumps(state, indent=2))
        self.assertFalse(sub_states[0]["drift"], msg=json.dumps(state, indent=2))
        self.assertTrue(sub_states[0].get("unpopulated"), msg=json.dumps(state, indent=2))
        # Le verdict n'est PAS SUBMODULE_DRIFT : la machine est saine.
        self.assertEqual(state["verdict"], VERDICTS_PASS, msg=json.dumps(state, indent=2))
        return state

    def test_existing_empty_dir_is_unpopulated_not_drift(self):
        """Le trou exact trouve par la live probe : repertoire present mais vide."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "unpop-empty"
            p.mkdir()
            self._repo_with_bare_gitlink(p, create_empty_dir=True)
            self.assertTrue((p / "ext").is_dir())
            state = self._assert_unpopulated(p)
            # Visibilite sans blocage : le rendu PASS mentionne l'info.
            human = render_human(state)
            self.assertIn("non peuple", human)

    def test_absent_dir_is_unpopulated_not_drift(self):
        """Clone partiel pur : le chemin du submodule n'existe pas du tout."""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "unpop-absent"
            p.mkdir()
            self._repo_with_bare_gitlink(p, create_empty_dir=False)
            self.assertFalse((p / "ext").exists())
            self._assert_unpopulated(p)


class TestEndToEnd(unittest.TestCase):
    def test_cli_pass_returns_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cli-pass"
            p.mkdir()
            init_repo(p, default_branch="main")
            rc = main(["--path", str(p), "--json"])
            self.assertEqual(rc, 0)

    def test_cli_fail_returns_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cli-fail"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "scratch.txt", "leftover")
            rc = main(["--path", str(p), "--json"])
            self.assertEqual(rc, 1)


class TestNoMutationGuarantee(unittest.TestCase):
    """L'organe ne doit JAMAIS muter le working tree.

    On verifie en placant plusieurs signaux et en verifiant que la liste des fichiers,
    le diff staged et le diff unstaged restent inchanges apres l'execution.
    """

    def test_no_mutation_on_dirty_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "no-mutate"
            p.mkdir()
            init_repo(p, default_branch="main")
            write(p / "scratch.txt", "junk")
            write(p / "mon fichier.bin", "playwright capture")
            write(p / "README.md", "modified body")

            before = subprocess.run(
                ["git", "status", "--porcelain=v1", "-z"],
                cwd=str(p), capture_output=True, text=True, env=GIT_ENV
            ).stdout

            _ = main(["--path", str(p), "--json"])

            after = subprocess.run(
                ["git", "status", "--porcelain=v1", "-z"],
                cwd=str(p), capture_output=True, text=True, env=GIT_ENV
            ).stdout

            self.assertEqual(before, after, msg="L'organe a mute le working tree (interdit).")


if __name__ == "__main__":
    unittest.main()
