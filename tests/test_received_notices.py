from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coverwatch.desk import RestockDesk
from coverwatch.fixtures import load_scenario, load_settings, stage_initial, follow_changes
from coverwatch.storage import Problem


class TestReceipt(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'receipt.sqlite3'
        self.actor = 'reader'
        self.data = load_scenario()
        self.now = self.data['query']['at']
        self.desk = RestockDesk(self.path, load_settings(), lambda: self.now)
        stage_initial(self.desk, self.data)

    def request(self, **options):
        return self.desk.search(self.data['query'] | options, self.actor)

    def test_exact_retry_returns_stable_existing_receipt(self):
        first = self.request()
        second = self.request()
        self.assertEqual(first, second)
        self.assertTrue(first['binding']['retrieval_key'])
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 1)

    def test_stale_receipt_rejected_even_on_repeat(self):
        self.request()
        editions = follow_changes(self.desk, load_scenario(True))
        self.assertEqual(editions['publication']['edition']['generation'],2)
        self.now = load_scenario(True)['query']['at']
        with self.assertRaises(Problem) as error:
            self.request()
        self.assertEqual(error.exception.code, 'edition_changed')

    def test_receipt_is_durable_and_subject_scoped(self):
        old = self.request()
        resumed = RestockDesk(self.path, load_settings(), lambda: self.now)
        self.assertEqual(resumed.receipt(self.actor,'first-look'), old)
        with self.assertRaises(Problem) as hidden:
            resumed.receipt('other-reader','first-look')
        self.assertEqual(hidden.exception.code,'receipt_missing')

    def test_duplication_cannot_change_query_or_action(self):
        first = self.request()
        with self.assertRaises(Problem) as replacement:
            self.request(amount=1 if self.data['query']['amount'] != 1 else 2)
        self.assertEqual(replacement.exception.code,'request_conflict')
        target = first['arrival_notices'][0]['identifier']
        body = dict(request_id='first-look',action_id='read-it',item_id=target,kind='acknowledge')
        accepted = self.desk.feedback(self.actor, body)
        self.assertFalse(accepted['duplicate'])
        self.assertTrue(self.desk.feedback(self.actor, body)['duplicate'])
        with self.assertRaises(Problem) as conflict:
            self.desk.feedback(self.actor, body | {'note':'different note'})
        self.assertEqual(conflict.exception.code,'action_conflict')

    def test_feedback_requires_a_presented_identifier(self):
        self.request()
        body = dict(request_id='first-look',action_id='fake-return',item_id='foreign-result',kind='acknowledge')
        with self.assertRaises(Problem) as exception:
            self.desk.feedback(self.actor, body)
        self.assertEqual(exception.exception.code, 'item_not_presented')

    def test_conversation_links_subject_and_time(self):
        self.request()
        context = self.request(request_id='round-two',text='那个',from_request='first-look')
        self.assertEqual(context['referenced_receipt'], 'first-look')
        with self.assertRaises(Problem) as foreign:
            self.request(request_id='round-three', subject='different-subject', text='那个', from_request='first-look')
        self.assertEqual(foreign.exception.code,'invalid_conversation')
