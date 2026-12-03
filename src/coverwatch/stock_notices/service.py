from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, replay_over_retractions, restore_heads, retract_snapshot, visible_entries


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
        if stockbook_transaction.retraction(key_) is not None:
            # A batch that has been retracted can never be re-published as-is.
            raise Problem('draft_retracted', key_, 409)
        if issued is None:
            if proposal['updates']:
                stockbook_version = self._land(stockbook_transaction, key_, baseline, proposal, timestamp)
            else:
                raise Problem('no_catalog_changes','empty publication is invalid',409)
        else:
            stockbook_version = stockbook_transaction.edition('catalog',generation=issued)
            if timestamp != stockbook_version.starts:
                raise Problem('publication_conflict',key_,409)
        return dict(draft=key_,edition=stockbook_version.marker)

    def _land(self, stockbook_transaction, cover_reference, baseline, proposal, timestamp):
        """Publish a draft, letting it ride over retractions issued since its base."""
        head = stockbook_transaction.edition('catalog').generation
        snapshot = proposal['snapshot']
        if baseline != head:
            regions = stockbook_transaction.retracted_regions(baseline, head)
            undone = set()
            for origin, ticket, _ in regions:
                # Both the bad issuance and the retraction that removed it.
                undone.update((origin, ticket))
            if set(range(baseline + 1, head + 1)) - undone:
                raise Problem('stale_generation', f'catalog head is {head}', 409)
            # Only retractions intervened: unrelated identifiers still go live
            # at the scheduled time, so replay this draft on the retracted head.
            # Every identifier a retraction adjudicated keeps the trusted
            # value; the rest come from this draft when it actually changed it.
            snapshot = replay_over_retractions(stockbook_transaction, baseline, snapshot, regions)
            expected = head
        else:
            expected = baseline
        stockbook_version = stockbook_transaction.append('catalog', expected, timestamp, snapshot)
        stockbook_transaction.mark_promoted(cover_reference, stockbook_version.generation)
        return stockbook_version

    def retract(self, stockbook_transaction, restock_notice_form):
        """Withdraw a bad issuance and restore what it alone changed.

        The bad batch is addressed by its draft id, so the same retry is a
        single outcome even when the catalog head moved on in between.
        """
        cover_ref = key(restock_notice_form.get('draft'), 'draft')
        timestamp = whole(restock_notice_form.get('effective_at'), 'effective_at')
        if 'expected_generation' in restock_notice_form:
            expected = whole(restock_notice_form.get('expected_generation'), 'expected_generation')
        else:
            expected = None
        stored = stockbook_transaction.retraction(cover_ref)
        if stored is not None:
            # One retraction per bad batch: a retry replays the stored outcome
            # without appending another edition, even if more editions landed.
            stockbook_version = stockbook_transaction.edition('catalog', generation=stored['ticket'])
            return {'draft': cover_ref, 'retraction': True, 'edition': stockbook_version.marker,
                    'restored': stored['outcome']['restored'], 'withdrawn': stored['outcome']['withdrawn'],
                    'corrections': stored['outcome']['corrections']}
        base, proposal, issued = stockbook_transaction.prepared(cover_ref)
        if issued is None:
            raise Problem('draft_not_issued', cover_ref, 409)
        latest = stockbook_transaction.edition('catalog')
        if expected is not None and expected != latest.generation:
            raise Problem('stale_generation', f'catalog head is {latest.generation}', 409)
        bad = stockbook_transaction.edition('catalog', generation=issued).value or {}
        signed = stockbook_transaction.edition('catalog', generation=base).value or {}
        # Judge the bad batch against the current head: a later batch staged
        # on it may have corrected a field (kept) or merely carried the bad
        # frame span along (reverted).
        snapshot, restored, withdrawn, corrections = retract_snapshot(signed, bad, latest.value or {})
        outcome = {'restored': restored, 'withdrawn': withdrawn, 'corrections': corrections}
        stockbook_version = stockbook_transaction.append('catalog', latest.generation, timestamp, snapshot)
        stockbook_transaction.save_retraction(cover_ref, timestamp, stockbook_version.generation, issued, outcome)
        return {'draft': cover_ref, 'retraction': True, 'edition': stockbook_version.marker, **outcome}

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
