"""Register departures at the physical port named on the ticket's exit gate."""

from departure.ledger import DepartureLedger
from departure.receipts import DepartureReceipt, build_departure_receipt, resolve_departure_replay
from departure.stamping import stamp_departure
from departure.validation import DepartureConflict, validate_departure
from reversal.ledger import EntryReversalLedger, ExitReversalLedger
from session.lifecycle import read_session
from session.storage import PortDatabases, StoreUnavailable, write_transaction


def _stamp_receipt(request_id: str, ticket, gate: str, sequence: int, proof: str) -> DepartureReceipt:
    return build_departure_receipt(request_id, stamp_departure(ticket, gate, sequence), proof)


def _register_old_exit(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, proof: str,
) -> DepartureReceipt:
    with databases.open_exit(writable=True) as connection:
        with write_transaction(connection):
            ledger = DepartureLedger(connection)
            original = ledger.find_request(session_id, request_id)
            if original is not None:
                return resolve_departure_replay(original, gate, proof)

            ticket = validate_departure(proof, key, session_id, gate)
            if ledger.find_exit(session_id, ticket.ticket_id) is not None:
                raise DepartureConflict('ticket_already_departed')
            sequence = ledger.next_sequence(session_id)
            receipt = _stamp_receipt(request_id, ticket, gate, sequence, proof)
            ledger.record_departure(receipt)
    return receipt


def _register_new_exit(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, proof: str, old_exit_max: int,
) -> DepartureReceipt:
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            entry_ledger = EntryReversalLedger(connection)

            original = entry_ledger.find_reverse_departure(session_id, request_id)
            if original is not None:
                return resolve_departure_replay(original, gate, proof)
            legacy = entry_ledger.find_legacy_exit(session_id, request_id)
            if legacy is not None:
                return resolve_departure_replay(legacy, gate, proof)

            ticket = validate_departure(proof, key, session_id, gate)
            if entry_ledger.find_reverse_exit(session_id, ticket.ticket_id) is not None:
                raise DepartureConflict('ticket_already_departed')
            sequence = entry_ledger.next_reverse_exit_sequence(
                session_id, old_exit_max,
            )
            receipt = _stamp_receipt(request_id, ticket, gate, sequence, proof)
            entry_ledger.record_reverse_departure(receipt)
    return receipt


def _register_without_entry(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, proof: str,
) -> DepartureReceipt:
    """Entrance port offline: old-direction exits stay decidable at this port."""
    with databases.open_exit(writable=True) as connection:
        with write_transaction(connection):
            ledger = DepartureLedger(connection)
            original = ledger.find_request(session_id, request_id)
            if original is not None:
                return resolve_departure_replay(original, gate, proof)

            ticket = validate_departure(proof, key, session_id, gate)
            status = ExitReversalLedger(connection).find_status(session_id)
            if status is not None and ticket.exit == status['new_exit']:
                # Reverse-direction exits belong to the offline entrance port.
                raise StoreUnavailable('entry')
            if ledger.find_exit(session_id, ticket.ticket_id) is not None:
                raise DepartureConflict('ticket_already_departed')
            sequence = ledger.next_sequence(session_id)
            receipt = _stamp_receipt(request_id, ticket, gate, sequence, proof)
            ledger.record_departure(receipt)
    return receipt


def register_departure(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, proof: str,
) -> DepartureReceipt:
    try:
        with databases.open_entry() as connection:
            session = read_session(connection, session_id)
            recorded = EntryReversalLedger(connection).find_request(session_id)
    except StoreUnavailable as error:
        if error.side != 'entry':
            raise
        return _register_without_entry(
            databases, key, session_id=session_id, gate=gate,
            request_id=request_id, proof=proof,
        )

    is_new_exit = (
        recorded is not None and recorded['status'] == 'reversed'
        and gate == session.configuration.entrance
    )
    if is_new_exit:
        return _register_new_exit(
            databases, key, session_id=session_id, gate=gate,
            request_id=request_id, proof=proof, old_exit_max=recorded['old_exit_max'],
        )
    return _register_old_exit(
        databases, key, session_id=session_id, gate=gate,
        request_id=request_id, proof=proof,
    )
