"""Open Conversation Loops Manager.

Identifies, stores, and resolves open conversation threads (upcoming plans, exams,
job interviews, promised files/updates) to enable natural topic continuation
without robotic timestamp referencing.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import OpenConversationLoop

logger = logging.getLogger(__name__)

# Patterns that signal an open loop / future follow-up opportunity
LOOP_PATTERNS = [
    (r"\b(interview|usaili)\b", "Job Interview / Usaili", 2),
    (r"\b(assignment|paper|thesis|dissertation)\b", "Academic Assignment / Paper", 3),
    (r"\b(mtihani|exam|test|ue)\b", "Exam / Test", 3),
    (r"\b(safari|travel|ndege|airport|arusha|mwanza|zanzibar|mbeya)\b", "Travel / Safari", 3),
    (r"\b(kazi mpya|new job|office)\b", "New Job / Work Project", 4),
    (r"\b(pitch|presentation|proposal)\b", "Pitch / Presentation", 2),
    (r"\b(hospital|daktari|mgonjwa|umeme|kugua)\b", "Health / Checkup", 2),
]


async def extract_and_record_loop(
    session: AsyncSession,
    *,
    contact_id: str,
    message_text: str,
) -> OpenConversationLoop | None:
    """Detect if a message contains an upcoming event or open loop, and record it."""
    lower = message_text.lower()

    for pattern, topic_name, followup_days in LOOP_PATTERNS:
        if re.search(pattern, lower):
            # Check if there is already an active open loop for this topic
            stmt = select(OpenConversationLoop).where(
                OpenConversationLoop.contact_id == contact_id,
                OpenConversationLoop.topic == topic_name,
                OpenConversationLoop.status == "open",
            )
            res = await session.execute(stmt)
            existing = res.scalar_one_or_none()
            if existing:
                return existing

            loop = OpenConversationLoop(
                contact_id=contact_id,
                topic=topic_name,
                description=message_text[:300],
                trigger_context=message_text[:200],
                status="open",
                expected_followup_after=datetime.now(timezone.utc) + timedelta(days=followup_days),
            )
            session.add(loop)
            await session.commit()
            logger.info("Recorded open conversation loop for contact %s: %s", contact_id, topic_name)
            return loop

    return None


async def get_active_open_loops(
    session: AsyncSession,
    contact_id: str,
    limit: int = 3,
) -> list[OpenConversationLoop]:
    """Retrieve currently unresolved open loops for a contact."""
    stmt = (
        select(OpenConversationLoop)
        .where(
            OpenConversationLoop.contact_id == contact_id,
            OpenConversationLoop.status == "open",
        )
        .order_by(OpenConversationLoop.created_at.desc())
        .limit(limit)
    )
    res = await session.execute(stmt)
    return list(res.scalars().all())


async def mark_loop_resolved(session: AsyncSession, loop_id: str) -> None:
    """Mark an open conversation loop as resolved."""
    stmt = select(OpenConversationLoop).where(OpenConversationLoop.id == loop_id)
    res = await session.execute(stmt)
    loop = res.scalar_one_or_none()
    if loop:
        loop.status = "resolved"
        loop.resolved_at = datetime.now(timezone.utc)
        await session.commit()
