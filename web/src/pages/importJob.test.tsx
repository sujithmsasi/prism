// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { parseRoute } from "../router";
import { ImportJobPage } from "./ImportJobPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const hit = Object.entries(routes).find(([k]) => `${method} ${url}`.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

const ANALYSIS = {
  script_kind: "python", statements: 4, output: "totals", ready: false, errors: [], key: ["merchant_account"],
  load: { pattern: "merge", change_detection: "record_hash", when_no_rows: "skip", delete_missing: false, publish: "wap" },
  spec: { domain: "d", model: "merchant_master", layer: "master", owner: "o", inputs: [], key: ["merchant_account"], tests: { generated: [], business: [] }, build: { mode: "steps", steps: [] } },
  steps: [
    { name: "latest_txn", type: "latest_per_key", from: "onetimetransaction", partition_by: ["transaction_id"], order_by: ["updated_at DESC"], description: "From line 18 of the imported script." },
    { name: "totals", type: "sql", sql: "SELECT merchant_account, COUNT(*) AS n FROM latest_txn GROUP BY 1", description: "From line 30 of the imported script." },
  ],
  tables: [
    { table: "prod_db.onetimetransaction", ref: "onetimetransaction", kind: "object", alias: "onetimetransaction" },
    { table: "card_db.card_master", ref: null, kind: null, alias: "card_master" },
  ],
  unmapped: ["card_db.card_master"],
  replaced: [{ kind: "merge", line: 52, found: "MERGE INTO prod_db.merchant_master", replaced_by: "load: pattern merge on the key" }],
  questions: [{ kind: "environment_value", line: 9, found: 'ACCOUNT_ID = "000000000000"', question: "A 12-digit number looks like an account id." }],
};

describe("Import existing job", () => {
  it("routes to the import page", () => {
    expect(parseRoute("#/models/d/_import")).toEqual({ page: "model-import", domain: "d" });
  });

  it("analyses a script, asks to map unknown tables, then creates the draft", async () => {
    const fetchMock = mockFetch({
      "GET /api/domains/d/model-inputs": { objects: [{ ref: "paninfo", kind: "object", system: "aps", connector: "jdbc", key: ["pan_id"], columns: [], data: "synthetic" }], models: [] },
      "POST /api/domains/d/models/import/analyse": ANALYSIS,
      "POST /api/domains/d/models/import/draft": { spec: { model: "merchant_master" } },
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><ImportJobPage domain="d" /></QueryClientProvider>);
    fireEvent.change(screen.getByLabelText("Script"), { target: { value: "spark.sql('SELECT 1')" } });
    fireEvent.click(screen.getByText("Analyse script"));
    expect(await screen.findByText("latest_txn")).toBeTruthy();
    expect(screen.getByText("1 of 2")).toBeTruthy();
    expect(screen.getByText("→ load: pattern merge on the key")).toBeTruthy();
    expect(screen.getByText("A 12-digit number looks like an account id.")).toBeTruthy();
    expect(screen.getByLabelText("Model name")).toHaveProperty("value", "merchant_master");
    expect(screen.getByLabelText("Key columns")).toHaveProperty("value", "merchant_account");
    const create = screen.getByText("Create draft model").closest("button") as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(await screen.findByLabelText("Map card_db.card_master"), { target: { value: "paninfo" } });
    expect(create.disabled).toBe(false);
    fireEvent.click(create);
    await waitFor(() => expect(window.location.hash).toBe("#/models/d/merchant_master"));
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes("/import/draft"));
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ mapping: { "card_db.card_master": "paninfo" }, key: ["merchant_account"], model: "merchant_master" });
  });
});
