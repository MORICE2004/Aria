"""Tests for the three bot adapters, against the files the bots actually wrote.

The fixtures in tests/fixtures/trading are copies of real exports from the
three repositories on 22 November 2026 - the copier's documented example, the
gold bot's example and a real Edge supervisor run - not shapes written for
these tests. Each format differs, and the point is to prove each one is read
exactly, and that what is wrong in a snapshot is reported rather than fixed.
"""

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from src.trading.adapters import SnapshotRejected, adapt, money
from src.trading.contract import Severity

FIXTURES = Path(__file__).parent / "fixtures" / "trading"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def codes(snapshot) -> set[str]:
    return {p.code for p in snapshot.problems}


# ---------- each real format reads correctly ----------

def test_the_copier_format() -> None:
    snap = adapt("copier_v1", load("copier_status.json"), "gold_copier")

    assert snap.bot_id == "gold_copier"
    assert snap.mode == "PAPER" and snap.execution_kind == "SIMULATED"
    assert snap.wallet.official is True
    assert snap.wallet.initial_equity_usd == Decimal("100")
    # The copier could not mark this wallet, and said why. Unknown stays unknown.
    assert snap.wallet.equity_usd is None
    assert "unpriced" in snap.wallet.equity_null_reason
    assert snap.reference.official is False
    assert snap.process_state == "STOPPED"
    assert snap.feeds[0].state == "NO_QUOTE"
    assert snap.wallet.outcomes.win_rate is None  # "N/A", not zero


def test_the_gold_bot_format() -> None:
    snap = adapt("goldbot_v1", load("goldbot_status.json"), "gold_bot")

    assert snap.wallet.book == "ADAPTIVE"
    assert snap.wallet.equity_usd == Decimal("100.000000")
    assert snap.reference.book == "REFERENCE"
    assert snap.reference.official is False
    assert snap.rejections == {"CAPITAL_INSUFFICIENT": 400}
    assert snap.source_time_utc is not None  # from health.heartbeat_utc
    assert snap.warmup_state == "WARMING"


def test_the_edge_format() -> None:
    snap = adapt("edge_v1", load("edge_status.json"), "multi_market_edge")

    assert snap.wallet.official is True
    assert snap.wallet.equity_usd == Decimal("100")
    assert snap.reference.risk_policy_version == "FIXED_0_5_REFERENCE"
    assert snap.reference.official is False
    assert {f.name for f in snap.feeds} >= {"binance:BTCUSDT", "coinbase:USDTUSD"}
    assert all(f.state == "CONNECTED" for f in snap.feeds)  # Edge writes "OK"
    assert "BLOCKED_WINDOW_TOO_SHORT" in snap.warmup_state
    assert "fx_paper_status=BLOCKED_PAPER_SPEC" in snap.block_reason


def test_capture_only_edge_is_excluded_from_scored_wallets() -> None:
    raw = load("edge_status.json")
    raw.update(experiment_id="next-collector-run", capture_only=True)
    raw["health"]["warmup"]["ETHUSDT:25"] = {
        "consecutive_hours": 3, "status": "BLOCKED_WARMUP"
    }
    snap = adapt("edge_v1", raw, "multi_market_edge")
    assert snap.is_fixture
    assert "ETHUSDT 3/25h" in snap.warmup_state


@pytest.mark.parametrize("adapter,name,bot", [
    ("goldbot_v1", "goldbot_status.json", "gold_bot"),
    ("copier_v1", "copier_status.json", "gold_copier"),
    ("edge_v1", "edge_status.json", "multi_market_edge"),
])
def test_practice_runs_never_reach_the_scored_total(adapter, name, bot) -> None:
    raw = load(name)
    raw["experiment_id"] = "PRACTICE-20261124"
    if isinstance(raw.get("identity"), dict):
        raw["identity"]["experiment_id"] = "PRACTICE-20261124"
    assert adapt(adapter, raw, bot).is_fixture


def test_no_adapter_reads_another_bots_format() -> None:
    """The failure a single tolerant parser invites."""
    with pytest.raises(SnapshotRejected):
        adapt("copier_v1", load("goldbot_status.json"), "gold_copier")
    with pytest.raises(SnapshotRejected):
        adapt("goldbot_v1", load("copier_status.json"), "gold_bot")
    with pytest.raises(SnapshotRejected):
        adapt("edge_v1", load("copier_status.json"), "multi_market_edge")


# ---------- fixtures are recognised as fixtures ----------

@pytest.mark.parametrize(
    ("adapter", "name", "bot"),
    [("copier_v1", "copier_status.json", "gold_copier"), ("goldbot_v1", "goldbot_status.json", "gold_bot")],
)
def test_example_and_commissioning_data_is_marked_as_fixture(adapter, name, bot) -> None:
    assert adapt(adapter, load(name), bot).is_fixture


def test_a_real_run_is_not_marked_as_fixture() -> None:
    raw = load("edge_status.json")
    raw["experiment_id"] = "paper100-20261123"
    assert not adapt("edge_v1", raw, "multi_market_edge").is_fixture


# ---------- what is refused outright ----------

def test_an_unknown_schema_version_is_refused() -> None:
    raw = load("edge_status.json")
    raw["schema_version"] = 2
    with pytest.raises(SnapshotRejected, match="schema_version"):
        adapt("edge_v1", raw, "multi_market_edge")


def test_a_snapshot_for_another_bot_is_refused() -> None:
    raw = load("edge_status.json")
    raw["bot_id"] = "gold_bot"
    with pytest.raises(SnapshotRejected, match="does not match"):
        adapt("edge_v1", raw, "multi_market_edge")


