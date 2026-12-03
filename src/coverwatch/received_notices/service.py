import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import ReceivedNoticesAction


class ReceivedNoticesReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, stock_request):
        # An omitted time stays absent from the retry signature.
        return fingerprint(stock_request)

    def cached(self, stockbook_transaction, stockkeeper, request_id, digest, editions):
        stockbook_previous = stockbook_transaction.receipt(stockkeeper, request_id)
        if stockbook_previous is None:
            return None
        token, replenishment_result = stockbook_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(replenishment_result, editions)

    def retrieve(self, stockbook_transaction, stockkeeper, request_id, editions):
        stored = stockbook_transaction.receipt(stockkeeper, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, stockbook_transaction, stockkeeper, stock_request, digest, stock_request_terms, cover_hits, road_review, restock_notice, binding):
        replenishment_result = assemble(stock_request, stock_request_terms, cover_hits, road_review, restock_notice, binding, outcome_view)
        stockbook_transaction.save_receipt(stockkeeper, stock_request['request_id'], digest, replenishment_result)
        return json.loads(encoded(replenishment_result))

    def recheck(self, stockbook_transaction, replenishment_result, stockkeeper, now, stockbook, road_constraints):
        saved = {line['identifier'] for line in replenishment_result['arrival_notices']}
        if not saved:
            return replenishment_result
        generation = replenishment_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = stockbook.at(stockbook_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = stockbook.at(stockbook_transaction, replenishment_result['as_of'])[1]
        targets = tuple(cover for cover in current_entries if cover.stock_reference in saved)
        frame_width_permitted = road_constraints.covers(stockbook_transaction, stockkeeper, targets, now)
        if saved != frame_width_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return replenishment_result

    def history(self, stockbook_transaction, stockkeeper, subject, at):
        return occurrences(stockbook_transaction, stockkeeper, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, stockbook_transaction, stockkeeper, raw, time, editions, recheck):
        action = ReceivedNoticesAction.read(raw)
        if self.settings['shared_history'] and stockkeeper not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        stockbook_previous = stockbook_transaction.action(stockkeeper, action.action_id)
        if stockbook_previous is not None:
            if json.loads(stockbook_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': stockbook_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(stockbook_transaction, stockkeeper, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        frame_width_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        stockbook_transaction.save_action(stockkeeper, action.action_id, action.request_id, frame_width_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name')})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}
