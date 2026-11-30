import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { api } from "../api";
import { LiveRunLog, SavedRunLog } from "./RunLog";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("LiveRunLog", () => {
  it("polls the live log until the run is done (D65)", async () => {
    const live = vi
      .spyOn(api, "runLogLive")
      .mockResolvedValueOnce({ lines: [{ time: "10:00:00", level: "info", text: "Starting Spark" }], next: 1, done: false, known: true })
      .mockResolvedValueOnce({
        lines: [
          { time: "10:00:05", level: "spark", text: "Spark stage 3 started: query (4 tasks)" },
          { time: "10:00:06", level: "info", text: "f.csv: succeeded: loaded and reconciled" },
        ],
        next: 3,
        done: true,
        known: true,
      });
    render(<LiveRunLog logId="run-1" engine="spark" onClose={() => {}} />);
    expect(await screen.findByText("Starting Spark")).toBeTruthy();
    await waitFor(() => expect(screen.getByText(/succeeded: loaded and reconciled/)).toBeTruthy(), { timeout: 3000 });
    expect(screen.getByRole("dialog", { name: /Spark · finished/ })).toBeTruthy();
    expect(live).toHaveBeenNthCalledWith(2, "run-1", 1);
  });
});

describe("SavedRunLog", () => {
  it("shows a finished run's saved log", async () => {
    vi.spyOn(api, "runLogSaved").mockResolvedValue({
      batch_id: "b1",
      saved: true,
      lines: [{ time: "09:00:00", level: "warn", text: "WARN SparkStringUtils: Truncated" }],
    });
    render(<SavedRunLog domain="d" object="o" batchId="b1" onClose={() => {}} />);
    expect(await screen.findByText(/Truncated/)).toBeTruthy();
  });
});
