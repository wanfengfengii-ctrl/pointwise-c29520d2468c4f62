from dataclasses import dataclass

from reconcile.eligibility import ReconciliationAssessment, ReconciliationStatus
from reconcile.pairing import Reconciliation
from session.lifecycle import SessionPhase, SessionRecord


@dataclass(frozen=True)
class ClosingDecision:
    assessment: ReconciliationAssessment

    @property
    def ready_evidence(self) -> Reconciliation | None:
        if self.assessment.status is ReconciliationStatus.READY:
            return self.assessment.reconciliation
        return None


def evaluate_closing(session: SessionRecord, assessment: ReconciliationAssessment) -> ClosingDecision:
    if session.phase is not SessionPhase.CLOSING or session.session_id != assessment.session_id:
        raise RuntimeError('closing requires evidence for the stopped session')
    return ClosingDecision(assessment)
