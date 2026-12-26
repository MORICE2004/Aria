"""Two-way WhatsApp conversation & command processor for Morice.

Allows Morice to text ARIA on WhatsApp and receive immediate, truthful answers
about his trading bots, incidents, or general executive assistant queries.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import clock
from src.models import AuditEvent, Conversation, OutboundMessage, TradingIncident
from src.trading import registry as registry_module
from src.trading.contract import BOT_IDS
from src.trading.ingest import assess
from src.trading.outbox import get_owner_handle, queue_trading_notification
from src.trading.performance import combined
from src.trading.reports import EAT_TZ, format_report_markdown
from src.voice.engine import SpeechUnavailable

logger = logging.getLogger(__name__)


# One conversation, so she knows what he said five minutes ago.
CONVERSATION_ID = "whatsapp-owner"
BUSY_FOR = timedelta(minutes=3)      # an answer that takes longer than this was lost
MAX_TRIES = 3
_WANTS_VOICE = re.compile(r"\b(voice\s*note|(?:as|by|in|with|your)\s+(?:a\s+)?voice|sauti)\b", re.IGNORECASE)
_NOT_A_QUESTION_ABOUT_BOTS = {"remind", "remember", "task", "add", "nikumbushe", "kumbuka"}


def _is_trading_query(text: str) -> bool:
    """A short question about the bots, answered from their own files without a model.

    Short, because "remind me to finish the report" is not one.
    """
    words = re.sub(r"[_\W]+", " ", text.lower()).split()
    keywords = {
        "status", "report", "brief", "summary", "hali", "bot", "bots",
        "equity", "balance", "pnl", "return", "drawdown", "dd",
        "position", "positions", "incident", "incidents",
        "gold", "goldbot", "copier", "edge", "restart", "recovery", "trading",
    }
    return len(words) <= 6 and bool(keywords & set(words)) and not _NOT_A_QUESTION_ABOUT_BOTS & set(words)


async def _generate_live_trading_brief(session: AsyncSession, text: str, now: datetime) -> str:
    reg = registry_module.load()
    readings = {bot_id: assess(entry, now) for bot_id, entry in reg.bots.items()}
    comb = combined(readings, BOT_IDS)

    # Check for specific bot detail request
    lower = text.lower()
    for bot_id in BOT_IDS:
        if bot_id in lower or (bot_id == "gold_bot" and "goldbot" in lower) or (bot_id == "multi_market_edge" and "edge" in lower):
            r = readings.get(bot_id)
            if r:
                eat_str = now.astimezone(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")
                w = r.snapshot.wallet if r.snapshot else None
                lines = [
                    f"🤖 *{bot_id.upper()} STATUS*",
                    f"🕒 As-of: `{eat_str}`",
                    f"• Status: `{r.status.value}` ({r.detail})",
                ]
                if w:
                    lines.extend([
                        f"• Equity: ${w.equity_usd:.2f}" if w.equity_usd is not None else "• Equity: unknown",
                        f"• Realized P&L: ${w.realized_pnl_net_usd:.2f}" if w.realized_pnl_net_usd is not None else "• Realized P&L: $0.00",
                        f"• Drawdown: {(w.equity_drawdown * 100):.2f}%" if w.equity_drawdown is not None else "• Drawdown: 0.00%",
                        f"• Open Positions: {w.open_positions}",
                    ])
                if r.snapshot and r.snapshot.rejections:
                    rejs = ", ".join(f"{k}:{v}" for k, v in list(r.snapshot.rejections.items())[:2])
                    lines.append(f"• Rejections: {rejs}")
                return "\n".join(lines)

    # General fleet report
    incidents = (
        await session.execute(
            select(TradingIncident).where(
                TradingIncident.status.in_(("OPEN", "ACKNOWLEDGED", "RECOVERING", "ESCALATED"))
            )
        )
    ).scalars().all()

    return format_report_markdown(readings, comb, incidents, now, title="ARIA Status Brief")


async def _ask_aria(session: AsyncSession, text: str, *, spoken: bool, model_router, memory) -> str:
    """The same ARIA as on the dashboard, minus the tools that work his PC."""
    from src.routers import chat

    conversation = await session.get(Conversation, CONVERSATION_ID)
    if conversation is None:
        conversation = Conversation(id=CONVERSATION_ID, title="WhatsApp")
        session.add(conversation)
        await session.commit()
    response = await chat.respond(session, conversation, text, model_router, memory, spoken=spoken, channel="whatsapp")
    return "".join([chunk async for chunk in response.body_iterator]).strip()


async def _answer(session, text: str, *, spoken: bool, model_router, memory, now: datetime) -> str:
    if not spoken and _is_trading_query(text):
        return await _generate_live_trading_brief(session, text, now)
    try:
        reply = await _ask_aria(session, text, spoken=spoken, model_router=model_router, memory=memory)
        if reply:
            return reply
    except Exception:
        logger.exception("Could not answer him on WhatsApp")
        await session.rollback()
    return "I could not think that through just now. Please ask me again in a minute."


async def process_owner_whatsapp_message(
    session: AsyncSession,
    *,
    handle: str,
    text: str,
    message_id: str,
    audio: bytes | None = None,
    model_router=None,
    memory=None,
    speech=None,
    now: datetime | None = None,
) -> dict:
    """Answer one thing Morice wrote or said. A voice note gets a voice note back.

    Safe to repeat: the bridge sends a message again until this says it is done.
    """
    now = now or datetime.now(timezone.utc)
    owner_handle = get_owner_handle()

    # Digits-only comparison to be robust against JID variations (:14@s.whatsapp.net vs @s.whatsapp.net)
    h_digits = "".join(c for c in handle if c.isdigit())
    o_digits = "".join(c for c in (owner_handle or "") if c.isdigit())
    if not o_digits or h_digits != o_digits:
        logger.warning("Ignored a WhatsApp message that is not from the owner")
        return {"status": "ignored", "reason": "not_owner"}

    text = text.strip()
    if not text and not audio:
        return {"status": "ignored", "reason": "empty_text"}

    # Hashed: a WhatsApp id can be longer than the column has room for.
    short = hashlib.sha256(message_id.encode()).hexdigest()[:28]
    command_key, reply_key = f"cmd_{short}", f"reply_{short}"

    if (await session.execute(
        select(OutboundMessage.id).where(OutboundMessage.action_request_id == reply_key)
    )).first():
        return {"status": "duplicate", "message_id": message_id}

    started = [clock.as_utc(at) for at in (await session.execute(
        select(AuditEvent.created_at).where(
            AuditEvent.action_request_id == command_key, AuditEvent.event == "owner_whatsapp_started")
    )).scalars()]
    if started and now - max(started) < BUSY_FOR:
        return {"status": "busy"}
    session.add(AuditEvent(action_request_id=command_key, event="owner_whatsapp_started", created_at=now,
                           detail="voice note" if audio else "text"))
    await session.commit()

    spoken = bool(audio) or bool(_WANTS_VOICE.search(text))
    if len(started) >= MAX_TRIES:
        spoken, reply = False, "Something keeps failing when I try to answer your last message. Please say it another way."
    else:
        if audio:
            try:
                text = await speech.hear(audio)
            except SpeechUnavailable as exc:
                spoken, reply = False, f"I got your voice note but could not listen to it: {exc}. Please write it instead."
            else:
                reply = "" if text else "I could not make out any words in that voice note. Please say it again."
        else:
            reply = ""
        if not reply:
            reply = await _answer(session, text, spoken=spoken, model_router=model_router, memory=memory, now=now)

    outbound = await queue_trading_notification(
        session, reply, idempotency_key=reply_key, title="WhatsApp Query Reply", origin="owner_reply", voice=spoken)
    session.add(AuditEvent(
        action_request_id=command_key,
        event="owner_whatsapp_command",
        detail=f"Query: {text[:100]} | Outbound: {outbound.id if outbound else None}"[:500],
    ))
    await session.commit()
    return {"status": "queued", "outbound_id": outbound.id if outbound else None, "reply": reply}
