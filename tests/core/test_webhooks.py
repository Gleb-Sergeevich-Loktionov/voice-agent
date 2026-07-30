"""M3: HMAC-подпись, 2 ретрая с бэкоффом, недоступный callback_url."""
import asyncio

from app.core.testing import RecordingPoster
from app.core.webhooks import (SIGNATURE_HEADER, WebhookSender, encode_payload,
                               sign_payload, verify_signature)

PAYLOAD = {"event": "call.completed", "call_id": "call_1",
           "external_lead_id": "lead-1", "status": "completed",
           "summary": "ok", "result": {"name": "Александр"}}


def test_signature_roundtrip():
    body = encode_payload(PAYLOAD)
    sig = sign_payload(body, "secret")
    assert sig.startswith("sha256=")
    assert verify_signature(body, "secret", sig)
    assert not verify_signature(body, "wrong-secret", sig)
    assert not verify_signature(body + b" ", "secret", sig)


def test_delivery_first_attempt_no_retries():
    poster = RecordingPoster()
    delivery = asyncio.run(WebhookSender(poster, "s", (0.0, 0.0)).send("http://cb", PAYLOAD))
    assert delivery.delivered and delivery.attempts == 1
    assert poster.requests[0]["headers"][SIGNATURE_HEADER].startswith("sha256=")


def test_retry_then_success():
    poster = RecordingPoster(fail_first=2)
    delivery = asyncio.run(WebhookSender(poster, "s", (0.0, 0.0)).send("http://cb", PAYLOAD))
    assert delivery.delivered and delivery.attempts == 3  # 1 + 2 ретрая


def test_unreachable_callback_url_gives_up_after_two_retries():
    poster = RecordingPoster(always_fail=True)
    delivery = asyncio.run(WebhookSender(poster, "s", (0.0, 0.0)).send("http://cb", PAYLOAD))
    assert not delivery.delivered
    assert delivery.attempts == 3
    assert "ConnectionError" in delivery.last_error


def test_signature_verifiable_by_receiver_with_same_secret():
    poster = RecordingPoster()
    asyncio.run(WebhookSender(poster, "shared", (0.0, 0.0)).send("http://cb", PAYLOAD))
    req = poster.requests[0]
    assert verify_signature(req["body"], "shared", req["headers"][SIGNATURE_HEADER])
