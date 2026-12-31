"""The package validator runs without elevation and never executes a gesture."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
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
    def test_valid_probe(self):
        package = valid_package()
        self.assertEqual(package['dry_run']['sha256'],
                         '2cd90c6bf291c3fe969c44952c28171d4bdfde5a28ba52e5d65089389ddcdff2')
        self.assertTrue(validator.validate(package))

    def test_unknown_gesture(self):
        p = valid_package(); p["gesture"] = "firewall"
        with self.assertRaises(validator.InvalidPackage): validator.validate(p)

    def test_missing_dry_run(self):
        p = valid_package(); del p["dry_run"]
        with self.assertRaises(validator.InvalidPackage): validator.validate(p)

    def test_changed_content_and_changed_report(self):
        for field in ("id", "output"):
            p = valid_package()
            if field == "id": p["id"] = "b8394e4b-f246-49e5-b217-3abb74c592d8"
            else: p["dry_run"]["output"] += " changed"
            with self.subTest(field=field), self.assertRaises(validator.InvalidPackage):
                validator.validate(p)

    def test_secret_shaped_output(self):
        samples = ['token=synthetic_123456789', 'client_secret: synthetic',
                   'accessToken=synthetic', '"private_key": "synthetic"',
                   'Authorization: Basic c3ludGhldGlj', 'Bearer: synthetic',
                   'gho_' + '1' * 12, 'AKIA' + 'A' * 16, 'ASIA' + 'A' * 16,
                   'eyJ' + 'a' * 12 + '.' + 'b' * 12 + '.' + 'c' * 12]
        for sample in samples:
            p = valid_package(); p['dry_run']['output'] = sample
            p['dry_run']['sha256'] = validator.digest_content(p)
            with self.subTest(sample=sample), self.assertRaises(validator.InvalidPackage):
                validator.validate(p)

    def test_no_parameters_for_probe(self):
        p = valid_package(); p["params"] = {"command": "anything"}
        with self.assertRaises(validator.InvalidPackage): validator.validate(p)

    def test_task_state_closed_list(self):
        for params in ({}, {"task": "Example", "state": "enabled"},
                       {"task": "Example", "state": "bad"},
                       {"task": 1, "state": "enabled"},
                       {"task": "Example", "state": "enabled", "extra": 1}):
            p = valid_package(); p["gesture"] = "task-state"; p["params"] = params
            with self.subTest(params=params), self.assertRaises(validator.InvalidPackage):
                validator.validate(p)

    def test_task_state_validation_with_test_only_allowlist(self):
        with patch.object(validator, 'ALLOWED_TASKS',
                          frozenset({'Example', r'\Microsoft\Bad', 'Microsoft', r'Foo\..\Bar'})):
            p = valid_package(); p['gesture'] = 'task-state'
            p['params'] = {'task': 'Example', 'state': 'enabled'}
            p['dry_run']['sha256'] = validator.digest_content(p)
            self.assertTrue(validator.validate(p))
            for task, state in [('Example', 'bad'), ('Example', 1),
                                (r'\Microsoft\Bad', 'enabled'), ('Microsoft', 'enabled'),
                                (r'Foo\..\Bar', 'enabled')]:
                p['params'] = {'task': task, 'state': state}
                with self.subTest(task=task, state=state), self.assertRaises(validator.InvalidPackage):
                    validator.validate(p)

    def test_invalid_types_extra_fields_and_empty_output(self):
        variants = []
        p = valid_package(); p["version"] = True; variants.append(p)
        p = valid_package(); p["gesture"] = []; variants.append(p)
        p = valid_package(); p["params"] = []; variants.append(p)
        p = valid_package(); p["dry_run"]["output"] = " "; variants.append(p)
        p = valid_package(); p["command"] = "ignored"; variants.append(p)
        for p in variants:
            with self.subTest(p=p), self.assertRaises(validator.InvalidPackage):
                validator.validate(p)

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

    def test_cli_fails_closed_without_echoing_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "package.json"
            path.write_text('{"gesture":"probe","gesture":"private-marker"}', encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn("private-marker", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
