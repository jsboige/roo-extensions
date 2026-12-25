#!/usr/bin/env python3
"""Second reading of a Vibe grain (vibe_review.py) and its effect on the notebook to relay (#5541). No network."""
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCHED = os.path.join(HERE, '..', '..', 'scheduling')
sys.path.insert(0, SCHED)
_SPEC = importlib.util.spec_from_file_location('vibe_review_under_test', os.path.join(SCHED, 'vibe_review.py'))
rv = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rv)


def md(cid, text):
    return {'cell_type': 'markdown', 'id': cid, 'metadata': {}, 'source': text.splitlines(keepends=True)}


def code(cid, text, *outputs):
    return {'cell_type': 'code', 'id': cid, 'metadata': {}, 'execution_count': 1, 'source': text, 'outputs': list(outputs)}


def stream(text):
    return {'output_type': 'stream', 'name': 'stdout', 'text': text.splitlines(keepends=True)}


def raw(*cells):
    return json.dumps({'cells': list(cells), 'metadata': {}, 'nbformat': 4, 'nbformat_minor': 5}).encode('utf-8')


def answer(*verdicts):
    return 'Voici :\n' + json.dumps({'cellules': [
        {'id': i, 'verdict': v, 'motifs': [], 'texte_corrige': t} for i, v, t in verdicts]}, ensure_ascii=False)


MAIN = [md('t', '# Titre'), code('c1', 'print(6*7)', stream('42\n')), md('r1', 'La sortie vaut 42.'),
        code('c2', 'print(1/3)', stream('0.333\n')), md('fin', 'Fin.')]
GRAIN = [MAIN[0], MAIN[1], md('r1', 'La sortie vaut 42, soit 6 fois 7.'), MAIN[3], md('n1', 'Un tiers.\nDonc environ 0,5.'),
         md('n2', 'Passons à la suite.'), MAIN[4]]


