from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coverwatch.fixtures import load_scenario, load_settings
from coverwatch.storage import RestockLedger
from coverwatch.stock_notices.contracts import StockNoticesEntry
from coverwatch.arrival_feed.service import ArrivalFeedObservations


class TestSignal(unittest.TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.ledger = RestockLedger(Path(self.root.name)/'features.sqlite3')
        self.settings = load_settings()
        self.features = ArrivalFeedObservations(self.settings)
        scenario = load_scenario()
        self.feature_input = scenario['observations']
        self.clock = scenario['query']['at']
        self.entries = tuple(StockNoticesEntry.read(row) for row in scenario['catalog']['changes'])

    def load(self, rows=None):
        data = self.feature_input if rows is None else self.feature_input | {'rows':rows}
        with self.ledger.transaction(writing=True) as tx:
            return self.features.append(tx, data)

    def resolve(self, time=None):
        with self.ledger.transaction() as tx:
            return self.features.at(tx, self.entries, self.clock if time is None else time)

    def test_observation_kilounit_calibrates_at_legacy_schema(self):
        first = self.load()
        _, value = self.resolve()
        expected = self.feature_input['rows'][1]['value'] * self.settings['legacy_factor']
        legacy = value[self.entries[1].stock_reference]
        self.assertAlmostEqual(legacy.value, expected, places=5)
        self.assertIsNone(legacy.reason)
        self.assertEqual(first['stored'], 4)

    def test_future_and_late_arrival_never_enter_early_decision(self):
        # TRAP-42
        row = self.feature_input['rows'][0]
        new = dict(row, sampled=self.clock-30, received=self.clock+30, value=row['value']+500)
        future = dict(row, sampled=self.clock+5, received=self.clock+10, value=row['value']+600)
        self.load([row, new, future])
        identifier = self.entries[0].stock_reference
        self.assertAlmostEqual(self.resolve()[1][identifier].value, row['value'])
        self.assertNotEqual(self.resolve(self.clock+31)[1][identifier].value,row['value'])

    def test_outside_ttl_uses_catalog_baseline(self):
        self.load()
        latest = self.feature_input['rows'][0]['sampled']
        feature = self.resolve(latest+self.settings['feature_ttl'])[1][self.entries[0].stock_reference]
        self.assertEqual(feature.reason, 'expired_observation')
        self.assertEqual(feature.value, self.entries[0].fallback_arrival_hours)

    def test_unsupported_schema_is_explicit(self):
        other_version = dict(self.feature_input['rows'][0], schema=9)
        self.load([other_version])
        _, values = self.resolve()
        self.assertEqual(values[self.entries[0].stock_reference].reason, 'incompatible_schema')
        self.assertEqual(values[self.entries[1].stock_reference].reason, 'no_observation_as_of')

    def test_conflicts_are_retired_instead_of_overwriting(self):
        first = self.feature_input['rows'][0]
        stamped = self.load([first, dict(first, value=0 if first['value'] else 1)])
        self.assertEqual(stamped['stored'], 0)
        self.assertEqual([row['reason'] for row in stamped['rejected']], ['conflicting_observation']*2)

    def test_duplicate_observation_is_stored_once(self):
        repeated = self.feature_input['rows'][1]
        result = self.load([repeated, repeated])
        self.assertEqual(result['stored'], 1)
        self.assertFalse(result['rejected'])
