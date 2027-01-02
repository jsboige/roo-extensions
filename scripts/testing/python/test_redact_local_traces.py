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
    tout avant la premiere ecriture et retablit un fichier mal caviarde ;
  - au-dela de `--stream-above-mb`, le chemin EN FLUX rend ce que rend le chemin
    court, la memoire bornee a un bloc, une ligne sans fin de ligne comprise ;
  - une relecture impossible apres l'ecriture se dit « ecrit, non verifie » (code 6)
    et un geste interrompu laisse un manifeste qui dit ce qui est etabli (#6011).

Stdlib `unittest` seulement, sans reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.

Toutes les valeurs ci-dessous sont SYNTHETIQUES (repetition d'un alphabet, aucune
forme de cle) : le fichier n'en contient aucune en litteral.
"""

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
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


def encoded_values(text, values):
    """Les valeurs qu'un texte porte encore encodees en base64. Mesure sans
    l'organe : chaque suite de caracteres base64 est decodee a ses quatre departs
    possibles, dans les deux alphabets, et la valeur y est cherchee en clair."""
    found = set()
    for run in re.findall(r"[A-Za-z0-9+/_-]{8,}", text):
        standard = run.replace("-", "+").replace("_", "/")
        for start in range(4):
            part = standard[start:]
            decoded = base64.b64decode(part[:len(part) // 4 * 4])
            rest = part[len(part) // 4 * 4:]
            if len(rest) > 1:
                decoded += base64.b64decode(rest + "=" * (4 - len(rest)))
            found.update(value for value in values if value.encode("utf-8") in decoded)
    return found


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


def peak_of_windows_process(handle):
    """Pic de memoire d'un processus Windows (octets), depuis un descripteur encore
    ouvert : la plus grande des pointes de jeu de residence et de charge de commit.
    Les compteurs se lisent apres la fin du processus — le descripteur le tient."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    query = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    info = Counters()
    info.cb = ctypes.sizeof(Counters)
    if not query(handle, ctypes.byref(info), info.cb):
        raise OSError(ctypes.GetLastError(), "GetProcessMemoryInfo")
    return max(info.PeakWorkingSetSize, info.PeakPagefileUsage)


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
                      "rolled-back": "files_rolled_back",
                      "written-unverified": "files_written_unverified",
                      "interrupted": "files_interrupted"}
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
                             if e["status"] in ("redacted", "remaining", "written-unverified")))
        if mode == "apply":
            self.assertEqual(totals["files_would_redact"], 0)
        else:
            self.assertEqual(totals["files_redacted"] + totals["files_remaining"]
                             + totals["files_rolled_back"]
                             + totals["files_written_unverified"], 0)
        # `written` dit ce qui a ete reecrit ; seul un fichier ecrit ET relu est `verified`.
        for entry in files:
            if entry["status"] == "interrupted":
                # geste interrompu : en -Apply, ecrit ou non, le manifeste ne le
                # dit pas — il ne dit pas « rien ecrit ».
                if mode == "apply":
                    self.assertIsNone(entry["written"])
                    self.assertEqual(entry["remaining"], entry["occurrences_total"])
                    self.assertIn("non etabli", entry["reason"])
                else:
                    self.assertEqual(entry["written"], False)
                self.assertFalse(entry["verified"])
                continue
            self.assertEqual(entry["written"],
                             entry["status"] in ("redacted", "remaining", "rolled-back",
                                                 "written-unverified"))
            self.assertEqual(entry["verified"],
                             entry["status"] in ("redacted", "remaining", "rolled-back"))
            if entry["status"] == "written-unverified":
                # rien n'est declare disparu sur un fichier qu'on n'a pas pu relire
                self.assertEqual(entry["remaining"], entry["occurrences_total"])
        self.assertEqual(totals["occurrences_unmeasured"],
                         sum(e["remaining"] for e in files
                             if e["status"] in ("written-unverified", "interrupted")))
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

    def test_a_short_cut_form_is_not_read_as_a_short_value(self):
        # rx (02/01/2027) : `NOM=ab#<valeur>` — le chargeur peut tronquer la valeur
        # au `#`. La forme coupee (« ab ») est trop courte pour etre masquee seule,
        # mais le secret n'est pas trop court : la note doit le dire, pas accuser
        # la valeur entiere — qui, elle, est masquee.
        self.write(self.keyring, f"DEMO_KEY_ALPHA=ab#{ALPHA}\n")
        target = self.write(self.corpus / "trace.log", f"cle ab#{ALPHA} fin\n")
        code, out, err = self.run_organ("--secrets-file", self.keyring, target)
        self.assertEqual(code, 0, err)
        self.assertIn("DEMO_KEY_ALPHA : forme derivee trop courte (< 8), non masquee", out)
        self.assertIn("la valeur entiere est masquee", out)
        self.assertNotIn("DEMO_KEY_ALPHA : valeur trop courte", out)
        self.assertIn("[DRY-RUN]", out)

    def test_naming_a_value_with_a_short_cut_form_does_not_stop_the_gesture(self):
        # Avant la correction, la forme coupee trop courte passait par
        # `offer_secret` en mode explicite : ConfigError, exit 1 — nommer la
        # variable empechait le geste alors que la valeur entiere etait
        # parfaitement masquable.
        whole = f"ab#{ALPHA}"
        self.write(self.keyring, f"DEMO_KEY_ALPHA={whole}\n")
        target = self.write(self.corpus / "trace.log", f"cle {whole} fin\n")
        code, out, err, manifest = self.apply(target, more=["--names", "DEMO_KEY_ALPHA"])
        self.assertEqual(code, 0, err)
        self.assertIn("DEMO_KEY_ALPHA : forme derivee trop courte (< 8), non masquee", out)
        self.assertNotIn(ALPHA, target.read_text(encoding="utf-8"))
        self.assertEqual(self.entry(manifest, target)["status"], "redacted")

    def test_a_short_value_is_still_refused_and_says_so(self):
        # La valeur ENTIERE trop courte garde sa note « valeur trop courte » : la
        # distinction ne concerne que les formes coupees d'un `#`.
        self.write(self.keyring, KEYRING + "DEMO_TOKEN_TINY=ab#cd\n")
        target = self.write(self.corpus / "trace.log", "cle ab#cd fin\n")
        code, out, err = self.run_organ("--secrets-file", self.keyring, target)
        self.assertEqual(code, 0, err)
        self.assertIn("DEMO_TOKEN_TINY : valeur trop courte (< 8), non masquee", out)
        self.assertIn("DEMO_TOKEN_TINY : forme derivee trop courte (< 8), non masquee", out)
        self.assertIn("n'est pas masquee non plus", out)
        # la valeur entiere n'est pas masquee : le dry-run ne touche pas au fichier
        self.assertIn("cle ab#cd fin", target.read_text(encoding="utf-8"))

    def test_the_whole_value_is_masked_when_its_cut_form_is_short(self):
        whole = f"ab#{ALPHA}"
        self.write(self.keyring, f"DEMO_KEY_ALPHA={whole}\n")
        target = self.write(self.corpus / "trace.log", f"cle {whole} fin\n")
        code, out, err, manifest = self.apply(target)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.entry(manifest, target)["status"], "redacted")
        self.assertEqual(self.entry(manifest, target)["occurrences"], {"DEMO_KEY_ALPHA": 1})
        text = target.read_text(encoding="utf-8")
        self.assertNotIn(ALPHA, text)  # la queue de la valeur part avec elle
        self.assertIn("cle [REDACTED:DEMO_KEY_ALPHA] fin", text)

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

    def test_base64_forms_are_masked_wherever_the_value_starts(self):
        """Une cle ecrite en base64 sortait [CLEAN] (#5917, residus de nanoclaw) :
        seule, dans un en-tete encode entier, dans un `Basic`. Les trois restes
        modulo 3 du texte qui la precede changent toute son ecriture ; l'alphabet
        `-_` d'une URL aussi, des qu'elle porte un accent ou un `?`."""
        value = _synth("sixtyfour") + "é?~ÿ>"
        std = lambda text: base64.b64encode(text.encode("utf-8")).decode("ascii")
        url = lambda text: base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
        carriers = [
            std(value), std("x-proxy-key: " + value), "Basic " + std("ab:" + value),
            std("un" + value + "suite"), url("u" + value + "&page=2"), url(value).rstrip("="),
            url("xy" + value + "z"),
        ]
        self.assertNotEqual(std("u" + value + "&page=2"), carriers[4])  # `-_` differe de `+/`
        clean_line = json.dumps({"text": std("aucune valeur dans ce texte encode, il reste entier")})
        lines = [json.dumps({"text": f"avant {carrier} apres"}) for carrier in carriers]
        target = self.write(self.corpus / "session.jsonl",
                            "\n".join([*lines, clean_line, FILLER.strip() * 4]) + "\n")
        before = target.read_text(encoding="utf-8")
        self.assertNotIn(value, before)
        self.assertEqual(encoded_values(before, [value]), {value})  # l'instrument voit
        for line in lines:
            self.assertEqual(encoded_values(line, [value]), {value}, line[:20])

        for more in ((), ("--stream-above-mb", "0.0001")):  # chemin court, puis flux
            with self.subTest(more=more):
                self.write(target, before)
                code, out, err = self.run_organ(
                    "--from-env", "DEMO_KEY_ENCODED", self.corpus, *more,
                    "-Apply", "--manifest", self.manifest_path,
                    env_extra={"DEMO_KEY_ENCODED": value})

                self.assertEqual(code, 0, err)
                manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                entry = self.entry(manifest, target)
                self.assertEqual(entry["status"], "redacted")
                self.assertEqual(entry["occurrences"], {"DEMO_KEY_ENCODED": len(carriers)})
                self.assertEqual(entry["remaining"], 0)
                self.assert_coherent(manifest, "apply")
                after = target.read_text(encoding="utf-8").splitlines()
                self.assertEqual(encoded_values("\n".join(after), [value]), set())
                for line in after[:len(carriers)]:
                    self.assertEqual(json.loads(line)["text"].count("[REDACTED:DEMO_KEY_ENCODED]"), 1)
                self.assertEqual(after[len(carriers)], clean_line)  # l'encode sans valeur reste
                self.assertEqual(encoded_values(out + err, [value]), set())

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

    def test_the_key_of_a_header_variable_is_derived_with_from_env(self):
        # une trace porte la cle seule, pas la variable d'en-tetes entiere : elle
        # sortait `[CLEAN]` (#5917)
        key = _synth("proxy-key", 32)
        bearer = _synth("bearer", 32)
        label = "seat-label-0001"
        headers = f"X-Demo-Machine: {label}\nx-proxy-key: {key}\nAuthorization: Bearer {bearer}"
        trace = self.write(
            self.corpus / "session.jsonl",
            json.dumps({"env": headers}) + "\n" + json.dumps({"cmd": f"curl -H {key}"}) + "\n"
            + json.dumps({"auth": bearer, "seat": label}) + "\n" + FILLER * 2)

        code, out, err, manifest = self.apply(
            self.corpus, more=("--from-env", "DEMO_HEADERS"), env={"DEMO_HEADERS": headers})

        self.assertEqual(code, 0, err)
        self.assert_coherent(manifest, "apply")
        self.assertEqual(self.entry(manifest, trace)["status"], "redacted")
        self.assertFalse(contains(trace.read_bytes(), (key, bearer)))
        for value in (key, bearer):
            self.assertNotIn(value, out + err + json.dumps(manifest))
        self.assertIn("DEMO_HEADERS[x-proxy-key]", manifest["secret_names"])
        self.assertIn("DEMO_HEADERS[authorization]", manifest["secret_names"])
        # l'etiquette du siege n'est pas un secret : elle reste lisible
        lines = trace.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[2])["seat"], label)

    def test_a_silent_name_is_kept_when_its_value_carries_a_secret(self):
        # sans `--names` : le nom ne dit rien, la valeur si (DSN, en-tetes d'un `.env`
        # avec `\\n` litteral) ; un mot de passe de developpement n'est pas retenu
        password = _synth("dsn-pass", 24)
        key = _synth("proxy-key", 32)
        keyring = self.write(
            self.tmp / "silent.env",
            f"DEMO_DATABASE=postgres://store:{password}@db.example.invalid:5432/store\n"
            f'DEMO_HEADERS="X-Demo-Machine: seat-label-0001\\nx-proxy-key: {key}'
            # la meme cle sous deux en-tetes : la repetition n'ecarte que les URL
            f'\\nAuthorization: Bearer {key}"\n'
            "DEV_DATABASE=postgres://postgres:postgres@localhost:5432/postgres\n"
            "DEV_OTHER=postgres://store:password@localhost:5432/store\n"
            "PORT=3000\n")
        trace = self.write(self.corpus / "a.log", FILLER * 2 + f"{password}\n{key}\n")
        plain = self.write(self.corpus / "plain.log", "postgres password PORT=3000\n" + FILLER)
        before = plain.read_bytes()

        code, out, err, manifest = self.apply(self.corpus, keyring=keyring)

        self.assertEqual(code, 0, err)
        self.assertEqual(self.entry(manifest, trace)["occurrences"],
                         {"DEMO_DATABASE[password]": 1, "DEMO_HEADERS[x-proxy-key]": 1})
        self.assertFalse(contains(trace.read_bytes(), (password, key)))
        self.assertEqual(plain.read_bytes(), before)
        for name in ("DEV_DATABASE", "DEV_OTHER", "PORT"):
            self.assertIn(f"Note : {name} : nom sans KEY/TOKEN", out)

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
            # Absent dans un depot : meme motif, pas « git indisponible » (po-2025, #5917).
            (repo / "absent" / "copies", "dossier de travail git"),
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

    # -- le chemin par flux (#6011) ------------------------------------------------------


