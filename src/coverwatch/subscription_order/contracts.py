from dataclasses import dataclass, field


@dataclass(frozen=True)
class SubscriptionOrderCandidate:
    entry: object
    match: object
    feature: object

    @property
    def stock_reference(self):
        return self.entry.stock_reference


@dataclass(frozen=True)
class SubscriptionOrderLine:
    candidate: SubscriptionOrderCandidate
    quantity: int
    reason: str

    def describe(self):
        cover_record = self.candidate.entry
        return {'identifier': cover_record.stock_reference, 'title': cover_record.replacement_label, 'source': cover_record.source,
                'district': cover_record.stock_district, 'category': cover_record.bearing_class, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': cover_record.in_stock, 'span_mm': cover_record.frame_span_mm,
                'until': cover_record.reserved_until, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class SubscriptionOrderDecision:
    lines: tuple[SubscriptionOrderLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class SubscriptionOrderDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict
