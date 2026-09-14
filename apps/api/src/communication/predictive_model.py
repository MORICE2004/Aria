"""Predictive Communication Model: Modeling Morice's communication as a
probability distribution conditioned on relationship, contact, context, intent,
emotion, and historical evidence.

P(response style | contact, relationship, context, intent, history, language, emotion)

Influences:
  - tone, formality, warmth, humor, directness, seriousness
  - language & code-switching probabilities
  - emoji and sticker probabilities
  - sentence length, lowercase start, and message splitting
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.code_switch import analyze_code_switch, CodeSwitchProfile
from src.communication.emoji_intelligence import analyze_emojis, EmojiDistribution
from src.communication.message_sequencer import analyze_splitting_rate
from src.communication.tone_machine import ToneState, ToneStateMachine
from src.models import Contact, WhatsAppMessage, MemoryItem


@dataclass(frozen=True)
class ProbabilisticDimensions:
    # Stylistic traits (0.0 to 1.0)
    formality: float
    warmth: float
    humor: float
    directness: float
    seriousness: float

    # Language distribution
    p_english: float
    p_swahili: float
    p_sheng: float
    p_code_switch: float

    # Expressive modalities
    p_emoji: float
    p_sticker: float
    p_message_split: float

    # Syntactic rhythm
    avg_words: float
    avg_sentences: float
    lowercase_start_prob: float
    question_prob: float
    exclamation_prob: float

    # Evidence & certainty
    evidence_count: int
    confidence: float
    frequent_emojis: list[tuple[str, int]] = field(default_factory=list)
    common_phrases: list[tuple[str, int]] = field(default_factory=list)


@dataclass(frozen=True)
class PredictiveContext:
    contact_name: str
    relationship: str
    detected_tone: ToneState
    intent: str
    topic: str = ""
    is_recent: bool = True


@dataclass(frozen=True)
class PredictionExplanation:
    contact: str
    relationship: str
    detected_tone: str
    predicted_language: str
    predicted_style: str
    emoji_probability: float
    split_probability: float
    communication_confidence: float
    risk_level: str
    autonomy_status: str

    def as_summary(self) -> str:
        return (
            f"Contact: {self.contact}\n"
            f"Relationship: {self.relationship.capitalize()}\n"
            f"Detected tone: {self.detected_tone.capitalize()}\n"
            f"Language: {self.predicted_language}\n"
            f"Predicted style: {self.predicted_style}\n"
            f"Emoji probability: {round(self.emoji_probability * 100)}%\n"
            f"Message split probability: {round(self.split_probability * 100)}%\n"
            f"Communication confidence: {round(self.communication_confidence * 100)}%\n"
            f"Risk: {self.risk_level.capitalize()}\n"
            f"Autonomy: {self.autonomy_status}"
        )


def _compute_bayesian_confidence(n: int, k: int = 8) -> float:
    """Monotonic confidence curve: n / (n + k). Capped at 0.95."""
    if n <= 0:
        return 0.1
    return round(min(0.95, n / (n + k)), 3)


def derive_probabilistic_dimensions(
    messages: list[str],
    relationship: str = "unknown",
    detected_tone: ToneState = ToneState.CASUAL,
) -> ProbabilisticDimensions:
    """Compute empirical probability distributions from real message history."""
    n = len(messages)
    code_profile = analyze_code_switch(messages)
    emoji_dist = analyze_emojis(messages)
    split_rate = analyze_splitting_rate(messages)

    if n == 0:
        return ProbabilisticDimensions(
            formality=0.4,
            warmth=0.6,
            humor=0.3,
            directness=0.7,
            seriousness=0.3,
            p_english=0.5,
            p_swahili=0.5,
            p_sheng=0.1,
            p_code_switch=0.3,
            p_emoji=0.2,
            p_sticker=0.05,
            p_message_split=0.2,
            avg_words=6.0,
            avg_sentences=1.0,
            lowercase_start_prob=0.5,
            question_prob=0.1,
            exclamation_prob=0.1,
            evidence_count=0,
            confidence=0.1,
        )

    # Calculate syntactic features
    total_words = sum(len(m.split()) for m in messages)
    lower_starts = sum(1 for m in messages if m and m[0].islower())
    questions = sum(1 for m in messages if "?" in m)
    exclamations = sum(1 for m in messages if "!" in m)

    avg_w = round(total_words / max(1, n), 1)
    lower_prob = round(lower_starts / n, 3)
    q_prob = round(questions / n, 3)
    excl_prob = round(exclamations / n, 3)

    # Derive emotional & tone dimensions based on relationship, tone, and observed text
    rel = relationship.lower()
    if rel in ("academic", "recruiter", "boss"):
        formality = 0.85
        warmth = 0.40
        humor = 0.05
        seriousness = 0.85
        sticker_p = 0.0
    elif rel == "mentor":
        formality = 0.65
        warmth = 0.85
        humor = 0.20
        seriousness = 0.70
        sticker_p = 0.05
    elif rel == "partner":
        formality = 0.10
        warmth = 0.95
        humor = 0.60
        seriousness = 0.40
        sticker_p = 0.35
    elif rel == "family":
        formality = 0.15
        warmth = 0.90
        humor = 0.70
        seriousness = 0.35
        sticker_p = 0.30
    elif rel == "friend":
        formality = 0.15
        warmth = 0.75
        humor = 0.80
        seriousness = 0.30
        sticker_p = 0.30
    else:
        formality = 0.50
        warmth = 0.50
        humor = 0.30
        seriousness = 0.50
        sticker_p = 0.10

    # Dynamic tone adjustment: if detected tone is SERIOUS, suppress humor and elevate seriousness
    if detected_tone == ToneState.SERIOUS:
        humor = max(0.0, humor - 0.50)
        seriousness = min(1.0, seriousness + 0.40)
    elif detected_tone in (ToneState.PLAYFUL, ToneState.HUMOROUS):
        humor = min(1.0, humor + 0.25)
        seriousness = max(0.1, seriousness - 0.20)
    elif detected_tone == ToneState.SUPPORTIVE:
        warmth = min(1.0, warmth + 0.30)
        seriousness = min(1.0, seriousness + 0.20)

    conf = _compute_bayesian_confidence(n)

    # Phrases
    phrase_counts: dict[str, int] = {}
    for m in messages:
        words = m.lower().split()
        for i in range(len(words) - 1):
            bi = f"{words[i]} {words[i+1]}"
            if len(bi) >= 5:
                phrase_counts[bi] = phrase_counts.get(bi, 0) + 1
    top_phrases = sorted(phrase_counts.items(), key=lambda kv: -kv[1])[:5]

    return ProbabilisticDimensions(
        formality=round(formality, 2),
        warmth=round(warmth, 2),
        humor=round(humor, 2),
        directness=0.80,
        seriousness=round(seriousness, 2),
        p_english=code_profile.p_english,
        p_swahili=code_profile.p_swahili,
        p_sheng=code_profile.p_sheng,
        p_code_switch=code_profile.p_code_switch,
        p_emoji=emoji_dist.p_emoji,
        p_sticker=round(sticker_p, 2),
        p_message_split=split_rate,
        avg_words=avg_w,
        avg_sentences=1.0,
        lowercase_start_prob=lower_prob,
        question_prob=q_prob,
        exclamation_prob=excl_prob,
        evidence_count=n,
        confidence=conf,
        frequent_emojis=emoji_dist.frequent_emojis[:5],
        common_phrases=top_phrases,
    )


async def predict_communication_style(
    session: AsyncSession,
    contact: Contact | None,
    detected_tone: ToneState = ToneState.CASUAL,
    intent: str = "",
) -> ProbabilisticDimensions:
    """Predict Morice's communication distribution for a specific contact and tone."""
    messages: list[str] = []

    # 1. Contact specific messages
    if contact is not None:
        q = select(WhatsAppMessage.body).where(
            WhatsAppMessage.contact_id == contact.id,
            WhatsAppMessage.direction == "out",
        )
        messages = list((await session.execute(q)).scalars())

    # 2. Relationship fallback if contact evidence is scarce
    relationship = contact.relationship if contact else "unknown"
    if len(messages) < 12 and relationship != "unknown":
        rel_q = (
            select(WhatsAppMessage.body)
            .join(Contact, WhatsAppMessage.contact_id == Contact.id)
            .where(Contact.relationship == relationship, WhatsAppMessage.direction == "out")
        )
        messages.extend((await session.execute(rel_q)).scalars())

    # 3. Global fallback
    if len(messages) < 12:
        glob_q = select(WhatsAppMessage.body).where(WhatsAppMessage.direction == "out").limit(200)
        messages.extend((await session.execute(glob_q)).scalars())

    return derive_probabilistic_dimensions(messages, relationship, detected_tone)


