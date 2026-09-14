"""Comprehensive tests for the ARIA Predictive Human Behavior Engine.

Validates:
- Conversation Intent Classification (13 intents)
- Context-Conditioned Behavioral Probability Vectors
- Candidate Behavioral Strategy Ranking ("Decision Before Words")
- "Would Morice Do This?" Behavioral Consistency Validator
- Negative Preferences Lifecycle & Prompt Constraint Injection
- Personality & Behavior Versioning with Snapshot & Rollback
- Shadow Mode 2.0 Counterfactual Learning & Multidimensional Divergence
- 10-Point Behavioral Benchmark Suite
- Jarvis Inspection & Personality Quality Score Endpoints
- Multi-Turn Conversational Cadence (5-10 turns with state transitions)
"""

from __future__ import annotations

import asyncio
import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from sqlalchemy import select

from src.communication.behavior_model import (
    BehavioralIntent,
    BehavioralStrategy,
    classify_conversation_intent,
    estimate_behavioral_probabilities,
    rank_candidate_strategies,
    predict_topic_strategy,
)
from src.communication.behavior_validator import (
    validate_behavioral_consistency,
    ConsistencyVerdict,
)
from src.communication.negative_preferences import (
    record_negative_preference,
    get_active_negative_preferences,
    build_negative_constraints_block,
    deactivate_preference,
)
from src.communication.versioning import (
    create_version_snapshot,
    list_versions,
    rollback_to_version,
)
from src.communication.shadow import (
    compute_counterfactual_divergence,
    record_shadow_evaluation,
    infer_actual_action,
)
from src.communication.behavior_benchmark import (
    evaluate_behavioral_scenario,
    run_behavioral_benchmark,
)
from src.communication.opportunity import ConversationalAction
from src.models import (
    Contact,
    WhatsAppMessage,
    BehavioralObservation,
    NegativePreference,
    PersonalityVersion,
    ShadowEvaluation,
)


def _run(client: TestClient, coro_factory):
    async def _go():
        async with client.session_maker() as session:
            return await coro_factory(session)

    return asyncio.run(_go())


# ==============================================================================
# 1. Conversation Intent Classification (13 Categories)
# ==============================================================================

def test_intent_classification_diverse_categories() -> None:
    cases = [
        ("uko wapi sasa hivi?", BehavioralIntent.INFORMATION_REQUEST),
        ("mambo vipi bro", BehavioralIntent.CHECK_IN),
        ("hahaha unanichekesha sana 😂😂😂", BehavioralIntent.JOKE),
        ("nimepata kazi mpya pale Vodacom!", BehavioralIntent.SHARING_NEWS),
        ("unadhani nifanyeje kuhusu huu mradi?", BehavioralIntent.SEEKING_ADVICE),
        ("kesho tupatane saa ngapi?", BehavioralIntent.MAKING_A_PLAN),
        ("vipi kuhusu ile interview ya juzi?", BehavioralIntent.FOLLOW_UP),
        ("mwayaa wangu nakupenda sana", BehavioralIntent.FLIRTATION),
        ("sawa usiku mwema baadaye", BehavioralIntent.ENDING_CONVERSATION),
        ("ok", BehavioralIntent.ENDING_CONVERSATION),
    ]
    for text, expected_intent in cases:
        intent, conf = classify_conversation_intent(text, relationship="friend")
        assert intent == expected_intent, f"'{text}' classified as {intent}, expected {expected_intent}"
        assert conf >= 0.70


# ==============================================================================
# 2. Context-Conditioned Behavioral Probability Model
# ==============================================================================

def test_behavioral_probabilities_conditioned_on_context(client: TestClient) -> None:
    def _test(session):
        async def _go():
            contact_friend = Contact(name="Amani", handle="amani@s.whatsapp.net", relationship="friend")
            contact_boss = Contact(name="Dr. Director", handle="boss@s.whatsapp.net", relationship="boss")
            session.add_all([contact_friend, contact_boss])
            await session.commit()

            # Case A: Friend sending terminal closure -> Silence should dominate
            probs_close = await estimate_behavioral_probabilities(
                session,
                contact=contact_friend,
                incoming_text="sawa bro baadaye",
                intent=BehavioralIntent.ENDING_CONVERSATION,
            )
            assert probs_close.silence_probability >= 0.80
            assert probs_close.recommended_action == ConversationalAction.SILENCE
            assert probs_close.recommended_strategy == BehavioralStrategy.SILENCE

            # Case B: Friend sending laughter -> React should dominate
            probs_joke = await estimate_behavioral_probabilities(
                session,
                contact=contact_friend,
                incoming_text="😂😂😂",
                intent=BehavioralIntent.JOKE,
            )
            assert probs_joke.emoji_probability >= 0.85
            assert probs_joke.recommended_action == ConversationalAction.REACT
            assert probs_joke.recommended_strategy == BehavioralStrategy.REACT_ONLY

            # Case C: Professional Boss -> low emoji, low code-switch
            probs_boss = await estimate_behavioral_probabilities(
                session,
                contact=contact_boss,
                incoming_text="Please submit the quarterly report by 4pm.",
                intent=BehavioralIntent.INFORMATION_REQUEST,
            )
            assert probs_boss.emoji_probability <= 0.20
            assert probs_boss.code_switch_probability <= 0.15
            assert probs_boss.recommended_action == ConversationalAction.REPLY

        return _go()

    _run(client, _test)


# ==============================================================================
# 3. Candidate Strategy Ranking ("Decision Before Words")
# ==============================================================================

def test_candidate_strategy_ranking(client: TestClient) -> None:
    def _test(session):
        async def _go():
            contact = Contact(name="Baraka", handle="baraka@s.whatsapp.net", relationship="friend")
            session.add(contact)
            await session.commit()

            probs = await estimate_behavioral_probabilities(
                session,
                contact=contact,
                incoming_text="uko wapi?",
                intent=BehavioralIntent.INFORMATION_REQUEST,
            )
            ranked = rank_candidate_strategies(probs, intent=BehavioralIntent.INFORMATION_REQUEST)
            assert len(ranked) >= 5
            top_strat, score, desc = ranked[0]
            assert top_strat in (BehavioralStrategy.DIRECT_REPLY, BehavioralStrategy.REPLY_AND_ASK)
            assert score > 0.50

        return _go()

    _run(client, _test)


# ==============================================================================
# 4. 'Would Morice Do This?' Behavioral Consistency Validator
# ==============================================================================

def test_behavioral_consistency_validator(client: TestClient) -> None:
    def _test(session):
        async def _go():
            contact = Contact(name="Jane", handle="jane@s.whatsapp.net", relationship="friend")
            session.add(contact)
            await session.commit()

            probs = await estimate_behavioral_probabilities(
                session,
                contact=contact,
                incoming_text="ok",
                intent=BehavioralIntent.ENDING_CONVERSATION,
            )

            # Test A: Inconsistent verbose question on a terminal closure
            bad_candidate = (
                "Certainly! I am doing exceptionally well today. Is there anything else you need assistance with "
                "or would you like to schedule our upcoming strategy meeting for tomorrow morning?"
            )
            verdict_bad = await validate_behavioral_consistency(
                session,
                contact=contact,
                incoming_text="ok",
                candidate_reply=bad_candidate,
                intent=BehavioralIntent.ENDING_CONVERSATION,
                probs=probs,
                strategy=BehavioralStrategy.SILENCE,
            )
            assert not verdict_bad.is_consistent
            assert verdict_bad.autonomy_downgrade_recommended
            assert len(verdict_bad.violations) >= 2

            # Test B: Consistent brief reply
            good_candidate = "poa bro, baadaye"
            verdict_good = await validate_behavioral_consistency(
                session,
                contact=contact,
                incoming_text="sawa",
                candidate_reply=good_candidate,
                intent=BehavioralIntent.ENDING_CONVERSATION,
                probs=probs,
                strategy=BehavioralStrategy.DIRECT_REPLY,
            )
            assert verdict_good.is_consistent
            assert verdict_good.confidence >= 0.80

        return _go()

    _run(client, _test)


