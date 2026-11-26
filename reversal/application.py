"""Accept, complete and query a direction reversal request."""

import sqlite3

from admission.ledger import AdmissionLedger
from departure.ledger import DepartureLedger
from reconcile.pairing import pair_by_ticket
from reconcile.evidence import SessionEvidence
from reversal.ledger import EntryReversalLedger, ExitReversalLedger
from reversal.requests import (
    ReversalConflict,
    awaiting_view,
    reversed_view,
)
from session.lifecycle import SessionPhase, read_session
from session.storage import PortDatabases, StoreUnavailable, write_transaction


class ReversalNotFound(LookupError):
    pass


def _clearance_ready(databases: PortDatabases, session_id: str) -> bool:
    """Every admission actually issued before the stop must have a real exit."""
    with databases.open_exit() as connection:
        departures = DepartureLedger(connection).list_exits(session_id)
    with databases.open_entry() as connection:
        admissions = AdmissionLedger(connection).list_issues(session_id)
    reconciliation = pair_by_ticket(SessionEvidence(session_id, admissions, departures))
    return not reconciliation.pending


def apply_reversal(
    databases: PortDatabases, session_id: str, reversal_id: str, direction: dict,
) -> dict:
    """POST the reversal: accept it, continue it, or replay the finished result."""
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            session = read_session(connection, session_id)
            entry_ledger = EntryReversalLedger(connection)
            recorded = entry_ledger.find_request(session_id)
            if recorded is None:
                if session.phase is not SessionPhase.OPEN:
                    raise ReversalConflict('reversal_not_accepted')
                if (direction['entrance'], direction['exit']) != (
                    session.configuration.entrance, session.configuration.exit,
                ):
                    raise ReversalConflict('unexpected_direction')
                try:
                    entry_ledger.insert_request(session_id, reversal_id, direction)
                except sqlite3.IntegrityError:
                    # A concurrent POST already registered this session's reversal.
                    raise ReversalConflict('reversal_id_conflict') from None
                recorded = entry_ledger.find_request(session_id)
            else:
                if recorded['reversal_id'] != reversal_id:
                    raise ReversalConflict('reversal_id_conflict')
                if (recorded['expected_entrance'], recorded['expected_exit']) != (
                    direction['entrance'], direction['exit'],
                ):
                    raise ReversalConflict('unexpected_direction')
            configuration = session.configuration
            if recorded['status'] == 'reversed':
                return reversed_view(session_id, reversal_id, configuration)
            awaiting = awaiting_view(session_id, reversal_id)

    # Acceptance only needs the original entrance port. The stop must hold even
    # when the original exit port is unreachable, so an unreadable peer port
    # leaves the application awaiting rather than failing.
    try:
        cleared = _clearance_ready(databases, session_id)
    except StoreUnavailable:
        return awaiting
    if not cleared:
        return awaiting

    # Both ports are readable at this point, so collect the committed
    # old-direction facts once. Every listed ticket already has a real exit.
    with databases.open_entry() as connection:
        admissions = AdmissionLedger(connection).list_issues(session_id)
        session = read_session(connection, session_id)
    with databases.open_exit() as connection:
        departures = DepartureLedger(connection).list_exits(session_id)
    old_entry_max = max((r.ticket.entry_sequence for r in admissions), default=0)
    old_exit_max = max((r.stamp.exit_sequence for r in departures), default=0)

    # First make the original entrance port durably reversed. If the process
    # stops before the other port catches up, a replay resumes from here.
    with databases.open_entry(writable=True) as connection:
        with write_transaction(connection):
            entry_ledger = EntryReversalLedger(connection)
            recorded = entry_ledger.find_request(session_id)
            if recorded['status'] != 'reversed':
                entry_ledger.mark_reversed(session_id, old_exit_max)
            entry_ledger.mirror_legacy_exits(session_id, departures)

    # Then activate the new entrance on the original exit port, including the
    # request-id mirrors that keep scopes enforced during later outages.
    with databases.open_exit(writable=True) as connection:
        with write_transaction(connection):
            exit_ledger = ExitReversalLedger(connection)
            exit_ledger.activate(
                session_id, reversal_id,
                session.configuration.gates,
                {'entrance': session.configuration.exit, 'exit': session.configuration.entrance},
                old_entry_max=old_entry_max, old_exit_max=old_exit_max,
            )
            exit_ledger.mirror_legacy_admissions(session_id, admissions)

    return reversed_view(session_id, reversal_id, session.configuration)


def get_reversal(databases: PortDatabases, session_id: str, reversal_id: str) -> dict:
    """Read-only query by the original application id."""
    with databases.open_entry() as connection:
        session = read_session(connection, session_id)
        recorded = EntryReversalLedger(connection).find_request(session_id)
    if recorded is None or recorded['reversal_id'] != reversal_id:
        raise ReversalNotFound(reversal_id)
    if recorded['status'] == 'reversed':
        return reversed_view(session_id, reversal_id, session.configuration)
    return awaiting_view(session_id, reversal_id)
