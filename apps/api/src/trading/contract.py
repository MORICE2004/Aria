"""The normalised snapshot every bot adapter produces.

All three bots write `schema_version: 1`, but they do not write the same
schema: the copier has one flat `wallet` with JSON numbers, the gold bot nests
`identity` and keeps its books in `wallets[]` as decimal strings, and Edge has
`wallet` beside `fixed_risk_reference` with per-venue feeds. Reading any of them
with another's parser either fails or - worse - silently reads the wrong field.
So each format has its own adapter, and they all produce this.

Three rules hold for every field:

* **Money is `Decimal`, never float.** A wallet that reconciles to the cent in
  the bot must still reconcile here.
* **Unknown is `None`, never zero.** A wallet whose equity the bot could not
  mark is `equity_usd=None` with the bot's own reason. Treating it as zero, or
  as the opening USD 100, would put an invented number into the total.
* **A problem is recorded, not repaired.** If a snapshot claims a non-PAPER
  mode or the wrong opening capital, the adapter keeps the claim exactly as
  written and attaches a `Problem`. Correcting it would hide the evidence that
  something is wrong.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any

SCHEMA_VERSION = 1
OFFICIAL_POLICY = "PAPER_ADAPTIVE_V2"
# The owner's flat 5% per idea on USD 100 (24 Nov 2026), allowed for an official wallet alongside the original.
FIXED_5_POLICY = "PAPER_FIXED_5_OWNER"
# Exploratory minimum-lot rules for the gold bots (24 Nov 2026): 0.01 lot, up to 40% per idea. Accepted so ARIA
# reports the runs instead of flagging them; they are not evidence for a live account.
MINLOT_POLICY = "PAPER_MINLOT_OWNER"
# The owner raised Smart Edge to a flat 10% per idea (26 Nov 2026) so a 5 USDT spot order fits.
FIXED_10_POLICY = "PAPER_FIXED_10_OWNER"
# Smart Edge follows daily trends in five coins since 27 Dec 2026 (exploratory, not proven).
TREND_POLICY = "PAPER_TREND_TOP5_OWNER"
OFFICIAL_POLICIES = (OFFICIAL_POLICY, FIXED_5_POLICY, MINLOT_POLICY, FIXED_10_POLICY, TREND_POLICY)
REFERENCE_POLICY = "FIXED_0_5_REFERENCE"
OPENING_EQUITY_USD = Decimal("100")
BOT_IDS = ("gold_copier", "gold_bot", "multi_market_edge")


class Severity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Problem:
    """Something wrong with a snapshot, stated with its evidence."""

    code: str
    severity: Severity
    detail: str


@dataclass(frozen=True)
class Outcomes:
    """Closed-trade results. `None` means not applicable, not zero."""

    ideas_closed: int = 0
    wins: int | None = None
    losses: int | None = None
    win_rate: Decimal | None = None
    profit_factor: Decimal | None = None
    net_realized_r: Decimal | None = None


@dataclass(frozen=True)
class Wallet:
    book: str
    official: bool
    risk_policy_version: str | None
    initial_equity_usd: Decimal | None
    equity_usd: Decimal | None
    equity_null_reason: str | None
    balance_usd: Decimal | None
    realized_pnl_net_usd: Decimal | None
    unrealized_pnl_net_usd: Decimal | None
    fees_usd: Decimal | None
    swap_usd: Decimal | None
    peak_equity_usd: Decimal | None
    equity_drawdown: Decimal | None  # a fraction: 0.10 is 10%
    open_risk_usd: Decimal | None
    open_positions: int
    pending_orders: int
    day_open_equity_usd: Decimal | None
    week_open_equity_usd: Decimal | None
    halt_latches: tuple[str, ...]
    outcomes: Outcomes


@dataclass(frozen=True)
class Feed:
    name: str
    state: str  # CONNECTED / DISCONNECTED / NO_QUOTE / STALE / UNKNOWN / ...
    last_quote_utc: datetime | None
    quote_age_s: float | None


@dataclass(frozen=True)
class BotSnapshot:
    """One bot's state as its own status file reported it."""

    adapter: str
    bot_id: str
    experiment_id: str | None
    schema_version: int
    mode: str | None
    execution_kind: str | None
    market_data_kind: str | None
    risk_policy_version: str | None
    qualification_status: str | None
    run_segment_id: str | None
    commit: str | None
    code_hash: str | None
    config_hash: str | None
    strategy_hash: str | None
    policy_hash: str | None
    # The bot's own clock: when it last wrote a heartbeat or this file.
    source_time_utc: datetime | None
    last_successful_cycle_utc: datetime | None
    process_state: str | None
    block_reason: str | None
    warmup_state: str | None
    restart_count: int | None
    feeds: tuple[Feed, ...]
    wallet: Wallet | None
    reference: Wallet | None
    rejections: dict[str, int]
    problems: tuple[Problem, ...] = field(default=())
    capture_only: bool = False

    @property
    def is_fixture(self) -> bool:
        """Test or commissioning data, which must never reach a live total."""
        kind = (self.market_data_kind or "").upper()
        experiment = (self.experiment_id or "").upper()
        return (
            self.capture_only
            or "FIXTURE" in kind
            or "FIXTURE" in experiment
            or experiment.startswith("COMMISSIONING")
            or experiment.startswith("EXAMPLE")
            or experiment.startswith("PRACTICE")      # synthetic practice wallets (PRACTICE-<BOT>-<DATE>)
            or "SYNTHETIC" in kind
        )

    @property
    def critical(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if p.severity is Severity.CRITICAL)

    def to_json(self) -> dict[str, Any]:
        """JSON-safe form: Decimals as strings, so no precision is lost."""
        return _jsonable(asdict(self))


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value
