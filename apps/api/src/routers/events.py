"""ARIA event stream and action explanations.

Mounted behind the dashboard login (see main.py). The stream carries contact
names, message previews and decision timelines, so it gets the same protection
as everything else holding personal data.

Two rules shape this module.

**An explanation comes from records, or it does not come.** This endpoint used
to fill every unknown field with a confident default - confidence 0.92, tone
"Casual & Friendly", result "Executed & Delivered" - so a request for an ID
ARIA had never seen produced a complete-looking account of a message that was
never sent. Every field below is read from a stored decision, outbound row or
audit event. A field with no evidence is null and named in `missing`, and an
identifier with no evidence at all is a 404.

**Stream events carry their own IDs.** Each SSE frame has an `id:` line, so a
client can deduplicate the catch-up replay sent on every connect, and a client
that reconnects with `Last-Event-ID` is sent only what it missed - from the
in-memory history, which is bounded and does not survive a restart. The
explanation says so rather than implying a durable timeline.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.events import AriaEvent, get_event_bus
from src.db import get_session
from src.models import (
    AuditEvent,
    AutonomousResponse,
    Contact,
    MessageDraft,
    OutboundMessage,
    WhatsAppMessage,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

# How much history a fresh connection is sent, so the HUD has context at once.
CATCH_UP_EVENTS = 15
HEARTBEAT_SECONDS = 15.0


def _frame(event: AriaEvent) -> str:
    return f"id: {event.id}\ndata: {json.dumps(event.to_dict())}\n\n"


def _catch_up(last_event_id: str | None) -> list[AriaEvent]:
    """Events to replay on connect.

    With a Last-Event-ID still in the history, only the events after it. With
    one that has aged out of the bounded history, the client has a gap it
    cannot recover from here - it gets the recent tail and must treat its view
    as possibly incomplete, which the client marks as such.
    """
    history = get_event_bus().get_recent(limit=100)
    if last_event_id:
        for index, event in enumerate(history):
            if event.id == last_event_id:
                return history[index + 1 :]
    return history[-CATCH_UP_EVENTS:]


@router.get("", summary="Live event stream (SSE framing, authenticated)")
async def stream_events(
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    """Stream live ARIA events.

    Server-sent-event framing over a normal authenticated GET, so a fetch-based
    reader that sends the Authorization header can consume it. A comment line
    every 15 seconds keeps proxies from closing an idle connection and lets the
    client tell "quiet" from "disconnected".
    """
    bus = get_event_bus()
    queue = bus.subscribe()
    replay = _catch_up(last_event_id)

    async def event_generator():
        try:
            for event in replay:
                yield _frame(event)
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield _frame(event)
                except asyncio.TimeoutError:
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


@router.get("/recent", summary="Recent events from the in-memory history")
async def get_recent_events(
    limit: int = Query(default=50, ge=1, le=100),
    correlation_id: Optional[str] = Query(default=None, max_length=120),
):
    events = get_event_bus().get_recent(limit=limit, correlation_id=correlation_id)
    return [e.to_dict() for e in events]


def _timeline(correlation_id: str) -> list[dict]:
    return [
        {
            "id": e.id,
            "time": e.timestamp,
            "type": e.type.value if hasattr(e.type, "value") else str(e.type),
            "source": e.source,
            "status": e.status,
            "summary": e.summary,
        }
        for e in get_event_bus().get_recent(limit=100, correlation_id=correlation_id)
    ]


async def _audit_trail(session: AsyncSession, action_request_id: str | None) -> list[dict]:
    if not action_request_id:
        return []
    rows = (
        await session.execute(
            select(AuditEvent)
            .where(AuditEvent.action_request_id == action_request_id)
            .order_by(AuditEvent.created_at)
        )
    ).scalars()
    return [
        {"event": a.event, "detail": a.detail, "time": a.created_at.isoformat()}
        for a in rows
    ]


async def _outbound_for(
    session: AsyncSession, response: AutonomousResponse
) -> OutboundMessage | None:
    return (
        await session.execute(
            select(OutboundMessage)
            .where(OutboundMessage.autonomous_response_id == response.id)
            .order_by(OutboundMessage.created_at.desc())
        )
    ).scalars().first()


def _delivery(response: AutonomousResponse | None, outbound: OutboundMessage | None) -> dict:
    """What actually happened to the message, in the transport's own terms.

    "sent" is only reported when the sender confirmed it. A claimed message is
    one handed to the transport whose outcome is not yet known, and is said so.
    """
    if outbound is not None:
        return {
            "status": outbound.status,
            "detail": outbound.last_error or None,
            "confirmed_by_transport": outbound.status in ("sent", "failed"),
            "sent_at": outbound.sent_at.isoformat() if outbound.sent_at else None,
        }
    if response is not None:
        return {
            "status": response.send_status,
            "detail": response.send_error or None,
            "confirmed_by_transport": response.send_status in ("sent", "failed"),
            "sent_at": None,
        }
    return {"status": None, "detail": None, "confirmed_by_transport": False, "sent_at": None}


@router.get("/explanation/{identifier}", summary="Why ARIA did something, from records")
async def get_action_explanation(
    identifier: str, session: AsyncSession = Depends(get_session)
):
    """Explain an action from its stored decision, delivery state and audit trail.

    Accepts an AutonomousResponse ID, a MessageDraft ID, an OutboundMessage ID
    or a `corr_msg_<inbound id>` correlation ID. Never chain-of-thought: only
    what was recorded. 404 when nothing is recorded.
    """
    if len(identifier) > 120:
        raise HTTPException(422, "identifier too long")

    response: AutonomousResponse | None = None
    draft: MessageDraft | None = None
    outbound: OutboundMessage | None = None
    inbound: WhatsAppMessage | None = None

    if identifier.startswith("corr_msg_"):
        inbound_id = identifier.removeprefix("corr_msg_")
        response = (
            await session.execute(
                select(AutonomousResponse).where(
                    AutonomousResponse.inbound_message_id == inbound_id
                )
            )
        ).scalars().first()
        if response is None:
            response = await session.get(AutonomousResponse, inbound_id)
        if response is None:
            inbound = await session.get(WhatsAppMessage, inbound_id)
    else:
        response = await session.get(AutonomousResponse, identifier)
        if response is None:
            draft = await session.get(MessageDraft, identifier)
        if response is None and draft is None:
            outbound = await session.get(OutboundMessage, identifier)
            if outbound is not None and outbound.autonomous_response_id:
                response = await session.get(AutonomousResponse, outbound.autonomous_response_id)

    if response is not None and outbound is None:
        outbound = await _outbound_for(session, response)

    correlation = identifier if identifier.startswith("corr_") else None
    if correlation is None and response is not None and response.inbound_message_id:
        correlation = f"corr_msg_{response.inbound_message_id}"
    timeline = _timeline(correlation) if correlation else []

    if response is None and draft is None and outbound is None and inbound is None and not timeline:
        raise HTTPException(404, "No recorded decision, draft, message or event for that identifier")

    contact_id = (
        (response.contact_id if response else None)
        or (draft.contact_id if draft else None)
        or (outbound.contact_id if outbound else None)
        or (inbound.contact_id if inbound else None)
    )
    contact = await session.get(Contact, contact_id) if contact_id else None

    action_request_id = (
        (response.action_request_id if response else None)
        or (outbound.action_request_id if outbound else None)
        or None
    )
    audit = await _audit_trail(session, action_request_id)

    if response is not None:
        kind = "autonomous_response"
    elif draft is not None:
        kind = "draft"
    elif outbound is not None:
        kind = "outbound_message"
    elif inbound is not None:
        kind = "inbound_message"
    else:
        kind = "event_timeline_only"

    explanation = {
        "identifier": identifier,
        "kind": kind,
        "contact_name": contact.name if contact else None,
        "contact_handle": contact.handle if contact else None,
        "relationship": contact.relationship if contact else None,
        "incoming": (response.incoming if response else draft.incoming if draft else inbound.body if inbound else None),
        "reply": (response.response if response else draft.draft if draft else outbound.body if outbound else None),
        "decision": response.decision if response else ("suggest" if draft else None),
        "decision_reasons": (response.decision_reasons if response else ([draft.rationale] if draft and draft.rationale else [])),
        "action_type": response.action_type or None if response else None,
        "risk_level": response.risk_level or None if response else None,
        "risk_categories": response.risk_categories if response else [],
        "autonomy_mode": response.autonomy_mode or None if response else None,
        "communication_confidence": response.communication_confidence if response else None,
        "model": response.model or None if response else None,
        "draft_status": draft.status if draft else None,
        "delivery": _delivery(response, outbound),
        "audit_trail": audit,
        "timeline": timeline,
        # The event history is in memory: a restart empties it, and an empty
        # timeline must not read as "nothing happened".
        "timeline_note": "Event history is held in memory and is lost when ARIA restarts.",
    }
    explanation["missing"] = sorted(
        key
        for key in ("contact_name", "decision", "risk_level", "autonomy_mode", "communication_confidence")
        if explanation[key] is None
    ) + ([] if audit else ["audit_trail"])
    return explanation
