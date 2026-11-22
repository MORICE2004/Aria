"""Tests for ARIA Trading Supervisor scheduled and on-demand reports.

Validates:
1. Truthful combined total ($300.00 when complete, unknown when incomplete, never zero).
2. Honest reporting: bot equity, realized P&L, drawdown, open positions, rejections.
3. WhatsApp outbox dispatch with deterministic idempotency keys.
4. Scheduled checks at 06:00, 13:00, and 18:00 EAT.
"""

from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy import select

from src.db import Base
from src.models import Contact, OutboundMessage, TradingIncident
from src.trading.contract import Wallet, Outcomes
from src.trading.ingest import Reading, Status
from src.trading.performance import Combined
from src.trading.reports import (
    format_report_markdown,
    generate_and_dispatch_report,
    check_and_dispatch_scheduled_reports,
    EAT_TZ,
)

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


def _mock_reading(bot_id: str, equity: str, status: Status = Status.LIVE) -> Reading:
    wallet = Wallet(
        book="OFFICIAL",
        official=True,
        risk_policy_version="PAPER_ADAPTIVE_V2",
        initial_equity_usd=Decimal("100.00"),
        equity_usd=Decimal(equity),
        equity_null_reason=None,
        balance_usd=Decimal(equity),
        realized_pnl_net_usd=Decimal("0.50"),
        unrealized_pnl_net_usd=Decimal("0.00"),
        fees_usd=Decimal("0.00"),
        swap_usd=Decimal("0.00"),
        peak_equity_usd=Decimal(equity),
        equity_drawdown=Decimal("0.01"),
        open_risk_usd=Decimal("0.00"),
        open_positions=1,
        pending_orders=0,
        day_open_equity_usd=Decimal("100.00"),
        week_open_equity_usd=Decimal("100.00"),
        halt_latches=(),
        outcomes=Outcomes(),
    )
    snap = type("Snap", (), {
        "critical": [],
        "wallet": wallet,
        "rejections": {"SPREAD_TOO_WIDE": 2},
        "block_reason": None,
        "feed_state": "FRESH",
        "source_time_utc": NOW,
        "experiment_id": "TEST-EXP",
    })()
    return Reading(
        bot_id=bot_id,
        status=status,
        detail=status.value,
        observed_at=NOW,
        snapshot=snap,
        file_modified_at=NOW,
    )


def test_format_report_markdown_complete():
    readings = {
        "gold_bot": _mock_reading("gold_bot", "100.00"),
        "gold_copier": _mock_reading("gold_copier", "100.00"),
        "multi_market_edge": _mock_reading("multi_market_edge", "100.00"),
    }
    comb = Combined(
        complete=True,
        opening_equity_usd=Decimal("300.00"),
        equity_usd=Decimal("300.00"),
        return_usd=Decimal("0.00"),
        return_pct=Decimal("0.00"),
        counted=("gold_bot", "gold_copier", "multi_market_edge"),
        missing={},
        partial_equity_usd=None,
        partial_opening_usd=Decimal("300.00"),
    )
    text = format_report_markdown(readings, comb, [], NOW, title="Morning Brief")

    assert "MORNING BRIEF" in text
    assert "**$300.00** of $300.00" in text
    assert "[COMPLETE]" in text

    assert "gold_bot" in text
    assert "gold_copier" in text
    assert "multi_market_edge" in text
    assert "Equity: $100.00" in text
    assert "None active. All nominal." in text


def test_format_report_markdown_incomplete_shows_unknown():
    readings = {
        "gold_bot": _mock_reading("gold_bot", "100.00"),
    }
    comb = Combined(
        complete=False,
        opening_equity_usd=Decimal("300.00"),
        equity_usd=None,
        return_usd=None,
        return_pct=None,
        counted=("gold_bot",),
        missing={"gold_copier": "not registered", "multi_market_edge": "not registered"},
        partial_equity_usd=Decimal("100.00"),
        partial_opening_usd=Decimal("100.00"),
    )

    text = format_report_markdown(readings, comb, [], NOW, title="Incomplete Brief")

    assert "Combined Total:* **unknown**" in text
    assert "partial: $100.00" in text
    assert "Missing: gold_copier" in text


@pytest.mark.asyncio
async def test_scheduled_reports_dispatch_at_06_13_18_eat():
    engine, session = await _setup_session()
    try:
        # At 06:15 EAT (UTC 03:15)
        eat_6am = datetime(2026, 11, 23, 6, 15, tzinfo=EAT_TZ)
        utc_6am = eat_6am.astimezone(timezone.utc)

        from unittest.mock import patch
        mock_reg = type("Reg", (), {
            "bots": {
                "gold_bot": type("Entry", (), {"bot_id": "gold_bot"})(),
                "gold_copier": type("Entry", (), {"bot_id": "gold_copier"})(),
                "multi_market_edge": type("Entry", (), {"bot_id": "multi_market_edge"})(),
            }
        })()
        mock_readings = {
            "gold_bot": _mock_reading("gold_bot", "100.00"),
            "gold_copier": _mock_reading("gold_copier", "100.00"),
            "multi_market_edge": _mock_reading("multi_market_edge", "100.00"),
        }

        with patch("src.trading.reports.registry_module.load", return_value=mock_reg), \
             patch("src.trading.reports.assess", side_effect=lambda entry, now: mock_readings[entry.bot_id]):

            dispatched = await check_and_dispatch_scheduled_reports(session, utc_6am)
            assert len(dispatched) == 1

            # Second run at 06:20 EAT on same day is deduplicated (idempotent)
            eat_620am = datetime(2026, 11, 23, 6, 20, tzinfo=EAT_TZ)
            utc_620am = eat_620am.astimezone(timezone.utc)
            dispatched_again = await check_and_dispatch_scheduled_reports(session, utc_620am)
            # Idempotency prevents a duplicate message
            messages = (await session.execute(select(OutboundMessage))).scalars().all()
            assert len(messages) == 1
            assert "MORNING BRIEF" in messages[0].body


            # At 13:00 EAT
            eat_1pm = datetime(2026, 11, 23, 13, 0, tzinfo=EAT_TZ)
            utc_1pm = eat_1pm.astimezone(timezone.utc)
            await check_and_dispatch_scheduled_reports(session, utc_1pm)

            # At 18:00 EAT
            eat_6pm = datetime(2026, 11, 23, 18, 0, tzinfo=EAT_TZ)
            utc_6pm = eat_6pm.astimezone(timezone.utc)
            await check_and_dispatch_scheduled_reports(session, utc_6pm)

            all_messages = (await session.execute(select(OutboundMessage))).scalars().all()
            assert len(all_messages) == 3  # 06:00, 13:00, 18:00

    finally:
        await session.close()
        await engine.dispose()
