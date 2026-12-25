"""Trading supervisor endpoints.

Everything here reports, except one switch: "keep stopped", which tells ARIA
not to restart a bot. There is no endpoint that starts, stops, pauses or
flattens a bot, and none that touches a broker or exchange.
Those controls, when they come, go through the Action Gateway as typed
actions with their own authorisation.

`/trading/overview` reads the status files now, rather than serving the last
stored row, so its freshness verdict is as of this request. The stored
history (`/trading/bots/{id}/history`) is what survives a restart.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.when import local_zone
from src.db import get_session
from src.models import TradingSnapshot
from src.trading import registry as registry_module
from src.trading.contract import BOT_IDS, _jsonable
from src.trading.ingest import Reading, assess
from src.trading.performance import combined, wallet_result
from src.trading.recovery import is_kept_stopped, keep_stopped
from src.trading.store import poller_status

router = APIRouter(prefix="/trading", tags=["trading"])


def _bot_view(reading: Reading) -> dict:
    snap = reading.snapshot
    return _jsonable({
        "bot_id": reading.bot_id,
        "status": reading.status.value,
        "detail": reading.detail,
        "observed_at": reading.observed_at,
        "source_time": snap.source_time_utc if snap else None,
        "source_age_s": round(reading.source_age_s, 1) if reading.source_age_s is not None else None,
        "counts_toward_total": reading.usable_for_totals,
        "experiment_id": snap.experiment_id if snap else None,
        "mode": snap.mode if snap else None,
        "execution_kind": snap.execution_kind if snap else None,
        "market_data_kind": snap.market_data_kind if snap else None,
        "qualification_status": snap.qualification_status if snap else None,
        "process_state": snap.process_state if snap else None,
        "block_reason": snap.block_reason if snap else None,
        "warmup_state": snap.warmup_state if snap else None,
        "feeds": [
            {"name": f.name, "state": f.state, "last_quote_utc": f.last_quote_utc, "quote_age_s": f.quote_age_s}
            for f in (snap.feeds if snap else ())
        ],
        "official": wallet_result(snap.wallet).__dict__ if snap and snap.wallet else None,
        "reference": wallet_result(snap.reference).__dict__ if snap and snap.reference else None,
        "rejections": snap.rejections if snap else {},
        "problems": [
            {"code": p.code, "severity": p.severity.value, "detail": p.detail}
            for p in (snap.problems if snap else ())
        ],
        "hashes": {
            "commit": snap.commit, "code": snap.code_hash, "config": snap.config_hash,
            "strategy": snap.strategy_hash, "policy": snap.policy_hash, "segment": snap.run_segment_id,
        } if snap else None,
    })


@router.get("/overview")
async def overview(session: AsyncSession = Depends(get_session)):
    """Every registered bot's status now, and the honest combined total."""
    now = datetime.now(timezone.utc)
    reg = registry_module.load()
    readings = {bot_id: assess(entry, now) for bot_id, entry in reg.bots.items()}
    total = combined(readings, BOT_IDS)
    restarts = {
        bot_id: {
            "enabled": bool(entry.recovery and entry.recovery.enabled),
            "kept_stopped": await is_kept_stopped(session, bot_id),
        }
        for bot_id, entry in reg.bots.items()
    }
    return _jsonable({
        "as_of": now,
        "as_of_local": now.astimezone(local_zone()).strftime("%Y-%m-%d %H:%M EAT"),
        "registry": {
            "configured": reg.configured,
            "source": str(reg.source) if reg.source else None,
            "problems": list(reg.problems),
            "registered": sorted(reg.bots),
            "unregistered": [b for b in BOT_IDS if b not in reg.bots],
        },
        "poller": poller_status(),
        "bots": [{**_bot_view(readings[b]), "restart": restarts[b]} for b in BOT_IDS if b in readings],
        "combined": {
            **total.__dict__,
            "note": (
                "Official USD 100 wallets only; fixed-0.5% reference books are excluded. "
                "Return is total change / 300."
            ),
        },
        "execution": "PAPER / SIMULATED. ARIA observes; it cannot place, change or cancel any order.",
    })


