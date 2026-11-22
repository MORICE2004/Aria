"""Which bots exist on this machine, and where their status files are.

The registry is machine-local and git-ignored (`trading.registry.local.json`
at the repository root; see `trading.registry.example.json`). It holds paths
on this laptop, which mean nothing anywhere else, and keeping it out of the
repository keeps one machine's layout from being mistaken for another's.

Validation is strict because a wrong registry produces a confident wrong
dashboard: two bots pointed at one file would show the same wallet twice and a
combined total built from it. Every problem is reported, and a bot with a
problem is left out rather than half-loaded.

This file describes observation only. Supervisor commands - start, stop,
pause - are listed for display but nothing in ARIA executes them yet; that is
the typed-operations stage, and it will go through the Action Gateway.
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
class BotEntry:
    bot_id: str
    adapter: str
    experiment_id: str | None
    status_path: Path | None
    repository: str = ""
    stale_after_s: int = DEFAULT_STALE_AFTER_S
    notes: str = ""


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

        bots[bot_id] = BotEntry(
            bot_id=bot_id,
            adapter=adapter,
            experiment_id=row.get("experiment_id") or None,
            status_path=status_path,
            repository=str(row.get("repository") or ""),
            stale_after_s=stale,
            notes=str(row.get("notes") or ""),
        )

    for problem in problems:
        logger.warning("Trading registry: %s", problem)
    return Registry(bots=bots, source=source, problems=tuple(problems))
