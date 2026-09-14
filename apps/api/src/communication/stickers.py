"""Sticker recommendation system.

Learns when Morice's communication context warrants a sticker reaction
(celebrations, funny banter, loving sibling teasing) without spamming
unsolicited media or sending stickers to formal contacts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class StickerCategory(str, Enum):
    CELEBRATION = "celebration"
    HUMOR_BANTER = "humor_banter"
    AFFECTION = "affection"
    DISBELIEF = "disbelief"
    FEASTING = "feasting"
    PRAYER = "prayer"


@dataclass(frozen=True)
class StickerRecommendation:
    category: StickerCategory
    tag: str
    confidence: float
    reason: str
    suggested_caption: str = ""


# Relationships where stickers are culturally and socially acceptable for Morice
ALLOWED_STICKER_RELATIONSHIPS = {"partner", "friend", "family"}


def recommend_sticker(
    message: str,
    relationship: str,
    tone: str,
) -> StickerRecommendation | None:
    """Recommend a sticker reaction if the social context and tone justify it."""
    rel = relationship.lower().strip()
    if rel not in ALLOWED_STICKER_RELATIONSHIPS:
        return None  # Never recommend stickers to academic, recruiter, or mentor contacts

    text = message.lower().strip()

    # 1. Celebration (scholarship, graduation, exam success, birthday)
    if any(w in text for w in {"hongera", "scholarship", "admission", "birthday", "congrats", "umepata"}):
        return StickerRecommendation(
            category=StickerCategory.CELEBRATION,
            tag="celebration_dance",
            confidence=0.85,
            reason="Celebratory milestone or positive accomplishment detected.",
            suggested_caption="Hongera sana! 🎉",
        )

    # 2. Feasting / Food banter (kuku, nyama, msosi, kfc)
    if any(w in text for w in {"kuku", "msosi", "chakula", "kfc", "zinger", "samaki", "parachichi"}):
        return StickerRecommendation(
            category=StickerCategory.FEASTING,
            tag="food_craving",
            confidence=0.75,
            reason="Food and dining banter between close relations.",
            suggested_caption="Mambo ya msosi hayo 😋",
        )

    # 3. Playful humor / disbelief (drama queen, jau, michuzi, hahaha)
    if any(w in text for w in {"dramatic", "jau", "michuzi", "wacha we", "kunitibafy", "wahuni"}):
        return StickerRecommendation(
            category=StickerCategory.HUMOR_BANTER,
            tag="funny_tease",
            confidence=0.80,
            reason="Playful banter or dramatic teasing.",
            suggested_caption="Wee acha tu 😂",
        )

    # 4. Spiritual gratitude / prayer
    if any(w in text for w in {"maombi", "kufunga", "mungu ni mwema", "ubarikiwe"}):
        return StickerRecommendation(
            category=StickerCategory.PRAYER,
            tag="prayer_hands",
            confidence=0.78,
            reason="Spiritual reflection or mutual prayer encouragement.",
            suggested_caption="Ameen 🙏🏼",
        )

    return None