class KeepStoppedIn(BaseModel):
    on: bool


@router.post("/bots/{bot_id}/keep-stopped")
async def set_keep_stopped(bot_id: str, body: KeepStoppedIn, session: AsyncSession = Depends(get_session)):
    """Whether ARIA must leave this bot off. Does not touch the bot itself."""
    if bot_id not in BOT_IDS:
        raise HTTPException(404, f"unknown bot {bot_id!r}")
    await keep_stopped(session, bot_id, body.on)
    return {"bot_id": bot_id, "kept_stopped": body.on}


@router.get("/bots/{bot_id}")
async def bot_detail(bot_id: str):
    reg = registry_module.load()
    entry = reg.bots.get(bot_id)
    if entry is None:
        raise HTTPException(404, f"{bot_id!r} is not in the trading registry")
    return _bot_view(assess(entry, datetime.now(timezone.utc)))


@router.get("/bots/{bot_id}/history")
async def bot_history(
    bot_id: str,
    limit: int = Query(default=200, ge=1, le=2000),
    session: AsyncSession = Depends(get_session),
):
    """Stored readings, newest first - what survives an ARIA restart."""
    if bot_id not in BOT_IDS:
        raise HTTPException(404, f"unknown bot {bot_id!r}")
    rows = (
        await session.execute(
            select(TradingSnapshot)
            .where(TradingSnapshot.bot_id == bot_id)
            .order_by(TradingSnapshot.observed_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [
        {
            "observed_at": r.observed_at.isoformat(),
            "source_time": r.source_time.isoformat() if r.source_time else None,
            "status": r.status,
            "detail": r.detail,
            "experiment_id": r.experiment_id,
            "equity_usd": r.equity_usd,
            "counts_toward_total": r.counts_toward_total,
            "critical_problems": r.critical_problems,
        }
        for r in rows
    ]


@router.get("/incidents")
async def list_incidents(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    """List durable trading incidents and recovery actions."""
    from src.models import TradingIncident
    stmt = select(TradingIncident).order_by(TradingIncident.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(TradingIncident.status == status.upper())
    incidents = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": inc.id,
            "incident_number": inc.incident_number,
            "bot_id": inc.bot_id,
            "experiment_id": inc.experiment_id,
            "cause": inc.cause,
            "severity": inc.severity,
            "status": inc.status,
            "summary": inc.summary,
            "detail": inc.detail,
            "recovery_action": inc.recovery_action,
            "opened_at": inc.opened_at.isoformat() if inc.opened_at else None,
            "acknowledged_at": inc.acknowledged_at.isoformat() if inc.acknowledged_at else None,
            "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
            "created_at": inc.created_at.isoformat() if inc.created_at else None,
        }
        for inc in incidents
    ]


@router.post("/reports/dispatch")
async def dispatch_report(
    title: str = "On-Demand Report",
    session: AsyncSession = Depends(get_session),
):
    """Trigger an immediate report dispatch to Morice's WhatsApp."""
    from src.trading.reports import generate_and_dispatch_report
    text, outbound_id = await generate_and_dispatch_report(session, title=title)
    return {
        "status": "queued" if outbound_id else "failed",
        "outbound_id": outbound_id,
        "report_preview": text,
    }


@router.get("/audit")
async def list_trading_audit(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    """List recent trading supervisor audit and recovery events."""
    from src.models import AuditEvent
    stmt = (
        select(AuditEvent)
        .where(
            (AuditEvent.event.like("%auto_recovery%")) | (AuditEvent.event.like("%trading%"))
        )
        .order_by(AuditEvent.timestamp.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "event": r.event,
            "action_request_id": r.action_request_id,
            "detail": r.detail,
            "timestamp": r.timestamp.isoformat() if r.timestamp else None,
        }
        for r in rows
    ]


