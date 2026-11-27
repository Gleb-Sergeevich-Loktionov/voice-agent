"""Unit-тесты конвертации типов PostgreSQL в PostgresRepository (TIMESTAMPTZ/INTEGER/BOOL)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from app.core.models import CallMetrics, CallRecord, CallStatus, TranscriptEntry
from app.db.repo_pg import PostgresRepository, _row_to_call, _to_dt, _to_int_duration, _to_ts


class _FakePool:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.rows = rows or []

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append((query, args))
        return "OK"

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return list(self.rows)


def test_timestamp_and_duration_helpers():
    ts = 1700000000.5
    dt = _to_dt(ts)
    assert isinstance(dt, datetime)
    assert dt.tzinfo == timezone.utc
    assert abs(_to_ts(dt) - ts) < 1e-3
    assert _to_dt(None) is None
    assert _to_ts(None) is None
    assert _to_int_duration(12.6) == 13
    assert _to_int_duration(None) is None


def test_save_call_converts_floats_to_pg_types():
    pool = _FakePool()
    repo = PostgresRepository(pool)  # type: ignore[arg-type]
    call = CallRecord(
        id="call_1",
        call_request_id="creq_1",
        agent_id="agent_default",
        phone="+79261234567",
        external_lead_id="lead-1",
        callback_url="https://example.com/cb",
        status=CallStatus.COMPLETED,
        created_at=1700000000.25,
        answered_at=1700000005.5,
        ended_at=1700000018.2,
        duration_sec=12.7,
        transcript=[TranscriptEntry(role="agent", text="Привет", ts=1700000006.0)],
        summary="summary",
        result={"name": "Иван"},
        outcome="qualified",
        metrics=CallMetrics(t_greeting_ms=150.0),
        webhook_delivered=None,
    )

    asyncio.run(repo.save_call(call))

    assert len(pool.executed) == 1
    _query, args = pool.executed[0]
    created_at, answered_at, ended_at, duration_sec = args[7], args[8], args[9], args[10]
    webhook_delivered = args[19]

    assert isinstance(created_at, datetime) and created_at.tzinfo == timezone.utc
    assert isinstance(answered_at, datetime) and answered_at.tzinfo == timezone.utc
    assert isinstance(ended_at, datetime) and ended_at.tzinfo == timezone.utc
    assert isinstance(duration_sec, int) and duration_sec == 13
    assert webhook_delivered is False


def test_row_to_call_restores_float_timestamps():
    created_dt = datetime(2026, 1, 2, 10, 0, 0, tzinfo=timezone.utc)
    answered_dt = datetime(2026, 1, 2, 10, 0, 5, tzinfo=timezone.utc)
    ended_dt = datetime(2026, 1, 2, 10, 0, 20, tzinfo=timezone.utc)
    row = {
        "id": "call_2",
        "call_request_id": "creq_2",
        "agent_id": "agent_default",
        "phone": "+79261234567",
        "external_lead_id": "lead-2",
        "callback_url": "",
        "status": "completed",
        "created_at": created_dt,
        "answered_at": answered_dt,
        "ended_at": ended_dt,
        "duration_sec": 15,
        "end_reason": "agent_hangup",
        "error": None,
        "transcript": json.dumps([{"role": "client", "text": "Да", "ts": 1700000001.0}]),
        "summary": "summary",
        "result": json.dumps({"city": "Москва"}),
        "outcome": "ok",
        "metrics": json.dumps({"t_greeting_ms": 120.0}),
        "recording_url": None,
        "webhook_delivered": True,
        "webhook_attempts": 1,
    }

    call = _row_to_call(row)  # type: ignore[arg-type]
    assert call.created_at == created_dt.timestamp()
    assert call.answered_at == answered_dt.timestamp()
    assert call.ended_at == ended_dt.timestamp()
    assert call.duration_sec == 15
    assert call.error == ""
    assert call.recording_url == ""
    assert call.webhook_delivered is True

    pool = _FakePool(rows=[row])
    repo = PostgresRepository(pool)  # type: ignore[arg-type]
    fetched = asyncio.run(repo.get_call("call_2"))
    assert fetched is not None
    assert fetched.created_at == created_dt.timestamp()
    listed = asyncio.run(repo.list_calls())
    assert len(listed) == 1 and listed[0].ended_at == ended_dt.timestamp()