class Answers(unittest.TestCase):
    TEXTS = {'a': 'x', 'b': 'y'}

    def test_every_reading_is_judged(self):
        got = rv.parse(answer(('a', 'ok', None), ('b', 'corriger', 'y corrigé')), self.TEXTS)
        self.assertEqual(got['b'], {'verdict': 'corriger', 'motifs': [], 'text': 'y corrigé'})
        self.assertIsNone(got['a']['text'])

    def test_an_answer_that_leaves_something_open_is_refused(self):
        for bad in (answer(('a', 'ok', None)), answer(('a', 'ok', None), ('b', 'peut-être', None)),
                    answer(('a', 'ok', None), ('b', 'corriger', '  ')), 'aucun JSON', '{"cellules": [}'):
            with self.subTest(bad=bad[:40]), self.assertRaises(ValueError):
                rv.parse(bad, self.TEXTS)

    def test_a_correction_that_brings_its_own_defect_is_refused(self):
        texts = {'a': 'Le carnet établit le fait, par deux exercices.'}
        for bad in ('Le carnet établ le fait, par deux exercices.', 'Le carnet établit le fait (voir cellule 10).'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rv.parse(answer(('a', 'corriger', bad)), texts)
        good = 'Le carnet établit le fait, par un exercice.'
        self.assertEqual(rv.parse(answer(('a', 'corriger', good)), texts, 'Un exercice.')['a']['text'], good)

    def test_a_text_offered_with_an_ok_is_not_applied(self):
        self.assertIsNone(rv.parse(answer(('a', 'ok', 'réécrit'), ('b', 'ok', None)), self.TEXTS)['a']['text'])


class Reading(unittest.TestCase):
    def setUp(self):
        self.asked, self.answers = [], []
        blobs = {'base:p': raw(*MAIN), 'main:p': raw(*MAIN), 'head:p': raw(*GRAIN)}
        self.blobs = blobs
        self.reviewer = rv.Reviewer(lambda *c: (0, blobs[c[1]]) if c[1] in blobs else (128, b''),
                                    lambda system, user: self.asked.append(user) or self.answers.pop(0), 'main')

    def test_only_what_main_does_not_hold_is_judged_and_the_outputs_are_shown(self):
        self.answers = [answer(('r1', 'ok', None), ('n1', 'retirer', None), ('n2', 'ok', None))]
        got = self.reviewer.notebook('base', 'head', 'p', 'p')
        self.assertEqual(set(got), {'r1', 'n1', 'n2'})
        user = self.asked[0]
        self.assertIn('Lectures à juger : r1, n1, n2', user)
        self.assertIn('LECTURE À JUGER, id=n1', user)
        # the version of the repository, for an edited cell: before the reading, never inside it
        self.assertIn('à ne pas juger)\nLa sortie vaut 42.\n\n## Cellule 2 — LECTURE À JUGER, id=r1\nLa sortie vaut 42, soit', user)
        self.assertIn('print(1/3)', user)
        self.assertIn('0.333', user)
        self.assertIn('texte déjà présent\nFin.', user)
        self.assertIn('# Titre', user)                                 # the whole notebook, not a window

    def test_an_unusable_answer_is_asked_once_more_then_the_grain_stays_unread(self):
        good = answer(('r1', 'ok', None), ('n1', 'ok', None), ('n2', 'ok', None))
        self.answers = ['rien', good]
        self.assertEqual(len(self.reviewer.notebook('base', 'head', 'p', 'p')), 3)
        self.answers = ['rien', 'rien']
        with self.assertRaises(rv.NoAnswer):
            self.reviewer.notebook('base', 'head', 'p', 'p')

    GOOD = answer(('r1', 'ok', None), ('n1', 'retirer', None), ('n2', 'ok', None))

    def grain(self, *names, broken=()):
        """Notebooks of a grain at their own path; `broken`: the grain changed a code cell there."""
        for n in names:
            for r, cells in (('base', MAIN), ('main', MAIN), ('head', GRAIN)):
                self.blobs[f'{r}:{n}'] = raw(*[code('c1', 'autre') if n in broken and r == 'head' and c['id'] == 'c1' else c
                                               for c in cells])
        return {'base': 'base', 'head': 'head', 'files': [*names, 'README.md']}

    def test_a_notebook_that_cannot_be_rebuilt_does_not_block_the_others(self):
        # second review of #5621: the grain stayed without a verdict, read again at every pass, and stopped the feeder
        entry = self.grain('a.ipynb', 'b.ipynb', broken=('b.ipynb',))
        self.answers = [self.GOOD]
        with tempfile.TemporaryDirectory() as state:
            line = rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p)
            rec = rv.load_review(state, 'g1', 'head')
        self.assertEqual(rec['files']['a.ipynb']['n1']['verdict'], 'retirer')
        self.assertEqual(list(rec['skipped']), ['b.ipynb'])
        self.assertIn('3 reading(s), 2 ok, 0 corriger, 1 retirer; not rebuilt: b.ipynb', line)

    def test_a_derived_translation_and_a_deleted_notebook_are_not_sent(self):
        entry = self.grain('a_en.ipynb', 'gone.ipynb')
        with tempfile.TemporaryDirectory() as state:
            rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: None if p == 'gone.ipynb' else p)
            self.assertEqual(rv.load_review(state, 'g1', 'head')['files'], {})
        self.assertEqual(self.asked, [])

    def test_an_unanswered_notebook_leaves_the_grain_unread_and_the_rest_is_not_asked_again(self):
        entry = self.grain('a.ipynb', 'b.ipynb')
        with tempfile.TemporaryDirectory() as state:
            self.answers = [self.GOOD, 'rien', 'rien']
            rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p)
            self.assertIsNone(rv.load_review(state, 'g1', 'head'))
            partial = rv.load_review(state, 'g1', 'head', partial=True)
            self.assertEqual((list(partial['files']), list(partial['open']), partial['attempts']), (['a.ipynb'], ['b.ipynb'], 1))
            self.answers = [self.GOOD]
            rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p)
            rec = rv.load_review(state, 'g1', 'head')
            self.assertEqual((sorted(rec['files']), rec['attempts']), (['a.ipynb', 'b.ipynb'], 2))
            self.assertEqual(len(self.asked), 4)
            self.assertIsNone(rv.load_review(state, 'g1', 'another-head'))
            self.assertIsNone(rv.load_review(state, 'g1', None))

    def test_an_answer_of_another_shape_is_an_attempt_that_is_recorded(self):
        # review of 6af706ca: anything but a ValueError skipped the second try and left no record at all
        def cells(**change):
            return json.dumps({'cellules': [{'id': i, 'verdict': 'corriger', 'motifs': [], 'texte_corrige': 'Bon.', **change}
                                            for i in ('r1', 'n1', 'n2')]})
        rv.parse(cells(), {'r1': 'Bon.', 'n1': 'Bon.', 'n2': 'Bon.'})       # the shape the variations below break
        shapes = {
            'no list': '{"verdicts": []}', 'null': '{"cellules": null}', 'text': '{"cellules": "ok"}',
            'object': '{"cellules": {"r1": "ok"}}', 'items': '{"cellules": ["r1", null]}',
            'verdict': cells(verdict=['ok']), 'text not a string': cells(texte_corrige=['Bon.']),
            'text a number': cells(texte_corrige=42), 'grounds': cells(motifs='nombre'), 'ground': cells(motifs=['nombre']),
            'surrogate': cells(texte_corrige='Bon \ud800.'), 'surrogate in a ground': cells(motifs=[{'citation': '\ud800'}]),
            'no text': None, 'parts': [{'type': 'text', 'text': '{}'}]}
        for name, shape in shapes.items():
            with self.subTest(shape=name), tempfile.TemporaryDirectory() as state:
                entry = self.grain('a.ipynb', 'b.ipynb')
                self.asked.clear()
                self.answers = [shape, shape, self.GOOD]
                rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p)
                self.assertEqual(len(self.asked), 3)                         # asked once more, then the next notebook
                self.assertIsNone(rv.load_review(state, 'g1', 'head'))
                rec = rv.load_review(state, 'g1', 'head', partial=True)
                self.assertEqual((list(rec['open']), list(rec['files']), rec['attempts']), (['a.ipynb'], ['b.ipynb'], 1))
                self.assertIn('answer not usable twice', rec['open']['a.ipynb'])

    def test_a_reply_without_a_message_is_an_unusable_answer(self):
        for reply in ({'error': 'x'}, {'choices': []}, {'choices': None}, [], {'choices': [{'message': None}]}):
            with self.subTest(reply=reply), \
                    mock.patch.object(rv.urllib.request, 'urlopen', lambda *a, **k: io.BytesIO(json.dumps(reply).encode())), \
                    self.assertRaises(ValueError):
                rv.endpoint(1)('s', 'u')

    def test_a_grain_with_uncommitted_edits_is_not_reviewed(self):
        entry = {**self.grain('a.ipynb'), 'head': 'head*'}
        with tempfile.TemporaryDirectory() as state:
            self.assertIn('uncommitted edits', rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p))
            self.assertEqual((self.asked, os.listdir(state)), ([], []))
            os.makedirs(os.path.join(state, 'review'))              # written by the version before: worth nothing
            with open(rv.review_path(state, 'g1'), 'w', encoding='utf-8') as fh:
                json.dump({'head': 'head*', 'files': {}, 'skipped': {'a.ipynb': 'not readable'}}, fh)
            self.assertIsNone(rv.load_review(state, 'g1', 'head*'))

    def test_verdicts_are_filed_under_the_path_of_the_grain(self):
        entry = self.grain('old/a.ipynb')
        self.blobs['main:new/a.ipynb'] = self.blobs.pop('main:old/a.ipynb')
        self.answers = [self.GOOD]
        with tempfile.TemporaryDirectory() as state:
            rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: 'new/a.ipynb')
            self.assertEqual(list(rv.load_review(state, 'g1', 'head')['files']), ['old/a.ipynb'])

    def test_a_reader_that_is_down_is_no_attempt_of_the_grain(self):
        entry = self.grain('a.ipynb')

        def down(system, user):
            raise OSError('connection refused')
        with tempfile.TemporaryDirectory() as state:
            with self.assertRaises(OSError):
                rv.review_grain(rv.Reviewer(self.reviewer.git, down, 'main'), state, 'g1', entry, lambda p: p)
            self.assertIsNone(rv.load_review(state, 'g1', 'head', partial=True))

    def test_an_html_output_is_read_as_its_text(self):
        cell = code('c', 'x', {'output_type': 'display_data', 'data': {
            'text/html': ['<style>p{}</style><div><strong>Installed Packages</strong>', '<ul><li>A&amp;B, 1.0</li></ul></div>']}},
                    {'output_type': 'execute_result', 'data': {'text/plain': ['42']}})
        self.assertEqual(rv.outputs(cell), 'Installed Packages A&B, 1.0\n42')

    def test_figures_and_long_outputs_are_named_not_dumped(self):
        cell = code('c', 'plot()', {'output_type': 'display_data', 'data': {'image/png': 'iVBOR' * 900, 'text/plain': '<Figure>'}},
                    stream('0123456789' * 900))
        text = rv.outputs(cell)
        self.assertIn('<figure image/png>', text)
        self.assertNotIn('iVBOR', text)
        self.assertIn('[… coupé …]', text)
        self.assertLess(len(text), rv.OUT_CAP + 100)


