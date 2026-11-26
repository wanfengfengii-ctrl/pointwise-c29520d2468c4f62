from dataclasses import dataclass
from enum import Enum

from reconcile.evidence import EvidenceUnavailable, SessionEvidence
from reconcile.pairing import Reconciliation, pair_by_ticket


class ReconciliationStatus(str, Enum):
    UNAVAILABLE = 'awaiting_evidence'
    OUTSTANDING = 'outstanding'
    READY = 'ready'


@dataclass(frozen=True)
class ReconciliationAssessment:
    session_id: str
    status: ReconciliationStatus
    reconciliation: Reconciliation | None


def assess_reconciliation(evidence: SessionEvidence | EvidenceUnavailable) -> ReconciliationAssessment:
    if isinstance(evidence, EvidenceUnavailable):
        return ReconciliationAssessment(evidence.session_id, ReconciliationStatus.UNAVAILABLE, None)
    result = pair_by_ticket(evidence)
    status = ReconciliationStatus.OUTSTANDING if result.pending else ReconciliationStatus.READY
    return ReconciliationAssessment(evidence.session_id, status, result)
