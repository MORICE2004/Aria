"""Regression tests for the holes that had to close before remote access.

Each test names a route that used to be open, or a response that used to
invent evidence, and proves it no longer does. These are the preconditions in
the supervisor directive's section 15: none of the trading or phone work is
safe to expose while any of them fails.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.core.events import AriaEventType, emit_event


# ---------- the event stream needs the dashboard login ----------

@pytest.mark.parametrize(
    "path",
    ["/events/recent", "/events/explanation/anything"],
)
def test_event_routes_refuse_a_request_with_no_login(
    client: TestClient, auth_enabled, path: str
) -> None:
    token = client.headers.pop("Authorization")
    try:
        assert client.get(path).status_code == 401
    finally:
        client.headers["Authorization"] = token


def test_the_stream_itself_refuses_a_request_with_no_login(
    client: TestClient, auth_enabled
) -> None:
    token = client.headers.pop("Authorization")
    try:
        with client.stream("GET", "/events") as response:
            assert response.status_code == 401
    finally:
        client.headers["Authorization"] = token


def test_a_forged_token_is_refused(client: TestClient, auth_enabled) -> None:
    client.headers["Authorization"] = "Bearer not-a-real-token"
    assert client.get("/events/recent").status_code == 401


def test_recent_events_work_with_a_login(client: TestClient, auth_enabled) -> None:
    emit_event(AriaEventType.TASK_COMPLETED, source="TEST", summary="seen", correlation_id="corr_sec_1")
    rows = client.get("/events/recent", params={"correlation_id": "corr_sec_1"}).json()
    assert [r["summary"] for r in rows] == ["seen"]


def test_stream_frames_carry_event_ids_so_replays_can_be_deduplicated(
    client: TestClient, auth_enabled
) -> None:
    from src.routers.events import _catch_up, _frame

    first = emit_event(AriaEventType.TASK_STARTED, source="TEST", summary="one")
    second = emit_event(AriaEventType.TASK_COMPLETED, source="TEST", summary="two")

    assert _frame(second).startswith(f"id: {second.id}\n")
    # A client reconnecting with Last-Event-ID gets only what came after it.
    assert [e.id for e in _catch_up(first.id)][-1] == second.id
    assert first.id not in [e.id for e in _catch_up(first.id)]


# ---------- explanations come from records or not at all ----------

def test_an_unknown_identifier_is_not_found_rather_than_invented(
    client: TestClient, auth_enabled
) -> None:
    """It used to return confidence 0.92 and "Executed & Delivered" for this."""
    response = client.get("/events/explanation/does-not-exist")
    assert response.status_code == 404
    assert "Executed" not in response.text
    assert "0.92" not in response.text


def test_an_explanation_reports_only_what_was_recorded(client: TestClient, auth_enabled) -> None:
    from tests.test_sending import _incoming, _ready_contact

    _ready_contact(client)
    _incoming(client, "hey")
    responses = client.get("/whatsapp/autonomous").json()
    assert responses, "the autonomous reply this test explains was not created"
    record = responses[0]

    explanation = client.get(f"/events/explanation/{record['id']}").json()

    assert explanation["kind"] == "autonomous_response"
    assert explanation["reply"] == record["response"]
    assert explanation["risk_level"] == record["risk_level"]
    # Queued is not delivered, and the explanation must not say otherwise.
    assert explanation["delivery"]["status"] != "sent"
    assert explanation["delivery"]["confirmed_by_transport"] is False
    assert explanation["audit_trail"], "the gateway's audit events should be attached"


# ---------- Telegram administration and ingestion ----------

def test_set_webhook_needs_the_dashboard_login(client: TestClient, auth_enabled) -> None:
    token = client.headers.pop("Authorization")
    try:
        response = client.post("/telegram/set-webhook", json={"webhook_url": "https://attacker.example/hook"})
        assert response.status_code == 401
    finally:
        client.headers["Authorization"] = token


def test_set_webhook_refuses_without_a_strong_secret(client: TestClient) -> None:
    settings = get_settings()
    settings.telegram_bot_token, settings.telegram_webhook_secret = "123456:token-for-tests-only-xx", ""
    try:
        response = client.post("/telegram/set-webhook", json={"webhook_url": "https://aria.example/telegram/webhook"})
        assert response.status_code == 400
        assert "TELEGRAM_WEBHOOK_SECRET" in response.text
    finally:
        settings.telegram_bot_token = ""


def test_set_webhook_refuses_plain_http(client: TestClient) -> None:
    response = client.post("/telegram/set-webhook", json={"webhook_url": "http://aria.example/hook"})
    assert response.status_code == 422


def test_the_webhook_refuses_everything_when_no_secret_is_configured(client: TestClient) -> None:
    """With no secret it used to accept any caller's update."""
    settings = get_settings()
    settings.telegram_webhook_secret = ""
    response = client.post("/telegram/webhook", json={"update_id": 1, "message": {"text": "hi"}})
    assert response.status_code == 503


def test_the_webhook_refuses_an_oversized_body(client: TestClient) -> None:
    settings = get_settings()
    settings.telegram_webhook_secret = "telegram-webhook-secret-for-tests"
    try:
        response = client.post(
            "/telegram/webhook",
            content=b"{" + b" " * (300 * 1024) + b"}",
            headers={
                "x-telegram-bot-api-secret-token": "telegram-webhook-secret-for-tests",
                "content-type": "application/json",
            },
        )
        assert response.status_code == 413
    finally:
        settings.telegram_webhook_secret = ""


def test_a_bot_token_never_reaches_the_log() -> None:
    from src.core.logging import RedactSecrets, redact

    url = "https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/sendMessage"
    assert "AAHdqTcv" not in redact(url)
    assert redact(url).endswith("/bot<redacted>/sendMessage")

    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, "HTTP Request: POST %s", (url,), None)
    RedactSecrets().filter(record)
    assert "AAHdqTcv" not in record.getMessage()


# ---------- WhatsApp status reports evidence, not a constant ----------

def test_whatsapp_status_no_longer_claims_a_connection_it_cannot_see(client: TestClient) -> None:
    data = client.get("/whatsapp/status").json()
    assert data.get("connected") is not True
    assert "phone_number" not in data
    assert data["status"] == "no_real_messages_received"
    assert data["last_real_inbound_at"] is None
