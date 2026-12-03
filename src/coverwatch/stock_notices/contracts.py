from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'span_mm'


def words(stockbook_row, field, default=None):
    supplied = stockbook_row.get(field, [] if default is None else default)
    return tuple(sorted({key(lead_time_value, field) for lead_time_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class StockNoticesEntry:
    stock_reference: str
    replacement_label: str
    compatibility_notes: str
    source: str
    stock_district: str
    bearing_class: str
    cover_series: tuple[str, ...]
    subscriber_groups: tuple[str, ...]
    stocked_since: int
    reserved_until: int
    in_stock: int
    frame_span_mm: float
    fallback_arrival_hours: float
    supplier_grade: float
    stock_flags: tuple[str, ...]
    supplier_pool: str

    @classmethod
    def read(cls, raw):
        stockbook_row = as_object(raw, 'catalog entry')
        opens = whole(stockbook_row.get('opens'), 'opens')
        closes = whole(stockbook_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            stock_reference=key(stockbook_row.get('identifier'), 'identifier'), replacement_label=key(stockbook_row.get('title'), 'title', 240),
            compatibility_notes=key(stockbook_row.get('detail'), 'detail', 3000), source=key(stockbook_row.get('source'), 'source'),
            stock_district=key(stockbook_row.get('district'), 'district'), bearing_class=key(stockbook_row.get('category'), 'category'),
            cover_series=words(stockbook_row, 'tags'), subscriber_groups=words(stockbook_row, 'audience', ['public']),
            stocked_since=opens, reserved_until=closes, in_stock=whole(stockbook_row.get('capacity'), 'capacity', 0, 1_000_000),
            frame_span_mm=number(stockbook_row.get(MEASURE), MEASURE), fallback_arrival_hours=number(stockbook_row.get('fallback'), 'fallback'),
            supplier_grade=number(stockbook_row.get('quality'), 'quality', 0.0, 1.0), stock_flags=words(stockbook_row, 'flags'),
            supplier_pool=key(stockbook_row.get('partner', stockbook_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, stockbook_row):
        return cls(**(stockbook_row | {field: tuple(stockbook_row[field]) for field in ('cover_series', 'subscriber_groups', 'stock_flags')}))


@dataclass(frozen=True)
class StockNoticesChange:
    row: int
    stock_reference: str
    sequence: int
    entry: StockNoticesEntry | None
