from departure.ledger import DepartureLedger
from departure.receipts import DepartureReceipt, build_departure_receipt, resolve_departure_replay
from departure.stamping import stamp_departure
from departure.validation import DepartureConflict, validate_departure
from session.storage import PortDatabases, write_transaction


def register_departure(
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
            stamp = stamp_departure(ticket, gate, sequence)
            receipt = build_departure_receipt(request_id, stamp, proof)
            ledger.record_departure(receipt)
    return receipt
