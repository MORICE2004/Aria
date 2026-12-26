"""Restarting a dead bot under Morice's standing policy (Step 6 / Brief §13).

How a bot is started is NOT written here. It is read from the machine-local
registry, because it changes: the commands this file used to hold went on
pointing at last month's bot versions after the bots had moved, so a restart
would have started an obsolete copy. A bot with no enabled `recovery` entry is
reported when it dies and never started.

Rules, each enforced below:
1. Only a bot confirmed dead: STALE or STOPPED, and neither its own processes
   nor its window are there. "Could not tell" is not dead. A window whose bot
   has given up is reported, not restarted: the reason is written in it.
2. Never a latched bot (drawdown halt, EMERGENCY_STOP, integrity stop, 'latch
   yes', exit code 13).
3. At most 3 restarts per bot per hour, and none within 10 minutes of the last,
   counted from AuditEvent rows so an ARIA restart does not reset them.
4. Only the command the owner registered for that bot.
5. A lock file is never deleted. If one is present, ARIA alerts and stops,
   unless the owner set `leftover_lock_ok` and no running program holds it.
6. Every restart is audited before it runs, and reported to WhatsApp.
7. Never while ARIA is paused or stopped, and that is asked again right before
   the start, because listing processes can take a minute.
8. Never a bot the owner said to keep stopped.
9. Not in ARIA's first ten minutes. At sign-in the owner's own starter opens
   the bots one by one, and ARIA must not race it.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.clock import as_utc
from src.core.halt import may_act_alone
from src.models import AuditEvent
from src.trading import processes
from src.trading.ingest import Reading, Status
from src.trading.outbox import queue_trading_notification
from src.trading.processes import ProcessState
from src.trading.registry import BotEntry, RecoveryPlan

logger = logging.getLogger(__name__)

MAX_RESTARTS_PER_HOUR = 3
RESTART_WINDOW_SECONDS = 3600
# A started bot needs time to open its feed and write a status file. Without
# this wait, three restarts were fired 13 seconds apart on 24 November.
RESTART_GRACE_SECONDS = 600
STARTUP_GRACE_SECONDS = 600
_started = time.monotonic()


def emergency_stop_file(entry: BotEntry) -> Path | None:
    """Where GoldBot leaves its stop latch for the run ARIA is watching.

    Taken from the registered status path (<run>/exports/status.json), so it
    follows the bot to each new run.
    """
    if entry.bot_id != "gold_bot" or entry.status_path is None:
        return None
    return entry.status_path.parent.parent / "supervisor" / "EMERGENCY_STOP"


def lock_file(entry: BotEntry) -> Path | None:
    """The Copier's instance lock, in the data folder of the run being watched."""
    if entry.recovery is not None and entry.recovery.lock_path is not None:
        return entry.recovery.lock_path
    if entry.bot_id != "gold_copier" or entry.status_path is None:
        return None
    return entry.status_path.parent.parent.parent / "gold_copier.lock"


def lock_is_held(path: Path) -> bool:
    """Whether a running program holds this lock. Anything unclear counts as yes.

    The Copier locks the first byte, and Windows lets go of it when the process
    ends however it ends. The file itself is only looked at, never changed.
    """
    try:
        import msvcrt

        with path.open("rb+") as file:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    except FileNotFoundError:
        return False
    except (OSError, ImportError):
        return True
    return False


async def is_kept_stopped(session: AsyncSession, bot_id: str) -> bool:
    """Whether the owner said to leave this bot off. The latest word counts."""
    latest = (await session.execute(
        select(AuditEvent.event).where(
            AuditEvent.action_request_id == f"hold_{bot_id}",
            AuditEvent.event.in_(("bot_kept_stopped", "bot_restart_allowed")),
        ).order_by(AuditEvent.created_at.desc()).limit(1)
    )).scalar()
    return latest == "bot_kept_stopped"


async def keep_stopped(session: AsyncSession, bot_id: str, on: bool) -> None:
    session.add(AuditEvent(
        action_request_id=f"hold_{bot_id}",
        event="bot_kept_stopped" if on else "bot_restart_allowed",
        detail=f"{bot_id}: " + ("ARIA must leave it stopped" if on else "ARIA may restart it if it dies"),
    ))
    await session.commit()


def _death(reading: Reading, now: datetime) -> str:
    """Names one death, so each is reported once however long it lasts."""
    last = (reading.snapshot.source_time_utc if reading.snapshot else None) or reading.file_modified_at
    return (last or now).strftime("%Y%m%d_%H%M%S" if last else "%Y%m%d_%H")


