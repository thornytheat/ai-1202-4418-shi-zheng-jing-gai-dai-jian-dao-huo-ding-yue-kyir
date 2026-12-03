from dataclasses import replace
from time import time

from .storage import RestockLedger, Problem, as_object, fingerprint, key, number, whole
from .cover_aliases.service import CoverAliasesRewriter
from .stock_notices.service import StockNoticesCatalog
from .road_specs.contracts import RoadSpecsDemand
from .road_specs.service import RoadSpecsRestrictions
from .replacement_search.service import ReplacementSearchFinder
from .arrival_feed.service import ArrivalFeedObservations, freshness, selection_counts
from .subscription_order.service import SubscriptionOrderDeskDecision
from .received_notices.contracts import ReceivedNoticesBinding
from .received_notices.service import ReceivedNoticesReceipts



class RestockDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = RestockLedger(path)
        self.rewrite = CoverAliasesRewriter()
        self.catalog = StockNoticesCatalog()
        self.policies = RoadSpecsRestrictions(settings)
        self.finder = ReplacementSearchFinder(settings)
        self.features = ArrivalFeedObservations(settings)
        self.decider = SubscriptionOrderDeskDecision(settings)
        self.receipts = ReceivedNoticesReceipts(settings)
        self.experiments = None
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'retract': self.catalog.retract,
                         'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, restock_notice_form):
        road_endpoint = self.commands.get(action)
        if road_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as stockbook_transaction:
            return road_endpoint(stockbook_transaction, as_object(restock_notice_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as stockbook_transaction:
            now = self.clock()
            return {cover_name: {'active': stockbook_transaction.edition(cover_name, at=now).marker, 'head': stockbook_transaction.edition(cover_name).marker}
                    for cover_name in self.streams}

    def _live(self, stockbook_transaction, now):
        live = {cover_name: stockbook_transaction.edition(cover_name, at=now).marker for cover_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, restock_notice_form, now):
        stockbook_data = as_object(restock_notice_form, 'query')
        frame_width_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'span_mm', 'from_request', 'experiment'}
        unknown = sorted(stockbook_data.keys() - frame_width_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        replenishment_result = {cover_name: key(stockbook_data[cover_name], cover_name) for cover_name in ('scope', 'district', 'category', 'from_request', 'experiment') if cover_name in stockbook_data}
        replenishment_result['request_id'] = key(stockbook_data.get('request_id'), 'request_id')
        replenishment_result['subject'] = key(stockbook_data.get('subject', replenishment_result['request_id']), 'subject')
        replenishment_result['text'] = key(stockbook_data.get('text'), 'text', 420)
        replenishment_result['limit'] = whole(stockbook_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        replenishment_result['amount'] = whole(stockbook_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'span_mm' in stockbook_data:
            replenishment_result['span_mm'] = number(stockbook_data['span_mm'], 'span_mm')
        if 'at' in stockbook_data:
            replenishment_result['at'] = whole(stockbook_data['at'], 'at', high=now)
        return replenishment_result

    def search(self, restock_notice_form, stockkeeper):
        stockkeeper = key(stockkeeper, 'actor')
        with self.ledger.transaction(writing=True) as stockbook_transaction:
            now = self.clock()
            stock_request = self._request(restock_notice_form, now)
            digest = self.receipts.request_key(stock_request)
            stock_request.setdefault('at', now)
            live = self._live(stockbook_transaction, now)
            existing = self.receipts.cached(stockbook_transaction, stockkeeper, stock_request['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(stockbook_transaction, existing, stockkeeper, now, self.catalog, self.policies)
            return self.execute(stockbook_transaction, stockkeeper, stock_request, now, live, digest)

    def candidates_at(self, stockbook_transaction, stock_request_demand, as_of, now):
        stockbook_version, cover_entries = self.catalog.at(stockbook_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(stockbook_transaction, stock_request_demand.actor, cover_entries, now)
            cover_entries = tuple(item for item in cover_entries if item.stock_reference in permitted)
            if self.settings['citations']:
                delivery_current = {item.stock_reference: item for item in self.catalog.at(stockbook_transaction, now)[1]}
                cover_entries = tuple(item for item in cover_entries if delivery_current.get(item.stock_reference) == item)
        return stockbook_version, cover_entries

    def execute(self, stockbook_transaction, stockkeeper, stock_request, now, live, digest):
        at = stock_request['at']
        stockbook_history = ()
        if 'from_request' in stock_request:
            earlier = self.receipts.retrieve(stockbook_transaction, stockkeeper, stock_request['from_request'], live)
            if earlier['as_of'] > at or earlier['subject'] != stock_request['subject']:
                raise Problem('invalid_conversation', 'prior turn belongs to another subject or later time', 409)
            self.receipts.recheck(stockbook_transaction, earlier, stockkeeper, now, self.catalog, self.policies)
            stockbook_history = earlier['context_terms']
        words = self.rewrite.prepare(stockbook_transaction, stock_request, at, stockbook_history)
        stock_request_demand = RoadSpecsDemand.read(stock_request, stockkeeper)
        catalog_version, cover_entries = self.candidates_at(stockbook_transaction, stock_request_demand, at, now)
        guarded = self.policies.apply(stockbook_transaction, cover_entries, words, stock_request_demand, at)
        ancestry = {'catalog': catalog_version, 'lexicon': words.edition, 'restrictions': guarded.edition}
        cover_hits = self.finder.search(words, guarded.accepted, ancestry)
        names = {cover_candidate.stock_reference for cover_candidate in cover_hits.matches}
        matched_entries = tuple(cover for cover in guarded.accepted if cover.stock_reference in names)
        ancestry['observations'], lead_time_signals = self.features.at(stockbook_transaction, matched_entries, at)
        delivery_current = self.receipts.history(stockbook_transaction, stockkeeper, stock_request['subject'], at)
        control = self.experiments.assignment(stockbook_transaction, stock_request, stock_request_demand, at, now) if self.experiments is not None else None
        restock_notice_selection = self.decider.choose(matched_entries, cover_hits.matches, lead_time_signals, words, stock_request_demand, stock_request, at, delivery_current, control)
        if self.experiments is not None and restock_notice_selection.lines:
            ancestry['experiments'] = live['experiments']
            self.experiments.log_display(stockbook_transaction, control, restock_notice_selection.details['routing'], now)
        restock_notice_selection.details['signal_summary'] = selection_counts(lead_time_signals)
        restock_notice_selection.details['signal_freshness'] = freshness(lead_time_signals,self.settings['feature_ttl'])
        binding = ReceivedNoticesBinding(ancestry, live, cover_hits.context_key)
        return self.receipts.write(stockbook_transaction, stockkeeper, stock_request, digest, words, cover_hits, guarded, restock_notice_selection, binding)

    def receipt(self, stockkeeper, request_id):
        with self.ledger.transaction() as stockbook_transaction:
            now = self.clock()
            replenishment_result = self.receipts.retrieve(stockbook_transaction, stockkeeper, key(request_id, 'request_id'), self._live(stockbook_transaction, now))
            return self.receipts.recheck(stockbook_transaction, replenishment_result, stockkeeper, now, self.catalog, self.policies)

    def feedback(self, stockkeeper, restock_notice_form):
        with self.ledger.transaction(writing=True) as stockbook_transaction:
            now = self.clock()
            return self.receipts.feedback(stockbook_transaction, stockkeeper, restock_notice_form, now, self._live(stockbook_transaction, now),
                                          lambda replenishment_result: self.receipts.recheck(stockbook_transaction, replenishment_result, stockkeeper, now, self.catalog, self.policies))
