"""MockTelephony — текстовый симулятор собеседника для локальной разработки и QA.

Протокол событий канала (dict):
  агент -> клиент: {type: agent_speech_start | agent_text {text} |
                    agent_speech_end {interrupted, expect_reply} | call_ended {reason}}
  клиент -> агент: {type: client_text, text, ts} | {type: hangup}

Барж-ин: клиент шлёт client_text, пока агент «говорит» (стримит agent_text);
движок обязан немедленно замолчать. ts = time.monotonic() отправителя —
по нему меряется t_barge_in (перебивание -> тишина).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .base import AudioChannel, DialOutcome, TelephonyAdapter

ClientFactory = Callable[["MockChannelClientSide"], Awaitable[None]]


class MockChannel(AudioChannel):
    """Сторона движка. Клиентская сторона — MockChannelClientSide."""

    def __init__(self, auto_register_default: bool = False) -> None:
        # auto_register_default: незнакомый номер считается отвеченным без скриптованного
        # клиента — роль клиента играет человек через WebSocket-мост кабинета
        self.auto_register_default = auto_register_default
        self.to_client: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.to_engine: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed = False

    async def send(self, event: dict[str, Any]) -> None:
        if not self.closed:
            await self.to_client.put(event)

    async def recv(self) -> dict[str, Any]:
        if self.closed and self.to_engine.empty():
            return {"type": "channel_closed"}
        return await self.to_engine.get()

    def try_recv(self) -> dict[str, Any] | None:
        try:
            return self.to_engine.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            await self.to_client.put({"type": "channel_closed"})
            await self.to_engine.put({"type": "channel_closed"})


class MockChannelClientSide:
    """API для симулятора клиента (simulate_call.py / WS-мост кабинета)."""

    def __init__(self, channel: MockChannel) -> None:
        self._channel = channel

    async def recv(self) -> dict[str, Any]:
        return await self._channel.to_client.get()

    async def say(self, text: str, ts: float | None = None) -> None:
        import time
        await self._channel.to_engine.put(
            {"type": "client_text", "text": text, "ts": ts if ts is not None else time.monotonic()})

    async def hangup(self) -> None:
        await self._channel.to_engine.put({"type": "hangup"})


@dataclass
class _Scenario:
    answered: bool = True
    ring_delay_sec: float = 0.0
    client_factory: ClientFactory | None = None


class MockTelephony(TelephonyAdapter):
    """Сценарии регистрируются по номеру телефона до звонка (тесты/CLI/WS)."""

    def __init__(self, auto_register_default: bool = True) -> None:
        self._scenarios: dict[str, _Scenario] = {}
        self._channels: dict[str, MockChannel] = {}
        self._client_tasks: dict[str, asyncio.Task[None]] = {}
        self.auto_register_default = auto_register_default
        self.default_answered = auto_register_default

    def register(self, phone: str, *, answered: bool = True, ring_delay_sec: float = 0.0,
                 client_factory: ClientFactory | None = None) -> None:
        self._scenarios[phone] = _Scenario(answered, ring_delay_sec, client_factory)

    def client_side_for(self, call_id: str) -> MockChannelClientSide | None:
        channel = self.channel_for(call_id)
        return MockChannelClientSide(channel) if channel is not None else None

    def channel_for(self, call_id: str) -> MockChannel | None:
        return self._channels.get(call_id)

    async def dial(self, call_id: str, phone: str, timeout_sec: float) -> DialOutcome:
        if phone not in self._scenarios and not self.auto_register_default:
            return DialOutcome(answered=False, error="unregistered_phone")
        scenario = self._scenarios.get(phone, _Scenario(answered=self.default_answered))
        delay = min(scenario.ring_delay_sec, timeout_sec)
        if delay:
            await asyncio.sleep(delay)
        if not scenario.answered or scenario.ring_delay_sec > timeout_sec:
            return DialOutcome(answered=False, error="no_answer")
        channel = MockChannel(auto_register_default=self.auto_register_default)
        self._channels[call_id] = channel
        if scenario.client_factory is not None:
            client_side = MockChannelClientSide(channel)
            self._client_tasks[call_id] = asyncio.create_task(
                scenario.client_factory(client_side))
        return DialOutcome(answered=True, channel=channel)

    async def hangup(self, call_id: str) -> None:
        channel = self._channels.pop(call_id, None)
        if channel is not None:
            await channel.close()
        task = self._client_tasks.pop(call_id, None)
        if task is not None and not task.done():
            task.cancel()
