from .history import freshness, partition_observations, reconcile, select, selection_counts


class ArrivalFeedObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, stockbook_transaction, restock_notice_form):
        latest = stockbook_transaction.edition('observations')
        stockbook_rows, restock_notice_rejects = reconcile(latest.value or (), restock_notice_form.get('rows'))
        actual = stockbook_transaction.append('observations', restock_notice_form.get('expected_generation'), restock_notice_form.get('effective_at'), stockbook_rows)
        return {'edition': actual.marker, 'stored': len(stockbook_rows), 'rejected': restock_notice_rejects}

    def at(self, stockbook_transaction, cover_entries, as_of):
        stockbook_edition = stockbook_transaction.edition('observations',at=as_of)
        baselines = dict((item.stock_reference,item.fallback_arrival_hours) for item in cover_entries)
        available = partition_observations(stockbook_edition,cover_entries)
        results = dict((cover_ref,select(available[cover_ref],as_of,default,self.settings)) for cover_ref,default in baselines.items())
        return stockbook_edition.marker, results
