"""Tests for ARIA Advanced Communication Intelligence:
- Probabilistic predictive communication model
- Bayesian updating & confidence
- Turn-by-turn tone state machine & tone shifts
- Code-switching analysis & bilingual distributions
- Emoji intelligence & sticker recommendations
- Message sequencing & splitting
- Voice note comprehension & audio privacy
- Response scoring & style drift validation
- Holdout personality benchmark
"""

import pytest

from src.communication.tone_machine import ToneState, ToneStateMachine, ToneDetectionResult
from src.communication.code_switch import analyze_code_switch, CodeSwitchProfile
from src.communication.emoji_intelligence import analyze_emojis, extract_emojis, EmojiDistribution
from src.communication.stickers import recommend_sticker, StickerCategory
from src.communication.message_sequencer import sequence_message, analyze_splitting_rate
from src.communication.voice import identify_audio_language, process_voice_note
from src.communication.predictive_model import (
    derive_probabilistic_dimensions,
    _compute_bayesian_confidence,
    build_probabilistic_prompt_block,
    PredictiveContext,
)
from src.communication.scoring import score_response_candidate, validate_style_drift
from src.communication.benchmark import evaluate_response_pair, compute_benchmark_summary


def test_bayesian_confidence_curve():
    assert _compute_bayesian_confidence(0) == 0.1
    assert _compute_bayesian_confidence(8) == 0.50
    assert _compute_bayesian_confidence(30) > 0.75
    assert _compute_bayesian_confidence(1000) == 0.95


def test_tone_state_machine_detection_and_shift():
    sm = ToneStateMachine(initial_tone=ToneState.CASUAL)

    # 1. Casual banter
    res1 = sm.detect_tone("buda vipi mambo niaje 😂")
    assert res1.detected_tone in (ToneState.PLAYFUL, ToneState.CASUAL, ToneState.FRIENDLY)
    sm.transition(res1.detected_tone)

    # 2. Serious turn shift
    res2 = sm.detect_tone("Bro I need to tell you something serious kuna msiba umetoa hospitali")
    assert res2.detected_tone == ToneState.SERIOUS
    assert res2.is_shift is True
    assert "serious" in res2.cues or "hospitali" in res2.cues or "msiba" in res2.cues
    sm.transition(res2.detected_tone)

    # 3. Supportive reply
    res3 = sm.detect_tone("Pole sana mwaya usijali Mungu atakusaidia tutavuka")
    assert res3.detected_tone == ToneState.SUPPORTIVE
    sm.transition(res3.detected_tone)

    # Verify transition tracking
    prob = sm.transition_probability(ToneState.SERIOUS, ToneState.SUPPORTIVE)
    assert prob > 0.0


def test_code_switch_analysis():
    messages = [
        "Shikamoo Mama, sijambo nilionana nae jana, anaendelea vizuri namshukuru Mungu",
        "I checked the website and the code is working fine",
        "nimefika ofcn salama and we have a meeting later jioni",
        "buda napita gym kbsa leo 😂",
    ]
    profile = analyze_code_switch(messages)
    assert profile.sample_size == 4
    assert profile.p_swahili > 0.5
    assert profile.p_english > 0.2
    assert profile.p_code_switch > 0.2
    guidance = profile.prompt_guidance()
    assert len(guidance) > 10


def test_emoji_intelligence():
    messages = [
        "napita kbsa buda 😂",
        "Awww asante mwaya 🥰❤️",
        "namshukuru Mungu sana 🙏🏼",
        "sawa nitaenda kesho",
        "ndio nimeshafika",
    ]
    dist = analyze_emojis(messages)
    assert dist.sample_size == 5
    assert dist.p_emoji == 0.6
    top_emojis = [e for e, _ in dist.frequent_emojis]
    assert "😂" in top_emojis or "🥰" in top_emojis
    assert "🙏🏼" in top_emojis or "❤️" in top_emojis


def test_sticker_recommendation():
    # Partner celebration
    rec1 = recommend_sticker("Hongera mwayaa umepata scholarship!", relationship="partner", tone="playful")
    assert rec1 is not None
    assert rec1.category == StickerCategory.CELEBRATION

    # Sibling food teasing
    rec2 = recommend_sticker("leo nimepika kuku na msosi mtamu sana", relationship="family", tone="casual")
    assert rec2 is not None
    assert rec2.category == StickerCategory.FEASTING

    # Never recommend to academic contacts
    rec3 = recommend_sticker("Good day Dr. Victor", relationship="academic", tone="formal")
    assert rec3 is None


