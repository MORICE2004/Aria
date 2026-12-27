/** The panels around ARIA's core. Each shows "—" or says so when it could not read something. */
"use client";

import Link from "next/link";

import { describeStep, FINISHED, STATE_LABEL } from "@/app/computer/describe";
import { botName, dueToday } from "@/components/hud/brief";
import type { System } from "@/components/hud/core";
import type { AriaLiveEvent, ComputerOverview, Insight, PcReadings, Task, TradingOverview } from "@/lib/api";
import type { StreamState } from "@/lib/events";

export function Panel({
  title,
  href,
  aside,
  className = "",
  children,
}: {
  title: string;
  href?: string;
  aside?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className={`hud p-4 ${className}`}>
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-sm font-medium text-cyan-100">{title}</h2>
        {aside}
        {href && (
          <Link href={href} className="text-xs text-cyan-300 hover:underline">
            Open<span className="sr-only"> {title}</span>
          </Link>
        )}
      </div>
      {children}
    </section>
  );
}

export function Systems({ systems }: { systems: System[] }) {
  return (
    <Panel title="Systems">
      <ul className="space-y-1.5 text-sm">
        {systems.map(({ name, ok, detail }) => (
          <li key={name} className="flex items-baseline justify-between gap-3">
            <span className="shrink-0 text-zinc-300">{name}</span>
            <span
              title={detail}
              className={`truncate text-xs ${ok === null ? "text-zinc-500" : ok ? "text-cyan-300" : "text-amber-300"}`}
            >
              {detail}
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** Three quarters of a circle, filled as far as the reading goes. */
function Gauge({ label, value, note, high }: { label: string; value: number | null; note: string; high: number }) {
  const length = 2 * Math.PI * 26 * 0.75;
  const warn = value !== null && value >= high;
  return (
    <div className="text-center">
      <div className="relative mx-auto w-fit">
        <svg width="68" height="62" viewBox="0 0 68 62" aria-hidden>
          {[1, value === null ? 0 : value / 100].map((part, i) => (
            <circle
              key={i}
              cx="34"
              cy="34"
              r="26"
              fill="none"
              strokeWidth="5"
              className={i ? (warn ? "stroke-amber-400" : "stroke-cyan-300") : "stroke-zinc-800"}
              strokeDasharray={`${length * part} 999`}
              transform="rotate(135 34 34)"
              style={{ transition: "stroke-dasharray 0.6s" }}
            />
          ))}
        </svg>
        <span className="absolute inset-0 flex items-center justify-center pt-1 font-display text-base font-medium tabular-nums">
          {value === null ? "—" : `${Math.round(value)}%`}
        </span>
      </div>
      <p className="text-xs text-zinc-300">{label}</p>
      <p className={`text-xs ${warn ? "text-amber-300" : "text-zinc-500"}`}>{note}</p>
    </div>
  );
}

export function ThisPc({ pc, computer }: { pc: PcReadings | null; computer: ComputerOverview | null }) {
  const task = computer?.tasks.find((t) => !FINISHED.includes(t.state));
  const last = computer?.tasks.find((t) => FINISHED.includes(t.state));
  const free = (gb: number | null | undefined) => (gb == null ? "" : `${gb} GB free`);
  return (
    <Panel title="This PC" href="/computer">
      <div className="grid grid-cols-3 gap-1">
        <Gauge
          label="Processor"
          value={pc?.cpu_pct ?? null}
          note={pc?.battery_pct == null ? "" : `${pc.battery_pct}% battery`}
          high={90}
        />
        <Gauge label="Memory" value={pc?.memory_pct ?? null} note={free(pc?.memory_free_gb)} high={90} />
        <Gauge label="Disk" value={pc?.disk_pct ?? null} note={free(pc?.disk_free_gb)} high={95} />
      </div>
      <ul className="mt-3 space-y-1 text-sm">
        {!computer && <li className="text-zinc-500">ARIA&apos;s window: —</li>}
        {computer?.devices.length === 0 && (
          <li>
            <Link href="/computer" className="text-amber-300 hover:underline">
              No PC is paired. Pair it so ARIA can use it.
            </Link>
          </li>
        )}
        {computer?.devices.map((d) => (
          <li key={d.id} className="flex flex-wrap justify-between gap-x-2">
            <span className="text-zinc-300">{d.name}</span>
            <span className={`text-xs leading-5 ${d.status.listening ? "text-amber-300" : "text-zinc-400"}`}>
              {!d.online
                ? "offline"
                : [
                    d.status.controlling ? "in control" : d.status.observing ? "switched on" : "switched off",
                    d.status.listening ? "microphone open" : d.status.voice ? "voice on" : "voice off",
                  ].join(", ")}
            </span>
          </li>
        ))}
      </ul>
      {task ? (
        <div className="mt-3 border-l-2 border-cyan-300 pl-3 text-sm">
          <p>{task.objective}</p>
          <p className="text-xs text-amber-200">{STATE_LABEL[task.state]}</p>
          {task.current_step && (
            <p className="text-xs text-zinc-400">{describeStep(task.current_step.step, task.current_step.target)}</p>
          )}
        </div>
      ) : (
        last && (
          <p className="mt-2 text-xs text-zinc-500">
            Last: {last.objective} ({STATE_LABEL[last.state].toLowerCase()})
          </p>
        )
      )}
    </Panel>
  );
}

const when = (at: string) =>
  new Date(at).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function Attention({
  insights,
  tasks,
  approvals,
}: {
  insights: Insight[] | null;
  tasks: Task[] | null;
  approvals: unknown[] | null;
}) {
  const now = new Date();
  const dated = (tasks ?? []).filter((t) => t.due_at).sort((a, b) => (a.due_at! < b.due_at! ? -1 : 1));
  const pressing = dueToday(dated, now);
  // ARIA raises a notice for a late task too; once is enough.
  const noticed = insights?.map((i) => i.title.toLowerCase()) ?? [];
  const due = dated.filter((t) => !noticed.some((title) => title.includes(t.title.toLowerCase()))).slice(0, 4);
  const unread = [insights === null && "ARIA's notices", tasks === null && "your tasks", approvals === null && "approvals"].filter(Boolean);
  const nothing = !unread.length && !insights?.length && !due.length && !approvals?.length;
  return (
    <Panel title="Needs you">
      {unread.length > 0 && <p className="mb-2 text-sm text-amber-300">{unread.join(", ")} could not be loaded.</p>}
      {nothing && <p className="text-sm text-zinc-500">Nothing right now.</p>}
      <ul className="max-h-64 space-y-2.5 overflow-y-auto text-sm">
        {approvals && approvals.length > 0 && (
          <li>
            <Link href="/approvals" className="text-amber-300 hover:underline">
              {approvals.length} {approvals.length === 1 ? "action needs" : "actions need"} your approval
            </Link>
          </li>
        )}
        {insights?.slice(0, 5).map((i) => (
          <li key={i.id}>
            <Link href={i.link || "/activity"} className={`hover:underline ${i.severity === "urgent" ? "text-amber-300" : ""}`}>
              {i.title}
            </Link>
            <p className="line-clamp-2 text-xs text-zinc-500">{i.detail}</p>
          </li>
        ))}
        {due.map((t) => (
          <li key={t.id}>
            <Link href="/tasks" className="hover:underline">
              {t.title}
            </Link>
            <p className={`text-xs ${pressing.includes(t) ? "text-amber-300" : "text-zinc-500"}`}>{when(t.due_at!)}</p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

const money = (text: string | null | undefined) => (text == null ? "—" : `$${Number(text).toFixed(2)}`);

export function Bots({ trading }: { trading: TradingOverview | null }) {
  const total = trading?.combined;
  const change = total?.return_usd == null ? null : Number(total.return_usd);
  return (
    <Panel title="Paper bots" href="/trading">
      <p className="font-display text-2xl font-medium tabular-nums">{money(total?.equity_usd)}</p>
      <p className="mb-3 text-xs text-zinc-500">
        {!trading
          ? "Could not be loaded."
          : change === null
            ? `No total: only ${total!.counted.length} of ${trading.bots.length} can be counted`
            : `${change < 0 ? "down" : "up"} $${Math.abs(change).toFixed(2)} from ${money(total!.opening_equity_usd)}`}
      </p>
      <ul className="space-y-1.5 text-sm">
        {trading?.bots.map((bot) => (
          <li key={bot.bot_id} className="flex items-baseline gap-2" title={bot.detail}>
            <span className="text-zinc-300">{botName(bot.bot_id)}</span>
            <span className={`text-xs ${bot.status === "LIVE" ? "text-cyan-300" : "text-amber-300"}`}>
              {bot.status.toLowerCase().replaceAll("_", " ")}
            </span>
            <span className="ml-auto tabular-nums">{money(bot.official?.equity_usd)}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

const STREAM: Record<StreamState, string> = {
  connecting: "connecting",
  live: "live",
  stale: "not updating",
  unauthorized: "sign in again",
  closed: "closed",
};
const DOT: Record<AriaLiveEvent["status"], string> = {
  info: "bg-zinc-500",
  active: "bg-cyan-300",
  success: "bg-cyan-300",
  warning: "bg-amber-400",
  error: "bg-red-400",
};

export function Live({
  events,
  stream,
  onExplain,
}: {
  events: AriaLiveEvent[];
  stream: StreamState;
  onExplain: (event: AriaLiveEvent) => void;
}) {
  return (
    <Panel
      title="Live activity"
      aside={<span className={`text-xs ${stream === "live" ? "text-cyan-300" : "text-amber-300"}`}>{STREAM[stream]}</span>}
    >
      {events.length === 0 && (
        <p className="text-sm text-zinc-500">
          {stream === "live" ? "Nothing has happened since ARIA started." : "Not connected to ARIA's live feed."}
        </p>
      )}
      <ul className="max-h-56 overflow-y-auto text-sm">
        {events.map((event) => (
          <li key={event.id}>
            <button
              className="flex w-full items-baseline gap-3 px-1 py-1 text-left hover:bg-white/5"
              title="Why did ARIA do this?"
              onClick={() => onExplain(event)}
            >
              <span className="shrink-0 text-xs tabular-nums text-zinc-500">{new Date(event.timestamp).toLocaleTimeString()}</span>
              <span aria-hidden className={`h-1.5 w-1.5 shrink-0 self-center rounded-full ${DOT[event.status]}`} />
              <span className="min-w-0">{event.summary || event.type.replaceAll("_", " ").toLowerCase()}</span>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
