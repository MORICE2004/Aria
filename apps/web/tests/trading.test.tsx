/** The Trading page shows what the bots report, never a made-up balance. */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import TradingDashboardPage from "@/app/trading/page";
import { api } from "@/lib/api";

function bot(bot_id: string, official: object | null, restart = { enabled: true, kept_stopped: false }) {
  return {
    bot_id, official, restart, status: "LIVE", detail: "heartbeat 5s ago", experiment_id: "RUN", process_state: "RUNNING",
    execution_kind: "PAPER", rejections: {}, problems: [],
  };
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "getTradingAudit").mockResolvedValue([]);
  vi.spyOn(api, "getTradingIncidents").mockResolvedValue([
    { id: "1", status: "RESOLVED", incident_number: "INC-1" },
    { id: "2", status: "OPEN", incident_number: "INC-2" },
  ] as never);
  // Money is text in the API's answer, as it really is.
  vi.spyOn(api, "getTradingOverview").mockResolvedValue({
    combined: {
      complete: true, equity_usd: "274.182569", opening_equity_usd: "300", return_usd: "-25.817431", return_pct: "-8.61",
      partial_equity_usd: null, partial_opening_usd: "0", counted: [], missing: {},
    },
    poller: { running: true, last_run_at: null, last_error: null },
    bots: [
      bot("gold_bot", { equity_usd: "74.336000", realized_pnl_net_usd: "-25.664000", drawdown_pct: null, open_positions: 0 }),
      bot("gold_copier", null, { enabled: false, kept_stopped: false }),
    ],
  } as never);
});

test("a loss is shown as a loss, and an unknown as unknown", async () => {
  render(<TradingDashboardPage />);
  expect(await screen.findByText("$74.34")).toBeTruthy();
  expect(screen.getByText("-$25.66")).toBeTruthy();
  expect(screen.getByText("$274.18")).toBeTruthy();
  expect(screen.getByText("-8.61%")).toBeTruthy();
  expect(screen.queryByText("$100.00")).toBeNull();
  expect(screen.getAllByText("unknown").length).toBeGreaterThanOrEqual(4);
  expect(screen.queryByText("INC-1")).toBeNull();
  expect(screen.getByText("INC-2")).toBeTruthy();
});

test("a bot can be kept stopped, and a refusal is shown", async () => {
  const keep = vi.spyOn(api, "keepBotStopped").mockRejectedValueOnce(new Error("no answer from ARIA"));
  render(<TradingDashboardPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Keep stopped" }));
  await waitFor(() => expect(keep).toHaveBeenCalledWith("gold_bot", true));
  expect(await screen.findByText("no answer from ARIA")).toBeTruthy();
});
