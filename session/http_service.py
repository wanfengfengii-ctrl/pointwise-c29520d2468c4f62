import argparse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from admission.decisions import AdmissionConflict
from admission.issue import admit
from admission.ledger import initialize_admissions
from closing.close import close_session
from closing.eligibility import ClosingDecision
from closing.filing import get_summary_by_session, initialize_reports
from departure.ledger import initialize_departures
from departure.register import register_departure
from departure.validation import DepartureConflict
from reconcile.eligibility import ReconciliationStatus
from reconcile.pending import build_pending_view, get_pending
from reversal.application import ReversalNotFound, apply_reversal, get_reversal
from reversal.ledger import initialize_entry_reversal, initialize_exit_reversal
from reversal.requests import ReversalConflict, ReversalRequestInvalid, parse_reversal_body
from session.configuration import InvalidConfiguration, is_identifier
from session.lifecycle import SessionNotFound, initialize_sessions
from session.opening import SessionConflict, open_session
from session.storage import PortDatabases, StoreUnavailable, initialize_databases


MAX_BODY_BYTES = 16_384


class InvalidRequest(ValueError):
    pass


@dataclass(frozen=True)
class CorridorService:
    databases: PortDatabases
    ticket_key: bytes = field(repr=False)


def load_ticket_key(path: Path) -> bytes:
    config = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(config, dict) or not isinstance(config.get('ticket_key_hex'), str):
        raise ValueError('configuration must contain ticket_key_hex')
    return bytes.fromhex(config['ticket_key_hex'])


def build_service(databases: PortDatabases, key: bytes) -> CorridorService:
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError('ticket key must contain at least 32 bytes')
    initialize_databases(
        databases,
        entry_initializers=(
            initialize_sessions, initialize_admissions, initialize_reports,
            initialize_entry_reversal,
        ),
        exit_initializers=(initialize_departures, initialize_exit_reversal),
    )
    return CorridorService(databases, key)


def _action_body(body: dict, additional_field: str) -> dict:
    identifiers = ('session_id', 'gate', 'request_id')
    if body.keys() != {*identifiers, additional_field}:
        raise InvalidRequest('unexpected_action_fields')
    if any(not is_identifier(body[name]) for name in identifiers):
        raise InvalidRequest('invalid_action_identifier')
    value = body[additional_field]
    if additional_field == 'visitor_id':
        if not isinstance(value, str) or len(value) > 128 or not value.strip() or not value.isprintable():
            raise InvalidRequest('invalid_visitor_id')
    elif not isinstance(value, str) or len(value) > 4096:
        raise InvalidRequest('invalid_proof_field')
    return body


