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


class TestRetraction(unittest.TestCase):
    """A bad batch is withdrawn through the publish entry and undone."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = RestockLedger(Path(temporary.name)/'retract.sqlite3')
        self.catalog = StockNoticesCatalog()
        self.first = load_scenario()
        self.time = self.first['query']['at'] + 200
        self.row = self.first['catalog']['changes'][0]
        self.manage('stage', self.first['catalog'])
        self.manage('publish', self.first['publication'])

    def manage(self, op, args):
        with self.ledger.transaction(writing=True) as tx:
            return getattr(self.catalog, op)(tx, args)

    def one_shot(self, draft, changes, time, base=1):
        staged = self.manage('stage', {'draft': draft, 'expected_generation': base, 'changes': changes})
        self.manage('publish', {'draft': draft, 'effective_at': time})
        return staged

    def bad_batch(self, changes=None, time=None):
        # The bad batch re-declares restock-north with a wrong frame span and
        # introduces a brand new identifier with the same bad spec.
        bad_north = dict(self.row, sequence=2, capacity=6, **_other_span(self.row))
        bad_new = dict(self.row, identifier='restock-bad', sequence=1, title='检修井盖误发批',
                       **_other_span(self.row))
        return self.one_shot('bad-batch', changes or [
            {'operation': 'upsert', **bad_north},
            {'operation': 'upsert', **bad_new},
        ], time or self.time)

    def state(self, time=None):
        marker, entries = self.catalog_at(self.time if time is None else time)
        return {entry.stock_reference: entry for entry in entries}

    def catalog_at(self, time):
        with self.ledger.transaction() as journal:
            return self.catalog.at(journal, time)

    def retract(self, effective_at, draft='bad-batch', expected=None):
        arguments = {'draft': draft, 'effective_at': effective_at}
        if expected is not None:
            arguments['expected_generation'] = expected
        return self.manage('retract', arguments)

    def test_retraction_restores_pre_issuance_rows(self):
        self.bad_batch()
        self.retract(self.time + 10)
        entries = self.state(self.time + 10)
        self.assertEqual(entries['restock-north'].frame_span_mm, self.row['span_mm'])
        self.assertEqual(entries['restock-north'].in_stock, 5)
        self.assertNotIn('restock-bad', entries)

    def test_same_retraction_counts_once_under_concurrency(self):
        self.bad_batch()
        first = self.retract(self.time + 10)
        second = self.retract(self.time + 10)
        self.assertEqual(first, second)
        self.assertEqual(self.catalog_at(self.time + 11)[0]['generation'], 3)
        with self.ledger.transaction() as journal:
            self.assertEqual(journal.sql.execute('SELECT COUNT(*) FROM retractions').fetchone()[0], 1)

    def test_retracted_batch_cannot_be_reissued(self):
        self.bad_batch()
        first = self.retract(self.time + 10)
        with self.assertRaises(Problem) as raised:
            self.manage('publish', {'draft': 'bad-batch', 'effective_at': self.time})
        self.assertEqual(raised.exception.code, 'draft_retracted')
        self.assertEqual(first['edition']['generation'], 3)

    def test_correction_that_keeps_bad_span_is_withdrawn(self):
        # A later stock report upserts restock-bad but still carries the bad span.
        self.bad_batch()
        report = dict(self.row, identifier='restock-bad', sequence=2, title='检修井盖误发批',
                      capacity=6, **_other_span(self.row))
        self.one_shot('later-report', [{'operation': 'upsert', **report}], self.time + 5, base=2)
        result = self.retract(self.time + 20)
        self.assertIn('restock-bad', result['withdrawn'])
        self.assertNotIn('restock-bad', self.state(self.time + 20))

    def test_correction_that_reverifies_span_comes_back(self):
        self.bad_batch()
        report = dict(self.row, identifier='restock-bad', sequence=2, title='检修井盖误发批', capacity=9)
        self.one_shot('reverified', [{'operation': 'upsert', **report}], self.time + 5, base=2)
        result = self.retract(self.time + 20)
        self.assertIn('restock-bad', result['corrections'])
        self.assertEqual(self.state(self.time + 20)['restock-bad'].frame_span_mm, report['span_mm'])

    def test_later_field_correction_keeps_field_but_reverts_bad_span(self):
        bad = dict(self.row, sequence=2, **_other_span(self.row))
        self.one_shot('bad-batch', [{'operation': 'upsert', **bad}], self.time)
        corrected = dict(bad, sequence=3, capacity=11)
        self.one_shot('stock-report', [{'operation': 'upsert', **corrected}], self.time + 5, base=2)
        result = self.retract(self.time + 20)
        entry = self.state(self.time + 20)['restock-north']
        self.assertEqual(entry.in_stock, 11)
        self.assertEqual(entry.frame_span_mm, self.row['span_mm'])
        self.assertIn('restock-north', result['restored'])

    def test_racing_publication_still_lands_unrelated_rows(self):
        # A new batch is staged against the pre-bad head, the bad batch lands,
        # then the bad batch is retracted before the new batch is published.
        fresh = dict(self.first['catalog']['changes'][1], identifier='restock-fresh', sequence=1)
        self.manage('stage', {'draft': 'weather-batch', 'expected_generation': 1, 'changes': [{'operation': 'upsert', **fresh}]})
        self.bad_batch()
        retracted = self.retract(self.time + 10)
        self.assertEqual(retracted['edition']['generation'], 3)
        published = self.manage('publish', {'draft': 'weather-batch', 'effective_at': self.time + 13})
        self.assertEqual(published['edition']['generation'], 4)
        entries = self.state(self.time + 13)
        self.assertIn('restock-fresh', entries)
        self.assertEqual(entries['restock-north'].frame_span_mm, self.row['span_mm'])

    def test_unrelated_identifiers_keep_their_scheduled_time(self):
        # The retraction and the new batch are issued concurrently: the batch
        # was already scheduled, so its identifiers must still appear exactly
        # at the scheduled time rather than slipping earlier with the undo.
        fresh = dict(self.first['catalog']['changes'][1], identifier='restock-fresh', sequence=1)
        self.manage('stage', {'draft': 'weather-batch', 'expected_generation': 1, 'changes': [{'operation': 'upsert', **fresh}]})
        self.bad_batch()
        self.retract(self.time + 10)
        self.manage('publish', {'draft': 'weather-batch', 'effective_at': self.time + 20})
        self.assertEqual(self.state(self.time + 12)['restock-north'].frame_span_mm, self.row['span_mm'])
        self.assertNotIn('restock-fresh', self.state(self.time + 19))
        self.assertIn('restock-fresh', self.state(self.time + 20))

    def test_later_batch_built_on_the_bad_batch_keeps_its_identifiers(self):
        # A batch staged on top of the bad issuance (base=2) lands first; the
        # bad batch is then retracted underneath it.  Its own identifiers still
        # survive while the bad batch's values are reverted.
        self.bad_batch()
        fresh = dict(self.first['catalog']['changes'][1], identifier='restock-fresh', sequence=1)
        self.one_shot('weather-batch', [{'operation': 'upsert', **fresh}], self.time + 3, base=2)
        self.retract(self.time + 10)
        entries = self.state(self.time + 10)
        self.assertIn('restock-fresh', entries)
        self.assertEqual(entries['restock-north'].frame_span_mm, self.row['span_mm'])
        self.assertIn('restock-fresh', self.state(self.time + 3))


def _other_span(row):
    """Return the frame-span fields with values that differ from the row."""
    return {'span_mm': row['span_mm'] + 30.0,
            'category': '承载等级丙' if row['category'] != '承载等级丙' else '承载等级甲'}
