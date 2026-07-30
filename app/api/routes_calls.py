"""POST /api/v1/calls + чтение истории/карточки звонка."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.orchestrator import CallOrchestrator, ValidationError
from .auth import require_auth

router = APIRouter(prefix="/api/v1")


class LeadContextIn(BaseModel):
    name: str = ""
    source: str = ""
    service: str = ""
    last_message: str = ""
    conversation_summary: str = ""
    known_fields: dict[str, Any] = Field(default_factory=dict)


class CreateCallIn(BaseModel):
    agent_id: str = "agent_default"
    phone: str
    external_lead_id: str = ""
    idempotency_key: str
    context: LeadContextIn = Field(default_factory=LeadContextIn)
    callback_url: str = ""


def get_orchestrator(request: Request) -> CallOrchestrator:
    return request.app.state.orchestrator


@router.post("/calls", status_code=202, dependencies=[Depends(require_auth)])
async def create_call(body: CreateCallIn,
                      orchestrator: CallOrchestrator = Depends(get_orchestrator)) -> dict:
    try:
        req, _created = await orchestrator.submit(body.model_dump())
    except ValidationError as e:
        # невалидный номер/агент/ключ -> 422 (DoD M1)
        raise HTTPException(status_code=422, detail=str(e))
    return {"call_request_id": req.id, "status": "queued"}


@router.get("/calls", dependencies=[Depends(require_auth)])
async def list_calls(orchestrator: CallOrchestrator = Depends(get_orchestrator)) -> list[dict]:
    calls = await orchestrator.repo.list_calls()
    return [c.to_public_dict() for c in calls]


@router.get("/calls/{call_id}", dependencies=[Depends(require_auth)])
async def get_call(call_id: str,
                   orchestrator: CallOrchestrator = Depends(get_orchestrator)) -> dict:
    call = await orchestrator.repo.get_call(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Звонок не найден")
    return call.to_public_dict()


@router.get("/calls/by-request/{request_id}", dependencies=[Depends(require_auth)])
async def get_call_by_request(request_id: str,
                              orchestrator: CallOrchestrator = Depends(get_orchestrator)) -> dict:
    call = await orchestrator.repo.get_call_by_request(request_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return call.to_public_dict()
