from closing.eligibility import ClosingDecision, evaluate_closing
from closing.filing import file_summary_once, find_filed_summary
from closing.summary import build_summary
from reconcile.eligibility import assess_reconciliation
from reconcile.evidence import EvidenceUnavailable, read_session_evidence
from session.lifecycle import SessionPhase, mark_session_closed, stop_new_admissions
from session.storage import PortDatabases, StoreUnavailable, write_transaction


def close_session(databases: PortDatabases, session_id: str) -> dict | ClosingDecision:
    try:
        with databases.open_entry() as connection:
            original = find_filed_summary(connection, session_id)
        if original is not None:
            return original

        with databases.open_entry(writable=True) as connection:
            with write_transaction(connection):
                session = stop_new_admissions(connection, session_id)
                if session.phase is SessionPhase.CLOSED:
                    original = find_filed_summary(connection, session_id)
                    if original is None:
                        raise RuntimeError('closed session has no summary')
                    return original

        evidence = read_session_evidence(databases, session_id)
        decision = evaluate_closing(session, assess_reconciliation(evidence))
        ready = decision.ready_evidence
        if ready is None:
            return decision

        summary = build_summary(ready)
        with databases.open_entry(writable=True) as connection:
            with write_transaction(connection):
                original = find_filed_summary(connection, session_id)
                if original is not None:
                    return original
                filed = file_summary_once(connection, summary)
                mark_session_closed(connection, session_id)
        return filed
    except StoreUnavailable as error:
        evidence = EvidenceUnavailable(session_id, error.side)
        return ClosingDecision(assess_reconciliation(evidence))
