"""Shadow Mode 2.0 & Counterfactual Learning Engine.

Compares ARIA candidate actions and drafted texts against Morice's actual manual
responses when he takes over or replies personally. Measures 4 distinct divergence
vectors:
- ACTION DIVERGENCE (e.g. ARIA planned to ASK, Morice chose SILENCE)
- STYLE DIVERGENCE (verbosity, rhythm, tone)
- LANGUAGE DIVERGENCE (English vs Kiswahili vs Code-switch)
- TOPIC DIVERGENCE (continued topic vs shifted topic)

Feeds behavioral observations back into the learning model.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.code_switch import _SWAHILI_VOCAB
from src.models import ShadowEvaluation, BehavioralObservation

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CounterfactualDivergence:
    overall_divergence: float
    action_divergence: float
    style_divergence: float
    language_divergence: float
    topic_divergence: float
    tone_divergence: float = 0.0
    code_switch_divergence: float = 0.0
    length_divergence: float = 0.0
    emoji_divergence: float = 0.0
    question_divergence: float = 0.0
    structure_divergence: float = 0.0
    reasons: list[str] = field(default_factory=list)


def infer_actual_action(actual_text: str) -> str:
    """Infer the conversational action Morice executed from his real text."""
    clean = actual_text.strip()
    if not clean:
        return "silence"

    lower = clean.lower()
    # Emoji / laugh only
    if bool(re.fullmatch(r"([😂🤣😅]|hahaha|lol|haha)+", lower.replace(" ", ""))):
        return "react"

    if "?" in clean:
        return "ask"

    return "reply"


def compute_counterfactual_divergence(
    predicted_action: str,
    candidate_reply: str,
    actual_action: str,
    actual_reply: str,
    context_topic: str = "",
) -> CounterfactualDivergence:
    """Compute detailed multidimensional divergence between ARIA candidate and Morice's real response."""
    reasons: list[str] = []
    p_act = predicted_action.lower().strip() or "reply"
    if p_act == "reply" and "?" in candidate_reply:
        p_act = "ask"
    a_act = actual_action.lower().strip() or infer_actual_action(actual_reply)

    # 1. Action Divergence (0.0 to 1.0)
    if p_act == a_act:
        action_div = 0.0
    elif p_act == "silence" and a_act != "silence":
        action_div = 0.80
        reasons.append(f"Action mismatch: ARIA chose SILENCE, but Morice manually executed {a_act.upper()}.")
    elif p_act != "silence" and a_act == "silence":
        action_div = 0.80
        reasons.append(f"Action mismatch: ARIA planned {p_act.upper()}, but Morice chose SILENCE.")
    elif p_act == "ask" and a_act != "ask":
        action_div = 0.45
        reasons.append("Action mismatch: ARIA asked a question, but Morice answered directly without asking.")
    elif p_act != "ask" and a_act == "ask":
        action_div = 0.40
        reasons.append("Action mismatch: Morice asked a follow-up question where ARIA only made a statement.")
    else:
        action_div = 0.30
        reasons.append(f"Action variation: ARIA={p_act} vs Morice={a_act}.")

    # 2. Style Divergence (0.0 to 1.0)
    cand_words = candidate_reply.strip().split()
    act_words = actual_reply.strip().split()
    len_diff = len(cand_words) - len(act_words)
    style_div = 0.0

    if a_act == "silence" and len(cand_words) > 0:
        style_div += 0.40
        reasons.append("Style: ARIA drafted words when Morice remained silent.")
    elif len_diff > 10:
        style_div += min(0.70, 0.50 + 0.02 * (len_diff - 10))
        reasons.append(f"Style: ARIA was significantly more verbose (+{len_diff} words).")
    elif len_diff < -6:
        style_div += 0.25
        reasons.append("Style: ARIA was more terse than Morice.")

    cand_has_emoji = any(ord(c) > 127 for c in candidate_reply)
    act_has_emoji = any(ord(c) > 127 for c in actual_reply)
    if cand_has_emoji != act_has_emoji:
        style_div += 0.20
        reasons.append(f"Style: Emoji mismatch (ARIA={cand_has_emoji}, Morice={act_has_emoji}).")

    style_div = min(1.0, style_div)

    # 3. Language Divergence (0.0 to 1.0)
    cand_tokens = [w.lower() for w in re.findall(r"\b\w+\b", candidate_reply)]
    act_tokens = [w.lower() for w in re.findall(r"\b\w+\b", actual_reply)]
    cand_has_swahili = any(t in _SWAHILI_VOCAB for t in cand_tokens)
    act_has_swahili = any(t in _SWAHILI_VOCAB for t in act_tokens)

    if cand_has_swahili != act_has_swahili:
        lang_div = 0.60
        reasons.append(
            f"Language: Code-switching mismatch (ARIA={'Swahili/Sheng' if cand_has_swahili else 'English'}, "
            f"Morice={'Swahili/Sheng' if act_has_swahili else 'English'})."
        )
    else:
        lang_div = 0.0

    # 4. Topic Divergence (0.0 to 1.0)
    topic_div = 0.0
    if context_topic and context_topic.lower() != "casual":
        cand_on_topic = any(w in candidate_reply.lower() for w in context_topic.lower().split() if len(w) > 3)
        act_on_topic = any(w in actual_reply.lower() for w in context_topic.lower().split() if len(w) > 3)
        if cand_on_topic != act_on_topic:
            topic_div = 0.40
            reasons.append("Topic: Discrepancy in continuing versus pivoting topic.")

    # 5. Fine-grained divergence vectors
    length_div = round(min(1.0, abs(len(cand_words) - len(act_words)) / max(1, max(len(cand_words), len(act_words)))), 2)
    emoji_div = 0.50 if cand_has_emoji != act_has_emoji else 0.0
    cand_has_q = "?" in candidate_reply
    act_has_q = "?" in actual_reply
    question_div = 0.60 if cand_has_q != act_has_q else 0.0
    if question_div > 0.0:
        reasons.append("Question divergence: discrepancy in asking unprompted question.")

    # Formality / Tone
    cand_formal = any(w in candidate_reply.lower() for w in ("sincerely", "regards", "dear", "certainly", "kindly"))
    act_formal = any(w in actual_reply.lower() for w in ("sincerely", "regards", "dear", "certainly", "kindly"))
    tone_div = 0.50 if cand_formal != act_formal else 0.0
    if tone_div > 0.0:
        reasons.append("Tone divergence: formality level mismatch.")

    # Message structure (split vs single)
    cand_split = candidate_reply.count("\n\n") > 0 or len(cand_words) > 25
    act_split = actual_reply.count("\n\n") > 0 or len(act_words) > 25
    structure_div = 0.40 if cand_split != act_split else 0.0

    code_switch_div = lang_div

    # 6. Base Lexical distance
    cand_set = set(cand_tokens)
    act_set = set(act_tokens)
    overlap = len(cand_set.intersection(act_set))
    union = max(1, len(cand_set.union(act_set)))
    jaccard_dist = 1.0 - (overlap / union)

    overall = (
        0.35 * action_div
        + 0.25 * style_div
        + 0.20 * lang_div
        + 0.10 * topic_div
        + 0.10 * jaccard_dist
    )
    overall = min(1.0, max(0.0, overall))

    return CounterfactualDivergence(
        overall_divergence=round(overall, 2),
        action_divergence=round(action_div, 2),
        style_divergence=round(style_div, 2),
        language_divergence=round(lang_div, 2),
        topic_divergence=round(topic_div, 2),
        tone_divergence=round(tone_div, 2),
        code_switch_divergence=round(code_switch_div, 2),
        length_divergence=round(length_div, 2),
        emoji_divergence=round(emoji_div, 2),
        question_divergence=round(question_div, 2),
        structure_divergence=round(structure_div, 2),
        reasons=reasons or ["Close behavioral and stylistic alignment."],
    )


