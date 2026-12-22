#!/usr/bin/env python3
"""Second reading of a Vibe grain (vibe_review.py) and its effect on the notebook to relay (#5541). No network."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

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
        self.assertIn('> La sortie vaut 42.', user)                    # the version of the repository, for an edited cell
        self.assertIn('print(1/3)', user)
        self.assertIn('0.333', user)
        self.assertIn('texte déjà présent\nFin.', user)
        self.assertIn('# Titre', user)                                 # the whole notebook, not a window

    def test_an_unusable_answer_is_asked_once_more_then_the_grain_stays_unread(self):
        good = answer(('r1', 'ok', None), ('n1', 'ok', None), ('n2', 'ok', None))
        self.answers = ['rien', good]
        self.assertEqual(len(self.reviewer.notebook('base', 'head', 'p', 'p')), 3)
        self.answers = ['rien', 'rien']
        with self.assertRaises(ValueError):
            self.reviewer.notebook('base', 'head', 'p', 'p')

    def test_a_grain_is_recorded_whole_or_not_at_all(self):
        entry = {'base': 'base', 'head': 'head', 'files': ['p', 'lost', 'README.md']}
        with tempfile.TemporaryDirectory() as state:
            self.answers = [answer(('r1', 'ok', None), ('n1', 'retirer', None), ('n2', 'ok', None))] * 2
            with self.assertRaises(ValueError):
                rv.review_grain(self.reviewer, state, 'g1', entry, lambda p: p.replace('lost', 'lost.ipynb'))
            self.assertIsNone(rv.load_review(state, 'g1', 'head'))
            self.blobs.update({f'{r}:q.ipynb': self.blobs[f'{r}:p'] for r in ('base', 'main', 'head')})
            line = rv.review_grain(self.reviewer, state, 'g1', {**entry, 'files': ['q.ipynb', 'README.md']}, lambda p: p)
            self.assertIn('3 reading(s), 2 ok, 0 corriger, 1 retirer', line)
            self.assertEqual(rv.load_review(state, 'g1', 'head')['files']['q.ipynb']['n1']['verdict'], 'retirer')
            self.assertIsNone(rv.load_review(state, 'g1', 'another-head'))
            self.assertIsNone(rv.load_review(state, 'g1', None))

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

    def test_a_verdict_never_touches_a_code_cell_nor_what_main_holds(self):
        cells, info, _ = self.apply(c1='retirer', fin='retirer', r1='ok', n1='ok', n2='ok')
        self.assertEqual([c for c, _ in cells], [c['id'] for c in GRAIN])
        self.assertEqual(info['refused'], 0)


if __name__ == '__main__':
    unittest.main()
