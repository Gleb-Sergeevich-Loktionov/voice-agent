"""Один админ-аккаунт (ADMIN_LOGIN/ADMIN_PASSWORD из env), JWT в cookie или Bearer."""
from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status

from ..config import Settings

router = APIRouter()
COOKIE_NAME = "session"


def create_token(settings: Settings) -> str:
    payload = {"sub": settings.admin_login,
               "exp": datetime.now(timezone.utc) + timedelta(hours=settings.jwt_ttl_hours)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify_token(token: str, settings: Settings) -> bool:
    try:
        jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
        return True
    except jwt.PyJWTError:
        return False


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


async def require_auth(request: Request,
                       settings: Settings = Depends(get_settings)) -> None:
    token = request.cookies.get(COOKIE_NAME, "")
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth.removeprefix("Bearer ")
    if not token or not verify_token(token, settings):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Требуется вход",
                            headers={"Location": "/login"})


@router.post("/api/v1/login")
async def login(response: Response, login: str = Form(...), password: str = Form(...),
                settings: Settings = Depends(get_settings)) -> dict:
    login_ok = hmac.compare_digest(login, settings.admin_login)
    password_ok = hmac.compare_digest(password, settings.admin_password)
    if not (login_ok and password_ok):
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    token = create_token(settings)
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax",
                        max_age=int(settings.jwt_ttl_hours * 3600))
    return {"ok": True, "token": token}


@router.post("/api/v1/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}
