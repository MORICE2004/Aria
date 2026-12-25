"""Talking with ARIA on this PC.

He presses the talk key, or says "Hey ARIA" if he has switched hands-free on.
Everything about sound stays on this PC: the wake word, turning speech into
text and turning text into speech all run here. Only the words of a request
go to ARIA, and no recording is ever kept.

The microphone is closed unless he pressed the key or switched hands-free on.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque

import httpx

logger = logging.getLogger("aria.desktop")

START_TALKING_S = 6.0        # he pressed the key; how long to wait for the first word
FOLLOW_UP_S = 5.0            # after her answer, how long he can go on without calling her again
CONVERSATION_S = 15 * 60     # after this much silence a new conversation starts

_CALL = r"(?:(?:hey|ok|hi|sawa)[\s,]+)?(?:aria[\s,.!]+)?"
_TAIL = r"(?:[\s,]+(?:aria|please|now|tafadhali|sasa))*[\s.!?]*"
# Words that act here, at once, without asking ARIA or a model.
EVERYTHING = re.compile(
    rf"^\W*{_CALL}(?:emergency\s+stop|stop\s+everything|simamisha\s+(?:kila\s+kitu|vyote)|acha\s+kila\s+kitu){_TAIL}$", re.I)
ENOUGH = re.compile(
    rf"^\W*{_CALL}(?:stop(?:\s+(?:it|that|talking|what\s+you(?:'re|\s+are)\s+doing))?|be\s+quiet|quiet|enough|shut\s+up"
    rf"|never\s*mind|cancel(?:\s+that)?|acha|nyamaza|simama|basi|inatosha|tulia){_TAIL}$", re.I)

_SWAHILI = frozenset(
    "na ya wa kwa ni si la za cha vya hii hiyo hilo huo yako yangu yake wewe mimi yeye sisi leo kesho jana sasa saa "
    "sawa ndiyo hapana habari asante karibu tafadhali nini nani wapi lini kwanini vipi gani hakuna kuna una nina ana "
    "tuna wana niko uko yuko kama lakini pia tu bado tayari kazi ujumbe kitu mtu watu nimefungua nimeandika nimemaliza "
    "nimeweka acha nyamaza simama basi inatosha nikumbushe nionyeshe fungua funga andika tuma soma niambie wangu "
    "yangu fupi zote naomba unataka ungependa nikusaidie jioni asubuhi mchana usiku moja mbili tatu nne tano kumi "
    "baada kabla".split())
_ENGLISH = frozenset(
    "the a an is are was and to of in on for with you your i it that this have has will can no not yes at be from what "
    "when there one do done by or we he she they my me but so if about".split())


def language(text: str) -> str:
    """"sw" or "en", for choosing the voice. His Kiswahili often has English in it."""
    words = re.findall(r"[a-z']+", text.lower())
    swahili, english = sum(w in _SWAHILI for w in words), sum(w in _ENGLISH for w in words)
    return "sw" if swahili > english else "en"


def speakable(text: str) -> str:
    """Take out what only makes sense to an eye."""
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"^\s*(?:[-*•·]|#{1,6}|\d+\.)\s+", "", text, flags=re.M)
    text = re.sub(r"[*_`#~|<>{}\[\]\\]", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    text = text.replace("—", ", ").replace("–", ", ").replace("&", " and ")
    return re.sub(r"\s+", " ", text).strip()


class Sentences:
    """Cuts a reply that is still arriving into sentences, so she can start early."""

    _END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+|\n+")

    def __init__(self) -> None:
        self._rest = ""

    def feed(self, text: str) -> list[str]:
        self._rest += text
        out = []
        while (cut := self._END.search(self._rest)) is not None:
            out.append(self._rest[:cut.end()])
            self._rest = self._rest[cut.end():]
        return [s for s in map(speakable, out) if s]

    def finish(self) -> list[str]:
        last, self._rest = speakable(self._rest), ""
        return [last] if last else []


class Voice:
    """The conversation. `ears` and `mouth` do the sound; see speech.py."""

    def __init__(self, agent, *, load) -> None:
        self.agent = agent
        self._load = load                    # () -> (ears, mouth); slow, so done on this thread
        self.ears = self.mouth = None
        self.on = False
        self.state = "off"                   # off, loading, ready, waiting, listening, thinking, speaking
        self.problem = ""
        self.heard = self.said = ""
        self._pressed = threading.Event()
        self._news: deque[str] = deque()
        self._known: set[str] = set()
        self._conversation = ""
        self._last_talk = 0.0
        agent.voice = self

    @property
    def hands_free(self) -> bool:
        return self.agent.config.hands_free

    @property
    def listening(self) -> bool:
        """The microphone is open right now."""
        return bool(self.ears and self.ears.is_open)

    # ---------- his controls, from any thread ----------

    def switch(self, on: bool) -> None:
        self.on, self.problem = on, ""
        if not on:
            self._news.clear()
            self.hush()

    def press(self) -> None:
        """The talk key. It also cuts her off."""
        if self.on:
            self._pressed.set()

    def hush(self) -> None:
        if self.mouth:
            self.mouth.stop()

    def tell(self, items: list[dict]) -> None:
        """News from ARIA. Each id is said once."""
        for item in items:
            if item["id"] not in self._known:
                self._known.add(item["id"])
                self._news.append(item["text"])

    # ---------- the loop ----------

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="voice").start()

    def _run(self) -> None:
        while not self.agent.quit.is_set():
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - sound devices come and go
                logger.exception("voice error")
                self.problem = f"Voice stopped working: {type(exc).__name__}. Check the microphone and speakers."
                self._close()
                self.agent.quit.wait(3)
        self._close()

    def _close(self) -> None:
        if self.ears:
            self.ears.close()

    def step(self) -> None:
        """One small piece of work, so every switch is noticed quickly."""
        if not self.on:
            self._close()
            self.state = "off"
            self._pressed.clear()
            self.agent.quit.wait(0.1)
            return
        if self.ears is None:
            self.state = "loading"
            self.ears, self.mouth = self._load()
        if self._news:
            self._say(self._news.popleft())
            return
        if self._pressed.is_set():
            self._pressed.clear()
            self.converse()
            return
        if not self.hands_free:
            self._close()
            self.state = "ready"
            self._pressed.wait(0.1)
            return
        self.state = "waiting"
        word = self.ears.called(0.1)
        if word == "stop":
            self._answer("stop")
        elif word:
            self.converse(called=True)

    def converse(self, called: bool = False) -> None:
        wait = START_TALKING_S
        while self.on and not self.agent.quit.is_set():
            self.state = "listening"
            text = self.ears.listen(wait, cue=self.mouth.chime, called=called,
                                    give_up=lambda: not self.on or self.agent.quit.is_set())
            called = False
            if not self.hands_free:
                self._close()
            if not text:
                return
            self.heard = text
            again = self._answer(text)
            if self._pressed.is_set():       # he cut in: he has something to say
                self._pressed.clear()
                wait = START_TALKING_S
            elif again and (self.hands_free or self.said.rstrip().endswith("?")):
                wait = FOLLOW_UP_S
            else:
                return

    def _answer(self, text: str) -> bool:
        """Do what he said. True if the conversation may simply go on."""
        if EVERYTHING.match(text):
            self.agent.emergency()
            self._say("Stopped." if self.agent.stop_told(2.0) else
                      "Stopped on this PC. I have not reached the rest of me yet. I keep trying.")
            return False
        if ENOUGH.match(text):
            self.hush()
            if self.agent.controlling:
                self.agent.stop.set()
                self._say("Okay, I let go.")
            return False
        self.state = "thinking"
        self.said = ""
        cancelled = threading.Event()
        worker = threading.Thread(target=self._ask, args=(text, cancelled), daemon=True, name="ask")
        worker.start()
        finished = self._wait_while(lambda: worker.is_alive() or self.mouth.busy)
        if not finished:
            cancelled.set()
        self._last_talk = time.monotonic()
        return finished

    def _ask(self, text: str, cancelled: threading.Event) -> None:
        if time.monotonic() - self._last_talk > CONVERSATION_S:
            self._conversation = ""
        cut, spoke = Sentences(), False

        def speak(sentences: list[str]) -> None:
            nonlocal spoke
            for sentence in sentences:
                if not cancelled.is_set():
                    spoke = True
                    self.said = f"{self.said} {sentence}".strip()
                    self.mouth.say(sentence, language(sentence))

        try:
            with self.agent.talk(text, self._conversation) as reply:
                if reply.status_code != 200:
                    speak(["This PC is not paired with me yet." if reply.status_code == 401
                           else "Something went wrong on my side. Please try again."])
                    return
                self._conversation = reply.headers.get("x-conversation-id", "")
                for chunk in reply.iter_text():
                    if cancelled.is_set():
                        return
                    speak(cut.feed(chunk))
                speak(cut.finish())
            if not spoke:
                speak(["I have no answer for that. Please say it another way."])
        except httpx.HTTPError as exc:
            logger.warning("could not talk to ARIA: %s", type(exc).__name__)
            speak(["I lost the connection before I finished." if spoke
                   else "I cannot reach my main program. Is ARIA running?"])

    def _say(self, text: str) -> None:
        self.said = text
        cut = Sentences()
        for sentence in [*cut.feed(text), *cut.finish()]:
            self.mouth.say(sentence, language(sentence))
        self._wait_while(lambda: self.mouth.busy)

    def _wait_while(self, going) -> bool:
        """Until she has finished. False if he cut her off."""
        while going():
            if self.mouth.busy:
                self.state = "speaking"
            if self._pressed.is_set() or not self.on or self.agent.quit.is_set():
                self.hush()
                return False
            # Her own voice comes back through the microphone, so while she
            # speaks only her name is listened for, never open speech.
            if self.hands_free:
                word = self.ears.called(0.05)
                if word:
                    self.hush()
                    if word == "call":
                        self._pressed.set()
                    return False
            else:
                time.sleep(0.03)
        return True
