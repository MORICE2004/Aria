"""ARIA's phone number: who gets through, and what a call is like."""

import base64
import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from src.core.config import Settings
from src.models import AuditEvent, AutonomyState, ComputerTask, OutboundMessage, Task
from src.phone import call as call_module
from src.phone import gateway
from src.phone.sound import RATE, Ear, wav
from tests.test_assistant import run, tool
from tests.test_computer import pc  # noqa: F401 - fixture
from tests.test_voice import FakeSpeech, _add

HOST = "https://pc.tail1.ts.net"
ME = "+255700000009"
TOKEN = "t" * 32
CODE = "731902"
SETTINGS = dict(twilio_auth_token=TOKEN, phone_public_url=HOST, phone_callers=f"{ME}, +1 555 0100", phone_code=CODE)

LOUD, QUIET = bytes([0x90, 0x10] * 80), b"\xff" * 160        # 20 ms each


class Caller:
    """Behaves like Twilio: signs, types digits, sends sound, returns marks."""

    def __init__(self, app, number=ME, sid="CA1"):
        self.http, self.number, self.sid, self.line = TestClient(app), number, sid, app.state.line

    def post(self, path, token=TOKEN, **fields):
        fields = {"CallSid": self.sid, "From": self.number, **fields}
        signed = gateway.signature(token, HOST + path, fields)
        return self.http.post(path, data=fields, headers={"X-Twilio-Signature": signed})

    def ticket(self):
        assert "Gather" in self.post("/incoming").text
        return re.search(r'name="ticket" value="([^"]+)"', self.post("/code", Digits=CODE).text)[1]

    def stream(self, ticket, sid=None):
        socket = self.http.websocket_connect("/stream")
        socket.__enter__()
        socket.send_json({"event": "connected"})
        socket.send_json({"event": "start", "start": {
            "streamSid": "MZ1", "callSid": sid or self.sid, "customParameters": {"ticket": ticket}}})
        return socket


def hears(socket, *, finish=True):
    """Everything she says up to the end of her turn. `finish`: he hears it to the end."""
    said = b""
    while True:
        message = json.loads(socket.receive_text())
        assert message["streamSid"] == "MZ1"
        if message["event"] == "media":
            said += base64.b64decode(message["media"]["payload"])
        elif message["event"] == "mark":
            if finish:
                socket.send_json(message)
            return said.decode().replace("sound:", "|").strip("|")


def talk(socket, seconds=1.0, then_quiet=1.2):
    for block, length in ((LOUD, seconds), (QUIET, then_quiet)):
        for _ in range(int(length * 50)):
            socket.send_json({"event": "media", "media": {"payload": base64.b64encode(block).decode()}})


@pytest.fixture
def phone(client, monkeypatch):  # noqa: ARG001 - the test database
    app = gateway.create_gateway(Settings(**SETTINGS))
    speech = FakeSpeech()
    monkeypatch.setattr(gateway, "get_speech", lambda: speech)
    monkeypatch.setattr(gateway, "get_router", lambda: None)
    monkeypatch.setattr("src.trading.outbox.get_owner_handle", lambda: "255700000009@s.whatsapp.net")
    caller = Caller(app)
    caller.app, caller.speech = app, speech
    return caller


@pytest.fixture
def scripted(pc, phone, client, monkeypatch):  # noqa: F811
    from src.llm import get_router

    # Looked up when the call starts, after the test has written its script. No
    # script is an error, never the real model.
    monkeypatch.setattr(gateway, "get_router", lambda: client.app.dependency_overrides[get_router]())
    phone.script = pc.script
    return phone


# ---------- who gets through ----------

def test_the_signature_is_the_one_twilio_makes():
    # The example in Twilio's own libraries.
    assert gateway.signature("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", {
        "CallSid": "CA1234567890ABCDE", "Digits": "1234", "From": "+14158675309",
        "To": "+18005551212", "Caller": "+14158675309"}) == "RSOYDt4T1cUTdK1PDd93/VVr8B8="


