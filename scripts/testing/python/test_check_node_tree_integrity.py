#!/usr/bin/env python3
"""CI wrapper for check-node-tree-integrity.py (incident po-2023, 28/11).

The probe carries its own fixture selftest (`--selftest`, argparse style — not
discoverable); this wrapper pins it to the unittest discovery the static CI job
runs (`python3 -m unittest discover -s scripts/testing/python`), plus the
EXIT-CODE contract on synthetic trees.

No bare CLI run on the real checkout on purpose: the probe reports the REAL
state of whoever runs it, and a seat whose root tree has drifted (installed
vitest outside the locked range) would make CI red for an environment reason,
not a code reason — the same trap the deny-fallback wrapper avoids. Every CLI
case below therefore points `--repo` at a synthetic tree built in a temp dir.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "..", "diagnostic", "check-node-tree-integrity.py")


def _write(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)


def _corrupt(path, text="{ this is not json"):
    """Rend un fichier requis illisible (JSON invalide par defaut)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _make_tree(root, rel, declared, installed, runner, locked):
    """Arbre npm synthetique : package.json + node_modules + package-lock.json."""
    base = os.path.join(root, rel) if rel else root
    _write(os.path.join(base, "package.json"), {"name": rel or "root", "devDependencies": {"vitest": declared}})
    if installed:
        _write(os.path.join(base, "node_modules", "vitest", "package.json"), {"name": "vitest", "version": installed})
    if runner:
        _write(os.path.join(base, "node_modules", "@vitest", "runner", "package.json"),
               {"name": "@vitest/runner", "version": runner})
    if locked:
        _write(os.path.join(base, "package-lock.json"),
               {"name": rel or "root", "lockfileVersion": 3,
                "packages": {"": {"name": rel or "root"},
                             "node_modules/vitest": {"version": locked}}})


