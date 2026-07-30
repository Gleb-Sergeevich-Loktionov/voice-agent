"""E2E-сценарий приёмки (раздел 6 ТЗ) в mock-режиме, in-process.

Каждый тест здесь — конкретный пункт DoD-чеклиста (см. маппинг в README).
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.core.models import SAVE_CALL_RESULT_FIELDS, CallRecord, CallStatus
from app.core.simclient import (SimTranscript, acceptance_context,
                                happy_path_script, run_scripted_client)
from app.core.testing import MockStand, RecordingPoster, build_mock_stand
from app.core.webhooks import SIGNATURE_HEADER, verify_signature

PHONE = "+79261234567"


def _payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "agent_id": "agent_default",
        "phone": PHONE,
        "external_lead_id": "lead-42",
        "idempotency_key": "idem-1",
        "context": acceptance_context(),
        "callback_url": "http://receiver/webhook",
    }
    payload.update(overrides)
    return payload


async def _run_call(stand: MockStand, payload: dict[str, Any],
                    script: list[dict[str, Any]] | None) -> tuple[CallRecord, SimTranscript]:
    transcript = SimTranscript()
    if script is not None:
        stand.telephony.register(
            payload["phone"],
            client_factory=lambda client: run_scripted_client(client, script, transcript))
    else:
        stand.telephony.register(payload["phone"], answered=False)
    stand.orchestrator.start_worker()
    req, created = await stand.orchestrator.submit(payload)
    assert created
    call = await stand.repo.get_call_by_request(req.id)
    assert call is not None and call.status is CallStatus.CREATED
    call = await stand.orchestrator.wait_call_finished(call.id, timeout_sec=30)
    await stand.orchestrator.stop_worker()
    return call, transcript


_DEFAULT_SCRIPT = "__default__"


def _run(payload: dict[str, Any] | None = None,
         script: Any = _DEFAULT_SCRIPT,
         stand: MockStand | None = None) -> tuple[MockStand, CallRecord, SimTranscript]:
    """script=None означает «абонент не берёт трубку», без аргумента — happy path."""
    stand = stand or build_mock_stand()
    resolved = happy_path_script() if isinstance(script, str) and script == _DEFAULT_SCRIPT else script
    call, transcript = asyncio.run(_run_call(stand, payload or _payload(), resolved))
    return stand, call, transcript


# ------------------------------------------------------ счастливый путь (DoD 1-9, 11)

def test_full_happy_path_acceptance():
    stand, call, transcript = _run()

    # [DoD] звонок завершён: completed, длительность и причина записаны
    assert call.status is CallStatus.COMPLETED
    assert call.duration_sec is not None and call.duration_sec >= 0
    assert call.end_reason == "agent_hangup"

    # [DoD] персонализированное приветствие (имя + контекст) + уведомление о записи
    greeting = transcript.agent_phrases[0]
    assert "Александр" in greeting and "Авито" in greeting
    assert "продвижение мебельного производства" in greeting
    assert "записываться" in greeting  # флаг записи включён по умолчанию

    # [DoD] не переспрашивает known_fields (город, тип бизнеса)
    agent_speech = " ".join(transcript.agent_phrases)
    assert "в каком городе" not in agent_speech.lower()
    assert "направление бизнеса" not in agent_speech.lower()
    # [DoD] задаёт вопросы про потребность и бюджет
    assert "задача" in agent_speech.lower() or "потребност" in agent_speech.lower()
    assert "бюджет" in agent_speech.lower()

    # [DoD] барж-ин: агент замолчал, t_barge_in замерен
    assert transcript.interrupted_phrases, "барж-ин не случился"
    assert call.metrics.t_barge_in_ms, "t_barge_in не замерен"
    assert all(v < 5000 for v in call.metrics.t_barge_in_ms)

    # [DoD/M2] метрики латентности присутствуют
    assert call.metrics.t_greeting_ms is not None
    assert call.metrics.t_response_ms

    # [DoD] save_call_result со всеми обязательными полями
    assert call.result is not None
    for field in SAVE_CALL_RESULT_FIELDS:
        assert field in call.result, f"нет поля {field}"
    assert call.result["name"] == "Александр"
    assert call.result["city"] == "Москва"  # из known_fields, не из вопроса
    assert call.result["business_area"] == "производство мебели"
    assert call.result["manager_call_needed"] is True
    assert call.result["budget"]

    # [DoD] карточка: транскрипция, резюме, данные сохранены в записи звонка
    assert len(call.transcript) >= 6
    roles = {entry.role for entry in call.transcript}
    assert roles == {"agent", "client"}
    assert call.summary and "Александр" in call.summary

    # [DoD] webhook доставлен, HMAC валиден, external_lead_id совпадает
    assert call.webhook_delivered and call.webhook_attempts == 1
    req = stand.poster.requests[0]
    assert verify_signature(req["body"], "test-secret", req["headers"][SIGNATURE_HEADER])
    body = json.loads(req["body"].decode("utf-8"))
    assert body["event"] == "call.completed"
    assert body["external_lead_id"] == "lead-42"
    assert body["status"] == "completed"
    assert body["call_id"] == call.id
    assert body["result"]["budget"] == call.result["budget"]


# ---------------------------------------------------------- идемпотентность (DoD 10)

def test_repeat_post_same_idempotency_key_no_second_call():
    async def scenario() -> None:
        stand = build_mock_stand()
        stand.telephony.register(PHONE, client_factory=lambda c: run_scripted_client(c, happy_path_script()))
        stand.orchestrator.start_worker()
        req1, created1 = await stand.orchestrator.submit(_payload())
        req2, created2 = await stand.orchestrator.submit(_payload())
        assert created1 and not created2
        assert req1.id == req2.id  # тот же call_request_id
        call = await stand.repo.get_call_by_request(req1.id)
        await stand.orchestrator.wait_call_finished(call.id, timeout_sec=30)
        calls = await stand.repo.list_calls()
        assert len(calls) == 1  # второй звонок не создан
        # а вот другой ключ — новая заявка
        req3, created3 = await stand.orchestrator.submit(_payload(idempotency_key="idem-2"))
        assert created3 and req3.id != req1.id
        await stand.orchestrator.stop_worker()
    asyncio.run(scenario())


# ----------------------------------------------------------------- валидация (M1)

def test_invalid_phone_rejected():
    from app.core.orchestrator import ValidationError

    async def scenario() -> None:
        stand = build_mock_stand()
        for phone in ("89261234567", "not-a-phone", ""):
            try:
                await stand.orchestrator.submit(_payload(phone=phone))
                raise AssertionError(f"номер {phone!r} должен быть отклонён")
            except ValidationError:
                pass
        assert await stand.repo.list_calls() == []
    asyncio.run(scenario())


# ----------------------------------------------------------- таймауты (DoD 12)

def test_no_answer_flow():
    stand, call, _ = _run(script=None)  # абонент не берёт трубку
    assert call.status is CallStatus.NO_ANSWER
    assert call.end_reason == "dial_timeout"
    # webhook уходит и при недозвоне — текстовый агент заказчика узнаёт статус
    body = json.loads(stand.poster.requests[0]["body"].decode("utf-8"))
    assert body["status"] == "no_answer"


def test_max_duration_polite_finish():
    async def scenario() -> None:
        stand = build_mock_stand()
        agent = await stand.repo.get_agent("agent_default")
        agent.max_duration_sec = 1  # уложиться невозможно
        await stand.repo.upsert_agent(agent)
        transcript = SimTranscript()
        slow_script = [{"reply": "Да, здравствуйте", "pause_sec": 0.4}] + [
            {"reply": "Ммм, сейчас подумаю", "pause_sec": 0.4} for _ in range(10)]
        stand.telephony.register(PHONE, client_factory=lambda c: run_scripted_client(c, slow_script, transcript))
        stand.orchestrator.start_worker()
        req, _ = await stand.orchestrator.submit(_payload())
        call = await stand.repo.get_call_by_request(req.id)
        call = await stand.orchestrator.wait_call_finished(call.id, timeout_sec=30)
        await stand.orchestrator.stop_worker()
        assert call.status is CallStatus.COMPLETED
        assert call.end_reason == "max_duration_exceeded"
        # вежливое завершение: прощальная фраза есть в транскрипте агента
        agent_text = " ".join(e.text for e in call.transcript if e.role == "agent")
        assert "менеджер" in agent_text.lower() or "всего доброго" in agent_text.lower()
        # частичный результат всё равно сохранён
        assert call.result is not None
    asyncio.run(scenario())


def test_client_hangup_mid_call():
    script = [{"reply": "Да, здравствуйте"}, {"hangup": True}]
    _, call, _ = _run(script=script)
    assert call.status is CallStatus.COMPLETED
    assert call.end_reason == "client_hangup"


# ------------------------------------------------------------ webhook-ретраи в E2E

def test_webhook_retries_on_flaky_receiver():
    stand = build_mock_stand(poster=RecordingPoster(fail_first=1))
    stand, call, _ = _run(stand=stand)
    assert call.webhook_delivered and call.webhook_attempts == 2


def test_webhook_unreachable_receiver_marked_undelivered():
    stand = build_mock_stand(poster=RecordingPoster(always_fail=True))
    stand, call, _ = _run(stand=stand)
    assert call.status is CallStatus.COMPLETED  # звонок не страдает от падения webhook
    assert not call.webhook_delivered and call.webhook_attempts == 3
