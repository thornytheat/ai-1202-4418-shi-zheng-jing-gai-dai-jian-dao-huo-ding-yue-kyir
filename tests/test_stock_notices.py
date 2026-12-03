from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coverwatch.storage import RestockLedger, Problem
from coverwatch.fixtures import load_scenario
from coverwatch.stock_notices.service import StockNoticesCatalog


class TestEdition(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = RestockLedger(Path(temporary.name)/'catalog.sqlite3')
        self.catalog = StockNoticesCatalog()
        self.first = load_scenario()
        self.second = load_scenario(True)

    def run_command(self, op, args):
        with self.ledger.transaction(writing=True) as tx:
            return getattr(self.catalog, op)(tx, args)

    def initial(self):
        self.run_command('stage', self.first['catalog'])
        return self.run_command('publish', self.first['publication'])

    def at(self, time):
        with self.ledger.transaction() as journal:
            return self.catalog.at(journal, time)

    def test_staged_change_cannot_be_read_before_publication(self):
        started = self.run_command('stage', self.first['catalog'])
        self.assertEqual(len(started['updated']), 4)
        self.assertEqual(self.at(self.first['query']['at'])[1], ())
        self.run_command('publish', self.first['publication'])
        self.assertEqual(len(self.at(self.first['query']['at'])[1]), 4)

    def test_concurrent_review_cannot_overwrite_newer_generation(self):
        # TRAP-26
        self.initial()
        dirty = self.second['catalog']
        proposal = dict(dirty, draft='stale-proposal')
        self.run_command('stage', proposal)
        self.run_command('stage', dirty)
        current_time = self.second['publication']['effective_at']
        self.run_command('publish', self.second['publication'])
        with self.assertRaisesRegex(Problem, 'catalog head is 2'):
            self.run_command('publish', dict(draft='stale-proposal', effective_at=current_time+1))
        self.assertEqual(self.at(current_time+1)[0]['generation'], 2)

    def test_invalid_and_conflicting_delta_isolated(self):
        self.initial()
        staged = self.run_command('stage', self.second['catalog'])
        reasons = [row['reason'] for row in staged['rejected']]
        self.assertIn('conflicting_change', reasons)
        self.assertIn('invalid_integer', reasons)
        self.assertIn('invalid_window', reasons)
        doubtful = self.second['catalog']['changes'][3]['identifier']
        self.assertNotIn(doubtful, staged['updated'])

    def test_published_reply_is_idempotent(self):
        once = self.initial()
        twice = self.run_command('publish', self.first['publication'])
        self.assertEqual(once, twice)
        self.assertEqual(once['edition']['generation'], 1)
        changed = self.first['publication'] | {'effective_at': self.first['query']['at']}
        with self.assertRaisesRegex(Problem, changed['draft']):
            self.run_command('publish', changed)

    def test_restore_increases_generation_without_resetting_feed_cursor(self):
        self.initial()
        self.run_command('stage', self.second['catalog'])
        self.run_command('publish', self.second['publication'])
        time = self.second['query']['at']
        head = self.run_command('restore', dict(expected_generation=2, effective_at=time+1, target_generation=1))
        self.assertEqual(head['edition']['generation'], 3)
        self.assertEqual(self.at(self.first['query']['at'])[1], self.at(time+1)[1])
        replay = self.second['catalog']['changes'][0]
        stale = dict(replay, sequence=1)
        attempt = self.run_command('stage', dict(expected_generation=3,draft='resent-legacy',changes=[stale]))
        self.assertEqual(attempt['rejected'], [{'row':1,'reason':'stale_row_sequence'}])

    def test_future_publication_not_visible_early(self):
        self.initial()
        self.run_command('stage', self.second['catalog'])
        self.run_command('publish', self.second['publication'])
        edge = self.second['publication']['effective_at']
        self.assertEqual(self.at(edge-1)[0]['generation'], 1)
        self.assertEqual(self.at(edge)[0]['generation'], 2)
