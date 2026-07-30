"""State machine звонка: created -> calling -> answered -> completed | no_answer | failed.

Единственная точка изменения статуса звонка. Недопустимые переходы
невозможны (InvalidTransition), терминальные статусы неизменяемы.
"""
from __future__ import annotations

from .models import TERMINAL_STATUSES, CallRecord, CallStatus, utcnow

ALLOWED_TRANSITIONS: dict[CallStatus, set[CallStatus]] = {
    CallStatus.CREATED: {CallStatus.CALLING, CallStatus.FAILED},
    CallStatus.CALLING: {CallStatus.ANSWERED, CallStatus.NO_ANSWER, CallStatus.FAILED},
    CallStatus.ANSWERED: {CallStatus.COMPLETED, CallStatus.FAILED},
    CallStatus.COMPLETED: set(),
    CallStatus.NO_ANSWER: set(),
    CallStatus.FAILED: set(),
}

# Таймауты стадий, сек (защита от зависших звонков). Переопределяются настройками.
DEFAULT_STAGE_TIMEOUTS: dict[CallStatus, float] = {
    CallStatus.CREATED: 60.0,    # в очереди до начала набора
    CallStatus.CALLING: 30.0,    # ожидание ответа абонента
    CallStatus.ANSWERED: 330.0,  # max_duration_sec агента + запас; уточняется на звонке
}


class InvalidTransition(Exception):
    def __init__(self, current: CallStatus, target: CallStatus):
        self.current, self.target = current, target
        super().__init__(f"Недопустимый переход статуса: {current.value} -> {target.value}")


def can_transition(current: CallStatus, target: CallStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def is_terminal(status: CallStatus) -> bool:
    return status in TERMINAL_STATUSES


def transition(call: CallRecord, target: CallStatus) -> CallRecord:
    """Переводит звонок в новый статус или бросает InvalidTransition.

    Вызывать только под per-call asyncio.Lock (см. orchestrator) — это
    исключает гонки при параллельных событиях телефонии.
    """
    if not can_transition(call.status, target):
        raise InvalidTransition(call.status, target)
    call.status = target
    now = utcnow()
    if target is CallStatus.ANSWERED:
        call.answered_at = now
    if is_terminal(target):
        call.ended_at = now
        if call.answered_at is not None and call.duration_sec is None:
            call.duration_sec = round(now - call.answered_at, 2)
    return call
