"""One phone call with ARIA, after the caller has given the code.

Twilio sends the caller's sound over a WebSocket and plays what is sent back.
He is heard while she speaks, so he can cut in by talking or with any key.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import time

from fastapi import WebSocket, WebSocketDisconnect

from src.db import SessionMaker
from src.models import Conversation
from src.phone.sound import Ear, wav
from src.routers import chat
from src.voice.engine import Sentences, SpeechUnavailable

logger = logging.getLogger(__name__)

LONGEST_CALL_S = 30 * 60       # a call left open by mistake must not run up a bill
STILL_THERE_S = 25
ONE_MOMENT_S = 3.0             # silence on a phone sounds like a dropped line
CUTS_IN_AFTER_S = 0.4
PIECE = 4000                   # half a second
HUSHED = "OK. Say stop everything if you want me to stop working too."

_BYE = re.compile(r"\W*(?:ok(?:ay)?\W+)?(?:thanks?(?: you)?\W+)?(?:good[\s-]*bye|bye(?:\W+bye)?|hang up|kwaheri)(?:\W+aria)?\W*", re.I)
# Only used for what is said over her. The words after "stop" are what a quick
# "stop" sounds like to her on a phone line.
_HUSH = re.compile(r"\W*(?:aria\W+)?(?:(?:stop|top|shop|jop|chop)(?: it| talking)?|quiet|enough|acha|simama|nyamaza)(?:\W+aria)?\W*", re.I)


class Call:
    def __init__(self, socket: WebSocket, stream: str, *, model_router, memory, speech, ending) -> None:
        self._socket, self._stream = socket, stream
        self._model_router, self._memory, self._speech = model_router, memory, speech
        self._ear = Ear()
        self._state = "thinking"          # thinking, speaking or listening
        self._turn = 0                    # a mark or sound from an earlier turn means nothing
        self._answering: asyncio.Task | None = None
        self._checking: asyncio.Task | None = None
        self._conversation = ""
        self._cut_in = False
        self._since = time.monotonic()
        self._asked_if_there = False
        self._ending = ending             # told the last words, for the phone company to say

    async def run(self) -> None:
        clock = asyncio.create_task(self._watch_the_clock())
        self._begin(self._speak("Hello, ARIA here. What can I do for you?"))
        try:
            while True:
                await self._heard(json.loads(await self._socket.receive_text()))
        except (WebSocketDisconnect, RuntimeError):       # he hung up, or she did
            pass
        finally:
            for task in (clock, self._answering, self._checking):
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task

    # ---------- what comes in ----------

    async def _heard(self, message: dict) -> None:
        event = message.get("event")
        if event == "media" and self._state != "thinking":
            await self._sound(base64.b64decode(message["media"]["payload"]))
        elif event == "dtmf" and self._state == "speaking":
            await self._hush()
        elif event == "mark" and message["mark"]["name"] == str(self._turn):
            self._listen()
        elif event == "stop":
            raise WebSocketDisconnect

    async def _sound(self, block: bytes) -> None:
        speaking = self._state == "speaking"
        said = self._ear.feed(block, over_her=speaking)
        if speaking:
            if self._ear.talking and self._ear.spoken_s >= CUTS_IN_AFTER_S:
                await self._hush(keep_hearing=True)
            elif said:                    # a cough, or a quick "stop"
                self._checking = asyncio.create_task(self._was_it_stop(said, self._turn))
        elif said:
            cut_in, self._cut_in = self._cut_in, False
            self._begin(self._answer(said, cut_in))

    async def _hush(self, keep_hearing: bool = False) -> None:
        """Stop speaking at once, and drop whatever was still to come."""
        if self._answering:
            self._answering.cancel()
        self._turn += 1
        await self._send(event="clear")
        self._listen(keep_hearing)
        self._cut_in = keep_hearing

    async def _was_it_stop(self, sound: bytes, turn: int) -> None:
        with contextlib.suppress(SpeechUnavailable):
            text = await self._speech.hear(wav(sound))
            if turn == self._turn and self._state == "speaking" and _HUSH.fullmatch(text.strip()):
                await self._hush()
                self._begin(self._speak(HUSHED))

    def _listen(self, keep_hearing: bool = False) -> None:
        if not keep_hearing and not self._ear.talking:
            self._ear.reset()
        self._state, self._since = "listening", time.monotonic()

    # ---------- what goes out ----------

    async def _send(self, **message) -> None:
        await self._socket.send_text(json.dumps({"streamSid": self._stream, **message}))

    def _begin(self, work) -> None:
        self._turn += 1
        self._state = "thinking"
        self._ear.reset()
        self._answering = asyncio.create_task(self._carefully(work))

    async def _carefully(self, work) -> None:
        try:
            await work
        except SpeechUnavailable as exc:
            await self._end(f"Sorry, {exc}. Goodbye.")
        except Exception:
            logger.exception("Could not answer him on the phone")
            with contextlib.suppress(Exception):
                await self._speak("Something went wrong with that. Please ask me again.")

    async def _play(self, sentence: str) -> None:
        sound, _ = await self._speech.say(sentence, "mulaw")
        if self._state == "thinking":
            self._state = "speaking"
        for at in range(0, len(sound), PIECE):
            await self._send(event="media", media={"payload": base64.b64encode(sound[at:at + PIECE]).decode()})

    async def _speak(self, *sentences: str) -> None:
        for sentence in sentences:
            await self._play(sentence)
        # The mark comes back once he has heard everything before it.
        await self._send(event="mark", mark={"name": str(self._turn)})

    async def _end(self, farewell: str) -> None:
        self._ending(farewell)            # first: it asks the moment the line closes
        with contextlib.suppress(Exception):
            await self._socket.close()

    async def _fill_the_silence(self) -> None:
        await asyncio.sleep(ONE_MOMENT_S)
        if self._state == "thinking":
            await self._play("One moment.")

    async def _answer(self, sound: bytes, cut_in: bool) -> None:
        text = (await self._speech.hear(wav(sound))).strip()
        if not text:
            return self._listen()
        if _BYE.fullmatch(text):
            return await self._end("Goodbye.")
        # Said over her, a bare "stop" is about her talking. "Stop everything",
        # or "stop" said to her silence, is the emergency stop as everywhere else.
        if cut_in and _HUSH.fullmatch(text):
            return await self._speak(HUSHED)
        waiting = asyncio.create_task(self._fill_the_silence())
        try:
            async with SessionMaker() as session:
                conversation = await session.get(Conversation, self._conversation) if self._conversation else None
                if conversation is None:
                    conversation = Conversation()
                    session.add(conversation)
                    await session.commit()
                self._conversation = conversation.id
                reply = await chat.respond(session, conversation, text, self._model_router, self._memory,
                                           spoken=True, channel="phone")
                cut = Sentences()
                async with contextlib.aclosing(reply.body_iterator) as chunks:
                    async for chunk in chunks:
                        for sentence in cut.feed(chunk):
                            waiting.cancel()
                            await self._play(sentence)
                waiting.cancel()
                await self._speak(*cut.finish())
        finally:
            waiting.cancel()

    async def _watch_the_clock(self) -> None:
        started = time.monotonic()
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            if now - started > LONGEST_CALL_S:
                return await self._end("This call has reached its time limit. Please call again. Goodbye.")
            if self._state != "listening" or self._ear.talking:
                self._asked_if_there = self._asked_if_there and self._state == "speaking"
            elif now - self._since > STILL_THERE_S:
                if self._asked_if_there:
                    return await self._end("Goodbye.")
                self._begin(self._speak("Are you still there?"))
                self._asked_if_there = True
