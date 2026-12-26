"""The send path — the only way a WhatsApp message can leave ARIA.

Read the directive's rule for this file: *do not simply remove the approval
check from the send function.* So the approval check is not removed. What
changes is who can satisfy it — a contact-scoped policy MORICE configured in
advance can now stand in for a click, for exactly the low-risk categories he
listed, and nothing else.

Four things still hold, and every one of them is enforced by code here rather
than promised in a comment:

1. **Every send goes through the Action Gateway.** Autonomous or approved by
   hand, a message is an `ActionRequest` with an executor and an audit trail.
   There is no second path.

2. **Permission is re-checked at execution time, not just at decision time.**
   The gap between deciding and sending is where a kill switch gets pressed.
   A reply approved thirty seconds ago must not go out if MORICE has stopped
   ARIA since — so the executor asks the autonomy engine again, and a stale
   approval fails closed.

3. **The API never touches WhatsApp.** Execution writes an `OutboundMessage`
   row; a separate sender process collects it. The process that reasons has no
   socket to WhatsApp, and the process with the socket cannot reason. Neither
   can send a message on its own.

4. **Collection re-checks the kill switch too.** A message can sit in the
   outbound queue for a few seconds. Pressing stop during those seconds must
   still stop it, so the check happens at handover as well.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import SessionMaker
from src.gateway import gateway
from src.gateway.service import register_executor
from src.models import (
    AutonomousResponse,
    AuditEvent,
    Contact,
    OutboundMessage,
)
from src.whatsapp import decision

logger = logging.getLogger(__name__)

ACTION_TYPE = "whatsapp.send"

# A message the sender claimed and then never reported on — because the process
# was killed, or the machine slept, or WhatsApp hung mid-send — would sit in
# `claimed` forever, invisible to the next sender that starts. The inbound queue
# already reclaims abandoned rows; this is the same guarantee on the way out.
#
# Generous, because the failure this must not cause is a DOUBLE SEND: if the
# original sender is merely slow rather than dead, reclaiming its message means
# saying the same thing twice to a real person. Baileys either delivers or
# throws in seconds, so five minutes of silence means the process is gone.
STALE_CLAIM_SECONDS = 300


class SendBlocked(Exception):
    """Permission was withdrawn between deciding and sending."""


@register_executor(ACTION_TYPE)
async def execute_whatsapp_send(payload: dict) -> str:
    """Gateway executor: hand an approved message to the outbound queue.

    Runs its own session because the gateway executes outside the request that
    submitted the action. Re-checks permission first — see rule 2 above.
    """
    async with SessionMaker() as session:
        contact = await session.get(Contact, payload["contact_id"])
        if contact is None:
            raise SendBlocked("contact no longer exists")

        body = payload["body"]

        # THE RE-CHECK. Not a formality: this is the only thing standing
        # between "MORICE pressed stop" and "the message went anyway".
        outcome = await decision.evaluate(
            session, contact, incoming=payload.get("incoming", ""), proposed_reply=body
        )
        # A person who approved a message may send it in any mode short of a
        # block. An autonomous one has only the policy behind it, so the policy
        # must STILL say "send" - not merely "do not block".
        autonomous = payload.get("origin", "autonomous") == "autonomous"
        withdrawn = autonomous and outcome.decision is not decision.Decision.AUTO_SEND
        if withdrawn or outcome.decision is decision.Decision.BLOCK:
            await _mark_blocked(session, payload, outcome.explain())
            raise SendBlocked(f"send refused at execution time: {outcome.explain()}")

        message = OutboundMessage(
            contact_id=contact.id,
            handle=contact.handle,
            body=body,
            origin=payload.get("origin", "autonomous"),
            autonomous_response_id=payload.get("autonomous_response_id"),
            action_request_id=payload.get("action_request_id", ""),
        )
        session.add(message)
        await session.commit()

        logger.info(
            "Queued outbound message to %s (%s)", contact.handle, message.id
        )
        return f"queued for delivery to {contact.name} ({message.id})"


async def _mark_blocked(session: AsyncSession, payload: dict, reason: str) -> None:
    response_id = payload.get("autonomous_response_id")
    if response_id:
        response = await session.get(AutonomousResponse, response_id)
        if response is not None:
            response.send_status = "blocked"
            response.send_error = reason
    session.add(
        AuditEvent(
            action_request_id=payload.get("action_request_id", "whatsapp"),
            event="send_blocked",
            detail=reason,
        )
    )
    await session.commit()


async def request_send(
    session: AsyncSession,
    *,
    contact: Contact,
    body: str,
    origin: str = "autonomous",
    autonomous_response_id: str | None = None,
    incoming: str = "",
    summary: str = "",
):
    """Submit a message to the Action Gateway.

    For an autonomous reply this is followed immediately by an auto-approval,
    because MORICE's contact policy IS the approval — granted in advance, for
    a named person and a named set of low-risk categories, instead of per
    message. The gateway still runs the executor, the audit trail still
    records every step, and the executor still re-checks permission.

    For anything else, the request sits in the approvals queue as it always
    has, waiting for a human.
    """
    ch = contact.channel or "whatsapp"
    target_action = f"{ch}.send"
    request = await gateway.submit(
        session,
        agent=ch,
        action_type=target_action,
        summary=summary or f"Send {ch.title()} message to {contact.name}",
        payload={
            "contact_id": contact.id,
            "handle": contact.handle,
            "to": contact.handle,
            "body": body,
            "origin": origin,
            "autonomous_response_id": autonomous_response_id,
            "incoming": incoming,
        },
    )
    # The payload needs its own request id so the executor can audit against
    # it; set after submit, when the id exists.
    request.payload = {**request.payload, "action_request_id": request.id}
    await session.commit()

    if origin in ("autonomous", "approved"):
        await gateway.approve(session, request.id)
        session.add(
            AuditEvent(
                action_request_id=request.id,
                event="pre_authorised" if origin == "autonomous" else "user_approved",
                detail=(
                    "approved by the contact's standing autonomy policy"
                    if origin == "autonomous"
                    else "approved by user review of draft"
                ),
            )
        )
        await session.commit()

    return request


# --- Outbound queue, read by the sender process ---------------------------

async def cancel_in_flight(
    session: AsyncSession, reason: str, *, autonomous_only: bool = False
) -> int:
    """Cancel everything queued, including messages a sender has claimed.

    A claimed message whose sender died is handed out again five minutes later.
    Left out of the cancellation, it would go out after the stop was lifted. If
    the sender did deliver it, `confirm_sent` still records that truthfully.

    ARIA's own alerts to him are held, not cancelled. Nothing raises an alert
    twice, so a bot that died during a pause would never have been reported.
    """
    query = select(OutboundMessage).where(
        OutboundMessage.status.in_(("pending", "claimed"))
    )
    if autonomous_only:
        query = query.where(OutboundMessage.origin == "autonomous")

    count = 0
    for message in (await session.execute(query)).scalars():
        if message.origin == "trading_supervisor":
            message.status, message.claimed_at = "pending", None
            continue
        message.status = "cancelled"
        message.last_error = reason
        count += 1
    if count:
        session.add(
            AuditEvent(
                action_request_id="whatsapp",
                event="outbound_cancelled",
                detail=f"{count} queued message(s) cancelled: {reason}",
            )
        )
        logger.warning("Cancelled %d queued outbound message(s): %s", count, reason)
    await session.commit()
    return count


async def may_deliver(session: AsyncSession, message_id: str) -> bool:
    """The sender's last question, after typing and right before sending."""
    state = await decision.get_state(session)
    if state.emergency_stop or state.paused:
        return False
    message = await session.get(OutboundMessage, message_id, populate_existing=True)
    return message is not None and message.status == "claimed"


