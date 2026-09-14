"""ARIA Negative Preferences Engine.

Learns and stores what Morice does NOT like or do (negative feedback, style corrections,
explicit constraints) to ensure ARIA avoids repetitive mistakes.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import NegativePreference

logger = logging.getLogger(__name__)


async def record_negative_preference(
    session: AsyncSession,
    *,
    directive: str,
    category: str = "tone",
    scope_type: str = "global",
    scope_value: str = "",
    situation: str = "",
    contact_id: str | None = None,
    weight: float = 1.0,
    source: str = "user_correction",
) -> NegativePreference:
    """Add or reinforce an explicit negative constraint with granular scoping."""
    clean_dir = directive.strip()
    if contact_id and not scope_value and scope_type == "contact":
        scope_value = contact_id

    stmt = select(NegativePreference).where(
        NegativePreference.directive.ilike(clean_dir),
        NegativePreference.scope_type == scope_type,
        NegativePreference.scope_value == scope_value,
        NegativePreference.is_active == True,
    )
    res = await session.execute(stmt)
    existing = res.scalar_one_or_none()

    if existing:
        existing.weight = min(3.0, existing.weight + 0.5)
        await session.commit()
        logger.info("Reinforced negative preference: '%s' (weight=%.1f)", clean_dir, existing.weight)
        return existing

    pref = NegativePreference(
        category=category,
        directive=clean_dir,
        scope_type=scope_type,
        scope_value=scope_value,
        situation=situation,
        contact_id=contact_id,
        weight=weight,
        source=source,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )
    session.add(pref)
    await session.commit()
    logger.info("Recorded new negative preference: '%s' (scope=%s:%s)", clean_dir, scope_type, scope_value)
    return pref


async def get_active_negative_preferences(
    session: AsyncSession,
    contact_id: str | None = None,
    relationship: str | None = None,
    topic: str | None = None,
) -> list[NegativePreference]:
    """Retrieve active negative preferences applicable to this contact, relationship, topic, or globally."""
    if contact_id and not relationship:
        c = await session.get(Contact, contact_id)
        if c and c.relationship and c.relationship != "unknown":
            relationship = c.relationship

    stmt = select(NegativePreference).where(NegativePreference.is_active == True)
    res = await session.execute(stmt)
    all_active = list(res.scalars().all())

    matched = []
    for p in all_active:
        # Match global
        if p.scope_type == "global":
            matched.append(p)
        # Match contact
        elif p.scope_type == "contact" and contact_id and (p.scope_value == contact_id or p.contact_id == contact_id):
            matched.append(p)
        # Match relationship
        elif p.scope_type == "relationship" and relationship and p.scope_value == relationship:
            matched.append(p)
        # Match topic
        elif p.scope_type == "topic" and topic and p.scope_value.lower() == topic.lower():
            matched.append(p)
        # Legacy fallback
        elif not p.scope_type and (p.contact_id == contact_id or p.contact_id is None):
            matched.append(p)

    matched.sort(key=lambda x: x.weight, reverse=True)
    return matched


async def build_negative_constraints_block(
    session: AsyncSession,
    contact_id: str | None = None,
    relationship: str | None = None,
    topic: str | None = None,
) -> str:
    """Build a prompt constraint block enforcing learned negative preferences."""
    prefs = await get_active_negative_preferences(session, contact_id=contact_id, relationship=relationship, topic=topic)
    if not prefs:
        return ""

    lines = ["*** NEGATIVE CONSTRAINTS (WHAT MORICE DOES NOT DO) ***"]
    for p in prefs[:8]:
        lines.append(f"- DO NOT: {p.directive}")
    return "\n".join(lines)


async def deactivate_preference(session: AsyncSession, preference_id: str) -> bool:
    """Deactivate or remove a negative preference."""
    pref = await session.get(NegativePreference, preference_id)
    if pref:
        pref.is_active = False
        await session.commit()
        return True
    return False
