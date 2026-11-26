from session.lifecycle import SessionPhase, SessionRecord


class AdmissionConflict(ValueError):
    pass


def require_first_admission(session: SessionRecord, gate: str) -> None:
    if gate != session.configuration.entrance:
        raise AdmissionConflict('wrong_entrance')
    if session.phase is not SessionPhase.OPEN:
        raise AdmissionConflict('admissions_stopped')
