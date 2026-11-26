"""Issue admission requests on whichever port is the active entrance."""

from admission.decisions import AdmissionConflict
from admission.ledger import AdmissionLedger
from admission.receipts import AdmissionReceipt, build_admission_receipt, resolve_admission_replay
from admission.tickets import build_ticket
from reversal.ledger import EntryReversalLedger, ExitReversalLedger
from session.configuration import SessionConfiguration
from session.lifecycle import SessionPhase, read_session
from session.storage import PortDatabases, StoreUnavailable, write_transaction


def _reversed_configuration(status: dict) -> SessionConfiguration:
    return SessionConfiguration(
        status['session_id'],
        (status['first_gate'], status['second_gate']),
        status['new_entrance'],
        status['new_exit'],
    )


def _resolve_or_legacy(exit_ledger, session_id: str, gate: str, request_id: str, visitor_id: str):
    original = exit_ledger.find_reverse_admission(session_id, request_id)
    if original is not None:
        return resolve_admission_replay(original, gate, visitor_id)
    legacy = exit_ledger.find_legacy_admission(session_id, request_id)
    if legacy is not None:
        if (gate, visitor_id) != (legacy['gate'], legacy['visitor_id']):
            raise AdmissionConflict('admission_request_conflict')
        return legacy['receipt']
    return None


def _issue_old_direction(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, visitor_id: str,
    recorded,
) -> AdmissionReceipt:
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            ledger = AdmissionLedger(connection)
            original = ledger.find_request(session_id, request_id)
            if original is not None:
                return resolve_admission_replay(original, gate, visitor_id)

            session = read_session(connection, session_id)
            if gate != session.configuration.entrance:
                raise AdmissionConflict('wrong_entrance')
            # A reversal acceptance already stops old-direction first issues,
            # whether or not the closing phase has been reached.
            if session.phase is not SessionPhase.OPEN or recorded is not None:
                raise AdmissionConflict('admissions_stopped')
            sequence = ledger.next_sequence(session_id)
            ticket = build_ticket(session.configuration, visitor_id, sequence)
            receipt = build_admission_receipt(request_id, ticket, key)
            ledger.record_issue(receipt)
    return receipt


def _issue_new_direction(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, visitor_id: str, phase: SessionPhase,
) -> AdmissionReceipt:
    with databases.open_exit(writable=True) as connection:
        with write_transaction(connection):
            exit_ledger = ExitReversalLedger(connection)
            replayed = _resolve_or_legacy(
                exit_ledger, session_id, gate, request_id, visitor_id,
            )
            if replayed is not None:
                return replayed

            status = exit_ledger.find_status(session_id)
            if status is None or not status['active']:
                raise AdmissionConflict('reverse_entrance_not_ready')
            if status['admissions_stopped'] or phase is not SessionPhase.OPEN:
                raise AdmissionConflict('admissions_stopped')
            configuration = _reversed_configuration({**status, 'session_id': session_id})
            if gate != configuration.entrance:
                raise AdmissionConflict('wrong_entrance')

            sequence = exit_ledger.next_reverse_entry_sequence(
                session_id, status['old_entry_max'],
            )
            ticket = build_ticket(configuration, visitor_id, sequence)
            receipt = build_admission_receipt(request_id, ticket, key)
            exit_ledger.record_reverse_admission(receipt)
    return receipt


def _issue_without_entry(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, visitor_id: str,
) -> AdmissionReceipt:
    """The original entrance port is offline; the new entrance works alone."""
    with databases.open_exit(writable=True) as connection:
        with write_transaction(connection):
            exit_ledger = ExitReversalLedger(connection)
            replayed = _resolve_or_legacy(
                exit_ledger, session_id, gate, request_id, visitor_id,
            )
            if replayed is not None:
                return replayed

            status = exit_ledger.find_status(session_id)
            if status is None:
                # Whether this port may act cannot be determined without the
                # authoritative entrance-side facts.
                raise StoreUnavailable('entry')
            if not status['active']:
                raise AdmissionConflict('reverse_entrance_not_ready')
            if status['admissions_stopped']:
                raise AdmissionConflict('admissions_stopped')
            configuration = _reversed_configuration({**status, 'session_id': session_id})
            if gate != configuration.entrance:
                raise AdmissionConflict('wrong_entrance')

            sequence = exit_ledger.next_reverse_entry_sequence(
                session_id, status['old_entry_max'],
            )
            ticket = build_ticket(configuration, visitor_id, sequence)
            receipt = build_admission_receipt(request_id, ticket, key)
            exit_ledger.record_reverse_admission(receipt)
    return receipt


def admit(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, visitor_id: str,
) -> AdmissionReceipt:
    try:
        with databases.open_entry() as connection:
            session = read_session(connection, session_id)
            recorded = EntryReversalLedger(connection).find_request(session_id)
    except StoreUnavailable as error:
        if error.side != 'entry':
            raise
        return _issue_without_entry(
            databases, key, session_id=session_id, gate=gate,
            request_id=request_id, visitor_id=visitor_id,
        )

    if recorded is not None and recorded['status'] == 'reversed' and gate == session.configuration.exit:
        return _issue_new_direction(
            databases, key, session_id=session_id, gate=gate,
            request_id=request_id, visitor_id=visitor_id, phase=session.phase,
        )
    return _issue_old_direction(
        databases, key, session_id=session_id, gate=gate,
        request_id=request_id, visitor_id=visitor_id, recorded=recorded,
    )
