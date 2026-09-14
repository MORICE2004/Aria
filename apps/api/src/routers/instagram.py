"""Instagram Webhook Router — Meta Graph API verification and event receiver."""

import logging
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.db import get_session
from src.integrations.instagram import process_instagram_webhook

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/instagram", tags=["instagram"])


@router.get("/status")
def instagram_status():
    """Report Instagram integration status."""
    settings = get_settings()
    return {
        "configured": bool(settings.instagram_access_token),
        "account_id": settings.instagram_account_id or None,
        "verify_token_configured": bool(settings.instagram_verify_token),
    }


@router.get("/webhook")
def meta_hub_challenge(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    """Meta Webhook handshake verification."""
    settings = get_settings()
    expected_token = settings.instagram_verify_token or "aria_instagram_secret"
    if hub_mode == "subscribe" and hub_verify_token == expected_token:
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(403, "Verification token mismatch")


@router.post("/webhook")
async def instagram_webhook_event(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Receive live events (DMs, comments on Reels) from Meta."""
    payload = await request.json()
    ingested = await process_instagram_webhook(session, payload)
    return {"status": "ok", "count": len(ingested)}
