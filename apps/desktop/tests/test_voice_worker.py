"""The part of hearing that needs no models."""

import numpy as np
import pytest

from aria_desktop import speech, voice_worker


class Recogniser:
    def __init__(self, *texts):
        self.texts, self.read_s = list(texts), []

    def read(self, samples):
        self.read_s.append(len(samples) / speech.RATE)
        return self.texts.pop(0)


def hear(monkeypatch, seconds, pieces, *texts):
    sound = np.zeros(int(seconds * speech.RATE), dtype=np.float32)
    sound[speech.RATE // 2:-speech.RATE // 2] = 0.05
    worker = voice_worker.Worker.__new__(voice_worker.Worker)
    worker._text = Recogniser(*texts)
    monkeypatch.setattr(voice_worker, "decode", lambda data: sound)
    monkeypatch.setattr(worker, "_pieces", lambda samples: iter(pieces))
    return worker.hear(b""), worker._text.read_s


PIECE = np.ones(1600, dtype=np.float32)


def test_something_short_is_read_whole_so_its_first_word_is_not_lost(monkeypatch):
    text, read = hear(monkeypatch, 3, [PIECE, PIECE], "Stop everything.")
    assert text == "Stop everything." and len(read) == 1 and 2 < read[0] < 3.2


def test_something_long_is_read_in_pieces(monkeypatch):
    text, read = hear(monkeypatch, 30, [PIECE, PIECE], "One.", "Two.")
    assert text == "One. Two." and read == [0.1, 0.1]


def test_no_speech_is_never_read(monkeypatch):
    assert hear(monkeypatch, 3, []) == ("", [])


@pytest.mark.parametrize(("guess", "kept"), [("จอบ", ""), ("yaس", ""), ("Yes, it’s fine…", "Yes, it’s fine…"), ("café", "café")])
def test_letters_he_does_not_write_are_a_noise(monkeypatch, guess, kept):
    assert hear(monkeypatch, 2, [PIECE], guess)[0] == kept


def test_a_quiet_voice_is_made_louder_and_a_loud_one_is_not_distorted():
    for level in (0.02, 0.9):
        tidy = voice_worker.tidy(np.full(8000, level, dtype=np.float32))
        assert 0.15 < np.abs(tidy).max() <= 0.9
