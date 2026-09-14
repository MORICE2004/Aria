"""Telegram Bot API integration — Action Gateway executor and update processor.

Allows ARIA to receive messages and send responses via Telegram.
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


@register_executor("telegram.send")
async def send_telegram_message(payload: dict) -> str:
    """Execute an approved Telegram message send via Telegram Bot API."""
    settings = get_settings()
    token = settings.telegram_bot_token
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured in .env")

    chat_id = payload.get("to") or payload.get("handle")
    body = payload.get("body", "")
    parse_mode = payload.get("parse_mode", "Markdown")

    if not chat_id or not body:
        raise ValueError("Telegram send requires 'to' (chat_id) and 'body'")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {
        "chat_id": chat_id,
        "text": body,
        "parse_mode": parse_mode,
        "disable_web_page_preview": False,
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(url, json=data)
        if res.status_code != 200:
            # If Markdown parsing fails, retry once with plain text
            if "can't parse entities" in res.text:
                data.pop("parse_mode", None)
                retry_res = await client.post(url, json=data)
                if retry_res.status_code == 200:
                    return f"Telegram message sent to {chat_id} (plain text fallback)"
            raise RuntimeError(f"Telegram API error ({res.status_code}): {res.text}")

    return f"Telegram message sent to {chat_id}"


async def process_telegram_update(session: AsyncSession, update: dict) -> InboundMessage | None:
    """Parse a Telegram update dict and persist into durable InboundMessage queue."""
    message = update.get("message") or update.get("edited_message")
    if not message:
        return None

    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
    if not chat_id:
        return None

    from_user = message.get("from", {})
    first_name = from_user.get("first_name", "")
    last_name = from_user.get("last_name", "")
    username = from_user.get("username", "")
    full_name = f"{first_name} {last_name}".strip() or (f"@{username}" if username else chat_id)

    body = message.get("text") or message.get("caption") or ""
    if not body:
        if message.get("voice"):
            body = "[Voice Note]"
        elif message.get("photo"):
            body = "[Photo]"
        elif message.get("document"):
            doc_name = message.get("document", {}).get("file_name", "Document")
            body = f"[Document: {doc_name}]"
        else:
            return None

    message_id = message.get("message_id", 0)
    dedupe_key = f"tg_{chat_id}_{message_id}"

    # Check deduplication
    existing = await session.execute(
        select(InboundMessage).where(InboundMessage.dedupe_key == dedupe_key)
    )
    if existing.scalar_one_or_none() is not None:
        logger.info("Telegram message %s already ingested, skipping", dedupe_key)
        return None

    # Find or create Contact
    contact_res = await session.execute(
        select(Contact).where(Contact.handle == chat_id, Contact.channel == "telegram")
    )
    contact = contact_res.scalar_one_or_none()
    if contact is None:
        contact = Contact(
            name=full_name,
            handle=chat_id,
            channel="telegram",
            trust_level="unknown",
            relationship="unknown",
        )
        session.add(contact)
        await session.flush()

    date_ts = message.get("date")
    sent_at = datetime.fromtimestamp(date_ts, timezone.utc) if date_ts else datetime.now(timezone.utc)

    inbound = InboundMessage(
        dedupe_key=dedupe_key,
        channel="telegram",
        handle=chat_id,
        name=full_name,
        body=body,
        direction="in",
        sent_at=sent_at,
        status="pending",
    )
    session.add(inbound)

    # Also track in conversation history
    history_msg = WhatsAppMessage(
        contact_id=contact.id,
        direction="in",
        body=body,
        sent_at=sent_at,
        simulated=False,
    )
    session.add(history_msg)

    await session.commit()
    logger.info("Ingested Telegram message from %s (%s): %s", full_name, chat_id, body[:60])
    return inbound
