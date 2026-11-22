"""Tests for reading, judging, storing and totalling the three bots' state.

Built on the real exports in tests/fixtures/trading, rewritten into the
situation each test needs - a fresh run, a stale one, a missing wallet - so the
assertions are about ARIA's verdicts, not about invented formats.

The directive's acceptance items covered here: the USD 300 opening total,
reference books excluded, missing and stale wallets making an incomplete total
instead of a zero, zero trades reading as N/A, no fixture reaching a live
total, cursor-free history that survives a restart, and unauthorised access.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.trading import registry as registry_module
from src.trading.ingest import Status, assess
from src.trading.performance import combined
from src.trading.registry import BotEntry, parse

FIXTURES = Path(__file__).parent / "fixtures" / "trading"
NOW = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)
EXPERIMENT = {"gold_copier": "COPIER-W48", "gold_bot": "GOLDBOT-PAPER100-2026W48", "multi_market_edge": "paper100-20261123"}


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def live_copier(equity="101.50", age_s=10, **health) -> dict:
    raw = _fixture("copier_status.json")
    raw["experiment_id"] = EXPERIMENT["gold_copier"]
    raw["generated_utc"] = (NOW - timedelta(seconds=age_s)).isoformat()
    raw["health"].update({"process_state": "RUNNING", "feed_state": "FRESH", "block_reason": None, **health})
    raw["wallet"].update({"equity_usd": equity, "equity_null_reason": None})
    return raw


def live_goldbot(equity="98.25", age_s=10) -> dict:
    raw = _fixture("goldbot_status.json")
    raw["identity"]["experiment_id"] = EXPERIMENT["gold_bot"]
    raw["identity"]["market_data_kind"] = "REAL_MT5"
    raw["identity"]["risk_policy_version"] = "PAPER_ADAPTIVE_V2"
    raw["health"]["heartbeat_utc"] = (NOW - timedelta(seconds=age_s)).isoformat()
    raw["wallets"][0]["equity_usd"] = equity
    # The reference book doing much better must not leak into the total.
    raw["wallets"][1]["equity_usd"] = "250.000000"
    return raw


def live_edge(equity="100.40", age_s=10, state="RUNNING") -> dict:
    raw = _fixture("edge_status.json")
    raw["experiment_id"] = EXPERIMENT["multi_market_edge"]
    raw["heartbeat_utc"] = (NOW - timedelta(seconds=age_s)).isoformat()
    raw["process_state"] = state
    raw["wallet"]["equity_usd"] = equity
    return raw


@pytest.fixture
def bots(tmp_path, monkeypatch):
    """A temporary registry with a status file per bot, written on demand."""
    paths = {b: tmp_path / f"{b}.json" for b in EXPERIMENT}
    adapters = {"gold_copier": "copier_v1", "gold_bot": "goldbot_v1", "multi_market_edge": "edge_v1"}
    registry_file = tmp_path / "trading.registry.local.json"
    registry_file.write_text(json.dumps({"bots": [
        {"bot_id": b, "adapter": adapters[b], "experiment_id": EXPERIMENT[b], "status_path": str(paths[b])}
        for b in EXPERIMENT
    ]}), encoding="utf-8")
    monkeypatch.setattr(registry_module, "DEFAULT_PATH", registry_file)

    def write(bot_id: str, document: dict) -> None:
        paths[bot_id].write_text(json.dumps(document), encoding="utf-8")

    write.paths = paths
    return write


def readings(now=NOW):
    reg = registry_module.load()
    return {b: assess(e, now) for b, e in reg.bots.items()}


# ---------- the combined total ----------

def test_three_live_wallets_make_a_combined_total_against_300(bots) -> None:
    bots("gold_copier", live_copier("101.50"))
    bots("gold_bot", live_goldbot("98.25"))
    bots("multi_market_edge", live_edge("100.40"))

    total = combined(readings(), tuple(EXPERIMENT))

    assert total.complete
    assert total.opening_equity_usd == Decimal("300")
    assert total.equity_usd == Decimal("300.15")
    assert total.return_usd == Decimal("0.15")
    # 0.15 / 300, not the sum of three percentages (1.5 - 1.75 + 0.4 = 0.15%
    # would coincide here only by accident of equal openings).
    assert total.return_pct == Decimal("0.05")


def test_reference_books_are_never_part_of_the_total(bots) -> None:
    bots("gold_copier", live_copier("100"))
    bots("gold_bot", live_goldbot("100"))  # its reference book says 250
    bots("multi_market_edge", live_edge("100"))

    assert combined(readings(), tuple(EXPERIMENT)).equity_usd == Decimal("300")


def test_a_missing_wallet_makes_the_total_incomplete_not_zero(bots) -> None:
    bots("gold_copier", live_copier("101.50"))
    bots("gold_bot", live_goldbot("98.25"))
    # Edge never wrote a file.

    total = combined(readings(), tuple(EXPERIMENT))

    assert not total.complete
    assert total.equity_usd is None and total.return_pct is None
    assert "NO_DATA" in total.missing["multi_market_edge"]
    # The known part is shown as partial, against its own opening.
    assert total.partial_equity_usd == Decimal("199.75")
    assert total.partial_opening_usd == Decimal("200")


def test_a_stale_wallet_is_not_counted_with_its_old_value(bots) -> None:
    bots("gold_copier", live_copier("150.00", age_s=900))  # 15 minutes old
    bots("gold_bot", live_goldbot())
    bots("multi_market_edge", live_edge())

    status = readings()
    assert status["gold_copier"].status is Status.STALE
    total = combined(status, tuple(EXPERIMENT))
    assert not total.complete and "gold_copier" in total.missing


def test_an_unpriced_wallet_is_named_with_the_bots_own_reason(bots) -> None:
    raw = live_copier()
    raw["wallet"].update({"equity_usd": None, "equity_null_reason": "unpriced position(s)"})
    bots("gold_copier", raw)
    bots("gold_bot", live_goldbot())
    bots("multi_market_edge", live_edge())

    total = combined(readings(), tuple(EXPERIMENT))
    assert "equity unpriced: unpriced position(s)" == total.missing["gold_copier"]


def test_a_wallet_with_a_critical_problem_is_not_counted(bots) -> None:
    raw = live_copier("500")
    raw["mode"] = "LIVE"
    bots("gold_copier", raw)
    bots("gold_bot", live_goldbot())
    bots("multi_market_edge", live_edge())

    total = combined(readings(), tuple(EXPERIMENT))
    assert "NON_PAPER_MODE" in total.missing["gold_copier"]


# ---------- verdicts ----------

def test_a_fixture_never_reaches_a_live_total(bots) -> None:
    bots("gold_copier", _fixture("copier_status.json"))  # COMMISSIONING-FIXTURE-001
    assert readings()["gold_copier"].status is Status.FIXTURE
    assert not readings()["gold_copier"].usable_for_totals


def test_the_wrong_experiment_is_reported_as_such(bots) -> None:
    raw = live_edge()
    raw["experiment_id"] = "paper100-some-other-week"
    bots("multi_market_edge", raw)
    assert readings()["multi_market_edge"].status is Status.WRONG_EXPERIMENT


def test_a_bot_clock_ahead_of_arias_is_not_trusted(bots) -> None:
    bots("multi_market_edge", live_edge(age_s=-120))
    assert readings()["multi_market_edge"].status is Status.CLOCK_SKEW


def test_a_stopped_flat_bot_still_counts_but_one_with_positions_does_not(bots) -> None:
    bots("multi_market_edge", live_edge(state="COMPLETED"))
    reading = readings()["multi_market_edge"]
    assert reading.status is Status.STOPPED and reading.usable_for_totals

    raw = live_edge(state="COMPLETED")
    raw["wallet"]["position"] = {"symbol": "BTCUSDT", "qty": "0.0001"}
    bots("multi_market_edge", raw)
    assert not readings()["multi_market_edge"].usable_for_totals


def test_unreadable_and_invalid_files_are_told_apart(bots) -> None:
    bots.paths["gold_bot"].write_text("{not json", encoding="utf-8")
    assert readings()["gold_bot"].status is Status.UNREADABLE

    raw = live_goldbot()
    raw["schema_version"] = 7
    bots("gold_bot", raw)
    assert readings()["gold_bot"].status is Status.INVALID


def test_an_oversized_file_is_refused(bots) -> None:
    bots.paths["gold_bot"].write_bytes(b"[" + b"0," * (3 * 1024 * 1024) + b"0]")
    assert readings()["gold_bot"].status is Status.UNREADABLE


def test_zero_trades_reads_as_not_applicable(bots) -> None:
    from src.trading.performance import wallet_result

    bots("gold_bot", live_goldbot())
    result = wallet_result(readings()["gold_bot"].snapshot.wallet)
    assert result.ideas_closed == 0
    assert result.win_rate is None and result.profit_factor is None
    assert result.execution_evidence is False


# ---------- registry validation ----------

def test_two_bots_pointed_at_one_file_are_refused(tmp_path) -> None:
    shared = str(tmp_path / "status.json")
    reg = parse({"bots": [
        {"bot_id": "gold_copier", "adapter": "copier_v1", "status_path": shared},
        {"bot_id": "gold_bot", "adapter": "goldbot_v1", "status_path": shared},
    ]})
    assert list(reg.bots) == ["gold_copier"]
    assert any("same file" in p for p in reg.problems)


@pytest.mark.parametrize("row,fragment", [
    ({"bot_id": "gold_trader_9000", "adapter": "copier_v1"}, "unknown bot_id"),
    ({"bot_id": "gold_bot", "adapter": "yaml_v9"}, "unknown adapter"),
    ({"bot_id": "gold_bot", "adapter": "goldbot_v1", "status_path": "relative/status.json"}, "absolute"),
    ({"bot_id": "gold_bot", "adapter": "goldbot_v1", "stale_after_s": 2}, "stale_after_s"),
])
def test_a_bad_registry_row_is_refused_and_reported(row, fragment) -> None:
    reg = parse({"bots": [row]})
    assert reg.bots == {} and any(fragment in p for p in reg.problems)


def test_no_registry_means_nothing_is_observed_and_it_says_so(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(registry_module, "DEFAULT_PATH", tmp_path / "absent.json")
    reg = registry_module.load()
    assert not reg.configured and reg.bots == {}


# ---------- storage survives a restart ----------

def test_readings_are_stored_only_when_something_changes(bots) -> None:
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from src.db import Base
    from src.models import TradingSnapshot
    from src.trading.store import poll_once

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)

        bots("gold_bot", live_goldbot("99.00"))
        async with maker() as s:
            await poll_once(s, NOW)
            await poll_once(s, NOW + timedelta(seconds=5))  # unchanged: no new row
        bots("gold_bot", live_goldbot("98.00"))
        async with maker() as s:
            await poll_once(s, NOW + timedelta(seconds=10))
            # Same bytes, but now judged stale: a change of verdict is recorded.
            await poll_once(s, NOW + timedelta(minutes=10))
            rows = (await s.execute(
                select(TradingSnapshot).where(TradingSnapshot.bot_id == "gold_bot").order_by(TradingSnapshot.observed_at)
            )).scalars().all()
        return [(r.status, r.equity_usd) for r in rows]

    history = asyncio.run(scenario())
    assert history == [
        ("LIVE", "99.00"),
        ("LIVE", "98.00"),
        ("STALE", "98.00"),
    ]


def test_stored_raw_documents_have_credential_like_keys_removed() -> None:
    from src.trading.store import redact

    doc = {"mt5": {"login": 123, "password": "x", "server": "Exness"}, "api_key": "k", "equity_usd": "100"}
    cleaned = redact(doc)
    assert cleaned["mt5"]["login"] == "<redacted>" and cleaned["mt5"]["password"] == "<redacted>"
    assert cleaned["api_key"] == "<redacted>"
    assert cleaned["mt5"]["server"] == "Exness" and cleaned["equity_usd"] == "100"


# ---------- the API ----------

def test_the_overview_needs_the_dashboard_login(client: TestClient, auth_enabled) -> None:
    token = client.headers.pop("Authorization")
    try:
        assert client.get("/trading/overview").status_code == 401
        assert client.get("/trading/bots/gold_bot/history").status_code == 401
    finally:
        client.headers["Authorization"] = token


def test_the_overview_reports_an_honest_incomplete_total(client: TestClient, bots) -> None:
    bots("gold_bot", live_goldbot("98.25", age_s=-1))  # written "now"
    data = client.get("/trading/overview").json()

    assert data["combined"]["opening_equity_usd"] == "300"
    assert data["combined"]["complete"] is False
    assert data["combined"]["equity_usd"] is None
    assert set(data["combined"]["missing"]) >= {"gold_copier", "multi_market_edge"}
    assert "PAPER / SIMULATED" in data["execution"]


def test_there_is_no_trading_control_endpoint(client: TestClient) -> None:
    """This stage observes. Nothing may start, stop, pause or trade."""
    from src.main import create_app

    paths = {route.path for route in create_app().routes if getattr(route, "path", "").startswith("/trading")}
    methods = {
        m for route in create_app().routes if getattr(route, "path", "").startswith("/trading")
        for m in getattr(route, "methods", set())
    }
    assert methods <= {"GET", "HEAD"}, f"unexpected trading write route among {paths}"


# ---------- "ARIA, how are all three bots doing?" ----------

def _ask(client: TestClient, text: str) -> str:
    conversation = client.post("/conversations").json()
    return client.post(f"/conversations/{conversation['id']}/messages", json={"content": text}).text


def test_the_bots_question_is_answered_from_the_status_files(client: TestClient, bots, monkeypatch) -> None:
    import src.trading.ingest as ingest_module

    real_now = NOW
    bots("gold_copier", live_copier("101.50"))
    bots("gold_bot", live_goldbot("98.25"))
    bots("multi_market_edge", live_edge("100.40"))
    # Judge freshness as of the fixtures' clock, not the test machine's.
    original_assess = ingest_module.assess
    monkeypatch.setattr("src.trading.ingest.assess", lambda entry, now: original_assess(entry, real_now))

    reply = _ask(client, "ARIA, how are all three bots doing?")

    assert "Echo:" not in reply  # answered by the supervisor, not the model
    assert "USD 101.50" in reply and "USD 98.25" in reply
    assert "Combined: USD 300.15 against USD 300 (+0.05%)" in reply
    assert "250" not in reply  # the gold bot's reference book is not reported as its wallet


def test_the_bots_question_says_not_connected_when_nothing_was_received(client: TestClient, bots) -> None:
    reply = _ask(client, "nipe hali ya bots")
    assert reply.count("haijaunganishwa / hakuna data") == 3
    assert "Jumla haijakamilika" in reply
    assert "USD 100" not in reply  # no invented opening wallet shown as live
