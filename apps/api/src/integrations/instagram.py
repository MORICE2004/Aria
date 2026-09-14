"""Instagram Messaging & Reel Comments integration — Action Gateway executor and webhook processor.

Handles Instagram Direct Messages (DMs) and comments on Reels/Posts via Meta Graph API.
"""

import logging
import httpx
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.gateway import register_executor
from src.models import Contact, InboundMessage, WhatsAppMessage

logger = logging.getLogger(__name__)


@register_executor("instagram.send")
async def send_instagram_message(payload: dict) -> str:
    """Execute an approved Instagram reply (DM or Reel comment) via Meta Graph API."""
    settings = get_settings()
    token = settings.instagram_access_token
    if not token:
        raise RuntimeError("INSTAGRAM_ACCESS_TOKEN is not configured in .env")

    recipient_id = payload.get("to") or payload.get("handle")
    body = payload.get("body", "")
    comment_id = payload.get("comment_id")

    if not body:
        raise ValueError("Instagram send requires 'body'")

    # Case 1: Reply to a comment on a Reel / Post
    if comment_id:
        url = f"https://graph.facebook.com/v21.0/{comment_id}/replies"
        data = {"message": body, "access_token": token}
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(url, json=data)
            if res.status_code not in (200, 201):
                raise RuntimeError(f"Instagram Graph API comment error ({res.status_code}): {res.text}")
        return f"Instagram comment reply sent to {comment_id}"

    # Case 2: Direct Message (DM)
    if not recipient_id:
        raise ValueError("Instagram DM requires 'to' (recipient_id)")

    url = "https://graph.facebook.com/v21.0/me/messages"
    data = {
        "recipient": {"id": recipient_id},
        "message": {"text": body},
        "access_token": token,
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(url, json=data)
        if res.status_code not in (200, 201):
            raise RuntimeError(f"Instagram Graph API DM error ({res.status_code}): {res.text}")

    return f"Instagram DM sent to {recipient_id}"


async def process_instagram_webhook(session: AsyncSession, payload: dict) -> list[InboundMessage]:
    """Parse Meta webhook payload (Instagram DMs & Reel comments) into InboundMessage queue."""
    ingested: list[InboundMessage] = []

    for entry in payload.get("entry", []):
        # 1. Direct Messages
        for msg_event in entry.get("messaging", []):
            message = msg_event.get("message", {})
            mid = message.get("mid")
            text = message.get("text")
            sender = msg_event.get("sender", {})
            sender_id = str(sender.get("id", ""))

            if not mid or not text or not sender_id:
                continue

            # Ignore echoes (our own messages)
            if message.get("is_echo"):
                continue

            dedupe_key = f"ig_dm_{mid}"
            existing = await session.execute(
                select(InboundMessage).where(InboundMessage.dedupe_key == dedupe_key)
            )
            if existing.scalar_one_or_none() is not None:
                continue

            # Find or create Contact
            contact_res = await session.execute(
                select(Contact).where(Contact.handle == sender_id, Contact.channel == "instagram")
            )
            contact = contact_res.scalar_one_or_none()
            if contact is None:
                contact = Contact(
                    name=f"Instagram User {sender_id[-4:]}",
                    handle=sender_id,
                    channel="instagram",
                    trust_level="unknown",
                    relationship="unknown",
                )
                session.add(contact)
                await session.flush()

            inbound = InboundMessage(
                dedupe_key=dedupe_key,
                channel="instagram",
                handle=sender_id,
                name=contact.name,
                body=text,
                direction="in",
                status="pending",
            )
            session.add(inbound)

            session.add(WhatsAppMessage(
                contact_id=contact.id,
                direction="in",
                body=text,
                simulated=False,
            ))
            ingested.append(inbound)

        # 2. Reel / Post Comments
        for change in entry.get("changes", []):
            if change.get("field") != "comments":
                continue
            value = change.get("value", {})
            comment_id = str(value.get("id", ""))
            text = value.get("text", "")
            from_user = value.get("from", {})
            user_id = str(from_user.get("id", ""))
            username = from_user.get("username", user_id)
            media = value.get("media", {})
            media_id = str(media.get("id", "Reel"))

            if not comment_id or not text:
                continue

            dedupe_key = f"ig_comment_{comment_id}"
            existing = await session.execute(
                select(InboundMessage).where(InboundMessage.dedupe_key == dedupe_key)
            )
            if existing.scalar_one_or_none() is not None:
                continue

            contact_res = await session.execute(
                select(Contact).where(Contact.handle == user_id, Contact.channel == "instagram")
            )
            contact = contact_res.scalar_one_or_none()
            if contact is None:
                contact = Contact(
                    name=f"@{username}" if username else f"User {user_id}",
                    handle=user_id or comment_id,
                    channel="instagram",
                    trust_level="unknown",
                    relationship="unknown",
                )
                session.add(contact)
                await session.flush()

            comment_body = f"[Reel Comment on {media_id}]: {text}"
            inbound = InboundMessage(
                dedupe_key=dedupe_key,
                channel="instagram",
                handle=user_id or comment_id,
                name=contact.name,
                body=comment_body,
                direction="in",
                status="pending",
            )
            session.add(inbound)

            session.add(WhatsAppMessage(
                contact_id=contact.id,
                direction="in",
                body=comment_body,
                simulated=False,
            ))
            ingested.append(inbound)

    if ingested:
        await session.commit()
        logger.info("Ingested %d Instagram messages/comments", len(ingested))
    return ingested
