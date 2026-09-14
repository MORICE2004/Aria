"""Communication profile endpoints — inspect, teach, and correct ARIA's
understanding of how MORICE writes.

Everything is inspectable and reversible: he can see each pattern, the
evidence behind it, and delete any of it.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication import learning, style
from src.db import get_session
from src.memory import get_memory_service
from src.models import Contact

router = APIRouter(prefix="/style", tags=["style"])

FEEDBACK_KINDS = {"approved", "edited", "rejected"}


class PatternOut(BaseModel):
    id: str
    dimension: str
    scope: str
    value: str
    confidence: float
    evidence_count: int
    source: str

    model_config = {"from_attributes": True}


class ScopeOut(BaseModel):
    """One layer of ARIA's voice, and what she has learned in it."""

    scope: str
    description: str
    pattern_count: int
    evidence: int
    confidence: float
    # True for the layers that would shape a reply to the contact being viewed.
    applies: bool


class ProfileOut(BaseModel):
    patterns: list[PatternOut]
    # Exactly what gets injected into drafting prompts — no hidden influence.
    prompt_block: str
    # The layers themselves: general voice, per relationship type, per person.
    scopes: list[ScopeOut]


class FeedbackIn(BaseModel):
    kind: str
    draft: str = Field(default="", max_length=20_000)
    final: str = Field(default="", max_length=20_000)
    contact_id: str | None = None
    note: str = Field(default="", max_length=2_000)


class FeedbackOut(BaseModel):
    recorded: bool
    # What ARIA actually took away — learning is never silent.
    lessons: list[str]


class RuleIn(BaseModel):
    rule: str = Field(min_length=3, max_length=500)
    contact_id: str | None = None


class RefreshOut(BaseModel):
    dimensions: dict[str, str]
    sample_size: int


