/**
 * Call ARIA — tap once, then talk. She answers aloud and listens again until
 * he hangs up. The microphone is open only during a call, and the page says so.
 */
"use client";

import Link from "next/link";
import { OctagonX, Phone, PhoneOff } from "lucide-react";

import { api } from "@/lib/api";
import { CALL_LABEL, problem, useCall } from "@/lib/use-call";

const ASK: [string, string][] = [
  ["My report", "Give me my report"],
  ["My bots", "How are my bots doing?"],
  ["My tasks", "What are my tasks and deadlines?"],
];
const BUTTON = "rounded-lg border border-white/10 px-4 py-2 text-sm hover:bg-white/5 disabled:opacity-40";

export default function CallPage() {
  const { phase, log, note, setNote, call, interrupt, hangUp } = useCall();
  const on = phase !== "off";
  return (
    <div className="mx-auto flex max-w-xl flex-col items-center gap-6 py-4 text-center">
      <h1 className="text-2xl font-semibold">Call ARIA</h1>
      <button
        type="button"
        onClick={phase === "speaking" || phase === "thinking" ? interrupt : on ? undefined : () => void call()}
        aria-label={on ? CALL_LABEL[phase] : "Call ARIA"}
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
      <p role="status" className="text-sm text-zinc-300">{CALL_LABEL[phase]}</p>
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
