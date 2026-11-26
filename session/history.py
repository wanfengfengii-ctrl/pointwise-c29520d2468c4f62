from sqlite3 import Connection

from session.lifecycle import SessionPhase, SessionRecord, read_session


def locate_archived_session(connection: Connection, session_id: str) -> SessionRecord | None:
    session = read_session(connection, session_id)
    if session.phase is SessionPhase.CLOSED:
        return session
    return None
