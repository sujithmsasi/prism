// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { SourceType } from "../api";
import { queryClient } from "../queries";
import { ConnectorOnboarding, FileOnboarding, JdbcOnboarding, SourceTypeStep } from "./OnboardWizard";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const TYPES: SourceType[] = [
  { id: "file", label: "File based", connector: "file_csv", runs: true, hint: "Files" },
  { id: "jdbc", label: "JDBC", connector: "jdbc", runs: true, hint: "Tables" },
  { id: "cdc_qlik", label: "CDC (Qlik)", connector: "cdc", cdc_tool: "qlik", runs: true, hint: "Qlik" },
  { id: "cdc_aws_dms", label: "CDC (AWS DMS)", connector: "cdc", cdc_tool: "aws_dms", runs: true, hint: "DMS" },
  { id: "kafka", label: "Kafka", connector: "kafka", runs: false, hint: "Topics" },
  {
    id: "salesforce", label: "Salesforce", connector: "salesforce", runs: false, hint: "SF",
    options: [
      { id: "bulk_api", label: "Bulk API", hint: "" },
      { id: "rest_api", label: "REST API", hint: "" },
      { id: "appflow", label: "AppFlow", hint: "" },
      { id: "pubsub_api", label: "Pub/Sub API", hint: "" },
    ],
  },
];

describe("Source type step", () => {
  it("lists every source type and opens the Salesforce APIs", () => {
    render(<SourceTypeStep domain="fin" types={TYPES} />);
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual(["#/onboard/fin?type=file", "#/onboard/fin?type=jdbc", "#/onboard/fin?type=cdc_qlik",
      "#/onboard/fin?type=cdc_aws_dms", "#/onboard/fin?type=kafka"]);
    expect(screen.getAllByText("Runs")).toHaveLength(4);
    fireEvent.click(screen.getByText("Salesforce"));
    expect(screen.getByText("Pub/Sub API").closest("a")?.getAttribute("href")).toBe(
      `#/onboard/fin?type=${encodeURIComponent("salesforce:pubsub_api")}`,
    );
  });
});

describe("Connection details form", () => {
  it("says CDC (Qlik) objects run from change files", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ domain: "fin", owner: "o", source_systems: [], objects: [] })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ConnectorOnboarding domain="fin" type={TYPES[2]} option={null} />
      </QueryClientProvider>,
    );
    await screen.findByText("Runs from change files");
    expect(screen.queryByText("Run not available yet")).toBeNull();
  });

  it("creates a kafka system and drafts the object from typed columns", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", source_systems: [], objects: [] }));
      }
      return new Response(JSON.stringify({ id: "d1" }));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ConnectorOnboarding domain="fin" type={TYPES[4]} option={null} />
      </QueryClientProvider>,
    );
    await screen.findByText("Run not available yet");
    const create = screen.getByRole("button", { name: /Create draft/ });
    expect((create as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("New system name"), { target: { value: "payment_events" } });
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "payment_event" } });
    fireEvent.change(screen.getByLabelText("Topic"), { target: { value: "payments.v1" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "event_id\namount" } });
    expect((create as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(create);
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/source-systems"))?.body).toEqual({ name: "payment_events", connector: "kafka", cdc_tool: null });
    expect(calls.find((c) => c.url.endsWith("/api/onboard/connector"))?.body).toEqual({
      domain: "fin", system: "payment_events", object: "payment_event", source: { topic: "payments.v1", connector: "kafka" },
      columns: ["event_id", "amount"], key: [], sample_id: null,
    });
  });

  it("says Run now pulls records for Bulk API and REST API objects (D120)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ domain: "fin", owner: "o", source_systems: [], objects: [] })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ConnectorOnboarding domain="fin" type={TYPES[5]} option="rest_api" />
      </QueryClientProvider>,
    );
    await screen.findByText("Run now pulls the records from the org");
    expect(screen.getByText(/with the REST API/)).toBeTruthy();
    expect(screen.queryByText("Run not available yet")).toBeNull();
  });

  it("says Run now listens for Pub/Sub API objects and names the optional install (D121)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ domain: "fin", owner: "o", source_systems: [], objects: [] })));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ConnectorOnboarding domain="fin" type={TYPES[5]} option="pubsub_api" />
      </QueryClientProvider>,
    );
    await screen.findByText("Run now listens to the change event channel");
    expect(screen.getByText(/salesforce-pubsub/)).toBeTruthy();
  });

  const mountAppflow = () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [],
          source_systems: [{ name: "crm", methods: [{ connector: "salesforce", connection_ref: "PRISM_CRM_URL" }] }] }));
      }
      return new Response(JSON.stringify({ id: "d1" }));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ConnectorOnboarding domain="fin" type={TYPES[5]} option="appflow" />
      </QueryClientProvider>,
    );
    return calls;
  };
  const sent = (calls: { url: string; body: unknown }[]) =>
    (calls.find((c) => c.url.endsWith("/api/onboard/connector"))?.body as { source: unknown }).source;

  it("drafts a generated AppFlow flow with its schedule by default", async () => {
    const calls = mountAppflow();
    await screen.findByText(/PRISM_CRM_URL/);
    expect(screen.getByText(/PRISM generates the flow, then loads what it writes/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "crm_account" } });
    fireEvent.change(screen.getByLabelText("Salesforce object"), { target: { value: "Account" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "Id, Name" } });
    fireEvent.change(screen.getByLabelText("Schedule"), { target: { value: "rate(1hours)" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    expect(calls.some((c) => c.url.endsWith("/source-systems"))).toBe(false);
    expect(sent(calls)).toEqual({ sobject: "Account", connector: "salesforce", api: "appflow", appflow: { schedule: "rate(1hours)" } });
  });

  it("asks for the name and landing prefix of an existing flow", async () => {
    const calls = mountAppflow();
    await screen.findByText(/PRISM_CRM_URL/);
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "crm_account" } });
    fireEvent.change(screen.getByLabelText("Salesforce object"), { target: { value: "Account" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "Id, Name" } });
    fireEvent.change(screen.getByLabelText("Flow"), { target: { value: "existing" } });
    const create = screen.getByRole("button", { name: /Create draft/ }) as HTMLButtonElement;
    expect(create.disabled).toBe(true); // flow name and prefix still missing
    fireEvent.change(screen.getByLabelText("AppFlow flow name"), { target: { value: "sf-account" } });
    fireEvent.change(screen.getByLabelText("Landing prefix"), { target: { value: "salesforce/account" } });
    fireEvent.click(create);
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    expect(sent(calls)).toEqual({
      sobject: "Account", flow_name: "sf-account", connector: "salesforce", api: "appflow",
      appflow: { flow: "existing", landing_prefix: "salesforce/account" },
    });
  });
});

