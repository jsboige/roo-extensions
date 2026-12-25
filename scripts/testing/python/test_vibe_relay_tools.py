"""The relay calls CoursIA tools by path, and CoursIA moves them (#5541).

25/12: curriculum_qualification.py and twin_open_claims.py left scripts/notebook_tools/ for a sub-directory
(CoursIA #32982, first batch). The interpreter answered exit 2 "can't open file", the relay read it as a
refused gate and no grain of the day could join its series branch. A path that is no longer there resolves to
the one tracked file of the same name; anything else fails where it is called, with the cause printed."""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCHED = os.path.join(HERE, '..', '..', 'scheduling')
_SPEC = importlib.util.spec_from_file_location('vibe_relay_tools', os.path.join(SCHED, 'vibe_relay.py'))
relay = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(relay)

OLD = 'scripts/notebook_tools/curriculum_qualification.py'
NEW = 'scripts/notebook_tools/curriculum/curriculum_qualification.py'
KEPT = 'scripts/ci/fast_lane.py'


class ToolPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='vr-tools-')
        relay._TOOLS.clear()
        self.git('init', '-q')
        self.write(NEW, "print('qualification ran')\n")
        self.write(KEPT, "print('fast lane ran')\n")
        self.commit()

    def tearDown(self):
        relay._TOOLS.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *a):
        subprocess.run(['git', *a], cwd=self.tmp, check=True, capture_output=True)

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)

    def commit(self):
        self.git('add', '-A')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'tools')

    def said(self, fn, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = fn(*a)
        return got, out.getvalue()

    def test_a_moved_tool_is_found_by_its_name(self):
        got, said = self.said(relay.tool, OLD, self.tmp)
        self.assertEqual(got, NEW)
        self.assertIn(f'tool moved: {OLD} -> {NEW}', said)

    def test_a_tool_still_in_place_is_left_alone(self):
        got, said = self.said(relay.tool, KEPT, self.tmp)
        self.assertEqual((got, said), (KEPT, ''))

    def test_two_files_of_that_name_are_not_guessed(self):
        self.write('scripts/archive/curriculum_qualification.py', "print('old copy')\n")
        self.commit()
        got, said = self.said(relay.tool, OLD, self.tmp)
        self.assertEqual(got, OLD)
        self.assertIn('TOOL NOT FOUND', said)
        self.assertIn('2 tracked file(s)', said)

    def test_an_untracked_namesake_does_not_count(self):
        self.write('scripts/scratch/twin_open_claims.py', "print('scratch')\n")
        got, said = self.said(relay.tool, 'scripts/notebook_tools/twin_open_claims.py', self.tmp)
        self.assertEqual(got, 'scripts/notebook_tools/twin_open_claims.py')
        self.assertIn('0 tracked file(s)', said)

    def test_run_reaches_the_moved_tool(self):
        p, _ = self.said(lambda: relay.run([sys.executable, '-X', 'utf8', OLD, '--check'], cwd=self.tmp, check=False))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('qualification ran', p.stdout)

    def test_only_a_python_tool_command_is_rewritten(self):
        cmd = ['git', 'add', OLD]
        got, said = self.said(relay.with_tools, cmd, self.tmp)
        self.assertEqual((got, said), (cmd, ''))
        got, _ = self.said(relay.with_tools, [sys.executable, OLD, '--paths', 'scripts/x.ipynb', NEW], self.tmp)
        self.assertEqual(got, [sys.executable, NEW, '--paths', 'scripts/x.ipynb', NEW])

    def test_without_a_checkout_the_path_comes_back_as_written(self):
        # a CI runner has no relay checkout: nothing to resolve against, nothing raised, nothing said
        got, said = self.said(relay.tool, OLD, os.path.join(self.tmp, 'absent'))
        self.assertEqual((got, said), (OLD, ''))

    def test_the_lookup_does_not_spend_a_command_of_the_relay(self):
        # CI, 25/12: the lookup went through subprocess.run and ate the answer a test had queued for the tool
        with mock.patch.object(relay.subprocess, 'run') as run:
            got, _ = self.said(relay.tool, OLD, self.tmp)
        self.assertEqual(got, NEW)
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
