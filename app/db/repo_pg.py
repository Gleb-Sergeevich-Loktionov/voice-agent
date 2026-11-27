"""PostgresRepository — боевая реализация Repository поверх asyncpg.

Идемпотентность обеспечивает UNIQUE(idempotency_key) на уровне БД —
гонка двух параллельных POST решается INSERT ... ON CONFLICT DO NOTHING.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

import asyncpg

from ..core.models import (AgentConfig, CallMetrics, CallRecord, CallRequest,
                           CallStatus, LeadContext, TranscriptEntry, default_agent)
from ..core.repo import Repository


def _to_dt(ts: float | datetime | None) -> datetime | None:
    """Convert Unix timestamp float to timezone-aware UTC datetime for TIMESTAMPTZ."""
    if ts is None or isinstance(ts, datetime):
        return ts
    return datetime.fromtimestamp(float(ts), tz=timezone.utc)


def _to_ts(val: datetime | float | int | None) -> float | None:
    """Convert PostgreSQL TIMESTAMPTZ datetime back to Unix timestamp float."""
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=timezone.utc)
        return val.timestamp()
    return float(val)


def _to_int_duration(dur: float | int | None) -> int | None:
    """Convert duration seconds to INTEGER for PostgreSQL column compatibility."""
    if dur is None:
        return None
    return int(round(dur))


def _row_to_call(row: asyncpg.Record) -> CallRecord:
    metrics_raw = json.loads(row["metrics"]) if row["metrics"] else {}
    metrics = CallMetrics(
        t_greeting_ms=metrics_raw.get("t_greeting_ms"),
        t_response_ms=list(metrics_raw.get("t_response_ms", [])),
        t_barge_in_ms=list(metrics_raw.get("t_barge_in_ms", [])),
    )
    call = CallRecord(
        id=row["id"], call_request_id=row["call_request_id"], agent_id=row["agent_id"],
        phone=row["phone"], external_lead_id=row["external_lead_id"],
        callback_url=row["callback_url"],
    )
    call.status = CallStatus(row["status"])
    created_ts = _to_ts(row["created_at"])
    if created_ts is not None:
        call.created_at = created_ts
    call.answered_at = _to_ts(row["answered_at"])
    call.ended_at = _to_ts(row["ended_at"])
    call.duration_sec = int(row["duration_sec"]) if row["duration_sec"] is not None else None
    call.end_reason = row["end_reason"]
    call.error = row["error"] or ""
    call.transcript = [TranscriptEntry(**e) for e in json.loads(row["transcript"] or "[]")]
    call.summary = row["summary"]
    call.result = json.loads(row["result"]) if row["result"] else None
    call.outcome = row["outcome"]
    call.metrics = metrics
    call.recording_url = row["recording_url"] or ""
    call.webhook_delivered = row["webhook_delivered"]
    call.webhook_attempts = row["webhook_attempts"]
    return call


class PostgresRepository(Repository):
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def seed_default_agent(self) -> None:
        agent = default_agent()
        await self.pool.execute(
            "INSERT INTO agents (id, config) VALUES ($1, $2) ON CONFLICT (id) DO NOTHING",
            agent.id, json.dumps(agent.to_dict(), ensure_ascii=False))

    # ------------------------------------------------------------- agents

    async def get_agent(self, agent_id: str) -> AgentConfig | None:
        row = await self.pool.fetchrow("SELECT config FROM agents WHERE id = $1", agent_id)
        return AgentConfig.from_dict(json.loads(row["config"])) if row else None

    async def upsert_agent(self, agent: AgentConfig) -> None:
        await self.pool.execute(
            "INSERT INTO agents (id, config, updated_at) VALUES ($1, $2, now()) "
            "ON CONFLICT (id) DO UPDATE SET config = $2, updated_at = now()",
            agent.id, json.dumps(agent.to_dict(), ensure_ascii=False))

    # ------------------------------------------------------ call requests

    async def create_call_request(self, req: CallRequest) -> tuple[CallRequest, bool]:
        inserted = await self.pool.fetchrow(
            "INSERT INTO call_requests (id, agent_id, phone, external_lead_id, "
            "idempotency_key, context, callback_url) VALUES ($1,$2,$3,$4,$5,$6,$7) "
            "ON CONFLICT (idempotency_key) DO NOTHING RETURNING id",
            req.id, req.agent_id, req.phone, req.external_lead_id,
            req.idempotency_key, json.dumps(asdict(req.context), ensure_ascii=False),
            req.callback_url)
        if inserted is not None:
            return req, True
        row = await self.pool.fetchrow(
            "SELECT * FROM call_requests WHERE idempotency_key = $1", req.idempotency_key)
        existing = CallRequest(
            id=row["id"], agent_id=row["agent_id"], phone=row["phone"],
            external_lead_id=row["external_lead_id"],
            idempotency_key=row["idempotency_key"],
            context=LeadContext.from_dict(json.loads(row["context"])),
            callback_url=row["callback_url"])
        return existing, False

    async def get_call_request(self, request_id: str) -> CallRequest | None:
        row = await self.pool.fetchrow("SELECT * FROM call_requests WHERE id = $1", request_id)
        if row is None:
            return None
        return CallRequest(
            id=row["id"], agent_id=row["agent_id"], phone=row["phone"],
            external_lead_id=row["external_lead_id"],
            idempotency_key=row["idempotency_key"],
            context=LeadContext.from_dict(json.loads(row["context"])),
            callback_url=row["callback_url"])

    # -------------------------------------------------------------- calls

    async def save_call(self, call: CallRecord) -> None:
        await self.pool.execute(
            """INSERT INTO calls (id, call_request_id, agent_id, phone, external_lead_id,
                 callback_url, status, created_at, answered_at, ended_at, duration_sec,
                 end_reason, error, transcript, summary, result, outcome, metrics,
                 recording_url, webhook_delivered, webhook_attempts)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)
               ON CONFLICT (id) DO UPDATE SET
                 status=$7, answered_at=$9, ended_at=$10, duration_sec=$11,
                 end_reason=$12, error=$13, transcript=$14, summary=$15, result=$16,
                 outcome=$17, metrics=$18, recording_url=$19,
                 webhook_delivered=$20, webhook_attempts=$21""",
            call.id, call.call_request_id, call.agent_id, call.phone,
            call.external_lead_id, call.callback_url, call.status.value,
            _to_dt(call.created_at), _to_dt(call.answered_at), _to_dt(call.ended_at),
            _to_int_duration(call.duration_sec),
            call.end_reason, call.error,
            json.dumps([asdict(e) for e in call.transcript], ensure_ascii=False),
            call.summary,
            json.dumps(call.result, ensure_ascii=False) if call.result is not None else None,
            call.outcome, json.dumps(call.metrics.to_dict(), ensure_ascii=False),
            call.recording_url, bool(call.webhook_delivered), call.webhook_attempts)

    async def get_call(self, call_id: str) -> CallRecord | None:
        row = await self.pool.fetchrow("SELECT * FROM calls WHERE id = $1", call_id)
        return _row_to_call(row) if row else None

    async def get_call_by_request(self, request_id: str) -> CallRecord | None:
        row = await self.pool.fetchrow(
            "SELECT * FROM calls WHERE call_request_id = $1", request_id)
        return _row_to_call(row) if row else None

    async def list_calls(self, limit: int = 100) -> list[CallRecord]:
        rows = await self.pool.fetch(
            "SELECT * FROM calls ORDER BY created_at DESC LIMIT $1", limit)
        return [_row_to_call(r) for r in rows]
