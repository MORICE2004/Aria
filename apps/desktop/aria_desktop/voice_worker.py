"""Speech for the rest of ARIA: a voice note or a call in, words out, and back.

The API starts this when someone talks to her from a phone and speaks to it
over stdin and stdout, one line of JSON each way. It opens no port, no
microphone and no speaker, writes no file, and leaves when it has been idle,
because the models are large and this PC is small.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import sherpa_onnx

from aria_desktop import config, models, speech
from aria_desktop.talk import Sentences, language

IDLE_S = 300
LONGEST_S = 300              # five minutes of talking at most
PIECE_S = 20.0               # the recognisers are made for short pieces
PAUSE_S = 0.25
FORMATS = {
    "ogg": ["-c:a", "libopus", "-b:a", "24k", "-ar", "48000", "-application", "voip", "-f", "ogg"],
    "mp3": ["-c:a", "libmp3lame", "-b:a", "48k", "-f", "mp3"],
}


class SpeechError(Exception):
    """Said to him, so in plain words."""


def _ffmpeg(args: list[str], data: bytes) -> bytes:
    program = shutil.which("ffmpeg")
    if program is None:
        raise SpeechError("ffmpeg is not installed on the PC, so I cannot open or make sound files")
    done = subprocess.run(
        [program, "-hide_banner", "-loglevel", "error", *args], input=data, capture_output=True, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or not done.stdout:
        raise SpeechError("that sound could not be read")
    return done.stdout


def decode(data: bytes) -> np.ndarray:
    raw = _ffmpeg(["-protocol_whitelist", "pipe", "-i", "pipe:0", "-t", str(LONGEST_S), "-vn", "-ac", "1",
                   "-ar", str(speech.RATE), "-f", "f32le", "pipe:1"], data)
    return np.frombuffer(raw, dtype=np.float32)


def encode(samples: np.ndarray, rate: int, kind: str) -> bytes:
    return _ffmpeg(["-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", *FORMATS[kind], "pipe:1"],
                   samples.astype(np.float32).tobytes())


class Worker:
    def __init__(self, home: Path) -> None:
        if models.missing(home):
            raise SpeechError("the voice is not downloaded on the PC yet. Switch Voice on in ARIA's window there")
        self._home = home
        self._text = speech.Recogniser(home)
        self._voices: dict = {}

    def _pieces(self, samples: np.ndarray):
        vad = sherpa_onnx.VadModelConfig()
        vad.silero_vad.model = str(models.path(self._home, "voice-detector"))
        vad.silero_vad.min_silence_duration = 0.5
        vad.silero_vad.min_speech_duration = 0.2
        vad.silero_vad.max_speech_duration = PIECE_S
        vad.sample_rate = speech.RATE
        detector = sherpa_onnx.VoiceActivityDetector(vad, buffer_size_in_seconds=60)
        for start in range(0, len(samples) - speech.BLOCK + 1, speech.BLOCK):
            detector.accept_waveform(samples[start:start + speech.BLOCK])
            while not detector.empty():
                yield np.array(detector.front.samples, dtype=np.float32)
                detector.pop()
        detector.flush()
        while not detector.empty():
            yield np.array(detector.front.samples, dtype=np.float32)
            detector.pop()

    def hear(self, data: bytes) -> str:
        # A little quiet at the end, or the last word can be cut off.
        samples = np.concatenate([decode(data), np.zeros(speech.RATE // 2, dtype=np.float32)])
        return " ".join(filter(None, (self._text.read(piece) for piece in self._pieces(samples))))

    def _make(self, sentence: str) -> tuple[np.ndarray, int]:
        lang = language(sentence)
        if lang not in self._voices:
            self._voices[lang] = speech.Mouth._voice(models.path(self._home, f"voice-{lang}"))
        audio = self._voices[lang].generate(sentence, sid=0, speed=1.0)
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate

    def say(self, text: str, kind: str) -> tuple[bytes, float]:
        cut = Sentences()
        parts, rate = [], 0
        for sentence in [*cut.feed(text), *cut.finish()]:
            samples, made_at = self._make(sentence)
            if not len(samples):
                continue
            rate = rate or made_at
            if made_at != rate:
                samples = np.interp(np.arange(0, len(samples), made_at / rate), np.arange(len(samples)), samples)
            parts += [samples, np.zeros(int(rate * PAUSE_S), dtype=np.float32)]
        if not parts:
            raise SpeechError("there was nothing to say")
        sound = np.concatenate(parts)
        return encode(sound, rate, kind), len(sound) / rate


def answer(worker: Worker, request: dict) -> dict:
    if request["op"] == "warm":
        worker._text._load()
        worker._make("Hello.")
        return {}
    if request["op"] == "hear":
        return {"text": worker.hear(base64.b64decode(request["audio"]))}
    sound, seconds = worker.say(request["text"], request["format"])
    return {"audio": base64.b64encode(sound).decode(), "seconds": round(seconds, 1)}


def main() -> None:
    # The models' own code prints to stdout. Keep that away from the answers.
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    state = {"busy": False, "used": time.monotonic()}

    def leave_when_idle() -> None:
        while True:
            time.sleep(5)
            if not state["busy"] and time.monotonic() - state["used"] > IDLE_S:
                os._exit(0)

    threading.Thread(target=leave_when_idle, daemon=True).start()
    worker = None
    for line in sys.stdin.buffer:
        state["busy"] = True
        try:
            worker = worker or Worker(config.HOME)
            reply = answer(worker, json.loads(line))
        except SpeechError as exc:
            reply = {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - one bad request must not end the call
            print(f"voice worker: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            reply = {"error": "my voice failed on the PC"}
        replies.write(json.dumps(reply) + "\n")
        replies.flush()
        state["busy"], state["used"] = False, time.monotonic()


if __name__ == "__main__":
    main()
