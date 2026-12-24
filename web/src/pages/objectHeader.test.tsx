// @vitest-environment jsdom
// Page header alignment (D199): run controls in a bar of their own, links beside the title, wrapped buttons start left.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PageHeader } from "../components/page";
import { ObjectPage } from "./ObjectPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const summary = {
  domain: "fin", object: "payments", system: "aps", connector: "jdbc", description: "Payments.", spec_version: 1,
  table_name: "fin_aps_payments", load_mode: "full_file", history: "scd1", base_enabled: false, freshness_tier: "end_of_day",
  runnable: true, last_run: null, tests: { total: 0, passed: 0, failed: 0 },
};
const spec = { source: { connector: "jdbc" }, columns: [], keys: [], datalake: {}, base: { enabled: false }, tests: {} };

function openPage(over: Record<string, unknown> = {}) {
  const routes: [string, unknown][] = [
    ["/run-options", [{ value: "extract", label: "Extract table from aps" }]],
    ["/api/engines", [{ value: "local", label: "Local", available: true, default: true }, { value: "spark", label: "Spark", available: true }]],
    ["/runs", []],
    ["/schema-events", []],
    ["/api/objects/fin/payments", { summary: { ...summary, ...over }, spec, yaml: "", versions: [], open_draft: null }],
  ];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const hit = routes.find(([k]) => String(input).includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ObjectPage domain="fin" object="payments" tab="runs" />
    </QueryClientProvider>,
  );
}

describe("object page header", () => {
  it("keeps everything a run needs in one bar, and the links beside the title", async () => {
    openPage();
    const bar = within(await screen.findByRole("group", { name: "Run this object" }));
    expect(bar.getByLabelText("Run with")).toBeTruthy();
    expect(bar.getByLabelText("Business date")).toBeTruthy();
    expect(await bar.findByLabelText("Engine")).toBeTruthy();
    expect(bar.getByRole("button", { name: "Run now" })).toBeTruthy();
    for (const name of ["Edit spec", "Query data", "Lineage", "Glossary"]) {
      expect(bar.queryByRole("link", { name })).toBeNull();
      expect(screen.getByRole("link", { name })).toBeTruthy();
    }
    expect(bar.queryByRole("button", { name: "More actions" })).toBeNull();
  });

  it("puts Upload file and run in the bar for a CSV object", async () => {
    openPage({ connector: "file_csv" });
    const bar = within(await screen.findByRole("group", { name: "Run this object" }));
    expect(bar.getByRole("button", { name: "Upload file and run" })).toBeTruthy();
  });

  it("says in the bar when this source type cannot run yet", async () => {
    openPage({ connector: "kafka", runnable: false });
    const bar = await screen.findByRole("group", { name: "Run this object" });
    expect(bar.textContent).toContain("Run not available yet for kafka");
    expect(within(bar).queryByRole("button")).toBeNull();
  });
});

describe("PageHeader", () => {
  it("lets wrapped buttons start at the left edge, in line with the title", () => {
    render(<PageHeader title="Title" actions={<button>Go</button>} />);
    expect(screen.getByRole("button", { name: "Go" }).parentElement?.className).not.toContain("justify-end");
  });
});
