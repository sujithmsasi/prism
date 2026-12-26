// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec, PickableInput } from "../api";
import { parseRoute } from "../router";
import { ModelDesigner } from "./ModelDesigner";
import { ModelsPage } from "./ModelsPage";
import { addInput, aliasFor, compileMapping, emptySpec, leftColumns, parseKey, removeInput, toSql } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const pick = (ref: string, columns: string[], key: string[]): PickableInput => ({
  ref, kind: "object", system: "erp_core", connector: "jdbc", key, data: "synthetic",
  columns: columns.map((name) => ({ name, type: "string" })),
});

const LINE = pick("gl_journal_line", ["journal_id", "line_number", "account_id"], ["journal_id", "line_number"]);
const ACCT = pick("gl_account", ["account_id", "account_name"], ["account_id"]);

function mapped(): ModelSpec {
  let s = { ...emptySpec("finance_accounting"), model: "m1" };
  s = addInput(addInput(s, LINE), ACCT);
  s.build.mapping = {
    primary: "gjl",
    joins: [{ input: "ga", how: "left", on: [{ left: "gjl.account_id", right: "account_id" }] }],
    filters: ["gjl.line_number > 0"],
    columns: [
      { name: "journal_id", expr: "gjl.journal_id" },
      { name: "account_name", expr: "ga.account_name" },
    ],
  };
  s.key = ["journal_id", "account_name"];
  return s;
}

