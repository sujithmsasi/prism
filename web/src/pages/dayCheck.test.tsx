// @vitest-environment jsdom
// End of day check (D204, D209): the page, and the setting on an object and on a model.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { api, type CheckProposal, type DayCheck, type DayCheckTable, type ModelSpec, type ObjectSpec } from "@/api";
import { DayCheckField } from "@/components/DayCheck";
import { neededInDatalake } from "@/editor/Datalake";
import { removeColumn, updateColumn } from "@/editor/model";
import { href, parseRoute } from "@/router";
import { DayCheckPage, filterChecks, withCommas } from "./DayCheckPage";
import { ModelDayCheck } from "./ModelDayCheck";
import { bringBack, emptySpec, ownSettings, removeInput, renameInput } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const line = (over: object) => ({ line: "rows", group: null, source: "40", target: "40", difference: "0", word: "same" as const, ...over });

function table(over: Partial<DayCheckTable>): DayCheckTable {
  return {
    kind: "object", layer: "datalake", name: "txn", table: "fin_txn", system: "aps", word: "same", reason: "", moved: 0, keys: null,
    lines: [line({})], engine: "local", checked_at: "2026-12-23T20:00:00+00:00", history: [{ date: "2026-12-22", word: null }, { date: "2026-12-23", word: "same" }], ...over,
  };
}

const DIFFERENT = table({
  name: "refund", word: "different", reason: "1 row is only in the datalake.",
  keys: { only_source: [], only_target: ["100001"], more_source: 0, more_target: 3 },
  lines: [line({ source: "39", difference: "1", word: "different" }), line({ line: "amount", group: "EUR", source: "1234567.10", target: "1234562.10", difference: "-5.00", word: "different" })],
});
const TABLES = [DIFFERENT, table({}), table({ name: "customer", word: "not_checked", reason: "No connection.", lines: [] }), table({ name: "late", word: null, lines: [], checked_at: null })];

function page(tables: DayCheckTable[]): DayCheck {
  const n = (w: string | null) => tables.filter((t) => t.word === w).length;
  return {
    domain: "fin", business_date: "2026-12-23", suggested_date: "2026-12-23", tables, checked_at: "2026-12-23T20:00:00+00:00",
    summary: { same: n("same"), different: n("different"), behind: n("behind"), source_moved: 0, not_checked: n("not_checked"), no_check: n(null) },
  };
}

function open(after: DayCheckTable[] = TABLES, wait: Promise<void> = Promise.resolve(), start: DayCheckTable[] = TABLES) {
  const calls: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const post = init?.method === "POST";
    calls.push({ url: String(input), body: post ? JSON.parse(String(init?.body)) : null });
    if (post) await wait;
    return new Response(JSON.stringify(page(post ? after : start)), { status: 200 });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><DayCheckPage domain="fin" /></QueryClientProvider>);
  return calls;
}

const names = () => screen.getAllByRole("link").filter((a) => a.getAttribute("href")?.startsWith("#/objects")).map((a) => a.textContent);

