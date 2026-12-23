// @vitest-environment jsdom
// The Lineage page and the list of models that a spec change reaches (D193).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { ColumnImpact, ColumnLineage, LineageColumn, LineageOverview, LineageTable, TableLineage } from "@/api";
import { ImpactList } from "@/components/ImpactList";
import { layoutMap } from "@/components/LineageMap";
import { href, parseRoute } from "@/router";
import { LineagePage, searchLineage, unread } from "./LineagePage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function table(name: string, layer: LineageTable["layer"], over: Partial<LineageTable> = {}): LineageTable {
  const model = ["base", "master", "mart"].includes(layer);
  return {
    id: `fin.${name}@${layer}`, name, layer, kind: model ? "model" : "object", object: model ? null : name, system: model ? null : "aps",
    status: "published", description: null, problem: null, column_count: 2, ...over,
  };
}

const TXN = table("txn", "datalake");
const ALONE = table("alone", "datalake");
const CARD = table("card", "base");
const OVERVIEW: LineageOverview = {
  domain: "fin",
  tables: [{ ...TXN, columns: ["amount", "status"] }, { ...ALONE, columns: ["amount"] }, { ...CARD, columns: ["signed_amount"] }],
  links: [{ source: TXN.id, target: CARD.id }],
};

function column(name: string, over: Partial<LineageColumn> = {}): LineageColumn {
  return { name, type: "string", description: null, system: false, classification: null, made_by: [], unknown: null, ...over };
}

const SIGNED = column("signed_amount", { made_by: [{ step: "sign_step", sql: "-txn.amount" }] });
const CARD_VIEW: TableLineage = {
  table: CARD,
  columns: [
    { ...SIGNED, from: [{ table: TXN.id, column: "amount", kind: "transform" }], used_by: [], decides: [] },
    { ...column("odd", { unknown: "PRISM does not know the columns of other" }), from: [], used_by: [], decides: [] },
    { ...column("rows", { made_by: [{ step: "", sql: "COUNT(*)" }] }), from: [], used_by: [], decides: [] },
    { ...column("record_hash", { system: true }), from: [{ table: CARD.id, column: "signed_amount", kind: "system" }], used_by: [], decides: [] },
  ],
  rules: [{ table: TXN.id, column: "status", kind: "filter", target: CARD.id, condition: "txn.status = 'done'" }],
  map: { tables: [TXN, CARD], links: OVERVIEW.links },
};
const COLUMN_VIEW: ColumnLineage = {
  table: CARD.id, column: "signed_amount",
  tables: [{ ...TXN, columns: [column("amount")] }, { ...CARD, columns: [SIGNED] }],
  edges: [{ source: { table: TXN.id, column: "amount", kind: "transform" }, target: { table: CARD.id, column: "signed_amount", kind: "transform" }, kind: "transform" }],
  decides: [],
};

