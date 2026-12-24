"""Offline regression tests for relay publication and isolated twin claims."""
import importlib.util
import json
import os
import subprocess
import unittest
from unittest import mock

PATH = os.path.join(os.path.dirname(__file__), '..', '..', 'scheduling', 'vibe_relay.py')
spec = importlib.util.spec_from_file_location('vibe_relay_publication', PATH)
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


def result(stdout='', stderr='', code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Publication(unittest.TestCase):
    @mock.patch.dict(os.environ, {'VIBE_GH_LOGIN': 'expected'}, clear=True)
    @mock.patch.object(relay.subprocess, 'run')
    def test_isolated_credential_reused_for_push_and_pr(self, run):
        run.side_effect = [result('dummy-token\n'), result('expected\n'), result(), result('https://example/pr/1\n')]
        pr = relay.publish_pr('branch', 'title', 'body.md')
        self.assertIn('pr/1', pr.stdout)
        self.assertEqual(len(run.call_args_list), 4)
        self.assertIn('--user', run.call_args_list[0].args[0])
        self.assertEqual(run.call_args_list[0].args[0][-1], 'expected')
        for call in run.call_args_list[1:]:
            self.assertEqual(call.kwargs['env']['GH_TOKEN'], 'dummy-token')
        push, create = (c.args[0] for c in run.call_args_list[2:])
        self.assertIn('credential.helper=', push)
        self.assertIn('credential.https://github.com.helper=', push)
        self.assertIn('credential.https://github.com.helper=!gh auth git-credential', push)
        self.assertEqual(create[:3], ['gh', 'pr', 'create'])
        self.assertIn('--body-file', create)

    @mock.patch.dict(os.environ, {'VIBE_GH_LOGIN': 'expected'}, clear=True)
    @mock.patch.object(relay.subprocess, 'run')
    def test_invalid_token_or_identity_never_publishes(self, run):
        for replies in ([result('', 'secret', 1)], [result('')],
                        [result('dummy-token'), result('wrong')],
                        [result('dummy-token'), result('', code=1)]):
            with self.subTest(replies=replies):
                run.reset_mock()
                run.side_effect = replies
                with self.assertRaises(SystemExit) as ex:
                    relay.publish_pr('branch', 'title', 'body')
                self.assertNotIn('dummy-token', str(ex.exception))
                self.assertLessEqual(run.call_count, 2)

    @mock.patch.dict(os.environ, {'VIBE_GH_LOGIN': 'expected'}, clear=True)
    @mock.patch.object(relay.subprocess, 'run')
    def test_push_failure_does_not_create_pr_or_leak_output(self, run):
        run.side_effect = [result('dummy-token'), result('expected'), result('', 'dummy-token', 1)]
        with self.assertRaises(SystemExit) as ex:
            relay.publish_pr('branch', 'title', 'body')
        self.assertIn('push failed', str(ex.exception))
        self.assertNotIn('dummy-token', str(ex.exception))
        self.assertEqual(run.call_count, 3)

    @mock.patch.dict(os.environ, {'VIBE_GH_LOGIN': 'expected'}, clear=True)
    @mock.patch.object(relay.subprocess, 'run')
    def test_failure_after_push_is_explicit_and_never_leaks_output(self, run):
        run.side_effect = [result('dummy-token'), result('expected'), result(), result('', 'dummy-token', 1)]
        with self.assertRaises(SystemExit) as ex:
            relay.publish_pr('branch', 'title', 'body')
        self.assertIn('after push', str(ex.exception))
        self.assertNotIn('dummy-token', str(ex.exception))


@mock.patch.object(relay, 'git', new=mock.Mock(return_value=result('base0\n')))
class CiGuards(unittest.TestCase):
    """The CI's own guards replayed before a push: all of them on a head to push, a few on a grain of a batch."""

    BLOCKED = '[fast-lane] 2 garde(s) evalue(s), au moins un bloquant en echec\n'
    WAIVERS = "check-run 'No local-path waiver bodies' -> failure (x)\n"

    @mock.patch.object(relay.subprocess, 'run')
    def test_whole_lane_is_one_run_without_selector(self, run):
        run.return_value = result("[x] check-run 'a guard' -> success\n")
        fl, failed = relay.ci_guards()
        self.assertEqual((fl.returncode, failed, run.call_count), (0, [], 1))
        self.assertNotIn('--only', run.call_args.args[0])
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index('--base-sha') + 1], 'base0')

    @mock.patch.object(relay.subprocess, 'run')
    def test_a_guard_that_needs_the_pr_does_not_hold_a_head_before_it(self, run):
        run.return_value = result(self.WAIVERS + self.BLOCKED, '', 1)
        fl, failed = relay.ci_guards()
        self.assertEqual((fl.returncode, failed), (0, []))

    @mock.patch.object(relay.subprocess, 'run')
    def test_another_failure_beside_it_still_holds_the_head(self, run):
        run.return_value = result(self.WAIVERS + "check-run 'math-render' -> failure (x)\n" + self.BLOCKED, '', 1)
        fl, failed = relay.ci_guards()
        self.assertEqual((fl.returncode, failed), (1, ['math-render']))

    @mock.patch.object(relay.subprocess, 'run')
    def test_a_lane_that_dies_after_it_is_a_failure(self, run):
        run.return_value = result(self.WAIVERS, 'Traceback', 1)
        self.assertEqual(relay.ci_guards()[0].returncode, 1)

    @mock.patch.object(relay.subprocess, 'run')
    def test_a_selection_runs_each_guard_and_keeps_every_failure(self, run):
        run.side_effect = [result("check-run 'g1' -> failure\n", 'e1', 1), result("check-run 'g2' -> success\n"),
                           result('', 'Traceback', -9)]
        fl, failed = relay.ci_guards(('g1', 'g2', 'g3'))
        self.assertEqual([c.args[0][-2:] for c in run.call_args_list], [['--only', n] for n in ('g1', 'g2', 'g3')])
        self.assertEqual(failed, ['g1'])
        self.assertNotEqual(fl.returncode, 0)
        self.assertIn('Traceback', fl.stderr)

    @mock.patch.object(relay.subprocess, 'run')
    def test_a_guard_that_dies_without_a_verdict_is_a_failure(self, run):
        run.side_effect = [result(), result('', 'killed', -9)]
        self.assertGreater(relay.ci_guards(('g1', 'g2'))[0].returncode, 0)


