"""vibe_rebase.py: a finished grain follows its moved files and merges cell by cell (#5541).

Before it, a notebook moved on origin/main was dropped as "gone", and two readings inserted at the same
place by the grain and by another PR dropped every other reading of the notebook."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
spec = importlib.util.spec_from_file_location('vibe_rebase', os.path.join(ROOT, 'scripts/scheduling/vibe_rebase.py'))
vr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vr)


@unittest.skipUnless(shutil.which('git'), 'git required')
class MovesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.calls = []
        self.g('init', '-q', '-b', 'main')
        self.g('config', 'user.email', 't@example.invalid')
        self.g('config', 'user.name', 't')
        for i, name in enumerate(('A/x.ipynb', 'A/é y.ipynb', 'A/z.ipynb', 'B/k.ipynb')):
            self.write(name, ''.join(f'{name} line {n} {i}\n' for n in range(40)))
        self.commit('base')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, *args):
        return subprocess.run(['git', '-C', self.tmp, *args], check=True, capture_output=True,
                              text=True, encoding='utf-8').stdout

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    def commit(self, msg):
        self.g('add', '-A')
        self.g('commit', '-q', '-m', msg)
        return self.g('rev-parse', 'HEAD').strip()

    def moves(self, ref='main'):
        def git(*args):
            self.calls.append(args)
            r = subprocess.run(['git', '-C', self.tmp, *args], capture_output=True, text=True, encoding='utf-8')
            return r.returncode, r.stdout
        return vr.Moves(git, ref)

    def test_a_file_still_there_asks_for_no_history(self):
        self.assertEqual(self.moves().resolve('A/x.ipynb'), ('A/x.ipynb', []))
        self.assertEqual([c[0] for c in self.calls], ['ls-tree'])

    def test_directory_move_is_followed_and_its_commit_read_once(self):
        os.makedirs(os.path.join(self.tmp, 'C'))
        self.g('mv', 'A', 'C/A')
        sha = self.commit('move')
        m = self.moves()
        self.assertEqual(m.resolve('A/x.ipynb'), ('C/A/x.ipynb', [sha]))
        self.assertEqual(m.resolve('A/é y.ipynb'), ('C/A/é y.ipynb', [sha]))
        self.assertEqual(len([c for c in self.calls if 'show' in c]), 1)

    def test_chained_renames(self):
        self.g('mv', 'A/x.ipynb', 'A/x2.ipynb')
        one = self.commit('first')
        self.g('mv', 'A/x2.ipynb', 'B/x3.ipynb')
        two = self.commit('second')
        self.assertEqual(self.moves().resolve('A/x.ipynb'), ('B/x3.ipynb', [one, two]))

    def test_rename_with_an_edit_in_the_same_commit(self):
        self.g('mv', 'A/x.ipynb', 'A/x2.ipynb')
        self.write('A/x2.ipynb', ''.join(f'A/x.ipynb line {n} 0\n' for n in range(40)) + 'one more\n')
        self.commit('move and edit')
        self.assertEqual(self.moves().resolve('A/x.ipynb')[0], 'A/x2.ipynb')

    def test_deletion_is_not_a_move(self):
        self.g('rm', '-q', 'A/z.ipynb')
        self.commit('delete')
        self.assertEqual(self.moves().resolve('A/z.ipynb'), (None, []))
        self.assertEqual(self.moves().resolve('never/was.ipynb'), (None, []))

    def test_moved_then_deleted(self):
        self.g('mv', 'A/x.ipynb', 'A/x2.ipynb')
        self.commit('move')
        self.g('rm', '-q', 'A/x2.ipynb')
        self.commit('delete')
        self.assertEqual(self.moves().resolve('A/x.ipynb'), (None, []))

    def test_unreadable_tree_never_says_deleted(self):
        self.assertEqual(self.moves('no/such/ref').resolve('A/x.ipynb'), ('A/x.ipynb', []))


def md(text, cid=None):
    c = {'cell_type': 'markdown', 'metadata': {}, 'source': text}
    return {**c, 'id': cid} if cid else c


def code(text, out='', cid=None, count=1):
    c = {'cell_type': 'code', 'metadata': {}, 'execution_count': count, 'source': text,
         'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': out}] if out else []}
    return {**c, 'id': cid} if cid else c


def nb(*cells):
    return {'cells': list(cells), 'metadata': {'kernelspec': {'name': 'python3'}}, 'nbformat': 4, 'nbformat_minor': 5}


def texts(notebook):
    return [vr.src(c) for c in notebook['cells']]


BASE = nb(md('# T', 'a'), code('x = 1', '1', 'b'), md('old', 'c'), code('y = 2', '2', 'd'), code('z = 3', '3', 'e'))


class MergeTests(unittest.TestCase):
    def merge(self, main, grain, base=BASE):
        merged, info = vr.merge_cells(base, main, grain)
        self.assertIsNotNone(merged, info)
        return texts(merged), {k: v for k, v in info.items() if v}

    def with_cells(self, *inserted, base=BASE, **edited):
        """BASE with {index: new source} edits and (index, cell) insertions before that base index."""
        cells = [dict(c, source=edited.get(f'at{i}', vr.src(c))) for i, c in enumerate(base['cells'])]
        for at, cell in reversed(sorted(inserted, key=lambda x: x[0])):
            cells.insert(at, cell)
        return nb(*cells)

    def test_disjoint_readings_are_both_kept(self):
        got, info = self.merge(self.with_cells((4, md('main reads y', 'm1'))),
                               self.with_cells((5, md('grain reads z', 'g1'))))
        self.assertEqual(got, ['# T', 'x = 1', 'old', 'y = 2', 'main reads y', 'z = 3', 'grain reads z'])
        self.assertEqual(info, {'added': 1})

    def test_same_place_main_wins_and_the_rest_survives(self):
        # what a line merge refuses as a whole: one shared place, one reading elsewhere
        got, info = self.merge(self.with_cells((4, md('main reads y', 'm1'))),
                               self.with_cells((4, md('grain reads y', 'g1')), (5, md('grain reads z', 'g2'))))
        self.assertEqual(got, ['# T', 'x = 1', 'old', 'y = 2', 'main reads y', 'z = 3', 'grain reads z'])
        self.assertEqual(info, {'added': 1, 'main_wins': 1})

    def test_more_readings_than_main_received_at_the_place_are_counted_apart(self):
        # review of #5621: one short line of main covered two paid readings, filed as "nothing lost"
        got, info = self.merge(self.with_cells((4, md('one short line', 'm1'))),
                               self.with_cells((4, md('paid A', 'g1')), (4, md('paid B', 'g2'))))
        self.assertEqual(got, ['# T', 'x = 1', 'old', 'y = 2', 'one short line', 'z = 3'])
        self.assertEqual(info, {'main_wins': 1, 'unplaced': 1})

    def test_a_code_cell_of_main_does_not_take_the_place_of_a_reading(self):
        got, info = self.merge(self.with_cells((4, code('w = 9', '9', 'm1'))), self.with_cells((4, md('y is 2', 'g1'))))
        self.assertEqual(got, ['# T', 'x = 1', 'old', 'y = 2', 'y is 2', 'w = 9', 'z = 3'])
        self.assertEqual(info, {'added': 1})

    def test_two_cells_swapped_and_edited_keep_the_order_of_the_grain(self):
        base = nb(code('x = 1', '1', 'b'), md('A', 'a1'), md('B', 'b1'), code('y = 2', '2', 'd'))
        grain = nb(base['cells'][0], md('B2', 'b1'), md('A2', 'a1'), base['cells'][3])
        got, _ = self.merge(base, grain, base=base)
        self.assertEqual(got, ['x = 1', 'B2', 'A2', 'y = 2'])

    def test_reading_of_an_output_main_changed_is_dropped(self):
        main = json.loads(json.dumps(BASE))
        main['cells'][3]['outputs'][0]['text'] = '2.5'
        got, info = self.merge(main, self.with_cells((4, md('y is 2', 'g1')), (5, md('z is 3', 'g2'))))
        self.assertEqual(got, ['# T', 'x = 1', 'old', 'y = 2', 'z = 3', 'z is 3'])
        self.assertEqual(info, {'added': 1, 'code_changed': 1})

    def test_reading_of_a_code_cell_main_rewrote_is_dropped(self):
        got, info = self.merge(self.with_cells(at3='y = 20'), self.with_cells((4, md('y is 2', 'g1'))))
        self.assertNotIn('y is 2', got)
        self.assertEqual(info, {'code_changed': 1})

    def test_reexecution_alone_drops_nothing(self):
        base = json.loads(json.dumps(BASE))
        base['cells'][3]['outputs'] = [{'output_type': 'execute_result', 'execution_count': 1, 'metadata': {},
                                        'data': {'text/plain': '2'}}]
        main = json.loads(json.dumps(base))
        main['cells'][3]['execution_count'] = main['cells'][3]['outputs'][0]['execution_count'] = 7
        main['cells'][3]['metadata'] = {'execution': {'iopub.status.busy': '2026-12-22'}}
        got, info = self.merge(main, self.with_cells((4, md('y is 2', 'g1')), base=base), base=base)
        self.assertIn('y is 2', got)
        self.assertEqual(info, {'added': 1})

    def test_edited_reading(self):
        got, info = self.merge(self.with_cells((5, md('main reads z', 'm1'))), self.with_cells(at2='better'))
        self.assertEqual(got, ['# T', 'x = 1', 'better', 'y = 2', 'z = 3', 'main reads z'])
        self.assertEqual(info, {'edited': 1})

    def test_edited_reading_main_changed_too_or_whose_output_moved(self):
        got, info = self.merge(self.with_cells(at2='main version'), self.with_cells(at2='grain version'))
        self.assertIn('main version', got)
        self.assertEqual(info, {'unplaced': 1})          # two texts for one cell: nobody has compared them
        main = json.loads(json.dumps(BASE))
        main['cells'][1]['outputs'][0]['text'] = '1.5'
        got, info = self.merge(main, self.with_cells(at2='x is 1'))
        self.assertIn('old', got)
        self.assertEqual(info, {'code_changed': 1})

    def test_edited_cell_keeps_mains_identity(self):
        main = json.loads(json.dumps(BASE))
        main['cells'][2]['metadata'] = {'tags': ['kept']}
        merged, _ = vr.merge_cells(BASE, main, self.with_cells(at2='better'))
        self.assertEqual((merged['cells'][2]['metadata'], merged['cells'][2]['id']), ({'tags': ['kept']}, 'c'))

    def test_removed_reading(self):
        grain = nb(*[c for i, c in enumerate(BASE['cells']) if i != 2])
        got, info = self.merge(self.with_cells((5, md('main reads z', 'm1'))), grain)
        self.assertEqual(got, ['# T', 'x = 1', 'y = 2', 'z = 3', 'main reads z'])
        self.assertEqual(info, {'removed': 1})

    def test_first_and_last_places(self):
        got, _ = self.merge(self.with_cells((4, md('main reads y', 'm1'))),
                            self.with_cells((0, md('head', 'g0')), (5, md('tail', 'g1'))))
        self.assertEqual((got[0], got[-1]), ('head', 'tail'))

    def test_two_readings_at_one_place_keep_their_order(self):
        got, _ = self.merge(self.with_cells((1, md('intro', 'm1'))),
                            self.with_cells((4, md('one', 'g1')), (4, md('two', 'g2'))))
        self.assertLess(got.index('one'), got.index('two'))
        self.assertEqual(got.index('two') - got.index('one'), 1)

    def test_main_removed_the_place(self):
        main = nb(BASE['cells'][0], BASE['cells'][4])
        got, info = self.merge(main, self.with_cells((3, md('after old', 'g1'))))
        self.assertEqual(got, ['# T', 'z = 3'])
        self.assertEqual(sum(info.values()), 1)

    def test_notebook_without_cell_ids(self):
        bare = nb(*[{k: v for k, v in c.items() if k != 'id'} for c in BASE['cells']])
        got, info = self.merge(self.with_cells((4, md('main reads y')), base=bare),
                               self.with_cells((5, md('grain reads z')), base=bare, at2='better'), base=bare)
        self.assertEqual(got, ['# T', 'x = 1', 'better', 'y = 2', 'main reads y', 'z = 3', 'grain reads z'])
        self.assertEqual(info, {'added': 1, 'edited': 1})

    def test_a_grain_that_changed_code_is_refused(self):
        for grain in (self.with_cells(at3='y = 3'), nb(*BASE['cells'][:4])):
            merged, info = vr.merge_cells(BASE, BASE, grain)
            self.assertIsNone(merged)
            self.assertIn('code/raw', info['problem'])

    def test_source_written_as_a_list_is_the_same_source(self):
        main = json.loads(json.dumps(BASE))
        main['cells'][3]['outputs'][0]['text'] = ['2']
        main['cells'][3]['source'] = ['y = ', '2']
        got, info = self.merge(main, self.with_cells((4, md('y is 2', 'g1'))))
        self.assertEqual(info, {'added': 1})

    def test_bytes_round_trip(self):
        raw = [json.dumps(x, ensure_ascii=False).encode('utf-8')
               for x in (BASE, self.with_cells((4, md('été', 'm1'))), self.with_cells((5, md('z vaut 3', 'g1'))))]
        out, info = vr.merge_notebook(*raw)
        self.assertEqual(info['added'], 1)
        self.assertIn('été', out.decode('utf-8'))
        self.assertTrue(out.endswith(b'}\n'))
        self.assertIsNone(vr.merge_notebook(raw[0], b'<<<<<<< ours', raw[2])[0])
        self.assertIsNone(vr.merge_notebook(raw[0], b'{"x": 1}', raw[2])[0])


if __name__ == '__main__':
    unittest.main()