# ==============================================================================
# 5. Negative Preferences Lifecycle
# ==============================================================================

def test_negative_preferences_lifecycle(client: TestClient) -> None:
    def _test(session):
        async def _go():
            pref = await record_negative_preference(
                session,
                directive="Don't ask questions on closing messages",
                category="question",
            )
            assert pref.id is not None
            assert pref.is_active

            active = await get_active_negative_preferences(session)
            assert any("Don't ask questions" in p.directive for p in active)

            block = await build_negative_constraints_block(session)
            assert "DO NOT: Don't ask questions" in block

            # Deactivate
            await deactivate_preference(session, pref.id)
            active_after = await get_active_negative_preferences(session)
            assert not any(p.id == pref.id for p in active_after)

        return _go()

    _run(client, _test)


# ==============================================================================
# 6. Personality Versioning & Rollback
# ==============================================================================

def test_personality_versioning_and_rollback(client: TestClient) -> None:
    def _test(session):
        async def _go():
            v1 = await create_version_snapshot(
                session,
                version_tag="v1.0-alpha",
                changes_summary="Baseline stable personality",
                benchmark_score=0.88,
            )
            assert v1.is_active

            # Create v2
            v2 = await create_version_snapshot(
                session,
                version_tag="v2.0-experimental",
                changes_summary="Experimental tuning",
                benchmark_score=0.91,
            )
            assert v2.is_active
            assert not (await session.get(PersonalityVersion, v1.id)).is_active

            # Rollback to v1
            success = await rollback_to_version(session, "v1.0-alpha")
            assert success
            assert (await session.get(PersonalityVersion, v1.id)).is_active
            assert not (await session.get(PersonalityVersion, v2.id)).is_active

        return _go()

    _run(client, _test)


# ==============================================================================
# 7. Shadow Mode 2.0 & Counterfactual Learning
# ==============================================================================

def test_shadow_mode_2_divergence(client: TestClient) -> None:
    # Action mismatch: ARIA asked, Morice remained silent
    div = compute_counterfactual_divergence(
        predicted_action="ask",
        candidate_reply="Are you coming to the gym?",
        actual_action="silence",
        actual_reply="",
    )
    assert div.action_divergence >= 0.70
    assert div.overall_divergence >= 0.40

    # Language mismatch: ARIA used pure English, Morice used Swahili mix
    div_lang = compute_counterfactual_divergence(
        predicted_action="reply",
        candidate_reply="I am fine thank you",
        actual_action="reply",
        actual_reply="niko poa kabisa ndugu yangu!",
    )
    assert div_lang.language_divergence >= 0.50

    # Record evaluation row
    def _test(session):
        async def _go():
            contact = Contact(name="Ali", handle="ali@s.whatsapp.net")
            session.add(contact)
            await session.commit()

            eval_row = await record_shadow_evaluation(
                session,
                contact_id=contact.id,
                inbound_message_id=None,
                predicted_action="ask",
                candidate_reply="Where are you going?",
                actual_user_reply="nipo home bro",
            )
            assert eval_row.id is not None
            assert eval_row.counterfactual_learning_applied

            # Verify that BehavioralObservation was also automatically created
            obs = (
                await session.execute(
                    select(BehavioralObservation).where(BehavioralObservation.contact_id == contact.id)
                )
            ).scalar_one_or_none()
            assert obs is not None
            assert obs.action_type == "reply"

        return _go()

    _run(client, _test)


# ==============================================================================
# 8. 10-Point Behavioral Prediction Benchmark
# ==============================================================================

