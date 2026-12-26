"""The only part of ARIA that the public internet can reach.

It is a separate app on its own local port, with four addresses and nothing of
the dashboard or the API behind them. A caller gets through only if

1. the request is signed with the Twilio account's secret,
2. the call comes from a number on his list (which can be faked, so also)
3. the caller types the code, with few tries, and
4. the sound arrives with a ticket that is used once and lasts half a minute.

Even then the assistant has no tools that work his PC.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import secrets
import socket
import time
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape, quoteattr

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket

from src.core.config import Settings, get_settings
from src.db import SessionMaker
from src.llm import get_router
from src.memory import get_memory_service
from src.models import AuditEvent
from src.phone.call import Call
from src.trading.outbox import queue_trading_notification
from src.voice.engine import SpeechUnavailable, get_speech

logger = logging.getLogger(__name__)

PORT = 8010
TRIES = 3                      # wrong codes in one call
LOCK_AFTER, LOCK_S = 6, 3600   # wrong codes in an hour, and how long the line then stays shut
TICKET_S = 30
LARGEST_REQUEST = 20_000


def problem(settings: Settings) -> str | None:
    """Why the phone line cannot be opened, or None. "" means he has not set it up."""
    given = [settings.twilio_auth_token, settings.phone_public_url, settings.phone_callers, settings.phone_code]
    if not any(given):
        return ""
    if not all(given):
        return "TWILIO_AUTH_TOKEN, PHONE_PUBLIC_URL, PHONE_CALLERS and PHONE_CODE must all be set"
    if not (settings.phone_code.isdecimal() and 6 <= len(settings.phone_code) <= 12):
        return "PHONE_CODE must be 6 to 12 digits"
    if len(set(settings.phone_code)) < 3:
        return "PHONE_CODE is too easy to guess"
    if not settings.phone_public_url.startswith("https://"):
        return "PHONE_PUBLIC_URL must start with https://"
    return None


def signature(token: str, url: str, fields: dict[str, str]) -> str:
    signed = url + "".join(name + fields[name] for name in sorted(fields))
    return base64.b64encode(hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()).decode()


def _digits(number: str) -> str:
    return "".join(c for c in number if c.isdigit())


def _twiml(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="text/xml")


class Line:
    """What is going on on the line. Kept in memory: a restart ends every call anyway."""

    def __init__(self) -> None:
        self.tickets: dict[str, tuple[str, float]] = {}
        self.wrong: dict[str, int] = {}
        self.wrong_at: list[float] = []
        self.locked_until = 0.0
        self.busy = False
        self.farewells: dict[str, str] = {}

    def locked(self) -> bool:
        return time.monotonic() < self.locked_until

    def wrong_code(self, call: str) -> bool:
        """Count one. True if that shut the line."""
        now = time.monotonic()
        self.wrong[call] = self.wrong.get(call, 0) + 1
        self.wrong_at = [at for at in self.wrong_at if now - at < LOCK_S] + [now]
        if len(self.wrong_at) >= LOCK_AFTER:
            self.locked_until, self.wrong_at = now + LOCK_S, []
            return True
        return False

    def ticket(self, call: str) -> str:
        now = time.monotonic()
        self.tickets = {t: v for t, v in self.tickets.items() if v[1] > now}
        ticket = secrets.token_urlsafe(32)
        self.tickets[ticket] = (call, now + TICKET_S)
        return ticket

    def admits(self, ticket: str, call: str) -> bool:
        owner, until = self.tickets.pop(ticket, ("", 0.0))
        return bool(owner) and owner == call and time.monotonic() < until


async def _note(event: str, detail: str = "") -> None:
    async with SessionMaker() as session:
        session.add(AuditEvent(action_request_id="phone", event=event, detail=detail[:500]))
        await session.commit()


def create_gateway(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    line = app.state.line = Line()
    app.state.background = set()
    public = settings.phone_public_url.rstrip("/")
    callers = {_digits(n) for n in settings.phone_callers.split(",") if _digits(n)}

    async def signed(request: Request) -> dict[str, str]:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > LARGEST_REQUEST:
                raise HTTPException(413)
        try:
            fields = dict(parse_qsl(body.decode(), keep_blank_values=True))
        except UnicodeDecodeError as exc:
            raise HTTPException(403) from exc
        expected = signature(settings.twilio_auth_token, public + request.url.path, fields)
        if not hmac.compare_digest(expected.encode(), request.headers.get("X-Twilio-Signature", "").encode()):
            raise HTTPException(403)
        return fields

    def ask_for_code(words: str) -> Response:
        return _twiml(f'<Gather input="dtmf" numDigits="{len(settings.phone_code)}" timeout="10" '
                      f'action="{escape(public)}/code" method="POST"><Say>{words}</Say></Gather><Hangup/>')

    async def warm() -> None:
        with contextlib.suppress(SpeechUnavailable):    # he is told in the call itself
            await get_speech().warm()

    @app.post("/incoming")
    async def incoming(request: Request) -> Response:
        fields = await signed(request)
        if _digits(fields.get("From", "")) not in callers or line.locked():
            await _note("phone_call_refused", "the line is locked" if line.locked() else "not a number on the list")
            return _twiml("<Reject/>")
        if line.busy:
            return _twiml('<Reject reason="busy"/>')
        task = asyncio.create_task(warm())               # while he types the code
        app.state.background.add(task)
        task.add_done_callback(app.state.background.discard)
        return ask_for_code("Please enter your code.")

    @app.post("/code")
    async def code(request: Request) -> Response:
        fields = await signed(request)
        call = fields.get("CallSid", "")
        if not call or line.locked() or line.wrong.get(call, 0) >= TRIES or _digits(fields.get("From", "")) not in callers:
            return _twiml("<Hangup/>")
        if not secrets.compare_digest(fields.get("Digits", "").encode(), settings.phone_code.encode()):
            shut = line.wrong_code(call)
            await _note("phone_wrong_code", "the line is now locked for an hour" if shut else "")
            if shut:
                async with SessionMaker() as session:
                    await queue_trading_notification(
                        session, "Someone calling my phone number typed the wrong code too many times. The line is "
                        "closed for an hour. If it was not you, change the code.",
                        idempotency_key=f"phone_lock_{int(time.time())}", title="Phone line locked")
                    await session.commit()
            if shut or line.wrong[call] >= TRIES:
                return _twiml("<Hangup/>")
            return ask_for_code("That is not right. Please try again.")
        stream = quoteattr("wss://" + public.removeprefix("https://") + "/stream")
        return _twiml(f'<Connect><Stream url={stream}><Parameter name="ticket" value="{line.ticket(call)}"/></Stream>'
                      f"</Connect><Redirect method=\"POST\">{escape(public)}/after</Redirect>")

    @app.post("/after")
    async def after(request: Request) -> Response:
        fields = await signed(request)
        words = line.farewells.pop(fields.get("CallSid", ""), "The line to your PC dropped. Please call again.")
        return _twiml(f"<Say>{escape(words)}</Say><Hangup/>")

    @app.websocket("/stream")
    async def stream(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            async with asyncio.timeout(10):
                while (first := json.loads(await websocket.receive_text())).get("event") != "start":
                    if first.get("event") != "connected":
                        raise ValueError("unexpected first message")
            start = first["start"]
            call = start["callSid"]
            allowed = line.admits(start["customParameters"]["ticket"], call)
        except Exception:  # noqa: BLE001 - from the internet, so anything at all may arrive
            allowed = False
        if not allowed or line.busy:
            with contextlib.suppress(RuntimeError):
                await websocket.close(1008)
            return
        line.busy, began = True, time.monotonic()

        def ending(words: str) -> None:
            line.farewells = {call: words}

        try:
            talk = Call(websocket, start["streamSid"], model_router=get_router(), memory=get_memory_service(),
                        speech=get_speech(), ending=ending)
            await _note("phone_call_started")
            await talk.run()
        finally:
            line.busy = False
            await _note("phone_call_ended", f"{time.monotonic() - began:.0f} seconds")

    return app


class _Quiet(uvicorn.Server):
    """A second server in the same process: Ctrl+C belongs to the first."""

    def capture_signals(self):
        return contextlib.nullcontext()


_running: tuple[uvicorn.Server, asyncio.Task] | None = None


async def start_phone_line() -> bool:
    global _running
    why = problem(get_settings())
    if why is not None:
        if why:
            logger.error("The phone line is closed: %s", why)
        return False
    # Bound here because uvicorn would end the whole process if it could not.
    door = socket.socket()
    try:
        door.bind(("127.0.0.1", PORT))
    except OSError:
        door.close()
        logger.error("The phone line is closed: port %s is in use", PORT)
        return False
    server = _Quiet(uvicorn.Config(create_gateway(), log_level="warning", access_log=False, lifespan="off",
                                   ws_max_size=65_536, limit_concurrency=20))
    _running = server, asyncio.create_task(server.serve(sockets=[door]))
    logger.info("The phone line is open")
    return True


async def stop_phone_line() -> None:
    global _running
    if _running:
        server, task = _running
        server.should_exit = server.force_exit = True
        await task
        _running = None
