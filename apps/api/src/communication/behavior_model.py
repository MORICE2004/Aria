"""ARIA Predictive Human Behavior Engine — Behavior Probability Model.

Models what Morice is likely to DO, not merely how Morice WRITES.

Core formula:
P(action | contact, relationship, topic, context, history, tone, language)

Conditioned observable behavioral probabilities:
- response_probability
- silence_probability
- follow_up_probability
- question_probability
- topic_shift_probability
- topic_continuation_probability
- emoji_probability
- sticker_probability
- code_switch_probability
- message_split_probability
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Sequence

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.opportunity import ConversationalAction
from src.models import Contact, WhatsAppMessage, BehavioralObservation

logger = logging.getLogger(__name__)


class BehavioralIntent(str, Enum):
    INFORMATION_REQUEST = "information_request"
    SOCIAL_CONTACT = "social_contact"
    CHECK_IN = "check_in"
    JOKE = "joke"
    SHARING_NEWS = "sharing_news"
    SEEKING_SUPPORT = "seeking_support"
    SEEKING_ADVICE = "seeking_advice"
    MAKING_A_PLAN = "making_a_plan"
    FOLLOW_UP = "follow_up"
    FLIRTATION = "flirtation"
    CONFLICT = "conflict"
    ENDING_CONVERSATION = "ending_conversation"
    REOPENING_CONVERSATION = "reopening_conversation"


class BehavioralStrategy(str, Enum):
    DIRECT_REPLY = "direct_reply"
    REPLY_AND_ASK = "reply_and_ask"
    REACT_ONLY = "react_only"
    CONTINUE_TOPIC = "continue_topic"
    CHANGE_TOPIC = "change_topic"
    WAIT = "wait"
    SILENCE = "silence"


@dataclass(frozen=True)
class BehavioralProbabilityVector:
    """Estimated probability distribution of Morice's actions conditioned on context."""

    response_probability: float
    silence_probability: float
    follow_up_probability: float
    question_probability: float
    topic_shift_probability: float
    topic_continuation_probability: float
    emoji_probability: float
    sticker_probability: float
    code_switch_probability: float
    message_split_probability: float

    recommended_action: ConversationalAction
    recommended_strategy: BehavioralStrategy
    confidence: float
    evidence_count: int
    rationale: list[str] = field(default_factory=list)

    @property
    def should_act(self) -> bool:
        return self.recommended_action not in (ConversationalAction.SILENCE, ConversationalAction.WAIT)


# Terminal closers
_TERMINAL_WORDS = {
    "ok", "okay", "k", "sawa", "poa", "haya", "asante", "thanks", "thx", "usiku mwema",
    "good night", "gn", "bye", "baadaye", "later", "cool", "alright", "ndio", "yap", "yep"
}