class CheckNodeTreeIntegritySelftest(unittest.TestCase):

    def test_selftest_passes(self):
        proc = subprocess.run([sys.executable, _SCRIPT, "--selftest"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0,
                         f"selftest failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("[SELFTEST] PASS", proc.stdout)

    def test_cli_help_smoke(self):
        proc = subprocess.run([sys.executable, _SCRIPT, "--help"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        for flag in ("--repo", "--json", "--selftest"):
            self.assertIn(flag, proc.stdout)

    def test_clean_tree_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0,
                             f"expected no finding:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("OK", proc.stdout)

    def test_drift_exits_one_and_names_the_gap(self):
        # installe 4.1.4 sous une plage ^3.2.4, verrouille 3.2.7 : arbre non reproductible.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "4.1.4", "4.1.4", "3.2.7")
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 1,
                             f"expected a finding:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("DRIFT", proc.stdout)

    def test_pair_mismatch_exits_one(self):
        # runner resolu dans une autre version que le vitest installe : un ecart de paire.
        # Ce n'est PAS la cause de « Vitest failed to find the runner » (melange de casse de
        # la lettre du lecteur au lancement, po-2023 28/11) : l'arbre de l'incident rend OK.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "3.2.7", "3.2.7", "3.2.4", "3.2.7")
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 1,
                             f"expected a finding:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("PAIR-MISMATCH", proc.stdout)

    def test_foreign_repo_is_out_of_scope(self):
        # `zoo-code` est un depot etranger : sa version ne se compare pas au lockfile
        # de roo-extensions. Un arbre etranger en derive ne doit produire aucun finding.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
            _make_tree(tmp, os.path.join("zoo-code", "apps", "cli"), "4.1.9", "4.1.4", "4.1.4", None)
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0,
                             f"a foreign tree must not be judged:\n{proc.stdout}\n{proc.stderr}")
            self.assertNotIn("zoo-code", proc.stdout)

    def test_workspace_child_uses_workspace_root_lockfile(self):
        # mcps/internal est la racine npm workspaces : ses enfants n'ont pas de lockfile
        # propre, la racine workspaces les gouverne.
        with tempfile.TemporaryDirectory() as tmp:
            internal = os.path.join(tmp, "mcps", "internal")
            _write(os.path.join(internal, "package.json"),
                   {"name": "internal", "workspaces": ["packages/*", "servers/roo-state-manager"]})
            _write(os.path.join(internal, "package-lock.json"),
                   {"name": "internal", "lockfileVersion": 3,
                    "packages": {"": {"name": "internal"},
                                 "node_modules/vitest": {"version": "3.2.4"}}})
            server = os.path.join(internal, "servers", "roo-state-manager")
            _write(os.path.join(server, "package.json"), {"name": "rsm", "devDependencies": {"vitest": "3.2.4"}})
            _write(os.path.join(internal, "node_modules", "vitest", "package.json"),
                   {"name": "vitest", "version": "3.2.4"})
            _write(os.path.join(internal, "node_modules", "@vitest", "runner", "package.json"),
                   {"name": "@vitest/runner", "version": "3.2.4"})
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0,
                             f"workspace child must inherit the workspace lockfile:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("roo-state-manager", proc.stdout)


class CheckNodeTreeIntegrityUnreadable(unittest.TestCase):
    """Exit 2 = instrument incapable de mesurer (revue ai-01 sur #4997, 29/11).

    Mesure sur la tete 3baeee0d : un fichier requis illisible rendait un NOMINAL
    (exit 0, « Aucun finding : ... reproductibles depuis leur lockfile ») ou, pour
    un JSON sans la forme attendue, un traceback en exit 1 — lu comme un finding.
    Contrat : exit 2, chemin du fichier nomme, aucune trace, et le verdict
    « reproductible » jamais imprime sur une mesure incomplete.
    """

    def _probe(self, root):
        return subprocess.run([sys.executable, _SCRIPT, "--repo", root],
                              capture_output=True, text=True, timeout=120)

    def _assert_unreadable(self, root, culprit):
        proc = self._probe(root)
        self.assertEqual(proc.returncode, 2,
                         f"expected exit 2 (instrument incapable de mesurer):\n{proc.stdout}\n{proc.stderr}")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("UNREADABLE", proc.stdout)
        self.assertIn(culprit, proc.stdout)
        self.assertNotIn("reproductibles depuis leur lockfile", proc.stdout)
        return proc

    def test_unreadable_lockfile_exits_two_and_names_the_path(self):
        # le cas mesure par ai-01 : « OK ... verrouille n/a », exit 0.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
            _corrupt(os.path.join(tmp, "package-lock.json"))
            self._assert_unreadable(tmp, os.path.join(tmp, "package-lock.json"))

    def test_unreadable_tree_manifest_exits_two_and_names_the_path(self):
        # avant : OUT-OF-SCOPE, exit 0, chemin non nomme.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
            _corrupt(os.path.join(tmp, "package.json"))
            self._assert_unreadable(tmp, os.path.join(tmp, "package.json"))

    def test_unreadable_workspaces_root_manifest_exits_two(self):
        # avant : « OK / verrouille n/a », exit 0 — or sans le package.json de la racine
        # workspaces, l'instrument ne peut pas dire si le lockfile parent gouverne l'arbre.
        with tempfile.TemporaryDirectory() as tmp:
            internal = os.path.join(tmp, "mcps", "internal")
            _write(os.path.join(internal, "package.json"),
                   {"name": "internal", "workspaces": ["servers/*"]})
            _write(os.path.join(internal, "package-lock.json"),
                   {"name": "internal", "lockfileVersion": 3,
                    "packages": {"": {"name": "internal"},
                                 "node_modules/vitest": {"version": "3.2.4"}}})
            _write(os.path.join(internal, "node_modules", "vitest", "package.json"),
                   {"name": "vitest", "version": "3.2.4"})
            _write(os.path.join(internal, "node_modules", "@vitest", "runner", "package.json"),
                   {"name": "@vitest/runner", "version": "3.2.4"})
            server = os.path.join(internal, "servers", "roo-state-manager")
            _write(os.path.join(server, "package.json"),
                   {"name": "rsm", "devDependencies": {"vitest": "3.2.4"}})
            _corrupt(os.path.join(internal, "package.json"))
            self._assert_unreadable(server, os.path.join(internal, "package.json"))

    def test_unreadable_installed_manifests_exit_two(self):
        # avant : vitest illisible -> NO-INSTALL « absent de node_modules » (faux : le fichier
        # est la) ; @vitest/runner illisible -> « runner n/a » et etat OK (faux nominal).
        for rel in (os.path.join("node_modules", "vitest", "package.json"),
                    os.path.join("node_modules", "@vitest", "runner", "package.json")):
            with self.subTest(rel), tempfile.TemporaryDirectory() as tmp:
                _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
                _corrupt(os.path.join(tmp, rel))
                proc = self._assert_unreadable(tmp, os.path.join(tmp, rel))
                self.assertNotIn("NO-INSTALL", proc.stdout)

    def test_malformed_shapes_exit_two_without_a_traceback(self):
        # avant : exception non rattrapee, traceback, exit 1 — lu comme un finding.
        shapes = [
            ("lockfile tableau", "package-lock.json", "[]"),
            ("champ packages tableau", "package-lock.json",
             json.dumps({"packages": ["node_modules/vitest"]})),
            ("version numerique", os.path.join("node_modules", "vitest", "package.json"),
             json.dumps({"name": "vitest", "version": 3})),
            ("devDependencies tableau", "package.json",
             json.dumps({"name": "root", "devDependencies": ["vitest"]})),
        ]
        for label, rel, text in shapes:
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                _make_tree(tmp, "", "^3.2.4", "3.2.4", "3.2.4", "3.2.4")
                _corrupt(os.path.join(tmp, rel), text)
                self._assert_unreadable(tmp, os.path.join(tmp, rel))

    def test_unreadable_wins_over_a_finding_but_keeps_it(self):
        # un finding reel reste mesure et imprime ; la sortie reste 2 tant qu'un fichier requis
        # est illisible (la mesure est incomplete).
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", "4.1.4", "4.1.4", "3.2.7")
            _make_tree(tmp, os.path.join("mcps", "internal", "servers", "rsm"),
                       "^3.2.4", "3.2.4", "3.2.4", None)
            _corrupt(os.path.join(tmp, "mcps", "internal", "servers", "rsm", "package-lock.json"))
            proc = self._probe(tmp)
            self.assertEqual(proc.returncode, 2,
                             f"expected exit 2:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("DRIFT", proc.stdout)
            self.assertIn("1 finding(s).", proc.stdout)
            self.assertIn("UNREADABLE", proc.stdout)
            self.assertNotIn("reproductibles depuis leur lockfile", proc.stdout)

    def test_no_install_tree_is_not_unreadable(self):
        # garde de portee du correctif : un arbre SANS node_modules (worktree frais) n'est pas
        # un fichier illisible — il reste NO-INSTALL, exit 0.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^3.2.4", None, None, "3.2.4")
            proc = self._probe(tmp)
            self.assertEqual(proc.returncode, 0,
                             f"a fresh worktree must not exit 2:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("NO-INSTALL", proc.stdout)
            self.assertNotIn("UNREADABLE", proc.stdout)


class CheckNodeTreeIntegrityCaretOnMajorZero(unittest.TestCase):
    """Le caret sur une MAJEURE 0 ne couvre PAS toute la serie 0.x (#5748).

    npm definit `^0.2.3` comme `>=0.2.3 <0.3.0` (borne haute sur la mineure) et
    `^0.0.3` comme `>=0.0.3 <0.0.4` (borne haute sur le patch). L'instrument
    rendait `(major + 1, 0, 0)` pour tout caret : un vitest 0.9.0 sous une plage
    `^0.2.3` declaree passait, alors qu'il est hors plage.
    """

    def _module(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("check_node_tree_integrity", _SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_parse_range_caret_on_major_zero(self):
        parse_range = self._module().parse_range
        self.assertEqual(parse_range("^0.2.3"), ((0, 2, 3), (0, 3, 0), False))
        self.assertEqual(parse_range("^0.0.3"), ((0, 0, 3), (0, 0, 4), False))
        # majeure >= 1 : borne haute sur la majeure (comportement inchange)
        self.assertEqual(parse_range("^3.2.4"), ((3, 2, 4), (4, 0, 0), False))

    def test_satisfies_caret_on_major_zero(self):
        satisfies = self._module().satisfies
        self.assertIs(satisfies("0.2.3", "^0.2.3"), True)
        self.assertIs(satisfies("0.2.9", "^0.2.3"), True)
        self.assertIs(satisfies("0.3.0", "^0.2.3"), False)
        self.assertIs(satisfies("0.9.0", "^0.2.3"), False)
        self.assertIs(satisfies("1.0.0", "^0.2.3"), False)
        self.assertIs(satisfies("0.0.3", "^0.0.3"), True)
        self.assertIs(satisfies("0.0.4", "^0.0.3"), False)
        # non-regression : majeure >= 1
        self.assertIs(satisfies("3.2.9", "^3.2.4"), True)
        self.assertIs(satisfies("4.0.0", "^3.2.4"), False)

    def test_caret_on_major_zero_reports_unsatisfied(self):
        # un vitest 0.9.0 sous une plage ^0.2.3 declaree doit produire un finding.
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^0.2.3", "0.9.0", "0.9.0", "0.9.0")
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 1,
                             f"expected a finding:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("UNSATISFIED", proc.stdout)

    def test_caret_on_major_zero_accepts_conforming_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_tree(tmp, "", "^0.2.3", "0.2.9", "0.2.9", "0.2.9")
            proc = subprocess.run([sys.executable, _SCRIPT, "--repo", tmp],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0,
                             f"expected no finding:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
