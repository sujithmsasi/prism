// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ChecksTable } from "./ChecksTable";
import { PipelineStrip } from "./PipelineStrip";
import { DomainHome } from "../pages/DomainHome";
import type { Check, DomainOverview } from "../api";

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
  it("marks the layer where a run stopped", () => {
    const { container } = render(
      <PipelineStrip
        run={{ batch_id: "b", file: "f.csv", status: "stopped_tests_failed", message: "", started: "", finished: "", rows: { file: 40, staging: 40 } }}
      />,
    );
    expect(container.querySelectorAll(".stage-done")).toHaveLength(2);
    expect(container.querySelector(".stage-stopped")?.textContent).toContain("Datalake");
  });
});

describe("DomainHome", () => {
  it("renders an object card from the API", async () => {
    const overview: DomainOverview = {
      domain: "finance_accounting",
      owner: "domain owner",
      description: "Finance",
      source_systems: [{ name: "adyen", connector: "file_csv", landing_location: "landing/x/", description: null }],
      objects: [
        {
          domain: "finance_accounting",
          object: "adyen_settlement_detail",
          description: "Settlement",
          owner: "domain owner",
          system: "adyen",
          connector: "file_csv",
          freshness_tier: "end_of_day",
          load_mode: "incremental_file",
          history: "scd1",
          table_name: "fin_adyen_settlement_detail",
          column_count: 23,
          key: ["merchant_account"],
          spec_version: 1,
          last_run: { batch_id: "b", file: "f.csv", status: "succeeded", message: "", started: "", finished: "", rows: {} },
          tests: { total: 12, passed: 12, failed: 0, warned: 0 },
          open_alerts: 1,
          base_rows: 40,
        },
      ],
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(overview), { status: 200 }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DomainHome domain="finance_accounting" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("adyen_settlement_detail")).toBeTruthy();
    expect(screen.getByText("Loaded")).toBeTruthy();
    expect(screen.getByText("12/12")).toBeTruthy();
    expect(screen.getByText("100%")).toBeTruthy();
    expect(screen.getByText(/1 schema change$/)).toBeTruthy();
    expect(globalThis.fetch).toHaveBeenCalledWith("/api/domains/finance_accounting", expect.anything());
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
    expect(container.querySelectorAll("li")).toHaveLength(5);
    expect(container.querySelector(".text-success")?.textContent).toContain("Source and sample");
    expect(container.querySelector(".text-primary")?.textContent).toContain("Profile");
  });
});
