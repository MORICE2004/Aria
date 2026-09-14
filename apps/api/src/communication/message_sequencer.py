"""Message structure and sequencing intelligence.

Models whether Morice sends a single consolidated message or multiple rapid
short bubbles (e.g. 'bro' + 'uko wapi?' vs 'Bro, uko wapi?').

Learns:
  P(message_split | relationship, context)
"""

from __future__ import annotations

import re


def analyze_splitting_rate(messages: list[str]) -> float:
    """Estimate how often messages represent split short phrases (< 4 words)."""
    texts = [m.strip() for m in messages if m and m.strip()]
    if not texts:
        return 0.3
    short_msgs = sum(1 for t in texts if len(t.split()) <= 3)
    return round(short_msgs / len(texts), 3)


def sequence_message(draft: str, split_prob: float) -> list[str]:
    """Convert a drafted response into 1 to 3 natural message bubbles if split_prob warrants it.

    If split_prob is low (formal/professional/long explanatory), returns [draft].
    If split_prob is high (casual/banter/multi-sentence), splits on punctuation boundaries.
    """
    clean = draft.strip()
    if not clean:
        return []

    # If splitting probability is low, maintain single message bubble
    if split_prob < 0.40 or len(clean.split()) <= 5:
        return [clean]

    # Split on sentence boundaries (period, question mark, exclamation, or newline)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", clean) if s.strip()]
    if len(sentences) <= 1:
        # Check if there's a comma split for greeting + question (e.g. "mambo vipi, nimeshafika")
        parts = [p.strip() for p in clean.split(",") if p.strip()]
        if len(parts) == 2 and len(parts[0].split()) <= 3:
            return parts
        return [clean]

    # Return up to 3 sequenced bubbles
    return sentences[:3]
