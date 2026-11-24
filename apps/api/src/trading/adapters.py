"""One adapter per bot export format.

Each adapter reads one bot's `status.json` exactly as that bot writes it and
returns a `BotSnapshot`. They are deliberately separate functions rather than
one tolerant parser: the formats differ in structure, in money encoding and in
where the heartbeat lives, and a tolerant parser is how a gold bot's
`wallets[0]` gets read as the copier's `wallet`.

Formats, as observed in the three repositories on 22 November 2026:

    copier_v1  gold-copier  gold_copier/experiment/export.py
               flat; one `wallet`; `reference.wallet`; money as JSON numbers;
               no heartbeat field, so `generated_utc` is the source time
    goldbot_v1 My-Gold-Trading-BOT  goldbot/paper/runner.py
               `identity{...}`; books in `wallets[]` with `official` flags;
               money as decimal strings; heartbeat under `health`
    edge_v1    AI-MultiMarket-Edge-Lab  edgelab/forward/paper_runtime.py
               flat; `wallet` and `fixed_risk_reference`; money mostly strings;
               feeds keyed "venue:SYMBOL"; warmup per research cell

What the adapters refuse outright (raise `SnapshotRejected`):
    schema_version other than 1, a bot_id other than the one expected,
    a document that is not an object, or no recognisable identity at all.
Everything else that is wrong is kept and reported as a `Problem`, so the
evidence survives - a non-PAPER mode is recorded as claimed, not rewritten.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from src.trading.contract import (
    OFFICIAL_POLICIES,
    OFFICIAL_POLICY,
    OPENING_EQUITY_USD,
    REFERENCE_POLICY,
    SCHEMA_VERSION,
    BotSnapshot,
    Feed,
    Outcomes,
    Problem,
    Severity,
    Wallet,
)


class SnapshotRejected(ValueError):
    """The document is not a snapshot this adapter can read at all."""


# ---------- value parsing: strict, and None rather than a guess ----------

def money(value: Any) -> Decimal | None:
    """A money amount from a number or decimal string; None when absent.

    "N/A" and empty strings are the bots' way of saying "not applicable", which
    is None here. A value that is present but unreadable, or infinite, raises,
    because silently dropping a malformed balance would hide a broken export.
    """
    if value is None or value == "" or value == "N/A":
        return None
    if isinstance(value, bool):
        raise SnapshotRejected(f"money field holds a boolean: {value!r}")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise SnapshotRejected(f"unreadable money value: {value!r}") from None
    if not number.is_finite():
        raise SnapshotRejected(f"non-finite money value: {value!r}")
    return number


def when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise SnapshotRejected(f"unreadable timestamp: {value!r}") from None
    if parsed.tzinfo is None:
        # Every bot writes UTC with an offset. A naive time cannot be placed
        # on the clock, so it is not guessed.
        raise SnapshotRejected(f"timestamp without a time zone: {value!r}")
    return parsed.astimezone(timezone.utc)


def count(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise SnapshotRejected(f"expected a count, got {value!r}")
    return value


def text(value: Any) -> str | None:
    return None if value is None or value == "" else str(value)


_FEED_STATES = {
    "OK": "CONNECTED",
    "CONNECTED": "CONNECTED",
    "FRESH": "CONNECTED",
    "STALE": "STALE",
    "NO_QUOTE": "NO_QUOTE",
    "DISCONNECTED": "DISCONNECTED",
}


def feed_state(raw: Any) -> str:
    return _FEED_STATES.get(str(raw or "").upper(), str(raw or "UNKNOWN").upper())


# ---------- checks shared by every adapter ----------

def _common_problems(snapshot_fields: dict, wallet: Wallet | None) -> list[Problem]:
    problems: list[Problem] = []
    mode = snapshot_fields.get("mode")
    execution = snapshot_fields.get("execution_kind")
    if mode != "PAPER":
        problems.append(Problem(
            "NON_PAPER_MODE", Severity.CRITICAL,
            f"snapshot reports mode={mode!r}; every bot must stay PAPER"))
    if execution != "SIMULATED":
        problems.append(Problem(
            "NON_SIMULATED_EXECUTION", Severity.CRITICAL,
            f"snapshot reports execution_kind={execution!r}; fills must be simulated"))
    if snapshot_fields.get("risk_policy_version") not in (*OFFICIAL_POLICIES, None):
        problems.append(Problem(
            "POLICY_MISMATCH", Severity.CRITICAL,
            f"risk_policy_version={snapshot_fields.get('risk_policy_version')!r}, expected one of {OFFICIAL_POLICIES}"))

    if wallet is None:
        problems.append(Problem("NO_OFFICIAL_WALLET", Severity.CRITICAL,
                                "snapshot has no official wallet"))
        return problems
    if wallet.risk_policy_version not in (*OFFICIAL_POLICIES, None):
        problems.append(Problem(
            "WALLET_POLICY_MISMATCH", Severity.CRITICAL,
            f"official wallet policy {wallet.risk_policy_version!r}, expected one of {OFFICIAL_POLICIES}"))
    elif (snapshot_fields.get("risk_policy_version") is not None and wallet.risk_policy_version is not None
          and wallet.risk_policy_version != snapshot_fields.get("risk_policy_version")):
        problems.append(Problem(
            "WALLET_POLICY_MISMATCH", Severity.CRITICAL,
            f"official wallet policy {wallet.risk_policy_version!r} differs from the run's "
            f"{snapshot_fields.get('risk_policy_version')!r}"))
    if wallet.initial_equity_usd != OPENING_EQUITY_USD:
        problems.append(Problem(
            "WRONG_OPENING_CAPITAL", Severity.CRITICAL,
            f"official wallet opened at {wallet.initial_equity_usd}, expected {OPENING_EQUITY_USD}"))
    if wallet.equity_usd is not None and wallet.equity_usd < 0:
        problems.append(Problem("IMPOSSIBLE_EQUITY", Severity.CRITICAL,
                                f"official equity is negative: {wallet.equity_usd}"))
    if wallet.equity_usd is None:
        problems.append(Problem(
            "EQUITY_UNPRICED", Severity.WARNING,
            wallet.equity_null_reason or "the bot did not mark its equity"))
    if wallet.halt_latches:
        problems.append(Problem("RISK_HALT_LATCHED", Severity.INFO,
                                "risk halt latched: " + ", ".join(wallet.halt_latches)))
    return problems


def _expect(raw: Any, bot_id: str) -> dict:
    if not isinstance(raw, dict):
        raise SnapshotRejected("status document is not a JSON object")
    return raw


def _version(raw: dict, *paths: tuple[str, ...]) -> int:
    for path in paths:
        node: Any = raw
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if node is not None:
            if node != SCHEMA_VERSION:
                raise SnapshotRejected(f"schema_version {node!r} is not supported (expected {SCHEMA_VERSION})")
            return node
    raise SnapshotRejected("no schema_version")


def _check_bot(found: Any, expected: str) -> None:
    if found != expected:
        raise SnapshotRejected(f"bot_id {found!r} does not match the registered bot {expected!r}")


def _outcomes(win_rate: Any, profit_factor: Any, net_r: Any, closed: Any,
              wins: Any = None, losses: Any = None) -> Outcomes:
    return Outcomes(
        ideas_closed=count(closed) if closed is not None else 0,
        wins=None if wins is None else count(wins),
        losses=None if losses is None else count(losses),
        win_rate=money(win_rate),
        profit_factor=money(profit_factor),
        net_realized_r=money(net_r),
    )


# ---------- copier_v1 ----------

def _copier_wallet(w: dict | None, results: dict | None, official: bool) -> Wallet | None:
    if not isinstance(w, dict):
        return None
    results = results or {}
    latch = w.get("halt_latch")
    return Wallet(
        book=str(w.get("book") or ("MAIN" if official else "REF")),
        official=bool(w.get("official", official)),
        risk_policy_version=text(w.get("risk_policy_version")),
        initial_equity_usd=money(w.get("initial_equity_usd")),
        equity_usd=money(w.get("equity_usd")),
        equity_null_reason=text(w.get("equity_null_reason")) if w.get("equity_usd") is None else None,
        balance_usd=money(w.get("balance_usd")),
        realized_pnl_net_usd=money(w.get("realized_pnl_net_usd")),
        unrealized_pnl_net_usd=money(w.get("unrealized_pnl_net_usd")),
        fees_usd=money(w.get("fees_usd")),
        swap_usd=money(w.get("swap_usd")),
        peak_equity_usd=money(w.get("peak_equity_usd")),
        equity_drawdown=money(w.get("equity_drawdown")),
        open_risk_usd=None,
        open_positions=count(results.get("open")),
        pending_orders=0,
        day_open_equity_usd=None,
        week_open_equity_usd=None,
        halt_latches=(str(latch),) if latch else (),
        outcomes=_outcomes(results.get("win_rate"), results.get("profit_factor"),
                           results.get("net_realized_r"), results.get("closed")),
    )


def adapt_copier(raw: Any, bot_id: str = "gold_copier") -> BotSnapshot:
    raw = _expect(raw, bot_id)
    version = _version(raw, ("schema_version",))
    _check_bot(raw.get("bot_id"), bot_id)
    health = raw.get("health") or {}
    official_results = (raw.get("results") or {}).get("official")
    wallet = _copier_wallet(raw.get("wallet"), official_results, True)
    exposure = raw.get("exposure") or {}
    if wallet is not None:
        wallet = _replace(wallet, open_positions=count(exposure.get("positions")),
                          pending_orders=count(exposure.get("pending_orders")))
    reference = raw.get("reference") or {}
    rejections: dict[str, int] = {}
    for row in raw.get("rejections") or []:
        if isinstance(row, dict) and row.get("book") in ("MAIN", None):
            rejections[str(row.get("reason_code"))] = rejections.get(str(row.get("reason_code")), 0) + count(row.get("n"))

    fields = dict(
        mode=text(raw.get("mode")), execution_kind=text(raw.get("execution_kind")),
        risk_policy_version=text(raw.get("risk_policy_version")),
    )
    return BotSnapshot(
        adapter="copier_v1", bot_id=bot_id, experiment_id=text(raw.get("experiment_id")),
        schema_version=version, market_data_kind=text(raw.get("market_data_kind")),
        qualification_status=text(raw.get("qualification_status")),
        run_segment_id=text(raw.get("run_segment_id")), commit=text(raw.get("commit")),
        code_hash=text(raw.get("code_hash")), config_hash=text(raw.get("config_hash")),
        strategy_hash=text(raw.get("strategy_hash")), policy_hash=text(raw.get("policy_hash")),
        source_time_utc=when(raw.get("generated_utc")),
        last_successful_cycle_utc=when(health.get("last_successful_cycle_utc")),
        process_state=text(health.get("process_state")),
        block_reason=text(health.get("block_reason")), warmup_state=text(health.get("warmup_state")),
        restart_count=health.get("restart_count") if isinstance(health.get("restart_count"), int) else None,
        feeds=(Feed("mt5", feed_state(health.get("feed_state")), when(health.get("last_quote_utc")),
                    _float(health.get("quote_age_s"))),),
        wallet=wallet,
        reference=_copier_wallet(reference.get("wallet"), reference.get("results"), False),
        rejections=rejections,
        problems=tuple(_common_problems(fields, wallet)),
        **fields,
    )


# ---------- goldbot_v1 ----------

def _goldbot_wallet(w: dict) -> Wallet:
    outcomes = w.get("outcomes") or {}
    latches = w.get("latches") or {}
    return Wallet(
        book=str(w.get("book_id")),
        official=bool(w.get("official")) and bool(w.get("counts_toward_three_bot_total", True)),
        risk_policy_version=text(w.get("risk_policy_version")),
        initial_equity_usd=money(w.get("initial_equity_usd")),
        equity_usd=money(w.get("equity_usd")),
        equity_null_reason=None if w.get("equity_usd") is not None else "equity not reported",
        balance_usd=money(w.get("balance_usd")),
        realized_pnl_net_usd=money(w.get("realized_pnl_net_usd")),
        unrealized_pnl_net_usd=money(w.get("unrealized_pnl_net_usd")),
        fees_usd=money(w.get("fees_commission_usd")),
        swap_usd=money(w.get("swap_usd")),
        peak_equity_usd=money(w.get("peak_equity_usd")),
        equity_drawdown=money(w.get("equity_drawdown")),
        open_risk_usd=money(w.get("open_risk_usd")),
        open_positions=count(w.get("open_positions")),
        pending_orders=count(w.get("pending_orders")),
        day_open_equity_usd=money(w.get("day_open_equity_usd")),
        week_open_equity_usd=money(w.get("week_open_equity_usd")),
        halt_latches=tuple(sorted(str(k) for k, v in latches.items() if v)) if isinstance(latches, dict) else (),
        outcomes=_outcomes(outcomes.get("win_rate"), outcomes.get("profit_factor"),
                           outcomes.get("net_realized_r"), outcomes.get("trade_ideas_closed"),
                           outcomes.get("wins"), outcomes.get("losses")),
    )


def adapt_goldbot(raw: Any, bot_id: str = "gold_bot") -> BotSnapshot:
    raw = _expect(raw, bot_id)
    version = _version(raw, ("schema_version",))
    identity = raw.get("identity") or {}
    if not identity:
        raise SnapshotRejected("gold bot snapshot has no identity block")
    _check_bot(identity.get("bot_id"), bot_id)
    health = raw.get("health") or {}
    wallets = [_goldbot_wallet(w) for w in raw.get("wallets") or [] if isinstance(w, dict)]
    official = [w for w in wallets if w.official]
    references = [w for w in wallets if not w.official]
    wallet = official[0] if official else None

    feeds = tuple(
        Feed(name, feed_state(f.get("feed_state")), when(f.get("last_quote_utc")), _float(f.get("quote_age_s")))
        for name, f in (health.get("feeds") or {}).items() if isinstance(f, dict)
    )
    rejections: dict[str, int] = {}
    for reason, n in ((raw.get("decision_counts") or {}).get("ADAPTIVE") or {}).items():
        rejections[str(reason)] = count(n)

    fields = dict(
        mode=text(identity.get("mode")), execution_kind=text(identity.get("execution_kind")),
        risk_policy_version=text(identity.get("risk_policy_version")),
    )
    problems = _common_problems(fields, wallet)
    if len(official) > 1:
        problems.append(Problem("DUPLICATE_OFFICIAL_WALLET", Severity.CRITICAL,
                                f"{len(official)} wallets claim to be the official book"))
    if fields["risk_policy_version"] is None and wallet is not None:
        problems.append(Problem("POLICY_UNSTATED", Severity.WARNING,
                                "identity.risk_policy_version is empty; only the wallet states its policy"))
    return BotSnapshot(
        adapter="goldbot_v1", bot_id=bot_id, experiment_id=text(identity.get("experiment_id")),
        schema_version=version, market_data_kind=text(identity.get("market_data_kind")),
        qualification_status=text(identity.get("qualification_status")),
        run_segment_id=text(identity.get("run_segment_id")), commit=text(identity.get("commit")),
        code_hash=None, config_hash=text(identity.get("config_hash")),
        strategy_hash=text(identity.get("strategy_hash")), policy_hash=text(identity.get("risk_policy_hash")),
        source_time_utc=when(health.get("heartbeat_utc")),
        last_successful_cycle_utc=when(health.get("last_successful_cycle_utc")),
        process_state=text(health.get("process_state")), block_reason=text(health.get("block_reason")),
        warmup_state=text(health.get("warmup_state")),
        restart_count=health.get("restart_count") if isinstance(health.get("restart_count"), int) else None,
        feeds=feeds, wallet=wallet, reference=references[0] if references else None,
        rejections=rejections, problems=tuple(problems), **fields,
    )


# ---------- edge_v1 ----------

def _edge_wallet(w: dict | None, official: bool, policy: str | None = None) -> Wallet | None:
    if not isinstance(w, dict):
        return None
    latches = tuple(name for name in ("day_latched", "week_latched", "drawdown_latched") if w.get(name))
    position = w.get("position")
    equity = w.get("equity_usd", w.get("equity"))
    return Wallet(
        # Edge names its books by policy; the official one is whatever the run's manifest declares
        book=(policy or OFFICIAL_POLICY) if official else REFERENCE_POLICY,
        official=official,
        risk_policy_version=(policy or OFFICIAL_POLICY) if official else REFERENCE_POLICY,
        initial_equity_usd=money(w.get("initial_equity_usd")),
        equity_usd=money(equity),
        equity_null_reason=None if equity is not None else "equity not reported",
        balance_usd=money(w.get("cash_usd", w.get("cash"))),
        realized_pnl_net_usd=money(w.get("realized_pnl_net_usd", w.get("realized"))),
        unrealized_pnl_net_usd=money(w.get("unrealized_pnl_net_usd")),
        fees_usd=money(w.get("fees_usd", w.get("fees"))),
        swap_usd=None,
        peak_equity_usd=money(w.get("peak_equity_usd", w.get("peak"))),
        equity_drawdown=money(w.get("equity_drawdown")),
        open_risk_usd=money(w.get("open_and_reserved_risk_usd")),
        open_positions=0 if position is None else (len(position) if isinstance(position, list) else 1),
        pending_orders=count(w.get("pending_orders")),
        day_open_equity_usd=money(w.get("day_open")),
        week_open_equity_usd=money(w.get("week_open")),
        halt_latches=latches,
        outcomes=_outcomes(w.get("win_rate"), w.get("profit_factor"), None, None),
    )


def adapt_edge(raw: Any, bot_id: str = "multi_market_edge") -> BotSnapshot:
    raw = _expect(raw, bot_id)
    version = _version(raw, ("schema_version",))
    _check_bot(raw.get("bot_id"), bot_id)
    health = raw.get("health") or {}
    wallet = _edge_wallet(raw.get("wallet"), True, text(raw.get("risk_policy_version")))
    feeds = tuple(
        Feed(name, feed_state(f.get("state")), when(f.get("last_quote_utc")), _float(f.get("quote_age_seconds")))
        for name, f in (health.get("feed_state") or {}).items() if isinstance(f, dict)
    )
    warmup = health.get("warmup") or {}
    statuses = sorted({str(c.get("status")) for c in warmup.values() if isinstance(c, dict)})
    for market in ("BTCUSDT", "ETHUSDT"):
        cell = warmup.get(f"{market}:25") or {}
        count = cell.get("consecutive_hours") if isinstance(cell, dict) else None
        if type(count) is int and 0 <= count <= 25:
            statuses.append(f"{market} {count}/25h")
    fields = dict(
        mode=text(raw.get("mode")), execution_kind=text(raw.get("execution_kind")),
        risk_policy_version=text(raw.get("risk_policy_version")),
    )
    problems = _common_problems(fields, wallet)
    if raw.get("last_error"):
        problems.append(Problem("BOT_REPORTED_ERROR", Severity.WARNING, str(raw["last_error"])[:300]))
    block = "; ".join(
        f"{k}={health[k]}" for k in ("crypto_paper_status", "fx_paper_status") if health.get(k)
    ) or None
    return BotSnapshot(
        adapter="edge_v1", bot_id=bot_id, experiment_id=text(raw.get("experiment_id")),
        schema_version=version, market_data_kind=text(raw.get("market_data_kind")),
        qualification_status=text(raw.get("qualification_status")),
        run_segment_id=text(raw.get("run_segment_id")), commit=text(raw.get("commit")),
        code_hash=text(raw.get("code_hash")), config_hash=text(raw.get("config_hash")),
        strategy_hash=text(raw.get("strategy_hash")), policy_hash=None,
        source_time_utc=when(raw.get("heartbeat_utc")),
        last_successful_cycle_utc=when(health.get("last_successful_cycle_utc")),
        process_state=text(raw.get("process_state")), block_reason=block,
        warmup_state=",".join(statuses) if statuses else None,
        restart_count=raw.get("restart_count") if isinstance(raw.get("restart_count"), int) else None,
        feeds=feeds, wallet=wallet, reference=_edge_wallet(raw.get("fixed_risk_reference"), False),
        rejections={}, problems=tuple(problems), capture_only=raw.get("capture_only") is True, **fields,
    )


# ---------- helpers and the table ----------

def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _replace(wallet: Wallet, **changes: Any) -> Wallet:
    from dataclasses import replace

    return replace(wallet, **changes)


ADAPTERS: dict[str, Callable[[Any, str], BotSnapshot]] = {
    "copier_v1": adapt_copier,
    "goldbot_v1": adapt_goldbot,
    "edge_v1": adapt_edge,
}


def adapt(adapter: str, raw: Any, bot_id: str) -> BotSnapshot:
    try:
        function = ADAPTERS[adapter]
    except KeyError:
        raise SnapshotRejected(f"no adapter named {adapter!r}") from None
    return function(raw, bot_id)
