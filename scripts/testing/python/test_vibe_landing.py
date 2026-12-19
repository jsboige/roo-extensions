#!/usr/bin/env python3
"""Unit tests for vibe_landing.py (roo-extensions #5541): every dispatched Vibe grain ends as a PR
or a recorded verdict.

Covers the parsers (payload, claim guard, relay output), the supersede rule, the git facts of a
grain worktree (real temporary repository), and the ledger flows with a fake runner: reconcile,
orphans, the WIP and per-grain gates, sub-series batching of #13410, the campaign refusal that
parks grains and clears on requalification, the lone-notebook wait, the gh identity stop and the
retry of a batch whose @open failed.
"""

import datetime as dt
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "vibe_landing",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scheduling", "vibe_landing.py"))
vl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vl)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
BASE = 'a' * 40


def payload_content(gid, issue, targets, base=BASE):
    lines = [f'[WAKE-VIBE] [WAKE-VIBE] {gid} (densite #{issue} | prose-counts #17636, 2 carnets)',
             f'baseSha:{base}', 'targetPath:', *[f'- {t}' for t in targets],
             f'worktree: D:/dev/CoursIA-vibe/{gid}', f'branch: wt/vibe-{gid}']
    return '\n'.join(lines)


class ParserTests(unittest.TestCase):
    def test_parse_payload_fields(self):
        p = vl.parse_payload(payload_content('g3-gametheory-17', '13410', ['A/x.ipynb', 'A/y.ipynb']))
        self.assertEqual(p['issue'], '13410')
        self.assertEqual(p['base'], BASE)
        self.assertEqual(p['worktree'], 'D:/dev/CoursIA-vibe/g3-gametheory-17')
        self.assertEqual(p['targets'], ['A/x.ipynb', 'A/y.ipynb'])

    def test_parse_payload_crlf_and_empty(self):
        p = vl.parse_payload(payload_content('g1-x', '17636', ['B/z.ipynb']).replace('\n', '\r\n'))
        self.assertEqual(p['targets'], ['B/z.ipynb'])
        self.assertEqual(vl.parse_payload('')['targets'], [])

    def test_family_of(self):
        self.assertEqual(vl.family_of('g3-gametheory-gametheory-17-multiagent-rl'), 'gametheory')
        self.assertEqual(vl.family_of('g12-genai-7'), 'genai')
        self.assertEqual(vl.family_of('odd'), 'misc')

    def test_classify_claim(self):
        self.assertEqual(vl.classify_claim(0, 'CLEAR', ''), ('ok', ''))
        v, r = vl.classify_claim(1, '[QUALIFICATION] #13410 carries candidate-delivered\nmore', '')
        self.assertEqual(v, 'campaign')
        self.assertTrue(r.startswith('[QUALIFICATION]'))
        v, r = vl.classify_claim(1, 'LOCKED (v2): the issue is resolved on main by a MERGED PR #32728\n', '')
        self.assertEqual(v, 'campaign')
        self.assertTrue(r.startswith('claim: LOCKED (v2)'))
        v, _ = vl.classify_claim(2, 'path collision with open PR #31000', '')
        self.assertEqual(v, 'grain')
        v, r = vl.classify_claim(1, '', 'Traceback: boom')
        self.assertEqual(v, 'instrument')
        self.assertIn('boom', r)

    def test_classify_relay(self):
        self.assertEqual(vl.classify_relay(0, 'x\nPR https://github.com/jsboige/CoursIA/pull/33001\n')[0], 'PR_OPEN')
        self.assertEqual(vl.classify_relay(0, 'SERIES: grain g1 committed abc on wt/vibe-relay-series-x (head abc)\n')[0],
                         'BATCHED')
        self.assertEqual(vl.classify_relay(0, 'nothing here')[:2], ('HELD', 'error'))
        held = '== per-file verdict\n  A/x.ipynb: held by open PR 31000 - skip\nNOTHING_TO_RELAY\n'
        self.assertEqual(vl.classify_relay(3, held)[:2], ('HELD', 'collision'))
        nothing = '== per-file verdict\n  A/x.ipynb: INVALID: [mojibake]\nNOTHING_TO_RELAY\n'
        self.assertEqual(vl.classify_relay(3, nothing)[:2], ('ABANDONED', 'nothing'))
        st, kind, why, _ = vl.classify_relay(4, 'SMALL-DIFF GATE (§A bis): 9 < 20 lines - hold\n')
        self.assertEqual((st, kind), ('HELD', 'gate'))
        self.assertEqual(vl.gate_kind(why), 'small-diff')
        self.assertEqual(vl.gate_kind('SERIES GATE FAIL: x'), 'ci')
        self.assertEqual(vl.classify_relay(1, 'Traceback\nSystemExit: dirty')[:2], ('HELD', 'error'))

    def test_supersede(self):
        grains = {'old': {'dispatched': '2026-12-18T10:00:00Z', 'files': ['A/x.ipynb']},
                  'new': {'dispatched': '2026-12-19T10:00:00Z', 'files': ['A/x.ipynb', 'A/y.ipynb']},
                  'part': {'dispatched': '2026-12-17T10:00:00Z', 'files': ['A/y.ipynb', 'A/z.ipynb']}}
        plan = vl.supersede(grains, ['old', 'new', 'part'])
        self.assertEqual(plan['old']['by'], 'new')
        self.assertIsNone(plan['new']['by'])
        self.assertEqual(plan['new']['taken'], [])
        self.assertIsNone(plan['part']['by'])
        self.assertEqual(plan['part']['taken'], ['A/y.ipynb'])
        self.assertEqual(plan['part']['owners'], ['new'])


