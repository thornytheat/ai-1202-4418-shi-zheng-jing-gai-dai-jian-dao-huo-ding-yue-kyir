from math import isfinite

from ..storage import Problem
from .contracts import SubscriptionOrderCandidate, SubscriptionOrderDecisionInput
from .selection import explain, plan


class SubscriptionOrderDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, cover_entries, cover_hits, lead_time_signals, inquiry, stock_request_demand, stock_request, at, subscription_events, control=None):
        by_identifier = {cover.stock_reference: cover for cover in cover_entries}
        cover_candidates = []
        for match in cover_hits:
            item = by_identifier.get(match.stock_reference)
            lead_time_feature = lead_time_signals.get(match.stock_reference)
            if item is None or lead_time_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            cover_candidates.append(SubscriptionOrderCandidate(item, match, lead_time_feature))
        environment = SubscriptionOrderDecisionInput(inquiry, stock_request_demand, at, stock_request['limit'], stock_request['subject'],
                                    stock_request['request_id'], tuple(subscription_events), control or {})
        restock_notice_selection = plan(tuple(cover_candidates), environment, self.settings)
        self.validate(restock_notice_selection, by_identifier, environment)
        restock_notice_selection.details['allocation_notes'] = explain(restock_notice_selection, cover_candidates, environment)
        return restock_notice_selection

    def validate(self, plan_result, indexed, stock_request):
        line_refs = [line.candidate.stock_reference for line in plan_result.lines]
        if len(line_refs) > stock_request.limit or len(line_refs) > len(set(line_refs)):
            raise Problem('invalid_selection_count','invalid or repeated line count',409)
        limit = stock_request.demand.amount if self.settings.get('collective_amount') else sum(indexed[key].in_stock for key in line_refs)
        for replenishment_result in plan_result.lines:
            if replenishment_result.quantity <= 0 or replenishment_result.quantity > indexed[replenishment_result.candidate.stock_reference].in_stock:
                raise Problem('invalid_selection_quantity','supply is outside catalog bounds',409)
            if not isfinite(replenishment_result.candidate.feature.value):
                raise Problem('invalid_selection_quantity','invalid feature',409)
            limit -= replenishment_result.quantity
        if limit < 0:
            raise Problem('invalid_selection_quantity','inventory allocation above demand',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.stock_reference for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            cover_ref = span['identifier']
            cover = indexed.get(cover_ref)
            if cover is None or cover.compatibility_notes[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(cover_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