def test_nothing_unsigned_gets_an_answer(phone):
    assert phone.post("/incoming", token="wrong").status_code == 403
    assert phone.http.post("/incoming", data={"From": ME}).status_code == 403
    assert phone.http.post("/incoming", content=b"\xff\xfe").status_code == 403
    assert phone.http.post("/incoming", content=b"a" * 30_000).status_code == 413
    assert phone.post("/after", token="wrong").status_code == 403


def test_the_public_door_leads_nowhere_else(phone):
    paths = {route.path for route in phone.app.routes}
    assert paths == {"/incoming", "/code", "/after", "/stream"}
    for path in ("/", "/docs", "/openapi.json", "/health", "/voice/turn", "/conversations"):
        assert phone.http.get(path).status_code == 404


def test_a_stranger_is_refused_without_being_answered(phone):
    phone.number = "+491111111"
    assert "<Reject/>" in phone.post("/incoming").text
    assert "Hangup" in phone.post("/code", Digits=CODE).text
    assert not phone.line.tickets


def test_a_faked_number_still_needs_the_code_and_guessing_shuts_the_line(phone):
    for sid in ("CA1", "CA2"):
        phone.sid = sid
        assert "Gather" in phone.post("/incoming").text
        assert "Gather" in phone.post("/code", Digits="000000").text
        assert "Gather" in phone.post("/code", Digits="").text
        last = phone.post("/code", Digits="111111").text
        assert "Gather" not in last and "Hangup" in last
        assert "Stream" not in phone.post("/code", Digits=CODE).text     # no fourth try
    phone.sid = "CA3"
    assert "<Reject/>" in phone.post("/incoming").text
    assert "Stream" not in phone.post("/code", Digits=CODE).text
    messages = run(lambda s: _all(s, OutboundMessage))
    assert len(messages) == 1 and "wrong code" in messages[0].body and CODE not in messages[0].body


async def _all(session, model):
    return list((await session.execute(select(model))).scalars())


@pytest.mark.parametrize("case", ["made up", "other call", "used", "old"])
def test_sound_is_only_accepted_with_a_fresh_ticket(phone, case):
    ticket, sid = phone.ticket(), None
    if case == "made up":
        ticket = "x"
    elif case == "other call":
        sid = "CA9"
    elif case == "used":
        assert phone.line.admits(ticket, "CA1")
    else:
        phone.line.tickets[ticket] = ("CA1", 0.0)
    socket = phone.stream(ticket, sid)
    with pytest.raises(WebSocketDisconnect):
        socket.receive_text()
    assert not phone.line.busy and phone.speech.said == []


def test_the_line_stays_closed_until_it_is_set_up_properly():
    assert gateway.problem(Settings(**dict.fromkeys(SETTINGS, ""))) == ""
    assert gateway.problem(Settings(**SETTINGS)) is None
    for wrong in ({"phone_code": ""}, {"phone_code": "1234"}, {"phone_code": "111111"}, {"phone_code": "abcdef"},
                  {"twilio_auth_token": ""}, {"phone_callers": ""}, {"phone_public_url": "http://x"}):
        assert gateway.problem(Settings(**{**SETTINGS, **wrong}))


# ---------- the call ----------

def test_a_whole_call(scripted):
    phone = scripted
    run(lambda s: _add(s, Task(title="Send Oxford form")))
    phone.speech.hears = "what are my tasks"
    phone.script(tool("tasks"), "One thing. The Oxford form.")
    socket = phone.stream(phone.ticket())
    assert "ARIA here" in hears(socket)
    assert "<Reject" in phone.post("/incoming").text            # one call at a time
    talk(socket)
    assert hears(socket) == "One thing.|The Oxford form."
    assert {kind for _, kind in phone.speech.said} == {"mulaw"}
    phone.speech.hears = "Ok, good-bye!"
    talk(socket)
    with pytest.raises(WebSocketDisconnect):
        socket.receive_text()
    assert "Goodbye." in phone.post("/after").text
    assert not phone.line.busy
    events = [e.event for e in run(lambda s: _all(s, AuditEvent)) if e.action_request_id == "phone"]
    assert events == ["phone_call_started", "phone_call_ended"]


