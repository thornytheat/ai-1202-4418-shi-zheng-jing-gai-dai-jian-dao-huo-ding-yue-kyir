from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class ReceivedNoticesAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None

    @classmethod
    def read(cls, restock_notice_payload):
        stockbook_row = as_object(restock_notice_payload, 'feedback')
        description = key(stockbook_row['note'], 'note', 400) if stockbook_row.get('note') else None
        kind = key(stockbook_row.get('kind'), 'kind')
        item = stockbook_row.get('item_id')
        return cls(key(stockbook_row.get('action_id'), 'action_id'), key(stockbook_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description)


@dataclass(frozen=True)
class ReceivedNoticesBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, lead_time_observed):
        return sorted(section for section, expected in self.live_versions.items() if lead_time_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}