def classify_conversation_intent(
    text: str,
    *,
    relationship: str = "friend",
    momentum: str = "active",
    conversation_history: Sequence[str] = (),
) -> tuple[BehavioralIntent, float]:
    """Classify the primary conversational intent of an inbound message with confidence."""
    clean = (text or "").strip()
    lower = clean.lower()
    words = set(re.findall(r"\b\w+\b", lower))

    # 1. Terminal ending
    if len(words) <= 2 and words.issubset(_TERMINAL_WORDS):
        return BehavioralIntent.ENDING_CONVERSATION, 0.92
    if any(w in lower for w in ("usiku mwema", "good night", "lala salama", "baadaye")):
        return BehavioralIntent.ENDING_CONVERSATION, 0.95

    # 2. Pure laughter / joke
    if bool(re.fullmatch(r"([😂🤣😅]|hahaha|lol|haha|lmao)+", lower.replace(" ", ""))):
        return BehavioralIntent.JOKE, 0.90
    if any(w in lower for w in ("unanichekesha", "vichekesho", "haha", "😂", "lol")):
        return BehavioralIntent.JOKE, 0.85

    # 3. Flirtation (only in close friendship / partner relationships)
    is_affectionate_contact = relationship in ("friend", "close_friend", "partner")
    if is_affectionate_contact and any(
        w in lower for w in ("mwaya", "mwayaa", "nakupenda", "love you", "sweet friend", "princess", "baby", "babe")
    ):
        return BehavioralIntent.FLIRTATION, 0.88

    # 4. Casual check-in / greeting
    if any(w in lower for w in ("mambo vipi", "niaje", "habari yako", "habari za", "mambo", "hello", "hey")) or (
        words.issubset({"vipi", "bro", "mzee", "kaka", "dada", "yo", "hi", "hey", "mambo"})
    ):
        return BehavioralIntent.CHECK_IN, 0.85

    # 5. Seeking advice / support
    if any(w in lower for w in ("ushauri", "advice", "unadhani nifanyeje", "what should i do", "what do you think")):
        return BehavioralIntent.SEEKING_ADVICE, 0.85
    if any(w in lower for w in ("nimekwama", "naumia", "sijisikii vizuri", "stress", "tough day", "sad")):
        return BehavioralIntent.SEEKING_SUPPORT, 0.85

    # 6. Making a plan / scheduling
    if any(w in lower for w in ("tupatane", "tukutane", "saa ngapi", "what time", "schedule", "kesho saa", "are we meeting", "plan")):
        return BehavioralIntent.MAKING_A_PLAN, 0.86

    # 7. Follow-up on ongoing threads
    if any(w in lower for w in ("vipi kuhusu", "how did it go", "iliendaje", "update", "umepata", "habari ya ile")):
        return BehavioralIntent.FOLLOW_UP, 0.84

    # 8. Sharing news
    if any(w in lower for w in ("nimepata", "nimefanikiwa", "guess what", "kuna habari", "official", "job offer", "pass")):
        return BehavioralIntent.SHARING_NEWS, 0.82

    # 9. Information request (direct inquiry)
    if ("?" in clean) or any(w in words for w in ("wapi", "lini", "nani", "nini", "vipi", "where", "when", "who", "what", "how")):
        return BehavioralIntent.INFORMATION_REQUEST, 0.85

    # 10. Conflict / dispute
    if any(w in lower for w in ("kwanini hukuniambia", "unanidharau", "shida yako nini", "unaniudhi", "angry", "upset")):
        return BehavioralIntent.CONFLICT, 0.80

    # 11. Reopening after long pause
    if momentum in ("reopened", "dormant") or not conversation_history:
        return BehavioralIntent.REOPENING_CONVERSATION, 0.75

    # 12. Fallback check-in / greeting
    if any(w in words for w in ("mambo", "niaje", "vipi", "hey", "hello", "hi", "wazazi", "habari")):
        return BehavioralIntent.CHECK_IN, 0.80

    # Default general social contact
    return BehavioralIntent.SOCIAL_CONTACT, 0.70


