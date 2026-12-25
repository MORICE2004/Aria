"""Is a bot's process running? Answered without blocking ARIA.

One query lists the command lines of every Python and PowerShell process, and
every bot is matched against that one list. It runs in a worker thread: the old
check called PowerShell on the event loop, once per bot, so each slow answer
froze the whole API for up to five seconds.

The answer has three values, not two. "I could not find out" is not "alive" and
not "dead": treating it as alive hid the fault, and treating it as dead would
start a second copy of a running bot.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from enum import Enum

logger = logging.getLogger(__name__)

# Generous because it costs nothing now: the wait is on a worker thread. Under
# memory pressure this laptop has needed far more than the old 5 s limit.
SCAN_TIMEOUT_S = 30
# A list this recent may answer "alive". "Dead" always needs a fresh list,
# because the owner may have opened the bot's window a moment ago.
SCAN_MAX_AGE_S = 30

_QUERY = (
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe' "
    "or Name='pwsh.exe' or Name='powershell.exe'\" | "
    "Select-Object Name,CommandLine | ConvertTo-Json -Compress"
)


# Stands for a PowerShell window whose command line Windows hides, such as one
# opened as administrator. It matches no pattern.
HIDDEN_SHELL = ""


class ProcessState(str, Enum):
    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


_last_scan: tuple[float, list[str] | None] | None = None


def _normalise(text: str) -> str:
    return text.replace('"', "").replace("'", "").lower()


def _scan() -> list[str] | None:
    """Every relevant command line, or None if the list cannot be trusted."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _QUERY],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SCAN_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning("Could not list processes: %s", type(exc).__name__)
        return None

    rows = rows if isinstance(rows, list) else [rows]
    rows = [row for row in rows if isinstance(row, dict)]
    hidden = [str(row.get("Name") or "") for row in rows if not row.get("CommandLine")]
    # The query's own PowerShell is always in a genuine list, so an empty one
    # is a failure. Every bot is a Python process, so a hidden one could be it.
    if not rows or not all(name.lower() in ("pwsh.exe", "powershell.exe") for name in hidden):
        logger.warning("Process list is incomplete; not drawing a conclusion from it")
        return None
    return [_normalise(row.get("CommandLine") or HIDDEN_SHELL) for row in rows]


async def _command_lines(max_age_s: float) -> tuple[list[str] | None, bool]:
    """The process list, and whether it was taken just now."""
    global _last_scan
    if _last_scan is not None and time.monotonic() - _last_scan[0] <= max_age_s:
        return _last_scan[1], False
    lines = await asyncio.to_thread(_scan)
    _last_scan = (time.monotonic(), lines)
    return lines, True


def reset() -> None:
    """Forget the last list. For tests, and after starting a process."""
    global _last_scan
    _last_scan = None


async def state_of(patterns: tuple[str, ...], *, ignore_hidden_shells: bool = False) -> ProcessState:
    """Whether any process matches one of `patterns` (quotes and case ignored).

    `ignore_hidden_shells`: only when `patterns` include the bot's own Python
    process. Without that, a hidden window could be the only sign of the bot.
    """
    wanted = [_normalise(p) for p in patterns if p.strip()]
    if not wanted:
        return ProcessState.UNKNOWN

    def matches(lines: list[str]) -> bool:
        return any(p in line for line in lines for p in wanted)

    lines, fresh = await _command_lines(SCAN_MAX_AGE_S)
    if lines is not None and not fresh and not matches(lines):
        lines, fresh = await _command_lines(0)
    if lines is None:
        return ProcessState.UNKNOWN
    if matches(lines):
        return ProcessState.ALIVE
    if HIDDEN_SHELL in lines and not ignore_hidden_shells:
        return ProcessState.UNKNOWN
    return ProcessState.DEAD
