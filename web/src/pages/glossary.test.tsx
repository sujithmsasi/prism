// @vitest-environment jsdom
// The Glossary page (D195): column rules with where they come from, drafts to accept, and business terms.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { GlossaryColumn, GlossaryOverview, GlossaryRule, GlossaryRules, GlossaryTable, GlossaryTerm } from "@/api";
import { href, parseRoute } from "@/router";
import { changesOf, GlossaryPage, origin, textsOf } from "./GlossaryPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const rule = <T,>(value: T | null, by: GlossaryRule["by"], over: Partial<GlossaryRule<T>> = {}): GlossaryRule<T> => ({
  value, by, checked: by === "person" || by === "spec", reason: null, stale: false, who: null, source: null, ...over,
});
const TXN = "fin.txn@datalake";
const MASTER = "fin.shops@master";

function column(name: string, rules: Partial<GlossaryRules> = {}, over: Partial<GlossaryColumn> = {}): GlossaryColumn {
  return {
    name, type: "string", system: false, kind: "same", unknown: null, key: false, inputs: [], to_check: [], calculation_needed: false,
    rules: {
      description: rule("What it holds.", "person"), classification: rule("internal", "prism"), cde: rule<boolean>(false, "prism"), level: rule<string>(null, "prism"),
      term: rule<string>(null, null), calculation: rule("Copied.", "prism", { checked: true }), ...rules,
    }, ...over,
  };
}

const SHOP = column("shop", { cde: rule<boolean>(true, "inherited", { checked: true, source: { table: TXN, column: "merchant_account" } }) },
  { to_check: [{ rule: "term", message: "A CDE needs a business term." }] });
const TOTAL = column("total", { description: rule("All payments.", "agent", { reason: "The SQL adds them." }) }, { kind: "worked_out", to_check: [{ rule: "description", message: "Check the drafted description." }] });
const DONE = column("done");
const VIEW: GlossaryTable = {
  table: { id: MASTER, name: "shops", layer: "master", kind: "model", object: null, system: null, status: "published", description: null, problem: null, column_count: 3 },
  columns: [SHOP, TOTAL, DONE, column("record_hash", {}, { system: true, kind: "system" })],
  details: { master_layer: null, data_owner: "Payments lead", technical_stewards: null, business_stewards: null, data_science_lead: null },
  in_sheet: true, labels: ["public", "internal", "confidential", "restricted"], sensitive_labels: ["confidential", "restricted"], levels: ["Tier 1", "Tier 2", "Tier 3"], terms: [],
};
const TERM: GlossaryTerm = {
  id: "fin/merchant_number", name: "Merchant Number", definition: "The number of a merchant.", example: null, synonyms: ["Shop Number"], owner: null, steward: null,
  classification: null, taxonomy: null, links: [], status: "in_catalogue", by: "person", who: null, reason: null, used_by: [], problems: [], highest: null,
};
const row = (id: string, name: string, layer: "datalake" | "master", to_check: number) =>
  ({ id, name, layer, kind: "object", status: "published", description: null, problem: null, columns: 3, described: 2, cdes: 1, drafts: 0, to_check });
const OVERVIEW: GlossaryOverview = {
  domain: "fin", tables: [row(TXN, "txn", "datalake", 0), row(MASTER, "shops", "master", 2)], terms: [TERM],
  labels: VIEW.labels, levels: VIEW.levels,
};

