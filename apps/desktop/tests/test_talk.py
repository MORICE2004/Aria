"""The conversation, with pretend ears and a pretend mouth. No sound is made or heard."""

import threading
import time

import httpx
import pytest

from aria_desktop.agent import Agent
from aria_desktop.config import Config
from aria_desktop.talk import ENOUGH, EVERYTHING, Sentences, Voice, language, speakable


class Ears:
    def __init__(self, *said, calls=()):
        self.said, self.calls, self.is_open, self.waits = list(said), list(calls), False, []

    def listen(self, wait, *, cue=None, called=False, give_up=lambda: False):
        self.is_open = True
        self.waits.append(wait)
        return self.said.pop(0) if self.said else ""

    def called(self, seconds):
        self.is_open = True
        time.sleep(0.002)
        return self.calls.pop(0) if self.calls else ""

    def close(self):
        self.is_open = False


class Mouth:
    def __init__(self, seconds=0.0):
        self.spoken, self.seconds, self.until, self.stopped = [], seconds, 0.0, 0

    def say(self, text, lang):
        self.spoken.append((lang, text))
        self.until = max(self.until, time.monotonic()) + self.seconds

    @property
    def busy(self):
        return time.monotonic() < self.until

    def stop(self):
        self.stopped += 1
        self.until = 0.0

    def chime(self):
        pass


@pytest.fixture
def make(tmp_path):
    def build(ears, reply="Fine.", *, hands_free=False, mouth=None, status=200, slow=None):
        asked = []

        def answer(request):
            if request.url.path.endswith("/talk"):
                asked.append(__import__("json").loads(request.content))
                if isinstance(reply, Exception):
                    raise reply

                def body():
                    for word in reply.split(" "):
                        if slow:
                            time.sleep(slow)
                        yield (word + " ").encode()
                return httpx.Response(status, content=body(), headers={"x-conversation-id": "c1"})
            asked.append(request.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"emergency_stop": True})

        config = Config(tmp_path)
        config.token, config.hands_free = "t", hands_free
        agent = Agent(config, client=httpx.Client(transport=httpx.MockTransport(answer)), desktop=object.__new__(_Desk))
        mouth = mouth or Mouth()
        voice = Voice(agent, load=lambda: (ears, mouth))
        voice.switch(True)
        voice.asked = asked
        return voice

    return build


class _Desk:
    target = 0


def said(voice):
    return [text for _, text in voice.mouth.spoken]


# ---------- the microphone ----------

def test_the_microphone_stays_closed_until_he_presses_the_key(make):
    ears = Ears("hello")
    voice = make(ears)
    voice.step()
    assert not ears.is_open and not voice.listening
    voice.press()
    voice.step()
    assert voice.asked[0]["text"] == "hello" and said(voice) == ["Fine."]
    assert not ears.is_open


def test_nothing_is_heard_while_her_voice_is_off(make):
    ears = Ears("hello")
    voice = make(ears, hands_free=True)
    voice.switch(False)
    voice.press()
    voice.step()
    assert voice.asked == [] and not ears.is_open and voice.state == "off"


def test_switching_off_closes_an_open_microphone(make):
    ears = Ears()
    voice = make(ears, hands_free=True)
    voice.step()
    assert ears.is_open
    voice.switch(False)
    voice.step()
    assert not ears.is_open


# ---------- talking ----------

def test_her_name_starts_a_conversation_that_can_go_on(make):
    ears = Ears("what time is it", "and tomorrow", calls=["call"])
    voice = make(ears, hands_free=True)
    voice.step()
    assert [a["text"] for a in voice.asked] == ["what time is it", "and tomorrow"]
    assert [a["conversation_id"] for a in voice.asked] == ["", "c1"]


def test_with_the_key_she_only_listens_again_after_a_question(make):
    voice = make(Ears("remind me", "at four"), "At what time?")
    voice.press()
    voice.step()
    assert [a["text"] for a in voice.asked] == ["remind me", "at four"]


