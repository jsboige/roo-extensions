#!/usr/bin/env python3
"""secret-trace-workflow — les instantanés de file-history (#5917).

`~/.claude/file-history/<session>/<empreinte>@vN` : la copie qu'un outil maître garde
d'un fichier avant de le réécrire. Sans extension, ces fichiers passaient le filtre par
suffixe de la surface `traces`, et le dossier est hors de `~/.claude/projects` : la passe
répondait « 0 occurrence, 0 non mesuré » sans avoir rien lu. Trouvé sur myia-web1 le
30/12/2026 : six copies d'un fichier d'environnement.

Le VRAI script tourne en sous-processus, sur un domicile jetable : aucun secret du poste
n'est lu. Les valeurs sont synthétiques.

Tests frères (suffixes, empreinte, apply sur les transcriptions) :
test_secret_trace_workflow.py.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "security" / "secret-trace-workflow.py"

HEXISH = "ab12" * 16                       # 64 hex : la forme « hex » le voit
PREFIX16 = hashlib.sha256(HEXISH.encode("utf-8")).hexdigest()[:16]
FILLER = "rien a signaler ici, 12:00\n"     # ne produit aucun candidat
SNAPSHOT_ID = "0123456789abcdef"            # nom d'un instantané : <16 hex>@vN


class SnapshotTestCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="secret-trace-snapshots-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.traces = self.home / ".claude" / "projects" / "w"
        self.history = self.home / ".claude" / "file-history"
        self.snapshots = self.history / "session-a"
        self.traces.mkdir(parents=True)
        self.snapshots.mkdir(parents=True)

    # -- helpers -------------------------------------------------------------------

    def write(self, path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def plant(self, name, times=1):
        """Un instantané portant la valeur `times` fois."""
        return self.write(self.snapshots / name, "lecture : %s\n" % " ".join([HEXISH] * times))

    def run_cli(self, *args, at_home=False):
        """Le VRAI script. `at_home` : `~` est le domicile jetable du test."""
        env = dict(os.environ)
        env.pop("ROOSYNC_SHARED_PATH", None)
        for name in ("HOMEDRIVE", "HOMEPATH"):
            env.pop(name, None)
        env["PYTHONIOENCODING"] = "utf-8"
        if at_home:
            env["USERPROFILE"] = str(self.home)
            env["HOME"] = str(self.home)
        proc = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=str(self.tmp),
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
        return proc.returncode, proc.stdout, proc.stderr

    def run_json(self, *args, **kwargs):
        code, out, err = self.run_cli("--json", *args, **kwargs)
        try:
            doc = json.loads(out)
        except ValueError:
            self.fail("la sortie --json n'est pas un seul document JSON :\n%r\n%r" % (out, err))
        self.assertEqual(doc["exit_code"], code)
        self.assertEqual([res["surface"] for res in doc["surfaces"]], ["traces"], out)
        return code, doc, doc["surfaces"][0]

    # -- relevé ----------------------------------------------------------------------

    def test_snapshot_without_extension_is_found_under_a_given_root(self):
        """Le trou d'origine : pointé sur file-history, l'organe répondait « 0 fichier lu »."""
        self.plant("%s@v1" % SNAPSHOT_ID)
        self.write(self.snapshots / ("%s@v2" % SNAPSHOT_ID), FILLER)
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           "--claude-root", self.snapshots)
        self.assertEqual(code, 3, doc)
        self.assertEqual(surface["scanned"], 2)
        self.assertEqual(surface["occurrences"], 1)
        self.assertEqual([Path(hit["path"]) for hit in surface["hits"]],
                         [self.snapshots / ("%s@v1" % SNAPSHOT_ID)])
        self.assertEqual(surface["unmeasured"], [])
        self.assertNotIn("snapshots_root", surface)

    def test_only_names_ending_in_at_v_and_digits_are_snapshots(self):
        """Le prédicat tient au NOM : `@v` puis des chiffres, en fin de nom."""
        self.plant("%s@v1" % SNAPSHOT_ID)
        for name in ("%s@v" % SNAPSHOT_ID, "%s@va" % SNAPSHOT_ID,
                     "%s@v1.bak" % SNAPSHOT_ID, "notes"):
            self.write(self.snapshots / name, "valeur %s\n" % HEXISH)
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           "--claude-root", self.snapshots)
        self.assertEqual(code, 3, doc)
        self.assertEqual(surface["scanned"], 1)
        self.assertEqual(surface["occurrences"], 1)
        self.assertEqual([Path(hit["path"]).name for hit in surface["hits"]],
                         ["%s@v1" % SNAPSHOT_ID])

    def test_default_roots_read_the_snapshots_beside_the_transcripts(self):
        """Sans `--claude-root` : `~/.claude/projects`, plus son voisin `file-history`."""
        self.write(self.traces / "a.jsonl", "valeur %s\n" % HEXISH)
        self.plant("%s@v1" % SNAPSHOT_ID, times=2)
        self.write(self.snapshots / "l.txt", FILLER)
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           at_home=True)
        self.assertEqual(code, 3, doc)
        self.assertEqual(Path(surface["root"]), self.traces.parent)
        self.assertEqual(Path(surface["snapshots_root"]), self.history)
        self.assertEqual(surface["scanned"], 3)
        self.assertEqual(surface["occurrences"], 3)
        self.assertEqual(sorted(Path(hit["path"]).name for hit in surface["hits"]),
                         ["%s@v1" % SNAPSHOT_ID, "a.jsonl"])
        self.assertEqual(surface["unmeasured"], [])
        code, out, err = self.run_cli("--sha256-prefix", PREFIX16, "--surface", "traces",
                                      at_home=True)
        self.assertEqual(code, 3, out + err)
        self.assertIn("dont les instantanes de file-history : %s" % self.history, out)

    def test_a_given_root_is_read_alone(self):
        """`--claude-root` donné : lui seul — le voisin `file-history` n'est pas ajouté."""
        self.write(self.traces / "a.jsonl", "valeur %s\n" % HEXISH)
        self.plant("%s@v1" % SNAPSHOT_ID)
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           "--claude-root", self.traces, at_home=True)
        self.assertEqual(code, 3, doc)
        self.assertEqual(surface["scanned"], 1)
        self.assertEqual(surface["occurrences"], 1)
        self.assertNotIn("snapshots_root", surface)

    def test_absent_snapshot_dir_is_not_an_unmeasured_item(self):
        """Un poste sans dossier `file-history` : rien d'ajouté, rien de non mesuré. Le
        code est 2, comme tout recompte à 0 par empreinte seule (#6083)."""
        self.snapshots.rmdir()
        self.history.rmdir()
        self.write(self.traces / "a.jsonl", FILLER)
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           at_home=True)
        self.assertEqual(code, 2, doc)
        self.assertFalse(doc["zero_is_proof"], doc)
        self.assertEqual(doc["summary"], {"files_read": 1, "occurrences": 0, "unmeasured": []})
        self.assertNotIn("snapshots_root", surface)

    # -- geste ----------------------------------------------------------------------

    def test_apply_masks_the_snapshot_and_verifies_it(self):
        """Empreinte seule + `--apply` : la valeur est reprise de l'instantané, masquée par
        le délégué réel, et la vérification relit l'instantané (code 6)."""
        snapshot = self.plant("%s@v3" % SNAPSHOT_ID, times=2)
        before = snapshot.read_bytes()
        quiet = self.write(self.snapshots / "l.txt", FILLER)
        manifest = self.tmp / "manifest.json"
        code, doc, surface = self.run_json("--sha256-prefix", PREFIX16, "--surface", "traces",
                                           "--claude-root", self.snapshots, "--apply",
                                           "--manifest", manifest)
        self.assertEqual(code, 6, doc)
        self.assertTrue(doc["apply"]["verified"], doc)
        self.assertEqual(doc["apply"]["remaining"], [])
        self.assertEqual(surface["occurrences"], 2)
        after = snapshot.read_bytes()
        self.assertNotIn(HEXISH.encode("utf-8"), after)
        self.assertEqual(after.count(b"[REDACTED"), 2)
        self.assertEqual(len(after), len(before) + 2 * (len(b"[REDACTED:SCRUB_WORKFLOW_SECRET]")
                                                         - len(HEXISH)))
        self.assertEqual(quiet.read_bytes(), FILLER.encode("utf-8"))
        self.assertTrue(manifest.is_file())


if __name__ == "__main__":
    unittest.main()
