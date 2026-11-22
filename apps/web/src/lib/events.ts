/**
 * ARIA's live event stream, read with an authenticated fetch.
 *
 * The browser's EventSource cannot send an Authorization header, so once the
 * API put /events behind the login it could only ever get 401. This reads the
 * same server-sent-event framing from a normal fetch, which can.
 *
 * Three behaviours the HUD depends on:
 *   - every event is delivered once, even though the server replays recent
 *     history on each connect (deduplicated by the event's id);
 *   - a reconnect sends Last-Event-ID, so the server resends only what was
 *     missed while it still holds it;
 *   - the connection state is reported honestly - "live" only while bytes are
 *     arriving, "stale" once the server's 15 s heartbeat is overdue.
 */
import { API_URL, authHeaders, type AriaLiveEvent } from "@/lib/api";

export type StreamState = "connecting" | "live" | "stale" | "unauthorized" | "closed";

export type StreamHandlers = {
  onEvent: (event: AriaLiveEvent) => void;
  onState?: (state: StreamState) => void;
};

// The server sends a comment every 15 s. Missing two in a row is stale.
const STALE_AFTER_MS = 35_000;
const MAX_BACKOFF_MS = 30_000;
const MAX_REMEMBERED_IDS = 500;

/** Parse complete SSE frames out of `buffer`; return the unparsed remainder. */
export function parseFrames(
  buffer: string,
  emit: (frame: { id: string | null; data: string }) => void,
): string {
  const frames = buffer.split(/\r?\n\r?\n/);
  const rest = frames.pop() ?? "";
  for (const frame of frames) {
    let id: string | null = null;
    const data: string[] = [];
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith(":")) continue; // comment: heartbeat
      if (line.startsWith("id:")) id = line.slice(3).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (data.length) emit({ id, data: data.join("\n") });
  }
  return rest;
}

export function subscribeToEvents(handlers: StreamHandlers): () => void {
  const seen = new Set<string>();
  const order: string[] = [];
  let lastEventId: string | null = null;
  let controller: AbortController | null = null;
  let stopped = false;
  let backoff = 1_000;
  let staleTimer: ReturnType<typeof setTimeout> | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;

  const setState = (state: StreamState) => handlers.onState?.(state);

  const touch = () => {
    setState("live");
    if (staleTimer) clearTimeout(staleTimer);
    staleTimer = setTimeout(() => setState("stale"), STALE_AFTER_MS);
  };

  const remember = (id: string) => {
    seen.add(id);
    order.push(id);
    if (order.length > MAX_REMEMBERED_IDS) seen.delete(order.shift() as string);
  };

  const scheduleRetry = () => {
    if (stopped) return;
    retryTimer = setTimeout(connect, backoff);
    backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
  };

  async function connect() {
    if (stopped) return;
    setState("connecting");
    controller = new AbortController();
    try {
      const headers: Record<string, string> = { Accept: "text/event-stream", ...authHeaders() };
      if (lastEventId) headers["Last-Event-ID"] = lastEventId;
      const res = await fetch(`${API_URL}/events`, { headers, signal: controller.signal });
      if (res.status === 401) {
        // Retrying with the same missing token would loop forever.
        setState("unauthorized");
        return;
      }
      if (!res.ok || !res.body) throw new Error(`stream ${res.status}`);

      backoff = 1_000;
      touch();
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        touch();
        buffer = parseFrames(buffer + decoder.decode(value, { stream: true }), ({ id, data }) => {
          if (id) {
            if (seen.has(id)) return;
            remember(id);
            lastEventId = id;
          }
          try {
            handlers.onEvent(JSON.parse(data) as AriaLiveEvent);
          } catch {
            // A malformed frame is dropped; it must not end the stream.
          }
        });
      }
      if (!stopped) setState("stale");
    } catch {
      if (!stopped) setState("stale");
    }
    scheduleRetry();
  }

  connect();
  return () => {
    stopped = true;
    controller?.abort();
    if (staleTimer) clearTimeout(staleTimer);
    if (retryTimer) clearTimeout(retryTimer);
    setState("closed");
  };
}
