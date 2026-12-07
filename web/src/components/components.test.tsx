// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ChecksTable } from "./ChecksTable";
import { PipelineStrip } from "./PipelineStrip";
import { DeleteSystem } from "./DeleteSystem";
import { RenameSystem } from "./RenameSystem";
import { DomainHome } from "../pages/DomainHome";
import type { Check, DomainPage } from "../api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ChecksTable", () => {
  it("shows pass, FAIL and warn with failing samples", () => {
    const checks: Check[] = [
      { name: "types_parse", layer: "staging", passed: true, detail: "0 values failed", samples: [], blocking: true, status: "pass" },
      { name: "patterns", layer: "staging", passed: false, detail: "1 value", samples: ["row 2 gross_currency='EURO'"], blocking: true, status: "FAIL" },
      { name: "batch_balances_to_payout", layer: "base", passed: false, detail: "to confirm", samples: [], blocking: false, status: "warn" },
    ];
    render(<ChecksTable checks={checks} />);
    expect(screen.getByText("Pass")).toBeTruthy();
    expect(screen.getByText("FAIL")).toBeTruthy();
    expect(screen.getByText("Warn")).toBeTruthy();
    expect(screen.getByText("row 2 gross_currency='EURO'")).toBeTruthy();
  });
});

describe("PipelineStrip", () => {
  it("ends at the datalake for an object without a 1:1 base table", () => {
    render(
      <PipelineStrip
        withBase={false}
        run={{ batch_id: "b", file: "f.csv", status: "succeeded", message: "", started: "", finished: "", rows: { file: 4, staging: 4, datalake: 4 } }}
      />,
    );
    expect(screen.queryByText("Base")).toBeNull();
    expect(screen.getByText("Datalake")).toBeTruthy();
  });
  it("marks the layer where a run stopped", () => {
    const { container } = render(
      <PipelineStrip
        run={{ batch_id: "b", file: "f.csv", status: "stopped_tests_failed", message: "", started: "", finished: "", rows: { file: 40, staging: 40 } }}
      />,
    );
    expect(container.querySelectorAll(".stage-done")).toHaveLength(2);
    expect(container.querySelector(".stage-stopped")?.textContent).toContain("Datalake");
  });
  it("shows how an SCD2 datalake batch split into new, changed and unchanged rows", () => {
    render(
      <PipelineStrip
        run={{ batch_id: "b", file: "f.csv", status: "succeeded", message: "", started: "", finished: "",
          rows: { file: 44, staging: 44, datalake: 4, datalake_inserted: 2, datalake_updated: 2, datalake_skipped: 40,
            base_total: 42, base_inserted: 2, base_updated: 2, base_skipped: 40 } }}
      />,
    );
    expect(screen.getByText("+2 new · 2 changed · 40 unchanged")).toBeTruthy();
  });
  it("adds the keys a full extract or a CDC delete closed", () => {
    render(
      <PipelineStrip
        run={{ batch_id: "b", file: "f.csv", status: "succeeded", message: "", started: "", finished: "",
          rows: { file: 41, staging: 41, datalake: 41, datalake_inserted: 2, datalake_updated: 2, datalake_skipped: 37,
            datalake_deleted: 1 } }}
      />,
    );
    expect(screen.getByText("+2 new · 2 changed · 37 unchanged · 1 removed")).toBeTruthy();
  });
});

