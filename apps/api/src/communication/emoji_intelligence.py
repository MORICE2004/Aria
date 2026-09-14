"""Emoji intelligence: modeling empirical emoji behavior rather than generic AI decoration.

Calculates:
  P(emoji | contact, context)
  P(emoji_type | tone, relationship)
  multi-emoji frequency & standalone emoji rates

Ensures ARIA stays true to Morice's real emoji repertoire (😂, 🥰, 🙏🏼, ❤️, 🔥, 🥹, 🤣)
and refrains from using emojis where Morice uses none.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

_EMOJI_PATTERN = re.compile(
    r"(?:[\U0001f300-\U0001faff]|[\U00002600-\U000027bf]|[\U0001f1e6-\U0001f1ff])"
    r"(?:[\ufe00-\ufe0f]|\U0001f3fb|\U0001f3fc|\U0001f3fd|\U0001f3fe|\U0001f3ff)?"
    r"(?:\u200d(?:[\U0001f300-\U0001faff]|[\U00002600-\U000027bf]|[\U0001f1e6-\U0001f1ff])(?:[\ufe00-\ufe0f]|\U0001f3fb|\U0001f3fc|\U0001f3fd|\U0001f3fe|\U0001f3ff)?)*"
)


def extract_emojis(text: str) -> list[str]:
    """Extract individual emojis from text in order of appearance, preserving modifiers."""
    return _EMOJI_PATTERN.findall(text)


@dataclass(frozen=True)
class EmojiDistribution:
    sample_size: int
    p_emoji: float
    multi_emoji_rate: float
    standalone_emoji_rate: float
    frequent_emojis: list[tuple[str, int]] = field(default_factory=list)

    def prompt_guidance(self) -> str:
        """Construct prompt instructions reflecting empirical emoji behavior."""
        if self.sample_size < 5:
            return "Emoji usage: Natural and occasional."

        pct = round(self.p_emoji * 100)
        if pct < 8:
            return f"EMOJI RULE: Rarely or never use emojis (observed rate {pct}%). Keep reply text-only."

        top_3 = ", ".join(e for e, _ in self.frequent_emojis[:4])
        multi_note = "Occasional multiple emojis allowed" if self.multi_emoji_rate > 0.15 else "Single emoji only"
        return (
            f"EMOJI GUIDANCE: Observed emoji probability is {pct}%. {multi_note}.\n"
            f"Preferred emojis from Morice's repertoire: {top_3}."
        )


def analyze_emojis(messages: list[str]) -> EmojiDistribution:
    """Derive precise empirical emoji metrics from real writing samples."""
    texts = [m.strip() for m in messages if m and m.strip()]
    if not texts:
        return EmojiDistribution(
            sample_size=0,
            p_emoji=0.2,
            multi_emoji_rate=0.05,
            standalone_emoji_rate=0.02,
            frequent_emojis=[("😂", 1), ("🙏🏼", 1)],
        )

    emoji_msgs = 0
    multi_msgs = 0
    standalone_msgs = 0
    counts: Counter[str] = Counter()

    for t in texts:
        found = extract_emojis(t)
        if found:
            emoji_msgs += 1
            for em in found:
                counts[em] += 1
            if len(found) >= 2:
                multi_msgs += 1
            # Standalone check: only emoji and whitespace
            stripped = re.sub(_EMOJI_PATTERN, "", t).strip()
            if not stripped:
                standalone_msgs += 1

    n = len(texts)
    return EmojiDistribution(
        sample_size=n,
        p_emoji=round(emoji_msgs / n, 3),
        multi_emoji_rate=round(multi_msgs / max(1, emoji_msgs), 3),
        standalone_emoji_rate=round(standalone_msgs / max(1, emoji_msgs), 3),
        frequent_emojis=counts.most_common(10),
    )
