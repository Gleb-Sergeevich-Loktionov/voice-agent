"""Webhook call.completed: HMAC-SHA256 подпись + 2 ретрая с бэкоффом (допущение 5).

HTTP-транспорт вынесен за интерфейс HttpPoster: в проде — UrllibPoster (stdlib,
без лишних зависимостей), в тестах — фейки с управляемыми отказами.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

SIGNATURE_HEADER = "X-Signature-SHA256"  # значение: sha256=<hex>


def sign_payload(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(body: bytes, secret: str, signature: str) -> bool:
    return hmac.compare_digest(sign_payload(body, secret), signature or "")


def encode_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True).encode("utf-8")


class HttpPoster(Protocol):
    async def post(self, url: str, body: bytes, headers: dict[str, str]) -> int:
        """Возвращает HTTP-статус; бросает исключение при сетевой ошибке."""
        ...


class UrllibPoster:
    """stdlib-реализация; блокирующий urllib уводится в тред-пул."""

    def __init__(self, timeout_sec: float = 10.0) -> None:
        self.timeout_sec = timeout_sec

    async def post(self, url: str, body: bytes, headers: dict[str, str]) -> int:
        def _do() -> int:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    return int(resp.status)
            except urllib.error.HTTPError as e:
                return int(e.code)
        return await asyncio.get_running_loop().run_in_executor(None, _do)


@dataclass
class WebhookDelivery:
    delivered: bool
    attempts: int
    last_status: int | None = None
    last_error: str = ""


class WebhookSender:
    def __init__(self, poster: HttpPoster, secret: str,
                 retry_delays: tuple[float, ...] = (2.0, 4.0)) -> None:
        self.poster = poster
        self.secret = secret
        self.retry_delays = retry_delays  # 2 ретрая с бэкоффом по умолчанию

    async def send(self, url: str, payload: dict[str, Any]) -> WebhookDelivery:
        body = encode_payload(payload)
        headers = {
            "Content-Type": "application/json",
            SIGNATURE_HEADER: sign_payload(body, self.secret),
        }
        attempts = 0
        last_status: int | None = None
        last_error = ""
        for i in range(1 + len(self.retry_delays)):
            if i > 0:
                await asyncio.sleep(self.retry_delays[i - 1])
            attempts += 1
            try:
                status = await self.poster.post(url, body, headers)
                last_status = status
                if 200 <= status < 300:
                    return WebhookDelivery(True, attempts, status)
                last_error = f"HTTP {status}"
            except Exception as e:  # noqa: BLE001 — любая сетевая ошибка -> ретрай
                last_error = f"{type(e).__name__}: {e}"
        return WebhookDelivery(False, attempts, last_status, last_error)


def build_call_completed_payload(call: "Any") -> dict[str, Any]:
    """Формат ровно как в ТЗ (допущение 5): event, call_id, external_lead_id, status, summary, result."""
    return {
        "event": "call.completed",
        "call_id": call.id,
        "external_lead_id": call.external_lead_id,
        "status": call.status.value,
        "summary": call.summary,
        "result": call.result or {},
    }
