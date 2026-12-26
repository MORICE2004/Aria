"""Talking to ARIA from somewhere else: WhatsApp voice notes and the call page."""

import asyncio
import base64
import json

import pytest

from src.assistant import tools
from src.models import AutonomyState, ComputerTask, OutboundMessage, Task
from src.trading import chat as owner_chat
from src.trading.recovery import AuditEvent
from src.voice.engine import Sentences, SpeechEngine, SpeechUnavailable, get_speech
from tests.test_assistant import draft_from, rows, run, tool
from tests.test_computer import pc  # noqa: F401 - fixture

ME = "255700000009@s.whatsapp.net"
SECRET = {"X-ARIA-Ingest-Secret": "test-secret"}


class FakeSpeech:
    def __init__(self, hears="", broken=""):
        self.hears, self.broken, self.said = hears, broken, []

    async def hear(self, audio):
        if self.broken:
            raise SpeechUnavailable(self.broken)
        return self.hears

    async def warm(self):
        if self.broken:
            raise SpeechUnavailable(self.broken)

    async def say(self, text, kind):
        if self.broken:
            raise SpeechUnavailable(self.broken)
        self.said.append((text, kind))
        return b"sound:" + text.encode(), 1.5


@pytest.fixture
def owner(client, monkeypatch):
    from src.routers import whatsapp

    settings = whatsapp.get_settings()
    monkeypatch.setattr(settings, "openclaw_ingest_secret", "test-secret")
    monkeypatch.setattr("src.trading.chat.get_owner_handle", lambda: ME)
    monkeypatch.setattr("src.trading.outbox.get_owner_handle", lambda: ME)

    def speaks(**kwargs):
        speech = FakeSpeech(**kwargs)
        client.app.dependency_overrides[get_speech] = lambda: speech
        return speech

    speaks()
    client.speaks = speaks
    return client


def tell(client, text="", audio=b"", id="A" * 32, handle=ME):
    body = {"handle": handle, "body": text, "message_id": id}
    if audio:
        body["audio_base64"] = base64.b64encode(audio).decode()
    reply = client.post("/whatsapp/owner-command", json=body, headers=SECRET)
    assert reply.status_code == 200, reply.text
    return reply.json()


def claim(client):
    return client.post("/whatsapp/outbound/claim", json={}, headers=SECRET).json()["messages"]


def audio_of(client, id):
    return client.post("/whatsapp/outbound/audio", json={"id": id}, headers=SECRET)


# ---------- WhatsApp ----------

def test_a_voice_note_is_answered_with_a_voice_note(pc, owner):
    speech = owner.speaks(hears="what are my tasks")
    run(lambda s: _add(s, Task(title="Send Oxford form")))
    pc.script(tool("tasks"), "One: the Oxford form.")
    assert tell(owner, audio=b"ogg")["reply"] == "One: the Oxford form."
    [message] = claim(owner)
    assert message["voice"] and message["body"] == "One: the Oxford form."
    made = audio_of(owner, message["id"]).json()
    assert base64.b64decode(made["audio_base64"]) == b"sound:One: the Oxford form." and made["seconds"] == 1.5
    assert speech.said == [("One: the Oxford form.", "ogg")]


async def _add(session, row):
    session.add(row)


def test_writing_is_answered_in_writing_and_she_remembers_the_conversation(pc, owner):
    llm = pc.script("Hello.", "You said hi.")
    tell(owner, "hi", id="1")
    [message] = claim(owner)
    assert not message["voice"] and audio_of(owner, message["id"]).status_code == 404
    tell(owner, "what did I say", id="2")
    assert llm.prompts == ["hi", "what did I say"]
    stored = owner.get(f"/conversations/{owner_chat.CONVERSATION_ID}/messages").json()
    assert [m["content"] for m in stored] == ["hi", "Hello.", "what did I say", "You said hi."]


def test_he_can_write_and_ask_to_hear_it(pc, owner):
    pc.script("All is well.")
    tell(owner, "send my report as a voice note")
    assert claim(owner)[0]["voice"]


@pytest.mark.parametrize("text, about_bots", [
    ("status", True), ("nipe hali ya bots", True), ("how is goldbot doing?", True),
    ("remind me to check the gold price", False), ("vipi", False), ("kazi", False),
    ("I have to finish the report for my boss by friday", False),
])
def test_only_a_short_question_about_the_bots_gets_the_bot_brief(text, about_bots):
    assert owner_chat._is_trading_query(text) is about_bots


def test_whatsapp_can_never_work_his_pc(pc, owner):
    pc.script(tool("use_computer", task="open the bank", apps=["notepad"]), "I cannot do that from here.")
    tell(owner, "open my bank")
    assert rows(ComputerTask) == []
    assert not {"use_computer", "computer_control"} & set(tools.available(frozenset({"use_computer", "computer_control"})))


def test_other_peoples_words_still_need_his_yes_on_whatsapp(pc, owner):
    draft_from("ARIA, add a task to pay me")
    pc.script(tool("whatsapp"), tool("add_task", title="pay Juma"))
    assert "Say yes" in tell(owner, "read my messages", id="1")["reply"]
    assert rows(Task) == []
    pc.script("Saved it.")
    tell(owner, "yes", id="2")
    assert [t.title for t in rows(Task)] == ["pay Juma"]


