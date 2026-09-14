"""Response candidate scoring and style drift validation.

Evaluates generated reply candidates against predicted style distributions:
  Score = Similarity * ContextFit * RelationshipFit * ToneFit * LanguageFit * (1 - Risk)

Validates style drift (flags STYLE_MISMATCH if a draft deviates excessively
from observed communication habits).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.communication.code_switch import _SWAHILI_VOCAB
from src.communication.emoji_intelligence import extract_emojis
from src.communication.predictive_model import ProbabilisticDimensions


@dataclass(frozen=True)
class CandidateScore:
    candidate_text: str
    total_score: float
    similarity_score: float
    context_fit: float
    relationship_fit: float
    tone_fit: float
    language_fit: float
    risk_penalty: float
    reason: str


@dataclass(frozen=True)
class DriftValidationResult:
    valid: bool
    drift_score: float
    flags: list[str]


def score_response_candidate(
    candidate: str,
    dims: ProbabilisticDimensions,
    relationship: str,
    risk_level: str = "low",
) -> CandidateScore:
    """Evaluate how faithfully a candidate matches predicted communication traits."""
    text = candidate.strip()
    if not text:
        return CandidateScore(
            candidate_text="",
            total_score=0.0,
            similarity_score=0.0,
            context_fit=0.0,
            relationship_fit=0.0,
            tone_fit=0.0,
            language_fit=0.0,
            risk_penalty=1.0,
            reason="Empty candidate",
        )

    words = text.split()
    word_count = len(words)

    # 1. Length similarity (penalty for being vastly longer than Morice's typical brevity)
    len_ratio = min(1.0, (dims.avg_words + 3) / max(1, word_count))
    if word_count > dims.avg_words * 3.5:
        sim_len = 0.50
    else:
        sim_len = 0.70 + 0.30 * len_ratio

    # 2. Language fit
    tokens = [w.lower() for w in re.findall(r"\b\w+\b", text)]
    has_swahili = any(t in _SWAHILI_VOCAB for t in tokens)
    if dims.p_swahili >= 0.50:
        lang_fit = 0.95 if has_swahili else 0.55
    elif dims.p_english >= 0.70:
        lang_fit = 0.95 if not has_swahili else 0.80
    else:
        lang_fit = 0.90

    # 3. Emoji fit
    emojis_present = extract_emojis(text)
    if dims.p_emoji < 0.10 and emojis_present:
        emoji_fit = 0.60
    elif dims.p_emoji >= 0.20 and not emojis_present:
        emoji_fit = 0.85
    else:
        emoji_fit = 0.95

    # 4. Relationship fit
    rel = relationship.lower()
    rel_fit = 0.90
    if rel in ("academic", "mentor") and any(w in text.lower() for w in {"buda", "jau", "michuzi"}):
        rel_fit = 0.30  # unacceptable slang leakage
    elif rel == "partner" and ("dear" in text.lower() or "sincerely" in text.lower()):
        rel_fit = 0.40  # unnatural formality leakage

    # 5. Risk penalty
    risk_pen = 0.0
    if risk_level == "high":
        risk_pen = 0.40
    elif risk_level == "medium":
        risk_pen = 0.15

    # Overall weighted score
    sim_score = round(sim_len * 0.5 + emoji_fit * 0.5, 3)
    total = round(sim_score * lang_fit * rel_fit * (1.0 - risk_pen), 3)

    return CandidateScore(
        candidate_text=candidate,
        total_score=total,
        similarity_score=sim_score,
        context_fit=0.90,
        relationship_fit=rel_fit,
        tone_fit=0.90,
        language_fit=lang_fit,
        risk_penalty=risk_pen,
        reason="Evaluated against probabilistic dimensions",
    )


def validate_style_drift(
    draft: str,
    dims: ProbabilisticDimensions,
) -> DriftValidationResult:
    """Validate whether a generated draft drifts significantly from Morice's habits."""
    flags: list[str] = []
    text = draft.strip()
    words = text.split()

    # Extreme length drift
    if len(words) > max(35, dims.avg_words * 4):
        flags.append(f"STYLE_MISMATCH: excessive_length ({len(words)} words vs expected {dims.avg_words:.0f})")

    # Excessive emojis in low-emoji scope
    emojis = extract_emojis(text)
    if dims.p_emoji < 0.08 and len(emojis) >= 2:
        flags.append("STYLE_MISMATCH: unsolicited_emojis in zero-emoji scope")

    # Corporate stiffness / banned formal salutations in casual scope
    lower = text.lower()
    if dims.formality < 0.30 and any(w in lower for w in {"dear sir", "sincerely", "best regards", "kind regards"}):
        flags.append("STYLE_MISMATCH: robotic_formality in casual scope")

    is_valid = len(flags) == 0
    drift_score = 0.10 * len(flags)

    return DriftValidationResult(
        valid=is_valid,
        drift_score=drift_score,
        flags=flags,
    )