def build_probabilistic_prompt_block(
    dims: ProbabilisticDimensions,
    context: PredictiveContext,
) -> str:
    """Generate structured instructions for the drafting LLM grounded in probabilities."""
    lang_desc = (
        f"Mix English and Kiswahili naturally (P(code-switch)={round(dims.p_code_switch*100)}%)"
        if dims.p_code_switch >= 0.25
        else ("Primary Kiswahili" if dims.p_swahili >= 0.6 else "Primary English")
    )

    emoji_instruction = (
        f"Use emoji if natural (P={round(dims.p_emoji*100)}%); favored: {', '.join(e for e, _ in dims.frequent_emojis[:3])}"
        if dims.p_emoji >= 0.15
        else "Do NOT use emoji (P(emoji) is low in this relationship)"
    )

    case_instruction = (
        "Start lowercase if informal and short"
        if dims.lowercase_start_prob >= 0.30
        else "Standard capitalisation"
    )

    tone_traits = []
    if dims.formality >= 0.6:
        tone_traits.append("Formal/Respectful")
    else:
        tone_traits.append("Informal/Conversational")
    if dims.warmth >= 0.7:
        tone_traits.append("Warm")
    if dims.humor >= 0.5:
        tone_traits.append("Playful/Humorous")
    if dims.seriousness >= 0.6:
        tone_traits.append("Serious/Focused")

    return (
        f"PREDICTED COMMUNICATION MODEL ({context.relationship.upper()} - {context.detected_tone.value.upper()}):\n"
        f"- Tone Traits: {', '.join(tone_traits)} (formality={dims.formality}, warmth={dims.warmth}, humor={dims.humor})\n"
        f"- Target Length: ~{dims.avg_words:.0f} words (concise messaging format)\n"
        f"- Language: {lang_desc}\n"
        f"- Capitalisation: {case_instruction}\n"
        f"- Emoji: {emoji_instruction}\n"
        f"- Intent: {context.intent or 'reply'}\n"
        f"Confidence in this prediction: {round(dims.confidence * 100)}% ({dims.evidence_count} observed messages)"
    )
