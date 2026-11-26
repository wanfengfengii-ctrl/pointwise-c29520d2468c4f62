from admission.decisions import require_first_admission
from admission.ledger import AdmissionLedger
from admission.receipts import AdmissionReceipt, build_admission_receipt, resolve_admission_replay
from admission.tickets import build_ticket
from session.lifecycle import read_session
from session.storage import PortDatabases, write_transaction


def admit(
    databases: PortDatabases, key: bytes, *,
    session_id: str, gate: str, request_id: str, visitor_id: str,
) -> AdmissionReceipt:
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            ledger = AdmissionLedger(connection)
            original = ledger.find_request(session_id, request_id)
            if original is not None:
                return resolve_admission_replay(original, gate, visitor_id)

            session = read_session(connection, session_id)
            require_first_admission(session, gate)
            sequence = ledger.next_sequence(session_id)
            ticket = build_ticket(session.configuration, visitor_id, sequence)
            receipt = build_admission_receipt(request_id, ticket, key)
            ledger.record_issue(receipt)
    return receipt
