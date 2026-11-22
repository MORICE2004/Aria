# ARIA Trading Supervisor

Status as of **22 November 2026, 21:10 EAT**, branch `feat/aria-trading-supervisor`.

ARIA observes three PAPER trading bots and reports what they say, including
when they say nothing. It is not a fourth strategy. Nothing in ARIA can place,
change or cancel an order, connect to a broker or exchange with credentials,
move funds or change a bot's risk policy. A test asserts that every
`/trading` route is a read (`test_there_is_no_trading_control_endpoint`).

## What is running right now

| Bot | Experiment ID | Status file | ARIA's verdict now |
|---|---|---|---|
| gold_copier | `GC-PAPER100-2026W48` | `C:\Users\MORICE\Desktop\gold-copier-fix\data\exports\GC-PAPER100-2026W48\status.json` | **NO_DATA**: the checkout has no `.env`, so `EXPERIMENT_ID` is unset and it exports nothing |
| gold_bot | `GOLDBOT-PAPER100-2026W48` | `D:\MORICE\goldbot-paper\GOLDBOT-PAPER100-2026W48\exports\status.json` | **NO_DATA**: the experiment was initialised at 18:31, but the runner has not been started |
| multi_market_edge | `paper100-20261123` | `...\edge-lab\data\runtime\paper100\paper100-20261123\status.json` | **NO_DATA**: the scored experiment is not initialised; only commissioning runs exist |

The combined total is **incomplete**, and ARIA says so. It does not show USD 300.

## Findings that shaped the design

1. **The three bots do not share one schema, though all write `schema_version: 1`.**
   The copier writes a flat `wallet` with JSON numbers and no heartbeat field.
   The gold bot nests `identity`, keeps its books in `wallets[]` as decimal
   strings, and puts its heartbeat under `health`. Edge writes `wallet` beside
   `fixed_risk_reference`, uses `"OK"` for a connected feed, and keeps a warmup
   ledger for each research cell.
2. **Edge's existing comparison (`scripts/paper_comparison.py`) cannot read two
   of the three bots.** It expects a top-level `wallet`, `heartbeat_utc` and
   `process_state`, so it would show both gold bots as `INVALID_SNAPSHOT`. ARIA
   reads each bot through its own adapter instead. That makes it the one
   comparison, not a second control plane.
3. **Each bot uses a different experiment ID.** Edge's script requires one
   shared ID. ARIA's registry records the expected ID for each bot.
4. **The copier's `.git` pointer came from another machine or profile**, according
   to its handoff. MT5 runs here and the gold bot was initialised here, but whether
   this laptop is the one meant to run all three unattended is still for Morice
   to confirm.

## Components

| Component | File | State |
|---|---|---|
| Normalised snapshot contract | `apps/api/src/trading/contract.py` | done |
| Adapters `copier_v1`, `goldbot_v1`, `edge_v1` | `apps/api/src/trading/adapters.py` | done, tested on the real exports |
| Machine-local registry (git-ignored) | `trading.registry.local.json`, `apps/api/src/trading/registry.py` | done |
| File reading, freshness, verdicts | `apps/api/src/trading/ingest.py` | done |
| Per-bot and combined performance | `apps/api/src/trading/performance.py` | done |
| Durable snapshots, 5 s poller, bus events | `apps/api/src/trading/store.py`, table `trading_snapshots` | done; **Postgres migration not yet run** |
| Read-only API | `GET /trading/overview`, `/trading/bots/{id}`, `/trading/bots/{id}/history` | done, behind login |
| "How are all three bots doing?" (EN/SW) | `apps/api/src/commands.py` | done, no model call |
| Durable incidents, owner alerts | — | not started |
| Telegram owner binding and commands | — | not started; webhook hardened only |
| Phone access off home Wi-Fi | — | not started |
| Typed operations (pause, restart, flatten) | — | not started |
| Repair pipeline, deploy and rollback | — | not started |
| Independent host-offline monitor | — | not started |
| Phone trading pages | — | not started |

## The contract

Each adapter reads one format exactly and produces a `BotSnapshot`.

- **Refused outright:** a `schema_version` other than 1, a `bot_id` that isn't
  the registered one, a non-object document, unreadable or infinite money, and
  a timestamp without a time zone. One adapter never reads another bot's format.
- **Kept and flagged, never corrected:** a non-PAPER mode, non-simulated
  execution, a policy other than PAPER_ADAPTIVE_V2, an opening capital other
  than USD 100, two official wallets, no official wallet, negative equity. These
  are critical problems. The claim stays as written so the evidence survives.
- **Unknown is None, never zero.** An unpriced wallet keeps the bot's own reason.
- **Money is `Decimal`, stored as text,** so a wallet reconciles to the cent.

## Verdicts

Freshness is judged on the bot's own heartbeat (the source time), never on
when ARIA read the file or stored the row.

`NOT_CONFIGURED`, `NO_DATA`, `UNREADABLE`, `INVALID`, `WRONG_EXPERIMENT`,
`FIXTURE`, `CLOCK_SKEW`, `STALE`, `STOPPED`, `LIVE`.

Example and commissioning data is marked `FIXTURE` and never reaches a live
total. A bot clock more than 30 s ahead of ARIA's is `CLOCK_SKEW`, because its
age can't be trusted. Stale limits are set per bot in the registry (120 s for
both gold bots, 240 s for Edge).

## The combined total

- The opening is USD 300 from three official USD 100 wallets. The fixed-0.5%
  reference books are always excluded.
- Combined return is the total marked change divided by 300.
- A wallet counts only if it is LIVE with a marked equity, or STOPPED with no
  open positions, and only if it carries no critical problem.
- If any wallet doesn't count, the total is `None`, and `missing` names the bot
  and the reason. The known part is shown separately, labelled as partial and
  against its own opening.
- With no closed trades, win rate and profit factor are N/A, and the bot has no
  execution evidence to rank.

## Commands

```powershell
cd C:\Users\MORICE\projects\aria\apps\api
.venv\Scripts\python.exe -m pytest tests\test_trading_adapters.py tests\test_trading_supervisor.py tests\test_trading_migration.py
```

When Postgres is up, apply the migration (`a71f3c9e2b04`) and confirm there is
no drift:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic check
```
