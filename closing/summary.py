from dataclasses import dataclass

from reconcile.pairing import PairedVisit, Reconciliation


@dataclass(frozen=True)
class SummaryLine:
    visit: PairedVisit

    def as_dict(self) -> dict:
        ticket = self.visit.admission.ticket
        stamp = self.visit.departure.stamp
        return {
            'ticket_id': ticket.ticket_id,
            'visitor_id': ticket.visitor_id,
            'entrance': ticket.entrance,
            'exit': stamp.exit,
            'entry_sequence': ticket.entry_sequence,
            'exit_sequence': stamp.exit_sequence,
            'admission': self.visit.admission.as_dict(),
            'departure': self.visit.departure.as_dict(),
        }


@dataclass(frozen=True)
class ClosedSummary:
    session_id: str
    lines: tuple[SummaryLine, ...]

    def as_dict(self) -> dict:
        return {
            'session_id': self.session_id,
            'passage_count': len(self.lines),
            'lines': [line.as_dict() for line in self.lines],
        }


def build_summary(reconciliation: Reconciliation) -> ClosedSummary:
    if reconciliation.pending:
        raise ValueError('a closed summary requires all admissions to be paired')
    visits = sorted(reconciliation.paired, key=lambda visit: visit.admission.ticket.entry_sequence)
    return ClosedSummary(reconciliation.session_id, tuple(SummaryLine(visit) for visit in visits))
