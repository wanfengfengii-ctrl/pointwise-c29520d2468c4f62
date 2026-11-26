from dataclasses import asdict, dataclass

from departure.stamping import ExitStamp
from departure.validation import DepartureConflict


@dataclass(frozen=True)
class DepartureReceipt:
    request_id: str
    stamp: ExitStamp
    presented_proof: str

    def as_dict(self) -> dict:
        return {'request_id': self.request_id, 'departure': asdict(self.stamp)}

    @classmethod
    def from_dict(cls, value: dict, proof: str):
        return cls(value['request_id'], ExitStamp(**value['departure']), proof)


def build_departure_receipt(request_id: str, stamp: ExitStamp, proof: str) -> DepartureReceipt:
    return DepartureReceipt(request_id, stamp, proof)


def resolve_departure_replay(receipt: DepartureReceipt, gate: str, proof: str) -> DepartureReceipt:
    if (gate, proof) != (receipt.stamp.exit, receipt.presented_proof):
        raise DepartureConflict('departure_request_conflict')
    return receipt
