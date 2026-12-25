"""What ARIA says without being asked, to a PC where he has switched her voice on.

Only things he is waiting for: the outcome of work he gave her on this PC, and
a reminder at its time. Everything else waits until he asks.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.clock import as_utc
from src.models import ComputerTask, Device, Task

# Long enough to survive a short disconnection, short enough never to be stale.
TASK_WINDOW = timedelta(minutes=2)
REMINDER_WINDOW = timedelta(minutes=10)


async def pending(session: AsyncSession, device: Device) -> list[dict]:
    """Each item has a stable id. The PC says every id once."""
    now = datetime.now(timezone.utc)
    items = []
    tasks = (await session.execute(select(ComputerTask).where(
        ComputerTask.device_id == device.id, ComputerTask.updated_at >= now - TASK_WINDOW,
        ComputerTask.state.in_(("completed", "failed", "awaiting_approval", "awaiting_information")),
    ).order_by(ComputerTask.updated_at))).scalars().all()
    for task in tasks:
        text = {
            "completed": task.result or "That is done.",
            "failed": f"I could not finish that. {_short(task.state_reason)}",
            "awaiting_approval": f"I need your yes before the next step: {_short(task.state_reason)}. "
                                 "It is on the Computer page.",
            "awaiting_information": task.state_reason,
        }[task.state]
        items.append({"id": f"{task.id}:{task.state}:{as_utc(task.updated_at).isoformat()}", "text": text[:1200]})
    due = (await session.execute(select(Task).where(
        Task.status == "open", Task.kind == "reminder", Task.due_at <= now, Task.due_at >= now - REMINDER_WINDOW,
    ).order_by(Task.due_at))).scalars().all()
    items += [{"id": f"reminder:{t.id}", "text": f"Reminder: {t.title}"} for t in due]
    return items


def _short(reason: str) -> str:
    return (reason or "").strip().rstrip(".")[:200]
