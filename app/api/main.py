"""Фабрика FastAPI-приложения: сборка зависимостей по APP_MODE (mock | real).

mock: MockTelephony + MockVoiceEngine + PostgreSQL (или in-memory без DATABASE_URL для тестов).
real: SipTelephonyAdapter + OpenAIRealtimeEngine + PostgreSQL.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ..config import Settings, load_settings
from ..core.orchestrator import CallOrchestrator
from ..core.repo import InMemoryRepository
from ..core.telephony.mock import MockTelephony
from ..core.voice.mock import MockVoiceEngine
from ..core.webhooks import UrllibPoster, WebhookSender
from ..logging_setup import setup_logging
from . import auth, routes_agents, routes_calls, routes_ui, ws_mock

log = logging.getLogger("api")


async def _log_openai_rtt(settings: Settings) -> None:
    """RTT до OpenAI при старте сервиса (раздел 9); в mock-режиме пропускается."""
    if settings.app_mode != "real":
        return
    import urllib.request

    def _ping() -> float:
        start = time.monotonic()
        req = urllib.request.Request("https://api.openai.com/v1/models", method="HEAD")
        try:
            urllib.request.urlopen(req, timeout=10)
        except Exception:  # noqa: BLE001 — 401 тоже ответ, RTT валиден
            pass
        return (time.monotonic() - start) * 1000

    rtt_ms = await asyncio.get_running_loop().run_in_executor(None, _ping)
    log.info("openai_rtt", extra={"ctx": {"rtt_ms": round(rtt_ms, 1)}})


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    setup_logging(settings.log_dir, service="api")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = None
        if settings.database_url:
            from ..db.database import create_pool, run_migrations
            from ..db.repo_pg import PostgresRepository
            pool = await create_pool(settings.database_url)
            await run_migrations(pool)
            repo = PostgresRepository(pool)
            await repo.seed_default_agent()
        else:
            repo = InMemoryRepository()  # тесты/локальный запуск без БД

        if settings.app_mode == "real":
            from ..core.telephony.sip import SipTelephonyAdapter
            from ..core.voice.openai_realtime import OpenAIRealtimeEngine
            telephony = SipTelephonyAdapter(settings)
            def engine_factory():
                return OpenAIRealtimeEngine(settings)
        else:
            telephony = MockTelephony(auto_register_default=True)
            def engine_factory():
                return MockVoiceEngine()

        orchestrator = CallOrchestrator(
            repo=repo, telephony=telephony, engine_factory=engine_factory,
            webhook_sender=WebhookSender(UrllibPoster(), settings.webhook_secret,
                                         settings.webhook_retry_delays),
            settings=settings)
        app.state.settings = settings
        app.state.orchestrator = orchestrator
        app.state.telephony = telephony
        orchestrator.start_worker()
        await _log_openai_rtt(settings)
        log.info("service_started", extra={"ctx": {"app_mode": settings.app_mode}})
        yield
        await orchestrator.stop_worker()
        if pool is not None:
            await pool.close()

    app = FastAPI(title="Voice Agent MVP", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "mode": app.state.settings.app_mode}

    app.include_router(auth.router)
    app.include_router(routes_calls.router)
    app.include_router(routes_agents.router)
    app.include_router(ws_mock.router)
    app.include_router(routes_ui.router)
    return app


app = create_app()
