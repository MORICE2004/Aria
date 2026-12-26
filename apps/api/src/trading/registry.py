"""Which bots exist on this machine, and where their status files are.

The registry is machine-local and git-ignored (`trading.registry.local.json`
at the repository root; see `trading.registry.example.json`). It holds paths
on this laptop, which mean nothing anywhere else, and keeping it out of the
repository keeps one machine's layout from being mistaken for another's.

Validation is strict because a wrong registry produces a confident wrong
dashboard: two bots pointed at one file would show the same wallet twice and a
combined total built from it. Every problem is reported, and a bot with a
problem is left out rather than half-loaded.

A bot may also carry a `recovery` entry: the one command that starts it, and
how to recognise its process. `src.trading.recovery` runs that command only
when `enabled` is true and the bot is confirmed dead. A faulty `recovery` entry
is dropped and reported; the bot is still observed.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from src.trading.adapters import ADAPTERS
from src.trading.contract import BOT_IDS

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PATH = REPO_ROOT / "trading.registry.local.json"

# A heartbeat older than this is stale. Bots cycle every few seconds; two
# minutes absorbs a slow cycle without hiding a dead process for long.
DEFAULT_STALE_AFTER_S = 120
MIN_STALE_AFTER_S = 15
MAX_STALE_AFTER_S = 3600


@dataclass(frozen=True)
class RecoveryPlan:
    command: tuple[str, ...]
    # Text found in the command line of any process that means "this bot, or
    # the window that looks after it, is running".
    process_patterns: tuple[str, ...]
    # The bot's own processes, without the window around them. The start files
    # leave their window open after a bot gives up, so the window alone says
    # nothing about the bot.
    bot_patterns: tuple[str, ...] = ()
    enabled: bool = False
    cwd: Path | None = None
    lock_path: Path | None = None
    # The owner said a lock file nobody holds may stay where it is and not block
    # a restart. For a bot whose lock Windows releases when it dies.
    leftover_lock_ok: bool = False


@dataclass(frozen=True)
class BotEntry:
    bot_id: str
    adapter: str
    experiment_id: str | None
    status_path: Path | None
    repository: str = ""
    stale_after_s: int = DEFAULT_STALE_AFTER_S
    notes: str = ""
    recovery: RecoveryPlan | None = None


@dataclass(frozen=True)
class Registry:
    bots: dict[str, BotEntry]
    source: Path | None
    problems: tuple[str, ...] = field(default=())

    @property
    def configured(self) -> bool:
        return self.source is not None


def load(path: Path | None = None) -> Registry:
    path = path or DEFAULT_PATH
    if not path.exists():
        return Registry(bots={}, source=None, problems=(f"no registry at {path}",))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Registry(bots={}, source=path, problems=(f"registry unreadable: {exc}",))
    return parse(data, source=path)


def _text_list(value: object) -> tuple[str, ...] | None:
    if isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value):
        return tuple(value)
    return None


def _recovery(raw: object) -> RecoveryPlan:
    """A validated recovery entry. Raises ValueError saying what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError("must be an object")
    command = _text_list(raw.get("command"))
    if command is None or not Path(command[0]).is_absolute():
        raise ValueError("'command' must be a list of text starting with an absolute path")
    patterns = _text_list(raw.get("process_patterns"))
    if patterns is None or any(len(p.strip()) < 6 for p in patterns):
        raise ValueError("'process_patterns' must list text of at least 6 characters")
    bot_patterns: tuple[str, ...] = ()
    if raw.get("bot_patterns") is not None:
        bot_patterns = _text_list(raw["bot_patterns"]) or ()
        if not bot_patterns or any(len(p.strip()) < 6 for p in bot_patterns):
            raise ValueError("'bot_patterns' must list text of at least 6 characters")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("'enabled' must be true or false")
    leftover_lock_ok = raw.get("leftover_lock_ok", False)
    if not isinstance(leftover_lock_ok, bool):
        raise ValueError("'leftover_lock_ok' must be true or false")
    paths: dict[str, Path | None] = {}
    for key in ("cwd", "lock_path"):
        value = raw.get(key)
        if value is not None and (not isinstance(value, str) or not Path(value).is_absolute()):
            raise ValueError(f"'{key}' must be an absolute path")
        paths[key] = Path(value) if value else None
    return RecoveryPlan(command=command, process_patterns=patterns, bot_patterns=bot_patterns,
                        enabled=enabled, leftover_lock_ok=leftover_lock_ok, **paths)


def parse(data: object, *, source: Path | None = None) -> Registry:
    problems: list[str] = []
    bots: dict[str, BotEntry] = {}
    if not isinstance(data, dict) or not isinstance(data.get("bots"), list):
        return Registry(bots={}, source=source, problems=("registry must be an object with a 'bots' list",))

    seen_paths: dict[str, str] = {}
    for index, row in enumerate(data["bots"]):
        if not isinstance(row, dict):
            problems.append(f"bots[{index}] is not an object")
            continue
        bot_id = row.get("bot_id")
        if bot_id not in BOT_IDS:
            problems.append(f"bots[{index}]: unknown bot_id {bot_id!r}; expected one of {list(BOT_IDS)}")
            continue
        if bot_id in bots:
            problems.append(f"{bot_id}: listed twice")
            continue
        adapter = row.get("adapter")
        if adapter not in ADAPTERS:
            problems.append(f"{bot_id}: unknown adapter {adapter!r}")
            continue

        raw_path = row.get("status_path")
        status_path = Path(raw_path) if raw_path else None
        if status_path is not None:
            if not status_path.is_absolute():
                problems.append(f"{bot_id}: status_path must be absolute, got {raw_path!r}")
                continue
            key = str(status_path.resolve()).lower()
            if key in seen_paths:
                problems.append(f"{bot_id}: status_path is the same file as {seen_paths[key]}'s")
                continue
            seen_paths[key] = bot_id

        stale = row.get("stale_after_s", DEFAULT_STALE_AFTER_S)
        if not isinstance(stale, int) or isinstance(stale, bool) or not MIN_STALE_AFTER_S <= stale <= MAX_STALE_AFTER_S:
            problems.append(
                f"{bot_id}: stale_after_s must be an integer {MIN_STALE_AFTER_S}-{MAX_STALE_AFTER_S}, got {stale!r}"
            )
            continue

        recovery = None
        if row.get("recovery") is not None:
            try:
                recovery = _recovery(row["recovery"])
            except ValueError as exc:
                problems.append(f"{bot_id}: recovery ignored, {exc}")

        bots[bot_id] = BotEntry(
            bot_id=bot_id,
            adapter=adapter,
            experiment_id=row.get("experiment_id") or None,
            status_path=status_path,
            repository=str(row.get("repository") or ""),
            stale_after_s=stale,
            notes=str(row.get("notes") or ""),
            recovery=recovery,
        )

    for problem in problems:
        logger.warning("Trading registry: %s", problem)
    return Registry(bots=bots, source=source, problems=tuple(problems))
