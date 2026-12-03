from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import RoadSpecsGate, RoadSpecsReview
from .eligibility import prefilter


def compiled_gates(stockbook_rows):
    warnings = []
    parsed = []
    for position, stockbook_row in enumerate(many(stockbook_rows, 'rules'), 1):
        try:
            gate = RoadSpecsGate.read(stockbook_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    from collections import defaultdict

    intervals = defaultdict(list)
    for clause in parsed:
        band = intervals[(clause.kind,clause.selector,clause.subject,clause.reason)]
        band.extend(((clause.stocked_since, 1), (clause.reserved_until, -1)))
    replenishment_result = []
    for (kind,selector,subject,reason), subscription_events in sorted(intervals.items()):
        live = 0
        for epoch, increment in sorted(subscription_events, key=lambda pair:(pair[0],-pair[1])):
            if live == 0:
                begin = epoch
            live += increment
            if live == 0:
                replenishment_result.append(RoadSpecsGate(selector,subject,kind,begin,epoch,reason))
    return replenishment_result, warnings



class RoadSpecsRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, stockbook_transaction, restock_notice_form):
        rules = restock_notice_form.get('rules')
        parsed, restock_notice_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if restock_notice_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {restock_notice_rejects}')
        stockbook_edition = stockbook_transaction.append('restrictions', restock_notice_form.get('expected_generation'), restock_notice_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': stockbook_edition.marker, 'rules': len(parsed), 'rejected': restock_notice_rejects}

    def apply(self, stockbook_transaction, cover_entries, stock_request_terms, stock_request_demand, at):
        stockbook_edition = stockbook_transaction.edition('restrictions', at=at)
        gates = tuple(RoadSpecsGate(**rule) for rule in stockbook_edition.value or ())
        restock_notice_issued, restock_notice_rejects = prefilter(cover_entries, gates, stock_request_terms, stock_request_demand, at, self.settings)
        return RoadSpecsReview(restock_notice_issued, restock_notice_rejects, stockbook_edition.marker)

    def covers(self, stockbook_transaction, stockkeeper_principal, cover_entries, at):
        from .eligibility import active_policy, blocked

        stored = stockbook_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(RoadSpecsGate(**stockbook_row) for stockbook_row in stored.value or ()), at, stockkeeper_principal)
        return {cover.stock_reference for cover in cover_entries if cover.stocked_since <= at < cover.reserved_until and
                grants.intersection(cover.subscriber_groups) and not blocked(cover, suspended)}
