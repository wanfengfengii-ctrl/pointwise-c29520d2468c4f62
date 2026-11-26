from dataclasses import dataclass
import re


_IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,64}')


class InvalidConfiguration(ValueError):
    pass


@dataclass(frozen=True)
class SessionConfiguration:
    session_id: str
    gates: tuple[str, str]
    entrance: str
    exit: str

    def as_dict(self) -> dict:
        return {
            'session_id': self.session_id,
            'gates': list(self.gates),
            'direction': {'entrance': self.entrance, 'exit': self.exit},
        }


def is_identifier(value: object) -> bool:
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def parse_configuration(body: dict) -> SessionConfiguration:
    if body.keys() != {'session_id', 'gates', 'direction'}:
        raise InvalidConfiguration('expected_session_configuration')

    session_id = body['session_id']
    gates = body['gates']
    direction = body['direction']
    if not is_identifier(session_id):
        raise InvalidConfiguration('invalid_session_id')
    if not isinstance(gates, list) or len(gates) != 2:
        raise InvalidConfiguration('expected_two_distinct_gates')
    first, second = gates
    if not is_identifier(first) or not is_identifier(second) or first == second:
        raise InvalidConfiguration('expected_two_distinct_gates')
    if not isinstance(direction, dict) or direction.keys() != {'entrance', 'exit'}:
        raise InvalidConfiguration('invalid_direction')

    entrance, exit_gate = direction['entrance'], direction['exit']
    if entrance not in gates or exit_gate not in gates or entrance == exit_gate:
        raise InvalidConfiguration('invalid_direction')
    return SessionConfiguration(session_id, (first, second), entrance, exit_gate)
