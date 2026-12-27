/**
 * A spoken conversation with ARIA, for any page that offers one. The microphone
 * is open only between call() and hangUp(), or until the page is left.
 */
"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";
import { Listener, type Microphone, openMicrophone, Speaker, toWav } from "@/lib/call";

export type Phase = "off" | "connecting" | "listening" | "thinking" | "speaking";
export type Said = { who: "You" | "ARIA"; text: string };
type Line = { context: AudioContext; meter: AnalyserNode; speaker: Speaker; listener: Listener; mic?: Microphone };

export const CALL_LABEL: Record<Phase, string> = {
  off: "Not in a call",
  connecting: "Connecting…",
  listening: "Listening. The microphone is on",
  thinking: "Thinking…",
  speaking: "Speaking. Tap to interrupt her",
};
const canHear = () => typeof navigator !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia);
export const problem = (err: unknown) =>
  err instanceof DOMException && err.name === "NotAllowedError"
    ? "The microphone is blocked for this page. Allow it in the browser and call again."
    : err instanceof Error
      ? err.message
      : String(err);

export function useCall() {
  const [phase, setPhaseState] = useState<Phase>("off");
  const [log, setLog] = useState<Said[]>([]);
  const [note, setNote] = useState("");
  const phaseNow = useRef<Phase>("off");
  const line = useRef<Line | null>(null);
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
    const meter = context.createAnalyser();
    meter.fftSize = 512;
    const mine: Line = { context, meter, speaker: new Speaker(context, meter), listener: new Listener(context.sampleRate) };
    line.current = mine;
    void context.resume();
    void api.voiceWarm().catch(() => {}); // only for speed; a real problem shows in the first answer
    if (canHear()) {
      try {
        const mic = await openMicrophone(context, (block) => {
          if (phaseNow.current !== "listening") return;
          const said = mine.listener.feed(block);
          if (said) void ask({ audio_base64: toWav(said, context.sampleRate) });
        }, meter);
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
      setNote("This address cannot use the microphone. You can still use the buttons, and the Phone page shows how to open ARIA securely.");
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

  /** The sound on the line right now, his or hers. Null when there is no call. */
  const meter = useCallback(() => line.current?.meter ?? null, []);

  return { phase, log, setLog, note, setNote, conversation, call, interrupt, hangUp, meter };
}
