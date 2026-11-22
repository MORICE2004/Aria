"""Durable, deterministic incident detection and state machine for ARIA trading supervisor.

State machine: OPEN -> ACKNOWLEDGED -> RECOVERING -> RESOLVED (or ESCALATED).
Deduplicates by (bot_id, cause) so continuous poll cycles do not spam alerts.
Delivers alerts to Morice's WhatsApp through the durable outbox.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import TradingIncident
from src.trading.contract import Severity
from src.trading.ingest import Reading, Status
from src.trading.outbox import queue_trading_notification

logger = logging.getLogger(__name__)

EAT_TZ = ZoneInfo("Africa/Nairobi")  # UTC+3


def to_eat_str(dt: datetime | None) -> str:
    """Format a UTC datetime as EAT string."""
    if dt is None:
        return "unknown"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")


def generate_incident_number(count: int, now: datetime) -> str:
    """Generate a readable incident identifier like INC-20261123-001."""
    eat_now = now.astimezone(EAT_TZ)
    date_str = eat_now.strftime("%Y%m%d")
    return f"INC-{date_str}-{count + 1:03d}"


def detect_bot_causes(reading: Reading) -> list[dict[str, Any]]:
    """Determine any active incident causes from a bot's reading."""
    causes: list[dict[str, Any]] = []
    bot_id = reading.bot_id
    snap = reading.snapshot

    # 1. Non-LIVE status faults
    if reading.status in (Status.STALE, Status.STOPPED, Status.NO_DATA, Status.INVALID, Status.CLOCK_SKEW, Status.UNREADABLE):
        severity = "critical" if reading.status in (Status.INVALID, Status.STOPPED) else "warning"
        causes.append({
            "cause": f"STATUS_{reading.status.value}",
            "severity": severity,
            "summary": f"{bot_id} entered {reading.status.value}: {reading.detail}",
            "detail": reading.detail,
        })

    # 2. Critical problems on snapshot
    if snap is not None:
        for prob in snap.critical:
            causes.append({
                "cause": f"CRITICAL_{prob.code}",
                "severity": "critical",
                "summary": f"{bot_id} critical problem: {prob.code}",
                "detail": prob.detail,
            })

        # 3. Drawdown or halt latches
        if snap.wallet and snap.wallet.halt_latches:
            for latch in snap.wallet.halt_latches:
                causes.append({
                    "cause": f"LATCH_{latch}",
                    "severity": "critical",
                    "summary": f"{bot_id} hit safety latch: {latch}",
                    "detail": f"Halt latch active on official wallet: {latch}",
                })

    return causes


def format_alert_message(incident: TradingIncident, reading: Reading, now: datetime) -> str:
    """Format an alert strictly adhering to Section 7 of the supervisor brief."""
    snap = reading.snapshot
    source_time = snap.source_time_utc if snap else reading.file_modified_at
    open_positions = snap.wallet.open_positions if snap and snap.wallet else "unknown"
    managed_str = (
        "New entries paused; open positions managed."
        if open_positions != 0 and open_positions != "unknown"
        else "No open positions at risk."
    )

    action_taken = incident.recovery_action or "ARIA logged fault; supervisor observing."
    owner_action = "Review bot terminal / supervisor logs if condition persists."
    if incident.severity == "critical":
        owner_action = "Inspect bot state immediately. Latches will NOT be cleared automatically."

    return (
        f"🚨 *[ARIA ALERT: {incident.incident_number}]*\n\n"
        f"• *Bot:* `{incident.bot_id}` ({incident.experiment_id or 'N/A'})\n"
        f"• *Time:* {to_eat_str(now)}\n"
        f"• *Problem:* {incident.summary}\n"
        f"• *Evidence Time:* {to_eat_str(source_time)}\n"
        f"• *Positions:* {managed_str} (open: {open_positions})\n"
        f"• *Action Taken:* {action_taken}\n"
        f"• *Owner Action:* {owner_action}\n"
        f"• *Incident ID:* `{incident.id[:8]}`"
    )


def format_recovery_message(incident: TradingIncident, reading: Reading, now: datetime) -> str:
    """Format a recovery resolution alert."""
    snap = reading.snapshot
    equity_str = f"${snap.wallet.equity_usd}" if snap and snap.wallet and snap.wallet.equity_usd is not None else "unknown"
    positions = snap.wallet.open_positions if snap and snap.wallet else 0

    return (
        f"✅ *[ARIA RECOVERY: {incident.incident_number}]*\n\n"
        f"• *Bot:* `{incident.bot_id}` has returned to **LIVE**\n"
        f"• *Resolved At:* {to_eat_str(now)}\n"
        f"• *Equity:* {equity_str}\n"
        f"• *Open Positions:* {positions}\n"
        f"• *Status:* All systems nominal. Cause `{incident.cause}` cleared."
    )


