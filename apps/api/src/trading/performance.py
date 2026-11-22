"""Per-bot and combined results, computed only from what the bots reported.

The rules that make the numbers reconcilable:

* **The combined opening is USD 300**, three official USD 100 wallets. The
  fixed-0.5% reference books are diagnostics and never counted.
* **Combined return is the change in total marked equity divided by 300.** It
  is not the sum of three percentage returns, and not their average.
* **An incomplete total is shown as incomplete.** If any wallet is missing,
  stale, unpriced, a fixture or carries a critical problem, the combined equity
  is `None` and `missing` names each bot and why. It is never computed by
  treating the absent wallet as zero or as its opening USD 100.
* **No closed trades means N/A**, not a 0% win rate. And a bot that has not
  traded is not "winning" because another bot lost money: with no execution
  evidence, there is nothing to rank.

Every value here is arithmetic on reported fields. No model writes or adjusts
a number.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from src.trading.contract import OPENING_EQUITY_USD, Wallet
from src.trading.ingest import Reading

COMBINED_OPENING_USD = OPENING_EQUITY_USD * 3
CENT = Decimal("0.01")
BASIS = Decimal("0.0001")


def _pct(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator * 100).quantize(CENT, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True)
class WalletResult:
    equity_usd: Decimal | None
    return_usd: Decimal | None
    return_pct: Decimal | None
    realized_pnl_net_usd: Decimal | None
    unrealized_pnl_net_usd: Decimal | None
    today_pnl_usd: Decimal | None
    drawdown_pct: Decimal | None
    open_positions: int
    open_risk_usd: Decimal | None
    fees_usd: Decimal | None
    ideas_closed: int
    win_rate: Decimal | None
    profit_factor: Decimal | None
    net_realized_r: Decimal | None
    execution_evidence: bool
    halt_latches: tuple[str, ...]


def wallet_result(wallet: Wallet | None) -> WalletResult | None:
    if wallet is None:
        return None
    equity, initial = wallet.equity_usd, wallet.initial_equity_usd
    change = equity - initial if equity is not None and initial else None
    today = equity - wallet.day_open_equity_usd if equity is not None and wallet.day_open_equity_usd is not None else None
    outcomes = wallet.outcomes
    return WalletResult(
        equity_usd=equity,
        return_usd=change,
        return_pct=_pct(change, initial) if change is not None else None,
        realized_pnl_net_usd=wallet.realized_pnl_net_usd,
        unrealized_pnl_net_usd=wallet.unrealized_pnl_net_usd,
        today_pnl_usd=today,
        drawdown_pct=(wallet.equity_drawdown * 100).quantize(CENT) if wallet.equity_drawdown is not None else None,
        open_positions=wallet.open_positions,
        open_risk_usd=wallet.open_risk_usd,
        fees_usd=wallet.fees_usd,
        ideas_closed=outcomes.ideas_closed,
        # A rate over zero closed trades is not 0%; it does not exist.
        win_rate=outcomes.win_rate if outcomes.ideas_closed else None,
        profit_factor=outcomes.profit_factor if outcomes.ideas_closed else None,
        net_realized_r=outcomes.net_realized_r if outcomes.ideas_closed else None,
        execution_evidence=outcomes.ideas_closed > 0 or wallet.open_positions > 0,
        halt_latches=wallet.halt_latches,
    )


@dataclass(frozen=True)
class Combined:
    opening_equity_usd: Decimal
    equity_usd: Decimal | None
    return_usd: Decimal | None
    return_pct: Decimal | None
    complete: bool
    counted: tuple[str, ...]
    missing: dict[str, str]
    # The known part of the total, labelled as partial. Shown so a phone can
    # say "USD 201.40 from two bots, third unavailable" without implying 300.
    partial_equity_usd: Decimal | None
    partial_opening_usd: Decimal


def combined(readings: dict[str, Reading], expected: tuple[str, ...]) -> Combined:
    counted: list[str] = []
    missing: dict[str, str] = {}
    known = Decimal(0)

    for bot_id in expected:
        reading = readings.get(bot_id)
        if reading is None:
            missing[bot_id] = "not in the registry"
            continue
        if not reading.usable_for_totals:
            snap = reading.snapshot
            if snap is not None and snap.critical:
                reason = "critical: " + ", ".join(p.code for p in snap.critical)
            elif snap is not None and snap.wallet is not None and snap.wallet.equity_usd is None:
                reason = "equity unpriced: " + (snap.wallet.equity_null_reason or "no reason given")
            elif reading.status.value == "STOPPED":
                reason = "stopped with open positions, so their marks are not current"
            else:
                reason = f"{reading.status.value}: {reading.detail}"
            missing[bot_id] = reason
            continue
        counted.append(bot_id)
        known += reading.snapshot.wallet.equity_usd

    complete = not missing and len(counted) == len(expected)
    partial_opening = OPENING_EQUITY_USD * len(counted)
    if complete:
        change = known - COMBINED_OPENING_USD
        return Combined(COMBINED_OPENING_USD, known, change, _pct(change, COMBINED_OPENING_USD),
                        True, tuple(counted), missing, known, partial_opening)
    return Combined(COMBINED_OPENING_USD, None, None, None, False, tuple(counted), missing,
                    known if counted else None, partial_opening)
