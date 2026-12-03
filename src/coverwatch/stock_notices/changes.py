from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import StockNoticesChange, StockNoticesEntry


def change_feed(stockbook_rows):
    accepted = defaultdict(list)
    restock_notice_rejects = []
    for line, raw in enumerate(many(stockbook_rows, 'changes'), 1):
        try:
            stockbook_row = as_object(raw, 'change')
            cover_reference = key(stockbook_row.get('identifier'), 'identifier')
            operation = stockbook_row.get('operation')
            sequence = whole(stockbook_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            cover = StockNoticesEntry.read(stockbook_row) if operation == 'upsert' else None
            accepted[cover_reference].append(StockNoticesChange(line, cover_reference, sequence, cover))
        except Problem as error:
            restock_notice_rejects.append({'row': line, 'reason': error.code})
    return accepted, restock_notice_rejects


def consolidate(stockbook_rows, stockbook_previous):
    from itertools import groupby

    cover_candidates, faults = change_feed(stockbook_rows)
    revised = stockbook_previous.copy()
    committed = []
    changes = sorted((change for feed in cover_candidates.values() for change in feed),
                     key=lambda change: (change.stock_reference, -change.sequence, change.row))
    for cover_reference, batch in groupby(changes, key=lambda item: item.stock_reference):
        revisions = groupby(batch, key=lambda item: item.sequence)
        serial, newest = next(revisions)
        cover_records = list(newest)
        wanted = cover_records[0].entry
        if len({cover_record.entry for cover_record in cover_records}) > 1:
            faults += [{'row': cover_record.row, 'reason': 'conflicting_change'} for cover_record in cover_records]
            continue
        state = revised.get(cover_reference)
        content = asdict(wanted) if wanted else None
        if state is not None and serial <= state['sequence']:
            known = StockNoticesEntry.from_snapshot(state['entry']) if state['entry'] else None
            if (serial, wanted) != (state['sequence'], known):
                faults.append({'row': cover_records[0].row, 'reason': 'stale_row_sequence'})
        else:
            committed.append(cover_reference)
            revised[cover_reference] = dict(sequence=serial, entry=content)
    return revised, sorted(faults, key=lambda item: item['row']), committed


def restore_heads(prior, latest):
    restored = {}
    for cover_reference in sorted(prior.keys() | latest.keys()):
        present = latest.get(cover_reference, {'sequence': 0, 'entry': None})
        historical = prior.get(cover_reference, {'sequence': 0, 'entry': None})
        # Feed sequence is monotone even when the visible content is restored.
        restored[cover_reference] = {'sequence': max(present['sequence'], historical['sequence']),
                                'entry': historical['entry']}
    return restored


def visible_entries(stockbook_version):
    source = stockbook_version.value or {}
    return tuple(StockNoticesEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
