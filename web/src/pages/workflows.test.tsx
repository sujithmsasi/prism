// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { WorkflowSpec } from "../api";
import { href, parseRoute } from "../router";
import { WorkflowPage, WorkflowsPage, emptyWorkflow, nodeType, removeNode } from "./Workflows";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const hit = Object.entries(routes).find(([k]) => `${method} ${url}`.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

const SPEC: WorkflowSpec = {
  ...emptyWorkflow("d"),
  workflow: "card_daily",
  nodes: [
    { name: "load_cards", object: "paninfo" },
    { name: "card_transactions", model: "card_transaction", after: ["load_cards"] },
    { name: "master_gate", gate: { node: "card_transactions", stop_on: "fail" }, after: ["card_transactions"] },
    { name: "month_end", branch: [{ when: "calendar.is_month_end", then: ["tell_finance"] }, { otherwise: [] }], after: ["master_gate"] },
    { name: "tell_finance", notify: { channel: "finance", message: "Ready" } },
    { name: "merchant", model: "merchant_activity" },
  ],
};
const ANALYSIS = {
  problems: [],
  notes: ["merchant reads what card_transactions writes, so it runs after it."],
  derived: { merchant: ["card_transactions"] },
  external_inputs: [],
  order: ["load_cards", "card_transactions", "master_gate", "merchant", "month_end", "tell_finance"],
  levels: { load_cards: 0, card_transactions: 1, master_gate: 2, merchant: 2, month_end: 3, tell_finance: 4 },
  dependencies: {
    load_cards: [],
    card_transactions: ["load_cards"],
    master_gate: ["card_transactions"],
    merchant: ["card_transactions"],
    month_end: ["master_gate"],
    tell_finance: ["month_end"],
  },
};
const RUN = {
  run_id: "r1",
  workflow: "card_daily",
  business_date: "2026-12-08",
  engine: "local",
  status: "partial",
  message: "4 succeeded, 2 skipped",
  started: "2026-12-09T05:00:00Z",
  finished: "2026-12-09T05:01:00Z",
  nodes: [
    { name: "load_cards", type: "object", target: "paninfo", status: "succeeded", rows_read: 20, rows_written: 20, duration_minutes: 0, started: "", finished: "" },
    { name: "tell_finance", type: "notify", target: null, status: "skipped", reason: "not_chosen", duration_minutes: 0, started: "", finished: "" },
  ],
};
const DETAIL = { spec: SPEC, status: "draft", yaml: "workflow: card_daily\n", analysis: ANALYSIS, runs: [], has_published: false };
const INPUTS = {
  objects: [{ ref: "paninfo", kind: "object", system: "aps", connector: "jdbc", key: [], columns: [], data: "" }],
  models: [
    { ref: "card_transaction", kind: "model", system: "base model", connector: "model", key: [], columns: [], data: "" },
    { ref: "merchant_activity", kind: "model", system: "master model", connector: "model", key: [], columns: [], data: "" },
  ],
};

const wrap = (ui: React.ReactNode) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
};

