"""Read-only validation of ARIA's trading adapters against the real bot exports on this machine.

Prints, per worker: status, feed state, warm-up, rejections, open/pending, equity and net
result, and whether ARIA would count it in the frozen USD 300 total. Then checks the combined
total uses only the three registered scored runs (capture-only and PRACTICE runs excluded).

    python scripts/validate_trading_exports.py <status.json> [<status.json> ...]  (adapter inferred)
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.trading.ingest import assess  # noqa: E402
from src.trading.performance import combined  # noqa: E402
from src.trading.registry import BotEntry  # noqa: E402

FROZEN = ("gold_bot", "gold_copier", "multi_market_edge")


def guess(raw: dict) -> tuple[str, str]:
    bot = raw.get("bot_id") or (raw.get("identity") or {}).get("bot_id")
    return {"gold_bot": ("goldbot_v1", "gold_bot"), "gold_copier": ("copier_v1", "gold_copier"),
            "multi_market_edge": ("edge_v1", "multi_market_edge")}[bot]


def main():
    now = datetime.now(timezone.utc)
    readings, frozen_readings = [], {}
    for path in map(Path, sys.argv[1:]):
        raw = json.loads(path.read_text(encoding="utf-8"))
        adapter, bot = guess(raw)
        exp = raw.get("experiment_id") or (raw.get("identity") or {}).get("experiment_id")
        entry = BotEntry(bot_id=bot, adapter=adapter, experiment_id=exp, status_path=path,
                         stale_after_s=240 if bot == "multi_market_edge" else 120)
        r = assess(entry, now)
        s = r.snapshot
        w = s.wallet if s else None
        row = dict(bot=bot, experiment=exp, status=r.status.value, detail=r.detail,
                   feeds={f.name: f.state for f in s.feeds} if s else None,
                   warmup=s.warmup_state if s else None, rejections=s.rejections if s else None,
                   open_positions=w.open_positions if w else None, pending_orders=w.pending_orders if w else None,
                   equity_usd=str(w.equity_usd) if w and w.equity_usd is not None else None,
                   realized_usd=str(w.realized_pnl_net_usd) if w and w.realized_pnl_net_usd is not None else None,
                   excluded_from_scored_total=bool(s and s.is_fixture), usable_for_totals=r.usable_for_totals)
        readings.append(row)
        if s and not s.is_fixture and bot in FROZEN and bot not in frozen_readings:
            frozen_readings[bot] = r
    total = combined(frozen_readings, FROZEN)
    print(json.dumps(dict(checked_utc=now.isoformat(), workers=readings,
                          combined=dict(counted=sorted(frozen_readings), total=str(getattr(total, "current_usd", None)),
                                        detail=str(total))), indent=1, default=str))


if __name__ == "__main__":
    main()