class StreamPathTests(unittest.TestCase):
    """Au-dela de `--stream-above-mb`, un fichier est lu, ecrit et relu PAR BLOCS :
    son contenu n'est jamais tenu en memoire (#6011 — une trace de 633 Mo mourait
    en MemoryError a la relecture, APRES avoir ete reecrite). Le chemin par flux
    doit rendre ce que rend le chemin court — memes statuts, memes comptes, memes
    octets — et une relecture impossible se dit « ecrit, non verifie », jamais
    « rien ecrit ».

    Les helpers sont empruntes au harnais `OrganTestCase`, ses tests ne sont pas
    herites : `OrganTestCase` PORTE les tests du chemin court, un heritage les
    ferait tourner deux fois."""

    # -- helpers du harnais --------------------------------------------------------
    setUp = OrganTestCase.setUp
    write = OrganTestCase.write
    run_organ = OrganTestCase.run_organ
    apply = OrganTestCase.apply
    entry = OrganTestCase.entry
    assert_no_value = OrganTestCase.assert_no_value
    assert_coherent = OrganTestCase.assert_coherent

    BY_STREAM = ("--stream-above-mb", "0.000001")  # un octet : tout fichier passe par le flux
    MASK = b"[REDACTED:DEMO_KEY_ALPHA]"
    MASKED_LOG = (FILLER * 2 + "cle=[REDACTED:DEMO_KEY_ALPHA]\n").encode("utf-8")
    ORDERED = [("DEMO_KEY_ALPHA", ALPHA)]

    # -- helpers -------------------------------------------------------------------

    def apply_stream(self, *targets, **kwargs):
        kwargs["more"] = self.BY_STREAM + tuple(kwargs.get("more", ()))
        return self.apply(*targets, **kwargs)

    def build_standard_corpus(self, root, with_blob=True):
        self.write(root / "a.log",
                   FILLER * 3 + f"cle={ALPHA}\njeton {BRAVO} puis {ALPHA}\npwd={CHARLIE}\n")
        self.write(root / "clean.txt", "rien a voir ici\n")
        self.write(root / "sub" / "b.txt", FILLER * 3 + f"{BRAVO}\n")
        if with_blob:
            self.write(root / "blob.bin", b"PK\x03\x04\x00" + ALPHA.encode() + b"\x00\x00")

    def run_both(self, build, dry=False):
        """Le meme corpus deux fois, cote a cote : le chemin court sur `court/`,
        le chemin par flux sur `flux/`. Rend (court, flux), chacun etant
        (code, manifeste, {relatif: octets sur disque})."""
        results = []
        for name, extra in (("court", ()), ("flux", self.BY_STREAM)):
            root = self.tmp / name
            build(root)
            argv = ["--secrets-file", self.keyring, *extra, root, "--manifest",
                    self.tmp / f"{name}.json"]
            if not dry:
                argv.append("-Apply")
            code, out, err = self.run_organ(*argv)
            self.assertEqual(err, "", name)
            self.assert_no_value(out)
            manifest = json.loads((self.tmp / f"{name}.json").read_text(encoding="utf-8"))
            on_disk = {p.relative_to(root).as_posix(): p.read_bytes()
                       for p in sorted(root.rglob("*")) if p.is_file()}
            results.append((code, manifest, on_disk))
        return results

    @staticmethod
    def entries_of(manifest, root):
        """Entrees du manifeste indexees par chemin relatif, sans le chemin."""
        return {os.path.relpath(e["path"], root).replace("\\", "/"):
                {k: v for k, v in e.items() if k != "path"} for e in manifest["files"]}

    # -- le chemin par flux rend ce que rend le chemin court ---------------------------

    def test_stream_apply_gives_the_short_path_result(self):
        short, stream = self.run_both(self.build_standard_corpus)

        self.assertEqual(stream[0], short[0])
        self.assertEqual(self.entries_of(stream[1], self.tmp / "flux"),
                         self.entries_of(short[1], self.tmp / "court"))
        self.assertEqual(stream[2], short[2])
        self.assert_coherent(stream[1], "apply")
        self.assertEqual(self.entry(stream[1], self.tmp / "flux" / "blob.bin")["status"],
                         "refused")

    def test_stream_dry_run_writes_nothing_and_counts_like_the_short_path(self):
        short, stream = self.run_both(self.build_standard_corpus, dry=True)

        self.assertEqual((stream[0], short[0]), (5, 5))
        self.assertEqual(self.entries_of(stream[1], self.tmp / "flux"),
                         self.entries_of(short[1], self.tmp / "court"))
        self.assert_coherent(stream[1], "dry-run")
        # le dossier lateral ne contient que le manifeste demande : rien d'autre
        self.assertEqual(sorted(p.name for p in (self.tmp / "flux").iterdir()),
                         ["a.log", "blob.bin", "clean.txt", "sub"])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         ["corpus", "court", "court.json", "flux", "flux.json", "keys.env"])

    def test_stream_rewrites_each_encoding_in_its_own_bytes(self):
        body = FILLER * 3 + "valeur=" + ALPHA
        fixtures = {
            "utf8.txt": (body + "\n").encode("utf-8"),
            "utf8bom.txt": b"\xef\xbb\xbf" + (body + "\n").encode("utf-8"),
            "utf16le.txt": b"\xff\xfe" + (body + "\r\n").encode("utf-16-le"),
            "utf16be.txt": b"\xfe\xff" + (body + "\n").encode("utf-16-be"),
            "cp1252.txt": ("accentué\r\n" + body + "\r\n").encode("cp1252"),
            # 0x81 n'a pas de valeur en cp1252 : seul latin-1 relit ces octets
            "latin1.txt": b"caf\xe9 \x81 octet brut\r\n" + (body + "\r\n").encode("latin-1"),
            "utf16nobom.txt": ("valeur=" + ALPHA + "\n").encode("utf-16-le"),
            "controle.txt": b"\x01\x02\x03" * 40 + (body + "\n").encode("utf-8"),
            "bominvalide.txt": b"\xef\xbb\xbf\xff\xfe" + (body + "\n").encode("utf-8"),
        }

        def build(root):
            for name, data in fixtures.items():
                self.write(root / name, data)

        short, stream = self.run_both(build)

        self.assertEqual(stream[0], 5, "bominvalide.txt reste refuse : pas un succes")
        self.assert_coherent(stream[1], "apply")
        self.assertEqual(self.entries_of(stream[1], self.tmp / "flux"),
                         self.entries_of(short[1], self.tmp / "court"))
        self.assertEqual(stream[2], short[2])
        stream_entries = self.entries_of(stream[1], self.tmp / "flux")
        for name, codec in (("utf8.txt", "utf-8"), ("utf8bom.txt", "utf-8"),
                            ("utf16le.txt", "utf-16-le"), ("utf16be.txt", "utf-16-be"),
                            ("cp1252.txt", "cp1252"), ("latin1.txt", "latin-1")):
            self.assertEqual((stream_entries[name]["encoding"], stream_entries[name]["status"]),
                             (codec, "redacted"), name)
            self.assertFalse(contains(stream[2][name], VALUES), name)
        for name, reason in (("utf16nobom.txt", "binaire (octet NUL)"),
                             ("controle.txt", "binaire (caracteres de controle)"),
                             ("bominvalide.txt", "texte illisible (BOM utf-8, octets invalides)")):
            self.assertEqual((stream_entries[name]["status"], stream_entries[name]["reason"]),
                             ("refused", reason), name)
            self.assertEqual(stream[2][name], fixtures[name], name)  # refuse = intact

    def test_a_jsonl_trace_with_a_hole_left_by_a_crash_is_masked(self):
        """Mesure le 31/12 sur ai-01 : deux conversations de 0,5 et 2,4 Go, un seul
        trou de 1 655 et 2 564 octets NUL chacune, toutes les autres lignes lisibles,
        16 cles dedans — refusees « binaire ». Le trou est rendu tel quel ; un NUL
        reste un refus hors d'un `.jsonl`, hors de l'UTF-8, ou quand il domine."""
        line = lambda text: json.dumps({"text": text}).encode("utf-8") + b"\n"
        hole = b"\x00" * 40
        holed = (line(FILLER * 9) + line("avant " + ALPHA) + hole + line("apres " + BRAVO)
                 + line("accentu\u00e9 " + FILLER * 9))
        fixtures = {
            "trouee.jsonl": holed, "MAJUSCULES.JSONL": holed,
            "trouee.txt": holed, "trouee.json": holed,
            "latin.jsonl": b"caf\xe9 " + holed,
            "vide.jsonl": line(ALPHA) + b"\x00" * 4000,
        }

        def build(root):
            for name, data in fixtures.items():
                self.write(root / name, data)

        short, stream = self.run_both(build)
        self.assertEqual((short[0], stream[0]), (5, 5))  # les refus restent dits
        self.assert_coherent(stream[1], "apply")
        self.assertEqual(self.entries_of(stream[1], self.tmp / "flux"),
                         self.entries_of(short[1], self.tmp / "court"))
        self.assertEqual(stream[2], short[2])
        entries = self.entries_of(short[1], self.tmp / "court")
        for name, data in fixtures.items():
            entry, after = entries[name], short[2][name]
            with self.subTest(name=name):
                if name in ("trouee.jsonl", "MAJUSCULES.JSONL"):
                    self.assertEqual((entry["status"], entry["encoding"], entry["occurrences_total"]),
                                     ("redacted", "utf-8", 2))
                    self.assertEqual(after, data
                                     .replace(BRAVO.encode(), b"[REDACTED:DEMO_TOKEN_BRAVO]")
                                     .replace(ALPHA.encode(), b"[REDACTED:DEMO_KEY_ALPHA]"))
                    self.assertEqual(after.count(b"\x00"), len(hole))
                else:
                    reason = ("binaire (caracteres de controle)" if name == "vide.jsonl"
                              else "binaire (octet NUL)")
                    self.assertEqual((entry["status"], entry["reason"]), ("refused", reason))
                    self.assertEqual(after, data)  # refuse = intact

        # l'essai a blanc relit sa copie avec la meme regle
        root = self.tmp / "repetition"
        build(root)
        code, _, _ = self.run_organ("--secrets-file", self.keyring, root, "--rehearse",
                                    self.tmp / "essai", "--manifest", self.manifest_path)
        entry = self.entry(json.loads(self.manifest_path.read_text(encoding="utf-8")),
                           root / "trouee.jsonl")
        self.assertEqual((code, entry["status"]), (5, "would-redact"))
        self.assertEqual((entry["rehearsal"]["occurrences_after"], entry["rehearsal"]["reread_ok"]),
                         (0, True))

    CHUNK_SIZES = (1, 2, 3, 4, 5, 7, 13, 27, 28, 29, 33, 34, 35, 55, 56, 57, 64, 100, 4096)

    def _assert_stream_matches_the_short_path_for_every_chunk_size(self, label, data):
        """Un meme fichier, passe par le flux avec des blocs de toutes tailles : il
        rend exactement ce que rend le chemin court (statut, comptes, empreintes,
        octets). Un bloc de 1 octet coupe le BOM, les caracteres multi-octets et
        les valeurs eux-memes."""
        from unittest.mock import patch
        ordered = rlt.with_escaped_forms(rlt.ordered_secrets([
            ("DEMO_KEY_ALPHA", ALPHA), ("DEMO_TOKEN_BRAVO", BRAVO),
            ("DEMO_PASSWORD_CHARLIE", CHARLIE)]))
        tracker = rlt.Tracker()
        reference = self.write(self.tmp / f"reference-{label}.log", data)
        reference_entry = rlt.process_file(reference, "file", None, ordered, tracker,
                                           1000000, True, [])
        self.assertEqual(reference_entry["status"], "redacted", label)
        self.assertEqual(reference_entry["occurrences_total"], 6, label)
        expected = reference.read_bytes()
        self.assertFalse(contains(expected, VALUES), label)
        for chunk in self.CHUNK_SIZES:
            with self.subTest(encoding=label, chunk=chunk):
                target = self.write(self.tmp / f"{label}-{chunk}.log", data)
                with patch.object(rlt, "STREAM_CHUNK_BYTES", chunk):
                    entry = rlt.process_file(target, "file", None, ordered, tracker,
                                             1000000, True, [], stream_bytes=1)
                self.assertEqual(entry["status"], "redacted")
                self.assertEqual(entry["occurrences"], reference_entry["occurrences"])
                self.assertEqual(entry["remaining"], 0)
                self.assertEqual(entry["sha256_before"], reference_entry["sha256_before"])
                self.assertEqual(entry["sha256_after"], reference_entry["sha256_after"])
                self.assertEqual(entry["bytes_after"], reference_entry["bytes_after"])
                self.assertEqual(target.read_bytes(), expected)

    def test_a_value_straddling_two_blocks_is_masked_and_counted_once(self):
        """Le defaut a eviter : une valeur coupee par la frontiere de deux blocs,
        ratee ou comptee deux fois. Elle est masquee une fois, comptee une fois,
        quelle que soit la taille des blocs, quel que soit l'encodage."""
        tail = f"{ALPHA}{BRAVO}{ALPHA[-1]}{CHARLIE[:5]}{BRAVO}{CHARLIE[5:]}{ALPHA}{ALPHA}"
        unicode_text = FILLER + "é\u202f🙂" + tail + "🙂" + FILLER * 2 + f"{BRAVO}\n"
        latin_text = FILLER + "accentué " + tail + " à côté" + FILLER * 2 + f"{BRAVO}\n"
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "utf8", unicode_text.encode("utf-8"))
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "utf8bom", b"\xef\xbb\xbf" + unicode_text.encode("utf-8"))
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "utf16le", b"\xff\xfe" + unicode_text.encode("utf-16-le"))
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "utf16be", b"\xfe\xff" + unicode_text.encode("utf-16-be"))
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "cp1252", latin_text.encode("cp1252"))
        # 0x81 n'a de valeur ni en utf-8 ni en cp1252 : seul latin-1 relit ces octets
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "latin1", b"caf\xe9 \x81 brut\r\n" + latin_text.encode("latin-1"))

    def test_an_encoded_value_straddling_two_blocks_is_masked_and_counted_once(self):
        """Meme exigence pour une forme base64, accolee a la valeur en clair."""
        encoded = [base64.b64encode((lead + value).encode("ascii")).decode("ascii")
                   for lead, value in (("", ALPHA), ("k:", BRAVO), ("u", CHARLIE))]
        text = f"{FILLER}{encoded[0]} {ALPHA}{encoded[1]} é {encoded[2]}{BRAVO}{FILLER}{CHARLIE}\n"
        self.assertEqual(encoded_values(text, VALUES), set(VALUES))
        self._assert_stream_matches_the_short_path_for_every_chunk_size(
            "base64", text.encode("utf-8"))
        masked = (self.tmp / "reference-base64.log").read_text(encoding="utf-8")
        self.assertEqual(encoded_values(masked, VALUES), set())

    def test_the_expression_only_runs_on_a_block_that_carries_a_value(self):
        """Sur un bloc propre, l'expression a trente valeurs lisait 1,6 Mo/s : elle
        n'y tourne plus, et le resultat (texte rendu, report, comptes) est celui
        qu'elle rendait."""
        needles = rlt.with_escaped_forms(rlt.ordered_secrets([("A", ALPHA), ("C", CHARLIE)]))
        pattern, index_of = rlt._needle_pattern(needles)
        longest = max(len(value) for _, value in needles)

        class Watched:
            calls = 0

            def finditer(self, buf):
                Watched.calls += 1
                return pattern.finditer(buf)

        clean = FILLER * 5 + ALPHA[:-1]  # une valeur commencee n'est pas une valeur
        for final in (False, True):
            for size in (0, 1, longest - 2, longest - 1, longest, len(clean)):
                buf, counts = clean[-size:] if size else "", [0] * len(needles)
                with self.subTest(final=final, size=size):
                    text, carry = rlt._mask_buffer(buf, Watched(), index_of, needles,
                                                   counts, longest, final)
                    self.assertEqual(text + carry, buf)
                    self.assertEqual(len(carry), 0 if final else min(size, longest - 1))
                    self.assertEqual(sum(counts), 0)
        self.assertEqual(Watched.calls, 0)
        for value in (ALPHA, CHARLIE, needles[0][1], needles[-1][1]):
            counts, calls = [0] * len(needles), Watched.calls
            text, _ = rlt._mask_buffer(clean + value + ".", Watched(), index_of, needles,
                                       counts, longest, True)
            self.assertEqual((Watched.calls, sum(counts)), (calls + 1, 1))
            self.assertNotIn(value, text)

    def test_the_byte_search_never_misses_a_value_of_the_text(self):
        """Le chemin court ne cherche dans le texte que si les octets portent une
        valeur : quel que soit l'encodage, la ou le texte la porte, les octets aussi."""
        accented = _synth("accent") + "é"
        ordered = [("DEMO_KEY_ACCENT", accented), ("DEMO_KEY_CYRILLIC", _synth("cyr") + "ж")]
        cases = [(b"", "utf-8"), (b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"),
                 (b"\xfe\xff", "utf-16-be"), (b"", "cp1252"), (b"", "latin-1")]
        for bom, codec in cases:
            for lead in ("", "x", "\x81é"[codec == "cp1252":]):
                with self.subTest(codec=codec, bom=bom, lead=lead):
                    raw = bom + f"{lead}{accented} fin\n".encode(codec)
                    text, _, found = rlt.decode_text(raw)
                    self.assertIn(accented, text)
                    self.assertTrue(rlt._carries_a_value(raw, found, ordered))
                    clean = bom + f"{lead}{accented[:-1]} fin\n".encode(codec)
                    self.assertFalse(rlt._carries_a_value(clean, found, ordered))
        # une valeur que l'environnement rend avec un octet illisible : ni panne, ni trouvaille
        broken = [("DEMO_KEY_BROKEN", _synth("broken") + "\udce9")]
        self.assertFalse(rlt._carries_a_value(raw, "utf-8", rlt.with_escaped_forms(broken)))

    def test_control_characters_are_the_same_set_on_both_paths(self):
        """La definition, recopiee ici caractere par caractere : C0 sauf `\\b \\t \\n
        \\f \\r` et echap, DEL, C1. Le chemin court et le flux comptent avec elle."""
        for code in range(0x180):
            expected = (code < 32 and code not in (8, 9, 10, 12, 13, 27)) or 127 <= code < 160
            self.assertEqual(rlt._count_controls("a" + chr(code) + "b"), int(expected), code)
        self.assertEqual(rlt._control_ratio("\x00\x01ab"), 0.5)
        self.assertEqual(rlt._control_ratio(""), 0.0)

    def test_a_trace_of_several_megabytes_is_masked_across_real_block_boundaries(self):
        """Sans toucher a la taille des blocs : une trace de 2 Mio, des valeurs
        plantees autour des frontieres REELLES (1 Mio, 2 Mio, fin de fichier).
        Le vrai organe, en sous-processus."""
        chunk = rlt.STREAM_CHUNK_BYTES
        self.assertEqual(chunk, 1 << 20)
        size = 2 * chunk + 200
        placements = [0, chunk - 200, chunk - 34, chunk + 1, chunk + 3000,
                      2 * chunk - 1, size - len(ALPHA)]
        data = bytearray(b"x" * size)
        for position in placements:
            data[position:position + len(ALPHA)] = ALPHA.encode("utf-8")
        # attendu : chaque masque (25 octets) remplace une valeur (28) — les
        # positions suivantes sont decaleees d'autant
        expected, cursor = bytearray(), 0
        for position in sorted(placements):
            expected += b"x" * (position - cursor) + self.MASK
            cursor = position + len(ALPHA)
        expected += b"x" * (size - cursor)
        target = self.write(self.corpus / "big.jsonl", bytes(data))

        code, out, err = self.run_organ("--secrets-file", self.keyring, "--stream-above-mb", "1",
                                        target)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 a caviarder (7 occurrence(s))", out)
        self.assertIn("DEMO_KEY_ALPHA=7", out)
        self.assert_no_value(out)
        self.assertEqual(target.read_bytes(), bytes(data))  # dry-run : rien ecrit

        code, out, err, manifest = self.apply(target, more=("--stream-above-mb", "1"))

        self.assertEqual((code, err), (0, ""))
        self.assert_coherent(manifest, "apply")
        entry = self.entry(manifest, target)
        self.assertEqual((entry["status"], entry["occurrences_total"], entry["remaining"]),
                         ("redacted", 7, 0))
        self.assertEqual(target.read_bytes(), bytes(expected))
        self.assertEqual(hashlib.sha256(bytes(expected)).hexdigest(), entry["sha256_after"])
        self.assertEqual(entry["bytes_after"], len(expected))
        self.assert_no_value(out)
        self.assertEqual(sorted(p.name for p in self.corpus.iterdir()), ["big.jsonl"])

    # -- memoire bornee, quel que soit le fichier ---------------------------------------

    MIB = 1 << 20

    # Sous POSIX, l'organe est lance par un lanceur intermediaire, qui rend le
    # `ru_maxrss` de SON fils. Mesure sous Linux (31/12/2026) : un fils lance par
    # `subprocess` (vfork) herite comme plancher le PIC du processus qui l'a
    # lance — 11 Mio rendus a 411 Mio apres un parent a 400 Mio — et ce test
    # construit le fichier en memoire. Le plancher devient le pic du lanceur
    # lui-meme (une dizaine de Mio).
    POSIX_LAUNCHER = (
        "import os, resource, subprocess, sys\n"
        "code = subprocess.run(sys.argv[2:]).returncode\n"
        "with os.fdopen(int(sys.argv[1]), 'w') as pipe:\n"
        "    pipe.write(str(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss))\n"
        "sys.exit(code)\n")

    def run_measured(self, *args):
        """`run_organ`, et le PIC de memoire du processus en plus (octets) : sous
        Windows, les compteurs du processus, lus apres sa fin ; sous POSIX, le
        `ru_maxrss` de l'organe, rendu par le lanceur (`wait4` ici porterait le
        plancher herite ; `RUSAGE_CHILDREN` du test, tous les fils deja attendus).
        Rend (code, sortie, erreur, pic)."""
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            argv = [sys.executable, str(SCRIPT), *map(str, args)]
            env, cwd = {**os.environ, **GIT_ENV}, str(self.tmp)
            if os.name == "nt":
                proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=err)
                handle = int(proc._handle)          # reste ouvert tant que l'objet vit
                code = proc.wait()
                peak = peak_of_windows_process(handle)
            else:
                read_end, write_end = os.pipe()     # le lanceur y ecrit le pic de son fils
                proc = subprocess.Popen(
                    [sys.executable, "-c", self.POSIX_LAUNCHER, str(write_end), *argv],
                    cwd=cwd, env=env, stdout=out, stderr=err, pass_fds=(write_end,))
                os.close(write_end)
                with os.fdopen(read_end) as pipe:
                    peak = int(pipe.read()) * (1 if sys.platform == "darwin" else 1024)
                code = proc.wait()
            out.seek(0)
            err.seek(0)
            return (code, out.read().decode("utf-8", "replace"),
                    err.read().decode("utf-8", "replace"), peak)

    def test_memory_stays_bounded_whatever_the_size_of_the_trace(self):
        """Le point du chemin en flux (#6011, attendus 1 et 4 du dispatch) : une trace
        plus grosse que la memoire qu'elle a le droit d'occuper est caviardee — une
        ligne de 64 Mio sans fin de ligne comprise — et le PIC de memoire du
        processus depasse celui d'un temoin de quelques octets de moins du QUART
        du fichier (32 Mio), borne posee par ce test. Le
        chemin court, sur ce meme fichier, tient le fichier entier plusieurs fois
        (mesures du 31/12/2026 : 663 Mio sous Windows par l'organe d'avant, 662 Mio
        sous Linux). Seuil par defaut : 128 Mio
        passent par le flux sans qu'on le demande."""
        mib, size = self.MIB, 128 * self.MIB
        head = size // 2 + 3                        # une seule ligne, sans fin de ligne
        long_line = "la trace du jour, 12:00, rien a signaler"
        buf = bytearray((long_line * (head // len(long_line) + 1))[:head].encode("ascii"))
        tail = size - head - 1
        buf += b"\n" + bytearray((FILLER * (tail // len(FILLER) + 1))[:tail].encode("ascii"))
        needle = ALPHA.encode("ascii")
        # a cheval sur une frontiere de bloc (1re, 4e), au milieu d'un bloc (2e, 5e),
        # en fin de ligne geante (3e), dans le dernier bloc (6e) ; les trois
        # premieres sont dans la ligne geante
        hits = (mib - 7, 30 * mib + 11, head - 40, 65 * mib - 9, 100 * mib + 17, size - 600)
        for offset in hits:
            buf[offset:offset + len(needle)] = needle
        self.assertNotIn(b"\n", buf[:head])
        target = self.tmp / "big.jsonl"
        with open(target, "wb") as handle:
            handle.write(buf)
        del buf

        # Le plancher de l'interpreteur depend du siege (21 a 72 Mio mesures le
        # 31/12/2026) : le pic se compare a celui du meme organe sur un temoin de
        # quelques octets, pas a une valeur absolue.
        witness = self.tmp / "witness.jsonl"
        witness.write_bytes(b"rien\n")
        code, _, err, floor = self.run_measured("--secrets-file", self.keyring, witness)
        self.assertEqual((code, err), (0, ""))
        witness.unlink()

        code, out, err, peak = self.run_measured(
            "--secrets-file", self.keyring, "--max-size-mb", "200", target,
            "-Apply", "--manifest", self.manifest_path)

        self.assertEqual((code, err), (0, ""))
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "apply")
        entry = self.entry(manifest, target)
        self.assertEqual((entry["status"], entry["occurrences"], entry["written"],
                          entry["verified"], entry["remaining"]),
                         ("redacted", {"DEMO_KEY_ALPHA": len(hits)}, True, True, 0))
        on_disk = target.read_bytes()
        self.assertNotIn(needle, on_disk)
        self.assertEqual(on_disk.count(self.MASK), len(hits))
        # chaque masque (25 octets) remplace une valeur (28) ; trois valeurs
        # (les trois premieres) precedaient la fin de ligne, la ligne geante est
        # sinon intacte
        shrink = len(needle) - len(self.MASK)
        self.assertEqual(on_disk.index(b"\n"), head - 3 * shrink)
        self.assertEqual(len(on_disk), size - len(hits) * shrink)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         ["big.jsonl", "corpus", "keys.env", "manifest.json"])
        self.assert_no_value(out)
        self.assertLess(peak - floor, size // 4,
                        "pic de memoire du processus : %.1f Mio, temoin : %.1f Mio"
                        % (peak / mib, floor / mib))

    def test_stream_rehearse_masks_only_the_copies(self):
        root = self.tmp / "flux"
        self.build_standard_corpus(root)
        before = snapshot(root)
        side = self.tmp / "repetition"

        code, out, err = self.run_organ("--secrets-file", self.keyring, *self.BY_STREAM, root,
                                        "--rehearse", side, "--manifest",
                                        self.tmp / "rehearsal.json")

        self.assertEqual((code, err), (5, ""))  # blob.bin reste refuse : pas un succes
        self.assertEqual(snapshot(root), before)
        manifest = json.loads((self.tmp / "rehearsal.json").read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "rehearse")
        self.assertIn("Aucune ecriture sur les cibles.", out)
        for rel in ("a.log", "sub/b.txt"):
            rehearsal = self.entry(manifest, root / rel)["rehearsal"]
            self.assertEqual(rehearsal["copy"], f"flux/{rel}", rel)
            self.assertEqual(rehearsal["occurrences_after"], 0, rel)
            self.assertTrue(rehearsal["verified"], rel)
            self.assertFalse(contains((side / rehearsal["copy"]).read_bytes(), VALUES), rel)
        # seuls les fichiers a caviarder sont copies, et aucun temporaire ne reste
        self.assertEqual(sorted(p.relative_to(side / "flux").as_posix()
                                for p in (side / "flux").rglob("*")),
                         ["a.log", "sub", "sub/b.txt"])

    def test_stream_apply_with_backup_dir_keeps_a_verified_copy_of_every_original(self):
        root = self.tmp / "flux"
        self.build_standard_corpus(root, with_blob=False)
        original = {rel: (root / rel).read_bytes() for rel in ("a.log", "sub/b.txt")}
        backup = self.tmp / "sauvegarde"

        code, out, err, manifest = self.apply_stream(root, more=["--backup-dir", str(backup)])

        self.assertEqual((code, err), (0, ""))
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["backup_dir"], str(backup))
        self.assertIn(f"Sauvegarde : {backup}", out)
        self.assertIn("PORTE les valeurs", out)
        for rel, raw in original.items():
            entry = self.entry(manifest, root / rel)
            self.assertEqual((entry["status"], entry["rolled_back"], entry["written"],
                              entry["verified"]), ("redacted", False, True, True), rel)
            self.assertEqual(entry["backup"], f"flux/{rel}")
            self.assertEqual((backup / entry["backup"]).read_bytes(), raw)
            self.assertFalse(contains((root / rel).read_bytes(), VALUES), rel)
            self.assertIn(f"— sauvegarde : flux/{rel}", out)
        self.assertEqual(self.entry(manifest, root / "clean.txt")["backup"], None)
        self.assertEqual(sorted(p.name for p in backup.rglob("*") if p.is_file()),
                         ["a.log", "b.txt"])  # aucun temporaire ne reste

    def test_stream_a_reread_that_leaves_an_occurrence_restores_the_file(self):
        """Par le flux aussi : une reecriture dont la relecture laisse une valeur
        n'est pas acceptee — le fichier est retabli octet pour octet depuis la
        sauvegarde, lu par blocs."""
        from unittest.mock import patch
        target = self.write(self.corpus / "trace.log", FILLER * 2 + f"cle={ALPHA}\n")
        original = target.read_bytes()
        backup = self.tmp / "sauvegarde"
        real_write = rlt._write_stream

        def write_then_reintroduce(path, plan, tmp_path):
            result = real_write(path, plan, tmp_path)
            if "redact-tmp-" in tmp_path.name:  # un ecrivain concurrent remet la valeur
                with open(tmp_path, "ab") as stream:
                    stream.write(b"\n" + ALPHA.encode())
            return result

        with patch.object(rlt, "_write_stream", side_effect=write_then_reintroduce):
            entries = rlt.redact_tree([self.corpus], self.ORDERED, 1000000, True, [],
                                      backup_dir=backup, stream_bytes=1)

        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["status"], "rolled-back")
        self.assertTrue(entry["restored_ok"])
        self.assertEqual(entry["remaining"], entry["occurrences_total"])
        self.assertEqual(entry["backup"], "corpus/trace.log")
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual((backup / entry["backup"]).read_bytes(), original)
        self.assertEqual(entry["bytes_after"], len(original))
        self.assertTrue(hashlib.sha256(original).hexdigest().startswith(entry["sha256_after"]))
        self.assertEqual(rlt.exit_code(entries), rlt.EXIT_REMAINING)
        self.assertEqual(sorted(p.name for p in self.corpus.iterdir()), ["trace.log"])

        # sans sauvegarde : rien a retablir — la relecture a mesure ce qui reste,
        # le statut le dit (c'est la mesure qui compte, pas l'expression qui a ecrit)
        target = self.write(self.corpus / "sans-sauvegarde.log", FILLER * 2 + f"cle={ALPHA}\n")
        with patch.object(rlt, "_write_stream", side_effect=write_then_reintroduce):
            entry = rlt.process_file(target, "file", None, self.ORDERED, rlt.Tracker(),
                                     1000000, True, [], stream_bytes=1)
        self.assertEqual((entry["status"], entry["remaining"]), ("remaining", 1))
        self.assertEqual((entry["written"], entry["verified"]), (True, True))
        self.assertEqual(target.read_bytes(), self.MASKED_LOG + b"\n" + ALPHA.encode())
        self.assertEqual(entry["bytes_after"], len(self.MASKED_LOG) + 29)
        self.assertEqual(entry["sha256_after"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(rlt.exit_code([entry]), rlt.EXIT_REMAINING)

    def test_stream_a_concurrent_append_is_not_lost(self):
        """Le garde du chemin court, par le flux : un ajout concurrent sur la
        cible entre le plan et le remplacement n'est jamais ecrase."""
        from unittest.mock import patch
        target = self.write(self.corpus / "trace.log", FILLER * 2 + ALPHA)
        original_fsync = os.fsync

        def append_after_fsync(fd):
            original_fsync(fd)
            with target.open("a") as stream:
                stream.write(" concurrent append")

        with patch.object(rlt.os, "fsync", side_effect=append_after_fsync):
            entry = rlt.process_file(target, "file", None, self.ORDERED, rlt.Tracker(),
                                     1000000, True, [], stream_bytes=1)
        self.assertIn(entry["status"], ("refused", "error"))
        self.assertEqual(entry["written"], False)
        self.assertEqual(target.read_bytes(),
                         (FILLER * 2 + ALPHA + " concurrent append").encode("utf-8"))
        self.assertEqual(sorted(p.name for p in self.corpus.iterdir()), ["trace.log"])

    def test_stream_a_file_held_open_is_left_intact_named_and_the_rest_is_processed(self):
        """Attendu 3 du dispatch (#6011) : le remplacement passe par un fichier
        temporaire pose a cote, puis `os.replace` — tout ou rien. Un fichier
        qu'un autre processus tient d'une maniere qui refuse le remplacement
        (descripteur ouvert sous Windows ; illisible ailleurs) n'est donc PAS
        touche, il est nomme, et le reste du geste est fait. Le garde du chemin
        court (cf. `test_io_error_is_reported_and_the_rest_is_processed`), par
        le flux."""
        good = self.write(self.corpus / "good.log", FILLER * 2 + ALPHA)
        bad = self.write(self.corpus / "bad.log", FILLER * 2 + ALPHA)
        bad_before = bad.read_bytes()
        holder = None
        if os.name == "nt":
            holder = open(bad, "rb")  # un descripteur ouvert bloque le remplacement
        else:
            os.chmod(bad, 0)
        try:
            code, out, err, manifest = self.apply_stream(self.corpus)
        finally:
            if holder is not None:
                holder.close()
            else:
                os.chmod(bad, 0o644)

        self.assertEqual(code, 2)
        self.assert_coherent(manifest, "apply")
        bad_entry = self.entry(manifest, bad)
        self.assertEqual((bad_entry["status"], bad_entry["reason"], bad_entry["written"]),
                         ("error", "PermissionError", False))
        self.assertIn("[ERROR] %s — PermissionError" % bad_entry["path"], out)
        self.assertEqual(bad.read_bytes(), bad_before)
        self.assertEqual(self.entry(manifest, good)["status"], "redacted")
        self.assertFalse(contains(good.read_bytes(), VALUES))
        self.assertEqual(sorted(p.name for p in self.corpus.rglob("*redact-tmp*")), [])
        self.assert_no_value(out + err)

    # -- une relecture impossible se dit « ecrit, non verifie » ---------------------------

    def test_a_reread_that_cannot_be_done_is_reported_written_not_verified(self):
        """Le defaut de #6011 : le fichier est reecrit, la relecture echoue. L'organe
        repondait en erreur — « rien ecrit » — sur un fichier caviarde. Il dit
        « ecrit, non verifie » : statut `written-unverified`, exit 6, aucune
        occurrence declaree disparue."""
        from unittest.mock import patch
        flux = self.write(self.corpus / "flux.log", FILLER * 2 + f"cle={ALPHA}\n")
        with patch.object(rlt, "_verify_stream", side_effect=MemoryError):
            entry = rlt.process_file(flux, "file", None, self.ORDERED, rlt.Tracker(),
                                     1000000, True, [], stream_bytes=1)
        self.assertEqual(entry["status"], "written-unverified")
        self.assertEqual(flux.read_bytes(), self.MASKED_LOG)

        # le chemin court, sur le meme defaut : le plan a lu, la relecture ne peut plus
        court = self.write(self.corpus / "court.log", FILLER * 2 + f"cle={ALPHA}\n")
        real_decode, calls = rlt.decode_text, []

        def decode_then_fail(raw, *holes):
            calls.append(1)
            if len(calls) > 1:
                raise MemoryError
            return real_decode(raw, *holes)

        with patch.object(rlt, "decode_text", side_effect=decode_then_fail):
            short_entry = rlt.process_file(court, "file", None, self.ORDERED, rlt.Tracker(),
                                           1000000, True, [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(short_entry["status"], "written-unverified")
        self.assertEqual(court.read_bytes(), self.MASKED_LOG)

        # chemin court : la relecture elle-meme echoue en erreur d'E/S (un autre
        # processus tient le fichier) — un `error` dirait « rien ecrit »
        locked = self.write(self.corpus / "verrouille.log", FILLER * 2 + f"cle={ALPHA}\n")
        real_read, reads = rlt.Path.read_bytes, []

        def read_then_refuse(a_path):
            reads.append(1)
            if len(reads) > 1:
                raise PermissionError(13, "occupe")
            return real_read(a_path)

        with patch.object(rlt.Path, "read_bytes", read_then_refuse):
            locked_entry = rlt.process_file(locked, "file", None, self.ORDERED, rlt.Tracker(),
                                            1000000, True, [])
        self.assertEqual(len(reads), 2)
        self.assertEqual(locked_entry["status"], "written-unverified")
        self.assertEqual(locked.read_bytes(), self.MASKED_LOG)

        # chemin court : la relecture a lu et decode, le compte ou l'empreinte echoue
        counted = self.write(self.corpus / "compte.log", FILLER * 2 + f"cle={ALPHA}\n")
        real_fp, fps = rlt.fingerprint, []

        def fp_then_fail(*args):
            fps.append(1)
            if len(fps) > 1:
                raise MemoryError
            return real_fp(*args)

        with patch.object(rlt, "fingerprint", side_effect=fp_then_fail):
            counted_entry = rlt.process_file(counted, "file", None, self.ORDERED, rlt.Tracker(),
                                             1000000, True, [])
        self.assertEqual(len(fps), 2)
        self.assertEqual((counted_entry["status"], counted_entry["written"],
                          counted_entry["verified"]), ("written-unverified", True, False))
        self.assertEqual(counted.read_bytes(), self.MASKED_LOG)

        for name, item, cause in (("flux", entry, "MemoryError"),
                                  ("chemin court", short_entry, "MemoryError"),
                                  ("chemin court, relecture en erreur d'E/S", locked_entry,
                                   "PermissionError"),
                                  ("chemin court, compte impossible", counted_entry, "MemoryError")):
            self.assertEqual(item["written"], True, name)
            self.assertEqual(item["verified"], False, name)
            self.assertIn(cause, item["reason"], name)
            # rien n'est declare disparu : le total trouve est porte, non mesure
            self.assertEqual(item["remaining"], item["occurrences_total"], name)
            self.assertIsNone(item["sha256_after"], name)
            self.assertEqual(rlt.exit_code([item]), rlt.EXIT_UNVERIFIED, name)
        totals = rlt.summarize([entry], 1)
        self.assertEqual(totals["files_written_unverified"], 1)
        self.assertEqual(totals["files_redacted"], 0)
        self.assertEqual(totals["occurrences_replaced"], 1)
        self.assertEqual(totals["occurrences_remaining"], 1)

        outlet = rlt.Outlet()
        outlet.ordered = self.ORDERED
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rlt.print_report(outlet, "apply", self.ORDERED, [], [entry], [self.corpus])
        report = buffer.getvalue()
        self.assertIn("[WRITTEN-UNVERIFIED]", report)
        self.assertIn("occurrences restantes : NON MESUREES", report)
        # le resume ne compte comme restantes que celles qui ont ete mesurees
        self.assertIn("1 ecrit(s) non verifie(s) ; 1 occurrence(s) remplacee(s), "
                      "0 restante(s).", report)
        self.assertIn("0 fichier(s) relu(s), 0 occurrence(s) restante(s).", report)
        self.assertIn("1 occurrence(s) restante(s) NE SONT PAS MESUREES", report)
        self.assert_no_value(report)

    def test_the_manifest_is_still_written_when_a_reread_fails(self):
        """Le manifeste est la preuve du geste : il ne se perd pas parce que la
        relecture a echoue — sinon l'appelant croit que rien n'a ete ecrit."""
        from unittest.mock import patch
        self.write(self.corpus / "trace.log", FILLER * 2 + f"cle={ALPHA}\n")
        self.write(self.corpus / "clean.txt", "rien a voir ici\n")
        argv = ["--secrets-file", str(self.keyring), str(self.corpus), "-Apply", "--manifest",
                str(self.manifest_path), *self.BY_STREAM]
        buffer = io.StringIO()
        with patch.object(rlt, "_verify_stream", side_effect=MemoryError), \
                contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            code = rlt.main(argv)
        report = buffer.getvalue()
        self.assertEqual(code, rlt.EXIT_UNVERIFIED, report)
        self.assert_no_value(report)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "apply")
        self.assertEqual(manifest["exit_code"], rlt.EXIT_UNVERIFIED)
        self.assertEqual(manifest["totals"]["files_written_unverified"], 1)
        self.assertEqual(self.entry(manifest, self.corpus / "clean.txt")["status"], "clean")
        # attendu 2 du dispatch : le manifeste garde l'empreinte d'AVANT
        self.assertEqual(self.entry(manifest, self.corpus / "trace.log")["sha256_before"],
                         hashlib.sha256((FILLER * 2 + f"cle={ALPHA}\n").encode("utf-8")).hexdigest())
        self.assertEqual((self.corpus / "trace.log").read_bytes(), self.MASKED_LOG)

    def test_a_mode_that_cannot_be_put_back_does_not_hide_the_write(self):
        """Le fichier est remplace, puis le mode d'origine ne peut pas etre
        remis : l'ecriture a eu lieu, elle se dit (`written`, le motif a cote du
        statut que mesure la relecture) — un `error` laisserait croire que rien
        n'a ete ecrit (#6011)."""
        from unittest.mock import patch
        for label, stream_bytes in (("chemin court", 0), ("flux", 1)):
            with self.subTest(label):
                target = self.write(self.corpus / f"mode-{stream_bytes}.log",
                                    FILLER * 2 + f"cle={ALPHA}\n")
                with patch.object(rlt.os, "chmod", side_effect=PermissionError(13, "refus")):
                    entry = rlt.process_file(target, "file", None, self.ORDERED, rlt.Tracker(),
                                             1000000, True, [], stream_bytes)
                self.assertEqual((entry["status"], entry["written"], entry["verified"]),
                                 ("redacted", True, True))
                self.assertEqual(entry["remaining"], 0)
                self.assertIn("mode d'origine non remis (PermissionError)", entry["reason"])
                self.assertEqual(target.read_bytes(), self.MASKED_LOG)
                self.assertEqual(entry["bytes_after"], len(self.MASKED_LOG))
                self.assertTrue(hashlib.sha256(target.read_bytes()).hexdigest()
                                .startswith(entry["sha256_after"]))
                self.assertEqual(rlt.exit_code([entry]), rlt.EXIT_OK)
                self.assert_coherent({"files": [entry], "totals": rlt.summarize([entry], 1),
                                      "mode": "apply"}, "apply")

    def test_an_interrupted_gesture_keeps_what_is_established_in_the_manifest(self):
        """Exception inattendue dans l'arbre : le manifeste est ecrit quand meme
        et dit ce qui est etabli — le fichier reecrit avant la panne l'est ; ceux
        dont le geste n'a pas termine portent `interrupted` et `written` null
        (ecrit ou non : non etabli), jamais « rien ecrit » ; code 4. Avant, le
        manifeste ne listait aucun fichier : « rien ecrit » sur l'un d'entre eux."""
        from unittest.mock import patch
        first = self.write(self.corpus / "a.log", FILLER * 2 + f"cle={ALPHA}\n")
        second = self.write(self.corpus / "b.log", FILLER * 2 + f"cle={ALPHA}\n")
        third = self.write(self.corpus / "sub" / "c.log", FILLER * 2 + f"cle={BRAVO}\n")
        clean = self.write(self.corpus / "clean.txt", "rien a voir ici\n")
        commit, planned = rlt.commit_file, rlt.plan_file
        done, seen = [], []

        def crash_on_the_second(entry, plan, backup_dir=None):
            done.append(entry["path"])
            if len(done) == 2:
                raise RuntimeError("panne de l'instrument")
            return commit(entry, plan, backup_dir)

        def crash_on_the_third(*args, **kwargs):
            result = planned(*args, **kwargs)
            seen.append(1)
            if len(seen) == 3:
                raise RuntimeError("panne de l'instrument")
            return result

        def run(*more, crash):
            buffer = io.StringIO()
            with patch.object(rlt, "commit_file" if crash is crash_on_the_second else "plan_file",
                              side_effect=crash), \
                    contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
                code = rlt.main(["--secrets-file", str(self.keyring), str(self.corpus),
                                 "--manifest", str(self.manifest_path), *more])
            return code, buffer.getvalue()

        code, report = run("-Apply", crash=crash_on_the_second)
        self.assertEqual(code, rlt.EXIT_INSTRUMENT, report)
        self.assertIn("[ERROR] caviardage interrompu (RuntimeError)", report)
        self.assert_no_value(report)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "apply")
        self.assertEqual((manifest["interrupted"], manifest["exit_code"]),
                         ("RuntimeError", rlt.EXIT_INSTRUMENT))
        self.assertEqual({e["path"]: e["status"] for e in manifest["files"]},
                         {str(first): "redacted", str(second): "interrupted",
                          str(clean): "clean", str(third): "interrupted"})
        self.assertEqual({e["path"]: e["written"] for e in manifest["files"]},
                         {str(first): True, str(second): None, str(clean): False,
                          str(third): None})
        for path in (second, third):
            entry = self.entry(manifest, path)
            self.assertFalse(entry["verified"])
            self.assertEqual(entry["remaining"], entry["occurrences_total"])
            self.assertIn("geste interrompu (RuntimeError) — ecrit ou non : non etabli",
                          entry["reason"])
        self.assertEqual(first.read_bytes(), self.MASKED_LOG)
        self.assertIn(ALPHA, second.read_text(encoding="utf-8"))       # intact
        self.assertIn(BRAVO, third.read_text(encoding="utf-8"))        # intact
        totals = manifest["totals"]
        self.assertEqual((totals["files_redacted"], totals["files_interrupted"]), (1, 2))
        self.assertEqual((totals["occurrences_replaced"], totals["occurrences_remaining"],
                          totals["occurrences_unmeasured"]), (1, 2, 2))

        # en dry-run rien n'est ecrit : l'interruption se dit sans « non etabli »
        self.write(first, FILLER * 2 + f"cle={ALPHA}\n")
        code, report = run(crash=crash_on_the_third)
        self.assertEqual(code, rlt.EXIT_INSTRUMENT, report)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assert_coherent(manifest, "dry-run")
        self.assertEqual({e["path"]: (e["status"], e["written"]) for e in manifest["files"]},
                         {str(first): ("interrupted", False), str(second): ("interrupted", False)})
        for entry in manifest["files"]:
            self.assertIn("geste interrompu (RuntimeError)", entry["reason"])
            self.assertNotIn("non etabli", entry["reason"])
        self.assertEqual(first.read_bytes(), (FILLER * 2 + f"cle={ALPHA}\n").encode("utf-8"))

    # -- le seuil -----------------------------------------------------------------------

    def test_a_small_file_keeps_the_short_path_unless_the_threshold_says_otherwise(self):
        """Par defaut (64 Mio) un fichier ordinaire garde le chemin court ; le plan
        par flux ne porte aucun contenu, seulement de quoi le relire."""
        target = self.write(self.corpus / "trace.log", FILLER * 2 + f"cle={ALPHA}\n")
        tracker = rlt.Tracker()
        _, plan = rlt.plan_file(target, "file", None, self.ORDERED, tracker, 1000000, [])
        self.assertIn("raw", plan)
        self.assertNotIn("stream", plan)
        for stream_bytes in (rlt.STREAM_DEFAULT_MB * 1024 * 1024, target.stat().st_size):
            _, plan = rlt.plan_file(target, "file", None, self.ORDERED, tracker, 1000000, [],
                                    stream_bytes)
            self.assertNotIn("stream", plan)
        _, plan = rlt.plan_file(target, "file", None, self.ORDERED, tracker, 1000000, [],
                                stream_bytes=1)
        self.assertTrue(plan["stream"])
        self.assertEqual(sorted(plan), ["bom", "bom_len", "codec", "expected", "mode",
                                        "ordered", "sha_full", "stream"])
        self.assertEqual((plan["codec"], plan["bom_len"], plan["bom"]), ("utf-8", 0, b""))
        self.assertEqual(rlt.build_parser().parse_args(["x"]).stream_above_mb,
                         rlt.STREAM_DEFAULT_MB)
        self.assertEqual(rlt.STREAM_DEFAULT_MB, rlt.DEFAULT_MAX_MB)
        # le plan par flux n'ecrit rien sans -Apply
        entry, plan = rlt.plan_file(target, "file", None, self.ORDERED, tracker, 1000000, [],
                                    stream_bytes=1)
        self.assertEqual(entry["status"], "would-redact")
        self.assertEqual(entry["written"], False)
        self.assertIn(ALPHA, target.read_text(encoding="utf-8"))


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

    def test_parse_env_file_reports_derived_forms(self):
        # Une forme COUPEE (la valeur avant un `#` non cite) n'est pas une valeur
        # a part entiere : elle est declaree comme telle, pour que l'appelant
        # sache qu'une forme trop courte ne dit rien du secret lui-meme.
        derived = []
        entries, skipped = rlt.parse_env_file("A=x#y\nB=z\n", None, derived)
        self.assertEqual(entries, [("A", "x#y"), ("A", "x"), ("B", "z")])
        self.assertEqual(derived, [("A", "x#y", "x")])
        self.assertEqual(skipped, 0)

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

    def test_header_secret_parts(self):
        cases = {
            "x-proxy-key: k3y-value-1": [("x-proxy-key", "k3y-value-1")],
            "Authorization: Bearer t0k-1": [("authorization", "t0k-1")],
            "authorization:bearer  t0k-1": [("authorization", "t0k-1")],
            "Bearer t0k-1": [("authorization", "t0k-1")],
            # l'en-tete entier quand son contenu n'est pas « schema + un mot »
            "Cookie: a=1; b=2": [("cookie", "a=1; b=2")],
            # deux en-tetes : saut de ligne reel, CRLF, ou `\\n` litteral d'un `.env`
            "X-Machine: seat\nX-Api-Key: k1": [("x-api-key", "k1")],
            "X-Api-Key: k1\r\nX-Machine: seat": [("x-api-key", "k1")],
            "X-Api-Key: k1\\nX-Auth-Token: k2": [("x-api-key", "k1"), ("x-auth-token", "k2")],
            # rien a deriver : etiquette, valeur nue, URL, en-tete vide
            "X-Machine: seat": [], "sk-valeur-nue": [], "3000": [], "X-Api-Key:": [],
            "https://h/x": [], "keystore://u@h/x": [],
            # un reglage en toutes lettres n'est pas un en-tete
            "Basic formatting": [], "Token expiration": [],
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(rlt.header_secret_parts(value), expected)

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
        encoded = rlt.base64_forms(value)
        self.assertEqual([kept for _, kept in extended if kept not in encoded],
                         ['a\\"b\\u00e9', 'a\\"bé', value])
        self.assertEqual(sorted(kept for _, kept in extended if kept in encoded), sorted(encoded))
        self.assertEqual([len(kept) for _, kept in extended],
                         sorted((len(kept) for _, kept in extended), reverse=True))
        self.assertEqual({name for name, _ in extended}, {"DEMO_KEY_X"})
        # une forme deja connue (ici la valeur de B) n'est pas dupliquee
        dup = rlt.with_escaped_forms([("A", 'a"b'), ("B", 'a\\"b')])
        self.assertEqual([(name, kept) for name, kept in dup if kept == 'a\\"b'], [("B", 'a\\"b')])
        encoded = rlt.base64_forms('a"b') + rlt.base64_forms('a\\"b')
        self.assertEqual(len([kept for _, kept in dup if kept not in encoded]), 3)

    def test_base64_forms_are_found_in_every_context_and_carry_no_neighbour(self):
        for value in (ALPHA, "8carac-s", "accentué?~ÿ>", "a" * 9, "b" * 10):
            forms = rlt.base64_forms(value)
            size = len(value.encode("utf-8"))
            for before in range(7):
                for after in range(4):
                    # deux voisinages opposes : une forme qui tiendrait un bit du
                    # voisin ne serait dans l'un des deux textes
                    for fill in (b"\x00", b"\xff"):
                        raw = fill * before + value.encode("utf-8") + fill * after
                        for encode in (base64.b64encode, base64.urlsafe_b64encode):
                            text = encode(raw).decode("ascii")
                            with self.subTest(value=value, before=before, after=after, fill=fill):
                                self.assertTrue(any(form in text for form in forms))
            # ce qui reste hors du masque : 4 bits au plus a chaque bord
            for form in forms:
                self.assertGreaterEqual(len(form) * 6, size * 8 - 8)
                self.assertLessEqual(len(form) * 6, size * 8)
        self.assertEqual(len(rlt.base64_forms(ALPHA)), 3)  # ni `+` ni `/` : pas de doublon
        self.assertGreater(len(rlt.base64_forms("accentué?~ÿ>")), 3)


if __name__ == "__main__":
    unittest.main()
