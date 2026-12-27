/**
 * Home: ARIA's core, what she is doing, and how to stop her.
 *
 * Every value comes from the API. One that could not be read is shown as "—",
 * never as a guess, and a control says it worked only after the API said so.
 */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Maximize2, Mic, MicOff, Minimize2, OctagonX, Pause, Play, Send, Square } from "lucide-react";

import { FINISHED } from "@/app/computer/describe";
import { DraftReview } from "@/components/draft-review";
import { Explanation } from "@/components/explanation";
import { brief, greeting } from "@/components/hud/brief";
import { Core, type CoreMode, type System } from "@/components/hud/core";
import { Attention, Bots, Live, Systems, ThisPc } from "@/components/hud/panels";
import {
  api,
  type ActionRequest,
  type AriaLiveEvent,
  type ComputerOverview,
  type Insight,
  type JarvisExplanation,
  type PcReadings,
  type Readiness,
  type Task,
  type TradingOverview,
  type WaAutonomy,
  type WaDraft,
  type WaQueueStats,
} from "@/lib/api";
import { subscribeToEvents, type StreamState } from "@/lib/events";
import { CALL_LABEL, type Phase, problem, useCall } from "@/lib/use-call";

type Now = {
  autonomy: WaAutonomy | null;
  queue: WaQueueStats | null;
  computer: ComputerOverview | null;
  tasks: Task[] | null;
  insights: Insight[] | null;
  approvals: ActionRequest[] | null;
  drafts: WaDraft[] | null;
  pc: PcReadings | null;
};
type Slow = {
  costs: Awaited<ReturnType<typeof api.getCostsSummary>> | null;
  trading: TradingOverview | null;
  readiness: Readiness | null;
};
const NOW: Now = { autonomy: null, queue: null, computer: null, tasks: null, insights: null, approvals: null, drafts: null, pc: null };
const SLOW: Slow = { costs: null, trading: null, readiness: null };
const orNull = <T,>(request: Promise<T>) => request.catch(() => null);

