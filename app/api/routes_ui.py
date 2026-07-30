"""Server-rendered кабинет (FastAPI + Jinja): 4 экрана + логин.

Экраны: /agent (настройка агента), /test-call (тестовый звонок с живым статусом),
/calls (история), /calls/{id} (карточка звонка).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .auth import COOKIE_NAME, get_settings, verify_token

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))


async def require_ui_auth(request: Request, settings=Depends(get_settings)) -> None:
    token = request.cookies.get(COOKIE_NAME, "")
    if not token or not verify_token(token, settings):
        raise HTTPException(status_code=307, headers={"Location": "/login"})


@router.get("/", include_in_schema=False)
async def index() -> RedirectResponse:
    return RedirectResponse("/calls")


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {})


@router.get("/agent", response_class=HTMLResponse, include_in_schema=False,
            dependencies=[Depends(require_ui_auth)])
async def agent_page(request: Request):
    agent = await request.app.state.orchestrator.repo.get_agent("agent_default")
    return templates.TemplateResponse(request, "agent.html", {"agent": agent.to_dict()})


@router.get("/test-call", response_class=HTMLResponse, include_in_schema=False,
            dependencies=[Depends(require_ui_auth)])
async def test_call_page(request: Request):
    return templates.TemplateResponse(request, "test_call.html", {
        "mock_mode": request.app.state.settings.app_mode == "mock"})


@router.get("/calls", response_class=HTMLResponse, include_in_schema=False,
            dependencies=[Depends(require_ui_auth)])
async def calls_page(request: Request):
    calls = await request.app.state.orchestrator.repo.list_calls()
    return templates.TemplateResponse(request, "calls.html", {
        "calls": [c.to_public_dict() for c in calls]})


@router.get("/calls/{call_id}", response_class=HTMLResponse, include_in_schema=False,
            dependencies=[Depends(require_ui_auth)])
async def call_detail_page(request: Request, call_id: str):
    call = await request.app.state.orchestrator.repo.get_call(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Звонок не найден")
    return templates.TemplateResponse(request, "call_detail.html", {
        "call": call.to_public_dict()})
