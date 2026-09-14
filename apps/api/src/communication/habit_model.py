"""Behavioral Habit Model with Exponential Recency Weighting.

Models Morice's conversational habits across 20 discrete behaviors:
1. answer_immediately
2. delay
3. ignore (silence)
4. react
5. ask_followup
6. make_joke
7. tease
8. comfort
9. give_advice
10. change_topic
11. continue_topic
12. introduce_topic
13. end_conversation
14. reopen_conversation
15. split_message
16. send_one_message
17. use_emoji
18. use_sticker
19. switch_language
20. stay_in_same_language

Conditioned formula:
P(habit | contact, relationship, topic)
Separates long-term pattern from recent pattern using exponential recency decay:
w_i = exp(-lambda * delta_days), preventing short-term anomalies from wiping out long-term learning.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import BehavioralHabit, Contact

logger = logging.getLogger(__name__)

# Recency half-life parameter (lambda corresponding to ~14 days half-life)
# ln(2) / 14 ~= 0.0495
_DECAY_LAMBDA = 0.0495


class ConversationalHabit(str, Enum):
    ANSWER_IMMEDIATELY = "answer_immediately"
    DELAY = "delay"
    IGNORE = "ignore"
    REACT = "react"
    ASK_FOLLOWUP = "ask_followup"
    MAKE_JOKE = "make_joke"
    TEASE = "tease"
    COMFORT = "comfort"
    GIVE_ADVICE = "give_advice"
    CHANGE_TOPIC = "change_topic"
    CONTINUE_TOPIC = "continue_topic"
    INTRODUCE_TOPIC = "introduce_topic"
    END_CONVERSATION = "end_conversation"
    REOPEN_CONVERSATION = "reopen_conversation"
    SPLIT_MESSAGE = "split_message"
    SEND_ONE_MESSAGE = "send_one_message"
    USE_EMOJI = "use_emoji"
    USE_STICKER = "use_sticker"
    SWITCH_LANGUAGE = "switch_language"
    STAY_IN_SAME_LANGUAGE = "stay_in_same_language"


# Baseline long-term habit probabilities (prior defaults)
DEFAULT_HABIT_PRIORS: dict[str, float] = {
    ConversationalHabit.ANSWER_IMMEDIATELY.value: 0.60,
    ConversationalHabit.DELAY.value: 0.40,
    ConversationalHabit.IGNORE.value: 0.15,
    ConversationalHabit.REACT.value: 0.35,
    ConversationalHabit.ASK_FOLLOWUP.value: 0.25,
    ConversationalHabit.MAKE_JOKE.value: 0.30,
    ConversationalHabit.TEASE.value: 0.20,
    ConversationalHabit.COMFORT.value: 0.15,
    ConversationalHabit.GIVE_ADVICE.value: 0.20,
    ConversationalHabit.CHANGE_TOPIC.value: 0.15,
    ConversationalHabit.CONTINUE_TOPIC.value: 0.85,
    ConversationalHabit.INTRODUCE_TOPIC.value: 0.20,
    ConversationalHabit.END_CONVERSATION.value: 0.20,
    ConversationalHabit.REOPEN_CONVERSATION.value: 0.10,
    ConversationalHabit.SPLIT_MESSAGE.value: 0.25,
    ConversationalHabit.SEND_ONE_MESSAGE.value: 0.75,
    ConversationalHabit.USE_EMOJI.value: 0.55,
    ConversationalHabit.USE_STICKER.value: 0.05,
    ConversationalHabit.SWITCH_LANGUAGE.value: 0.45,
    ConversationalHabit.STAY_IN_SAME_LANGUAGE.value: 0.55,
}


@dataclass(frozen=True)
class HabitEstimation:
    habit_type: str
    probability: float
    recent_trend: float
    long_term_baseline: float
    confidence: float
    sample_count: int
    rationale: str


def compute_recency_weight(last_observed_at: datetime, now: datetime | None = None) -> float:
    """Calculate exponential time-decay weight based on elapsed days."""
    if now is None:
        now = datetime.now(timezone.utc)
    if last_observed_at.tzinfo is None:
        last_observed_at = last_observed_at.replace(tzinfo=timezone.utc)

    delta_days = max(0.0, (now - last_observed_at).total_seconds() / 86400.0)
    return math.exp(-_DECAY_LAMBDA * delta_days)


async def record_habit_observation(
    session: AsyncSession,
    *,
    habit_type: str | ConversationalHabit,
    scope_type: str = "global",  # global | relationship | contact | topic
    scope_value: str = "",
    increment: int = 1,
) -> BehavioralHabit:
    """Record an observed habit occurrence and update recency weighting."""
    h_type = habit_type.value if isinstance(habit_type, ConversationalHabit) else habit_type
    now = datetime.now(timezone.utc)

    stmt = select(BehavioralHabit).where(
        BehavioralHabit.habit_type == h_type,
        BehavioralHabit.scope_type == scope_type,
        BehavioralHabit.scope_value == scope_value,
    )
    res = await session.execute(stmt)
    habit = res.scalar_one_or_none()

    if habit is None:
        habit = BehavioralHabit(
            habit_type=h_type,
            scope_type=scope_type,
            scope_value=scope_value,
            count=increment,
            recent_count=increment,
            recency_weight=1.0,
            confidence=0.45,
            last_observed_at=now,
        )
        session.add(habit)
    else:
        decay = compute_recency_weight(habit.last_observed_at, now)
        habit.recent_count = int(habit.recent_count * decay) + increment
        habit.count += increment
        habit.recency_weight = round(min(2.0, habit.recency_weight * decay + 0.1 * increment), 3)
        habit.confidence = round(min(0.95, 0.40 + 0.05 * min(11, habit.count)), 2)
        habit.last_observed_at = now

    await session.commit()
    return habit


async def estimate_habit_probability(
    session: AsyncSession,
    *,
    habit_type: str | ConversationalHabit,
    contact_id: str | None = None,
    relationship: str = "friend",
    topic: str = "",
) -> HabitEstimation:
    """Compute context-conditioned probability with recency decay."""
    h_type = habit_type.value if isinstance(habit_type, ConversationalHabit) else habit_type
    baseline = DEFAULT_HABIT_PRIORS.get(h_type, 0.50)

    # Gather evidence across scopes: contact > relationship > global
    scopes_to_query = [("global", "")]
    if relationship and relationship != "unknown":
        scopes_to_query.append(("relationship", relationship))
    if contact_id:
        scopes_to_query.append(("contact", contact_id))

    total_evidence = 0
    recent_evidence = 0.0

    for s_type, s_val in scopes_to_query:
        stmt = select(BehavioralHabit).where(
            BehavioralHabit.habit_type == h_type,
            BehavioralHabit.scope_type == s_type,
            BehavioralHabit.scope_value == s_val,
        )
        res = await session.execute(stmt)
        h = res.scalar_one_or_none()
        if h:
            weight = 2.0 if s_type == "contact" else (1.5 if s_type == "relationship" else 1.0)
            total_evidence += h.count
            decay = compute_recency_weight(h.last_observed_at)
            recent_evidence += h.recent_count * decay * weight

    if total_evidence == 0:
        return HabitEstimation(
            habit_type=h_type,
            probability=baseline,
            recent_trend=baseline,
            long_term_baseline=baseline,
            confidence=0.35,
            sample_count=0,
            rationale=f"Default baseline prior for {h_type}.",
        )

    confidence = round(min(0.95, 0.40 + 0.04 * min(14, total_evidence)), 2)
    # Blend baseline with recent trend
    trend_factor = min(1.0, recent_evidence / max(1.0, total_evidence * 0.4))
    prob = round(min(0.98, max(0.02, 0.35 * baseline + 0.65 * trend_factor)), 2)

    return HabitEstimation(
        habit_type=h_type,
        probability=prob,
        recent_trend=round(trend_factor, 2),
        long_term_baseline=baseline,
        confidence=confidence,
        sample_count=total_evidence,
        rationale=f"Conditioned on {total_evidence} habit observations with exponential recency decay.",
    )


async def get_top_habits_profile(
    session: AsyncSession,
    contact_id: str | None = None,
    relationship: str = "friend",
    limit: int = 6,
) -> list[HabitEstimation]:
    """Retrieve top ranked habit tendencies for a contact or relationship."""
    habits_to_check = [
        ConversationalHabit.CONTINUE_TOPIC,
        ConversationalHabit.USE_EMOJI,
        ConversationalHabit.SWITCH_LANGUAGE,
        ConversationalHabit.SEND_ONE_MESSAGE,
        ConversationalHabit.MAKE_JOKE,
        ConversationalHabit.REACT,
        ConversationalHabit.ASK_FOLLOWUP,
        ConversationalHabit.IGNORE,
    ]
    results = []
    for h in habits_to_check:
        est = await estimate_habit_probability(session, habit_type=h, contact_id=contact_id, relationship=relationship)
        results.append(est)

    results.sort(key=lambda x: x.probability, reverse=True)
    return results[:limit]
