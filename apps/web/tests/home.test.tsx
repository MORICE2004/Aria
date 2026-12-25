/**
 * The Home page is where MORICE stops ARIA and where he looks to see what she
 * is doing. It once showed invented numbers and an emergency stop that only
 * changed its own colour, so these check what reaches the API.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CommandCenter from "@/app/page";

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
