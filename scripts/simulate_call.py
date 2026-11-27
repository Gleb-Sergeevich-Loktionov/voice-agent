#!/usr/bin/env python3
"""Симулятор звонка (M0 QA-харнес): играет клиента по сценарию и печатает результат.

Режимы:
  по умолчанию — in-process: полный конвейер (оркестратор + MockTelephony +
    MockVoiceEngine + webhook) без внешних сервисов и без БД.
  --api-url http://localhost:8000 — через запущенный API (docker compose стенд,
    APP_MODE=mock): POST /api/v1/calls, затем WebSocket-мост симулятора.

Сценарии: happy | barge_in | no_answer | max_duration | hangup
Пример: python scripts/simulate_call.py --scenario happy
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.simclient import (SimTranscript, acceptance_context,  # noqa: E402
                                happy_path_script, run_scripted_client)
from app.core.testing import build_mock_stand  # noqa: E402
from app.core.webhooks import SIGNATURE_HEADER, verify_signature  # noqa: E402

PHONE = "+79261234567"

SCENARIOS: dict[str, Any] = {
    "happy": happy_path_script,
    "barge_in": lambda: [
        {"reply": "Да, здравствуйте"},
        {"barge_in": "Стоп, давайте сразу к делу", "after_words": 2},
        {"reply": "Нужны заявки на шкафы-купе"},
        {"reply": "Около ста тысяч"},
        {"reply": "Да"},
        {"reply": "Вечером"},
        {"reply": "До свидания"},
    ],
    "no_answer": lambda: None,
    "max_duration": lambda: [{"reply": "Да", "pause_sec": 0.4}] + [
        {"reply": "Ммм, надо подумать", "pause_sec": 0.4} for _ in range(30)],
    "hangup": lambda: [{"reply": "Да, слушаю"}, {"hangup": True}],
}


def _payload() -> dict[str, Any]:
    return {
        "agent_id": "agent_default",
        "phone": PHONE,
        "external_lead_id": "lead-sim-1",
        "idempotency_key": "sim-1",
        "context": acceptance_context(),
        "callback_url": "http://receiver/webhook",
    }


async def run_in_process(scenario: str, verbose: bool) -> int:
    stand = build_mock_stand()
    script = SCENARIOS[scenario]()
    transcript = SimTranscript()
    if scenario == "max_duration":
        agent = await stand.repo.get_agent("agent_default")
        agent.max_duration_sec = 2
        await stand.repo.upsert_agent(agent)
    if script is None:
        stand.telephony.register(PHONE, answered=False)
    else:
        stand.telephony.register(
            PHONE, client_factory=lambda c: run_scripted_client(c, script, transcript))
    stand.orchestrator.start_worker()
    req, _ = await stand.orchestrator.submit(_payload())
    print(f"POST /api/v1/calls -> {{'call_request_id': '{req.id}', 'status': 'queued'}}")
    call = await stand.repo.get_call_by_request(req.id)
    call = await stand.orchestrator.wait_call_finished(call.id, timeout_sec=60)
    await stand.orchestrator.stop_worker()

    print("\n=== ДИАЛОГ ===")
    for entry in call.transcript:
        role = "Агент " if entry.role == "agent" else "Клиент"
        print(f"  [{role}] {entry.text}")
    print("\n=== РЕЗУЛЬТАТ ===")
    print(f"  статус: {call.status.value}")
    print(f"  длительность: {call.duration_sec} с")
    print(f"  причина завершения: {call.end_reason}")
    print(f"  резюме: {call.summary}")
    if call.result:
        print("  собранные поля:")
        for key, value in call.result.items():
            print(f"    {key}: {value}")
    print(f"  метрики: {json.dumps(call.metrics.to_dict(), ensure_ascii=False)}")
    if stand.poster.requests:
        req0 = stand.poster.requests[0]
        ok = verify_signature(req0["body"], "test-secret", req0["headers"][SIGNATURE_HEADER])
        print(f"  webhook: доставлен={call.webhook_delivered}, попыток={call.webhook_attempts}, HMAC валиден={ok}")
        if verbose:
            print(f"  webhook body: {req0['body'].decode('utf-8')}")
    return 0


async def run_against_api(api_url: str, scenario: str, login: str, password: str) -> int:
    """Режим против запущенного стенда (требует httpx+websockets из requirements)."""
    try:
        import httpx
        import websockets
    except ImportError:
        print("Для режима --api-url нужны httpx и websockets: pip install -r requirements.txt")
        return 2
    script = SCENARIOS[scenario]() or []
    async with httpx.AsyncClient(base_url=api_url) as client:
        auth_resp = await client.post("/api/v1/login", data={"login": login, "password": password})
        auth_resp.raise_for_status()
        token = auth_resp.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        resp = await client.post("/api/v1/calls", json=_payload(), headers=headers)
        print(f"POST /api/v1/calls -> {resp.status_code} {resp.text}")
        resp.raise_for_status()
        call_request_id = resp.json()["call_request_id"]
        ws_url = api_url.replace("http", "ws", 1) + f"/ws/mock-client/{call_request_id}?token={token}"
        async with websockets.connect(ws_url) as ws:
            steps = list(script)
            step = steps.pop(0) if steps else None
            words: list[str] = []
            while True:
                event = json.loads(await ws.recv())
                etype = event.get("type")
                if etype == "agent_text":
                    words.append(event.get("text", ""))
                    if step and "barge_in" in step and len(words) >= int(step.get("after_words", 3)):
                        await ws.send(json.dumps({"type": "client_text", "text": step["barge_in"]}))
                        step = steps.pop(0) if steps else None
                elif etype == "agent_speech_end":
                    print(f"  [Агент] {' '.join(words)}")
                    words = []
                    if event.get("interrupted"):
                        continue
                    if step and "reply" in step:
                        await asyncio.sleep(float(step.get("pause_sec", 0.05)))
                        print(f"  [Клиент] {step['reply']}")
                        await ws.send(json.dumps({"type": "client_text", "text": step["reply"]}))
                        step = steps.pop(0) if steps else None
                    elif step and step.get("hangup"):
                        await ws.send(json.dumps({"type": "hangup"}))
                        step = steps.pop(0) if steps else None
                elif etype in ("call_ended", "channel_closed"):
                    break
        for _ in range(30):
            detail = await client.get(f"/api/v1/calls/by-request/{call_request_id}", headers=headers)
            if detail.status_code == 200 and detail.json().get("status") in (
                    "completed", "no_answer", "failed"):
                print("\n=== РЕЗУЛЬТАТ ===")
                print(json.dumps(detail.json(), ensure_ascii=False, indent=2))
                return 0
            await asyncio.sleep(0.5)
        print("Звонок не завершился за отведённое время")
        return 1


def main() -> int:
    import os
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="happy")
    parser.add_argument("--api-url", default=None,
                        help="URL запущенного API; без него — in-process режим")
    parser.add_argument("--login", default=os.getenv("ADMIN_LOGIN", "admin"))
    parser.add_argument("--password", default=os.getenv("ADMIN_PASSWORD", "admin"))
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if args.api_url:
        return asyncio.run(run_against_api(args.api_url.rstrip("/"), args.scenario, args.login, args.password))
    return asyncio.run(run_in_process(args.scenario, args.verbose))


if __name__ == "__main__":
    raise SystemExit(main())
