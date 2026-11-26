from dataclasses import dataclass

from admission.receipts import AdmissionReceipt
from departure.receipts import DepartureReceipt
from reconcile.evidence import SessionEvidence


@dataclass(frozen=True)
class PairedVisit:
    admission: AdmissionReceipt
    departure: DepartureReceipt


@dataclass(frozen=True)
class Reconciliation:
    session_id: str
    paired: tuple[PairedVisit, ...]
    pending: tuple[str, ...]


def pair_by_ticket(evidence: SessionEvidence) -> Reconciliation:
    departures = {
        (receipt.stamp.session_id, receipt.stamp.ticket_id): receipt
        for receipt in evidence.departures
    }
    paired = []
    pending = []
    for admission in sorted(evidence.admissions, key=lambda receipt: receipt.ticket.entry_sequence):
        ticket = admission.ticket
        departure = departures.get((evidence.session_id, ticket.ticket_id))
        if departure is None or departure.stamp.exit != ticket.exit:
            pending.append(ticket.ticket_id)
        else:
            paired.append(PairedVisit(admission, departure))
    return Reconciliation(evidence.session_id, tuple(paired), tuple(pending))
