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

#6011 (31/12/2026) : ce qui a ete ecrit se lit dans le MANIFESTE du delegue, jamais
dans son seul code de sortie - un delegue qui a reecrit avant d'echouer, qui a ecrit
sans pouvoir relire ou qui meurt sans manifeste n'est pas rapporte « rien ecrit » ;
ce qu'il n'etablit pas, cet organe le mesure, et un fichier qu'il n'a pas pu relire
n'est pas declare verifie.

#6083 (01/01/2027) : par empreinte seule, la forme « hex » ne lisait que les
minuscules et la forme « alnum » demandait 40 caracteres. Une valeur de 32 hex en
majuscules n'etait vue que par « cle = valeur », donc pas derriere un nom qui
continue apres `API_KEY` : comptee 1 sur 2 sur un vrai siege, et `--apply` rendait
« masque et verifie » avec la valeur encore la. Les cas jouent les trois contextes,
puis l'autre sens (une empreinte ou un SHA de commit en majuscules n'est pas un faux
positif, un champ `*_SHA256_8` n'est jamais masque), puis le code de sortie : par
empreinte seule, un recompte a 0 rend 2 - la limite etait ecrite, le code restait 0.

Stdlib `unittest` seulement, sans reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu. Toutes les valeurs sont
SYNTHETIQUES : des mots joints par des tirets (trop courts pour la forme « alnum »,
pas hexadecimaux, jamais precedes d'un mot-cle), et des jetons construits par
repetition - un hexadecimal de 64 (minuscules), un de 32 en majuscules ou de casse
mixte, un alphanumerique de 36 qui n'est pas hexadecimal ; des leurres construits de
meme, une empreinte SHA-256 de 64 hex en majuscules et un SHA de commit de 40 hex en
majuscules. Dans un corpus, un jeton
suit soit un mot-cle (`OPENAI_API_KEY=`), soit un nom qui continue apres `API_KEY`
(`VLLM_API_KEY_MEDIUM=`), que la forme « cle = valeur » ne lit pas.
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
HEXISH_UPPER = "AB12" * 8                                    # 32 hex en majuscules (#6083)
HEXISH_MIXED = "Ab12" * 8                                    # 32 hex sans casse uniforme (#6083)
WORDISH = "Zz9-" * 9                                         # 36 alphanumeriques, pas hex (#6083)
FINGERPRINT_UPPER = "FEDC" * 16                              # 64 hex en majuscules : une empreinte (#6083)
COMMIT_UPPER = "9876" * 10                                   # 40 hex en majuscules : un SHA de commit (#6083)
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

# Delegue qui ecrit puis rend un code d'erreur ; son manifeste dit ce qui a ete
# reecrit — c'est lui qui fait foi. `partial` : le premier fichier est reecrit et
# relu, les autres refuses (code 5). `unverified` : tout reecrit, aucune relecture
# possible (code 6). `crashed`, `crashed-first` : le processus meurt avant d'avoir
# ecrit son manifeste (code 4, aucun manifeste).
STATE_DELEGATE = (
    "import json, os, sys\n"
    "value = os.environ[sys.argv[sys.argv.index('--from-env') + 1]]\n"
    "manifest = sys.argv[sys.argv.index('--manifest') + 1]\n"
    "mode = os.environ.get('FAKE_DELEGATE_MODE')\n"
    "targets = sorted(a for a in sys.argv[1:] if os.path.isfile(a) and a != manifest)\n"
    "rewritten = [name for name in targets if mode in ('unverified', 'crashed')\n"
    "             or name == targets[0]]\n"
    "for name in rewritten:\n"
    "    with open(name, 'rb') as handle:\n"
    "        data = handle.read()\n"
    "    with open(name, 'wb') as handle:\n"
    "        handle.write(data.replace(value.encode('utf-8'), b'[REDACTED:X]'))\n"
    "if mode.startswith('crashed'):\n"
    "    os._exit(4)\n"
    "files = [{'path': name, 'written': name in rewritten,\n"
    "          'verified': name in rewritten and mode != 'unverified',\n"
    "          'status': ('written-unverified' if mode == 'unverified' else 'redacted')\n"
    "                    if name in rewritten else 'refused'}\n"
    "         for name in targets]\n"
    "with open(manifest, 'w') as handle:\n"
    "    handle.write(json.dumps({'files': files}))\n"
    "sys.exit(6 if mode == 'unverified' else 5)\n"
)

# Les VRAIS defauts de #6011, joues par le VRAI delegue en sous-processus ; seul le
# seuil du flux est abaisse (les fichiers de test sont petits). `BROKEN_REREAD` :
# chemin par flux, relecture impossible (MemoryError) — ecrit, non verifie, code 6.
# `CRASHING` : exception inattendue dans l'arbre au deuxieme fichier — code 4, le
# manifeste dit le premier reecrit et les autres non etablis.
_SHIM_HEAD = (
    "import importlib.util, os, sys\n"
    "spec = importlib.util.spec_from_file_location('rlt', os.environ['REAL_DELEGATE'])\n"
    "module = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(module)\n"
    "module.STREAM_DEFAULT_MB = 0.000001\n"
)
BROKEN_REREAD_DELEGATE = _SHIM_HEAD + (
    "def cannot_reread(*args, **kwargs):\n"
    "    raise MemoryError\n"
    "module._verify_stream = cannot_reread\n"
    "sys.exit(module.main())\n"
)
CRASHING_DELEGATE = _SHIM_HEAD + (
    "commit = module.commit_file\n"
    "seen = []\n"
    "def crashing(entry, plan, backup_dir=None):\n"
    "    seen.append(entry['path'])\n"
    "    if len(seen) == 2:\n"
    "        raise RuntimeError('panne')\n"
    "    return commit(entry, plan, backup_dir)\n"
    "module.commit_file = crashing\n"
    "sys.exit(module.main())\n"
)

# Delegue qui sort en 0 : `gone*` est efface, tout autre fichier est reecrit. Le
# fichier disparu n'a pas pu etre relu par la passe de verification de l'organe.
VANISHING_DELEGATE = (
    "import os, sys\n"
    "value = os.environ[sys.argv[sys.argv.index('--from-env') + 1]]\n"
    "for name in sys.argv[1:]:\n"
    "    if os.path.isfile(name):\n"
    "        if os.path.basename(name).startswith('gone'):\n"
    "            os.unlink(name)\n"
    "        else:\n"
    "            with open(name, 'rb') as handle:\n"
    "                data = handle.read()\n"
    "            with open(name, 'wb') as handle:\n"
    "                handle.write(data.replace(value.encode('utf-8'), b'[REDACTED]'))\n"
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

    def test_digest_only_declares_its_limit_in_the_report_and_in_the_exit_code(self):
        """Par empreinte seule, une forme inconnue n'est pas reconnue : c'est dit - dans
        le rapport, ET dans le code de sortie et le JSON (#6083). La ligne « limite »
        etait ecrite depuis l'origine et le code restait 0 : sur un vrai siege, neuf
        fichiers porteurs ont repondu « 0 occurrence, code 0, non mesure : 0 ». Un
        recompte a 0 rend 2. La valeur cherchee elle-meme, 0 vaut 0."""
        self.write(self.traces / "a.txt", "valeur=%s\n" % ODD)
        digest = hashlib.sha256(ODD.encode("utf-8")).hexdigest()
        for target in (("--sha256", digest), ("--sha256-prefix", digest[:16])):
            with self.subTest(target=target[0]):
                code, doc = self.run_json(*target, "--surface", "traces",
                                          "--claude-root", self.traces)
                self.assertEqual(code, 2, doc)
                self.assertEqual(doc["method"], "digest-only")
                self.assertFalse(doc["zero_is_proof"], doc)
                self.assertEqual(doc["summary"]["unmeasured"], [])
                self.assertTrue(any("empreinte seule" in line and "32" in line
                                    and "pas une preuve" in line
                                    for line in doc.get("limits", [])), doc)
        code, out, err = self.run_cli("--sha256", digest, "--surface", "traces",
                                      "--claude-root", self.traces)
        self.assertEqual(code, 2, out + err)
        self.assertIn("LIMITE", out)
        self.assertIn("n'est pas une preuve", out)
        self.assertNotIn("aucune occurrence : tout ce qui a ete demande a ete lu", out)
        # la valeur elle-meme, rien trouve, tout lu : 0 vaut 0
        code, doc = self.run_json("--secret-file", self.secret_file(HEXISH), "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual((code, doc["summary"]["occurrences"]), (0, 0), doc)
        self.assertEqual(doc["method"], "literal-value")
        self.assertTrue(doc["zero_is_proof"], doc)
        self.assertNotIn("limits", doc)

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

    # -- #6083 : par empreinte seule, ni la casse ni 8 caracteres de moins ne cachent une valeur --

    def count_by_fingerprint(self, value, lines):
        """Le VRAI script par empreinte seule, sur un fichier des lignes donnees :
        (code, document). Les lignes jouent les contextes d'un vrai fichier
        d'environnement et d'un transcript : un nom qui continue apres `API_KEY`
        (la forme « cle = valeur » ne le voit pas), la valeur nue, du JSON."""
        self.write(self.traces / "f.txt", "".join(lines))
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        return self.run_json("--sha256-prefix", digest[:16], "--surface", "traces",
                             "--claude-root", self.traces)

    def test_hex_is_a_candidate_whatever_its_case_by_fingerprint_only(self):
        """#6083 : 32 hex en majuscules (ou de casse mixte) comptaient 0 par empreinte
        seule hors d'une ligne « ...API_KEY = valeur » ; la forme « hex » ne lisait que
        les minuscules. Meme compte qu'une valeur en minuscules."""
        lines_for = lambda value: ("VLLM_API_KEY_MEDIUM=%s\n" % value,
                                   "cle recue : %s\n" % value,
                                   json.dumps({"out": "cle=" + value}) + "\n")
        for value in (HEXISH_UPPER, HEXISH_MIXED, HEXISH):
            with self.subTest(value=value):
                code, doc = self.count_by_fingerprint(value, lines_for(value))
                self.assertEqual(code, 3, doc)
                self.assertEqual(doc["summary"]["occurrences"], 3, doc)

    def test_alnum_value_of_32_to_39_characters_is_a_candidate_by_fingerprint_only(self):
        """#6083 : la forme « alnum » demandait 40 caracteres ; 32 a 39 n'etaient vus
        que par « cle = valeur ». Le plancher est celui de « hex »."""
        for value in (WORDISH[:32], WORDISH):
            with self.subTest(length=len(value)):
                code, doc = self.count_by_fingerprint(
                    value, ("VLLM_API_KEY_MEDIUM=%s\n" % value, "puis %s et %s\n" % (value, value)))
                self.assertEqual(code, 3, doc)
                self.assertEqual(doc["summary"]["occurrences"], 3, doc)

    def test_a_value_shorter_than_32_is_still_outside_the_shapes_and_it_is_said(self):
        """Le plancher reste 32 : en dessous, par empreinte seule, la valeur n'est pas
        vue - c'est dit, et le code de sortie n'est pas 0."""
        code, doc = self.count_by_fingerprint(WORDISH[:31], ("VLLM_API_KEY_MEDIUM=%s\n" % WORDISH[:31],))
        self.assertEqual(code, 2, doc)
        self.assertEqual(doc["summary"]["occurrences"], 0, doc)
        self.assertFalse(doc["zero_is_proof"], doc)
        self.assertTrue(any("empreinte seule" in line and "32" in line
                            for line in doc.get("limits", [])), doc)

    def test_an_uppercase_fingerprint_or_commit_sha_is_not_a_false_positive(self):
        """#6083, l'autre sens : « hex » lit maintenant les majuscules, donc une
        empreinte SHA-256 ou un SHA de commit ecrits en majuscules sont des candidats.
        Un candidat ne compte que si son empreinte correspond : ils ne comptent pas,
        la valeur cherchee parmi eux est comptee une fois, elle seule, et apres le
        geste ils sont la, octet pour octet. Une empreinte donnee en majuscules trouve
        la valeur comme en minuscules."""
        decoys = ("sha256: %s\n" % FINGERPRINT_UPPER, "commit %s\n" % COMMIT_UPPER,
                  "sha256 %s (commit %s)\n" % (FINGERPRINT_UPPER.lower(), COMMIT_UPPER.lower()))
        digest = hashlib.sha256(HEXISH_UPPER.encode("utf-8")).hexdigest()
        # seuls les leurres : 0 occurrence - et par empreinte seule, code 2
        code, doc = self.count_by_fingerprint(HEXISH_UPPER, decoys)
        self.assertEqual((code, doc["summary"]["occurrences"]), (2, 0), doc)
        lines = decoys + ("VLLM_API_KEY_MEDIUM=%s\n" % HEXISH_UPPER,)
        for prefix in (digest[:16], digest[:16].upper()):
            with self.subTest(prefix=prefix):
                code, doc = self.count_by_fingerprint(HEXISH_UPPER, lines)
                self.assertEqual((code, doc["summary"]["occurrences"]), (3, 1), doc)
        path = self.write(self.traces / "d.txt", "".join(lines))
        code, doc = self.run_json("--sha256-prefix", digest[:16].upper(), "--surface", "traces",
                                  "--claude-root", self.traces, "--apply",
                                  "--manifest", self.tmp / "manifest.json")
        self.assertEqual(code, 6, doc)
        after = path.read_bytes()
        self.assertNotIn(HEXISH_UPPER.encode("utf-8"), after)
        for decoy in (FINGERPRINT_UPPER, COMMIT_UPPER, FINGERPRINT_UPPER.lower(), COMMIT_UPPER.lower()):
            self.assertIn(decoy.encode("utf-8"), after)

    def test_a_short_sha256_field_is_never_counted_nor_masked(self):
        """#6083 : un champ `*_SHA256_8` porte un identifiant court, pas une cle. Il est
        hors des formes (plancher 32) : jamais compte, jamais masque - meme quand il
        porte les 8 premiers caracteres de l'empreinte cherchee, avec un prefixe de
        8 hex. La cle a cote part."""
        digest = hashlib.sha256(HEXISH_UPPER.encode("utf-8")).hexdigest()
        fields = ("RSM_BUILD_SHA256_8=%s\n" % digest[:8], "MODELS_SHA256_8=00112233\n")
        code, doc = self.count_by_fingerprint(HEXISH_UPPER, fields)
        self.assertEqual((code, doc["summary"]["occurrences"]), (2, 0), doc)
        path = self.write(self.traces / "f.txt", "".join(fields) + "VLLM_API_KEY_MEDIUM=%s\n"
                          % HEXISH_UPPER)
        code, doc = self.run_json("--sha256-prefix", digest[:8], "--surface", "traces",
                                  "--claude-root", self.traces, "--apply",
                                  "--manifest", self.tmp / "manifest.json")
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["summary"]["occurrences"], 1, doc)
        after = path.read_bytes()
        for line in fields:
            self.assertIn(line.encode("utf-8"), after)
        self.assertNotIn(HEXISH_UPPER.encode("utf-8"), after)

    def test_apply_with_a_fingerprint_only_masks_an_uppercase_hex_everywhere(self):
        """#6083 : empreinte seule + `--apply` rendait « masque et verifie » (code 6)
        alors que la valeur restait dans le fichier : seule la ligne « ...API_KEY= »
        etait vue. Toutes les occurrences partent, la relecture en lit 0."""
        self.write(self.traces / "a.txt", "OPENAI_API_KEY=%s\nVLLM_API_KEY_MEDIUM=%s\n"
                   % (HEXISH_UPPER, HEXISH_UPPER))
        self.write(self.traces / "b.txt", "recu %s\n" % HEXISH_UPPER)
        digest = hashlib.sha256(HEXISH_UPPER.encode("utf-8")).hexdigest()
        manifest = self.tmp / "manifest.json"
        code, doc = self.run_json("--sha256-prefix", digest[:16], "--surface", "traces",
                                  "--claude-root", self.traces, "--apply", "--manifest", manifest)
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["summary"]["occurrences"], 3, doc)
        self.assertTrue(doc["apply"]["verified"], doc)
        self.assertEqual(doc["apply"]["remaining"], [], doc)
        for name in ("a.txt", "b.txt"):
            data = (self.traces / name).read_bytes()
            self.assertNotIn(HEXISH_UPPER.encode("utf-8"), data)
            self.assertIn(b"[REDACTED:", data)
        self.assertNotIn(HEXISH_UPPER, json.dumps(doc))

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
        # tout lu, rien trouve : 0 quand la valeur elle-meme a ete cherchee ; par
        # empreinte seule, 2 (#6083 : 0 n'est pas une preuve)
        code, doc = self.run_json("--secret-file", self.secret_file(ODD), "--surface", "traces",
                                  "--claude-root", self.traces)
        self.assertEqual((code, doc["summary"]["occurrences"]), (0, 0), doc)
        code, doc = self.run_json("--surface", "traces", "--claude-root", self.traces, *target)
        self.assertEqual((code, doc["summary"]["occurrences"]), (2, 0), doc)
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
        self.assertEqual((code, doc["summary"]["occurrences"]), (2, 0), doc)   # rien ne correspond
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
        self.assertEqual(doc["method"], "digest-then-value")
        self.assertEqual(doc["apply"]["value_source"], "recovered-from-traces")
        self.assertTrue(doc["apply"]["written"])
        self.assertTrue(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["not_rewritten"], [])
        self.assertNotIn(HEXISH, json.dumps(doc))
        self.assertNotIn(HEXISH.encode("utf-8"), (self.traces / "a.jsonl").read_bytes())
        self.assertIn(b"[REDACTED:", (self.traces / "a.jsonl").read_bytes())
        self.assertTrue(any("16 hex" in limit for limit in doc["limits"]), doc["limits"])

    def test_a_value_recovered_by_its_fingerprint_is_then_searched_itself(self):
        """Empreinte seule, 1.7.0 : les formes ne lisent ni une valeur collee a un `_`, ni
        une valeur courte sans mot-cle devant. Des qu'un candidat repond, la valeur est
        connue : le releve la compte partout, et `--apply` la retire partout. En 1.6.0 :
        2 occurrences comptees sur 4 (1 sur 4 pour la courte), code 6, « verifie », et la
        valeur encore sur le disque."""
        for name, value in (("collee", WORDISH[:-1] + "9"), ("courte", "Zz9-" * 6 + "Q")):
            with self.subTest(value=name):
                root = self.tmp / name
                self.write(root / "seen.txt", "token=%s\n" % value)
                self.write(root / "bare.txt", "rien %s rien\n" % value)
                self.write(root / "glued.txt", "x_%s_y\nnom: %s_suite\n" % (value, value))
                digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
                target = ("--sha256", digest, "--surface", "traces", "--claude-root", root)
                code, doc = self.run_json(*target)
                self.assertEqual((code, doc["summary"]["occurrences"]), (3, 4), doc)
                self.assertEqual(doc["method"], "digest-then-value")
                self.assertNotIn(value, json.dumps(doc))
                code, doc = self.run_json(*target, "--apply", "--manifest", self.tmp / (name + ".json"))
                self.assertEqual(code, 6, doc)
                self.assertTrue(doc["apply"]["verified"])
                self.assertEqual(doc["apply"]["value_source"], "recovered-from-traces")
                for path in sorted(root.iterdir()):
                    self.assertNotIn(value.encode("utf-8"), path.read_bytes(), path.name)

    def test_two_candidates_for_one_fingerprint_keep_the_count_of_the_shapes(self):
        """Empreinte ambigue : aucune valeur n'est choisie, le compte reste celui des
        formes, et le releve dit qu'il est partiel."""
        module = _load()
        self.write(self.traces / "a.txt", "token=%s\ntoken=%s\n" % (HEXISH_UPPER, HEXISH_MIXED))
        out = io.StringIO()
        with mock.patch.object(module, "matches", lambda candidate, target: True), \
                contextlib.redirect_stdout(out):
            code = module.main(["--sha256-prefix", NO_SUCH_PREFIX, "--surface", "traces",
                                "--claude-root", str(self.traces), "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual((code, doc["method"], doc["summary"]["occurrences"]), (3, "digest-only", 2), doc)
        self.assertTrue(any("partiel" in limit and "2 candidats" in limit for limit in doc["limits"]), doc)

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

    # -- le manifeste dit ce qui a ete reecrit (#6011) -----------------------------------

    def apply_with(self, delegate, env_extra, value, *argv):
        """`--apply` par un delegue donne, `module.main` en processus : (code, texte).
        Le vrai delegue passe par `REAL_DELEGATE` a ceux de ces tests qui le
        chargent pour y jouer un defaut."""
        module = _load()
        real = module.DELEGATE
        buffer = io.StringIO()
        with mock.patch.object(module, "DELEGATE", delegate), \
                mock.patch.dict(os.environ, {**GIT_ENV, **env_extra, "REAL_DELEGATE": str(real)},
                                clear=False):
            with contextlib.redirect_stdout(buffer):
                code = module.main(argv)
        return code, buffer.getvalue()

    def apply_json_with(self, delegate, env_extra, value, paths):
        """Idem en `--json` : (code, document)."""
        code, out = self.apply_with(
            delegate, env_extra, value, "--secret-file", str(self.secret_file(value)), "--surface",
            "traces", "--claude-root", str(self.traces), "--apply", "--json",
            "--manifest", str(self.tmp / "manifest.json"))
        doc = json.loads(out)
        self.assertEqual(doc["exit_code"], code)
        self.assertEqual([hit["path"] for hit in doc["surfaces"][0]["hits"]], sorted(map(str, paths)))
        return code, doc

    def apply_text_with(self, delegate, env_extra, value):
        """Idem en texte : (code, texte)."""
        return self.apply_with(
            delegate, env_extra, value, "--secret-file", str(self.secret_file(value)), "--surface",
            "traces", "--claude-root", str(self.traces), "--apply",
            "--manifest", str(self.tmp / "manifest.json"))

    def test_manifest_facts_reads_what_was_rewritten(self):
        """`manifest_facts` : ce qui est etabli, fichier par fichier — ecrit, ecrit
        sans relecture possible. Absent, vide, illisible, d'une autre version,
        geste interrompu : RIEN n'est etabli pour le fichier (`undetermined`), qui
        ne se lit jamais « rien ecrit »."""
        module = _load()
        a, b, c, d = "a.txt", "b.txt", "c.txt", "d.txt"
        nothing_known = {"written": False, "written_unverified": [], "undetermined": [a, b]}
        self.assertEqual(module.manifest_facts(self.tmp / "absent.json", [a, b]), nothing_known)
        self.assertEqual(module.manifest_facts(self.write(self.tmp / "empty.json", ""), [a, b]),
                         nothing_known)
        self.assertEqual(
            module.manifest_facts(self.write(self.tmp / "broken.json", "{ pas du json"), [a, b]),
            nothing_known)
        self.assertEqual(module.manifest_facts(self.write(self.tmp / "list.json", "[]"), [a]),
                         {"written": False, "written_unverified": [], "undetermined": [a]})
        manifest = self.tmp / "manifest.json"
        # un manifeste d'une autre version : pas de `written` — rien n'est etabli
        self.write(manifest, json.dumps({"files": [{"path": a, "status": "refused"}]}))
        self.assertEqual(module.manifest_facts(manifest, [a, b]), nothing_known)
        # geste interrompu : `written` null — ecrit ou non, non etabli
        self.write(manifest, json.dumps({"files": [
            {"path": a, "written": None, "verified": False, "status": "interrupted"}]}))
        self.assertEqual(module.manifest_facts(manifest, [a, b]), nothing_known)
        # ce qui est etabli : ecrit et relu, ecrit sans relecture, pas ecrit ; hors
        # des fichiers delegues, une entree ne compte pas
        self.write(manifest, json.dumps({"files": [
            {"path": a, "written": True, "verified": True, "status": "redacted"},
            {"path": b, "written": True, "verified": False, "status": "written-unverified"},
            {"path": c, "written": False, "verified": False, "status": "refused"},
            {"path": "ailleurs.txt", "written": True, "verified": True, "status": "redacted"},
        ], "interrupted": "MemoryError"}))
        self.assertEqual(module.manifest_facts(manifest, [a, b, c, d]), {
            "written": True, "written_unverified": [b], "undetermined": [d]})
        self.assertEqual(module.manifest_facts(manifest, [c]), {
            "written": False, "written_unverified": [], "undetermined": []})

    def test_a_delegate_that_rewrote_before_failing_is_not_reported_as_written_nothing(self):
        """#6011 : le delegue a reecrit un fichier, puis a echoue (l'autre refuse,
        code 5). Dire « rien ecrit » serait faux — avant, l'organe ne lisait que
        le code de sortie. Le manifeste fait foi ; la verification par la meme
        recherche voit le fichier qui porte encore le secret ; code 5."""
        fake = self.write(self.tmp / "state_delegate.py", STATE_DELEGATE)
        env = {"FAKE_DELEGATE_MODE": "partial"}
        paths = [self.write(self.traces / "a.txt", "valeur=%s\n" % ODD),
                 self.write(self.traces / "b.txt", "valeur=%s\n" % ODD)]
        code, doc = self.apply_json_with(fake, env, ODD, paths)
        self.assertEqual(code, 5, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 5)
        self.assertTrue(doc["apply"]["written"])
        self.assertFalse(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["written_unverified"], [])
        self.assertEqual(doc["apply"]["undetermined"], [])
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], [str(paths[1])])
        self.assertEqual([hit["count"] for hit in doc["apply"]["remaining"]], [1])
        self.assertNotIn(ODD, json.dumps(doc))
        self.assertNotIn(ODD.encode("utf-8"), paths[0].read_bytes())
        self.assertIn(ODD.encode("utf-8"), paths[1].read_bytes())     # refuse : intact

        for path in paths:
            self.write(path, "valeur=%s\n" % ODD)
        code, out = self.apply_text_with(fake, env, ODD)
        self.assertEqual(code, 5, out)
        self.assertIn("-- VERIFICATION : 1 fichier(s) portent encore le secret", out)
        self.assertNotIn(ODD, out)

    def test_what_the_delegate_wrote_without_re_reading_is_verified_by_this_organ(self):
        """#6011, le defaut original : le delegue a tout reecrit et n'a pu rien
        relire (MemoryError ; code 6, manifeste « ecrit, non verifie »). L'organe
        ne dit ni « rien ecrit » ni « verifie par le delegue » : il nomme ce que
        le delegue n'a pas relu, verifie par SA recherche, et rend 6."""
        fake = self.write(self.tmp / "state_delegate.py", STATE_DELEGATE)
        env = {"FAKE_DELEGATE_MODE": "unverified"}
        paths = [self.write(self.traces / "a.txt", "valeur=%s\n" % ODD),
                 self.write(self.traces / "b.txt", "valeur=%s\n" % ODD)]
        named = ", ".join(str(path) for path in paths)
        code, doc = self.apply_json_with(fake, env, ODD, paths)
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 6)
        self.assertTrue(doc["apply"]["written"])
        self.assertTrue(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["written_unverified"], sorted(str(path) for path in paths))
        self.assertEqual(doc["apply"]["undetermined"], [])
        self.assertEqual(doc["apply"]["remaining"], [])
        self.assertNotIn(ODD, json.dumps(doc))
        for path in paths:
            self.assertEqual(path.read_bytes(), b"valeur=[REDACTED:X]\n")

        for path in paths:
            self.write(path, "valeur=%s\n" % ODD)
        code, out = self.apply_text_with(fake, env, ODD)
        self.assertEqual(code, 6, out)
        self.assertIn("-- ECRIT NON VERIFIE PAR LE DELEGUE : %s" % named, out)
        self.assertIn("-- verification : plus aucune occurrence dans les traces locales", out)
        self.assertNotIn(ODD, out)

    def test_a_value_left_behind_by_an_unverified_delegate_is_seen(self):
        """Meme delegue, mais la trace porte la valeur sous sa forme echappee
        JSON : il croit avoir ecrit, elle est encore la. La recherche de cet
        organe la voit — code 5, jamais 6."""
        fake = self.write(self.tmp / "state_delegate.py", STATE_DELEGATE)
        env = {"FAKE_DELEGATE_MODE": "unverified"}
        before = json.dumps({"out": TRICKY}) + "\n"
        path = self.write(self.traces / "t.jsonl", before)
        code, doc = self.apply_json_with(fake, env, TRICKY, [path])
        self.assertEqual(code, 5, doc)
        self.assertTrue(doc["apply"]["written"])
        self.assertFalse(doc["apply"]["verified"])
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], [str(path)])
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertNotIn(TRICKY, json.dumps(doc))
        code, out = self.apply_text_with(fake, env, TRICKY)
        self.assertEqual(code, 5, out)
        self.assertIn("-- ECRIT NON VERIFIE PAR LE DELEGUE : %s" % path, out)
        self.assertIn("-- VERIFICATION : 1 fichier(s) portent encore le secret", out)
        self.assertNotIn(TRICKY, out)

    def test_a_delegate_that_died_establishes_nothing_this_organ_measures(self):
        """Le delegue meurt avant d'avoir ecrit son manifeste (code 4). Rien n'est
        etabli : l'organe ne conclut pas « rien ecrit » (avant : code 5 sur des
        fichiers deja reecrits) — il mesure. Tout reecrit : code 6. Un seul des
        deux reecrit : celui qui porte encore la valeur est nomme, code 5."""
        fake = self.write(self.tmp / "state_delegate.py", STATE_DELEGATE)
        paths = [self.write(self.traces / "a.txt", "valeur=%s\n" % ODD),
                 self.write(self.traces / "b.txt", "valeur=%s\n" % ODD)]
        named = ", ".join(str(path) for path in paths)
        code, doc = self.apply_json_with(fake, {"FAKE_DELEGATE_MODE": "crashed"}, ODD, paths)
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 4)
        self.assertTrue(doc["apply"]["written"])        # etabli par la mesure, pas par le delegue
        self.assertTrue(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["undetermined"], sorted(str(path) for path in paths))
        self.assertEqual(doc["apply"]["written_unverified"], [])
        self.assertEqual(doc["apply"]["remaining"], [])
        self.assertFalse((self.tmp / "manifest.json").exists())
        for path in paths:
            self.assertEqual(path.read_bytes(), b"valeur=[REDACTED:X]\n")

        for path in paths:
            self.write(path, "valeur=%s\n" % ODD)
        env = {"FAKE_DELEGATE_MODE": "crashed-first"}
        code, doc = self.apply_json_with(fake, env, ODD, paths)
        self.assertEqual(code, 5, doc)
        self.assertFalse(doc["apply"]["written"])
        self.assertEqual(doc["apply"]["undetermined"], sorted(str(path) for path in paths))
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], [str(paths[1])])
        self.write(paths[0], "valeur=%s\n" % ODD)
        code, out = self.apply_text_with(fake, env, ODD)
        self.assertEqual(code, 5, out)
        self.assertIn("-- ETAT NON ETABLI PAR LE DELEGUE : %s" % named, out)
        self.assertIn("-- VERIFICATION : 1 fichier(s) portent encore le secret", out)
        self.assertNotIn(ODD, out)

    def test_the_real_delegate_wrote_on_the_stream_path_and_could_not_re_read(self):
        """Le defaut de #6011 joue pour de vrai : le VRAI delegue, par le chemin
        par flux, reecrit deux transcripts puis ne peut pas se relire — code 6,
        manifeste « ecrit, non verifie ». Avant, l'organe lisait le code du
        delegue et repondait « rien ecrit » (code 5) sur deux fichiers reecrits."""
        shim = self.write(self.tmp / "broken_reread_delegate.py", BROKEN_REREAD_DELEGATE)
        paths = [self.write(self.traces / "a.jsonl", "valeur=%s\n" % ODD),
                 self.write(self.traces / "sub" / "b.jsonl", json.dumps({"out": ODD}) + "\n")]
        code, doc = self.apply_json_with(shim, {}, ODD, paths)
        self.assertEqual(code, 6, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 6)
        self.assertTrue(doc["apply"]["written"])
        self.assertTrue(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["written_unverified"], sorted(str(path) for path in paths))
        self.assertEqual(doc["apply"]["undetermined"], [])
        self.assertNotIn(ODD, json.dumps(doc))
        manifest = json.loads((self.tmp / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["exit_code"], 6)
        self.assertEqual(sorted((entry["status"], entry["written"], entry["verified"])
                                for entry in manifest["files"]),
                         [("written-unverified", True, False)] * 2)
        for path in paths:
            self.assertNotIn(ODD.encode("utf-8"), path.read_bytes())

    def test_the_real_delegate_interrupted_names_what_is_established(self):
        """Exception inattendue dans l'arbre du VRAI delegue au deuxieme fichier :
        code 4, et son manifeste dit ce qui est etabli — le premier reecrit, les
        autres non etablis. L'organe le lit : un fichier a ete reecrit (avant :
        « rien ecrit »), deux portent encore la valeur ; code 5."""
        shim = self.write(self.tmp / "crashing_delegate.py", CRASHING_DELEGATE)
        paths = [self.write(self.traces / "a.jsonl", "valeur=%s\n" % ODD),
                 self.write(self.traces / "b.jsonl", "valeur=%s\n" % ODD),
                 self.write(self.traces / "c.jsonl", "valeur=%s\n" % ODD)]
        code, doc = self.apply_json_with(shim, {}, ODD, paths)
        self.assertEqual(code, 5, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 4)
        self.assertTrue(doc["apply"]["written"])
        self.assertFalse(doc["apply"]["verified"])
        manifest = json.loads((self.tmp / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["interrupted"], "RuntimeError")
        by_status = {}
        for entry in manifest["files"]:
            by_status.setdefault(entry["status"], []).append(entry["path"])
        self.assertEqual(sorted(by_status), ["interrupted", "redacted"])
        self.assertEqual(len(by_status["redacted"]), 1)
        untouched = by_status["interrupted"]
        self.assertEqual(sorted(untouched + by_status["redacted"]), sorted(map(str, paths)))
        self.assertEqual(doc["apply"]["undetermined"], sorted(untouched))
        self.assertEqual(doc["apply"]["written_unverified"], [])
        self.assertEqual([hit["path"] for hit in doc["apply"]["remaining"]], sorted(untouched))
        self.assertNotIn(ODD.encode("utf-8"), Path(by_status["redacted"][0]).read_bytes())
        for path in untouched:
            self.assertIn(ODD.encode("utf-8"), Path(path).read_bytes())

    def test_a_delegated_file_this_organ_could_not_re_read_is_not_declared_verified(self):
        """Mesurer, c'est lire. Le delegue sort en 0 ; l'un des deux fichiers a
        disparu : la passe de verification ne l'a pas lu, donc rien n'est etabli
        de lui. Avant : « plus aucune occurrence », code 6, `verified: true`.
        Code 5, jamais 6 ; le fichier est nomme (`not_reread`)."""
        fake = self.write(self.tmp / "vanishing_delegate.py", VANISHING_DELEGATE)
        gone = self.write(self.traces / "gone.txt", "valeur=%s\n" % ODD)
        kept = self.write(self.traces / "kept.txt", "valeur=%s\n" % ODD)
        code, doc = self.apply_json_with(fake, {}, ODD, [gone, kept])
        self.assertEqual(code, 5, doc)
        self.assertEqual(doc["apply"]["delegated_exit"], 0)
        self.assertTrue(doc["apply"]["written"])            # dit par le delegue (code 0)
        self.assertFalse(doc["apply"]["verified"])
        self.assertEqual(doc["apply"]["not_reread"], [str(gone)])
        self.assertEqual(doc["apply"]["remaining"], [])
        self.assertEqual(doc["apply"]["undetermined"], sorted(map(str, [gone, kept])))
        self.assertFalse(gone.exists())
        self.assertEqual(kept.read_bytes(), b"valeur=[REDACTED]\n")
        self.assertNotIn(ODD, json.dumps(doc))

        named = ", ".join(sorted(map(str, [gone, kept])))
        gone = self.write(self.traces / "gone.txt", "valeur=%s\n" % ODD)
        self.write(kept, "valeur=%s\n" % ODD)
        code, out = self.apply_text_with(fake, {}, ODD)
        self.assertEqual(code, 5, out)
        self.assertIn("-- ETAT NON ETABLI PAR LE DELEGUE : %s" % named, out)
        self.assertIn("-- VERIFICATION INCOMPLETE : 1 fichier(s) delegue(s) n'ont pas pu etre "
                      "relus par cet organe apres le geste (disparus ou illisibles) : %s" % gone, out)
        self.assertNotIn("plus aucune occurrence", out)
        self.assertNotIn(ODD, out)

if __name__ == "__main__":
    unittest.main()
