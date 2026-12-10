// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AssistantCheck, QueryResult, QueryTable } from "../api";
import { CheckCard } from "../assistant/AssistantPanel";
import { routeContext, withEditorSql } from "../assistant/context";
import { href, parseRoute, type QueryParams } from "../router";
import { QueryPage, scopeFor, scopeLabel, toCsv } from "./QueryPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const NONE: QueryParams = { object: null, model: null, batch: null, layer: null, saved: null, sql: null };

const table = (name: string, over: Partial<QueryTable> = {}): QueryTable => {
  const [layer, t] = name.split(".");
  return {
    name, layer, table: t, kind: "object", ref: "adyen_settlement_detail", system: "adyen", exists: true, rows: 40,
    columns: [{ name: "psp_reference", type: "string" }, { name: "gross_credit", type: "decimal(18, 2)" }],
    snapshot_id: 1, updated: "2026-12-06T03:00:00+00:00", ...over,
  };
};

const TABLES = {
  domain: "d", engine: "local", limits: [50, 200, 1000, 5000], default_limit: 200, max_limit: 5000, timeout_s: 30,
  tables: [
    table("staging.fin_x"),
    table("datalake.fin_x"),
    table("base.settlement_entry", { kind: "model", ref: "settlement_entry", exists: false, rows: null, columns: [] }),
  ],
};

const RESULT: QueryResult = {
  sql: "SELECT * FROM datalake.fin_x", engine: "local", limit: 200,
  columns: [{ name: "psp_reference", type: "string" }, { name: "gross_credit", type: "decimal128(18, 2)" }],
  rows: [{ psp_reference: "P1", gross_credit: "10.00" }, { psp_reference: "P2", gross_credit: null }],
  row_count: 2, truncated: true, total: 40, elapsed_ms: 12,
  tables: [{ name: "datalake.fin_x", rows: 40, snapshot_id: 1 }],
};

