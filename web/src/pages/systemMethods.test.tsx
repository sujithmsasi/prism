// @vitest-environment jsdom
// A source system delivers data by several methods; New object on the system page opens onboarding for it (D104).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ObjectSummary, SourceSystem, SourceSystemPage as SystemPageData, SourceType } from "../api";
import { href, parseRoute } from "../router";
import { ConnectorOnboarding, FileOnboarding, JdbcOnboarding, SourceTypeStep } from "./OnboardWizard";
import { SourceSystemPage, filterObjects, filtersFrom } from "./SourceSystemPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const withClient = (ui: React.ReactNode) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>
);

const obj = (o: Partial<ObjectSummary>): ObjectSummary => ({
  domain: "fin", object: "x", description: null, owner: "o", system: "adyen", connector: "file_csv", method: "file_csv",
  freshness_tier: "end_of_day", load_mode: "incremental_file", history: "scd1", table_name: "t", column_count: 1, key: ["a"],
  spec_version: 1, last_run: null, tests: { total: 0, passed: 0, failed: 0, warned: 0 }, open_alerts: 0, base_rows: 0,
  health: "never_run", group: null, tags: [], ...o,
});

const ADYEN: SourceSystem = { name: "adyen", methods: [{ connector: "file_csv", landing_location: "landing/fin/adyen/" }] };

const page = (): SystemPageData =>
  ({
    domain: "fin",
    domain_owner: "o",
    system: {
      name: "adyen", description: "PSP reports", object_count: 2, health: "never_run", last_run: null, failed: 0,
      schema_changes: 0, open_drafts: 0, groups: [], freshness_tiers: ["end_of_day"],
      methods: [
        { connector: "file_csv", landing_location: "landing/fin/adyen/", method: "file_csv", object_count: 1, configured: true },
        { connector: "cdc", cdc_tool: "qlik", landing_location: "landing/fin/adyen/cdc/", method: "cdc_qlik", object_count: 1, configured: true },
      ],
    },
    objects: [
      obj({ object: "adyen_payouts" }),
      obj({ object: "adyen_dispute", connector: "cdc", method: "cdc_qlik", load_mode: "incremental_file" }),
    ],
    drafts: [],
    runs: [],
    rename: { allowed: true, reason: null, seeded: true },
    delete: { allowed: true, reason: null, seeded: true },
  }) as unknown as SystemPageData;

describe("source system page", () => {
  it("shows the system's methods instead of one type, with a Method column, a filter and New object", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.includes("/run-groups")) return new Response(JSON.stringify([]));
      if (url.endsWith("/methods")) return new Response(JSON.stringify(ADYEN));
      return new Response(JSON.stringify(page()));
    });
    render(withClient(<SourceSystemPage domain="fin" system="adyen" tab="objects" query={new URLSearchParams()} />));
    await screen.findByText("Ingestion methods");
    expect(screen.getByText("Source system · CSV files · CDC (Qlik)")).toBeTruthy();
    const methods = within(screen.getByRole("list", { name: "Methods" }));
    expect(methods.getByText("landing/fin/adyen/cdc/")).toBeTruthy();
    expect(methods.getAllByText("1 object")).toHaveLength(2);

    const link = screen.getByRole("link", { name: /New object/ });
    expect(link.getAttribute("href")).toBe("#/onboard/fin?system=adyen");

    expect(screen.getByRole("button", { name: /Method/ })).toBeTruthy(); // the sortable column header
    fireEvent.change(screen.getByLabelText("Method"), { target: { value: "cdc_qlik" } });
    expect(screen.getByText("1 of 2 objects")).toBeTruthy();
    expect(screen.queryByText("adyen_payouts")).toBeNull();
    expect(screen.getByText("adyen_dispute")).toBeTruthy();

    // CDC is one method per system: only the methods the system lacks are offered
    const add = screen.getByLabelText("Add method") as HTMLSelectElement;
    expect([...add.options].map((o) => o.value)).toEqual(["", "json", "jdbc", "kafka", "salesforce", "rest_api"]);
    fireEvent.change(add, { target: { value: "jdbc" } });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/source-systems/adyen/methods"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/methods"))?.body).toEqual({ connector: "jdbc", cdc_tool: null });
  });

  it("filters objects by method from the URL", () => {
    const f = filtersFrom(new URLSearchParams("method=cdc_qlik"));
    expect(f.method).toBe("cdc_qlik");
    expect(filterObjects(page().objects, f).map((o) => o.object)).toEqual(["adyen_dispute"]);
    // a summary without a method key (older API) falls back to its connector
    expect(filterObjects([obj({ method: undefined, connector: "jdbc" })], { ...f, method: "jdbc" })).toHaveLength(1);
  });
});

