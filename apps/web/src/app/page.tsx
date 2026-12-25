/**
 * Command Center — what ARIA is doing now, a way to talk to her, and how to stop her.
 *
 * Every value comes from the API. One that could not be read is shown as "—",
 * never as a guess, and a control says it worked only after the API said so.
 */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, OctagonX, Pause, Play, Send } from "lucide-react";

import { describeStep, FINISHED, STATE_LABEL } from "@/app/computer/describe";
import { DraftReview } from "@/components/draft-review";
import { Explanation } from "@/components/explanation";
import {
  api,
  type AriaLiveEvent,
  type ComputerOverview,
  type Insight,
  type JarvisExplanation,
  type Task,
  type WaAutonomy,
  type WaQueueStats,
} from "@/lib/api";
import { subscribeToEvents, type StreamState } from "@/lib/events";
import { defaultVoiceProvider } from "@/lib/voice";

// The slice of the Web Speech API this page uses. Browsers ship it under
// two names and TypeScript's DOM types include neither.
type SpeechRecognitionLike = {
  interimResults: boolean;
  lang: string;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

type Now = {
  autonomy: WaAutonomy | null;
  queue: WaQueueStats | null;
  computer: ComputerOverview | null;
  tasks: Task[] | null;
  insights: Insight[] | null;
  costs: Awaited<ReturnType<typeof api.getCostsSummary>> | null;
};
const NOTHING: Now = { autonomy: null, queue: null, computer: null, tasks: null, insights: null, costs: null };

// Works without a model and without the assistant, because it is the brake.
const STOP_EVERYTHING = /\b(emergency stop|lock ?down|stop everything|simamisha (kila kitu|zote|yote))\b/i;
// "How do I clear the emergency stop" is about the brake, not a pull on it.
const ABOUT_THE_STOP =
  /^\W*(aria\W+)?(how|what|why|when|is|was|did|does|clear|lift|undo|cancel|turn off|don'?t|do not|jinsi|kwa nini)\b/i;

const PANEL = "hud-bracket glass rounded-xl p-4";
const BUTTON =
  "flex items-center justify-center gap-1.5 rounded-lg border border-white/10 px-3 py-2 text-sm hover:bg-white/5 disabled:opacity-40";

const message = (err: unknown) => (err instanceof Error ? err.message : "That did not work");

export default function CommandCenter() {
  const [now, setNow] = useState<Now>(NOTHING);
  const [online, setOnline] = useState<boolean | null>(null);
  const [stream, setStream] = useState<StreamState>("connecting");
  const [events, setEvents] = useState<AriaLiveEvent[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const or = <T,>(request: Promise<T>) => request.catch(() => null);
    const [autonomy, queue, computer, tasks, insights, costs] = await Promise.all([
      or(api.waAutonomy()),
      or(api.waQueue()),
      or(api.computer()),
      or(api.listTasks("open")),
      or(api.listInsights()),
      or(api.getCostsSummary()),
    ]);
    setNow({ autonomy, queue, computer, tasks, insights, costs });
    setOnline(autonomy !== null);
  }, []);

  useEffect(() => {
    const first = setTimeout(load, 0);
    const timer = setInterval(load, 5000);
    const unsubscribe = subscribeToEvents({
      onEvent: (event) => setEvents((prev) => [event, ...prev].slice(0, 50)),
      onState: setStream,
    });
    return () => {
      clearTimeout(first);
      clearInterval(timer);
      unsubscribe();
    };
  }, [load]);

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

  const { autonomy, computer } = now;
  const stopped = autonomy?.emergency_stop ?? false;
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

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      {/* Clear of the notification bell, which must never cover the stop button. */}
      <header className="flex flex-wrap items-center justify-between gap-3 pr-14">
        <div>
          <h1 className="text-2xl font-semibold">Command Center</h1>
          <p
            role="status"
            className={`text-sm ${online && !stopped && !autonomy?.paused ? "text-emerald-300" : "text-amber-300"}`}
          >
            {status}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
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
                  run(() => api.waSetAutonomy({ emergency_stop: false }));
              }}
            >
              Clear the emergency stop
            </button>
          ) : (
            // Never disabled: it must work even while something else is loading.
            <button
              className={`${BUTTON} border-red-400/50 bg-red-500/15 text-red-200 hover:bg-red-500/25`}
              onClick={() => run(api.waEmergencyStop)}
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

      <Numbers now={now} />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Talk onDone={load} />
        <Doing computer={computer} />
      </div>
      <DraftReview />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Attention insights={now.insights} tasks={now.tasks} />
        <Live events={events} stream={stream} />
      </div>
    </div>
  );
}