async def claim_outbound(session: AsyncSession, limit: int = 1) -> list[dict]:
    """Hand pending messages to the sender, re-checking the stop controls.

    One at a time: a batch in the sender's hands is out of reach of a stop.

    The kill switch is checked HERE, not only when the message was approved.
    A message approved a moment before MORICE pressed stop must not go out,
    and this is the last moment ARIA controls.
    """
    state = await decision.get_state(session)
    if state.emergency_stop or state.paused:
        blocked_reason = (
            "emergency stop is active"
            if state.emergency_stop
            else "ARIA is paused"
        )
        await cancel_in_flight(session, blocked_reason)
        return []

    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=STALE_CLAIM_SECONDS)

    rows = (
        await session.execute(
            select(OutboundMessage)
            .where(
                (OutboundMessage.status == "pending")
                | (
                    (OutboundMessage.status == "claimed")
                    & (OutboundMessage.claimed_at < stale_before)
                )
            )
            .order_by(OutboundMessage.created_at)
            .limit(limit)
        )
    ).scalars()

    claimed = []
    for message in rows:
        if message.status == "claimed":
            logger.warning(
                "Reclaiming outbound message %s to %s, abandoned by a sender "
                "that never reported back (attempt %d)",
                message.id,
                message.handle,
                message.attempts,
            )
        message.status = "claimed"
        message.claimed_at = now
        message.attempts += 1
        claimed.append(
            {"id": message.id, "handle": message.handle, "body": message.body, "voice": message.voice}
        )
    await session.commit()
    return claimed


