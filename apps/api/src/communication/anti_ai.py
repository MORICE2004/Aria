"""Anti-AI Voice Layer & Humanness Scoring Engine.

Detects artificial assistant patterns, generic corporate politeness, forced empathy,
and repetitive synthetic phrasing. Computes a transparent Humanness Score (0-100)
and provides automatic natural rewrites into Morice's authentic register.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

# AI-typical phrases that real people almost never type in casual messaging
AI_PATTERNS = [
    (r"\bcertainly\b", "certainly (corporate AI filler)", 25),
    (r"\babsolutely\b", "absolutely (enthusiasm filler)", 15),
    (r"\bi'd be happy to\b", "I'd be happy to (assistant cliché)", 30),
    (r"\bi would be glad to\b", "I would be glad to (assistant cliché)", 30),
    (r"\bi understand your concern\b", "I understand your concern (call center empathy)", 35),
    (r"\bthat sounds great\b", "that sounds great (generic filler)", 15),
    (r"\bi hope (you're|you are) doing well\b", "I hope you are doing well (formal email opening)", 30),
    (r"\bthank you for reaching out\b", "thank you for reaching out (corporate greeting)", 40),
    (r"\bit is important to note\b", "it is important to note (essay phrasing)", 35),
    (r"\bfeel free to\b", "feel free to (service representative prompt)", 25),
    (r"\bplease let me know if\b", "please let me know if (email closing)", 25),
    (r"\bas an ai\b", "as an AI (identity leak)", 50),
    (r"\bi'm here to help\b", "I'm here to help (assistant slogan)", 40),
    (r"\bi apologize for any inconvenience\b", "corporate apology", 40),
    (r"\bwarm regards\b", "warm regards (formal signoff in chat)", 35),
    (r"\bbest regards\b", "best regards (formal signoff in chat)", 35),
    (r"\bsincerely\b", "sincerely (formal letter signoff in chat)", 35),
    (r"\bdo not hesitate to\b", "do not hesitate (corporate boilerplate)", 30),
    (r"\bi would like to inform you\b", "bureaucratic statement", 35),
]


@dataclass(frozen=True)
class HumannessScore:
    overall: float  # 0.0 - 100.0
    brevity_fit: float  # 0.0 - 25.0
    naturalness: float  # 0.0 - 25.0
    relationship_fit: float  # 0.0 - 25.0
    vocabulary_authenticity: float  # 0.0 - 25.0
    ai_penalty: float  # 0.0 - 100.0 (subtracted)
    detected_ai_patterns: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def is_acceptable(self) -> bool:
        return self.overall >= 70.0 and self.ai_penalty < 20.0


def evaluate_humanness(
    text: str,
    *,
    relationship: str = "friend",
    target_words: int = 8,
    is_swahili_expected: bool = True,
) -> HumannessScore:
    """Evaluate how human, informal, and authentic a drafted reply is."""
    if not text or not text.strip():
        return HumannessScore(
            overall=100.0,
            brevity_fit=25.0,
            naturalness=25.0,
            relationship_fit=25.0,
            vocabulary_authenticity=25.0,
            ai_penalty=0.0,
            reasons=["Empty message / silence is completely natural when appropriate."],
        )

    clean = text.strip()
    words = clean.split()
    word_count = len(words)
    lower = clean.lower()

    # 1. AI Pattern Detection
    ai_penalty = 0.0
    detected_patterns = []
    for pattern, name, penalty in AI_PATTERNS:
        if re.search(pattern, lower):
            detected_patterns.append(name)
            ai_penalty += penalty

    # Excessive exclamation / punctuation marks
    if clean.count("!") > 4 or clean.count("?") > 2:
        ai_penalty += 10.0
        detected_patterns.append("excessive dramatic punctuation")

    # 2. Brevity Fit (Real messaging between friends is short)
    # Target words generally 2 - 15 words. Deduct if excessive run-on paragraph.
    brevity_fit = 25.0
    if word_count > target_words * 3 and word_count > 25:
        overage = word_count - (target_words * 2)
        brevity_fit = max(5.0, 25.0 - (overage * 0.8))
    elif word_count <= 12:
        brevity_fit = 25.0

    # 3. Vocabulary Authenticity & Imperfection
    # Real messaging uses lowercase, Swahili/Sheng particles (e.g. 'mwayaa', 'buda', 'weee', 'sawa', 'poa', 'tyu', 'kbsa')
    vocab_score = 20.0
    swahili_sheng_cues = {
        "mwaya", "mwayaaaaaaaa", "buda", "weee", "sawa", "poa", "tyu", "kbsa", "kabisa",
        "mwanangu", "mwanetu", "nambie", "mzima", "shida", "nini", "sema", "bro", "eheee",
        "haya", "asali", "toto", "princess", "rfk", "kazi", "msosi", "kuku", "bwana"
    }
    has_swahili_cue = any(cue in lower for cue in swahili_sheng_cues)
    has_emoji = bool(re.search(r"[\U00010000-\U0010ffff]|[\u2600-\u27bf]", clean))

    if has_swahili_cue:
        vocab_score += 5.0
    if has_emoji:
        vocab_score = min(25.0, vocab_score + 2.0)

    # 4. Naturalness (Penalize bullet lists, formal numbered steps in WhatsApp chat)
    naturalness = 25.0
    if any(line.strip().startswith(("-", "*", "1.", "2.")) for line in clean.splitlines() if line.strip()):
        naturalness -= 15.0
        detected_patterns.append("bulleted or numbered list in chat")
    if "\n\n" in clean and word_count < 30:
        # Multi-line spacing for very short messages feels like email
        naturalness -= 5.0

    # 5. Relationship Fit
    rel_fit = 25.0
    if relationship in ("friend", "partner", "family"):
        # Casual relationships should not have formal salutations like "Dear X" or "Hello X,"
        if re.search(r"\bdear\b|\bhello\s+\w+,", lower):
            rel_fit -= 15.0
            detected_patterns.append("overly formal salutation for close relationship")
    elif relationship in ("colleague", "professional"):
        # Professional shouldn't have raw street slang unless established
        if "kunitibafy" in lower or "wahuni" in lower:
            rel_fit -= 10.0

    # Calculate Overall Score (0-100)
    base_score = brevity_fit + naturalness + rel_fit + vocab_score
    overall = max(0.0, min(100.0, base_score - ai_penalty))

    reasons = []
    if detected_patterns:
        reasons.append(f"AI patterns detected: {', '.join(detected_patterns)}")
    if brevity_fit < 18.0:
        reasons.append(f"Response is verbose ({word_count} words vs target ~{target_words})")
    if overall >= 75.0:
        reasons.append("Natural human conversational rhythm and tone.")

    return HumannessScore(
        overall=round(overall, 1),
        brevity_fit=round(brevity_fit, 1),
        naturalness=round(naturalness, 1),
        relationship_fit=round(rel_fit, 1),
        vocabulary_authenticity=round(vocab_score, 1),
        ai_penalty=round(ai_penalty, 1),
        detected_ai_patterns=detected_patterns,
        reasons=reasons,
    )


def clean_anti_ai_artifacts(text: str) -> str:
    """Fast deterministic cleaner that removes blatant AI filler from a drafted message."""
    clean = text.strip()

    # Remove quotes
    if (clean.startswith('"') and clean.endswith('"')) or (clean.startswith("'") and clean.endswith("'")):
        clean = clean[1:-1].strip()

    # Remove robotic lead-ins
    clean = re.sub(r"^(Certainly!|Absolutely!|Sure!|Of course!)\s*", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(I understand your concern[.,!]?)\s*", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(I'd be happy to help[.,!]?)\s*", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(Thank you for reaching out[.,!]?)\s*", "", clean, flags=re.IGNORECASE)

    # Remove email sign-offs and corporate trailing boilerplate
    clean = re.sub(r"\s*(Don't hesitate to|Do not hesitate to|Please let me know if|Feel free to reach out)[^.!?\n]*[.!?]*", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s*(Best regards|Warm regards|Sincerely|Thanks)[.,!]*\s*$", "", clean, flags=re.IGNORECASE)

    # If all that's left is empty, return simple human acknowledgment
    if not clean.strip():
        return "sawa 😂"

    return clean.strip()
