"""The life of a computer task.

    ready -> executing -> verifying -> completed
                |  |  \\-> awaiting_approval | awaiting_information | paused
                \\--\\----> failed | cancelled

The companion drives: it asks "what next?", reporting its last result and what
it sees. Nothing is pushed to it, so a stopped or absent companion simply does
nothing. Every step it is given carries an id, and a result counts only for the
step that was handed out, so a repeated or late report cannot run a step twice.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.computer import planner, policy
from src.computer.actions import Observation, step_adapter
from src.computer.policy import Verdict
from src.core.clock import as_utc
from src.core.halt import is_halted
from src.llm.router import TaskClass
from src.models import AuditEvent, ComputerTask, Device, PairingCode

logger = logging.getLogger(__name__)

PAIRING_TTL = timedelta(minutes=5)
ONLINE_WITHIN = timedelta(seconds=15)
MAX_PLANNER_ERRORS = 3

FINISHED = ("completed", "failed", "cancelled")
WAITING = ("paused", "awaiting_approval", "awaiting_information")
ACTIVE = ("ready", "executing", "verifying", *WAITING)


class TaskError(Exception):
    """The request does not fit the task's current state."""


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(session: AsyncSession, task_id: str, event: str, detail: str = "") -> None:
    session.add(AuditEvent(action_request_id=task_id, event=event, detail=detail[:1000]))


# ---------- devices ----------

async def new_pairing_code(session: AsyncSession) -> tuple[str, datetime]:
    code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(8))
    expires = _now() + PAIRING_TTL
    session.add(PairingCode(code_hash=_hash(code), expires_at=expires))
    await session.commit()
    return code, expires


async def pair(session: AsyncSession, code: str, name: str) -> tuple[Device, str] | None:
    row = (await session.execute(
        select(PairingCode).where(PairingCode.code_hash == _hash(code.strip().upper()), PairingCode.used.is_(False))
    )).scalars().first()
    if row is None or as_utc(row.expires_at) < _now():
        return None
    row.used = True
    token = secrets.token_urlsafe(32)
    device = Device(name=name, token_hash=_hash(token), last_seen_at=_now())
    session.add(device)
    await session.flush()
    _audit(session, device.id, "device_paired", name)
    await session.commit()
    return device, token


async def device_for(session: AsyncSession, token: str) -> Device | None:
    if not token:
        return None
    return (await session.execute(
        select(Device).where(Device.token_hash == _hash(token), Device.revoked.is_(False))
    )).scalars().first()


def is_online(device: Device) -> bool:
    seen = as_utc(device.last_seen_at)
    return not device.revoked and seen is not None and _now() - seen < ONLINE_WITHIN


# ---------- tasks ----------

async def create(session: AsyncSession, *, objective: str, apps: list[str], request_key: str,
                 step_limit: int) -> ComputerTask:
    existing = (await session.execute(
        select(ComputerTask).where(ComputerTask.request_key == request_key)
    )).scalars().first()
    if existing is not None:
        return existing
    if await is_halted(session):
        raise TaskError("Emergency stop is active. Clear it before starting a task.")
    task = ComputerTask(objective=objective, allowed_apps=apps, request_key=request_key, step_limit=step_limit)
    session.add(task)
    await session.flush()
    _audit(session, task.id, "task_created", objective)
    await session.commit()
    return task


def _move(session: AsyncSession, task: ComputerTask, state: str, reason: str = "") -> None:
    task.state, task.state_reason, task.updated_at = state, reason[:400], _now()
    if state in FINISHED:
        task.current_step = None
        task.current_step_id = ""
    _audit(session, task.id, f"task_{state}"[:30], reason)


def _remember(task: ComputerTask, step: dict, outcome: str, detail: str = "") -> None:
    # Reassigned, not appended: SQLAlchemy does not see changes inside a JSON list.
    task.history = [*task.history, {
        "at": _now().isoformat(), "step": step, "outcome": outcome, "detail": detail[:400],
    }]


