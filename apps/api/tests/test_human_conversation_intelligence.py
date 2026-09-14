"""Tests for the ARIA Human Conversation Intelligence Upgrade.

Validates:
- Anti-AI Voice Layer & Humanness Scoring Engine
- Conversational Opportunity Engine (Silence, React, Reply, Follow-up, Wait)
- Turn-by-turn Conversation State & Momentum Tracking
- Open Conversation Loops Extraction, Retrieval & Resolution
- Personal Taste & Relevance Model with Evidence Weighting
- Shadow Mode & Divergence Scoring
- WhatsApp Observer Integration (Silence on terminal acknowledgments, open loop context in drafts)
"""

from __future__ import annotations

import asyncio
import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from src.communication.anti_ai import (
    evaluate_humanness,
    clean_anti_ai_artifacts,
)
from src.communication.opportunity import (
    ConversationalAction,
    evaluate_conversational_opportunity,
)
from src.communication.state import (
    record_message_state,
    get_or_create_state,
    MOMENTUM_STARTING,
    MOMENTUM_ACTIVE,
    MOMENTUM_ENGAGING,
    MOMENTUM_ENDING,
)
from src.communication.open_loops import (
    extract_and_record_loop,
    get_active_open_loops,
    mark_loop_resolved,
)
from src.communication.taste import (
    ensure_taste_seeds,
    record_taste_signal,
    build_taste_context_block,
)
from src.communication.shadow import (
    compute_divergence,
    record_shadow_evaluation,
)
from src.models import Contact, WhatsAppMessage, OpenConversationLoop, ShadowEvaluation


def _run(client: TestClient, coro_factory):
    async def _go():
        async with client.session_maker() as session:
            return await coro_factory(session)

    return asyncio.run(_go())


# ==============================================================================
# 1. Anti-AI Voice Layer & Humanness Scoring Engine
# ==============================================================================

def test_anti_ai_voice_detects_assistant_cliches() -> None:
    cliche_reply = (
        "Certainly! I would be delighted to assist you with that request. "
        "I understand that this can be challenging. Please let me know if you need anything else! "
        "Best regards,\nMorice"
    )
    score = evaluate_humanness(cliche_reply, relationship="friend", target_words=10)
    assert not score.is_acceptable, "Assistant boilerplate should fail humanness threshold"
    assert score.ai_penalty >= 40.0, "Severe penalty should be applied for multiple clichés"
    assert score.detected_ai_patterns, "Clichés must be flagged explicitly"
    assert any("assist" in f.lower() or "certainly" in f.lower() for f in score.detected_ai_patterns)


def test_anti_ai_voice_authenticity_high_for_natural_chat() -> None:
    natural_reply = "mambo vipi! niko fiti bro, nakuja kijiweni baadae 😂"
    score = evaluate_humanness(natural_reply, relationship="friend", target_words=10)
    assert score.is_acceptable
    assert score.ai_penalty == 0.0
    assert score.vocabulary_authenticity >= 15.0
    assert score.overall >= 75.0


def test_clean_anti_ai_artifacts() -> None:
    dirty = "Certainly! niko fiti sana bro. Don't hesitate to reach out if you have further questions. Best regards"
    cleaned = clean_anti_ai_artifacts(dirty)
    assert "Certainly!" not in cleaned
    assert "Don't hesitate" not in cleaned
    assert "Best regards" not in cleaned
    assert "niko fiti sana bro" in cleaned


# ==============================================================================
# 2. Conversational Opportunity Engine
# ==============================================================================

def test_opportunity_engine_terminal_messages_silence() -> None:
    for word in ["ok", "okay", "sawa", "poa", "haya", "asante", "cool"]:
        verdict = evaluate_conversational_opportunity(
            word, relationship="friend", momentum="active"
        )
        assert verdict.action == ConversationalAction.SILENCE, f"'{word}' should trigger SILENCE"
        assert not verdict.should_send