def test_she_starts_before_the_whole_answer_has_arrived(make):
    mouth = Mouth()
    voice = make(Ears("tell me"), "First one. Second one. Third one.", mouth=mouth, slow=0.03)
    seen = []
    original = mouth.say
    mouth.say = lambda text, lang: (seen.append(time.monotonic()), original(text, lang))
    voice.press()
    voice.step()
    assert said(voice) == ["First one.", "Second one.", "Third one."]
    assert seen[-1] - seen[0] > 0.05


def test_pressing_the_key_cuts_her_off_and_listens(make):
    mouth = Mouth(seconds=5)
    voice = make(Ears("long story", "enough"), "Once upon a time.", mouth=mouth)
    voice.press()
    threading.Timer(0.2, voice.press).start()
    began = time.monotonic()
    voice.step()
    assert time.monotonic() - began < 1.5 and mouth.stopped >= 1
    assert len(voice.asked) == 1            # "enough" was dealt with here


def test_saying_her_name_with_stop_silences_her(make):
    mouth = Mouth(seconds=5)
    voice = make(Ears("long story", calls=["call", "", "", "stop"]), "Once upon a time.", hands_free=True, mouth=mouth)
    began = time.monotonic()
    voice.step()
    assert time.monotonic() - began < 1.5 and mouth.stopped == 1 and len(voice.asked) == 1


# ---------- stopping ----------

@pytest.mark.parametrize("words", ["Stop.", "ARIA, stop what you're doing", "nyamaza", "acha!", "never mind", "Stop, please."])
def test_stop_lets_go_of_the_pc_without_asking_anyone(make, words):
    voice = make(Ears(words))
    voice.agent.controlling = True
    voice.press()
    voice.step()
    assert voice.agent.stop.is_set() and voice.asked == []


@pytest.mark.parametrize("words", ["Emergency stop!", "ARIA, stop everything now", "simamisha kila kitu"])
def test_a_spoken_emergency_stop_is_the_real_one(make, words):
    voice = make(Ears(words))
    voice.agent.enabled = True
    voice.press()
    voice.step()
    time.sleep(0.1)
    assert voice.asked == ["stop"] and not voice.agent.enabled and voice.agent.halted
    assert said(voice) == ["Stopped."]


@pytest.mark.parametrize("words", ["stop sending whatsapp messages", "what time does the bus stop", "cancel my meeting"])
def test_a_sentence_with_stop_in_it_goes_to_aria(words):
    assert not ENOUGH.match(words) and not EVERYTHING.match(words)


# ---------- when something is wrong ----------

def test_she_says_so_when_aria_is_not_running(make):
    voice = make(Ears("hello"), httpx.ConnectError("down"))
    voice.press()
    voice.step()
    assert "cannot reach" in said(voice)[0]


@pytest.mark.parametrize("status,words", [(401, "not paired"), (500, "went wrong")])
def test_an_error_page_is_never_read_out(make, status, words):
    voice = make(Ears("hello"), "Internal Server Error traceback", status=status)
    voice.press()
    voice.step()
    assert len(said(voice)) == 1 and words in said(voice)[0]


# ---------- speaking first ----------

def test_news_is_said_once(make):
    voice = make(Ears())
    item = {"id": "reminder:1", "text": "Reminder: call mum"}
    voice.tell([item])
    voice.tell([item])
    voice.step()
    voice.step()
    assert said(voice) == ["Reminder: call mum"]


# ---------- words ----------

@pytest.mark.parametrize("text,lang", [
    ("You have two tasks due tomorrow.", "en"), ("Una kazi mbili za kesho.", "sw"),
    ("Sawa, nimeandika salamu kwenye Notepad.", "sw"), ("Okay.", "en"), ("Juma asked about the meeting.", "en"),
    ("Kesho una meeting na Juma saa nne asubuhi.", "sw"),
])
def test_the_voice_follows_the_language(text, lang):
    assert language(text) == lang


def test_only_words_are_spoken():
    text = "## Tasks\n- **Oxford** form\n- see [the page](http://x.y/z) or https://a.b/c \U0001F600\n```py\nx=1\n```\nDone & dusted."
    assert speakable(text) == "Tasks Oxford form see the page or a link Done and dusted."


def test_numbers_are_not_cut_in_half():
    cut = Sentences()
    out = cut.feed("It is USD 101.") + cut.feed("50 now. Good") + cut.finish()
    assert out == ["It is USD 101.50 now.", "Good"]
