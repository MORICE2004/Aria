/** The Computer page: he can always stop, approve one step, and see the truth. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import ComputerPage from "@/app/computer/page";
import { api, type ComputerOverview, type ComputerTask } from "@/lib/api";

const task = (over: Partial<ComputerTask> = {}): ComputerTask => ({
  id: "t1",
  objective: "write a greeting",
  state: "executing",
  state_reason: "",
  allowed_apps: ["notepad"],
  step_limit: 20,
  history: [],
  current_step: null,
  result: "",
  verification: "",
  created_at: "2026-12-24T10:00:00Z",
  ...over,
});

const overview = (over: Partial<ComputerOverview> = {}): ComputerOverview => ({
  emergency_stop: false,
  devices: [
    {
      id: "d1",
      name: "Laptop",
      online: true,
      apps: ["notepad", "calculator"],
      status: { observing: true },
      last_seen_at: null,
    },
  ],
  tasks: [],
  ...over,
});

const show = (data: ComputerOverview) => {
  vi.spyOn(api, "computer").mockResolvedValue(data);
  render(<ComputerPage />);
};

beforeEach(() => vi.restoreAllMocks());

test("a consequential step names the button and is approved once", async () => {
  const control = vi.spyOn(api, "computerControl").mockResolvedValue(task());
  show(
    overview({
      tasks: [
        task({
          state: "awaiting_approval",
          current_step: { step: { action: "click", ref: "e2" }, target: "Send" },
        }),
      ],
    }),
  );
  expect(await screen.findByText('Press "Send"')).toBeInTheDocument();
  fireEvent.click(screen.getByText("Allow this once"));
  await waitFor(() => expect(control).toHaveBeenCalledWith("t1", "approve", ""));
});

test("the stop button calls the global emergency stop", async () => {
  const stop = vi.spyOn(api, "waEmergencyStop").mockResolvedValue({} as never);
  show(overview());
  fireEvent.click(await screen.findByText("Stop everything"));
  await waitFor(() => expect(stop).toHaveBeenCalled());
});

test("nothing can be started while stopped", async () => {
  show(overview({ emergency_stop: true }));
  fireEvent.change(await screen.findByLabelText("What should ARIA do?"), { target: { value: "open notepad" } });
  fireEvent.click(screen.getByLabelText("notepad"));
  expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
});

test("a task starts only with an app he chose", async () => {
  const start = vi.spyOn(api, "computerStart").mockResolvedValue(task());
  show(overview());
  fireEvent.change(await screen.findByLabelText("What should ARIA do?"), { target: { value: "open notepad" } });
  expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  fireEvent.click(screen.getByLabelText("notepad"));
  fireEvent.click(screen.getByRole("button", { name: "Start" }));
  await waitFor(() => expect(start).toHaveBeenCalledWith("open notepad", ["notepad"], expect.any(String)));
});

test("an offline PC is reported as offline", async () => {
  const data = overview();
  data.devices[0].online = false;
  show(data);
  expect(await screen.findByText(/Offline, asleep/)).toBeInTheDocument();
});

test("a failed task is never shown as done", async () => {
  show(overview({ tasks: [task({ state: "failed", state_reason: "could not be verified", result: "Wrote it" })] }));
  expect(await screen.findByText(/Not done: could not be verified/)).toBeInTheDocument();
  expect(screen.queryByText(/^Checked\./)).toBeNull();
});
