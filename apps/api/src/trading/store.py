"""Recording readings durably, and the background loop that takes them.

The poller reads each registered status file every few seconds. It writes a
row only when something changed - the file's content, or ARIA's verdict on it
(a file that stops changing becomes STALE without its bytes changing). So the
table is a history of what happened, not a log of polling.

On a change of verdict it also emits an event on the bus, which is what puts
"gold_bot went stale" on the HUD and, later, into the incident engine.

After recording, it hands dead bots to `src.trading.recovery`, which may start
one under the owner's standing policy. Nothing here can stop or signal a bot.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.trading import registry as registry_module
from src.trading.ingest import Reading, Status, assess

logger = logging.getLogger(__name__)

DEFAULT_POLL_SECONDS = 5.0
_SECRET_KEY = re.compile(r"(pass(word)?|secret|token|api[_-]?key|credential|login|auth)", re.IGNORECASE)


def redact(value: Any) -> Any:
    """The bot's document with any credential-like key's value removed."""
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


async def latest(session: AsyncSession, bot_id: str):
    from src.models import TradingSnapshot

    return (
        await session.execute(
            select(TradingSnapshot)
            .where(TradingSnapshot.bot_id == bot_id)
            .order_by(TradingSnapshot.observed_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def record(session: AsyncSession, reading: Reading) -> bool:
    """Store `reading` if it differs from the last one stored. True if stored."""
    from src.models import TradingSnapshot

    previous = await latest(session, reading.bot_id)
    if previous is not None and previous.digest == reading.digest and previous.status == reading.status.value:
        return False

    snap = reading.snapshot
    session.add(
        TradingSnapshot(
            bot_id=reading.bot_id,
            experiment_id=snap.experiment_id if snap else None,
            status=reading.status.value,
            detail=reading.detail[:400],
            digest=reading.digest,
            source_time=snap.source_time_utc if snap else None,
            observed_at=reading.observed_at,
            equity_usd=str(snap.wallet.equity_usd) if snap and snap.wallet and snap.wallet.equity_usd is not None else None,
            counts_toward_total=reading.usable_for_totals,
            critical_problems=[p.code for p in snap.critical] if snap else [],
            snapshot=snap.to_json() if snap else None,
            raw=redact(reading.raw) if reading.raw is not None else None,
        )
    )
    await session.commit()

    if previous is None or previous.status != reading.status.value:
        _announce(reading, previous.status if previous else None)
    return True


def _announce(reading: Reading, before: str | None) -> None:
    from src.core.events import AriaEventType, emit_event

    good = reading.status in (Status.LIVE,)
    bad = reading.status in (Status.STALE, Status.INVALID, Status.UNREADABLE, Status.CLOCK_SKEW)
    emit_event(
        AriaEventType.TASK_COMPLETED if good else AriaEventType.ERROR if bad else AriaEventType.TASK_STARTED,
        source="TRADING",
        summary=f"{reading.bot_id}: {before or 'first reading'} -> {reading.status.value}. {reading.detail}"[:200],
        status="success" if good else "warning" if bad else "info",
        correlation_id=f"corr_trading_{reading.bot_id}",
        payload={"bot_id": reading.bot_id, "status": reading.status.value, "previous": before},
    )


async def poll_once(session: AsyncSession, now: datetime | None = None) -> dict[str, Reading]:
    """Read every registered bot once, store what changed, evaluate incidents and auto-recovery."""
    now = now or datetime.now(timezone.utc)
    reg = registry_module.load()
    readings: dict[str, Reading] = {}
    for bot_id, entry in reg.bots.items():
        reading = assess(entry, now)
        readings[bot_id] = reading
        try:
            await record(session, reading)
        except Exception:  # noqa: BLE001 - one bot's bad write must not stop the others
            await session.rollback()
            logger.exception("Could not record a reading for %s", bot_id)

    # 1. Evaluate durable incidents and alerts
    try:
        from src.trading.incidents import evaluate_all_incidents
        await evaluate_all_incidents(session, readings, now)
    except Exception:
        logger.exception("Error evaluating trading incidents")

    # 2. Check autonomous keep-alive / auto-recovery for dead bots (Step 6)
    from src.trading.recovery import attempt_auto_recovery
    for bot_id, reading in readings.items():
        if reading.status not in (Status.STALE, Status.STOPPED):
            continue
        try:
            await attempt_auto_recovery(session, reading, reg.bots[bot_id], now)
        except Exception:  # noqa: BLE001 - one bot's failure must not stop the others
            await session.rollback()
            logger.exception("Error in auto-recovery for %s", bot_id)

    # 3. Check and dispatch scheduled WhatsApp reports (06:00, 13:00, 18:00 EAT)
    try:
        from src.trading.reports import check_and_dispatch_scheduled_reports
        await check_and_dispatch_scheduled_reports(session, now)
    except Exception:
        logger.exception("Error in scheduled trading reports check")

    return readings



class Poller:
    def __init__(self, session_maker, interval: float = DEFAULT_POLL_SECONDS) -> None:
        self._maker = session_maker
        self._interval = interval
        self._task: asyncio.Task | None = None
        self.last_run_at: datetime | None = None
        self.last_error: str | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="trading-poller")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _loop(self) -> None:
        while True:
            try:
                async with self._maker() as session:
                    await poll_once(session)
                self.last_run_at = datetime.now(timezone.utc)
                self.last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep observing; report the failure
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                logger.exception("Trading poll failed")
            await asyncio.sleep(self._interval)


_poller: Poller | None = None


def start_poller(session_maker, interval: float = DEFAULT_POLL_SECONDS) -> Poller:
    global _poller
    _poller = Poller(session_maker, interval)
    _poller.start()
    return _poller


async def stop_poller() -> None:
    if _poller is not None:
        await _poller.stop()


def poller_status() -> dict:
    if _poller is None:
        return {"running": False, "last_run_at": None, "last_error": None}
    return {
        "running": _poller.running,
        "last_run_at": _poller.last_run_at.isoformat() if _poller.last_run_at else None,
        "last_error": _poller.last_error,
    }
