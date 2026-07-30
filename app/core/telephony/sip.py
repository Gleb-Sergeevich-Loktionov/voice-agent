"""SipTelephonyAdapter — реальная телефония: SIP-транк провайдера -> SIP-коннектор OpenAI Realtime.

СХЕМА (допущение 1): исходящий звонок создаётся через OpenAI Realtime Calls API
(POST /v1/realtime/calls) с SIP-адресом абонента через транк провайдера
(sip:{E164}@{SIP_URI};transport=tls, авторизация транка — SIP_LOGIN/SIP_PASSWORD).
После ответа абонента OpenAI отдаёт call_id — к нему подключается WebSocket
управления сессией (этот WebSocket и есть AudioChannel для OpenAIRealtimeEngine).

СТАТУС (Deviations D-04): написано по документации, требует живой проверки
с реальным транком (чеклист боевого запуска в README). Вся приёмка MVP — через MockTelephony.
Запись разговора: в этой схеме провайдер её «без значительной доработки» не отдаёт —
recording_url остаётся пустым (см. implementation-notes, D-06).
"""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from typing import Any

from ...config import Settings
from .base import AudioChannel, DialOutcome, TelephonyAdapter

log = logging.getLogger("telephony.sip")


class _RealtimeWsChannel(AudioChannel):
    """AudioChannel поверх WebSocket управления Realtime-звонком.

    Использует websockets (в requirements.txt); импорт отложенный, чтобы
    mock-режим работал без этой зависимости.
    """

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._pending: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._closed = False

    async def send(self, event: dict[str, Any]) -> None:
        await self._ws.send(json.dumps(event))

    async def recv(self) -> dict[str, Any]:
        if not self._pending.empty():
            return self._pending.get_nowait()
        if self._closed:
            return {"type": "channel_closed"}
        try:
            raw = await self._ws.recv()
            return json.loads(raw)
        except Exception:  # noqa: BLE001 — разрыв соединения = конец звонка
            self._closed = True
            return {"type": "channel_closed"}

    def try_recv(self) -> dict[str, Any] | None:
        try:
            return self._pending.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass


class SipTelephonyAdapter(TelephonyAdapter):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._openai_call_ids: dict[str, str] = {}  # наш call_id -> OpenAI call_id

    def _sip_target(self, phone: str) -> str:
        return f"sip:{phone}@{self.settings.sip_uri};transport=tls"

    async def dial(self, call_id: str, phone: str, timeout_sec: float) -> DialOutcome:
        """Создаёт исходящий SIP-звонок и ждёт ответа абонента до timeout_sec."""
        payload = json.dumps({
            "model": self.settings.openai_realtime_model,
            "sip": {
                "to": self._sip_target(phone),
                "from": self.settings.sip_from_number,
                "username": self.settings.sip_login,
                "password": self.settings.sip_password,
            },
        }).encode("utf-8")

        def _create_call() -> dict[str, Any]:
            req = urllib.request.Request(
                "https://api.openai.com/v1/realtime/calls",
                data=payload, method="POST",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}",
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            created = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(None, _create_call),
                timeout=timeout_sec)
        except (asyncio.TimeoutError, TimeoutError):
            return DialOutcome(answered=False, error="dial_timeout")
        except Exception as e:  # noqa: BLE001
            return DialOutcome(answered=False, error=f"sip_error: {type(e).__name__}: {e}")

        openai_call_id = str(created.get("id") or created.get("call_id") or "")
        if not openai_call_id:
            return DialOutcome(answered=False, error=f"unexpected_response: {created}")
        self._openai_call_ids[call_id] = openai_call_id

        try:
            import websockets  # отложенный импорт: нужен только в real-режиме
            ws = await websockets.connect(
                f"wss://api.openai.com/v1/realtime?call_id={openai_call_id}",
                additional_headers={"Authorization": f"Bearer {self.settings.openai_api_key}"})
        except Exception as e:  # noqa: BLE001
            return DialOutcome(answered=False, error=f"ws_error: {type(e).__name__}: {e}")
        log.info("sip_call_established", extra={"ctx": {"call_id": call_id}})
        return DialOutcome(answered=True, channel=_RealtimeWsChannel(ws))

    async def hangup(self, call_id: str) -> None:
        openai_call_id = self._openai_call_ids.pop(call_id, None)
        if not openai_call_id:
            return

        def _hangup() -> None:
            req = urllib.request.Request(
                f"https://api.openai.com/v1/realtime/calls/{openai_call_id}/hangup",
                data=b"{}", method="POST",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}",
                         "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10)

        try:
            await asyncio.get_running_loop().run_in_executor(None, _hangup)
        except Exception as e:  # noqa: BLE001 — звонок мог уже завершиться
            log.warning("hangup_failed", extra={"ctx": {"call_id": call_id, "error": str(e)}})