class Fetch(unittest.TestCase):
    """The clone is shared: another producer fetching at the same moment must not cost a grain."""
    LOCK = "error: cannot lock ref 'refs/remotes/origin/main': is at 9e81 but expected 8ad6\n"

    def fetch(self, *replies):
        with mock.patch.object(relay.subprocess, 'run', side_effect=replies) as run, \
                mock.patch.object(relay.time, 'sleep'):
            try:
                return relay.git('fetch', '-q', 'origin', 'main').returncode, run.call_count
            except SystemExit as ex:
                return str(ex), run.call_count

    def test_a_ref_locked_by_another_fetch_is_tried_again(self):
        self.assertEqual(self.fetch(result(code=1, stderr=self.LOCK), result()), (0, 2))

    def test_a_ref_that_stays_locked_stops_the_relay(self):
        said, calls = self.fetch(*[result(code=1, stderr=self.LOCK)] * 4)
        self.assertIn('cannot lock ref', said)
        self.assertEqual(calls, 4)

    def test_a_fetch_without_end_stops_the_relay(self):
        def run(args, **options):
            raise subprocess.TimeoutExpired(args, options['timeout'])
        with mock.patch.object(relay.subprocess, 'run', run), self.assertRaises(SystemExit) as ex:
            relay.git('fetch', '-q', 'origin', 'main')
        self.assertIn(f'no end after {relay.FETCH_TIMEOUT_S} s', str(ex.exception))

    def test_any_other_failure_stops_at_once(self):
        said, calls = self.fetch(result(code=128, stderr='fatal: unable to access'))
        self.assertIn('unable to access', said)
        self.assertEqual(calls, 1)


class TwinClaims(unittest.TestCase):
    @mock.patch.object(relay, 'git')
    @mock.patch.object(relay.subprocess, 'run')
    def test_temporary_claims_complete_unique_and_removed(self, run, git):
        git.return_value = result('A\tscripts/notebook_tools/twin_pairs.d/demo/0001-new.yaml\n')
        paths = []
        def invoke(cmd, **kwargs):
            if 'twin_open_claims.py' in cmd[3]:
                return result(json.dumps({'claims': [{'pr': 7}]}))
            path = cmd[cmd.index('--open-claims') + 1]
            paths.append(path)
            with open(path, encoding='utf-8') as f:
                self.assertEqual([x['pr'] for x in json.load(f)['claims']], [7, 0])
            return result('{"gate_fail": false, "gate_reasons": []}')
        run.side_effect = invoke
        self.assertFalse(relay.twin_ordinal_gate('base', 'head')['fail'])
        self.assertFalse(relay.twin_ordinal_gate('base', 'head')['fail'])
        self.assertEqual(len(set(paths)), 2)
        self.assertTrue(all(not os.path.exists(p) for p in paths))

    @mock.patch.object(relay, 'git')
    @mock.patch.object(relay.subprocess, 'run')
    def test_temporary_claims_removed_on_exception(self, run, git):
        git.return_value = result('')
        paths = []
        def invoke(cmd, **kwargs):
            if 'twin_open_claims.py' in cmd[3]:
                return result('{"claims": []}')
            paths.append(cmd[cmd.index('--open-claims') + 1])
            raise OSError('checker failed')
        run.side_effect = invoke
        with self.assertRaises(OSError):
            relay.twin_ordinal_gate('base', 'head')
        self.assertFalse(os.path.exists(paths[0]))


if __name__ == '__main__':
    unittest.main()
