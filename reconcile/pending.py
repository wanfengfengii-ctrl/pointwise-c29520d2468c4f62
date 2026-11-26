from reconcile.eligibility import ReconciliationAssessment, assess_reconciliation
from reconcile.evidence import EvidenceUnavailable, read_session_evidence
from session.lifecycle import read_session
from session.storage import PortDatabases, StoreUnavailable


def get_pending(databases: PortDatabases, session_id: str) -> ReconciliationAssessment:
    try:
        with databases.open_entry() as connection:
            read_session(connection, session_id)
    except StoreUnavailable as error:
        return assess_reconciliation(EvidenceUnavailable(session_id, error.side))
    return assess_reconciliation(read_session_evidence(databases, session_id))


def build_pending_view(assessment: ReconciliationAssessment) -> dict:
    view = {'session_id': assessment.session_id, 'status': assessment.status.value}
    result = assessment.reconciliation
    if result is None:
        return view
    view['paired'] = [
        {
            'ticket_id': visit.admission.ticket.ticket_id,
            'entry_sequence': visit.admission.ticket.entry_sequence,
            'exit_sequence': visit.departure.stamp.exit_sequence,
        }
        for visit in result.paired
    ]
    view['pending'] = list(result.pending)
    return view
