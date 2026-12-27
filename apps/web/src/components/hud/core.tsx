/**
 * ARIA's core. Nothing on it is decoration that pretends to be information:
 *
 *   outer dial   today, midnight at the top; the lit part has passed
 *   its bars     what she did, at the time she did it
 *   segments     one per system she depends on, amber when it is not working
 *                (these and the bars keep their colour; the rest shows her state)
 *   inner bars   the sound on the line right now, flat when there is none
 *
 * Drawn on one small canvas at 24 frames a second, so it stays cheap on a
 * laptop without its own graphics card. The browser pauses it in a hidden tab.
 */
"use client";

import { useEffect, useRef } from "react";

import type { AriaLiveEvent } from "@/lib/api";

export type CoreMode =
  | "offline"
  | "stopped"
  | "paused"
  | "ready"
  | "connecting"
  | "listening"
  | "thinking"
  | "speaking"
  | "working";

type Rgb = [number, number, number];
const CYAN: Rgb = [99, 226, 247];
const AMBER: Rgb = [255, 170, 76];
const RED: Rgb = [255, 92, 92];
const GREY: Rgb = [120, 150, 168];
const COLOUR: Record<CoreMode, Rgb> = {
  offline: GREY,
  stopped: RED,
  paused: GREY,
  ready: CYAN,
  connecting: CYAN,
  listening: AMBER,
  thinking: CYAN,
  speaking: CYAN,
  working: CYAN,
};
// How fast the turning arcs go, in turns a second. Still when she is not doing anything.
const TURN: Partial<Record<CoreMode, number>> = { connecting: 0.5, thinking: 0.5, working: 0.2 };

const FRAME_MS = 1000 / 24;
const SLOTS = 96; // quarter hours in a day
const BARS = 72;
const FULL = Math.PI * 2;

export type System = { name: string; ok: boolean | null; detail: string };

/** How many things she did in each quarter hour of today, and the worst of them. */
export function today(events: AriaLiveEvent[], now: Date) {
  const slots = Array.from({ length: SLOTS }, () => ({ count: 0, bad: false }));
  for (const event of events) {
    const at = new Date(event.timestamp);
    if (at.toDateString() !== now.toDateString()) continue;
    const slot = slots[at.getHours() * 4 + Math.floor(at.getMinutes() / 15)];
    slot.count++;
    slot.bad ||= event.status === "error" || event.status === "warning";
  }
  return slots;
}

type Props = {
  mode: CoreMode;
  systems: System[];
  events: AriaLiveEvent[];
  meter: () => AnalyserNode | null;
};

