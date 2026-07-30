"""Сборка mock-стенда для тестов и simulate_call.py (in-process, без внешних сервисов).

Это ТОТ ЖЕ оркестратор/движок/телефония, что и в docker-стенде в mock-режиме;
отличается только репозиторий (in-memory вместо PostgreSQL).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from .orchestrator import CallOrchestrator
from .repo import InMemoryRepository
from .telephony.mock import MockTelephony
from .voice.mock import MockVoiceEngine
from .webhooks import HttpPoster, WebhookSender


class RecordingPoster(HttpPoster):
    """Фейковый HTTP-клиент: записывает запросы, имитирует отказы по плану.

    fail_first=N — первые N попыток отвечают 503 (проверка ретраев),
    always_fail=True — недоступный callback_url.
    """

    def __init__(self, fail_first: int = 0, always_fail: bool = False) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_first = fail_first
        self.always_fail = always_fail

    async def post(self, url: str, body: bytes, headers: dict[str, str]) -> int:
        self.requests.append({"url": url, "body": body, "headers": dict(headers)})
        if self.always_fail:
            raise ConnectionError("callback_url недоступен")
        if len(self.requests) <= self.fail_first:
            return 503
        return 200


@dataclass
class MockStand:
    settings: Settings
    repo: InMemoryRepository
    telephony: MockTelephony
    orchestrator: CallOrchestrator
    poster: RecordingPoster


def build_mock_stand(*, webhook_secret: str = "test-secret",
                     poster: RecordingPoster | None = None,
                     retry_delays: tuple[float, ...] = (0.01, 0.02)) -> MockStand:
    settings = Settings()
    settings.webhook_secret = webhook_secret
    settings.dial_timeout_sec = 1.0
    settings.reply_silence_timeout_sec = 5.0
    settings.session_grace_sec = 5.0
    repo = InMemoryRepository()
    telephony = MockTelephony()
    poster = poster if poster is not None else RecordingPoster()
    sender = WebhookSender(poster, webhook_secret, retry_delays)
    orchestrator = CallOrchestrator(
        repo=repo, telephony=telephony,
        engine_factory=lambda: MockVoiceEngine(),
        webhook_sender=sender, settings=settings)
    return MockStand(settings, repo, telephony, orchestrator, poster)
