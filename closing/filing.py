import json
from sqlite3 import Connection

from closing.summary import ClosedSummary
from session.history import locate_archived_session
from session.storage import PortDatabases


def initialize_reports(connection: Connection) -> None:
    connection.execute('''
        CREATE TABLE IF NOT EXISTS filed_summaries (
            session_id TEXT NOT NULL PRIMARY KEY REFERENCES sessions(session_id),
            summary TEXT NOT NULL
        )
    ''')


def find_filed_summary(connection: Connection, session_id: str) -> dict | None:
    row = connection.execute('''
        SELECT summary FROM filed_summaries WHERE session_id = ?
    ''', (session_id,)).fetchone()
    return None if row is None else json.loads(row['summary'])


def file_summary_once(connection: Connection, summary: ClosedSummary) -> dict:
    payload = summary.as_dict()
    result = connection.execute('''
        INSERT INTO filed_summaries (session_id, summary) VALUES (?, ?)
        ON CONFLICT(session_id) DO NOTHING
    ''', (summary.session_id, json.dumps(payload, separators=(',', ':'))))
    if result.rowcount == 1:
        return payload
    original = find_filed_summary(connection, summary.session_id)
    if original is None:
        raise RuntimeError('the previously filed summary is missing')
    return original


def get_summary_by_session(databases: PortDatabases, session_id: str) -> dict | None:
    with databases.open_entry() as connection:
        session = locate_archived_session(connection, session_id)
        if session is None:
            return None
        return find_filed_summary(connection, session.session_id)