// Works without a model and without the assistant, because it is the brake.
const STOP_EVERYTHING = /\b(emergency stop|lock ?down|stop everything|simamisha (kila kitu|zote|yote))\b/i;
// "How do I clear the emergency stop" is about the brake, not a pull on it.
const ABOUT_THE_STOP =
  /^\W*(aria\W+)?(how|what|why|when|is|was|did|does|clear|lift|undo|cancel|turn off|don'?t|do not|jinsi|kwa nini)\b/i;

// This page is often left open, and a microphone must not be.
const QUIET_CLOSES_MS = 60_000;

const ASK: [string, string][] = [
  ["My report", "Give me my report"],
  ["My bots", "How are my bots doing?"],
  ["My tasks", "What are my tasks and deadlines?"],
];
const BUTTON =
  "flex items-center justify-center gap-1.5 rounded-lg border border-cyan-300/20 px-3 py-2 text-sm hover:bg-cyan-300/10 disabled:opacity-40";

const CORE_LABEL: Record<CoreMode, string> = {
  offline: "Offline",
  stopped: "Stopped",
  paused: "On hold",
  ready: "Tap to talk",
  connecting: "Connecting",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Speaking",
  working: "Working on your PC",
};
const CORE_ACTION: Record<Phase, string> = {
  off: "Talk to ARIA",
  connecting: "Connecting",
  listening: "Stop listening",
  thinking: "Interrupt ARIA",
  speaking: "Interrupt ARIA",
};

const message = (err: unknown) => (err instanceof Error ? err.message : "That did not work");

const CHECKS: [string, string][] = [
  ["Database", "database"],
  ["Local model", "local_model"],
  ["Message worker", "workers"],
  ["Password", "auth"],
];

function systemsOf(readiness: Readiness | null, stream: StreamState, computer: ComputerOverview | null): System[] {
  const checked = CHECKS.map(([name, key]) => {
    const check = readiness?.checks[key];
    return { name, ok: check?.ok ?? null, detail: check?.detail ?? "—" };
  });
  const paired = computer?.devices.length ?? 0;
  const online = computer?.devices.some((d) => d.online) ?? false;
  return [
    ...checked,
    { name: "Live feed", ok: stream === "connecting" ? null : stream === "live", detail: stream === "live" ? "connected" : stream },
    {
      name: "ARIA's window",
      ok: computer && paired ? online : null,
      detail: !computer ? "—" : !paired ? "not paired" : online ? "connected" : "closed",
    },
  ];
}

export default function CommandCenter() {
  const [now, setNow] = useState<Now>(NOW);
  const [slow, setSlow] = useState<Slow>(SLOW);
  const [online, setOnline] = useState<boolean | null>(null);
  const [stream, setStream] = useState<StreamState>("connecting");
  const [events, setEvents] = useState<AriaLiveEvent[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState<{ explanation: JarvisExplanation | null; error: string | null } | null>(null);
  const page = useRef<HTMLDivElement>(null);
  const line = useCall();
  const { phase, hangUp, setNote } = line;

  const load = useCallback(async () => {
    const [autonomy, queue, computer, tasks, insights, approvals, drafts, pc] = await Promise.all([
      orNull(api.waAutonomy()),
      orNull(api.waQueue()),
      orNull(api.computer()),
      orNull(api.listTasks("open")),
      orNull(api.listInsights()),
      orNull(api.listActions("pending")),
      orNull(api.listDrafts()),
      orNull(api.pcReadings()),
    ]);
    setNow({ autonomy, queue, computer, tasks, insights, approvals, drafts, pc });
    setOnline(autonomy !== null);
  }, []);
  const loadSlow = useCallback(async () => {
    const [costs, trading, readiness] = await Promise.all([
      orNull(api.getCostsSummary()),
      orNull(api.getTradingOverview()),
      orNull(api.readiness()),
    ]);
    setSlow({ costs, trading, readiness });
  }, []);

  useEffect(() => {
    const first = setTimeout(() => {
      void load();
      void loadSlow();
    }, 0);
    // Nobody is looking at a hidden tab, and this PC has little to spare.
    const unlessHidden = (what: () => void) => () => document.hidden || what();
    const timer = setInterval(unlessHidden(load), 5000);
    const slowTimer = setInterval(unlessHidden(loadSlow), 20_000);
    const back = unlessHidden(load);
    document.addEventListener("visibilitychange", back);
    const unsubscribe = subscribeToEvents({
      onEvent: (event) =>
        setEvents((prev) => [event, ...prev].sort((a, b) => (a.timestamp < b.timestamp ? 1 : -1)).slice(0, 300)),
      onState: setStream,
    });
    return () => {
      clearTimeout(first);
      clearInterval(timer);
      clearInterval(slowTimer);
      document.removeEventListener("visibilitychange", back);
      unsubscribe();
    };
  }, [load, loadSlow]);

  useEffect(() => {
    if (phase !== "listening") return;
    const timer = setTimeout(() => {
      hangUp();
      setNote("I closed the microphone after a minute of quiet.");
    }, QUIET_CLOSES_MS);
    return () => clearTimeout(timer);
  }, [phase, hangUp, setNote]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      setError("");
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
      await load();
    }
  }

  async function explain(event: AriaLiveEvent) {
    try {
      setWhy({ explanation: await api.getJarvisExplanation(event.correlation_id || event.id), error: null });
    } catch (err) {
      const text = message(err);
      setWhy({
        explanation: null,
        error: /not found|No recorded/i.test(text)
          ? `ARIA has no recorded decision, delivery or audit trail for "${event.summary}".`
          : `The explanation could not be loaded: ${text}`,
      });
    }
  }

  const { autonomy, computer } = now;
  const stopped = autonomy?.emergency_stop ?? false;
  const working = computer?.tasks.some((t) => !FINISHED.includes(t.state)) ?? false;
  const mode: CoreMode =
    phase !== "off"
      ? phase
      : online === null
        ? "connecting"
        : !online
          ? "offline"
          : stopped
            ? "stopped"
            : working
              ? "working"
              : autonomy?.paused
                ? "paused"
                : "ready";
  const status =
    online === null
      ? "Connecting"
      : !online
        ? "Cannot reach ARIA"
        : stopped
          ? "Emergency stop is on"
          : autonomy?.paused
            ? "Paused"
            : "Online";
  const systems = useMemo(() => systemsOf(slow.readiness, stream, computer), [slow.readiness, stream, computer]);

  return (
    <div ref={page} className="mx-auto max-w-[1600px] space-y-4 overflow-y-auto [&:fullscreen]:bg-void [&:fullscreen]:p-6">
      {/* Clear of the notification bell, which must never cover the stop button. */}
      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 pr-14">
        <h1 className="sr-only">ARIA</h1>
        <Clock />
        <div className="flex flex-wrap items-center gap-2">
          <p
            role="status"
            className={`mr-2 text-sm ${stopped ? "text-red-300" : online && !autonomy?.paused ? "text-cyan-300" : "text-amber-300"}`}
          >
            {status}
          </p>
          <FullScreen page={page} />
          {autonomy && !stopped && (
            <button className={BUTTON} disabled={busy} onClick={() => run(() => api.waPause(autonomy.paused))}>
              {autonomy.paused ? <Play size={15} aria-hidden /> : <Pause size={15} aria-hidden />}
              {autonomy.paused ? "Resume" : "Pause"}
            </button>
          )}
          {stopped ? (
            <button
              className={BUTTON}
              disabled={busy}
              onClick={() => {
                if (window.confirm("Let ARIA act again? Her mode stays at observe until you change it."))
                  void run(() => api.waSetAutonomy({ emergency_stop: false }));
              }}
            >
              Clear the emergency stop
            </button>
          ) : (
            // Never disabled: it must work even while something else is loading.
            <button
              className={`${BUTTON} border-red-400/60 bg-red-500/15 text-red-200 hover:bg-red-500/30`}
              onClick={() => {
                hangUp();
                void run(api.waEmergencyStop);
              }}
            >
              <OctagonX size={15} aria-hidden /> Emergency stop
            </button>
          )}
        </div>
      </header>

      {error && (
        <p role="alert" className="rounded-lg border border-red-400/30 bg-red-500/10 p-3 text-sm text-red-200">
          {error}
        </p>
      )}

      {/* On a phone her core comes first; on a wide screen it is in the middle. */}
      <div className="arrive grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-[19rem_minmax(0,1fr)_19rem]">
        <div className="md:col-span-2 xl:order-2 xl:col-span-1">
          <Talk
            line={line}
            mode={mode}
            systems={systems}
            events={events}
            says={online ? brief({ ...now, trading: slow.trading }, new Date()) : []}
            onDone={load}
          />
        </div>
        <div className="order-3 space-y-4 md:order-2 xl:order-1">
          <Systems systems={systems} />
          <ThisPc pc={now.pc} computer={computer} />
        </div>
        <div className="order-2 space-y-4 md:order-3">
          <Attention insights={now.insights} tasks={now.tasks} approvals={now.approvals} />
          <Bots trading={slow.trading} />
        </div>
      </div>

      <Numbers now={now} costs={slow.costs} />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Live events={events} stream={stream} onExplain={explain} />
        <DraftReview />
      </div>
      {why && <Explanation {...why} onClose={() => setWhy(null)} />}
    </div>
  );
}

function Clock() {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    const tick = () => setNow(new Date());
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, []);
  return (
    <p className="flex items-baseline gap-3" suppressHydrationWarning>
      <time className="whitespace-nowrap font-display text-2xl font-medium tabular-nums sm:text-3xl">
        {now?.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) ?? "--:--"}
      </time>
      <span className="text-sm text-zinc-400">
        {now?.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}
      </span>
    </p>
  );
}

