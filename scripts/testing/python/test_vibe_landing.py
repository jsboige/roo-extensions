#!/usr/bin/env python3
"""Unit tests for vibe_landing.py (roo-extensions #5541): every dispatched Vibe grain ends as a PR
or a recorded verdict.

Covers the parsers (payload, claim guard, relay output), the supersede rule, the git facts of a
grain worktree (real temporary repository), and the ledger flows with a fake runner: reconcile,
orphans, the WIP and per-grain gates, sub-series batching of #13410, the campaign refusal that
parks grains and clears on requalification, the lone-notebook wait, the §A bis batching of a family
holding a grain under 20 diff lines (estimated, or measured by the relay's SMALL-DIFF GATE), the gh
identity stop and the retry of a batch whose @open failed.

The claim guard is fed its own verdict lines (check_lane_claim.py / lane_claim_verdict.py): an exit
it does not explain is an instrument failure - never a pass (the issue-mode io/gh error was read as
'ok' before) - and a NOT_SCOPED campaign is decided by each grain's or batch's own paths.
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
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "vibe_landing",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scheduling", "vibe_landing.py"))
vl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vl)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
BASE = 'a' * 40


# check_lane_claim.py verdict lines, verbatim from lane_claim_verdict.py / check_lane_claim.py
BLOCKED_CLAIM = ('\nBLOCKED: another lane holds an active claim on #17636: myia-po-2024:CoursIA (@x).\n'
                 'Claimed scopes (marker-line excerpts -- #10395 Variante 2):\n  - myia-po-2024:CoursIA: md\n'
                 'Do not start -- pick another grain, post a scope-narrowing `[CLAIMED] paths: ...`, or wait for release.')
NOT_SCOPED = ('\nNOT_SCOPED: this call did not pass `--paths` so we cannot prove disjointness on #13410. '
              'The blockers below may not actually conflict with the files you intend to edit.')
OPEN_PR_COLLISION = ("\nBLOCKED: OPEN PR(s) of other lanes touch this call's `--paths` on #13410 -- no marker "
                     "was posted, so the claim record read CLEAR.\n\n  - #31000 lane=myia-po-2024:CoursIA "
                     "head=wt/x files=[G/e.ipynb] -- title")
GH_UNMEASURABLE = ('error: gh issue view 13410: GraphQL puis REST tous deux tombes (REST: gh: Not Found (HTTP 404)) '
                   '-- claim NON MESURABLE, ce n\'est pas un verdict libre')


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
        self.assertEqual(p['branch'], 'wt/vibe-g3-gametheory-17')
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
        v, r = vl.classify_claim(1, '', BLOCKED_CLAIM + '\nLOCKED (v2): the issue is resolved on main by a MERGED PR\n')
        self.assertEqual(v, 'campaign')
        self.assertTrue(r.startswith('claim: LOCKED (v2)'))
        v, r = vl.classify_claim(1, '', 'Traceback: boom')
        self.assertEqual(v, 'instrument')
        self.assertIn('boom', r)

    def test_classify_claim_guard_texts(self):
        """Every verdict of check_lane_claim.py, in the words it prints (lane_claim_verdict.py)."""
        cases = [
            # (rc, stderr, verdict without paths, verdict with paths)
            (1, BLOCKED_CLAIM, 'campaign', 'grain'),
            (1, '\nBLOCKED: plafond hebdomadaire atteint\n  #22500 EST l\'EPIC #22500', 'campaign', 'campaign'),
            (2, NOT_SCOPED, 'scoped', 'grain'),
            # issue mode measures the lane's own claim scope: an open PR on part of it (#17636, 19/12)
            (2, OPEN_PR_COLLISION, 'scoped', 'grain'),
            (2, GH_UNMEASURABLE, 'instrument', 'instrument'),
            (2, '\nIMPLICIT_UNMEASURED: la jambe IMPLICIT (#14300) a ete demandee', 'instrument', 'instrument'),
            (2, '', 'instrument', 'instrument'),
            # an open PR of another lane naming the campaign, on other files (#13410, 24/12)
            (3, '\nIMPLICIT: lane myia-po-2024:CoursIA a une PR ouverte (#31000, sur A/x.ipynb)', 'scoped', 'grain'),
        ]
        for rc, err, bare, scoped in cases:
            with self.subTest(rc=rc, err=err[:40]):
                self.assertEqual(vl.classify_claim(rc, '', err)[0], bare)
                self.assertEqual(vl.classify_claim(rc, '', err, with_paths=True)[0], scoped)

    def test_unmeasured_issue_is_never_ok(self):
        # regression: an exit 2 in issue mode is the guard's io/gh error; it was read as a path
        # collision, which qualify() turned into 'ok' - an unmeasured campaign passed the gate
        verdict, reason = vl.classify_claim(2, '', GH_UNMEASURABLE)
        self.assertEqual(verdict, 'instrument')
        self.assertIn('NON MESURABLE', reason)

    def test_classify_relay(self):
        self.assertEqual(vl.classify_relay(0, 'x\nPR https://github.com/jsboige/CoursIA/pull/33001\n')[0], 'PR_OPEN')
        self.assertEqual(vl.classify_relay(0, 'SERIES: grain g1 committed abc on wt/vibe-relay-series-x (head abc)\n')[0],
                         'BATCHED')
        self.assertEqual(vl.classify_relay(0, 'nothing here')[:2], ('HELD', 'error'))
        held = '== per-file verdict\n  A/x.ipynb: held by open PR 31000 - skip\nNOTHING_TO_RELAY\n'
        self.assertEqual(vl.classify_relay(3, held)[:2], ('HELD', 'collision'))
        # #5541, 22/12: nine finished grains were ABANDONED/nothing because main had moved their directory
        block = '== per-file verdict\n  A/x.ipynb: {}\nNOTHING_TO_RELAY\n'
        for lossy in ('INVALID: [mojibake]', 'deleted from origin/main (no rename recorded) - skip',
                      'origin/main moved and 3-way merge conflicts - skip', 'missing in grain worktree',
                      'pinned by rust_conformance s.yaml: cell count 3 -> 4 shifts the pins - skip'):
            self.assertEqual(vl.classify_relay(3, block.format(lossy))[:2], ('HELD', 'content'), lossy)
        for clean in ('unchanged by Vibe', 'superseded by the later generation g9', 'excluded by --exclude',
                      'every edited place already covered or changed on origin/main ({})',
                      'derived translation (_en) parked by #10332 - skip; densify the FR source'):
            self.assertEqual(vl.classify_relay(3, block.format(clean))[:2], ('ABANDONED', 'nothing'), clean)
        self.assertEqual(vl.classify_relay(3, 'no verdict block')[:2], ('HELD', 'content'))
        st, kind, why, _ = vl.classify_relay(4, 'SMALL-DIFF GATE (§A bis): 9 < 20 lines - hold\n')
        self.assertEqual((st, kind), ('HELD', 'gate'))
        self.assertEqual(vl.gate_kind(why), 'small-diff')
        self.assertEqual(vl.gate_kind('SERIES GATE FAIL: x'), 'ci')
        small = "SMALL-DIFF GATE (§A bis): 9 < 20 lines - hold | GATE FAIL (split readings or leaks): "
        self.assertEqual(vl.gate_kind(small + "['small-diff:9']"), 'small-diff')
        # a notebook gate refused it too: a batch would not save it
        self.assertEqual(vl.gate_kind(small + "['A/x.ipynb', 'small-diff:9']"), 'notebook')

    def test_per_file_keeps_the_verdict_not_the_steps_before_it(self):
        out = ('targets: [x]\n  noise: before the block\n== per-file verdict\n'
               '  A/x y.ipynb: moved on origin/main from B/x y.ipynb (0123456789)\n'
               "  A/x y.ipynb: origin/main moved: merged cell by cell ({'added': 2})\n"
               "  A/x y.ipynb: OK {'added_md': 2}\n"
               '  A/z.ipynb: held by open PR [7] - skip\n'
               'series branch wt/s at 0123456\n  A/late.ipynb: INVALID: after the block\n')
        self.assertEqual(vl.per_file(out), {'A/x y.ipynb': "OK {'added_md': 2}",
                                            'A/z.ipynb': 'held by open PR [7] - skip'})
        self.assertEqual(vl.lost_files(out), {'A/z.ipynb': 'held by open PR [7] - skip'})
        self.assertEqual(vl.per_file('no block'), {})

    def test_relay_lines_prefers_the_relay_measure_on_the_same_head(self):
        e = {'head': 'h1', 'lines': 40, 'measured': {'head': 'h1', 'lines': 6}}
        self.assertEqual(vl.relay_lines(e), 6)
        e['head'] = 'h2'                         # a new generation: the old measure no longer speaks
        self.assertEqual(vl.relay_lines(e), 40)
        held = {'head': 'h1', 'lines': 40, 'verdict': {'kind': 'gate', 'reason': 'SMALL-DIFF GATE (§A bis): 6 < 20 lines'}}
        self.assertEqual(vl.relay_lines(held), 6)
        self.assertTrue(vl.is_small({'lines': 19}))
        self.assertFalse(vl.is_small({'lines': 20}))
        self.assertFalse(vl.is_small({}))        # unknown size: the relay measures it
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

    def test_supersede_by_a_generation_already_landed(self):
        grains = {'old': {'dispatched': '2026-12-18T10:00:00Z', 'files': ['A/x.ipynb', 'A/y.ipynb']},
                  'pr': {'dispatched': '2026-12-19T10:00:00Z', 'files': ['A/x.ipynb', 'A/y.ipynb'],
                         'dropped': {'A/y.ipynb': 'INVALID: x'}},
                  'late': {'dispatched': '2026-12-20T10:00:00Z', 'files': ['A/x.ipynb']}}
        plan = vl.supersede(grains, ['old', 'late'], ['pr'])
        self.assertEqual(set(plan), {'old', 'late'})
        self.assertIsNone(plan['late']['by'])                    # newer than the PR: lands on top of it
        # the PR left A/y.ipynb out: the older grain still owns it
        self.assertEqual((plan['old']['by'], plan['old']['taken']), (None, ['A/x.ipynb']))
        grains['pr'].pop('dropped')
        plan = vl.supersede({g: grains[g] for g in ('old', 'pr')}, ['old'], ['pr'])
        self.assertEqual(plan['old']['by'], 'pr')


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

    def test_branch_facts_in_the_runtime_clone(self):
        # #5558: the worktree of a grain is gone, its branch stays in the runtime clone. What it holds
        # is measured against the recorded PR head and against origin/main (review on 72e568b0)
        org = vl.Landing({'ledger': os.path.join(self.tmp, 'l.json'), 'runtime': self.wt})
        self.g('checkout', '-q', '-b', 'wt/vibe-g1')
        heads = []
        for n in (1, 2):
            self.write('A/x.ipynb', f'base\nreading {n}\n')
            self.g('commit', '-q', '-am', f'checkpoint {n}')
            heads.append(self.g('rev-parse', 'HEAD').strip())
        self.g('checkout', '-q', '-b', 'wt/vibe-g2', self.base)
        self.write('A/x.ipynb', 'base\nreading 2\n')      # a squash of g1: same content, no shared commit
        self.g('commit', '-q', '-am', 'squash of g1')
        squash = self.g('rev-parse', 'HEAD').strip()
        self.g('checkout', '-q', '-b', 'wt/vibe-g3', self.base)
        self.write('A/x.ipynb', 'base\nreading 2\n')      # the target, as on the squash...
        self.write('A/y.md', 'outside the targets\n')     # ...plus a change main does not hold
        self.g('add', '-A')
        self.g('commit', '-q', '-m', 'target and non-target')
        stale = {'sha': self.base, 'fresh': False}
        f = org.branch_facts('wt/vibe-g1', self.base, heads[0] + '*', stale)
        self.assertEqual((f['tip'], f['past_base'], f['past_pr'], f['past_target']), (heads[1], 2, 1, 2))
        self.assertEqual((f['files'], f['differ'], f['same_content'], f['target_fresh']), (1, 1, False, False))
        self.assertEqual(org.branch_facts('wt/vibe-g1', self.base, target={'sha': heads[1]})['past_target'], 0)
        f = org.branch_facts('wt/vibe-g1', self.base, None, {'sha': squash, 'fresh': True})
        self.assertEqual((f['past_target'], f['same_content']), (2, True))
        self.assertNotIn('past_pr', f)
        # review on 0245fd9a: every file the branch changed is compared, not only its targets
        f = org.branch_facts('wt/vibe-g3', self.base, None, {'sha': squash})
        self.assertEqual((f['past_target'], f['files'], f['differ'], f['same_content']), (1, 2, 1, False))
        self.assertEqual(org.branch_facts('wt/vibe-g1', self.base, heads[1]),
                         {'tip': heads[1], 'past_base': 2, 'past_pr': 0})
        self.assertEqual(org.branch_facts('wt/vibe-g2', squash, target=stale), {'tip': squash, 'past_base': 0})
        self.assertIsNone(org.branch_facts('wt/vibe-absent', self.base))
        self.assertIsNone(org.branch_facts('wt/vibe-g1', None))
        gone = vl.Landing({'ledger': os.path.join(self.tmp, 'l.json'), 'runtime': os.path.join(self.tmp, 'nope')})
        self.assertIsNone(gone.branch_facts('wt/vibe-g1', self.base))

    def test_branch_facts_reads_quoted_non_ascii_paths(self):
        # review on 53a8de99: with core.quotePath=true, `diff --name-only` quotes a non-ASCII name;
        # passed back as a pathspec it matched nothing, so a branch holding a change main lacks
        # read as identical to main (a false GONE). Paths are read with -z and intersected here.
        org = vl.Landing({'ledger': os.path.join(self.tmp, 'l.json'), 'runtime': self.wt})
        self.g('config', 'core.quotePath', 'true')
        self.g('checkout', '-q', '-b', 'wt/vibe-main', self.base)
        self.write('A/x.ipynb', 'base\nreading 2\n')      # main holds the target...
        self.g('commit', '-q', '-am', 'squash on main')
        main = self.g('rev-parse', 'HEAD').strip()
        self.g('checkout', '-q', '-b', 'wt/vibe-q', self.base)
        self.write('A/x.ipynb', 'base\nreading 2\n')
        self.write('A/été.md', 'outside the targets\n')   # ...not this non-ASCII file
        self.g('add', '-A')
        self.g('commit', '-q', '-m', 'target and a non-ASCII file')
        f = org.branch_facts('wt/vibe-q', self.base, None, {'sha': main})
        self.assertEqual((f['past_target'], f['files'], f['differ'], f['same_content']), (1, 2, 1, False))

    def test_target_state_reads_origin_main_and_its_freshness(self):
        org = vl.Landing({'ledger': os.path.join(self.tmp, 'l.json'), 'runtime': self.wt})
        self.assertEqual(org.target_state(), {'sha': None, 'fresh': None})
        self.g('update-ref', 'refs/remotes/origin/main', self.base)
        self.assertEqual(org.target_state(), {'sha': self.base, 'fresh': None})      # no readable remote
        self.g('checkout', '-q', '-b', 'side')
        self.write('A/x.ipynb', 'side\n')
        self.g('commit', '-q', '-am', 'side')
        side = self.g('rev-parse', 'HEAD').strip()
        remote = os.path.join(self.tmp, 'remote.git')
        subprocess.run(['git', 'clone', '-q', '--bare', self.wt, remote], check=True, capture_output=True)
        subprocess.run(['git', '-C', remote, 'update-ref', 'refs/heads/main', self.base], check=True)
        self.g('remote', 'add', 'origin', remote)
        self.assertEqual(org.target_state(), {'sha': self.base, 'fresh': True})
        subprocess.run(['git', '-C', remote, 'update-ref', 'refs/heads/main', side], check=True)
        self.assertEqual(org.target_state(), {'sha': self.base, 'fresh': False})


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
        self.renamed = {}        # old path -> path on origin/main (the runtime clone's history)
        self.review = True       # the second reader answers

    def __call__(self, cmd, cwd=None, timeout=None, env=None):
        self.calls.append(list(cmd))
        if cmd[0] == 'git' and 'ls-tree' in cmd:
            return 0, '\0'.join(self.renamed.values()), ''
        if cmd[0] == 'git' and 'log' in cmd:
            return 0, 'c' * 40 if cmd[-1] in self.renamed else '', ''
        if cmd[0] == 'git' and 'show' in cmd:
            return 0, ''.join(f'R099\0{a}\0{b}\0' for a, b in self.renamed.items()), ''
        if cmd[0] == 'gh' and cmd[1:3] == ['api', 'user']:
            return 0, self.login + '\n', ''
        if cmd[0] == 'gh' and cmd[1:3] == ['pr', 'view']:
            return 0, json.dumps({'state': self.pr_state.get(int(cmd[3]), 'OPEN')}), ''
        if len(cmd) > 1 and cmd[1].endswith('check_lane_claim.py'):
            return self.claim
        if len(cmd) > 1 and cmd[1].endswith('vibe_review.py'):
            return self.write_reviews(cmd, env) if self.review else (1, '', 'connection refused')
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

    def write_reviews(self, cmd, env):
        with open(cmd[cmd.index('--ledger') + 1], encoding='utf-8') as fh:
            grains = json.load(fh)['grains']
        d = os.path.join(env['VIBE_RELAY_STATE'], 'review')
        os.makedirs(d, exist_ok=True)
        for gid in cmd[2:cmd.index('--ledger')]:
            with open(os.path.join(d, f'{gid}.json'), 'w', encoding='utf-8') as fh:
                json.dump({'grain': gid, 'head': grains[gid]['head'], 'model': 'm', 'at': 't', 'files': {}}, fh)
        return 0, '', ''

    def reviews(self):
        return [c[2:c.index('--ledger')] for c in self.calls if len(c) > 1 and c[1].endswith('vibe_review.py')]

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
            'claim_retry_s': 0,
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

    def branch_world(self, facts, target=None):
        """Stub the runtime clone (#5558): every branch answers `facts`; returns the record of asks."""
        asked = []
        self.org.target_state = lambda: target or {'sha': 'm' * 40, 'fresh': True}
        self.org.branch_facts = (lambda branch, base, pr_head, tgt:
                                 asked.append((branch, base, pr_head)) or dict(facts, tip='t' * 40))
        return asked

    def open_pr_on_current_head(self, gid, number=42, state='OPEN'):
        self.status()
        with self.org.ledger() as led:
            e = led['grains'][gid]
            e.update(state='PR_OPEN', pr={'number': number, 'state': state, 'head': e['head']})
            return e['head']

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

    def test_missing_worktree_with_a_live_branch_is_stranded_not_settled(self):
        # #5558: GONE was SETTLED for good, so a branch still holding the grain's commits never
        # reached a PR and left only a ledger line
        wt = self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        asked = self.branch_world({'past_base': 2, 'past_target': 2, 'target_fresh': True, 'files': 1,
                                   'differ': 1, 'same_content': False})
        del self.facts[wt]
        self.assertEqual(self.status(), 0)
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual(e['state'], 'STRANDED')
        self.assertEqual(e['branch'], 'wt/vibe-g1-casestudies-a')
        for part in ('holds 2 commit(s) past the payload base', '2 not reachable from origin/main;',
                     '1 of its 1 file(s) differ on origin/main', 'no PR recorded'):
            self.assertIn(part, e['note'])
        self.assertEqual(asked, [('wt/vibe-g1-casestudies-a', BASE, None)])
        self.assertIn('STRANDED: 1 stranded grain(s)', self.out.getvalue())
        self.assertIn('g1-casestudies-a (wt/vibe-g1-casestudies-a)', self.out.getvalue())
        self.status()      # re-read at every pass, never settled
        self.assertEqual(len(asked), 2)
        self.org.cmd_land()
        self.assertIn('LAND: 1 stranded grain(s)', self.out.getvalue())
        self.assertEqual(self.world.relays(), [])

    def test_missing_worktree_is_reread_and_comes_back(self):
        # #5558: a transient « worktree missing » does not settle the grain for good
        wt = self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=1))
        facts = self.facts.pop(wt)
        self.branch_world({'past_base': 0})
        self.status()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual((e['state'], e['note']), ('GONE', vl.WORKTREE_MISSING))
        self.assertNotIn('STRANDED:', self.out.getvalue())
        self.facts[wt] = facts
        self.status()
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'CHECKPOINT')

    def test_grain_without_payload_stays_settled(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=1))
        self.status()
        with self.org.ledger() as led:
            led['grains']['g1-casestudies-a'].update(state='GONE', note='no payload (base/worktree unknown)')
        self.org.read_tree = lambda *a: self.fail('a settled GONE grain was read again')
        self.status()
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'GONE')

    def test_missing_worktree_carried_by_its_open_pr_stays_pr_open(self):
        # review on 72e568b0: a grain in PR_OPEN whose worktree is gone was STRANDED « no PR »
        wt = self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        head = self.open_pr_on_current_head('g1-casestudies-a')
        asked = self.branch_world({'past_base': 1, 'past_pr': 0, 'past_target': 1, 'same_content': False,
                                   'files': 1})
        del self.facts[wt]
        self.status()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual((e['state'], e['pr']['number']), ('PR_OPEN', 42))
        self.assertIn('carried by PR #42', e['note'])
        self.assertEqual(asked[0][2], head)
        self.assertNotIn('STRANDED', self.out.getvalue())
        self.assertNotIn('no PR', self.out.getvalue())
        self.world.pr_state[42] = 'MERGED'
        self.org.cmd_status(refresh_prs=True)
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'MERGED')

    def test_branch_past_its_pr_head_is_stranded_and_names_the_pr(self):
        # review on 72e568b0: the branch may have advanced since the PR head, not all of it is covered
        wt = self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.open_pr_on_current_head('g1-casestudies-a')
        self.branch_world({'past_base': 3, 'past_pr': 1, 'past_target': 3, 'target_fresh': False,
                           'same_content': False, 'files': 1})
        del self.facts[wt]
        self.status()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual(e['state'], 'STRANDED')
        self.assertIn('PR #42 OPEN carries an older head, the branch is 1 commit(s) past it', e['note'])
        self.assertIn('3 not reachable from origin/main (origin/main stale: fetch the runtime clone)', e['note'])
        self.assertNotIn('no PR', self.out.getvalue())

    def test_refresh_prs_keeps_a_stranded_branch_past_its_merged_pr(self):
        # review on 4c2d498e: the recorded head is the worktree's last one; a PR merged on it does
        # not deliver the commits the branch holds past it, through the full refresh_prs pass
        for final in ('MERGED', 'CLOSED'):
            with self.subTest(final=final):
                gid = f'g1-casestudies-{final.lower()}'
                wt = self.dispatch(gid, '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
                self.open_pr_on_current_head(gid, number=43 if final == 'MERGED' else 44)
                self.branch_world({'past_base': 3, 'past_pr': 1, 'past_target': 3, 'target_fresh': True,
                                   'same_content': False, 'files': 1, 'differ': 1})
                del self.facts[wt]
                self.world.pr_state[43 if final == 'MERGED' else 44] = final
                self.org.cmd_status(refresh_prs=True)
                e = self.ledger()['grains'][gid]
                self.assertEqual((e['state'], e['pr']['state']), ('STRANDED', final))
                self.status()
                e = self.ledger()['grains'][gid]
                self.assertEqual(e['state'], 'STRANDED')
                self.assertIn(f'{final} carries an older head, the branch is 1 commit(s) past it', e['note'])

    def test_branch_whose_pr_closed_without_merge_is_measured_not_closed(self):
        # review on 4c2d498e: past_pr == 0 on a PR closed without merge delivers nothing
        for gid, bf, state, why in (
                ('g1-casestudies-a', {'past_base': 1, 'past_pr': 0, 'past_target': 1, 'target_fresh': True,
                                      'same_content': False, 'files': 1, 'differ': 1},
                 'STRANDED', 'PR #42 closed without merge carries the branch tip'),
                ('g2-casestudies-b', {'past_base': 1, 'past_pr': 0, 'past_target': 0},
                 'GONE', 'every commit is on origin/main')):
            with self.subTest(gid=gid):
                wt = self.dispatch(gid, '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
                self.open_pr_on_current_head(gid, state='CLOSED')
                self.branch_world(bf)
                del self.facts[wt]
                self.status()
                e = self.ledger()['grains'][gid]
                self.assertEqual(e['state'], state)
                self.assertIn(why, e['note'])

    def test_lost_worktree_pr_closed_by_refresh_is_remeasured_not_closed(self):
        # review on 4c2d498e: refresh_prs turned a lost grain carried by its PR into a terminal CLOSED
        wt = self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.open_pr_on_current_head('g1-casestudies-a')
        self.branch_world({'past_base': 1, 'past_pr': 0, 'past_target': 1, 'target_fresh': True,
                           'same_content': False, 'files': 1, 'differ': 1})
        del self.facts[wt]
        self.status()
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'PR_OPEN')
        self.world.pr_state[42] = 'CLOSED'
        self.org.cmd_status(refresh_prs=True)
        self.assertNotEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'CLOSED')
        self.status()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual(e['state'], 'STRANDED')
        self.assertIn('PR #42 closed without merge carries the branch tip', e['note'])

    def test_branch_delivered_on_main_is_settled_gone(self):
        # review on 72e568b0: base..branch is not what main misses — ancestry, then squash content
        for gid, bf, why in (('g1-casestudies-a', {'past_base': 16, 'past_target': 0}, 'every commit is on'),
                             ('g2-casestudies-b', {'past_base': 2, 'past_target': 2, 'same_content': True,
                                                   'files': 2}, 'its 2 file(s) are identical on')):
            with self.subTest(gid=gid):
                wt = self.dispatch(gid, '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
                asked = self.branch_world(bf)
                del self.facts[wt]
                self.status()
                e = self.ledger()['grains'][gid]
                self.assertEqual(e['state'], 'GONE')
                self.assertIn(why + ' origin/main', e['note'])
                self.assertNotIn('STRANDED:', self.out.getvalue())
                self.status()
                self.assertEqual(len([a for a in asked if a[0] == f'wt/vibe-{gid}']), 1)      # settled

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
        self.claim_answers((0, 'CLEAR', ''), (2, '', OPEN_PR_COLLISION))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 5)

    def claim_answers(self, *answers):
        """Script the guard: answers in order; the guard command lines land in self.claim_calls."""
        it = iter(answers)
        self.claim_calls = []
        orig = self.world.__call__

        def runner(cmd, cwd=None, timeout=None, env=None):
            if len(cmd) > 1 and cmd[1].endswith('check_lane_claim.py'):
                self.claim_calls.append(list(cmd))
                return next(it)
            return orig(cmd, cwd, timeout, env)
        self.org.run = runner

    def test_gate_unmeasured_issue_fails_closed(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.claim_answers((2, '', GH_UNMEASURABLE), (2, '', GH_UNMEASURABLE))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 1)
        self.assertEqual(len(self.claim_calls), 2)          # one retry, then the tick stops
        self.assertNotIn('13410', self.ledger().get('qualification', {}))
        self.assertIn('GATE INSTRUMENT', self.out.getvalue())

    def test_gate_unmeasured_once_is_retried(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.claim_answers((2, '', GH_UNMEASURABLE), (0, 'CLEAR', ''), (0, 'CLEAR', ''))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 0)
        self.assertEqual(len(self.claim_calls), 3)          # issue, its retry, the grain's paths
        self.assertIn('GATE RETRY #13410', self.out.getvalue())
        self.assertNotIn('GATE INSTRUMENT', self.out.getvalue())

    def test_gate_scoped_issue_decided_by_the_grain_paths(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.claim_answers((2, '', NOT_SCOPED), (0, 'CLEAR', ''))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 0)
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'scoped')
        self.assertEqual(self.claim_calls[1][-2:], ['--paths', 'G/e.ipynb'])
        # cached 'scoped': the next gate goes straight to the paths, which another lane now holds
        self.claim_answers((1, '', BLOCKED_CLAIM))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 5)
        self.assertEqual(len(self.claim_calls), 1)
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'scoped')   # not the whole campaign

    def test_gate_open_pr_on_the_claim_scope_is_decided_by_the_grain_paths(self):
        self.dispatch('g5-genai-e', '17636', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.claim_answers((2, '', OPEN_PR_COLLISION), (0, 'CLEAR', ''))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 0)
        self.assertEqual(self.ledger()['qualification']['17636']['verdict'], 'scoped')

    def test_gate_scoped_issue_without_targets_refuses_the_grain(self):
        self.dispatch('g5-genai-e', '13410', [], T0 - dt.timedelta(minutes=10), committed=False)
        self.claim_answers((2, '', NOT_SCOPED))
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 5)
        self.assertIn('no target path', self.out.getvalue())

    def test_gate_implicit_occupation_is_decided_by_the_grain_paths(self):
        self.dispatch('g5-genai-e', '13410', ['G/e.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        implicit = (3, '\nIMPLICIT: lane myia-po-2024:CoursIA a une PR ouverte (#31000)', '')
        self.claim_answers(implicit, (0, 'CLEAR', ''))     # the open PR is on other files
        self.assertEqual(self.org.cmd_gate_grain('g5-genai-e'), 0)
        self.assertEqual(self.claim_calls[1][-2:], ['--paths', 'G/e.ipynb'])
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'scoped')
        self.claim_answers(implicit)                        # cached 'scoped': the paths now cross that PR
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
        for i in range(vl.MAX_BATCH + 1):
            self.dispatch(f'g{i + 1}-genai-{i}', '13410', [f'G/{i}.ipynb'], T0 - dt.timedelta(hours=3 + i))
        self.dispatch('g19-rl-x', '13410', ['R/x.ipynb', 'R/y.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land(max_n=5)
        opens = [r for r in self.world.relays() if r[0] == '@open']
        labels = sorted(r[2] for r in opens)
        self.assertEqual(len(opens), 2)          # a full genai batch + rl (2 notebooks); the last genai waits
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

    def test_land_small_grain_rides_in_its_family_batch(self):
        # §A bis: a grain under 20 lines does not open a PR alone, its family lands as one batch
        self.dispatch('g1-genai-a', '17636', ['G/a/README.md'], T0 - dt.timedelta(hours=3), lines=6)
        self.dispatch('g2-genai-b', '17636', ['G/b/README.md'], T0 - dt.timedelta(hours=4), lines=40)
        self.dispatch('g3-rl-c', '17636', ['R/c/README.md'], T0 - dt.timedelta(hours=3), lines=40)
        self.org.cmd_land(max_n=5)
        relays = self.world.relays()
        genai = [r for r in relays if 'genai' in r[0]]
        self.assertEqual(len(genai), 2)
        label = genai[0][genai[0].index('--series') + 1]
        self.assertTrue(label.startswith('genai-'))
        self.assertTrue(all('--allow-small' in r and r[r.index('--series') + 1] == label for r in genai))
        opens = [r for r in relays if r[0] == '@open']
        self.assertEqual([r[2] for r in opens], [label])
        self.assertEqual(opens[0][opens[0].index('--issue') + 1], '17636')
        rl = [r for r in relays if r[0] == 'g3-rl-c'][0]
        self.assertNotIn('--series', rl)         # a family without a small grain: one PR per grain
        g = self.ledger()['grains']
        self.assertEqual(g['g1-genai-a']['pr']['number'], g['g2-genai-b']['pr']['number'])
        self.assertNotEqual(g['g3-rl-c']['pr']['number'], g['g1-genai-a']['pr']['number'])

    def test_land_lone_small_grain_waits_for_a_sibling(self):
        self.dispatch('g1-genai-a', '17636', ['G/a/README.md'], T0 - dt.timedelta(hours=30), lines=6)
        self.org.cmd_land()
        e = self.ledger()['grains']['g1-genai-a']
        self.assertEqual((e['state'], e['verdict']['kind']), ('HELD', 'batch-wait'))
        self.assertIn('§A bis', e['verdict']['reason'])
        self.assertEqual(self.world.relays(), [])     # never relayed alone, even past BATCH_WAIT_H
        self.assertEqual(self.status(), 0)            # a recorded wait is not an orphan
        self.t = T0 + dt.timedelta(hours=1)
        self.dispatch('g2-genai-b', '17636', ['G/b/README.md'], T0 - dt.timedelta(hours=1), lines=30)
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertEqual({g['g1-genai-a']['state'], g['g2-genai-b']['state']}, {'PR_OPEN'})
        self.assertEqual(len([r for r in self.world.relays() if r[0] == '@open']), 1)

    def test_land_relay_small_diff_refusal_rejoins_a_batch(self):
        # the ledger estimated 40 lines; the relay measured 6 once its held targets were dropped
        self.dispatch('g1-genai-a', '17636', ['G/a/README.md'], T0 - dt.timedelta(hours=3), lines=40)
        self.world.relay['g1-genai-a'] = (4, "\n== relayed diff: 6 lines\nSMALL-DIFF GATE (§A bis): 6 < 20 lines - hold "
                                              "the grain for its series batch\n\nGATE FAIL (split readings or leaks): "
                                              "['small-diff:6']\n")
        self.org.cmd_land()
        e = self.ledger()['grains']['g1-genai-a']
        self.assertEqual((e['state'], e['verdict']['kind'], e['verdict']['gate']), ('HELD', 'gate', 'small-diff'))
        self.assertEqual(e['measured'], {'head': 'h-g1-genai-a', 'lines': 6})
        del self.world.relay['g1-genai-a']
        self.dispatch('g2-genai-b', '17636', ['G/b/README.md'], T0 - dt.timedelta(hours=2), lines=40)
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertTrue(all(g[x]['state'] == 'PR_OPEN' for x in ('g1-genai-a', 'g2-genai-b')))
        again = [r for r in self.world.relays() if r[0] == 'g1-genai-a'][-1]
        self.assertIn('--series', again)

    def test_land_series_batch_under_small_diff_waits(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=30), lines=5)
        self.org.cmd_land()
        self.assertEqual(self.world.relays(), [])
        self.assertTrue(all(e['verdict']['kind'] == 'batch-wait' for e in self.ledger()['grains'].values()))

    def test_land_supersedes_older_generation(self):
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertEqual((g['g1-casestudies-old']['state'], g['g1-casestudies-old']['verdict']['kind']), ('HELD', 'covered'))
        self.assertEqual(g['g2-casestudies-new']['state'], 'PR_OPEN')
        self.assertEqual([r[0] for r in self.world.relays()], ['g2-casestudies-new'])
        self.world.pr_state[g['g2-casestudies-new']['pr']['number']] = 'MERGED'
        self.org.cmd_land()
        old = self.ledger()['grains']['g1-casestudies-old']
        self.assertEqual((old['state'], old['verdict']['kind']), ('ABANDONED', 'superseded'))

    def test_older_generation_comes_back_when_the_later_pr_is_closed(self):
        # review of #5621: abandoned on an open PR, the older paid grain never came back
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        self.world.pr_state[self.ledger()['grains']['g2-casestudies-new']['pr']['number']] = 'CLOSED'
        self.org.cmd_land()
        self.assertEqual([r[0] for r in self.world.relays()], ['g2-casestudies-new', 'g1-casestudies-old'])
        self.assertEqual(self.ledger()['grains']['g1-casestudies-old']['state'], 'PR_OPEN')

    def test_land_partial_overlap_excludes_shared_file(self):
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb', 'C/b.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        old = [r for r in self.world.relays() if r[0] == 'g1-casestudies-old'][0]
        self.assertEqual(old[old.index('--exclude') + 1], 'C/a.ipynb')
        self.assertIn('g2-casestudies-new', old[old.index('--exclude-note') + 1])
        self.assertEqual(self.org.to_repair(self.ledger()), {})
        self.world.pr_state[self.ledger()['grains']['g2-casestudies-new']['pr']['number']] = 'CLOSED'
        self.org.cmd_land()
        self.assertIn('a.ipynb: left to g2-casestudies-new, never merged',
                      self.org.to_repair(self.ledger())['g1-casestudies-old'])

    def test_land_compares_generations_at_their_current_path(self):
        # the older grain knew the notebook under the directory main has renamed since
        self.dispatch('g1-casestudies-old', '17636', ['Old/a.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['New/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.renamed = {'Old/a.ipynb': 'New/a.ipynb'}
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertEqual((g['g1-casestudies-old']['state'], g['g1-casestudies-old']['verdict']['kind']),
                         ('HELD', 'covered'))
        self.assertEqual([r[0] for r in self.world.relays()], ['g2-casestudies-new'])
        self.assertEqual(g['g1-casestudies-old']['files'], ['Old/a.ipynb'])      # the ledger keeps the grain's own path

    def test_land_supersedes_by_a_later_generation_already_in_a_pr(self):
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.org.cmd_land()
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=30))
        self.org.cmd_land()
        g = self.ledger()['grains']
        self.assertEqual((g['g2-casestudies-new']['state'], g['g1-casestudies-old']['state']), ('PR_OPEN', 'HELD'))
        self.assertEqual(self.status(), 0)       # a grain that waits behind an open PR is not an orphan
        self.assertEqual(len(self.world.relays()), 1)

    def test_content_refusal_is_named_until_reopened(self):
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g1-casestudies-a'] = (3, '== per-file verdict\n  C/a.ipynb: INVALID: [math]\nNOTHING_TO_RELAY\n')
        self.org.cmd_land()
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual((e['state'], e['verdict']['kind']), ('HELD', 'content'))
        self.assertIn('LAND: 1 grain(s) TO REPAIR', self.out.getvalue())
        self.t = T0 + dt.timedelta(days=3)          # no retry fixes a content refusal
        self.org.cmd_land()
        self.assertEqual(len(self.world.relays()), 1)
        self.assertEqual(self.status(), 0)
        self.assertIn('REPAIR: 1 grain(s) TO REPAIR', self.out.getvalue())
        self.assertIn('g1-casestudies-a: a.ipynb: INVALID: [math]', self.out.getvalue())
        self.assertEqual(self.org.cmd_verdict('g1-casestudies-a', 'reopen', ''), 1)      # a reason is required
        self.assertEqual(self.org.cmd_verdict('g1-casestudies-a', 'reopen', 'relay fixed'), 0)
        e = self.ledger()['grains']['g1-casestudies-a']
        self.assertEqual((e['state'], e.get('verdict'), e['attempts']), ('CHECKPOINT', None, 0))
        self.assertEqual((e['reopened']['state'], e['reopened']['was']['kind']), ('HELD', 'content'))
        del self.world.relay['g1-casestudies-a']
        self.org.cmd_land()
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'PR_OPEN')

    def test_reopen_an_abandoned_grain(self):
        # the nine grains the old relay settled as ABANDONED/nothing
        self.dispatch('g1-casestudies-a', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g1-casestudies-a'] = (3, '== per-file verdict\n  C/a.ipynb: unchanged by Vibe\nNOTHING_TO_RELAY\n')
        self.org.cmd_land()
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'ABANDONED')
        self.assertNotIn('TO REPAIR', self.out.getvalue())
        self.org.cmd_verdict('g1-casestudies-a', 'reopen', 'instrument defect')
        self.assertEqual(self.ledger()['grains']['g1-casestudies-a']['state'], 'CHECKPOINT')

    def test_numbers_checked_by_hand_pass_the_gate_on_that_head_only(self):
        gid = 'g1-casestudies-a'
        self.dispatch(gid, '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay[gid] = (4, "FABRICATION GATE: numbers absent from the notebook corpus in {'C/a.ipynb': 1}\n")
        self.org.cmd_land()
        self.org.cmd_verdict(gid, 'reopen', 'ln 2 = 0.693')
        self.org.cmd_land()
        self.org.cmd_verdict(gid, 'reopen', 'ln 2 = 0.693', numbers_checked=True)
        self.org.cmd_land()
        with self.org.ledger() as led:
            led['grains'][gid]['numbers_checked'] = 'another head'
        self.org.cmd_verdict(gid, 'reopen', 'the grain got a new commit')
        self.org.cmd_land()
        calls = [c for c in self.world.relays() if gid in c]
        self.assertEqual(['--allow-unseen-numbers' in c for c in calls], [False, False, True, False])

    def test_file_left_out_of_a_landed_grain_is_named(self):
        ok = "== per-file verdict\n  GT/a.ipynb: OK {}\n  GT/x.ipynb: INVALID: [math]\n  GT/y.ipynb: unchanged by Vibe\n\n"
        self.dispatch('g1-casestudies-a', '17636', ['GT/a.ipynb', 'GT/x.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g1-casestudies-a'] = (0, ok + 'PR https://github.com/jsboige/CoursIA/pull/9\n')
        for i in 'bc':
            self.dispatch(f'g2-gametheory-{i}', '13410', [f'GT/{i}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g2-gametheory-b'] = (0, ok + 'SERIES: grain b committed 0123456789 on wt/x (head 0123456)\n')
        self.org.cmd_land()
        g = self.ledger()['grains']
        for gid in ('g1-casestudies-a', 'g2-gametheory-b'):
            self.assertEqual((g[gid]['state'], g[gid]['dropped']), ('PR_OPEN', {'GT/x.ipynb': 'INVALID: [math]'}))
        self.assertNotIn('dropped', g['g2-gametheory-c'])
        self.assertIn('LAND: 2 grain(s) TO REPAIR', self.out.getvalue())
        self.assertIn('left out of its PR: x.ipynb: INVALID: [math]', self.out.getvalue())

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

    def claim_by(self, answer):
        """Script the guard by call: answer(paths or None) -> (rc, out, err)."""
        self.claim_calls = []
        orig = self.world.__call__

        def runner(cmd, cwd=None, timeout=None, env=None):
            if len(cmd) > 1 and cmd[1].endswith('check_lane_claim.py'):
                self.claim_calls.append(list(cmd))
                return answer(cmd[cmd.index('--paths') + 1:] if '--paths' in cmd else None)
            return orig(cmd, cwd, timeout, env)
        self.org.run = runner

    def test_land_unmeasured_issue_stops(self):
        # regression: the io/gh error of the guard (exit 2, issue mode) let the campaign land unmeasured
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.claim = (2, '', GH_UNMEASURABLE)
        self.assertEqual(self.org.cmd_land(), 1)
        self.assertEqual(self.world.relays(), [])
        self.assertNotIn('13410', self.ledger().get('qualification', {}))
        self.assertIn('not measurable', self.out.getvalue())

    def test_land_scoped_campaign_relays_a_clear_batch(self):
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        self.claim_by(lambda paths: (0, 'CLEAR', '') if paths else (2, '', NOT_SCOPED))
        self.assertEqual(self.org.cmd_land(), 0)
        self.assertEqual(self.claim_calls[-1][-3:], ['--paths', 'GT/a.ipynb', 'GT/b.ipynb'])
        self.assertTrue(all(e['state'] == 'PR_OPEN' for e in self.ledger()['grains'].values()))

    def test_land_scoped_campaign_holds_a_claimed_batch(self):
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        self.claim_by(lambda paths: (1, '', BLOCKED_CLAIM) if paths else (2, '', NOT_SCOPED))
        self.assertEqual(self.org.cmd_land(), 0)
        self.assertEqual(self.world.relays(), [])
        g = self.ledger()['grains']
        self.assertTrue(all((e['state'], e['verdict']['kind']) == ('HELD', 'collision') for e in g.values()))
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'scoped')   # the campaign stays open
        self.assertEqual(self.status(), 0)       # a recorded collision is not an orphan

    def test_land_one_occupied_file_holds_its_grain_not_the_batch(self):
        for nb in ('a', 'b', 'c'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        report = json.dumps({'open_pr_collisions': [{'number': 31000, 'files_intersecting': ['GT/a.ipynb']}]})

        def guard(paths):
            if not paths:
                return 2, '', NOT_SCOPED
            return (2, report, OPEN_PR_COLLISION) if 'GT/a.ipynb' in paths else (0, 'CLEAR', '')
        self.claim_by(guard)
        self.assertEqual(self.org.cmd_land(), 0)
        g = self.ledger()['grains']
        self.assertEqual((g['g1-gametheory-a']['state'], g['g1-gametheory-a']['verdict']['kind']), ('HELD', 'collision'))
        self.assertNotIn('HELD', {g['g1-gametheory-b']['state'], g['g1-gametheory-c']['state']})
        self.assertEqual(self.org.cmd_land(), 0)            # next pass: the two free grains are planned again
        g = self.ledger()['grains']
        self.assertEqual({g['g1-gametheory-b']['state'], g['g1-gametheory-c']['state']}, {'PR_OPEN'})
        self.assertEqual(g['g1-gametheory-a']['state'], 'HELD')

    def test_land_implicit_occupation_on_other_files_relays_the_batch(self):
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        implicit = (3, '\nIMPLICIT: lane myia-po-2024:CoursIA a une PR ouverte (#31000)', '')
        self.claim_by(lambda paths: (0, 'CLEAR', '') if paths else implicit)
        self.assertEqual(self.org.cmd_land(), 0)
        self.assertTrue(all(e['state'] == 'PR_OPEN' for e in self.ledger()['grains'].values()))

    def test_land_implicit_occupation_on_the_batch_files_holds_it(self):
        self.dispatch('g1-gametheory-a', '13410', ['GT/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g2-gametheory-b', '13410', ['GT/b.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.claim = (3, '\nIMPLICIT: lane myia-po-2024:CoursIA a une PR ouverte (#31000)', '')
        self.assertEqual(self.org.cmd_land(), 0)
        self.assertEqual(self.world.relays(), [])
        g = self.ledger()['grains']
        self.assertTrue(all((e['state'], e['verdict']['kind']) == ('HELD', 'collision') for e in g.values()))
        self.assertEqual(self.ledger()['qualification']['13410']['verdict'], 'scoped')   # the campaign stays open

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

    def test_land_opens_no_more_campaign_prs_than_the_day_allows(self):
        for fam in 'abc':
            self.dispatch(f'g1-{fam}{fam}-x', '13410', [f'{fam}/x.ipynb', f'{fam}/y.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g1-casestudies-z', '17636', ['C/z.ipynb'], T0 - dt.timedelta(hours=1))
        with mock.patch.object(vl, 'DAILY_PRS', ((None, 2),)):
            self.org.cmd_land(max_n=9)
            opens = [r for r in self.world.relays() if r[0] == '@open']
            self.assertEqual(len(opens), 2)
            led = self.ledger()['grains']
            self.assertEqual(led['g1-casestudies-z']['state'], 'PR_OPEN')      # the cap is the campaign's, not everyone's
            waiting = [g for g, e in led.items() if e['state'] == 'CHECKPOINT']
            self.assertEqual(len(waiting), 1)                                  # untouched: no relay, no verdict
            self.assertIn('already opened today', self.out.getvalue())
            self.org.cmd_land(max_n=9)
            self.assertEqual(len([r for r in self.world.relays() if r[0] == '@open']), 2)
            self.t = T0 + dt.timedelta(days=1)
            self.org.cmd_land(max_n=9)
        self.assertEqual(self.ledger()['grains'][waiting[0]]['state'], 'PR_OPEN')

    def test_a_batch_left_by_an_earlier_pass_waits_for_the_day_too(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.open['gametheory-'] = (4, 'SERIES GATE FAIL: wt/vibe-relay-series-x kept local\n')
        self.org.cmd_land()
        self.world.open.clear()
        self.t = T0 + dt.timedelta(hours=vl.COLLISION_RETRY_H + 0.1)
        with mock.patch.object(vl, 'DAILY_PRS', ((None, 0),)):
            self.org.cmd_land()
        self.assertEqual([b['state'] for b in self.ledger()['batches'].values()], ['HELD'])

    def gate(self, text):
        path = os.path.join(os.path.dirname(self.org.cfg['ledger']), vl.SERIES_GATE_FILE)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)

    def test_the_gate_opens_only_the_named_sub_series_and_no_more_than_its_day(self):
        for fam in ('probas', 'genai'):
            for nb in ('a', 'b'):
                self.dispatch(f'g1-{fam}-{nb}', '13410', [f'{fam}/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.gate(json.dumps({'13410': {'per_day': 2, 'families': ['probas']}}))
        self.org.cmd_land(max_n=9)
        states = {g: e['state'] for g, e in self.ledger()['grains'].items()}
        self.assertEqual({s for g, s in states.items() if 'probas' in g}, {'PR_OPEN'})
        self.assertEqual({s for g, s in states.items() if 'genai' in g}, {'CHECKPOINT'})   # not even relayed
        self.assertIn('sub-series genai is not open', self.out.getvalue())

    def test_a_gate_at_zero_or_unreadable_opens_nothing(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-probas-{nb}', '13410', [f'P/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        for text in (json.dumps({'13410': {'per_day': 0}}), '{not json'):
            self.gate(text)
            self.org.cmd_land(max_n=9)
            self.assertEqual(self.world.relays(), [])
        self.assertIn('series gate unreadable', self.out.getvalue())
        self.gate(json.dumps({'17636': {'per_day': 0}}))            # another campaign's entry limits nothing here
        self.org.cmd_land(max_n=9)
        self.assertEqual({e['state'] for e in self.ledger()['grains'].values()}, {'PR_OPEN'})

    def test_a_closed_sub_series_is_not_dispatched(self):
        rl, other = 'g2-ml-apprentissageparrenforcement-ppo', 'g3-ml-agentsdonnees-day2'
        for gid in ('g1-genai-a', rl, other):
            self.dispatch(gid, '13410', [f'{gid}.ipynb'], T0 - dt.timedelta(minutes=10), committed=False)
        self.gate(json.dumps({'13410': {'per_day': 0,
                                        'families': ['probas', 'ml-apprentissageparrenforcement']}}))
        self.assertEqual(self.org.cmd_gate_grain('g1-genai-a'), 5)
        self.assertEqual(self.org.cmd_gate_grain(other), 5)
        self.assertEqual(self.org.cmd_gate_grain(rl), 0)          # per_day 0 holds the PR, not the work
        self.assertIn('sub-series genai is not open', self.out.getvalue())

    def test_a_closed_sub_series_does_not_fill_the_wip_limit(self):
        # 2026-12-25: 54 of 58 orphans were grains of sub-series the coordinator had closed
        self.dispatch('g1-genai-a', '13410', ['G/a.ipynb'], T0 - dt.timedelta(hours=5))
        self.dispatch('g2-probas-b', '13410', ['P/b.ipynb'], T0 - dt.timedelta(hours=5))
        self.gate(json.dumps({'13410': {'per_day': 0, 'families': ['probas']}}))
        self.assertEqual(self.org.cmd_gate_wip(2), 0)
        self.assertEqual(self.org.cmd_gate_wip(1), 4)           # the open one still counts
        self.assertIn('1 more wait on a closed sub-series', self.out.getvalue())

    def test_a_named_sub_series_opens_without_the_rest_of_its_family(self):
        rl, other = 'g1-ml-apprentissageparrenforcement', 'g2-ml-agentsdonnees'
        for gid in (rl, other):
            for nb in ('a', 'b'):
                self.dispatch(f'{gid}-{nb}', '13410', [f'{gid}/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.gate(json.dumps({'13410': {'per_day': 2, 'families': ['ml-apprentissageparrenforcement']}}))
        self.org.cmd_land(max_n=9)
        states = {g: e['state'] for g, e in self.ledger()['grains'].items()}
        self.assertEqual({s for g, s in states.items() if g.startswith(rl)}, {'PR_OPEN'})
        self.assertEqual({s for g, s in states.items() if g.startswith(other)}, {'CHECKPOINT'})

    def test_a_dry_run_names_the_batch_the_gate_holds(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.open['gametheory-'] = (4, 'SERIES GATE FAIL: wt/vibe-relay-series-x kept local\n')
        self.org.cmd_land()
        self.t = T0 + dt.timedelta(hours=vl.COLLISION_RETRY_H + 0.1)
        self.gate(json.dumps({'13410': {'families': ['probas']}}))
        self.org.cmd_land(dry_run=True)
        self.assertIn(': waits, sub-series gametheory is not open', self.out.getvalue())
        self.assertNotIn('would open', self.out.getvalue())

    def test_daily_cap_follows_the_coordinator_dates(self):
        self.assertEqual(vl.daily_cap(vl.parse_ts('2026-12-22T10:00:00Z')), 6)
        self.assertEqual(vl.daily_cap(vl.parse_ts('2026-12-25T23:00:00Z')), 10)

    def test_a_campaign_grain_is_read_a_second_time_before_its_batch(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g1-casestudies-z', '17636', ['C/z.ipynb'], T0 - dt.timedelta(hours=1))
        self.org.cmd_land()
        self.assertEqual(self.world.reviews(), [['g1-gametheory-a', 'g1-gametheory-b']])   # the campaign's only
        order = [c[1].rsplit(os.sep, 1)[-1].rsplit('/', 1)[-1] for c in self.world.calls if len(c) > 1]
        self.assertLess(order.index('vibe_review.py'), order.index('vibe_relay.py'))

    def test_a_grain_nobody_could_read_again_waits_untouched(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.review = False
        self.org.cmd_land()
        self.assertEqual(self.world.relays(), [])
        self.assertEqual({e['state'] for e in self.ledger()['grains'].values()}, {'CHECKPOINT'})
        self.assertIn('no second reading', self.out.getvalue())

    def record_review(self, gid, **fields):
        d = os.path.join(self.tmp, 'relay', 'review')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f'{gid}.json'), 'w', encoding='utf-8') as fh:
            json.dump({'head': f'h-{gid}', 'files': {}, 'attempts': 1, **fields}, fh)

    def test_a_grain_without_a_usable_reading_ends_up_named(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.review = False
        self.record_review('g1-gametheory-a')
        self.record_review('g1-gametheory-b', open={'GT/b.ipynb': 'answer not usable twice'}, attempts=vl.ERROR_MAX_ATTEMPTS - 1)
        self.org.cmd_land()
        self.assertEqual(self.ledger()['grains']['g1-gametheory-b']['state'], 'CHECKPOINT')
        self.record_review('g1-gametheory-b', open={'GT/b.ipynb': 'answer not usable twice'}, attempts=vl.ERROR_MAX_ATTEMPTS)
        self.org.cmd_land()
        b = self.ledger()['grains']['g1-gametheory-b']
        self.assertEqual((b['state'], b['verdict']['kind']), ('HELD', 'content'))
        self.assertIn('answer not usable twice', self.org.to_repair(self.ledger())['g1-gametheory-b'])

    def test_a_campaign_grain_with_uncommitted_edits_waits_for_its_commit(self):
        wt = [self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
              for nb in ('a', 'b', 'c')][1]
        self.facts[wt]['dirty'] = ['GT/b.ipynb']
        self.org.cmd_land()
        self.assertEqual(self.world.reviews(), [['g1-gametheory-a', 'g1-gametheory-c']])
        self.assertEqual([r[0] for r in self.world.relays()], ['g1-gametheory-a', 'g1-gametheory-c', '@open'])
        led = self.ledger()
        self.assertEqual((led['grains']['g1-gametheory-b']['state'], led['grains']['g1-gametheory-b']['verdict']['kind']),
                         ('HELD', 'content'))
        self.assertIn('uncommitted edits', self.org.to_repair(led)['g1-gametheory-b'])
        self.facts[wt].update(dirty=[], head='committed')               # its new head is read, then relayed
        self.t = T0 + dt.timedelta(hours=vl.BATCH_WAIT_H)
        self.org.cmd_land()
        self.assertEqual(self.world.reviews()[1:], [['g1-gametheory-b']])
        self.assertEqual([r[0] for r in self.world.relays()][3:], ['g1-gametheory-b', '@open'])

    def test_only_the_reviewed_campaign_asks_the_relay_for_a_review(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.dispatch('g1-casestudies-z', '17636', ['C/z.ipynb'], T0 - dt.timedelta(hours=1))
        self.org.cmd_land()
        self.assertEqual({r[0]: '--reviewed' in r for r in self.world.relays()},
                         {'g1-gametheory-a': True, 'g1-gametheory-b': True, '@open': False, 'g1-casestudies-z': False})

    def test_a_batch_the_reading_leaves_with_one_notebook_waits(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.review = False
        self.record_review('g1-gametheory-a')
        self.org.cmd_land()
        self.assertEqual(self.world.relays(), [])
        self.assertEqual({e['state'] for e in self.ledger()['grains'].values()}, {'CHECKPOINT'})
        self.t = T0 + dt.timedelta(hours=vl.BATCH_WAIT_H)          # a lone notebook lands alone after its wait
        self.org.cmd_land()
        self.assertEqual([r[0] for r in self.world.relays()], ['g1-gametheory-a', '@open'])

    def test_a_file_left_to_a_later_grain_with_nothing_to_land_is_named(self):
        self.dispatch('g1-casestudies-old', '17636', ['C/a.ipynb', 'C/b.ipynb'], T0 - dt.timedelta(hours=30))
        self.dispatch('g2-casestudies-new', '17636', ['C/a.ipynb'], T0 - dt.timedelta(hours=3))
        self.world.relay['g2-casestudies-new'] = (3, '== per-file verdict\n  C/a.ipynb: unchanged by Vibe\n\nNOTHING_TO_RELAY\n')
        self.org.cmd_land()
        led = self.ledger()
        self.assertEqual(led['grains']['g2-casestudies-new']['state'], 'ABANDONED')
        self.assertIn('a.ipynb: left to g2-casestudies-new', self.org.to_repair(led)['g1-casestudies-old'])

    def test_a_review_of_an_older_head_is_not_a_review(self):
        for nb in ('a', 'b'):
            self.dispatch(f'g1-gametheory-{nb}', '13410', [f'GT/{nb}.ipynb'], T0 - dt.timedelta(hours=3))
        d = os.path.join(self.tmp, 'relay', 'review')
        os.makedirs(d)
        for nb, head in (('a', 'h-g1-gametheory-a'), ('b', 'before-its-last-commit')):
            with open(os.path.join(d, f'g1-gametheory-{nb}.json'), 'w', encoding='utf-8') as fh:
                json.dump({'head': head, 'files': {}}, fh)
        self.org.cmd_land()
        self.assertEqual(self.world.reviews(), [['g1-gametheory-b']])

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

    def test_the_wip_gate_leaves_room_for_the_daily_pr_cap(self):
        asked = []

        class Fake:
            def __init__(self, cfg, out=None):
                pass

            def cmd_gate_wip(self, limit):
                asked.append(limit)
                return 0
        vl.Landing = Fake
        self.assertEqual(vl.main(['gate', '--wip']), 0)
        self.assertEqual(vl.main(['gate', '--wip', '--wip-limit', '2']), 0)
        self.assertEqual(asked, [vl.WIP_LIMIT, 2])
        # a day of dispatch at one grain an hour must not close the gate while PRs wait for their slot
        self.assertGreater(vl.WIP_LIMIT, 2 * 24)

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


class FileLockTests(unittest.TestCase):
    """The lock file is shared by the feeder guard, the landing pass and a hand call: on Windows a
    waiter and a holder meet on it (seen 25/12: a refused create stopped a feeder tick)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='vl-lock-')
        self.path = os.path.join(self.tmp, 'guard')
        self.organ = vl.Landing({'ledger': os.path.join(self.tmp, 'ledger.json')}, out=io.StringIO())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_refused_create_is_contention_not_a_failure(self):
        real_open, calls = os.open, []

        def flaky(path, flags, *a, **kw):
            if path.endswith('.lock') and not calls:
                calls.append(path)
                raise PermissionError(13, 'Permission denied', path)
            return real_open(path, flags, *a, **kw)

        with mock.patch.object(vl.os, 'open', flaky), mock.patch.object(vl.time, 'sleep', lambda s: None):
            with self.organ._file_lock(self.path, wait_s=5):
                self.assertTrue(os.path.exists(self.path + '.lock'))
        self.assertEqual(len(calls), 1)
        self.assertFalse(os.path.exists(self.path + '.lock'))

    def test_a_create_refused_past_the_delay_names_the_refusal(self):
        def refused(path, flags, *a, **kw):
            raise PermissionError(13, 'Permission denied', path)

        with mock.patch.object(vl.os, 'open', refused), mock.patch.object(vl.time, 'sleep', lambda s: None):
            with self.assertRaises(RuntimeError) as ctx:
                with self.organ._file_lock(self.path, wait_s=-1):
                    self.fail('the lock was never taken')
        self.assertIn('refused', str(ctx.exception))
        self.assertIn('Permission denied', str(ctx.exception))

    def test_release_outlasts_a_removal_refused_while_a_waiter_reads(self):
        real_remove, refusals = os.remove, []

        def busy(path, *a, **kw):
            if path.endswith('.lock') and len(refusals) < 3:
                refusals.append(path)
                raise PermissionError(13, 'sharing violation', path)
            return real_remove(path, *a, **kw)

        with mock.patch.object(vl.os, 'remove', busy), mock.patch.object(vl.time, 'sleep', lambda s: None):
            with self.organ._file_lock(self.path, wait_s=5):
                pass
        self.assertEqual(len(refusals), 3)
        self.assertFalse(os.path.exists(self.path + '.lock'), 'a lock left to a live pid stalls every other process')


if __name__ == '__main__':
    unittest.main()
