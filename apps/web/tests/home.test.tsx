/**
 * The Home page is where MORICE stops ARIA and where he looks to see what she
 * is doing. It once showed invented numbers and an emergency stop that only
 * changed its own colour, so these check what reaches the API.
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CommandCenter from "@/app/page";
import { today } from "@/components/hud/core";
import { brief, type Brief } from "@/components/hud/brief";
import { api, type AriaLiveEvent, type TradingOverview } from "@/lib/api";
import * as sound from "@/lib/call";

vi.mock("@/lib/events", () => ({ subscribeToEvents: () => () => {} }));

const AUTONOMY = { mode: "limited_autonomy", emergency_stop: false, paused: false, autonomy_stopped: false, available_modes: [] };
type Reply = { status?: number; body?: unknown };
let calls: { method: string; path: string; body: unknown }[];

function serve(replies: Record<string, Reply>) {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url, "http://x").pathname;
      const method = init?.method ?? "GET";
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const { status = 200, body = [] } = replies[`${method} ${path}`] ?? { status: 503, body: { detail: "down" } };
      return new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
    }),
  );
}
const sent = (method: string) => calls.filter((c) => c.method === method);

describe("the Command Center", () => {
  beforeEach(() => vi.stubGlobal("confirm", vi.fn(() => true)));

  it("shows no numbers when ARIA cannot be reached", async () => {
    serve({});
    render(<CommandCenter />);
    expect(await screen.findByText("Cannot reach ARIA")).toBeInTheDocument();
    expect(screen.getByLabelText("Numbers").textContent?.replace("last 24 hours", "")).not.toMatch(/\d/);
  });

  it("really engages the emergency stop", async () => {
    serve({ "GET /whatsapp/autonomy": { body: AUTONOMY }, "POST /whatsapp/emergency-stop": { body: AUTONOMY } });
    render(<CommandCenter />);
    await userEvent.click(screen.getByRole("button", { name: "Emergency stop" }));
    expect(sent("POST").map((c) => c.path)).toEqual(["/whatsapp/emergency-stop"]);
  });

  it("does not claim a stop that failed", async () => {
    serve({ "GET /whatsapp/autonomy": { body: AUTONOMY }, "POST /whatsapp/emergency-stop": { status: 500, body: { detail: "database down" } } });
    render(<CommandCenter />);
    await userEvent.click(screen.getByRole("button", { name: "Emergency stop" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/database down|500/);
    expect(screen.queryByText("Emergency stop is on")).not.toBeInTheDocument();
  });

  it.each(["emergency stop", "ARIA, stop everything!", "lockdown", "simamisha kila kitu"])(
    'typing "%s" is the real stop',
    async (words) => {
      serve({ "GET /whatsapp/autonomy": { body: AUTONOMY }, "POST /whatsapp/emergency-stop": { body: AUTONOMY } });
      render(<CommandCenter />);
      await userEvent.type(screen.getByLabelText("Message to ARIA"), `${words}{Enter}`);
      expect(await screen.findByText(/Nothing will be sent/)).toBeInTheDocument();
      expect(sent("POST").map((c) => c.path)).toEqual(["/whatsapp/emergency-stop"]);
    },
  );

  it("a question about the emergency stop is not a stop", async () => {
    serve({ "POST /conversations": { body: { id: "c1" } }, "POST /conversations/c1/messages": { body: "On this page." } });
    render(<CommandCenter />);
    await userEvent.type(screen.getByLabelText("Message to ARIA"), "how do I clear the emergency stop?{Enter}");
    expect(await screen.findByText("On this page.")).toBeInTheDocument();
    expect(sent("POST").map((c) => c.path)).not.toContain("/whatsapp/emergency-stop");
  });

  it("does not say all is well when it could not look", async () => {
    serve({ "GET /insights": { body: [] }, "GET /proactive/insights": { body: [] } });
    render(<CommandCenter />);
    expect(await screen.findByText(/could not\s+be loaded/)).toBeInTheDocument();
    expect(screen.queryByText("Nothing right now.")).not.toBeInTheDocument();
    expect(screen.queryByText(/Nothing has happened/)).not.toBeInTheDocument();
  });

  it("words cannot clear the emergency stop", async () => {
    serve({
      "GET /whatsapp/autonomy": { body: { ...AUTONOMY, emergency_stop: true } },
      "POST /conversations": { body: { id: "c1" } },
      "POST /conversations/c1/messages": { body: "Clear it with the button." },
    });
    render(<CommandCenter />);
    await userEvent.type(screen.getByLabelText("Message to ARIA"), "resume autonomy{Enter}");
    expect(await screen.findByText("Clear it with the button.")).toBeInTheDocument();
    expect(sent("PATCH")).toEqual([]);
  });

  it("asks the real assistant and keeps the conversation", async () => {
    serve({ "POST /conversations": { body: { id: "c1" } }, "POST /conversations/c1/messages": { body: "Two tasks." } });
    render(<CommandCenter />);
    const box = screen.getByLabelText("Message to ARIA");
    await userEvent.type(box, "what is due?{Enter}");
    expect(await screen.findByText("Two tasks.")).toBeInTheDocument();
    await userEvent.type(box, "and tomorrow?{Enter}");
    await waitFor(() => expect(sent("POST")).toHaveLength(3));
    expect(sent("POST")[1].body).toEqual({ content: "what is due?", spoken: false });
  });

  it("says so when a request was not done", async () => {
    serve({});
    render(<CommandCenter />);
    await userEvent.type(screen.getByLabelText("Message to ARIA"), "open Notepad{Enter}");
    expect(await screen.findByText(/That was not done/)).toBeInTheDocument();
  });
});

describe("talking on the Home page", () => {
  const close = vi.fn();
  beforeEach(() => {
    serve({ "GET /whatsapp/autonomy": { body: AUTONOMY }, "POST /whatsapp/emergency-stop": { body: AUTONOMY } });
    close.mockClear();
    vi.stubGlobal(
      "AudioContext",
      class {
        sampleRate = 48000;
        resume = async () => {};
        close = async () => {};
        createAnalyser = () => ({});
      },
    );
    Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia: vi.fn() }, configurable: true });
    vi.spyOn(api, "voiceWarm").mockResolvedValue(undefined);
    vi.spyOn(sound, "openMicrophone").mockResolvedValue({ close });
  });

  it("says the microphone is on, and closes it on a second tap", async () => {
    render(<CommandCenter />);
    expect(sound.openMicrophone).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Talk to ARIA" }));
    expect(await screen.findByText(/microphone is on/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    expect(close).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/microphone is on/)).not.toBeInTheDocument();
  });

  it("closes the microphone by itself after a minute of quiet, and says so", async () => {
    vi.useFakeTimers();
    try {
      render(<CommandCenter />);
      fireEvent.click(screen.getByRole("button", { name: "Talk to ARIA" }));
      await act(() => vi.advanceTimersByTimeAsync(100));
      expect(screen.getByText(/microphone is on/)).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(60_000));
      expect(close).toHaveBeenCalled();
      expect(screen.getByText(/closed the microphone/)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("the emergency stop also ends the call", async () => {
    render(<CommandCenter />);
    fireEvent.click(screen.getByRole("button", { name: "Talk to ARIA" }));
    await screen.findByText(/microphone is on/);
    fireEvent.click(screen.getByRole("button", { name: "Emergency stop" }));
    expect(close).toHaveBeenCalled();
    await waitFor(() => expect(sent("POST").map((c) => c.path)).toEqual(["/whatsapp/emergency-stop"]));
  });
});

describe("what the page says about today", () => {
  const now = new Date("2026-12-27T14:00:00");
  const bots = (...status: string[]) =>
    ({ bots: status.map((s, i) => ({ bot_id: ["gold_bot", "gold_copier"][i], status: s })) }) as TradingOverview;
  const quiet: Brief = { approvals: [], drafts: [], tasks: [], insights: [], trading: bots("LIVE", "LIVE"), pc: null };
  const task = (due_at: string) => ({ id: due_at, title: "x", notes: "", kind: "task", status: "open", due_at, job_id: null }) as const;

  it("counts what waits for him, and only what is due by tonight", () => {
    expect(brief(quiet, now)).toEqual(["Nothing is waiting for you.", "All 2 bots are live."]);
    const tasks = [task("2026-12-26T09:00:00"), task("2026-12-27T23:00:00"), task("2026-12-28T09:00:00")];
    expect(brief({ ...quiet, approvals: [{}], tasks }, now)[0]).toBe("Waiting for you: 1 approval and 2 tasks due.");
  });

  it("names a bot that is not live", () => {
    expect(brief({ ...quiet, trading: bots("LIVE", "STALE") }, now)[1]).toBe("Copier is not live.");
  });

  it("never says nothing is waiting when it could not look", () => {
    const said = brief({ ...quiet, tasks: null, trading: null }, now).join(" ");
    expect(said).toBe("I could not read your tasks. I could not read your bots.");
  });

  it("puts each thing she did at its own time on the dial, and leaves yesterday out", () => {
    const event = (timestamp: string, status = "info") => ({ id: timestamp, timestamp, status }) as AriaLiveEvent;
    const slots = today([event("2026-12-27T00:05:00"), event("2026-12-27T13:46:00"), event("2026-12-27T13:59:00", "error"), event("2026-12-26T13:50:00")], now);
    expect(slots[0]).toEqual({ count: 1, bad: false });
    expect(slots[55]).toEqual({ count: 2, bad: true });
    expect(slots.reduce((n, s) => n + s.count, 0)).toBe(3);
  });
});
