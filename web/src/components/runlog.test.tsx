import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api } from "../api";
import { LiveRunLog, LogLines, SavedRunLog } from "./RunLog";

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

describe("Spark's own lines", () => {
  const lines = [
    { time: "10:00:00", level: "info" as const, text: "Staging: typed 294 rows" },
    { time: "10:00:01", level: "spark" as const, text: "Spark stage 3 started: append (1 tasks)" },
    { time: "10:00:02", level: "spark" as const, text: "Spark stage 3 finished (1/1 tasks)" },
    { time: "10:00:03", level: "warn" as const, text: "Datalake: check this" },
  ];

  it("are folded away until asked for, and warnings stay", () => {
    render(<LogLines lines={lines} />);
    expect(screen.getByText("Staging: typed 294 rows")).toBeTruthy();
    expect(screen.getByText("Datalake: check this")).toBeTruthy();
    expect(screen.queryByText(/Spark stage 3/)).toBeNull();
    fireEvent.click(screen.getByLabelText("Show 2 Spark lines"));
    expect(screen.getAllByText(/Spark stage 3/)).toHaveLength(2);
  });

  it("the newest one shows while Spark is working, so a long step does not look stuck", () => {
    const { rerender } = render(<LogLines lines={lines.slice(0, 3)} working />);
    expect(screen.queryByText(/stage 3 started/)).toBeNull();
    expect(screen.getByText(/stage 3 finished/)).toBeTruthy();
    rerender(<LogLines lines={lines} working />);
    expect(screen.queryByText(/stage 3 finished/)).toBeNull();
  });

  it("no switch without Spark lines", () => {
    render(<LogLines lines={lines.slice(0, 1)} />);
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});
