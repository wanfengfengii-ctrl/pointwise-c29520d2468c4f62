from admission.tickets import AdmissionTicket, InvalidTicketProof, verify_ticket_proof


class DepartureConflict(ValueError):
    pass


def validate_departure(proof: str, key: bytes, session_id: str, gate: str) -> AdmissionTicket:
    try:
        ticket = verify_ticket_proof(proof, key)
    except InvalidTicketProof as error:
        raise DepartureConflict('invalid_ticket_proof') from error
    if ticket.session_id != session_id:
        raise DepartureConflict('wrong_ticket_session')
    if ticket.exit != gate:
        raise DepartureConflict('wrong_exit')
    return ticket
