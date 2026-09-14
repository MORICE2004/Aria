"""ARIA 'Would Morice Do This?' Behavioral Consistency Validator.

Evaluates whether an intended action and draft reply are consistent with Morice's
empirically observed behavior in similar contexts.

Protects against:
- Uncharacteristic questions when Morice would make a direct statement or stay silent
- Excessive verbosity or essay-like responses in casual messaging
- Inappropriate formality or lack of expected code-switching
- Violations of active negative preferences / past corrections
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.behavior_model import (
    BehavioralIntent,
    BehavioralProbabilityVector,
    BehavioralStrategy,
)
from src.models import Contact, NegativePreference

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConsistencyVerdict:
    is_consistent: bool
    confidence: float
    violations: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    autonomy_downgrade_recommended: bool = False

    def summary(self) -> str:
        if self.is_consistent:
            return f"Consistent with Morice's observed behavior (confidence={self.confidence:.2f})"
        return f"Behavioral inconsistency detected: {'; '.join(self.violations)}"


async def validate_behavioral_consistency(
    session: AsyncSession,
    *,
    contact: Contact,
    incoming_text: str,
    candidate_reply: str,
    intent: BehavioralIntent,
    probs: BehavioralProbabilityVector,
    strategy: BehavioralStrategy,
) -> ConsistencyVerdict:
    """Evaluate candidate response against learned behavioral patterns and negative preferences."""
    violations: list[str] = []
    recommendations: list[str] = []
    downgrade: bool = False

    clean_reply = candidate_reply.strip()
    words = clean_reply.split()
    word_count = len(words)
    relationship = (getattr(contact, "relationship", "friend") or "friend").lower()

    # 1. Question consistency check
    has_question = "?" in candidate_reply
    if has_question and probs.question_probability < 0.15:
        violations.append(
            f"Candidate asks a question (prob={probs.question_probability:.2f}), "
            "where Morice typically answers directly or closes the turn."
        )
        recommendations.append("Remove question mark and trailing prompt.")
        downgrade = True

    # 2. Strategy adherence check
    if strategy == BehavioralStrategy.DIRECT_REPLY and has_question:
        violations.append("Strategy was DIRECT_REPLY but candidate included a question.")
        recommendations.append("Make a direct statement without prompting back.")

    if strategy == BehavioralStrategy.SILENCE and candidate_reply.strip():
        violations.append("Strategy was SILENCE but a text reply was generated.")
        recommendations.append("Suppress sending; maintain natural silence.")
        downgrade = True

    # 3. Verbosity and Length Check
    # Close friends normally receive concise bursts (3 to 18 words)
    if relationship in ("friend", "close_friend", "partner") and word_count > 30:
        violations.append(f"Candidate reply is unusually verbose for a {relationship} ({word_count} words).")
        recommendations.append("Condense to 1 or 2 concise conversational sentences.")
        downgrade = True

    # 4. Check Active Negative Preferences from Database
    stmt = (
        select(NegativePreference)
        .where(
            NegativePreference.is_active == True,
            (NegativePreference.contact_id == contact.id) | (NegativePreference.contact_id == None),
        )
    )
    res = await session.execute(stmt)
    negatives = list(res.scalars().all())

    lower_reply = candidate_reply.lower()
    for neg in negatives:
        directive = neg.directive.lower()
        if "too formal" in directive and any(w in lower_reply for w in ("certainly", "regards", "sincerely", "assist")):
            violations.append(f"Negative preference violated: '{neg.directive}'")
            downgrade = True
        elif "don't ask" in directive and has_question:
            violations.append(f"Negative preference violated: '{neg.directive}'")
            downgrade = True
        elif "too much english" in directive and not any(w in lower_reply for w in ("sawa", "poa", "fiti", "mambo", "bro", "ndio", "yangu")):
            violations.append(f"Negative preference violated: '{neg.directive}'")
            downgrade = True

    # 5. Tone & Relationship Consistency
    if relationship in ("boss", "recruiter", "academic") and any(
        w in lower_reply for w in ("mwayaa", "kijiweni", "bro", "mambo vipi", "😂")
    ):
        violations.append(f"Inappropriate casual slang or laughing emoji for professional contact ({relationship}).")
        recommendations.append("Use professional, polite tone.")
        downgrade = True

    # Compute verdict
    is_consistent = len(violations) == 0
    confidence = round(max(0.2, 1.0 - (0.25 * len(violations))), 2)

    return ConsistencyVerdict(
        is_consistent=is_consistent,
        confidence=confidence,
        violations=violations,
        recommendations=recommendations,
        autonomy_downgrade_recommended=downgrade,
    )
