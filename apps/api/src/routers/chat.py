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

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src import commands
from src.db import SessionMaker, get_session
from src.llm import get_router
from src.llm.base import ChatMessage
from src.llm.router import TaskClass
from src.memory import get_memory_service
from src.memory.service import MemoryService
from src.models import Conversation, Message

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/conversations", tags=["chat"])

SYSTEM_PROMPT = (
    "You are ARIA, MORICE's personal AI assistant. Be concise, warm, and "
    "practical. MORICE is a beginner programmer: when a technical topic comes "
    "up, explain it simply and never assume prior knowledge."
)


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

    # Checked before the retrieval below, which would otherwise embed and search
    # for a message that is never going to a model.
    handled = await commands.handle(
        session, body.content, memory=memory, model_router=model_router
    )
    if handled is not None:
        logger.info("Handled %r as the %s command", body.content[:60], handled.command)
        _record_user_message(session, conversation, body.content)
        session.add(
            Message(
                conversation_id=conversation_id,
                role="assistant",
                content=handled.reply,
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
        summary=f"User directive: '{body.content[:50]}...'",
        status="active",
        correlation_id=corr_id,
        payload={"conversation_id": conversation_id, "preview": body.content[:60]},
    )

    # RAG: fetch memories relevant to this message and give them to the model.
    # Only well-matching hits are included — irrelevant context hurts quality.
    hits = await memory.search(session, body.content, k=4)
    relevant = [h for h in hits if h.score >= 0.55]
    system_prompt = SYSTEM_PROMPT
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
    history = [ChatMessage(role=m.role, content=m.content) for m in result.scalars()]
    history.append(ChatMessage(role="user", content=body.content))

    _record_user_message(session, conversation, body.content)
    await session.commit()

    # Conversation is CONVERSE-class work: local by default (free and private),
    # cloud if CONVERSE_LOCAL=false.
    routed = model_router.resolve(TaskClass.CONVERSE, session)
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
        try:
            async for chunk in routed.provider.stream_chat(
                history, system=system_prompt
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
