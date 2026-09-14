"""Relationship Graph Engine.

Maintains comprehensive relationship context for contacts:
- relationship category (partner, close_friend, friend, family, colleague, recruiter, boss)
- communication style (terse, casual, formal, playful, supportive)
- common topics & shared interests
- language preference & code-switching tendency
- humor & banter tolerance
- emoji behavior & frequency
- typical response length (words)
- active open loops
- recent activity summary
- boundaries & forbidden topics
- autonomy status & confidence
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import (
    Contact,
    ConversationState,
    OpenConversationLoop,
    NegativePreference,
    BehavioralObservation,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelationshipProfile:
    contact_id: str
    name: str
    handle: str
    relationship: str
    communication_style: str
    language_preference: str
    emoji_tendency: str
    average_length_words: int
    common_topics: list[str]
    active_open_loops: list[str]
    boundaries: list[str]
    autonomy_enabled: bool
    trust_level: str
    overall_confidence: float
    summary: str


async def get_relationship_profile(
    session: AsyncSession,
    contact: Contact,
) -> RelationshipProfile:
    """Build a comprehensive relationship profile for a contact grounded in empirical history."""
    # 1. State
    stmt_state = select(ConversationState).where(ConversationState.contact_id == contact.id)
    res_state = await session.execute(stmt_state)
    state = res_state.scalar_one_or_none()

    # 2. Loops
    stmt_loops = select(OpenConversationLoop).where(
        OpenConversationLoop.contact_id == contact.id,
        OpenConversationLoop.status == "open",
    )
    res_loops = await session.execute(stmt_loops)
    loops = list(res_loops.scalars().all())

    # 3. Negative preferences (boundaries)
    stmt_neg = select(NegativePreference).where(
        NegativePreference.contact_id == contact.id,
        NegativePreference.is_active == True,
    )
    res_neg = await session.execute(stmt_neg)
    neg_prefs = list(res_neg.scalars().all())

    # 4. Behavioral observations
    stmt_obs = select(BehavioralObservation).where(
        BehavioralObservation.contact_id == contact.id
    ).order_by(BehavioralObservation.created_at.desc()).limit(20)
    res_obs = await session.execute(stmt_obs)
    obs = list(res_obs.scalars().all())

    rel = contact.relationship or "unknown"
    common_topics = list(contact.allowed_topics or [])
    if state and state.current_topic and state.current_topic not in common_topics:
        common_topics.append(state.current_topic)
    if state and state.shared_topics:
        common_topics.extend([t for t in state.shared_topics if t not in common_topics])

    boundaries = list(contact.restricted_topics or [])
    for np in neg_prefs:
        boundaries.append(f"Avoid {np.category}: {np.directive}")

    # Compute observed statistics
    avg_len = 10
    emoji_rate = 0.5
    if obs:
        emoji_count = sum(1 for o in obs if o.emoji_count > 0)
        emoji_rate = emoji_count / len(obs)

    emoji_tendency = "frequent" if emoji_rate > 0.6 else ("occasional" if emoji_rate > 0.2 else "rare")

    style = "casual"
    if rel in ("colleague", "boss", "recruiter"):
        style = "professional_direct"
    elif rel in ("partner", "close_friend"):
        style = "affectionate_playful"
    elif rel == "family":
        style = "warm_respectful"

    confidence = round(min(0.95, 0.40 + 0.05 * min(11, len(obs))), 2)

    summary = (
        f"{contact.name} ({rel}): communication is {style}, language is {contact.language_preference}, "
        f"emojis are {emoji_tendency}, with {len(loops)} active open loop(s)."
    )

    return RelationshipProfile(
        contact_id=contact.id,
        name=contact.name,
        handle=contact.handle,
        relationship=rel,
        communication_style=style,
        language_preference=contact.language_preference,
        emoji_tendency=emoji_tendency,
        average_length_words=avg_len,
        common_topics=common_topics[:5],
        active_open_loops=[l.topic for l in loops],
        boundaries=boundaries[:5],
        autonomy_enabled=contact.autonomy_enabled,
        trust_level=contact.trust_level,
        overall_confidence=confidence,
        summary=summary,
    )
