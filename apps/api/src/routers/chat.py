"""Chat endpoints.

Flow for sending a message:
  1. Save the user's message to the database.
  2. Send the whole conversation to the LLM and stream the reply to the
     browser chunk by chunk (Server-Sent Events style).
  3. When the stream ends, save the assistant's full reply.

If the stream is interrupted, whatever was generated so far is still saved,
so history never silently loses an exchange.
"""

import logging
import re
from typing import Literal
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src import commands
from src.assistant import agent, tools
from src.core import clock
from src.db import SessionMaker, get_session
from src.llm import get_router
from src.llm.base import ChatMessage
from src.memory import get_memory_service
from src.memory.service import MemoryService
from src.models import Conversation, Message
from src.routers.webhooks import WEBHOOK_PROVENANCE

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/conversations", tags=["chat"])

SYSTEM_PROMPT = (
    "You are ARIA, MORICE's personal AI assistant. Be concise, warm, and "
    "practical. MORICE is a beginner programmer: when a technical topic comes "
    "up, explain it simply and never assume prior knowledge."
)

# A spoken conversation can go on all day. Only the recent part is sent.
SPOKEN_HISTORY = 16

# From WhatsApp or the phone she answers and keeps his list, but does not work
# his PC: a message or a call is never enough for that, not even from his number.
NOT_FROM_AFAR = frozenset({"use_computer", "computer_control"})
ON_THE_PHONE = (
    "\n\nHe has called you on the phone and hears every word, so keep answers short. "
    "You cannot work his PC from here; he can ask for that on the dashboard or at the PC."
)
ON_WHATSAPP = (
    "\n\nHe is writing to you on WhatsApp. Keep it short. *Bold* takes single asterisks; no headings, tables or links. "
    "You cannot work his PC from here; he can ask for that on the dashboard or at the PC."
)

# Commands whose answer is only ARIA's words or his own. Anything else she
# answers herself may quote a message, a document or a web page.
OWN_WORDS = {"stop", "pause", "resume_refused", "bots_status", "remind", "remember"}

# A yes to what ARIA just asked. Only these words, alone, soon after.
YES = re.compile(r"(yes|yeah|yep|ndiyo|ndio|sawa|go ahead|do it|yes do it|yes go ahead|yes please|fanya hivyo|"
                 r"ndiyo fanya|ndio fanya|sawa fanya)( aria)?", re.IGNORECASE)
YES_WITHIN = timedelta(minutes=5)


# ---------- request/response shapes (validated by FastAPI) ----------

class ConversationOut(BaseModel):
    id: str
    title: str

    model_config = {"from_attributes": True}  # allows building from DB objects


class MessageOut(BaseModel):
    id: str
    role: str
    content: str

    model_config = {"from_attributes": True}


class SendMessageIn(BaseModel):
    # min/max length: reject empty spam and absurdly large payloads at the boundary.
    content: str = Field(min_length=1, max_length=32_000)
    # He will hear the answer, so it is short and has nothing only an eye can read.
    spoken: bool = False


# ---------- endpoints ----------

@router.post("", response_model=ConversationOut, status_code=201)
async def create_conversation(
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = Conversation()
    session.add(conversation)
    await session.commit()
    return conversation


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    session: AsyncSession = Depends(get_session),
) -> list[Conversation]:
    result = await session.execute(
        select(Conversation).order_by(Conversation.created_at.desc())
    )
    return list(result.scalars())


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: str, session: AsyncSession = Depends(get_session)
) -> list[Message]:
    await _get_conversation_or_404(session, conversation_id)
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    )
    return list(result.scalars())


@router.post("/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: SendMessageIn,
    session: AsyncSession = Depends(get_session),
    model_router=Depends(get_router),
    memory: MemoryService = Depends(get_memory_service),
) -> StreamingResponse:
    """Save the user message, then stream the assistant's reply as plain text.

    Some messages ARIA answers herself. "ARIA, briefing", "why did you send
    that?", "stop", "remember this: ...", "what do you remember about X",
    "research X" reach the capability that owns them instead of a chat model
    that cannot see any of it — see `src/commands.py` for why the matching is
    deterministic rather than model-judged.

    The memory service and the model router are handed to the command layer
    because some of those capabilities need them. They are the same instances
    this endpoint would have used, so a command and a conversation are looking
    at exactly the same memory.
    """
    conversation = await _get_conversation_or_404(session, conversation_id)
    return await respond(session, conversation, body.content, model_router, memory, spoken=body.spoken)


