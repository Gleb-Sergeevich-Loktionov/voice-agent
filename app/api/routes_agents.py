"""Настройки агента (экран 1 кабинета): простая JSON-форма без версионирования."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.models import AgentConfig, Question
from ..core.repo import Repository
from .auth import require_auth

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_auth)])


class QuestionIn(BaseModel):
    field: str
    text: str


class AgentIn(BaseModel):
    name: str
    company: str
    greeting_template: str
    system_instruction: str
    call_goal: str
    questions: list[QuestionIn] = Field(default_factory=list)
    required_fields: list[str] = Field(default_factory=list)
    voice: str = "marin"
    max_duration_sec: int = Field(default=300, ge=30, le=1800)
    recording_notice_enabled: bool = True


def get_repo(request: Request) -> Repository:
    return request.app.state.orchestrator.repo


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, repo: Repository = Depends(get_repo)) -> dict:
    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Агент не найден")
    return agent.to_dict()


@router.put("/agents/{agent_id}")
async def update_agent(agent_id: str, body: AgentIn,
                       repo: Repository = Depends(get_repo)) -> dict:
    existing = await repo.get_agent(agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Агент не найден")
    agent = AgentConfig(
        id=agent_id, name=body.name, company=body.company,
        greeting_template=body.greeting_template,
        system_instruction=body.system_instruction, call_goal=body.call_goal,
        questions=[Question(q.field, q.text) for q in body.questions],
        required_fields=body.required_fields, voice=body.voice,
        max_duration_sec=body.max_duration_sec,
        recording_notice_enabled=body.recording_notice_enabled)
    await repo.upsert_agent(agent)
    return agent.to_dict()
