"""Conversational Opportunity Engine.

Determines whether ARIA should:
- SILENCE (say nothing; natural conversational pause or terminal closing)
- REACT (brief emoji / short reaction e.g. "😂" or "sawa")
- REPLY (standard natural conversational response)
- ASK (ask a relevant question if context naturally calls for it)
- FOLLOW_UP (check in on an open loop or previously mentioned event)
- INTRODUCE_TOPIC (bring up a relevant shared interest or pending topic)
- WAIT (wait for the sender to finish a burst of multiple messages)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Sequence


class ConversationalAction(str, Enum):
    SILENCE = "silence"
    REACT = "react"
    REPLY = "reply"
    ASK = "ask"
    FOLLOW_UP = "follow_up"
    INTRODUCE_TOPIC = "introduce_topic"
    WAIT = "wait"


@dataclass(frozen=True)
class OpportunityVerdict:
    action: ConversationalAction
    confidence: float
    reasons: list[str] = field(default_factory=list)
    suggested_style: str = "short"  # single_word | short_phrase | sentence | burst | emoji_only
    open_loop_topic: str | None = None

    @property
    def should_send(self) -> bool:
        return self.action not in (ConversationalAction.SILENCE, ConversationalAction.WAIT)


# Terminal messages that naturally close a conversational exchange
TERMINAL_WORDS = {
    "ok", "okay", "k", "sawa", "poa", "haya", "asante", "thanks", "thx", "usiku mwema",
    "good night", "gn", "bye", "baadaye", "later", "cool", "alright", "ndio", "yap", "yep"
}


def evaluate_conversational_opportunity(
    incoming_text: str,
    *,
    relationship: str = "friend",
    conversation_history: Sequence[str] = (),
    has_open_loop: bool = False,
    open_loop_topic: str | None = None,
    momentum: str = "active",
) -> OpportunityVerdict:
    """Decide what action is socially and contextually most natural for Morice."""
    clean = (incoming_text or "").strip()
    lower = clean.lower()
    words = [w for w in re.findall(r"\b\w+\b", lower)]

    # 1. Pure Emoji or Laugh Reaction
    # If the other person sent only "😂", "😂😂😂", "lol", "hahaha"
    is_pure_laugh = bool(re.fullmatch(r"([😂🤣😅]|hahaha|lol|haha|lmao)+", lower.replace(" ", "")))
    if is_pure_laugh:
        # In Morice's style, if someone laughs at a joke, either laugh back briefly or let the chat rest
        if momentum in ("ending", "calm") and len(conversation_history) > 4:
            return OpportunityVerdict(
                action=ConversationalAction.SILENCE,
                confidence=0.82,
                reasons=["Chat naturally ended on shared laughter; silence is natural."],
                suggested_style="emoji_only",
            )
        return OpportunityVerdict(
            action=ConversationalAction.REACT,
            confidence=0.88,
            reasons=["Playful laughter received; brief laugh reaction matches Morice's style."],
            suggested_style="emoji_only",
        )

    # 2. Terminal Acknowledgments ("ok", "sawa", "haya", "poa", "usiku mwema")
    # If the message is just 1 or 2 terminal closing words:
    is_terminal = len(words) <= 2 and all(w in TERMINAL_WORDS for w in words)
    if is_terminal:
        # Check if they are wishing good night
        if any(w in lower for w in ("usiku mwema", "good night", "gn")):
            return OpportunityVerdict(
                action=ConversationalAction.REPLY,
                confidence=0.90,
                reasons=["Good night wish received; brief reciprocal wish is polite and human."],
                suggested_style="short_phrase",
            )

        # If it's a plain "ok" / "sawa" closing an exchange where Morice spoke last
        return OpportunityVerdict(
            action=ConversationalAction.SILENCE,
            confidence=0.88,
            reasons=["Terminal acknowledgment ('ok' / 'sawa'); continuing would be unnatural AI over-chatter."],
            suggested_style="single_word",
        )

    # 3. Direct Question (e.g. "uko wapi?", "mambo vipi?", "lini?", "saa ngapi?")
    has_question = "?" in clean or any(
        w in lower for w in {"wapi", "lini", "nani", "vipi", "ngapi", "kwanini", "why", "how", "what", "where", "when"}
    )
    if has_question:
        # Questions from real friends almost always warrant a reply
        return OpportunityVerdict(
            action=ConversationalAction.REPLY,
            confidence=0.95,
            reasons=["Direct inquiry received from contact; requires reply."],
            suggested_style="short_phrase",
        )

    # 4. Open Loop Follow-up Opportunity
    # If the message is a generic opener like "hey", "niaje", "mambo" and there is a high-priority open loop
    is_casual_opener = len(words) <= 2 and any(w in lower for w in {"hey", "mambo", "niaje", "nambie", "oi", "bro", "hi"})
    if is_casual_opener and has_open_loop and open_loop_topic:
        return OpportunityVerdict(
            action=ConversationalAction.FOLLOW_UP,
            confidence=0.85,
            reasons=[f"Casual greeting received and active open loop exists ({open_loop_topic}); natural opportunity to follow up."],
            suggested_style="sentence",
            open_loop_topic=open_loop_topic,
        )

    # 5. News / Sharing News or Excitement
    has_news = any(w in lower for w in {"nimepata", "nimemaliza", "nimeingia", "nimeanza", "passed", "got", "done", "arrived"})
    if has_news:
        return OpportunityVerdict(
            action=ConversationalAction.REPLY,
            confidence=0.92,
            reasons=["Contact shared news/update; Morice naturally acknowledges or congratulates."],
            suggested_style="short_phrase",
        )

    # 6. Default Active Conversation Reply
    return OpportunityVerdict(
        action=ConversationalAction.REPLY,
        confidence=0.85,
        reasons=["Active conversational exchange; reply in authentic voice."],
        suggested_style="short_phrase",
    )
