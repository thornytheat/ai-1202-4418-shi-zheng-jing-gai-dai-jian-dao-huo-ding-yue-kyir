from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class StockNoticesCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, stockbook_transaction, restock_notice_form):
        cover_ref = key(restock_notice_form.get('draft'),'draft')
        parent = whole(restock_notice_form.get('expected_generation'),'expected_generation')
        frame_width_target = stockbook_transaction.edition('catalog',generation=parent)
        if frame_width_target.generation != parent:
            raise Problem('unknown_generation',str(parent),404)
        ledger = stockbook_transaction.edition('catalog').generation
        if parent != ledger and stockbook_transaction.sql.execute('SELECT draft_id FROM drafts WHERE draft_id=?',(cover_ref,)).fetchone() is None:
            raise Problem('stale_generation',f'catalog head is {ledger}',409)
        stored, faults, members = consolidate(restock_notice_form.get('changes'),frame_width_target.value or {})
        review = {'updates':members,'snapshot':stored,'refused':faults}
        stockbook_transaction.draft(cover_ref,parent,review)
        return {'base':parent,'draft':cover_ref,'updated':members,'rejected':faults}

    def publish(self, stockbook_transaction, restock_notice_form):
        key_ = key(restock_notice_form.get('draft'),'draft')
        timestamp = whole(restock_notice_form.get('effective_at'),'effective_at')
        baseline, proposal, issued = stockbook_transaction.prepared(key_)
        if issued is None:
            if proposal['updates']:
                stockbook_version = stockbook_transaction.append('catalog',baseline,timestamp,proposal['snapshot'])
                stockbook_transaction.mark_promoted(key_,stockbook_version.generation)
            else:
                raise Problem('no_catalog_changes','empty publication is invalid',409)
        else:
            stockbook_version = stockbook_transaction.edition('catalog',generation=issued)
            if timestamp != stockbook_version.starts:
                raise Problem('publication_conflict',key_,409)
        return dict(draft=key_,edition=stockbook_version.marker)

    def restore(self, stockbook_transaction, restock_notice_form):
        desired = whole(restock_notice_form.get('target_generation'), 'target_generation', 1)
        baseline = stockbook_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = stockbook_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        stockbook_edition = stockbook_transaction.append('catalog', restock_notice_form.get('expected_generation'), restock_notice_form.get('effective_at'), head)
        return {'restored_from': desired, 'edition': stockbook_edition.marker}

    def at(self, stockbook_transaction, at):
        stockbook_version = stockbook_transaction.edition('catalog', at=at)
        return stockbook_version.marker, self.snapshots.load(stockbook_version)
