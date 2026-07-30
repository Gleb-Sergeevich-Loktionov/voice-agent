"""M1: unit-тесты state machine — недопустимые переходы невозможны (DoD)."""
from app.core.models import CallRecord, CallStatus
from app.core.state_machine import (ALLOWED_TRANSITIONS, InvalidTransition,
                                    can_transition, is_terminal, transition)


def _call() -> CallRecord:
    return CallRecord(id="call_1", call_request_id="creq_1", agent_id="agent_default",
                      phone="+79261234567", external_lead_id="lead-1", callback_url="")


def test_happy_path_created_calling_answered_completed():
    call = _call()
    transition(call, CallStatus.CALLING)
    transition(call, CallStatus.ANSWERED)
    assert call.answered_at is not None
    transition(call, CallStatus.COMPLETED)
    assert call.ended_at is not None
    assert call.duration_sec is not None and call.duration_sec >= 0


def test_no_answer_path():
    call = _call()
    transition(call, CallStatus.CALLING)
    transition(call, CallStatus.NO_ANSWER)
    assert is_terminal(call.status)


def test_invalid_transitions_raise():
    call = _call()
    for target in (CallStatus.ANSWERED, CallStatus.COMPLETED, CallStatus.NO_ANSWER):
        try:
            transition(_call(), target)
            raise AssertionError(f"created -> {target} должен быть запрещён")
        except InvalidTransition:
            pass
    transition(call, CallStatus.CALLING)
    transition(call, CallStatus.ANSWERED)
    try:
        transition(call, CallStatus.NO_ANSWER)
        raise AssertionError("answered -> no_answer должен быть запрещён")
    except InvalidTransition:
        pass


def test_terminal_statuses_are_frozen():
    for terminal in (CallStatus.COMPLETED, CallStatus.NO_ANSWER, CallStatus.FAILED):
        assert ALLOWED_TRANSITIONS[terminal] == set()
        for target in CallStatus:
            assert not can_transition(terminal, target)


def test_every_status_reachable_or_initial():
    reachable = {t for targets in ALLOWED_TRANSITIONS.values() for t in targets}
    assert reachable | {CallStatus.CREATED} == set(CallStatus)
