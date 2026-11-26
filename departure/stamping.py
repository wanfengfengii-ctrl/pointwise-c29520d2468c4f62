from dataclasses import dataclass

from admission.tickets import AdmissionTicket


@dataclass(frozen=True)
class ExitStamp:
    session_id: str
    ticket_id: str
    exit: str
    exit_sequence: int


def stamp_departure(ticket: AdmissionTicket, gate: str, sequence: int) -> ExitStamp:
    return ExitStamp(ticket.session_id, ticket.ticket_id, gate, sequence)