describe("model editing helpers", () => {
  it("makes short unique aliases like core", () => {
    expect(aliasFor("gl_journal_line", [])).toBe("gjl");
    expect(aliasFor("gl_journal_line", ["gjl"])).toBe("gjl2");
    expect(aliasFor("currency", [])).toBe("currency");
    expect(aliasFor("open_role", [])).toBe("or2");
  });

  it("adds inputs once and makes the first one primary", () => {
    const s = addInput(addInput(addInput(emptySpec("d"), LINE), ACCT), LINE);
    expect(s.inputs.map((i) => i.alias)).toEqual(["gjl", "ga"]);
    expect(s.build.mapping?.primary).toBe("gjl");
  });

  it("removing an input drops its joins, columns and key parts", () => {
    const s = removeInput(mapped(), "ga");
    expect(s.build.mapping?.joins).toEqual([]);
    expect(s.build.mapping?.columns.map((c) => c.name)).toEqual(["journal_id"]);
    expect(s.key).toEqual(["journal_id"]);
  });

  it("compiles a mapping to the same SQL as core", () => {
    expect(compileMapping(mapped().build.mapping!)).toBe(
      "SELECT\n  gjl.journal_id AS journal_id,\n  ga.account_name AS account_name\nFROM gjl\n" +
        "LEFT JOIN ga ON gjl.account_id = ga.account_id\nWHERE (gjl.line_number > 0)",
    );
    const sql = toSql(mapped());
    expect(sql.build.mode).toBe("sql");
    expect(sql.build.sql).toContain("LEFT JOIN ga");
  });

  it("offers only columns of inputs joined earlier on the left of a join", () => {
    const cols = (ref: string) => (ref === "gl_account" ? ["account_id", "account_name"] : ["journal_id", "account_id"]);
    expect(leftColumns(mapped(), "ga", cols)).toEqual(["gjl.journal_id", "gjl.account_id"]);
    expect(parseKey("a, b  c")).toEqual(["a", "b", "c"]);
  });

  it("parses model routes", () => {
    expect(parseRoute("#/models/finance_accounting")).toEqual({ page: "models", domain: "finance_accounting", layer: null });
    expect(parseRoute("#/models/finance_accounting/new")).toEqual({ page: "model", domain: "finance_accounting", model: "new", layer: null, prompt: null });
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

describe("models pages", () => {
  it("lists models with inputs and status", async () => {
    mockFetch({
      "GET /api/domains/d/models": [
        { model: "settlement_entry", layer: "base", description: "Entries", status: "baseline", inputs: ["adyen_settlement_detail", "currency"], mode: "mapping", key: ["k"], last_run: null },
      ],
    });
    wrap(<ModelsPage domain="d" />);
    expect(await screen.findByText("settlement_entry")).toBeTruthy();
    expect(screen.getByText("currency")).toBeTruthy();
    expect(screen.getByText("In repo", { selector: "span, div" })).toBeTruthy();
  });

  it("walks the wizard: target, inputs, suggest, verify with tests and a data popup, review columns", async () => {
    const suggested = mapped();
    const fetchMock = mockFetch({
      "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
      "POST /api/domains/d/models/suggest": { spec: suggested, notes: ["gl_account joins on gjl.account_id = ga.account_id."] },
      "POST /api/domains/d/models/preview": {
        ok: true, errors: [], error: null, sql: "SELECT\n  gjl.journal_id\nFROM gjl", row_count: 2,
        inputs: [{ alias: "gjl", ref: "gl_journal_line", kind: "object", rows: 2, source: "synthetic", columns: ["journal_id"] }],
        columns: [{ name: "journal_id", type: "int32" }], rows: [{ journal_id: 1 }, { journal_id: 2 }],
        target_columns: [{ name: "journal_id", type: "int", description: "Journal entry id" }],
        warnings: [
          { kind: "missing_columns", input: "ga", columns: ["region"], message: "The datalake for gl_account does not have region yet, so it is blank in this run. No file with this column has been loaded yet. Load one to fill it." },
          { kind: "unmatched", input: "ga", message: "1 of 2 rows find no match in ga." },
        ],
        tests: [{ name: "key_unique", kind: "generated", status: "passed", failed_rows: 0, message: "key is unique", samples: [] }],
      },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    wrap(<ModelDesigner domain="d" model="new" />);
    const next = () => screen.getByRole("button", { name: /^Next/ }) as HTMLButtonElement;
    expect(next().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "m1" } });
    fireEvent.click(next());
    expect(next().disabled).toBe(true); // no inputs yet
    fireEvent.click(await screen.findByLabelText("Add gl_journal_line"));
    fireEvent.click(await screen.findByLabelText("Add gl_account"));
    expect(screen.getAllByText("primary").length).toBe(1);
    fireEvent.click(next());
    expect(screen.getByRole("tab", { name: /Ask the agent/ }).getAttribute("aria-selected")).toBe("true"); // a new model starts with the agent
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Visual/ }));
    fireEvent.click(await screen.findByText("Suggest joins and columns"));
    expect(await screen.findByText("gl_account joins on gjl.account_id = ga.account_id.")).toBeTruthy();
    const suggestCall = fetchMock.mock.calls.find(([u]) => String(u).includes("/suggest"));
    expect(JSON.parse(String(suggestCall?.[1]?.body)).inputs.map((i: { ref: string }) => i.ref)).toEqual(["gl_journal_line", "gl_account"]);
    fireEvent.click(next()); // Verify runs the preview by itself
    expect(await screen.findByText("1 of 2 rows find no match in ga.")).toBeTruthy();
    expect(screen.getByText("Unmatched rows")).toBeTruthy();
    expect(screen.getByText("Columns not loaded yet")).toBeTruthy(); // a spec column the datalake has not loaded (D158)
    expect(screen.getByText(/gl_account does not have region yet/)).toBeTruthy();
    expect(screen.getByText("key is unique")).toBeTruthy();
    expect(screen.getByText("1 of 1")).toBeTruthy();
    await waitFor(() => expect(screen.getByLabelText("Key columns")).toHaveProperty("value", "journal_id, account_name"));
    fireEvent.click(screen.getByText("View output data"));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("first 2 of 2 rows");
    fireEvent.click(screen.getByLabelText("Close"));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(next());
    expect(await screen.findByText("Target columns (1)")).toBeTruthy();
    expect(screen.getByText("Journal entry id")).toBeTruthy();
    fireEvent.click(screen.getAllByText("View SQL")[0]);
    expect(screen.getByRole("dialog").textContent).toContain("FROM gjl");
  });

  it("shows the list to pick from first and the selected inputs after it (D222)", async () => {
    mockFetch({
      "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    wrap(<ModelDesigner domain="d" model="new" />);
    fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "m1" } });
    fireEvent.click(screen.getByRole("button", { name: /^Next/ }));
    const after = (first: Element, second: Element) => !!(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);
    const list = screen.getByRole("group", { name: "Catalog" });
    const selected = screen.getByRole("group", { name: "Selected (0)" });
    expect(after(list, selected)).toBe(true);
    fireEvent.click(await screen.findByLabelText("Add gl_account"));
    // The picked object leaves the list on the left and shows on the right.
    const chosen = screen.getByRole("group", { name: "Selected (1)" });
    expect(chosen.textContent).toContain("gl_account");
    expect(list.textContent).not.toContain("gl_account");
    expect(after(list, chosen)).toBe(true);
  });

  it("keeps the speed a person set through a suggestion, and shows a refused refresh beside its field (D183, A11)", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
      "POST /api/domains/d/models/suggest": { spec: mapped(), notes: ["Drafted."] },
      "GET /api/freshness/standards": { intraday: { every: "30 minutes", allowed_delay: "15 minutes", slowest: "1 hour" } },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    const answer = fetchMock.getMockImplementation()!;
    const refusal = "an intraday table is refreshed more than once a day, not every 24 hours.";
    fetchMock.mockImplementation(async (input, init) =>
      init?.method === "PUT" ? new Response(JSON.stringify({ detail: [{ path: "refresh", message: refusal }] }), { status: 422 }) : answer(input, init));
    wrap(<ModelDesigner domain="d" model="new" />);
    const next = () => screen.getByRole("button", { name: /^Next/ });
    fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "m1" } });
    fireEvent.change(screen.getByLabelText("Latency"), { target: { value: "intraday" } });
    fireEvent.change(screen.getByLabelText("Refresh every, unit"), { target: { value: "hour" } });
    fireEvent.change(screen.getByLabelText("Refresh every"), { target: { value: "24" } });
    fireEvent.click(next());
    fireEvent.click(await screen.findByLabelText("Add gl_journal_line"));
    fireEvent.click(next());
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Visual/ }));
    fireEvent.click(await screen.findByText("Suggest joins and columns"));
    expect(await screen.findByText("Drafted.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    expect(await screen.findByText(/^Please check the form\. refresh: an intraday table/)).toBeTruthy();
    const put = fetchMock.mock.calls.find(([, i]) => i?.method === "PUT");
    expect(JSON.parse(String(put?.[1]?.body)).spec).toMatchObject({ freshness_tier: "intraday", refresh: { every: "24 hours" } });
    fireEvent.click(screen.getByRole("button", { name: /Target/ }));
    expect(screen.getByText(refusal)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Refresh every"), { target: { value: "1" } });
    await waitFor(() => expect(screen.queryByText(refusal)).toBeNull());
  });

  it("links a published model to the request that published it", async () => {
    mockFetch({
      "GET /api/domains/d/models/m1": {
        spec: mapped(), status: "published", yaml: "", sql: "SELECT 1", runs: [], has_published: true, target_columns: [], build_error: null,
      },
      "GET /api/engines": [{ value: "local", label: "Local", available: true, reason: "", default: true }],
      "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
      "GET /api/domains/d/requests?model=m1": [
        { id: "REQ-1", title: "Daily totals", stage: "live", stage_title: "Live", created: "x", created_by: "e", updated: null, model: "m1", model_name: "m1", layer: "base", open_questions: 0, open_flags: 0, jira: null, live: { model: "m1", version: 3, by: "steward", time: "2026-12-11T09:40:00Z" } },
      ],
    });
    wrap(<ModelDesigner domain="d" model="m1" />);
    expect((await screen.findByRole("link", { name: /Open REQ-1/ })).getAttribute("href")).toBe("#/requests/d/REQ-1");
    expect(screen.getByText(/Published by REQ-1: Daily totals/)).toBeTruthy();
    expect(screen.getByText(/Version 3 approved by steward/)).toBeTruthy();
  });

  const inRequest = (stage: string, stage_title: string) => ({
    "GET /api/domains/d/models/m1": {
      spec: mapped(), status: "draft", yaml: "", sql: "SELECT 1", runs: [], has_published: false, target_columns: [], build_error: null,
    },
    "GET /api/engines": [{ value: "local", label: "Local", available: true, reason: "", default: true }],
    "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
    "GET /api/model-skills": [],
    "GET /api/settings/llm/status": { state: "not_set_up" },
    "GET /api/domains/d/requests?model=m1": [{ id: "REQ-3", title: "t", stage, stage_title, created: "x", created_by: "e", updated: null, model: "m1", model_name: "m1", layer: "base", open_questions: 0, open_flags: 0, jira: null }],
  });

  it("takes the saved model into its request with no agent build, then opens the request (D207)", async () => {
    let release: () => void = () => {};
    const fetchMock = mockFetch(inRequest("build", "Build"));
    const others = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      if (!String(input).includes("/use-model")) return others(input, init);
      await new Promise<void>((r) => (release = r));
      return new Response(JSON.stringify({ id: "REQ-3", domain: "d" }), { status: 200 });
    });
    wrap(<ModelDesigner domain="d" model="m1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Use this model in REQ-3/ }));
    const dialog = await screen.findByRole("dialog", { name: "Using this model in REQ-3" }); // the page is locked meanwhile
    expect(dialog.textContent).toContain("No agent build runs, so the SQL stays as it is");
    release();
    await waitFor(() => expect(window.location.hash).toBe("#/requests/d/REQ-3"));
    expect(fetchMock.mock.calls.filter(([, i]) => i?.method === "POST").map(([u]) => String(u)).filter((u) => u.includes("/requests/"))).toEqual(["/api/domains/d/requests/REQ-3/use-model"]);
    window.location.hash = "";
  });

  it("keeps Use this model off while there are unsaved changes (D207)", async () => {
    mockFetch(inRequest("verify", "Verify"));
    wrap(<ModelDesigner domain="d" model="m1" />);
    const use = (await screen.findByRole("button", { name: /Use this model in REQ-3/ })) as HTMLButtonElement;
    expect(use.disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: /Target/ }));
    fireEvent.change(await screen.findByLabelText(/Description/), { target: { value: "changed" } });
    await waitFor(() => expect(use.disabled).toBe(true));
    expect(screen.getByText(/Save the draft first\. Then press/)).toBeTruthy();
  });

  it("starts from the model as it is now, not from an older copy the page remembers (D207)", async () => {
    const routes = inRequest("build", "Build");
    const old = mapped();
    const now = { ...mapped(), description: "changed by the agent build" };
    mockFetch({ ...routes, "GET /api/domains/d/models/m1": { ...routes["GET /api/domains/d/models/m1"], spec: now } });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 60_000 } } });
    client.setQueryData(["models", "d", "detail", "m1"], { ...routes["GET /api/domains/d/models/m1"], spec: old });
    render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
    expect(await screen.findByText("changed by the agent build")).toBeTruthy();
  });

  it("offers Use this model only at Build and Verify (D207)", async () => {
    mockFetch(inRequest("review", "Review and evidence"));
    wrap(<ModelDesigner domain="d" model="m1" />);
    expect(await screen.findByRole("link", { name: /Back to REQ-3/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Use this model/ })).toBeNull();
  });

  it("runs a model on Spark from the review step and shows the live log and the run's log", async () => {
    const spec = mapped();
    const run = {
      run_id: "m1-1", started: "2026-11-30T06:00:00Z", finished: "2026-11-30T06:00:05Z", status: "passed",
      message: "Wrote 2 rows to base.m1", table: "base.m1", rows_out: 2, spec_status: "published", inputs: [], tests: [],
      engine: "spark", log: [{ time: "06:00:01", level: "info", text: "Running the model SQL in Spark SQL" }],
    };
    const fetchMock = mockFetch({
      "GET /api/domains/d/models/m1/data": { table: "base.m1", columns: ["journal_id"], rows: [], total: 2, engine: "spark" },
      "GET /api/domains/d/models/m1": {
        spec, status: "published", yaml: "", sql: "SELECT 1", runs: [run], has_published: true,
        target_columns: [], build_error: null,
      },
      "POST /api/domains/d/models/m1/run": run,
      "POST /api/domains/d/models/preview": { ok: true, errors: [], error: null, sql: "SELECT 1", engine_sql: "SELECT 1", tests: [] },
      "GET /api/engines": [
        { value: "local", label: "Local", available: true, reason: "", default: true },
        { value: "spark", label: "Spark", available: true, reason: "", default: false },
      ],
      "GET /api/run-logs/": { lines: [{ time: "06:00:01", level: "spark", text: "Spark stage 3 done" }], next: 1, done: true, failed: false },
      "GET /api/domains/d/model-inputs": { objects: [LINE, ACCT], models: [] },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
      "GET /api/domains/d/requests?model=m1": [{ id: "REQ-3", title: "t", stage: "build", stage_title: "Build", created: "x", created_by: "e", updated: null, model: "m1", model_name: "m1", layer: "base", open_questions: 0, open_flags: 0, jira: null }],
    });
    wrap(<ModelDesigner domain="d" model="m1" />);
    expect(await screen.findByText("Wrote 2 rows to base.m1")).toBeTruthy();
    expect((await screen.findByRole("link", { name: /Back to REQ-3/ })).getAttribute("href")).toBe("#/requests/d/REQ-3");
    expect((screen.getByRole("button", { name: /Use this model in REQ-3/ }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText("Spark")).toBeTruthy(); // the run's engine badge
    const select = (await screen.findByLabelText("Engine")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "spark" } });
    fireEvent.click(screen.getByRole("button", { name: /Run on Spark/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u, i]) => String(u).includes("/models/m1/run") && i?.method === "POST");
      expect(String(call?.[0])).toMatch(/engine=spark&log_id=model-/);
    });
    fireEvent.click(await screen.findByLabelText("Show 1 Spark line")); // the run is over, so Spark's lines are folded away
    expect(screen.getByText("Spark stage 3 done")).toBeTruthy();
    expect(screen.getByRole("dialog").textContent).toContain("Run log · Spark");
    fireEvent.click(screen.getByLabelText("Close"));
    fireEvent.click(screen.getAllByRole("button", { name: /Log/ }).at(-1)!);
    expect(screen.getByRole("dialog").textContent).toContain("Running the model SQL in Spark SQL");
  });
});