describe("end of day check page", () => {
  it("shows both numbers, the word and the reason, in the order of the server (A8)", async () => {
    open();
    const row = (await screen.findByRole("link", { name: "refund" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("39")).toBeTruthy();
    expect(within(row).getByText("40")).toBeTruthy();
    expect(within(row).getByText("Different")).toBeTruthy();
    expect(within(row).getByText("1 row is only in the datalake.")).toBeTruthy();
    expect(names()).toEqual(["refund", "txn", "customer", "late"]);
    expect((screen.getByLabelText("Business date") as HTMLInputElement).value).toBe("2026-12-23");
    expect(screen.getByRole("link", { name: /Export CSV/ }).getAttribute("href")).toBe("/api/domains/fin/day-check/export?format=csv&date=2026-12-23");
  });

  it("opens the numbers and the keys of a table", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Numbers of refund" }));
    expect(screen.getByText("1,234,567.10")).toBeTruthy();
    expect(screen.getByText("-5.00")).toBeTruthy();
    expect(screen.getByText("+1")).toBeTruthy();
    expect(screen.getByText(/Keys only in the datalake/).parentElement?.textContent).toBe("Keys only in the datalake: 100001 and 3 more");
  });

  it("filters to the tables that need a look (A8)", async () => {
    open();
    fireEvent.change(await screen.findByRole("combobox", { name: "Which tables" }), { target: { value: "look" } });
    expect(names()).toEqual(["refund"]);
    expect(filterChecks(TABLES, "no_check").map((t) => t.name)).toEqual(["late"]);
    expect(filterChecks(TABLES, "").length).toBe(4);
  });

  it("checks all tables, or one, for the day on the page (A8)", async () => {
    let done = () => {};
    const calls = open([table({ name: "refund" }), ...TABLES.slice(1)], new Promise<void>((r) => (done = r)));
    fireEvent.click(await screen.findByRole("button", { name: "Check refund" }));
    const posted = () => calls.filter((c) => c.body).at(-1);
    const day = () => screen.getByLabelText("Business date") as HTMLInputElement;
    await waitFor(() => expect(day().disabled).toBe(true)); // the answer is for this day
    done();
    await waitFor(() => expect(within(screen.getByRole("link", { name: "refund" }).closest("tr") as HTMLElement).getByText("Same")).toBeTruthy());
    expect(posted()).toEqual({ url: "/api/domains/fin/day-check", body: { business_date: "2026-12-23", tables: ["datalake.refund"] } });
    await waitFor(() => expect(day().disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    await waitFor(() => expect(posted()?.body).toEqual({ business_date: "2026-12-23", tables: null }));
  });

  it("shows a model with its input, its layer and the SQL of both sides", async () => {
    const more = { input: "txn", source_sql: "SUM(amount)\nWHERE status = 'open'", target_sql: "SUM(total)", tolerance: 0 };
    const model = table({
      kind: "model", layer: "master", name: "refund", table: "refund", system: null, word: "different", reason: "total is 5.00 too high.",
      lines: [line({ line: "total", group: "EUR", source: "10.00", target: "15.00", difference: "5.00", word: "different", ...more }), line({ line: "total", group: "USD", ...more })],
    });
    const calls = open([DIFFERENT, model], undefined, [DIFFERENT, model, table({ kind: "model", layer: "base", name: "card", word: "behind", reason: "txn has newer data." })]);
    const link = (await screen.findAllByRole("link", { name: "refund" }))[1];
    expect(link.getAttribute("href")).toBe(href.model("fin", "refund"));
    const row = link.closest("tr") as HTMLElement;
    expect(row.textContent).toContain("master model");
    expect(within(screen.getByRole("link", { name: "card" }).closest("tr") as HTMLElement).getByText("Behind")).toBeTruthy();
    fireEvent.click(within(row).getByRole("button", { name: "Numbers of refund" }));
    expect(screen.queryByText("Datalake")).toBeNull(); // only the model of the same name opens
    expect(screen.getByText("This table")).toBeTruthy();
    expect(screen.getAllByText(/SUM\(amount\)/).length).toBe(1);
    expect(screen.getByText(/SUM\(amount\)/).textContent).toContain("WHERE status = 'open'");
    fireEvent.click(within(row).getByRole("button", { name: "Check refund" }));
    await waitFor(() => expect(calls.find((c) => c.body)?.body).toEqual({ business_date: "2026-12-23", tables: ["master.refund"] }));
  });

  it("has its own address", () => {
    expect(parseRoute(href.dayCheck("fin"))).toEqual({ page: "day-check", domain: "fin" });
  });

  it("writes long numbers without rounding them", () => {
    expect(withCommas("12345678901234567890.123456")).toBe("12,345,678,901,234,567,890.123456");
    expect([withCommas("-1234.5"), withCommas("0"), withCommas("999")]).toEqual(["-1,234.5", "0", "999"]);
  });
});

const column = (name: string, type: string) => ({ name, source: name, type, required: false, pattern: null, time_zone_from: null, description: null });
const SPEC = {
  object: "txn", source: { system: "aps", connector: "jdbc" }, key: ["id"], freshness_tier: "end_of_day",
  columns: [column("id", "bigint"), column("amount", "decimal(18,2)"), column("currency", "string"), { ...column("fee", "decimal(18,2)"), staging_only: true }],
} as unknown as ObjectSpec;

describe("the setting on an object", () => {
  function Editor({ seen }: { seen: (s: ObjectSpec) => void }) {
    const [spec, set] = useState(SPEC);
    return <DayCheckField spec={spec} onChange={(s) => { set(s); seen(s); }} />;
  }

  it("names totals and the column that splits them", () => {
    let spec = SPEC;
    render(<Editor seen={(s) => (spec = s)} />);
    const add = screen.getByRole("combobox", { name: "Add a total" });
    expect(within(add).getAllByRole("option").map((o) => o.textContent)).toEqual(["Add a total", "id", "amount"]);
    fireEvent.change(add, { target: { value: "amount" } });
    fireEvent.change(screen.getByRole("combobox", { name: "One total for each" }), { target: { value: "currency" } });
    expect(spec.day_check).toEqual({ totals: ["amount"], by: "currency" });
    expect(neededInDatalake(spec).get("amount")).toBe("Read by the end of day check");
    expect(updateColumn(spec, 1, { name: "value" }).day_check).toEqual({ totals: ["value"], by: "currency" });
    expect(removeColumn(spec, 2).day_check).toEqual({ totals: ["amount"], by: null });
    expect(removeColumn(spec, 1).day_check).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Remove total amount" }));
    expect(spec.day_check).toBeNull();
  });

  it("is not there for a source PRISM cannot compare", () => {
    const { container } = render(<DayCheckField spec={{ ...SPEC, source: { ...SPEC.source, connector: "file_json" } }} onChange={() => {}} />);
    expect(container.textContent).toBe("");
  });
});

const LINE = { name: "total", input: "txn", input_value: "SUM(CASE WHEN txn.type = 'refund' THEN -txn.amount END)", table_value: "SUM(total)" };
const PROPOSAL: CheckProposal = {
  lines: [
    { line: LINE, codes: [{ column: "type", value: "R", found: ["chargeback", "refund", "sale"], used: "refund" }], notes: ["The model keeps only some rows: x."] },
    { line: { name: "rows", input: "txn", input_value: "COUNT(*)", table_value: "COUNT(*)" }, codes: [], notes: [] },
  ],
  left_out: [{ column: "average", reason: "It is not a plain total." }],
};
const MODEL: ModelSpec = {
  ...emptySpec("fin"), model: "merchant", inputs: [{ ref: "card_txn", alias: "txn", kind: "object" }, { ref: "card", alias: "pan", kind: "object" }],
};

describe("the setting on a model", () => {
  let spec: ModelSpec;
  function Editor({ start }: { start: ModelSpec }) {
    const [s, set] = useState(start);
    spec = s;
    return <ModelDayCheck domain="fin" spec={s} setSpec={set} columnsOf={(ref) => (ref === "card_txn" ? ["id", "currency"] : [])} tableColumns={["total", "currency", "ccy"]} />;
  }
  const show = (start = MODEL) => render(<QueryClientProvider client={new QueryClient()}><Editor start={start} /></QueryClientProvider>);

  it("says that a value in the SQL is not in the data, and adds what the person accepts (A11)", async () => {
    vi.spyOn(api, "dayCheckLines").mockResolvedValue(PROPOSAL);
    show();
    fireEvent.click(screen.getByRole("button", { name: "Propose lines" }));
    const warning = await screen.findByText("R is not a value of type");
    expect(warning.closest("div")?.parentElement?.textContent).toContain("The data has chargeback, refund and sale. PRISM wrote refund in this line.");
    expect(screen.getByText(/keeps only some rows/)).toBeTruthy();
    expect(screen.getByText(/No line for/).textContent).toBe("No line for average. It is not a plain total.");
    expect(spec.day_check).toBeUndefined(); // nothing is set before the person adds it
    fireEvent.click(screen.getByRole("button", { name: "Add line total" }));
    expect(spec.day_check).toEqual({ lines: [LINE] });
    expect(screen.queryByText("R is not a value of type")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add line rows" }));
    expect(screen.getByText("All proposed lines are added")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove line total" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove line rows" }));
    expect(spec.day_check).toBeNull();
  });

  it("lets a person write and change a line", () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Add a line" }));
    const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    set("Name of the line", "money");
    set("Number from the input", "SUM(amount)");
    set("Only these rows of the input", "status = 'open'");
    set("Difference that is still the same", "0.05");
    set("One result for each", "currency");
    expect(spec.day_check?.lines).toEqual([{
      name: "money", input: "txn", input_value: "SUM(amount)", table_value: "COUNT(*)", input_where: "status = 'open'", tolerance: 0.05, by: { table: "currency", input: "currency" },
    }]);
    set("One result for each", "ccy");
    set("The same column in the input", "currency");
    expect(spec.day_check?.lines[0].by).toEqual({ table: "ccy", input: "currency" });
    set("Only these rows of the input", "");
    set("One result for each", "");
    expect(spec.day_check?.lines[0]).toMatchObject({ input_where: null, by: null });
  });

  it("keeps the lines right when the inputs change", () => {
    const start = { ...MODEL, day_check: { lines: [LINE, { ...LINE, name: "cards", input: "pan" }] } };
    const renamed = renameInput(start, 0, "t").day_check!.lines;
    expect(renamed[0]).toMatchObject({ input: "t", input_value: "SUM(CASE WHEN t.type = 'refund' THEN -t.amount END)" });
    expect(renamed[1].input).toBe("pan");
    expect(removeInput(start, "txn").day_check?.lines.map((ln) => ln.name)).toEqual(["cards"]);
    expect(ownSettings(start, [MODEL.inputs[0]]).day_check?.lines.map((ln) => ln.name)).toEqual(["total"]);
    expect(bringBack({ ...start, inputs: [] }, { ...MODEL, inputs: [MODEL.inputs[1]] }).day_check?.lines.map((ln) => ln.name)).toEqual(["cards"]);
  });
});