async def control(session: AsyncSession, task: ComputerTask, command: str, answer: str = "") -> ComputerTask:
    """MORICE pausing, resuming, cancelling, approving, denying or answering."""
    if task.state in FINISHED:
        raise TaskError(f"This task is already {task.state}.")
    if command == "cancel":
        _move(session, task, "cancelled", "cancelled by MORICE")
    elif command == "pause" and task.state not in WAITING:
        _move(session, task, "paused", "paused by MORICE")
    elif command in ("resume", "approve", "answer") and await is_halted(session):
        raise TaskError("Emergency stop is active. Clear it first.")
    elif command == "resume" and task.state == "paused":
        task.current_step, task.current_step_id = None, ""
        _move(session, task, "ready", "resumed by MORICE")
    elif command == "approve" and task.state == "awaiting_approval" and task.current_step:
        # Marked on the step itself: the yes is for this step, not the next one.
        task.current_step = {**task.current_step, "approved": True}
        _move(session, task, "ready", "step approved by MORICE")
    elif command == "deny" and task.state == "awaiting_approval" and task.current_step:
        _remember(task, task.current_step["step"], "refused", "MORICE said no to this step")
        task.current_step, task.current_step_id = None, ""
        _move(session, task, "ready", "step refused by MORICE")
    elif command == "answer" and task.state == "awaiting_information" and answer.strip():
        _remember(task, (task.current_step or {}).get("step", {}), "answered", answer.strip())
        task.current_step, task.current_step_id = None, ""
        _move(session, task, "ready", "MORICE answered")
    else:
        raise TaskError(f"Cannot {command} a task that is {task.state}.")
    await session.commit()
    return task


async def halt_all(session: AsyncSession, reason: str) -> int:
    """Pause every unfinished task. Called by the emergency stop.

    Resuming needs MORICE to clear the stop and then resume each task.
    """
    tasks = (await session.execute(
        select(ComputerTask).where(ComputerTask.state.in_(("ready", "executing", "verifying", "awaiting_approval")))
    )).scalars().all()
    for task in tasks:
        _move(session, task, "paused", reason)
    await session.commit()
    return len(tasks)


async def current_for(session: AsyncSession, device: Device) -> ComputerTask | None:
    """The task this PC is on, or the oldest one waiting for a PC."""
    mine = (await session.execute(
        select(ComputerTask).where(
            ComputerTask.device_id == device.id, ComputerTask.state.in_(("ready", "executing", "verifying"))
        ).order_by(ComputerTask.created_at)
    )).scalars().first()
    if mine is not None:
        return mine
    waiting = (await session.execute(
        select(ComputerTask).where(ComputerTask.device_id.is_(None), ComputerTask.state == "ready")
        .order_by(ComputerTask.created_at)
    )).scalars().first()
    if waiting is not None:
        waiting.device_id = device.id
        await session.commit()
    return waiting


async def report(session: AsyncSession, task: ComputerTask, *, step_id: str, outcome: str, detail: str) -> bool:
    """Record what happened to a step. False if it is not the step in hand."""
    if not step_id or step_id != task.current_step_id or not task.current_step:
        return False
    step = task.current_step["step"]
    _remember(task, step, outcome, detail)
    _audit(session, task.id, "step_" + outcome[:20], f"{step.get('action')}: {detail}")
    task.current_step, task.current_step_id = None, ""
    if outcome == "taken_over":
        _move(session, task, "paused", "you took control of the PC")
    elif outcome == "stopped":
        _move(session, task, "paused", detail or "stopped on the PC")
    await session.commit()
    return True


