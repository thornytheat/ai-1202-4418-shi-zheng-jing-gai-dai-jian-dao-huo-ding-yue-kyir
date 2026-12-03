from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from urllib.parse import parse_qs, urlsplit

from .storage import Problem, encoded


ROOT_ROUTE = '/api/restock'
MAX_BODY = 1_000_000
LOG = logging.getLogger(__name__)


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, desk, operator=None, readers=None):
        self.desk = desk
        self.operator = operator
        self.readers = readers or {}
        super().__init__(address, JSONHandler)

    def principal(self, authorization, operator=False):
        from re import fullmatch, IGNORECASE

        if authorization is None and not operator:
            return 'reader'
        matched = fullmatch(r'Bearer ([!-~]+)',authorization or '',IGNORECASE)
        if matched is None:
            raise Problem('unauthenticated','request bearer key is missing',401)
        value = matched[1]
        if not operator:
            for name in self.readers:
                if compare_digest(value,self.readers[name]):
                    return name
            raise Problem('unauthenticated','reader not recognized',401)
        if compare_digest(value,self.operator or ''):
            return 'operator'
        raise Problem('operator_required','valid operator proof required',403)

    def routes(self):
        base = ['GET /healthz', 'GET /routes', f'POST {ROOT_ROUTE}', f'GET {ROOT_ROUTE}/receipt?request_id=…',
                f'POST {ROOT_ROUTE}/feedback', 'GET /api/admin/editions']
        return base + [f'POST /api/admin/{name}' for name in self.desk.commands]


class JSONHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, format, *args):
        if len(args) >= 2:
            LOG.info('HTTP %s %s', self.command, args[1])

    def send_json(self, status, response):
        blob = encoded(response).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(blob)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(blob)

    def payload(self):
        declared = self.headers.get('Content-Length','')
        if self.headers.get_content_type() != 'application/json':
            raise Problem('invalid_content_type','expected a JSON request',415)
        if len(declared) > 12 or not set(declared) <= set('0123456789') or not declared:
            raise Problem('length_required','body requires a decimal length',411)
        capacity = int(declared)
        if capacity not in range(1,MAX_BODY+1):
            raise Problem('oversize_body','request exceeds available decoding space',413)
        try:
            source = self.rfile.read(capacity)
            if len(source) != capacity:
                raise ValueError('incomplete input')
            return json.loads(str(source,'utf-8'),parse_constant=reject_number)
        except (ValueError,RecursionError):
            raise Problem('invalid_json','could not read request as UTF-8 JSON',400) from None

    def dispatch(self):
        parsed = urlsplit(self.path)
        route = parsed.path
        auth = self.headers.get('Authorization')
        registry = self.server.desk
        if route.startswith('/api/admin/'):
            self.server.principal(auth,operator=True)
            action = route[11:]
            match self.command, action:
                case 'GET','editions':
                    return registry.editions()
                case 'POST', name if name in registry.commands:
                    return registry.manage(name,self.payload())
        endpoint, _, section = route[1:].partition('/')
        if self.command == 'GET' and endpoint == 'healthz' and not section:
            return {'status':'ok','engine':'sqlite-wal','service':'coverwatch'}
        if self.command == 'GET' and endpoint == 'routes' and not section:
            return {'routes':self.server.routes()}
        prefix, _, resource = section.partition('/')
        if endpoint == 'api' and prefix == 'restock':
            principal = self.server.principal(auth)
            match self.command, resource:
                case 'POST','':
                    return registry.search(self.payload(),principal)
                case 'POST','feedback':
                    return registry.feedback(principal,self.payload())
                case 'GET','receipt':
                    query = parse_qs(parsed.query,strict_parsing=True,max_num_fields=8,keep_blank_values=True)
                    ids = query.get('request_id',())
                    if len(ids) != 1:
                        raise Problem('invalid_request_id','receipt id required',400)
                    return registry.receipt(principal,ids[0])
        raise Problem('route_missing','follow GET /routes',404)

    def respond(self):
        try:
            body = self.dispatch()
            self.send_json(200, body)
        except Problem as error:
            self.send_json(error.status, {'error': error.code, 'detail': str(error)})
        except (ValueError, TimeoutError):
            self.send_json(400, {'error': 'bad_request'})
        except (BrokenPipeError, ConnectionResetError):
            return

    do_GET = respond
    do_POST = respond


def reject_number(value):
    raise ValueError(f'{value} is not a JSON number')


def credentials():
    operator = os.getenv('SEARCH_OPERATOR_KEY') or None
    tokens = json.loads(os.getenv('SEARCH_READER_KEYS') or '{}')
    if not isinstance(tokens, dict) or any(not isinstance(key, str) or not key.isascii() or not key
                                           for key in tokens.values()):
        raise ValueError('SEARCH_READER_KEYS must map principal names to ASCII keys')
    if operator and not operator.isascii():
        raise ValueError('SEARCH_OPERATOR_KEY must be ASCII')
    if len(set(tokens.values())) != len(tokens) or (operator is not None and operator in tokens.values()):
        raise ValueError('reader and operator keys must be distinct')
    if 'reader' in tokens:
        raise ValueError('reader is reserved for anonymous public access')
    return operator, tokens
