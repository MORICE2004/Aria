"""Computer use endpoints.

Two callers with different rights. `router` is MORICE, behind his login: he
starts tasks, approves steps and pairs devices. `device_router` is the
companion on his PC, holding a device token: it collects its next step, reports
results, passes on what he says to ARIA and can press the emergency stop, but
cannot approve or clear anything.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.assistant import news
from src.computer import service
from src.computer.actions import AppId, Observation
from src.core.halt import is_halted
from src.core.ratelimit import client_key, login_lockout
from src.db import get_session
from src.llm import get_router
from src.memory import get_memory_service
from src.models import ComputerTask, Conversation, Device
from src.routers import chat

router = APIRouter(prefix="/computer", tags=["computer"])
device_router = APIRouter(prefix="/computer/device", tags=["computer-device"])

# The last preview, in memory only and only for a moment. Never stored.
PREVIEW_TTL_S = 20
MAX_PREVIEW_BYTES = 3_000_000
_preview: dict[str, tuple[float, bytes]] = {}
_preview_wanted: dict[str, float] = {}


class TaskIn(BaseModel):
    objective: str = Field(min_length=3, max_length=2000)
    apps: list[AppId] = Field(min_length=1, max_length=10)
    step_limit: int = Field(default=20, ge=1, le=60)
    request_key: str = Field(default="", max_length=80)


class ControlIn(BaseModel):
    command: str = Field(pattern="^(pause|resume|cancel|approve|deny|answer)$")
    answer: str = Field(default="", max_length=2000)


def _task_out(task: ComputerTask) -> dict:
    return {
        "id": task.id, "objective": task.objective, "state": task.state, "state_reason": task.state_reason,
        "allowed_apps": task.allowed_apps, "step_limit": task.step_limit, "history": task.history,
        "current_step": task.current_step, "result": task.result, "verification": task.verification,
        "created_at": task.created_at, "updated_at": task.updated_at,
    }


def _device_out(device: Device) -> dict:
    return {
        "id": device.id, "name": device.name, "online": service.is_online(device), "apps": device.apps or [],
        "status": device.status or {}, "last_seen_at": device.last_seen_at,
    }


async def _task(session: AsyncSession, task_id: str) -> ComputerTask:
    task = await session.get(ComputerTask, task_id)
    if task is None:
        raise HTTPException(404, "No such task")
    return task


@router.get("")
async def overview(session: AsyncSession = Depends(get_session)):
    devices = (await session.execute(select(Device).where(Device.revoked.is_(False)))).scalars().all()
    tasks = (await session.execute(
        select(ComputerTask).order_by(ComputerTask.created_at.desc()).limit(30)
    )).scalars().all()
    return {
        "emergency_stop": await is_halted(session),
        "devices": [_device_out(d) for d in devices],
        "tasks": [_task_out(t) for t in tasks],
    }


@router.post("/tasks", status_code=201)
async def create_task(body: TaskIn, session: AsyncSession = Depends(get_session)):
    try:
        task = await service.create(
            session, objective=body.objective.strip(), apps=body.apps,
            request_key=body.request_key or str(uuid.uuid4()), step_limit=body.step_limit,
        )
    except service.TaskError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _task_out(task)


@router.post("/tasks/{task_id}/control")
async def control_task(task_id: str, body: ControlIn, session: AsyncSession = Depends(get_session)):
    task = await _task(session, task_id)
    try:
        return _task_out(await service.control(session, task, body.command, body.answer))
    except service.TaskError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/pairing-code", status_code=201)
async def pairing_code(session: AsyncSession = Depends(get_session)):
    code, expires = await service.new_pairing_code(session)
    return {"code": code, "expires_at": expires}


@router.delete("/devices/{device_id}", status_code=204)
async def revoke_device(device_id: str, session: AsyncSession = Depends(get_session)):
    device = await session.get(Device, device_id)
    if device is None:
        raise HTTPException(404, "No such device")
    device.revoked = True
    await session.commit()
    return Response(status_code=204)


@router.get("/devices/{device_id}/preview")
async def preview(device_id: str, session: AsyncSession = Depends(get_session)):
    """The authorised window as a picture. Asking is what makes the PC take one."""
    device = await session.get(Device, device_id)
    if device is None or device.revoked:
        raise HTTPException(404, "No such device")
    _preview_wanted[device_id] = time.monotonic()
    taken = _preview.get(device_id)
    if taken is None or time.monotonic() - taken[0] > PREVIEW_TTL_S:
        _preview.pop(device_id, None)
        return Response(status_code=204)
    return Response(taken[1], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------- the companion ----------

class PairIn(BaseModel):
    code: str = Field(min_length=8, max_length=8)
    name: str = Field(min_length=1, max_length=80)


class BeatIn(BaseModel):
    apps: list[AppId] = Field(default_factory=list, max_length=50)
    observing: bool = False
    controlling: bool = False
    paused: bool = False
    app: str = Field(default="", max_length=40)
    # His voice switch, and whether the microphone is open this second.
    voice: bool = False
    listening: bool = False


class TalkIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    conversation_id: str = Field(default="", max_length=36)


class ResultIn(BaseModel):
    task_id: str
    step_id: str
    outcome: str = Field(pattern="^(ok|failed|refused|taken_over|stopped)$")
    detail: str = Field(default="", max_length=400)


class NextIn(BaseModel):
    screen: Observation
    result: ResultIn | None = None


async def require_device(
    x_aria_device: str = Header(default=""), session: AsyncSession = Depends(get_session)
) -> Device:
    device = await service.device_for(session, x_aria_device)
    if device is None:
        raise HTTPException(401, "This device is not paired")
    return device


@device_router.post("/pair", status_code=201)
async def pair(body: PairIn, request: Request, session: AsyncSession = Depends(get_session)):
    key = f"pair:{client_key(request)}"
    if login_lockout.locked_for(key):
        raise HTTPException(429, "Too many wrong codes. Wait and try again.")
    paired = await service.pair(session, body.code, body.name)
    if paired is None:
        login_lockout.record_failure(key)
        raise HTTPException(401, "That code is wrong, used or expired")
    login_lockout.record_success(key)
    device, token = paired
    return {"device_id": device.id, "token": token}


@device_router.post("/beat")
async def beat(body: BeatIn, device: Device = Depends(require_device), session: AsyncSession = Depends(get_session)):
    """Called every second. This is how a stop reaches the PC mid-step."""
    device.last_seen_at = datetime.now(timezone.utc)
    device.apps = body.apps
    device.status = body.model_dump(exclude={"apps"})
    await session.commit()
    halted = await is_halted(session)
    busy = (await session.execute(select(ComputerTask).where(
        ComputerTask.device_id == device.id, ComputerTask.state.in_(service.ACTIVE)
    ))).scalars().all()
    wanted = _preview_wanted.get(device.id)
    return {
        "emergency_stop": halted,
        # Tasks that may not run right now: the PC drops the step it is on.
        "hold": [t.id for t in busy if t.state in service.WAITING],
        "work": not halted and await service.current_for(session, device) is not None,
        "preview": not halted and wanted is not None and time.monotonic() - wanted < 5,
        "say": await news.pending(session, device) if body.voice else [],
    }


@device_router.post("/talk")
async def talk(
    body: TalkIn, device: Device = Depends(require_device), session: AsyncSession = Depends(get_session),
    model_router=Depends(get_router), memory=Depends(get_memory_service),
):
    """What he said to the PC, already turned into text there. No audio comes here."""
    conversation = await session.get(Conversation, body.conversation_id) if body.conversation_id else None
    if conversation is None:
        conversation = Conversation()
        session.add(conversation)
        await session.commit()
    response = await chat.respond(session, conversation, body.text.strip() or "...", model_router, memory, spoken=True)
    response.headers["X-Conversation-Id"] = conversation.id
    return response


@device_router.post("/next")
async def next_step(
    body: NextIn, device: Device = Depends(require_device), session: AsyncSession = Depends(get_session),
    model_router=Depends(get_router),
):
    if body.result is not None:
        reported = await session.get(ComputerTask, body.result.task_id)
        if reported is not None and reported.device_id == device.id:
            await service.report(session, reported, step_id=body.result.step_id,
                                 outcome=body.result.outcome, detail=body.result.detail)
    if await is_halted(session):
        return {"step": None}
    task = await service.current_for(session, device)
    if task is None:
        return {"step": None}
    return {"step": await service.advance(session, model_router, task, device, body.screen)}


@device_router.post("/preview", status_code=204)
async def put_preview(request: Request, device: Device = Depends(require_device)):
    data = await request.body()
    if len(data) > MAX_PREVIEW_BYTES or not data.startswith(b"\xff\xd8"):
        raise HTTPException(422, "Not a JPEG of an acceptable size")
    _preview[device.id] = (time.monotonic(), data)
    return Response(status_code=204)


@device_router.post("/stop")
async def device_stop(device: Device = Depends(require_device), session: AsyncSession = Depends(get_session)):
    """The stop button on the PC. It stops all of ARIA, not only this device."""
    from src.routers.whatsapp import emergency_stop

    await emergency_stop(session)
    return {"emergency_stop": True}