function Numbers({ now }: { now: Now }) {
  const { autonomy, queue, tasks, costs } = now;
  const cells: [string, string, string | number, string][] = [
    ["Autonomy", "/whatsapp", autonomy?.mode.replaceAll("_", " ") ?? "—", "WhatsApp mode"],
    [
      "Messages",
      "/activity",
      queue ? queue.pending + queue.processing : "—",
      queue ? `waiting, ${queue.dead} failed` : "waiting",
    ],
    ["Tasks", "/tasks", tasks?.length ?? "—", "open"],
    [
      "Cost",
      "/costs",
      costs ? `$${costs.totals.today.estimated_cost_usd.toFixed(3)}` : "—",
      "last 24 hours",
    ],
  ];
  return (
    <section aria-label="Numbers" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {cells.map(([label, href, value, note]) => (
        <Link key={label} href={href} className={`${PANEL} block hover:bg-white/5`}>
          <p className="text-xs uppercase tracking-wider text-zinc-500">{label}</p>
          <p className="mt-1 text-lg font-semibold text-cyan-200">{value}</p>
          <p className="text-xs text-zinc-500">{note}</p>
        </Link>
      ))}
    </section>
  );
}

function Talk({ onDone }: { onDone: () => void }) {
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [reply, setReply] = useState("");
  const [note, setNote] = useState("");
  const [thinking, setThinking] = useState(false);
  const [listening, setListening] = useState(false);
  const recognition = useRef<SpeechRecognitionLike | null>(null);
  const conversation = useRef("");

  useEffect(
    () => () => {
      // Leaving is not sending: half a sentence must not be asked.
      if (recognition.current) recognition.current.onend = null;
      recognition.current?.stop();
      defaultVoiceProvider.stop();
    },
    [],
  );

  async function ask(words: string, spoken: boolean) {
    const query = words.trim();
    if (!query) return;
    setText("");
    setAsked(query);
    setReply("");
    setNote("");
    setThinking(true);
    let answer = "";
    try {
      if (STOP_EVERYTHING.test(query) && !ABOUT_THE_STOP.test(query)) {
        await api.waEmergencyStop();
        answer = "Stopped. Nothing will be sent and I am off your PC.";
        setReply(answer);
      } else {
        conversation.current ||= (await api.createConversation()).id;
        await api.sendMessage(
          conversation.current,
          query,
          (chunk) => {
            answer += chunk;
            setReply(answer);
          },
          spoken,
        );
      }
      if (spoken && answer) void defaultVoiceProvider.speak(answer);
    } catch (err) {
      setNote(`That was not done: ${message(err)}`);
    } finally {
      setThinking(false);
      onDone();
    }
  }

  function listen() {
    if (listening) {
      recognition.current?.stop();
      return;
    }
    defaultVoiceProvider.stop();
    const w = window as unknown as Record<string, (new () => SpeechRecognitionLike) | undefined>;
    const Recognition = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (!Recognition) {
      setNote("This browser cannot listen. Type here, or use the Talk button in ARIA's window on your PC.");
      return;
    }
    const rec = new Recognition();
    let heard = "";
    rec.interimResults = true;
    rec.lang = navigator.language;
    rec.onresult = (event) => {
      heard = Array.from(event.results, (r) => r[0].transcript).join("");
      setText(heard);
    };
    rec.onerror = (event) =>
      setNote(
        event.error === "not-allowed"
          ? "The browser blocked the microphone. On a phone it only works over a secure (https) address."
          : "I did not catch that.",
      );
    rec.onend = () => {
      setListening(false);
      void ask(heard, true);
    };
    recognition.current = rec;
    setNote("");
    setListening(true);
    rec.start();
  }

  return (
    <section aria-label="Talk to ARIA" className={PANEL}>
      <h2 className="mb-3 font-medium">Talk to ARIA</h2>
      <div aria-live="polite" className="mb-3 min-h-24 space-y-2 text-sm">
        {asked && <p className="text-zinc-400">You: {asked}</p>}
        {thinking && !reply && <p className="text-zinc-500">Thinking…</p>}
        {reply && <p className="whitespace-pre-wrap text-zinc-100">{reply}</p>}
        {note && <p className="text-amber-300">{note}</p>}
        {!asked && !note && (
          <p className="text-zinc-500">
            Try &quot;What are my priorities today?&quot; or &quot;Open Notepad and write a greeting&quot;.
          </p>
        )}
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void ask(text, false);
        }}
      >
        <button
          type="button"
          aria-pressed={listening}
          aria-label={listening ? "Stop listening" : "Speak"}
          className={`${BUTTON} ${listening ? "border-amber-400/60 bg-amber-400/15 text-amber-200" : ""}`}
          onClick={listen}
        >
          <Mic size={16} aria-hidden />
        </button>
        <input
          aria-label="Message to ARIA"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={listening ? "Listening…" : "Ask or tell her something"}
          className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm"
        />
        <button type="submit" aria-label="Send" className={BUTTON} disabled={thinking || !text.trim()}>
          <Send size={16} aria-hidden />
        </button>
      </form>
      <p className="mt-2 text-xs text-zinc-500">
        This microphone uses your browser&apos;s speech service. The Talk button in
        ARIA&apos;s own window on your PC does not: there, no sound leaves the computer.
      </p>
    </section>
  );
}