class Applied(unittest.TestCase):
    def apply(self, **verdicts):
        judged = {k: {'verdict': v if isinstance(v, str) else 'corriger', 'text': None if isinstance(v, str) else v[0]}
                  for k, v in verdicts.items()}
        out, info = rv.rb.apply_review(raw(*MAIN), raw(*GRAIN), judged)
        return [(c['id'], rv.rb.src(c)) for c in json.loads(out)['cells']], info, out

    def test_corrected_refused_and_restored(self):
        cells, info, _ = self.apply(r1='retirer', n1=['Un tiers.'], n2='retirer')
        self.assertEqual(cells, [('t', '# Titre'), ('c1', 'print(6*7)'), ('r1', 'La sortie vaut 42.'), ('c2', 'print(1/3)'),
                                 ('n1', 'Un tiers.'), ('fin', 'Fin.')])
        self.assertEqual(info, {'read': 3, 'corrected': 1, 'refused': 2, 'unread': 0})

    def test_all_accepted_changes_no_byte(self):
        _, info, out = self.apply(r1='ok', n1='ok', n2='ok')
        self.assertEqual(out, raw(*GRAIN))
        self.assertEqual(info['read'], 3)

    def test_a_reading_without_verdict_is_kept_and_counted(self):
        cells, info, _ = self.apply(r1='ok', n1='retirer')
        self.assertIn(('n2', 'Passons à la suite.'), cells)
        self.assertEqual(info['unread'], 1)

    def bare(self, cells):
        return raw(*[{k: v for k, v in c.items() if k != 'id'} for c in cells])

    def test_a_notebook_without_cell_ids_is_judged_reading_by_reading(self):
        main_nb, new_nb = json.loads(self.bare(MAIN)), json.loads(self.bare(GRAIN))
        judged = rv.to_judge(main_nb, new_nb)
        self.assertEqual(judged, [2, 4, 5])
        keys = [rv.rb.key_of(new_nb['cells'][i]) for i in judged]
        self.assertEqual(len(set(keys)), 3)
        ok = {k: {'verdict': 'ok', 'text': None} for k in keys}
        out, info = rv.rb.apply_review(self.bare(MAIN), self.bare(GRAIN), {
            **ok, keys[1]: {'verdict': 'corriger', 'text': 'Un tiers.'}})
        self.assertIn('Un tiers.', [rv.rb.src(c) for c in json.loads(out)['cells']])
        self.assertEqual(info, {'read': 3, 'corrected': 1, 'refused': 0, 'unread': 0})
        out, info = rv.rb.apply_review(self.bare(MAIN), self.bare(GRAIN), {**ok, keys[0]: {'verdict': 'retirer', 'text': None}})
        self.assertIsNone(out)                     # it may stand in the place of one of main's: nothing says so
        self.assertIn('no id', info['problem'])

    def test_a_verdict_never_touches_a_code_cell_nor_what_main_holds(self):
        cells, info, _ = self.apply(c1='retirer', fin='retirer', r1='ok', n1='ok', n2='ok')
        self.assertEqual([c for c, _ in cells], [c['id'] for c in GRAIN])
        self.assertEqual(info['refused'], 0)


class Named(unittest.TestCase):
    def test_a_grain_the_ledger_does_not_hold_yet_is_said_and_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = os.path.join(tmp, 'ledger.json')
            with open(ledger, 'w', encoding='utf-8') as fh:
                json.dump({'grains': {}}, fh)
            org = mock.Mock(cfg={'relay_state': tmp, 'runtime': tmp, 'ledger': ledger})
            organ = mock.Mock(Landing=lambda cfg: org, TARGET_REF='origin/main')
            out = io.StringIO()
            with mock.patch.dict(sys.modules, {'vibe_landing': organ}), mock.patch('sys.stdout', out):
                code = rv.main(['g9-unknown'])
        self.assertEqual(code, 1)
        self.assertIn('g9-unknown: NOT REVIEWED - not in the landing ledger', out.getvalue())
        self.assertIn('0 grain(s) to review', out.getvalue())


if __name__ == '__main__':
    unittest.main()
