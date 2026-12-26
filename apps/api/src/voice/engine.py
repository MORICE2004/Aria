"""The API's side of ARIA's voice.

The models live in the desktop companion's environment, so a helper process
does the work (`aria_desktop/voice_worker.py`). Everything stays on this PC:
recordings are held in memory, turned into words and dropped.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import subprocess
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

DESKTOP = Path(__file__).resolve().parents[3] / "desktop"
PYTHON = DESKTOP / ".venv" / "Scripts" / "python.exe"
ANSWER_WITHIN_S = 180

_END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+|\n+")


class SpeechUnavailable(Exception):
    """Why ARIA cannot hear or speak right now, in words for him."""


class SpeechEngine:
    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    async def hear(self, audio: bytes) -> str:
        reply = await self._ask({"op": "hear", "audio": base64.b64encode(audio).decode()})
        return reply["text"].strip()

    async def say(self, text: str, kind: str) -> tuple[bytes, float]:
        """`kind` is "ogg" for a WhatsApp voice note, "mp3" for a browser, "mulaw" for a phone line."""
        reply = await self._ask({"op": "say", "text": text, "format": kind})
        return base64.b64decode(reply["audio"]), reply["seconds"]

    async def warm(self) -> None:
        """Load the models while he is still talking, so his first answer is not the slow one."""
        await self._ask({"op": "warm"})

    async def _ask(self, request: dict) -> dict:
        reply = await asyncio.to_thread(self._exchange, json.dumps(request).encode() + b"\n")
        if "error" in reply:
            raise SpeechUnavailable(reply["error"])
        return reply

    def _exchange(self, line: bytes) -> dict:
        with self._lock:
            for _ in range(2):           # it may have left for being idle just now
                process = self._running()
                giving_up = threading.Timer(ANSWER_WITHIN_S, process.kill)
                giving_up.start()
                try:
                    process.stdin.write(line)
                    process.stdin.flush()
                    answer = process.stdout.readline()
                    if answer:
                        return json.loads(answer)
                except OSError:
                    pass
                finally:
                    giving_up.cancel()
                process.kill()
                self._process = None
            logger.error("The voice helper ended without an answer")
            raise SpeechUnavailable("my voice failed on the PC")

    def _running(self) -> subprocess.Popen:
        if self._process is None or self._process.poll() is not None:
            if not PYTHON.exists():
                raise SpeechUnavailable("my voice is not installed on the PC")
            self._process = subprocess.Popen(
                [str(PYTHON), "-m", "aria_desktop.voice_worker"], cwd=DESKTOP,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return self._process


engine = SpeechEngine()


def get_speech() -> SpeechEngine:
    return engine


class Sentences:
    """Cuts an answer that is still arriving, so she can start speaking early."""

    def __init__(self) -> None:
        self._rest = ""

    def feed(self, text: str) -> list[str]:
        self._rest += text
        *whole, self._rest = _END.split(self._rest)
        return [s.strip() for s in whole if s.strip()]

    def finish(self) -> list[str]:
        last, self._rest = self._rest.strip(), ""
        return [last] if last else []
