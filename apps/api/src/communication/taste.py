"""Personal Taste & Relevance Model.

Maintains an evidence-weighted graph of Morice's genuine interests, projects,
preferences, and topics to ensure conversational relevance without fabricating
unsubstantiated claims.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import PersonalTaste

logger = logging.getLogger(__name__)

# Foundational observable taste seeds from Morice's real history
DEFAULT_TASTE_SEEDS = [
    ("project", "Book-Ed", 0.95, "Campus textbook & coursebook peer-to-peer marketplace startup."),
    ("project", "ARIA", 0.98, "Autonomous personal AI executive agent and communication partner."),
    ("topic", "XAUUSD / Gold Trading", 0.88, "Automated algorithms, quantitative models, macro gold trends."),
    ("topic", "Sustainable Finance", 0.90, "Green investments, ESG frameworks, climate economics."),
    ("topic", "Software Architecture", 0.92, "Python, FastAPI, event queues, autonomous AI systems."),
    ("interest", "Fitness & Diet", 0.82, "Gym workouts, cutting wanga (carbs like ugali/rice), protein nutrition."),
    ("food", "KFC & Kuku", 0.78, "Casual favorite food banter with close friends."),
    ("faith", "Spiritual Growth", 0.85, "Biblical discussions, fasting, mutual prayer encouragement."),
]


async def ensure_taste_seeds(session: AsyncSession) -> None:
    """Ensure baseline observable tastes are seeded in the database."""
    for category, item, affinity, notes in DEFAULT_TASTE_SEEDS:
        stmt = select(PersonalTaste).where(PersonalTaste.item == item)
        res = await session.execute(stmt)
        existing = res.scalar_one_or_none()
        if not existing:
            taste = PersonalTaste(
                category=category,
                item=item,
                affinity=affinity,
                evidence_count=5,
                context_notes=notes,
                last_observed_at=datetime.now(timezone.utc),
            )
            session.add(taste)
    await session.commit()


async def record_taste_signal(
    session: AsyncSession,
    *,
    item: str,
    category: str = "topic",
    delta_affinity: float = 0.05,
    context: str = "",
) -> PersonalTaste:
    """Record an interaction signal that reinforces or adjusts a taste affinity."""
    stmt = select(PersonalTaste).where(PersonalTaste.item.ilike(item))
    res = await session.execute(stmt)
    taste = res.scalar_one_or_none()

    now = datetime.now(timezone.utc)
    if taste is None:
        taste = PersonalTaste(
            category=category,
            item=item,
            affinity=max(-1.0, min(1.0, 0.5 + delta_affinity)),
            evidence_count=1,
            context_notes=context[:200],
            last_observed_at=now,
        )
        session.add(taste)
    else:
        taste.affinity = max(-1.0, min(1.0, taste.affinity + delta_affinity))
        taste.evidence_count += 1
        taste.last_observed_at = now
        if context:
            taste.context_notes = context[:200]

    await session.commit()
    return taste


async def build_taste_context_block(
    session: AsyncSession,
    current_topic: str = "",
    limit: int = 4,
) -> str:
    """Construct a brief contextual grounding block of Morice's authentic tastes and projects."""
    await ensure_taste_seeds(session)

    stmt = (
        select(PersonalTaste)
        .where(PersonalTaste.affinity > 0.4)
        .order_by(PersonalTaste.evidence_count.desc(), PersonalTaste.affinity.desc())
        .limit(limit)
    )
    res = await session.execute(stmt)
    tastes = list(res.scalars().all())

    if not tastes:
        return ""

    lines = ["Relevant Observable Preferences & Projects of Morice:"]
    for t in tastes:
        lines.append(f"- {t.item} ({t.category}): {t.context_notes} (Affinity: {t.affinity:.2f})")
    return "\n".join(lines)