function FullScreen({ page }: { page: React.RefObject<HTMLDivElement | null> }) {
  const [on, setOn] = useState(false);
  const [able, setAble] = useState(false);
  useEffect(() => {
    const look = () => {
      setAble(document.fullscreenEnabled ?? false);
      setOn(document.fullscreenElement != null);
    };
    const first = setTimeout(look, 0);
    document.addEventListener("fullscreenchange", look);
    return () => {
      clearTimeout(first);
      document.removeEventListener("fullscreenchange", look);
    };
  }, []);
  if (!able) return null; // an iPhone cannot
  return (
    <button
      className={`${BUTTON} max-sm:hidden`}
      aria-label={on ? "Leave full screen" : "Full screen"}
      title={on ? "Leave full screen" : "Full screen"}
      onClick={() => void (on ? document.exitFullscreen() : page.current?.requestFullscreen())}
    >
      {on ? <Minimize2 size={15} aria-hidden /> : <Maximize2 size={15} aria-hidden />}
    </button>
  );
}

function Talk({
  line,
  mode,
  systems,
  events,
  says,
  onDone,
}: {
  line: ReturnType<typeof useCall>;
  mode: CoreMode;
  systems: System[];
  events: AriaLiveEvent[];
  says: string[];
  onDone: () => void;
}) {
  const { phase, log, setLog, note, setNote, conversation, call, interrupt, hangUp, meter } = line;
  const [text, setText] = useState("");
  const [thinking, setThinking] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const box = end.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [log, note, thinking]);
  // What he said may have changed something: show it without waiting.
  useEffect(() => {
    if (phase === "listening") onDone();
  }, [phase, onDone]);

  async function send(words: string) {
    const query = words.trim();
    if (!query) return;
    setText("");
    setNote("");
    const stop = STOP_EVERYTHING.test(query) && !ABOUT_THE_STOP.test(query);
    if (phase !== "off" && !stop) return void call(query);
    if (stop) hangUp();
    setLog((l) => [...l, { who: "You", text: query }]);
    setThinking(true);
    let answer = "";
    const show = (chunk: string) => {
      const first = !answer;
      answer += chunk;
      setLog((l) => [...(first ? l : l.slice(0, -1)), { who: "ARIA", text: answer }]);
    };
    try {
      if (stop) {
        await api.waEmergencyStop();
        show("Stopped. Nothing will be sent and I am off your PC.");
      } else {
        conversation.current ||= (await api.createConversation()).id;
        await api.sendMessage(conversation.current, query, show);
      }
    } catch (err) {
      setNote(`That was not done: ${problem(err)}`);
    } finally {
      setThinking(false);
      onDone();
    }
  }

  const answering = phase === "speaking" || phase === "thinking";
  return (
    <section aria-label="Talk to ARIA" className="flex flex-col items-center">
      <button
        type="button"
        aria-label={CORE_ACTION[phase]}
        disabled={phase === "connecting"}
        onClick={answering ? interrupt : phase === "off" ? () => void call() : hangUp}
        className="group relative aspect-square w-full max-w-[min(26rem,50vh)] min-w-60 rounded-full"
      >
        <Core mode={thinking ? "thinking" : mode} systems={systems} events={events} meter={meter} />
        <span className="absolute inset-0 flex flex-col items-center justify-center gap-1">
          <span className="pl-[0.3em] font-display text-2xl font-semibold tracking-[0.3em]">ARIA</span>
          <span className="flex items-center gap-1 text-xs text-zinc-300 group-hover:text-white">
            {phase === "listening" ? <Mic size={12} aria-hidden /> : phase === "speaking" ? <Square size={10} aria-hidden /> : null}
            {CORE_LABEL[thinking ? "thinking" : mode]}
          </span>
        </span>
      </button>

      <div ref={end} aria-live="polite" className="mt-3 max-h-44 w-full max-w-2xl space-y-1.5 overflow-y-auto text-center">
        {log.length === 0 && says.length > 0 && (
          <p className="text-balance font-display text-lg text-zinc-100">
            {greeting(new Date())}, Morice. <span className="text-zinc-300">{says.join(" ")}</span>
          </p>
        )}
        {log.slice(-12).map((said, i) => (
          <p key={i} className={`whitespace-pre-wrap ${said.who === "You" ? "text-sm text-zinc-400" : "text-zinc-100"}`}>
            {said.who === "You" ? `You: ${said.text}` : said.text}
          </p>
        ))}
        {note && <p className="text-sm text-amber-300">{note}</p>}
      </div>

      <form
        className="mt-3 flex w-full max-w-xl gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
      >
        <input
          aria-label="Message to ARIA"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Or type here"
          className="min-w-0 flex-1 rounded-lg border border-cyan-300/20 bg-void px-3 py-2 text-sm placeholder:text-zinc-500"
        />
        <button type="submit" aria-label="Send" className={BUTTON} disabled={thinking || !text.trim()}>
          <Send size={16} aria-hidden />
        </button>
      </form>
      {/* The same row for both, so nothing moves when a call starts. */}
      <div className="mt-2 flex min-h-8 flex-wrap items-center justify-center gap-2">
        {phase === "off" ? (
          ASK.map(([label, words]) => (
            <button
              key={label}
              type="button"
              className={`${BUTTON} py-1 text-xs text-zinc-300`}
              onClick={() => void call(words)}
            >
              {label}
            </button>
          ))
        ) : (
          <>
            <span className={`text-sm ${phase === "listening" ? "text-amber-300" : "text-zinc-300"}`}>{CALL_LABEL[phase]}</span>
            <button type="button" className={`${BUTTON} py-1 text-xs`} onClick={hangUp}>
              <MicOff size={14} aria-hidden /> End
            </button>
          </>
        )}
      </div>
    </section>
  );
}

function Numbers({ now, costs }: { now: Now; costs: Slow["costs"] }) {
  const { autonomy, queue, tasks } = now;
  const cells: [string, string, string | number, string][] = [
    ["WhatsApp mode", "/whatsapp", autonomy?.mode.replaceAll("_", " ") ?? "—", "how much she may do alone"],
    [
      "Messages",
      "/activity",
      queue ? queue.pending + queue.processing : "—",
      queue ? `waiting, ${queue.dead} failed` : "waiting",
    ],
    ["Tasks", "/tasks", tasks?.length ?? "—", "open"],
    ["Cost", "/costs", costs ? `$${costs.totals.today.estimated_cost_usd.toFixed(3)}` : "—", "last 24 hours"],
  ];
  return (
    <section aria-label="Numbers" className="grid grid-cols-2 border-y border-cyan-300/15 lg:grid-cols-4">
      {cells.map(([label, href, value, note]) => (
        <Link key={label} href={href} className="block px-4 py-3 hover:bg-cyan-300/5">
          <p className="text-xs text-zinc-400">{label}</p>
          <p className="font-display text-xl font-medium first-letter:uppercase">{value}</p>
          <p className="text-xs text-zinc-500">{note}</p>
        </Link>
      ))}
    </section>
  );
}