async def release_claim(
    session: AsyncSession, message_id: str, *, reason: str
) -> OutboundMessage | None:
    """Hand a claimed message back undelivered, for a later attempt.

    Distinct from `confirm_sent(ok=False)`, which records a delivery that was
    attempted and failed. This records one that was never attempted — a sender
    shutting down cleanly, or running in dry-run mode with no linked device.
    Marking those as failures would put a lie in the audit trail and, worse,
    make a queue of perfectly deliverable messages look broken.
    """
    message = await session.get(OutboundMessage, message_id)
    if message is None:
        return None
    if message.status != "claimed":
        # Cancelled while the sender held it. Putting it back would undo a stop.
        return message

    message.status = "pending"
    message.claimed_at = None
    message.last_error = reason[:2000]
    # Not an attempt: nothing was sent, so it must not count against the
    # message's history the way a real failure does.
    message.attempts = max(0, message.attempts - 1)

    session.add(
        AuditEvent(
            action_request_id=message.action_request_id or "whatsapp",
            event="send_released",
            detail=f"{message.handle}: returned to the queue undelivered ({reason})"[
                :500
            ],
        )
    )
    await session.commit()
    return message


async def confirm_sent(
    session: AsyncSession, message_id: str, *, ok: bool, error: str = ""
) -> OutboundMessage | None:
    """The sender reports what happened. Recorded either way."""
    message = await session.get(OutboundMessage, message_id)
    if message is None:
        return None

    message.status = "sent" if ok else "failed"
    message.last_error = "" if ok else error[:2000]
    message.sent_at = datetime.now(timezone.utc) if ok else None

    if message.autonomous_response_id:
        response = await session.get(
            AutonomousResponse, message.autonomous_response_id
        )
        if response is not None:
            response.send_status = "sent" if ok else "failed"
            response.send_error = "" if ok else error[:2000]

    session.add(
        AuditEvent(
            action_request_id=message.action_request_id or "whatsapp",
            event="sent" if ok else "send_failed",
            detail=f"{message.handle}: {message.body[:200]}" if ok else error[:500],
        )
    )
    await session.commit()

    from src.core.events import AriaEventType, emit_event
    corr_id = f"corr_msg_{message.autonomous_response_id or message.id}"

    if ok:
        emit_event(
            AriaEventType.MESSAGE_SENT,
            source="WHATSAPP",
            summary=f"Message delivered to {message.handle}",
            status="success",
            correlation_id=corr_id,
            payload={"outbound_id": message.id, "handle": message.handle, "preview": message.body[:60]},
        )
        try:
            from src.routers.webhooks import dispatch_webhook
            dispatch_webhook("whatsapp.message_sent", {
                "outbound_id": message.id,
                "handle": message.handle,
                "body": message.body,
                "sent_at": message.sent_at.isoformat() if message.sent_at else None,
            })
        except Exception:
            pass
    else:
        emit_event(
            AriaEventType.MESSAGE_FAILED,
            source="WHATSAPP",
            summary=f"Message delivery failed to {message.handle}: {error[:60]}",
            status="error",
            correlation_id=corr_id,
            payload={"outbound_id": message.id, "handle": message.handle, "error": error},
        )

    return message


async def cancel_pending_for_contact(
    session: AsyncSession, contact_id: str, reason: str
) -> int:
    """Stop anything already queued for one contact.

    Called when MORICE takes over a conversation or pauses a contact: the
    intent is "ARIA, stop talking to this person", and a message already in
    the outbound queue would violate that intent a second later.
    """
    rows = (
        await session.execute(
            select(OutboundMessage).where(
                OutboundMessage.contact_id == contact_id,
                OutboundMessage.status.in_(("pending", "claimed")),
            )
        )
    ).scalars()

    count = 0
    for message in rows:
        message.status = "cancelled"
        message.last_error = reason
        count += 1
    if count:
        session.add(
            AuditEvent(
                action_request_id="whatsapp",
                event="outbound_cancelled",
                detail=f"{count} message(s) to contact {contact_id} cancelled: {reason}",
            )
        )
    await session.commit()
    return count