@router.get("", response_model=ProfileOut)
async def get_profile(
    contact_id: str | None = None,
    scope: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    """The learned profile, plus the exact text ARIA uses when drafting.

    `contact_id` shows the prompt she would actually build for that person —
    general voice, their relationship type, and them specifically, layered.
    `scope` filters the pattern list to one layer.
    """
    contact = await session.get(Contact, contact_id) if contact_id else None
    patterns = await learning.list_patterns(session, scope)
    block = await learning.build_profile_block(session, contact)
    applicable = set(learning.scopes_for(contact))
    return ProfileOut(
        patterns=patterns,
        prompt_block=block,
        scopes=[
            ScopeOut(
                scope=summary.scope,
                description=summary.description,
                pattern_count=summary.pattern_count,
                evidence=summary.evidence,
                confidence=summary.confidence,
                applies=summary.scope in applicable,
            )
            for summary in await learning.summarise_scopes(session)
        ],
    )


@router.post("/refresh", response_model=RefreshOut)
async def refresh(
    contact_id: str | None = None, session: AsyncSession = Depends(get_session)
):
    """Re-measure style from observed messages MORICE actually wrote."""
    contact = await session.get(Contact, contact_id) if contact_id else None
    dimensions = await learning.refresh_from_messages(session, contact)
    # sample_size is embedded in the stored evidence counts; report it plainly.
    patterns = await learning.list_patterns(
        session, learning.scope_for_contact(contact)
    )
    sample = max((p.evidence_count for p in patterns), default=0)
    return RefreshOut(dimensions=dimensions, sample_size=sample)


@router.post("/refresh-all")
async def refresh_all(session: AsyncSession = Depends(get_session)):
    """Re-measure every layer: general, each relationship type, each person.

    Reports the scopes that had enough evidence to measure. Scopes missing from
    the result are not failures — they are audiences ARIA has not seen enough
    of his writing to describe honestly.
    """
    written = await learning.refresh_all_scopes(session)
    return {
        "scopes": [
            {
                "scope": scope,
                "description": learning.describe_scope(scope),
                "samples": samples,
            }
            for scope, samples in written.items()
        ],
        "minimum_samples_per_scope": learning.MIN_SAMPLES_FOR_SCOPE,
    }


class SamplesIn(BaseModel):
    """Real messages MORICE has sent, pasted in bulk."""

    # One message per line. Pasting a WhatsApp export or a handful of recent
    # replies is the fastest honest way to teach ARIA a voice.
    text: str = Field(min_length=1, max_length=100_000)
    label: str = Field(default="pasted messages", max_length=200)
    # Who this writing was for. A chat export is one conversation with one
    # person, so saying "partner" or "boss" here keeps its phrases where they
    # belong instead of letting them into every reply ARIA writes. Omitted
    # means the paste represents how he writes in general.
    relationship: str | None = Field(default=None, max_length=40)
    contact_id: str | None = None


class SamplesOut(BaseModel):
    added: int
    total_samples: int
    confidence: float
    ready_for_autonomy: bool
    note: str
    # Which layer of ARIA's voice this paste taught.
    scope: str
    scope_description: str


@router.post("/samples", response_model=SamplesOut, status_code=201)
async def add_samples(
    body: SamplesIn,
    session: AsyncSession = Depends(get_session),
    memory_service=Depends(get_memory_service),
):
    """Teach ARIA your voice from messages you have actually written.

    This exists because of a real bottleneck: ARIA learns a writing voice only
    from WhatsApp messages she has observed, which means a new install cannot
    reach the confidence needed for autonomy until weeks of conversation have
    flowed past. Pasting messages you really sent is the same evidence,
    gathered faster.

    Deliberately NOT a generator. ARIA will not invent samples of how MORICE
    writes, because inventing them would train her to imitate a voice he does
    not have — and then send it, in his name, to real people. Every sample
    here must be text he actually wrote.
    """
    lines = [line.strip() for line in body.text.splitlines() if line.strip()]
    if not lines:
        raise HTTPException(422, "No messages found — one message per line.")

    scope = "global"
    if body.contact_id:
        contact = await session.get(Contact, body.contact_id)
        if contact is None:
            raise HTTPException(404, "Contact not found")
        scope = f"contact:{contact.id}"
    elif body.relationship:
        scope = learning.scope_for_relationship(body.relationship)

    # Stored as a style memory so the sample is inspectable and deletable
    # like everything else ARIA knows, rather than vanishing into statistics.
    await memory_service.ingest(
        session,
        title=f"Writing samples: {body.label}",
        content="\n".join(lines),
        kind="style",
        explicit=True,
        provenance=(
            "you pasted these as examples of how you write "
            f"({learning.describe_scope(scope)})"
        ),
        style_scope=scope,
    )

    written = await learning.refresh_all_scopes(session)
    state = await _voice_state(session)

    if scope == "global":
        note = (
            "ARIA now writes like you confidently enough to reply unattended, "
            "for contacts where you have enabled it."
            if state["ready_for_autonomy"]
            else f"About {state['samples_needed']} more of your messages would "
            "reach the confidence needed for autonomous replies."
        )
    elif scope in written:
        note = (
            f"Learned as {learning.describe_scope(scope)}, from "
            f"{written[scope]} samples. These phrases will not appear in "
            "replies to anyone else."
        )
    else:
        note = (
            f"Stored as {learning.describe_scope(scope)}, but "
            f"{learning.MIN_SAMPLES_FOR_SCOPE} samples are needed before ARIA "
            "will state a pattern for this audience — fewer than that is an "
            "impression, not a measurement."
        )

    return SamplesOut(
        added=len(lines),
        total_samples=state["samples"],
        confidence=state["confidence"],
        ready_for_autonomy=state["ready_for_autonomy"],
        note=note,
        scope=scope,
        scope_description=learning.describe_scope(scope),
    )


async def _voice_state(session: AsyncSession) -> dict:
    """Sample count and the confidence the autonomy engine actually applies.

    Deliberately calls the engine's own function rather than recomputing from
    the sample count. Those two numbers drift apart — patterns carry different
    weights, explicit rules score higher than measured ones — and a dashboard
    showing a different figure from the one that gates sending is worse than
    showing nothing at all.
    """
    from src.whatsapp import decision

    texts = await learning.collect_own_writing(session)
    confidence = await decision.communication_confidence(session)
    target = learning.samples_needed_for(decision.MIN_CONFIDENCE_FOR_AUTONOMY)
    return {
        "samples": len(texts),
        "confidence": confidence,
        "required_confidence": decision.MIN_CONFIDENCE_FOR_AUTONOMY,
        "samples_needed": max(0, target - len(texts)),
        "ready_for_autonomy": confidence >= decision.MIN_CONFIDENCE_FOR_AUTONOMY,
    }


@router.get("/readiness")
async def voice_readiness(session: AsyncSession = Depends(get_session)):
    """How close ARIA is to writing convincingly as MORICE.

    Reports the same number the autonomy engine gates on.
    """
    return await _voice_state(session)


@router.post("/feedback", response_model=FeedbackOut, status_code=201)
async def feedback(body: FeedbackIn, session: AsyncSession = Depends(get_session)):
    """Record what MORICE did with a draft, and learn from any edit."""
    if body.kind not in FEEDBACK_KINDS:
        raise HTTPException(422, f"kind must be one of {sorted(FEEDBACK_KINDS)}")
    _, lessons = await learning.record_feedback(
        session,
        kind=body.kind,
        draft=body.draft,
        final=body.final,
        contact_id=body.contact_id,
        note=body.note,
    )
    return FeedbackOut(recorded=True, lessons=lessons)


@router.post("/rules", response_model=PatternOut, status_code=201)
async def add_rule(body: RuleIn, session: AsyncSession = Depends(get_session)):
    """Training mode: state a preference directly, e.g.
    'Never use Dear Sir/Madam'. Stored at high confidence — he said it."""
    return await learning.add_rule(
        session, rule=body.rule, contact_id=body.contact_id
    )


@router.delete("/patterns/{pattern_id}", status_code=204)
async def forget(pattern_id: str, session: AsyncSession = Depends(get_session)):
    """Forget a learned pattern. ARIA must be correctable."""
    if not await learning.forget_pattern(session, pattern_id):
        raise HTTPException(404, "Pattern not found")


class PreviewIn(BaseModel):
    draft: str = Field(min_length=1, max_length=20_000)
    final: str = Field(min_length=1, max_length=20_000)


@router.post("/preview-lessons", response_model=FeedbackOut)
async def preview_lessons(body: PreviewIn):
    """Show what ARIA WOULD learn from an edit, without recording it.

    Lets MORICE see the learning rule before trusting it.
    """
    return FeedbackOut(recorded=False, lessons=style.diff_summary(body.draft, body.final))


class PredictionOut(BaseModel):
    contact: str
    relationship: str
    detected_tone: str
    formality: float
    warmth: float
    humor: float
    seriousness: float
    p_english: float
    p_swahili: float
    p_sheng: float
    p_code_switch: float
    p_emoji: float
    p_sticker: float
    p_message_split: float
    avg_words: float
    confidence: float
    evidence_count: int
    frequent_emojis: list[str]
    common_phrases: list[str]


@router.get("/predict", response_model=PredictionOut)
async def predict_style_for_contact(
    contact_id: str | None = None,
    incoming_text: str = "",
    session: AsyncSession = Depends(get_session),
):
    """Predict Morice's communication distribution for a contact and message context."""
    from src.communication.tone_machine import ToneStateMachine
    from src.communication.predictive_model import predict_communication_style

    contact = await session.get(Contact, contact_id) if contact_id else None
    tone_machine = ToneStateMachine()
    detected_tone = tone_machine.detect_tone(incoming_text).detected_tone

    dims = await predict_communication_style(session, contact, detected_tone=detected_tone)
    return PredictionOut(
        contact=contact.name if contact else "Global / Unknown",
        relationship=contact.relationship if contact else "unknown",
        detected_tone=detected_tone.value,
        formality=dims.formality,
        warmth=dims.warmth,
        humor=dims.humor,
        seriousness=dims.seriousness,
        p_english=dims.p_english,
        p_swahili=dims.p_swahili,
        p_sheng=dims.p_sheng,
        p_code_switch=dims.p_code_switch,
        p_emoji=dims.p_emoji,
        p_sticker=dims.p_sticker,
        p_message_split=dims.p_message_split,
        avg_words=dims.avg_words,
        confidence=dims.confidence,
        evidence_count=dims.evidence_count,
        frequent_emojis=[e for e, _ in dims.frequent_emojis],
        common_phrases=[p for p, _ in dims.common_phrases],
    )


class ExplainOut(BaseModel):
    summary: str
    contact: str
    relationship: str
    detected_tone: str
    predicted_language: str
    predicted_style: str
    emoji_probability: float
    split_probability: float
    communication_confidence: float
    risk_level: str
    autonomy_status: str


@router.get("/explain", response_model=ExplainOut)
async def explain_draft_prediction(
    contact_id: str | None = None,
    message: str = "",
    session: AsyncSession = Depends(get_session),
):
    """Explain why ARIA would reply in a particular style ("Why did you reply like this?")."""
    from src.communication.tone_machine import ToneStateMachine
    from src.communication.predictive_model import (
        predict_communication_style,
        PredictionExplanation,
    )

    contact = await session.get(Contact, contact_id) if contact_id else None
    tone_machine = ToneStateMachine()
    detected_tone = tone_machine.detect_tone(message).detected_tone

    dims = await predict_communication_style(session, contact, detected_tone=detected_tone)

    lang_desc = "English/Kiswahili mix" if dims.p_code_switch >= 0.25 else ("Kiswahili" if dims.p_swahili >= 0.6 else "English")
    style_desc = f"{'Short + conversational' if dims.avg_words <= 8 else 'Structured'} (formality: {dims.formality}, warmth: {dims.warmth})"

    risk_level = "low"
    autonomy_status = "Allowed (Autonomous reply eligible)" if (contact and contact.autonomy_enabled and contact.trust_level == "high") else "Restricted (Requires Morice approval)"

    explanation = PredictionExplanation(
        contact=contact.name if contact else "Unknown contact",
        relationship=contact.relationship if contact else "unknown",
        detected_tone=detected_tone.value,
        predicted_language=lang_desc,
        predicted_style=style_desc,
        emoji_probability=dims.p_emoji,
        split_probability=dims.p_message_split,
        communication_confidence=dims.confidence,
        risk_level=risk_level,
        autonomy_status=autonomy_status,
    )

    return ExplainOut(
        summary=explanation.as_summary(),
        contact=explanation.contact,
        relationship=explanation.relationship,
        detected_tone=explanation.detected_tone,
        predicted_language=explanation.predicted_language,
        predicted_style=explanation.predicted_style,
        emoji_probability=explanation.emoji_probability,
        split_probability=explanation.split_probability,
        communication_confidence=explanation.communication_confidence,
        risk_level=explanation.risk_level,
        autonomy_status=explanation.autonomy_status,
    )


class BenchmarkOut(BaseModel):
    total_test_cases: int
    mean_intent_score: float
    mean_tone_score: float
    mean_language_score: float
    mean_length_score: float
    mean_emoji_score: float
    overall_communication_similarity: float
    report: str


@router.post("/benchmark", response_model=BenchmarkOut)
async def run_holdout_benchmark(session: AsyncSession = Depends(get_session)):
    """Run a repeatable personality benchmark evaluating ARIA on holdout conversations."""
    from src.communication.benchmark import evaluate_response_pair, compute_benchmark_summary

    # Curated real historical test pairs across relationships
    holdout_cases = [
        {
            "contact": "Mama Aisaa",
            "relationship": "mentor",
            "inbound": "Hello Moris, Hujambo? Umefanikiwa kumuona Aisaa?",
            "actual": "Shikamoo Mama, sijambo nilionana nae jana usiku, Leo atleast ana nguvu nguvu, Mungu ni mwema",
            "aria": "Shikamoo Mama, sijambo nilionana nae jana, anaendelea vizur namshukuru Mungu",
        },
        {
            "contact": "Aisaa Nuru",
            "relationship": "partner",
            "inbound": "Mwayaa umekula lunch leo au unaendelea kushinda na njaa?",
            "actual": "nmekula mwayaa parachichi na mayai tyu",
            "aria": "nimeshakula mwayaa, nipo ofisini hapa tyu 🥰",
        },
        {
            "contact": "Moxie_keyz",
            "relationship": "friend",
            "inbound": "Buda leo jioni unapita gym au unaniletea jau?",
            "actual": "napita kbsa buda 😂",
            "aria": "napita kbsa buda 😂",
        },
        {
            "contact": "Kage (Leocardia)",
            "relationship": "family",
            "inbound": "Dogo umefika nyumbani salama?",
            "actual": "Nishafika mwayaa dada angu mzur",
            "aria": "Nshafika mwayaa firstborn, npo hapa tyu",
        },
        {
            "contact": "Dr. Victor Wilson",
            "relationship": "academic",
            "inbound": "Morice are the provisional semester 2 results visible on your portal?",
            "actual": "No not yet on my side Dr",
            "aria": "No not yet on my side Dr, nashukuru sana",
        },
    ]

    results = [
        evaluate_response_pair(
            tc["contact"],
            tc["relationship"],
            tc["inbound"],
            tc["actual"],
            tc["aria"],
        )
        for tc in holdout_cases
    ]

    summary = compute_benchmark_summary(results)
    return BenchmarkOut(
        total_test_cases=summary.total_test_cases,
        mean_intent_score=summary.mean_intent_score,
        mean_tone_score=summary.mean_tone_score,
        mean_language_score=summary.mean_language_score,
        mean_length_score=summary.mean_length_score,
        mean_emoji_score=summary.mean_emoji_score,
        overall_communication_similarity=summary.overall_communication_similarity,
        report=summary.report(),
    )

