"""Calling ARIA: he speaks, she answers aloud, sentence by sentence.

One request is one thing he says. The answer is one JSON object per line, sent
as it is ready, so she starts speaking before she has finished thinking:

  {"conversation": "...", "heard": "..."}   what she understood; "" if nothing
  {"say": "...", "audio": "<mp3>"}          a sentence; audio is null if her voice failed
  {"done": true}
"""

import base64
import binascii
import contextlib
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_session
from src.llm import get_router
from src.memory import get_memory_service
from src.models import Conversation
from src.routers import chat
from src.voice.engine import Sentences, SpeechEngine, SpeechUnavailable, get_speech

router = APIRouter(prefix="/voice", tags=["voice"])


class TurnIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    # About three minutes of the plain sound the call page records.
    audio_base64: str = Field(default="", max_length=8_000_000)
    conversation_id: str = Field(default="", max_length=36)


def _line(**item) -> str:
    return json.dumps(item) + "\n"


@router.post("/warm", status_code=204)
async def warm(speech: SpeechEngine = Depends(get_speech)) -> None:
    """A call has started. If her voice is broken, the first turn is where he is told."""
    with contextlib.suppress(SpeechUnavailable):
        await speech.warm()


@router.post("/turn")
async def turn(
    body: TurnIn, session: AsyncSession = Depends(get_session), model_router=Depends(get_router),
    memory=Depends(get_memory_service), speech: SpeechEngine = Depends(get_speech),
) -> StreamingResponse:
    text = body.text.strip()
    if body.audio_base64:
        try:
            text = await speech.hear(base64.b64decode(body.audio_base64, validate=True))
        except binascii.Error as exc:
            raise HTTPException(422, "That is not sound") from exc
        except SpeechUnavailable as exc:
            raise HTTPException(503, f"I cannot hear you: {exc}") from exc
    if not text:
        return StreamingResponse(iter([_line(conversation=body.conversation_id, heard=""), _line(done=True)]),
                                 media_type="application/x-ndjson")

    conversation = await session.get(Conversation, body.conversation_id) if body.conversation_id else None
    if conversation is None:
        conversation = Conversation()
        session.add(conversation)
        await session.commit()
    conversation_id = conversation.id
    answer = await chat.respond(session, conversation, text, model_router, memory, spoken=True)

    async def spoken():
        yield _line(conversation=conversation_id, heard=text)
        cut, able = Sentences(), True

        async def said(sentence: str) -> str:
            nonlocal able
            sound = None
            if able:
                try:
                    sound = base64.b64encode((await speech.say(sentence, "mp3"))[0]).decode()
                except SpeechUnavailable:
                    able = False         # he reads the rest instead of waiting for each to fail
            return _line(say=sentence, audio=sound)

        async for chunk in answer.body_iterator:
            for sentence in cut.feed(chunk):
                yield await said(sentence)
        for sentence in cut.finish():
            yield await said(sentence)
        yield _line(done=True)

    return StreamingResponse(spoken(), media_type="application/x-ndjson")
