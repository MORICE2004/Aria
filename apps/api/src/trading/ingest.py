"""Reading a bot's status file and deciding what it actually tells us.

Three clocks, kept apart because conflating them is how a dashboard shows a
green "live" badge over a bot that died an hour ago:

    source time   the bot's own heartbeat, written inside the file
    observed at   when ARIA read the file
    stored at     when ARIA recorded the snapshot

A response ARIA serves this second can carry data the bot wrote an hour ago.
Freshness is judged on source time only, against the bot's own stale limit.

`assess()` turns a registry entry into exactly one status:

    NOT_CONFIGURED  no status path in the registry
    NO_DATA         the file does not exist (bot never started, or wrong path)
    UNREADABLE      the file exists but cannot be read or is not JSON
    INVALID         the adapter refused it (wrong schema, wrong bot, bad values)
    WRONG_EXPERIMENT  a valid snapshot for a different experiment
    FIXTURE         example or commissioning data - never part of a live total
    CLOCK_SKEW      the bot's clock is ahead of ARIA's; its age cannot be trusted
    STALE           the newest heartbeat is older than the stale limit
    STOPPED         fresh, and the bot says it is not running
    LIVE            fresh, and the bot says it is running

Nothing in this module executes or interprets text from a status file. It is
parsed as JSON, read by the adapter field by field, and stored.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from src.trading.adapters import SnapshotRejected, adapt
from src.trading.contract import BotSnapshot
from src.trading.registry import BotEntry

# The Edge export carries a per-hour warmup ledger and is ~100 KB. Anything far
# beyond that is not a status file.
MAX_STATUS_BYTES = 4 * 1024 * 1024
# A bot clock this far ahead of ARIA's makes "age" meaningless.
MAX_CLOCK_SKEW = timedelta(seconds=30)

_RUNNING = {"RUNNING", "ACTIVE", "STARTED", "CAPTURING", "OBSERVING"}


class Status(str, Enum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    NO_DATA = "NO_DATA"
    UNREADABLE = "UNREADABLE"
    INVALID = "INVALID"
    WRONG_EXPERIMENT = "WRONG_EXPERIMENT"
    FIXTURE = "FIXTURE"
    CLOCK_SKEW = "CLOCK_SKEW"
    STALE = "STALE"
    STOPPED = "STOPPED"
    LIVE = "LIVE"


@dataclass(frozen=True)
class Reading:
    """One look at one bot's status file."""

    bot_id: str
    status: Status
    detail: str
    observed_at: datetime
    snapshot: BotSnapshot | None = None
    raw: dict | None = None
    digest: str | None = None
    file_modified_at: datetime | None = None

    @property
    def source_age_s(self) -> float | None:
        if self.snapshot is None or self.snapshot.source_time_utc is None:
            return None
        return (self.observed_at - self.snapshot.source_time_utc).total_seconds()

    @property
    def usable_for_totals(self) -> bool:
        """May this wallet count towards the official USD 300 total right now?

        Live with a marked equity, or stopped with nothing open (a flat stopped
        wallet's balance is still true). Never a fixture, never stale, never a
        snapshot carrying a critical problem.
        """
        snap = self.snapshot
        if snap is None or snap.wallet is None or snap.wallet.equity_usd is None or snap.critical:
            return False
        if self.status is Status.LIVE:
            return True
        return self.status is Status.STOPPED and snap.wallet.open_positions == 0


def read_file(path: Path) -> tuple[dict | None, str | None, datetime | None]:
    """The parsed file, its digest and modification time - or an error string."""
    from datetime import timezone

    try:
        stat = path.stat()
    except FileNotFoundError:
        return None, None, None
    if stat.st_size > MAX_STATUS_BYTES:
        raise ValueError(f"status file is {stat.st_size} bytes, over the {MAX_STATUS_BYTES} limit")
    raw_bytes = path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    digest = hashlib.sha256(raw_bytes).hexdigest()
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    return data, digest, modified


def assess(entry: BotEntry, now: datetime) -> Reading:
    if entry.status_path is None:
        return Reading(entry.bot_id, Status.NOT_CONFIGURED, "no status_path in the registry", now)

    try:
        raw, digest, modified = read_file(entry.status_path)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return Reading(entry.bot_id, Status.UNREADABLE, f"{type(exc).__name__}: {exc}"[:300], now)
    if raw is None:
        return Reading(entry.bot_id, Status.NO_DATA, f"no file at {entry.status_path}", now)

    try:
        snap = adapt(entry.adapter, raw, entry.bot_id)
    except SnapshotRejected as exc:
        return Reading(entry.bot_id, Status.INVALID, str(exc)[:300], now, raw=raw, digest=digest,
                       file_modified_at=modified)

    def reading(status: Status, detail: str) -> Reading:
        return Reading(entry.bot_id, status, detail, now, snap, raw, digest, modified)

    if snap.is_fixture:
        return reading(Status.FIXTURE, f"example or commissioning data ({snap.experiment_id})")
    if entry.experiment_id and snap.experiment_id != entry.experiment_id:
        return reading(
            Status.WRONG_EXPERIMENT,
            f"snapshot is for {snap.experiment_id!r}, registry expects {entry.experiment_id!r}",
        )
    if snap.source_time_utc is None:
        return reading(Status.STALE, "snapshot carries no heartbeat time, so its age is unknown")
    if snap.source_time_utc - now > MAX_CLOCK_SKEW:
        ahead = (snap.source_time_utc - now).total_seconds()
        return reading(Status.CLOCK_SKEW, f"bot clock is {ahead:.0f}s ahead of ARIA's")
    age = (now - snap.source_time_utc).total_seconds()
    if age > entry.stale_after_s:
        return reading(Status.STALE, f"last heartbeat {age:.0f}s ago (limit {entry.stale_after_s}s)")
    if (snap.process_state or "").upper() in _RUNNING:
        return reading(Status.LIVE, f"heartbeat {age:.0f}s ago")
    return reading(Status.STOPPED, f"bot reports {snap.process_state or 'no process state'}")