async def estimate_behavioral_probabilities(
    session: AsyncSession,
    *,
    contact: Contact,
    incoming_text: str,
    intent: BehavioralIntent,
    momentum: str = "active",
    current_topic: str = "",
    has_open_loop: bool = False,
    open_loop_topic: str | None = None,
) -> BehavioralProbabilityVector:
    """Compute context-conditioned behavioral probabilities grounded in real observations."""
    clean = (incoming_text or "").strip()
    lower = clean.lower()
    relationship = getattr(contact, "relationship", "friend") or "friend"
    rationale = []

    # 1. Query past behavioral observations for this contact
    stmt = (
        select(BehavioralObservation)
        .where(BehavioralObservation.contact_id == contact.id)
        .order_by(BehavioralObservation.created_at.desc())
        .limit(25)
    )
    res = await session.execute(stmt)
    observations = list(res.scalars().all())
    evidence_count = len(observations)

    # Base priors
    response_prob = 0.85
    silence_prob = 0.15
    follow_up_prob = 0.20
    question_prob = 0.30
    topic_shift_prob = 0.15
    topic_continuation_prob = 0.80
    emoji_prob = 0.50
    sticker_prob = 0.05
    code_switch_prob = 0.40
    message_split_prob = 0.15

    # Refine from real observation history if available
    if observations:
        replies = sum(1 for o in observations if o.action_type in ("reply", "ask", "follow_up"))
        silences = sum(1 for o in observations if o.action_type == "silence")
        questions = sum(1 for o in observations if o.question_present)
        emojis = sum(1 for o in observations if o.emoji_count > 0)
        splits = sum(1 for o in observations if o.split_count > 1)
        shifts = sum(1 for o in observations if o.topic_shifted)

        total = max(1, len(observations))
        response_prob = round(0.4 * response_prob + 0.6 * (replies / total), 2)
        silence_prob = round(0.4 * silence_prob + 0.6 * (silences / total), 2)
        question_prob = round(0.3 * question_prob + 0.7 * (questions / total), 2)
        emoji_prob = round(0.3 * emoji_prob + 0.7 * (emojis / total), 2)
        message_split_prob = round(0.4 * message_split_prob + 0.6 * (splits / total), 2)
        topic_shift_prob = round(0.4 * topic_shift_prob + 0.6 * (shifts / total), 2)
        rationale.append(f"Conditioned on {total} empirical behavior observations for {contact.name}.")
    else:
        rationale.append(f"Using relationship prior ({relationship}) with baseline priors.")

    # 2. Condition on Conversation Intent
    if intent == BehavioralIntent.ENDING_CONVERSATION:
        silence_prob = 0.88
        response_prob = 0.12
        question_prob = 0.02
        topic_continuation_prob = 0.10
        recommended_action = ConversationalAction.SILENCE
        recommended_strategy = BehavioralStrategy.SILENCE
        rationale.append("Terminal closing detected; Morice's dominant behavior is natural silence.")

    elif intent == BehavioralIntent.JOKE:
        emoji_prob = max(emoji_prob, 0.88)
        question_prob = min(question_prob, 0.15)
        # If message is purely laughing characters:
        if bool(re.fullmatch(r"([😂🤣😅]|hahaha|lol|haha)+", lower.replace(" ", ""))):
            recommended_action = ConversationalAction.REACT
            recommended_strategy = BehavioralStrategy.REACT_ONLY
            rationale.append("Pure laughter received; Morice's behavior is brief laugh reaction.")
        else:
            recommended_action = ConversationalAction.REPLY
            recommended_strategy = BehavioralStrategy.DIRECT_REPLY
            rationale.append("Humorous banter received; reply with playful tone.")

    elif intent in (BehavioralIntent.CHECK_IN, BehavioralIntent.SOCIAL_CONTACT) and has_open_loop:
        follow_up_prob = 0.85
        question_prob = 0.75
        topic_shift_prob = 0.40
        recommended_action = ConversationalAction.FOLLOW_UP
        recommended_strategy = BehavioralStrategy.REPLY_AND_ASK
        rationale.append(f"Casual check-in with pending loop '{open_loop_topic}'; Morice naturally asks follow-up.")

    elif intent == BehavioralIntent.INFORMATION_REQUEST:
        response_prob = max(response_prob, 0.95)
        silence_prob = 0.05
        question_prob = 0.25
        recommended_action = ConversationalAction.REPLY
        recommended_strategy = BehavioralStrategy.DIRECT_REPLY
        rationale.append("Direct question asked; Morice directly answers with factual brevity.")

    elif intent == BehavioralIntent.SEEKING_ADVICE:
        response_prob = 0.95
        question_prob = 0.40
        code_switch_prob = max(code_switch_prob, 0.50)
        recommended_action = ConversationalAction.REPLY
        recommended_strategy = BehavioralStrategy.DIRECT_REPLY
        rationale.append("Advice requested; Morice provides thoughtful, grounded counsel.")

    elif intent == BehavioralIntent.MAKING_A_PLAN:
        response_prob = 0.92
        question_prob = 0.60
        recommended_action = ConversationalAction.REPLY
        recommended_strategy = BehavioralStrategy.REPLY_AND_ASK
        rationale.append("Scheduling/planning discussion; coordinate time and place.")

    elif intent == BehavioralIntent.FLIRTATION:
        response_prob = 0.92
        emoji_prob = max(emoji_prob, 0.80)
        code_switch_prob = max(code_switch_prob, 0.60)
        recommended_action = ConversationalAction.REPLY
        recommended_strategy = BehavioralStrategy.DIRECT_REPLY
        rationale.append("Affectionate social banter; respond warmly using accustomed calling names.")

    else:
        recommended_action = ConversationalAction.REPLY
        recommended_strategy = BehavioralStrategy.DIRECT_REPLY
        rationale.append("Standard conversational exchange.")

    # 3. Relationship-specific modifications
    rel = relationship.lower()
    if rel in ("boss", "recruiter", "academic"):
        emoji_prob = min(emoji_prob, 0.15)
        code_switch_prob = min(code_switch_prob, 0.10)
        sticker_prob = 0.0
        rationale.append(f"Relationship is {rel}: subdued emojis and formal directness.")
    elif rel in ("friend", "close_friend", "partner"):
        code_switch_prob = max(code_switch_prob, 0.45)
        emoji_prob = max(emoji_prob, 0.50)

    # Compute overall confidence based on evidence count
    confidence = round(min(0.95, 0.60 + 0.05 * min(7, evidence_count)), 2)

    return BehavioralProbabilityVector(
        response_probability=round(response_prob, 2),
        silence_probability=round(silence_prob, 2),
        follow_up_probability=round(follow_up_prob, 2),
        question_probability=round(question_prob, 2),
        topic_shift_probability=round(topic_shift_prob, 2),
        topic_continuation_probability=round(topic_continuation_prob, 2),
        emoji_probability=round(emoji_prob, 2),
        sticker_probability=round(sticker_prob, 2),
        code_switch_probability=round(code_switch_prob, 2),
        message_split_probability=round(message_split_prob, 2),
        recommended_action=recommended_action,
        recommended_strategy=recommended_strategy,
        confidence=confidence,
        evidence_count=evidence_count,
        rationale=rationale,
    )


