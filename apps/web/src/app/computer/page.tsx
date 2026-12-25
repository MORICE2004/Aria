/**
 * Computer — ARIA working on MORICE's PC, step by step, and how to stop her.
 *
 * Everything here comes from the API; nothing is estimated. A task only says
 * "completed" when the API saw proof on the screen, and that proof is shown.
 */
"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, EyeOff, MonitorOff, OctagonX, Play } from "lucide-react";

import {
  api,
  type ComputerCommand,
  type ComputerDevice,
  type ComputerOverview,
  type ComputerTask,
} from "@/lib/api";
import { describeStep, FINISHED, STATE_LABEL } from "./describe";

const TONE: Record<string, string> = {
  completed: "text-emerald-300",
  failed: "text-red-300",
  cancelled: "text-zinc-400",
  awaiting_approval: "text-amber-300",
  awaiting_information: "text-amber-300",
  paused: "text-amber-300",
};

const BUTTON =
  "rounded-lg border border-white/10 px-3 py-1.5 text-xs hover:bg-white/5 disabled:opacity-40";

export default function ComputerPage() {
  const [data, setData] = useState<ComputerOverview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api.computer());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "ARIA cannot be reached");
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(load, 0);
    const timer = setInterval(load, 1500);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [load]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      await load();
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not work");
      return false;
    } finally {
      setBusy(false);
    }
  }

  const devices = data?.devices ?? [];
  const device = devices.find((d) => d.online) ?? devices[0];

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-4 md:p-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Computer</h1>
          <p className="mt-1 text-sm text-zinc-400">
            ARIA works in one allowed window at a time. Touch the mouse or keyboard and she lets go.
          </p>
        </div>
        {data?.emergency_stop ? (
          <button
            className={BUTTON}
            disabled={busy}
            onClick={() => run(() => api.waSetAutonomy({ emergency_stop: false }))}
          >
            Clear emergency stop
          </button>
        ) : (
          <button
            className="flex items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-semibold text-white hover:bg-red-500"
            onClick={() => run(() => api.waEmergencyStop())}
          >
            <OctagonX size={16} aria-hidden /> Stop everything
          </button>
        )}
      </header>

      {error && (
        <p role="alert" className="rounded-lg bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </p>
      )}
      {data?.emergency_stop && (
        <p role="status" className="rounded-lg bg-red-500/10 px-4 py-3 text-sm text-red-200">
          Emergency stop is on. ARIA cannot use the PC, send messages or run workflows. Clearing it does not
          restart anything: resume each task yourself.
        </p>
      )}

      {data && (
        <>
          <DeviceCard device={device} busy={busy} run={run} />
          {device && <NewTask device={device} stopped={data.emergency_stop} busy={busy} run={run} />}
          <section aria-label="Tasks" className="space-y-4">
            {data.tasks.length === 0 && <p className="text-sm text-zinc-500">No tasks yet.</p>}
            {data.tasks.map((task) => (
              <TaskCard key={task.id} task={task} busy={busy} run={run} />
            ))}
          </section>
        </>
      )}
    </div>
  );
}

type Run = (action: () => Promise<unknown>) => Promise<boolean>;

