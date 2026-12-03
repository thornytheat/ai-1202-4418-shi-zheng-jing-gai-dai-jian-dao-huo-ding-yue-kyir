from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import ReceivedNoticesBinding


OUTPUT = 'arrival_notices'


def assemble(stock_request, stock_request_terms, cover_hits, road_review, restock_notice, binding, lookup):
    restock_notice_payload = restock_notice.describe()
    picks = restock_notice_payload.pop('items')
    return {'request_id': stock_request['request_id'], 'subject': stock_request['subject'], 'as_of': stock_request['at'],
            OUTPUT: picks, 'outcome': restock_notice_payload.pop('status'), 'details': restock_notice_payload, 'eligible_count': len(road_review.accepted),
            'rejected': road_review.reasons, 'retrieval': {'channels': cover_hits.channels, 'fallback': cover_hits.reason, 'diagnostics': cover_hits.diagnostics},
            'query': {'normalized': stock_request_terms.text, 'replacements': stock_request_terms.replacements, 'anchors': stock_request_terms.anchors},
            'context_terms': tuple(dict.fromkeys((*stock_request_terms.terms, *stock_request_terms.context_terms))),
            'referenced_receipt': stock_request.get('from_request') if stock_request_terms.continuation else None,
            'binding': binding.describe(), 'selection': lookup(picks, stock_request, restock_notice_payload)}


def verified(replenishment_result, versions):
    restock_notice_form = replenishment_result['binding']
    holder = ReceivedNoticesBinding(restock_notice_form['query_editions'], restock_notice_form['live_editions'], restock_notice_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return replenishment_result


def event_target(replenishment_result, item, kind):
    if kind == 'zero_results':
        if item or replenishment_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in replenishment_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return replenishment_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(stockbook_transaction, stockkeeper, subject, at, window, kinds, global_events):
    replenishment_result = stockbook_transaction.sql.execute('SELECT kind,item_id,happened FROM actions '
                            'WHERE happened > :floor AND happened <= :ceiling '
                            "AND (:common OR (principal=:principal AND json_extract(extra,'$.subject')=:subject)) "
                            'ORDER BY happened DESC,action_id',
                            dict(floor=max(0,at-window),ceiling=at,common=global_events,principal=stockkeeper,subject=subject))
    from itertools import islice

    relevant = (dict(event) for event in replenishment_result if event['kind'] in kinds)
    return tuple(islice(relevant,4000))


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    restock_notice_chosen = Counter()
    allocated = 0
    for item in picks:
        restock_notice_chosen[item['source']] += 1
        allocated += item['quantity']
    return restock_notice_chosen, allocated


def outcome_view(picks, stock_request, stockbook_data):
    keys = stockbook_data.get('delivery_keys', {})
    return {'notice_spool': [{'key': keys[item['identifier']], 'supplier': item['source'],
                              'arrival_hours': item['signals']['value']} for item in picks]}
