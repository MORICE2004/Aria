"""Telegram webhook and administration.

Two endpoints, two different trust models:

* `/telegram/webhook` is called by Telegram's servers, so it cannot carry the
  dashboard login. It is authenticated by the secret Telegram echoes in the
  `X-Telegram-Bot-Api-Secret-Token` header. That secret used to be optional:
  with it unset, ANY caller that could reach the endpoint could inject a
  message. It is now required - no secret, no ingestion - and compared in
  constant time.

* `/telegram/set-webhook` and `/telegram/status` are administration. They were
  public, so anyone reaching the API could repoint ARIA's bot at their own
  server. They now require the dashboard login, like every other control.

The bot token is part of every Bot API URL, so it must never appear in a log,
an error message or a response. See `src/core/logging.py` for the redaction.
"""

import logging
import secrets

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.security import require_auth
from src.db import get_session
from src.integrations.telegram import process_telegram_update

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["telegram"])

# Telegram updates are small. Anything larger is not a real update.
MAX_UPDATE_BYTES = 256 * 1024
# Telegram's own limit for the secret token: 1-256 characters of A-Za-z0-9_-.
MIN_WEBHOOK_SECRET_LEN = 24


@router.get("/status", dependencies=[Depends(require_auth)])
def telegram_status():
    settings = get_settings()
    return {
        "configured": bool(settings.telegram_bot_token),
        "webhook_secret_configured": bool(settings.telegram_webhook_secret),
        # Ingestion refuses every update until this is true.
        "webhook_accepting": bool(settings.telegram_bot_token and settings.telegram_webhook_secret),
    }


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(None),
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    expected = settings.telegram_webhook_secret
    if not expected:
        # Fail closed. An unauthenticated webhook is an open message injector.
        raise HTTPException(503, "Telegram webhook secret is not configured")
    if not x_telegram_bot_api_secret_token or not secrets.compare_digest(
        x_telegram_bot_api_secret_token, expected
    ):
        raise HTTPException(403, "Invalid Telegram webhook secret token")

    raw = await request.body()
    if len(raw) > MAX_UPDATE_BYTES:
        raise HTTPException(413, "Update too large")
    try:
        import json

        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Update is not JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "Update must be a JSON object")

    inbound = await process_telegram_update(session, payload)
    return {"status": "ok", "ingested": inbound is not None}


class SetWebhookIn(BaseModel):
    webhook_url: str = Field(min_length=12, max_length=500, pattern=r"^https://")


@router.post("/set-webhook", dependencies=[Depends(require_auth)])
async def set_telegram_webhook(body: SetWebhookIn):
    """Point the bot at ARIA's webhook. Login required; HTTPS only."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise HTTPException(400, "TELEGRAM_BOT_TOKEN is not set")
    if len(settings.telegram_webhook_secret) < MIN_WEBHOOK_SECRET_LEN:
        # Registering a webhook ARIA will then refuse helps nobody.
        raise HTTPException(
            400,
            f"Set TELEGRAM_WEBHOOK_SECRET (at least {MIN_WEBHOOK_SECRET_LEN} characters) first",
        )

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/setWebhook"
    params = {"url": body.webhook_url, "secret_token": settings.telegram_webhook_secret}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.post(url, json=params)
    except httpx.HTTPError as exc:
        # The exception text can contain the request URL, which contains the token.
        raise HTTPException(502, f"Telegram unreachable ({type(exc).__name__})") from None
    data = res.json() if res.headers.get("content-type", "").startswith("application/json") else {}
    return {
        "ok": bool(data.get("ok")),
        "description": data.get("description"),
        "status_code": res.status_code,
    }