describe("Salesforce objects picked from the org (D124)", () => {
  const mount = (configured: boolean, option = "bulk_api", named = false) => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [],
          source_systems: [{ name: "crm", methods: [{ connector: "salesforce", connection_ref: "PRISM_CRM_URL",
            connections: named ? [{ name: "service_org", connection_ref: "PRISM_CRM_SERVICE_ORG_URL" }] : null }] }] }));
      }
      if (url.includes("/salesforce/connection")) return new Response(JSON.stringify({ system: "crm", configured }));
      if (url.includes("/salesforce/objects")) {
        return new Response(JSON.stringify({ system: "crm", objects: [
          { name: "Account", label: "Account", custom: false, category: "standard", cdc: true, rows: null, object: null, draft_id: null, draft_object: null },
          { name: "LeadStatus", label: "Lead Status Value", custom: false, category: "standard", cdc: false, rows: null, object: null, draft_id: null, draft_object: null },
          { name: "Contact", label: "Contact", custom: false, category: "standard", cdc: true, rows: null, object: "contact", draft_id: null, draft_object: null },
        ] }));
      }
      if (url.includes("/salesforce/import")) return new Response(JSON.stringify({ results: [{ name: "LeadStatus", api: "bulk_api", status: "drafted", object: "lead_status", draft_id: "d1", message: "drafted" }] }));
      return new Response(JSON.stringify({}));
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ConnectorOnboarding domain="fin" type={TYPES[5]} option={option} />
      </QueryClientProvider>,
    );
    return calls;
  };

  it("fetches the org's objects, names the object and drafts it from its describe", async () => {
    const calls = mount(true);
    fireEvent.click(await screen.findByRole("button", { name: "Fetch objects" }));
    await screen.findByText(/3 objects/);
    expect(screen.queryByLabelText("Columns")).toBeNull(); // no typed columns or sample file
    fireEvent.change(screen.getByLabelText("Salesforce object"), { target: { value: "leadstatus" } });
    expect((screen.getByLabelText("Object name") as HTMLInputElement).value).toBe("lead_status");
    expect(screen.getAllByText("Lead Status Value").some((el) => el.tagName === "SPAN")).toBe(true); // the hint under the field
    fireEvent.change(screen.getByLabelText("Extract"), { target: { value: "full" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft from the org/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/import"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/salesforce/import"))?.body).toEqual({
      objects: [{ name: "LeadStatus", api: "bulk_api", object: "lead_status", extract: "full" }], publish: false,
    });
  });

  it("explains the default strategy and refuses an object already in PRISM", async () => {
    mount(true);
    fireEvent.click(await screen.findByRole("button", { name: "Fetch objects" }));
    await screen.findByText(/3 objects/);
    expect((screen.getByLabelText("Extract") as HTMLSelectElement).value).toBe("incremental");
    expect(screen.getByText(/Full first pull, then only changes since the last pull/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Salesforce object"), { target: { value: "Contact" } });
    expect(screen.getByText("Already in PRISM as contact.")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Create draft from the org/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("reads the org of the chosen named connection (D124)", async () => {
    const calls = mount(true, "bulk_api", true);
    fireEvent.change(await screen.findByLabelText("Salesforce connection"), { target: { value: "service_org" } });
    fireEvent.click(await screen.findByRole("button", { name: "Fetch objects" }));
    await screen.findByText(/3 objects/);
    expect(calls.some((c) => c.url.endsWith("/salesforce/objects?connection=service_org"))).toBe(true);
    fireEvent.change(screen.getByLabelText("Salesforce object"), { target: { value: "Account" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft from the org/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/salesforce/import?connection=service_org"))).toBe(true));
  });

  it("lists only objects with a change event channel for the Pub/Sub API", async () => {
    mount(true, "pubsub_api");
    fireEvent.click(await screen.findByRole("button", { name: "Fetch objects" }));
    await screen.findByText(/2 objects with a change event channel/);
  });

  it("asks for the connection first, and can fall back to typed columns", async () => {
    mount(false);
    await screen.findByText("Sign in to crm's org first");
    fireEvent.click(screen.getByText("type the columns instead"));
    expect(screen.getByLabelText("Columns")).toBeTruthy();
  });
});

describe("JDBC on the source type step", () => {
  const mount = (systems: unknown[]) => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: systems }));
      }
      return new Response(JSON.stringify([]));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <JdbcOnboarding domain="fin" />
      </QueryClientProvider>,
    );
  };

  it("opens the Add database source form when the domain has no database", async () => {
    mount([]);
    expect(await screen.findByText("Add a database source")).toBeTruthy();
    expect(screen.getByLabelText("Source system name")).toBeTruthy();
  });

  it("links existing databases to their tables and offers the form on request", async () => {
    mount([{ name: "erp_db", methods: [{ connector: "jdbc", connection_ref: "PRISM_ERP_DB_URL" }] }]);
    const link = (await screen.findByText("erp_db")).closest("a");
    expect(link?.getAttribute("href")).toBe("#/domains/fin/sources/erp_db/database");
    expect(screen.queryByText("Add a database source")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Add a new database source/ }));
    expect(screen.getByText("Add a database source")).toBeTruthy();
  });
});