@unittest.skipUnless(shutil.which('git'), 'git required')
class ReadTreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.wt = os.path.join(self.tmp, 'wt')
        os.makedirs(os.path.join(self.wt, 'A'))
        self.g('init', '-q')
        self.g('config', 'user.email', 't@example.invalid')
        self.g('config', 'user.name', 't')
        for name in ('x.ipynb', 'other.ipynb'):
            with open(os.path.join(self.wt, 'A', name), 'w') as fh:
                fh.write('base\n')
        self.g('add', '-A')
        self.g('commit', '-q', '-m', 'base')
        self.base = self.g('rev-parse', 'HEAD').strip()
        self.org = vl.Landing({'ledger': os.path.join(self.tmp, 'l.json')})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, *args):
        return subprocess.run(['git', '-C', self.wt, *args], capture_output=True, text=True, check=True).stdout

    def write(self, rel, text):
        with open(os.path.join(self.wt, rel), 'w') as fh:
            fh.write(text)

    def test_checkpoint_scoped_to_targets(self):
        self.write('A/x.ipynb', 'base\nreading\n')
        self.write('A/other.ipynb', 'base\nforeign\n')
        self.g('commit', '-q', '-am', 'checkpoint')
        f = self.org.read_tree(self.wt, self.base, ['A/x.ipynb'])
        self.assertEqual(f['committed'], ['A/x.ipynb'])
        self.assertEqual(f['dirty'], [])
        self.assertEqual(f['lines'], 1)
        self.assertTrue(f['commit_time'])

    def test_dirty_and_untouched(self):
        f = self.org.read_tree(self.wt, self.base, ['A/x.ipynb'])
        self.assertNotIn('committed', f)
        self.assertEqual(f['dirty'], [])
        self.write('A/x.ipynb', 'edited\n')
        f = self.org.read_tree(self.wt, self.base, ['A/x.ipynb'])
        self.assertEqual(f['dirty'], ['A/x.ipynb'])

    def test_renamed_target_admitted_by_basename(self):
        os.makedirs(os.path.join(self.wt, 'B'))
        self.g('mv', 'A/x.ipynb', 'B/x.ipynb')
        self.g('commit', '-q', '-m', 'move')
        self.write('B/x.ipynb', 'base\nreading\n')
        self.g('commit', '-q', '-am', 'checkpoint')
        f = self.org.read_tree(self.wt, self.base, ['A/x.ipynb'])
        self.assertIn('B/x.ipynb', f['committed'])

    def test_diverged(self):
        self.g('checkout', '-q', '--orphan', 'other')
        self.write('A/x.ipynb', 'unrelated\n')
        self.g('add', '-A')
        self.g('commit', '-q', '-m', 'unrelated')
        self.assertTrue(self.org.read_tree(self.wt, self.base, ['A/x.ipynb']).get('diverged'))

    def test_missing_worktree(self):
        self.assertEqual(self.org.read_tree(os.path.join(self.tmp, 'nope'), self.base, []), {'exists': False})


