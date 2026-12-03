from collections import Counter, defaultdict

from ..cover_aliases.contracts import fold


def active_policy(gates, at, stockkeeper):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.stocked_since <= at < gate.reserved_until:
            continue
        if gate.kind == 'allow':
            stockkeeper_principal, role = gate.subject.split(':', 1)
            if stockkeeper_principal == stockkeeper:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(cover, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for cover_name in ('identifier', 'source', 'district', 'category'):
        cover_hits = policies.get((cover_name, getattr(cover, {'identifier': 'stock_reference', 'district': 'stock_district', 'category': 'bearing_class'}.get(cover_name, cover_name))))
        if cover_hits:
            return sorted(cover_hits)[0]
    return None


def prefilter(cover_entries, gates, stock_request_terms, stock_request_demand, at, settings):
    viewer, lock_table = active_policy(gates, at, stock_request_demand.actor)
    by_result = defaultdict(list)
    for cover_record in cover_entries:
        scopes = set(cover_record.subscriber_groups)
        if scopes & viewer:
            suspension = blocked(cover_record, lock_table)
            if suspension is None:
                suspension = structural_reason(cover_record, stock_request_demand, stock_request_terms, at)
            if suspension is None:
                suspension = domain_reason(cover_record, stock_request_demand, settings)
            by_result[suspension].append(cover_record)
    inventory = tuple(by_result.pop(None, ()))
    return inventory, {cause: len(by_result[cause]) for cause in sorted(by_result)}


def structural_reason(cover, stock_request_demand, stock_request_terms, at):
    if not cover.stocked_since <= at < cover.reserved_until:
        return 'window_closed'
    if stock_request_demand.stock_district and cover.stock_district != stock_request_demand.stock_district:
        return 'district_mismatch'
    if stock_request_demand.bearing_class and cover.bearing_class != stock_request_demand.bearing_class:
        return 'category_mismatch'
    if cover.in_stock <= 0:
        return 'no_capacity'
    source = fold(' '.join((cover.stock_reference, cover.replacement_label, cover.compatibility_notes, *cover.cover_series)))
    if stock_request_terms.anchors and not all(anchor in source for anchor in stock_request_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in stock_request_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(cover, stock_request_demand, settings):
    if 'supplier_disputed' in cover.stock_flags:
        return 'stock_signoff_disputed'
    if stock_request_demand.frame_span_mm is not None and abs(cover.frame_span_mm - stock_request_demand.frame_span_mm) > settings['measurement_tolerance']:
        return 'frame_span_mismatch'
    return None
