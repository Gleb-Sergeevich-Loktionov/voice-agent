"""OpenAIRealtimeEngine — боевая реализация VoiceEngine (speech-to-speech, SIP).

Схема: SIP-транк провайдера <-> SIP-коннектор OpenAI Realtime.
Аудио идёт напрямую через OpenAI Realtime; сервис управляет сессией по WebSocket
событий Realtime API (session.update, response.cancel, function calling, транскрипты).

Примечание: для боевого запуска требуются OPENAI_API_KEY и настроенный SIP-транк
(см. раздел «Боевой запуск» в README). Локально логика тестируется в mock-режиме.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from ...config import Settings
from ..models import SAVE_CALL_RESULT_FIELDS, EndReason
from ..prompts import build_system_prompt
from ..telephony.base import AudioChannel
from .base import VoiceEngine, VoiceSessionConfig, VoiceSessionOutcome

log = logging.getLogger("voice.openai")

SAVE_CALL_RESULT_TOOL = {
    "type": "function",
    "name": "save_call_result",
    "description": "Сохранить структурированный результат квалификации лида. "
                   "Вызывать РОВНО один раз перед завершением звонка.",
    "parameters": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Имя клиента"},
            "business_area": {"type": "string", "description": "Направление бизнеса"},
            "city": {"type": "string", "description": "Город"},
            "need": {"type": "string", "description": "Потребность клиента"},
            "budget": {"type": "string", "description": "Бюджет"},
            "call_outcome": {"type": "string", "description": "Результат разговора"},
            "manager_call_needed": {"type": "boolean", "description": "Нужен ли звонок менеджера"},
            "contact_time": {"type": "string", "description": "Удобное время связи"},
        },
        "required": SAVE_CALL_RESULT_FIELDS,
    },
}

HANGUP_TOOL = {
    "type": "function",
    "name": "hangup",
    "description": "Завершить звонок после прощания. Вызывать только после save_call_result.",
    "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}},
}


class OpenAIRealtimeEngine(VoiceEngine):
    """Управление Realtime-сессией по WebSocket (без прокачки аудио через бэкенд)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._channel: AudioChannel | None = None
        self._hangup_event = asyncio.Event()
        self._hangup_reason: str = EndReason.AGENT_HANGUP.value

    def _session_update(self, cfg: VoiceSessionConfig) -> dict[str, Any]:
        return {
            "type": "session.update",
            "session": {
                "instructions": build_system_prompt(cfg.agent, cfg.context),
                "voice": cfg.agent.voice,
                "modalities": ["audio", "text"],
                "input_audio_transcription": {"model": "whisper-1", "language": "ru"},
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": self.settings.vad_threshold,
                    "silence_duration_ms": self.settings.vad_silence_ms,
                    "prefix_padding_ms": self.settings.vad_prefix_padding_ms,
                },
                "tools": [SAVE_CALL_RESULT_TOOL, HANGUP_TOOL],
                "tool_choice": "auto",
            },
        }

    async def start_session(self, cfg: VoiceSessionConfig) -> VoiceSessionOutcome:
        """Слушает события Realtime и транслирует их в коллбэки оркестратора.

        Канал cfg.channel здесь — WebSocket-обёртка вокруг Realtime-сессии звонка,
        которую создаёт SipTelephonyAdapter.dial(). Маппинг событий:
          - conversation.item.input_audio_transcription.completed -> on_transcript(client)
          - response.audio_transcript.done -> on_transcript(agent)
          - input_audio_buffer.speech_started во время ответа -> барж-ин:
            response.cancel + output_audio_buffer.clear (немедленная тишина), замер t_barge_in
          - response.function_call_arguments.done -> on_function_call + ответ в сессию
        """
        outcome = VoiceSessionOutcome(end_reason=EndReason.AGENT_HANGUP.value)
        started = time.monotonic()
        speaking_since: float | None = None
        client_stopped_at: float | None = None
        greeted = False
        self._channel = cfg.channel
        try:
            await cfg.channel.send(self._session_update(cfg))
            # первым ходит агент: просим персонализированное приветствие
            await cfg.channel.send({"type": "response.create"})
            while True:
                if self._hangup_event.is_set():
                    outcome.end_reason = self._hangup_reason
                    break
                remaining = cfg.max_duration_sec - (time.monotonic() - started)
                if remaining <= 0:
                    outcome.end_reason = EndReason.MAX_DURATION.value
                    break
                recv_task = asyncio.create_task(cfg.channel.recv())
                hangup_task = asyncio.create_task(self._hangup_event.wait())
                done, pending = await asyncio.wait(
                    {recv_task, hangup_task},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass
                if not done:
                    outcome.end_reason = EndReason.MAX_DURATION.value
                    break
                if hangup_task in done or self._hangup_event.is_set():
                    outcome.end_reason = self._hangup_reason
                    break
                event = recv_task.result()
                etype = event.get("type", "")
                if etype == "channel_closed":
                    outcome.end_reason = EndReason.CLIENT_HANGUP.value
                    break
                elif etype == "response.audio.delta" and speaking_since is None:
                    speaking_since = time.monotonic()
                    if not greeted:
                        outcome.metrics.t_greeting_ms = (speaking_since - cfg.answered_at_monotonic) * 1000
                        greeted = True
                    elif client_stopped_at is not None:
                        outcome.metrics.t_response_ms.append((speaking_since - client_stopped_at) * 1000)
                        client_stopped_at = None
                elif etype == "input_audio_buffer.speech_started" and speaking_since is not None:
                    barge_started = time.monotonic()
                    # немедленная отмена ответа + сброс аудио-буфера воспроизведения
                    await cfg.channel.send({"type": "response.cancel"})
                    await cfg.channel.send({"type": "output_audio_buffer.clear"})
                    outcome.metrics.t_barge_in_ms.append((time.monotonic() - barge_started) * 1000)
                    speaking_since = None
                elif etype in ("response.audio.done", "response.done"):
                    speaking_since = None
                elif etype == "input_audio_buffer.speech_stopped":
                    client_stopped_at = time.monotonic()
                elif etype == "conversation.item.input_audio_transcription.completed":
                    await cfg.on_transcript("client", event.get("transcript", ""))
                elif etype == "response.audio_transcript.done":
                    await cfg.on_transcript("agent", event.get("transcript", ""))
                elif etype == "response.function_call_arguments.done":
                    name = event.get("name", "")
                    args = json.loads(event.get("arguments") or "{}")
                    result = await cfg.on_function_call(name, args)
                    await cfg.channel.send({
                        "type": "conversation.item.create",
                        "item": {"type": "function_call_output",
                                 "call_id": event.get("call_id", ""),
                                 "output": json.dumps(result, ensure_ascii=False)},
                    })
                    if name == "hangup":
                        outcome.end_reason = str(args.get("reason") or EndReason.AGENT_HANGUP.value)
                        break
                    await cfg.channel.send({"type": "response.create"})
                elif etype == "error":
                    outcome.error = json.dumps(event.get("error", {}), ensure_ascii=False)
                    log.error("realtime_error", extra={"ctx": {"error": outcome.error}})
        except (asyncio.TimeoutError, TimeoutError):
            outcome.end_reason = EndReason.MAX_DURATION.value
        finally:
            self._channel = None
            await cfg.channel.close()
        return outcome

    async def push_context(self, extra: dict[str, Any]) -> None:
        if self._channel is not None:
            await self._channel.send({
                "type": "conversation.item.create",
                "item": {"type": "message", "role": "system",
                         "content": [{"type": "input_text",
                                      "text": json.dumps(extra, ensure_ascii=False)}]},
            })

    async def hangup(self, reason: str) -> None:
        self._hangup_reason = reason or EndReason.AGENT_HANGUP.value
        self._hangup_event.set()
