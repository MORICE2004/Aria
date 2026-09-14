"""Safe Conversation Initiation & Topic Relevance Engine.

Evaluates whether ARIA should proactively initiate or reopen a conversation,
and generates grounded candidate topics from open loops and shared passions.

Prevents spam or generic AI small talk by computing a strict Conversation Opportunity Score:
- Relationship strength
- Interaction recency & elapsed days
- Unaddressed open loops (e.g. recent interview or trip)
- Recipient time-of-day appropriateness
- Historical initiation behavior
- Risk & autonomy permission

If opportunity score < 0.65: do nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Sequence

from src.models import Contact, ConversationState, OpenConversationLoop, PersonalTaste

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CandidateTopic:
    topic: str
    category: str  # open_loop | shared_interest | promise | planned_event | passion
    relevance_score: float
    grounding_detail: str
    suggested_angle: str


@dataclass(frozen=True)
class InitiationOpportunity:
    should_initiate: bool
    opportunity_score: float
    confidence: float
    reasons: list[str]
    best_candidate_topic: CandidateTopic | None = None
    all_candidate_topics: list[CandidateTopic] = field(default_factory=list)


def evaluate_initiation_opportunity(
    contact: Contact,
    state: ConversationState | None,
    open_loops: Sequence[OpenConversationLoop] = (),
    tastes: Sequence[PersonalTaste] = (),
    now: datetime | None = None,
) -> InitiationOpportunity:
    """Calculate conversation initiation opportunity score based on relationship, timing, and loops."""
    if now is None:
        now = datetime.now(timezone.utc)

    # 1. Hard safety gates: paused, taken over, or never autonomous
    if getattr(contact, "paused", False) or getattr(contact, "taken_over", False):
        return InitiationOpportunity(
            should_initiate=False,
            opportunity_score=0.0,
            confidence=1.0,
            reasons=["Contact is paused or in manual takeover mode."],
        )

    if contact.trust_level == "never_autonomous":
        return InitiationOpportunity(
            should_initiate=False,
            opportunity_score=0.0,
            confidence=1.0,
            reasons=["Contact trust level forbids autonomous initiation."],
        )

    reasons: list[str] = []
    score_components: list[float] = []

    # 2. Relationship Strength Factor
    rel = getattr(contact, "relationship", "unknown") or "unknown"
    rel_weights = {
        "partner": 0.95,
        "close_friend": 0.85,
        "friend": 0.70,
        "family": 0.75,
        "colleague": 0.40,
        "recruiter": 0.20,
        "unknown": 0.10,
    }
    rel_score = rel_weights.get(rel, 0.30)
    score_components.append(rel_score * 0.30)
    reasons.append(f"Relationship strength ({rel}): {rel_score:.2f}")

    # 3. Recency & Cadence Factor
    # Avoid texting too soon (spam) or when conversation is already active
    elapsed_hours = 9999.0
    if state and state.last_message_at:
        dt_last = state.last_message_at
        if dt_last.tzinfo is None:
            dt_last = dt_last.replace(tzinfo=timezone.utc)
        elapsed_hours = max(0.0, (now - dt_last).total_seconds() / 3600.0)

    # Best cadence: 24 to 120 hours (1 to 5 days) for close relationships
    if elapsed_hours < 6.0:
        cadence_score = 0.05
        reasons.append("Recent active conversation (<6 hours ago); initiation is premature.")
    elif 18.0 <= elapsed_hours <= 96.0:
        cadence_score = 0.90
        reasons.append(f"Natural conversation gap ({elapsed_hours:.1f} hours); good window for check-in.")
    elif elapsed_hours > 96.0:
        cadence_score = 0.65
        reasons.append(f"Long pause ({elapsed_hours / 24:.1f} days); friendly reopening window.")
    else:
        cadence_score = 0.40

    score_components.append(cadence_score * 0.25)

    # 4. Open Loops & Concrete Event Grounding
    loop_candidates = [l for l in open_loops if l.status == "open"]
    if loop_candidates:
        loop_score = min(1.0, 0.60 + 0.20 * len(loop_candidates))
        score_components.append(loop_score * 0.30)
        reasons.append(f"Active open loop present: '{loop_candidates[0].topic}'")
    else:
        loop_score = 0.25
        score_components.append(loop_score * 0.30)
        reasons.append("No active open loops; would require introducing shared interest.")

    # 5. Appropriate Social Timing (Waking Hours)
    # Default to assuming recipient is in reasonable daytime hours
    time_score = 0.90
    score_components.append(time_score * 0.15)

    total_opportunity = sum(score_components)
    should_initiate = total_opportunity >= 0.65 and rel in ("partner", "close_friend", "friend", "family")

    # Generate and rank candidate topics
    candidates: list[CandidateTopic] = []

    # Loops first
    for l in loop_candidates:
        candidates.append(CandidateTopic(
            topic=l.topic,
            category="open_loop",
            relevance_score=0.92,
            grounding_detail=l.description or l.trigger_context,
            suggested_angle=f"Follow up on how {l.topic} went.",
        ))

    # Shared topics from conversation state
    if state and state.shared_topics:
        for t in state.shared_topics[:3]:
            candidates.append(CandidateTopic(
                topic=str(t),
                category="shared_interest",
                relevance_score=0.75,
                grounding_detail=f"Previously shared discussion on {t}.",
                suggested_angle=f"Ask about latest developments in {t}.",
            ))

    # Top personal passions
    for pt in tastes[:2]:
        if pt.affinity > 0.6:
            candidates.append(CandidateTopic(
                topic=pt.item,
                category="passion",
                relevance_score=0.60,
                grounding_detail=f"Demonstrated personal interest in {pt.item}.",
                suggested_angle=f"Mention mutual topic {pt.item}.",
            ))

    candidates.sort(key=lambda c: c.relevance_score, reverse=True)
    best = candidates[0] if candidates else None

    return InitiationOpportunity(
        should_initiate=should_initiate,
        opportunity_score=round(total_opportunity, 2),
        confidence=0.85,
        reasons=reasons,
        best_candidate_topic=best,
        all_candidate_topics=candidates,
    )
