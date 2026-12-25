"""The relay's per-file pass on real git trees: origin/main moved or enriched a notebook since the grain (#5541).

The pass runs through main() in dry-run mode; the CoursIA tools that follow it are not in the fixture, so the
first of them stops the run once the per-file verdict is printed."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCHED = os.path.join(HERE, '..', '..', 'scheduling')


def load(name):
    spec = importlib.util.spec_from_file_location(f'{name}_moved', os.path.join(SCHED, f'{name}.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


relay, landing = load('vibe_relay'), load('vibe_landing')
OLD, NEW = 'MyIA.AI.Notebooks/IC/Crypto/C-01.ipynb', 'MyIA.AI.Notebooks/IC/02-Crypto/C-01.ipynb'
TWIN_OLD, TWIN_NEW = OLD.replace('C-01', 'C-01-CSharp'), NEW.replace('C-01', 'C-01-CSharp')
README = 'MyIA.AI.Notebooks/IC/README.md'
REG = 'scripts/notebook_tools/twin_pairs.d/c-01.yaml'
PIN = 'scripts/notebook_tools/rust_conformance.d/other.yaml'


def cell(kind, text, cid):
    c = {'cell_type': kind, 'id': cid, 'metadata': {}, 'source': text.splitlines(keepends=True)}
    return {**c, 'execution_count': 1, 'outputs': []} if kind == 'code' else c


def notebook(*extra):
    """Four code cells; `extra` = (after which one, text) readings."""
    cells = [cell('markdown', '# Title\n\n' + 'Some long enough introduction. ' * 20, 'top')]
    for i in range(1, 5):
        cells.append(cell('code', f'x{i} = {i}\nprint(x{i})', f'code{i}'))
        cells += [cell('markdown', text, f'md{i}{n}{len(text)}') for n, (at, text) in enumerate(extra) if at == i]
    return json.dumps({'cells': cells, 'metadata': {}, 'nbformat': 4, 'nbformat_minor': 5},
                      indent=1, ensure_ascii=False) + '\n'


class Stop(Exception):
    pass


@unittest.skipUnless(shutil.which('git'), 'git required')
class GitFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.origin, self.relay_wt, self.grain = (os.path.join(self.tmp, n) for n in ('origin', 'relay', 'grain'))
        os.makedirs(self.origin)
        self.g(self.origin, 'init', '-q', '-b', 'main')
        for path, text in ((OLD, notebook()), (TWIN_OLD, notebook().replace('Title', 'Titre')), (README, 'a\nb\nc\n'),
                           (REG, f'pair: c-01\nmembers:\n  python: {OLD}\n  csharp: {TWIN_OLD}\n'),
                           (PIN, '  rust: MyIA.AI.Notebooks/X/other.ipynb\n')):
            self.write(self.origin, path, text)
        self.base = self.commit(self.origin, 'base')
        for wt in (self.relay_wt, self.grain):
            self.g(self.tmp, 'clone', '-q', '-c', 'core.autocrlf=false', self.origin, wt)
        self.held = {}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, cwd, *args):
        r = subprocess.run(['git', '-C', cwd, '-c', 'user.email=t@example.invalid', '-c', 'user.name=t',
                            '-c', 'core.autocrlf=false', *args], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def write(self, wt, rel, text):
        path = os.path.join(wt, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    def commit(self, wt, msg):
        self.g(wt, 'add', '-A')
        self.g(wt, 'commit', '-q', '-m', msg)
        return self.g(wt, 'rev-parse', 'HEAD').strip()

    def runner(self, real):
        # main() binds RELAY as run()'s default cwd at import: route it to the fixture
        def run(args, cwd=None, **kw):
            return real(args, cwd=self.relay_wt if cwd in (None, 'D:/dev/CoursIA-vibe/_relay') else cwd, **kw)
        return run


class PerFilePass(GitFixture):
    def move_directory(self):
        os.makedirs(os.path.join(self.origin, os.path.dirname(os.path.dirname(NEW))), exist_ok=True)
        self.g(self.origin, 'mv', os.path.dirname(OLD), os.path.dirname(NEW))
        with open(os.path.join(self.origin, REG), encoding='utf-8') as fh:
            reg = fh.read()
        self.write(self.origin, REG, reg.replace('/Crypto/', '/02-Crypto/'))

    def run_relay(self, *targets, args=()):
        """main() in dry-run -> (per-file verdicts, {path: relayed cell sources}, raw output)."""
        payload = os.path.join(self.tmp, 'payload.json')
        block = ''.join(f'- {t}\n' for t in targets)
        with open(payload, 'w', encoding='utf-8') as fh:
            json.dump({'content': f'baseSha: {self.base}\nworktree: {self.grain}\ntargetPath:\n{block}\n'}, fh)
        keep, out = {}, io.StringIO()

        def stop(path):
            raise Stop

        real_validate = relay.validate

        def validate(main_b, new_b):
            probs, info = real_validate(main_b, new_b)
            keep['nb'] = [''.join(c['source']) for c in json.loads(info.get('bytes', new_b))['cells']]
            return probs, info
        relay._PINNED = relay._TWINS = None
        with mock.patch.object(relay, 'RELAY', self.relay_wt), \
                mock.patch.object(relay, 'STATE', os.path.join(self.tmp, 'state')), \
                mock.patch.object(relay, 'run', self.runner(relay.run)), \
                mock.patch.object(relay, 'open_pr_files', lambda: self.held), \
                mock.patch.object(relay, 'density', stop), mock.patch.object(relay, 'validate', validate), \
                mock.patch.object(sys, 'argv', ['vibe_relay.py', 'g1-x', '--payload-file', payload, *args]), \
                contextlib.redirect_stdout(out):
            try:
                self.rc = relay.main()
            except Stop:
                self.rc = 'relayed'
        return landing.per_file(out.getvalue()), keep.get('nb'), out.getvalue()

    def test_moved_notebook_is_relayed_at_its_current_path(self):
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        self.move_directory()
        sha = self.commit(self.origin, 'move the directory')
        verdicts, cells, out = self.run_relay(OLD)
        self.assertEqual(self.rc, 'relayed')
        self.assertEqual(list(verdicts), [NEW])
        self.assertTrue(verdicts[NEW].startswith('OK '), verdicts)
        self.assertIn(f'{NEW}: moved on origin/main from {OLD} ({sha[:10]})', out)
        self.assertIn('Reading of x2.', cells)
        self.assertEqual(landing.lost_files(out), {})

    def second_reading(self, head, path, *verdicts):
        """Record a review of the grain: (text of the reading, verdict, corrected text)."""
        with open(os.path.join(self.grain, path), encoding='utf-8') as fh:
            ids = {''.join(c['source']): c['id'] for c in json.load(fh)['cells']}
        d = os.path.join(self.tmp, 'state', 'review')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'g1-x.json'), 'w', encoding='utf-8') as fh:
            json.dump({'head': head, 'model': 'm', 'at': 't', 'files': {
                path: {ids[t]: {'verdict': v, 'text': new} for t, v, new in verdicts}}}, fh)

    def test_second_reading_corrects_and_leaves_out(self):
        self.write(self.grain, OLD, notebook((2, 'False on x2.'), (3, 'Filler on x3.'), (4, 'Good on x4.')))
        head = self.commit(self.grain, 'grain')
        self.second_reading(head, OLD, ('False on x2.', 'corriger', 'True on x2.'), ('Filler on x3.', 'retirer', None),
                            ('Good on x4.', 'ok', None))
        verdicts, cells, _ = self.run_relay(OLD)
        self.assertEqual(self.rc, 'relayed')
        self.assertEqual([c for c in cells if ' on x' in c], ['True on x2.', 'Good on x4.'])
        self.assertIn("'review': {'read': 3, 'corrected': 1, 'refused': 1, 'unread': 0}", verdicts[OLD])

    def test_nothing_left_after_the_second_reading_is_not_a_loss(self):
        self.write(self.grain, OLD, notebook((3, 'Filler on x3.')))
        self.second_reading(self.commit(self.grain, 'grain'), OLD, ('Filler on x3.', 'retirer', None))
        _, _, out = self.run_relay(OLD)
        self.assertEqual(self.rc, 3)
        self.assertEqual(landing.classify_relay(3, out)[:2], ('ABANDONED', 'nothing'))

    def test_a_review_of_another_head_changes_nothing(self):
        self.write(self.grain, OLD, notebook((3, 'Filler on x3.')))
        self.commit(self.grain, 'grain')
        self.second_reading('0' * 40, OLD, ('Filler on x3.', 'retirer', None))
        _, cells, _ = self.run_relay(OLD)
        self.assertIn('Filler on x3.', cells)

    def test_a_rename_after_the_second_reading_keeps_its_verdicts(self):
        # second review of #5621: the refused reading went out, and nothing said so
        self.write(self.grain, OLD, notebook((3, 'Filler on x3.'), (4, 'Good on x4.')))
        head = self.commit(self.grain, 'grain')
        self.second_reading(head, OLD, ('Filler on x3.', 'retirer', None), ('Good on x4.', 'ok', None))
        self.move_directory()
        self.commit(self.origin, 'move the directory')
        verdicts, cells, _ = self.run_relay(OLD)
        self.assertEqual([c for c in cells if ' on x' in c], ['Good on x4.'])
        self.assertIn("'refused': 1", verdicts[NEW])

    def test_a_notebook_the_review_does_not_hold_is_not_relayed(self):
        self.write(self.grain, OLD, notebook((4, 'Good on x4.')))
        self.second_reading(self.commit(self.grain, 'grain'), OLD)
        path = os.path.join(self.tmp, 'state', 'review', 'g1-x.json')
        with open(path, encoding='utf-8') as fh:
            rec = json.load(fh)
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({**rec, 'files': {}, 'skipped': {OLD: 'not readable'}}, fh)
        verdicts, _, out = self.run_relay(OLD)
        self.assertIn('without a second reading (not readable)', verdicts[OLD])
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_a_notebook_edited_after_its_review_is_not_relayed(self):
        # review of 6af706ca: the reader reads the commit, the relay took the file
        self.write(self.grain, OLD, notebook((4, 'Good on x4.')))
        self.second_reading(self.commit(self.grain, 'grain'), OLD, ('Good on x4.', 'ok', None))
        self.assertEqual(self.run_relay(OLD, args=('--reviewed',))[1][-1], 'Good on x4.')
        self.write(self.grain, OLD, notebook((3, 'Nobody read this.'), (4, 'Good on x4.')))
        for args in ((), ('--reviewed',)):
            with self.subTest(args=args):
                verdicts, cells, out = self.run_relay(OLD, args=args)
                self.assertIsNone(cells)
                self.assertIn('edited since the commit', verdicts[OLD])
                self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))
        self.commit(self.grain, 'the edit, committed: a new head, with no review of its own')
        verdicts, cells, out = self.run_relay(OLD, args=('--reviewed',))
        self.assertIn('without a second reading (no review of this head)', verdicts[OLD])
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_line_endings_are_not_an_edit(self):
        def rewrite(newline):
            with open(os.path.join(self.grain, OLD), 'w', encoding='utf-8', newline=newline) as fh:
                fh.write(notebook((4, 'Good on x4.')))
        for committed, on_disk in (('\n', '\r\n'), ('\r\n', '\r\n')):
            with self.subTest(committed=committed, on_disk=on_disk):
                rewrite(committed)
                self.second_reading(self.commit(self.grain, 'grain'), OLD, ('Good on x4.', 'ok', None))
                rewrite(on_disk)
                self.assertTrue(self.run_relay(OLD, args=('--reviewed',))[0][OLD].startswith('OK '))

    def test_a_grain_outside_a_reviewed_campaign_still_lands_its_uncommitted_work(self):
        self.write(self.grain, OLD, notebook((4, 'Good on x4.')))
        _, cells, _ = self.run_relay(OLD)
        self.assertIn('Good on x4.', cells)

    def test_a_reading_without_a_place_is_not_lost_when_the_rest_is_refused(self):
        self.write(self.grain, OLD, notebook((2, 'Paid A.'), (2, 'Paid reading B.'), (4, 'Filler on x4.')))
        head = self.commit(self.grain, 'grain')
        self.write(self.origin, OLD, notebook((2, 'Short.')))
        self.commit(self.origin, 'another PR')
        self.second_reading(head, OLD, ('Filler on x4.', 'retirer', None))
        _, _, out = self.run_relay(OLD)
        self.assertEqual(list(landing.lost_files(out)), [OLD])
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_pr_body_names_the_second_reading(self):
        line = relay.review_line([{'review': {'read': 4, 'corrected': 1, 'refused': 0, 'unread': 0}}, {'review': None},
                                  {'review': {'read': 2, 'corrected': 0, 'refused': 1, 'unread': 1}}])
        self.assertIn('6 relue(s), 1 corrigée(s), 1 écartée(s), 1 non relue(s).', line[0])
        self.assertEqual(relay.review_line([{'review': None}]), [])

    def test_pr_body_counts_every_changed_file(self):
        nb, twin = 'a/n.ipynb', 'scripts/notebook_tools/twin_pairs.d/pair/0001-x.yaml'
        self.assertEqual(relay.perimeter_line([nb], [nb]), '1 fichier(s), chacun traité en entier une seule fois.')
        self.assertEqual(relay.perimeter_line([nb], [nb, twin]),
                         '2 fichier(s) : 1 traités en entier une seule fois et 1 attestation(s) de parité jumelle.')
        self.assertTrue(relay.perimeter_line([nb], [nb, twin, 'README.md']).endswith('et 2 autre(s).'))

    def test_shared_place_keeps_the_other_readings(self):
        self.write(self.grain, OLD, notebook((2, 'Grain on x2.'), (4, 'Grain on x4.')))
        self.commit(self.grain, 'grain')
        self.write(self.origin, OLD, notebook((2, 'Main on x2.')))
        self.commit(self.origin, 'another PR')
        verdicts, cells, _ = self.run_relay(OLD)
        self.assertEqual(self.rc, 'relayed')
        self.assertIn("'left_to_main': 1", verdicts[OLD])
        self.assertIn('Main on x2.', cells)
        self.assertIn('Grain on x4.', cells)
        self.assertNotIn('Grain on x2.', cells)

    def test_moved_and_enriched_notebook_merges_against_its_old_base(self):
        self.write(self.grain, OLD, notebook((2, 'Grain on x2.'), (4, 'Grain on x4.')))
        self.commit(self.grain, 'grain')
        self.move_directory()
        self.commit(self.origin, 'move the directory')
        self.write(self.origin, NEW, notebook((2, 'Main on x2.')))
        self.commit(self.origin, 'another PR')
        verdicts, cells, _ = self.run_relay(OLD)
        self.assertIn("'left_to_main': 1", verdicts[NEW])
        self.assertEqual([c for c in cells if ' on x' in c], ['Main on x2.', 'Grain on x4.'])

    def test_every_place_covered_loses_nothing(self):
        self.write(self.grain, OLD, notebook((2, 'Grain on x2.')))
        self.commit(self.grain, 'grain')
        self.write(self.origin, OLD, notebook((2, 'Main on x2.')))
        self.commit(self.origin, 'another PR')
        verdicts, _, out = self.run_relay(OLD)
        self.assertEqual(self.rc, 3)
        self.assertTrue(verdicts[OLD].startswith(relay.COVERED))
        self.assertEqual(landing.classify_relay(3, out)[:2], ('ABANDONED', 'nothing'))

    def test_reading_without_a_place_on_main_is_kept_for_repair(self):
        self.write(self.grain, OLD, notebook((2, 'Paid A.'), (2, 'Paid reading B.')))
        self.commit(self.grain, 'grain')
        self.write(self.origin, OLD, notebook((2, 'Short.')))
        self.commit(self.origin, 'another PR')
        verdicts, _, out = self.run_relay(OLD)
        self.assertTrue(verdicts[OLD].startswith('1 reading(s) without a place'), verdicts)
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_reading_without_a_place_is_named_when_the_rest_lands(self):
        self.write(self.grain, OLD, notebook((2, 'Paid A.'), (2, 'Paid reading B.'), (4, 'Grain on x4.')))
        self.commit(self.grain, 'grain')
        self.write(self.origin, OLD, notebook((2, 'Short.')))
        self.commit(self.origin, 'another PR')
        verdicts, cells, out = self.run_relay(OLD)
        self.assertEqual(self.rc, 'relayed')
        self.assertIn('Grain on x4.', cells)
        self.assertIn("'unplaced': 1", verdicts[OLD])
        self.assertEqual(list(landing.lost_files(out)), [OLD])

    def test_deleted_notebook_is_named_and_kept_for_repair(self):
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        self.g(self.origin, 'rm', '-q', OLD)
        self.commit(self.origin, 'delete')
        verdicts, _, out = self.run_relay(OLD)
        self.assertEqual(verdicts, {OLD: 'deleted from origin/main (no rename recorded) - skip'})
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_holds_and_exclusions_use_the_current_path(self):
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        self.move_directory()
        self.commit(self.origin, 'move the directory')
        self.held = {NEW: [7]}
        self.assertIn('held by open PR [7]', self.run_relay(OLD)[0][NEW])
        self.held = {TWIN_NEW: [8]}                # the pair is registered under its new paths on main
        self.assertIn('twin pair held by open PR [8]', self.run_relay(OLD)[0][NEW])
        self.held = {}
        for named in (OLD, NEW):
            verdicts, _, out = self.run_relay(OLD, args=('--exclude', named, '--exclude-note', 'superseded by g9'))
            self.assertEqual((self.rc, verdicts), (3, {NEW: 'superseded by g9'}))
            self.assertEqual(landing.classify_relay(3, out)[:2], ('ABANDONED', 'nothing'))

    def test_a_registry_filed_by_family_locks_the_same_pairs(self):
        # CoursIA#32023 leaves three pairs at the root: the flat reading found those and went on without the others
        rust, reg = OLD.replace('C-01', 'C-01-Rust'), relay.TWIN_REGISTRY
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        self.g(self.origin, 'rm', '-q', REG)
        self.write(self.origin, f'{reg}/_schema.yaml', '  family: doc\n  python: doc.ipynb\n')
        self.write(self.origin, f'{reg}/left.yaml', '  family: X\n  python: x.ipynb\n  csharp: y.ipynb\n')
        self.write(self.origin, f'{reg}/IC/Crypto/c-01.yaml',
                   f'- name: "C 01"\n  family: IC/Crypto\n  python: {OLD}\n  csharp: {TWIN_OLD}\n  rust: {rust}\n')
        attestation = f'{reg}/IC/Crypto/c-01/0001-2026-11-24-myia-x.yaml'
        self.write(self.origin, attestation, f'  family: attestation\n  python: {README}\n')
        self.commit(self.origin, 'file the registry by family')
        for other in (TWIN_OLD, rust, attestation.replace('0001', '0002'), f'{reg}/c-01/0002-2026-12-22-myia-x.yaml'):
            with self.subTest(other=other):
                self.held = {other: [8]}
                self.assertIn('twin pair held by open PR [8]', self.run_relay(OLD)[0][OLD])
        self.held = {f'{reg}/IC/Crypto/c-02/0001-2026-12-22-myia-x.yaml': [9], 'x.ipynb': [9]}
        self.assertTrue(self.run_relay(OLD)[0][OLD].startswith('OK '))
        self.assertEqual(sorted(relay.twin_pairs()), ['c-01', 'left'])
        self.assertEqual(relay.twin_families({rust: None, README: None}), ['IC/Crypto'])

    def test_a_layout_migration_holds_no_pair_through_the_registry(self):
        # CoursIA#32023 moves every pair: its registry files held every twin notebook for 11 days
        reg = relay.TWIN_REGISTRY
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        moved = {f'{reg}/p-{i}/0001-2026-12-22-myia-x.yaml': [8] for i in range(relay.MIGRATION_PAIRS)}
        moved[f'{reg}/c-01/0002-2026-12-22-myia-x.yaml'] = [8, 9]
        self.held = moved
        self.assertIn('twin pair held by open PR [9]', self.run_relay(OLD)[0][OLD])
        self.held = {**moved, f'{reg}/c-01/0002-2026-12-22-myia-x.yaml': [8]}
        self.assertTrue(self.run_relay(OLD)[0][OLD].startswith('OK '))
        self.held = {**moved, f'{reg}/c-01/0002-2026-12-22-myia-x.yaml': [8], TWIN_OLD: [8]}
        self.assertIn('twin pair held by open PR [8]', self.run_relay(OLD)[0][OLD])
        self.held = {f: nums for f, nums in moved.items() if '/p-0/' not in f}     # one pair fewer: not a migration
        self.assertIn('twin pair held by open PR [8, 9]', self.run_relay(OLD)[0][OLD])

    def test_two_targets_become_one_file(self):
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.write(self.grain, NEW, notebook((3, 'Reading of x3.')))
        self.commit(self.grain, 'grain')
        self.move_directory()
        self.commit(self.origin, 'move the directory')
        for targets, named in (((OLD, NEW), NEW), ((NEW, OLD), OLD)):
            _, cells, out = self.run_relay(*targets)
            self.assertEqual(self.rc, 'relayed')         # one of the two goes, the other one is not silent
            self.assertIn(named, landing.lost_files(out))
            self.assertIn('two targets of the grain are now the same file', landing.lost_files(out)[named])

    def test_text_target_still_merges_by_line(self):
        self.write(self.grain, README, 'a\nb\nc\nd\ne\nf\ngrain\n')
        self.commit(self.grain, 'grain')
        self.write(self.origin, README, 'main\na\nb\nc\n')
        self.commit(self.origin, 'other edit')
        verdicts, _, out = self.run_relay(README)
        self.assertIn('3-way merged cleanly', out)
        self.assertTrue(verdicts[README].startswith('OK '))
        self.write(self.origin, README, 'main\na\nb\nc\nmain too\n')
        self.commit(self.origin, 'conflicting edit')
        verdicts, _, out = self.run_relay(README)
        self.assertIn('3-way merge conflicts', verdicts[README])
        self.assertEqual(landing.classify_relay(self.rc, out)[:2], ('HELD', 'content'))

    def test_unreadable_twin_registry_stops_the_relay(self):
        self.write(self.grain, OLD, notebook((2, 'Reading of x2.')))
        self.commit(self.grain, 'grain')
        self.g(self.origin, 'rm', '-q', REG)
        self.commit(self.origin, 'no registry')
        with self.assertRaises(SystemExit) as ex:
            self.run_relay(OLD)
        self.assertIn('fail-closed', str(ex.exception))


class OpenPrFiles(GitFixture):
    """`gh pr list --json files` stops at 100 files per PR: a longer PR is read from git (#5541)."""
    PR, SMALL = 7, 8

    def setUp(self):
        super().setUp()
        self.g(self.origin, 'checkout', '-q', '-b', 'big')
        for i in range(120):
            self.write(self.origin, f'docs/f{i:03}.md', f'{i}\n')
        self.g(self.origin, 'mv', OLD, OLD.replace('C-01', 'C-02'))
        self.head = self.commit(self.origin, 'big')
        self.g(self.origin, 'update-ref', f'refs/pull/{self.PR}/head', self.head)
        self.g(self.origin, 'checkout', '-q', 'main')
        self.write(self.origin, 'docs/later.md', 'main moved on\n')
        self.commit(self.origin, 'later')
        self.g(self.relay_wt, 'fetch', '-q', 'origin')
        self.listed = 100
        self.state = os.path.join(self.tmp, 'state')

    def read(self):
        """open_pr_files() with gh answering `listed` files for the long PR -> {path: [PR numbers]}."""
        listed = [{'path': f'docs/f{i:03}.md'} for i in range(self.listed)]
        prs = json.dumps([{'number': self.PR, 'headRefOid': self.head, 'files': listed},
                          {'number': self.SMALL, 'headRefOid': 'b' * 40,
                           'files': [{'path': 'docs/f000.md'}, {'path': README}]}])
        real, self.git_calls = subprocess.run, 0

        def run(args, **options):
            if args[0] == 'gh':
                return subprocess.CompletedProcess(args, 0, prs, '')
            self.git_calls += 1
            return real(args, **options)
        with mock.patch.object(relay, 'run', self.runner(relay.run)), \
                mock.patch.object(relay, 'STATE', self.state), mock.patch.object(relay.subprocess, 'run', run):
            return dict(relay.open_pr_files())

    def test_long_pr_is_read_whole_with_both_ends_of_a_rename(self):
        held = self.read()
        self.assertEqual(held['docs/f119.md'], [self.PR])
        self.assertEqual(held['docs/f000.md'], [self.PR, self.SMALL])
        self.assertEqual((held[OLD], held[OLD.replace('C-01', 'C-02')]), ([self.PR], [self.PR]))
        self.assertNotIn('docs/later.md', held)

    def test_long_pr_is_read_once_per_head(self):
        first = self.read()
        self.assertGreater(self.git_calls, 0)
        self.assertEqual(self.read(), first)
        self.assertEqual(self.git_calls, 0)

    def test_a_new_head_is_read_again(self):
        self.read()
        self.g(self.origin, 'checkout', '-q', 'big')
        self.write(self.origin, 'docs/added-later.md', 'x\n')
        self.head = self.commit(self.origin, 'second push')
        self.g(self.origin, 'update-ref', f'refs/pull/{self.PR}/head', self.head)
        self.assertEqual(self.read()['docs/added-later.md'], [self.PR])

    def test_a_head_pushed_meanwhile_is_not_filed_under_the_listed_one(self):
        self.head = 'c' * 40
        self.assertEqual(self.read()['docs/f119.md'], [self.PR])
        self.assertFalse(os.path.exists(os.path.join(self.state, 'pr-paths', f'{self.head}.json')))

    def test_git_reading_less_than_gh_stops(self):
        self.g(self.origin, 'update-ref', f'refs/pull/{self.PR}/head', self.base)
        with self.assertRaises(SystemExit) as ex:
            self.read()
        self.assertIn('fail-closed', str(ex.exception))

    def test_short_pr_needs_no_git(self):
        self.listed = 99
        self.assertNotIn('docs/f119.md', self.read())
        self.assertEqual(self.git_calls, 0)

    def test_a_full_list_of_prs_stops(self):
        with mock.patch.object(relay, 'GH_PR_LIMIT', 2), self.assertRaises(SystemExit) as ex:
            self.read()
        self.assertIn('may be truncated', str(ex.exception))


if __name__ == '__main__':
    unittest.main()
