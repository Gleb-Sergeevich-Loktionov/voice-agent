"""Unit-тесты OpenAIRealtimeEngine (push_context и немедленный hangup)."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from app.config import Settings
from app.core.models import EndReason, LeadContext, default_agent
from app.core.telephony.base import AudioChannel
from app.core.voice.base import VoiceSessionConfig
from app.core.voice.openai_realtime import OpenAIRealtimeEngine


class _FakeChannel(AudioChannel):
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.recv_started = asyncio.Event()
        self._incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def send(self, event: dict[str, Any]) -> None:
        self.sent.append(event)

    async def recv(self) -> dict[str, Any]:
        self.recv_started.set()
        if self.closed and self._incoming.empty():
            return {"type": "channel_closed"}
        return await self._incoming.get()

    def try_recv(self) -> dict[str, Any] | None:
        return None

    async def close(self) -> None:
        self.closed = True


def _session_cfg(channel: AudioChannel, max_duration_sec: float = 30.0) -> VoiceSessionConfig:
    async def on_transcript(_role: str, _text: str) -> None:
        pass

    async def on_function_call(_name: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    return VoiceSessionConfig(
        agent=default_agent(),
        context=LeadContext(name="Алексей", service="реклама"),
        channel=channel,
        on_transcript=on_transcript,
        on_function_call=on_function_call,
        answered_at_monotonic=time.monotonic(),
        max_duration_sec=max_duration_sec,
    )


def test_openai_realtime_push_context_uses_active_channel():
    async def scenario() -> None:
        engine = OpenAIRealtimeEngine(Settings())
        channel = _FakeChannel()
        task = asyncio.create_task(engine.start_session(_session_cfg(channel)))
        await asyncio.wait_for(channel.recv_started.wait(), timeout=2.0)

        await engine.push_context({"note": "vip"})
        await engine.hangup(EndReason.AGENT_HANGUP.value)
        outcome = await asyncio.wait_for(task, timeout=2.0)

        assert outcome.end_reason == EndReason.AGENT_HANGUP.value
        assert channel.closed is True
        context_msgs = [e for e in channel.sent if e.get("type") == "conversation.item.create"]
        assert len(context_msgs) == 1
        text_payload = context_msgs[0]["item"]["content"][0]["text"]
        assert json.loads(text_payload) == {"note": "vip"}

    asyncio.run(scenario())


def test_openai_realtime_hangup_interrupts_recv_with_hangup_reason():
    async def scenario() -> None:
        engine = OpenAIRealtimeEngine(Settings())
        channel = _FakeChannel()
        task = asyncio.create_task(engine.start_session(_session_cfg(channel, max_duration_sec=60.0)))
        await asyncio.wait_for(channel.recv_started.wait(), timeout=2.0)

        started = time.monotonic()
        await engine.hangup(EndReason.AGENT_HANGUP.value)
        outcome = await asyncio.wait_for(task, timeout=2.0)
        elapsed = time.monotonic() - started

        assert elapsed < 1.0
        assert outcome.end_reason == EndReason.AGENT_HANGUP.value
        assert outcome.end_reason != EndReason.MAX_DURATION.value

    asyncio.run(scenario())