@pytest.mark.parametrize("value", ["abc", "Infinity", "NaN", True])
def test_unreadable_money_is_refused_rather_than_dropped(value) -> None:
    with pytest.raises(SnapshotRejected):
        money(value)


def test_a_naive_timestamp_is_refused_rather_than_guessed() -> None:
    raw = load("edge_status.json")
    raw["heartbeat_utc"] = "2026-11-22T15:28:36"
    with pytest.raises(SnapshotRejected, match="time zone"):
        adapt("edge_v1", raw, "multi_market_edge")


# ---------- what is kept and reported, not repaired ----------

def test_a_non_paper_mode_is_recorded_as_claimed_and_flagged_critical() -> None:
    raw = load("copier_status.json")
    raw["mode"] = "LIVE"
    snap = adapt("copier_v1", raw, "gold_copier")

    assert snap.mode == "LIVE"  # the claim survives as evidence
    assert "NON_PAPER_MODE" in {p.code for p in snap.critical}


def test_wrong_opening_capital_is_critical() -> None:
    raw = load("goldbot_status.json")
    raw["wallets"][0]["initial_equity_usd"] = "1000.000000"
    snap = adapt("goldbot_v1", raw, "gold_bot")
    assert "WRONG_OPENING_CAPITAL" in {p.code for p in snap.critical}


def test_two_official_wallets_are_critical() -> None:
    raw = load("goldbot_status.json")
    duplicate = copy.deepcopy(raw["wallets"][0])
    duplicate["book_id"] = "ADAPTIVE_2"
    raw["wallets"].append(duplicate)
    assert "DUPLICATE_OFFICIAL_WALLET" in codes(adapt("goldbot_v1", raw, "gold_bot"))


def test_a_reference_book_is_never_taken_for_the_official_wallet() -> None:
    raw = load("goldbot_status.json")
    raw["wallets"] = [w for w in raw["wallets"] if not w["official"]]
    snap = adapt("goldbot_v1", raw, "gold_bot")

    assert snap.wallet is None
    assert "NO_OFFICIAL_WALLET" in codes(snap)


def test_a_policy_mismatch_is_critical() -> None:
    raw = load("edge_status.json")
    raw["risk_policy_version"] = "PAPER_AGGRESSIVE_V9"
    assert "POLICY_MISMATCH" in {p.code for p in adapt("edge_v1", raw, "multi_market_edge").critical}


def test_an_unpriced_wallet_is_a_warning_not_a_crash() -> None:
    snap = adapt("copier_v1", load("copier_status.json"), "gold_copier")
    unpriced = [p for p in snap.problems if p.code == "EQUITY_UNPRICED"]
    assert unpriced and unpriced[0].severity is Severity.WARNING


def test_a_latched_halt_is_reported() -> None:
    raw = load("edge_status.json")
    raw["wallet"]["drawdown_latched"] = True
    snap = adapt("edge_v1", raw, "multi_market_edge")
    assert snap.wallet.halt_latches == ("drawdown_latched",)
    assert "RISK_HALT_LATCHED" in codes(snap)


def test_money_keeps_full_precision() -> None:
    raw = load("goldbot_status.json")
    raw["wallets"][0]["equity_usd"] = "100.123456"
    snap = adapt("goldbot_v1", raw, "gold_bot")
    assert snap.wallet.equity_usd == Decimal("100.123456")
    assert snap.to_json()["wallet"]["equity_usd"] == "100.123456"


@pytest.mark.parametrize("adapter,name,bot", [
    ("goldbot_v1", "goldbot_status.json", "gold_bot"),
    ("copier_v1", "copier_status.json", "gold_copier"),
    ("edge_v1", "edge_status.json", "multi_market_edge"),
])
def test_the_owners_fixed_5_percent_policy_is_accepted(adapter, name, bot, policy="PAPER_FIXED_5_OWNER") -> None:
    raw = load(name)
    if isinstance(raw.get("identity"), dict) and "risk_policy_version" in raw["identity"]:
        raw["identity"]["risk_policy_version"] = policy
    else:
        raw["risk_policy_version"] = policy
    for w in raw.get("wallets") or []:
        if w.get("official"):
            w["risk_policy_version"] = policy
    if isinstance(raw.get("wallet"), dict) and "risk_policy_version" in raw["wallet"]:
        raw["wallet"]["risk_policy_version"] = policy
    snap = adapt(adapter, raw, bot)
    assert not {"POLICY_MISMATCH", "WALLET_POLICY_MISMATCH"} & codes(snap)
    assert snap.wallet.risk_policy_version == policy


def test_a_wallet_whose_policy_differs_from_its_run_is_critical() -> None:
    raw = load("copier_status.json")
    raw["risk_policy_version"] = "PAPER_FIXED_5_OWNER"     # the run says 5%, the wallet still says adaptive
    assert "WALLET_POLICY_MISMATCH" in {p.code for p in adapt("copier_v1", raw, "gold_copier").critical}


@pytest.mark.parametrize("adapter,name,bot", [
    ("goldbot_v1", "goldbot_status.json", "gold_bot"),
    ("copier_v1", "copier_status.json", "gold_copier"),
])
def test_the_exploratory_minimum_lot_policy_is_accepted(adapter, name, bot) -> None:
    test_the_owners_fixed_5_percent_policy_is_accepted(adapter, name, bot, policy="PAPER_MINLOT_OWNER")


def test_the_owners_ten_percent_edge_policy_is_accepted() -> None:
    test_the_owners_fixed_5_percent_policy_is_accepted("edge_v1", "edge_status.json", "multi_market_edge",
                                                       policy="PAPER_FIXED_10_OWNER")
