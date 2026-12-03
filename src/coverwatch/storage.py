from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, subscription_detail, delivery_status=422):
        super().__init__(subscription_detail)
        self.code = code
        self.status = delivery_status


def as_object(lead_time_value, what):
    if not isinstance(lead_time_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return lead_time_value


def key(lead_time_value, cover_name, bound=120):
    if not isinstance(lead_time_value, str) or not lead_time_value.strip() or len(lead_time_value) > bound:
        raise Problem('invalid_text', f'{cover_name} must be a non-empty string of at most {bound} characters')
    return lead_time_value.strip()


def whole(lead_time_value, cover_name, low=0, high=9_007_199_254_740_991):
    if type(lead_time_value) is not int or not low <= lead_time_value <= high:
        raise Problem('invalid_integer', f'{cover_name} must be an integer between {low} and {high}')
    return lead_time_value


def number(lead_time_value, cover_name, minimum=0.0, maximum=1e9):
    if type(lead_time_value) not in (float, int) or not minimum <= lead_time_value <= maximum:
        raise Problem('invalid_number', f'{cover_name} must be a finite number between {minimum} and {maximum}')
    return float(lead_time_value)


def many(lead_time_value, cover_name, bound=3000):
    if not isinstance(lead_time_value, list) or len(lead_time_value) > bound:
        raise Problem('invalid_list', f'{cover_name} must be an array of at most {bound} entries')
    return lead_time_value


def encoded(lead_time_value):
    return json.dumps(lead_time_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(lead_time_value):
    return sha256(encoded(lead_time_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_head (
    dataset TEXT NOT NULL, ticket INTEGER NOT NULL, issued INTEGER NOT NULL, hash TEXT NOT NULL,
    form TEXT NOT NULL CHECK(form IN ('object','array','scalar')), PRIMARY KEY(dataset,ticket)
);
CREATE TABLE IF NOT EXISTS edition_part (
    dataset TEXT NOT NULL, ticket INTEGER NOT NULL, key TEXT NOT NULL, ordering INTEGER NOT NULL, data TEXT NOT NULL,
    FOREIGN KEY(dataset,ticket) REFERENCES edition_head(dataset,ticket), PRIMARY KEY(dataset,ticket,key)
);
CREATE INDEX IF NOT EXISTS edition_validity ON edition_head(dataset,issued,ticket);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS retractions (
    draft_id TEXT PRIMARY KEY, effective_at INTEGER NOT NULL, ticket INTEGER NOT NULL,
    origin INTEGER NOT NULL, outcome TEXT NOT NULL
);
'''


class RestockLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        from contextlib import closing

        with closing(self._connect()) as handle:
            with handle:
                handle.execute('BEGIN IMMEDIATE' if writing else 'BEGIN DEFERRED')
                yield RestockJournal(handle)


class RestockJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        head = self.sql.execute('SELECT * FROM edition_head WHERE dataset=? AND (? IS NULL OR ticket=?) '
                                'AND (? IS NULL OR issued<=?) ORDER BY ticket DESC LIMIT 1',
                                (stream,generation,generation,at,at)).fetchone()
        if head is None:
            return Edition(stream,0,0,fingerprint(None),None)
        ticket = head['ticket']
        pieces = self.sql.execute('SELECT key,data FROM edition_part WHERE dataset=? AND ticket=? ORDER BY ordering',
                                  (stream,ticket)).fetchall()
        if head['form'] == 'object':
            restock_notice_payload = {stockbook_row[0]:json.loads(stockbook_row[1]) for stockbook_row in pieces}
        elif head['form'] == 'array':
            restock_notice_payload = [json.loads(part[1]) for part in pieces]
        else:
            restock_notice_payload = json.loads(pieces[0][1])
        return Edition(stream,ticket,head['issued'],head['hash'],restock_notice_payload)


    def append(self, stream, expected, effective, lead_time_value):
        stockbook_previous = self.edition(stream)
        requested = whole(expected,'expected_generation')
        opens = whole(effective,'effective_at')
        if stockbook_previous.generation != requested:
            raise Problem('stale_generation', f'{stream} head is {stockbook_previous.generation}', 409)
        if opens < stockbook_previous.starts:
            raise Problem('regressed_effective_time', f'{stream} starts at {stockbook_previous.starts}', 409)
        signature = fingerprint(lead_time_value)
        if signature == stockbook_previous.digest and opens == stockbook_previous.starts:
            return stockbook_previous
        if isinstance(lead_time_value,dict):
            form,pieces = 'object',sorted(lead_time_value.items())
        elif isinstance(lead_time_value,list):
            form,pieces = 'array',[(str(i),item) for i,item in enumerate(lead_time_value)]
        else:
            form,pieces = 'scalar',[('value',lead_time_value)]
        ticket = requested + 1
        self.sql.execute('INSERT INTO edition_head VALUES (?,?,?,?,?)', (stream,ticket,opens,signature,form))
        self.sql.executemany('INSERT INTO edition_part VALUES (?,?,?,?,?)',
                             ((stream,ticket,key_,position,encoded(part)) for position,(key_,part) in enumerate(pieces)))
        return Edition(stream,ticket,opens,signature,lead_time_value)

    def draft(self, cover_reference, base, lead_time_value):
        from sqlite3 import IntegrityError

        serialized = encoded(lead_time_value)
        try:
            self.sql.execute('INSERT INTO drafts(draft_id,body,base) VALUES (?,?,?)', (cover_reference,serialized,base))
        except IntegrityError:
            actual = self.sql.execute('SELECT base,body FROM drafts WHERE draft_id=?',(cover_reference,)).fetchone()
            if not actual or tuple(actual) != (base,serialized):
                raise Problem('draft_conflict',cover_reference,409) from None

    def prepared(self, cover_reference):
        stockbook_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (cover_reference,)).fetchone()
        if stockbook_row is None:
            raise Problem('draft_missing', cover_reference, 404)
        return stockbook_row['base'], json.loads(stockbook_row['body']), stockbook_row['promoted']

    def mark_promoted(self, cover_reference, stockbook_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (stockbook_version, cover_reference))

    def receipt(self, stockkeeper_principal, request_id):
        statement = 'SELECT result,request_digest FROM receipts WHERE request_id=:id AND principal=:reader'
        content = self.sql.execute(statement,{'id':request_id,'reader':stockkeeper_principal}).fetchone()
        return (content['request_digest'],json.loads(content['result'])) if content else None


    def save_receipt(self, stockkeeper_principal, request_id, digest, replenishment_result):
        restock_notice_payload = encoded(replenishment_result)
        self.sql.execute('INSERT INTO receipts(result,request_digest,request_id,principal) VALUES (?,?,?,?)',
                         [restock_notice_payload,digest,request_id,stockkeeper_principal])


    def action(self, stockkeeper_principal, action_id):
        statement = 'SELECT * FROM actions WHERE action_id=:id AND principal=:reader'
        cover = self.sql.execute(statement,{'id':action_id,'reader':stockkeeper_principal}).fetchone()
        return {field:cover[field] for field in cover.keys()} if cover else None


    def save_action(self, stockkeeper_principal, action_id, request_id, item_id, kind, happened, extra):
        statement = 'INSERT INTO actions(extra,happened,kind,item_id,request_id,action_id,principal) VALUES (?,?,?,?,?,?,?)'
        self.sql.execute(statement,[encoded(extra),happened,kind,item_id,request_id,action_id,stockkeeper_principal])

    def retraction(self, draft_id):
        row = self.sql.execute('SELECT * FROM retractions WHERE draft_id=?', (draft_id,)).fetchone()
        if not row:
            return None
        return {'draft_id': row['draft_id'], 'effective_at': row['effective_at'], 'ticket': row['ticket'],
                'origin': row['origin'], 'outcome': json.loads(row['outcome'])}

    def save_retraction(self, draft_id, effective_at, ticket, origin, outcome):
        self.sql.execute('INSERT INTO retractions(draft_id,effective_at,ticket,origin,outcome) VALUES (?,?,?,?,?)',
                         (draft_id, effective_at, ticket, origin, encoded(outcome)))

    def retracted_regions(self, low, high):
        """Retraction editions and the identifiers each adjudicated."""
        rows = self.sql.execute('SELECT ticket,origin,outcome FROM retractions WHERE ticket>? AND ticket<=? ORDER BY ticket',
                                (low, high)).fetchall()
        regions = []
        for row in rows:
            outcome = json.loads(row['outcome'])
            adjudicated = set(outcome.get('restored', ())) | set(outcome.get('withdrawn', ())) | set(outcome.get('corrections', ()))
            regions.append((row['origin'], row['ticket'], adjudicated))
        return regions
