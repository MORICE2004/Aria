"""Scheduled and on-demand report generation for ARIA Trading Supervisor.

Covers:
1. Honest combined USD 300 total from `performance.combined` (unknown stays 'unknown', never zero).
2. Per-bot snapshot: status, equity, realised P&L, drawdown, open positions, rejections.
3. Active incidents or recovery status.
4. Formatted in WhatsApp-ready markdown in East Africa Time (EAT).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import TradingIncident
from src.trading import registry as registry_module
from src.trading.ingest import Reading, Status, assess
from src.trading.outbox import queue_trading_notification
from src.trading.performance import Combined, combined

logger = logging.getLogger(__name__)

EAT_TZ = ZoneInfo("Africa/Nairobi")


def format_report_markdown(
    readings: dict[str, Reading],
    comb: Combined,
    incidents: list[TradingIncident],
    now: datetime,
    title: str = "ARIA Trading Supervisor Report",
) -> str:
    """Format a truthful, concise report for WhatsApp."""
    eat_str = now.astimezone(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")

    # Combined summary
    if comb.complete:
        ret_sign = "+" if comb.return_usd and comb.return_usd > 0 else ""
        ret_usd_str = f"{ret_sign}${comb.return_usd}" if comb.return_usd is not None else "$0.00"
        ret_pct_str = f"{ret_sign}{comb.return_pct}%" if comb.return_pct is not None else "0.00%"
        comb_line = f"• *Combined Total:* **${comb.equity_usd}** of ${comb.opening_equity_usd} ({ret_usd_str} / {ret_pct_str}) [COMPLETE]"
    else:
        missing_reasons = "; ".join(f"{b}: {r}" for b, r in comb.missing.items())
        partial_str = f"${comb.partial_equity_usd} (of ${comb.partial_opening_usd})" if comb.partial_equity_usd is not None else "unknown"
        comb_line = f"• *Combined Total:* **unknown** (partial: {partial_str})\n  _Missing: {missing_reasons}_"

    lines = [
        f"📊 *{title.upper()}*",
        f"🕒 As-of: `{eat_str}`",
        "",
        comb_line,
        "",
        "🤖 *BOT BREAKDOWN:*",
    ]

    for bot_id, r in sorted(readings.items()):
        snap = r.snapshot
        st_icon = "🟢" if r.status == Status.LIVE else "🔴" if r.status in (Status.STALE, Status.STOPPED, Status.INVALID) else "🟡"
        lines.append(f"{st_icon} *{bot_id}* — `{r.status.value}`")

        if snap and snap.wallet:
            w = snap.wallet
            eq = f"${w.equity_usd}" if w.equity_usd is not None else "unknown"
            pnl = f"${w.realized_pnl_net_usd}" if w.realized_pnl_net_usd is not None else "$0.00"
            dd = f"{(w.equity_drawdown * 100):.2f}%" if w.equity_drawdown is not None else "0.00%"
            rej_summary = ", ".join(f"{k}:{v}" for k, v in list(snap.rejections.items())[:2]) if snap.rejections else "none"
            lines.append(f"  • Equity: {eq} | Realized P&L: {pnl} | DD: {dd}")
            lines.append(f"  • Open Positions: {w.open_positions} | Rejections: {rej_summary}")
        else:
            lines.append(f"  • Data: {r.detail}")

    if incidents:
        lines.append("")
        lines.append(f"⚠️ *ACTIVE INCIDENTS ({len(incidents)}):*")
        for inc in incidents[:3]:
            lines.append(f"• `{inc.incident_number}` [{inc.severity.upper()}]: {inc.summary[:60]}")
    else:
        lines.append("")
        lines.append("🛡️ *Incidents:* None active. All nominal.")

    return "\n".join(lines)


async def generate_and_dispatch_report(
    session: AsyncSession,
    *,
    title: str = "Morning Brief",
    now: datetime | None = None,
    idempotency_key: str | None = None,
) -> tuple[str, str | None]:
    now = now or datetime.now(timezone.utc)
    reg = registry_module.load()
    readings = {bot_id: assess(entry, now) for bot_id, entry in reg.bots.items()}
    from src.trading.contract import BOT_IDS
    comb = combined(readings, BOT_IDS)

    # Active incidents
    active_incidents = (
        await session.execute(
            select(TradingIncident).where(
                TradingIncident.status.in_(("OPEN", "ACKNOWLEDGED", "RECOVERING", "ESCALATED"))
            )
        )
    ).scalars().all()

    report_text = format_report_markdown(readings, comb, active_incidents, now, title=title)

    eat_now = now.astimezone(EAT_TZ)
    if not idempotency_key:
        idempotency_key = f"report_{title.lower().replace(' ', '_')}_{eat_now.strftime('%Y%m%d_%H')}"

    outbound = await queue_trading_notification(
        session,
        report_text,
        idempotency_key=idempotency_key,
        title=f"Report: {title}",
    )

    outbound_id = outbound.id if outbound else None
    return report_text, outbound_id


SCHEDULED_BRIEFS: dict[int, str] = {
    6: "Morning Brief",
    13: "Midday Brief",
    18: "End-of-Day Summary",
}


async def check_and_dispatch_scheduled_reports(
    session: AsyncSession,
    now: datetime | None = None,
) -> list[str]:
    """Check if current EAT time corresponds to 06:00, 13:00, or 18:00 and queue report once per day."""
    now = now or datetime.now(timezone.utc)
    eat_now = now.astimezone(EAT_TZ)
    hour = eat_now.hour

    dispatched = []
    if hour in SCHEDULED_BRIEFS:
        title = SCHEDULED_BRIEFS[hour]
        slot = f"{hour:02d}00"
        idempotency_key = f"scheduled_report_{slot}_{eat_now.strftime('%Y%m%d')}"
        _, outbound_id = await generate_and_dispatch_report(
            session,
            title=f"{title} ({slot} EAT)",
            now=now,
            idempotency_key=idempotency_key,
        )
        if outbound_id:
            dispatched.append(outbound_id)
    return dispatched

