"""Конфигурация из env (12-factor). Только stdlib, чтобы ядро работало без зависимостей."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    # Режим: mock — вся разработка/приёмка; real — SIP-транк + OpenAI Realtime (допущение 1)
    app_mode: str = field(default_factory=lambda: os.getenv("APP_MODE", "mock"))

    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", ""))
    log_dir: str = field(default_factory=lambda: os.getenv("LOG_DIR", "./logs"))

    # Единственный админ-аккаунт (без multi-tenant)
    admin_login: str = field(default_factory=lambda: os.getenv("ADMIN_LOGIN", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", ""))
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", ""))
    jwt_ttl_hours: float = field(default_factory=lambda: _f("JWT_TTL_HOURS", 12.0))

    # Webhook (допущение 5)
    webhook_secret: str = field(default_factory=lambda: os.getenv("WEBHOOK_SECRET", ""))
    webhook_retry_delays: tuple[float, ...] = field(
        default_factory=lambda: tuple(
            float(x) for x in os.getenv("WEBHOOK_RETRY_DELAYS", "2,4").split(",") if x.strip()
        )
    )  # 2 ретрая с бэкоффом

    # OpenAI Realtime (допущение 2, 8)
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_realtime_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime"))
    # Пороги server VAD — придётся крутить в бою (раздел 9), поэтому в конфиге
    vad_threshold: float = field(default_factory=lambda: _f("VAD_THRESHOLD", 0.5))
    vad_silence_ms: int = field(default_factory=lambda: int(_f("VAD_SILENCE_MS", 500)))
    vad_prefix_padding_ms: int = field(default_factory=lambda: int(_f("VAD_PREFIX_PADDING_MS", 300)))

    # SIP-транк (допущение 1): Novofon/Zadarma-класс, всё через env
    sip_provider: str = field(default_factory=lambda: os.getenv("SIP_PROVIDER", "novofon"))
    sip_uri: str = field(default_factory=lambda: os.getenv("SIP_URI", ""))
    sip_login: str = field(default_factory=lambda: os.getenv("SIP_LOGIN", ""))
    sip_password: str = field(default_factory=lambda: os.getenv("SIP_PASSWORD", ""))
    sip_from_number: str = field(default_factory=lambda: os.getenv("SIP_FROM_NUMBER", ""))
    openai_sip_project_uri: str = field(
        default_factory=lambda: os.getenv("OPENAI_SIP_PROJECT_URI", ""))

    # Таймауты жизненного цикла
    queue_timeout_sec: float = field(default_factory=lambda: _f("QUEUE_TIMEOUT_SEC", 60))
    dial_timeout_sec: float = field(default_factory=lambda: _f("DIAL_TIMEOUT_SEC", 30))
    session_grace_sec: float = field(default_factory=lambda: _f("SESSION_GRACE_SEC", 30))
    reply_silence_timeout_sec: float = field(default_factory=lambda: _f("REPLY_SILENCE_TIMEOUT_SEC", 15))

    # Хранение записей разговоров, дней (допущение 6)
    recording_retention_days: int = field(default_factory=lambda: int(_f("RECORDING_RETENTION_DAYS", 90)))


def load_settings() -> Settings:
    return Settings()
