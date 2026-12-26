// The visual mapping stays right while a person changes it (D221): another short name for an input, another primary
// input, a join added by hand.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec, PickableInput } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { addInput, aliasProblem, compileMapping, emptySpec, nextPair, renameInput, setPrimary } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const pick = (ref: string, columns: string[], key: string[]): PickableInput => ({
  ref, kind: "object", system: "aps", connector: "jdbc", key, data: "synthetic",
  columns: columns.map((name) => ({ name, type: "string" })),
});

const TXN = pick("txn", ["transaction_id", "pan_id", "merchant_account", "psp_reference", "amount"], ["transaction_id"]);
const CARD = pick("card", ["pan_id", "card_scheme"], ["pan_id"]);
const STL = pick("settlement", ["merchant_account", "batch_number", "psp_reference", "net_credit"], ["merchant_account", "batch_number", "psp_reference"]);
const BATCH = pick("batch", ["batch_number", "payout_date"], ["batch_number"]);
const PICKS = [TXN, CARD, STL, BATCH];
const columnsOf = (ref: string) => PICKS.find((p) => p.ref === ref)?.columns.map((c) => c.name) ?? [];
const keyOf = (ref: string) => PICKS.find((p) => p.ref === ref)?.key ?? [];

/** txn with its card and its settlement, and the settlement with its batch. */
function mapped(): ModelSpec {
  let s = { ...emptySpec("d"), model: "m1" };
  for (const p of PICKS) s = addInput(s, p);
  s.build.mapping = {
    primary: "txn",
    joins: [
      { input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }] },
      { input: "settlement", how: "inner", on: [{ left: "txn.merchant_account", right: "merchant_account" }, { left: "txn.psp_reference", right: "psp_reference" }] },
      { input: "batch", how: "left", on: [{ left: "settlement.batch_number", right: "batch_number" }] },
    ],
    filters: ["txn.amount > 0", "settlement.net_credit IS NOT NULL"],
    columns: [
      { name: "transaction_id", expr: "txn.transaction_id" },
      { name: "card_scheme", expr: "card.card_scheme" },
      { name: "net", expr: "COALESCE(settlement.net_credit, 0) - txn.amount" },
    ],
  };
  s.key = ["transaction_id"];
  return s;
}

describe("another short name for an input", () => {
  it("goes into the joins, filters and columns of the mapping", () => {
    const s = renameInput(mapped(), 2, "stl");
    expect(s.inputs.map((i) => i.alias)).toEqual(["txn", "card", "stl", "batch"]);
    expect(compileMapping(s.build.mapping!)).toBe(
      "SELECT\n  txn.transaction_id AS transaction_id,\n  card.card_scheme AS card_scheme,\n  COALESCE(stl.net_credit, 0) - txn.amount AS net\nFROM txn\n" +
        "LEFT JOIN card ON txn.pan_id = card.pan_id\n" +
        "JOIN stl ON txn.merchant_account = stl.merchant_account AND txn.psp_reference = stl.psp_reference\n" +
        "LEFT JOIN batch ON stl.batch_number = batch.batch_number\n" +
        "WHERE (txn.amount > 0)\n  AND (stl.net_credit IS NOT NULL)",
    );
  });

  it("goes into the primary input too, and leaves a model written in SQL as it is", () => {
    expect(renameInput(mapped(), 0, "t").build.mapping).toMatchObject({ primary: "t", joins: [{ on: [{ left: "t.pan_id" }] }, {}, {}] });
    const sql: ModelSpec = { ...mapped(), build: { mode: "sql", sql: "SELECT txn.amount FROM txn", mapping: null } };
    expect(renameInput(sql, 0, "t").build).toEqual(sql.build);
  });

  it("goes into the worked examples, which name their rows by input", () => {
    const start = mapped();
    start.tests = { ...start.tests, examples: [{ name: "one sale", inputs: { txn: [{ amount: 5 }], card: [] }, expect: [{ transaction_id: 1 }] } as never] };
    expect(Object.keys(renameInput(start, 0, "t").tests.examples![0].inputs!)).toEqual(["t", "card"]);
  });

  it("is refused when it is taken, not a name, or a word of SQL", () => {
    const s = mapped();
    expect(aliasProblem(s, 0, "card")).toBe("card already uses this short name.");
    expect(aliasProblem(s, 0, "My Txn")).toMatch(/^Use small letters/);
    expect(aliasProblem(s, 0, "")).toMatch(/^Use small letters/);
    expect(aliasProblem(s, 0, "_txn")).toMatch(/^Use small letters/); // core refuses it on save
    expect(aliasProblem(s, 0, "select")).toBe("This word has a meaning in SQL. Choose another.");
    expect(aliasProblem(s, 0, "right")).toBe("This word has a meaning in SQL. Choose another."); // LEFT JOIN right ON ...
    expect(aliasProblem(s, 0, "txn")).toBeNull();
    expect(aliasProblem(s, 0, "t")).toBeNull();
  });
});