function DeviceCard({ device, busy, run }: { device?: ComputerDevice; busy: boolean; run: Run }) {
  const [code, setCode] = useState("");
  const [watching, setWatching] = useState(false);

  const newCode = () => run(async () => setCode((await api.computerPairingCode()).code));
  const pairing = code && (
    <p className="mt-3 text-sm">
      In the ARIA panel on your PC press <strong>Pair this PC</strong> and enter{" "}
      <code className="rounded bg-white/10 px-2 py-1 text-lg tracking-widest">{code}</code>
      <span className="ml-2 text-zinc-500">Works once, for 5 minutes.</span>
    </p>
  );

  if (!device) {
    return (
      <section className="glass rounded-xl p-5">
        <h2 className="font-medium">No PC is paired</h2>
        <p className="mt-1 text-sm text-zinc-400">
          Double-click <code>start-companion.cmd</code> in ARIA&apos;s folder on the PC, then get a code here.
        </p>
        <button className={`${BUTTON} mt-3`} disabled={busy} onClick={newCode}>
          Get a pairing code
        </button>
        {pairing}
      </section>
    );
  }

  const state = !device.online
    ? "Offline, asleep, or the companion is not running"
    : device.status.controlling
      ? "ARIA is in control"
      : device.status.observing
        ? "Switched on, waiting for a task"
        : "Connected, but ARIA is switched off in the panel on the PC";

  return (
    <section className="glass rounded-xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-medium">{device.name}</h2>
          <p className="text-sm text-zinc-400">{state}</p>
          <p className="mt-1 text-xs text-zinc-500">
            Apps this PC allows: {device.apps.join(", ") || "none"}. Change them in the panel on the PC.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            className={`${BUTTON} flex items-center gap-1.5`}
            disabled={!device.online || !device.status.observing}
            aria-pressed={watching}
            onClick={() => setWatching(!watching)}
          >
            {watching ? <EyeOff size={14} aria-hidden /> : <Eye size={14} aria-hidden />}
            {watching ? "Stop watching" : "Watch"}
          </button>
          <button className={BUTTON} disabled={busy} onClick={newCode}>
            Pair another
          </button>
          <button
            className={BUTTON}
            disabled={busy}
            onClick={() => {
              if (window.confirm(`Remove ${device.name}? It must be paired again to be used.`)) {
                run(() => api.computerRemoveDevice(device.id));
              }
            }}
          >
            Remove
          </button>
        </div>
      </div>
      {pairing}
      {watching && device.online && device.status.observing && <Preview deviceId={device.id} />}
    </section>
  );
}

function Preview({ deviceId }: { deviceId: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const current = useRef<string | null>(null);

  useEffect(() => {
    let live = true;
    const show = (next: string | null) => {
      if (current.current) URL.revokeObjectURL(current.current);
      current.current = next;
      setUrl(next);
    };
    const tick = async () => {
      const blob = await api.computerPreview(deviceId).catch(() => null);
      if (live) show(blob ? URL.createObjectURL(blob) : null);
    };
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, 2000);
    return () => {
      live = false;
      clearTimeout(first);
      clearInterval(timer);
      if (current.current) URL.revokeObjectURL(current.current);
      current.current = null;
    };
  }, [deviceId]);

  return url ? (
    // A short-lived blob; next/image has nothing to optimise here.
    // eslint-disable-next-line @next/next/no-img-element
    <img src={url} alt="The window ARIA is using" className="mt-4 w-full rounded-lg border border-white/10" />
  ) : (
    <p className="mt-4 flex items-center gap-2 text-sm text-zinc-500">
      <MonitorOff size={16} aria-hidden /> Nothing to show. Only an allowed window that is in front, with no
      password field, is ever shown.
    </p>
  );
}

