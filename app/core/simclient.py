"""Скриптуемый клиент-симулятор: играет роль абонента по сценарию.

Используется scripts/simulate_call.py и тестами. Шаги сценария:
  {"reply": "текст"}                 — дождаться конца реплики агента и ответить
  {"reply": "...", "pause_sec": 1.5}  — пауза перед ответом
  {"barge_in": "...", "after_words": 3} — перебить агента после N слов его речи
  {"hangup": true}                     — положить трубку
  {"silence": true}                    — молчать (проверка таймаутов/max_duration)
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from .telephony.mock import MockChannelClientSide


@dataclass
class SimTranscript:
    """Что услышал и сказал симулятор (для проверок в тестах и вывода CLI)."""
    agent_phrases: list[str] = field(default_factory=list)
    client_phrases: list[str] = field(default_factory=list)
    interrupted_phrases: list[str] = field(default_factory=list)  # фразы агента, оборванные барж-ином
    call_end_reason: str = ""


async def run_scripted_client(client: MockChannelClientSide, script: list[dict[str, Any]],
                              transcript: SimTranscript | None = None) -> SimTranscript:
    """Проигрывает сценарий против агента. Возвращает наблюдаемый транскрипт."""
    t = transcript if transcript is not None else SimTranscript()
    steps = list(script)
    current_words: list[str] = []
    step = steps.pop(0) if steps else None

    while True:
        event = await client.recv()
        etype = event.get("type")
        if etype == "agent_speech_start":
            current_words = []
        elif etype == "agent_text":
            current_words.append(event.get("text", ""))
            # барж-ин: перебиваем, когда агент произнёс after_words слов
            if step and "barge_in" in step and len(current_words) >= int(step.get("after_words", 3)):
                await client.say(step["barge_in"], ts=time.monotonic())
                t.client_phrases.append(step["barge_in"])
                step = steps.pop(0) if steps else None
        elif etype == "agent_speech_end":
            phrase = " ".join(current_words)
            if phrase:
                t.agent_phrases.append(phrase)
                if event.get("interrupted"):
                    t.interrupted_phrases.append(phrase)
            if event.get("interrupted"):
                continue  # мы уже ответили перебиванием
            if step is None:
                continue
            if step.get("silence"):
                continue  # молчим — пусть срабатывают таймауты агента
            if step.get("hangup"):
                await client.hangup()
                step = steps.pop(0) if steps else None
                continue
            if "reply" in step:
                pause = float(step.get("pause_sec", 0.01))
                await asyncio.sleep(pause)
                await client.say(step["reply"])
                t.client_phrases.append(step["reply"])
                step = steps.pop(0) if steps else None
        elif etype == "call_ended":
            t.call_end_reason = event.get("reason", "")
            return t
        elif etype == "channel_closed":
            return t


def happy_path_script() -> list[dict[str, Any]]:
    """Сценарий приёмки (раздел 6): Александр, город и бизнес известны,
    отвечает про потребность и бюджет, один раз перебивает агента."""
    return [
        {"reply": "Да, здравствуйте, удобно"},
        {"barge_in": "Подождите, а вы по поводу Авито?", "after_words": 3},
        {"reply": "Нужно больше заявок на кухни на заказ"},
        {"reply": "До ста пятидесяти тысяч в месяц"},
        {"reply": "Да, пусть позвонит"},
        {"reply": "Завтра после обеда"},
        {"reply": "Спасибо, до свидания"},
    ]


def acceptance_context() -> dict[str, Any]:
    """Контекст из раздела 6: Александр, avito, продвижение, производство мебели, Москва."""
    return {
        "name": "Александр",
        "source": "avito",
        "service": "продвижение мебельного производства",
        "last_message": "Да, позвоните мне",
        "conversation_summary": "Клиент интересуется продвижением мебельного производства на Авито",
        "known_fields": {"city": "Москва", "business_area": "производство мебели"},
    }