async def respond(
    session: AsyncSession, conversation: Conversation, content: str, model_router, memory: MemoryService,
    *, spoken: bool = False, channel: Literal["dashboard", "whatsapp", "phone"] = "dashboard",
) -> StreamingResponse:
    """Answer one message in a conversation. Typed or spoken, it is the same ARIA."""
    afar = channel != "dashboard"
    conversation_id = conversation.id

    # Checked before the retrieval below, which would otherwise embed and search
    # for a message that is never going to a model.
    handled = await commands.handle(
        session, content, memory=memory, model_router=model_router, spoken=spoken
    )
    if handled is not None:
        logger.info("Handled %r as the %s command", content[:60], handled.command)
        _record_user_message(session, conversation, content)
        session.add(
            Message(
                conversation_id=conversation_id,
                role="assistant",
                content=handled.reply,
                heard_others=handled.command not in OWN_WORDS,
            )
        )
        await session.commit()

        # Streamed like any other reply so nothing downstream needs to know the
        # difference, and stored so the conversation reads back correctly.
        async def command_reply():
            yield handled.reply

        return StreamingResponse(
            command_reply(), media_type="text/plain; charset=utf-8"
        )

    corr_id = f"corr_chat_{conversation_id}"
    from src.core.events import AriaEventType, emit_event

    emit_event(
        AriaEventType.MESSAGE_RECEIVED,
        source="CHAT",
        summary=f"User directive: '{content[:50]}...'",
        status="active",
        correlation_id=corr_id,
        payload={"conversation_id": conversation_id, "preview": content[:60]},
    )

    # RAG: fetch memories relevant to this message and give them to the model.
    # Only well-matching hits are included — irrelevant context hurts quality.
    # Skipped when he is talking: it costs him seconds of silence, and the
    # assistant can look things up itself when a question needs it.
    hits = [] if spoken else await memory.search(session, content, k=4)
    relevant = [h for h in hits if h.score >= 0.55]
    system_prompt = SYSTEM_PROMPT + {"whatsapp": ON_WHATSAPP, "phone": ON_THE_PHONE}.get(channel, "")
    if relevant:
        emit_event(
            AriaEventType.MEMORY_RETRIEVED,
            source="MEMORY",
            summary=f"Context retrieved: {len(relevant)} relevant memory item(s)",
            status="info",
            correlation_id=corr_id,
            payload={"hits": len(relevant)},
        )
        memory_block = "\n\n".join(
            f"[{h.kind}: {h.title}]\n{h.content}" for h in relevant
        )
        system_prompt += (
            "\n\nRelevant entries from MORICE's personal memory (use them when "
            "helpful; do not invent memories that are not listed):\n" + memory_block
        )

    # Load prior history BEFORE adding the new message, then append it.
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    )
    earlier = list(result.scalars())
    confirmed = _confirmed(earlier[-1] if earlier else None, content)
    if spoken or afar:
        earlier = earlier[-SPOKEN_HISTORY:]
        while earlier and earlier[0].role != "user":
            earlier.pop(0)
    heard_others = any(m.heard_others for m in earlier) or any(not _his_own(h) for h in relevant)
    history = [ChatMessage(role=m.role, content=m.content) for m in earlier]
    history.append(ChatMessage(role="user", content=content))

    _record_user_message(session, conversation, content)
    await session.commit()

    emit_event(
        AriaEventType.ARIA_THINKING,
        source="ARIA",
        summary="Generating response",
        status="active",
        correlation_id=corr_id,
    )

    async def stream():
        """Yield chunks to the browser; persist the full reply at the end."""
        parts: list[str] = []
        turn = None
        try:
            # Its own session: the request's may be closed while this is streaming.
            async with SessionMaker() as work:
                turn = tools.Turn(session=work, memory=memory, read_others=heard_others,
                                  barred=NOT_FROM_AFAR if afar else frozenset())
                async for chunk in agent.reply(
                    turn, model_router, history, system=system_prompt, spoken=spoken, confirmed=confirmed,
                ):
                    parts.append(chunk)
                    yield chunk
        finally:
            emit_event(
                AriaEventType.RESPONSE_GENERATED,
                source="ARIA",
                summary="Chat response completed",
                status="success",
                correlation_id=corr_id,
            )
            # Runs even if the client disconnects mid-stream. The request's
            # session may be closed by then, so persist with a fresh one.
            if parts:
                async with SessionMaker() as s:
                    s.add(
                        Message(
                            conversation_id=conversation_id,
                            role="assistant",
                            content="".join(parts),
                            heard_others=turn.read_others,
                            proposal=turn.proposal,
                        )
                    )
                    await s.commit()

    return StreamingResponse(stream(), media_type="text/plain; charset=utf-8")


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: str, session: AsyncSession = Depends(get_session)
) -> None:
    conversation = await _get_conversation_or_404(session, conversation_id)
    await session.delete(conversation)
    await session.commit()


def _his_own(hit) -> bool:
    """Judged by where it came from: a "note" can be a web page or a webhook's."""
    if hit.kind == "style":
        return hit.provenance != WEBHOOK_PROVENANCE
    return hit.provenance == commands.CHAT_MEMORY_PROVENANCE


def _confirmed(last: Message | None, content: str) -> dict | None:
    """The action ARIA asked about, if this is a plain yes to it. Used up either way."""
    if last is None or not last.proposal:
        return None
    asked, last.proposal = last.proposal, None
    words = " ".join(re.sub(r"[^\w\s]", " ", content).split())
    fresh = clock.now() - clock.as_utc(last.created_at) <= YES_WITHIN
    return asked if fresh and YES.fullmatch(words) else None


def _record_user_message(
    session: AsyncSession, conversation: Conversation, content: str
) -> None:
    """Store what MORICE said, and title the conversation on the first message.

    Not committed here: the caller decides when, because a command and a model
    reply commit at different points.
    """
    session.add(
        Message(
            conversation_id=conversation.id, role="user", content=content
        )
    )
    if not conversation.title or conversation.title == "New conversation":
        conversation.title = content[:60]


async def _get_conversation_or_404(
    session: AsyncSession, conversation_id: str
) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation
