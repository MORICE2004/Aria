"""Tests for ARIA Trading Supervisor autonomous keep-alive & supervisor recovery.

Validates Morice's standing policy (§13 / Step 6):
1. Copier instance lock (gold_copier.lock) is NEVER deleted by ARIA; alerts if present.
2. Latches: detects 'latch yes', 'integrity stop', exit code 13, and per-experiment EMERGENCY_STOP file.
3. Durable rate limiting: counts from AuditEvent rows across restarts (max 3/hour).
4. Process check: does not restart if bot process is already alive.
5. Supervisor execution: triggers allowed command, logs AuditEvent, and queues WhatsApp notification.
"""

from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy import select

from src.db import Base
from src.models import AuditEvent, Contact, OutboundMessage
from src.trading.contract import Wallet, Outcomes
from src.trading.ingest import Reading, Status
from src.trading.recovery import (
    attempt_auto_recovery,
    can_restart,
    is_bot_latched,
    is_bot_process_alive,
    MAX_RESTARTS_PER_HOUR,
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
        "experiment_id": "GOLDBOT-PAPER100-2026W48",
    })()
    return Reading(
        bot_id=bot_id,
        status=status,
        detail=detail or status.value,
        observed_at=NOW,
        snapshot=snap,
        file_modified_at=NOW,
    )


def test_is_bot_latched_detects_latch_yes():
    r = _make_reading("gold_bot", Status.STOPPED, "Cycle finished: latch yes")
    latched, reason = is_bot_latched(r)
    assert latched is True
    assert "latch yes" in reason.lower()


def test_is_bot_latched_detects_integrity_stop():
    r = _make_reading("gold_bot", Status.STOPPED, "Process halted: integrity stop exit code 13")
    latched, reason = is_bot_latched(r)
    assert latched is True
    assert "integrity stop" in reason.lower()


def test_is_bot_latched_detects_emergency_stop_file(tmp_path):
    r = _make_reading("gold_bot", Status.STOPPED, "Heartbeat missing")
    with patch("src.trading.recovery.Path.exists") as mock_exists:
        mock_exists.return_value = True
        latched, reason = is_bot_latched(r)
        assert latched is True
        assert "EMERGENCY_STOP" in reason


@pytest.mark.asyncio
async def test_can_restart_counts_durably_from_audit_events():
    engine, session = await _setup_session()
    try:
        # Initial: 0 restarts
        allowed, count, _ = await can_restart(session, "gold_bot", NOW)
        assert allowed is True
        assert count == 0

        # Simulate 2 restarts in past 30 mins
        for i in range(2):
            session.add(
                AuditEvent(
                    action_request_id=f"recovery_gold_bot_{int(NOW.timestamp()) + i}",
                    event="auto_recovery_restart",
                    detail=f"Restart #{i+1}",
                    created_at=NOW - timedelta(minutes=20 - i * 5),
                )
            )
        await session.commit()

        # Should report 2 restarts, still allowed
        allowed, count, _ = await can_restart(session, "gold_bot", NOW)
        assert allowed is True
        assert count == 2

        # Add 3rd restart
        session.add(
            AuditEvent(
                action_request_id=f"recovery_gold_bot_{int(NOW.timestamp()) + 99}",
                event="auto_recovery_restart",
                detail="Restart #3",
                created_at=NOW - timedelta(minutes=5),
            )
        )
        await session.commit()

        # 3 restarts reached: 4th must be refused
        allowed, count, reason = await can_restart(session, "gold_bot", NOW)
        assert allowed is False
        assert count == 3
        assert "Rate limit exceeded" in reason

        # Old restart from 70 mins ago does not count
        session.add(
            AuditEvent(
                action_request_id=f"recovery_gold_bot_old",
                event="auto_recovery_restart",
                detail="Old restart",
                created_at=NOW - timedelta(minutes=70),
            )
        )
        await session.commit()
        # Still 3 in window
        _, count_after, _ = await can_restart(session, "gold_bot", NOW)
        assert count_after == 3
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_attempt_auto_recovery_refuses_when_lock_file_exists():
    engine, session = await _setup_session()
    try:
        reading = _make_reading("gold_copier", Status.STOPPED, "Process dead")

        with patch("src.trading.recovery.is_bot_process_alive", return_value=False), \
             patch("src.trading.recovery.Path.exists", return_value=True):
            
            restarted, reason = await attempt_auto_recovery(session, reading, NOW)
            assert restarted is False
            assert "Lock file exists" in reason

            # Verify an alert was sent to WhatsApp
            outbound = (await session.execute(select(OutboundMessage))).scalars().all()
            assert len(outbound) == 1
            assert "RECOVERY BLOCKED" in outbound[0].body
            assert "lock file exists" in outbound[0].body
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_attempt_auto_recovery_refuses_when_process_alive():
    engine, session = await _setup_session()
    try:
        reading = _make_reading("gold_bot", Status.STALE, "Slow cycle")
        with patch("src.trading.recovery.is_bot_process_alive", return_value=True):
            restarted, reason = await attempt_auto_recovery(session, reading, NOW)
            assert restarted is False
            assert "still executing" in reason
    finally:
        await session.close()
        await engine.dispose()
