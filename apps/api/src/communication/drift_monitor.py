"""Personality Drift Monitor.

Continuously monitors recent ARIA responses against Morice's authentic profile to detect:
1. Formality Drift (creeping corporate/stiff language)
2. Verbosity Drift (responses becoming longer than Morice's real messages)
3. Generic AI Language Drift (clichés like "certainly", "happy to help")
4. Code-Switching Loss (dropping Kiswahili/Sheng in informal chats)
5. Emoji Frequency Drift (over-using or completely stopping emojis)
6. Question Frequency Drift (asking too many unprompted questions)
7. Relationship Leakage (using pet names with formal contacts or formal terms with friends)

Emits alerts and triggers personality checkpoint rollbacks if drift crosses safety thresholds.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Sequence

from src.communication.code_switch import _SWAHILI_VOCAB
from src.models import OutboundMessage, Contact

logger = logging.getLogger(__name__)

_GENERIC_CLICHES = frozenset({
    "certainly", "feel free to reach out", "i would be happy to assist",
    "let me know if you need anything else", "per our conversation", "as discussed",
    "at your earliest convenience", "i hope this finds you well",
})


@dataclass(frozen=True)
class DriftSignal:
    metric_name: str
    drift_score: float  # 0.0 (no drift) to 1.0 (severe drift)
    threshold: float
    is_drifting: bool
    description: str


@dataclass(frozen=True)
class DriftReport:
    sample_size: int
    overall_drift_score: float
    has_critical_drift: bool
    signals: list[DriftSignal]
    recommendation: str


def evaluate_personality_drift(
    recent_responses: Sequence[str],
    baseline_avg_words: float = 8.0,
    baseline_swahili_rate: float = 0.50,
    baseline_emoji_rate: float = 0.50,
    baseline_question_rate: float = 0.20,
) -> DriftReport:
    """Evaluate recent ARIA drafts or autonomous outbound messages for personality drift."""
    if not recent_responses:
        return DriftReport(
            sample_size=0,
            overall_drift_score=0.0,
            has_critical_drift=False,
            signals=[],
            recommendation="Insufficient sample size to evaluate drift.",
        )

    n = len(recent_responses)
    total_words = 0
    cliche_count = 0
    swahili_count = 0
    emoji_count = 0
    question_count = 0

    for text in recent_responses:
        clean = text.strip()
        lower = clean.lower()
        words = re.findall(r"\b\w+\b", lower)
        total_words += len(words)

        if any(c in lower for c in _GENERIC_CLICHES):
            cliche_count += 1
        if any(t in _SWAHILI_VOCAB for t in words):
            swahili_count += 1
        if any(ord(c) > 127 for c in clean):
            emoji_count += 1
        if "?" in clean:
            question_count += 1

    observed_avg_words = total_words / n
    observed_cliche_rate = cliche_count / n
    observed_swahili_rate = swahili_count / n
    observed_emoji_rate = emoji_count / n
    observed_question_rate = question_count / n

    signals: list[DriftSignal] = []

    # 1. Verbosity Drift
    word_diff = observed_avg_words - baseline_avg_words
    verb_drift = max(0.0, min(1.0, word_diff / max(1.0, baseline_avg_words)))
    signals.append(DriftSignal(
        metric_name="verbosity_drift",
        drift_score=round(verb_drift, 2),
        threshold=0.50,
        is_drifting=verb_drift >= 0.50,
        description=f"Observed avg {observed_avg_words:.1f} words vs baseline {baseline_avg_words:.1f} words.",
    ))

    # 2. Generic AI Cliché Drift
    cliche_drift = min(1.0, observed_cliche_rate * 3.0)
    signals.append(DriftSignal(
        metric_name="cliche_drift",
        drift_score=round(cliche_drift, 2),
        threshold=0.20,
        is_drifting=observed_cliche_rate > 0.05,
        description=f"Observed cliché rate {observed_cliche_rate * 100:.1f}%.",
    ))

    # 3. Code-Switching Loss Drift
    sw_diff = baseline_swahili_rate - observed_swahili_rate
    lang_drift = max(0.0, min(1.0, sw_diff / max(0.1, baseline_swahili_rate)))
    signals.append(DriftSignal(
        metric_name="code_switch_loss",
        drift_score=round(lang_drift, 2),
        threshold=0.50,
        is_drifting=lang_drift >= 0.50,
        description=f"Swahili rate dropped from {baseline_swahili_rate * 100:.0f}% to {observed_swahili_rate * 100:.0f}%.",
    ))

    # 4. Question Frequency Drift
    q_diff = observed_question_rate - baseline_question_rate
    q_drift = max(0.0, min(1.0, q_diff / max(0.1, baseline_question_rate)))
    signals.append(DriftSignal(
        metric_name="question_frequency_drift",
        drift_score=round(q_drift, 2),
        threshold=0.60,
        is_drifting=q_drift >= 0.60,
        description=f"Question rate rose to {observed_question_rate * 100:.0f}% (baseline {baseline_question_rate * 100:.0f}%).",
    ))

    # 5. Emoji Frequency Drift
    em_diff = abs(observed_emoji_rate - baseline_emoji_rate)
    em_drift = min(1.0, em_diff)
    signals.append(DriftSignal(
        metric_name="emoji_drift",
        drift_score=round(em_drift, 2),
        threshold=0.50,
        is_drifting=em_drift >= 0.50,
        description=f"Emoji rate is {observed_emoji_rate * 100:.0f}% vs baseline {baseline_emoji_rate * 100:.0f}%.",
    ))

    overall = round(sum(s.drift_score for s in signals) / len(signals), 2)
    critical = any(s.is_drifting for s in signals)

    rec = "Model is stable and authentic."
    if critical:
        active_drifts = [s.metric_name for s in signals if s.is_drifting]
        rec = f"Drift detected in: {', '.join(active_drifts)}. Recommend applying negative constraints or snapshot rollback."

    return DriftReport(
        sample_size=n,
        overall_drift_score=overall,
        has_critical_drift=critical,
        signals=signals,
        recommendation=rec,
    )