describe("DomainHome", () => {
  it("shows source systems with health and the needs-attention list", async () => {
    const page: DomainPage = {
      domain: "finance_accounting",
      owner: "domain owner",
      description: "Finance",
      source_systems: [],
      kpis: { objects: 35, healthy: 1, failed: 0, never_run: 34, schema_changes: 1, open_drafts: 0, base_rows: 40, datalake_rows: 1234 },
      systems: [
        {
          name: "adyen", description: "PSP reports", object_count: 1,
          methods: [{ connector: "file_csv", landing_location: "landing/x/", method: "file_csv", object_count: 1, configured: true }],
          health: "schema_change", last_run: { batch_id: "b", file: "f.csv", status: "succeeded", message: "", started: "", finished: "", rows: {} },
          failed: 0, schema_changes: 1, open_drafts: 0, groups: [], freshness_tiers: ["end_of_day"],
        },
        {
          name: "erp_core", description: null, object_count: 25,
          methods: [{ connector: "jdbc", connection_ref: "PRISM_JDBC", method: "jdbc", object_count: 25, configured: true }],
          health: "never_run", last_run: null, failed: 0, schema_changes: 0, open_drafts: 0, groups: ["gl"], freshness_tiers: ["end_of_day"],
        },
      ],
      needs_attention: [
        { object: "adyen_settlement_detail", system: "adyen", kind: "schema_change", severity: "warn", message: "1 schema change(s) waiting for a spec decision", time: null },
      ],
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(page), { status: 200 }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DomainHome domain="finance_accounting" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("erp_core")).toBeTruthy();
    expect(screen.getByText("JDBC")).toBeTruthy();
    expect(screen.getByText("25")).toBeTruthy();
    expect(screen.getByText("adyen_settlement_detail")).toBeTruthy();
    expect(screen.getByText(/waiting for a spec decision/)).toBeTruthy();
    expect(screen.getByRole("img", { name: "Schema change" })).toBeTruthy();
    expect(screen.queryByText("adyen_settlement_detail_never_listed")).toBeNull();
    expect(screen.getByText("Rows in datalake")).toBeTruthy();
    expect(screen.getByText("1,234")).toBeTruthy();
    expect(screen.queryByText("Rows in base")).toBeNull();
    expect(screen.getByRole("button", { name: /Edit domain/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Add source system/ })).toBeTruthy();
    expect(globalThis.fetch).toHaveBeenCalledWith("/api/domains/finance_accounting/page", expect.anything());
  });
});

describe("LifecycleSteps", () => {
  it("marks saved and approved steps done and publish as next", async () => {
    const { LifecycleSteps } = await import("../editor/SpecEditor");
    const record = {
      id: "abc", domain: "d", object: "o", base_version: 1, status: "approved", source: "edit", source_event: null,
      valid: true, errors: [], change: null, author: "local user", created: "", updated: "", approved_by: "local user",
      approved_at: "", published_version: null, published_at: null, yaml: null, live_yaml: "",
    } as unknown as import("../api").Draft;
    const { container } = render(<LifecycleSteps status="approved" dirty={false} record={record} />);
    expect(container.querySelectorAll(".bg-success")).toHaveLength(2);
    expect(screen.getByText("Becomes the live spec")).toBeTruthy();
  });
});

describe("Onboarding stepper", () => {
  it("marks finished steps and the current one", async () => {
    const { Stepper } = await import("../pages/OnboardWizard");
    const { container } = render(<Stepper at={1} />);
    expect(container.querySelectorAll("li")).toHaveLength(6);
    expect(container.querySelector(".text-success")?.textContent).toContain("Ingestion method");
    expect(container.querySelector(".text-primary")?.textContent).toContain("Source details");
  });
});


