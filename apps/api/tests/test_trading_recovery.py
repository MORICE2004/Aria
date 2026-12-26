"""Tests for ARIA Trading Supervisor autonomous keep-alive & supervisor recovery.

Validates Morice's standing policy (§13 / Step 6):
1. Copier instance lock (gold_copier.lock) is NEVER deleted by ARIA; alerts if present.
2. Latches: detects 'latch yes', 'integrity stop', exit code 13, and per-experiment EMERGENCY_STOP file.
3. Durable rate limiting: counts from AuditEvent rows across restarts (max 3/hour).
4. Process check: does not restart if bot process is already alive.
5. Supervisor execution: triggers allowed command, logs AuditEvent, and queues WhatsApp notification.
"""

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import asyncio
import json
import subprocess
import time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy import select

from src.db import Base
from src.models import AuditEvent, AutonomyState, Contact, OutboundMessage
from src.trading.contract import Wallet, Outcomes
from src.trading.ingest import Reading, Status, assess
from src.trading import processes, recovery, registry
from src.trading.processes import ProcessState
from src.trading.recovery import attempt_auto_recovery, can_restart, is_bot_latched
from src.trading.registry import BotEntry, RecoveryPlan

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
_real_scan = processes._scan


async def _setup_session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    session = maker()
    owner = Contact(
        name="Morice (Owner)",
        handle="491747005782@s.whatsapp.net",
        channel="whatsapp",
        trust_level="high",
        autonomy_enabled=True,
        allowed_topics=["trading_report", "trading_alert", "trading_incident", "status_update"],
        relationship="self",
    )
    session.add(owner)
    await session.commit()
    return engine, session


def _make_reading(bot_id: str, status: Status, detail: str = "", latches: list[str] | None = None) -> Reading:
    wallet = Wallet(
        book="OFFICIAL",
        official=True,
        risk_policy_version="PAPER_ADAPTIVE_V2",
        initial_equity_usd=Decimal("100.00"),
        equity_usd=Decimal("100.00"),
        equity_null_reason=None,
        balance_usd=Decimal("100.00"),
        realized_pnl_net_usd=Decimal("0.00"),
        unrealized_pnl_net_usd=Decimal("0.00"),
        fees_usd=Decimal("0.00"),
        swap_usd=Decimal("0.00"),
        peak_equity_usd=Decimal("100.00"),
        equity_drawdown=Decimal("0.00"),
        open_risk_usd=Decimal("0.00"),
        open_positions=0,
        pending_orders=0,
        day_open_equity_usd=Decimal("100.00"),
        week_open_equity_usd=Decimal("100.00"),
        halt_latches=tuple(latches or []),
        outcomes=Outcomes(),
    )
    snap = type("Snap", (), {
        "critical": [],
        "wallet": wallet,
        "rejections": {},
        "block_reason": None,
        "feed_state": "FRESH",
        "source_time_utc": NOW,
        "experiment_id": "GOLDBOT-PAPER100-2026W48",
    })()
    return Reading(
        bot_id=bot_id,
        status=status,
        detail=detail or status.value,
        observed_at=NOW,
        snapshot=snap,
        file_modified_at=NOW,
    )


@pytest.fixture(autouse=True)
def _no_real_processes(monkeypatch):
    """No test may query this PC's processes or start one."""
    processes.reset()
    launched: list[tuple[str, ...]] = []
    monkeypatch.setattr(recovery, "_launch", lambda plan: launched.append(plan.command))
    monkeypatch.setattr(processes, "_scan", lambda: ["powershell -command query"])
    monkeypatch.setattr(recovery, "_started", time.monotonic() - recovery.STARTUP_GRACE_SECONDS)
    yield launched
    processes.reset()


def _entry(tmp_path, bot_id="gold_bot", *, plan=True, enabled=True, lock=None) -> BotEntry:
    run = tmp_path / "runs" / "RUN-NEW"
    (run / "exports").mkdir(parents=True, exist_ok=True)
    start = tmp_path / "Start Bot.cmd"
    start.write_text("@echo off")
    return BotEntry(
        bot_id=bot_id, adapter="goldbot_v1", experiment_id="RUN-NEW",
        status_path=run / "exports" / "status.json",
        recovery=RecoveryPlan(
            command=(str(start),), process_patterns=("Run-Bot.ps1 -Bot GoldBot",),
            enabled=enabled, lock_path=lock,
        ) if plan else None,
    )