function show(props: Partial<Parameters<typeof GlossaryPage>[0]> = {}, answers: Record<string, unknown> = {}) {
  const calls: { path: string; method: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = new URL(String(input), "http://prism").pathname.replace("/api/domains/fin/glossary", "") || "/";
    calls.push({ path, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    const all: Record<string, unknown> = { "/": OVERVIEW, "/table": VIEW, "/column": VIEW, "/accept": VIEW, ...answers };
    return new Response(JSON.stringify(all[path] ?? { detail: "Not found" }), { status: path in all ? 200 : 404 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><GlossaryPage domain="fin" table={null} terms={false} term={null} {...props} /></QueryClientProvider>);
  return calls;
}

const rowOf = (name: string) => screen.getByText(name).closest("tr")!;

describe("glossary page", () => {
  it("lists the tables with what is still to check (A10)", async () => {
    show();
    expect(await screen.findByRole("link", { name: "shops" })).toHaveProperty("hash", href.glossary("fin", MASTER));
    expect(within(rowOf("shops")).getByText("2 of 3")).toBeTruthy();
    expect(within(rowOf("txn")).getByText("All done")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Layer"), { target: { value: "master" } });
    expect(screen.queryByText("txn")).toBeNull();
    expect(screen.getByRole("link", { name: /Excel sheet for Collibra/ }).getAttribute("href")).toContain("/glossary/export");
  });

  it("shows where an inherited value comes from, and leaves out columns that PRISM adds (A11)", async () => {
    show({ table: MASTER });
    await screen.findByText("shop");
    expect(within(rowOf("shop")).getByRole("link", { name: "From txn.merchant_account" }).getAttribute("href")).toBe(href.glossary("fin", TXN));
    expect(within(rowOf("shop")).getByText("A CDE needs a business term.")).toBeTruthy();
    expect(screen.queryByText("record_hash")).toBeNull();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(screen.queryByText("done")).toBeNull();
  });

  it("accepts the drafts of one column (A12)", async () => {
    const calls = show({ table: MASTER });
    fireEvent.click(await screen.findByRole("button", { name: "Accept total" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/accept")?.body).toEqual({ table: MASTER, columns: ["total"] }));
    expect(screen.queryByRole("button", { name: "Accept shop" })).toBeNull();
  });

  it("sends only what the person changed, so the rest stays inherited", async () => {
    const calls = show({ table: MASTER });
    fireEvent.click(await screen.findByRole("button", { name: "Edit shop" }));
    const form = within(screen.getByRole("form", { name: "Rules of shop" }));
    expect((form.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(form.getByLabelText("Criticality level"), { target: { value: "Tier 2" } });
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/column")?.body).toEqual({ table: MASTER, column: "shop", changes: { level: "Tier 2" } }));
  });

  it("does not take away a draft that came in while the form was open", async () => {
    const late = column("total", { description: rule("All payments.", "agent"), cde: rule<boolean>(true, "agent") }, { kind: "worked_out" });
    const calls = show({ table: MASTER }, { "/draft": { ...VIEW, columns: [SHOP, late, DONE], drafted: { columns: ["total"], drafter: "ai", notice: null } } });
    fireEvent.click(await screen.findByRole("button", { name: "Edit done" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit total" }));
    fireEvent.change(within(screen.getByRole("form", { name: "Rules of total" })).getByLabelText("Calculation"), { target: { value: "The sum." } });
    fireEvent.click(screen.getByRole("button", { name: /Draft with the agent/ }));
    await screen.findByText(/Drafts are ready/);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/column")?.body).toEqual({ table: MASTER, column: "total", changes: { calculation: "The sum." } }));
  });

  it("lets a person say that an old value is still right", async () => {
    const old = column("total", { description: rule("All payments.", "person", { stale: true }) }, { kind: "worked_out" });
    const calls = show({ table: MASTER }, { "/table": { ...VIEW, columns: [old, DONE] } });
    fireEvent.click(await screen.findByRole("button", { name: "Edit total" }));
    fireEvent.click(screen.getByRole("button", { name: "Still right" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/accept")?.body).toEqual({ table: MASTER, columns: ["total"], still_right: true }));
  });

  it("says what the agent drafted, or why it could not", async () => {
    show({ table: MASTER }, { "/draft": { ...VIEW, drafted: { columns: [], drafter: "rules", notice: "The AI is not available: No API key. Nothing was drafted." } } });
    fireEvent.click(await screen.findByRole("button", { name: /Draft with the agent/ }));
    expect(await screen.findByText(/No API key/)).toBeTruthy();
  });

  it("checks the name of a new term and offers a better one (A13)", async () => {
    show({ terms: true }, { "/check-name": { name: "Refund Flag", problems: [{ rule: "last_word", message: "End the name with Indicator, not Flag." }], better: "Refund Indicator" } });
    fireEvent.click(await screen.findByRole("button", { name: /Add a term/ }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Refund Flag" } });
    expect(await screen.findByText("End the name with Indicator, not Flag.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Refund Indicator/ }));
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Refund Indicator");
  });

  it("locks a term that is in Collibra", async () => {
    const calls = show({ terms: true, term: TERM.id }, { "/term": { ...TERM, status: "draft" } });
    expect(((await screen.findByLabelText("Definition")).closest("fieldset") as HTMLFieldSetElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Save term" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Set back to draft" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/term")?.body).toEqual({ term: TERM.id, values: { status: "draft" } }));
  });

  it("brings a retired term back", async () => {
    const calls = show({ terms: true, term: TERM.id }, { "/": { ...OVERVIEW, terms: [{ ...TERM, status: "retired" }] }, "/term": TERM });
    fireEvent.click(await screen.findByRole("button", { name: "Bring it back" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/term")?.body).toMatchObject({ term: TERM.id, values: { status: "draft" } }));
  });

  it("knows its own addresses", () => {
    expect(parseRoute(href.glossary("fin", MASTER))).toEqual({ page: "glossary", domain: "fin", table: MASTER, terms: false, term: null });
    expect(parseRoute(href.terms("fin", "fin/x"))).toEqual({ page: "glossary", domain: "fin", table: null, terms: true, term: "fin/x" });
  });
});

describe("rules of a column", () => {
  it("names where a value comes from in a few words", () => {
    expect(origin(SHOP.rules.cde)).toBe("From txn.merchant_account");
    expect(origin(TOTAL.rules.description)).toBe("Agent draft");
    expect(origin(DONE.rules.description)).toBeNull();
  });

  it("turns a blank into going back to the suggested value", () => {
    const form = { description: "", classification: "internal", cde: "yes", level: "", term: "", calculation: "Copied." };
    expect(changesOf(textsOf(DONE), form)).toEqual({ description: null, cde: true });
  });
});