def test_message_sequencing():
    single = "sawa"
    assert sequence_message(single, split_prob=0.8) == ["sawa"]

    compound = "nimeshafika salama. nipo ofisini hapa tyu. tutaonana baadae!"
    bubbles = sequence_message(compound, split_prob=0.7)
    assert len(bubbles) >= 2


def test_voice_note_language_id():
    lang1, conf1 = identify_audio_language("Hello Dr. Victor, I am sending you the official application documents")
    assert lang1 == "english"

    lang2, conf2 = identify_audio_language("habari za asubuhi mama, namshukuru mungu nilionana na aisal jana")
    assert lang2 == "kiswahili"

    lang3, conf3 = identify_audio_language("mambo vipi bro, I will check the meeting time halafu nikuambie jioni")
    assert lang3 == "mixed"


@pytest.mark.asyncio
async def test_voice_note_semantic_processing_and_privacy():
    class DummyProvider:
        async def transcribe_audio(self, audio_bytes, mime_type):
            return "Nipo njiani naelekea Victoria sasa hivi, tuma zile files haraka sana please"

    res = await process_voice_note(
        b"fake_audio_bytes", "audio/ogg", DummyProvider(), contact_name="Moses"
    )
    assert "Victoria" in res.transcript
    assert res.detected_language in ("kiswahili", "mixed")
    assert res.urgency == "high"
    assert len(res.action_items) >= 1


def test_predictive_model_dimensions():
    messages = [
        "Shikamoo Mama, sijambo nilionana nae jana usiku, Leo atleast ana nguvu nguvu, Mungu ni mwema",
        "Thank you Mama this is very inspiring, only Gods grace sustains me",
        "Goodmorning Mama am fyne, Namshukur Mungu",
        "Mama kuna this Idea i have been working on",
        "Asante Mama Ubarikiwe nazidi kuifanyia kaz ili ikae vizur",
    ]
    dims = derive_probabilistic_dimensions(messages, relationship="mentor", detected_tone=ToneState.SERIOUS)
    assert dims.formality >= 0.6
    assert dims.seriousness >= 0.7
    assert dims.humor <= 0.2
    assert dims.confidence > 0.3

    ctx = PredictiveContext(
        contact_name="Mama Aisaa",
        relationship="mentor",
        detected_tone=ToneState.SERIOUS,
        intent="progress update",
    )
    block = build_probabilistic_prompt_block(dims, ctx)
    assert "MENTOR" in block
    assert "SERIOUS" in block


def test_response_scoring_and_drift():
    dims = derive_probabilistic_dimensions(
        ["napita kbsa buda 😂", "sawa bro", "fresh tyu"],
        relationship="friend",
        detected_tone=ToneState.CASUAL,
    )

    good_candidate = "napita kbsa buda 😂"
    score = score_response_candidate(good_candidate, dims, relationship="friend")
    assert score.total_score > 0.6

    bad_candidate = (
        "Dear Sir, I am writing to respectfully inform you that pursuant to our agreement, "
        "I shall endeavor to attend the gymnasium facility this evening at approximately seven hours post meridian. "
        "Sincerely and with utmost gratitude, Morice Magnus Rugemarila, Bachelor of Commerce in Finance."
    )
    drift = validate_style_drift(bad_candidate, dims)
    assert drift.valid is False
    assert any("robotic_formality" in f or "excessive_length" in f for f in drift.flags)


def test_personality_holdout_benchmark():
    actual = "Shikamoo Mama, sijambo nilionana nae jana usiku, Leo atleast ana nguvu nguvu, Mungu ni mwema"
    gen = "Shikamoo Mama, sijambo nilionana nae jana, anaendelea vizur namshukuru Mungu"

    result = evaluate_response_pair(
        contact="Mama Aisaa",
        relationship="mentor",
        inbound="Hello Moris, Hujambo?",
        actual_reply=actual,
        aria_reply=gen,
    )
    assert result.intent_score >= 0.8
    assert result.tone_score >= 0.8
    assert result.overall_score >= 0.8

    summary = compute_benchmark_summary([result])
    assert summary.overall_communication_similarity >= 0.8
    report = summary.report()
    assert "OVERALL COMMUNICATION SIMILARITY" in report
