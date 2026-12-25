"""Real models, no microphone and no speakers: her own voice is what she hears.

Needs the models: set ARIA_LIVE_VOICE=1. Text made into sound and read back is
kinder than a real room, so this proves the parts fit together, not accuracy.
"""

import os
import time

import numpy as np
import pytest

if not os.environ.get("ARIA_LIVE_VOICE"):
    pytest.skip("set ARIA_LIVE_VOICE=1 to use the real speech models", allow_module_level=True)

from aria_desktop import config, speech  # noqa: E402


@pytest.fixture(scope="module")
def ears():
    e = speech.Ears(config.HOME)
    e._open = lambda: None
    return e


@pytest.fixture(scope="module")
def mouth():
    return speech.Mouth(config.HOME)


def play(ears, mouth, *parts):
    """Put sound into her ears: (text, language) or seconds of quiet."""
    ears._forget()
    pieces = []
    for part in parts:
        if isinstance(part, tuple):
            samples, rate = mouth.make(*part)
            n = int(len(samples) * speech.RATE / rate)
            pieces.append(np.fft.irfft(np.fft.rfft(samples)[:n // 2 + 1], n) * n / len(samples))
        else:
            pieces.append(np.zeros(int(part * speech.RATE)))
    sound = np.concatenate(pieces).astype(np.float32)
    for i in range(0, len(sound) - speech.BLOCK, speech.BLOCK):
        ears._blocks.put(sound[i:i + speech.BLOCK])


def test_she_hears_one_request_and_stops_when_he_does(ears, mouth):
    play(ears, mouth, 0.4, ("What are my priorities today?", "en"), 1.5)
    assert "priorities today" in ears.listen(6).lower()


def test_she_hears_kiswahili(ears, mouth):
    play(ears, mouth, 0.4, ("Una kazi mbili za kesho.", "sw"), 1.5)
    heard = ears.listen(6).lower()
    assert "kazi" in heard and "kesho" in heard


@pytest.mark.parametrize("words,expected", [
    ("Hey, Aria! Open Notepad and write a greeting.", "open notepad"),
    ("Hey Aria, what are my tasks for today?", "what are my tasks"),
    ("Okay Aria, remind me to call Juma tomorrow at four.", "remind me to call"),
])
def test_a_call_and_a_request_in_one_breath(ears, mouth, words, expected):
    play(ears, mouth, 0.4, (words, "en"), 1.5)
    assert ears.called(0.01) == "call"
    cued = []
    heard = ears.listen(6, cue=lambda: cued.append(1), called=True).lower()
    assert heard.startswith(expected) and not cued


def test_only_her_name_gets_a_sound_and_then_she_waits(ears, mouth):
    play(ears, mouth, 0.4, ("Hey Aria.", "en"), 1.5)
    assert ears.called(0.01) == "call"
    # The sound is played, and only then does he say what he wants.
    heard = ears.listen(6, cue=lambda: play_later(ears, mouth), called=True).lower()
    assert "trading bots" in heard


def play_later(ears, mouth):
    forget = ears._forget

    def once():
        ears._forget = forget
        forget()
        play(ears, mouth, 0.3, ("How are my trading bots doing?", "en"), 1.5)
    ears._forget = once


def test_quiet_is_not_a_request(ears, mouth):
    play(ears, mouth, 7.0)
    assert ears.listen(3) == ""


def test_the_big_models_are_given_back_when_idle(ears):
    ears._text._load()
    ears._text.rest()
    assert ears._text._loaded
    ears._text._used -= speech.RELEASE_AFTER_S + 1
    ears._text.rest()
    assert ears._text._loaded is None


def test_she_falls_silent_at_once(mouth, monkeypatch):
    played = []

    def out(samples, rate, going):
        for _ in range(0, len(samples), rate // 20):
            if not going():
                return
            played.append(time.monotonic())
            time.sleep(0.05)

    monkeypatch.setattr(mouth, "_out", out)
    mouth.say("This is a very long sentence that he does not want to hear to the end, so he stops her.", "en")
    mouth.say("Nor does he want this one.", "en")
    while not played:
        time.sleep(0.01)
    time.sleep(0.3)
    stopped = time.monotonic()
    mouth.stop()
    while mouth.busy:
        time.sleep(0.01)
    assert time.monotonic() - stopped < 0.5 and played[-1] - stopped < 0.1
