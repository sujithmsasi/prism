// @vitest-environment jsdom
// Wide displays (D126): full-width pages, the query table browser by layer, and the Salesforce objects already in PRISM.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { ObjectSummary, QueryTable } from "../api";
import { AppShell, mainClass, PAGE_WIDTH_KEY } from "../components/layout/AppShell";
import { readPersisted } from "../lib/persist";
import { browserLayers, QueryPage } from "./QueryPage";
import { InPrismObjects, sfExtractLabel } from "./SalesforceSource";
import { href, type QueryParams } from "../router";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const hit = Object.entries(routes).find(([k]) => key.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

describe("page width", () => {
  it("uses the whole window by default and keeps the centred column as a choice", () => {
    expect(mainClass("full")).not.toMatch(/max-w-/);
    expect(mainClass("full")).toContain("w-full");
    expect(mainClass("centered")).toContain("max-w-[1440px]");
    expect(mainClass("centered")).toContain("mx-auto");
  });

  it("renders pages full width and remembers Centered from the theme menu", async () => {
    mockFetch({ "/api/domains": [], "/api/health": { engine: "local_iceberg" } });
    Element.prototype.scrollTo = vi.fn(); // the assistant panel scrolls its log; jsdom has no layout
    wrap(
      <AppShell route={{ page: "home" }} crumbs={[{ label: "All domains" }]}>
        <p>page body</p>
      </AppShell>,
    );
    const main = screen.getByRole("main");
    expect(main.getAttribute("data-width")).toBe("full");
    expect(main.className).not.toMatch(/max-w-/);
    fireEvent.keyDown(screen.getByLabelText("Theme and layout"), { key: "Enter" });
    fireEvent.click(await screen.findByText("Centered"));
    expect(screen.getByRole("main").getAttribute("data-width")).toBe("centered");
    expect(screen.getByRole("main").className).toContain("max-w-[1440px]");
    expect(readPersisted(PAGE_WIDTH_KEY, "full")).toBe("centered");
  });
});

const NONE: QueryParams = { object: null, model: null, batch: null, layer: null, saved: null, sql: null };

const t = (name: string, over: Partial<QueryTable> = {}): QueryTable => {
  const [layer, table] = name.split(".");
  return {
    name, layer, table, kind: "object", ref: table.replace(/^fin_/, ""), system: "adyen", exists: true, rows: 10,
    columns: [{ name: "psp_reference", type: "string" }], snapshot_id: 1, updated: null, ...over,
  };
};

const TABLES: QueryTable[] = [
  t("base.fin_payouts"),
  t("staging.fin_payouts"),
  t("staging.fin_bank_ack", { exists: false, rows: null, columns: [] }),
  t("datalake.fin_payouts"),
  t("datalake.fin_settlement", { columns: [{ name: "gross_credit", type: "decimal(18, 2)" }] }),
  t("datalake.fin_bank_ack", { exists: false, rows: null, columns: [] }),
];

describe("table browser layers", () => {
  it("groups by layer in layer order, data first, and hides empty tables when asked", () => {
    const all = browserLayers(TABLES, "", "all", false);
    expect(all.map((g) => g.layer)).toEqual(["staging", "datalake", "base"]);
    expect(all[1].tables.map((x) => x.table)).toEqual(["fin_payouts", "fin_settlement", "fin_bank_ack"]);
    expect(all[1]).toMatchObject({ total: 3, written: 2 });
    expect(browserLayers(TABLES, "", "all", true)[1].tables.map((x) => x.table)).toEqual(["fin_payouts", "fin_settlement"]);
    expect(browserLayers(TABLES, "", "datalake", false).map((g) => g.layer)).toEqual(["datalake"]);
    // the filter matches table, object and column names
    expect(browserLayers(TABLES, "gross", "all", false).flatMap((g) => g.tables.map((x) => x.name))).toEqual(["datalake.fin_settlement"]);
  });
});

describe("query page table browser", () => {
  const routes = {
    "GET /api/domains/d/query/tables": { domain: "d", engine: "local", limits: [50, 200], default_limit: 200, max_limit: 5000, timeout_s: 30, tables: TABLES },
    "GET /api/domains/d/saved-queries": [],
  };
  const tableNames = () => screen.queryAllByTestId("query-table").map((el) => el.textContent ?? "");

  it("opens with layers collapsed except the datalake, and hides tables without data", async () => {
    mockFetch(routes);
    wrap(<QueryPage domain="d" params={NONE} />);
    expect(await screen.findByText("4 of 6 with data")).toBeTruthy();
    expect(screen.getByLabelText("Expand staging").getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByLabelText("Collapse datalake").getAttribute("aria-expanded")).toBe("true");
    expect(tableNames()).toHaveLength(2); // datalake's two tables with data
    expect(screen.queryByText("no data")).toBeNull();
    expect(screen.getByText("2 hidden")).toBeTruthy();

    fireEvent.click(screen.getByLabelText("Expand staging"));
    expect(tableNames()).toHaveLength(3);
    fireEvent.click(screen.getByLabelText("Hide tables without data"));
    expect(tableNames()).toHaveLength(5);
    expect(screen.getAllByText("no data")).toHaveLength(2);
    fireEvent.click(screen.getByLabelText("Collapse datalake"));
    expect(tableNames()).toHaveLength(2); // staging only
  });

  it("picks one database like a catalog browser, and a filter opens every layer with a match", async () => {
    mockFetch(routes);
    wrap(<QueryPage domain="d" params={NONE} />);
    await screen.findByText("4 of 6 with data");
    const db = screen.getByLabelText("Database") as HTMLSelectElement;
    expect([...db.options].map((o) => o.textContent)).toEqual([
      "All layers (6)", "staging (1 of 2 with data)", "datalake (2 of 3 with data)", "base (1 of 1 with data)",
    ]);
    fireEvent.change(db, { target: { value: "base" } });
    expect(screen.queryByLabelText(/Expand|Collapse/)).toBeNull(); // one database: no layer headers
    expect(screen.queryByText(/hidden$/)).toBeNull(); // base has no empty table; the count is for the database picked
    expect(tableNames()).toEqual([expect.stringContaining("fin_payouts")]);
    fireEvent.change(db, { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Filter tables"), { target: { value: "payouts" } });
    expect(tableNames()).toHaveLength(3); // staging, datalake and base, though staging and base were collapsed
    expect(readPersisted("prism.query.d.database", "")).toBe("all");
  });

  it("opens on the layer the link names", async () => {
    mockFetch(routes);
    wrap(<QueryPage domain="d" params={{ ...NONE, layer: "staging", sql: "SELECT 1" }} />);
    await screen.findByText("4 of 6 with data");
    expect(screen.getByLabelText("Collapse staging")).toBeTruthy();
    expect(screen.getByLabelText("Expand datalake")).toBeTruthy();
  });

  it("opens the linked layer even when another database or a collapsed layer was saved", async () => {
    window.localStorage.setItem("prism.query.d.database", JSON.stringify("base"));
    window.localStorage.setItem("prism.query.d.expanded", JSON.stringify({ staging: false }));
    mockFetch(routes);
    wrap(<QueryPage domain="d" params={{ ...NONE, layer: "staging", sql: "SELECT 1" }} />);
    await screen.findByText("4 of 6 with data");
    expect((screen.getByLabelText("Database") as HTMLSelectElement).value).toBe("staging");
    expect(tableNames()).toEqual([expect.stringContaining("fin_payouts")]);
  });

  it("hides the table list to give the editor the width, and brings it back", async () => {
    mockFetch(routes);
    wrap(<QueryPage domain="d" params={NONE} />);
    await screen.findByText("4 of 6 with data");
    fireEvent.click(screen.getByLabelText("Hide the table list"));
    expect(screen.queryByTestId("table-browser")).toBeNull();
    expect(readPersisted("prism.query.browserOpen", true)).toBe(false);
    fireEvent.click(screen.getByLabelText("Show the table list"));
    expect(screen.getByTestId("table-browser")).toBeTruthy();
  });

  it("shows every table with the hint when nothing has data yet", async () => {
    mockFetch({ ...routes, "GET /api/domains/d/query/tables": { ...routes["GET /api/domains/d/query/tables"], tables: TABLES.map((x) => ({ ...x, exists: false })) } });
    wrap(<QueryPage domain="d" params={NONE} />);
    expect(await screen.findByText(/No table has data yet/)).toBeTruthy();
    expect(tableNames()).toHaveLength(3); // the datalake's three, not hidden
  });
});

const sfObject = (object: string, over: Partial<ObjectSummary> = {}): ObjectSummary => ({
  domain: "d", object, owner: "o", system: "crm", connector: "salesforce", freshness_tier: "daily", load_mode: "append",
  history: "scd2", table_name: object, column_count: 5, key: ["id"], spec_version: 1, last_run: null,
  tests: { total: 0, passed: 0, failed: 0 } as never, open_alerts: 0, health: "never_run", base_rows: 0,
  source: { api: "bulk_api", sobject: "Account", extract: "incremental" }, ...over,
});

describe("Salesforce objects already in PRISM", () => {
  it("lists them as a table with the Salesforce object, API, extract, health, last run and links", () => {
    const objects = [
      sfObject("lead_status", { source: { api: "rest_api", sobject: "LeadStatus", extract: "full" } }),
      sfObject("accepted_event_relation", {
        source: { api: "bulk_api", sobject: "AcceptedEventRelation", extract: "incremental" },
        health: "healthy",
        datalake_rows: 1234,
        last_run: { batch_id: "b1", file: "", status: "loaded", message: "", started: "2026-12-09T10:00:00Z", finished: "2026-12-09T10:01:00Z", rows: {} },
      }),
    ];
    render(<InPrismObjects domain="d" objects={objects} />);
    const table = within(screen.getByTestId("sf-in-prism"));
    expect(table.getByText("In PRISM from this system")).toBeTruthy();
    expect(table.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Object", "Salesforce object", "API", "Extract", "Health", "Last run", "Rows in datalake", "",
    ]);
    const rows = table.getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("accepted_event_relation"); // sorted by name
    expect(rows[0].textContent).toContain("AcceptedEventRelation");
    expect(rows[0].textContent).toContain("Bulk API 2.0");
    expect(rows[0].textContent).toContain("Healthy");
    expect(rows[0].textContent).toContain("1,234");
    expect(rows[1].textContent).toContain("REST API");
    expect(rows[1].textContent).toContain("Full every run");
    expect(rows[1].textContent).toContain("Never");
    expect(table.getByLabelText("Open lead_status").getAttribute("href")).toBe(href.object("d", "lead_status"));
    expect(table.getByLabelText("Edit the spec of lead_status").getAttribute("href")).toBe(href.edit("d", "lead_status"));
  });

  it("filters a long list and says when there is nothing yet", () => {
    const many = Array.from({ length: 10 }, (_, i) => sfObject(`obj_${i}`, { source: { api: "bulk_api", sobject: `Obj${i}__c`, extract: "incremental" } }));
    render(<InPrismObjects domain="d" objects={many} />);
    fireEvent.change(screen.getByLabelText("Filter objects in PRISM"), { target: { value: "obj7__c" } });
    expect(screen.getAllByRole("row")).toHaveLength(2);
    cleanup();
    render(<InPrismObjects domain="d" objects={[]} />);
    expect(screen.getByText(/No objects yet/)).toBeTruthy();
    expect(sfExtractLabel("incremental")).toBe("Changes since last pull");
    expect(sfExtractLabel("full", "pubsub_api")).toBe("Change events");
  });
});
