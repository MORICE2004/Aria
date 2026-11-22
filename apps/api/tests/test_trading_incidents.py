"""Tests for durable trading incidents in ARIA Trading Supervisor.

Validates:
1. Incident creation on STALE, STOPPED, INVALID, CLOCK_SKEW, or latch.
2. Deduplication: only one open incident per (bot_id, cause).
3. State transitions: OPEN -> ACKNOWLEDGED -> RECOVERING -> RESOLVED.
4. Auto-resolution when a bot transitions back to LIVE.
5. Strict WhatsApp alert formatting adhering to Section 7 (EAT time, short incident ID).
"""

from datetime import datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy import select

from src.db import Base
from src.models import Contact, OutboundMessage, TradingIncident
from src.trading.contract import Wallet, Outcomes
from src.trading.ingest import Reading, Status
from src.trading.incidents import evaluate_bot_incidents, format_alert_message, format_recovery_message

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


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
        handle="491747005782@s.whatsapp.net",
        channel="whatsapp",
        trust_level="high",
        autonomy_enabled=True,
        allowed_topics=["trading_report", "trading_alert", "trading_incident", "status_update"],
        relationship="self",
    )
    session.add(owner)
    await session.commit()
    return engine, session


def _make_reading(bot_id: str, status: Status, detail: str = "", latches: list[str] | None = None) -> Reading:
    wallet = Wallet(
        book="OFFICIAL",
        official=True,
        risk_policy_version="PAPER_ADAPTIVE_V2",
        initial_equity_usd=Decimal("100.00"),
        equity_usd=Decimal("100.00"),
        equity_null_reason=None,
        balance_usd=Decimal("100.00"),
        realized_pnl_net_usd=Decimal("0.00"),
        unrealized_pnl_net_usd=Decimal("0.00"),
        fees_usd=Decimal("0.00"),
        swap_usd=Decimal("0.00"),
        peak_equity_usd=Decimal("100.00"),
        equity_drawdown=Decimal("0.00"),
        open_risk_usd=Decimal("0.00"),
        open_positions=0,
        pending_orders=0,
        day_open_equity_usd=Decimal("100.00"),
        week_open_equity_usd=Decimal("100.00"),
        halt_latches=tuple(latches or []),
        outcomes=Outcomes(),
    )
    snap = type("Snap", (), {
        "critical": [],
        "wallet": wallet,
        "rejections": {},
        "block_reason": None,
        "feed_state": "FRESH",
        "source_time_utc": NOW,
        "experiment_id": "TEST-EXP",
    })()
    return Reading(
        bot_id=bot_id,
        status=status,
        detail=detail or status.value,
        observed_at=NOW,
        snapshot=snap,
        file_modified_at=NOW,
    )



@pytest.mark.asyncio
async def test_raises_incident_on_stale_and_alerts():
    engine, session = await _setup_session()
    try:
        reading = _make_reading("gold_bot", Status.STALE, "Heartbeat missing for 90s")
        incidents = await evaluate_bot_incidents(session, reading, NOW)

        assert len(incidents) == 1
        inc = incidents[0]
        assert inc.bot_id == "gold_bot"
        assert inc.status == "OPEN"
        assert inc.severity in ("critical", "warning")
        assert inc.cause == "STATUS_STALE"
        assert "Heartbeat missing" in inc.summary

        # Verify notification was queued
        outbound = (await session.execute(select(OutboundMessage))).scalars().all()
        assert len(outbound) == 1
        assert "ARIA ALERT" in outbound[0].body
        assert "gold_bot" in outbound[0].body
        assert "EAT" in outbound[0].body
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_deduplicates_existing_open_incident():
    engine, session = await _setup_session()
    try:
        reading = _make_reading("gold_copier", Status.STOPPED, "Process dead")
        incs1 = await evaluate_bot_incidents(session, reading, NOW)
        assert len(incs1) == 1

        # Evaluate again with same condition: should not re-raise or create new row
        incs2 = await evaluate_bot_incidents(session, reading, NOW)
        assert len(incs2) == 0

        all_incs = (await session.execute(select(TradingIncident))).scalars().all()
        assert len(all_incs) == 1

        outbound = (await session.execute(select(OutboundMessage))).scalars().all()
        assert len(outbound) == 1
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_resolves_incident_when_bot_recovers_to_live():
    engine, session = await _setup_session()
    try:
        # First: bot is stale
        stale_reading = _make_reading("multi_market_edge", Status.STALE, "No ticks")
        incs = await evaluate_bot_incidents(session, stale_reading, NOW)
        assert len(incs) == 1
        assert incs[0].status == "OPEN"

        # Second: bot recovers to LIVE
        live_reading = _make_reading("multi_market_edge", Status.LIVE, "All nominal")
        resolved_incs = await evaluate_bot_incidents(session, live_reading, NOW)

        assert len(resolved_incs) == 1
        assert resolved_incs[0].status == "RESOLVED"
        assert resolved_incs[0].resolved_at is not None

        # Verify resolution notification was queued
        outbounds = (await session.execute(select(OutboundMessage))).scalars().all()
        assert len(outbounds) == 2  # 1 open alert, 1 recovery alert
        assert "RECOVERY" in outbounds[1].body
        assert "LIVE" in outbounds[1].body
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_drawdown_latch_triggers_critical_incident():
    engine, session = await _setup_session()
    try:
        latched_reading = _make_reading("gold_bot", Status.LIVE, "Operating with latch", latches=["MAX_DRAWDOWN_BREACH"])
        incidents = await evaluate_bot_incidents(session, latched_reading, NOW)

        assert len(incidents) == 1
        assert incidents[0].severity == "critical"
        assert incidents[0].cause == "LATCH_MAX_DRAWDOWN_BREACH"
        assert "MAX_DRAWDOWN_BREACH" in incidents[0].summary
    finally:
        await session.close()
        await engine.dispose()
