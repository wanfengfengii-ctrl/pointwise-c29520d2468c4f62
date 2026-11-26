import base64
from dataclasses import asdict, dataclass
import hmac
import json

from session.configuration import SessionConfiguration


class InvalidTicketProof(ValueError):
    pass


@dataclass(frozen=True)
class AdmissionTicket:
    session_id: str
    ticket_id: str
    visitor_id: str
    entrance: str
    exit: str
    entry_sequence: int


def build_ticket(
    configuration: SessionConfiguration, visitor_id: str, sequence: int,
) -> AdmissionTicket:
    return AdmissionTicket(
        session_id=configuration.session_id,
        ticket_id=f'{configuration.session_id}:{sequence}',
        visitor_id=visitor_id,
        entrance=configuration.entrance,
        exit=configuration.exit,
        entry_sequence=sequence,
    )


def sign_ticket(ticket: AdmissionTicket, key: bytes) -> str:
    raw = json.dumps(asdict(ticket), sort_keys=True, separators=(',', ':')).encode('ascii')
    payload = base64.urlsafe_b64encode(raw)
    signature = hmac.digest(key, payload, 'sha256').hex()
    return f'{payload.decode("ascii")}.{signature}'


def verify_ticket_proof(proof: str, key: bytes) -> AdmissionTicket:
    try:
        payload, signature = proof.encode('ascii').split(b'.')
    except ValueError as error:
        raise InvalidTicketProof('invalid_ticket_proof') from error

    expected = hmac.digest(key, payload, 'sha256').hex().encode('ascii')
    if not hmac.compare_digest(signature, expected):
        raise InvalidTicketProof('invalid_ticket_proof')
    try:
        raw = base64.b64decode(payload, altchars=b'-_', validate=True)
        ticket = AdmissionTicket(**json.loads(raw))
    except (ValueError, TypeError) as error:
        raise InvalidTicketProof('invalid_ticket_proof') from error
    if type(ticket.entry_sequence) is not int or ticket.entry_sequence < 1:
        raise InvalidTicketProof('invalid_ticket_proof')
    return ticket
