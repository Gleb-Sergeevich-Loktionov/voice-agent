"""VoiceEngine — изоляция голосового движка (раздел 3 ТЗ, КРИТИЧНО).

Оркестрация работает только с этим интерфейсом: замена OpenAI Realtime на
Soniox STT -> LLM -> ElevenLabs TTS требует только новой реализации VoiceEngine.
События наружу — через коллбэки on_transcript / on_function_call.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..models import AgentConfig, CallMetrics, LeadContext
from ..telephony.base import AudioChannel

OnTranscript = Callable[[str, str], Awaitable[None]]              # (role, text)
OnFunctionCall = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]  # (name, args) -> result


@dataclass
class VoiceSessionConfig:
    agent: AgentConfig
    context: LeadContext
    channel: AudioChannel
    on_transcript: OnTranscript
    on_function_call: OnFunctionCall
    answered_at_monotonic: float  # точка отсчёта t_greeting
    max_duration_sec: float = 300.0
    reply_silence_timeout_sec: float = 15.0


@dataclass
class VoiceSessionOutcome:
    end_reason: str
    metrics: CallMetrics = field(default_factory=CallMetrics)
    error: str = ""


class VoiceEngine(abc.ABC):
    """Контракт: start_session ведёт диалог до конца и возвращает итог сессии.

    push_context — добавление контекста в идущую сессию; hangup — внешнее
    принудительное завершение (например, вачдог оркестратора).
    """

    @abc.abstractmethod
    async def start_session(self, cfg: VoiceSessionConfig) -> VoiceSessionOutcome: ...

    @abc.abstractmethod
    async def push_context(self, extra: dict[str, Any]) -> None: ...

    @abc.abstractmethod
    async def hangup(self, reason: str) -> None: ...
