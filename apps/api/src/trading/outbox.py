"""Durable notification outbox for the ARIA Trading Supervisor.

Sends alerts and scheduled reports to Morice's own WhatsApp.
Guarantees:
1. Never duplicates a notification (deterministic idempotency keys).
2. Fails closed: only delivers to Morice's allowlisted WhatsApp handle.
3. Durable: persisted in OutboundMessage, survives restarts, retries on network drops.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import AuditEvent, Contact, OutboundMessage

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[4]
SENDER_CREDS = REPO_ROOT / "apps" / "wa-bridge" / "auth-sender" / "creds.json"
BRIDGE_CONFIG = REPO_ROOT / "apps" / "wa-bridge" / "config.json"


def get_owner_handle() -> str | None:
    """Resolve Morice's WhatsApp handle from linked sender credentials or config."""
    # 1. First check sender credentials (the actual linked account)
    if SENDER_CREDS.exists():
        try:
            data = json.loads(SENDER_CREDS.read_text(encoding="utf-8"))
            me = data.get("me", {})
            user_id = me.get("id") or ""
            if user_id:
                # user_id is like "491747005782:14@s.whatsapp.net"
                num = user_id.split(":")[0].split("@")[0]
                if num.isdigit() and len(num) >= 7:
                    return f"{num}@s.whatsapp.net"
        except Exception:
            logger.warning("Could not parse owner handle from sender creds")

    # 2. Check config.json deliverTo if it is a list
    if BRIDGE_CONFIG.exists():
        try:
            cfg = json.loads(BRIDGE_CONFIG.read_text(encoding="utf-8"))
            deliver_to = cfg.get("deliverTo")
            if isinstance(deliver_to, list) and deliver_to:
                digits = "".join(c for c in str(deliver_to[0]) if c.isdigit())
                if len(digits) >= 7:
                    return f"{digits}@s.whatsapp.net"
        except Exception:
            pass

    return None


async def get_or_create_owner_contact(session: AsyncSession) -> Contact | None:
    """Ensure a Contact record exists for Morice so OutboundMessage foreign key holds."""
    handle = get_owner_handle()
    if not handle:
        return None

    contact = (
        await session.execute(select(Contact).where(Contact.handle == handle))
    ).scalars().first()

    if contact is None:
        contact = Contact(
            name="Morice (Owner)",
            handle=handle,
            channel="whatsapp",
            trust_level="high",
            autonomy_enabled=True,
            allowed_topics=["trading_report", "trading_alert", "trading_incident", "status_update"],
            relationship="self",
        )
        session.add(contact)
        await session.commit()
    return contact


async def queue_trading_notification(
    session: AsyncSession,
    body: str,
    *,
    idempotency_key: str,
    title: str = "Trading Notification",
    origin: str = "trading_supervisor",
    voice: bool = False,
) -> OutboundMessage | None:
    """Queue a notification to Morice's WhatsApp with strict idempotency.

    `origin` "owner_reply" is an answer to him: a stop cancels it, where an
    alert is held until the stop is lifted. `voice`: said, not written.
    """
    contact = await get_or_create_owner_contact(session)
    if not contact:
        logger.error("Cannot queue trading notification: owner WhatsApp handle not resolved")
        return None

    # Idempotency check: if an action/outbound exists with this key or summary in the last 24h, skip
    existing = (
        await session.execute(
            select(OutboundMessage).where(
                OutboundMessage.contact_id == contact.id,
                OutboundMessage.action_request_id == idempotency_key,
            )
        )
    ).scalars().first()

    if existing is not None:
        logger.info("Notification with key %s already queued (id: %s)", idempotency_key, existing.id)
        return existing

    outbound = OutboundMessage(
        contact_id=contact.id,
        handle=contact.handle,
        body=body,
        origin=origin,
        voice=voice,
        action_request_id=idempotency_key,
        status="pending",
    )
    session.add(outbound)
    session.add(
        AuditEvent(
            action_request_id=idempotency_key,
            event="trading_notification_queued",
            detail=f"{title}: queued for {contact.name}"[:500],
        )
    )
    await session.commit()
    logger.info("Queued trading notification (%s) to %s: %s", idempotency_key, contact.name, title)
    return outbound
