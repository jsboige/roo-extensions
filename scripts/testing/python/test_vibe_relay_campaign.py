#!/usr/bin/env python3
"""Unit tests for the campaign wording of vibe_relay.py (roo-extensions #5541).

The relay titled and described every grain that was not an md-table sweep as "densite pedagogique",
the #17636 prose-counts grains included (19/12). The campaign is now read from the grain's issue or
branch, and each campaign gets its own title, contract sentence and per-file table.
"""

import importlib.util
import os
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "vibe_relay",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scheduling", "vibe_relay.py"))
vr = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vr)


class CampaignKind(unittest.TestCase):
    def test_issue_decides(self):
        self.assertEqual(vr.campaign_kind('15719'), 'table')
        self.assertEqual(vr.campaign_kind('17636'), 'prose')
        self.assertEqual(vr.campaign_kind('13410'), 'density')
        self.assertEqual(vr.campaign_kind('17712'), 'other')
        self.assertEqual(vr.campaign_kind(17636), 'prose')       # an int issue reads the same

    def test_branch_overrides_the_default_issue(self):
        # the relay's --issue defaults to 13410: the branch names the real campaign
        self.assertEqual(vr.campaign_kind('13410', 'wt/mistral-prose-g51-genai-2'), 'prose')
        self.assertEqual(vr.campaign_kind('13410', 'wt/mistral-table-g9-ml-1'), 'table')
        self.assertEqual(vr.campaign_kind('13410', 'wt/vibe-g3-gametheory-a'), 'density')

    def test_names_and_texts_cover_every_kind(self):
        for kind in ('table', 'prose', 'density', 'other'):
            self.assertIn(kind, vr.CAMPAIGN_NAMES)
            self.assertIn('#42', vr.campaign_text(kind, '42'))
        self.assertIn('check_prose_quantitative_claims.py', vr.campaign_text('prose', '17636'))
        self.assertNotIn('densit', vr.campaign_text('prose', '17636'))


class SeriesTitle(unittest.TestCase):
    def test_prose_batch_is_not_titled_density(self):
        t = vr.series_title('prose', '17636', 'genai-20261220-1', 2, 3)
        self.assertEqual(t, 'Docs(notebooks,#17636): prose-counts genai-20261220-1 -- fournee de 2 grains (3 fichiers)')
        self.assertNotIn('densite', t)

    def test_each_kind_has_its_own_title(self):
        titles = {k: vr.series_title(k, '1', 'lbl', 2, 4) for k in ('table', 'prose', 'density', 'other')}
        self.assertEqual(len(set(titles.values())), 4)
        self.assertTrue(titles['table'].startswith('Fix(notebooks,#1): sweep tables markdown lbl'))
        self.assertIn('densite pedagogique lbl', titles['density'])
        self.assertIn('4 carnets', titles['density'])

    def test_summary_is_appended(self):
        self.assertTrue(vr.series_title('prose', '17636', 'x', 2, 2, 'GenAI').endswith(' -- GenAI'))


class Helpers(unittest.TestCase):
    def test_short_names(self):
        self.assertEqual(vr.short_names(['MyIA.AI.Notebooks/GenAI/Audio/README.md', 'ML/x/03-Foo.ipynb']),
                         'Audio/README.md, 03-Foo')
        self.assertEqual(vr.short_names(['GenAI\\Audio\\README.md']), 'Audio/README.md')

    def test_numstat(self):
        text = '3\t1\tGenAI/Audio/README.md\n-\t-\tbin/x.png\n\nnoise line\n'
        self.assertEqual(vr.numstat(text), {'GenAI/Audio/README.md': ('3', '1'), 'bin/x.png': ('-', '-')})
        self.assertEqual(vr.numstat(''), {})


def undefined_names(path):
    """Names a function reads that no scope defines: the NameError class that only shows at run time.
    The lone-grain path read `genre` without defining it and crashed after pushing its branch (19/12)."""
    import builtins
    import symtable
    with open(path, encoding='utf-8') as fh:
        top = symtable.symtable(fh.read(), path, 'exec')
    defined = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
    defined |= set(dir(builtins)) | {'__file__', '__name__', '__doc__'}
    out, todo = [], list(top.get_children())
    while todo:
        t = todo.pop()
        todo.extend(t.get_children())
        for s in t.get_symbols():
            if s.is_referenced() and s.is_global() and not s.is_assigned() and s.get_name() not in defined:
                out.append(f'{t.get_name()}:{s.get_name()}')
    return sorted(out)


class NoUndefinedNames(unittest.TestCase):
    def test_relay_and_landing_read_only_defined_names(self):
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'scheduling')
        for name in ('vibe_relay.py', 'vibe_landing.py'):
            self.assertEqual(undefined_names(os.path.join(here, name)), [], name)


if __name__ == '__main__':
    unittest.main()
