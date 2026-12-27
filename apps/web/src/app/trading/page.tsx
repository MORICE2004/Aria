"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  PlayCircle,
  RefreshCw,
  Send,
  Shield,
  ShieldAlert,
  TrendingUp,
  Wallet,
  Zap,
} from "lucide-react";
import {
  api,
  type TradingAuditEvent,
  type TradingIncident,
  type TradingOverview,
} from "@/lib/api";

// Unknown stays unknown: a made-up 100.00 once hid a real loss here.
function usd(value: string | null | undefined, sign = false) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "unknown";
  const amount = Number(value);
  return `${amount < 0 ? "-" : sign && amount > 0 ? "+" : ""}$${Math.abs(amount).toFixed(2)}`;
}

function percent(value: string | null | undefined, sign = false) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "unknown";
  return `${sign && Number(value) > 0 ? "+" : ""}${Number(value).toFixed(2)}%`;
}

function tone(value: string | null | undefined) {
  if (value === null || value === undefined) return "text-zinc-400";
  return Number(value) < 0 ? "text-rose-400" : "text-emerald-400";
}

export default function TradingDashboardPage() {
  const [overview, setOverview] = useState<TradingOverview | null>(null);
  const [incidents, setIncidents] = useState<TradingIncident[]>([]);
  const [auditEvents, setAuditEvents] = useState<TradingAuditEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [dispatching, setDispatching] = useState(false);
  const [dispatchResult, setDispatchResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchData = useCallback(async () => {
    try {
      const [ov, inc, aud] = await Promise.all([
        api.getTradingOverview(),
        api.getTradingIncidents(),
        api.getTradingAudit(30),
      ]);
      setOverview(ov);
      setIncidents(inc.filter((i) => i.status !== "RESOLVED"));
      setAuditEvents(aud);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(fetchData, 0);
    const interval = setInterval(fetchData, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(interval);
    };
  }, [fetchData]);

  async function handleKeepStopped(botId: string, on: boolean) {
    try {
      await api.keepBotStopped(botId, on);
      await fetchData();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleSendReport() {
    setDispatching(true);
    setDispatchResult(null);
    try {
      const res = await api.dispatchTradingReport("Dashboard Requested Report");
      setDispatchResult(
        res.outbound_id
          ? `Report dispatched to Morice's WhatsApp (ID: ${res.outbound_id.slice(0, 8)}...)`
          : "Report generation failed"
      );
      setTimeout(() => setDispatchResult(null), 8000);
    } catch (e) {
      setDispatchResult(`Dispatch error: ${(e as Error).message}`);
    } finally {
      setDispatching(false);
    }
  }

  const comb = overview?.combined;
  const isComplete = comb?.complete ?? false;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between sm:pr-14">
        <div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs text-zinc-400">
              {!overview
                ? "Checking the bots…"
                : overview.poller.running
                ? "ARIA is watching the bots"
                : "ARIA is not watching the bots"}
              {overview?.poller.last_run_at &&
                `, last look ${new Date(overview.poller.last_run_at).toLocaleTimeString()}`}
            </span>
          </div>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-white sm:text-3xl">
            Paper Trading Supervisor
          </h1>
          <p className="text-sm text-zinc-400">
            Unattended keep-alive, WhatsApp reporting & safety latch monitor for
            Morice&apos;s paper bots.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={() => fetchData()}
            className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs font-medium text-zinc-300 hover:bg-white/10 transition-colors"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
          <button
            onClick={handleSendReport}
            disabled={dispatching}
            className="flex items-center gap-2 rounded-lg bg-emerald-500/20 border border-emerald-500/30 px-3.5 py-2 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/30 transition-colors disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {dispatching ? "Sending to WhatsApp..." : "Send Report to WhatsApp"}
          </button>
        </div>
      </div>

      {dispatchResult && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-300 flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{dispatchResult}</span>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Combined Portfolio Overview Card */}
      <div className="rounded-xl border border-white/10 bg-zinc-900/60 p-6 shadow-xl backdrop-blur-md">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between border-b border-white/5 pb-4">
          <div>
            <div className="flex items-center gap-2">
              <TrendingUp className="h-5 w-5 text-cyan-400" />
              <h2 className="text-lg font-semibold text-white">
                Combined Target Fleet (USD 300.00 Base)
              </h2>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
                isComplete
                  ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                  : "bg-amber-500/10 text-amber-400 border border-amber-500/20"
              }`}
            >
              {isComplete ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : (
                <Clock className="h-3.5 w-3.5" />
              )}
              {isComplete
                ? "3 / 3 Bots Complete"
                : "Partial / Incomplete Reading"}
            </span>
          </div>
        </div>

        <div className="mt-6 grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-lg border border-white/5 bg-black/20 p-4">
            <div className="text-xs font-medium text-zinc-400">Total Equity</div>
            <div className="mt-1 text-2xl font-bold font-mono text-white">
              {comb?.complete
                ? usd(comb.equity_usd)
                : comb?.partial_equity_usd
                ? `${usd(comb.partial_equity_usd)} (partial)`
                : "unknown"}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500">
              Opening: {usd(comb?.opening_equity_usd)}
            </div>
          </div>

          <div className="rounded-lg border border-white/5 bg-black/20 p-4">
            <div className="text-xs font-medium text-zinc-400">Net Return (USD)</div>
            <div
              className={`mt-1 text-2xl font-bold font-mono ${tone(comb?.return_usd)}`}
            >
              {usd(comb?.return_usd, true)}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500">
              Open and closed trades, all 3
            </div>
          </div>

          <div className="rounded-lg border border-white/5 bg-black/20 p-4">
            <div className="text-xs font-medium text-zinc-400">Return (%)</div>
            <div
              className={`mt-1 text-2xl font-bold font-mono ${tone(comb?.return_pct)}`}
            >
              {percent(comb?.return_pct, true)}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500">
              Relative to $300 opening
            </div>
          </div>

          <div className="rounded-lg border border-white/5 bg-black/20 p-4">
            <div className="text-xs font-medium text-zinc-400">
              Active Incidents
            </div>
            <div
              className={`mt-1 text-2xl font-bold font-mono ${
                incidents.length > 0 ? "text-rose-400" : "text-emerald-400"
              }`}
            >
              {incidents.length}
            </div>
            <div className="mt-1 text-[11px] text-zinc-500">
              {incidents.length === 0 ? "Nominal state" : "Requires attention"}
            </div>
          </div>
        </div>
      </div>

      {/* 3 Bots Fleet Cards */}
      <div>
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-white">Bot Fleet Status</h2>
          <span className="text-xs text-zinc-500">
            Heartbeats monitored live via local filesystem status.json
          </span>
        </div>

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          {overview?.bots.map((bot) => {
            const isLive = bot.status === "LIVE";
            const snap = bot.official;

            return (
              <div
                key={bot.bot_id}
                className={`rounded-xl border p-5 transition-all ${
                  isLive
                    ? "border-emerald-500/20 bg-zinc-900/50 hover:border-emerald-500/40"
                    : "border-rose-500/30 bg-rose-950/20 hover:border-rose-500/50"
                }`}
              >
                {/* Bot Header */}
                <div className="flex items-start justify-between">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="font-bold text-white tracking-wide">
                        {bot.bot_id}
                      </h3>
                    </div>
                    <p className="text-[11px] font-mono text-zinc-400 mt-0.5">
                      {bot.experiment_id || "default"}
                    </p>
                  </div>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                      isLive
                        ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                        : "bg-rose-500/10 text-rose-400 border border-rose-500/20"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        isLive ? "bg-emerald-400 animate-pulse" : "bg-rose-400"
                      }`}
                    />
                    {bot.status}
                  </span>
                </div>

                <div className="mt-3 text-xs text-zinc-400 bg-black/30 rounded p-2 border border-white/5 font-mono">
                  {bot.detail}
                </div>

                {/* Metrics */}
                <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded border border-white/5 bg-black/20 p-2.5">
                    <span className="text-zinc-500 block">Equity</span>
                    <span className="font-mono text-sm font-semibold text-white">
                      {usd(snap?.equity_usd)}
                    </span>
                  </div>
                  <div className="rounded border border-white/5 bg-black/20 p-2.5">
                    <span className="text-zinc-500 block">Realized P&L</span>
                    <span
                      className={`font-mono text-sm font-semibold ${tone(snap?.realized_pnl_net_usd)}`}
                    >
                      {usd(snap?.realized_pnl_net_usd, true)}
                    </span>
                  </div>
                  <div className="rounded border border-white/5 bg-black/20 p-2.5">
                    <span className="text-zinc-500 block">Drawdown</span>
                    <span className="font-mono text-sm font-semibold text-zinc-300">
                      {percent(snap?.drawdown_pct)}
                    </span>
                  </div>
                  <div className="rounded border border-white/5 bg-black/20 p-2.5">
                    <span className="text-zinc-500 block">Open Positions</span>
                    <span className="font-mono text-sm font-semibold text-zinc-300">
                      {snap?.open_positions ?? "unknown"}
                    </span>
                  </div>
                </div>

                {/* Process state & rejections */}
                <div className="mt-4 border-t border-white/5 pt-3 space-y-1.5 text-[11px] text-zinc-400">
                  <div className="flex justify-between">
                    <span className="text-zinc-500">Process State:</span>
                    <span className="font-mono text-zinc-300">
                      {bot.process_state || "unknown"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-zinc-500">Execution Kind:</span>
                    <span className="font-mono text-zinc-300">
                      {bot.execution_kind || "unknown"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-zinc-500">Rejections:</span>
                    <span className="font-mono text-zinc-300">
                      {Object.keys(bot.rejections || {}).length === 0
                        ? "0"
                        : Object.entries(bot.rejections)
                            .map(([k, v]) => `${k}:${v}`)
                            .join(", ")}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3 pt-1">
                    <span className="text-zinc-500">
                      {bot.restart.kept_stopped
                        ? "ARIA leaves it stopped"
                        : bot.restart.enabled
                        ? "ARIA restarts it if it dies"
                        : "ARIA does not restart it"}
                    </span>
                    {(bot.restart.enabled || bot.restart.kept_stopped) && (
                      <button
                        onClick={() => handleKeepStopped(bot.bot_id, !bot.restart.kept_stopped)}
                        title={
                          bot.restart.kept_stopped
                            ? "ARIA may start it again if it dies"
                            : "Press this if you closed it on purpose. It does not stop a running bot."
                        }
                        className="shrink-0 rounded border border-white/10 px-2 py-1 text-zinc-300 hover:bg-white/5"
                      >
                        {bot.restart.kept_stopped ? "Allow restarts" : "Keep stopped"}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Autonomous Recovery & Keep-Alive Policy & Audit Log (Step 6) */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Recovery Policy Card */}
        <div className="rounded-xl border border-white/10 bg-zinc-900/60 p-5 shadow-lg backdrop-blur-md">
          <div className="flex items-center gap-2 border-b border-white/5 pb-3">
            <Shield className="h-5 w-5 text-indigo-400" />
            <h3 className="font-semibold text-white">
              Autonomous Recovery & Keep-Alive Policy (Step 6)
            </h3>
          </div>

          <div className="mt-4 space-y-3 text-xs text-zinc-300 leading-relaxed">
            <p className="bg-indigo-950/30 border border-indigo-500/20 rounded-lg p-3 text-indigo-200">
              <strong>Morice Standing Policy:</strong> &quot;ARIA is live and can fix
              things if am not here&quot; (23 Nov 2026).
            </p>

            <ul className="space-y-2 list-disc list-inside text-zinc-400">
              <li>
                <strong className="text-zinc-200">Autonomous Restarts:</strong>{" "}
                Only through each bot&apos;s own Start file, and only when the bot and its
                window are both gone. A stopped bot with its window open is reported instead.
              </li>
              <li>
                <strong className="text-zinc-200">Rate Limit:</strong> Max 3
                restarts per bot per hour (counted durably from AuditEvent).
              </li>
              <li>
                <strong className="text-zinc-200">Safety Guard:</strong> Blocked if
                duplicate lockfile exists (e.g. gold_copier.lock) or if bot is
                latched (exit code 13, EMERGENCY_STOP).
              </li>
              <li>
                <strong className="text-zinc-200">Strict Boundaries:</strong> Never
                touches wallets, orders, MT5 terminals, or Binance.
              </li>
            </ul>
          </div>
        </div>

        {/* Live Recovery & Notification Audit Log */}
        <div className="rounded-xl border border-white/10 bg-zinc-900/60 p-5 shadow-lg backdrop-blur-md">
          <div className="flex items-center justify-between border-b border-white/5 pb-3">
            <div className="flex items-center gap-2">
              <Zap className="h-5 w-5 text-amber-400" />
              <h3 className="font-semibold text-white">Durable Audit Trail</h3>
            </div>
            <span className="text-xs font-mono text-zinc-500">
              {auditEvents.length} events
            </span>
          </div>

          <div className="mt-4 max-h-72 overflow-y-auto space-y-2 pr-1">
            {auditEvents.length === 0 ? (
              <p className="text-xs text-zinc-500 py-4 text-center">
                No recovery or notification audit events recorded yet.
              </p>
            ) : (
              auditEvents.map((evt) => (
                <div
                  key={evt.id}
                  className="rounded border border-white/5 bg-black/30 p-2.5 text-xs font-mono space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span
                      className={`font-semibold ${
                        evt.event.includes("restart")
                          ? "text-emerald-400"
                          : evt.event.includes("refused")
                          ? "text-rose-400"
                          : "text-cyan-400"
                      }`}
                    >
                      {evt.event}
                    </span>
                    <span className="text-[10px] text-zinc-500">
                      {evt.timestamp
                        ? new Date(evt.timestamp).toLocaleTimeString()
                        : ""}
                    </span>
                  </div>
                  <p className="text-zinc-400 text-[11px] break-words">
                    {evt.detail}
                  </p>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Active Incidents Table */}
      {incidents.length > 0 && (
        <div className="rounded-xl border border-rose-500/20 bg-rose-950/10 p-5 shadow-lg">
          <div className="flex items-center gap-2 border-b border-rose-500/10 pb-3">
            <ShieldAlert className="h-5 w-5 text-rose-400" />
            <h3 className="font-semibold text-white">Active Incidents</h3>
          </div>
          <div className="mt-4 divide-y divide-white/5">
            {incidents.map((inc) => (
              <div
                key={inc.id}
                className="py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
              >
                <div>
                  <div className="flex items-center gap-2 font-mono text-xs">
                    <span className="text-rose-400 font-bold">
                      {inc.incident_number}
                    </span>
                    <span className="text-zinc-400 font-semibold">
                      [{inc.bot_id}]
                    </span>
                    <span className="text-zinc-500">{inc.cause}</span>
                  </div>
                  <p className="text-xs text-zinc-300 mt-1">{inc.summary}</p>
                </div>
                <div className="text-right text-xs font-mono">
                  <span className="rounded bg-rose-500/20 text-rose-300 px-2 py-0.5 uppercase">
                    {inc.status}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