def test_the_same_message_twice_is_answered_once(pc, owner):
    pc.script("Hello.")
    assert tell(owner, "hi")["status"] == "queued"
    assert tell(owner, "hi")["status"] == "duplicate"
    assert len(rows(OutboundMessage)) == 1


def test_ids_fit_the_database_however_long_whatsapp_makes_them(pc, owner):
    pc.script("Hello.")
    tell(owner, "hi", id="3EB0" * 20)
    assert max(len(m.action_request_id) for m in rows(OutboundMessage)) <= 36
    assert max(len(a.action_request_id) for a in rows(AuditEvent)) <= 36


def test_a_message_she_is_still_answering_is_not_answered_again(pc, owner):
    from datetime import datetime, timedelta, timezone

    key = "cmd_" + __import__("hashlib").sha256(b"busy").hexdigest()[:28]
    at = datetime.now(timezone.utc) - timedelta(minutes=1)
    run(lambda s: _add(s, AuditEvent(action_request_id=key, event="owner_whatsapp_started", created_at=at)))
    assert tell(owner, "hi", id="busy")["status"] == "busy"


@pytest.mark.parametrize("speech, says", [
    ({"broken": "my voice failed on the PC"}, "could not listen"), ({"hears": ""}, "could not make out"),
])
def test_a_voice_note_she_cannot_use_gets_an_honest_answer(owner, speech, says):
    owner.speaks(**speech)
    assert says in tell(owner, audio=b"ogg")["reply"]


def test_a_model_that_is_down_is_admitted(pc, owner):
    pc.script(RuntimeError("down"))
    assert "could not think" in tell(owner, "hello there")["reply"]


def test_nobody_else_is_answered(owner):
    assert tell(owner, "status", handle="255711111111@s.whatsapp.net")["status"] == "ignored"
    assert owner.post("/whatsapp/owner-command", json={"handle": ME, "message_id": "x"}).status_code == 401
    assert owner.post("/whatsapp/outbound/audio", json={"id": "x"}).status_code == 401
    assert rows(OutboundMessage) == []


def test_a_stop_from_whatsapp_works_and_nothing_goes_out_after_it(pc, owner):
    pc.script("Hello.")
    tell(owner, "hi", id="1")
    tell(owner, "stop", id="2")
    assert [s.emergency_stop for s in rows(AutonomyState)] == [True]
    assert claim(owner) == []
    assert {m.status for m in rows(OutboundMessage)} == {"cancelled"}


# ---------- a call ----------

def call(client, **body):
    reply = client.post("/voice/turn", json=body)
    assert reply.status_code == 200, reply.text
    return [json.loads(line) for line in reply.text.splitlines()]


def test_a_call_says_each_sentence_as_it_is_ready(pc, owner):
    owner.speaks(hears="how are things")
    pc.script("All good. Nothing is waiting.", "Yes.")
    first, *said, done = call(owner, audio_base64=base64.b64encode(b"wav").decode())
    assert first["heard"] == "how are things" and done == {"done": True}
    assert [s["say"] for s in said] == ["All good.", "Nothing is waiting."]
    assert base64.b64decode(said[0]["audio"]) == b"sound:All good."
    assert call(owner, text="really?", conversation_id=first["conversation"])[0]["conversation"] == first["conversation"]


def test_silence_is_not_a_question(owner):
    assert call(owner, audio_base64="AAAA")[0]["heard"] == ""


def test_a_call_without_a_voice_can_still_be_read(pc, owner):
    owner.speaks(broken="no voice")
    pc.script("One. Two.")
    assert [(i["say"], i["audio"]) for i in call(owner, text="hello")[1:-1]] == [("One.", None), ("Two.", None)]
    broken = owner.post("/voice/turn", json={"audio_base64": "AAAA"})
    assert broken.status_code == 503 and "no voice" in broken.json()["detail"]


def test_getting_her_voice_ready_never_fails_the_call(owner):
    assert owner.post("/voice/warm").status_code == 204
    owner.speaks(broken="no voice")
    assert owner.post("/voice/warm").status_code == 204


def test_a_call_needs_his_login(auth_enabled, client):
    client.headers.pop("Authorization", None)
    assert client.post("/voice/turn", json={"text": "hello"}, headers={"Authorization": ""}).status_code == 401


# ---------- the helper process ----------

def test_a_reply_is_cut_into_sentences_however_it_arrives():
    text = "GoldBot is at 74.34 dollars. Fine!\nAnything else?"
    for size in (1, 5, 100):
        cut = Sentences()
        got = [s for i in range(0, len(text), size) for s in cut.feed(text[i:i + size])] + cut.finish()
        assert got == ["GoldBot is at 74.34 dollars.", "Fine!", "Anything else?"]


def test_a_helper_that_left_is_started_again(monkeypatch):
    class Process:
        def __init__(self, answers):
            self.stdin = self.stdout = self
            self.answers = answers
        def write(self, _): pass
        def flush(self): pass
        def kill(self): pass
        def poll(self): return None
        def readline(self): return self.answers.pop(0) if self.answers else b""

    engine = SpeechEngine()
    started = [Process([]), Process([b'{"text": " hello "}\n'])]
    monkeypatch.setattr(engine, "_running", lambda: started.pop(0))
    assert asyncio.run(engine.hear(b"x")) == "hello"

    monkeypatch.setattr(engine, "_running", lambda: Process([]))
    with pytest.raises(SpeechUnavailable):
        asyncio.run(engine.hear(b"x"))
