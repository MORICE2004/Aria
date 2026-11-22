/**
 * The HUD's live stream reads /events with the login header, because the
 * browser's EventSource cannot send one and the route now requires it.
 *
 * What matters: the token is sent, replayed events are delivered once, a
 * reconnect asks only for what it missed, and a 401 stops rather than retrying
 * forever with the same missing token.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { parseFrames, subscribeToEvents, type StreamState } from "@/lib/events";

function streamOf(...chunks: string[]) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () =>
          i < chunks.length
            ? { done: false, value: encoder.encode(chunks[i++]) }
            : { done: true, value: undefined },
      }),
    },
  };
}

const frame = (id: string, summary: string) =>
  `id: ${id}\ndata: ${JSON.stringify({ id, summary, type: "TASK_COMPLETED" })}\n\n`;

afterEach(() => {
  vi.useRealTimers();
});

describe("parseFrames", () => {
  it("reads id and data, skips heartbeats, and keeps a partial frame", () => {
    const got: { id: string | null; data: string }[] = [];
    const rest = parseFrames(": ping\n\n" + frame("evt_1", "a") + "id: evt_2\ndata: {\"pa", (f) =>
      got.push(f),
    );
    expect(got.map((f) => f.id)).toEqual(["evt_1"]);
    expect(rest).toBe('id: evt_2\ndata: {"pa');
  });
});

describe("subscribeToEvents", () => {
  it("sends the login token", async () => {
    localStorage.setItem("aria_token", "tok-1");
    const fetchMock = vi.fn().mockResolvedValue(streamOf());
    vi.stubGlobal("fetch", fetchMock);

    const stop = subscribeToEvents({ onEvent: () => {} });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    stop();

    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer tok-1");
  });

  it("delivers a replayed event once, and resumes from the last id", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(streamOf(frame("evt_1", "a"), frame("evt_2", "b")))
      .mockResolvedValueOnce(streamOf(frame("evt_2", "b"), frame("evt_3", "c")))
      .mockResolvedValue(streamOf());
    vi.stubGlobal("fetch", fetchMock);

    const seen: string[] = [];
    const stop = subscribeToEvents({ onEvent: (e) => seen.push(e.id) });
    await vi.waitFor(() => expect(seen).toContain("evt_3"), { timeout: 4000 });
    stop();

    expect(seen).toEqual(["evt_1", "evt_2", "evt_3"]);
    expect(fetchMock.mock.calls[1][1].headers["Last-Event-ID"]).toBe("evt_2");
  });

  it("stops on 401 instead of retrying with the same missing token", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 401, body: null });
    vi.stubGlobal("fetch", fetchMock);
    const states: StreamState[] = [];

    const stop = subscribeToEvents({ onEvent: () => {}, onState: (s) => states.push(s) });
    await vi.waitFor(() => expect(states).toContain("unauthorized"));
    await new Promise((r) => setTimeout(r, 1500));
    stop();

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
