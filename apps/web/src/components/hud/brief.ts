/** What the Home page says in words, worked out from the numbers it already has. */
import type { Insight, PcReadings, Task, TradingOverview, WaDraft } from "@/lib/api";

export const BOT_NAME: Record<string, string> = {
  gold_bot: "GoldBot",
  gold_copier: "Copier",
  multi_market_edge: "Smart Edge",
};
export const botName = (id: string) => BOT_NAME[id] ?? id.replaceAll("_", " ");

export type Brief = {
  approvals: unknown[] | null;
  drafts: WaDraft[] | null;
  tasks: Task[] | null;
  insights: Insight[] | null;
  trading: TradingOverview | null;
  pc: PcReadings | null;
};

const list = (parts: string[]) =>
  parts.length < 2 ? (parts[0] ?? "") : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function greeting(now: Date): string {
  const hour = now.getHours();
  return hour < 5 ? "Still up" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

/** Tasks that are late or due before midnight. */
export function dueToday(tasks: Task[], now: Date): Task[] {
  const midnight = new Date(now);
  midnight.setHours(24, 0, 0, 0);
  return tasks.filter((t) => t.due_at && new Date(t.due_at) < midnight);
}

/** Short sentences. What could not be read is said, never left out as if all were well. */
export function brief({ approvals, drafts, tasks, insights, trading, pc }: Brief, now: Date): string[] {
  const said: string[] = [];

  const waiting: string[] = [];
  if (approvals?.length) waiting.push(count(approvals.length, "approval"));
  if (drafts?.length) waiting.push(count(drafts.length, "reply to check", "replies to check"));
  const due = tasks ? dueToday(tasks, now).length : 0;
  if (due) waiting.push(count(due, "task due", "tasks due"));
  const urgent = insights?.filter((i) => i.severity === "urgent").length ?? 0;
  if (urgent) waiting.push(count(urgent, "urgent notice"));

  const unread = [
    approvals === null && "approvals",
    drafts === null && "suggested replies",
    tasks === null && "tasks",
    insights === null && "notices",
  ].filter((x): x is string => Boolean(x));
  if (waiting.length) said.push(`Waiting for you: ${list(waiting)}.`);
  else if (!unread.length) said.push("Nothing is waiting for you.");
  if (unread.length) said.push(`I could not read your ${list(unread)}.`);

  if (!trading) said.push("I could not read your bots.");
  else if (trading.bots.length) {
    const down = trading.bots.filter((b) => b.status !== "LIVE").map((b) => botName(b.bot_id));
    const all = trading.bots.length;
    said.push(
      down.length === 0
        ? all === 1
          ? "Your bot is live."
          : `All ${all} bots are live.`
        : `${list(down)} ${down.length === 1 ? "is" : "are"} not live.`,
    );
  }

  if (pc?.battery_pct != null && pc.plugged_in === false && pc.battery_pct <= 20)
    said.push(`This PC is at ${pc.battery_pct}% battery, and I stop when it does.`);
  return said;
}
