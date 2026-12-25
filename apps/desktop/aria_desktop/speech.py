"""The sound itself: microphone, wake word, speech to text, text to speech.

All of it runs on this PC with models from the sherpa-onnx project. Audio lives
in memory for as long as it takes to turn it into text and is then dropped.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import sherpa_onnx
import sounddevice as sd

from aria_desktop import models
from aria_desktop.talk import language

logger = logging.getLogger("aria.desktop")

RATE = 16000
BLOCK = 512                  # what the voice detector works on: 32 ms
LONGEST_S = 30.0
END_SILENCE_S = 0.9          # this much quiet means he has finished
RELEASE_AFTER_S = 120.0      # the recognisers are large; give the memory back when he is not talking

# How each phrase is spelled in the wake model's own word pieces, with how
# easily it triggers. What follows @ is what `called` returns. Measured on 14
# voices: 52 of 55 calls heard, 1 false call in 99 other clips. Fewer search
# paths than 16 make her deaf to most men's voices.
WAKE = """▁HE Y ▁A RI A :1.5 #0.05 @call
▁OKAY ▁A RI A :1.5 #0.05 @call
▁A RI A ▁ST O P :1.5 #0.05 @stop
▁ST O P ▁A RI A :1.5 #0.05 @stop
"""


CUE_AFTER_CALL_S = 1.5       # "Hey ARIA" and then nothing: let him hear that she is listening
CALL_S = 2.5                 # how much sound is kept from before her name was recognised
# Her name at the start of what he said, as the recognisers tend to spell it.
_NAME = re.compile(r"^\W*(?:(?:hey|hay|hi|he|ok|okay|o\W?k)\W+)?(?:aria|area|arya|ariya|arias|aaria)\b\W*", re.I)
_NOTHING = re.compile(r"^\W*(?:hey|hay|hi|he|ok|okay|a|uh|um|mm+|hmm+)?\W*$", re.I)


class Recogniser:
    """English and Kiswahili at once.

    One model hears both but spells English badly; the other is very good at
    English only. The first decides which language he spoke.
    """

    def __init__(self, home: Path) -> None:
        self._home = home
        self._loaded: tuple | None = None
        self._lock = threading.Lock()
        self._used = 0.0

    def warm(self) -> None:
        """Load while he is still talking, so he does not wait for it."""
        threading.Thread(target=self._load, daemon=True, name="recogniser").start()

    def _load(self) -> tuple:
        with self._lock:
            self._used = time.monotonic()
            if self._loaded is None:
                en, sw = models.path(self._home, "text-en"), models.path(self._home, "text-sw")
                kind = sherpa_onnx.OfflineRecognizer
                self._loaded = (
                    kind.from_moonshine_v2(encoder=str(en / "encoder_model.ort"),
                                           decoder=str(en / "decoder_model_merged.ort"),
                                           tokens=str(en / "tokens.txt"), num_threads=4),
                    kind.from_omnilingual_asr_ctc(model=str(sw / "model.int8.onnx"),
                                                  tokens=str(sw / "tokens.txt"), num_threads=4))
            return self._loaded

    def rest(self) -> None:
        if self._loaded and time.monotonic() - self._used > RELEASE_AFTER_S:
            with self._lock:
                self._loaded = None

    def read(self, samples: np.ndarray) -> str:
        english, both = self._load()
        heard = self._decode(both, samples)
        if language(heard) == "sw":
            return heard
        return self._decode(english, samples) or heard

    @staticmethod
    def _decode(recogniser, samples: np.ndarray) -> str:
        stream = recogniser.create_stream()
        stream.accept_waveform(RATE, samples)
        recogniser.decode_stream(stream)
        return stream.result.text.strip()


class Ears:
    def __init__(self, home: Path) -> None:
        kws = models.path(home, "wake")
        words = home / "wake.txt"
        words.write_text(WAKE, "utf-8")
        self._wake = sherpa_onnx.KeywordSpotter(
            tokens=str(kws / "tokens.txt"), encoder=str(next(kws.glob("encoder*.int8.onnx"))),
            decoder=str(next(kws.glob("decoder*.onnx"))), joiner=str(next(kws.glob("joiner*.int8.onnx"))),
            keywords_file=str(words), num_threads=1, max_active_paths=16, num_trailing_blanks=0)
        self._wake_stream = self._wake.create_stream()
        vad = sherpa_onnx.VadModelConfig()
        vad.silero_vad.model = str(models.path(home, "voice-detector"))
        vad.silero_vad.threshold = 0.5
        vad.silero_vad.min_silence_duration = END_SILENCE_S
        vad.silero_vad.min_speech_duration = 0.2
        vad.silero_vad.max_speech_duration = LONGEST_S
        vad.sample_rate = RATE
        self._vad = sherpa_onnx.VoiceActivityDetector(vad, buffer_size_in_seconds=60)
        self._text = Recogniser(home)
        self._blocks: queue.Queue = queue.Queue()
        self._recent: deque = deque(maxlen=int(CALL_S * RATE / BLOCK))
        self._stream: sd.InputStream | None = None

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def _open(self) -> None:
        if self._stream is None:
            self._forget()
            stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                    callback=lambda data, *_: self._blocks.put(data[:, 0].copy()))
            stream.start()
            self._stream = stream

    def close(self) -> None:
        self._text.rest()
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()
        self._forget()

    def _forget(self) -> None:
        while not self._blocks.empty():
            self._blocks.get_nowait()
        self._recent.clear()

    def _next(self) -> np.ndarray | None:
        try:
            return self._blocks.get(timeout=0.5)
        except queue.Empty:
            return None

    def called(self, seconds: float) -> str:
        """Listen for her name only: "call", "stop", or "" if it was not said."""
        self._open()
        self._text.rest()
        until = time.monotonic() + seconds
        while True:
            try:
                block = self._blocks.get(timeout=max(0.001, until - time.monotonic()))
            except queue.Empty:
                return ""
            self._recent.append(block)
            word = self.spot(block)
            if word:
                return word
            if time.monotonic() >= until and self._blocks.empty():
                return ""

    def spot(self, block: np.ndarray) -> str:
        self._wake_stream.accept_waveform(RATE, block)
        while self._wake.is_ready(self._wake_stream):
            self._wake.decode_stream(self._wake_stream)
            word = self._wake.get_result(self._wake_stream)
            if word:
                self._wake.reset_stream(self._wake_stream)
                return word
        return ""

    def listen(self, wait: float, *, cue=None, called: bool = False, give_up=lambda: False) -> str:
        """One thing he says, as text. "" if he says nothing within `wait` seconds.

        `called`: he has just said her name, perhaps with the request in the
        same breath. By the time a name is recognised the next word is already
        gone by, so this starts from the sound kept from before it.
        """
        self._open()
        self._text.warm()
        self._vad.reset()
        waited, cue_at = 0.0, 0.0
        again = list(self._recent) if called else []
        if called:
            cue_at = len(again) * BLOCK / RATE + CUE_AFTER_CALL_S
            wait += len(again) * BLOCK / RATE
        while not give_up():
            if cue and waited >= cue_at:
                cue()                                  # her own sound must not be heard as his
                self._forget()
                cue = None
            block = again.pop(0) if again else self._next()
            if block is None:
                raise OSError("the microphone sends nothing")
            self._vad.accept_waveform(block)
            waited += len(block) / RATE
            if self._vad.is_speech_detected():
                cue_at = max(cue_at, waited + 0.5)     # never over his own words
            elif waited > wait and self._vad.empty():
                return ""
            if not self._vad.empty():
                spoken = np.array(self._vad.front.samples, dtype=np.float32)
                self._vad.pop()
                text = _NAME.sub("", self._text.read(spoken))
                if not _NOTHING.match(text):
                    return text
                waited = cue_at = 0.0                  # only her name, or a cough: keep waiting
        return ""


class Mouth:
    """Says sentences in order. One thread makes the sound while another plays it,
    so there is no gap between sentences, and `stop` is heard at once."""

    def __init__(self, home: Path) -> None:
        self._voices = {lang: self._voice(models.path(home, f"voice-{lang}")) for lang in ("en", "sw")}
        self._words: queue.Queue = queue.Queue()
        self._sound: queue.Queue = queue.Queue(maxsize=4)
        self._turn = 0                                 # raised by stop(); older sound is dropped
        self._left = 0
        self._lock = threading.Lock()
        for work in (self._make, self._play):
            threading.Thread(target=work, daemon=True, name=f"mouth{work.__name__}").start()

    @staticmethod
    def _voice(folder: Path):
        vits = sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(next(folder.glob("*.onnx"))), tokens=str(folder / "tokens.txt"),
            data_dir=str(folder / "espeak-ng-data"))
        return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=2)))

    @property
    def busy(self) -> bool:
        return self._left > 0

    def say(self, text: str, language: str) -> None:
        with self._lock:
            self._left += 1
            self._words.put((self._turn, text, language))

    def stop(self) -> None:
        with self._lock:
            self._turn += 1

    def _done(self) -> None:
        with self._lock:
            self._left -= 1

    def make(self, text: str, language: str) -> tuple[np.ndarray, int]:
        audio = self._voices[language].generate(text, sid=0, speed=1.0)
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate

    def _make(self) -> None:
        while True:
            turn, text, language = self._words.get()
            sound = None
            if turn == self._turn:
                try:
                    sound = self.make(text, language)
                except Exception:
                    logger.exception("could not say a sentence")
            if sound is None or not len(sound[0]):
                self._done()
            else:
                self._sound.put((turn, *sound))

    def _play(self) -> None:
        while True:
            turn, samples, rate = self._sound.get()
            try:
                if turn == self._turn:
                    self._out(samples, rate, lambda t=turn: t == self._turn)
            except Exception:
                logger.exception("could not play sound")
            finally:
                self._done()

    @staticmethod
    def _out(samples: np.ndarray, rate: int, going=lambda: True) -> None:
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency="low") as out:
            step = rate // 20                          # 50 ms: how fast she falls silent
            for start in range(0, len(samples), step):
                if not going():
                    out.abort()
                    return
                out.write(samples[start:start + step].reshape(-1, 1))

    def chime(self) -> None:
        t = np.arange(int(22050 * 0.12)) / 22050
        self._out((0.12 * np.sin(2 * np.pi * 880 * t) * np.sin(np.pi * t / 0.12)).astype(np.float32), 22050)