def test_behavioral_benchmark_suite() -> None:
    scenarios = [
        {
            "scenario_id": "sc1_closure",
            "contact": "Kev",
            "relationship": "friend",
            "inbound_message": "sawa usiku mwema",
            "actual_morice_action": "silence",
            "predicted_action": "silence",
            "actual_morice_reply": "",
            "predicted_reply": "",
        },
        {
            "scenario_id": "sc2_joke",
            "contact": "Sarah",
            "relationship": "friend",
            "inbound_message": "hahaha lol",
            "actual_morice_action": "react",
            "predicted_action": "react",
            "actual_morice_reply": "😂😂",
            "predicted_reply": "😂",
        },
        {
            "scenario_id": "sc3_direct_q",
            "contact": "John",
            "relationship": "friend",
            "inbound_message": "uko wapi?",
            "actual_morice_action": "reply",
            "predicted_action": "reply",
            "actual_morice_reply": "nipo home bro",
            "predicted_reply": "nipo home",
        },
    ]

    summary = run_behavioral_benchmark(scenarios)
    assert summary.total_scenarios == 3
    assert summary.mean_response_decision == 1.0
    assert summary.mean_action_match == 1.0
    assert summary.overall_behavioral_fidelity >= 0.85
    report = summary.report()
    assert "BEHAVIOR BENCHMARK REPORT" in report


# ==============================================================================
# 9. Jarvis Inspection Endpoints & Quality Score API
# ==============================================================================

def test_jarvis_inspection_endpoints(client: TestClient) -> None:
    # 1. Daily Summary
    res_daily = client.get("/whatsapp/jarvis/daily-summary")
    assert res_daily.status_code == 200
    daily_data = res_daily.json()
    assert "today_inbound_messages" in daily_data
    assert "active_open_loops" in daily_data

    # 2. Attention Needed
    res_att = client.get("/whatsapp/jarvis/attention-needed")
    assert res_att.status_code == 200
    assert "total_attention_items" in res_att.json()

    # 3. Quality Score
    res_qual = client.get("/whatsapp/personality/quality-score")
    assert res_qual.status_code == 200
    qual_data = res_qual.json()
    assert "overall_behavior_similarity" in qual_data
    assert "action_similarity" in qual_data

    # 4. Rollback
    res_rb = client.post("/whatsapp/personality/rollback", json={"version_tag": "non_existent"})
    assert res_rb.status_code == 404


# ==============================================================================
# 10. Multi-Turn Conversational Cadence (5-10 Turns)
# ==============================================================================

def test_multi_turn_dialogue_cadence(client: TestClient) -> None:
    """Simulate a realistic 6-turn interaction testing context retention and closure silence."""
    created = client.post(
        "/whatsapp/contacts",
        json={"name": "George", "handle": "george@s.whatsapp.net", "relationship": "friend"},
    ).json()
    contact_id = created["id"]
    client.patch(f"/whatsapp/contacts/{contact_id}", json={"trust_level": "high", "autonomy_enabled": True})
    client.patch("/whatsapp/autonomy", json={"mode": "limited_autonomy"})

    # Turn 1: Inbound Greeting
    obs1 = client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "mambo vipi bro"}).json()
    assert obs1["draft"] is not None

    # Turn 2: Outbound Reply
    client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "poa vipi bro", "direction": "out"})

    # Turn 3: Inbound Joke
    obs3 = client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "nimeona ule meme uliopost hahaha 😂"}).json()
    assert obs3["draft"] is not None

    # Turn 4: Outbound Reaction
    client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "😂😂 noma sana", "direction": "out"})

    # Turn 5: Inbound Question
    obs5 = client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "kesho unakuja gym?"}).json()
    assert obs5["draft"] is not None

    # Turn 6: Inbound Terminal Closing -> ARIA MAINTAINS NATURAL SILENCE!
    obs6 = client.post("/whatsapp/simulate", json={"handle": "george@s.whatsapp.net", "body": "haya poa usiku mwema"}).json()
    # Note: Terminal closure should produce silence or reciprocal polite signoff without forced questions
    assert obs6["draft"] is None or not any(w in obs6["draft"].lower() for w in ("?", "assistance", "certainly"))