def test_opportunity_engine_good_night_reply() -> None:
    verdict = evaluate_conversational_opportunity(
        "usiku mwema bro", relationship="friend", momentum="active"
    )
    assert verdict.action == ConversationalAction.REPLY, "Good night wish should receive reciprocal reply"
    assert verdict.should_send


def test_opportunity_engine_laughter_react() -> None:
    for laugh in ["😂😂😂", "hahaha", "lol", "🤣"]:
        verdict = evaluate_conversational_opportunity(
            laugh, relationship="friend", momentum="active"
        )
        assert verdict.action == ConversationalAction.REACT, f"'{laugh}' should trigger REACT"
        assert verdict.suggested_style == "emoji_only"


def test_opportunity_engine_open_loop_follow_up() -> None:
    verdict = evaluate_conversational_opportunity(
        "mambo",
        relationship="friend",
        has_open_loop=True,
        open_loop_topic="Job Interview / Usaili",
        momentum="starting",
    )
    assert verdict.action == ConversationalAction.FOLLOW_UP
    assert verdict.open_loop_topic == "Job Interview / Usaili"


# ==============================================================================
# 3. Conversation State & Momentum Tracking
# ==============================================================================

def test_conversation_state_momentum_progression(client: TestClient) -> None:
    def _test(session):
        async def _go():
            contact = Contact(name="Amani", handle="amani@s.whatsapp.net", relationship="friend")
            session.add(contact)
            await session.commit()

            # Turn 1
            s1 = await record_message_state(session, contact_id=contact.id, direction="in", body="mambo")
            assert s1.momentum == MOMENTUM_STARTING
            assert s1.turn_count == 1

            # Turn 2
            s2 = await record_message_state(session, contact_id=contact.id, direction="out", body="poa vipi")
            assert s2.momentum == MOMENTUM_ACTIVE
            assert s2.turn_count == 2

            # Turns 3, 4, 5
            await record_message_state(session, contact_id=contact.id, direction="in", body="uko wapi leo")
            await record_message_state(session, contact_id=contact.id, direction="out", body="nipo home")
            s5 = await record_message_state(session, contact_id=contact.id, direction="in", body="tupige stori za Book-Ed")
            assert s5.momentum == MOMENTUM_ENGAGING
            assert s5.turn_count == 5

            # Closing
            s_close = await record_message_state(session, contact_id=contact.id, direction="in", body="sawa usiku mwema baadaye")
            assert s_close.momentum == MOMENTUM_ENDING

        return _go()

    _run(client, _test)


# ==============================================================================
# 4. Open Conversation Loops
# ==============================================================================

def test_open_conversation_loops_lifecycle(client: TestClient) -> None:
    def _test(session):
        async def _go():
            contact = Contact(name="Kelvin", handle="kelvin@s.whatsapp.net", relationship="friend")
            session.add(contact)
            await session.commit()

            # Detect interview loop
            loop = await extract_and_record_loop(
                session, contact_id=contact.id, message_text="Kesho nina interview ya kazi pale Vodacom"
            )
            assert loop is not None
            assert loop.topic == "Job Interview / Usaili"
            assert loop.status == "open"

            # Retrieve active loops
            active = await get_active_open_loops(session, contact.id)
            assert len(active) == 1
            assert active[0].id == loop.id

            # Resolve loop
            await mark_loop_resolved(session, loop.id)
            active_after = await get_active_open_loops(session, contact.id)
            assert len(active_after) == 0

        return _go()

    _run(client, _test)


# ==============================================================================
# 5. Personal Taste Model & Relevance Graph
# ==============================================================================

def test_personal_taste_model(client: TestClient) -> None:
    def _test(session):
        async def _go():
            await ensure_taste_seeds(session)
            block = await build_taste_context_block(session, limit=6)
            assert "Book-Ed" in block
            assert "ARIA" in block
            assert "XAUUSD" in block

            # Reinforce taste
            updated = await record_taste_signal(
                session, item="Book-Ed", category="project", delta_affinity=0.04, context="Discussed deployment with friend"
            )
            assert updated.evidence_count > 5
            assert updated.affinity >= 0.95

        return _go()

    _run(client, _test)


