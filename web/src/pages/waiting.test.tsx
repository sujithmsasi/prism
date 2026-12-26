// @vitest-environment jsdom
// Rows that wait in staging (D212): load to staging only, see what waits, and take it to the datalake.
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api, type Run, type WaitingRows } from "../api";
import { LiveBanner } from "@/components/LiveMart";
import { PipelineStrip } from "@/components/PipelineStrip";
import { ObjectPage } from "./ObjectPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const summary = {
  domain: "fin", object: "transit", system: "fin", connector: "cdc", description: "Payments on their way.", spec_version: 1,
  table_name: "fin_transit", load_mode: "incremental_file", history: "scd1", base_enabled: false, freshness_tier: "intraday",
  runnable: true, last_run: null, tests: { total: 0, passed: 0, failed: 0 },
};
const spec = { source: { connector: "cdc" }, columns: [], keys: [], datalake: {}, base: { enabled: false }, tests: {} };
const batch = (n: number) => ({ batch_id: `b${n}`, file: `f${n}.csv`, rows: 7, etl_business_date: "2026-12-24", staged_at: "2026-12-24T10:00:00Z" });
const nothing: WaitingRows = { can_wait: true, reason: null, rows: 0, since: null, batches: [] };
const two: WaitingRows = { ...nothing, rows: 14, since: "2026-12-24T10:00:00Z", batches: [batch(1), batch(2)] };
const run = (over: Partial<Run>): Run => ({ batch_id: "b1", file: "f1.csv", status: "waiting_in_staging", message: "7 rows wait in staging.", started: "2026-12-24T10:00:00Z", finished: "2026-12-24T10:00:02Z", rows: { file: 7, staging: 7 }, checks: [], schema_change: null, ...over });

function open(waiting: WaitingRows, runs: Run[] = []) {
  const routes: [string, unknown][] = [
    ["/run-options", [{ value: "qlik_changes", label: "Change file" }]],
    ["/api/engines", [{ value: "local", label: "Local", available: true, default: true }]],
    ["/waiting", waiting],
    ["/runs", runs],
    ["/schema-events", []],
    ["/api/objects/fin/transit", { summary, spec, yaml: "", versions: [], open_draft: null }],
  ];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const hit = routes.find(([k]) => String(input).includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ObjectPage domain="fin" object="transit" tab="runs" />
    </QueryClientProvider>,
  );
}

it("loads a file to staging only", async () => {
  const load = vi.spyOn(api, "runNow").mockResolvedValue({ results: [run({})], summary } as unknown as Awaited<ReturnType<typeof api.runNow>>);
  open(nothing);
  const bar = within(await screen.findByRole("group", { name: "Run this object" }));
  fireEvent.click(await bar.findByRole("button", { name: "Load to staging only" }));
  await waitFor(() => expect(load).toHaveBeenCalled());
  expect(load.mock.calls[0].slice(0, 4)).toEqual(["fin", "transit", "qlik_changes", false]);
  expect(load.mock.calls[0][7]).toBe("staging");
  expect(await screen.findByText("7 rows wait in staging.")).toBeTruthy();
  expect(screen.getAllByText("Waiting in staging").length).toBeGreaterThan(0);
});

it("says what waits, and loads it", async () => {
  const load = vi.spyOn(api, "loadWaiting").mockResolvedValue({ results: [], summary } as unknown as Awaited<ReturnType<typeof api.loadWaiting>>);
  open(two);
  expect(await screen.findByText("14 rows wait in staging")).toBeTruthy();
  expect(screen.getByText(/2 batches wait\. The first one came/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Load the waiting rows" }));
  await waitFor(() => expect(load).toHaveBeenCalledWith("fin", "transit", "local", expect.stringMatching(/^run-/)));
});

it("does not offer it for an object that cannot wait", async () => {
  open({ ...nothing, can_wait: false, reason: "Each file is a full copy of the table." });
  await screen.findByRole("button", { name: "Run now" });
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u).includes("/waiting"))).toBe(true));
  expect(screen.queryByRole("button", { name: "Load to staging only" })).toBeNull();
  expect(screen.queryByText(/in staging/)).toBeNull();
});

it("shows when a batch that waited came to the datalake", async () => {
  open(nothing, [run({ status: "succeeded", staged: "2026-12-24T10:00:02Z", finished: "2026-12-24T12:30:00Z", rows: { file: 7, staging: 7, datalake: 7 } })]);
  expect(await screen.findByText(/Reached the datalake/)).toBeTruthy();
});

it("does not call a waiting load stopped", () => {
  render(<PipelineStrip run={run({})} withBase={false} />);
  expect(screen.queryByText("Stopped before")).toBeNull();
});

it("says how many rows of a live mart came from staging", () => {
  render(<LiveBanner domain="fin" live={{ follows: [], datalake_only: ["card"], after_load: true, data_up_to: "2026-12-24T10:00:02Z", slow: null, sources: [{ ref: "transit", loaded: "2026-12-24T10:00:02Z", waiting: 14 }, { ref: "card", loaded: null, waiting: 0 }] }} />);
  expect(screen.getByText(/with 14 rows from staging/)).toBeTruthy();
  expect(screen.queryByText(/It follows/)).toBeNull();
  expect(screen.getByText(/The rows of card cannot wait in staging/)).toBeTruthy();
  expect(screen.queryByText(/0 rows/)).toBeNull();
});
