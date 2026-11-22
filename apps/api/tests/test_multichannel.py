"""Tests for Telegram and Instagram multi-channel integrations and webhook pipelines."""

from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from src.core.config import get_settings
from src.gateway import gateway
from src.models import Contact, InboundMessage


def test_telegram_status(client: TestClient) -> None:
    response = client.get("/telegram/status")
    assert response.status_code == 200
    data = response.json()
    assert "configured" in data
    assert "webhook_secret_configured" in data


def test_telegram_webhook_secret_rejection(client: TestClient) -> None:
    settings = get_settings()
    settings.telegram_webhook_secret = "super_secret_token"
    try:
        # Wrong secret token header
        response = client.post(
            "/telegram/webhook",
            headers={"x-telegram-bot-api-secret-token": "wrong_token"},
            json={"update_id": 100},
        )
        assert response.status_code == 403

        # Correct secret token header
        response = client.post(
            "/telegram/webhook",
            headers={"x-telegram-bot-api-secret-token": "super_secret_token"},
            json={"update_id": 100},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
    finally:
        settings.telegram_webhook_secret = ""


SECRET = "telegram-webhook-secret-for-tests"


@pytest.fixture
def telegram_secret():
    """The webhook refuses every update without a configured secret, so the
    ingestion tests configure one and present it, as Telegram would."""
    settings = get_settings()
    settings.telegram_webhook_secret = SECRET
    yield {"x-telegram-bot-api-secret-token": SECRET}
    settings.telegram_webhook_secret = ""


def test_telegram_webhook_ingest_and_deduplication(
    client: TestClient, telegram_secret
) -> None:
    update_payload = {
        "update_id": 10001,
        "message": {
            "message_id": 42,
            "from": {
                "id": 987654321,
                "first_name": "Alice",
                "last_name": "Smith",
                "username": "alicesmith",
            },
            "chat": {
                "id": 987654321,
                "type": "private",
            },
            "date": 1726000000,
            "text": "Hello ARIA from Telegram!",
        },
    }

    # First ingest
    response = client.post("/telegram/webhook", json=update_payload, headers=telegram_secret)
    assert response.status_code == 200
    assert response.json()["ingested"] is True

    # Duplicate message ingest should be skipped
    dup_response = client.post("/telegram/webhook", json=update_payload, headers=telegram_secret)
    assert dup_response.status_code == 200
    assert dup_response.json()["ingested"] is False


def test_telegram_webhook_media_parsing(client: TestClient, telegram_secret) -> None:
    voice_update = {
        "update_id": 10002,
        "message": {
            "message_id": 43,
            "from": {"id": 987654322, "first_name": "Bob"},
            "chat": {"id": 987654322, "type": "private"},
            "date": 1726000001,
            "voice": {"file_id": "voice_123", "duration": 5},
        },
    }
    response = client.post("/telegram/webhook", json=voice_update, headers=telegram_secret)
    assert response.status_code == 200
    assert response.json()["ingested"] is True


def test_instagram_status(client: TestClient) -> None:
    response = client.get("/instagram/status")
    assert response.status_code == 200
    data = response.json()
    assert "configured" in data
    assert "account_id" in data


def test_meta_hub_challenge(client: TestClient) -> None:
    settings = get_settings()
    token = settings.instagram_verify_token or "aria_instagram_secret"

    # Successful challenge
    response = client.get(
        f"/instagram/webhook?hub.mode=subscribe&hub.verify_token={token}&hub.challenge=998877"
    )
    assert response.status_code == 200
    assert response.text == "998877"

    # Bad token
    bad_res = client.get(
        "/instagram/webhook?hub.mode=subscribe&hub.verify_token=invalid_tok&hub.challenge=998877"
    )
    assert bad_res.status_code == 403


def test_instagram_webhook_dm_ingest(client: TestClient) -> None:
    dm_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "1234567890",
                "time": 1726000002,
                "messaging": [
                    {
                        "sender": {"id": "ig_user_111"},
                        "recipient": {"id": "1234567890"},
                        "timestamp": 1726000002,
                        "message": {
                            "mid": "m_12345abcde",
                            "text": "Hey Morice! Love your project.",
                        },
                    }
                ],
            }
        ],
    }

    response = client.post("/instagram/webhook", json=dm_payload)
    assert response.status_code == 200
    assert response.json()["count"] == 1

    # Second send of same mid must deduplicate
    dup_res = client.post("/instagram/webhook", json=dm_payload)
    assert dup_res.status_code == 200
    assert dup_res.json()["count"] == 0


def test_instagram_webhook_reel_comment_ingest(client: TestClient) -> None:
    comment_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "1234567890",
                "changes": [
                    {
                        "field": "comments",
                        "value": {
                            "id": "comment_999888",
                            "text": "Which framework is this built with?",
                            "from": {"id": "commenter_555", "username": "dev_guy"},
                            "media": {"id": "reel_video_777"},
                        },
                    }
                ],
            }
        ],
    }

    response = client.post("/instagram/webhook", json=comment_payload)
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_communication_draft_multiplatform(client: TestClient) -> None:
    for platform in ("whatsapp", "telegram", "instagram", "email"):
        res = client.post(
            "/communication/draft",
            json={
                "platform": platform,
                "conversation": "Contact: How are you?",
                "instructions": "respond nicely",
            },
        )
        assert res.status_code == 200
        assert "CONVERSATION START" in res.json()["text"]


from src.gateway.service import _executors


@pytest.mark.asyncio
async def test_telegram_action_gateway_executor() -> None:
    settings = get_settings()
    settings.telegram_bot_token = "mock_telegram_token"

    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.text = '{"ok": true}'

    with patch("httpx.AsyncClient.post", return_value=mock_resp):
        executor = _executors.get("telegram.send")
        assert executor is not None
        result = await executor({"to": "12345678", "body": "Test message"})
        assert "Telegram message sent to 12345678" in result


@pytest.mark.asyncio
async def test_instagram_action_gateway_executor() -> None:
    settings = get_settings()
    settings.instagram_access_token = "mock_ig_token"

    mock_resp = AsyncMock()
    mock_resp.status_code = 200
    mock_resp.text = '{"message_id": "mid.123"}'

    with patch("httpx.AsyncClient.post", return_value=mock_resp):
        executor = _executors.get("instagram.send")
        assert executor is not None

        # Direct message test
        dm_result = await executor({"to": "ig_user_1", "body": "Hey there!"})
        assert "Instagram DM sent to ig_user_1" in dm_result

        # Reel comment reply test
        comment_result = await executor({"comment_id": "comment_555", "body": "Thanks!"})
        assert "Instagram comment reply sent to comment_555" in comment_result
