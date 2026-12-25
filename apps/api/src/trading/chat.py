"""Two-way WhatsApp conversation & command processor for Morice.

Allows Morice to text ARIA on WhatsApp and receive immediate, truthful answers
about his trading bots, incidents, or general executive assistant queries.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import AuditEvent, TradingIncident
from src.trading import registry as registry_module
from src.trading.contract import BOT_IDS
from src.trading.ingest import Status, assess
from src.trading.outbox import get_owner_handle, queue_trading_notification
from src.trading.performance import combined
from src.trading.reports import EAT_TZ, format_report_markdown

logger = logging.getLogger(__name__)


def _is_trading_query(text: str) -> bool:
    t = re.sub(r"[_\W]+", " ", text.lower())
    words = set(t.split())
    keywords = {
        "status", "report", "brief", "summary", "hali", "bot", "bots",
        "equity", "balance", "pnl", "return", "drawdown", "dd",
        "position", "positions", "incident", "incidents",
        "gold", "goldbot", "copier", "edge", "restart", "recovery",
        "kazi", "vipi", "rada", "trading"
    }
    return bool(words & keywords) or any(k in text.lower() for k in ("gold_bot", "gold_copier", "multi_market_edge"))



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


async def _generate_conversational_reply(text: str, session: AsyncSession, now: datetime) -> str:
    """Use ARIA's model router to answer natural language queries."""
    try:
        from src.llm import get_router
        from src.llm.base import ChatMessage
        from src.llm.router import TaskClass

        router = get_router()
        routed = router.resolve(TaskClass.CONVERSE, session)

        # Build concise context of current trading state
        reg = registry_module.load()
        readings = {bot_id: assess(entry, now) for bot_id, entry in reg.bots.items()}
        restartable = ", ".join(
            b for b, e in reg.bots.items() if e.recovery is not None and e.recovery.enabled
        ) or "none"
        fleet_status = ", ".join(f"{b}: {r.status.value}" for b, r in readings.items())

        system_prompt = (
            "You are ARIA, Morice's personal AI executive assistant and trading supervisor. "
            "You are chatting with Morice directly on WhatsApp. "
            "Be concise, direct, professional yet warm, and helpful. "
            "Match his language: if he speaks Swahili or Sheng, reply naturally in Swahili/Sheng. If English, reply in English. "
            f"Current paper fleet state: {fleet_status}. All 3 paper bots target $300.00 combined ($100 each). "
            f"Bots ARIA may restart when dead (max 3/hr each): {restartable}. She cannot restart any other bot; say so if asked. "
            "Never claim to have started, stopped or changed a bot in this chat. Never touch MT5, configs, or Binance."
        )

        parts = [
            chunk
            async for chunk in routed.provider.stream_chat(
                [ChatMessage(role="user", content=text)],
                system=system_prompt,
            )
        ]
        reply = "".join(parts).strip()
        if reply:
            return reply
    except Exception as exc:
        logger.warning("LLM conversation failed in WhatsApp chat: %s", exc)

    # Fallback to direct brief
    return await _generate_live_trading_brief(session, text, now)


async def process_owner_whatsapp_message(
    session: AsyncSession,
    *,
    handle: str,
    text: str,
    message_id: str,
    name: str = "",
    now: datetime | None = None,
) -> dict:
    """Process an inbound WhatsApp text from Morice, generate a response, and queue to outbox."""
    now = now or datetime.now(timezone.utc)
    owner_handle = get_owner_handle()

    # Digits-only comparison to be robust against JID variations (:14@s.whatsapp.net vs @s.whatsapp.net)
    h_digits = "".join(c for c in handle if c.isdigit())
    o_digits = "".join(c for c in (owner_handle or "") if c.isdigit())

    if not o_digits or h_digits != o_digits:
        logger.warning("Ignored WhatsApp message from non-owner: %s (expected %s)", handle, owner_handle)
        return {"status": "ignored", "reason": "not_owner"}

    # Idempotency check: has this message_id already been handled?
    existing = (
        await session.execute(
            select(AuditEvent).where(AuditEvent.action_request_id == f"cmd_{message_id}")
        )
    ).scalars().first()

    if existing is not None:
        return {"status": "duplicate", "message_id": message_id}

    clean_text = text.strip()
    if not clean_text:
        return {"status": "ignored", "reason": "empty_text"}

    logger.info("Processing owner WhatsApp query (%s): %s", message_id, clean_text[:60])

    # Check if trading query vs general conversational query
    if _is_trading_query(clean_text):
        reply_text = await _generate_live_trading_brief(session, clean_text, now)
    else:
        reply_text = await _generate_conversational_reply(clean_text, session, now)

    # Queue response to Morice's WhatsApp
    outbound = await queue_trading_notification(
        session,
        reply_text,
        idempotency_key=f"reply_{message_id}",
        title="WhatsApp Query Reply",
    )

    # Record durable audit event
    session.add(
        AuditEvent(
            action_request_id=f"cmd_{message_id}",
            event="owner_whatsapp_command",
            detail=f"Query: {clean_text[:100]} | Outbound: {outbound.id if outbound else None}"[:500],
        )
    )
    await session.commit()

    return {
        "status": "queued",
        "outbound_id": outbound.id if outbound else None,
        "reply": reply_text,
    }