# ==============================================================================
# 6. Shadow Mode & Divergence
# ==============================================================================

def test_shadow_mode_divergence(client: TestClient) -> None:
    # 1. Exact match
    score, reasons = compute_divergence("poa", "poa")
    assert score == 0.0

    # 2. Verbose candidate vs terse actual
    cand_verbose = "Hello there! I am doing very well today. How are you doing on this wonderful afternoon?"
    score_verb, reasons_verb = compute_divergence(cand_verbose, "niko fiti")
    assert score_verb > 0.4
    assert any("verbose" in r.lower() for r in reasons_verb)

    # 3. Question mismatch
    cand_q = "uko wapi sasa?"
    actual_stmt = "nipo home"
    score_q, reasons_q = compute_divergence(cand_q, actual_stmt)
    assert score_q > 0.2
    assert any("question" in r.lower() for r in reasons_q)

    # 4. Record row
    def _test(session):
        async def _go():
            contact = Contact(name="Sam", handle="sam@s.whatsapp.net")
            session.add(contact)
            await session.commit()

            eval_row = await record_shadow_evaluation(
                session,
                contact_id=contact.id,
                inbound_message_id=None,
                predicted_action="reply",
                candidate_reply=cand_verbose,
                actual_user_reply="niko fiti",
            )
            assert eval_row.id is not None
            assert eval_row.divergence_score == score_verb

        return _go()

    _run(client, _test)


# ==============================================================================
# 7. WhatsApp Observer Integration & Natural Cadence
# ==============================================================================

def test_observer_silence_on_terminal_acknowledgment(client: TestClient) -> None:
    """A natural human does not reply to 'sawa' or 'ok'; ARIA must maintain silence."""
    created = client.post(
        "/whatsapp/contacts", json={"name": "Dev", "handle": "dev@s.whatsapp.net", "relationship": "friend"}
    ).json()
    client.patch(f"/whatsapp/contacts/{created['id']}", json={"trust_level": "high", "autonomy_enabled": True})
    client.patch("/whatsapp/autonomy", json={"mode": "limited_autonomy"})

    # Send terminal message
    obs = client.post(
        "/whatsapp/simulate",
        json={"handle": "dev@s.whatsapp.net", "name": "Dev", "body": "sawa"},
    ).json()

    assert obs["draft"] is None, "Terminal acknowledgment 'sawa' must NOT produce a draft"
    assert obs["sent"] is False


def test_observer_open_loop_and_outbound_resolution(client: TestClient) -> None:
    """Incoming mention of an event opens a loop; Morice's outbound reply resolves it."""
    created = client.post(
        "/whatsapp/contacts", json={"name": "Juma", "handle": "juma@s.whatsapp.net", "relationship": "friend"}
    ).json()
    contact_id = created["id"]

    # 1. Incoming mentioning interview
    client.post(
        "/whatsapp/simulate",
        json={"handle": "juma@s.whatsapp.net", "name": "Juma", "body": "Nna usaili kesho asubuhi"},
    )

    def _check_open(session):
        async def _go():
            loops = await get_active_open_loops(session, contact_id)
            assert len(loops) == 1
            assert "Interview" in loops[0].topic or "Usaili" in loops[0].topic

        return _go()

    _run(client, _check_open)

    # 2. Morice sends outbound message touching on the usaili
    client.post(
        "/whatsapp/simulate",
        json={"handle": "juma@s.whatsapp.net", "name": "Juma", "body": "kila la heri kwenye usaili bro", "direction": "out"},
    )

    def _check_resolved(session):
        async def _go():
            loops = await get_active_open_loops(session, contact_id)
            assert len(loops) == 0, "Loop should be resolved by Morice's outbound reply"

        return _go()

    _run(client, _check_resolved)
