// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { addStep, emptySpec, moveStep, newStep, removeStep, setHints, setKeep, stepKeep, stepReads, stepSources, toSteps, updateStep } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function stepped(): ModelSpec {
  return {
    ...emptySpec("d"),
    model: "ms",
    layer: "master",
    inputs: [{ ref: "onetimetransaction", alias: "txn", kind: "object" }, { ref: "paninfo", alias: "pan", kind: "object" }],
    key: ["merchant_account"],
    params: [{ name: "open_status", type: "string", default: "open" }],
    build: {
      mode: "steps",
      output: "totals",
      steps: [
        { name: "latest", type: "latest_per_key", from: "txn", partition_by: ["transaction_id"], order_by: ["updated_at DESC"] },
        { name: "with_card", type: "join", primary: "latest", joins: [{ input: "pan", how: "left", on: [{ left: "latest.pan_id", right: "pan_id" }] }] },
        { name: "totals", type: "aggregate", from: "with_card", group_by: ["merchant_account"], measures: [{ name: "n", expr: "COUNT(*)" }] },
      ],
    },
  };
}

describe("multi-step editing helpers", () => {
  it("turns a SQL model into one SQL step and adds steps after it", () => {
    const sqlSpec: ModelSpec = { ...stepped(), build: { mode: "sql", sql: "SELECT * FROM txn" } };
    const s = toSteps(sqlSpec);
    expect(s.build.mode).toBe("steps");
    expect(s.build.steps?.[0]).toMatchObject({ name: "result", type: "sql", sql: "SELECT * FROM txn" });
    const next = addStep(s, newStep(s, "aggregate"));
    expect(next.build.steps?.[1]).toMatchObject({ type: "aggregate", from: "result" });
    expect(next.build.output).toBe("aggregate");
  });

  it("knows what each step reads and may read", () => {
    const s = stepped();
    expect(stepSources(s, 1)).toEqual(["txn", "pan", "latest"]);
    expect(stepReads(s, s.build.steps![1])).toEqual(["latest", "pan"]);
    const sqlStep = { name: "x", type: "sql" as const, sql: "SELECT * FROM totals JOIN pan USING (pan_id)" };
    expect(stepReads(s, sqlStep)).toEqual(["pan", "totals"]);
  });

  it("renaming a step renames what reads it and the output", () => {
    const s = updateStep(stepped(), 2, { ...stepped().build.steps![2], name: "merchant_totals" });
    expect(s.build.output).toBe("merchant_totals");
    const s2 = updateStep(stepped(), 0, { ...stepped().build.steps![0], name: "latest_txn" });
    expect(s2.build.steps?.[1].primary).toBe("latest_txn");
  });

  it("never moves a step above one it reads; removing the output picks the last step", () => {
    expect(moveStep(stepped(), 1, -1)).toEqual(stepped());
    const r = removeStep(stepped(), 2);
    expect(r.build.output).toBe("with_card");
  });
});

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const hit = Object.entries(routes).find(([k]) => `${method} ${url}`.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("keep and hints (D156)", () => {
  it("reads the older checkpoint flag as a work table and keeps storage only for persist", () => {
    const st = stepped().build.steps![1];
    expect(stepKeep(st)).toBe("none");
    expect(stepKeep({ ...st, checkpoint: true })).toBe("table");
    const p = setKeep({ ...st, checkpoint: true }, "persist");
    expect(p).toMatchObject({ keep: "persist", checkpoint: false, storage: null });
    expect(setKeep({ ...p, storage: "disk" }, "cache").storage).toBeNull();
    expect(setKeep({ ...p, storage: "disk" }, "persist").storage).toBe("disk");
  });

  it("drops empty hints and renames a broadcast step with the step", () => {
    const st = stepped().build.steps![1];
    expect(setHints(setHints(st, { broadcast: ["pan"] }), { broadcast: [] }).hints).toBeNull();
    const s = updateStep(stepped(), 2, { ...stepped().build.steps![2], hints: { broadcast: ["with_card"] } });
    const renamed = updateStep(s, 1, { ...s.build.steps![1], name: "txn_card" });
    expect(renamed.build.steps![2].hints?.broadcast).toEqual(["txn_card"]);
  });

  it("sets keep and broadcast from the step form and applies a speed tip", async () => {
    const spec = stepped();
    const preview = {
      ok: true, errors: [], error: null, sql: "", row_count: 3, inputs: [], columns: [], rows: [], tests: [], warnings: [],
      steps: [
        { name: "latest", type: "latest_per_key", rows: 20, columns: [], sample: [], warnings: [], keep: "none",
          suggestions: [{ keep: "cache", message: "2 later steps read this step (with_card, totals). Keep it with cache, so Spark works it out only once." }] },
        { name: "with_card", type: "join", rows: 25, columns: [], sample: [], warnings: [], keep: "none", suggestions: [] },
        { name: "totals", type: "aggregate", rows: 3, columns: [], sample: [], warnings: [], keep: "none", suggestions: [] },
      ],
    };
    const fetchMock = mockFetch({
      "GET /api/domains/d/models/ms": { spec, status: "draft", yaml: "", sql: "WITH ...", runs: [], has_published: false, target_columns: [], build_error: null },
      "GET /api/domains/d/model-inputs": { objects: [], models: [] },
      "POST /api/domains/d/models/preview": preview,
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    wrap(<ModelDesigner domain="d" model="ms" />);
    fireEvent.click(await screen.findByRole("button", { name: /Build/ }));
    await screen.findByRole("list", { name: "Steps" });
    fireEvent.click(screen.getByText("with_card"));
    fireEvent.change(screen.getByLabelText("Keep rows"), { target: { value: "persist" } });
    expect(screen.getByLabelText("Keep where")).toHaveProperty("value", "memory_and_disk");
    const broadcast = screen.getByLabelText("Broadcast");
    fireEvent.change(broadcast, { target: { value: "pan" } });
    fireEvent.blur(broadcast);
    expect(screen.getByRole("list", { name: "Steps" }).textContent).toContain("Persist");
    fireEvent.change(screen.getByLabelText("Keep where"), { target: { value: "disk" } });
    fireEvent.click(screen.getByText("Preview steps"));
    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter(([u]) => String(u).includes("/preview"));
      const sent = JSON.parse(String(calls[calls.length - 1][1]?.body)).spec;
      expect(sent.build.steps[1]).toMatchObject({ keep: "persist", storage: "disk", hints: { broadcast: ["pan"] } });
    });
    // an Athena step takes no keep or hints, so switching clears them
    fireEvent.change(screen.getByLabelText("Compute"), { target: { value: "athena" } });
    expect(screen.queryByLabelText("Keep rows")).toBeNull();
    fireEvent.change(screen.getByLabelText("Compute"), { target: { value: "spark" } });
    expect(screen.getByLabelText("Keep rows")).toHaveProperty("value", "none");
    const list = screen.getByRole("list", { name: "Steps" });
    fireEvent.click(within(list).getAllByRole("button")[0]);
    fireEvent.click(await screen.findByText("Keep with cache"));
    expect(screen.getByLabelText("Keep rows")).toHaveProperty("value", "cache");
  });
});

describe("Steps tab", () => {
  it("shows the steps with row counts, a form per step, a step preview, parameters and the load", async () => {
    const spec = stepped();
    const preview = {
      ok: true, errors: [], error: null, sql: "WITH latest AS (...) SELECT * FROM totals", row_count: 3,
      inputs: [], columns: [{ name: "merchant_account", type: "string" }], rows: [], tests: [], warnings: [],
      steps: [
        { name: "latest", type: "latest_per_key", rows: 20, columns: ["transaction_id"], sample: [{ transaction_id: 1 }], warnings: [] },
        { name: "with_card", type: "join", rows: 25, columns: ["transaction_id", "card_scheme"], sample: [{ transaction_id: 1, card_scheme: "scheme a" }],
          warnings: [{ kind: "fan_out", input: "pan", message: "Joining pan multiplies rows: 20 before, 25 after." }] },
        { name: "totals", type: "aggregate", rows: 3, columns: ["merchant_account", "n"], sample: [], warnings: [] },
      ],
    };
    const fetchMock = mockFetch({
      "GET /api/domains/d/models/ms": { spec, status: "draft", yaml: "", sql: "WITH ...", runs: [], has_published: false, target_columns: [], build_error: null },
      "GET /api/domains/d/model-inputs": { objects: [], models: [] },
      "POST /api/domains/d/models/preview": preview,
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    wrap(<ModelDesigner domain="d" model="ms" />);
    fireEvent.click(await screen.findByRole("button", { name: /Build/ }));
    const list = await screen.findByRole("list", { name: "Steps" });
    expect(list.textContent).toContain("latest");
    expect(list.textContent).toContain("Aggregate");
    // the output step is selected by default only when it is first; pick the join
    fireEvent.click(screen.getByText("with_card"));
    expect(screen.getByLabelText("Primary")).toHaveProperty("value", "latest");
    expect(screen.getByLabelText("Left key")).toHaveProperty("value", "latest.pan_id");
    fireEvent.click(screen.getByText("Preview steps"));
    expect(await screen.findByText("Joining pan multiplies rows: 20 before, 25 after.")).toBeTruthy();
    expect(screen.getAllByText("25 rows").length).toBe(2); // in the step list and the step preview
    expect(screen.getByText("scheme a")).toBeTruthy();
    // parameters with a test value go to the preview
    fireEvent.change(screen.getByLabelText("Parameter test value"), { target: { value: "closed" } });
    fireEvent.click(screen.getByText("Preview steps"));
    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter(([u]) => String(u).includes("/preview"));
      expect(JSON.parse(String(calls[calls.length - 1][1]?.body)).params).toEqual({ open_status: "closed" });
    });
    // add a step
    fireEvent.change(screen.getByLabelText("Step type to add"), { target: { value: "pivot" } });
    fireEvent.click(screen.getByText("Add step"));
    expect(screen.getByLabelText("Pivot column")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Steps" }).textContent).toContain("pivot");
  });

  it("offers to start a multi-step build from a SQL model", async () => {
    const spec: ModelSpec = { ...stepped(), build: { mode: "sql", sql: "SELECT * FROM txn" } };
    mockFetch({
      "GET /api/domains/d/models/ms": { spec, status: "draft", yaml: "", sql: "SELECT * FROM txn", runs: [], has_published: false, target_columns: [], build_error: null },
      "GET /api/domains/d/model-inputs": { objects: [], models: [] },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    wrap(<ModelDesigner domain="d" model="ms" />);
    fireEvent.click(await screen.findByRole("button", { name: /Build/ }));
    fireEvent.mouseDown(await screen.findByRole("tab", { name: /Steps/ }));
    fireEvent.click(await screen.findByText("Start a multi-step build"));
    expect((await screen.findByRole("list", { name: "Steps" })).textContent).toContain("result");
    expect(screen.getByLabelText("Step SQL")).toHaveProperty("value", "SELECT * FROM txn");
  });

  it("declares the load on the review step", async () => {
    const spec = stepped();
    mockFetch({
      "GET /api/domains/d/models/ms": { spec, status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null },
      "GET /api/domains/d/model-inputs": { objects: [], models: [] },
      "POST /api/domains/d/models/preview": { ok: true, errors: [], error: null, tests: [], steps: [] },
    });
    wrap(<ModelDesigner domain="d" model="ms" />);
    fireEvent.click(await screen.findByText("Declare the load"));
    expect(screen.getByLabelText("Load pattern")).toHaveProperty("value", "merge");
    expect(screen.getByLabelText("Publish")).toHaveProperty("value", "wap");
    expect(screen.getByText("Remove keys the model no longer produces")).toBeTruthy();
  });
});