describe("another primary input", () => {
  it("turns the join between the two round and keeps the others", () => {
    const m = setPrimary(mapped(), "card", columnsOf, keyOf).build.mapping!;
    expect(m.primary).toBe("card");
    expect(m.joins).toEqual([
      { input: "txn", how: "left", on: [{ left: "card.pan_id", right: "pan_id" }] },
      { input: "settlement", how: "inner", on: [{ left: "txn.merchant_account", right: "merchant_account" }, { left: "txn.psp_reference", right: "psp_reference" }] },
      { input: "batch", how: "left", on: [{ left: "settlement.batch_number", right: "batch_number" }] },
    ]);
  });

  it("turns every join on the way round when the new one was joined through another input", () => {
    const m = setPrimary(mapped(), "batch", columnsOf, keyOf).build.mapping!;
    expect(compileMapping({ ...m, filters: [], columns: [{ name: "x", expr: "1" }] })).toBe(
      "SELECT\n  1 AS x\nFROM batch\n" +
        "LEFT JOIN settlement ON batch.batch_number = settlement.batch_number\n" +
        "JOIN txn ON settlement.merchant_account = txn.merchant_account AND settlement.psp_reference = txn.psp_reference\n" +
        "LEFT JOIN card ON txn.pan_id = card.pan_id",
    );
  });

  it("joins the old primary input by the columns with the same name when the new one had no join", () => {
    const start = mapped();
    start.build.mapping!.joins = start.build.mapping!.joins.slice(0, 1); // settlement and batch are not joined yet
    const m = setPrimary(start, "settlement", columnsOf, keyOf).build.mapping!;
    expect(m.primary).toBe("settlement");
    expect(m.joins).toEqual([
      { input: "txn", how: "left", on: [{ left: "settlement.merchant_account", right: "merchant_account" }] },
      { input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }] },
    ]);
  });

  it("joins the old primary input by the first columns when no name is the same, for the person to set right", () => {
    const start = mapped();
    start.build.mapping!.joins = [];
    expect(setPrimary(start, "batch", columnsOf, keyOf).build.mapping).toMatchObject({
      primary: "batch", joins: [{ input: "txn", how: "left", on: [{ left: "batch.batch_number", right: "transaction_id" }] }],
    });
  });

  it("changes nothing when it is the same input", () => {
    expect(setPrimary(mapped(), "txn", columnsOf, keyOf)).toEqual(mapped());
  });
});

describe("a join added by hand", () => {
  it("starts on the columns that have the same name on both sides, the key first", () => {
    const s = mapped();
    s.build.mapping!.joins = [];
    expect(nextPair(s, "card", [], columnsOf, keyOf)).toEqual({ left: "txn.pan_id", right: "pan_id" });
    const first = nextPair(s, "settlement", [], columnsOf, keyOf);
    expect(first).toEqual({ left: "txn.merchant_account", right: "merchant_account" });
    expect(nextPair(s, "settlement", [first], columnsOf, keyOf)).toEqual({ left: "txn.psp_reference", right: "psp_reference" });
  });

  it("starts on the first columns when no name is the same", () => {
    const s = mapped();
    s.build.mapping!.joins = [];
    expect(nextPair(s, "batch", [], columnsOf, keyOf)).toEqual({ left: "txn.transaction_id", right: "batch_number" });
  });
});

function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const hit = Object.entries(routes).find(([k]) => `${init?.method ?? "GET"} ${String(input)}`.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

describe("the Visual tab", () => {
  const open = async () => {
    mockFetch({
      "GET /api/domains/d/model-inputs": { objects: PICKS, models: [] },
      "GET /api/model-skills": [],
      "GET /api/settings/llm/status": { state: "not_set_up" },
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="new" /></QueryClientProvider>);
    const next = () => fireEvent.click(screen.getByRole("button", { name: /^Next/ }));
    fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "m1" } });
    next();
    for (const p of [TXN, CARD, STL]) fireEvent.click(await screen.findByLabelText(`Add ${p.ref}`));
    return next;
  };
  const value = (label: string, n = 0) => (screen.getAllByLabelText(label)[n] as HTMLSelectElement).value;

  it("joins by the same names, follows a new short name and a new primary input", async () => {
    const next = await open();
    next();
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Visual/ }));
    fireEvent.change(screen.getByLabelText("Add a join"), { target: { value: "card" } });
    expect(value("Column in the primary input")).toBe("txn.pan_id");
    expect(value("Column in the joined input")).toBe("pan_id");
    fireEvent.change(screen.getByLabelText("Add a join"), { target: { value: "settlement" } });
    fireEvent.click(screen.getAllByText("Key pair")[1]);
    expect([1, 2].map((n) => value("Column in the joined input", n))).toEqual(["merchant_account", "psp_reference"]);
    expect((screen.getByLabelText("Filters") as HTMLTextAreaElement).placeholder).toBe("txn.transaction_id <> 'value'");

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    const alias = screen.getByLabelText("Alias of settlement") as HTMLInputElement;
    fireEvent.change(alias, { target: { value: "card" } });
    fireEvent.blur(alias);
    expect(screen.getByRole("alert").textContent).toBe("card already uses this short name.");
    fireEvent.change(alias, { target: { value: "stl" } });
    fireEvent.blur(alias);
    expect(screen.queryByRole("alert")).toBeNull();
    next();
    expect(screen.getByLabelText("Join type for stl")).toBeTruthy();
    expect((screen.getByLabelText("Join type for stl") as HTMLElement).className).not.toContain("w-32"); // the words were cut

    fireEvent.change(screen.getByLabelText("Primary input"), { target: { value: "card" } });
    expect(screen.getByLabelText("Join type for txn")).toBeTruthy();
    expect(value("Column in the primary input")).toBe("card.pan_id");
    expect(screen.queryByLabelText("Join type for card")).toBeNull();
  });
});
