"""Conversation State & Momentum Tracker.

Tracks turn-by-turn state, momentum progression, active topics, and emotional context
per contact in SQLite.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import ConversationState

logger = logging.getLogger(__name__)

# Momentum levels
MOMENTUM_STARTING = "starting"
MOMENTUM_ACTIVE = "active"
MOMENTUM_ENGAGING = "engaging"
MOMENTUM_CALM = "calm"
MOMENTUM_ENDING = "ending"
MOMENTUM_DORMANT = "dormant"
MOMENTUM_REOPENED = "reopened"


async def get_or_create_state(session: AsyncSession, contact_id: str) -> ConversationState:
    """Retrieve the current persistent conversation state for a contact, or initialize a new one."""
    stmt = select(ConversationState).where(ConversationState.contact_id == contact_id)
    res = await session.execute(stmt)
    state = res.scalar_one_or_none()
    if state is None:
        state = ConversationState(
            contact_id=contact_id,
            momentum=MOMENTUM_STARTING,
            turn_count=0,
            last_speaker="contact",
            last_message_at=datetime.now(timezone.utc),
            previous_topics=[],
        )
        session.add(state)
        await session.commit()
    return state


async def record_message_state(
    session: AsyncSession,
    *,
    contact_id: str,
    direction: str,  # "in" | "out"
    body: str,
    topic: str = "",
    emotional_context: str = "neutral",
) -> ConversationState:
    """Update conversation state on incoming or outgoing message."""
    state = await get_or_create_state(session, contact_id)
    now = datetime.now(timezone.utc)
    seconds_since_last = 999999.0

    if state.last_message_at:
        # Handle naive vs aware
        dt_last = state.last_message_at
        if dt_last.tzinfo is None:
            dt_last = dt_last.replace(tzinfo=timezone.utc)
        seconds_since_last = (now - dt_last).total_seconds()

    speaker = "contact" if direction == "in" else "morice"
    state.last_speaker = speaker
    state.last_message_at = now
    state.turn_count += 1
    state.emotional_context = emotional_context or state.emotional_context

    lower = body.lower().strip()

    # Determine momentum transition
    if seconds_since_last > 3600 * 12:  # Over 12 hours
        state.momentum = MOMENTUM_REOPENED if state.turn_count > 1 else MOMENTUM_STARTING
        state.turn_count = 1
    elif seconds_since_last > 1800:  # 30 mins gap
        state.momentum = MOMENTUM_STARTING
    elif any(w in lower for w in ("usiku mwema", "good night", "lala salama", "baadaye", "bye")):
        state.momentum = MOMENTUM_ENDING
    elif lower in ("ok", "sawa", "poa", "haya", "thx", "thanks", "cool") and state.turn_count > 4:
        state.momentum = MOMENTUM_ENDING
    elif state.turn_count >= 5:
        state.momentum = MOMENTUM_ENGAGING
    elif state.turn_count >= 2:
        state.momentum = MOMENTUM_ACTIVE

    # Topic tracking
    if topic and topic.strip() and topic.lower() != "casual":
        if state.current_topic and state.current_topic != topic:
            prev = list(state.previous_topics or [])
            if state.current_topic not in prev:
                prev.append(state.current_topic)
                state.previous_topics = prev[-8:]
        state.current_topic = topic

    await session.commit()
    return state