def test_is_bot_latched_detects_latch_yes(tmp_path):
    latched, reason = is_bot_latched(
        _make_reading("gold_bot", Status.STOPPED, "Cycle finished: latch yes"), _entry(tmp_path))
    assert latched and "latch yes" in reason.lower()


def test_is_bot_latched_detects_integrity_stop(tmp_path):
    latched, reason = is_bot_latched(
        _make_reading("gold_bot", Status.STOPPED, "Process halted: integrity stop exit code 13"), _entry(tmp_path))
    assert latched and "integrity stop" in reason.lower()


def test_emergency_stop_is_found_in_the_run_being_watched(tmp_path):
    """The old path named a November experiment, so the current run's stop
    file was never seen."""
    entry = _entry(tmp_path)
    reading = _make_reading("gold_bot", Status.STOPPED, "Heartbeat missing")
    assert is_bot_latched(reading, entry) == (False, "")

    stop = tmp_path / "runs" / "RUN-NEW" / "supervisor" / "EMERGENCY_STOP"
    stop.parent.mkdir()
    stop.write_text("{}")
    latched, reason = is_bot_latched(reading, entry)
    assert latched and "EMERGENCY_STOP" in reason


@pytest.mark.asyncio
async def test_can_restart_counts_durably_from_audit_events():
    engine, session = await _setup_session()
    try:
        # Initial: 0 restarts
        allowed, count, _ = await can_restart(session, "gold_bot", NOW)
        assert allowed is True
        assert count == 0

        # Simulate 2 restarts in past 30 mins
        for i in range(2):
            session.add(
                AuditEvent(
                    action_request_id=f"recovery_gold_bot_{int(NOW.timestamp()) + i}",
                    event="auto_recovery_restart",
                    detail=f"Restart #{i+1}",
                    created_at=NOW - timedelta(minutes=20 - i * 5),
                )
            )
        await session.commit()

        # Should report 2 restarts, still allowed
        allowed, count, _ = await can_restart(session, "gold_bot", NOW)
        assert allowed is True
        assert count == 2

        # Add 3rd restart
        session.add(
            AuditEvent(
                action_request_id=f"recovery_gold_bot_{int(NOW.timestamp()) + 99}",
                event="auto_recovery_restart",
                detail="Restart #3",
                created_at=NOW - timedelta(minutes=5),
            )
        )
        await session.commit()

        # 3 restarts reached: 4th must be refused
        allowed, count, reason = await can_restart(session, "gold_bot", NOW)
        assert allowed is False
        assert count == 3
        assert "Rate limit exceeded" in reason

        # Old restart from 70 mins ago does not count
        session.add(
            AuditEvent(
                action_request_id=f"recovery_gold_bot_old",
                event="auto_recovery_restart",
                detail="Old restart",
                created_at=NOW - timedelta(minutes=70),
            )
        )
        await session.commit()
        # Still 3 in window
        _, count_after, _ = await can_restart(session, "gold_bot", NOW)
        assert count_after == 3
    finally:
        await session.close()
        await engine.dispose()


async def _attempt(entry, reading=None, now=NOW, session=None):
    engine = None
    if session is None:
        engine, session = await _setup_session()
    try:
        result = await attempt_auto_recovery(
            session, reading or _make_reading(entry.bot_id, Status.STALE, "Heartbeat missing"), entry, now)
        sent = (await session.execute(select(OutboundMessage))).scalars().all()
        audits = (await session.execute(
            select(AuditEvent).where(AuditEvent.event.like("auto_recovery%")))).scalars().all()
        return result, [m.body for m in sent], [a.event for a in audits]
    finally:
        if engine is not None:
            await session.close()
            await engine.dispose()


@pytest.mark.asyncio
async def test_a_dead_bot_is_started_with_its_registered_command(tmp_path, _no_real_processes):
    entry = _entry(tmp_path)
    (restarted, _), sent, audits = await _attempt(entry)
    assert restarted
    assert _no_real_processes == [entry.recovery.command]
    assert audits == ["auto_recovery_restart"]
    assert "AUTO-RECOVERY" in sent[0]


