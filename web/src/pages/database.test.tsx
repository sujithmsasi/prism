// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { DbConnection, DbTable, DbType } from "../api";
import { emptyForm, missing, pickType, toPayload } from "./ConnectionForm";
import { AddDatabaseSource, DatabaseTab, filterTables, importable } from "./DatabaseSource";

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
  system: "erp_core", connection_ref: "PRISM_ERP_CORE_URL", configured, source: configured ? ".env" : null,
  label: configured ? "sqlite: file finance.db" : null, is_sample: configured, sample_url: "sqlite:///x.db", details: null,
  drivers: [{ name: "odbc", label: "ODBC (pyodbc)" }, { name: "sqlite", label: "SQLite (built in)" }], local: false,
});

export const TYPES: DbType[] = [
  {
    name: "sqlserver", label: "Microsoft SQL Server", package: "pyodbc", install: "python -m pip install pyodbc", installed: false,
    default_port: 1433, database_label: "Database", note: "", file_based: false,
    auth: [
      { name: "sql", label: "SQL Server login (user and password)", needs_user: true, needs_password: true, hint: "" },
      { name: "windows", label: "Windows authentication (integrated)", needs_user: false, needs_password: false, hint: "nothing is stored" },
    ],
    options: [{ name: "encrypt", label: "Encrypt", default: "yes", choices: ["yes", "no"], hint: "" }],
  },
  {
    name: "sqlite", label: "SQLite file", package: "", install: null, installed: true, default_port: null, database_label: "File path",
    note: "", file_based: true, auth: [{ name: "none", label: "No sign-in", needs_user: false, needs_password: false, hint: "" }], options: [],
  },
];

describe("connection form helpers", () => {
  const sql = pickType(emptyForm(null, false), TYPES[0]);
  it("picking a type sets its first sign-in and option defaults", () => {
    expect(sql.auth).toBe("sql");
    expect(sql.options).toEqual({ encrypt: "yes" });
  });
  it("lists what is still missing for the chosen sign-in", () => {
    expect(missing(sql, TYPES)).toEqual(["host", "user name", "password"]);
    expect(missing({ ...sql, host: "db01", auth: "windows" }, TYPES)).toEqual([]);
    expect(missing({ ...sql, host: "db01", username: "u", password_set: true }, TYPES)).toEqual([]);
    expect(missing(emptyForm(null, true), TYPES)).toEqual([]);
  });
  it("sends no user or password for integrated sign-in", () => {
    const p = toPayload({ ...sql, host: "db01", port: "1433", auth: "windows", username: "x", password: "y" }, TYPES);
    expect(p.details).toMatchObject({ db_type: "sqlserver", host: "db01", port: 1433, auth: "windows", username: "", password: "" });
    expect(toPayload(emptyForm(null, true), TYPES)).toEqual({ use_sample: true });
  });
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
    if (url.endsWith("/database-types")) return new Response(JSON.stringify(TYPES));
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
      <DatabaseTab domain="finance_accounting" system="erp_core" />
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

describe("AddDatabaseSource", () => {
  it("asks for the type and sign-in, shows the library to install, and sends the fields", async () => {
    const { calls } = mockApi(true);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <AddDatabaseSource domain="finance_accounting" onClose={() => undefined} />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Microsoft SQL Server/ }));
    expect(screen.getByText("python -m pip install pyodbc")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Source system name"), { target: { value: "jdbc_extract" } });
    expect(screen.getByText(/Name the business system/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Source system name"), { target: { value: "erp_db" } });
    fireEvent.change(screen.getByLabelText("Host"), { target: { value: "db01" } });
    expect(screen.getByText(/Still needed: user name, password/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Sign-in"), { target: { value: "windows" } });
    expect(screen.queryByLabelText("Password")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Add source/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/systems"))).toBe(true));
    const body = calls.find((c) => c.url.endsWith("/systems"))?.body as { name: string; details: Record<string, unknown> };
    expect(body.name).toBe("erp_db");
    expect(body.details).toMatchObject({ db_type: "sqlserver", host: "db01", auth: "windows", password: "", options: { encrypt: "yes" } });
  });
});