def compute_divergence(candidate: str, actual: str) -> tuple[float, list[str]]:
    """Legacy backward-compatible helper returning overall score and reasons."""
    p_act = infer_actual_action(candidate)
    div = compute_counterfactual_divergence(p_act, candidate, infer_actual_action(actual), actual)
    return div.overall_divergence, div.reasons


async def record_shadow_evaluation(
    session: AsyncSession,
    *,
    contact_id: str,
    inbound_message_id: str | None,
    predicted_action: str,
    candidate_reply: str,
    actual_user_reply: str,
    actual_action: str = "",
    context_topic: str = "",
) -> ShadowEvaluation:
    """Record a Shadow Mode 2.5 comparison and capture behavioral learning observation."""
    if not actual_action:
        actual_action = infer_actual_action(actual_user_reply)

    div = compute_counterfactual_divergence(
        predicted_action=predicted_action,
        candidate_reply=candidate_reply,
        actual_action=actual_action,
        actual_reply=actual_user_reply,
        context_topic=context_topic,
    )

    eval_row = ShadowEvaluation(
        contact_id=contact_id,
        inbound_message_id=inbound_message_id,
        predicted_action=predicted_action,
        actual_action=actual_action,
        candidate_reply=candidate_reply,
        actual_user_reply=actual_user_reply,
        divergence_score=div.overall_divergence,
        action_divergence=div.action_divergence,
        style_divergence=div.style_divergence,
        language_divergence=div.language_divergence,
        topic_divergence=div.topic_divergence,
        tone_divergence=div.tone_divergence,
        code_switch_divergence=div.code_switch_divergence,
        length_divergence=div.length_divergence,
        emoji_divergence=div.emoji_divergence,
        question_divergence=div.question_divergence,
        structure_divergence=div.structure_divergence,
        counterfactual_learning_applied=True,
        divergence_reasons=div.reasons,
        created_at=datetime.now(timezone.utc),
    )
    session.add(eval_row)

    # Capture empirical BehavioralObservation from Morice's manual action
    words = actual_user_reply.strip().split()
    has_question = "?" in actual_user_reply
    emoji_count = sum(1 for c in actual_user_reply if ord(c) > 127)

    obs = BehavioralObservation(
        contact_id=contact_id,
        message_id=inbound_message_id,
        action_type=actual_action,
        intent="manual_takeover",
        question_present=has_question,
        split_count=1,
        emoji_count=emoji_count,
        sticker_present=False,
        language_used="swahili_mix" if any(t in _SWAHILI_VOCAB for t in actual_user_reply.lower().split()) else "english",
        context_topic=context_topic,
        created_at=datetime.now(timezone.utc),
    )
    session.add(obs)
    await session.commit()

    logger.info(
        "Recorded Shadow Mode 2.0 evaluation for contact %s (div=%.2f, action_div=%.2f)",
        contact_id, div.overall_divergence, div.action_divergence
    )
    return eval_row
