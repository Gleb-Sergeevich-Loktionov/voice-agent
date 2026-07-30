"""Доменные модели. Только stdlib — ядро не зависит от FastAPI/БД."""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def utcnow() -> float:
    return time.time()


class CallStatus(str, Enum):
    CREATED = "created"
    CALLING = "calling"
    ANSWERED = "answered"
    COMPLETED = "completed"
    NO_ANSWER = "no_answer"
    FAILED = "failed"


TERMINAL_STATUSES = {CallStatus.COMPLETED, CallStatus.NO_ANSWER, CallStatus.FAILED}


class EndReason(str, Enum):
    AGENT_HANGUP = "agent_hangup"            # агент корректно завершил разговор
    CLIENT_HANGUP = "client_hangup"          # клиент положил трубку
    MAX_DURATION = "max_duration_exceeded"   # защита от бесконечного разговора
    DIAL_TIMEOUT = "dial_timeout"            # недозвон
    STAGE_TIMEOUT = "stage_timeout"          # таймаут стадии
    TECH_ERROR = "technical_error"


# Поля серверного инструмента save_call_result (раздел 4 ТЗ).
SAVE_CALL_RESULT_FIELDS = [
    "name",                # имя
    "business_area",       # направление бизнеса
    "city",                # город
    "need",                # потребность
    "budget",              # бюджет
    "call_outcome",        # результат разговора
    "manager_call_needed", # нужен ли звонок менеджера
    "contact_time",        # удобное время связи
]


@dataclass
class Question:
    field: str  # имя поля результата, которое закрывает вопрос
    text: str


@dataclass
class AgentConfig:
    id: str
    name: str
    company: str
    greeting_template: str
    system_instruction: str
    call_goal: str
    questions: list[Question]
    required_fields: list[str]
    voice: str = "marin"
    max_duration_sec: int = 300
    recording_notice_enabled: bool = True  # допущение 6

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "AgentConfig":
        d = dict(d)
        d["questions"] = [Question(**q) for q in d.get("questions", [])]
        return AgentConfig(**d)


def default_agent() -> AgentConfig:
    """Агент по умолчанию — первичная квалификация лидов рекламного агентства."""
    return AgentConfig(
        id="agent_default",
        name="Анна",
        company="Рекламное агентство",
        greeting_template=(
            "{name}, добрый день! Это {agent_name} из компании «{company}». "
            "{recording_notice}Вы оставили номер в переписке по теме "
            "«{service}» {source_phrase}. Удобно сейчас говорить?"
        ),
        system_instruction=(
            "Ты — вежливый голосовой ассистент отдела продаж. Говори только "
            "по-русски, короткими фразами, по одному вопросу за раз."
        ),
        call_goal="Первичная квалификация лида и сбор данных для менеджера.",
        questions=[
            Question("business_area", "Подскажите, какое у вас направление бизнеса?"),
            Question("city", "Из какого вы города?"),
            Question("need", "Какая у вас сейчас основная задача по продвижению?"),
            Question("budget", "Какой бюджет на продвижение вы рассматриваете?"),
            Question("manager_call_needed", "Хотите, чтобы наш менеджер позвонил вам с деталями?"),
            Question("contact_time", "В какое время вам удобно принять звонок менеджера?"),
        ],
        required_fields=[
            "name", "business_area", "city", "need", "budget",
            "call_outcome", "manager_call_needed",
        ],
    )


@dataclass
class LeadContext:
    name: str = ""
    source: str = ""
    service: str = ""
    last_message: str = ""
    conversation_summary: str = ""
    known_fields: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "LeadContext":
        allowed = {"name", "source", "service", "last_message",
                   "conversation_summary", "known_fields"}
        return LeadContext(**{k: v for k, v in (d or {}).items() if k in allowed})


@dataclass
class CallRequest:
    id: str
    agent_id: str
    phone: str
    external_lead_id: str
    idempotency_key: str
    context: LeadContext
    callback_url: str
    created_at: float = field(default_factory=utcnow)


@dataclass
class TranscriptEntry:
    role: str  # "agent" | "client" | "system"
    text: str
    ts: float = field(default_factory=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CallMetrics:
    """Метрики латентности (мс) — пишутся в лог каждого звонка."""
    t_greeting_ms: float | None = None        # ответ -> начало приветствия
    t_response_ms: list[float] = field(default_factory=list)  # конец реплики клиента -> начало ответа
    t_barge_in_ms: list[float] = field(default_factory=list)  # перебивание -> тишина

    def to_dict(self) -> dict[str, Any]:
        def stats(xs: list[float]) -> dict[str, float] | None:
            if not xs:
                return None
            return {"avg": round(sum(xs) / len(xs), 1), "max": round(max(xs), 1),
                    "values": [round(x, 1) for x in xs]}
        return {
            "t_greeting_ms": round(self.t_greeting_ms, 1) if self.t_greeting_ms is not None else None,
            "t_response_ms": stats(self.t_response_ms),
            "t_barge_in_ms": stats(self.t_barge_in_ms),
        }


@dataclass
class CallRecord:
    id: str
    call_request_id: str
    agent_id: str
    phone: str
    external_lead_id: str
    callback_url: str
    status: CallStatus = CallStatus.CREATED
    created_at: float = field(default_factory=utcnow)
    answered_at: float | None = None
    ended_at: float | None = None
    duration_sec: float | None = None
    transcript: list[TranscriptEntry] = field(default_factory=list)
    summary: str = ""
    result: dict[str, Any] | None = None      # структурированные поля квалификации
    outcome: str = ""                          # итог разговора
    end_reason: str = ""                       # причина завершения
    error: str = ""                            # техническая ошибка
    metrics: CallMetrics = field(default_factory=CallMetrics)
    recording_url: str = ""                    # если провайдер отдаёт запись
    webhook_delivered: bool | None = None
    webhook_attempts: int = 0

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.id,
            "call_request_id": self.call_request_id,
            "agent_id": self.agent_id,
            "phone": self.phone,
            "external_lead_id": self.external_lead_id,
            "status": self.status.value,
            "created_at": self.created_at,
            "answered_at": self.answered_at,
            "ended_at": self.ended_at,
            "duration_sec": self.duration_sec,
            "transcript": [t.to_dict() for t in self.transcript],
            "summary": self.summary,
            "result": self.result,
            "outcome": self.outcome,
            "end_reason": self.end_reason,
            "error": self.error,
            "metrics": self.metrics.to_dict(),
            "recording_url": self.recording_url,
            "webhook_delivered": self.webhook_delivered,
            "webhook_attempts": self.webhook_attempts,
        }