async def evaluate_bot_incidents(
    session: AsyncSession,
    reading: Reading,
    now: datetime,
) -> list[TradingIncident]:
    """Assess a reading, transition incident states, and dispatch alerts."""
    bot_id = reading.bot_id
    detected = detect_bot_causes(reading)
    active_causes = {d["cause"] for d in detected}

    # Fetch currently OPEN or RECOVERING incidents for this bot
    existing_incidents = (
        await session.execute(
            select(TradingIncident).where(
                TradingIncident.bot_id == bot_id,
                TradingIncident.status.in_(("OPEN", "ACKNOWLEDGED", "RECOVERING")),
            )
        )
    ).scalars().all()

    existing_by_cause = {inc.cause: inc for inc in existing_incidents}
    handled_incidents: list[TradingIncident] = []

    # Determine highest incident number today for numbering
    eat_now = now.astimezone(EAT_TZ)
    date_prefix = f"INC-{eat_now.strftime('%Y%m%d')}-%"
    stmt = (
        select(TradingIncident.incident_number)
        .where(TradingIncident.incident_number.like(date_prefix))
        .order_by(TradingIncident.incident_number.desc())
        .limit(1)
    )
    latest_num_str = (await session.execute(stmt)).scalar()
    if latest_num_str:
        try:
            count_today = int(latest_num_str.split("-")[-1])
        except Exception:
            count_today = 0
    else:
        count_today = 0

    # 1. Raise or escalate new causes
    for cause_info in detected:
        cause = cause_info["cause"]
        inc = existing_by_cause.get(cause)
        if inc is None:
            # Raise fresh incident
            inc_num = generate_incident_number(count_today, now)
            count_today += 1

            snap = reading.snapshot
            inc = TradingIncident(
                incident_number=inc_num,
                bot_id=bot_id,
                experiment_id=snap.experiment_id if snap else None,
                cause=cause,
                severity=cause_info["severity"],
                status="OPEN",
                summary=cause_info["summary"][:400],
                detail=cause_info["detail"],
                evidence={
                    "status": reading.status.value,
                    "detail": reading.detail,
                    "source_time": snap.source_time_utc.isoformat() if snap and snap.source_time_utc else None,
                    "critical_problems": [p.code for p in snap.critical] if snap else [],
                },
                opened_at=now,
            )
            session.add(inc)
            await session.commit()

            # Queue notification to WhatsApp outbox
            alert_text = format_alert_message(inc, reading, now)
            idempotency_key = f"alert_{inc.incident_number}_{inc.cause}"
            outbound = await queue_trading_notification(
                session,
                alert_text,
                idempotency_key=idempotency_key,
                title=f"Incident Alert: {inc.incident_number}",
            )
            if outbound:
                inc.notification_id = outbound.id
                await session.commit()

            logger.warning("Raised trading incident %s for %s (%s)", inc.incident_number, bot_id, cause)
            handled_incidents.append(inc)

    # 2. Check for resolution of resolved causes if bot is now LIVE
    if reading.status == Status.LIVE and (not reading.snapshot or not reading.snapshot.critical):
        for cause, inc in existing_by_cause.items():
            if cause not in active_causes:
                # Incident has resolved!
                inc.status = "RESOLVED"
                inc.resolved_at = now
                await session.commit()

                recovery_text = format_recovery_message(inc, reading, now)
                idempotency_key = f"resolve_{inc.incident_number}"
                await queue_trading_notification(
                    session,
                    recovery_text,
                    idempotency_key=idempotency_key,
                    title=f"Recovery Notice: {inc.incident_number}",
                )
                logger.info("Resolved trading incident %s for %s", inc.incident_number, bot_id)
                handled_incidents.append(inc)

    return handled_incidents


async def evaluate_all_incidents(
    session: AsyncSession,
    readings: dict[str, Reading],
    now: datetime | None = None,
) -> list[TradingIncident]:
    """Run incident assessment over all current bot readings."""
    now = now or datetime.now(timezone.utc)
    all_handled: list[TradingIncident] = []
    for reading in readings.values():
        handled = await evaluate_bot_incidents(session, reading, now)
        all_handled.extend(handled)
    return all_handled