@pytest.mark.parametrize("kwargs, expected", [
    ({"plan": False}, "No recovery command"),
    ({"enabled": False}, "switched off"),
])
@pytest.mark.asyncio
async def test_a_bot_without_an_enabled_command_is_never_started(
    tmp_path, _no_real_processes, monkeypatch, kwargs, expected
):
    def no_scan():
        raise AssertionError("no process query is needed for a bot ARIA may not start")

    monkeypatch.setattr(processes, "_scan", no_scan)
    (restarted, reason), _, audits = await _attempt(_entry(tmp_path, **kwargs))
    assert not restarted and expected in reason
    assert _no_real_processes == [] and audits == []


@pytest.mark.asyncio
async def test_a_running_bot_is_not_started_again(tmp_path, _no_real_processes, monkeypatch):
    # The owner's window, exactly as Windows reports it: quotes and all.
    line = processes._normalise('"pwsh.exe" -NoExit -File "C:\\Bots\\Run-Bot.ps1" -Bot GoldBot')
    monkeypatch.setattr(processes, "_scan", lambda: [line])
    (restarted, reason), _, _ = await _attempt(_entry(tmp_path))
    assert not restarted and "still executing" in reason
    assert _no_real_processes == []


WINDOW = "pwsh -noexit -file c:\\bots\\run-bot.ps1 -bot goldbot"
SUPERVISOR = "python.exe -u main.py paper --local config/minlot.yaml supervise"


def _long_silent(bot_id="gold_bot"):
    old = _make_reading(bot_id, Status.STALE, "last heartbeat 1800s ago")
    old.snapshot.source_time_utc = NOW - timedelta(minutes=30)
    return old


def _with_bot_pattern(entry):
    return replace(entry, recovery=replace(entry.recovery, bot_patterns=("minlot.yaml supervise",)))


@pytest.mark.asyncio
async def test_a_bot_that_gave_up_in_an_open_window_is_reported_once(tmp_path, _no_real_processes, monkeypatch):
    """The start files keep their window open, so the window hid every real crash."""
    entry = _with_bot_pattern(_entry(tmp_path))
    monkeypatch.setattr(processes, "_scan", lambda: [WINDOW])
    engine, session = await _setup_session()
    try:
        (restarted, reason), sent, _ = await _attempt(entry, _long_silent(), session=session)
        assert not restarted and "window is still open" in reason
        _, sent, _ = await _attempt(entry, _long_silent(), NOW + timedelta(hours=3), session)
        assert len(sent) == 1 and "HAS STOPPED" in sent[0]
        assert _no_real_processes == []
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_window_gets_time_to_start_the_bot_again_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(processes, "_scan", lambda: [WINDOW])
    (restarted, _), sent, _ = await _attempt(_with_bot_pattern(_entry(tmp_path)))
    assert not restarted and sent == []


@pytest.mark.parametrize("line", [WINDOW + "\n" + SUPERVISOR, SUPERVISOR])
@pytest.mark.asyncio
async def test_a_running_supervisor_means_alive_with_or_without_its_window(
    tmp_path, _no_real_processes, monkeypatch, line
):
    monkeypatch.setattr(processes, "_scan", lambda: line.split("\n"))
    (restarted, reason), sent, _ = await _attempt(_with_bot_pattern(_entry(tmp_path)), _long_silent())
    assert not restarted and "still executing" in reason and sent == []
    assert _no_real_processes == []


@pytest.mark.parametrize("change", [{"emergency_stop": True}, {"paused": True}])
@pytest.mark.asyncio
async def test_a_stop_pressed_while_processes_are_listed_is_obeyed(tmp_path, _no_real_processes, monkeypatch, change):
    """Listing can take a minute. The stop used to be asked about only before it."""
    engine, session = await _setup_session()

    async def pressed_meanwhile(patterns, **kw):
        session.add(AutonomyState(id="singleton", **change))
        await session.commit()
        return ProcessState.DEAD

    monkeypatch.setattr(processes, "state_of", pressed_meanwhile)
    try:
        (restarted, reason), sent, audits = await _attempt(_entry(tmp_path), session=session)
        assert not restarted and "while ARIA was checking" in reason
        assert _no_real_processes == [] and audits == [] and sent == []
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_bot_he_closed_on_purpose_stays_closed(tmp_path, _no_real_processes):
    entry = _entry(tmp_path)
    engine, session = await _setup_session()
    try:
        await recovery.keep_stopped(session, "gold_bot", True)
        (restarted, reason), _, _ = await _attempt(entry, session=session)
        assert not restarted and "keep gold_bot stopped" in reason and _no_real_processes == []
        assert not await recovery.is_kept_stopped(session, "gold_copier")
        await recovery.keep_stopped(session, "gold_bot", False)
        assert (await _attempt(entry, session=session))[0][0]
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_nothing_is_restarted_just_after_aria_starts(tmp_path, _no_real_processes, monkeypatch):
    """At sign-in the owner's own starter opens the bots; two starters would race."""
    monkeypatch.setattr(recovery, "_started", time.monotonic())
    (restarted, reason), _, _ = await _attempt(_entry(tmp_path))
    assert not restarted and "only just started" in reason and _no_real_processes == []