class FakeWorld:
    """Fake runner: claim guard, relay and gh answers, with a record of every call."""

    def __init__(self):
        self.calls = []
        self.claim = (0, 'CLEAR', '')
        self.login = 'jsboige'
        self.relay = {}          # grain -> (rc, out)
        self.open = {}           # label prefix -> (rc, out)
        self.pr_state = {}
        self.next_pr = 33000

    def __call__(self, cmd, cwd=None, timeout=None, env=None):
        self.calls.append(list(cmd))
        if cmd[0] == 'gh' and cmd[1:3] == ['api', 'user']:
            return 0, self.login + '\n', ''
        if cmd[0] == 'gh' and cmd[1:3] == ['pr', 'view']:
            return 0, json.dumps({'state': self.pr_state.get(int(cmd[3]), 'OPEN')}), ''
        if len(cmd) > 1 and cmd[1].endswith('check_lane_claim.py'):
            return self.claim
        if len(cmd) > 1 and cmd[1].endswith('vibe_relay.py'):
            args = cmd[2:]
            if args[0] == '@open':
                label = args[args.index('--series') + 1]
                for prefix, res in self.open.items():
                    if label.startswith(prefix):
                        return res[0], res[1], ''
                self.next_pr += 1
                return 0, f'series {label}\nPR https://github.com/jsboige/CoursIA/pull/{self.next_pr}\n', ''
            gid = args[0]
            if gid in self.relay:
                rc, out = self.relay[gid]
                return rc, out, ''
            if '--series' in args:
                label = args[args.index('--series') + 1]
                return 0, f'SERIES: grain {gid} committed 0123456789 on wt/vibe-relay-series-{label} (head 0123456)\n', ''
            self.next_pr += 1
            return 0, f'PR https://github.com/jsboige/CoursIA/pull/{self.next_pr}\n', ''
        return 0, '', ''

    def relays(self):
        return [c[2:] for c in self.calls if len(c) > 1 and c[1].endswith('vibe_relay.py')]


class LedgerFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pdir = os.path.join(self.tmp, 'payloads')
        os.makedirs(self.pdir)
        self.queue_path = os.path.join(self.tmp, 'queue.json')
        self.t = T0
        self.world = FakeWorld()
        self.facts = {}
        self.out = io.StringIO()
        self.queue = []
        self.org = vl.Landing({
            'ledger': os.path.join(self.tmp, 'ledger.json'),
            'cooldown': os.path.join(self.tmp, 'cooldown.json'),
            'queue': self.queue_path,
            'payload_dir': self.pdir,
            'lock_dir': os.path.join(self.tmp, 'locks'),
            'relay_state': os.path.join(self.tmp, 'relay'),
            'guard': os.path.join(self.tmp, 'guard'),
            'epoch': '2026-12-07T00:00:00Z',
        }, runner=self.world, now=lambda: self.t, pid_alive_fn=lambda pid: True, out=self.out, clock=lambda: 0.0)
        self.org.read_tree = lambda wt, base, targets: self.facts.get(wt, {'exists': False})
        self.org.refresh_guard = lambda: (True, '')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def dispatch(self, gid, issue, targets, at, head='h-' , lines=40, committed=True):
        content = payload_content(gid, issue, targets)
        with open(os.path.join(self.pdir, f'vibe-feeder-payload-{gid}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'timestamp': vl.iso(at), 'author': 'feeder', 'content': content}, fh)
        self.queue = [g for g in self.queue if g['id'] != gid] + [{'id': gid, 'issue': int(issue), 'payload': content}]
        with open(self.queue_path, 'w', encoding='utf-8') as fh:
            json.dump({'grains': self.queue}, fh)
        wt = f'D:/dev/CoursIA-vibe/{gid}'
        self.facts[wt] = {'exists': True, 'head': head + gid, 'dirty': [],
                          'committed': list(targets) if committed else [],
                          'commit_time': vl.iso(at + dt.timedelta(minutes=40)) if committed else None,
                          'lines': lines if committed else None}
        return wt

    def ledger(self):
        with open(os.path.join(self.tmp, 'ledger.json'), encoding='utf-8') as fh:
            return json.load(fh)

    def status(self):
        return self.org.cmd_status()

    # reconcile / orphans / gates
    def test_reconcile_states_and_orphans(self):
        self.dispatch('g1-casestudies-a', '13410', ['C/a.ipynb'], T0 - dt.timedelta(hours=1))
        self.dispatch('g2-casestudies-b', '13410', ['C/b.ipynb'], T0 - dt.timedelta(hours=5))
        self.dispatch('g3-genai-c', '13410', ['G/c.ipynb'], T0 - dt.timedelta(minutes=30), committed=False)
        self.dispatch('g4-genai-d', '13410', ['G/d.ipynb'], T0 - dt.timedelta(hours=4), committed=False)
        self.assertEqual(self.status(), 2)
        g = self.ledger()['grains']
        self.assertEqual(g['g1-casestudies-a']['state'], 'CHECKPOINT')
        self.assertEqual(g['g3-genai-c']['state'], 'RUNNING')
        self.assertEqual(g['g4-genai-d']['state'], 'NOOP')
        self.assertIn('ORPHANS: 1 grain(s)', self.out.getvalue())
        self.assertIn('g2-casestudies-b', self.out.getvalue().split('ORPHANS:')[1])
        self.assertEqual(self.org.cmd_gate_wip(2), 0)
        self.assertEqual(self.org.cmd_gate_wip(1), 4)

    def test_live_worker_is_running(self):
        wt = self.dispatch('g1-casestudies-a', '13410', ['C/a.ipynb'], T0 - dt.timedelta(hours=9))
        self.org.worker_live = lambda w: w == wt
        self.assertEqual(self.status(), 0)
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'RUNNING')

    def test_gate_grain_exit_codes(self):
        self.dispatch('g1-casestudies-a', '13410', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.assertEqual(self.org.cmd_gate_grain('g1-casestudies-a'), 5)      # unlanded prior work
        self.assertEqual(self.org.cmd_gate_grain('g9-unknown'), 1)            # not in the queue
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.world.claim = (1, '[QUALIFICATION] #13410 candidate-delivered: not qualified\n', '')
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 3)
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'campaign')
        # cached for QUAL_TTL_MIN: a cleared guard is not re-read before the window ends
        self.world.claim = (0, 'CLEAR', '')
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 3)
        self.t = T0 + dt.timedelta(minutes=vl.QUAL_TTL_MIN + 1)
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 0)

    def test_gate_grain_instrument_fails_closed(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.world.claim = (1, '', 'ModuleNotFoundError: x')
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 1)
        self.assertNotIn('13410', self.ledger().get('qualification', {}))

    def test_gate_grain_path_collision(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        answers = iter([(0, 'CLEAR', ''), (2, 'path collision with open PR #31000', '')])
        self.world.claim = None
        orig = self.world.__call__

        def runner(cmd, cwd=None, timeout=None, env=None):
            if len(cmd) > 1 and cmd[1].endswith('check_lane_claim.py'):
                return next(answers)
            return orig(cmd, cwd, timeout, env)
        self.org.run = runner
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 5)

    def test_verdict_and_redispatch_history(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.assertEqual(self.org.cmd_verdict('g1-casestudies-a', 'abandoned', 'duplicate of #33000'), 0)
        self.assertEqual(self.status(), 0)
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'ABANDONED')
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 + dt.timedelta(hours=1), head='h2-')
        self.t = T0 + dt.timedelta(hours=4)
        self.status()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual(e['state'], 'CHECKPOINT')
        self.assertEqual(e['history'][-1]['state'], 'ABANDONED')

    # land
    def test_land_series_batch_one_pr(self):
        for i, nb in enumerate(['a', 'b', 'c']):
            self.dispatch(f'g{i + 1}-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3 + i))
        self.assertEqual(self.org.cmd_land(), 0)
        relays = self.world.relays()
        self.assertEqual(len(relays), 4)
        label = relays[0][relays[0].index('--series') + 1]
        self.assertTrue(label.startswith('gametheory-'))
        for r in relays[:3]:
            self.assertIn('--allow-small', r)
            self.assertEqual(r[r.index('--series') + 1], label)
        self.assertEqual(relays[3][:3], ['@open', '--series', label])
        led = self.ledger()
        prs = {led['grains'][g]['pr']['number'] for g in led['grains']}
        self.assertEqual(len(prs), 1)
        self.assertTrue(all(e['state'] == 'PR_OPEN' for e in led['grains'].values()))
        self.assertEqual(led['batches'][label]['state'], 'PR_OPEN')
        self.assertEqual(self.status(), 0)

    def test_land_batches_split_by_family_and_size(self):
        for i in range(5):
            self.dispatch(f'g{i + 1}-genai-{i}', '13410', [f'G/{i}.ipynb'], T0 - dt.timedelta(hours=3 + i))
        self.dispatch('g9-rl-x', '13410', ['R/x.ipynb', 'R/y.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land(max_n=5)
        opens = [r for r in self.world.relays() if r[0] == '@open']
        labels = sorted(r[2] for r in opens)
        self.assertEqual(len(opens), 2)          # genai chunk of 4 + rl (2 notebooks); the 5th genai waits
        self.assertTrue(any(l.startswith('rl-') for l in labels))
        held = [g for g, e in self.ledger()['grains'].items() if e['state'] == 'HELD']
        self.assertEqual(len(held), 1)
        self.assertEqual(self.ledger()['grains'][held[0]]['verdict']['kind'], 'batch-wait')

    def test_land_lone_notebook_waits_then_lands(self):
        self.dispatch('g1-probas-a', '13410', ['P/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        e = self.ledger()['grains']['g1-probas-a']
        self.assertEqual((e['state'], e['verdict']['kind']), ('HELD', 'batch-wait'))
        self.assertEqual(self.world.relays(), [])
        self.assertEqual(self.status(), 0)       # a recorded wait is not an orphan
        self.assertEqual(self.org.cmd_gate_grain('g1-probas-a'), 5)
        self.t = T0 + dt.timedelta(hours=vl.BATCH_WAIT_H)
        self.org.cmd_land()
        self.assertEqual(self.ledger()['grains']['g1-probas-a']['state'], 'PR_OPEN')

    def test_land_non_series_one_pr_per_grain(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-casestudies-b', '17636', ['C/b.ipynb'], T0 - dt.timedelta(hours=4))
        self.org.cmd_land()
        relays = self.world.relays()
        self.assertEqual(len(relays), 2)
        self.assertTrue(all('--series' not in r for r in relays))
        self.assertEqual(len({e['pr']['number'] for e in self.ledger()['grains'].values()}), 2)

    def test_land_supersedes_older_generation(self):
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertEqual(g['g1-casestudies-old']['state'], 'ABANDONED')
        self.assertEqual(g['g1-casestudies-old']['verdict']['kind'], 'superseded')
        self.assertEqual(g['g2-casestudies-new']['state'], 'PR_OPEN')
        self.assertEqual([r[0] for r in self.world.relays()], ['g2-casestudies-new'])

    def test_land_partial_overlap_excludes_shared_file(self):
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb', 'C/b.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        old = [r for r in self.world.relays() if r[0] == 'g1-casestudies-old'][0]
        self.assertEqual(old[old.index('--exclude') + 1], 'C/a.ipynb')
        self.assertIn('g2-casestudies-new', old[old.index('--exclude-note') + 1])

    def test_land_campaign_refused_parks_then_clears(self):
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.claim = (1, '[QUALIFICATION] #13410 candidate-delivered\n', '')
        self.assertEqual(self.org.cmd_land(), 0)
        g = self.ledger()['grains']
        self.assertTrue(all(e['state'] == 'HELD' and e['verdict']['kind'] == 'campaign' for e in g.values()))
        self.assertEqual(self.world.relays(), [])
        self.assertEqual(self.status(), 0)       # parked on a recorded refusal: not an orphan
        self.world.claim = (0, 'CLEAR', '')
        self.t = T0 + dt.timedelta(minutes=vl.QUAL_TTL_MIN + 1)
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertTrue(all(e['state'] == 'PR_OPEN' for e in g.values()))

    def test_land_stops_on_wrong_gh_identity(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.login = 'someone-else'
        self.assertEqual(self.org.cmd_land(), 1)
        self.assertIn('LAND STOPPED', self.out.getvalue())
        self.assertEqual(self.world.relays(), [])

    def test_land_instrument_stops(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.claim = (1, '', 'boom')
        self.assertEqual(self.org.cmd_land(), 1)
        self.assertEqual(self.world.relays(), [])

    def test_land_gate_failure_recorded(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g1-casestudies-a'] = (4, 'FABRICATION GATE: numbers absent {x: 2}\n')
        self.org.cmd_land()
        v = self.ledger()['grains']['g1-casestudies-a']['verdict']
        self.assertEqual((v['kind'], v['gate']), ('gate', 'fabrication'))
        self.assertEqual(self.status(), 0)

    def test_land_open_failure_retried_after_delay(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.open['gametheory-'] = (4, 'SERIES GATE FAIL: wt/vibe-relay-series-x kept local\n')
        self.org.cmd_land()
        led = self.ledger()
        label = next(iter(led['batches']))
        self.assertEqual(led['batches'][label]['state'], 'HELD')
        self.assertTrue(all(e['state'] == 'HELD' and e['verdict']['kind'] == 'batch' for e in led['grains'].values()))
        self.world.open.clear()
        self.t = T0 + dt.timedelta(hours=1)
        self.org.cmd_land()
        self.assertEqual(self.ledger()['batches'][label]['state'], 'HELD')       # too early to retry
        self.t = T0 + dt.timedelta(hours=vl.COLLISION_RETRY_H + 0.1)
        self.org.cmd_land()
        led = self.ledger()
        self.assertEqual(led['batches'][label]['state'], 'PR_OPEN')
        self.assertTrue(all(e['state'] == 'PR_OPEN' for e in led['grains'].values()))
        grain_relays = [r for r in self.world.relays() if r[0] != '@open']
        self.assertEqual(len(grain_relays), 2)   # the grains were not relayed twice

    def test_land_respects_max_prs(self):
        for i in range(4):
            self.dispatch(f'g{i}-casestudies-{i}', '17636', [f'C/{i}.ipynb'], T0 - dt.timedelta(hours=3 + i))
        self.org.cmd_land(max_n=2)
        self.assertEqual(len(self.world.relays()), 2)

    def test_land_dry_run_mutates_nothing(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land(dry_run=True)
        self.assertEqual(self.world.relays(), [])
        self.assertIn('would relay #13410 batch gametheory-', self.out.getvalue())
        self.assertTrue(all(e['state'] == 'CHECKPOINT' for e in self.ledger()['grains'].values()))

    def test_merged_pr_settles_grain(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        num = self.ledger()['grains']['g1-casestudies-a']['pr']['number']
        self.world.pr_state[num] = 'MERGED'
        self.org.cmd_status(refresh_prs=True)
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'MERGED')


class DetachedLogTests(unittest.TestCase):
    """The feeder starts `land --log FILE` hidden and detached: the file is the only witness."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='vl-log-')
        self.log = os.path.join(self.tmp, 'logs', 'vibe-landing.log')
        self.real = vl.Landing

    def tearDown(self):
        vl.Landing = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, behaviour):
        class Fake:
            def __init__(self, cfg, out=None):
                self.out = out

            def cmd_land(self, *a):
                return behaviour(self.out)
        vl.Landing = Fake

    def read_log(self):
        with open(self.log, encoding='utf-8') as f:
            return f.read()

    def test_output_reaches_the_file(self):
        self.fake(lambda out: print('LAND: 1 PR(s) opened, 0 verdict(s) recorded', file=out) or 0)
        rc = vl.main(['land', '--log', self.log])
        self.assertEqual(rc, 0)
        text = self.read_log()
        self.assertRegex(text, r'--- \d{4}-\d{2}-\d{2}T\S+ land pid \d+')
        self.assertIn('LAND: 1 PR(s) opened', text)

    def test_crash_leaves_a_traceback_and_exit_1(self):
        def boom(out):
            raise ValueError('relay exploded')
        self.fake(boom)
        rc = vl.main(['land', '--log', self.log])
        self.assertEqual(rc, 1)
        text = self.read_log()
        self.assertIn('Traceback', text)
        self.assertIn('ValueError: relay exploded', text)

    def test_tee_survives_a_dead_stream(self):
        class Dead:
            def write(self, data):
                raise OSError('no console')

            def flush(self):
                raise OSError('no console')
        sink = io.StringIO()
        tee = vl._Tee(Dead(), sink)
        print('still written', file=tee)
        self.assertEqual(sink.getvalue(), 'still written\n')


if __name__ == '__main__':
    unittest.main()
