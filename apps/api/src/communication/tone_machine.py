"""Conversation tone state machine and turn-by-turn shift detector.

Tracks how conversations move between tones:
    CASUAL -> SERIOUS -> SUPPORTIVE -> CASUAL
    PLAYFUL -> SERIOUS -> HUMOROUS

Ensures ARIA drops humor and adapts immediately when serious, professional,
or urgent topics arise, rather than blindly continuing the previous tone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class ToneState(str, Enum):
    CASUAL = "casual"
    FRIENDLY = "friendly"
    PLAYFUL = "playful"
    HUMOROUS = "humorous"
    SERIOUS = "serious"
    SUPPORTIVE = "supportive"
    PROFESSIONAL = "professional"
    FORMAL = "formal"
    URGENT = "urgent"
    EMOTIONAL = "emotional"
    NEUTRAL = "neutral"


# Lexical and contextual markers for tone detection
_SERIOUS_MARKERS = {
    "serious", "tatizo", "shida", "msiba", "kufa", "hospitali", "naumwa", "kukataliwa",
    "kulia", "maumivu", "kufiwa", "ajali", "pole sana", "police", "mahakama", "kufukuzwa",
    "kufeli", "disappoint", "depressed", "anxious", "emergency", "crisis", "broken",
}

_SUPPORTIVE_MARKERS = {
    "usijali", "mungu atakusaidia", "utavuka", "pole mwaya", "pole baby", "pole sana",
    "everything will be fine", "be strong", "hold on", "nakuelewa", "nipo na wewe",
    "mungu ni mwema", "usivunjike moyo", "don't give up", "stay strong", "you got this",
}

_PLAYFUL_MARKERS = {
    "jau", "michuzi", "buda", "wacha we", "unajipenda", "kuua streaks", "dramatic",
    "au sio", "ngombe", "mweee", "mbuyu", "kunitibafy", "jishaue", "mwangu", "kibonge",
}

_PROFESSIONAL_MARKERS = {
    "shikamoo", "dr.", "doctor", "prof.", "professor", "madam", "sir", "regards",
    "sincerely", "dear", "admission", "transcripts", "provisional", "results", "contract",
    "agreement", "interview", "opportunity", "application", "recommendation", "official",
}

_URGENT_MARKERS = {
    "haraka", "chap", "now", "immediately", "sasa hivi", "emergency", "urgent", "asap",
    "fast", "wahi", "quick", "bila kuchelewa",
}

_LAUGHTER_RE = re.compile(r"(😂|🤣|hahaha|hehehe|hihihi|loool|lmao)", re.IGNORECASE)


@dataclass
class ToneDetectionResult:
    detected_tone: ToneState
    confidence: float
    cues: list[str]
    is_shift: bool
    previous_tone: ToneState | None = None


class ToneStateMachine:
    """Stateful turn-by-turn tone tracker per conversation."""

    def __init__(self, initial_tone: ToneState = ToneState.CASUAL) -> None:
        self.current_tone = initial_tone
        self.previous_tone: ToneState | None = None
        self.transition_counts: dict[tuple[ToneState, ToneState], int] = {}
        self.turn_history: list[tuple[ToneState, float]] = [(initial_tone, 1.0)]

    def detect_tone(
        self, message: str, previous_tone: ToneState | None = None
    ) -> ToneDetectionResult:
        """Classify message tone and detect if a turn-by-turn shift occurred."""
        prev = previous_tone or self.current_tone
        text = message.lower().strip()
        words = set(re.findall(r"\b\w+\b", text))
        cues: list[str] = []

        # 1. Urgent check
        urgent_matches = words.intersection(_URGENT_MARKERS)
        if urgent_matches and ("!" in text or "haraka" in text or "asap" in text):
            cues.extend(list(urgent_matches))
            new_tone = ToneState.URGENT
            conf = 0.88
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # 2. Serious check (highest priority over playful/banter)
        serious_matches = words.intersection(_SERIOUS_MARKERS)
        if serious_matches or "need to tell you something" in text or "habari mbaya" in text:
            cues.extend(list(serious_matches))
            new_tone = ToneState.SERIOUS
            conf = 0.90
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # 3. Supportive check
        support_matches = [m for m in _SUPPORTIVE_MARKERS if m in text]
        if support_matches:
            cues.extend(support_matches)
            new_tone = ToneState.SUPPORTIVE
            conf = 0.85
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # 4. Professional check
        prof_matches = words.intersection(_PROFESSIONAL_MARKERS)
        if prof_matches:
            cues.extend(list(prof_matches))
            new_tone = (
                ToneState.FORMAL
                if any(w in words for w in {"sincerely", "regards", "dear", "sir"})
                else ToneState.PROFESSIONAL
            )
            conf = 0.85
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # 5. Playful / Humorous check
        laugh_matches = _LAUGHTER_RE.findall(message)
        playful_matches = words.intersection(_PLAYFUL_MARKERS)
        if laugh_matches or playful_matches:
            if laugh_matches:
                cues.append(f"laughter:{len(laugh_matches)}x")
            cues.extend(list(playful_matches))
            new_tone = ToneState.PLAYFUL if len(laugh_matches) <= 2 else ToneState.HUMOROUS
            conf = 0.80
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # 6. Friendly check
        if any(w in words for w in {"mambo", "habari", "vipi", "hello", "hi", "mwaya", "dada", "kaka"}):
            cues.append("greeting/warmth")
            new_tone = ToneState.FRIENDLY
            conf = 0.75
            return ToneDetectionResult(
                detected_tone=new_tone,
                confidence=conf,
                cues=cues,
                is_shift=(new_tone != prev),
                previous_tone=prev,
            )

        # Default: preserve previous if reasonable, or CASUAL
        return ToneDetectionResult(
            detected_tone=prev or ToneState.CASUAL,
            confidence=0.50,
            cues=["neutral_continuation"],
            is_shift=False,
            previous_tone=prev,
        )

    def transition(self, new_tone: ToneState, confidence: float = 1.0) -> None:
        """Update the state machine and record the transition."""
        if new_tone != self.current_tone:
            pair = (self.current_tone, new_tone)
            self.transition_counts[pair] = self.transition_counts.get(pair, 0) + 1
            self.previous_tone = self.current_tone
            self.current_tone = new_tone
        self.turn_history.append((new_tone, confidence))

    def transition_probability(self, from_tone: ToneState, to_tone: ToneState) -> float:
        """Estimate transition likelihood P(to_tone | from_tone) from observed transitions."""
        total_from = sum(
            count for (src, _), count in self.transition_counts.items() if src == from_tone
        )
        if total_from == 0:
            return 0.1  # laplace smoothing base
        count = self.transition_counts.get((from_tone, to_tone), 0)
        return round((count + 1) / (total_from + len(ToneState)), 3)