def dispatch_request(
    service: CorridorService, method: str, target: str, body: dict | None = None,
) -> tuple[int, dict]:
    if body is not None and not isinstance(body, dict):
        return 400, {'error': 'expected_json_object'}
    payload = {} if body is None else body
    try:
        url = urlsplit(target)
    except ValueError:
        return 400, {'error': 'invalid_request_target'}
    if url.scheme or url.netloc or url.query or url.fragment:
        return 400, {'error': 'invalid_request_target'}

    path = url.path
    databases = service.databases
    try:
        if method == 'POST' and path == '/sessions':
            return 200, open_session(databases, payload).as_dict()
        if method == 'POST' and path == '/admissions':
            fields = _action_body(payload, 'visitor_id')
            return 200, admit(databases, service.ticket_key, **fields).as_dict()
        if method == 'POST' and path == '/departures':
            fields = _action_body(payload, 'proof')
            return 200, register_departure(databases, service.ticket_key, **fields).as_dict()

        parts = path.split('/')
        if len(parts) == 5 and parts[:2] == ['', 'sessions'] and parts[3] == 'reversal':
            session_id, reversal_id = parts[2], parts[4]
            if not is_identifier(session_id) or not is_identifier(reversal_id):
                return 400, {'error': 'invalid_reversal_identifier'}
            if method == 'GET':
                view = get_reversal(databases, session_id, reversal_id)
            elif method == 'POST':
                direction = parse_reversal_body(payload)
                view = apply_reversal(databases, session_id, reversal_id, direction)
            else:
                return 404, {'error': 'route_not_found'}
            return (202 if view['status'] == 'awaiting_clearance' else 200), view
        if len(parts) != 4 or parts[:2] != ['', 'sessions']:
            return 404, {'error': 'route_not_found'}
        session_id, action = parts[2:]
        if not is_identifier(session_id):
            return 400, {'error': 'invalid_session_id'}
        if method == 'GET' and action == 'pending':
            assessment = get_pending(databases, session_id)
            status = 202 if assessment.status is ReconciliationStatus.UNAVAILABLE else 200
            return status, build_pending_view(assessment)
        if method == 'POST' and action == 'close':
            if payload:
                raise InvalidRequest('expected_empty_close_body')
            result = close_session(databases, session_id)
            if isinstance(result, ClosingDecision):
                assessment = result.assessment
                status = 202 if assessment.status is ReconciliationStatus.UNAVAILABLE else 409
                return status, build_pending_view(assessment)
            return 200, result
        if method == 'GET' and action == 'summary':
            summary = get_summary_by_session(databases, session_id)
            if summary is None:
                return 404, {'error': 'summary_not_filed'}
            return 200, summary
        return 404, {'error': 'route_not_found'}
    except (InvalidConfiguration, InvalidRequest, ReversalRequestInvalid) as error:
        return 400, {'error': str(error)}
    except (SessionConflict, AdmissionConflict, DepartureConflict, ReversalConflict) as error:
        return 409, {'error': str(error)}
    except ReversalNotFound:
        return 404, {'error': 'reversal_not_found'}
    except SessionNotFound:
        return 404, {'error': 'session_not_found'}
    except StoreUnavailable:
        return 503, {'error': 'port_unavailable'}


class CorridorRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _read_body(self) -> dict | None:
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) > 1 or self.headers.get('Transfer-Encoding'):
            raise InvalidRequest('invalid_body_framing')
        try:
            length = int(lengths[0]) if lengths else 0
        except ValueError as error:
            raise InvalidRequest('invalid_content_length') from error
        if not 0 <= length <= MAX_BODY_BYTES:
            raise InvalidRequest('invalid_content_length')
        if length == 0:
            return None
        if self.headers.get_content_type() != 'application/json':
            raise InvalidRequest('expected_application_json')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise InvalidRequest('incomplete_request_body')
        try:
            body = json.loads(raw.decode('utf-8'))
        except (UnicodeError, ValueError, RecursionError) as error:
            raise InvalidRequest('invalid_json') from error
        if not isinstance(body, dict):
            raise InvalidRequest('expected_json_object')
        return body

    def _handle(self):
        try:
            body = self._read_body() if self.command == 'POST' else None
        except InvalidRequest as error:
            status, payload = 400, {'error': str(error)}
        else:
            status, payload = dispatch_request(self.server.service, self.command, self.path, body)
        try:
            self.send_result(status, payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_result(self, status: int, payload: dict):
        content = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


class CorridorHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, service: CorridorService, handler_class):
        self.service = service
        super().__init__(address, handler_class)


def serve(
    service: CorridorService, port: int = 0, *, handler_class=CorridorRequestHandler,
) -> CorridorHTTPServer:
    return CorridorHTTPServer(('127.0.0.1', port), service, handler_class)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Run the corridor duty desk on loopback.')
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8180)
    args = parser.parse_args(argv)
    try:
        key = load_ticket_key(args.config)
        args.data_dir.mkdir(parents=True, exist_ok=True)
        databases = PortDatabases(args.data_dir / 'entry.sqlite3', args.data_dir / 'exit.sqlite3')
        service = build_service(databases, key)
        server = serve(service, args.port)
    except (OSError, ValueError, StoreUnavailable) as error:
        parser.exit(1, f'Cannot start corridor desk: {error}\n')
    with server:
        print(f'Corridor desk listening on {server.server_address[0]}:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
