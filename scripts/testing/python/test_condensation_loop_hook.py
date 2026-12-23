"""Runs the node suite of the condensation-loop hook (#5307) in CI.

`ci.yml` names each hook suite one by one, but discovers this folder. Without
this wrapper the suite would exist and never run.
"""

import os
import shutil
import subprocess
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SUITE = os.path.join(REPO, "scripts", "hooks", "tests", "condensation-loop.test.js")


class CondensationLoopHook(unittest.TestCase):
    def test_node_suite_is_green(self):
        node = shutil.which("node")
        if node is None:
            if os.environ.get("CI"):
                self.fail("node is missing on the CI runner: the suite did not run")
            self.skipTest("node is not installed on this seat")
        run = subprocess.run(
            [node, SUITE], capture_output=True, text=True, encoding="utf-8", timeout=120
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("checks passed", run.stdout)


if __name__ == "__main__":
    unittest.main()
