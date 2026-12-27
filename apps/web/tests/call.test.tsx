/** The call page: it hears one thing at a time, and never says it did what it did not. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import CallPage from "@/app/call/page";
import { api, type VoiceItem } from "@/lib/api";
import * as sound from "@/lib/call";
import { Listener, toWav } from "@/lib/call";

const RATE = 48000;
const block = (level: number) => Float32Array.from({ length: 2048 }, (_, i) => level * Math.SQRT2 * Math.sin(i / 5));
const feed = (listener: Listener, level: number, seconds: number) => {
  for (let i = 0; i < (seconds * RATE) / 2048; i++) {
    const said = listener.feed(block(level));
    if (said) return said;
  }
  return null;
};

// ---------- finding what he says ----------

test("one thing he says is returned once he stops, with its beginning", () => {
  const listener = new Listener(RATE);
  expect(feed(listener, 0.001, 2)).toBeNull();
  expect(feed(listener, 0.1, 1.5)).toBeNull();
  expect(feed(listener, 0.001, 0.6)).toBeNull(); // a breath in the middle of a sentence
  expect(feed(listener, 0.1, 1)).toBeNull();
  const said = feed(listener, 0.001, 2)!;
  const seconds = said.length / RATE;
  expect(seconds).toBeGreaterThan(4.2);
  expect(seconds).toBeLessThan(4.9);
  expect(feed(listener, 0.001, 3)).toBeNull();
});

test("a click is not speech, a quick yes is, and a noisy room is learned", () => {
  const listener = new Listener(RATE);
  expect(listener.feed(block(0.2))).toBeNull();
  expect(feed(listener, 0.001, 3)).toBeNull();
  feed(listener, 0.1, 0.15);
  expect(feed(listener, 0.001, 3)).not.toBeNull();
  expect(feed(listener, 0.001, 3)).toBeNull();
  feed(listener, 0.05, 60); // a loud fan
  expect(feed(listener, 0.05, 10)).toBeNull();
  expect(listener.talking).toBe(false);
  feed(listener, 0.4, 1);
  expect(feed(listener, 0.05, 2)).not.toBeNull();
});

test("the sound becomes a correct WAV file at the rate she hears", () => {
  const bytes = Uint8Array.from(atob(toWav(new Float32Array(48000).fill(0.5), RATE)), (c) => c.charCodeAt(0));
  const view = new DataView(bytes.buffer);
  expect(String.fromCharCode(...bytes.slice(0, 4))).toBe("RIFF");
  expect(view.getUint32(24, true)).toBe(16000);
  expect(view.getUint32(40, true)).toBe(32000);
  expect(bytes.length).toBe(32044);
  expect(view.getInt16(1000, true) / 0x7fff).toBeCloseTo(0.5, 2);
});

// ---------- the page ----------

let hear: (block: Float32Array) => void;
let mic: { close: ReturnType<typeof vi.fn<() => void>> };
let turns: Parameters<typeof api.voiceTurn>[0][];

function answers(...items: VoiceItem[]) {
  vi.spyOn(api, "voiceTurn").mockImplementation(async function* (turn) {
    turns.push(turn);
    yield* items;
  });
}

beforeEach(() => {
  vi.restoreAllMocks();
  turns = [];
  mic = { close: vi.fn<() => void>() };
  vi.spyOn(api, "voiceWarm").mockResolvedValue(undefined);
  vi.stubGlobal(
    "AudioContext",
    class {
      sampleRate = RATE;
      resume = async () => {};
      close = async () => {};
      createAnalyser = () => ({}); // only shows the sound
    },
  );
  Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia: vi.fn() }, configurable: true });
  vi.spyOn(sound, "openMicrophone").mockImplementation(async (_, heard) => {
    hear = heard;
    return mic;
  });
  vi.spyOn(sound.Speaker.prototype, "say").mockImplementation((_, began) => began());
  vi.spyOn(sound.Speaker.prototype, "hush").mockImplementation(() => {});
});

const speak = () => {
  for (const [level, blocks] of [[0.1, 30], [0.001, 40]]) for (let i = 0; i < blocks; i++) hear(block(level));
};

test("he talks, she answers, and she listens again in the same conversation", async () => {
  answers({ conversation: "c1", heard: "how are my bots" }, { say: "GoldBot is down.", audio: "x" }, { say: "Edge is flat.", audio: "x" }, { done: true });
  render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: "Call ARIA" }));
  await screen.findByText(/microphone is on/);
  speak();
  expect(await screen.findByText(/GoldBot is down. Edge is flat./)).toBeInTheDocument();
  await screen.findByText(/microphone is on/);
  speak();
  await waitFor(() => expect(turns).toHaveLength(2));
  expect(turns.map((t) => t.conversation_id)).toEqual(["", "c1"]);
  expect(turns[0].audio_base64).toBeTruthy();
});

test("hanging up closes the microphone, and so does leaving the page", async () => {
  const page = render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: "Call ARIA" }));
  fireEvent.click(await screen.findByRole("button", { name: /hang up/i }));
  expect(mic.close).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("status")).toHaveTextContent("Not in a call");
  await screen.findByRole("button", { name: "Call ARIA" });
  fireEvent.click(screen.getByRole("button", { name: "Call ARIA" }));
  await screen.findByText(/microphone is on/);
  page.unmount();
  expect(mic.close).toHaveBeenCalledTimes(2);
});

test("hanging up while the browser is still asking never leaves the microphone open", async () => {
  let allow!: () => void;
  vi.spyOn(sound, "openMicrophone").mockImplementation(() => new Promise((done) => (allow = () => done(mic))));
  render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: "Call ARIA" }));
  fireEvent.click(await screen.findByRole("button", { name: /hang up/i }));
  allow();
  await waitFor(() => expect(mic.close).toHaveBeenCalled());
  expect(screen.getByRole("status")).toHaveTextContent("Not in a call");
});

test("without a microphone the report can still be heard", async () => {
  Object.defineProperty(navigator, "mediaDevices", { value: undefined, configurable: true });
  answers({ conversation: "c1", heard: "Give me my report" }, { say: "All well.", audio: "x" }, { done: true });
  render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: "Call ARIA" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("cannot use the microphone");
  fireEvent.click(screen.getByRole("button", { name: "My report" }));
  expect(await screen.findByText(/All well./)).toBeInTheDocument();
  expect(turns).toEqual([{ text: "Give me my report", conversation_id: "" }]);
});

test("a failed answer is said to have failed", async () => {
  vi.spyOn(api, "voiceTurn").mockImplementation(async function* () {
    yield { conversation: "c1", heard: "hello" };
    throw new Error("The line dropped before she finished.");
  });
  render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: "My bots" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("line dropped");
});

test("the emergency stop on this page is the real one, and admits when it did not work", async () => {
  const stop = vi.spyOn(api, "waEmergencyStop").mockRejectedValueOnce(new Error("API error 500"));
  render(<CallPage />);
  fireEvent.click(screen.getByRole("button", { name: /emergency stop/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("NOT stopped");
  expect(stop).toHaveBeenCalled();
});

test("an answer cut off on the way is an error, not a short answer", async () => {
  vi.stubGlobal("fetch", async () => new Response('{"heard":"hi"}\n{"say":"One.","audio":null}\n'));
  const read = async () => {
    for await (const item of api.voiceTurn({ text: "hi", conversation_id: "" }, new AbortController().signal)) void item;
  };
  await expect(read()).rejects.toThrow("line dropped");
});