def is_bot_latched(reading: Reading, entry: BotEntry) -> tuple[bool, str]:
    """Whether the bot stopped for a reason only a person may clear."""
    snap = reading.snapshot
    detail_lower = (reading.detail or "").lower()

    if "latch yes" in detail_lower or "latch: yes" in detail_lower:
        return True, f"Status detail indicates latch: {reading.detail}"

    if "integrity stop" in detail_lower or "integrity_stop" in detail_lower or "exit code 13" in detail_lower:
        return True, f"Status detail indicates integrity stop: {reading.detail}"

    if snap is not None:
        if snap.wallet and snap.wallet.halt_latches:
            return True, f"Wallet halt latches active: {', '.join(snap.wallet.halt_latches)}"

        if snap.block_reason and any(w in snap.block_reason.lower() for w in ("halt", "latch", "emergency", "stop", "drawdown", "integrity")):
            return True, f"Block reason indicates latch: {snap.block_reason}"

        state = str(getattr(snap, "process_state", None) or "").upper()
        if any(w in state for w in ("SAFETY", "HALT", "LATCH", "EMERGENCY", "INTEGRITY")):
            return True, f"Process state indicates latch: {state}"

    stop_file = emergency_stop_file(entry)
    if stop_file is not None and stop_file.exists():
        return True, f"EMERGENCY_STOP file detected at {stop_file}"

    return False, ""


async def can_restart(session: AsyncSession, bot_id: str, now: datetime) -> tuple[bool, int, str]:
    """Check rate limits from durable AuditEvent rows: max 3 restarts per bot per 60 minutes."""
    cutoff = now - timedelta(seconds=RESTART_WINDOW_SECONDS)
    count = (await session.execute(
        select(func.count(AuditEvent.id)).where(
            AuditEvent.event == "auto_recovery_restart",
            AuditEvent.created_at >= cutoff,
            AuditEvent.action_request_id.like(f"recovery_{bot_id}_%"),
        )
    )).scalar() or 0

    if count >= MAX_RESTARTS_PER_HOUR:
        return False, count, f"Rate limit exceeded: {count} restarts in the last hour (max {MAX_RESTARTS_PER_HOUR})"
    return True, count, f"{count} restarts in past hour"


async def _last_restart(session: AsyncSession, bot_id: str) -> datetime | None:
    latest = (await session.execute(
        select(func.max(AuditEvent.created_at)).where(
            AuditEvent.event == "auto_recovery_restart",
            AuditEvent.action_request_id.like(f"recovery_{bot_id}_%"),
        )
    )).scalar()
    return as_utc(latest) if latest else None


def _launch(plan: RecoveryPlan) -> None:
    subprocess.Popen(
        list(plan.command),
        cwd=str(plan.cwd) if plan.cwd else None,
        # Its own window, as when the owner starts it: visible, and it does not
        # close with ARIA.
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )


