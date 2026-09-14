"""Autonomy Graduation Engine.

Evaluates contact readiness for increased autonomous permissions based on empirical reliability:
- Communication confidence (style stability)
- Behavior confidence (action prediction accuracy)
- Context confidence (topic and momentum certainty)
- Relationship confidence (known relationship category)
- Historical correction rate (frequency of Morice editing or overriding drafts)
- Risk level (professional or high-stakes contacts have higher threshold)
- Autonomy reliability score

Prevents premature or dangerous autonomous expansion.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import (
    Contact,
    LearningEvent,
    ShadowEvaluation,
    BehavioralObservation,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraduationEvaluation:
    contact_id: str
    contact_name: str
    relationship: str
    current_autonomy: bool
    current_trust_level: str

    communication_confidence: float
    behavior_confidence: float
    relationship_confidence: float
    historical_correction_rate: float
    autonomy_reliability: float
    risk_level: str  # low | medium | high | extreme

    ready_for_elevation: bool
    recommendation: str


async def evaluate_autonomy_readiness(
    session: AsyncSession,
    contact: Contact,
) -> GraduationEvaluation:
    """Evaluate whether a contact qualifies for an autonomy elevation recommendation."""
    # 1. Total observed behaviors
    stmt_obs = select(BehavioralObservation).where(BehavioralObservation.contact_id == contact.id)
    res_obs = await session.execute(stmt_obs)
    obs_count = len(res_obs.scalars().all())

    # 2. Evaluations and corrections
    stmt_events = select(LearningEvent).where(LearningEvent.contact_id == contact.id)
    res_events = await session.execute(stmt_events)
    events = list(res_events.scalars().all())

    total_events = len(events)
    edits = sum(1 for e in events if e.kind == "edited")
    correction_rate = (edits / total_events) if total_events > 0 else 0.0

    # 3. Shadow evaluations divergence
    stmt_shadow = select(ShadowEvaluation).where(ShadowEvaluation.contact_id == contact.id)
    res_shadow = await session.execute(stmt_shadow)
    shadows = list(res_shadow.scalars().all())

    mean_div = (sum(s.divergence_score for s in shadows) / len(shadows)) if shadows else 0.20
    behavior_conf = round(max(0.0, 1.0 - mean_div), 2)
    comm_conf = round(min(0.95, 0.45 + 0.05 * min(10, obs_count)), 2)

    rel = contact.relationship or "unknown"
    rel_conf = 0.90 if rel in ("friend", "close_friend", "partner", "family") else 0.50

    # Risk level determination
    if rel in ("boss", "recruiter", "client"):
        risk_level = "high"
    elif rel == "colleague":
        risk_level = "medium"
    elif rel in ("friend", "close_friend", "partner", "family"):
        risk_level = "low"
    else:
        risk_level = "high"

    # Reliability formula
    reliability = round(
        0.30 * comm_conf
        + 0.30 * behavior_conf
        + 0.20 * (1.0 - correction_rate)
        + 0.20 * (0.90 if risk_level == "low" else (0.60 if risk_level == "medium" else 0.30)),
        2
    )

    ready = (
        obs_count >= 10
        and correction_rate <= 0.25
        and reliability >= 0.75
        and risk_level in ("low", "medium")
        and not contact.autonomy_enabled
    )

    if ready:
        recommendation = (
            f"Ready for autonomy: {contact.name} has {obs_count} verified observations with low correction rate "
            f"({correction_rate * 100:.1f}%) and high reliability ({reliability * 100:.0f}%)."
        )
    elif contact.autonomy_enabled:
        recommendation = f"Autonomy is already active ({reliability * 100:.0f}% reliability)."
    else:
        reasons = []
        if obs_count < 10:
            reasons.append(f"needs more observations ({obs_count}/10)")
        if correction_rate > 0.25:
            reasons.append(f"correction rate too high ({correction_rate * 100:.1f}%)")
        if risk_level == "high":
            reasons.append("high-risk relationship requires manual oversight")
        recommendation = f"Not ready for autonomy: {', '.join(reasons)}."

    return GraduationEvaluation(
        contact_id=contact.id,
        contact_name=contact.name,
        relationship=rel,
        current_autonomy=contact.autonomy_enabled,
        current_trust_level=contact.trust_level,
        communication_confidence=comm_conf,
        behavior_confidence=behavior_conf,
        relationship_confidence=rel_conf,
        historical_correction_rate=round(correction_rate, 2),
        autonomy_reliability=reliability,
        risk_level=risk_level,
        ready_for_elevation=ready,
        recommendation=recommendation,
    )
