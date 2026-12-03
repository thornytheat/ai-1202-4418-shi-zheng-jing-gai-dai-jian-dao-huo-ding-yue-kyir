from dataclasses import dataclass

from ..storage import Problem, as_object, key, number, whole

LABEL = 'arrival_hours'
CURRENT = 'h'
LEGACY = 'min'


@dataclass(frozen=True)
class ArrivalFeedObservation:
    stock_reference: str
    sampled: int
    received: int
    schema: int
    unit: str
    value: float
    origin: str

    @classmethod
    def read(cls, raw):
        stockbook_row = as_object(raw, 'observation')
        if stockbook_row.get('field') != LABEL:
            raise Problem('unknown_feature', LABEL)
        sampled = whole(stockbook_row.get('sampled'), 'sampled')
        received = whole(stockbook_row.get('received'), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        unit = key(stockbook_row.get('unit'), 'unit')
        schema = whole(stockbook_row.get('schema'), 'schema', 1, 100)
        lead_time_value = number(stockbook_row.get('value'), 'value')
        return cls(key(stockbook_row.get('identifier'), 'identifier'), sampled, received,
                   schema, unit, lead_time_value, key(stockbook_row.get('origin'), 'origin'))

    @property
    def unique_key(self):
        return self.stock_reference, self.sampled, self.received, self.schema, self.origin


@dataclass(frozen=True)
class ArrivalFeedFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations}