describe("Workflows", () => {
  it("routes to the list and to one workflow", () => {
    expect(parseRoute("#/workflows/d")).toEqual({ page: "workflows", domain: "d" });
    expect(parseRoute("#/workflows/d/card_daily")).toEqual({ page: "workflow", domain: "d", workflow: "card_daily" });
    expect(href.workflow("d", "card_daily")).toBe("#/workflows/d/card_daily");
  });

  it("removes a node with every reference to it", () => {
    const removed = removeNode(SPEC, "tell_finance");
    expect(removed.nodes.map((n) => n.name)).not.toContain("tell_finance");
    expect(removed.nodes[3].branch?.[0].then).toEqual([]);
    expect(nodeType(SPEC.nodes[3])).toBe("branch");
    expect(nodeType({ name: "p", publish: true })).toBe("publish");
  });

  it("lists workflows with trigger, steps and last run", async () => {
    mockFetch({
      "GET /api/domains/d/workflows": [
        {
          workflow: "card_daily",
          description: "Cards",
          status: "published",
          enabled: true,
          trigger: { type: "schedule", schedule: "cron(0 6 * * ? *)" },
          nodes: 6,
          types: ["object", "model"],
          last_run: { run_id: "r1", status: "failed", business_date: "2026-12-08", started: RUN.started, finished: RUN.finished, message: "" },
        },
      ],
    });
    wrap(<WorkflowsPage domain="d" />);
    expect(await screen.findByText("card_daily")).toBeTruthy();
    expect(screen.getByText("6 steps")).toBeTruthy();
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.getByText("cron(0 6 * * ? *)")).toBeTruthy();
  });

  it("draws the graph with a derived edge, edits a step and runs the workflow", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/d/workflows/card_daily": DETAIL,
      "POST /api/domains/d/workflows/preview": { ok: true, errors: [], yaml: "workflow: card_daily\n", ...ANALYSIS },
      "GET /api/domains/d/model-inputs": INPUTS,
      "GET /api/domains/d/run-groups": [],
      "PUT /api/domains/d/workflows/card_daily": DETAIL,
      "POST /api/domains/d/workflows/rename-node": {
        spec: { ...SPEC, nodes: SPEC.nodes.map((n) => (n.name === "load_cards" ? { ...n, name: "load_pan" } : n.name === "card_transactions" ? { ...n, after: ["load_pan"] } : n)) },
      },
      "POST /api/domains/d/workflows/card_daily/run": RUN,
    });
    const { container } = wrap(<WorkflowPage domain="d" workflow="card_daily" />);
    expect(await screen.findByLabelText("Workflow graph")).toBeTruthy();
    await waitFor(() => expect(container.querySelectorAll('[data-edge="derived"]').length).toBe(1));
    expect(container.querySelectorAll('[data-edge="branch"]').length).toBe(1);
    expect(await screen.findByText("merchant reads what card_transactions writes, so it runs after it.")).toBeTruthy();

    // pick a step and change its object; Save draft becomes available
    fireEvent.click(container.querySelector('[data-node="load_cards"]') as HTMLElement);
    expect(screen.getByLabelText("Object")).toHaveProperty("value", "paninfo");
    fireEvent.change(screen.getByLabelText("Step name"), { target: { value: "load_pan" } });
    fireEvent.blur(screen.getByLabelText("Step name"));
    expect(await screen.findByText("Unsaved changes")).toBeTruthy();
    const rename = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/workflows/rename-node"));
    expect(JSON.parse(String(rename?.[1]?.body))).toMatchObject({ old: "load_cards", new: "load_pan" });
    const save = screen.getByText("Save draft").closest("button") as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false));
    fireEvent.click(save);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/workflows/card_daily") && i?.method === "PUT")).toBe(true));
    const put = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith("/workflows/card_daily") && i?.method === "PUT");
    const body = JSON.parse(String(put?.[1]?.body));
    expect(body.spec.nodes[0].name).toBe("load_pan");
    expect(body.spec.nodes[1].after).toEqual(["load_pan"]);

    // run now shows each step's result
    const run = screen.getByText("Run now").closest("button") as HTMLButtonElement;
    await waitFor(() => expect(run.disabled).toBe(false));
    fireEvent.click(run);
    expect(await screen.findByText("4 succeeded, 2 skipped")).toBeTruthy();
    expect(screen.getByText("Skipped: not chosen by the branch")).toBeTruthy();
  });

  it("adds steps from the palette on a new workflow", async () => {
    mockFetch({
      "POST /api/domains/d/workflows/preview": { ok: false, errors: [{ path: "workflow", message: "workflow names are snake_case" }], problems: [], notes: [] },
      "GET /api/domains/d/model-inputs": INPUTS,
      "GET /api/domains/d/run-groups": [],
    });
    const { container } = wrap(<WorkflowPage domain="d" workflow="new" />);
    expect(screen.getByText("New workflow")).toBeTruthy();
    expect(screen.getByLabelText("Owner")).toBeTruthy();
    expect(screen.getByLabelText("Wait between (min)")).toHaveProperty("value", "5");
    fireEvent.click(screen.getByText("Load object"));
    expect(container.querySelector('[data-node="object_1"]')).toBeTruthy();
    fireEvent.click(screen.getByText("Build model"));
    expect(container.querySelector('[data-node="model_1"]')).toBeTruthy();
    expect(screen.getByLabelText("Model")).toBeTruthy();
    fireEvent.click(screen.getByText("External job"));
    fireEvent.click(screen.getByText("Add argument"));
    expect(screen.getByLabelText("Argument name")).toHaveProperty("value", "arg_1");
    fireEvent.click(screen.getByText(/Override the workflow defaults/));
    expect(screen.getByLabelText("Step attempts")).toHaveProperty("value", "1");
    expect(await screen.findByText(/workflow names are snake_case/)).toBeTruthy();
    expect((screen.getByText("Save draft").closest("button") as HTMLButtonElement).disabled).toBe(true);
  });
});
