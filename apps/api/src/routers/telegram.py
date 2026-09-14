"""Telegram webhook router — receives incoming updates from Telegram."""

import logging
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
import httpx

from src.core.config import get_settings
from src.db import get_session
from src.integrations.telegram import process_telegram_update

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.get("/status")
def telegram_status():
    """Report Telegram integration status."""
    settings = get_settings()
    configured = bool(settings.telegram_bot_token)
    return {
        "configured": configured,
        "webhook_secret_configured": bool(settings.telegram_webhook_secret),
    }


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(None),
    session: AsyncSession = Depends(get_session),
):
    """Receive webhook updates from Telegram Bot API."""
    settings = get_settings()
    if settings.telegram_webhook_secret and x_telegram_bot_api_secret_token != settings.telegram_webhook_secret:
        raise HTTPException(403, "Invalid Telegram webhook secret token")

    payload = await request.json()
    inbound = await process_telegram_update(session, payload)
    return {"status": "ok", "ingested": inbound is not None}


@router.post("/set-webhook")
async def set_telegram_webhook(webhook_url: str):
    """Convenience endpoint to configure the Telegram Bot webhook URL."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise HTTPException(400, "TELEGRAM_BOT_TOKEN is not set in .env")

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/setWebhook"
    params = {"url": webhook_url}
    if settings.telegram_webhook_secret:
        params["secret_token"] = settings.telegram_webhook_secret

    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.post(url, json=params)
        return res.json()
