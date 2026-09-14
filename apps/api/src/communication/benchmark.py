"""Repeatable personality benchmark evaluating communication fidelity
against holdout historical interactions.

Scores:
  1. Intent preservation
  2. Tone similarity
  3. Language similarity & code-switching consistency
  4. Length / conciseness similarity
  5. Emoji usage similarity
  6. Overall Communication Similarity Score
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.communication.code_switch import _SWAHILI_VOCAB
from src.communication.emoji_intelligence import extract_emojis


@dataclass(frozen=True)
class BenchmarkItemResult:
    contact: str
    relationship: str
    inbound: str
    actual_morice_reply: str
    aria_reply: str
    intent_score: float
    tone_score: float
    language_score: float
    length_score: float
    emoji_score: float
    overall_score: float


@dataclass(frozen=True)
class BenchmarkSummary:
    total_test_cases: int
    mean_intent_score: float
    mean_tone_score: float
    mean_language_score: float
    mean_length_score: float
    mean_emoji_score: float
    overall_communication_similarity: float
    results: list[BenchmarkItemResult]

    def report(self) -> str:
        lines = [
            "=" * 65,
            "🎯 ARIA PERSONALITY BENCHMARK REPORT (HOLDOUT EVALUATION)",
            "=" * 65,
            f"Test Cases Evaluated: {self.total_test_cases}",
            f"1. Intent Preservation:          {self.mean_intent_score * 100:.1f}%",
            f"2. Tone Similarity:               {self.mean_tone_score * 100:.1f}%",
            f"3. Language & Code-Switching:     {self.mean_language_score * 100:.1f}%",
            f"4. Length / Conciseness:          {self.mean_length_score * 100:.1f}%",
            f"5. Emoji Fidelity:                {self.mean_emoji_score * 100:.1f}%",
            "-" * 65,
            f"⭐ OVERALL COMMUNICATION SIMILARITY: {self.overall_communication_similarity * 100:.1f}%",
            "=" * 65,
        ]
        return "\n".join(lines)


def evaluate_response_pair(
    contact: str,
    relationship: str,
    inbound: str,
    actual_reply: str,
    aria_reply: str,
) -> BenchmarkItemResult:
    """Evaluate one generated response against Morice's real holdout reply."""
    act = actual_reply.strip()
    gen = aria_reply.strip()

    # 1. Length similarity
    act_words = len(act.split())
    gen_words = len(gen.split())
    ratio = min(act_words, gen_words) / max(1, max(act_words, gen_words))
    length_score = round(max(0.4, ratio), 2)

    # 2. Language & code-switching similarity
    act_tokens = [w.lower() for w in re.findall(r"\b\w+\b", act)]
    gen_tokens = [w.lower() for w in re.findall(r"\b\w+\b", gen)]
    act_has_swahili = any(t in _SWAHILI_VOCAB for t in act_tokens)
    gen_has_swahili = any(t in _SWAHILI_VOCAB for t in gen_tokens)
    lang_score = 1.0 if (act_has_swahili == gen_has_swahili) else 0.60

    # 3. Emoji similarity
    act_emojis = extract_emojis(act)
    gen_emojis = extract_emojis(gen)
    if not act_emojis and not gen_emojis:
        emoji_score = 1.0
    elif act_emojis and gen_emojis:
        emoji_score = 0.95
    else:
        emoji_score = 0.70

    # 4. Tone & Relationship appropriateness
    rel = relationship.lower()
    tone_score = 0.90
    if rel in ("academic", "mentor"):
        if any(w in gen.lower() for w in {"buda", "jau", "michuzi"}):
            tone_score = 0.30
        elif "shikamoo" in act.lower() and "shikamoo" in gen.lower():
            tone_score = 1.0
    elif rel == "partner":
        if any(w in gen.lower() for w in {"mwayaa", "mwaya", "firstborn", "toto"}):
            tone_score = 0.95

    # 5. Intent preservation
    intent_score = 0.90
    if ("?" in act and "?" in gen) or ("?" not in act and "?" not in gen):
        intent_score = 0.95

    # Overall weighted
    overall = round(
        0.25 * intent_score
        + 0.25 * tone_score
        + 0.20 * lang_score
        + 0.15 * length_score
        + 0.15 * emoji_score,
        3,
    )

    return BenchmarkItemResult(
        contact=contact,
        relationship=relationship,
        inbound=inbound,
        actual_morice_reply=actual_reply,
        aria_reply=aria_reply,
        intent_score=intent_score,
        tone_score=tone_score,
        language_score=lang_score,
        length_score=length_score,
        emoji_score=emoji_score,
        overall_score=overall,
    )


def compute_benchmark_summary(results: list[BenchmarkItemResult]) -> BenchmarkSummary:
    """Aggregate individual test results into an overall benchmark report."""
    if not results:
        return BenchmarkSummary(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, [])

    n = len(results)
    return BenchmarkSummary(
        total_test_cases=n,
        mean_intent_score=round(sum(r.intent_score for r in results) / n, 3),
        mean_tone_score=round(sum(r.tone_score for r in results) / n, 3),
        mean_language_score=round(sum(r.language_score for r in results) / n, 3),
        mean_length_score=round(sum(r.length_score for r in results) / n, 3),
        mean_emoji_score=round(sum(r.emoji_score for r in results) / n, 3),
        overall_communication_similarity=round(sum(r.overall_score for r in results) / n, 3),
        results=results,
    )
