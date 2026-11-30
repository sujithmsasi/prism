// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { DbConnection, DbTable } from "../api";
import { DatabaseTab, filterTables, importable } from "./DatabaseSource";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const t = (schema: string, table: string, extra: Partial<DbTable> = {}): DbTable => ({
  schema, table, kind: "table", columns: 5, primary_key: ["id"], rows: 40, object: null, draft_id: null, draft_object: null, ...extra,
});

const TABLES = [
  t("ap", "vendor", { object: "vendor" }),
  t("treasury", "cash_position"),
  t("treasury", "loan_facility"),
  t("treasury", "bank_statement_line", { draft_id: "abc123abc123", draft_object: "bank_statement_line" }),
];

const conn = (configured: boolean): DbConnection => ({
  system: "jdbc_extract_system", connection_ref: "PRISM_JDBC_EXTRACT_URL", configured, source: configured ? ".env" : null,
  label: configured ? "sqlite: file finance.db" : null, is_sample: configured, sample_url: "sqlite:///x.db",
  drivers: [{ name: "odbc", label: "ODBC (pyodbc)" }, { name: "sqlite", label: "SQLite (built in)" }], local: false,
});

describe("table helpers", () => {
  it("offers only tables that are not in PRISM and have no open draft", () => {
    expect(importable(TABLES).map((x) => x.table)).toEqual(["cash_position", "loan_facility"]);
  });
  it("filters by schema and by text", () => {
    expect(filterTables(TABLES, "", "ap").map((x) => x.table)).toEqual(["vendor"]);
    expect(filterTables(TABLES, "LOAN", "").map((x) => x.table)).toEqual(["loan_facility"]);
  });
});

function mockApi(configured: boolean) {
  const calls: { url: string; body: unknown }[] = [];
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/connection")) return new Response(JSON.stringify(conn(configured)));
    if (url.endsWith("/tables")) return new Response(JSON.stringify({ system: "s", label: "l", tables: TABLES }));
    if (url.endsWith("/import")) {
      return new Response(JSON.stringify({ results: [{ schema: "treasury", table: "loan_facility", status: "published", object: "loan_facility",
        message: "approved and published", run: { status: "succeeded", batch_id: "b", file: "f", message: "", started: "", finished: "", rows: {}, checks: [], schema_change: null } }] }));
    }
    return new Response("{}");
  });
  return { spy, calls };
}

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <DatabaseTab domain="finance_accounting" system="jdbc_extract_system" />
    </QueryClientProvider>,
  );
}

describe("DatabaseTab", () => {
  it("asks for a connection before listing tables", async () => {
    mockApi(false);
    renderTab();
    expect(await screen.findByText("No connection yet")).toBeTruthy();
    expect(await screen.findByRole("button", { name: /Use the sample database/ })).toBeTruthy();
    expect(screen.getByText("Not set")).toBeTruthy();
  });

  it("lists tables, marks imported ones, and imports the selection", async () => {
    const { calls } = mockApi(true);
    renderTab();
    expect(await screen.findByText("In PRISM · vendor")).toBeTruthy();
    expect(screen.getByText("Draft · bank_statement_line")).toBeTruthy();
    expect((screen.getByLabelText("Select ap.vendor") as HTMLInputElement).disabled).toBe(true);

    fireEvent.click(screen.getByLabelText("Select treasury.loan_facility"));
    fireEvent.click(screen.getByText(/Import, publish and run/));
    expect(await screen.findByText("Imported 1 of 1 tables")).toBeTruthy();
    const call = calls.find((c) => c.url.endsWith("/import"));
    expect(call?.body).toEqual({ tables: [{ schema: "treasury", table: "loan_facility" }], publish: true, run: true });
  });

  it("select all picks only the new tables in view", async () => {
    const { calls } = mockApi(true);
    renderTab();
    await screen.findByText("In PRISM · vendor");
    fireEvent.click(screen.getByLabelText("Select all new tables"));
    fireEvent.click(screen.getByText(/as drafts/));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/import"))).toBe(true));
    const body = calls.find((c) => c.url.endsWith("/import"))?.body as { tables: unknown[]; publish: boolean };
    expect(body.tables).toEqual([{ schema: "treasury", table: "cash_position" }, { schema: "treasury", table: "loan_facility" }]);
    expect(body.publish).toBe(false);
  });
});
