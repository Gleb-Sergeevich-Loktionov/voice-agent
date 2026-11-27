"""WebSocket-мост к MockTelephony: браузер/CLI играет роль клиента в mock-звонке.

Доступно только в APP_MODE=mock. Экран «Тестовый звонок» использует этот мост
для живого статуса и текстового диалога с агентом.
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .auth import COOKIE_NAME, verify_token

router = APIRouter()


def _extract_ws_token(websocket: WebSocket) -> str:
    token = websocket.cookies.get(COOKIE_NAME, "")
    if token:
        return token
    token = websocket.query_params.get("token", "")
    if token:
        return token
    auth = websocket.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        return auth.removeprefix("Bearer ").strip()
    return ""


@router.websocket("/ws/mock-client/{call_request_id}")
async def mock_client_ws(websocket: WebSocket, call_request_id: str) -> None:
    app = websocket.app
    if app.state.settings.app_mode != "mock":
        await websocket.close(code=4403, reason="Доступно только в mock-режиме")
        return
    token = _extract_ws_token(websocket)
    if not token or not verify_token(token, app.state.settings):
        await websocket.close(code=4401, reason="Требуется вход")
        return
    await websocket.accept()
    orchestrator = app.state.orchestrator
    telephony = app.state.telephony

    call = None
    for _ in range(100):  # ждём, пока worker дозвонится и появится канал
        call = await orchestrator.repo.get_call_by_request(call_request_id)
        if call is not None and telephony.channel_for(call.id) is not None:
            break
        await asyncio.sleep(0.1)
    if call is None or telephony.channel_for(call.id) is None:
        await websocket.send_text(json.dumps(
            {"type": "error", "message": "Звонок не найден или канал не открыт"},
            ensure_ascii=False))
        await websocket.close()
        return
    client = telephony.client_side_for(call.id)

    async def pump_engine_to_ws() -> None:
        while True:
            event = await client.recv()
            await websocket.send_text(json.dumps(event, ensure_ascii=False))
            if event.get("type") in ("call_ended", "channel_closed"):
                return

    async def pump_ws_to_engine() -> None:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            if msg.get("type") == "client_text":
                await client.say(str(msg.get("text", "")), ts=time.monotonic())
            elif msg.get("type") == "hangup":
                await client.hangup()

    to_ws = asyncio.create_task(pump_engine_to_ws())
    to_engine = asyncio.create_task(pump_ws_to_engine())
    try:
        await asyncio.wait({to_ws, to_engine}, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in (to_ws, to_engine):
            task.cancel()
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass
