#!/usr/bin/env python3
"""test_redact_local_traces.py — garde de scripts/security/redact-local-traces.py (#5156).

L'organe caviarde en place des valeurs lues dans un trousseau. Chaque cas build
un corpus jetable et lance le VRAI script en sous-processus. Le critere de
fermeture de l'issue est teste lettre par lettre :

  - dry-run par defaut : aucune ecriture (sha256, taille et mtime identiques,
    aucun fichier cree) ;
  - `-Apply` : 0 occurrence restante, manifeste coherent, aucune valeur dans la
    sortie ni dans le manifeste ;
  - les refus disent pourquoi : binaire, fichier suivi par git, interieur de
    `.git`, fichier de cles vivant, lien (symbolique, jonction, physique),
    trousseau source, fichier trop gros, git indisponible ;
  - les formes echappees d'un JSON sont masquees comme la valeur (#5917) ;
  - `--rehearse` ne caviarde que des copies, `-Apply --backup-dir` sauvegarde
    tout avant la premiere ecriture et retablit un fichier mal caviarde.

Stdlib `unittest` seulement, sans reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.

Toutes les valeurs ci-dessous sont SYNTHETIQUES (repetition d'un alphabet, aucune
forme de cle) : le fichier n'en contient aucune en litteral.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "security" / "redact-local-traces.py"

GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "tester",
    "GIT_AUTHOR_EMAIL": "tester@example.invalid",
    "GIT_COMMITTER_NAME": "tester",
    "GIT_COMMITTER_EMAIL": "tester@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}

FILLER = ("ligne de trace ordinaire, avec un horodatage 2026-12-06T22:44:39Z "
          "et un identifiant de session quelconque\n")


def _synth(tag, size=28):
    base = "corpus-synth-" + tag + "-"
    return (base * (size // len(base) + 1))[:size]


ALPHA = _synth("alpha")
BRAVO = ALPHA + "-extra"  # contient ALPHA : la plus longue doit passer en premier
CHARLIE = _synth("charlie")
VALUES = (ALPHA, BRAVO, CHARLIE)

KEYRING = (
    "# trousseau synthetique\n"
    f"DEMO_KEY_ALPHA={ALPHA}\n"
    f"DEMO_TOKEN_BRAVO={BRAVO}\n"
    f'export DEMO_PASSWORD_CHARLIE="{CHARLIE}"\n'
    "PORT=3000\n"
    "DEMO_KEY_TINY=abc\n"
)


def _load():
    spec = importlib.util.spec_from_file_location("redact_local_traces", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rlt = _load()


def contains(raw, values):
    """L'une des valeurs, dans un des encodages que l'organe sait lire."""
    if isinstance(values, str):
        values = (values,)
    return any(value.encode(codec) in raw
               for value in values for codec in ("utf-8", "utf-16-le", "utf-16-be"))


def snapshot(root):
    """{chemin relatif: (sha256, taille, mtime_ns)} — ce qu'aucun dry-run ne doit changer."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            st = path.stat()
            out[path.relative_to(root).as_posix()] = (
                hashlib.sha256(path.read_bytes()).hexdigest(), st.st_size, st.st_mtime_ns)
    return out


def git(cwd, *args):
    proc = subprocess.run(["git", *args], cwd=str(cwd), env={**os.environ, **GIT_ENV},
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} : {proc.stderr}")
    return proc.stdout


class OrganTestCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="redact-organ-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.corpus = self.tmp / "corpus"
        self.corpus.mkdir()
        self.keyring = self.write(self.tmp / "keys.env", KEYRING)
        self.manifest_path = self.tmp / "manifest.json"

    # -- helpers -------------------------------------------------------------------

    def write(self, path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return path

    def run_organ(self, *args, env_extra=None):
        env = {**os.environ, **GIT_ENV}
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=str(self.tmp),
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
        return proc.returncode, proc.stdout, proc.stderr

    def apply(self, *targets, keyring=None, more=(), env=None):
        """`--secrets-file <trousseau> [more...] <cibles> -Apply --manifest <tmp>/manifest.json`."""
        args = ["--secrets-file", keyring or self.keyring, *more, *targets,
                "-Apply", "--manifest", self.manifest_path]
        code, out, err = self.run_organ(*args, env_extra=env)
        return code, out, err, json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def entry(self, manifest, path):
        """Entree du manifeste pour un chemin donne — tel qu'il y figure (un chemin
        qui porte une valeur y figure masque)."""
        for candidate in manifest["files"]:
            if os.path.normcase(candidate["path"]) == os.path.normcase(str(path)):
                return candidate
        self.fail(f"absent du manifeste : {path}")

    def make_corpus(self):
        self.write(self.corpus / "a.log",
                   FILLER * 3 + f"cle={ALPHA}\njeton {BRAVO} puis {ALPHA}\npwd={CHARLIE}\n")
        self.write(self.corpus / "clean.txt", "rien a voir ici\n")
        self.write(self.corpus / "sub" / "b.txt", FILLER * 3 + f"{BRAVO}\n")
        self.write(self.corpus / "blob.bin", b"PK\x03\x04\x00" + ALPHA.encode() + b"\x00\x00")

    def assert_no_value(self, text):
        for value in VALUES:
            self.assertNotIn(value, text)

    def assert_coherent(self, manifest, mode):
        """Le manifeste se lit seul : un statut par fichier, des totaux qui se
        somment, une empreinte apres qui est celle du fichier sur disque, et
        aucune valeur."""
        files = [e for e in manifest["files"] if e["kind"] == "file"]
        totals = manifest["totals"]
        counter_of = {"redacted": "files_redacted", "would-redact": "files_would_redact",
                      "clean": "files_clean", "refused": "files_refused",
                      "error": "files_errors", "remaining": "files_remaining",
                      "rolled-back": "files_rolled_back"}
        self.assertEqual(manifest["mode"], mode)
        for entry in files:
            self.assertIn(entry["status"], counter_of)
            self.assertEqual(entry["occurrences_total"], sum(entry["occurrences"].values()))
            self.assertEqual(totals[counter_of[entry["status"]]],
                             sum(1 for e in files if e["status"] == entry["status"]))
        self.assertEqual(totals["files_scanned"], len(files))
        self.assertEqual(totals["files_scanned"],
                         sum(totals[counter_of[s]] for s in counter_of))
        self.assertEqual(totals["dirs_refused"],
                         sum(1 for e in manifest["files"] if e["kind"] == "dir"))
        self.assertEqual(totals["occurrences_remaining"], sum(e["remaining"] for e in files))
        self.assertEqual(totals["occurrences_replaced"],
                         sum(e["occurrences_total"] for e in files
                             if e["status"] in ("redacted", "remaining")))
        if mode == "apply":
            self.assertEqual(totals["files_would_redact"], 0)
        else:
            self.assertEqual(totals["files_redacted"] + totals["files_remaining"]
                             + totals["files_rolled_back"], 0)
        for entry in files:
            on_disk = Path(entry["path"])
            if entry["status"] == "redacted":
                self.assertGreater(entry["occurrences_total"], 0)
                self.assertEqual(entry["remaining"], 0)
                self.assertIn(len(entry["sha256_after"]), (8, 64))
                actual = hashlib.sha256(on_disk.read_bytes()).hexdigest()
                self.assertTrue(actual.startswith(entry["sha256_after"]),
                                f"sha256_after n'est pas celle du fichier : {entry['path']}")
                self.assertEqual(on_disk.stat().st_size, entry["bytes_after"])
            elif entry["status"] == "rolled-back":
                # retabli depuis la sauvegarde : le fichier est celui d'avant
                self.assertTrue(entry["rolled_back"])
                self.assertTrue(entry["restored_ok"])
                self.assertGreater(entry["remaining"], 0)
                self.assertEqual(entry["remaining"], entry["occurrences_total"])
                actual = hashlib.sha256(on_disk.read_bytes()).hexdigest()
                self.assertTrue(actual.startswith(entry["sha256_after"]),
                                f"sha256_after n'est pas celle du fichier retabli : {entry['path']}")
                self.assertEqual(on_disk.stat().st_size, entry["bytes_after"])
                self.assertEqual(on_disk.stat().st_size, entry["bytes_before"])
            else:
                self.assertIsNone(entry["sha256_after"])
        self.assert_no_value(json.dumps(manifest))

    # -- le critere de fermeture de l'issue ----------------------------------------

    def test_refused_file_and_directory_exit_nonzero(self):
        for kind in ("file", "dir"):
            with self.subTest(kind=kind):
                entry = rlt.new_entry(self.corpus, kind)
                entry["status"] = "refused"
                self.assertNotEqual(rlt.exit_code([entry]), 0)

    def test_concurrent_append_is_not_lost(self):
        from unittest.mock import patch
        target = self.write(self.corpus / "trace.log", ALPHA)
        original_fsync = os.fsync
        def append_after_fsync(fd):
            original_fsync(fd)
            with target.open("a") as stream:
                stream.write(" concurrent append")
        with patch.object(rlt.os, "fsync", side_effect=append_after_fsync):
            entry = rlt.process_file(target, "file", None, [("KEY", ALPHA)],
                                     rlt.Tracker(), 100000, True, [])
        self.assertIn(entry["status"], ("refused", "error"))
        self.assertTrue(target.read_text().endswith(" concurrent append"))

    def test_git_toplevel_failure_refuses(self):
        from unittest.mock import patch
        (self.corpus / ".git").mkdir()
        result = subprocess.CompletedProcess([], 128, b"", b"fatal: unsafe repository")
        with patch.object(rlt.subprocess, "run", return_value=result):
            with self.assertRaises(rlt.GitUnavailable):
                rlt.git_toplevel(self.corpus)

    def test_git_toplevel_outside_repo_does_not_depend_on_git_language(self):
        # A French git answers « ni ceci ni aucun de ses répertoires parents n'est
        # un dépôt git » : outside any repository, the answer is None whatever the
        # wording, and the paths stay processable.
        from unittest.mock import patch
        result = subprocess.CompletedProcess(
            [], 128, b"", "fatal: ni ceci ni aucun de ses répertoires parents n'est un dépôt git".encode())
        with patch.object(rlt.subprocess, "run", return_value=result), \
                patch.object(rlt.os.path, "lexists", return_value=False):
            self.assertIsNone(rlt.git_toplevel(self.corpus))

    def test_claude_transcripts_and_notes_stay_processable(self):
        # The live-config guard covers JSON configs under ~/.claude*, never the
        # session transcripts and notes this organ exists to clean.
        live = self.write(self.corpus / ".claude" / "settings.local.json", ALPHA)
        traces = [self.write(self.corpus / ".claude" / "projects" / "h" / "s.jsonl",
                             json.dumps({"text": ALPHA}) + "\n"),
                  self.write(self.corpus / ".claude" / "projects" / "h" / "memory" / "n.md", ALPHA)]
        code, out, err, manifest = self.apply(self.corpus)
        self.assertEqual(self.entry(manifest, live)["status"], "refused")
        self.assertEqual(live.read_text(), ALPHA)
        for trace in traces:
            with self.subTest(trace=trace.name):
                self.assertEqual(self.entry(manifest, trace)["status"], "redacted")
                self.assertNotIn(ALPHA, trace.read_text())

    def test_review_live_configs_are_not_rewritten(self):
        # Sources de cles nommees (garde #5047 et configurations de services) : un
        # `.json` sous ~/.claude* qui n'en est pas une est une trace (#5361).
        names = [".mcp.json", "mcp_settings.json", "prod.env", ".credentials.json",
                 ".netrc", "kubeconfig", "secrets.json", ".docker/config.json",
                 ".ssh/id_ed25519", "appsettings.Production.json"]
        for name in names:
            with self.subTest(name=name):
                target = self.write(self.corpus / name, ALPHA)
                code, out, err, manifest = self.apply(target)
                self.assertEqual(self.entry(manifest, target)["status"], "refused")
                self.assertEqual(target.read_text(), ALPHA)

    def test_keyring_inline_comment_does_not_hide_secret(self):
        self.write(self.keyring, f"DEMO_KEY_ALPHA={ALPHA} # comment\n")
        target = self.write(self.corpus / "trace.log", ALPHA)
        code, out, err = self.run_organ("--secrets-file", self.keyring, target)
        self.assertIn("[DRY-RUN]", out)

    def test_keyring_value_with_space_hash_leaves_no_tail_in_clear(self):
        # po-2023 (rx#5183, 09/12) : `abc #def` coupe au ` #` masquait `abc` et
        # laissait `#def` en clair, sous un « 0 occurrence restante ».
        tail = "tailpart4444"
        self.write(self.keyring, f"DEMO_KEY_ALPHA={ALPHA} #{tail}\n")
        whole = self.write(self.corpus / "whole.log", f"token={ALPHA} #{tail} done\n")
        head = self.write(self.corpus / "head.log", f"token={ALPHA}\n")
        code, out, err, manifest = self.apply(self.corpus)
        for target in (whole, head):
            with self.subTest(target=target.name):
                self.assertEqual(self.entry(manifest, target)["status"], "redacted")
                self.assertNotIn(ALPHA, target.read_text())
        self.assertNotIn(tail, whole.read_text())
        self.assertIn("DEMO_KEY_ALPHA : valeur non citee contenant `#`", out)
        self.assertEqual(code, 0)
        self.assertNotIn(tail, out)

    def test_keyring_value_with_bare_hash_masks_both_forms(self):
        # `NOM=<val>#note` : python-dotenv et bash divergent ; chaque forme est masquee.
        self.write(self.keyring, f"DEMO_KEY_ALPHA={ALPHA}#note5555\n")
        head = self.write(self.corpus / "head.log", f"cle {ALPHA} fin\n")
        whole = self.write(self.corpus / "whole.log", f"cle {ALPHA}#note5555 fin\n")
        code, out, err, manifest = self.apply(self.corpus)
        for target in (head, whole):
            with self.subTest(target=target.name):
                self.assertEqual(self.entry(manifest, target)["status"], "redacted")
                self.assertNotIn(ALPHA, target.read_text())
        self.assertNotIn("note5555", whole.read_text())

    def test_bare_repository_is_refused(self):
        # po-2023 (rx#5183, 09/12) : un depot nu n'a pas d'entree `.git` ;
        # `--show-toplevel` y echoue, il etait lu « hors depot » et sa config
        # aurait ete reecrite.
        for name in ("bare.git", "mirror"):
            with self.subTest(name=name):
                repo = self.corpus / name
                git(self.corpus, "init", "-q", "--bare", name)
                config = repo / "config"
                original = config.read_bytes() + (
                    f"[remote \"origin\"]\n\turl = https://u:{ALPHA}@host.invalid/x\n").encode()
                config.write_bytes(original)
                code, out, err, manifest = self.apply(config)
                entry = self.entry(manifest, config)
                self.assertEqual(entry["status"], "refused")
                self.assertIn("depot git nu", entry["reason"])
                self.assertEqual(config.read_bytes(), original)
                self.assertEqual(code, 5)

    def test_a_bare_repository_nested_in_a_work_tree_is_refused_in_any_order(self):
        # po-2023 (rx#5183, 09/12, constats 1 et 2) : la forme d'un `.mathlib-cache`.
        # La racine de l'arbre externe, deja connue, repondait pour le depot nu
        # imbrique : sa config etait reecrite quand une autre cible passait avant,
        # et seule, le refus portait le motif trompeur « git indisponible ».
        outer = self.tmp / "outer"
        self.write(outer / "README.md", "seed\n")
        git(outer, "init", "-q", "-b", "main")
        git(outer, "add", "README.md")
        git(outer, "commit", "-q", "-m", "seed")
        self.write(outer / "trace.log", FILLER * 2 + ALPHA)
        (outer / "vendor").mkdir()
        git(outer / "vendor", "init", "-q", "--bare", "mirror.git")
        config = outer / "vendor" / "mirror.git" / "config"
        original = config.read_bytes() + (
            f"[remote \"origin\"]\n\turl = https://u:{ALPHA}@host.invalid/x\n").encode()
        config.write_bytes(original)
        orders = {"trace-first": (outer / "trace.log", outer / "vendor"),
                  "whole-tree": (outer,), "vendor-alone": (outer / "vendor",)}
        for label, targets in orders.items():
            with self.subTest(order=label):
                code, _, _, manifest = self.apply(*targets)
                entry = self.entry(manifest, config)
                self.assertEqual(entry["status"], "refused")
                self.assertIn("depot git nu", entry["reason"])
                self.assertEqual(config.read_bytes(), original)
                self.assertEqual(code, 5)

    def test_git_dir_without_work_tree_is_refused_even_without_bare_layout(self):
        # Second garde, sans la disposition HEAD/objects/refs : `--git-dir` repond.
        from unittest.mock import patch
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            rc = 0 if "--git-dir" in cmd else 128
            return subprocess.CompletedProcess(cmd, rc, b".\n" if rc == 0 else b"", b"")

        with patch.object(rlt.subprocess, "run", side_effect=fake_run), \
                patch.object(rlt.os.path, "lexists", return_value=False):
            with self.assertRaises(rlt.Refused) as ctx:
                rlt.git_toplevel(self.corpus)
        self.assertIn("depot git nu", ctx.exception.reason)
        self.assertTrue(any("--git-dir" in cmd for cmd in calls))

    def test_dry_run_is_the_default_and_writes_nothing(self):
        self.make_corpus()
        before = snapshot(self.corpus)
        code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus)

        self.assertEqual((code, err), (5, ""))
        self.assertEqual(snapshot(self.corpus), before)
        self.assertEqual({p.name for p in self.tmp.iterdir()}, {"corpus", "keys.env"})
        self.assertIn("DRY-RUN (aucune ecriture)", out)
        self.assertIn("Aucune ecriture.", out)
        self.assertIn("DEMO_KEY_ALPHA=2, DEMO_PASSWORD_CHARLIE=1", out)  # par fichier, par nom
        self.assertIn("Valeurs a masquer (3) : DEMO_KEY_ALPHA, DEMO_PASSWORD_CHARLIE, "
                      "DEMO_TOKEN_BRAVO", out)
        self.assert_no_value(out)

    def test_apply_leaves_zero_occurrence_and_a_coherent_manifest(self):
        self.make_corpus()
        code, out, err, manifest = self.apply(self.corpus)

        self.assertEqual((code, err), (5, ""))
        self.assert_no_value(out)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["exit_code"], 5)
        self.assertEqual(manifest["secret_names"],
                         ["DEMO_KEY_ALPHA", "DEMO_PASSWORD_CHARLIE", "DEMO_TOKEN_BRAVO"])
        for rel in ("a.log", "clean.txt", "sub/b.txt"):
            self.assertFalse(contains((self.corpus / rel).read_bytes(), VALUES), rel)
        self.assertFalse(contains(self.manifest_path.read_bytes(), VALUES))

        self.assertEqual((self.corpus / "a.log").read_bytes().decode("utf-8"),
                         FILLER * 3 + "cle=[REDACTED:DEMO_KEY_ALPHA]\n"
                         "jeton [REDACTED:DEMO_TOKEN_BRAVO] puis [REDACTED:DEMO_KEY_ALPHA]\n"
                         "pwd=[REDACTED:DEMO_PASSWORD_CHARLIE]\n")
        self.assertEqual(self.entry(manifest, self.corpus / "a.log")["occurrences"],
                         {"DEMO_KEY_ALPHA": 2, "DEMO_TOKEN_BRAVO": 1, "DEMO_PASSWORD_CHARLIE": 1})
        self.assertEqual(self.entry(manifest, self.corpus / "blob.bin")["status"], "refused")
        self.assertEqual(sorted(p.name for p in self.corpus.rglob("*redact-tmp*")), [])

        # le menage est fini : un nouveau passage ne trouve plus rien
        code, out, _ = self.run_organ("--secrets-file", self.keyring, self.corpus)
        self.assertEqual(code, 5)
        self.assertIn("0 a caviarder (0 occurrence(s))", out)

    def test_apply_is_idempotent(self):
        self.make_corpus()
        _, _, _, first = self.apply(self.corpus)
        code, _, _, second = self.apply(self.corpus)

        self.assertEqual(code, 5)
        self.assertEqual(second["totals"]["files_redacted"], 0)
        self.assertEqual(second["totals"]["occurrences_replaced"], 0)
        for entry in first["files"]:
            if entry["status"] == "redacted":
                self.assertEqual(
                    hashlib.sha256(Path(entry["path"]).read_bytes()).hexdigest(),
                    entry["sha256_after"])

    # -- refus : chacun dit pourquoi ------------------------------------------------

    def test_tracked_files_are_refused_and_untracked_are_redacted(self):
        repo = self.tmp / "repo"
        self.write(repo / "tracked.txt", FILLER * 2 + ALPHA)
        self.write(repo / "ignored.log", FILLER * 2 + ALPHA)
        self.write(repo / "sub" / "pinned.txt", FILLER * 2 + ALPHA)
        self.write(repo / "sub" / "notes.txt", FILLER * 2 + ALPHA)
        self.write(repo / ".gitignore", "ignored.log\n")
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "tracked.txt", ".gitignore", "sub/pinned.txt")
        git(repo, "commit", "-q", "-m", "seed")
        tracked_before = (repo / "tracked.txt").read_bytes()

        code, _, _, manifest = self.apply(repo)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        tracked = self.entry(manifest, repo / "tracked.txt")
        self.assertEqual(tracked["status"], "refused")
        self.assertIn("suivi par git", tracked["reason"])
        self.assertEqual((repo / "tracked.txt").read_bytes(), tracked_before)
        git_dir = self.entry(manifest, repo / ".git")
        self.assertEqual((git_dir["kind"], git_dir["status"]), ("dir", "refused"))
        self.assertEqual(self.entry(manifest, repo / "sub" / "pinned.txt")["status"], "refused")
        self.assertEqual(self.entry(manifest, repo / "ignored.log")["status"], "redacted")
        self.assertEqual(self.entry(manifest, repo / "sub" / "notes.txt")["status"], "redacted")

        code, out, _ = self.run_organ("--secrets-file", self.keyring, repo / ".git" / "config")
        self.assertEqual(code, 5)
        self.assertIn("interieur de .git", out)

    def test_tracked_verdicts_ignore_an_ambient_git_dir(self):
        # garde #3454 : un GIT_DIR ambiant ferait repondre un autre depot
        decoy = self.tmp / "decoy"
        decoy.mkdir()
        git(decoy, "init", "-q", "-b", "main")
        repo = self.tmp / "repo"
        self.write(repo / "tracked.txt", FILLER * 2 + ALPHA)
        self.write(repo / "free.txt", FILLER * 2 + ALPHA)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "tracked.txt")
        git(repo, "commit", "-q", "-m", "seed")

        code, _, _, manifest = self.apply(repo, env={"GIT_DIR": str(decoy / ".git")})

        self.assertEqual(code, 5)
        self.assertEqual(self.entry(manifest, repo / "tracked.txt")["status"], "refused")
        self.assertEqual(self.entry(manifest, repo / "free.txt")["status"], "redacted")

    def test_file_under_a_tracked_gitlink_is_refused(self):
        repo = self.tmp / "repo"
        self.write(repo / "vendored" / "x.txt", FILLER * 2 + ALPHA)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "update-index", "--add", "--cacheinfo",
            "160000,1111111111111111111111111111111111111111,vendored")

        code, out, _ = self.run_organ("--secrets-file", self.keyring, repo)

        self.assertEqual(code, 5)
        self.assertIn("sous-module", out)
        self.assertTrue(contains((repo / "vendored" / "x.txt").read_bytes(), VALUES))

    def test_a_nested_repository_is_judged_by_its_own_index(self):
        outer = self.tmp / "outer"
        inner = outer / "vendor"
        self.write(outer / "free.txt", FILLER * 2 + ALPHA)
        self.write(inner / "tracked.txt", FILLER * 2 + ALPHA)
        self.write(inner / "free.txt", FILLER * 2 + ALPHA)
        git(outer, "init", "-q", "-b", "main")
        git(inner, "init", "-q", "-b", "main")
        git(inner, "add", "tracked.txt")
        git(inner, "commit", "-q", "-m", "seed")

        code, _, _, manifest = self.apply(outer)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(self.entry(manifest, inner / "tracked.txt")["status"], "refused")
        self.assertEqual(self.entry(manifest, inner / "free.txt")["status"], "redacted")
        self.assertEqual(self.entry(manifest, outer / "free.txt")["status"], "redacted")

    def test_live_key_files_and_their_backups_are_refused(self):
        # Une sauvegarde de trousseau restaure la source : memes valeurs, aucun
        # lecteur. La caviarder detruirait le point de restauration sans retirer
        # le secret (#5361).
        live = [".env", ".env.production", ".claude.json", "credentials.json",
                ".claude/settings.json", ".claudish/config.json"]
        backups = [".env.bak-20261019", ".env~", ".claude/settings.json.bak-20261019",
                   ".claude.json.backup"]
        for rel in live + backups:
            self.write(self.corpus / rel, f"ENTRY={ALPHA}\n")
        # une sauvegarde qui ne restaure aucune source de cles reste une trace
        trace_backup = self.write(self.corpus / "notes.txt.bak", FILLER * 2 + ALPHA)

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        for rel in live + backups:
            entry = self.entry(manifest, self.corpus / rel)
            self.assertEqual(entry["status"], "refused", rel)
            self.assertIn("fichier de cles vivant", entry["reason"])
            self.assertTrue(contains((self.corpus / rel).read_bytes(), VALUES), rel)
        self.assertEqual(self.entry(manifest, trace_backup)["status"], "redacted")
        self.assertFalse(contains(trace_backup.read_bytes(), VALUES))

    def test_a_session_json_under_claude_is_measurable(self):
        session = self.write(self.corpus / ".claude" / "sessions" / "s1.json",
                             json.dumps({"token": ALPHA}) + "\n")
        plugin = self.write(self.corpus / ".claude" / "plugins" / "p.json",
                            json.dumps({"name": BRAVO}) + "\n")

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 0)
        self.assert_coherent(manifest, "apply")
        for path in (session, plugin):
            self.assertEqual(self.entry(manifest, path)["status"], "redacted", path)
            self.assertFalse(contains(path.read_bytes(), VALUES), path)
        self.assertEqual(json.loads(session.read_text(encoding="utf-8")),
                         {"token": "[REDACTED:DEMO_KEY_ALPHA]"})

    def test_the_keyring_itself_is_never_a_target(self):
        source = self.write(self.corpus / "source-keys.txt", f"DEMO_KEY_ALPHA={ALPHA}\n")
        other = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)

        code, _, _, manifest = self.apply(self.corpus, keyring=source)

        self.assertEqual(code, 5)
        source_entry = self.entry(manifest, source)
        self.assertEqual(source_entry["status"], "refused")
        self.assertIn("trousseau source", source_entry["reason"])
        self.assertTrue(contains(source.read_bytes(), VALUES))
        self.assertEqual(self.entry(manifest, other)["status"], "redacted")

    def test_hard_linked_files_are_refused(self):
        first = self.write(self.corpus / "first.log", FILLER * 2 + ALPHA)
        os.link(first, self.corpus / "second.log")

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 5)
        for name in ("first.log", "second.log"):
            entry = self.entry(manifest, self.corpus / name)
            self.assertEqual(entry["status"], "refused")
            self.assertIn("lien physique", entry["reason"])
            self.assertTrue(contains((self.corpus / name).read_bytes(), VALUES))

    def test_oversized_files_are_refused(self):
        big = self.write(self.corpus / "big.log", FILLER * 50 + ALPHA)

        code, _, _, manifest = self.apply(self.corpus, more=["--max-size-mb", "0.00001"])

        self.assertEqual(code, 5)
        entry = self.entry(manifest, big)
        self.assertEqual(entry["status"], "refused")
        self.assertIn("trop gros", entry["reason"])
        self.assertTrue(contains(big.read_bytes(), VALUES))

    def test_without_git_nothing_is_judged_untracked(self):
        self.make_corpus()
        before = snapshot(self.corpus)
        code, out, _ = self.run_organ("--secrets-file", self.keyring, self.corpus, "-Apply",
                                      "--manifest", self.manifest_path,
                                      env_extra={"PATH": ""})

        self.assertEqual(code, 5)
        self.assertEqual(out.count("git indisponible"), 4)
        self.assertEqual(snapshot(self.corpus), before)

    def test_io_error_is_reported_and_the_rest_is_processed(self):
        good = self.write(self.corpus / "good.log", FILLER * 2 + ALPHA)
        bad = self.write(self.corpus / "bad.log", FILLER * 2 + ALPHA)
        bad_before = bad.read_bytes()
        holder = None
        if os.name == "nt":
            holder = open(bad, "rb")  # un descripteur ouvert bloque le remplacement
        else:
            os.chmod(bad, 0)
        try:
            code, out, err, manifest = self.apply(self.corpus)
        finally:
            if holder is not None:
                holder.close()
            else:
                os.chmod(bad, 0o644)

        self.assertEqual(code, 2)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["exit_code"], 2)
        bad_entry = self.entry(manifest, bad)
        self.assertEqual((bad_entry["status"], bad_entry["reason"]), ("error", "PermissionError"))
        self.assertEqual(bad.read_bytes(), bad_before)
        self.assertFalse(contains(good.read_bytes(), VALUES))
        self.assertEqual(sorted(p.name for p in self.corpus.rglob("*redact-tmp*")), [])
        self.assert_no_value(out + err)

    @unittest.skipUnless(os.name == "nt", "les jonctions sont une chose Windows")
    def test_junctions_are_never_traversed(self):
        real = self.tmp / "real"
        protected = self.write(real / "x.log", FILLER * 2 + ALPHA)
        link = self.corpus / "link"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)],
                       capture_output=True, check=True)
        self.addCleanup(os.rmdir, link)  # retire le lien seul, jamais sa cible

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        link_entry = self.entry(manifest, link)
        self.assertEqual((link_entry["kind"], link_entry["status"]), ("dir", "refused"))
        self.assertIn("jonction", link_entry["reason"])
        self.assertTrue(contains(protected.read_bytes(), VALUES))

    @unittest.skipIf(os.name == "nt", "les liens symboliques demandent un privilege sous Windows")
    def test_symlinks_are_never_followed(self):
        real = self.tmp / "real"
        protected = self.write(real / "x.log", FILLER * 2 + ALPHA)
        os.symlink(real, self.corpus / "linkdir", target_is_directory=True)
        os.symlink(protected, self.corpus / "linkfile")
        plain = self.write(self.corpus / "plain.log", FILLER * 2 + ALPHA)

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(self.entry(manifest, self.corpus / "linkdir")["status"], "refused")
        self.assertEqual(self.entry(manifest, self.corpus / "linkfile")["status"], "refused")
        self.assertEqual(self.entry(manifest, plain)["status"], "redacted")
        self.assertTrue(contains(protected.read_bytes(), VALUES))

    # -- encodages -----------------------------------------------------------------

    def test_each_encoding_is_rewritten_in_its_own_bytes(self):
        body = FILLER * 3 + "valeur=" + ALPHA
        fixtures = {
            "utf8.txt": (body + "\n").encode("utf-8"),
            "utf8bom.txt": b"\xef\xbb\xbf" + (body + "\n").encode("utf-8"),
            "utf16le.txt": b"\xff\xfe" + (body + "\r\n").encode("utf-16-le"),
            "utf16be.txt": b"\xfe\xff" + (body + "\n").encode("utf-16-be"),
            "cp1252.txt": ("accentué\r\n" + body + "\r\n").encode("cp1252"),
            # 0x81 n'a pas de valeur en cp1252 : seul latin-1 relit ces octets
            "latin1.txt": b"caf\xe9 \x81 octet brut\r\n" + (body + "\r\n").encode("latin-1"),
        }
        for name, data in fixtures.items():
            self.write(self.corpus / name, data)
        # UTF-16 sans BOM : des octets NUL — refuse, jamais reecrit a l'aveugle
        self.write(self.corpus / "utf16nobom.txt", ("valeur=" + ALPHA + "\n").encode("utf-16-le"))

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 5)
        self.assert_coherent(manifest, "apply")
        codecs = {"utf8.txt": "utf-8", "utf8bom.txt": "utf-8", "utf16le.txt": "utf-16-le",
                  "utf16be.txt": "utf-16-be", "cp1252.txt": "cp1252", "latin1.txt": "latin-1"}
        mask = "[REDACTED:DEMO_KEY_ALPHA]"
        for name, codec in codecs.items():
            raw = (self.corpus / name).read_bytes()
            self.assertEqual(self.entry(manifest, self.corpus / name)["encoding"], codec)
            self.assertEqual(self.entry(manifest, self.corpus / name)["status"], "redacted", name)
            self.assertIn(mask.encode(codec), raw)
            self.assertFalse(contains(raw, VALUES), name)
        self.assertEqual((self.corpus / "utf8bom.txt").read_bytes()[:3], b"\xef\xbb\xbf")
        self.assertEqual((self.corpus / "utf16le.txt").read_bytes()[:2], b"\xff\xfe")
        self.assertEqual((self.corpus / "utf16be.txt").read_bytes()[:2], b"\xfe\xff")
        self.assertIn(b"\r\n", (self.corpus / "cp1252.txt").read_bytes())  # fins de ligne intactes
        self.assertEqual((self.corpus / "latin1.txt").read_bytes()[:6], b"caf\xe9 \x81")
        nobom = self.entry(manifest, self.corpus / "utf16nobom.txt")
        self.assertEqual(nobom["status"], "refused")
        self.assertIn("NUL", nobom["reason"])

    # -- d'ou viennent les valeurs ---------------------------------------------------

    def test_a_jsonl_transcript_stays_valid_line_by_line(self):
        """Le cas d'usage reel : un journal de session JSONL — chaque ligne doit
        rester du JSON valide une fois caviardee."""
        lines = [
            {"type": "user", "message": {"role": "user", "content": f"voici la cle {ALPHA}"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "text", "text": f"jeton {BRAVO}"}]}},
            {"type": "user", "toolUseResult": f"Authorization: Bearer {ALPHA}"},
        ]
        target = self.write(self.corpus / "session.jsonl",
                            "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines))

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 0)
        text = target.read_bytes().decode("utf-8")
        parsed = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]["message"]["content"], "voici la cle [REDACTED:DEMO_KEY_ALPHA]")
        self.assertEqual(parsed[1]["message"]["content"][0]["text"], "jeton [REDACTED:DEMO_TOKEN_BRAVO]")
        self.assertEqual(parsed[2]["toolUseResult"], "Authorization: Bearer [REDACTED:DEMO_KEY_ALPHA]")
        self.assertEqual(self.entry(manifest, target)["status"], "redacted")
        self.assert_no_value(text)

    def test_json_escaped_forms_are_masked_and_the_jsonl_stays_valid(self):
        """Une valeur qui porte un guillemet, une barre oblique inverse ou un
        accent s'ecrit echappee dans un JSON (`a\\"b`, `\\u00e9`) : la valeur nue
        ne la retrouvait pas et le fichier sortait [CLEAN] (#5917). Les formes
        echappees sont masquees, chaque ligne reste du JSON valide."""
        value = _synth("quoted") + 'a"b\\c' + "é"
        lines = [
            json.dumps({"text": f"cle {value} ici"}, ensure_ascii=True),
            json.dumps({"text": f"encore {value} la"}, ensure_ascii=False),
            "ligne brute : " + value,
        ]
        lines += [json.dumps({"type": "user", "content": FILLER.strip()}) for _ in range(3)]
        target = self.write(self.corpus / "session.jsonl", "\n".join(lines) + "\n")
        # les formes echappees calculees ici, sans l'organe : le test mesure le
        # comportement, pas la presence d'un utilitaire
        forms = [json.dumps(value, ensure_ascii=ascii_flag)[1:-1]
                 for ascii_flag in (False, True)]
        forms = [form for form in forms if form != value]
        self.assertEqual(len(forms), 2)
        self.assertIn(forms[1], lines[0])  # `\\u00e9` : forme ASCII
        self.assertIn(forms[0], lines[1])  # `a\\"b` : forme litterale
        self.assertNotIn(value, lines[0] + lines[1])  # la valeur nue ne suffit pas a les trouver

        code, out, err = self.run_organ("--from-env", "DEMO_KEY_QUOTED", self.corpus,
                                        "-Apply", "--manifest", self.manifest_path,
                                        env_extra={"DEMO_KEY_QUOTED": value})

        self.assertEqual(code, 0, err)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        entry = self.entry(manifest, target)
        self.assertEqual(entry["status"], "redacted")
        self.assertEqual(entry["occurrences"], {"DEMO_KEY_QUOTED": 3})
        self.assertEqual(entry["remaining"], 0)
        self.assert_coherent(manifest, "apply")
        text = target.read_bytes().decode("utf-8")
        lines_after = text.splitlines()
        self.assertEqual(len(lines_after), 6)
        # chaque ligne JSON est encore du JSON valide ; la ligne brute reste brute
        json_lines = [line for i, line in enumerate(lines_after) if i != 2]
        parsed = [json.loads(line) for line in json_lines]
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0]["text"], "cle [REDACTED:DEMO_KEY_QUOTED] ici")
        self.assertEqual(parsed[1]["text"], "encore [REDACTED:DEMO_KEY_QUOTED] la")
        self.assertEqual(lines_after[2], "ligne brute : [REDACTED:DEMO_KEY_QUOTED]")
        for needle in (value, *forms):
            self.assertNotIn(needle, text)
            self.assertNotIn(needle, out + err)
        self.assertNotIn(value, self.manifest_path.read_text(encoding="utf-8"))

    def test_only_secret_like_names_are_masked_unless_names_are_given(self):
        plain = self.write(self.corpus / "service.log",
                           "PORT=3000\n" + FILLER * 2 + f"{ALPHA}\n{CHARLIE}\n")

        code, out, _ = self.run_organ("--secrets-file", self.keyring, self.corpus)
        self.assertEqual(code, 0)
        self.assertIn("Note : PORT : nom sans KEY/TOKEN", out)
        self.assertIn("Note : DEMO_KEY_TINY : valeur trop courte", out)

        code, _, _, manifest = self.apply(self.corpus, more=["--names", "DEMO_KEY_ALPHA"])
        self.assertEqual(code, 0)
        self.assertEqual(manifest["secret_names"], ["DEMO_KEY_ALPHA"])
        text = plain.read_bytes().decode("utf-8")
        self.assertIn("PORT=3000", text)
        self.assertIn("[REDACTED:DEMO_KEY_ALPHA]", text)
        self.assertIn(CHARLIE, text)  # pas demandee, pas masquee

    def test_configuration_errors_stop_before_any_write(self):
        protected = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        before = protected.read_bytes()
        keyring = ["--secrets-file", self.keyring]
        targets = [self.corpus, "-Apply", "--manifest", self.manifest_path]
        cases = [
            [],  # aucune source
            keyring + ["--names", "DEMO_NOPE"],  # nom demande absent
            keyring + ["--names", "DEMO_KEY_TINY"],  # nommee, trop courte : erreur
            ["--names", "DEMO_KEY_ALPHA"],  # --names sans --secrets-file
            ["--from-env", "REDACT_ORGAN_ABSENT"],  # variable absente
        ]
        for head in cases:
            with self.subTest(head=head):
                code, out, err = self.run_organ(*head, *targets)
                self.assertEqual(code, 1, err)
                self.assertTrue(err.startswith("[ERROR]"), err)
                self.assert_no_value(out + err)
                self.assertFalse(self.manifest_path.exists())
        self.assertEqual(protected.read_bytes(), before)

    def test_a_missing_target_stops_before_any_write(self):
        protected = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        code, _, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                      self.tmp / "nowhere", "-Apply",
                                      "--manifest", self.manifest_path)
        self.assertEqual(code, 1)
        self.assertIn("cible inexistante", err)
        self.assertTrue(contains(protected.read_bytes(), VALUES))

    def test_a_manifest_path_on_a_key_file_stops_before_any_write(self):
        """Le manifeste est une seconde voie d'ecriture : mal ciblee, elle ne doit
        ecraser ni un fichier de cles vivant ni le trousseau — et le geste ne
        commence pas."""
        trace = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        live = self.write(self.tmp / ".env", f"LIVE_KEY={CHARLIE}\n")
        for manifest_path in (self.keyring, live, self.corpus):
            with self.subTest(manifest_path=manifest_path.name):
                code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                                "-Apply", "--manifest", manifest_path)
                self.assertEqual(code, 1, err)
                self.assertIn("chemin du manifeste", err)
                self.assert_no_value(out + err)
                self.assertEqual(trace.read_bytes().decode("utf-8"), FILLER * 2 + ALPHA)
        self.assertEqual(self.keyring.read_text(encoding="utf-8"), KEYRING)
        self.assertEqual(live.read_bytes().decode("utf-8"), f"LIVE_KEY={CHARLIE}\n")

    def test_a_manifest_path_inside_a_git_dir_stops_before_any_write(self):
        """rx#5183 (web2, should-fix) : le manifeste est une seconde voie
        d'ecriture — vise dans un `.git`, il ecrasait la config du depot avec le
        JSON du manifeste, exit 0. Meme garde qu'une cible : refus avant le geste
        (code 1, « manifeste mal cible »), fichier byte-identique."""
        outer = self.tmp / "outer"
        self.write(outer / "README.md", "seed\n")
        git(outer, "init", "-q", "-b", "main")
        git(outer, "add", "README.md")
        git(outer, "commit", "-q", "-m", "seed")
        # la cible est hors du depot : sans le garde, la passe se termine en code 0
        trace = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        git_dir = outer / ".git"
        config = git_dir / "config"
        original = config.read_bytes()
        before = snapshot(git_dir)

        for manifest_path in (config, git_dir / "HEAD", git_dir / "pointeur"):
            with self.subTest(manifest_path=manifest_path.name):
                code, out, err = self.run_organ("--secrets-file", self.keyring, trace,
                                                "-Apply", "--manifest", manifest_path)
                self.assertEqual(code, 1, err)
                self.assertTrue(err.startswith("[ERROR] chemin du manifeste"), err)
                self.assertIn("interieur de .git", err)
                self.assert_no_value(out + err)
                self.assertEqual(config.read_bytes(), original)
                # byte-identique, fichier cree compris : tout le `.git` est intact
                self.assertEqual(snapshot(git_dir), before)

        # le geste n'a pas commence : la trace porte encore sa valeur
        self.assertEqual(trace.read_bytes().decode("utf-8"), FILLER * 2 + ALPHA)

    def test_a_manifest_path_in_a_bare_repository_stops_before_any_write(self):
        """Meme trou, depot nu : sa `config` est celle d'un depot — le manifeste ne
        doit l'ecraser ni plus ni moins qu'un fichier pas encore existant du depot."""
        repo = self.tmp / "mirror.git"
        git(self.tmp, "init", "-q", "--bare", "mirror.git")
        config = repo / "config"
        original = config.read_bytes() + (
            f"[remote \"origin\"]\n\turl = https://u:{ALPHA}@host.invalid/x\n").encode()
        config.write_bytes(original)
        before = snapshot(repo)
        trace = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)

        for manifest_path in (config, repo / "nouveau-fichier.json"):
            with self.subTest(manifest_path=manifest_path.name):
                code, out, err = self.run_organ("--secrets-file", self.keyring, trace,
                                                "-Apply", "--manifest", manifest_path)
                self.assertEqual(code, 1, err)
                self.assertTrue(err.startswith("[ERROR] chemin du manifeste"), err)
                self.assertIn("depot git nu", err)
                self.assert_no_value(out + err)
                self.assertEqual(config.read_bytes(), original)
                self.assertEqual(snapshot(repo), before)

        self.assertEqual(trace.read_bytes().decode("utf-8"), FILLER * 2 + ALPHA)

    def test_a_normal_manifest_path_still_works(self):
        """Le garde ne doit pas rendre l'organe muet : un manifeste ordinaire
        s'ecrit toujours — hors depot, et dans un arbre de travail a cote du
        `.git` (la garde porte sur l'interieur de `.git`, pas sur le depot)."""
        trace = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        code, out, err, manifest = self.apply(trace)
        self.assertEqual((code, err), (0, ""))
        self.assert_coherent(manifest, "apply")
        self.assertEqual(self.entry(manifest, trace)["status"], "redacted")
        self.assertNotIn(ALPHA, trace.read_text(encoding="utf-8"))
        self.assertFalse(contains(self.manifest_path.read_bytes(), VALUES))

        outer = self.tmp / "outer"
        self.write(outer / "README.md", "seed\n")
        git(outer, "init", "-q", "-b", "main")
        git(outer, "add", "README.md")
        git(outer, "commit", "-q", "-m", "seed")
        trace = self.write(outer / "trace.log", FILLER * 2 + ALPHA)

        code, out, err = self.run_organ("--secrets-file", self.keyring, trace,
                                        "-Apply", "--manifest", outer / "manifest.json")

        self.assertEqual((code, err), (0, ""))
        self.assert_no_value(out + err)
        written = outer / "manifest.json"
        self.assertTrue(written.is_file(), "le manifeste n'a pas ete ecrit")
        manifest = json.loads(written.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "apply")
        self.assertEqual(self.entry(manifest, trace)["status"], "redacted")
        self.assertNotIn(ALPHA, trace.read_text(encoding="utf-8"))
        self.assertFalse(contains(written.read_bytes(), VALUES))

    def test_values_can_come_from_the_environment_by_name_only(self):
        trace = self.write(self.corpus / "trace.log", FILLER * 2 + f"{BRAVO}\n")
        command = [sys.executable, str(SCRIPT), "--from-env", "REDACT_ORGAN_DEMO",
                   str(self.corpus), "-Apply", "--manifest", str(self.manifest_path)]
        env = {**os.environ, **GIT_ENV, "REDACT_ORGAN_DEMO": BRAVO}

        proc = subprocess.run(command, cwd=str(self.tmp), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(BRAVO, " ".join(command))  # jamais sur la ligne de commande
        self.assert_no_value(proc.stdout + proc.stderr)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["sources"], ["env:REDACT_ORGAN_DEMO"])
        self.assertEqual(trace.read_bytes().decode("utf-8"),
                         FILLER * 2 + "[REDACTED:REDACT_ORGAN_DEMO]\n")

    def test_a_dsn_and_a_webhook_url_are_masked_by_default(self):
        # noms standard du RSM : aucun KEY/TOKEN dans le nom, retenus par defaut ;
        # le mot de passe d'un DSN est cherche aussi seul (#5361)
        password = _synth("dsn-pass", 24)
        hook_token = _synth("hook-token", 24)
        dsn = f"postgres://store:{password}@db.example.invalid:5432/store"
        hook = f"https://hooks.example.invalid/services/{hook_token}"
        keyring = self.write(self.tmp / "rsm.env",
                             f"UNIFIED_STORE_PG_URL={dsn}\n"
                             f"NOTIFICATION_WEBHOOK_URL={hook}\n")
        full = self.write(self.corpus / "full.log", FILLER * 2 + f"{dsn}\nhook={hook}\n")
        bare = self.write(self.corpus / "bare.log", FILLER * 2 + f"mdp={password}\n")

        code, out, err, manifest = self.apply(self.corpus, keyring=keyring)

        self.assertEqual(code, 0, err)
        self.assert_coherent(manifest, "apply")
        for path in (full, bare):
            self.assertEqual(self.entry(manifest, path)["status"], "redacted", path)
            self.assertFalse(contains(path.read_bytes(), (password, hook_token)), path)
        self.assertNotIn(password, out + err)
        self.assertNotIn(hook_token, out + err)
        dumped = json.dumps(manifest)
        self.assertNotIn(password, dumped)
        self.assertNotIn(hook_token, dumped)
        names = manifest["secret_names"]
        self.assertIn("UNIFIED_STORE_PG_URL", names)
        self.assertIn("NOTIFICATION_WEBHOOK_URL", names)
        self.assertIn("UNIFIED_STORE_PG_URL[password]", names)

    def test_url_parts_are_derived_with_from_env(self):
        password = _synth("env-pass", 24)
        token = _synth("env-token", 24)
        dsn = f"postgres://store:{password}@db.example.invalid:5432/store?token={token}"
        trace = self.write(self.corpus / "env.log", FILLER * 2 + f"{password}\n{token}\n")

        code, _, err, manifest = self.apply(
            self.corpus, more=("--from-env", "DEMO_DSN"), env={"DEMO_DSN": dsn})

        self.assertEqual(code, 0, err)
        self.assertEqual(self.entry(manifest, trace)["status"], "redacted")
        self.assertFalse(contains(trace.read_bytes(), (password, token)))
        self.assertIn("DEMO_DSN[password]", manifest["secret_names"])
        self.assertIn("DEMO_DSN[token]", manifest["secret_names"])

    def test_a_value_contained_in_a_mask_is_refused(self):
        keyring = self.write(self.tmp / "mask-keyring.env", "DEMO_KEY_TRAP=REDACTED\n")
        protected = self.write(self.corpus / "trace.log", FILLER * 2 + "REDACTED\n")

        code, _, err = self.run_organ("--secrets-file", keyring, self.corpus, "-Apply")

        self.assertEqual(code, 1)
        self.assertIn("figure dans le masque", err)
        self.assertEqual(protected.read_bytes().decode("utf-8"), FILLER * 2 + "REDACTED\n")

    def test_unreadable_keyring_is_an_error_without_a_value(self):
        protected = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        directory_keyring = self.tmp / "not-a-file"
        directory_keyring.mkdir()

        code, out, err = self.run_organ("--secrets-file", directory_keyring, self.corpus,
                                        "-Apply")

        self.assertEqual(code, 1)
        self.assertIn("trousseau illisible", err)
        self.assert_no_value(out + err)
        self.assertTrue(contains(protected.read_bytes(), VALUES))

    # -- ce qui est publie -----------------------------------------------------------

    def test_fingerprint_is_shortened_when_a_value_dominates_the_file(self):
        small = self.write(self.corpus / "token.txt", ALPHA)
        large = self.write(self.corpus / "large.log", FILLER * 40 + ALPHA)
        small_sha = hashlib.sha256(ALPHA.encode()).hexdigest()
        large_sha = hashlib.sha256((FILLER * 40 + ALPHA).encode()).hexdigest()

        code, _, _, manifest = self.apply(self.corpus)

        self.assertEqual(code, 0)
        small_entry = self.entry(manifest, small)
        self.assertEqual((small_entry["fingerprint_shortened"], small_entry["sha256_before"]),
                         (True, small_sha[:8]))
        large_entry = self.entry(manifest, large)
        self.assertEqual((large_entry["fingerprint_shortened"], large_entry["sha256_before"]),
                         (False, large_sha))

    def test_a_file_name_that_carries_a_value_is_masked_in_every_output(self):
        named = self.write(self.corpus / f"copy-{ALPHA}.txt", FILLER * 2 + ALPHA)
        masked_name = str(named).replace(ALPHA, "[REDACTED:DEMO_KEY_ALPHA]")

        code, out, err, manifest = self.apply(self.corpus)

        self.assertEqual(code, 0)
        self.assert_no_value(out + err)
        self.assert_no_value(self.manifest_path.read_text(encoding="utf-8"))
        self.assertIn(masked_name, out)
        self.assertTrue(named.exists())
        self.assertEqual(self.entry(manifest, masked_name)["status"], "redacted")

    def test_manifest_in_dry_run_only_when_asked(self):
        self.make_corpus()
        code, _, err = self.run_organ("--secrets-file", self.keyring, self.corpus)
        self.assertEqual((code, err), (5, ""))
        self.assertEqual({p.name for p in self.tmp.iterdir()}, {"corpus", "keys.env"})

        asked = self.tmp / "dry.json"
        code, _, _ = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                    "--manifest", asked)
        self.assertEqual(code, 5)
        dry = json.loads(asked.read_text(encoding="utf-8"))
        self.assert_coherent(dry, "dry-run")
        self.assertEqual(dry["totals"]["files_would_redact"], 2)
        self.assertTrue(contains((self.corpus / "a.log").read_bytes(), VALUES))

    def test_walk_order_is_deterministic(self):
        self.write(self.corpus / "z.log", FILLER * 2 + ALPHA)
        self.write(self.corpus / "a" / "m.log", FILLER * 2 + ALPHA)
        self.write(self.corpus / "a" / "b" / "c.log", "rien\n")
        orders = []
        for index in (1, 2):
            asked = self.tmp / f"dry-{index}.json"
            self.run_organ("--secrets-file", self.keyring, self.corpus, "--manifest", asked)
            orders.append([e["path"] for e in json.loads(asked.read_text(encoding="utf-8"))["files"]])
        self.assertEqual(orders[0], orders[1])
        self.assertEqual(len(orders[0]), 3)

    @unittest.skipIf(os.name == "nt", "le mode POSIX n'existe pas sous Windows")
    def test_file_mode_is_preserved(self):
        target = self.write(self.corpus / "mode.log", FILLER * 2 + ALPHA)
        os.chmod(target, 0o640)

        code, _, _, _ = self.apply(self.corpus)

        self.assertEqual(code, 0)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    # -- repetition, sauvegarde verifiee, retablissement (#5917) ----------------------

    def test_rehearse_masks_only_the_copies_and_leaves_the_targets_intact(self):
        """L'essai a blanc avant toute ecriture : chaque fichier a caviarder est
        copie dans un dossier lateral, le masque est applique SUR LA COPIE et la
        copie relue ; la cible garde ses octets, sa taille et son mtime."""
        self.make_corpus()
        before = snapshot(self.corpus)
        side = self.tmp / "repetition"
        manifest_path = self.tmp / "rehearsal.json"

        code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                        "--rehearse", side, "--manifest", manifest_path)

        self.assertEqual(code, 5, err)  # blob.bin reste refuse : pas un succes
        self.assertEqual(snapshot(self.corpus), before)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "rehearse")
        self.assertEqual(manifest["rehearse_dir"], str(side))
        self.assertIn("REPETITION", out)
        self.assertIn("Aucune ecriture sur les cibles.", out)
        self.assertIn("[REHEARSED]", out)
        for rel in ("a.log", "sub/b.txt"):
            entry = self.entry(manifest, self.corpus / rel)
            self.assertEqual(entry["status"], "would-redact", rel)
            rehearsal = entry["rehearsal"]
            self.assertEqual(rehearsal["copy"], f"corpus/{rel}")
            self.assertTrue(rehearsal["verified"], rel)
            self.assertTrue(rehearsal["reread_ok"])
            self.assertEqual(rehearsal["occurrences_after"], 0)
            copy_raw = (side / rehearsal["copy"]).read_bytes()
            self.assertIn("[REDACTED:", copy_raw.decode("utf-8"))
            self.assertFalse(contains(copy_raw, VALUES), rel)
            self.assertEqual(hashlib.sha256(copy_raw).hexdigest(),
                             rehearsal["copy_sha256_after"])
        # ni un fichier propre ni un fichier refuse ne sont copies
        clean = self.entry(manifest, self.corpus / "clean.txt")
        self.assertEqual((clean["status"], clean["rehearsal"]), ("clean", None))
        refused = self.entry(manifest, self.corpus / "blob.bin")
        self.assertEqual((refused["status"], refused["rehearsal"]), ("refused", None))
        copies = sorted(p.relative_to(side).as_posix()
                        for p in side.rglob("*") if p.is_file())
        self.assertEqual(copies, ["corpus/a.log", "corpus/sub/b.txt"])
        self.assert_no_value(out + err)
        self.assert_no_value(manifest_path.read_text(encoding="utf-8"))

    def test_rehearse_writes_its_manifest_by_default(self):
        self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        side = self.tmp / "repetition"

        code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                        "--rehearse", side)

        self.assertEqual(code, 0, err)
        produced = list(self.tmp.glob("redact-rehearsal-*.json"))
        self.assertEqual(len(produced), 1)
        manifest = json.loads(produced[0].read_text(encoding="utf-8"))
        self.assertEqual(manifest["mode"], "rehearse")
        self.assertEqual(manifest["rehearse_dir"], str(side))
        self.assert_coherent(manifest, "rehearse")

    def test_a_side_dir_is_refused_unless_empty_outside_targets_and_git(self):
        """Le dossier lateral recoit des copies qui portent les valeurs : ni un
        dossier plein, ni un fichier, ni l'interieur d'une cible (rescannee et
        caviardee au passage suivant), ni un dossier de travail git (`git add -A`
        embarquerait les valeurs). Rien n'est cree, rien n'est ecrit."""
        target = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        full = self.tmp / "plein"
        self.write(full / "pris.txt", "deja occupe\n")
        repo = self.tmp / "depot"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        inside_repo = repo / "copies"
        inside_repo.mkdir()
        before = snapshot(self.tmp)
        cases = [
            (full, "n'est pas vide"),
            (target, "n'est pas un dossier"),
            (self.corpus / "interieur", "chevauche une cible"),
            (inside_repo, "dossier de travail git"),
        ]
        for side, needle in cases:
            for flag in ("--rehearse", "--backup-dir"):
                extra = ("-Apply", "--manifest", self.manifest_path) if flag == "--backup-dir" else ()
                with self.subTest(side=str(side), flag=flag):
                    code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                                    flag, side, *extra)
                    self.assertEqual(code, 1, err)
                    self.assertIn(needle, err)
                    self.assert_no_value(out + err)
                    self.assertEqual(snapshot(self.tmp), before)
                    self.assertFalse((self.tmp / "interieur").exists())
                    self.assertFalse(self.manifest_path.exists())

    def test_rehearse_and_backup_flags_refuse_impossible_combinations(self):
        target = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        before = target.read_bytes()
        side = self.tmp / "laterale"

        code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                        "--rehearse", side, "-Apply",
                                        "--manifest", self.manifest_path)
        self.assertEqual(code, 1)
        self.assertIn("--rehearse et -Apply", err)
        self.assertFalse(side.exists())
        self.assertFalse(self.manifest_path.exists())
        self.assertEqual(target.read_bytes(), before)

        code, out, err = self.run_organ("--secrets-file", self.keyring, self.corpus,
                                        "--backup-dir", side, "--manifest", self.manifest_path)
        self.assertEqual(code, 1)
        self.assertIn("--backup-dir n'est lu que par -Apply", err)
        self.assertFalse(side.exists())
        self.assertFalse(self.manifest_path.exists())
        self.assertEqual(target.read_bytes(), before)

    def test_apply_with_backup_dir_keeps_a_verified_copy_of_every_original(self):
        """La sauvegarde : chaque fichier a caviarder est copie octet pour octet
        dans le dossier lateral (verifiee par sha256) avant la premiere ecriture ;
        le manifeste nomme chaque copie ; la sortie dit que la sauvegarde PORTE
        les valeurs."""
        self.write(self.corpus / "a.log", FILLER * 3 + f"cle={ALPHA}\njeton {BRAVO}\n")
        self.write(self.corpus / "clean.txt", "rien a voir ici\n")
        self.write(self.corpus / "sub" / "b.txt", FILLER * 3 + f"{BRAVO}\n")
        original = {rel: (self.corpus / rel).read_bytes() for rel in ("a.log", "sub/b.txt")}
        backup = self.tmp / "sauvegarde"

        code, out, err, manifest = self.apply(self.corpus, more=["--backup-dir", str(backup)])

        self.assertEqual(code, 0, err)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["backup_dir"], str(backup))
        self.assertIn(f"Sauvegarde : {backup}", out)
        self.assertIn("PORTE les valeurs", out)
        for rel, raw in original.items():
            entry = self.entry(manifest, self.corpus / rel)
            self.assertEqual((entry["status"], entry["rolled_back"]), ("redacted", False))
            self.assertEqual(entry["backup"], f"corpus/{rel}")
            self.assertEqual((backup / entry["backup"]).read_bytes(), raw)
            self.assertFalse(contains((self.corpus / rel).read_bytes(), VALUES), rel)
            self.assertIn(f"— sauvegarde : corpus/{rel}", out)
        clean = self.entry(manifest, self.corpus / "clean.txt")
        self.assertEqual((clean["status"], clean["backup"]), ("clean", None))
        mirrored = sorted(p.relative_to(backup).as_posix()
                          for p in backup.rglob("*") if p.is_file())
        self.assertEqual(mirrored, ["corpus/a.log", "corpus/sub/b.txt"])
        self.assert_no_value(out + err)
        self.assert_no_value(self.manifest_path.read_text(encoding="utf-8"))

    def test_output_is_utf8_whatever_the_console_code_page(self):
        """Un siege a console cp1252 ecrivait le tiret cadratin en 0x97 dans un tube :
        le lecteur qui decode en UTF-8 recevait U+FFFD et la suite devenait rouge
        alors que la CI (UTF-8) restait verte. La sortie de l'organe est UTF-8 sur
        tout siege, comme son manifeste."""
        self.write(self.corpus / "a.log", FILLER * 3 + f"cle={ALPHA}\n")
        backup = self.tmp / "sauvegarde"

        code, out, err, _manifest = self.apply(self.corpus, more=["--backup-dir", str(backup)],
                                               env={"PYTHONIOENCODING": "cp1252"})

        self.assertEqual(code, 0, err)
        self.assertIn("— APPLY (ecriture sur place)", out)
        self.assertIn("— sauvegarde : corpus/a.log", out)
        self.assertNotIn("�", out + err)
        self.assert_no_value(out + err)

    def test_every_backup_is_verified_before_the_first_write(self):
        """Deux phases : quand la premiere ecriture commence, TOUTES les sauvegardes
        sont deja sur disque — une sauvegarde entre deux ecritures laisserait les
        fichiers suivants sans point de restauration."""
        self.write(self.corpus / "a.log", FILLER * 2 + f"{ALPHA}\n")
        self.write(self.corpus / "sub" / "b.txt", FILLER * 2 + f"{BRAVO}\n")
        backup = self.tmp / "sauvegarde"
        ordered = rlt.ordered_secrets([("DEMO_KEY_ALPHA", ALPHA), ("DEMO_TOKEN_BRAVO", BRAVO)])
        seen = []
        real_commit = rlt.commit_file

        def commit_after_backups(entry, plan, backup_dir=None):
            seen.append(sorted(p.relative_to(backup_dir).as_posix()
                               for p in backup_dir.rglob("*") if p.is_file()))
            return real_commit(entry, plan, backup_dir)

        from unittest.mock import patch
        with patch.object(rlt, "commit_file", side_effect=commit_after_backups):
            entries = rlt.redact_tree([self.corpus], ordered, 100000, True, [],
                                      backup_dir=backup)

        self.assertEqual(seen, [["corpus/a.log", "corpus/sub/b.txt"]] * 2)
        self.assertEqual([e["status"] for e in entries], ["redacted"] * 2)
        self.assertEqual((backup / "corpus" / "a.log").read_bytes(),
                         (FILLER * 2 + f"{ALPHA}\n").encode("utf-8"))

    def test_a_reread_that_leaves_an_occurrence_restores_the_file(self):
        """Une reecriture dont la relecture laisse une valeur n'est pas un etat
        accepte : avec une sauvegarde verifiee, le fichier est retabli octet pour
        octet, statut `rolled-back`, exit 3 — jamais un succes sur une promesse."""
        target = self.write(self.corpus / "trace.log", FILLER * 2 + f"cle={ALPHA}\n")
        original = target.read_bytes()
        backup = self.tmp / "sauvegarde"
        real_write = rlt.write_bytes_atomically

        def write_then_reintroduce(path, data, mode=None, prefix=".redact-tmp-",
                                   expected=None):
            real_write(path, data, mode, prefix=prefix, expected=expected)
            if prefix == ".redact-tmp-":  # un ecrivain concurrent remet la valeur
                with open(path, "ab") as stream:
                    stream.write(b"\n" + ALPHA.encode())

        from unittest.mock import patch
        with patch.object(rlt, "write_bytes_atomically", side_effect=write_then_reintroduce):
            entries = rlt.redact_tree([self.corpus], [("DEMO_KEY_ALPHA", ALPHA)], 100000,
                                      True, [], backup_dir=backup)

        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["status"], "rolled-back")
        self.assertTrue(entry["rolled_back"])
        self.assertTrue(entry["restored_ok"])
        self.assertEqual(entry["remaining"], entry["occurrences_total"])
        self.assertGreater(entry["remaining"], 0)
        self.assertEqual(entry["backup"], "corpus/trace.log")
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual((backup / entry["backup"]).read_bytes(), original)
        self.assertEqual(entry["bytes_after"], len(original))
        self.assertTrue(hashlib.sha256(original).hexdigest().startswith(entry["sha256_after"]))
        self.assertEqual(rlt.exit_code(entries), rlt.EXIT_REMAINING)
        totals = rlt.summarize(entries, 1)
        self.assertEqual(totals["files_rolled_back"], 1)
        self.assertEqual(totals["files_redacted"], 0)
        self.assertEqual(totals["occurrences_replaced"], 0)
        self.assertEqual(totals["occurrences_remaining"], entry["remaining"])

        outlet = rlt.Outlet()
        outlet.ordered = [("DEMO_KEY_ALPHA", ALPHA)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rlt.print_report(outlet, "apply", [("DEMO_KEY_ALPHA", ALPHA)], [], entries,
                             [self.corpus], backup, "Dossier de sauvegarde")
        report = buf.getvalue()
        self.assertIn("[ROLLED-BACK]", report)
        self.assertIn("retabli depuis corpus/trace.log", report)
        self.assertIn("1 retabli(s)", report)
        self.assertNotIn(ALPHA, report)

    # -- fonctions -------------------------------------------------------------------

    def test_parse_env_file(self):
        text = ("# commentaire\n"
                "\n"
                "A=1\n"
                "export B=\"deux mots\"\n"
                "C='simple'\n"
                "D=  espaces  \n"
                "sans egal\n"
                "nom invalide=x\n")
        entries, skipped = rlt.parse_env_file(text)
        self.assertEqual(entries,
                         [("A", "1"), ("B", "deux mots"), ("C", "simple"), ("D", "espaces")])
        self.assertEqual(skipped, 2)

    def test_parse_env_file_hash_forms(self):
        ambiguous = []
        entries, skipped = rlt.parse_env_file(
            "A=val #c\n"
            "B=\"q v\" # note\n"
            "C=x#y\n"
            "D=\"#dans la citation\"\n"
            "E=#tout\n", ambiguous)
        self.assertEqual(entries, [("A", "val #c"), ("A", "val"), ("B", "q v"),
                                   ("C", "x#y"), ("C", "x"), ("D", "#dans la citation"),
                                   ("E", "#tout")])
        self.assertEqual((skipped, ambiguous), (0, ["A", "C"]))

    def test_is_live_key_file(self):
        tmp = Path(self.tmp.name)
        live = [".env", ".ENV", ".env.production", ".claude.json", "credentials.json",
                ".claude/settings.json", ".claude/settings.local.json",
                ".claudish/config.json",
                # sauvegardes d'une source de cles : memes valeurs, aucun lecteur
                ".env.bak-20261019", ".env~", ".claude.json.backup",
                ".claude/settings.json.bak-x"]
        for rel in live:
            self.assertTrue(rlt.is_live_key_file(tmp / rel), rel)
        # ni une configuration vivante, ni la sauvegarde de l'une : une trace
        for rel in ["config.json", "env.md", ".claude/sessions/abc.json",
                    ".claude/plugins/p.json", ".claude/state/x.json", "notes.json.bak"]:
            self.assertFalse(rlt.is_live_key_file(tmp / rel), rel)

    def test_url_secret_parts(self):
        self.assertEqual(rlt.url_secret_parts("postgres://u:p4ssw0rd-x@h:5432/db"),
                         [("password", "p4ssw0rd-x")])
        parts = rlt.url_secret_parts("https://h/x?token=tok12345&page=2")
        self.assertIn(("token", "tok12345"), parts)
        self.assertNotIn("page", [tag for tag, _ in parts])
        # la forme URL-decodee d'un mot de passe est cherchable en clair
        self.assertIn(("password", "p@ss"), rlt.url_secret_parts("https://u:p%40ss@h/"))
        self.assertEqual(rlt.url_secret_parts("pas une url"), [])

    def test_ordered_secrets_longest_first(self):
        # BRAVO (34) est la plus longue ; ALPHA (28) en est un prefixe ; CHARLIE (28)
        ordered = rlt.ordered_secrets([("A", ALPHA), ("C", CHARLIE), ("B", BRAVO)])
        self.assertEqual([name for name, _ in ordered], ["B", "A", "C"])

    def test_json_escaped_forms_and_their_order(self):
        # sans caractere a echapper, aucune forme supplementaire
        self.assertEqual(rlt.json_escaped_forms("valeur-simple"), [])
        # un accent : la forme ASCII `é` (la forme litterale est la valeur)
        self.assertEqual(rlt.json_escaped_forms("é"), ["\\u00e9"])
        # guillemet seul : les deux passes d'echappement donnent la meme forme
        self.assertEqual(rlt.json_escaped_forms('a"b'), ['a\\"b'])
        # guillemet + accent : deux formes distinctes, la plus longue d'abord ensuite
        value = 'a"bé'
        self.assertEqual(rlt.json_escaped_forms(value), ['a\\"bé', 'a\\"b\\u00e9'])
        extended = rlt.with_escaped_forms([("DEMO_KEY_X", value)])
        self.assertEqual([kept for _, kept in extended],
                         ['a\\"b\\u00e9', 'a\\"bé', value])
        self.assertEqual({name for name, _ in extended}, {"DEMO_KEY_X"})
        # une forme deja connue (ici la valeur de B) n'est pas dupliquee
        dup = rlt.with_escaped_forms([("A", 'a"b'), ("B", 'a\\"b')])
        self.assertEqual([(name, kept) for name, kept in dup if kept == 'a\\"b'], [("B", 'a\\"b')])
        self.assertEqual(len(dup), 3)


if __name__ == "__main__":
    unittest.main()
