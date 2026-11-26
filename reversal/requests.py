"""Request parsing and response views for the reversal workflow."""

from session.configuration import SessionConfiguration, is_identifier


class ReversalConflict(ValueError):
    """A semantically valid reversal request that the current state rejects (409)."""


class ReversalRequestInvalid(ValueError):
    """A malformed reversal request body (400)."""


def parse_reversal_body(body: object) -> dict:
    if not isinstance(body, dict) or body.keys() != {'expected_direction'}:
        raise ReversalRequestInvalid('expected_direction_body')
    direction = body['expected_direction']
    if not isinstance(direction, dict) or direction.keys() != {'entrance', 'exit'}:
        raise ReversalRequestInvalid('invalid_direction')
    entrance, exit_gate = direction['entrance'], direction['exit']
    if not is_identifier(entrance) or not is_identifier(exit_gate) or entrance == exit_gate:
        raise ReversalRequestInvalid('invalid_direction')
    return {'entrance': entrance, 'exit': exit_gate}


def reversed_direction(configuration: SessionConfiguration) -> dict:
    return {'entrance': configuration.exit, 'exit': configuration.entrance}


def awaiting_view(session_id: str, reversal_id: str) -> dict:
    return {
        'session_id': session_id,
        'reversal_id': reversal_id,
        'status': 'awaiting_clearance',
    }


def reversed_view(session_id: str, reversal_id: str, configuration: SessionConfiguration) -> dict:
    return {
        'session_id': session_id,
        'reversal_id': reversal_id,
        'status': 'reversed',
        'direction': reversed_direction(configuration),
    }