def rank_candidate_strategies(
    probs: BehavioralProbabilityVector,
    intent: BehavioralIntent,
    momentum: str = "active",
) -> list[tuple[BehavioralStrategy, float, str]]:
    """Rank internal behavioral strategies against Morice's historical profile before language generation."""
    candidates = []

    # 1. Silence
    silence_score = probs.silence_probability
    if intent == BehavioralIntent.ENDING_CONVERSATION:
        silence_score += 0.30
    candidates.append((
        BehavioralStrategy.SILENCE,
        min(1.0, round(silence_score, 2)),
        "Say nothing and let the exchange rest naturally.",
    ))

    # 2. React Only
    react_score = probs.emoji_probability * (0.8 if intent == BehavioralIntent.JOKE else 0.3)
    candidates.append((
        BehavioralStrategy.REACT_ONLY,
        min(1.0, round(react_score, 2)),
        "Send a quick emoji reaction without text.",
    ))

    # 3. Direct Reply
    direct_score = probs.response_probability * (1.0 - probs.question_probability)
    if intent in (BehavioralIntent.INFORMATION_REQUEST, BehavioralIntent.CHECK_IN, BehavioralIntent.FLIRTATION):
        direct_score = max(direct_score, probs.response_probability * 0.95)
    candidates.append((
        BehavioralStrategy.DIRECT_REPLY,
        min(1.0, round(direct_score, 2)),
        "Direct statement answering without asking a question back.",
    ))

    # 4. Reply and Ask
    reply_ask_score = probs.response_probability * probs.question_probability
    if intent == BehavioralIntent.MAKING_A_PLAN:
        reply_ask_score = max(reply_ask_score, probs.response_probability * 0.85)
    candidates.append((
        BehavioralStrategy.REPLY_AND_ASK,
        min(1.0, round(reply_ask_score, 2)),
        "Reply directly and ask a natural continuation question.",
    ))

    # 5. Continue Topic
    cont_score = probs.response_probability * probs.topic_continuation_probability
    if intent in (BehavioralIntent.INFORMATION_REQUEST, BehavioralIntent.CHECK_IN, BehavioralIntent.MAKING_A_PLAN):
        cont_score *= 0.65
    candidates.append((
        BehavioralStrategy.CONTINUE_TOPIC,
        min(1.0, round(cont_score, 2)),
        "Deepen the active subject of discussion.",
    ))

    # 6. Change Topic
    shift_score = probs.response_probability * probs.topic_shift_probability
    candidates.append((
        BehavioralStrategy.CHANGE_TOPIC,
        min(1.0, round(shift_score, 2)),
        "Pivot the discussion toward a relevant new topic.",
    ))

    candidates.sort(key=lambda x: x[1], reverse=True)
    return candidates


def predict_topic_strategy(
    current_topic: str,
    previous_topics: Sequence[str],
    active_loops: Sequence[str],
    momentum: str = "active",
) -> tuple[str, float, str]:
    """Decide whether to continue, revive, change, or end topic."""
    if momentum in ("ending", "calm"):
        return "end_conversation", 0.90, "Conversation momentum is winding down."

    if active_loops and momentum == "starting":
        return "revive_open_loop", 0.85, f"Revive open thread: {active_loops[0]}"

    if current_topic and current_topic.lower() != "casual":
        return "continue_current_topic", 0.80, f"Stay on current topic: {current_topic}"

    if previous_topics:
        return "revive_previous_topic", 0.65, f"Natural option to return to {previous_topics[-1]}"

    return "continue_current_topic", 0.70, "Maintain natural spontaneous flow."
