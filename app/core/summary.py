"""Детерминированная генерация резюме звонка из структурированного результата.

Решение (см. implementation-notes, D-05): в MVP резюме собирается из полей
save_call_result и транскрипции без обращения к LLM — это делает mock-E2E
воспроизводимым и не тратит бюджет API. LLM-резюме — кандидат в v2.
"""
from __future__ import annotations

from .models import CallRecord, CallStatus

_FIELD_LABELS = [
    ("name", "имя"),
    ("business_area", "направление бизнеса"),
    ("city", "город"),
    ("need", "потребность"),
    ("budget", "бюджет"),
    ("call_outcome", "итог"),
    ("contact_time", "удобное время связи"),
]


def build_summary(call: CallRecord) -> str:
    if call.status is CallStatus.NO_ANSWER:
        return "Недозвон: абонент не ответил."
    if call.status is CallStatus.FAILED:
        return f"Звонок не состоялся из-за технической ошибки: {call.error or 'см. лог'}."
    result = call.result or {}
    bits: list[str] = []
    for key, label in _FIELD_LABELS:
        value = result.get(key)
        if value not in (None, "", [], {}):
            bits.append(f"{label} — {value}")
    manager = result.get("manager_call_needed")
    if manager is not None:
        bits.append("нужен звонок менеджера" if manager else "звонок менеджера не требуется")
    replies = sum(1 for t in call.transcript if t.role == "client")
    head = "Квалификационный звонок завершён"
    if call.end_reason == "max_duration_exceeded":
        head += " по лимиту длительности"
    body = "; ".join(bits) if bits else "данные квалификации собрать не удалось"
    return f"{head}. {body}. Реплик клиента: {replies}."
