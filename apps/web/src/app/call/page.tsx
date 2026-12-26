/**
 * Call ARIA — tap once, then talk. She answers aloud and listens again until
 * he hangs up. The microphone is open only during a call, and the page says so.
 */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { OctagonX, Phone, PhoneOff } from "lucide-react";

import { api } from "@/lib/api";
import { Listener, type Microphone, openMicrophone, Speaker, toWav } from "@/lib/call";

type Phase = "off" | "connecting" | "listening" | "thinking" | "speaking";
type Said = { who: "You" | "ARIA"; text: string };

const LABEL: Record<Phase, string> = {
  off: "Not in a call",
  connecting: "Connecting…",
  listening: "Listening. The microphone is on",
  thinking: "Thinking…",
  speaking: "Speaking. Tap to interrupt her",
};
const ASK: [string, string][] = [
  ["My report", "Give me my report"],
  ["My bots", "How are my bots doing?"],
  ["My tasks", "What are my tasks and deadlines?"],
];
const BUTTON = "rounded-lg border border-white/10 px-4 py-2 text-sm hover:bg-white/5 disabled:opacity-40";

const canHear = () => typeof navigator !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia);
const problem = (err: unknown) =>
  err instanceof DOMException && err.name === "NotAllowedError"
    ? "The microphone is blocked for this page. Allow it in the browser and call again."
    : err instanceof Error
      ? err.message
      : String(err);

