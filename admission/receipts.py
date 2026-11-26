from dataclasses import asdict, dataclass

from admission.decisions import AdmissionConflict
from admission.tickets import AdmissionTicket, sign_ticket


@dataclass(frozen=True)
class AdmissionReceipt:
    request_id: str
    ticket: AdmissionTicket
    proof: str

    def as_dict(self) -> dict:
        return {
            'request_id': self.request_id,
            'ticket': asdict(self.ticket),
            'proof': self.proof,
        }

    @classmethod
    def from_dict(cls, value: dict):
        return cls(value['request_id'], AdmissionTicket(**value['ticket']), value['proof'])


def build_admission_receipt(
    request_id: str, ticket: AdmissionTicket, key: bytes,
) -> AdmissionReceipt:
    return AdmissionReceipt(request_id, ticket, sign_ticket(ticket, key))


def resolve_admission_replay(
    receipt: AdmissionReceipt, gate: str, visitor_id: str,
) -> AdmissionReceipt:
    if (gate, visitor_id) != (receipt.ticket.entrance, receipt.ticket.visitor_id):
        raise AdmissionConflict('admission_request_conflict')
    return receipt
