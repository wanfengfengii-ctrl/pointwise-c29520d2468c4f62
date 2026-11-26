from dataclasses import dataclass
from enum import Enum
from sqlite3 import Connection

from session.configuration import SessionConfiguration


class SessionPhase(str, Enum):
    OPEN = 'open'
    CLOSING = 'closing'
    CLOSED = 'closed'


class SessionNotFound(LookupError):
    pass


@dataclass(frozen=True)
class SessionRecord:
    configuration: SessionConfiguration
    phase: SessionPhase

    @property
    def session_id(self) -> str:
        return self.configuration.session_id

    def as_dict(self) -> dict:
        return {**self.configuration.as_dict(), 'phase': self.phase.value}


def initialize_sessions(connection: Connection) -> None:
    connection.execute('''
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT NOT NULL PRIMARY KEY,
            first_gate TEXT NOT NULL,
            second_gate TEXT NOT NULL,
            entrance TEXT NOT NULL,
            exit_gate TEXT NOT NULL,
            phase TEXT NOT NULL CHECK (phase IN ('open', 'closing', 'closed')),
            CHECK (first_gate <> second_gate),
            CHECK (entrance <> exit_gate),
            CHECK (entrance IN (first_gate, second_gate)),
            CHECK (exit_gate IN (first_gate, second_gate))
        )
    ''')


def register_open_session(connection: Connection, configuration: SessionConfiguration) -> bool:
    result = connection.execute('''
        INSERT INTO sessions (session_id, first_gate, second_gate, entrance, exit_gate, phase)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id) DO NOTHING
    ''', (
        configuration.session_id, *configuration.gates,
        configuration.entrance, configuration.exit, SessionPhase.OPEN.value,
    ))
    return result.rowcount == 1


def read_session(connection: Connection, session_id: str) -> SessionRecord:
    row = connection.execute('''
        SELECT first_gate, second_gate, entrance, exit_gate, phase
        FROM sessions WHERE session_id = ?
    ''', (session_id,)).fetchone()
    if row is None:
        raise SessionNotFound(session_id)
    configuration = SessionConfiguration(
        session_id, (row['first_gate'], row['second_gate']), row['entrance'], row['exit_gate'],
    )
    return SessionRecord(configuration, SessionPhase(row['phase']))


def stop_new_admissions(connection: Connection, session_id: str) -> SessionRecord:
    connection.execute('''
        UPDATE sessions SET phase = ? WHERE session_id = ? AND phase = ?
    ''', (SessionPhase.CLOSING.value, session_id, SessionPhase.OPEN.value))
    return read_session(connection, session_id)


def mark_session_closed(connection: Connection, session_id: str) -> None:
    result = connection.execute('''
        UPDATE sessions SET phase = ? WHERE session_id = ? AND phase = ?
    ''', (SessionPhase.CLOSED.value, session_id, SessionPhase.CLOSING.value))
    if result.rowcount != 1:
        raise RuntimeError('only a closing session may be filed')
