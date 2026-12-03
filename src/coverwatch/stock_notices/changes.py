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


# The frame span (and the load class it travels with) is what the supplier has
# to co-sign.  It is the field a retraction cannot safely inherit from a bad
# batch, so later corrections are judged mainly on it.
SPEC_FIELDS = ('frame_span_mm', 'bearing_class')


def _state(table, cover_reference):
    return table.get(cover_reference) or {'sequence': 0, 'entry': None}


def retract_snapshot(before, bad, latest):
    """Restore what a bad batch changed, judged against the current head.

    - An identifier the bad batch alone touched goes back to its pre-issuance
      content (or away entirely when the bad batch introduced it).
    - When a later edition changed the same identifier, only the fields whose
      value actually differs from the bad batch survive as corrections.  Every
      field still carrying the bad batch's value is reverted to the
      pre-issuance value, so a later stock report cannot smuggle the bad frame
      span back into the catalog.
    - An identifier introduced by the bad batch has no trusted pre-issuance
      value.  It is only reinstated when the later report re-verified the
      frame span/load class; otherwise it is withdrawn.
    """
    before = before or {}
    bad = bad or {}
    latest = latest or {}
    revised = dict(latest)
    restored, withdrawn, corrections = [], [], []
    touched = sorted(ref for ref in bad if _state(bad, ref)['entry'] != _state(before, ref)['entry'])
    for cover_reference in touched:
        bad_state = _state(bad, cover_reference)
        before_entry = _state(before, cover_reference)['entry']
        latest_entry = _state(latest, cover_reference)['entry']
        sequence = max(bad_state['sequence'], _state(latest, cover_reference)['sequence'])
        if latest_entry == bad_state['entry']:
            # Nothing after the bad batch changed this identifier: undo it.
            revised[cover_reference] = {'sequence': sequence, 'entry': before_entry}
            (restored if before_entry is not None else withdrawn).append(cover_reference)
            continue
        if latest_entry is None:
            # A later edition withdrew it on its own: never resurrect.
            continue
        if bad_state['entry'] is None:
            # The bad batch withdrew it and a later edition re-added it: that
            # is a genuine later correction, not bad-batch content.
            corrections.append(cover_reference)
            continue
        bad_entry = bad_state['entry']
        fields = (set(before_entry or ()) | set(bad_entry) | set(latest_entry))
        if before_entry is None:
            # Introduced by the bad batch: spec must be re-verified to return.
            spec_trusted = {field: latest_entry.get(field) for field in SPEC_FIELDS} != {
                field: bad_entry.get(field) for field in SPEC_FIELDS}
            if not spec_trusted:
                revised[cover_reference] = {'sequence': sequence, 'entry': None}
                withdrawn.append(cover_reference)
            else:
                corrections.append(cover_reference)
            continue
        entry = dict(latest_entry)
        for field in fields:
            if bad_entry.get(field) == before_entry.get(field):
                continue  # the bad batch did not own this field
            if latest_entry.get(field) == bad_entry.get(field):
                # Still the bad batch's value: fall back to what was signed before.
                if field in before_entry:
                    entry[field] = before_entry[field]
                else:
                    entry.pop(field, None)
        if entry == latest_entry:
            corrections.append(cover_reference)
        else:
            restored.append(cover_reference)
            revised[cover_reference] = {'sequence': sequence, 'entry': entry}
    return revised, restored, withdrawn, corrections


def replay_over_retractions(stockbook_transaction, baseline, snapshot, regions, head=None):
    """Replay a draft onto the retracted catalog head.

    ``regions`` are ``(origin, ticket, adjudicated)`` retractions that landed
    after the draft's base.  Each identifier a retraction adjudicated keeps
    the trusted head value, so an unrelated draft can neither resurrect nor
    undo it.  The rest come from this draft where it actually changed them
    relative to its base, and from the head otherwise.
    """
    head = dict(head if head is not None else stockbook_transaction.edition('catalog').value or {})
    base = dict(stockbook_transaction.edition('catalog', generation=baseline).value or {})
    adjudicated = set()
    for _, _, names in regions:
        adjudicated |= set(names)
    merged = dict(head)
    for cover_reference in sorted(snapshot):
        if cover_reference in adjudicated or snapshot[cover_reference] == base.get(cover_reference):
            continue
        merged[cover_reference] = {
            'sequence': max(snapshot[cover_reference]['sequence'], _state(head, cover_reference)['sequence']),
            'entry': snapshot[cover_reference]['entry'],
        }
    return merged


def visible_entries(stockbook_version):
    source = stockbook_version.value or {}
    return tuple(StockNoticesEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
