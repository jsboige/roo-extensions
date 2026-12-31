"""The package validator runs without elevation and never executes a gesture."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "security" / "validate-admin-package.py"
spec = importlib.util.spec_from_file_location("admin_validator", SCRIPT)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


def valid_package():
    p = {"version": 1, "id": "e8394e4b-f246-49e5-b217-3abb74c592d8",
         "gesture": "probe", "params": {},
         "dry_run": {"output": "Would write a probe journal entry", "sha256": ""}}
    p["dry_run"]["sha256"] = validator.digest_content(p)
    return p


class ValidatorTests(unittest.TestCase):
    def refused(self, package, reason, resign=True):
        """Refused by the rule under test: the digest is right, and the reason is the expected one.

        With a stale digest every change is refused, and the test stays green without its rule.
        """
        if resign:
            package["dry_run"]["sha256"] = validator.digest_content(package)
        with self.assertRaisesRegex(validator.InvalidPackage, f"^{reason}$"):
            validator.validate(package)

    def test_valid_probe(self):
        package = valid_package()
        self.assertEqual(package['dry_run']['sha256'],
                         '2cd90c6bf291c3fe969c44952c28171d4bdfde5a28ba52e5d65089389ddcdff2')
        self.assertTrue(validator.validate(package))

    def test_unknown_gesture(self):
        for gesture in ("firewall", "", "Probe", "probe "):
            p = valid_package(); p["gesture"] = gesture
            with self.subTest(gesture=gesture): self.refused(p, "unknown gesture")

    def test_missing_dry_run(self):
        p = valid_package(); del p["dry_run"]
        self.refused(p, "unexpected or missing fields", resign=False)
        for output in ("", " \n", None):
            p = valid_package(); p["dry_run"]["output"] = output
            with self.subTest(output=output): self.refused(p, "missing or invalid dry-run output")

    def test_changed_content_and_changed_report(self):
        for field in ("id", "output", "gesture"):
            with patch.object(validator, 'ALLOWED_TASKS', frozenset({'Example'})):
                p = valid_package()
                if field == "id": p["id"] = "b8394e4b-f246-49e5-b217-3abb74c592d8"
                elif field == "output": p["dry_run"]["output"] += " changed"
                else: p["gesture"], p["params"] = "task-state", {"task": "Example", "state": "disabled"}
                with self.subTest(field=field):
                    self.refused(p, "content differs from dry-run digest", resign=False)

    def test_changed_parameters(self):
        with patch.object(validator, 'ALLOWED_TASKS', frozenset({'Example'})):
            p = valid_package(); p["gesture"] = "task-state"
            p["params"] = {"task": "Example", "state": "disabled"}
            p["dry_run"]["sha256"] = validator.digest_content(p)
            self.assertTrue(validator.validate(p))
            p["params"]["state"] = "enabled"
            self.refused(p, "content differs from dry-run digest", resign=False)

    def test_malformed_digest(self):
        for digest in ("", "0" * 63, "A" * 64, None):
            p = valid_package(); p["dry_run"]["sha256"] = digest
            with self.subTest(digest=digest): self.refused(p, "invalid dry-run digest", resign=False)

    def test_secret_shaped_output(self):
        samples = ['token=synthetic_123456789', 'client_secret: synthetic',
                   'accessToken=synthetic', '"private_key": "synthetic"',
                   'Authorization: Basic c3ludGhldGlj', 'Bearer: synthetic',
                   'gho_' + '1' * 12, 'AKIA' + 'A' * 16, 'ASIA' + 'A' * 16,
                   'eyJ' + 'a' * 12 + '.' + 'b' * 12 + '.' + 'c' * 12,
                   '-----BEGIN ' + 'RSA PRIVATE KEY-----']
        for sample in samples:
            p = valid_package(); p['dry_run']['output'] = 'line before\n' + sample
            with self.subTest(sample=sample): self.refused(p, "secret-shaped value")

    def test_secret_scan_stays_fast_on_the_longest_report(self):
        for unit in ("key-", "a-", "eyJ-", "eyJaaaaaaaaaa.", "key ", "-----BEGIN A ", "bearer"):
            text = (unit * 65536)[:65536]
            start = time.perf_counter()
            validator.SECRET_SHAPE.search(text)
            with self.subTest(unit=unit): self.assertLess(time.perf_counter() - start, 5)

    def test_no_parameters_for_probe(self):
        p = valid_package(); p["params"] = {"command": "anything"}
        self.refused(p, "unexpected or missing fields")

    def test_task_state_closed_list(self):
        self.assertEqual(validator.ALLOWED_TASKS, frozenset())
        p = valid_package(); p["gesture"] = "task-state"
        p["params"] = {"task": "Example", "state": "enabled"}
        self.refused(p, "task not permitted")

    def test_task_state_validation_with_test_only_allowlist(self):
        with patch.object(validator, 'ALLOWED_TASKS',
                          frozenset({'Example', r'\Microsoft\Bad', 'Microsoft', r'Foo\..\Bar'})):
            def package(params):
                p = valid_package(); p['gesture'] = 'task-state'; p['params'] = params
                p['dry_run']['sha256'] = validator.digest_content(p)
                return p
            for state in ('enabled', 'disabled'):
                self.assertTrue(validator.validate(package({'task': 'Example', 'state': state})))
            for state in ('bad', 1, None, 'Enabled'):
                with self.subTest(state=state):
                    self.refused(package({'task': 'Example', 'state': state}), "invalid task state")
            for task in (r'\Microsoft\Bad', 'Microsoft', r'Foo\..\Bar', 'example', 'Other', 1):
                with self.subTest(task=task):
                    self.refused(package({'task': task, 'state': 'enabled'}), "task not permitted")
            for params in ({}, {'task': 'Example'}, {'state': 'enabled'},
                           {'task': 'Example', 'state': 'enabled', 'extra': 1}):
                with self.subTest(params=params):
                    self.refused(package(params), "unexpected or missing fields")

    def test_types_extra_fields_and_bounds(self):
        def changed(change):
            p = valid_package(); change(p); return p
        cases = [
            (lambda p: p.update(version=True), "unsupported version"),
            (lambda p: p.update(version=2), "unsupported version"),
            (lambda p: p.update(id="e8394e4bf24649e5b2173abb74c592d8"), "invalid package id"),
            (lambda p: p.update(id=7), "invalid package id"),
            (lambda p: p.update(gesture=[]), "invalid gesture"),
            (lambda p: p.update(params=[]), "unexpected or missing fields"),
            (lambda p: p.update(command="ignored"), "unexpected or missing fields"),
            (lambda p: p["dry_run"].update(by="lane"), "unexpected or missing fields"),
            (lambda p: p["dry_run"].update(output="a" * 65537), "missing or invalid dry-run output"),
        ]
        for i, (change, reason) in enumerate(cases):
            with self.subTest(case=i, reason=reason): self.refused(changed(change), reason)
        self.refused([], "unexpected or missing fields", resign=False)

    def test_cli_valid_and_oversized(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / 'package.json'
            raw = json.dumps(valid_package()).encode('utf-8')
            path.write_bytes(raw + b' ' * (validator.MAX_PACKAGE_BYTES - len(raw)))
            good = subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                  text=True, capture_output=True, check=False)
            self.assertEqual(good.returncode, 0)
            path.write_bytes(raw + b' ' * (validator.MAX_PACKAGE_BYTES + 1 - len(raw)))
            large = subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                   text=True, capture_output=True, check=False)
            self.assertEqual(large.returncode, 1)
            self.assertEqual(large.stderr.strip(), "REFUSED: package too large")

    def test_cli_fails_closed_without_echoing_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "package.json"
            path.write_text('{"gesture":"probe","gesture":"private-marker"}', encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr.strip(), "REFUSED: duplicate JSON field")
            self.assertNotIn("private-marker", result.stdout + result.stderr)
            path.write_text('{"gesture": private-marker', encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr.strip(), "REFUSED: unreadable file or malformed JSON")


if __name__ == "__main__":
    unittest.main()