def test_a_call_cannot_work_his_pc(scripted):
    phone = scripted
    phone.speech.hears = "open notepad and write hello"
    phone.script(tool("use_computer", goal="open notepad", apps=["notepad"]), "I cannot do that from here.")
    socket = phone.stream(phone.ticket())
    hears(socket)
    talk(socket)
    hears(socket)
    assert run(lambda s: _all(s, ComputerTask)) == []
    socket.close()


def test_he_can_cut_in_by_talking_or_with_a_key(scripted):
    phone = scripted
    phone.script("never reached")
    phone.speech.hears = "stop"
    socket = phone.stream(phone.ticket())
    hears(socket, finish=False)                                 # she is still speaking
    talk(socket)
    assert json.loads(socket.receive_text())["event"] == "clear"
    assert "stop everything" in hears(socket, finish=False)     # hushed, not the emergency stop
    assert not any(s.emergency_stop for s in run(lambda s: _all(s, AutonomyState)))
    socket.send_json({"event": "dtmf", "dtmf": {"digit": "5"}})
    assert json.loads(socket.receive_text())["event"] == "clear"
    phone.speech.hears = "stop everything"
    talk(socket)
    assert "Stopped" in hears(socket)
    assert any(s.emergency_stop for s in run(lambda s: _all(s, AutonomyState)))
    socket.close()


@pytest.mark.parametrize("heard", ["Stop.", "Shop.", "acha"])
def test_a_quick_stop_silences_her_too(phone, heard):
    socket = phone.stream(phone.ticket())
    hears(socket, finish=False)
    phone.speech.hears = heard
    talk(socket, seconds=0.16)
    assert json.loads(socket.receive_text())["event"] == "clear"
    assert "stop everything" in hears(socket)
    socket.close()


def test_a_cough_does_not_interrupt_her(phone):
    socket = phone.stream(phone.ticket())
    hears(socket, finish=False)
    talk(socket, seconds=0.2)
    phone.speech.hears = "bye"
    socket.send_json({"event": "mark", "mark": {"name": "1"}})
    talk(socket)
    with pytest.raises(WebSocketDisconnect):                     # the next thing she sends is the end, not a "clear"
        socket.receive_text()


def test_a_failure_is_said_and_the_call_goes_on(scripted, monkeypatch):
    phone = scripted
    phone.speech.hears = "hello"

    phone.script("never reached")

    async def broken(*args, **kwargs):
        raise RuntimeError("model down")
    monkeypatch.setattr(call_module.chat, "respond", broken)
    socket = phone.stream(phone.ticket())
    hears(socket)
    talk(socket)
    assert "Something went wrong" in hears(socket)
    talk(socket)
    assert "Something went wrong" in hears(socket)
    socket.close()


def test_when_her_voice_is_broken_the_phone_company_says_so(phone):
    phone.speech.broken = "my voice is not installed on the PC"
    socket = phone.stream(phone.ticket())
    with pytest.raises(WebSocketDisconnect):
        socket.receive_text()
    assert "my voice is not installed on the PC" in phone.post("/after").text


def test_a_silent_call_ends_by_itself(phone, monkeypatch):
    monkeypatch.setattr(call_module, "STILL_THERE_S", 0.5)
    socket = phone.stream(phone.ticket())
    hears(socket)
    assert "still there" in hears(socket)
    with pytest.raises(WebSocketDisconnect):
        socket.receive_text()


# ---------- the sound ----------

def test_what_he_says_is_found_with_its_beginning():
    ear, said = Ear(), None
    for block in [QUIET] * 100 + [LOUD] * 50 + [QUIET] * 20 + [LOUD] * 25 + [QUIET] * 60:
        said = said or ear.feed(block)
    assert 2.6 < len(said) / RATE < 3.4
    assert LOUD * 50 in said


def test_a_quick_yes_counts_and_a_click_does_not():
    for loud, heard in ((8, True), (3, False)):
        ear = Ear()
        said = [ear.feed(b) for b in [QUIET] * 50 + [LOUD] * loud + [QUIET] * 60]
        assert any(said) is heard


def test_the_sound_file_is_correct():
    data = wav(LOUD)
    assert data[:4] == b"RIFF" and int.from_bytes(data[4:8], "little") == len(data) - 8 and data.endswith(LOUD)
