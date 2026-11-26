from dataclasses import dataclass

from admission.ledger import AdmissionLedger
from admission.receipts import AdmissionReceipt
from departure.ledger import DepartureLedger
from departure.receipts import DepartureReceipt
from reversal.ledger import EntryReversalLedger, ExitReversalLedger
from session.storage import PortDatabases, StoreUnavailable


@dataclass(frozen=True)
class SessionEvidence:
    session_id: str
    admissions: tuple[AdmissionReceipt, ...]
    departures: tuple[DepartureReceipt, ...]


@dataclass(frozen=True)
class EvidenceUnavailable:
    session_id: str
    side: str


def read_session_evidence(
    databases: PortDatabases, session_id: str,
) -> SessionEvidence | EvidenceUnavailable:
    """Read the whole session across both directions and both physical ports."""
    try:
        with databases.open_exit() as connection:
            old_departures = DepartureLedger(connection).list_exits(session_id)
            reverse_admissions = ExitReversalLedger(connection).list_reverse_admissions(session_id)
        with databases.open_entry() as connection:
            old_admissions = AdmissionLedger(connection).list_issues(session_id)
            reverse_departures = EntryReversalLedger(connection).list_reverse_departures(session_id)
    except StoreUnavailable as error:
        return EvidenceUnavailable(session_id, error.side)

    admissions = sorted(
        (*old_admissions, *reverse_admissions),
        key=lambda receipt: receipt.ticket.entry_sequence,
    )
    departures = sorted(
        (*old_departures, *reverse_departures),
        key=lambda receipt: receipt.stamp.exit_sequence,
    )
    return SessionEvidence(session_id, tuple(admissions), tuple(departures))
