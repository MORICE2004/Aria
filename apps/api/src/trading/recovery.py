"""Autonomous keep-alive and supervisor restart coordinator for ARIA Trading Supervisor.

Implements Morice's standing policy for autonomous recovery (Step 6 / Brief §13).
Safety Invariants:
1. Only restarts a bot when process is confirmed dead (STALE/STOPPED and no process).
2. Never restarts a latched bot (drawdown halt, EMERGENCY_STOP, integrity stop, 'latch yes', exit code 13).
3. Max 3 restarts per bot per 60 minutes, tracked durably via AuditEvent.
4. Uses ONLY the bot's own registered supervisor command.
5. NEVER touches MT5 windows, logins, wallet resets, configs, or Binance.
6. Copier instance lock (gold_copier.lock) is NEVER deleted by ARIA; alerts if present.
7. Every recovery action is logged in AuditEvent and alerted to Morice's WhatsApp.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import AuditEvent
from src.trading.ingest import Reading, Status
from src.trading.outbox import queue_trading_notification

logger = logging.getLogger(__name__)

MAX_RESTARTS_PER_HOUR = 3
RESTART_WINDOW_SECONDS = 3600

# Supervisor command configurations
BOT_SUPERVISORS = {
    "gold_bot": {
        "type": "schtasks",
        "command": ["schtasks", "/Run", "/TN", "GoldBot Paper Supervisor"],
        "cwd": None,
    },
    "gold_copier": {
        "type": "process",
        "venv_python": Path(r"C:\Users\MORICE\Desktop\gold-copier-fix\.venv\Scripts\python.exe"),
        "command": ["-m", "gold_copier", "watchdog", "--require-experiment"],
        "cwd": Path(r"C:\Users\MORICE\Desktop\gold-copier-fix"),
        "lock_file": Path(r"C:\Users\MORICE\Desktop\MULTI MARKET BOT\commissioning\runtime\copier\gold_copier.lock"),
    },
    "multi_market_edge": {
        "type": "process",
        "venv_python": Path(r"C:\Users\MORICE\Desktop\MULTI MARKET BOT\edge-lab\.venv\Scripts\python.exe"),
        "command": [
            "-m", "edgelab.forward.paper_runtime", "supervise",
            "--config", r"C:\Users\MORICE\Desktop\MULTI MARKET BOT\commissioning\runtime\edge.local.json"
        ],
        "cwd": Path(r"C:\Users\MORICE\Desktop\MULTI MARKET BOT\edge-lab"),
        "env": {"PYTHONPATH": "src"},
    },
}


def is_bot_process_alive(bot_id: str) -> bool:
    """Check via tasklist/powershell if a process for this bot is currently executing.
    
    Matches real supervisor and child processes:
    - gold_bot: command line contains 'main.py paper' (supervise or run --child)
    - gold_copier: command line contains 'gold_copier'
    - multi_market_edge: command line contains 'edgelab'
    """
    try:
        if bot_id == "gold_bot":
            cmd = "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | Where-Object { $_.CommandLine -like '*main.py paper*' }"
        elif bot_id == "gold_copier":
            cmd = "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | Where-Object { $_.CommandLine -like '*gold_copier*' }"
        elif bot_id == "multi_market_edge":
            cmd = "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe'\" | Where-Object { $_.CommandLine -like '*edgelab*' }"
        else:
            return False

        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"({cmd}).Count"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        count_str = proc.stdout.strip()
        return count_str.isdigit() and int(count_str) > 0
    except Exception as exc:
        logger.warning("Error checking process for %s: %s", bot_id, exc)
        return True  # Fail-safe: assume alive if check fails so we don't duplicate


def is_bot_latched(reading: Reading) -> tuple[bool, str]:
    """Check if the bot is in a latched or halt state that MUST NOT be auto-restarted.
    
    Checks:
    1. Detail string or block reason indicating latch, integrity stop, or exit code 13.
    2. Wallet halt latches (e.g. drawdown breach).
    3. GoldBot experiment EMERGENCY_STOP latch file.
    """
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

    # Check for GoldBot EMERGENCY_STOP file per experiment
    if reading.bot_id == "gold_bot":
        exp_id = (snap.experiment_id if snap and snap.experiment_id else "GOLDBOT-PAPER100-2026W48")
        emergency_file = Path(r"D:\MORICE\goldbot-paper") / exp_id / "supervisor" / "EMERGENCY_STOP"
        if emergency_file.exists():
            return True, f"EMERGENCY_STOP file detected at {emergency_file}"

    return False, ""


async def can_restart(session: AsyncSession, bot_id: str, now: datetime) -> tuple[bool, int, str]:
    """Check rate limits from durable AuditEvent rows: max 3 restarts per bot per 60 minutes."""
    cutoff = now - timedelta(seconds=RESTART_WINDOW_SECONDS)
    stmt = (
        select(func.count(AuditEvent.id))
        .where(
            AuditEvent.event == "auto_recovery_restart",
            AuditEvent.created_at >= cutoff,
            AuditEvent.action_request_id.like(f"recovery_{bot_id}_%"),
        )
    )
    count = (await session.execute(stmt)).scalar() or 0

    if count >= MAX_RESTARTS_PER_HOUR:
        return False, count, f"Rate limit exceeded: {count} restarts in the last hour (max {MAX_RESTARTS_PER_HOUR})"
    return True, count, f"{count} restarts in past hour"


async def attempt_auto_recovery(
    session: AsyncSession,
    reading: Reading,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Evaluate and execute autonomous restart under Morice's standing policy."""
    now = now or datetime.now(timezone.utc)
    bot_id = reading.bot_id

    # Condition 1: Must be dead (STALE or STOPPED)
    if reading.status not in (Status.STALE, Status.STOPPED):
        return False, f"Bot is {reading.status.value}, not dead"

    # Condition 2: No active process running
    if is_bot_process_alive(bot_id):
        return False, "Bot process is still executing"

    # Condition 3: Latches strictly forbid auto-restart
    latched, latch_reason = is_bot_latched(reading)
    if latched:
        logger.warning("Refusing to restart latched bot %s: %s", bot_id, latch_reason)
        return False, f"LATCHED: {latch_reason}"

    # Condition 4: Rate limit check from durable AuditEvent
    allowed, count, rate_reason = await can_restart(session, bot_id, now)
    if not allowed:
        alert_msg = (
            f"🚨 *[ARIA RECOVERY HALTED]*\n\n"
            f"• *Bot:* `{bot_id}` has died but exceeded restart limit: {rate_reason}.\n"
            f"• *Action:* ARIA stopped automatic restarts to prevent crash-looping.\n"
            f"• *Owner Action:* Manual inspection required."
        )
        await queue_trading_notification(
            session,
            alert_msg,
            idempotency_key=f"ratelimit_{bot_id}_{now.strftime('%Y%m%d_%H')}",
            title=f"Restart Limit Reached: {bot_id}",
        )
        return False, rate_reason

    # Execute supervisor restart
    config = BOT_SUPERVISORS.get(bot_id)
    if not config:
        return False, f"No supervisor registered for {bot_id}"

    # Guard for Gold Copier lock file: NEVER delete it. If present, alert and refuse.
    lock_path = config.get("lock_file")
    if lock_path and lock_path.exists():
        logger.warning("Refusing to restart %s because lock file exists at %s", bot_id, lock_path)
        lock_msg = (
            f"⚠️ *[ARIA RECOVERY BLOCKED: {bot_id}]*\n\n"
            f"• *Bot:* `{bot_id}` process is dead, but instance lock file exists at:\n"
            f"  `{lock_path}`\n"
            f"• *Safety Action:* ARIA will NOT delete the lock or restart the bot, preventing duplicate instances.\n"
            f"• *Owner Action:* Inspect the copier process or let Copier's own supervisor resolve stale locks."
        )
        await queue_trading_notification(
            session,
            lock_msg,
            idempotency_key=f"lock_blocked_{bot_id}_{now.strftime('%Y%m%d_%H')}",
            title=f"Recovery Blocked (Lock Exists): {bot_id}",
        )
        return False, f"Lock file exists at {lock_path}"

    try:
        logger.info("Executing autonomous restart for %s via %s", bot_id, config["type"])
        if config["type"] == "schtasks":
            subprocess.run(config["command"], check=True, capture_output=True, timeout=10)
        elif config["type"] == "process":
            venv_py = config["venv_python"]
            if not venv_py.exists():
                return False, f"Python venv missing at {venv_py}"

            env = os.environ.copy()
            if config.get("env"):
                env.update(config["env"])

            subprocess.Popen(
                [str(venv_py)] + config["command"],
                cwd=str(config["cwd"]),
                env=env,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP") else 0,
            )

        # Audit and notify durably
        session.add(
            AuditEvent(
                action_request_id=f"recovery_{bot_id}_{int(now.timestamp())}",
                event="auto_recovery_restart",
                detail=f"ARIA restarted dead bot {bot_id} under Morice's standing policy. Command: {config['type']}",
                created_at=now,
            )
        )
        await session.commit()

        notify_text = (
            f"🔄 *[ARIA AUTO-RECOVERY]*\n\n"
            f"• *Bot:* `{bot_id}` was detected DEAD/STALE and has been autonomously restarted.\n"
            f"• *Supervisor:* `{config['type']}`\n"
            f"• *Policy:* Standing owner policy (§13). Attempt #{count + 1}/{MAX_RESTARTS_PER_HOUR} this hour.\n"
            f"• *Time:* {now.astimezone(timezone(timedelta(hours=3))).strftime('%Y-%m-%d %H:%M:%S EAT')}"
        )
        await queue_trading_notification(
            session,
            notify_text,
            idempotency_key=f"restart_{bot_id}_{int(now.timestamp())}",
            title=f"Bot Restarted: {bot_id}",
        )
        return True, "Restarted successfully"

    except Exception as exc:
        err_msg = f"Failed to restart {bot_id}: {exc}"
        logger.exception(err_msg)
        return False, err_msg
