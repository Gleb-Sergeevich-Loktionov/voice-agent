"""API-тесты через FastAPI TestClient (требуют pip install -r requirements.txt).

Запускаются pytest'ом вместе с tests/core. БД не нужна: без DATABASE_URL
приложение собирается с in-memory репозиторием (та же логика оркестрации).
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="API-тесты требуют fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.api.main import create_app  # noqa: E402
from app.core.simclient import acceptance_context  # noqa: E402


@pytest.fixture()
def client():
    settings = Settings()
    settings.app_mode = "mock"
    settings.database_url = ""  # in-memory
    settings.admin_login = "admin"
    settings.admin_password = "secret"
    settings.jwt_secret = "test-jwt"
    settings.dial_timeout_sec = 1.0
    with TestClient(create_app(settings)) as c:
        yield c


def _login(client: TestClient) -> None:
    resp = client.post("/api/v1/login", data={"login": "admin", "password": "secret"})
    assert resp.status_code == 200


def _payload(**overrides):
    payload = {
        "agent_id": "agent_default",
        "phone": "+79261234567",
        "external_lead_id": "lead-1",
        "idempotency_key": "api-idem-1",
        "context": acceptance_context(),
        "callback_url": "",
    }
    payload.update(overrides)
    return payload


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200 and resp.json()["status"] == "ok"


def test_calls_require_auth(client):
    assert client.post("/api/v1/calls", json=_payload()).status_code == 401


def test_login_wrong_password(client):
    resp = client.post("/api/v1/login", data={"login": "admin", "password": "nope"})
    assert resp.status_code == 401


def test_create_call_queued(client):
    _login(client)
    resp = client.post("/api/v1/calls", json=_payload())
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued" and body["call_request_id"]


def test_invalid_phone_422(client):
    _login(client)
    resp = client.post("/api/v1/calls", json=_payload(phone="89261234567"))
    assert resp.status_code == 422


def test_idempotent_repeat_returns_same_request_id(client):
    _login(client)
    first = client.post("/api/v1/calls", json=_payload()).json()
    second = client.post("/api/v1/calls", json=_payload()).json()
    assert first["call_request_id"] == second["call_request_id"]
    calls = client.get("/api/v1/calls").json()
    assert len([c for c in calls if c["external_lead_id"] == "lead-1"]) == 1


def test_agent_get_and_update(client):
    _login(client)
    agent = client.get("/api/v1/agents/agent_default").json()
    agent["max_duration_sec"] = 240
    resp = client.put("/api/v1/agents/agent_default", json=agent)
    assert resp.status_code == 200
    assert client.get("/api/v1/agents/agent_default").json()["max_duration_sec"] == 240


def test_ui_pages_render(client):
    _login(client)
    for path in ("/agent", "/test-call", "/calls"):
        resp = client.get(path)
        assert resp.status_code == 200, path


def test_mock_ws_requires_auth(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/mock-client/nonexistent"):
            pass


def test_mock_ws_authenticated_streams_events(client):
    _login(client)
    resp = client.post("/api/v1/calls", json=_payload(idempotency_key="ws-auth-1"))
    assert resp.status_code == 202
    req_id = resp.json()["call_request_id"]

    with client.websocket_connect(f"/ws/mock-client/{req_id}") as ws:
        ev = ws.receive_json()
        assert ev["type"] == "agent_speech_start"
        ws.send_json({"type": "hangup"})


def test_mock_telephony_auto_register_default_flag():
    import asyncio
    from app.core.telephony.mock import MockTelephony

    async def scenario():
        t_default = MockTelephony(auto_register_default=True)
        out1 = await t_default.dial("c1", "+79990001122", 1.0)
        assert out1.answered is True

        t_strict = MockTelephony(auto_register_default=False)
        out2 = await t_strict.dial("c2", "+79990001122", 1.0)
        assert out2.answered is False

        t_strict.register("+79990001122", answered=True)
        out3 = await t_strict.dial("c3", "+79990001122", 1.0)
        assert out3.answered is True

    asyncio.run(scenario())
