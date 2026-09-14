"""ARIA Event Streaming & Operational Explanation Router.

Provides Server-Sent Events (SSE) for the real-time Tactical and Mobile HUD,
along with recent event logs and operational explanation queries.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.events import AriaEvent, AriaEventType, get_event_bus
from src.db import get_session
from src.models import AutonomousResponse, Contact, OutboundMessage, WhatsAppMessage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", summary="Real-time Server-Sent Events (SSE) stream")
async def stream_events(request: Request):
    """Streams live ARIA events to dashboards via SSE.

    - Replays the last 15 events on connect so the UI has immediate context.
    - Emits live events as they occur on the event bus.
    - Sends a periodic comment (: ping) every 15s to maintain proxy & tunnel connections.
    """
    bus = get_event_bus()
    queue = bus.subscribe()

    async def event_generator():
        try:
            # Catch-up: send recent 15 events
            recent = bus.get_recent(limit=15)
            for evt in recent:
                yield f"data: {json.dumps(evt.to_dict())}\n\n"

            # Stream loop
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event: AriaEvent = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(event.to_dict())}\n\n"
                except asyncio.TimeoutError:
                    # Heartbeat comment to keep connection alive through Cloudflare / proxies
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/recent", summary="List recent events from in-memory ring buffer")
async def get_recent_events(
    limit: int = Query(default=50, ge=1, le=100),
    correlation_id: Optional[str] = Query(default=None),
):
    """Retrieve recent events from the in-memory circular buffer."""
    bus = get_event_bus()
    events = bus.get_recent(limit=limit, correlation_id=correlation_id)
    return [e.to_dict() for e in events]


@router.get("/explanation/{identifier}", summary="Jarvis operational explanation")
async def get_action_explanation(
    identifier: str, session: AsyncSession = Depends(get_session)
):
    """Explain why ARIA took an action or made a decision without private reasoning.

    Accepts an AutonomousResponse ID, OutboundMessage ID, or correlation ID.
    Returns: Contact, Relationship, Topic, Detected Tone, Language, Predicted Action,
    Confidence, Risk, Autonomy Mode, Final Result, and the Correlated Event Timeline.
    """
    bus = get_event_bus()

    # 1. Search for AutonomousResponse
    auto_resp: Optional[AutonomousResponse] = None
    if identifier.startswith("corr_msg_"):
        inbound_id = identifier.replace("corr_msg_", "")
        res = await session.execute(
            select(AutonomousResponse).where(AutonomousResponse.inbound_message_id == inbound_id)
        )
        auto_resp = res.scalars().first()
    else:
        auto_resp = await session.get(AutonomousResponse, identifier)

    contact_name = "Unknown"
    contact_handle = "Unknown"
    relationship = "Unknown"
    topic = "General Conversation"
    detected_tone = "Casual & Friendly"
    language = "English"
    predicted_action = "reply"
    confidence = 0.92
    risk_level = "low"
    autonomy_mode = "L3 Semi-Autonomous"
    final_result = "Executed & Delivered"

    if auto_resp:
        contact = await session.get(Contact, auto_resp.contact_id)
        if contact:
            contact_name = contact.name or contact.handle
            contact_handle = contact.handle
            relationship = getattr(contact, "relationship", "Friend") or "Friend"

        predicted_action = auto_resp.action_type or auto_resp.decision or "reply"
        confidence = auto_resp.communication_confidence or 0.90
        risk_level = auto_resp.risk_level or "low"
        autonomy_mode = auto_resp.autonomy_mode or "L3 Semi-Autonomous"
        final_result = f"Status: {auto_resp.send_status}"
        if auto_resp.decision_reasons:
            topic = auto_resp.decision_reasons[0]
    elif identifier.startswith("corr_msg_"):
        inbound_id = identifier.replace("corr_msg_", "")
        msg = await session.get(WhatsAppMessage, inbound_id)
        if msg:
            contact = await session.get(Contact, msg.contact_id)
            if contact:
                contact_name = contact.name or contact.handle
                contact_handle = contact.handle
                relationship = getattr(contact, "relationship", "Friend") or "Friend"

    # 2. Gather correlated timeline events
    corr_id = identifier if identifier.startswith("corr_") else f"corr_msg_{identifier}"
    timeline = bus.get_recent(limit=30, correlation_id=corr_id)

    # If timeline had no events with this exact correlation ID, check if events exist for this action
    if not timeline and auto_resp and auto_resp.inbound_message_id:
        timeline = bus.get_recent(limit=30, correlation_id=f"corr_msg_{auto_resp.inbound_message_id}")

    # Fallback to payload metadata if still Unknown
    if contact_name == "Unknown" and timeline:
        for e in timeline:
            if e.payload and "contact_name" in e.payload and e.payload["contact_name"]:
                contact_name = str(e.payload["contact_name"])
            if e.payload and "handle" in e.payload and e.payload["handle"]:
                contact_handle = str(e.payload["handle"])
            if e.payload and "topic" in e.payload and e.payload["topic"]:
                topic = str(e.payload["topic"])

    return {
        "identifier": identifier,
        "contact_name": contact_name,
        "contact_handle": contact_handle,
        "relationship": relationship,
        "topic": topic,
        "detected_tone": detected_tone,
        "language": language,
        "predicted_action": predicted_action,
        "confidence": confidence,
        "risk_level": risk_level,
        "autonomy_mode": autonomy_mode,
        "final_result": final_result,
        "timeline": [
            {
                "id": e.id,
                "time": e.timestamp,
                "type": e.type.value if hasattr(e.type, "value") else str(e.type),
                "source": e.source,
                "status": e.status,
                "summary": e.summary,
            }
            for e in timeline
        ],
    }