function mockFetch(routes: Record<string, unknown | (() => Response)>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const hit = Object.entries(routes).find(([k]) => `${method} ${url}`.includes(k));
    if (hit && typeof hit[1] === "function") return (hit[1] as () => Response)();
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("query routes and helpers", () => {
  it("parses and builds query links", () => {
    expect(parseRoute("#/query/d")).toEqual({ page: "query", domain: "d", params: NONE });
    const link = href.query("d", { object: "x", batch: "b1", layer: "staging" });
    expect(link).toBe("#/query/d?object=x&batch=b1&layer=staging");
    expect(parseRoute(link)).toEqual({ page: "query", domain: "d", params: { ...NONE, object: "x", batch: "b1", layer: "staging" } });
    expect((parseRoute("#/query/d?sql=SELECT+1") as { params: QueryParams }).params.sql).toBe("SELECT 1");
  });

  it("picks the saved-query scope from the page", () => {
    expect(scopeFor("d", { ...NONE, model: "m" })).toEqual({ kind: "model", ref: "m" });
    expect(scopeFor("d", { ...NONE, object: "o" })).toEqual({ kind: "object", ref: "o" });
    expect(scopeLabel(scopeFor("d", NONE))).toBe("Whole domain");
  });

  it("writes CSV with quoting", () => {
    expect(toCsv(["a", "b"], [{ a: 'x,"y"', b: null }, { a: 1, b: "2" }])).toBe('a,b\n"x,""y""",\n1,2');
  });

  it("gives the assistant the page and the editor SQL", () => {
    const ctx = routeContext(parseRoute("#/query/d?object=x"));
    expect(ctx).toEqual({ page: "query", domain: "d", object: "x" });
    expect(withEditorSql(ctx).sql).toBeUndefined();
  });
});

describe("query page", () => {
  it("lists tables, runs a query with the chosen limit and shows the rows", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/d/query/tables": TABLES,
      "GET /api/domains/d/saved-queries": [],
      "POST /api/domains/d/query": RESULT,
      "GET /api/engines": [{ value: "local", label: "Local", available: true, reason: "", default: true }],
    });
    wrap(<QueryPage domain="d" params={NONE} />);
    expect(await screen.findByText("2 of 3 with data")).toBeTruthy();
    expect(screen.getByText("1 hidden")).toBeTruthy(); // the model table is not written yet, so the list hides it (D126)
    fireEvent.click(screen.getByLabelText("Show columns of datalake.fin_x"));
    expect(screen.getAllByText("gross_credit").length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByTitle("Insert datalake.fin_x")[0]);
    const editor = screen.getByLabelText("SQL") as HTMLTextAreaElement;
    expect(editor.value).toBe("datalake.fin_x");
    fireEvent.change(editor, { target: { value: "SELECT * FROM datalake.fin_x" } });
    fireEvent.change(screen.getByLabelText("Row limit"), { target: { value: "50" } });
    fireEvent.keyDown(editor, { key: "Enter", ctrlKey: true });
    expect(await screen.findByText("First 2 of 40 rows")).toBeTruthy();
    expect(screen.getByText("P1")).toBeTruthy();
    expect(screen.getByText("Showing the first 2 rows")).toBeTruthy();
    const call = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith("/query") && i?.method === "POST");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ sql: "SELECT * FROM datalake.fin_x", limit: 50, engine: "local" });
  });

  it("shows why a write was refused", async () => {
    mockFetch({
      "GET /api/domains/d/query/tables": TABLES,
      "GET /api/domains/d/saved-queries": [],
      "POST /api/domains/d/query": () =>
        new Response(JSON.stringify({ detail: "the query panel is read-only: only SELECT queries run here (DELETE was refused)" }), { status: 422 }),
    });
    wrap(<QueryPage domain="d" params={{ ...NONE, sql: "DELETE FROM datalake.fin_x" }} />);
    fireEvent.click(await screen.findByRole("button", { name: /Run/ }));
    expect(await screen.findByText("The query did not run")).toBeTruthy();
    expect(screen.getByText(/DELETE was refused/)).toBeTruthy();
  });

  it("opens an object's starter query, runs it, and saves it to the object", async () => {
    const saved = {
      id: "q1", name: "Current rows", sql: "SELECT * FROM datalake.fin_x", description: null,
      scope: { kind: "object", ref: "x" }, created: "2026-12-06T03:00:00Z", updated: "2026-12-06T03:00:00Z",
    };
    const fetchMock = mockFetch({
      "GET /api/domains/d/query/tables": TABLES,
      "GET /api/domains/d/query/starter": { sql: "SELECT * FROM datalake.fin_x", table: "datalake.fin_x", scope: { kind: "object", ref: "x" } },
      "GET /api/domains/d/saved-queries": [],
      "POST /api/domains/d/saved-queries": saved,
      "POST /api/domains/d/query": { ...RESULT, truncated: false, total: 2 },
    });
    wrap(<QueryPage domain="d" params={{ ...NONE, object: "x" }} />);
    expect(await screen.findByText("2 rows")).toBeTruthy(); // the starter runs by itself
    const starter = fetchMock.mock.calls.find(([u]) => String(u).includes("/query/starter"));
    expect(String(starter?.[0])).toContain("object=x");
    expect(screen.getByLabelText("Saved query scope")).toHaveProperty("value", "object:x");
    fireEvent.click(screen.getByRole("button", { name: /Save query/ }));
    fireEvent.change(screen.getByLabelText("Query name"), { target: { value: "Current rows" } });
    fireEvent.click(screen.getByRole("button", { name: /Save as new/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith("/saved-queries") && i?.method === "POST");
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ name: "Current rows", sql: "SELECT * FROM datalake.fin_x", kind: "object", ref: "x" });
    });
    expect(await screen.findByText("saved")).toBeTruthy();
  });
});

describe("assistant requirement check", () => {
  it("shows the verdict, the numbers and a link to the query", () => {
    const check: AssistantCheck = {
      id: "c1", domain: "d", requirement: "No negative credits", sql: "SELECT * FROM datalake.fin_x WHERE gross_credit < 0",
      expect: "no_rows", count: null, status: "failed", rows: 3, detail: "3 rows break it", sample: [],
      href: "#/query/d?sql=SELECT",
    };
    render(<CheckCard check={check} />);
    expect(screen.getByText("No negative credits")).toBeTruthy();
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.getByText(/3 rows break it · expects no rows/)).toBeTruthy();
    expect(screen.getByText("Open in query").closest("a")?.getAttribute("href")).toBe("#/query/d?sql=SELECT");
  });
});