@pytest.mark.asyncio
async def test_the_copier_lock_is_found_beside_the_run_being_watched(tmp_path, _no_real_processes):
    """No registry ever set lock_path, so the documented lock rule never ran."""
    status = tmp_path / "copier-run" / "exports" / "EXP" / "status.json"
    status.parent.mkdir(parents=True)
    entry = replace(_entry(tmp_path, "gold_copier"), status_path=status)
    lock = tmp_path / "copier-run" / "gold_copier.lock"
    lock.write_text("123")
    (restarted, reason), _, _ = await _attempt(entry)
    assert not restarted and "Lock file exists" in reason and lock.exists()


@pytest.mark.parametrize("adapter, name, bot, change", [
    ("edge_v1", "edge_status.json", "multi_market_edge", lambda raw: raw.update(process_state="SAFETY_STOP")),
    ("goldbot_v1", "goldbot_status.json", "gold_bot",
     lambda raw: raw["health"].update(process_state="STOPPED", block_reason="INTEGRITY: ledger mismatch")),
    ("copier_v1", "copier_status.json", "gold_copier",
     lambda raw: raw["wallet"].update(halt_latch="DRAWDOWN")),
])
def test_a_safety_stop_is_recognised_in_a_real_status_file(tmp_path, adapter, name, bot, change):
    """The older latch tests invent the detail text. These go through the real reader."""
    raw = json.loads((Path(__file__).parent / "fixtures" / "trading" / name).read_text(encoding="utf-8"))
    change(raw)
    status = tmp_path / "a" / "b" / "c" / "status.json"
    status.parent.mkdir(parents=True)
    status.write_text(json.dumps(raw), encoding="utf-8")
    entry = BotEntry(bot_id=bot, adapter=adapter, experiment_id=None, status_path=status)
    reading = assess(entry, datetime.now(timezone.utc))
    assert reading.snapshot is not None
    assert is_bot_latched(reading, entry)[0]


@pytest.mark.asyncio
async def test_not_knowing_is_not_the_same_as_dead(tmp_path, _no_real_processes, monkeypatch):
    monkeypatch.setattr(processes, "_scan", lambda: None)
    (restarted, reason), sent, _ = await _attempt(_entry(tmp_path))
    assert not restarted and "Could not tell" in reason
    assert _no_real_processes == [] and "CANNOT CHECK" in sent[0]


@pytest.mark.asyncio
async def test_a_lock_file_blocks_the_restart_and_is_left_alone(tmp_path, _no_real_processes):
    lock = tmp_path / "gold_copier.lock"
    lock.write_text("123")
    (restarted, reason), sent, _ = await _attempt(_entry(tmp_path, "gold_copier", lock=lock))
    assert not restarted and "Lock file exists" in reason
    assert lock.exists() and _no_real_processes == []
    assert "RECOVERY BLOCKED" in sent[0]


@pytest.mark.asyncio
async def test_a_started_bot_gets_time_before_the_next_attempt(tmp_path, _no_real_processes):
    """Three restarts 13 seconds apart is what happened without this."""
    entry = _entry(tmp_path)
    engine, session = await _setup_session()
    try:
        assert (await _attempt(entry, session=session))[0][0]
        (again, reason), _, _ = await _attempt(entry, now=NOW + timedelta(seconds=13), session=session)
        assert not again and "recently" in reason
        assert (await _attempt(entry, now=NOW + timedelta(minutes=11), session=session))[0][0]
        assert len(_no_real_processes) == 2
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_slow_process_query_does_not_freeze_the_api(monkeypatch):
    def slow():
        time.sleep(0.5)
        return ["something else"]

    monkeypatch.setattr(processes, "_scan", slow)
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    beat = asyncio.create_task(heartbeat())
    assert await processes.state_of(("Run-Bot.ps1",)) is ProcessState.DEAD
    beat.cancel()
    assert ticks >= 5, "the event loop was blocked while processes were listed"