describe("RenameSystem", () => {
  it("explains why a repo system cannot be renamed here", () => {
    render(<RenameSystem domain="fin" system="adyen" check={{ allowed: false, reason: "Rename it there in a pull request." }} onCancel={() => {}} onRenamed={() => {}} />);
    expect(screen.getByText("This source system cannot be renamed here")).toBeTruthy();
    expect(screen.getByText(/pull request/)).toBeTruthy();
  });
  it("asks for a snake_case name and enables Rename only for a new valid one", () => {
    render(<RenameSystem domain="fin" system="payments_db" check={{ allowed: true, reason: null }} onCancel={() => {}} onRenamed={() => {}} />);
    const button = screen.getByRole("button", { name: "Rename" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("New source system name"), { target: { value: "card_payments" } });
    expect(button.disabled).toBe(false);
    fireEvent.change(screen.getByLabelText("New source system name"), { target: { value: "Card Payments" } });
    expect(button.disabled).toBe(true);
  });
});

describe("RenameSystem for a seeded system", () => {
  it("says the new name applies to this workspace only", () => {
    render(<RenameSystem domain="fin" system="bank_gateway" check={{ allowed: true, reason: null, seeded: true }} onCancel={() => {}} onRenamed={() => {}} />);
    expect(screen.getByText(/applies to this workspace only/)).toBeTruthy();
  });
});

describe("DeleteSystem", () => {
  it("lists the objects deleted with the system and notes a seeded one comes back on reset", () => {
    render(<DeleteSystem domain="fin" system="bank_gateway" check={{ allowed: true, reason: null, seeded: true, objects: ["eft_return", "eft_rejection"] }} onCancel={() => {}} onDeleted={() => {}} />);
    expect(screen.getByText("Delete bank_gateway?")).toBeTruthy();
    expect(screen.getByText(/2 objects \(eft_return, eft_rejection\)/)).toBeTruthy();
    expect(screen.getByText(/Reset local data brings it back/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Delete system" })).toBeTruthy();
  });
  it("shows why a system cannot be deleted and offers no delete button", () => {
    render(<DeleteSystem domain="fin" system="adyen" check={{ allowed: false, reason: "Models read objects of this system." }} onCancel={() => {}} onDeleted={() => {}} />);
    expect(screen.getByText("This source system cannot be deleted yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Delete system" })).toBeNull();
  });
});

const SOURCE_TYPES = [
  { id: "file", label: "File based", connector: "file_csv", runs: true, hint: "Files" },
  { id: "jdbc", label: "JDBC", connector: "jdbc", runs: true, hint: "Tables" },
  { id: "cdc_aws_dms", label: "CDC (AWS DMS)", connector: "cdc", cdc_tool: "aws_dms", runs: true, hint: "Changes" },
];

function withClient(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{node}</QueryClientProvider>;
}

describe("AddSourceSystem", () => {
  it("adds a file or CDC system with its type and calls back with the name", async () => {
    const { AddSourceSystem } = await import("./AddSourceSystem");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      if (String(url) === "/api/source-types") return new Response(JSON.stringify(SOURCE_TYPES), { status: 200 });
      const body = JSON.parse(String(init?.body));
      return new Response(JSON.stringify({ name: body.name, connector: body.connector }), { status: 200 });
    });
    const added = vi.fn();
    render(withClient(<AddSourceSystem domain="fin" onClose={() => {}} onAdded={added} />));
    await screen.findByRole("option", { name: "CDC (AWS DMS)" });
    fireEvent.change(screen.getByLabelText("Source type"), { target: { value: "cdc_aws_dms" } });
    fireEvent.change(screen.getByLabelText("Source system name"), { target: { value: "bank_feed" } });
    expect(screen.getByText("Files land in landing/fin/bank_feed/")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add source system" }));
    await vi.waitFor(() => expect(added).toHaveBeenCalledWith("bank_feed"));
    const call = fetchMock.mock.calls.find(([u]) => String(u) === "/api/domains/fin/source-systems");
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ name: "bank_feed", connector: "cdc", cdc_tool: "aws_dms" });
  });
  it("refuses a method-only name", async () => {
    const { AddSourceSystem } = await import("./AddSourceSystem");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(SOURCE_TYPES), { status: 200 }));
    render(withClient(<AddSourceSystem domain="fin" onClose={() => {}} />));
    await screen.findByRole("option", { name: "JDBC" });
    fireEvent.change(screen.getByLabelText("Source system name"), { target: { value: "jdbc" } });
    expect((screen.getByRole("button", { name: "Add source system" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("EditDomain", () => {
  it("saves the edited details", async () => {
    const { EditDomain } = await import("./EditDomain");
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ domain: "fin" }), { status: 200 }));
    render(withClient(<EditDomain domain={{ domain: "fin", owner: "domain owner", source_systems: [], tags: ["a"] }} onClose={() => {}} />));
    fireEvent.change(screen.getByLabelText("Owner"), { target: { value: "Finance owner" } });
    fireEvent.change(screen.getByLabelText("Tags"), { target: { value: "ledger, payments" } });
    fireEvent.click(screen.getByRole("button", { name: "Save details" }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
    const call = fetchMock.mock.calls.find(([u, i]) => String(u) === "/api/domains/fin" && i?.method === "PUT");
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ owner: "Finance owner", tags: ["ledger", "payments"] });
  });
});

describe("PrismLogo", () => {
  it("renders the mark with an accessible name when titled", async () => {
    const { PrismLogo } = await import("./Logo");
    render(<PrismLogo title="PRISM" />);
    expect(screen.getByRole("img", { name: "PRISM" })).toBeTruthy();
  });
});