describe("File onboarding into a new source system", () => {
  it("offers New source system and adds it as a file system before the sample", async () => {
    let systems: unknown[] = [];
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/source-systems")) {
        const body = JSON.parse(String(init?.body));
        systems = [{ name: body.name, methods: [{ connector: body.connector, landing_location: `landing/fin/${body.name}/` }] }];
        return new Response(JSON.stringify(systems[0]));
      }
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [], source_systems: systems }));
      }
      return new Response(JSON.stringify({ available: false }));
    });
    render(
      <QueryClientProvider client={queryClient}>
        <FileOnboarding domain="fin" />
      </QueryClientProvider>,
    );
    const input = await screen.findByLabelText("New system name");
    expect((screen.getByLabelText("Source system") as HTMLSelectElement).value).toBe("__new");
    fireEvent.change(input, { target: { value: "bank_gateway" } });
    expect(screen.getByText("Files land in landing/fin/bank_gateway/")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add source system" }));
    await waitFor(() => expect((screen.getByLabelText("Source system") as HTMLSelectElement).value).toBe("bank_gateway"));
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/source-systems"));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ name: "bank_gateway", connector: "file_csv" });
  });
});

describe("CDC (Qlik) sample profiled at the source details step (D128)", () => {
  it("shows the columns, names the object from the file and says the file was loaded before", async () => {
    const calls: { url: string; body: unknown }[] = [];
    const cols = ["header__change_seq", "header__change_oper", "header__change_mask", "payment_id", "amount"];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const body = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : null;
      calls.push({ url, body });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [{ object: "adyen_test_qlik" }],
          source_systems: [{ name: "adyen", methods: [{ connector: "cdc", cdc_tool: "qlik", landing_location: "landing/fin/adyen/cdc/" }] }] }));
      }
      if (url.startsWith("/api/samples/upload")) {
        return new Response(JSON.stringify({ id: "s1", name: "adyen_receive__ct_20261208T090000.csv", size: 10, sha256: "h", uploaded: "" }));
      }
      if (url.endsWith("/api/samples/s1/profile")) {
        return new Response(JSON.stringify({
          sample: { id: "s1", name: "adyen_receive__ct_20261208T090000.csv", size: 10, sha256: "h", uploaded: "" }, rows: 8,
          columns: cols.map((h) => ({ header: h, name: h, type: h === "header__change_seq" ? "bigint" : "string", nulls: h === "header__change_mask" ? 3 : 0,
            null_rate: 0, distinct: 1, examples: ["x"], max_length: 1, pattern: null })),
          candidate_key: ["header__change_seq"],
        }));
      }
      if (url.startsWith("/api/onboard/suggest")) {
        return new Response(JSON.stringify({ object: "adyen_receive", file_pattern: "adyen_receive__ct_*.csv",
          loaded_before: [{ domain: "fin", object: "adyen_test_qlik", batch_id: "b1", file: "adyen_receive__ct_20261208T090000.csv", time: null }] }));
      }
      return new Response(JSON.stringify({ id: "d1" }));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(
      <QueryClientProvider client={client}>
        <ConnectorOnboarding domain="fin" type={TYPES[2]} option={null} />
      </QueryClientProvider>,
    );
    await screen.findByText("Runs from change files");
    expect(screen.getByText("Name the object to create the draft.")).toBeTruthy();
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["a"], "adyen_receive__ct_20261208T090000.csv", { type: "text/csv" });
    fireEvent.change(input, { target: { files: [file] } });
    await screen.findByText("8 rows profiled · 5 columns");
    expect((screen.getByLabelText("Object name") as HTMLInputElement).value).toBe("adyen_receive");
    expect(screen.getAllByText("Qlik change column")).toHaveLength(3);
    expect(screen.getByText("header__change_mask")).toBeTruthy();
    expect(screen.getByText("This file was loaded before")).toBeTruthy();
    expect(screen.getByText("fin.adyen_test_qlik").closest("a")?.getAttribute("href")).toBe("#/objects/fin/adyen_test_qlik/runs");
    expect(calls.find((c) => c.url.startsWith("/api/onboard/suggest"))?.url).toContain("system=adyen&sample_id=s1");

    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "adyen_test_qlik" } });
    expect(screen.getByText("adyen_test_qlik already exists: pick another object name.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "adyen_receive" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/api/onboard/connector"))?.body).toMatchObject({
      system: "adyen", object: "adyen_receive", sample_id: "s1",
    });
  });

  it("shows why a sample cannot be profiled instead of only its file name", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [],
          source_systems: [{ name: "adyen", methods: [{ connector: "cdc", cdc_tool: "qlik" }] }] }));
      }
      if (url.startsWith("/api/samples/upload")) return new Response(JSON.stringify({ id: "s2", name: "bad.csv" }));
      if (url.endsWith("/profile")) return new Response(JSON.stringify({ detail: "every header must be present and unique" }), { status: 422 });
      return new Response(JSON.stringify({ object: "adyen_bad", file_pattern: "bad*.csv", loaded_before: [] }));
    });
    const { container } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ConnectorOnboarding domain="fin" type={TYPES[2]} option={null} />
      </QueryClientProvider>,
    );
    await screen.findByText("Runs from change files");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["a"], "bad.csv", { type: "text/csv" })] } });
    await screen.findByText(/every header must be present and unique/);
    expect(screen.getByLabelText("Columns")).toBeTruthy();  // still on typed columns: no half-attached sample
  });
});