@pytest.mark.asyncio
async def test_dead_is_never_concluded_from_an_old_list(monkeypatch):
    lists = iter([["something else"], ["pwsh run-bot.ps1 -bot goldbot"]])
    monkeypatch.setattr(processes, "_scan", lambda: next(lists))
    assert await processes.state_of(("another-bot",)) is ProcessState.DEAD
    # The window opened in between: the cached list must not decide this.
    assert await processes.state_of(("Run-Bot.ps1 -Bot GoldBot",)) is ProcessState.ALIVE


@pytest.mark.parametrize("stdout", ["", "null", "[]", '[{"ProcessId":1,"CommandLine":null}]'])
def test_an_untrustworthy_process_list_is_unknown(monkeypatch, stdout):
    monkeypatch.undo()
    monkeypatch.setattr(processes.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=stdout, stderr=""))
    assert processes._scan() is None


def test_the_registry_drops_a_faulty_recovery_entry_but_keeps_the_bot(tmp_path):
    row = {"bot_id": "gold_bot", "adapter": "goldbot_v1", "status_path": str(tmp_path / "s.json")}
    good = {"command": [str(tmp_path / "Start.cmd")], "process_patterns": ["Run-Bot.ps1"]}
    parsed = registry.parse({"bots": [{**row, "recovery": good}]})
    assert parsed.bots["gold_bot"].recovery.enabled is False  # off unless switched on

    for bad in ({}, {**good, "command": ["Start.cmd"]}, {**good, "process_patterns": ["py"]},
                {**good, "enabled": "yes"}, {**good, "lock_path": "x.lock"}, "text"):
        parsed = registry.parse({"bots": [{**row, "recovery": bad}]})
        assert parsed.bots["gold_bot"].recovery is None
        assert "recovery ignored" in parsed.problems[0]


@pytest.mark.parametrize("hidden, bot_known, expected", [
    ("pwsh.exe", True, True),        # an administrator window of his own once blocked every restart
    ("pwsh.exe", False, False),      # without the bot's own pattern, that window could be the bot's
    ("python.exe", True, False),     # this one could be the bot itself
])
@pytest.mark.asyncio
async def test_a_hidden_process_blocks_only_when_it_could_be_the_bot(
    tmp_path, _no_real_processes, monkeypatch, hidden, bot_known, expected
):
    listed = [{"Name": "powershell.exe", "CommandLine": "powershell -command query"}, {"Name": hidden, "CommandLine": None}]
    monkeypatch.setattr(processes, "_scan", _real_scan)
    monkeypatch.setattr(processes.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=json.dumps(listed)))
    entry = _with_bot_pattern(_entry(tmp_path)) if bot_known else _entry(tmp_path)
    (restarted, _), _, _ = await _attempt(entry)
    assert restarted is expected


def _copier_that_may_restart(tmp_path, lock):
    entry = _entry(tmp_path, "gold_copier", lock=lock)
    return replace(entry, recovery=replace(entry.recovery, leftover_lock_ok=True))


@pytest.mark.asyncio
async def test_a_lock_nobody_holds_does_not_block_when_the_owner_said_so(tmp_path, _no_real_processes):
    lock = tmp_path / "gold_copier.lock"
    lock.write_text("123")
    (restarted, reason), _, _ = await _attempt(_copier_that_may_restart(tmp_path, lock))
    assert restarted, reason
    assert lock.read_text() == "123" and len(_no_real_processes) == 1


@pytest.mark.asyncio
async def test_a_lock_a_running_copier_holds_still_blocks(tmp_path, _no_real_processes):
    msvcrt = pytest.importorskip("msvcrt")
    lock = tmp_path / "gold_copier.lock"
    lock.write_text("123")
    with lock.open("rb+") as held:
        msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
        (restarted, reason), _, _ = await _attempt(_copier_that_may_restart(tmp_path, lock))
        held.seek(0)
        msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)
    assert not restarted and "Lock file exists" in reason
    assert _no_real_processes == []
