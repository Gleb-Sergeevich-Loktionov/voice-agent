"""TelephonyAdapter — изоляция телефонии (раздел 3 ТЗ).

Две реализации: SipTelephonyAdapter (реальный провайдер) и MockTelephony
(текстовый симулятор собеседника). Оркестратор работает только с этим
интерфейсом — замена реализации не трогает оркестрацию.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Any


class AudioChannel(abc.ABC):
    """Абстракция медиаканала звонка.

    В mock-режиме по каналу ходят текстовые события (dict), в реальном —
    служебные события телефонии (аудио идёт напрямую SIP -> OpenAI Realtime).
    """

    @abc.abstractmethod
    async def send(self, event: dict[str, Any]) -> None: ...

    @abc.abstractmethod
    async def recv(self) -> dict[str, Any]:
        """Следующее входящее событие; при закрытии канала — {"type": "channel_closed"}."""

    @abc.abstractmethod
    def try_recv(self) -> dict[str, Any] | None:
        """Неблокирующее чтение (для детекции барж-ина во время речи агента)."""

    @abc.abstractmethod
    async def close(self) -> None: ...


@dataclass
class DialOutcome:
    answered: bool
    channel: AudioChannel | None = None
    error: str = ""
    recording_url: str = ""  # запись — только если провайдер отдаёт без доработки


class TelephonyAdapter(abc.ABC):
    @abc.abstractmethod
    async def dial(self, call_id: str, phone: str, timeout_sec: float) -> DialOutcome:
        """Исходящий звонок. Возвращает DialOutcome(answered=False) при недозвоне."""

    @abc.abstractmethod
    async def hangup(self, call_id: str) -> None:
        """Принудительное завершение звонка со стороны платформы."""
