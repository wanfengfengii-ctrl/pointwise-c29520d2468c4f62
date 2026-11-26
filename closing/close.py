from closing.eligibility import ClosingDecision, evaluate_closing
from closing.filing import file_summary_once, find_filed_summary
from closing.summary import build_summary
from reconcile.eligibility import assess_reconciliation
from reconcile.evidence import EvidenceUnavailable, read_session_evidence
from reversal.ledger import EntryReversalLedger, ExitReversalLedger
from session.lifecycle import SessionPhase, mark_session_closed, stop_new_admissions
from session.storage import PortDatabases, StoreUnavailable, write_transaction


def _propagate_stop(databases: PortDatabases, session_id: str) -> None:
    """Persist the no-new-first-issue decision on whichever port can admit."""
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            EntryReversalLedger(connection).ensure_stopped(session_id)
            recorded = EntryReversalLedger(connection).find_request(session_id)
    if recorded is not None and recorded['status'] == 'reversed':
        with databases.open_exit(writable=True) as connection:
            with write_transaction(connection):
                ExitReversalLedger(connection).ensure_stopped(session_id)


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
                recorded = EntryReversalLedger(connection).find_request(session_id)

        # A reversal that was accepted but cannot yet finish keeps the desk open:
        # the original application remains resumable, and closing cannot file.
        if recorded is not None and recorded['status'] == 'awaiting':
            return ClosingDecision(assess_reconciliation(
                EvidenceUnavailable(session_id, 'clearance'),
            ))

        # Reading the evidence itself proves both ports are reachable, so the
        # stop marker can now be propagated to the active entrance. A failure
        # here is reported as awaiting evidence and retried on the next close.
        evidence = read_session_evidence(databases, session_id)
        if isinstance(evidence, EvidenceUnavailable):
            return ClosingDecision(assess_reconciliation(evidence))
        _propagate_stop(databases, session_id)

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
