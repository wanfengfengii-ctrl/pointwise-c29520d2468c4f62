import json
from sqlite3 import Connection

from admission.receipts import AdmissionReceipt


def initialize_admissions(connection: Connection) -> None:
    connection.execute('''
        CREATE TABLE IF NOT EXISTS admissions (
            session_id TEXT NOT NULL REFERENCES sessions(session_id),
            request_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            receipt TEXT NOT NULL,
            PRIMARY KEY (session_id, request_id),
            UNIQUE (session_id, ticket_id),
            UNIQUE (session_id, sequence)
        )
    ''')


class AdmissionLedger:
    def __init__(self, connection: Connection):
        self.connection = connection

    def find_request(self, session_id: str, request_id: str) -> AdmissionReceipt | None:
        row = self.connection.execute('''
            SELECT receipt FROM admissions WHERE session_id = ? AND request_id = ?
        ''', (session_id, request_id)).fetchone()
        if row is None:
            return None
        return AdmissionReceipt.from_dict(json.loads(row['receipt']))

    def next_sequence(self, session_id: str) -> int:
        row = self.connection.execute('''
            SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence
            FROM admissions WHERE session_id = ?
        ''', (session_id,)).fetchone()
        return row['next_sequence']

    def record_issue(self, receipt: AdmissionReceipt) -> None:
        ticket = receipt.ticket
        self.connection.execute('''
            INSERT INTO admissions (session_id, request_id, ticket_id, sequence, receipt)
            VALUES (?, ?, ?, ?, ?)
        ''', (
            ticket.session_id, receipt.request_id, ticket.ticket_id, ticket.entry_sequence,
            json.dumps(receipt.as_dict(), separators=(',', ':')),
        ))

    def list_issues(self, session_id: str) -> tuple[AdmissionReceipt, ...]:
        rows = self.connection.execute('''
            SELECT receipt FROM admissions WHERE session_id = ? ORDER BY sequence
        ''', (session_id,))
        return tuple(AdmissionReceipt.from_dict(json.loads(row['receipt'])) for row in rows)
