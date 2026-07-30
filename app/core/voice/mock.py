"""MockVoiceEngine — детерминированный текстовый движок для mock-режима и QA.

Воспроизводит поведение боевого движка на уровне протокола: контекстное
приветствие, вопросы только по недостающим полям, барж-ин с немедленной
остановкой речи, save_call_result + hangup, защита от бесконечного разговора,
замер t_greeting / t_response / t_barge_in. Речь «стримится» пословно,
чтобы симулятор мог перебить агента посередине фразы.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from ..models import EndReason
from ..prompts import build_greeting, questions_to_ask
from .base import VoiceEngine, VoiceSessionConfig, VoiceSessionOutcome

BARGE_IN_ACK = "Да, слушаю вас. Возвращаясь к вопросу:"
FAREWELL = "Спасибо за разговор! Менеджер свяжется с вами. Всего доброго!"
TIMEOUT_FAREWELL = ("К сожалению, время звонка подходит к концу. "
                    "Менеджер свяжется с вами, чтобы обсудить детали. Всего доброго!")


class _ClientHangup(Exception):
    pass


class MockVoiceEngine(VoiceEngine):
    def __init__(self, word_delay_sec: float = 0.01, thinking_delay_sec: float = 0.03) -> None:
        self.word_delay_sec = word_delay_sec
        self.thinking_delay_sec = thinking_delay_sec
        self._hangup_requested: asyncio.Event = asyncio.Event()
        self._extra_context: dict[str, Any] = {}

    async def push_context(self, extra: dict[str, Any]) -> None:
        self._extra_context.update(extra)

    async def hangup(self, reason: str) -> None:
        self._hangup_requested.set()

    # -- внутреннее --------------------------------------------------------

    async def _speak(self, cfg: VoiceSessionConfig, text: str,
                     outcome: VoiceSessionOutcome) -> dict[str, Any] | None:
        """Стримит фразу пословно. Если клиент перебил — немедленно замолкает,
        меряет t_barge_in и возвращает перебившее событие client_text."""
        await cfg.channel.send({"type": "agent_speech_start"})
        spoken: list[str] = []
        interrupted_by: dict[str, Any] | None = None
        for word in text.split():
            pending = cfg.channel.try_recv()
            if pending is not None:
                if pending.get("type") == "hangup" or pending.get("type") == "channel_closed":
                    raise _ClientHangup()
                if pending.get("type") == "client_text":
                    # барж-ин: мгновенная остановка «TTS» + сброс буфера (остаток фразы не произносится)
                    t_barge = (time.monotonic() - float(pending.get("ts", time.monotonic()))) * 1000
                    outcome.metrics.t_barge_in_ms.append(max(t_barge, 0.0))
                    interrupted_by = pending
                    break
            spoken.append(word)
            await cfg.channel.send({"type": "agent_text", "text": word})
            await asyncio.sleep(self.word_delay_sec)
        await cfg.channel.send({"type": "agent_speech_end",
                                "interrupted": interrupted_by is not None,
                                "expect_reply": True})
        if spoken:
            await cfg.on_transcript("agent", " ".join(spoken))
        return interrupted_by

    async def _wait_client(self, cfg: VoiceSessionConfig) -> dict[str, Any]:
        while True:
            event = await asyncio.wait_for(cfg.channel.recv(),
                                           timeout=cfg.reply_silence_timeout_sec)
            if event.get("type") in ("hangup", "channel_closed"):
                raise _ClientHangup()
            if event.get("type") == "client_text":
                return event

    async def start_session(self, cfg: VoiceSessionConfig) -> VoiceSessionOutcome:
        outcome = VoiceSessionOutcome(end_reason=EndReason.AGENT_HANGUP.value)
        try:
            await asyncio.wait_for(self._dialog(cfg, outcome),
                                   timeout=cfg.max_duration_sec)
        except (asyncio.TimeoutError, TimeoutError):
            # защита от бесконечного разговора: вежливое завершение + частичный результат
            outcome.end_reason = EndReason.MAX_DURATION.value
            try:
                await self._finalize(cfg, outcome, farewell=TIMEOUT_FAREWELL)
            except _ClientHangup:
                pass
        except _ClientHangup:
            outcome.end_reason = EndReason.CLIENT_HANGUP.value
            await self._save_result(cfg, outcome, partial=True)
        finally:
            await cfg.channel.send({"type": "call_ended", "reason": outcome.end_reason})
            await cfg.channel.close()
        return outcome

    async def _dialog(self, cfg: VoiceSessionConfig, outcome: VoiceSessionOutcome) -> None:
        self._collected: dict[str, Any] = {}
        # 1) контекстное приветствие (t_greeting: ответ -> начало приветствия)
        greeting = build_greeting(cfg.agent, cfg.context)
        outcome.metrics.t_greeting_ms = (time.monotonic() - cfg.answered_at_monotonic) * 1000
        pending = await self._speak(cfg, greeting, outcome)
        event = pending or await self._wait_client(cfg)
        await cfg.on_transcript("client", event["text"])
        last_client_end = time.monotonic()

        # 2) вопросы только по недостающим полям (known_fields не переспрашиваем)
        for question in questions_to_ask(cfg.agent, cfg.context):
            if self._hangup_requested.is_set():
                raise _ClientHangup()
            await asyncio.sleep(self.thinking_delay_sec)
            outcome.metrics.t_response_ms.append((time.monotonic() - last_client_end) * 1000)
            pending = await self._speak(cfg, question.text, outcome)
            while pending is not None:
                # клиент перебил вопрос: эта реплика — НЕ ответ на вопрос.
                # Коротко реагируем и повторяем вопрос целиком.
                await cfg.on_transcript("client", pending["text"])
                last_client_end = time.monotonic()
                await asyncio.sleep(self.thinking_delay_sec)
                outcome.metrics.t_response_ms.append((time.monotonic() - last_client_end) * 1000)
                pending = await self._speak(cfg, BARGE_IN_ACK + " " + question.text, outcome)
            event = await self._wait_client(cfg)
            await cfg.on_transcript("client", event["text"])
            last_client_end = time.monotonic()
            answer = event["text"].strip()
            if question.field == "manager_call_needed":
                self._collected[question.field] = answer.lower().startswith("да")
            else:
                self._collected[question.field] = answer

        # 3) save_call_result + прощание + hangup
        await self._finalize(cfg, outcome, farewell=FAREWELL)

    async def _save_result(self, cfg: VoiceSessionConfig, outcome: VoiceSessionOutcome,
                           partial: bool = False) -> None:
        fields: dict[str, Any] = dict(cfg.context.known_fields or {})
        fields["name"] = cfg.context.name or fields.get("name", "")
        fields.update(getattr(self, "_collected", {}))
        fields.setdefault("manager_call_needed", False)
        fields.setdefault("contact_time", "")
        if partial:
            fields["call_outcome"] = "разговор прерван, квалификация неполная"
        else:
            fields["call_outcome"] = "квалификация пройдена, данные собраны"
        await cfg.on_function_call("save_call_result", fields)

    async def _finalize(self, cfg: VoiceSessionConfig, outcome: VoiceSessionOutcome,
                        farewell: str) -> None:
        partial = outcome.end_reason == EndReason.MAX_DURATION.value
        await self._save_result(cfg, outcome, partial=partial)
        await self._speak(cfg, farewell, outcome)
        await cfg.on_function_call("hangup", {"reason": outcome.end_reason})
