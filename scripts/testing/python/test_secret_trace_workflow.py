#!/usr/bin/env python3
"""test_secret_trace_workflow.py - garde de scripts/security/secret-trace-workflow.py.

Origine : revue de la lane roo-extensions sur la PR #5909 (28/12/2026) - l'organe
pouvait repondre « aucune occurrence » alors que la valeur etait la. Chaque cas de
la revue est rejoue par le VRAI script en sous-processus, sur un corpus jetable et
avec une valeur synthetique :

  1. valeur connue, forme hors de la liste des motifs, plantee trois fois ;
  2. valeur dans un fichier gros : lu par blocs avec chevauchement (plus de saut) ;
  3. racine du miroir absente : non mesuree, nommee (aucun chemin par defaut devine) ;
  4. archives, index et messages non mesures : code 2, jamais 0.

Plus : forme echappee JSON, UTF-16 avec BOM, empreinte complete comparee en entier,
`--json` en un seul document (y compris avec `--apply`), sortie du delegue masquee,
verification apres `--apply` par la meme recherche.

Stdlib `unittest` seulement, sans reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu. Toutes les valeurs sont
SYNTHETIQUES : des mots joints par des tirets (trop courts pour la forme « alnum »,
pas hexadecimaux, jamais precedes d'un mot-cle), et un jeton hexadecimal construit
par repetition.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "security" / "secret-trace-workflow.py"
SHARED_ENV = "ROOSYNC_SHARED_PATH"

# Valeurs synthetiques (voir l'en-tete).
ODD = "-".join(("zeta", "liquide", "avion", "42"))          # 23 caracteres
TRICKY = "vivier" + chr(34) + "plume" + chr(92) + "3"      # guillemet et antislash
HEXISH = "ab12" * 16                                        # 64 hex : la forme « hex » le voit
FILLER = "la trace du jour, 12:00, rien a signaler ici\n"   # ne produit aucun candidat
NO_SUCH_PREFIX = "c0ffee00"                                 # prefixe absent des corpus

GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "PYTHONIOENCODING": "utf-8",
}

FAKE_DELEGATE = (
    "import os, sys\n"
    "value = os.environ[sys.argv[sys.argv.index('--from-env') + 1]]\n"
    "print('le delegue a vu : ' + value)\n"
    "sys.stderr.write('trace : ' + value + '\\n')\n"
    "if os.environ.get('FAKE_DELEGATE_MODE') == 'redact':\n"
    "    for name in sys.argv[1:]:\n"
    "        if os.path.isfile(name):\n"
    "            with open(name, 'rb') as handle:\n"
    "                data = handle.read()\n"
    "            with open(name, 'wb') as handle:\n"
    "                handle.write(data.replace(value.encode('utf-8'), b'[REDACTED]'))\n"
    "sys.exit(0)\n"
)

# Delegue qui ne fait que noter ses arguments (pour voir ce que le workflow lui transmet).
ARGV_DELEGATE = (
    "import json, os, sys\n"
    "with open(os.environ['FAKE_DELEGATE_RECORD'], 'w') as handle:\n"
    "    handle.write(json.dumps(sys.argv[1:]))\n"
    "sys.exit(0)\n"
)


def _load():
    spec = importlib.util.spec_from_file_location("secret_trace_workflow", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkflowTestCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="secret-trace-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.traces = self.tmp / "projects"
        self.traces.mkdir()

    # -- helpers -------------------------------------------------------------------

    def write(self, path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def secret_file(self, value, name="secret.txt"):
        return self.write(self.tmp / name, value + "\n")

    def run_cli(self, *args, env_extra=None, drop_shared=True):
        env = {**os.environ, **GIT_ENV}
        if drop_shared:
            env.pop(SHARED_ENV, None)
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=str(self.tmp),
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
        return proc.returncode, proc.stdout, proc.stderr

    def run_json(self, *args, **kwargs):
        """Le VRAI script en sous-processus, sortie `--json` : (code, document)."""
        code, out, err = self.run_cli("--json", *args, **kwargs)
        try:
            doc = json.loads(out)
        except ValueError:
            self.fail("la sortie --json n'est pas un seul document JSON :\n%r\n%r" % (out, err))
        self.assertEqual(doc["exit_code"], code)
        return code, doc

    # -- cas 1 : la valeur connue est cherchee elle-meme ----------------------------------

    def test_known_value_outside_the_shapes_is_found_three_times(self):
        """Cas 1 de la revue : forme absente de la liste des motifs, plantee trois fois."""
        self.write(self.traces / "a.jsonl", "valeur=%s\n" % ODD)
        self.write(self.traces / "sub" / "b.txt", "valeur=%s puis %s\n" % (ODD, ODD))
        secret_path = self.secret_file(ODD)
        code, doc = self.run_json("--secret-file", secret_path, "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["summary"]["occurrences"], 3)
        self.assertEqual(doc["summary"]["files_read"], 2)
        self.assertEqual(doc["summary"]["unmeasured"], [])
        self.assertEqual(doc["method"], "literal-value")
        code, out, err = self.run_cli("--secret-file", secret_path, "--surface", "traces",
                                      "--claude-root", self.traces)
        self.assertEqual(code, 3, out + err)
        self.assertIn("occurrences : 3", out)
        self.assertNotIn(ODD, out + err)

    def test_digest_only_declares_its_limit(self):
        """Par empreinte seule, une forme inconnue n'est pas reconnue : c'est dit."""
        self.write(self.traces / "a.txt", "valeur=%s\n" % ODD)
        digest = hashlib.sha256(ODD.encode("utf-8")).hexdigest()
        code, doc = self.run_json("--sha256", digest, "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(doc["method"], "digest-only")
        self.assertTrue(any("empreinte seule" in line for line in doc.get("limits", [])), doc)
        code, out, err = self.run_cli("--sha256", digest, "--surface", "traces",
                                      "--claude-root", self.traces)
        self.assertIn("LIMITE", out)

    def test_json_escaped_form_is_found(self):
        """Une transcription JSON conserve la valeur sous sa forme echappee."""
        self.write(self.traces / "t.jsonl", json.dumps({"out": "valeur " + TRICKY}) + "\n")
        code, doc = self.run_json("--secret-file", self.secret_file(TRICKY), "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["summary"]["occurrences"], 1)

    def test_utf16_with_bom_is_read(self):
        for codec, bom in (("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            with self.subTest(codec=codec):
                root = self.tmp / codec
                self.write(root / "t.txt", bom + ("valeur=%s\n" % ODD).encode(codec))
                code, doc = self.run_json("--secret-file", self.secret_file(ODD), "--surface",
                                          "traces", "--claude-root", root)
                self.assertEqual(code, 3, doc)
                self.assertEqual(doc["summary"]["occurrences"], 1)

    # -- cas 2 : les gros fichiers sont lus par blocs -------------------------------------

    def test_file_read_by_blocks_with_overlap(self):
        """Cas 2 de la revue : blocs de 1 Kio. Une occurrence finit EXACTEMENT sur une
        frontiere de bloc (comptee une seule fois), une autre la chevauche."""
        raw = bytearray(FILLER.encode("ascii") * 80)
        raw[1024 - len(ODD):1024] = ODD.encode("ascii")
        raw[2040:2040] = ODD.encode("ascii")
        path = self.write(self.traces / "big.log", bytes(raw))
        block = repr(1024 / (1024 * 1024))
        code, doc = self.run_json("--secret-file", self.secret_file(ODD), "--surface", "traces",
                                  "--claude-root", self.traces, "--block-size-mb", block)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["surfaces"][0]["hits"], [{"path": str(path), "count": 2}])

    def test_shaped_value_is_counted_once(self):
        """Valeur connue ET de forme reconnue : une occurrence reste une occurrence."""
        self.write(self.traces / "t.txt", "jeton %s\n" % HEXISH)
        self.write(self.traces / "u.txt", "Bearer %s\npuis %s\n" % (HEXISH, HEXISH))
        code, doc = self.run_json("--secret-file", self.secret_file(HEXISH), "--surface",
                                  "traces", "--claude-root", self.traces)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["summary"]["occurrences"], 3)

    def test_file_above_the_former_limit_is_read(self):
        """Un fichier au-dela de l'ancien seuil de saut (64 Mo) est lu, pas saute."""
        path = self.traces / "huge.log"
        line = FILLER.encode("ascii")
        with path.open("wb") as handle:
            block = line * 20000
            for _ in range(82):                 # ~ 66 Mo
                handle.write(block)
            handle.write(("valeur=%s\n" % ODD).encode("ascii"))
        code, doc = self.run_json("--secret-file", self.secret_file(ODD), "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["summary"]["occurrences"], 1)

    # -- cas 3 : la racine du miroir ----------------------------------------------------

    def test_mirror_root_comes_from_the_environment_and_missing_root_is_unmeasured(self):
        """Cas 3 de la revue : ROOSYNC_SHARED_PATH, aucune valeur par defaut devinee."""
        target = ("--sha256-prefix", NO_SUCH_PREFIX)
        # ni variable ni option
        code, doc = self.run_json("--surface", "mirror", *target)
        self.assertEqual(code, 2, doc)
        self.assertEqual([u["item"] for u in doc["summary"]["unmeasured"]], [SHARED_ENV])
        # variable qui pointe sur un dossier absent
        ghost = self.tmp / "ghost"
        code, doc = self.run_json("--surface", "mirror", *target,
                                  env_extra={SHARED_ENV: str(ghost)})
        self.assertEqual(code, 2, doc)
        self.assertEqual(doc["surfaces"][0]["root"], str(ghost / "dashboards"))
        self.assertIn("racine absente", doc["summary"]["unmeasured"][0]["reason"])
        # la bonne racine : le miroir est lu, et une occurrence y est etrangere (code 4)
        shared = self.tmp / "shared"
        self.write(shared / "dashboards" / "w.md", "valeur=%s\n" % ODD)
        secret_path = self.secret_file(ODD)
        code, doc = self.run_json("--secret-file", secret_path, "--surface", "mirror",
                                  env_extra={SHARED_ENV: str(shared)})
        self.assertEqual(code, 4, doc)
        self.assertEqual(doc["summary"]["occurrences"], 1)
        # l'option prime sur la variable
        code, doc = self.run_json("--secret-file", secret_path, "--surface", "mirror",
                                  "--shared-path", str(shared),
                                  env_extra={SHARED_ENV: str(ghost)})
        self.assertEqual(code, 4, doc)

    # -- cas 4 : ce qui n'est pas mesure est nomme et n'est jamais 0 -----------------------

    def test_unmeasured_surfaces_are_named_and_never_return_zero(self):
        """Cas 4 de la revue : archives, index et messages non mesures -> code 2."""
        self.write(self.traces / "clean.txt", FILLER * 5)
        target = ("--sha256-prefix", NO_SUCH_PREFIX)
        # tout lu, rien trouve : 0
        code, doc = self.run_json("--surface", "traces", "--claude-root", self.traces, *target)
        self.assertEqual((code, doc["summary"]["occurrences"]), (0, 0), doc)
        # surfaces par defaut : quatre ne sont pas mesurees, nommees
        code, doc = self.run_json("--claude-root", self.traces, *target)
        self.assertEqual(code, 2, doc)
        self.assertEqual(sorted(u["surface"] for u in doc["summary"]["unmeasured"]),
                         ["archives", "dm", "index", "mirror"])
        # l'index seul
        code, doc = self.run_json("--surface", "index", *target)
        self.assertEqual(code, 2, doc)
        self.assertIn("Qdrant", doc["summary"]["unmeasured"][0]["item"])
        # une archive est nommee, son contenu n'est pas lu
        archive = self.write(self.tmp / "arch" / "t.7z", b"pas vraiment une archive")
        code, doc = self.run_json("--surface", "archives", "--archives-dir", self.tmp / "arch",
                                  *target)
        self.assertEqual(code, 2, doc)
        self.assertEqual(doc["surfaces"][0]["unmeasured"][0]["item"], str(archive))
        # racine de traces absente
        code, doc = self.run_json("--surface", "traces", "--claude-root", self.tmp / "absent",
                                  *target)
        self.assertEqual(code, 2, doc)
        # en texte aussi, NON MESURE est ecrit
        code, out, err = self.run_cli("--surface", "index", *target)
        self.assertEqual(code, 2, out + err)
        self.assertIn("NON MESURE", out)

    def test_unreadable_file_is_named_not_skipped(self):
        self.write(self.traces / "bad.jsonl", "x\n")
        module = _load()
        args = types.SimpleNamespace(claude_root=str(self.traces), shapes=["hex"], block_bytes=1024)
        target = {"algo": "sha256", "match": "0" * 64, "label": "sha256:000000000000",
                  "needles": []}
        with mock.patch.object(module, "scan_file", side_effect=OSError(13, "refuse")):
            result = module.surface_traces(args, target)
        self.assertEqual(result["scanned"], 0)
        self.assertEqual(result["unmeasured"][0]["item"], str(self.traces / "bad.jsonl"))
        self.assertIn("illisible", result["unmeasured"][0]["reason"])

    # -- petites corrections de la revue ------------------------------------------------

    def test_full_digest_is_compared_entirely(self):
        self.write(self.traces / "t.txt", "jeton %s\n" % HEXISH)
        digest = hashlib.sha256(HEXISH.encode("utf-8")).hexdigest()
        code, doc = self.run_json("--sha256", digest, "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(doc["summary"]["occurrences"], 1)
        altered = digest[:-1] + ("0" if digest[-1] != "0" else "1")
        code, doc = self.run_json("--sha256", altered, "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual((code, doc["summary"]["occurrences"]), (0, 0), doc)
        code, doc = self.run_json("--sha256-prefix", digest[:8], "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual(doc["summary"]["occurrences"], 1)

    def test_usage_errors_return_one(self):
        code, out, err = self.run_cli("--surface", "traces")
        self.assertEqual(code, 1)
        self.assertTrue(err.strip())
        code, out, err = self.run_cli("--sha256", "abc", "--surface", "traces")
        self.assertEqual(code, 1)
        code, out, err = self.run_cli("--sha256-prefix", "abc", "--surface", "traces")
        self.assertEqual(code, 1)
        code, out, err = self.run_cli("--sha256-prefix", NO_SUCH_PREFIX, "--pas-une-option")
        self.assertEqual(code, 1)

    # -- --apply : delegation, masque, verification par la meme recherche ------------------

    def test_apply_json_is_one_document_and_verifies_with_the_same_search(self):
        """`--json --apply` : un seul document JSON ; geste delegue au VRAI
        redact-local-traces.py ; la verification cherche la valeur elle-meme (elle
        n'est pas dans les formes) ; code 6."""
        self.write(self.traces / "a.jsonl", "valeur=%s\n" % ODD)
        self.write(self.traces / "clean.md", FILLER)
        manifest = self.tmp / "manifest.json"
        code, out, err = self.run_cli("--json", "--secret-file", self.secret_file(ODD),
                                      "--surface", "traces", "--claude-root", self.traces,
                                      "--apply", "--manifest", manifest)
        try:
            doc = json.loads(out)
        except ValueError:
            self.fail("stdout n'est pas un seul document JSON :\n%r\n%r" % (out, err))
        self.assertEqual(code, 6, out + err)
        self.assertEqual(doc["exit_code"], 6)
        self.assertTrue(doc["apply"]["written"])
        self.assertTrue(doc["apply"]["verified"])
        self.assertNotIn(ODD, out + err)
        self.assertNotIn(ODD.encode("utf-8"), (self.traces / "a.jsonl").read_bytes())
        self.assertTrue(manifest.exists())

    def test_delegated_output_is_masked_and_a_noop_delegate_fails_verification(self):
        module = _load()
        fake = self.write(self.tmp / "fake_delegate.py", FAKE_DELEGATE)
        self.write(self.traces / "a.txt", "valeur=%s\n" % ODD)
        secret_path = self.secret_file(ODD)

        def run(mode):
            argv = ["--secret-file", str(secret_path), "--surface", "traces",
                    "--claude-root", str(self.traces), "--apply",
                    "--manifest", str(self.tmp / "fake-manifest.json")]
            buffer = io.StringIO()
            env = {**GIT_ENV, "FAKE_DELEGATE_MODE": mode}
            with mock.patch.object(module, "DELEGATE", fake), \
                    mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(buffer):
                    code = module.main(argv)
            return code, buffer.getvalue()

        # delegue qui redacte : code 6, la valeur n'apparait dans aucune sortie
        code, out = run("redact")
        self.assertEqual(code, 6, out)
        self.assertIn(module.MASK, out)
        self.assertNotIn(ODD, out)
        self.assertNotIn(ODD.encode("utf-8"), (self.traces / "a.txt").read_bytes())
        # delegue qui ne fait rien : la verification (meme recherche) le voit, code 5
        self.write(self.traces / "b.txt", "valeur=%s\n" % ODD)
        code, out = run("noop")
        self.assertEqual(code, 5, out)
        self.assertNotIn(ODD, out)
        self.assertIn("VERIFICATION", out)

    # -- empreinte seule + --apply, --max-size-mb, fichier a octet NUL (#5917) -------------

    def test_apply_with_a_fingerprint_only_recovers_the_value_from_the_trace(self):
        """Empreinte seule + `--apply` : la valeur est reprise du fichier lu (le candidat
        dont l'empreinte correspond), passee au VRAI delegue par l'environnement, jamais
        ecrite ; la verification par la meme recherche lit 0 ; code 6 ; la limite d'un
        prefixe court est ecrite."""
        self.write(self.traces / "a.jsonl", "Authorization: Bearer %s\n" % HEXISH)
        digest = hashlib.sha256(HEXISH.encode("utf-8")).hexdigest()
        manifest = self.tmp / "manifest.json"
        code, doc = self.run_json("--sha256-prefix", digest[:16], "--surface", "traces",
                                  "--claude-root", self.traces, "--apply", "--manifest", manifest)
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["method"], "digest-only")
        self.assertEqual(doc["apply"]["value_source"], "recovered-from-traces")
        self.assertTrue(doc["apply"]["written"])
        self.assertTrue(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["not_rewritten"], [])
        self.assertNotIn(HEXISH, json.dumps(doc))
        self.assertNotIn(HEXISH.encode("utf-8"), (self.traces / "a.jsonl").read_bytes())
        self.assertIn(b"[REDACTED:", (self.traces / "a.jsonl").read_bytes())
        self.assertTrue(any("16 hex" in limit for limit in doc["limits"]), doc["limits"])

    def test_recover_value_takes_the_one_candidate_and_refuses_two(self):
        """Un seul candidat repond a l'empreinte : c'est la valeur. Deux candidats
        distincts : empreinte ambigue, on refuse et on dit pourquoi - jamais un choix
        au hasard."""
        module = _load()
        self.write(self.traces / "a.txt", "cle=%s\n" % HEXISH)
        self.write(self.traces / "b.txt", "cle=%s\n" % ("cd34" * 16))
        hits = [{"path": str(path)} for path in sorted(self.traces.iterdir())]
        digest = hashlib.sha256(HEXISH.encode("utf-8")).hexdigest()
        value, why = module.recover_value(hits, {"algo": "sha256", "match": digest[:16], "needles": []},
                                          ["hex"], 1024 * 1024)
        self.assertEqual((value, why), (HEXISH, None))
        with mock.patch.object(module, "matches", lambda candidate, target: True):
            value, why = module.recover_value(hits, {"algo": "sha256", "match": "", "needles": []},
                                              ["hex"], 1024 * 1024)
        self.assertIsNone(value)
        self.assertIn("2 candidats distincts", why)
        self.assertIn("empreinte ambigue", why)

    def test_max_size_mb_is_passed_to_the_delegate(self):
        """`--max-size-mb N` va au delegue (un transcript de 168 Mo depassait son defaut
        de 64 Mo) ; sans l'option rien n'est transmis ; une valeur nulle ou negative
        est une erreur d'usage, avant toute lecture."""
        module = _load()
        fake = self.write(self.tmp / "argv_delegate.py", ARGV_DELEGATE)
        self.write(self.traces / "a.txt", "valeur=%s\n" % ODD)
        secret_path = self.secret_file(ODD)

        def argv_of(*extra):
            record = self.tmp / "argv.json"
            argv = ["--secret-file", str(secret_path), "--surface", "traces",
                    "--claude-root", str(self.traces), "--apply", *extra,
                    "--manifest", str(self.tmp / "argv-manifest.json")]
            with mock.patch.object(module, "DELEGATE", fake), \
                    mock.patch.dict(os.environ, {"FAKE_DELEGATE_RECORD": str(record)}):
                with contextlib.redirect_stdout(io.StringIO()):
                    module.main(argv)
            return json.loads(record.read_text(encoding="utf-8"))

        argv = argv_of("--max-size-mb", "200")
        self.assertEqual(argv[argv.index("--max-size-mb") + 1], "200")
        self.assertNotIn("--max-size-mb", argv_of())
        code, out, err = self.run_cli("--secret-file", secret_path, "--surface", "traces",
                                      "--claude-root", self.traces, "--apply", "--max-size-mb", "0")
        self.assertEqual(code, 1, out + err)
        self.assertIn("--max-size-mb doit etre un nombre positif", err)
        code, out, err = self.run_cli("--secret-file", secret_path, "--surface", "traces",
                                      "--claude-root", self.traces, "--apply", "--max-size-mb", "abc")
        self.assertEqual(code, 1, out + err)

    def test_backup_dir_keeps_the_original_and_is_named_in_the_report(self):
        """`--backup-dir DIR` va au VRAI delegue : l'original y est, octet pour octet,
        et le fichier vise est masque. Sans `--apply` c'est une erreur d'usage : rien ne
        serait sauvegarde. Sans l'option, le rapport dit qu'il n'y a pas de sauvegarde."""
        original = ("Authorization: Bearer %s\n" % HEXISH).encode("utf-8")
        target = self.write(self.traces / "a.jsonl", original)
        digest = hashlib.sha256(HEXISH.encode("utf-8")).hexdigest()
        base = ("--sha256-prefix", digest[:16], "--surface", "traces", "--claude-root", self.traces)
        backup = self.tmp / "backup"
        code, out, err = self.run_cli(*base, "--backup-dir", backup)
        self.assertEqual(code, 1, out + err)
        self.assertIn("--backup-dir ne vaut qu'avec --apply", err)
        self.assertFalse(backup.exists())

        code, out, err = self.run_cli(*base, "--apply", "--backup-dir", backup,
                                      "--manifest", self.tmp / "m1.json")
        self.assertEqual(code, 6, out + err)
        self.assertNotIn(HEXISH.encode("utf-8"), target.read_bytes())
        self.assertEqual([p.read_bytes() for p in backup.rglob("*") if p.is_file()], [original])
        self.assertIn("a detruire apres verification", out)

        self.write(self.traces / "a.jsonl", original)
        code, out, err = self.run_cli(*base, "--apply", "--manifest", self.tmp / "m2.json")
        self.assertEqual(code, 6, out + err)
        self.assertIn("-- sauvegarde : aucune", out)

    def test_a_file_with_a_nul_byte_is_counted_and_not_rewritten(self):
        """Un fichier porteur d'un octet NUL : compte (il l'a toujours ete), marque dans
        l'inventaire, exclu de la delegation - le delegue l'aurait refuse ; il reste nomme
        dans le bilan et la verification le voit encore, code 5. Le fichier sain a cote
        est caviarde."""
        nul = self.write(self.traces / "a.txt", b"cle=" + HEXISH.encode("utf-8") + b"\n\x00binaire")
        self.write(self.traces / "b.txt", "cle=%s\n" % HEXISH)
        secret_path = self.secret_file(HEXISH)
        code, out, err = self.run_cli("--secret-file", secret_path, "--surface", "traces",
                                      "--claude-root", self.traces)
        self.assertEqual(code, 3, out + err)
        self.assertIn("%s  [octet NUL : le delegue ne reecrira pas]" % nul, out)
        self.assertNotIn("[octet NUL", out.replace("%s  [octet NUL : le delegue ne reecrira pas]" % nul, ""))
        code, doc = self.run_json("--secret-file", secret_path, "--surface", "traces",
                                  "--claude-root", self.traces, "--apply",
                                  "--manifest", self.tmp / "manifest.json")
        self.assertEqual(code, 5, doc)
        flags = {hit["path"]: hit.get("nul_byte", False) for hit in doc["surfaces"][0]["hits"]}
        self.assertEqual(flags, {str(nul): True, str(self.traces / "b.txt"): False})
        self.assertTrue(doc["apply"]["written"])
        self.assertFalse(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["not_rewritten"],
                         [{"path": str(nul), "count": 1, "reason": "octet NUL"}])
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], [str(nul)])
        self.assertIn(HEXISH.encode("utf-8"), nul.read_bytes())
        self.assertNotIn(HEXISH.encode("utf-8"), (self.traces / "b.txt").read_bytes())

    def test_apply_with_only_nul_files_delegates_nothing_and_says_so(self):
        """Tous les porteurs ont un octet NUL : rien n'est delegue, le delegue n'est
        meme pas lance, le JSON le dit (delegated_exit nul, not_rewritten, remaining),
        le fichier est intact, code 5."""
        nul = self.write(self.traces / "a.txt", b"cle=" + HEXISH.encode("utf-8") + b"\n\x00binaire")
        before = nul.read_bytes()
        code, out, err = self.run_cli("--secret-file", self.secret_file(HEXISH), "--surface", "traces",
                                      "--claude-root", self.traces, "--apply", "--json",
                                      "--manifest", self.tmp / "manifest.json")
        self.assertEqual(code, 5, out + err)
        doc = json.loads(out)
        self.assertEqual(doc["apply"]["delegated_exit"], None)
        self.assertFalse(doc["apply"]["written"])
        self.assertEqual(doc["apply"]["value_source"], "given")
        self.assertEqual(doc["apply"]["not_rewritten"],
                         [{"path": str(nul), "count": 1, "reason": "octet NUL"}])
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], [str(nul)])
        self.assertEqual(nul.read_bytes(), before)
        self.assertFalse((self.tmp / "manifest.json").exists())
        code, out, err = self.run_cli("--secret-file", self.secret_file(HEXISH), "--surface", "traces",
                                      "--claude-root", self.traces, "--apply",
                                      "--manifest", self.tmp / "manifest.json")
        self.assertIn("-- caviardage non tente : tout fichier porteur a un octet NUL", out)

    def test_the_root_may_be_one_transcript_and_its_neighbours_stay_untouched(self):
        """`--claude-root <fichier>` lit ce fichier-la : il rendait 0 occurrence sans rien
        lire. Avec `--apply`, seul ce fichier est reecrit - une session ouverte rangee
        dans le meme dossier n'est ni lue ni touchee."""
        wanted = self.write(self.traces / "a.jsonl", "cle=%s\n" % HEXISH)
        other = self.write(self.traces / "b.jsonl", "cle=%s\n" % HEXISH)
        before = other.read_bytes()
        target = ("--secret-file", self.secret_file(HEXISH), "--surface", "traces",
                  "--claude-root", wanted)
        code, doc = self.run_json(*target)
        self.assertEqual(code, 3, doc)
        self.assertEqual(doc["surfaces"][0]["scanned"], 1)
        self.assertEqual(doc["surfaces"][0]["hits"], [{"path": str(wanted), "count": 1}])
        code, doc = self.run_json(*target, "--apply", "--manifest", self.tmp / "manifest.json")
        self.assertEqual(code, 6, doc)          # ecrit, puis verifie par la meme recherche
        self.assertTrue(doc["apply"]["verified"])
        self.assertNotIn(HEXISH.encode("utf-8"), wanted.read_bytes())
        self.assertEqual(other.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
