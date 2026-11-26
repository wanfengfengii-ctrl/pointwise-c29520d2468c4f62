from session.configuration import parse_configuration
from session.lifecycle import SessionPhase, SessionRecord, register_open_session
from session.storage import PortDatabases, write_transaction


class SessionConflict(ValueError):
    pass


def open_session(databases: PortDatabases, body: dict) -> SessionRecord:
    configuration = parse_configuration(body)
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            if not register_open_session(connection, configuration):
                raise SessionConflict('session_already_exists')
    return SessionRecord(configuration, SessionPhase.OPEN)