export default function CallPage() {
  const [phase, setPhaseState] = useState<Phase>("off");
  const [log, setLog] = useState<Said[]>([]);
  const [note, setNote] = useState("");
  const phaseNow = useRef<Phase>("off");
  const line = useRef<{ context: AudioContext; speaker: Speaker; listener: Listener; mic?: Microphone } | null>(null);
  const request = useRef<AbortController | null>(null);
  const conversation = useRef("");
  const screen = useRef<{ release: () => Promise<void> } | null>(null);

  const setPhase = useCallback((next: Phase) => {
    phaseNow.current = next;
    setPhaseState(next);
  }, []);

  const hangUp = useCallback(() => {
    request.current?.abort();
    request.current = null;
    line.current?.speaker.hush();
    line.current?.mic?.close();
    void line.current?.context.close();
    line.current = null;
    void screen.current?.release().catch(() => {});
    screen.current = null;
    setPhase("off");
  }, [setPhase]);

  useEffect(() => hangUp, [hangUp]);

  /** Back to him: listen if there is a microphone, else the call is over. */
  const yourTurn = useCallback(() => {
    if (!line.current) return;
    line.current.listener.reset();
    if (line.current.mic) setPhase("listening");
    else hangUp();
  }, [hangUp, setPhase]);

  const ask = useCallback(
    async (what: { text?: string; audio_base64?: string }) => {
      const now = line.current;
      if (!now) return;
      request.current?.abort();
      now.speaker.hush();
      const mine = new AbortController();
      request.current = mine;
      setNote("");
      setPhase("thinking");
      try {
        for await (const item of api.voiceTurn({ ...what, conversation_id: conversation.current }, mine.signal)) {
          if (mine.signal.aborted) return;
          if (item.heard !== undefined) {
            conversation.current = item.conversation ?? "";
            if (item.heard) setLog((l) => [...l, { who: "You", text: item.heard! }]);
          }
          if (item.say) {
            const text = item.say;
            setLog((l) => {
              const last = l.at(-1);
              return last?.who === "ARIA" ? [...l.slice(0, -1), { who: "ARIA", text: `${last.text} ${text}` }] : [...l, { who: "ARIA", text }];
            });
            if (item.audio) now.speaker.say(item.audio, () => !mine.signal.aborted && setPhase("speaking"));
            else setNote("Her voice is not working right now, so read her answer here.");
          }
        }
        await now.speaker.finished();
      } catch (err) {
        if (mine.signal.aborted) return;
        setNote(problem(err));
      }
      if (request.current === mine) yourTurn();
    },
    [setPhase, yourTurn],
  );

  async function call(first?: string) {
    if (line.current) {
      if (first) void ask({ text: first });
      return;
    }
    setNote("");
    setPhase("connecting");
    // Made inside the tap: a phone does not let a page make sound otherwise.
    const context = new AudioContext();
    const mine = { context, speaker: new Speaker(context), listener: new Listener(context.sampleRate) };
    line.current = mine;
    void context.resume();
    void api.voiceWarm().catch(() => {}); // only for speed; a real problem shows in the first answer
    if (canHear()) {
      try {
        const mic = await openMicrophone(context, (block) => {
          if (phaseNow.current !== "listening") return;
          const said = mine.listener.feed(block);
          if (said) void ask({ audio_base64: toWav(said, context.sampleRate) });
        });
        if (line.current !== mine) return mic.close(); // he hung up while the browser was asking him
        line.current.mic = mic;
      } catch (err) {
        if (line.current !== mine) return;
        if (!first) hangUp();
        setNote(problem(err));
        if (!first) return;
      }
    } else if (!first) {
      hangUp();
      setNote("This address cannot use the microphone. The buttons below still work, and the Phone page shows how to open ARIA securely.");
      return;
    }
    const lock = (navigator as unknown as { wakeLock?: { request: (t: "screen") => Promise<{ release: () => Promise<void> }> } }).wakeLock;
    screen.current = (await lock?.request("screen").catch(() => null)) ?? null;
    if (first) void ask({ text: first });
    else yourTurn();
  }

  function interrupt() {
    request.current?.abort();
    line.current?.speaker.hush();
    yourTurn();
  }

  const on = phase !== "off";
  return (
    <div className="mx-auto flex max-w-xl flex-col items-center gap-6 py-4 text-center">
      <h1 className="text-2xl font-semibold">Call ARIA</h1>
      <button
        type="button"
        onClick={phase === "speaking" || phase === "thinking" ? interrupt : on ? undefined : () => void call()}
        aria-label={on ? LABEL[phase] : "Call ARIA"}
        className={`flex h-40 w-40 items-center justify-center rounded-full border-2 transition-colors ${
          phase === "listening"
            ? "border-amber-400 bg-amber-400/15 text-amber-200"
            : on
              ? "border-cyan-400 bg-cyan-400/15 text-cyan-200"
              : "border-emerald-400 bg-emerald-400/15 text-emerald-200 hover:bg-emerald-400/25"
        }`}
      >
        <Phone size={56} aria-hidden />
      </button>
      <p role="status" className="text-sm text-zinc-300">{LABEL[phase]}</p>
      {on && (
        <button type="button" onClick={hangUp} className={`${BUTTON} flex items-center gap-2 border-red-400/40 text-red-300`}>
          <PhoneOff size={16} aria-hidden /> Hang up
        </button>
      )}

      <div className="flex flex-wrap justify-center gap-2">
        {ASK.map(([label, words]) => (
          <button key={label} type="button" className={BUTTON} disabled={phase === "connecting"} onClick={() => void call(words)}>
            {label}
          </button>
        ))}
      </div>

      {note && <p role="alert" className="text-sm text-amber-300">{note}</p>}

      <div aria-live="polite" className="w-full space-y-3 text-left text-sm">
        {log.map((said, i) => (
          <p key={i} className={said.who === "You" ? "text-zinc-400" : "text-zinc-100"}>
            <span className="font-medium">{said.who}:</span> {said.text}
          </p>
        ))}
      </div>

      <button
        type="button"
        className={`${BUTTON} flex items-center gap-2 border-red-400/40 text-red-300`}
        onClick={async () => {
          hangUp();
          try {
            await api.waEmergencyStop();
            setNote("Stopped. ARIA will not send anything or touch your PC until you clear it.");
          } catch (err) {
            setNote(`She was NOT stopped: ${problem(err)}`);
          }
        }}
      >
        <OctagonX size={16} aria-hidden /> Emergency stop
      </button>
      <p className="text-xs text-zinc-500">
        Your voice goes to your own PC and is turned into words there. No recording is kept. The words go to Claude to be
        answered. On your phone, open this from the <Link href="/connect" className="underline">Phone</Link> page.
      </p>
    </div>
  );
}
