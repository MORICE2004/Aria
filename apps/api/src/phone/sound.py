"""Finding what the caller says in the sound of a phone line.

A phone line is 8000 one-byte (mu-law) samples a second, in blocks of 20 ms.
"""

from __future__ import annotations

import math
import struct

RATE = 8000
QUIET_ENDS_S = 0.9         # this much silence means he has finished
LEAD_IN_S = 0.4            # kept from before he was noticed, or the first word is clipped
SHORTEST_S = 0.1           # a quick "yes" or "stop" is loud for only 0.15 s; less than this was a click
LONGEST_S = 45.0
FAINTEST = 0.008
LOUDER_THAN_ROOM = 3.0
LOUDER_THAN_ECHO = 6.0     # while she speaks, her own voice can come back down the line


def _power(byte: int) -> float:
    byte = ~byte & 0xFF
    size = ((((byte & 0x0F) << 3) + 0x84) << ((byte >> 4) & 7)) - 0x84
    return (size / 32768) ** 2


_POWER = [_power(b) for b in range(256)]


def loudness(block: bytes) -> float:
    return math.sqrt(sum(_POWER[b] for b in block) / len(block)) if block else 0.0


def wav(sound: bytes) -> bytes:
    """The same bytes with a header, so that anything can open them."""
    return (b"RIFF" + struct.pack("<I", 50 + len(sound)) + b"WAVEfmt " + struct.pack("<IHHIIHHH", 18, 7, 1, RATE, RATE, 1, 8, 0)
            + b"fact" + struct.pack("<II", 4, len(sound)) + b"data" + struct.pack("<I", len(sound)) + sound)


class Ear:
    def __init__(self) -> None:
        self._room = 0.004
        self.reset()

    def reset(self) -> None:
        self._kept: list[bytes] = []
        self._kept_s = self._quiet_s = 0.0
        self.spoken_s = 0.0
        self.talking = False

    def feed(self, block: bytes, *, over_her: bool = False) -> bytes | None:
        """What he said, as soon as he has finished saying it. Otherwise None."""
        if not block:
            return None
        seconds = len(block) / RATE
        level = loudness(block)
        loud = level > max(FAINTEST, self._room * (LOUDER_THAN_ECHO if over_her else LOUDER_THAN_ROOM))
        self._kept.append(block)
        self._kept_s += seconds
        if not self.talking:
            if not loud and not over_her:
                self._room = self._room * 0.98 + level * 0.02
            while self._kept_s - len(self._kept[0]) / RATE > LEAD_IN_S:
                self._kept_s -= len(self._kept.pop(0)) / RATE
            if not loud:
                return None
            self.talking = True
        self.spoken_s += seconds if loud else 0
        self._quiet_s = 0.0 if loud else self._quiet_s + seconds
        too_long = self._kept_s >= LONGEST_S
        if self._quiet_s < QUIET_ENDS_S and not too_long:
            return None
        said = b"".join(self._kept) if self.spoken_s >= SHORTEST_S else None
        if too_long:               # loud all the way is a noisy place, so learn that level
            self._room = level
        self.reset()
        return said
