"""Репозиторий: интерфейс + in-memory реализация.

PostgreSQL-реализация — app/db/repo_pg.py (тот же интерфейс). InMemoryRepository
используется в тестах и в in-process режиме simulate_call.py.
Идемпотентность POST /api/v1/calls обеспечивается здесь (уникальный idempotency_key).
"""
from __future__ import annotations

import abc
import asyncio
from typing import Any

from .models import AgentConfig, CallRecord, CallRequest, CallStatus, default_agent


class Repository(abc.ABC):
    # --- агенты ---
    @abc.abstractmethod
    async def get_agent(self, agent_id: str) -> AgentConfig | None: ...

    @abc.abstractmethod
    async def upsert_agent(self, agent: AgentConfig) -> None: ...

    # --- заявки на звонок ---
    @abc.abstractmethod
    async def create_call_request(self, req: CallRequest) -> tuple[CallRequest, bool]:
        """Возвращает (заявка, created). При повторном idempotency_key — существующая заявка и False."""

    @abc.abstractmethod
    async def get_call_request(self, request_id: str) -> CallRequest | None: ...

    # --- звонки ---
    @abc.abstractmethod
    async def save_call(self, call: CallRecord) -> None: ...

    @abc.abstractmethod
    async def get_call(self, call_id: str) -> CallRecord | None: ...

    @abc.abstractmethod
    async def get_call_by_request(self, request_id: str) -> CallRecord | None: ...

    @abc.abstractmethod
    async def list_calls(self, limit: int = 100) -> list[CallRecord]: ...


class InMemoryRepository(Repository):
    def __init__(self) -> None:
        self._agents: dict[str, AgentConfig] = {}
        self._requests: dict[str, CallRequest] = {}
        self._idem: dict[str, str] = {}  # idempotency_key -> call_request_id
        self._calls: dict[str, CallRecord] = {}
        self._by_request: dict[str, str] = {}
        self._lock = asyncio.Lock()
        agent = default_agent()
        self._agents[agent.id] = agent

    async def get_agent(self, agent_id: str) -> AgentConfig | None:
        return self._agents.get(agent_id)

    async def upsert_agent(self, agent: AgentConfig) -> None:
        self._agents[agent.id] = agent

    async def create_call_request(self, req: CallRequest) -> tuple[CallRequest, bool]:
        async with self._lock:
            existing_id = self._idem.get(req.idempotency_key)
            if existing_id is not None:
                return self._requests[existing_id], False
            self._requests[req.id] = req
            self._idem[req.idempotency_key] = req.id
            return req, True

    async def get_call_request(self, request_id: str) -> CallRequest | None:
        return self._requests.get(request_id)

    async def save_call(self, call: CallRecord) -> None:
        async with self._lock:
            self._calls[call.id] = call
            self._by_request[call.call_request_id] = call.id

    async def get_call(self, call_id: str) -> CallRecord | None:
        return self._calls.get(call_id)

    async def get_call_by_request(self, request_id: str) -> CallRecord | None:
        call_id = self._by_request.get(request_id)
        return self._calls.get(call_id) if call_id else None

    async def list_calls(self, limit: int = 100) -> list[CallRecord]:
        calls = sorted(self._calls.values(), key=lambda c: c.created_at, reverse=True)
        return calls[:limit]
