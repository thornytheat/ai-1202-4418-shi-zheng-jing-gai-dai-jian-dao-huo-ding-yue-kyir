from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coverwatch.storage import RestockLedger, Problem
from coverwatch.cover_aliases.service import CoverAliasesRewriter, tokenize


class TestGlossary(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.ledger = RestockLedger(Path(home.name)/'words.sqlite3')
        self.rewrite = CoverAliasesRewriter()

    def load(self, rules, version=0, time=10):
        with self.ledger.transaction(writing=True) as tx:
            return self.rewrite.update(tx, dict(entries=rules, expected_generation=version, effective_at=time))

    def prepare(self, text, time=20, scope='*', memory=()):
        with self.ledger.transaction() as tx:
            return self.rewrite.prepare(tx, dict(text=text, scope=scope), time, memory)

    def test_original_offsets_with_fullwidth_and_combining_mark(self):
        # TRAP-45
        text = '热 ＡＢＣ e\u0301 😀'
        spans = tokenize(text)
        self.assertEqual([text[t.start:t.end] for t in spans], ['热', 'ＡＢＣ', 'e\u0301', '😀'])
        self.load([{'source':'abc','target':'upper rack'}])
        work = self.prepare(text)
        self.assertEqual(work.replacements, ((2, 5, 'upper rack'),))
        self.assertEqual(work.text, '热 upper rack e\u0301 😀')

    def test_competing_rules_have_deterministic_priority(self):
        # TRAP-19
        rows = [{'source':'旧叫法','target':'新版名','priority':14},
                {'source':'旧叫法','target':'错误名','priority':2}]
        self.load(rows)
        first = self.prepare('旧叫法')
        self.load(rows[::-1], version=1, time=30)
        second = self.prepare('旧叫法', time=31)
        self.assertEqual(first.terms, second.terms)
        self.assertEqual(second.text, '新版名')
        self.assertEqual(second.edition['generation'], 2)

    def test_model_token_and_excluded_phrase_remain_intact(self):
        self.load([{'source':'ab-42','target':'wrong model'}])
        description = 'ＡＢ－４２ -"替代"'
        result = self.prepare(description)
        self.assertEqual(result.anchors, ('ab-42',))
        self.assertEqual(result.excluded, ('替代',))
        self.assertEqual(result.replacements, ())

    def test_alias_changes_take_effect_at_boundary(self):
        self.load([{'source':'旧词','target':'旧公开名'}])
        self.load([{'source':'旧词','target':'新公开名'}], version=1, time=30)
        self.assertEqual(self.prepare('旧词', time=29).text, '旧公开名')
        self.assertEqual(self.prepare('旧词', time=30).text, '新公开名')

    def test_scope_and_context_are_explicit(self):
        self.load([{'source':'入口','target':'公用门'}, {'source':'入口','target':'专用口','scope':'shift'}])
        self.assertEqual(self.prepare('入口', scope='shift').text, '专用口')
        self.assertEqual(self.prepare('那个 入口', memory=('隔', '间')).context_terms, ('隔', '间'))
        self.assertEqual(self.prepare('入口', memory=('隔', '间')).context_terms, ())

    def test_invalid_entries_are_accounted_for(self):
        loaded = self.load([[], {'source':'北柜','target':'北柜'}, {'source':'北柜','target':'旧岗亭'}])
        self.assertEqual([row['reason'] for row in loaded['rejected']], ['invalid_alias','identity_alias'])
        with self.assertRaisesRegex(Problem, 'at least one'):
            self.prepare('：；')
