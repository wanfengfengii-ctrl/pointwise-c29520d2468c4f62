"""SQLite ledgers backing the reversal workflow.

The two physical databases remain bound to their physical ports. After the
direction is reversed, the original entrance port stores reverse departures and
the original exit port stores reverse admissions, so either port can keep
handling its own business while the other port's database is unreachable.
"""

import json
from sqlite3 import Connection

from admission.receipts import AdmissionReceipt
from departure.receipts import DepartureReceipt


def initialize_entry_reversal(connection: Connection) -> None:
    connection.execute('''
        CREATE TABLE IF NOT EXISTS reversal_requests (
            session_id TEXT NOT NULL PRIMARY KEY REFERENCES sessions(session_id),
            reversal_id TEXT NOT NULL UNIQUE,
            expected_entrance TEXT NOT NULL,
            expected_exit TEXT NOT NULL,
            old_exit_max INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL CHECK (status IN ('awaiting', 'reversed'))
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS reverse_departures (
            session_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            proof TEXT NOT NULL,
            receipt TEXT NOT NULL,
            PRIMARY KEY (session_id, request_id),
            UNIQUE (session_id, ticket_id),
            UNIQUE (session_id, sequence)
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS legacy_exit_mirrors (
            session_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            proof TEXT NOT NULL,
            receipt TEXT NOT NULL,
            PRIMARY KEY (session_id, request_id)
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS port_state (
            session_id TEXT NOT NULL PRIMARY KEY REFERENCES sessions(session_id),
            admissions_stopped INTEGER NOT NULL DEFAULT 0 CHECK (admissions_stopped IN (0, 1))
        )
    ''')


def initialize_exit_reversal(connection: Connection) -> None:
    connection.execute('''
        CREATE TABLE IF NOT EXISTS reversal_status (
            session_id TEXT NOT NULL PRIMARY KEY,
            reversal_id TEXT NOT NULL,
            first_gate TEXT NOT NULL,
            second_gate TEXT NOT NULL,
            new_entrance TEXT NOT NULL,
            new_exit TEXT NOT NULL,
            old_entry_max INTEGER NOT NULL DEFAULT 0,
            old_exit_max INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            admissions_stopped INTEGER NOT NULL DEFAULT 0 CHECK (admissions_stopped IN (0, 1))
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS reverse_admissions (
            session_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            receipt TEXT NOT NULL,
            PRIMARY KEY (session_id, request_id),
            UNIQUE (session_id, ticket_id),
            UNIQUE (session_id, sequence)
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS legacy_admission_mirrors (
            session_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            visitor_id TEXT NOT NULL,
            gate TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            receipt TEXT NOT NULL,
            PRIMARY KEY (session_id, request_id)
        )
    ''')


def _receipt_payload(receipt) -> str:
    return json.dumps(receipt.as_dict(), separators=(',', ':'))


class EntryReversalLedger:
    """State owned by the original entrance port's database."""

    def __init__(self, connection: Connection):
        self.connection = connection

    def find_request(self, session_id: str):
        row = self.connection.execute('''
            SELECT reversal_id, expected_entrance, expected_exit, old_exit_max, status
            FROM reversal_requests WHERE session_id = ?
        ''', (session_id,)).fetchone()
        return None if row is None else dict(row)

    def insert_request(self, session_id: str, reversal_id: str, direction: dict) -> None:
        self.connection.execute('''
            INSERT INTO reversal_requests
                (session_id, reversal_id, expected_entrance, expected_exit, status)
            VALUES (?, ?, ?, ?, 'awaiting')
        ''', (session_id, reversal_id, direction['entrance'], direction['exit']))

    def mark_reversed(self, session_id: str, old_exit_max: int) -> None:
        self.connection.execute('''
            UPDATE reversal_requests
            SET status = 'reversed', old_exit_max = ?
            WHERE session_id = ?
        ''', (old_exit_max, session_id))

    def mirror_legacy_exits(self, session_id: str, receipts: tuple[DepartureReceipt, ...]) -> None:
        self.connection.executemany('''
            INSERT OR IGNORE INTO legacy_exit_mirrors
                (session_id, request_id, ticket_id, sequence, proof, receipt)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', [
            (
                session_id, receipt.request_id, receipt.stamp.ticket_id,
                receipt.stamp.exit_sequence, receipt.presented_proof,
                _receipt_payload(receipt),
            )
            for receipt in receipts
        ])

    def find_legacy_exit(self, session_id: str, request_id: str):
        row = self.connection.execute('''
            SELECT proof, receipt FROM legacy_exit_mirrors
            WHERE session_id = ? AND request_id = ?
        ''', (session_id, request_id)).fetchone()
        if row is None:
            return None
        return DepartureReceipt.from_dict(json.loads(row['receipt']), row['proof'])

    # Reverse departures are recorded at the new exit, which is this port.
    def find_reverse_departure(self, session_id: str, request_id: str):
        row = self.connection.execute('''
            SELECT proof, receipt FROM reverse_departures
            WHERE session_id = ? AND request_id = ?
        ''', (session_id, request_id)).fetchone()
        if row is None:
            return None
        return DepartureReceipt.from_dict(json.loads(row['receipt']), row['proof'])

    def find_reverse_exit(self, session_id: str, ticket_id: str):
        row = self.connection.execute('''
            SELECT proof, receipt FROM reverse_departures
            WHERE session_id = ? AND ticket_id = ?
        ''', (session_id, ticket_id)).fetchone()
        if row is None:
            return None
        return DepartureReceipt.from_dict(json.loads(row['receipt']), row['proof']).stamp

    def next_reverse_exit_sequence(self, session_id: str, old_max: int = 0) -> int:
        row = self.connection.execute('''
            SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
            FROM reverse_departures WHERE session_id = ?
        ''', (session_id,)).fetchone()
        return max(row['next_sequence'], old_max + 1)

    def record_reverse_departure(self, receipt: DepartureReceipt) -> None:
        stamp = receipt.stamp
        self.connection.execute('''
            INSERT INTO reverse_departures
                (session_id, request_id, ticket_id, sequence, proof, receipt)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (
            stamp.session_id, receipt.request_id, stamp.ticket_id, stamp.exit_sequence,
            receipt.presented_proof, _receipt_payload(receipt),
        ))

    def list_reverse_departures(self, session_id: str) -> tuple[DepartureReceipt, ...]:
        rows = self.connection.execute('''
            SELECT proof, receipt FROM reverse_departures
            WHERE session_id = ? ORDER BY sequence
        ''', (session_id,))
        return tuple(
            DepartureReceipt.from_dict(json.loads(row['receipt']), row['proof']) for row in rows
        )

    def ensure_stopped(self, session_id: str) -> None:
        self.connection.execute('''
            INSERT INTO port_state (session_id, admissions_stopped) VALUES (?, 1)
            ON CONFLICT(session_id) DO UPDATE SET admissions_stopped = 1
        ''', (session_id,))


