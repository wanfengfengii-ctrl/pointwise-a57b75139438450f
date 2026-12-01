import json
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class BusinessError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def json_object(value):
    if not isinstance(value, dict):
        raise BusinessError(400, 'INVALID_INPUT', 'Expected a JSON object')
    return value


def text(value, name):
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise BusinessError(400, 'INVALID_INPUT', f'{name} must be nonempty text')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise BusinessError(400, 'INVALID_INPUT', f'{name} contains invalid Unicode') from exc
    return value


def integer(value, name, *, minimum=-(2**63)):
    if type(value) is not int or not minimum <= value < 2**63:
        raise BusinessError(400, 'INVALID_INPUT', f'{name} must be an integer in range')
    return value


def query_integer(query, name):
    try:
        value = int(query.get(name, ''))
    except ValueError as exc:
        raise BusinessError(400, 'INVALID_INPUT', f'{name} must be an integer') from exc
    return integer(value, name, minimum=1)


def encode_json(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':'))


@contextmanager
def transaction(path, *, write=False):
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        with db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db


def initialize_database(path, *schemas):
    with transaction(path, write=True) as db:
        for schema in schemas:
            db.execute(schema)


class LocalServer(ThreadingHTTPServer):
    def __init__(self, port, handler, db_path=None):
        super().__init__(('127.0.0.1', port), handler)
        self.db_path = db_path

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_address[1]}'


def run_server(server, role):
    with server:
        print(encode_json({'service': role, 'url': server.url}), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 1:
                raise ValueError('empty body')
            document = json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError, RecursionError) as exc:
            raise BusinessError(400, 'INVALID_JSON', 'Expected a UTF-8 JSON object') from exc
        return json_object(document)

    def _query(self, raw):
        query = parse_qs(raw, keep_blank_values=True)
        if any(len(values) != 1 for values in query.values()):
            raise BusinessError(400, 'INVALID_INPUT', 'Repeated query parameter')
        return {name: values[0] for name, values in query.items()}

    def dispatch(self, route, *, post):
        try:
            request = urlsplit(self.path)
            if not post and request.path == '/health':
                result = (200, {'status': 'ready'})
            else:
                data = self._body() if post else self._query(request.query)
                result = route(request.path, data)
        except BusinessError as exc:
            result = (exc.status, {'error': exc.code, 'message': str(exc)})
        except sqlite3.OperationalError as exc:
            code = getattr(exc, 'sqlite_errorcode', 0)
            if code & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            result = (503, {'error': 'DATABASE_BUSY', 'message': 'Retry the request'})
        if result is not None:
            self.send_document(*result)

    def send_document(self, status, document):
        data = encode_json(document).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


def unknown_route():
    raise BusinessError(404, 'NO_ROUTE', 'Unknown endpoint')