describe("AWS DMS connection details (D98)", () => {
  it("offers the DMS file settings and sends what was chosen", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/api/domains/fin")) {
        return new Response(JSON.stringify({ domain: "fin", owner: "o", objects: [],
          source_systems: [{ name: "treasury", methods: [{ connector: "cdc", cdc_tool: "aws_dms", landing_location: "landing/fin/treasury/" }] }] }));
      }
      return new Response(JSON.stringify({ id: "d1" }));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ConnectorOnboarding domain="fin" type={TYPES[3]} option={null} />
      </QueryClientProvider>,
    );
    await screen.findByText("Runs from change files");
    expect((screen.getByLabelText("Header row") as HTMLSelectElement).value).toBe("false");
    fireEvent.change(screen.getByLabelText("File format"), { target: { value: "parquet" } });
    expect(screen.queryByLabelText("Header row")).toBeNull();
    expect(screen.getByLabelText("File pattern").getAttribute("placeholder")).toBe("*.parquet");
    fireEvent.change(screen.getByLabelText("Timestamp column"), { target: { value: "dms_commit_ts" } });
    fireEvent.change(screen.getByLabelText("Object name"), { target: { value: "bank_transfer" } });
    fireEvent.change(screen.getByLabelText("Columns"), { target: { value: "transfer_id, amount" } });
    fireEvent.click(screen.getByRole("button", { name: /Create draft/ }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard/connector"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/api/onboard/connector"))?.body).toEqual({
      domain: "fin", system: "treasury", object: "bank_transfer",
      source: { file_format: "parquet", timestamp_column: "dms_commit_ts", connector: "cdc" },
      columns: ["transfer_id", "amount"], key: [], sample_id: null,
    });
  });
});