async def advance(session: AsyncSession, model_router, task: ComputerTask, device: Device,
                  screen: Observation) -> dict | None:
    """Decide the next step, or finish. Returns the step to run, if any."""
    if await is_halted(session) or task.state not in ("ready", "executing"):
        return None
    allowed = [a for a in task.allowed_apps if a in (device.apps or [])]

    # A step already handed out whose result never came back is not repeated:
    # it may have run. The screen now tells the planner what is true.
    held = task.current_step
    if held and not held.get("approved"):
        _remember(task, held["step"], "unknown", "no result was reported")
        held = None

    if held:
        step = step_adapter.validate_python(held["step"])
    else:
        if len(task.history) >= task.step_limit:
            _move(session, task, "failed", f"stopped after {task.step_limit} steps without finishing")
            await session.commit()
            return None
        try:
            routed = model_router.resolve(TaskClass.REASON, session)
            step = await planner.next_step(routed.provider, objective=task.objective, allowed_apps=allowed,
                                           history=task.history, screen=screen)
        except planner.PlannerError as exc:
            _remember(task, {}, "rejected", str(exc))
            recent = task.history[-MAX_PLANNER_ERRORS:]
            if len(recent) == MAX_PLANNER_ERRORS and all(h["outcome"] == "rejected" for h in recent):
                _move(session, task, "failed", str(exc))
            await session.commit()
            return None
        except Exception as exc:  # noqa: BLE001 - an unreachable model pauses the task, it does not lose it
            logger.warning("Planner unavailable for task %s: %s", task.id, type(exc).__name__)
            _move(session, task, "paused", f"the model is unavailable ({type(exc).__name__})")
            await session.commit()
            return None
        # The model took seconds to answer. MORICE may have stopped the task.
        await session.refresh(task)
        if task.state not in ("ready", "executing") or await is_halted(session):
            return None

    data = step.model_dump()
    if step.action == "ask":
        task.current_step = {"step": data}
        _move(session, task, "awaiting_information", step.question)
        await session.commit()
        return None
    if step.action == "done":
        _finish(session, task, step, screen)
        await session.commit()
        return None

    ruling = policy.judge(step, allowed_apps=allowed, screen=screen)
    if ruling.verdict is Verdict.DENY:
        _remember(task, data, "refused", ruling.reason)
        _audit(session, task.id, "step_refused", f"{step.action}: {ruling.reason}")
        await session.commit()
        return None
    # What a yes covers: this control by name, or for a key, this very window.
    element = screen.find(step.ref) if hasattr(step, "ref") else None
    target = element.name if element else f"{screen.app}: {screen.title}"
    if ruling.verdict is Verdict.ASK or held:
        # The yes was for one named control. Refs are renumbered on every look,
        # so it only holds if the same control still answers to that ref.
        if not held or held.get("target") != target:
            reason = ruling.reason if ruling.verdict is Verdict.ASK else "the screen changed since you said yes"
            task.current_step = {"step": data, "target": target, "reason": reason}
            _move(session, task, "awaiting_approval", reason)
            await session.commit()
            return None

    task.current_step = {"step": data, "target": target}
    task.current_step_id = str(uuid.uuid4())
    task.state, task.state_reason, task.updated_at = "executing", "", _now()
    await session.commit()
    return {"task_id": task.id, "step_id": task.current_step_id, "step": data,
            "observation_id": screen.id, "allowed_apps": allowed}


def _finish(session: AsyncSession, task: ComputerTask, step, screen: Observation) -> None:
    """Accept "done" only with evidence, when the task changed something."""
    changed = any(h["outcome"] == "ok" and h["step"].get("action") in ("click", "set_text", "press_key")
                  for h in task.history)
    data = step.model_dump()
    expected = " ".join(step.expect_text.split()).lower()
    seen = " ".join(screen.visible_text().split()).lower()
    if expected and expected in seen:
        task.verification = f"Seen on screen: \"{step.expect_text}\""
    elif not expected and not changed:
        task.verification = "Read only: nothing on the PC was changed"
    else:
        why = "its proof was not on the screen" if expected else "it gave no proof"
        failures = sum(h["outcome"] == "unverified" for h in task.history)
        _remember(task, data, "unverified", f"said it was done, but {why}")
        if failures >= 1:
            task.result = step.summary
            _move(session, task, "failed", f"could not be verified: {why}")
        return
    _remember(task, data, "ok", task.verification)
    task.result = step.summary
    _move(session, task, "completed", "")
