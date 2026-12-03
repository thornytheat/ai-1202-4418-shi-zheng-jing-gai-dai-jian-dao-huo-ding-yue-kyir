from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

from coverwatch.desk import RestockDesk
from coverwatch.fixtures import follow_changes, load_scenario, load_settings, stage_initial
from coverwatch.server import ROOT_ROUTE, Service


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff':'staff-roster-demo'}) as service:
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None, token=None):
    headers = {'Content-Type':'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(site+route, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestBusinessEntry(unittest.TestCase):
    def setUp(self):
        self.sample = load_scenario()
        self.modified = load_scenario(True)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = self.sample['query']['at']
        self.desk = RestockDesk(Path(temp.name)/'live.sqlite3', load_settings(), lambda: self.now)
        self.assertTrue(stage_initial(self.desk, self.sample))

    def test_http_normal_and_dirty_version_lifecycle(self):
        with running(self.desk) as site:
            self.assertEqual(ask(site,'/healthz')[1]['status'],'ok')
            self.assertIn(f'POST {ROOT_ROUTE}',ask(site,'/routes')[1]['routes'])
            status, ordinary = ask(site, ROOT_ROUTE, self.sample['query'])
            self.assertEqual(status,200)
            self.assertEqual(ordinary['outcome'],'arrival_notice_ready')
            self.assertGreater(len(ordinary['arrival_notices']),0)
            self.assertEqual(ask(site,'/api/admin/editions')[0],401)
            self.assertEqual(ask(site,'/api/admin/editions',token='terminal-operator')[0],200)
            report = follow_changes(self.desk, self.modified)
            self.assertGreaterEqual(sum(len(report[role]['rejected']) for role in ('feed','observations','lexicon')), 7)
            self.now = self.modified['query']['at']
            modified_status, modified = ask(site, ROOT_ROUTE, self.modified['query'])
            self.assertEqual(modified_status,200)
            self.assertEqual(modified['binding']['query_editions']['catalog']['generation'],2)
            self.assertNotEqual(ordinary['binding']['retrieval_key'], modified['binding']['retrieval_key'])
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=first-look')[0],409)
            self.assertEqual(ask(site, ROOT_ROUTE+'/receipt?request_id=after-feed')[1],modified)

    def test_cli_walkthrough_runs_the_same_path(self):
        command = [sys.executable,'-m','coverwatch','demo','--dirty']
        env = os.environ | {'PYTHONPATH': str(Path(__file__).resolve().parents[1]/'src')}
        proc = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data['initial']['outcome'],'arrival_notice_ready')
        self.assertEqual(data['current']['binding']['query_editions']['observations']['generation'], 2)

    def test_simultaneous_retries_return_a_single_receipt(self):
        with running(self.desk) as site, ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda work: ask(site, ROOT_ROUTE,self.sample['query']), range(3)))
        self.assertEqual(replies[0],replies[-1])
        self.assertTrue(all(status == 200 for status, _ in replies))
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM receipts').fetchone()[0],1)

    def test_http_retraction_uses_the_original_signing_entry_and_requires_operator(self):
        with running(self.desk) as site:
            self.assertIn('POST /api/admin/retract', ask(site,'/routes')[1]['routes'])
            self.assertEqual(ask(site,'/api/admin/retract',{'draft':'morning-register','effective_at':self.now})[0],401)
            report = follow_changes(self.desk, self.modified)
            self.assertEqual(report['publication']['edition']['generation'],2)
            status, body = ask(site,'/api/admin/retract',{'draft':'late-feed','effective_at':self.now+200},token='terminal-operator')
            self.assertEqual(status,200)
            self.assertEqual(body['edition']['generation'],3)
            self.assertEqual(ask(site,'/api/admin/retract',{'draft':'late-feed','effective_at':self.now+200},token='terminal-operator')[1], body)
            self.now = self.now + 200
            self.assertNotIn('restock-new', {line['identifier'] for line in self.desk.search(
                {'request_id':'post-retract','text':'井框替换','at':self.now,'amount':1,'limit':4,'span_mm':450.0},'reader')['arrival_notices']})

    def test_rollback_must_not_resurrect_suspended_result(self):
        # TRAP-35
        follow_changes(self.desk, self.modified)
        self.now = self.modified['query']['at'] + 1
        self.desk.manage('restore', {'target_generation':1,'expected_generation':2,'effective_at': self.now})
        suspend = [{'kind':'suspend','selector':'category','subject':item['category'],
                    'opens':self.now,'closes':self.now+100,'reason':'site_suspended'}
                   for item in self.sample['catalog']['changes']]
        self.desk.manage('restrictions', {'expected_generation':2,'effective_at':self.now,'rules':suspend})
        result = self.desk.search(self.modified['query'] | {'request_id':'after-restore','at':self.now},'reader')
        self.assertEqual(result['binding']['query_editions']['catalog']['generation'],3)
        self.assertEqual(result['retrieval']['fallback'],'all_candidates_filtered')
        self.assertEqual(result['arrival_notices'],[])

    def test_retracted_batch_feeds_the_next_subscription_from_the_corrected_catalog(self):
        now = self.now
        row = self.sample['catalog']['changes'][0]
        bad_north = dict(row, sequence=2, category='承载等级丙', span_mm=row['span_mm'] + 30.0)
        bad_new = dict(row, identifier='restock-bad', sequence=1, title='检修井盖错批新增',
                       category='承载等级丙', span_mm=row['span_mm'] + 30.0)
        self.desk.manage('stage', dict(self.sample['catalog'], draft='bad-batch', expected_generation=1,
                                       changes=[{'operation':'upsert', **bad_north}, {'operation':'upsert', **bad_new}]))
        self.desk.manage('publish', {'draft':'bad-batch','effective_at':now+10})
        # A later stock report restocks the bad identifier but keeps its frame span.
        self.desk.manage('stage', dict(self.sample['catalog'], draft='stock-report', expected_generation=2,
                                       changes=[{'operation':'upsert', **dict(bad_new, sequence=2, capacity=9)}]))
        self.desk.manage('publish', {'draft':'stock-report','effective_at':now+20})
        self.now = now + 40
        retracted = self.desk.manage('retract', {'draft':'bad-batch','effective_at':now+30})
        self.assertEqual(retracted['edition']['generation'], 4)
        self.assertEqual(sorted(retracted['withdrawn']), ['restock-bad'])
        result = self.desk.search(self.sample['query'] | {'request_id':'after-retraction','at':self.now, 'span_mm':450.0}, 'reader')
        self.assertEqual(result['binding']['query_editions']['catalog']['generation'], 4)
        self.assertEqual([line['identifier'] for line in result['arrival_notices']],
                         ['restock-north', 'restock-central', 'restock-west'])
        # The retried retraction is a single outcome, not a second edition.
        self.assertEqual(self.desk.manage('retract', {'draft':'bad-batch','effective_at':now+30}), retracted)
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute('SELECT COUNT(*) FROM retractions').fetchone()[0], 1)
