"""Comprehensive tests for the ARIA Continuous Personal Learning Engine.

Validates:
1. Deep Edit Transformation Analysis (analyze_edit_transformation)
2. Continuous Learning Loop & Evidence-Weighted Learning (record_continuous_learning_event)
3. 20-Habit Behavioral Model with Exponential Recency Decay (habit_model.py)
4. Multi-Scoped Negative Preferences (negative_preferences.py)
5. Shadow Mode 2.5 Nine-Dimensional Divergence Tracking (shadow.py)
6. Safe Conversation Initiation Engine & Opportunity Gating (initiation.py)
7. Relationship Graph Engine & Comprehensive Profiles (relationship_graph.py)
8. Autonomy Graduation & Reliability Scoring (graduation.py)
9. Personality Drift Monitor & Real-Time Alerting (drift_monitor.py)
10. Natural User Control Commands Parser & Dispatcher (user_commands.py)
11. 110-Scenario Holdout Behavioral Benchmark (behavior_benchmark.py)
12. Jarvis Reporting & Audit Endpoints (/learning-report, /self-audit, /command)
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from src.communication.learning_loop import (
    analyze_edit_transformation,
    record_continuous_learning_event,
    EvidenceWeight,
)
from src.communication.habit_model import (
    ConversationalHabit,
    DEFAULT_HABIT_PRIORS,
    compute_recency_weight,
    record_habit_observation,
    estimate_habit_probability,
    get_top_habits_profile,
)
from src.communication.negative_preferences import (
    record_negative_preference,
    get_active_negative_preferences,
    build_negative_constraints_block,
    deactivate_preference,
)
from src.communication.shadow import (
    compute_counterfactual_divergence,
    record_shadow_evaluation,
)
from src.communication.initiation import (
    evaluate_initiation_opportunity,
    CandidateTopic,
)
from src.communication.relationship_graph import (
    get_relationship_profile,
)
from src.communication.graduation import (
    evaluate_autonomy_readiness,
)
from src.communication.drift_monitor import (
    evaluate_personality_drift,
)
from src.communication.user_commands import (
    parse_and_execute_user_command,
)
from src.communication.behavior_benchmark import (
    generate_100_behavioral_scenarios,
    run_behavioral_benchmark,
)
from src.models import (
    Contact,
    ConversationState,
    OpenConversationLoop,
    PersonalTaste,
    BehavioralHabit,
    NegativePreference,
    ShadowEvaluation,
    LearningEvent,
    OutboundMessage,
)
from src.main import app


def _run(client: TestClient, coro_factory):
    async def _go():
        async with client.session_maker() as session:
            return await coro_factory(session)

    return asyncio.run(_go())


# ---------------------------------------------------------------------------
# 1. DEEP EDIT TRANSFORMATION ANALYSIS
# ---------------------------------------------------------------------------

def test_analyze_edit_transformation_formality_and_casing():
    draft = "Dear Gabriel, I hope this message finds you well. Kindly review the attached documents."
    final = "hey bro, check these out when you can"
    t = analyze_edit_transformation(draft, final)

    assert t.greeting_changed is True
    assert t.old_greeting == "Dear"
    assert t.new_greeting == "hey"
    assert t.capitalization_changed is True
    assert t.formality_decreased is True
    assert t.formality_increased is False
    assert t.length_ratio < 1.0
    assert t.words_cut > 0
    assert t.relationship_marker_added is True
    assert t.relationship_marker == "bro"
    assert any("casual lowercase" in l for l in t.lessons)
    assert any("formal phrasing" in l for l in t.lessons)


def test_analyze_edit_transformation_language_and_questions():
    draft = "Are we still meeting today at 4pm for the project discussion?"
    final = "mambo vipi, leo tunakutana saa ngapi?"
    t = analyze_edit_transformation(draft, final)

    assert t.language_changed is True
    assert t.swahili_added is True
    assert t.swahili_removed is False
    assert t.question_removed is False
    assert any("Kiswahili" in l for l in t.lessons)


def test_analyze_edit_transformation_question_removed_and_emojis():
    draft = "Got it, thanks for letting me know! Did you also complete the task?"
    final = "sawa poa kabisa 👍"
    t = analyze_edit_transformation(draft, final)

    assert t.question_removed is True
    assert t.emoji_added is True
    assert t.length_ratio < 0.65
    assert any("removed unprompted question" in l for l in t.lessons)
    assert any("added expressive emoji" in l for l in t.lessons)


# ---------------------------------------------------------------------------
# 2. CONTINUOUS LEARNING LOOP WITH EVIDENCE WEIGHTS
# ---------------------------------------------------------------------------

def test_record_continuous_learning_event_with_edit(client: TestClient):
    def _test(session):
        async def _go():
            contact = Contact(
                name="Alex Mwangi",
                handle="+254700111222",
                relationship="friend",
                trust_level="normal",
            )
            session.add(contact)
            await session.commit()

            draft = "Dear Alex, I hope you are well. Are you free tomorrow?"
            final = "mambo alex, uko free kesho?"

            event, lessons = await record_continuous_learning_event(
                session,
                contact_id=contact.id,
                kind="edited",
                draft=draft,
                final=final,
                note="Manual edit by Morice",
                weight=EvidenceWeight.MANUAL_CORRECTION.value,
            )

            assert event.id is not None
            assert event.kind == "edited"
            assert len(lessons) > 0

            # Auto-created negative preferences should exist
            prefs = await get_active_negative_preferences(session, contact_id=contact.id, relationship=contact.relationship)
            assert len(prefs) >= 1
            # Check language preference updated to kiswahili
            await session.refresh(contact)
            assert contact.language_preference == "kiswahili"

        return _go()

    _run(client, _test)


def test_record_continuous_learning_event_approved(client: TestClient):
    def _test(session):
        async def _go():
            event, lessons = await record_continuous_learning_event(
                session,
                contact_id=None,
                kind="approved",
                draft="poa sana bro",
                final="poa sana bro",
                weight=EvidenceWeight.SINGLE_UNCORRECTED.value,
            )
            assert event.kind == "approved"
            assert "approved without modification" in lessons[0]

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 3. 20-HABIT BEHAVIORAL MODEL WITH EXPONENTIAL RECENCY WEIGHTING
# ---------------------------------------------------------------------------

def test_compute_recency_weight():
    now = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    # Today
    w_today = compute_recency_weight(now, now)
    assert math.isclose(w_today, 1.0, rel_tol=1e-3)

    # 14 days ago (~1 half-life, exp(-0.0495 * 14) ~= 0.50)
    fourteen_days_ago = now - timedelta(days=14)
    w_14d = compute_recency_weight(fourteen_days_ago, now)
    assert 0.45 <= w_14d <= 0.55

    # 60 days ago
    sixty_days_ago = now - timedelta(days=60)
    w_60d = compute_recency_weight(sixty_days_ago, now)
    assert w_60d < 0.10


def test_habit_model_record_and_estimate(client: TestClient):
    def _test(session):
        async def _go():
            contact = Contact(name="Kage", handle="+254711223344", relationship="close_friend")
            session.add(contact)
            await session.commit()

            # Prior baseline before observations
            est_prior = await estimate_habit_probability(
                session,
                habit_type=ConversationalHabit.MAKE_JOKE,
                contact_id=contact.id,
                relationship="close_friend",
            )
            assert est_prior.sample_count == 0
            assert math.isclose(est_prior.probability, DEFAULT_HABIT_PRIORS[ConversationalHabit.MAKE_JOKE.value])

            # Record repeated habit observations
            for _ in range(5):
                await record_habit_observation(
                    session,
                    habit_type=ConversationalHabit.MAKE_JOKE,
                    scope_type="contact",
                    scope_value=contact.id,
                    increment=1,
                )

            est_after = await estimate_habit_probability(
                session,
                habit_type=ConversationalHabit.MAKE_JOKE,
                contact_id=contact.id,
                relationship="close_friend",
            )
            assert est_after.sample_count == 5
            assert est_after.confidence > est_prior.confidence
            assert est_after.probability > est_prior.probability

        return _go()

    _run(client, _test)


def test_get_top_habits_profile(client: TestClient):
    def _test(session):
        async def _go():
            profile = await get_top_habits_profile(session, relationship="friend", limit=4)
            assert len(profile) <= 4
            for h in profile:
                assert 0.0 <= h.probability <= 1.0
                assert h.confidence > 0.0

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 4. MULTI-SCOPED NEGATIVE PREFERENCES
# ---------------------------------------------------------------------------

def test_multi_scoped_negative_preferences(client: TestClient):
    def _test(session):
        async def _go():
            contact1 = Contact(name="Aisaa", handle="+254799001122", relationship="partner")
            contact2 = Contact(name="Boss Man", handle="+491741122334", relationship="boss")
            session.add_all([contact1, contact2])
            await session.commit()

            # Global preference: No corporate jargon
            await record_negative_preference(
                session,
                directive="Never say 'I hope this finds you well'",
                category="cliche",
                scope_type="global",
                scope_value="",
            )

            # Relationship preference: In romantic chats, never be formal
            await record_negative_preference(
                session,
                directive="Never call partner 'sir' or 'madam'",
                category="tone",
                scope_type="relationship",
                scope_value="partner",
            )

            # Contact-specific preference: Only for contact2
            await record_negative_preference(
                session,
                directive="Do not use slang with Boss Man",
                category="slang",
                scope_type="contact",
                scope_value=contact2.id,
                contact_id=contact2.id,
            )

            # For partner: should have global + partner relationship, but NOT contact2 preference
            partner_prefs = await get_active_negative_preferences(
                session, contact_id=contact1.id, relationship="partner"
            )
            directives_p = [p.directive for p in partner_prefs]
            assert any("finds you well" in d for d in directives_p)
            assert any("sir" in d for d in directives_p)
            assert not any("slang with Boss Man" in d for d in directives_p)

            # For boss: should have global + boss-specific preference
            boss_prefs = await get_active_negative_preferences(
                session, contact_id=contact2.id, relationship="boss"
            )
            directives_b = [p.directive for p in boss_prefs]
            assert any("finds you well" in d for d in directives_b)
            assert any("slang with Boss Man" in d for d in directives_b)
            assert not any("sir" in d for d in directives_b)

            # Constraint block builder
            block = await build_negative_constraints_block(session, contact_id=contact2.id, relationship="boss")
            assert "NEGATIVE CONSTRAINTS" in block
            assert "slang with Boss Man" in block

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 5. SHADOW MODE 2.5 NINE-DIMENSIONAL DIVERGENCE TRACKING
# ---------------------------------------------------------------------------

def test_shadow_mode_nine_divergence_vectors():
    div = compute_counterfactual_divergence(
        predicted_action="reply",
        candidate_reply="Dear Morice, certainly I can look into this for you right away. Are there any other details?",
        actual_action="react",
        actual_reply="👍",
    )

    assert div.action_divergence >= 0.40  # reply vs react
    assert div.tone_divergence > 0.0  # formal vs terse
    assert div.length_divergence > 0.5  # long vs 1 char
    assert div.question_divergence > 0.5  # asked question vs no question
    assert div.emoji_divergence >= 0.5  # no emoji vs emoji
    assert div.overall_divergence > 0.4
    assert len(div.reasons) >= 2


def test_record_shadow_evaluation_persists_9_vectors(client: TestClient):
    def _test(session):
        async def _go():
            contact = Contact(name="Shadow Test", handle="+1234567890", relationship="friend")
            session.add(contact)
            await session.commit()

            shadow_eval = await record_shadow_evaluation(
                session,
                contact_id=contact.id,
                inbound_message_id=None,
                predicted_action="reply",
                candidate_reply="hello friend, I am fine",
                actual_user_reply="mambo vipi bro, niko poa",
                actual_action="reply",
            )

            assert shadow_eval.id is not None
            assert shadow_eval.action_divergence == 0.0  # both reply
            assert shadow_eval.code_switch_divergence > 0.0  # swahili divergence
            assert shadow_eval.tone_divergence >= 0.0
            assert shadow_eval.length_divergence >= 0.0

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 6. SAFE CONVERSATION INITIATION ENGINE
# ---------------------------------------------------------------------------

def test_evaluate_initiation_opportunity_safety_gates():
    now = datetime.now(timezone.utc)
    paused_contact = Contact(
        name="Paused",
        handle="+1",
        relationship="friend",
        paused=True,
    )
    opp_paused = evaluate_initiation_opportunity(paused_contact, None, now=now)
    assert opp_paused.should_initiate is False
    assert opp_paused.opportunity_score == 0.0
    assert "paused" in opp_paused.reasons[0].lower()

    never_auto = Contact(
        name="VIP",
        handle="+2",
        relationship="boss",
        trust_level="never_autonomous",
    )
    opp_never = evaluate_initiation_opportunity(never_auto, None, now=now)
    assert opp_never.should_initiate is False
    assert opp_never.opportunity_score == 0.0


def test_evaluate_initiation_opportunity_cadence_and_loops():
    now = datetime.now(timezone.utc)
    partner = Contact(
        name="Aisaa",
        handle="+254799001122",
        relationship="partner",
        trust_level="normal",
    )

    # 1. Premature check-in (< 6 hours ago)
    state_recent = ConversationState(
        contact_id=partner.id,
        last_message_at=now - timedelta(hours=2),
    )
    opp_recent = evaluate_initiation_opportunity(partner, state_recent, now=now)
    assert opp_recent.should_initiate is False
    assert any("premature" in r.lower() for r in opp_recent.reasons)

    # 2. Good cadence (2 days ago) + Active Open Loop
    state_2d = ConversationState(
        contact_id=partner.id,
        last_message_at=now - timedelta(days=2),
    )
    loop = OpenConversationLoop(
        contact_id=partner.id,
        topic="job interview",
        description="She had a big interview on Friday",
        status="open",
    )
    tastes = [
        PersonalTaste(category="interest", item="Jazz", affinity=0.9),
    ]

    opp_good = evaluate_initiation_opportunity(
        partner, state_2d, open_loops=[loop], tastes=tastes, now=now
    )
    assert opp_good.should_initiate is True
    assert opp_good.opportunity_score >= 0.65
    assert opp_good.best_candidate_topic is not None
    assert opp_good.best_candidate_topic.topic == "job interview"
    assert opp_good.best_candidate_topic.category == "open_loop"


# ---------------------------------------------------------------------------
# 7. RELATIONSHIP GRAPH ENGINE
# ---------------------------------------------------------------------------

def test_get_relationship_profile(client: TestClient):
    def _test(session):
        async def _go():
            contact = Contact(
                name="Princess Kage",
                handle="+254711000000",
                relationship="close_friend",
                trust_level="normal",
                allowed_topics=["design", "travel"],
                restricted_topics=["sensitive_finance"],
            )
            session.add(contact)
            await session.commit()

            loop = OpenConversationLoop(
                contact_id=contact.id,
                topic="flight booking",
                description="Trip to Nairobi",
                status="open",
            )
            session.add(loop)
            await session.commit()

            profile = await get_relationship_profile(session, contact)

            assert profile.name == "Princess Kage"
            assert profile.relationship == "close_friend"
            assert "flight booking" in profile.active_open_loops
            assert "design" in profile.common_topics
            assert any("sensitive_finance" in b for b in profile.boundaries)
            assert profile.overall_confidence >= 0.35

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 8. AUTONOMY GRADUATION ENGINE
# ---------------------------------------------------------------------------

def test_evaluate_autonomy_readiness_low_vs_high_risk(client: TestClient):
    def _test(session):
        async def _go():
            # Low-risk friend with high reliability
            friend = Contact(
                name="Good Friend",
                handle="+254722334455",
                relationship="friend",
                trust_level="normal",
                autonomy_enabled=False,
            )
            # High-risk recruiter
            recruiter = Contact(
                name="Tech Recruiter",
                handle="+14155550199",
                relationship="recruiter",
                trust_level="normal",
                autonomy_enabled=False,
            )
            session.add_all([friend, recruiter])
            await session.commit()

            grad_friend = await evaluate_autonomy_readiness(session, friend)
            assert grad_friend.risk_level == "low"
            assert grad_friend.autonomy_reliability > 0.50

            grad_recruiter = await evaluate_autonomy_readiness(session, recruiter)
            assert grad_recruiter.risk_level == "high"
            assert grad_recruiter.ready_for_elevation is False
            assert "high-risk" in grad_recruiter.recommendation.lower()

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 9. PERSONALITY DRIFT MONITOR
# ---------------------------------------------------------------------------

def test_evaluate_personality_drift_clean():
    clean_messages = [
        "poa bro, niko fiti sana 👍",
        "sawa tutaongea baadaye mzee",
        "mambo vipi, niaje leo?",
        "haha kabisa bro!",
    ]
    report = evaluate_personality_drift(clean_messages, baseline_avg_words=6.0)
    assert report.has_critical_drift is False
    assert report.overall_drift_score < 0.40
    assert "stable" in report.recommendation.lower() or "authentic" in report.recommendation.lower()


def test_evaluate_personality_drift_detected():
    drifting_messages = [
        "Certainly, I would be happy to assist you with this matter. Per our conversation, please find the details.",
        "I hope this finds you well. Feel free to reach out if you require further assistance or clarification?",
        "Kindly note that we can schedule a meeting at your earliest convenience to review the agenda.",
        "Certainly, let me know if you need anything else from my end regarding the proposal?",
    ]
    report = evaluate_personality_drift(
        drifting_messages,
        baseline_avg_words=6.0,
        baseline_swahili_rate=0.5,
        baseline_emoji_rate=0.5,
    )
    assert report.has_critical_drift is True
    assert report.overall_drift_score > 0.50
    drifting_metrics = [s.metric_name for s in report.signals if s.is_drifting]
    assert "cliche_drift" in drifting_metrics
    assert "verbosity_drift" in drifting_metrics
    assert "code_switch_loss" in drifting_metrics


# ---------------------------------------------------------------------------
# 10. NATURAL USER CONTROL COMMANDS
# ---------------------------------------------------------------------------

def test_user_commands_pause_autonomy(client: TestClient):
    def _test(session):
        async def _go():
            contact = Contact(name="Spammy", handle="+12345", autonomy_enabled=True, paused=False)
            session.add(contact)
            await session.commit()

            res = await parse_and_execute_user_command(
                session, "ARIA, stop responding to her", contact_id=contact.id
            )
            assert res.recognized is True
            assert res.command_type == "pause_autonomy"

            await session.refresh(contact)
            assert contact.autonomy_enabled is False
            assert contact.paused is True

        return _go()

    _run(client, _test)


def test_user_commands_more_casual_and_less_english(client: TestClient):
    def _test(session):
        async def _go():
            res_casual = await parse_and_execute_user_command(session, "ARIA, be more casual")
            assert res_casual.recognized is True
            assert res_casual.command_type == "adjust_tone"

            res_lang = await parse_and_execute_user_command(session, "ARIA, less english more swahili")
            assert res_lang.recognized is True
            assert res_lang.command_type == "adjust_language"

        return _go()

    _run(client, _test)


def test_user_commands_no_questions_and_exact_speech(client: TestClient):
    def _test(session):
        async def _go():
            res_q = await parse_and_execute_user_command(session, "ARIA, don't ask questions")
            assert res_q.recognized is True
            assert res_q.command_type == "suppress_questions"

            res_exact = await parse_and_execute_user_command(session, "ARIA, that's exactly how I talk")
            assert res_exact.recognized is True
            assert res_exact.command_type == "positive_reinforcement"

        return _go()

    _run(client, _test)


# ---------------------------------------------------------------------------
# 11. 110-SCENARIO HOLDOUT BEHAVIORAL BENCHMARK
# ---------------------------------------------------------------------------

def test_110_scenario_holdout_benchmark():
    scenarios = generate_100_behavioral_scenarios()
    assert len(scenarios) >= 100  # Actually 110 scenarios

    summary = run_behavioral_benchmark(scenarios)
    assert summary.total_scenarios == len(scenarios)
    assert summary.overall_behavioral_fidelity >= 0.85
    assert summary.mean_response_decision >= 0.90
    assert summary.mean_action_match >= 0.85
    assert summary.mean_language_match >= 0.80


# ---------------------------------------------------------------------------
# 12. JARVIS REPORTING & AUDIT ENDPOINTS
# ---------------------------------------------------------------------------

def test_jarvis_learning_report_endpoint(client: TestClient):
    resp = client.get("/whatsapp/jarvis/learning-report")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "summary" in data
    assert "recent_transformations" in data
    assert "top_habits" in data
    assert "negative_preferences" in data


def test_jarvis_self_audit_endpoint(client: TestClient):
    resp = client.get("/whatsapp/jarvis/self-audit")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "personality_drift" in data
    assert "benchmark_fidelity" in data
    assert "autonomy_readiness" in data
    assert data["benchmark_fidelity"]["total_scenarios"] >= 100


def test_jarvis_command_endpoint(client: TestClient):
    payload = {
        "command": "ARIA, more casual please",
    }
    resp = client.post("/whatsapp/jarvis/command", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["recognized"] is True
    assert data["command_type"] == "adjust_tone"
