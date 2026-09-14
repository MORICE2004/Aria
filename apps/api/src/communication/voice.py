"""Voice note semantic processing and privacy lifecycle.

Pipeline:
  Audio Ingestion -> Speech-to-Text -> Language ID -> Semantic Understanding
  (Intent, Topics, Urgency, Action Items) -> Audio Purge (Privacy)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from src.communication.code_switch import _SWAHILI_VOCAB, _ENGLISH_VOCAB

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VoiceNoteSemanticResult:
    transcript: str
    detected_language: str  # "english" | "kiswahili" | "mixed"
    confidence: float
    intent: str
    urgency: str  # "low" | "medium" | "high"
    action_items: list[str] = field(default_factory=list)
    summary: str = ""


def identify_audio_language(transcript: str) -> tuple[str, float]:
    """Determine whether the transcribed voice note is English, Kiswahili, or mixed."""
    words = [w.lower() for w in re.findall(r"\b\w+\b", transcript)]
    if not words:
        return "english", 0.5

    swahili_matches = sum(1 for w in words if w in _SWAHILI_VOCAB)
    english_matches = sum(1 for w in words if w in _ENGLISH_VOCAB)
    total = len(words)

    s_ratio = swahili_matches / total
    e_ratio = english_matches / total

    if s_ratio >= 0.2 and e_ratio >= 0.2:
        return "mixed", round(min(0.95, (s_ratio + e_ratio) * 1.2), 2)
    if s_ratio > e_ratio:
        return "kiswahili", round(min(0.95, s_ratio * 1.8), 2)
    return "english", round(min(0.95, max(0.5, e_ratio * 1.5)), 2)


async def process_voice_note(
    audio_bytes: bytes,
    mime_type: str,
    provider: Any,
    contact_name: str = "",
) -> VoiceNoteSemanticResult:
    """End-to-end voice note comprehension with immediate raw audio privacy cleanup."""
    transcript = ""
    try:
        if hasattr(provider, "transcribe_audio"):
            transcript = await provider.transcribe_audio(audio_bytes, mime_type)
        else:
            transcript = "[Audio transcription unavailable with this provider]"
    except Exception as exc:
        logger.warning("Voice note STT failed: %s", exc)
        transcript = "[Audio transcription error]"
    finally:
        # PRIVACY MANDATE: Erase audio bytes from memory reference immediately
        del audio_bytes

    clean_text = transcript.strip()
    lang, lang_conf = identify_audio_language(clean_text)

    # Extract urgency and action items
    lower = clean_text.lower()
    urgency = "low"
    if any(w in lower for w in {"urgent", "haraka", "sasa hivi", "emergency", "immediately", "asap"}):
        urgency = "high"
    elif any(w in lower for w in {"today", "leo", "kesho", "mapema", "soon"}):
        urgency = "medium"

    action_items = []
    if any(w in lower for w in {"tuma", "send", "nipigie", "call me", "check", "angalia", "lete"}):
        action_items.append(f"Request from {contact_name or 'contact'}: {clean_text[:120]}")

    summary = clean_text if len(clean_text) <= 160 else f"{clean_text[:157]}..."

    return VoiceNoteSemanticResult(
        transcript=clean_text,
        detected_language=lang,
        confidence=lang_conf,
        intent="request" if action_items else "conversational",
        urgency=urgency,
        action_items=action_items,
        summary=summary,
    )
