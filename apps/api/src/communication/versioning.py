"""ARIA Personality & Behavior Versioning Engine.

Maintains versioned snapshots of communication and behavioral profiles with
safe rollback support to prevent bad learning events from permanently corrupting ARIA.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import PersonalityVersion, StylePattern, PersonalTaste, NegativePreference

logger = logging.getLogger(__name__)


async def create_version_snapshot(
    session: AsyncSession,
    *,
    version_tag: str,
    changes_summary: str,
    benchmark_score: float = 0.0,
    source: str = "automated",
) -> PersonalityVersion:
    """Capture a full snapshot of Morice's learned communication and behavioral state."""
    # Capture style patterns
    res_style = await session.execute(select(StylePattern))
    styles = [
        {
            "dimension": s.dimension,
            "scope": s.scope,
            "value": s.value,
            "confidence": s.confidence,
            "evidence_count": s.evidence_count,
        }
        for s in res_style.scalars().all()
    ]

    # Capture personal tastes
    res_taste = await session.execute(select(PersonalTaste))
    tastes = [
        {
            "category": t.category,
            "item": t.item,
            "affinity": t.affinity,
            "evidence_count": t.evidence_count,
        }
        for t in res_taste.scalars().all()
    ]

    # Capture negative preferences
    res_neg = await session.execute(select(NegativePreference).where(NegativePreference.is_active == True))
    negatives = [
        {
            "category": n.category,
            "directive": n.directive,
            "weight": n.weight,
        }
        for n in res_neg.scalars().all()
    ]

    snapshot = {
        "styles": styles,
        "tastes": tastes,
        "negatives": negatives,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    # Deactivate previous active version
    await session.execute(
        update(PersonalityVersion).values(is_active=False)
    )

    ver = PersonalityVersion(
        version=version_tag,
        changes_summary=changes_summary,
        benchmark_score=benchmark_score,
        evidence_count=len(styles) + len(tastes),
        source=source,
        is_active=True,
        state_snapshot=snapshot,
        created_at=datetime.now(timezone.utc),
    )
    session.add(ver)
    await session.commit()
    logger.info("Saved personality version snapshot: %s (%s)", version_tag, changes_summary)
    return ver


async def list_versions(session: AsyncSession, limit: int = 10) -> list[PersonalityVersion]:
    """Retrieve history of saved personality versions."""
    stmt = select(PersonalityVersion).order_by(PersonalityVersion.created_at.desc()).limit(limit)
    res = await session.execute(stmt)
    return list(res.scalars().all())


async def rollback_to_version(session: AsyncSession, version_tag: str) -> bool:
    """Safely restore learned communication state to a previous version snapshot."""
    stmt = select(PersonalityVersion).where(PersonalityVersion.version == version_tag)
    res = await session.execute(stmt)
    target = res.scalar_one_or_none()

    if not target or not target.state_snapshot:
        logger.warning("Cannot rollback: version %s not found or empty snapshot", version_tag)
        return False

    snapshot = target.state_snapshot
    styles = snapshot.get("styles", [])
    tastes = snapshot.get("tastes", [])

    # Restore style patterns
    for s_data in styles:
        stmt_s = select(StylePattern).where(
            StylePattern.dimension == s_data["dimension"],
            StylePattern.scope == s_data["scope"],
        )
        res_s = await session.execute(stmt_s)
        existing_s = res_s.scalar_one_or_none()
        if existing_s:
            existing_s.value = s_data["value"]
            existing_s.confidence = s_data["confidence"]
            existing_s.evidence_count = s_data["evidence_count"]
        else:
            session.add(
                StylePattern(
                    dimension=s_data["dimension"],
                    scope=s_data["scope"],
                    value=s_data["value"],
                    confidence=s_data["confidence"],
                    evidence_count=s_data["evidence_count"],
                    source="restored",
                )
            )

    # Set target version as active
    await session.execute(update(PersonalityVersion).values(is_active=False))
    target.is_active = True
    await session.commit()
    logger.info("Successfully rolled back personality state to %s", version_tag)
    return True
