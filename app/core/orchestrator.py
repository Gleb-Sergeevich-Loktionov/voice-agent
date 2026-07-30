"""Оркестратор звонков: очередь -> телефония -> голосовая сессия -> результат -> webhook.

Работает только с интерфейсами Repository / TelephonyAdapter / VoiceEngine —
не знает, mock под ними или боевые реализации. Все переходы статусов —
через state_machine.transition под per-call asyncio.Lock (защита от гонок).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from typing import Any, Callable

from ..config import Settings
from . import state_machine
from .models import (CallRecord, CallRequest, CallStatus, EndReason,
                     LeadContext, TranscriptEntry, new_id)
from .phone import is_valid_e164, mask_phone, normalize_phone
from .repo import Repository
from .summary import build_summary
from .telephony.base import TelephonyAdapter
from .voice.base import VoiceEngine, VoiceSessionConfig
from .webhooks import WebhookSender, build_call_completed_payload

log = logging.getLogger("orchestrator")


class ValidationError(Exception):
    """Ошибка валидации входных данных (API отвечает 422)."""


class CallOrchestrator:
    def __init__(self, repo: Repository, telephony: TelephonyAdapter,
                 engine_factory: Callable[[], VoiceEngine],
                 webhook_sender: WebhookSender, settings: Settings) -> None:
        self.repo = repo
        self.telephony = telephony
        self.engine_factory = engine_factory
        self.webhook_sender = webhook_sender
        self.settings = settings
        self._queue: asyncio.Queue[str] = asyncio.Queue()  # call_request_id
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._worker_task: asyncio.Task[None] | None = None
        self._call_done_events: dict[str, asyncio.Event] = {}

    # ------------------------------------------------------------------ API

    async def submit(self, payload: dict[str, Any]) -> tuple[CallRequest, bool]:
        """Валидация + идемпотентное создание заявки; постановка в очередь."""
        phone = normalize_phone(str(payload.get("phone", "")))
        if not is_valid_e164(phone):
            raise ValidationError("phone должен быть в формате E.164, например +79261234567")
        agent_id = str(payload.get("agent_id") or "agent_default")
        if await self.repo.get_agent(agent_id) is None:
            raise ValidationError(f"agent_id «{agent_id}» не найден")
        idempotency_key = str(payload.get("idempotency_key") or "")
        if not idempotency_key:
            raise ValidationError("idempotency_key обязателен")
        req = CallRequest(
            id=new_id("creq"),
            agent_id=agent_id,
            phone=phone,
            external_lead_id=str(payload.get("external_lead_id") or ""),
            idempotency_key=idempotency_key,
            context=LeadContext.from_dict(payload.get("context") or {}),
            callback_url=str(payload.get("callback_url") or ""),
        )
        req, created = await self.repo.create_call_request(req)
        if created:
            call = CallRecord(
                id=new_id("call"), call_request_id=req.id, agent_id=req.agent_id,
                phone=req.phone, external_lead_id=req.external_lead_id,
                callback_url=req.callback_url,
            )
            await self.repo.save_call(call)
            self._call_done_events[call.id] = asyncio.Event()
            await self._queue.put(req.id)
            log.info("call_request_queued", extra={"ctx": {
                "call_request_id": req.id, "call_id": call.id,
                "phone": mask_phone(req.phone)}})
        return req, created

    def start_worker(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def stop_worker(self) -> None:
        if self._worker_task is not None:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    async def wait_call_finished(self, call_id: str, timeout_sec: float = 60.0) -> CallRecord:
        event = self._call_done_events.get(call_id)
        if event is not None:
            await asyncio.wait_for(event.wait(), timeout=timeout_sec)
        call = await self.repo.get_call(call_id)
        assert call is not None
        return call

    # ---------------------------------------------------------------- worker

    async def _worker_loop(self) -> None:
        while True:
            request_id = await self._queue.get()
            try:
                await self._run_call(request_id)
            except Exception:  # noqa: BLE001 — один упавший звонок не роняет worker
                log.exception("call_processing_crashed", extra={"ctx": {"call_request_id": request_id}})

    async def _run_call(self, request_id: str) -> None:
        req = await self.repo.get_call_request(request_id)
        call = await self.repo.get_call_by_request(request_id)
        if req is None or call is None:
            return
        agent = await self.repo.get_agent(req.agent_id)
        assert agent is not None
        lock = self._locks[call.id]

        async def set_status(target: CallStatus) -> None:
            async with lock:
                state_machine.transition(call, target)
                await self.repo.save_call(call)

        try:
            await set_status(CallStatus.CALLING)
            dial = await self.telephony.dial(call.id, req.phone, self.settings.dial_timeout_sec)
            if not dial.answered or dial.channel is None:
                call.end_reason = EndReason.DIAL_TIMEOUT.value
                await set_status(CallStatus.NO_ANSWER)
                await self._finalize(call)
                return

            await set_status(CallStatus.ANSWERED)
            call.recording_url = dial.recording_url
            engine = self.engine_factory()

            async def on_transcript(role: str, text: str) -> None:
                call.transcript.append(TranscriptEntry(role=role, text=text))

            async def on_function_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
                if name == "save_call_result":
                    async with lock:
                        call.result = args
                        call.outcome = str(args.get("call_outcome", ""))
                        await self.repo.save_call(call)
                    return {"ok": True}
                if name == "hangup":
                    await self.telephony.hangup(call.id)
                    return {"ok": True}
                return {"ok": False, "error": f"unknown tool {name}"}

            cfg = VoiceSessionConfig(
                agent=agent, context=req.context, channel=dial.channel,
                on_transcript=on_transcript, on_function_call=on_function_call,
                answered_at_monotonic=time.monotonic(),
                max_duration_sec=float(agent.max_duration_sec),
                reply_silence_timeout_sec=self.settings.reply_silence_timeout_sec,
            )
            # жёсткий вачдог стадии answered поверх внутреннего лимита движка
            outcome = await asyncio.wait_for(
                engine.start_session(cfg),
                timeout=float(agent.max_duration_sec) + self.settings.session_grace_sec)
            call.metrics = outcome.metrics
            call.end_reason = outcome.end_reason
            call.error = outcome.error
            await self.telephony.hangup(call.id)
            await set_status(CallStatus.COMPLETED)
            await self._finalize(call)
        except state_machine.InvalidTransition:
            raise
        except Exception as e:  # noqa: BLE001 — техническая ошибка звонка
            call.error = f"{type(e).__name__}: {e}"
            call.end_reason = EndReason.TECH_ERROR.value
            async with lock:
                if not state_machine.is_terminal(call.status):
                    state_machine.transition(call, CallStatus.FAILED)
                await self.repo.save_call(call)
            await self._finalize(call)

    async def _finalize(self, call: CallRecord) -> None:
        call.summary = build_summary(call)
        await self.repo.save_call(call)
        log.info("call_finished", extra={"ctx": {
            "call_id": call.id,
            "phone": mask_phone(call.phone),
            "status": call.status.value,
            "duration_sec": call.duration_sec,
            "end_reason": call.end_reason,
            "metrics": call.metrics.to_dict(),  # t_greeting / t_response / t_barge_in
        }})
        if call.callback_url:
            delivery = await self.webhook_sender.send(
                call.callback_url, build_call_completed_payload(call))
            call.webhook_delivered = delivery.delivered
            call.webhook_attempts = delivery.attempts
            await self.repo.save_call(call)
            log.info("webhook_result", extra={"ctx": {
                "call_id": call.id, "delivered": delivery.delivered,
                "attempts": delivery.attempts, "last_error": delivery.last_error}})
        event = self._call_done_events.get(call.id)
        if event is not None:
            event.set()