function NewTask({
  device,
  stopped,
  busy,
  run,
}: {
  device: ComputerDevice;
  stopped: boolean;
  busy: boolean;
  run: Run;
}) {
  const [objective, setObjective] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  // The same key until it succeeds, so a retry after a lost reply is not a second task.
  const key = useRef("");
  const apps = chosen.filter((a) => device.apps.includes(a));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    key.current ||= Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16)).join("");
    if (await run(() => api.computerStart(objective.trim(), apps, key.current))) {
      key.current = "";
      setObjective("");
    }
  }

  return (
    <form onSubmit={submit} className="glass space-y-3 rounded-xl p-5">
      <label htmlFor="objective" className="font-medium">
        What should ARIA do?
      </label>
      <textarea
        id="objective"
        rows={2}
        value={objective}
        onChange={(e) => setObjective(e.target.value)}
        placeholder="Open Notepad and write a short greeting"
        className="w-full rounded-lg border border-white/10 bg-black/20 p-3 text-sm"
      />
      <fieldset className="flex flex-wrap items-center gap-4 text-sm">
        <legend className="mb-1 text-xs text-zinc-400">Apps for this task</legend>
        {device.apps.map((app) => (
          <label key={app} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={chosen.includes(app)}
              onChange={() =>
                setChosen(chosen.includes(app) ? chosen.filter((a) => a !== app) : [...chosen, app])
              }
            />
            {app}
          </label>
        ))}
      </fieldset>
      <button
        type="submit"
        disabled={busy || stopped || objective.trim().length < 3 || apps.length === 0}
        className="flex items-center gap-2 rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-black disabled:opacity-40"
      >
        <Play size={14} aria-hidden /> Start
      </button>
    </form>
  );
}

function TaskCard({ task, busy, run }: { task: ComputerTask; busy: boolean; run: Run }) {
  const [answer, setAnswer] = useState("");
  const send = (command: ComputerCommand, text = "") =>
    run(() => api.computerControl(task.id, command, text));
  const done = FINISHED.includes(task.state);

  return (
    <article className="glass rounded-xl p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-medium">{task.objective}</h3>
          <p className={`text-sm ${TONE[task.state] ?? "text-cyan-300"}`}>
            {STATE_LABEL[task.state]}
            {task.state_reason && `: ${task.state_reason}`}
          </p>
        </div>
        {!done && (
          <div className="flex gap-2">
            {task.state === "paused" && (
              <button className={BUTTON} disabled={busy} onClick={() => send("resume")}>
                Resume
              </button>
            )}
            {["ready", "executing", "verifying"].includes(task.state) && (
              <button className={BUTTON} disabled={busy} onClick={() => send("pause")}>
                Pause
              </button>
            )}
            <button className={BUTTON} disabled={busy} onClick={() => send("cancel")}>
              Cancel
            </button>
          </div>
        )}
      </div>

      {task.state === "awaiting_approval" && task.current_step && (
        <div className="mt-3 rounded-lg bg-amber-500/10 p-3 text-sm">
          <p>
            ARIA wants to: <strong>{describeStep(task.current_step.step, task.current_step.target)}</strong>
          </p>
          <div className="mt-2 flex gap-2">
            <button className={BUTTON} disabled={busy} onClick={() => send("approve")}>
              Allow this once
            </button>
            <button className={BUTTON} disabled={busy} onClick={() => send("deny")}>
              Do not do this
            </button>
          </div>
        </div>
      )}

      {task.state === "awaiting_information" && (
        <form
          className="mt-3 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            send("answer", answer).then((ok) => ok && setAnswer(""));
          }}
        >
          <input
            aria-label="Your answer"
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            className="flex-1 rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm"
          />
          <button className={BUTTON} disabled={busy || !answer.trim()}>
            Answer
          </button>
        </form>
      )}

      {task.result && <p className="mt-3 whitespace-pre-wrap text-sm text-zinc-200">{task.result}</p>}
      {task.verification && <p className="mt-1 text-xs text-emerald-300">Checked. {task.verification}</p>}

      {task.history.length > 0 && (
        <details className="mt-3 text-sm" open={!done}>
          <summary className="cursor-pointer text-xs text-zinc-400">
            {task.history.length} of at most {task.step_limit} steps
          </summary>
          <ol className="mt-2 space-y-1">
            {task.history.map((entry, i) => (
              <li key={`${entry.at}-${i}`} className="flex gap-2 text-xs">
                <span className={entry.outcome === "ok" ? "text-emerald-300" : "text-amber-300"}>
                  {entry.outcome}
                </span>
                <span className="text-zinc-300">{describeStep(entry.step)}</span>
                <span className="text-zinc-500">{entry.detail}</span>
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  );
}