async def attempt_auto_recovery(
    session: AsyncSession,
    reading: Reading,
    entry: BotEntry,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Restart one dead bot if every rule allows it. Returns (restarted, why)."""
    now = now or datetime.now(timezone.utc)
    bot_id = reading.bot_id

    if reading.status not in (Status.STALE, Status.STOPPED):
        return False, f"Bot is {reading.status.value}, not dead"

    # Checked before anything that costs time: a bot ARIA may not start needs
    # no process query. Its death is already reported by the incident engine.
    plan = entry.recovery
    if plan is None:
        return False, f"No recovery command registered for {bot_id}"
    if not plan.enabled:
        return False, f"Automatic restart is switched off for {bot_id}"

    if not await may_act_alone(session):
        return False, "ARIA is stopped or paused"
    if await is_kept_stopped(session, bot_id):
        return False, f"You asked ARIA to keep {bot_id} stopped"
    if time.monotonic() - _started < STARTUP_GRACE_SECONDS:
        return False, "ARIA has only just started"

    latched, latch_reason = is_bot_latched(reading, entry)
    if latched:
        return False, f"LATCHED: {latch_reason}"

    last = await _last_restart(session, bot_id)
    if last is not None and now - last < timedelta(seconds=RESTART_GRACE_SECONDS):
        return False, "Restarted recently; giving it time to report"

    state = await processes.state_of(
        plan.process_patterns + plan.bot_patterns, ignore_hidden_shells=bool(plan.bot_patterns))
    if state is ProcessState.ALIVE:
        if not plan.bot_patterns or await processes.state_of(
                plan.bot_patterns, ignore_hidden_shells=True) is not ProcessState.DEAD:
            return False, "Bot process is still executing"
        # The start files try again themselves for a few minutes.
        if reading.source_age_s is not None and reading.source_age_s < RESTART_GRACE_SECONDS:
            return False, "The bot has stopped; its window may be starting it again"
        await queue_trading_notification(
            session,
            f"🛑 *[ARIA: {bot_id} HAS STOPPED]*\n\n"
            f"• *Problem:* `{bot_id}` is not running, but its window is still open.\n"
            f"• *Safety Action:* Not restarted. It gave up or was stopped, and its window says why.\n"
            f"• *Owner Action:* Read the window. To start it again, close it and open its Start file.",
            idempotency_key=f"window_only_{bot_id}_{_death(reading, now)}",
            title=f"Stopped with its window open: {bot_id}",
        )
        return False, "The bot has stopped but its window is still open"
    if state is ProcessState.UNKNOWN:
        await queue_trading_notification(
            session,
            f"⚠️ *[ARIA CANNOT CHECK: {bot_id}]*\n\n"
            f"• *Problem:* `{bot_id}` is {reading.status.value} and ARIA could not list this PC's processes.\n"
            f"• *Safety Action:* Not restarted, in case it is still running.\n"
            f"• *Owner Action:* Look at the bot's window.",
            idempotency_key=f"process_unknown_{bot_id}_{now.strftime('%Y%m%d_%H')}",
            title=f"Process check failed: {bot_id}",
        )
        return False, "Could not tell whether the bot process is running"

    allowed, count, rate_reason = await can_restart(session, bot_id, now)
    if not allowed:
        await queue_trading_notification(
            session,
            f"🚨 *[ARIA RECOVERY HALTED]*\n\n"
            f"• *Bot:* `{bot_id}` has died but exceeded restart limit: {rate_reason}.\n"
            f"• *Action:* ARIA stopped automatic restarts to prevent crash-looping.\n"
            f"• *Owner Action:* Manual inspection required.",
            idempotency_key=f"ratelimit_{bot_id}_{now.strftime('%Y%m%d_%H')}",
            title=f"Restart Limit Reached: {bot_id}",
        )
        return False, rate_reason

    lock = lock_file(entry)
    if lock is not None and lock.exists() and not (plan.leftover_lock_ok and not lock_is_held(lock)):
        logger.warning("Refusing to restart %s because lock file exists at %s", bot_id, lock)
        await queue_trading_notification(
            session,
            f"⚠️ *[ARIA RECOVERY BLOCKED: {bot_id}]*\n\n"
            f"• *Bot:* `{bot_id}` process is dead, but instance lock file exists at:\n"
            f"  `{lock}`\n"
            f"• *Safety Action:* ARIA will NOT delete the lock or restart the bot, preventing duplicate instances.\n"
            f"• *Owner Action:* Inspect the bot, or let its own supervisor resolve the stale lock.",
            idempotency_key=f"lock_blocked_{bot_id}_{_death(reading, now)}",
            title=f"Recovery Blocked (Lock Exists): {bot_id}",
        )
        return False, f"Lock file exists at {lock}"

    if not Path(plan.command[0]).exists():
        return False, f"Registered command is missing: {plan.command[0]}"

    if not await may_act_alone(session) or await is_kept_stopped(session, bot_id):
        return False, "Stopped while ARIA was checking"

    # Recorded BEFORE it runs. If ARIA dies in between, the limit counts one
    # restart too many instead of losing one.
    audit_id = f"recovery_{bot_id}_{int(now.timestamp())}"
    launcher = Path(plan.command[0]).name
    session.add(AuditEvent(
        action_request_id=audit_id,
        event="auto_recovery_restart",
        detail=f"ARIA restarting dead bot {bot_id} under Morice's standing policy. Command: {launcher}"[:500],
        created_at=now,
    ))
    await session.commit()

    try:
        await asyncio.to_thread(_launch, plan)
    except OSError as exc:
        logger.exception("Failed to restart %s", bot_id)
        session.add(AuditEvent(
            action_request_id=audit_id,
            event="auto_recovery_failed",
            detail=f"{bot_id}: {exc}"[:500],
        ))
        await session.commit()
        return False, f"Failed to restart {bot_id}: {exc}"
    processes.reset()

    await queue_trading_notification(
        session,
        f"🔄 *[ARIA AUTO-RECOVERY]*\n\n"
        f"• *Bot:* `{bot_id}` was {reading.status.value} with no running process, so ARIA started it.\n"
        f"• *Started with:* `{launcher}`\n"
        f"• *Closed it on purpose?* Close it again and press Keep stopped on the Trading page.\n"
        f"• *Policy:* Standing owner policy (§13). Attempt #{count + 1}/{MAX_RESTARTS_PER_HOUR} this hour.\n"
        f"• *Time:* {now.astimezone(timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S EAT')}",
        idempotency_key=f"restart_{bot_id}_{int(now.timestamp())}",
        title=f"Bot Restarted: {bot_id}",
    )
    return True, "Restarted successfully"
