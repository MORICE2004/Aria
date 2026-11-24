"""Tests for ARIA WhatsApp two-way owner chat and command processing."""

from datetime import datetime, timezone
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy import select

from src.db import Base
from src.models import AuditEvent, Contact, OutboundMessage
from src.trading.contract import Wallet
from src.trading.ingest import Reading, Status
from src.trading.chat import process_owner_whatsapp_message, _is_trading_query

NOW = datetime(2026, 11, 24, 7, 0, tzinfo=timezone.utc)
OWNER_HANDLE = "491747005782@s.whatsapp.net"


async def _setup_session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    session = maker()
    owner = Contact(
        name="Morice (Owner)",
        handle=OWNER_HANDLE,
        channel="whatsapp",
        trust_level="high",
        autonomy_enabled=True,
        allowed_topics=["trading_report", "trading_alert", "trading_incident", "status_update"],
        relationship="self",
    )
    session.add(owner)
    await session.commit()
    return engine, session


@pytest.mark.asyncio
async def test_rejects_non_owner(monkeypatch):
    _, session = await _setup_session()
    monkeypatch.setattr("src.trading.chat.get_owner_handle", lambda: OWNER_HANDLE)

    res = await process_owner_whatsapp_message(
        session,
        handle="123456789@s.whatsapp.net",
        text="Status",
        message_id="msg_1",
        now=NOW,
    )
    assert res["status"] == "ignored"
    assert res["reason"] == "not_owner"


@pytest.mark.asyncio
async def test_deduplicates_repeated_message(monkeypatch):
    _, session = await _setup_session()
    monkeypatch.setattr("src.trading.chat.get_owner_handle", lambda: OWNER_HANDLE)

    res1 = await process_owner_whatsapp_message(
        session,
        handle=OWNER_HANDLE,
        text="how are the bots?",
        message_id="msg_dup_1",
        now=NOW,
    )
    assert res1["status"] == "queued"

    res2 = await process_owner_whatsapp_message(
        session,
        handle=OWNER_HANDLE,
        text="how are the bots?",
        message_id="msg_dup_1",
        now=NOW,
    )
    assert res2["status"] == "duplicate"


@pytest.mark.asyncio
async def test_handles_trading_status_query(monkeypatch):
    _, session = await _setup_session()
    monkeypatch.setattr("src.trading.chat.get_owner_handle", lambda: OWNER_HANDLE)

    res = await process_owner_whatsapp_message(
        session,
        handle=OWNER_HANDLE,
        text="nipe hali ya bots",
        message_id="msg_trade_1",
        now=NOW,
    )
    assert res["status"] == "queued"
    assert "ARIA STATUS BRIEF" in res["reply"] or "Combined Total" in res["reply"]

    # Verify OutboundMessage was created
    outbound = (await session.execute(select(OutboundMessage))).scalars().first()
    assert outbound is not None
    assert outbound.handle == OWNER_HANDLE
    assert outbound.status == "pending"


@pytest.mark.asyncio
async def test_handles_specific_bot_query(monkeypatch):
    _, session = await _setup_session()
    monkeypatch.setattr("src.trading.chat.get_owner_handle", lambda: OWNER_HANDLE)

    res = await process_owner_whatsapp_message(
        session,
        handle=OWNER_HANDLE,
        text="how is gold_bot doing?",
        message_id="msg_bot_1",
        now=NOW,
    )
    assert res["status"] == "queued"
    assert "GOLD_BOT STATUS" in res["reply"]