describe("onboarding opened for a source system", () => {
  const TYPES: SourceType[] = [
    { id: "file", label: "File based", connector: "file_csv", runs: true, hint: "Files" },
    { id: "jdbc", label: "JDBC", connector: "jdbc", runs: true, hint: "Tables" },
    { id: "cdc_qlik", label: "CDC (Qlik)", connector: "cdc", cdc_tool: "qlik", runs: true, hint: "Qlik" },
    { id: "cdc_aws_dms", label: "CDC (AWS DMS)", connector: "cdc", cdc_tool: "aws_dms", runs: true, hint: "DMS" },
  ];

  it("routes carry the system", () => {
    expect(href.onboard("fin", null, "adyen")).toBe("#/onboard/fin?system=adyen");
    expect(href.onboard("fin", "cdc_qlik", "adyen")).toBe("#/onboard/fin?type=cdc_qlik&system=adyen");
    expect(parseRoute("#/onboard/fin?type=jdbc&system=adyen")).toEqual({ page: "onboard", domain: "fin", type: "jdbc", system: "adyen" });
    expect(parseRoute("#/onboard/fin")).toEqual({ page: "onboard", domain: "fin", type: null, system: null });
  });

  it("asks for the method first and marks the methods the system has", () => {
    const sys: SourceSystem = { name: "fin_ledger", methods: [{ connector: "cdc", cdc_tool: "qlik", landing_location: "l/" }] };
    render(<SourceTypeStep domain="fin" types={TYPES} system="fin_ledger" sourceSystem={sys} />);
    expect(screen.getByText(/fin_ledger delivers data by CDC \(Qlik\)\. Which method does the new object use\?/)).toBeTruthy();
    expect(screen.getByText("On fin_ledger")).toBeTruthy();
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual(["#/onboard/fin?type=file&system=fin_ledger", "#/onboard/fin?type=jdbc&system=fin_ledger",
      "#/onboard/fin?type=cdc_qlik&system=fin_ledger"]);
    expect(screen.getByText(/already has CDC by another tool/)).toBeTruthy();
  });

  it("adds a CDC method to a file system before drafting the object", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: [{ name: "aps", methods: [{ connector: "jdbc", connection_ref: "PRISM_APS_URL" }] }, ADYEN] }));
      }
      return new Response(JSON.stringify({ id: "d1" }));
    });
    render(withClient(<ConnectorOnboarding domain="fin" type={TYPES[2]} option={null} system="adyen" />));
    await screen.findByText("Runs from change files");
    expect((screen.getByLabelText("Source system") as HTMLSelectElement).value).toBe("adyen");
    expect(screen.getByText(/adyen has no CDC \(Qlik\) method yet/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "adyen_dispute" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "dispute_id" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    const order = calls.filter((c) => c.body).map((c) => c.url.replace(/^.*\/api/, ""));
    expect(order).toEqual(["/domains/fin/source-systems/adyen/methods", "/onboard/connector"]);
    expect(calls[calls.length - 1].body).toMatchObject({ system: "adyen", source: { connector: "cdc" } });
  });

  it("refuses the other CDC tool on a system that has CDC", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: [{ name: "fin_ledger", methods: [{ connector: "cdc", cdc_tool: "qlik", landing_location: "l/" }] }] })));
    render(withClient(<ConnectorOnboarding domain="fin" type={TYPES[3]} option={null} system="fin_ledger" />));
    await screen.findByText(/a system has one CDC tool/);
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "x_obj" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "a" } });
    expect((screen.getByRole("button", { name: /Create draft/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("offers every system for files, preselects the one given and says the method will be added", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: [ADYEN, { name: "aps", methods: [{ connector: "jdbc", connection_ref: "PRISM_APS_URL" }] }] }));
      }
      return new Response(JSON.stringify({ available: false }));
    });
    render(withClient(<FileOnboarding domain="fin" system="aps" />));
    await screen.findByText(/aps has no CSV files method yet/);
    const select = screen.getByLabelText("Source system") as HTMLSelectElement;
    expect(select.value).toBe("aps");
    expect([...select.options].map((o) => o.text)).toEqual(["adyen · CSV files", "aps · JDBC", "New source system…"]);
  });

  it("adds JDBC to a system without it and opens its connection tab", async () => {
    const calls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      calls.push(url);
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: [ADYEN] }));
      }
      return new Response(JSON.stringify(ADYEN));
    });
    render(withClient(<JdbcOnboarding domain="fin" system="adyen" />));
    fireEvent.click(await screen.findByRole("button", { name: "Add JDBC to adyen and connect" }));
    await waitFor(() => expect(window.location.hash).toBe("#/domains/fin/sources/adyen/database"));
    expect(calls.some((u) => u.endsWith("/source-systems/adyen/methods"))).toBe(true);
  });
});
