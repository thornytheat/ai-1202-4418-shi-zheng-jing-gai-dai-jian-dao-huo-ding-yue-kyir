from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, ArrivalFeedFeature, ArrivalFeedObservation


def reconcile(existing, supplied):
    stockbook_rows = {item.unique_key: item for item in (ArrivalFeedObservation(**raw) for raw in existing)}
    retired = []
    grouped = defaultdict(list)
    for line, raw in enumerate(many(supplied, 'rows'), 1):
        try:
            lead_time_sample = ArrivalFeedObservation.read(raw)
            grouped[lead_time_sample.unique_key].append((line, lead_time_sample))
        except Problem as error:
            retired.append({'row': line, 'reason': error.code})
    for cover_reference, group in grouped.items():
        first = group[0][1]
        existing_row = stockbook_rows.get(cover_reference)
        if (existing_row and existing_row != first) or any(item != first for _, item in group[1:]):
            retired.extend({'row': line, 'reason': 'conflicting_observation'} for line, _ in group)
            continue
        stockbook_rows[cover_reference] = first
    return [asdict(stockbook_rows[cover_reference]) for cover_reference in sorted(stockbook_rows)], sorted(retired, key=lambda x: x['row'])


def normalized(stockbook_row, settings):
    if stockbook_row.schema == 2 and stockbook_row.unit == CURRENT:
        lead_time_value = stockbook_row.value
    elif stockbook_row.schema == 1 and stockbook_row.unit == LEGACY:
        lead_time_value = stockbook_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= lead_time_value <= settings['signal_max']:
        return None
    return round(lead_time_value, 8)


def select(stockbook_history, at, lead_time_baseline, settings):
    published = tuple(filter(lambda stockbook_row: stockbook_row.received <= at and stockbook_row.sampled <= at, stockbook_history))
    boundary = at - settings['feature_ttl']
    if all(item.sampled <= boundary for item in published):
        reason = 'expired_observation' if published else 'no_observation_as_of'
        return ArrivalFeedFeature(lead_time_baseline, 'baseline', None, reason)
    distribution = [(item, normalized(item,settings)) for item in published if item.sampled > boundary]
    valid = [(item, float(estimate)) for item, estimate in distribution if estimate is not None]
    if valid:
        return live_feature(valid,at,settings)
    return ArrivalFeedFeature(lead_time_baseline,'baseline',None,'incompatible_schema')


def live_feature(usable, at, settings):
    from math import exp2, fsum

    distinct = {}
    for stockbook_row, lead_time_value in sorted(usable, key=lambda item: (item[0].sampled, item[0].received, item[0].schema, item[0].origin)):
        distinct[stockbook_row.sampled] = (stockbook_row, lead_time_value)
    restock_notice_issued = [distinct[sample] for sample in sorted(distinct, reverse=True)[:3]]
    newest = restock_notice_issued[0][0].sampled
    weighted = [exp2(-(newest - stockbook_row.sampled) / settings['half_life']) for stockbook_row, _ in restock_notice_issued]
    aggregate = fsum(lead_time_value * weight for (_, lead_time_value), weight in zip(restock_notice_issued, weighted)) / fsum(weighted)
    return ArrivalFeedFeature(round(aggregate, 8), 'weighted', at - newest, None,
                   tuple((stockbook_row.origin, stockbook_row.sampled) for stockbook_row, _ in restock_notice_issued))


def partition_observations(stockbook_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    cover_candidates = {cover.stock_reference: [] for cover in requested}
    for snapshot in stockbook_version.value or ():
        cover_ref = snapshot['stock_reference']
        if cover_ref in cover_candidates:
            cover_candidates[cover_ref].append(ArrivalFeedObservation(**snapshot))
    return cover_candidates


def selection_counts(lead_time_signals):
    active = {key: lead_time_feature for key, lead_time_feature in lead_time_signals.items() if lead_time_feature.reason is None}
    unavailable = [key for key in sorted(lead_time_signals) if key not in active]
    report = {'supplier_arrival_unconfirmed': unavailable}
    report['replenishment_eta_hours'] = max((item.value for item in active.values()),default=None)
    hours = [(reading.value,key) for key,reading in active.items()]
    span = min(hours,default=None)
    report['next_warehouse_confirmation'] = {'hours':span[0],'item':span[1]} if span else None
    schedule = {'today':0,'tomorrow':0,'later':0}
    for eta, _ in hours:
        schedule['today' if eta<12 else ('tomorrow' if eta<36 else 'later')] += 1
    report['arrival_horizon'] = schedule
    return report


def freshness(lead_time_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(lead_time_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}
