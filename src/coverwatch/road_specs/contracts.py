from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole


@dataclass(frozen=True)
class RoadSpecsGate:
    selector: str
    subject: str
    kind: str
    stocked_since: int
    reserved_until: int
    reason: str

    @classmethod
    def read(cls, raw):
        stockbook_row = as_object(raw, 'restriction')
        selector = stockbook_row.get('selector')
        kind = stockbook_row.get('kind')
        if selector not in ('identifier', 'source', 'district', 'category', 'audience'):
            raise Problem('unknown_selector', 'restriction selector is not recognized')
        if (kind not in ('suspend', 'allow') or (selector == 'audience') != (kind == 'allow')):
            raise Problem('unknown_rule', 'allow rules require audience and suspension requires a catalog selector')
        opens = whole(stockbook_row.get('opens'), 'opens')
        closes = whole(stockbook_row.get('closes'), 'closes')
        if opens >= closes:
            raise Problem('invalid_window', 'restriction must have a positive interval')
        return cls(selector, key(stockbook_row.get('subject'), 'subject'), kind, opens, closes,
                   key(stockbook_row.get('reason'), 'reason'))


@dataclass(frozen=True)
class RoadSpecsDemand:
    stock_district: str | None
    bearing_class: str | None
    amount: int
    frame_span_mm: float | None
    actor: str

    @classmethod
    def read(cls, raw, stockkeeper):
        district = key(raw['district'], 'district') if 'district' in raw else None
        category = key(raw['category'], 'category') if 'category' in raw else None
        amount = whole(raw.get('amount', 1), 'amount', 1, 100_000)
        measure = number(raw['span_mm'], 'span_mm') if 'span_mm' in raw else None
        return cls(district, category, amount, measure, stockkeeper)


@dataclass(frozen=True)
class RoadSpecsReview:
    accepted: tuple
    reasons: dict[str, int]
    edition: dict