function Doing({ computer }: { computer: ComputerOverview | null }) {
  const task = computer?.tasks.find((t) => !FINISHED.includes(t.state));
  const last = computer?.tasks.find((t) => FINISHED.includes(t.state));
  return (
    <section aria-label="On your PC" className={PANEL}>
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-medium">On your PC</h2>
        <Link href="/computer" className="text-xs text-cyan-300 hover:underline">
          Open
        </Link>
      </div>
      {!computer && <p className="text-sm text-zinc-500">—</p>}
      {computer?.devices.length === 0 && <p className="text-sm text-zinc-500">No PC is paired yet.</p>}
      <ul className="space-y-1 text-sm">
        {computer?.devices.map((d) => (
          <li key={d.id} className="flex flex-wrap justify-between gap-2">
            <span>{d.name}</span>
            <span className={d.status.listening ? "text-amber-300" : "text-zinc-400"}>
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
        <div className="mt-3 rounded-lg bg-black/20 p-3 text-sm">
          <p>{task.objective}</p>
          <p className="text-amber-200">{STATE_LABEL[task.state]}</p>
          {task.current_step && (
            <p className="text-xs text-zinc-400">
              {describeStep(task.current_step.step, task.current_step.target)}
            </p>
          )}
        </div>
      ) : (
        last && (
          <p className="mt-3 text-xs text-zinc-500">
            Last: {last.objective} ({STATE_LABEL[last.state].toLowerCase()})
          </p>
        )
      )}
    </section>
  );
}

function Attention({ insights, tasks }: { insights: Insight[] | null; tasks: Task[] | null }) {
  const due = (tasks ?? [])
    .filter((t) => t.due_at)
    .sort((a, b) => (a.due_at! < b.due_at! ? -1 : 1))
    .slice(0, 4);
  return (
    <section aria-label="Needs attention" className={PANEL}>
      <h2 className="mb-3 font-medium">Needs attention</h2>
      {(insights === null || tasks === null) && (
        <p className="text-sm text-amber-300">
          {insights === null && tasks === null ? "This" : tasks === null ? "Your tasks" : "ARIA's notices"} could not
          be loaded.
        </p>
      )}
      {tasks !== null && insights?.length === 0 && due.length === 0 && <p className="text-sm text-zinc-500">Nothing right now.</p>}
      <ul className="space-y-2 text-sm">
        {insights?.slice(0, 5).map((i) => (
          <li key={i.id}>
            <Link href={i.link || "/activity"} className="hover:underline">
              <span className={i.severity === "urgent" ? "text-red-300" : ""}>{i.title}</span>
            </Link>
            <p className="text-xs text-zinc-500">{i.detail}</p>
          </li>
        ))}
        {due.map((t) => (
          <li key={t.id} className="flex justify-between gap-3">
            <Link href="/tasks" className="hover:underline">
              {t.title}
            </Link>
            <span className="shrink-0 text-xs text-zinc-500">{new Date(t.due_at!).toLocaleString()}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

const STREAM: Record<StreamState, string> = {
  connecting: "connecting",
  live: "live",
  stale: "not updating",
  unauthorized: "sign in again",
  closed: "closed",
};

function Live({ events, stream }: { events: AriaLiveEvent[]; stream: StreamState }) {
  const [explanation, setExplanation] = useState<JarvisExplanation | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function explain(event: AriaLiveEvent) {
    try {
      setExplanation(await api.getJarvisExplanation(event.correlation_id || event.id));
    } catch (err) {
      const text = message(err);
      setError(
        /not found|No recorded/i.test(text)
          ? `ARIA has no recorded decision, delivery or audit trail for "${event.summary}".`
          : `The explanation could not be loaded: ${text}`,
      );
    }
  }

  return (
    <section aria-label="Live activity" className={PANEL}>
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-medium">Live activity</h2>
        <span className={`text-xs ${stream === "live" ? "text-emerald-300" : "text-amber-300"}`}>{STREAM[stream]}</span>
      </div>
      {events.length === 0 && (
        <p className="text-sm text-zinc-500">
          {stream === "live" ? "Nothing has happened since ARIA started." : "Not connected to ARIA's live feed."}
        </p>
      )}
      <ul className="max-h-64 space-y-1 overflow-y-auto text-xs">
        {events.map((event) => (
          <li key={event.id}>
            <button
              className="flex w-full gap-2 rounded p-1.5 text-left hover:bg-white/5"
              title="Why did ARIA do this?"
              onClick={() => explain(event)}
            >
              <span className="shrink-0 text-zinc-500">{new Date(event.timestamp).toLocaleTimeString()}</span>
              <span>{event.summary || event.type.replaceAll("_", " ")}</span>
            </button>
          </li>
        ))}
      </ul>
      {(explanation || error) && (
        <Explanation
          explanation={explanation}
          error={error}
          onClose={() => {
            setExplanation(null);
            setError(null);
          }}
        />
      )}
    </section>
  );
}