function show(node: ReactNode) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = new URL(String(input), "http://prism");
    const hit = { "/api/domains/fin/lineage": OVERVIEW, "/api/domains/fin/lineage/table": CARD_VIEW, "/api/domains/fin/lineage/column": COLUMN_VIEW }[url.pathname];
    return new Response(JSON.stringify(hit ?? { detail: "Not found" }), { status: hit ? 200 : 404 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("lineage page", () => {
  it("draws the tables that models read, and the others on request (A6)", async () => {
    show(<LineagePage domain="fin" table={null} column={null} />);
    const map = await screen.findByRole("group", { name: "Lineage map" });
    expect(within(map).getByText("txn").closest("a")?.getAttribute("href")).toBe(href.lineage("fin", TXN.id));
    expect(map.querySelectorAll("path")).toHaveLength(1);
    expect(within(map).queryByText("alone")).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Show 1 table that no model reads" }));
    expect(screen.getByText("alone")).toBeTruthy();
  });

  it("shows where each column of a table comes from, and how (A7)", async () => {
    show(<LineagePage domain="fin" table={CARD.id} column={null} />);
    const row = (await screen.findByRole("link", { name: "signed_amount" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("Worked out")).toBeTruthy();
    expect(within(row).getByText("-txn.amount")).toBeTruthy();
    expect(row.querySelector(`a[href="${href.lineage("fin", TXN.id, "amount")}"]`)).toBeTruthy();
    expect(screen.getByText("PRISM does not know the columns of other")).toBeTruthy();
    expect(screen.getByText("Worked out, from no column")).toBeTruthy();
    expect(screen.getByText("Keeps or drops rows")).toBeTruthy();
  });

  it("hides the columns that PRISM adds until asked (A10)", async () => {
    show(<LineagePage domain="fin" table={CARD.id} column={null} />);
    await screen.findByRole("link", { name: "signed_amount" });
    expect(screen.queryByRole("link", { name: "record_hash" })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Show columns PRISM adds (1)" }));
    expect(screen.getByRole("link", { name: "record_hash" })).toBeTruthy();
  });

  it("follows one column on the map and in the list (A7)", async () => {
    show(<LineagePage domain="fin" table={CARD.id} column="signed_amount" />);
    const map = await screen.findByRole("group", { name: "Lineage map" });
    expect(within(map).getByText("amount").getAttribute("href")).toBe(href.lineage("fin", TXN.id, "amount"));
    expect(map.querySelector("path")?.getAttribute("stroke-dasharray")).toBeTruthy(); // the value changes
    expect(screen.getByText("Step sign_step:")).toBeTruthy();
  });

  it("finds a table or a column by name", async () => {
    expect(searchLineage(OVERVIEW.tables, "amount").map((h) => `${h.table.name}.${h.column}`)).toEqual(["txn.amount", "alone.amount", "card.signed_amount"]);
    expect(searchLineage(OVERVIEW.tables, "alone.amount")).toHaveLength(1);
    expect(searchLineage(OVERVIEW.tables, " ")).toEqual([]);
    show(<LineagePage domain="fin" table={null} column={null} />);
    fireEvent.change(await screen.findByLabelText("Find a table or a column"), { target: { value: "signed" } });
    const hit = (await screen.findByText(".signed_amount")).closest("a");
    expect(hit?.getAttribute("href")).toBe(href.lineage("fin", CARD.id, "signed_amount"));
  });

  it("keeps the table and column in the address", () => {
    expect(parseRoute(href.lineage("fin"))).toEqual({ page: "lineage", domain: "fin", table: null, column: null });
    expect(parseRoute(href.lineage("fin", TXN.id, "amount"))).toEqual({ page: "lineage", domain: "fin", table: TXN.id, column: "amount" });
  });

  it("places boxes by layer without overlap", () => {
    const { boxes, layers } = layoutMap([CARD, TXN, ALONE], OVERVIEW.links);
    expect(layers).toEqual(["datalake", "base"]);
    const [a, b] = [boxes.get(TXN.id)!, boxes.get(ALONE.id)!];
    expect(b.y).toBeGreaterThanOrEqual(a.y + a.height);
    expect(boxes.get(CARD.id)!.x).toBeGreaterThan(a.x);
    expect([...unread(OVERVIEW)]).toEqual([ALONE.id]);
  });
});

describe("models that a spec change reaches (A8)", () => {
  const impact: ColumnImpact[] = [
    { table: "txn", column: "amount", change: "removed", to: null, unclear: ["odd_model"], models: [
      { model: "card", layer: "base", status: "published", columns: ["a", "b", "c", "d", "e"], rows: [] },
      { model: "activity", layer: "master", status: "draft", columns: [], rows: ["filter"] }] },
    { table: "txn", column: "status", change: "renamed", to: "state", unclear: [], models: [] },
  ];

  it("names each model and what it does with the column", () => {
    render(<ImpactList domain="fin" impact={impact} />);
    const text = screen.getByTestId("impact").textContent ?? "";
    expect(text).toContain("amount goes away");
    expect(text).toContain("card uses it in a, b, c, d and 1 more");
    expect(text).toContain("activity (draft) uses it to decide its rows");
    expect(text).toContain("odd_model may use it. PRISM cannot follow its SQL.");
    expect(text).toContain("status becomes state");
    expect(screen.getByRole("link", { name: "card" }).getAttribute("href")).toBe(href.model("fin", "card"));
  });

  it("says nothing when no model uses the columns", () => {
    const { container } = render(<ImpactList domain="fin" impact={[]} />);
    expect(container.innerHTML).toBe("");
  });
});