export function Core(props: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  useEffect(() => {
    latest.current = props;
  });

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (!el || !ctx) return;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const levels = new Float32Array(BARS / 2);
    const colour: Rgb = [...COLOUR[latest.current.mode]];
    const began = performance.now();
    let heard = new Uint8Array(0);
    let turned = 0;
    let last = 0;
    let frame = 0;

    const draw = (time: number) => {
      frame = requestAnimationFrame(draw);
      if (time - last < (still ? 500 : FRAME_MS)) return;
      const passed = Math.min(0.1, (time - last) / 1000);
      last = time;
      const { mode, systems, events, meter } = latest.current;

      const size = el.clientWidth;
      const scale = Math.min(2, window.devicePixelRatio || 1);
      if (el.width !== Math.round(size * scale)) el.width = el.height = Math.round(size * scale);
      const R = size / 2;
      ctx.setTransform(scale, 0, 0, scale, R * scale, R * scale);
      ctx.clearRect(-R, -R, size, size);

      COLOUR[mode].forEach((c, i) => (colour[i] += (c - colour[i]) * (still ? 1 : 0.15)));
      const ink = (alpha: number, c: Rgb = colour) => `rgba(${c.map(Math.round).join(",")},${alpha})`;
      const ray = (angle: number, from: number, to: number) => {
        const x = Math.sin(angle);
        const y = -Math.cos(angle);
        ctx.beginPath();
        ctx.moveTo(x * from * R, y * from * R);
        ctx.lineTo(x * to * R, y * to * R);
        ctx.stroke();
      };
      const arc = (radius: number, from: number, to: number) => {
        ctx.beginPath();
        ctx.arc(0, 0, radius * R, from - FULL / 4, to - FULL / 4);
        ctx.stroke();
      };
      // The dial lights up from midnight to now when the page opens.
      const opened = still ? 1 : Math.min(1, (time - began) / 900);

      // Today
      const now = new Date();
      const gone = (now.getHours() + now.getMinutes() / 60) / 24;
      today(events, now).forEach(({ count, bad }, i) => {
        const at = i / SLOTS;
        const hour = i % 4 === 0;
        ctx.lineWidth = hour ? 1.5 : 1;
        ctx.strokeStyle = ink(at <= gone * opened ? (hour ? 0.85 : 0.5) : 0.16);
        ray(at * FULL, hour ? 0.845 : 0.86, 0.885);
        if (count) {
          ctx.lineWidth = Math.max(2.5, R * 0.022);
          ctx.strokeStyle = ink(mode === "offline" ? 0.4 : 0.95, bad ? AMBER : CYAN);
          ray((at + 0.5 / SLOTS) * FULL, 0.91, 0.93 + 0.014 * Math.min(5, count));
        }
      });
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#f3fafd";
      ray(gone * opened * FULL, 0.82, 0.9);

      ctx.fillStyle = ink(0.7);
      ctx.font = `500 ${Math.max(9, R * 0.055)}px ${getComputedStyle(el).fontFamily}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ["00", "06", "12", "18"].forEach((text, i) => {
        const angle = (i / 4) * FULL;
        ctx.fillText(text, Math.sin(angle) * 0.775 * R, -Math.cos(angle) * 0.775 * R);
      });

      // What she depends on
      ctx.lineWidth = Math.max(3, R * 0.024);
      systems.forEach(({ ok }, i) => {
        const part = FULL / systems.length;
        ctx.strokeStyle = ok === null ? ink(0.15) : ink(ok ? 0.6 : 1, ok ? CYAN : AMBER);
        arc(0.69, i * part + 0.05, (i + 1) * part - 0.05);
      });

      // Busy
      turned += still ? 0 : (TURN[mode] ?? 0) * passed * FULL;
      if (TURN[mode]) {
        ctx.lineWidth = 2;
        ctx.strokeStyle = ink(0.95);
        for (let i = 0; i < 3; i++) arc(0.635, turned + (i * FULL) / 3, turned + (i * FULL) / 3 + 0.9);
      }

      // The sound on the line
      const source = meter();
      if (source) {
        if (heard.length !== source.frequencyBinCount) heard = new Uint8Array(source.frequencyBinCount);
        source.getByteFrequencyData(heard);
      }
      ctx.lineWidth = Math.max(1.5, R * 0.014);
      ctx.strokeStyle = ink(source ? 0.9 : 0.35);
      for (let i = 0; i < BARS; i++) {
        const j = i < BARS / 2 ? i : BARS - 1 - i; // the same on both sides
        if (i < BARS / 2) levels[j] += ((source ? heard[j + 1] / 255 : 0) - levels[j]) * 0.5;
        ray(((i + 0.5) / BARS) * FULL, 0.455, 0.465 + 0.14 * levels[j]);
      }

      // The heart: it breathes when she is on, and is still when she is not.
      const alive = !still && mode !== "offline" && mode !== "stopped" && mode !== "paused";
      const breath = alive ? 0.5 + 0.5 * Math.sin((time / 4000) * FULL) : 0.3;
      const glow = ctx.createRadialGradient(0, 0, 0, 0, 0, 0.44 * R);
      glow.addColorStop(0, ink(0.3 + 0.12 * breath));
      glow.addColorStop(0.7, ink(0.1 + 0.06 * breath));
      glow.addColorStop(1, ink(0.02));
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(0, 0, 0.42 * R, 0, FULL);
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = ink(0.8);
      arc(0.42, 0, FULL);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, []);

  return <canvas ref={canvas} aria-hidden className="absolute inset-0 h-full w-full font-display" />;
}
