from contextlib import contextmanager
from http.client import HTTPConnection, RemoteDisconnected
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import unittest

from session.http_service import CorridorRequestHandler, build_service, serve
from session.storage import PortDatabases


TEST_KEY = bytes.fromhex('000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f')


def session_body(session_id='S', *, entrance='east', exit_gate='west'):
    return {
        'session_id': session_id,
        'gates': ['east', 'west'],
        'direction': {'entrance': entrance, 'exit': exit_gate},
    }


def admission_body(request_id='a', visitor_id='甲', *, session_id='S', gate='east'):
    return {'session_id': session_id, 'gate': gate, 'request_id': request_id, 'visitor_id': visitor_id}


def departure_body(admission, request_id='d', *, session_id='S', gate='west'):
    return {'session_id': session_id, 'gate': gate, 'request_id': request_id, 'proof': admission['proof']}


class Desk:
    def __init__(self, directory: Path, key: bytes = TEST_KEY):
        self.databases = PortDatabases(directory / 'entry.sqlite3', directory / 'exit.sqlite3')
        self.key = key
        self.server = None
        self.thread = None
        self._drop_lock = Lock()
        self._drop_path = None
        self._dropped = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exception):
        self.stop()

    def start(self):
        desk = self

        class FaultHandler(CorridorRequestHandler):
            def send_result(self, status, payload):
                with desk._drop_lock:
                    if self.command == 'POST' and self.path == desk._drop_path:
                        desk._dropped = (status, payload)
                        desk._drop_path = None
                        self.close_connection = True
                        return
                super().send_result(status, payload)

            def log_request(self, code='-', size='-'):
                pass

        service = build_service(self.databases, self.key)
        self.server = serve(service, handler_class=FaultHandler)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.thread.start()

    def stop(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise AssertionError('HTTP service did not stop')
        self.server.server_close()
        self.server = None
        self.thread = None

    def restart(self):
        self.stop()
        self.start()

    def _client(self):
        return HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)

    @staticmethod
    def _read_response(connection):
        with connection.getresponse() as response:
            return response.status, json.loads(response.read())

    def call(self, method, path, body=None):
        connection = self._client()
        try:
            if body is None:
                connection.request(method, path)
            else:
                content = json.dumps(body).encode('utf-8')
                connection.request(method, path, content, {'Content-Type': 'application/json'})
            return self._read_response(connection)
        finally:
            connection.close()

    @contextmanager
    def hold_post(self, path, body):
        connection = self._client()
        content = json.dumps(body).encode('utf-8')
        midpoint = len(content) // 2
        try:
            connection.putrequest('POST', path)
            connection.putheader('Content-Type', 'application/json')
            connection.putheader('Content-Length', str(len(content)))
            connection.endheaders(content[:midpoint])

            def release():
                connection.send(content[midpoint:])
                return self._read_response(connection)

            yield release
        finally:
            connection.close()

    def lose_reply(self, path, body=None):
        with self._drop_lock:
            if self._drop_path is not None:
                raise AssertionError('a response is already selected for loss')
            self._drop_path = path
            self._dropped = None
        try:
            try:
                self.call('POST', path, body)
            except RemoteDisconnected:
                with self._drop_lock:
                    if self._dropped is None:
                        raise AssertionError('the server never reached the selected response')
                    status, payload = self._dropped
                if status != 200:
                    raise AssertionError(f'expected a committed result, got {status}: {payload}')
                return payload
            raise AssertionError('the selected response reached the client')
        finally:
            with self._drop_lock:
                self._drop_path = None
                self._dropped = None

    @contextmanager
    def unavailable(self, side):
        if side not in {'entry', 'exit'}:
            raise ValueError(side)
        path = self.databases.entry_path if side == 'entry' else self.databases.exit_path
        parked = path.with_suffix('.offline')
        path.rename(parked)
        try:
            yield
        finally:
            if path.exists():
                raise AssertionError(f'{side} operation recreated an unavailable store')
            parked.rename(path)

    def snapshot(self):
        with self.databases.open_entry() as entry:
            entry_dump = tuple(entry.iterdump())
        with self.databases.open_exit() as exit_port:
            exit_dump = tuple(exit_port.iterdump())
        return entry_dump, exit_dump

    def exit_count(self, session_id):
        with self.databases.open_exit() as connection:
            row = connection.execute(
                'SELECT COUNT(*) AS total FROM departures WHERE session_id = ?', (session_id,),
            ).fetchone()
        return row['total']


class DeskTestCase(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.desk = Desk(Path(scratch.name))
        self.addCleanup(self.desk.stop)
        self.desk.start()

    def expect(self, status, method, path, body=None):
        received, payload = self.desk.call(method, path, body)
        self.assertEqual(received, status, payload)
        return payload

    def open(self, session_id='S'):
        return self.expect(200, 'POST', '/sessions', session_body(session_id))

    def admit(self, request_id='a', visitor_id='甲', *, session_id='S'):
        body = admission_body(request_id, visitor_id, session_id=session_id)
        return self.expect(200, 'POST', '/admissions', body)

    def depart(self, admission, request_id='d', *, session_id='S'):
        return self.expect(200, 'POST', '/departures', departure_body(admission, request_id, session_id=session_id))