class ExitReversalLedger:
    """State owned by the original exit port's database."""

    def __init__(self, connection: Connection):
        self.connection = connection

    def find_status(self, session_id: str):
        row = self.connection.execute('''
            SELECT reversal_id, first_gate, second_gate, new_entrance, new_exit,
                   old_entry_max, old_exit_max, active, admissions_stopped
            FROM reversal_status WHERE session_id = ?
        ''', (session_id,)).fetchone()
        return None if row is None else dict(row)

    def activate(
        self, session_id: str, reversal_id: str, gates: tuple[str, str],
        new_direction: dict, *, old_entry_max: int, old_exit_max: int,
    ) -> None:
        self.connection.execute('''
            INSERT INTO reversal_status
                (session_id, reversal_id, first_gate, second_gate,
                 new_entrance, new_exit, old_entry_max, old_exit_max,
                 active, admissions_stopped)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0)
            ON CONFLICT(session_id) DO UPDATE SET active = 1
        ''', (
            session_id, reversal_id, gates[0], gates[1],
            new_direction['entrance'], new_direction['exit'],
            old_entry_max, old_exit_max,
        ))

    def ensure_stopped(self, session_id: str) -> None:
        self.connection.execute('''
            UPDATE reversal_status SET admissions_stopped = 1 WHERE session_id = ?
        ''', (session_id,))

    def mirror_legacy_admissions(self, session_id: str, receipts: tuple[AdmissionReceipt, ...]) -> None:
        self.connection.executemany('''
            INSERT OR IGNORE INTO legacy_admission_mirrors
                (session_id, request_id, visitor_id, gate, ticket_id, sequence, receipt)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', [
            (
                session_id, receipt.request_id, receipt.ticket.visitor_id,
                receipt.ticket.entrance, receipt.ticket.ticket_id,
                receipt.ticket.entry_sequence, _receipt_payload(receipt),
            )
            for receipt in receipts
        ])

    def find_legacy_admission(self, session_id: str, request_id: str):
        row = self.connection.execute('''
            SELECT visitor_id, gate, receipt FROM legacy_admission_mirrors
            WHERE session_id = ? AND request_id = ?
        ''', (session_id, request_id)).fetchone()
        if row is None:
            return None
        receipt = AdmissionReceipt.from_dict(json.loads(row['receipt']))
        return {'visitor_id': row['visitor_id'], 'gate': row['gate'], 'receipt': receipt}

    # Reverse admissions are issued at the new entrance, which is this port.
    def find_reverse_admission(self, session_id: str, request_id: str):
        row = self.connection.execute('''
            SELECT receipt FROM reverse_admissions
            WHERE session_id = ? AND request_id = ?
        ''', (session_id, request_id)).fetchone()
        if row is None:
            return None
        return AdmissionReceipt.from_dict(json.loads(row['receipt']))

    def next_reverse_entry_sequence(self, session_id: str, old_max: int = 0) -> int:
        row = self.connection.execute('''
            SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
            FROM reverse_admissions WHERE session_id = ?
        ''', (session_id,)).fetchone()
        return max(row['next_sequence'], old_max + 1)

    def record_reverse_admission(self, receipt: AdmissionReceipt) -> None:
        ticket = receipt.ticket
        self.connection.execute('''
            INSERT INTO reverse_admissions (session_id, request_id, ticket_id, sequence, receipt)
            VALUES (?, ?, ?, ?, ?)
        ''', (
            ticket.session_id, receipt.request_id, ticket.ticket_id,
            ticket.entry_sequence, _receipt_payload(receipt),
        ))

    def list_reverse_admissions(self, session_id: str) -> tuple[AdmissionReceipt, ...]:
        rows = self.connection.execute('''
            SELECT receipt FROM reverse_admissions
            WHERE session_id = ? ORDER BY sequence
        ''', (session_id,))
        return tuple(AdmissionReceipt.from_dict(json.loads(row['receipt'])) for row in rows)
