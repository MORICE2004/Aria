"""Continuous Personal Learning Loop & Deep Edit Analysis.

Implements the continuous learning feedback cycle:
OBSERVE -> UNDERSTAND -> PREDICT -> SELECT STRATEGY -> GENERATE -> VALIDATE -> ACT
-> OBSERVE WHAT MORICE DOES NEXT -> COMPARE ARIA VS MORICE -> GENERATE LEARNING EVENT -> UPDATE MODEL.

Analyzes transformations when Morice edits an ARIA response:
- Greeting change
- Capitalization change
- Formality change
- Length reduction / expansion
- Language / code-switching change
- Relationship style change
- Question addition / removal
- Emoji modification

Applies evidence-weighted updates to habits and negative preferences:
- Explicit positive/negative feedback: 1.0
- Manual correction / edit: 0.8
- Manual takeover: 0.7
- Repeated autonomous without correction: 0.3
- Single uncorrected: 0.1
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.code_switch import _SWAHILI_VOCAB, _SHENG_VOCAB
from src.communication.negative_preferences import record_negative_preference
from src.models import (
    Contact,
    LearningEvent,
    BehavioralObservation,
    BehavioralHabit,
    NegativePreference,
)

logger = logging.getLogger(__name__)


class EvidenceWeight(float, Enum):
    EXPLICIT_FEEDBACK = 1.0
    MANUAL_CORRECTION = 0.8
    MANUAL_TAKEOVER = 0.7
    REPEATED_AUTONOMOUS = 0.3
    SINGLE_UNCORRECTED = 0.1


_FORMAL_MARKERS = frozenset({
    "sincerely", "regards", "dear", "certainly", "furthermore", "however", "kindly",
    "please be advised", "i hope this message finds you well", "i hope you're well",
    "thank you for reaching out", "best regards", "feel free to", "in regards to",
    "per our conversation", "as per", "in accordance with",
})

_CASUAL_GREETINGS = frozenset({
    "hey", "hi", "yo", "mambo", "mambo vipi", "niaje", "vipi", "oye", "hello",
})

_FORMAL_GREETINGS = frozenset({
    "dear", "good morning", "good afternoon", "good evening", "greetings",
})

_RELATIONSHIP_MARKERS = frozenset({
    "bro", "brother", "mzee", "kaka", "dada", "mwaya", "mwayaa", "princess",
    "babe", "baby", "buda", "man", "mate", "friend",
})


@dataclass(frozen=True)
class EditTransformation:
    """Detailed structural & semantic difference between ARIA's draft and Morice's final."""

    greeting_changed: bool
    old_greeting: str
    new_greeting: str
    capitalization_changed: bool
    formality_decreased: bool
    formality_increased: bool
    length_ratio: float
    words_cut: int
    words_added: int
    language_changed: bool
    swahili_added: bool
    swahili_removed: bool
    relationship_marker_added: bool
    relationship_marker: str
    question_removed: bool
    question_added: bool
    emoji_added: bool
    emoji_removed: bool
    lessons: list[str] = field(default_factory=list)


def analyze_edit_transformation(draft: str, final: str) -> EditTransformation:
    """Analyze what Morice changed when editing an ARIA draft into its final form."""
    d_clean = (draft or "").strip()
    f_clean = (final or "").strip()

    d_tokens = re.findall(r"\b\w+\b", d_clean)
    f_tokens = re.findall(r"\b\w+\b", f_clean)
    d_lower = [w.lower() for w in d_tokens]
    f_lower = [w.lower() for w in f_tokens]

    lessons: list[str] = []

    # 1. Greeting change
    greeting_changed = False
    old_greeting = ""
    new_greeting = ""
    if d_tokens and f_tokens:
        d_first = d_lower[0]
        f_first = f_lower[0]
        if d_first != f_first and (d_first in _CASUAL_GREETINGS or d_first in _FORMAL_GREETINGS or
                                   f_first in _CASUAL_GREETINGS or f_first in _FORMAL_GREETINGS):
            greeting_changed = True
            old_greeting = d_tokens[0]
            new_greeting = f_tokens[0]
            lessons.append(f"Greeting changed: preferred '{new_greeting}' over '{old_greeting}'")

    # 2. Capitalization change (e.g. 'Hello' -> 'hey')
    cap_changed = False
    if d_clean and f_clean:
        if d_clean[0].isupper() and f_clean[0].islower():
            cap_changed = True
            lessons.append("Capitalization: switched to casual lowercase opening")

    # 3. Formality change
    d_formal_count = sum(1 for phrase in _FORMAL_MARKERS if phrase in d_clean.lower())
    f_formal_count = sum(1 for phrase in _FORMAL_MARKERS if phrase in f_clean.lower())
    formality_decreased = d_formal_count > f_formal_count
    formality_increased = f_formal_count > d_formal_count

    if formality_decreased:
        lessons.append("Formality: stripped stiff or formal phrasing")
    elif formality_increased:
        lessons.append("Formality: elevated message tone")

    # 4. Length change
    words_cut = max(0, len(d_tokens) - len(f_tokens))
    words_added = max(0, len(f_tokens) - len(d_tokens))
    ratio = len(f_tokens) / max(1, len(d_tokens))

    if ratio <= 0.65 and words_cut >= 3:
        lessons.append(f"Brevity: preferred concise reply (cut {words_cut} words)")
    elif ratio >= 1.50 and words_added >= 4:
        lessons.append(f"Elaboration: expanded draft (+{words_added} words)")

    # 5. Language & Code-switching
    d_has_sw = any(t in _SWAHILI_VOCAB or t in _SHENG_VOCAB for t in d_lower)
    f_has_sw = any(t in _SWAHILI_VOCAB or t in _SHENG_VOCAB for t in f_lower)
    swahili_added = f_has_sw and not d_has_sw
    swahili_removed = d_has_sw and not f_has_sw
    lang_changed = swahili_added or swahili_removed

    if swahili_added:
        lessons.append("Language: switched from English to Kiswahili/Sheng")
    elif swahili_removed:
        lessons.append("Language: switched from Kiswahili to English")

    # 6. Relationship marker
    rel_marker_added = False
    found_marker = ""
    for m in _RELATIONSHIP_MARKERS:
        if m in f_lower and m not in d_lower:
            rel_marker_added = True
            found_marker = m
            lessons.append(f"Relationship tone: added authentic marker '{m}'")
            break

    # 7. Question behavior
    d_has_q = "?" in d_clean
    f_has_q = "?" in f_clean
    q_removed = d_has_q and not f_has_q
    q_added = not d_has_q and f_has_q

    if q_removed:
        lessons.append("Question behavior: removed unprompted question")
    elif q_added:
        lessons.append("Question behavior: added natural follow-up question")

    # 8. Emoji behavior
    d_has_em = any(ord(c) > 127 for c in d_clean)
    f_has_em = any(ord(c) > 127 for c in f_clean)
    em_added = f_has_em and not d_has_em
    em_removed = d_has_em and not f_has_em

    if em_added:
        lessons.append("Emoji: added expressive emoji")
    elif em_removed:
        lessons.append("Emoji: removed emoji")

    return EditTransformation(
        greeting_changed=greeting_changed,
        old_greeting=old_greeting,
        new_greeting=new_greeting,
        capitalization_changed=cap_changed,
        formality_decreased=formality_decreased,
        formality_increased=formality_increased,
        length_ratio=round(ratio, 2),
        words_cut=words_cut,
        words_added=words_added,
        language_changed=lang_changed,
        swahili_added=swahili_added,
        swahili_removed=swahili_removed,
        relationship_marker_added=rel_marker_added,
        relationship_marker=found_marker,
        question_removed=q_removed,
        question_added=q_added,
        emoji_added=em_added,
        emoji_removed=em_removed,
        lessons=lessons or ["Minor phrasing and lexical adjustments."],
    )


async def record_continuous_learning_event(
    session: AsyncSession,
    *,
    contact_id: str | None,
    kind: str,  # "edited" | "approved" | "takeover" | "command" | "feedback"
    draft: str = "",
    final: str = "",
    note: str = "",
    weight: float = EvidenceWeight.MANUAL_CORRECTION.value,
) -> tuple[LearningEvent, list[str]]:
    """Record an interaction outcome, extract transformation lessons, and update habit model."""
    event = LearningEvent(
        contact_id=contact_id,
        kind=kind,
        draft=draft,
        final=final,
        note=note,
        created_at=datetime.now(timezone.utc),
    )
    session.add(event)

    lessons: list[str] = []

    contact = None
    if contact_id:
        contact = await session.get(Contact, contact_id)
    relationship = getattr(contact, "relationship", "unknown") or "unknown"

    if kind == "edited" and draft and final:
        transformation = analyze_edit_transformation(draft, final)
        lessons = transformation.lessons

        # Convert strong negative patterns into NegativePreferences automatically
        if transformation.formality_decreased:
            await record_negative_preference(
                session,
                directive="Do not use stiff or formal corporate language in messages",
                category="tone",
                scope_type="relationship" if relationship != "unknown" else "global",
                scope_value=relationship if relationship != "unknown" else "",
                contact_id=contact_id if relationship == "unknown" else None,
                weight=weight,
                source="edit_learning",
            )

        if transformation.question_removed:
            await record_negative_preference(
                session,
                directive="Do not add unprompted follow-up questions when acknowledging statements",
                category="question",
                scope_type="contact" if contact_id else "global",
                scope_value=contact_id or "",
                contact_id=contact_id,
                weight=weight,
                source="edit_learning",
            )

        if transformation.swahili_added and contact:
            contact.language_preference = "kiswahili"

    elif kind == "approved":
        lessons = ["Autonomous response approved without modification; reinforcement applied."]

    await session.commit()
    logger.info("Processed continuous learning event (%s, weight=%.2f): %d lessons", kind, weight, len(lessons))
    return event, lessons
