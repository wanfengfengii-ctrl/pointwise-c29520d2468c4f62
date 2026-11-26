from dataclasses import dataclass

from admission.ledger import AdmissionLedger
from admission.receipts import AdmissionReceipt
from departure.ledger import DepartureLedger
from departure.receipts import DepartureReceipt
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
    try:
        with databases.open_exit() as connection:
            departures = DepartureLedger(connection).list_exits(session_id)
        with databases.open_entry() as connection:
            admissions = AdmissionLedger(connection).list_issues(session_id)
    except StoreUnavailable as error:
        return EvidenceUnavailable(session_id, error.side)
    return SessionEvidence(session_id, admissions, departures)
