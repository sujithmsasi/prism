// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api, JSON_SAMPLE_BYTES, type ObjectSpec, type Run } from "../api";
import { LongList } from "@/components/LongList";
import { asColumn, asTable, ChildTablesCard, JsonSourceFields, splitItemPath } from "../editor/ChildTables";
import { JsonOnboarding } from "./JsonOnboarding";
import { quotedNames, RunResults } from "./ObjectPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const column = (header: string, name: string, type = "string") => ({
  header, name, type, nulls: 0, null_rate: 0, distinct: 2, examples: ["x"], max_length: 1, pattern: null,
});
const PROFILE = {
  sample: { id: "abc", name: "customers_1.jsonl", size: 10, uploaded: "" }, format: "json", rows: 300, layout: "lines", cut_off: false,
  records_path: "$", places: [], values: { winner_flag: "ov", value_field: "value" },
  kinds: { path: "$.type", kinds: [{ value: "person", records: 294 }, { value: "company", records: 6 }] },
  keep: { path: "$.type", equals: "person" }, deleted_when: null, updated_column: null,
  columns: [column("$.uri", "uri"), column("$.name", "name")], candidate_key: ["$.uri"],
  child_tables: [{ name: "phone", path: "$.phones", key: ["phone_uri"], columns: [column("$.uri", "phone_uri")], items: 5, records: 3, most_items: 2, more_columns: 0 }],
  lists: [{ path: "$.phones", choice: "table", suggested: "table", objects: true, items: 5, records: 3, most_items: 2 }],
  more_columns: 0, max_columns: 2000,
};

function mockApi(calls: { url: string; body: unknown }[]) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, body: init?.body });
    const answer = url.includes("/json-profile") ? PROFILE
      : url.includes("/api/samples/") ? { id: "abc", name: "customers_1.jsonl" }
        : url.includes("/suggest") ? { object: "hub_customers", file_pattern: "customers_*.jsonl", loaded_before: [] }
          : url.endsWith("/api/onboard") ? { id: "d1" }
            : { domain: "fin", owner: "o", source_systems: [{ name: "hub", methods: [{ connector: "file_json", landing_location: "landing/fin/hub/" }] }], objects: [] };
    return new Response(JSON.stringify(answer));
  });
}

const wrap = (node: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);

describe("JSON onboarding", () => {
  it("shows the columns, the tables for lists and the kind of record, and drafts with the choice made", async () => {
    const calls: { url: string; body: unknown }[] = [];
    mockApi(calls);
    wrap(<JsonOnboarding domain="fin" />);
    fireEvent.click(await screen.findByText("Use the synthetic customer sample"));
    expect(await screen.findByText("hub_customers_phone")).toBeTruthy();
    expect(screen.getByText("How does the file show a deleted record?")).toBeTruthy(); // the sample has none
    fireEvent.change(screen.getByLabelText("Kind of record to load"), { target: { value: "company" } });
    const read = () => calls.filter((c) => c.url.endsWith("/json-profile")).map((c) => JSON.parse(String(c.body)));
    await waitFor(() => expect(read()[1]).toEqual({ kind: "company" }));
    await waitFor(() => expect((screen.getByLabelText("$.phones becomes") as HTMLSelectElement).disabled).toBe(false));
    fireEvent.change(screen.getByLabelText("$.phones becomes"), { target: { value: "text" } });
    await waitFor(() => expect(read()[2]).toEqual({ kind: "company", lists: { "$.phones": "text" } }));
    await waitFor(() => expect(screen.getByText("Draft and open the editor").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Draft and open the editor"));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/onboard"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.endsWith("/api/onboard"))!.body))).toEqual({
      domain: "fin", system: "hub", object: "hub_customers", sample_id: "abc", kind: "company", lists: { "$.phones": "text" },
    });
  });

  it("sends only the first part of a very large file", async () => {
    const calls: { url: string; body: unknown }[] = [];
    mockApi(calls);
    const big = new File([new Uint8Array(JSON_SAMPLE_BYTES + 5)], "big.json");
    await api.uploadSample(big, true);
    expect(calls[0].url).toBe("/api/samples/upload?filename=big.json&partial=true");
    expect((calls[0].body as Blob).size).toBe(JSON_SAMPLE_BYTES);
    await api.uploadSample(big);
    expect(calls[1].url).toBe("/api/samples/upload?filename=big.json");
  });
});

const SPEC = {
  object: "customer", source: { system: "hub", connector: "file_json", description: null, values: { winner_flag: "ov", value_field: "value" } },
  columns: [], key: [],
  child_tables: [{ name: "phone", path: "$.phones", description: null, key: ["phone_uri"],
    columns: [{ name: "phone_uri", source: "$.uri", type: "string", required: true, pattern: null, time_zone_from: null, description: null }] }],
} as unknown as ObjectSpec;

describe("Spec editor for JSON", () => {
  it("renames a key column in the key too, and adds and removes tables", () => {
    const onChange = vi.fn();
    render(<ChildTablesCard draft={SPEC} errors={[{ loc: ["child_tables", "0", "path"], msg: "not a path" }]} onChange={onChange} sensitivity={() => null} />);
    expect(screen.getByText("not a path")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("phone column 1 name"), { target: { value: "phone_id" } });
    expect(onChange.mock.calls[0][0].child_tables[0]).toMatchObject({ key: ["phone_id"], columns: [{ name: "phone_id" }] });
    fireEvent.click(screen.getByLabelText("phone column 1 required"));
    expect(onChange.mock.calls[1][0].child_tables[0].columns[0].required).toBe(false);
    onChange.mockClear();
    fireEvent.click(screen.getByText("Add a table"));
    expect(onChange.mock.calls[0][0].child_tables).toHaveLength(2);
    fireEvent.click(screen.getByLabelText("Remove table phone"));
    expect(onChange.mock.calls[1][0].child_tables).toEqual([]);
  });

  it("turns a table into one column with the text of its list, and back", () => {
    const col = (name: string, source: string) => ({ name, source, type: "string", required: false, pattern: null, time_zone_from: null, description: null });
    const plain = { ...SPEC, source: { ...SPEC.source, values: null }, columns: [col("no", "$.no")], key: ["no"], child_tables: [
      { name: "line", path: "$.lines", description: null, key: ["id"], columns: [col("id", "$.id")] },
      { name: "line_tax", path: "$.lines[].taxes", description: null, key: ["rate"], columns: [col("rate", "$.rate")] }] } as unknown as ObjectSpec;
    const [line, tax] = plain.child_tables!;
    const one = asColumn(plain, tax);
    expect(one.child_tables).toHaveLength(1);
    expect(one.child_tables![0].columns[1]).toMatchObject({ name: "tax", source: "$.taxes" });
    expect(asTable(one, tax)).toEqual(plain);
    const none = asColumn(plain, line); // the table inside it goes too
    expect(none.child_tables).toEqual([]);
    expect(none.columns[1]).toMatchObject({ name: "line", source: "$.lines" });
    expect(asTable(none, line).columns).toEqual(plain.columns);
    expect(asColumn({ ...plain, source: SPEC.source }, line).columns[1].pick).toBe("json"); // not only the winner
    expect(splitItemPath("$['a[]'].b")).toEqual(["", "$['a[]'].b"]);
  });

  it("finds lists without a table in the file, and adds one", async () => {
    const table = { name: "note", path: "$.notes", description: null, key: ["item_number"], columns: [] };
    vi.spyOn(api, "jsonLists").mockResolvedValue({ file: "a.json", lists: [
      { path: "$.phones", choice: "table", suggested: "table", objects: true, items: 1, records: 1, most_items: 1, table: SPEC.child_tables![0] },
      { path: "$.notes", choice: "table", suggested: "text", objects: false, items: 4, records: 2, most_items: 3, table }] });
    const onChange = vi.fn();
    render(<ChildTablesCard draft={SPEC} draftId="d1" errors={[]} onChange={onChange} sensitivity={() => null} />);
    fireEvent.click(screen.getByText("Find lists without a table"));
    fireEvent.click(await screen.findByLabelText("Make a table of $.notes"));
    expect(screen.queryByLabelText("Make a table of $.phones")).toBeNull();
    expect(onChange.mock.calls[0][0].child_tables.map((t: { name: string }) => t.name)).toEqual(["phone", "note"]);
  });

  it("clears a rule when both its fields are blank", () => {
    const onChange = vi.fn();
    render(<JsonSourceFields source={{ ...SPEC.source, deleted_when: { path: "", equals: "x" } }} columns={[]} errors={[]} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("A record is deleted when: value"), { target: { value: "" } });
    expect(onChange).toHaveBeenCalledWith({ deleted_when: null });
    fireEvent.change(screen.getByLabelText("A record is deleted when: value"), { target: { value: "gone, void" } });
    expect(onChange).toHaveBeenLastCalledWith({ deleted_when: { path: "", equals: ["gone", "void"] } });
    fireEvent.change(screen.getByLabelText("Field that holds the value"), { target: { value: "val" } });
    expect(onChange).toHaveBeenLastCalledWith({ values: { winner_flag: "ov", value_field: "val" } });
  });
});

describe("Run of a JSON file", () => {
  it("shows how the file was split and what changed in each table", () => {
    const run = {
      batch_id: "b", file: "customers_2.jsonl", status: "succeeded", message: "ok", checks: [], rows: {},
      json: { layout: "lines", records: 302, changed: 15, unchanged: 281, left_out: 6, left_out_why: "The spec loads only records where $.type is Person. Left out: 6 with Company.", parts: 1, megabytes: 1.6, split_seconds: 0.1,
        tables: [{ ref: "customer", table: "t", new: 2, changed: 9, unchanged: 4, closed: 1 }, { ref: "customer_phone", table: "p", new: 7, changed: 0, unchanged: 20, closed: 3 }] },
    } as unknown as Run;
    render(<RunResults results={[run]} />);
    expect(screen.getByText(/15 new or changed records went into 1 part\. 281 were unchanged\./)).toBeTruthy();
    const rows = within(screen.getByLabelText("Changes by table")).getAllByRole("row");
    expect(rows[2].textContent).toBe("customer_phone70203");
    expect(screen.getByText(/in under a second\./)).toBeTruthy();
    expect(screen.getByText(/6 were left out\. The spec loads only records where \$\.type is Person\. Left out: 6 with Company\./)).toBeTruthy();
  });

  it("names only the first few of many new attributes", () => {
    expect(quotedNames(["a", "b"])).toBe('"a", "b"');
    expect(quotedNames(Array.from({ length: 52 }, (_, i) => `c${i}`), 2)).toBe('"c0", "c1" and 50 more');
  });
});

describe("a long list of columns", () => {
  const names = (n: number) => Array.from({ length: n }, (_, i) => `column_${i + 1}`);
  const list = (items: string[], always?: (i: number) => boolean) => (
    <LongList items={items} text={(x) => x} what="columns" always={always}>
      {(rows) => <ul>{rows.map(({ item, index }) => <li key={index}>{`${index}:${item}`}</li>)}</ul>}
    </LongList>
  );
  const shown = () => screen.getAllByRole("listitem").map((li) => li.textContent);

  it("shows 50 at a time, and a row with a problem in any case", () => {
    render(list(names(1000), (i) => i === 900));
    expect(shown()).toHaveLength(51);
    expect(shown().at(-1)).toBe("900:column_901");
    fireEvent.click(screen.getByText("Show 50 more"));
    expect(shown()).toHaveLength(101);
    fireEvent.click(screen.getByText("Show all"));
    expect(shown()).toHaveLength(1000);
  });

  it("finds a column, and keeps its row while its name is changed", () => {
    const { rerender } = render(list(names(1000)));
    fireEvent.change(screen.getByLabelText("Find in columns"), { target: { value: "COLUMN_77" } });
    expect(shown()).toHaveLength(11);
    expect(screen.getByRole("status").textContent).toBe("11 found. Showing 11 of 1,000 columns");
    rerender(list(names(1000).map((n) => (n === "column_77" ? "score" : n))));
    expect(shown()[0]).toBe("76:score");
  });

  it("shows a column added on the page", () => {
    const { rerender } = render(list(names(1000)));
    rerender(list([...names(1000), "new_column"]));
    expect(shown().at(-1)).toBe("1000:new_column");
  });

  it("has no find box for a short list", () => {
    render(list(names(50)));
    expect(shown()).toHaveLength(50);
    expect(screen.queryByLabelText("Find in columns")).toBeNull();
  });
});

describe("an object with many tables", () => {
  const table = (n: number, columns = [column("$.id", `id_${n}`)]) => ({
    name: `list_${n}`, path: `$.list_${n}`, description: null, key: [`id_${n}`],
    columns: columns.map((c) => ({ name: c.name, source: c.header, type: "string", required: true, pattern: null, time_zone_from: null, description: null })),
  });
  const draft = (tables: number) => ({ object: "party", columns: [], key: [], source: { connector: "file_json" }, child_tables: Array.from({ length: tables }, (_, i) => table(i)) }) as unknown as ObjectSpec;
  const card = (tables: number, errors: { loc: string[]; msg: string }[] = []) =>
    render(<ChildTablesCard draft={draft(tables)} errors={errors} onChange={() => {}} sensitivity={() => null} />);

  it("shows each table closed, and opens the one a person needs", () => {
    card(50);
    expect(screen.queryByLabelText("list_7 column 1 name")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show columns of list_7" }));
    expect(screen.getByLabelText("list_7 column 1 name")).toBeTruthy();
    expect(screen.queryByLabelText("list_8 column 1 name")).toBeNull();
  });

  it("keeps a table with a problem open", () => {
    card(50, [{ loc: ["child_tables", "3", "columns", "0", "type"], msg: "unknown type" }]);
    expect(screen.getByLabelText("list_3 column 1 name")).toBeTruthy();
  });

  it("shows a few tables open", () => {
    card(3);
    expect(screen.getByLabelText("list_2 column 1 name")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Hide columns of list_2" })).toBeNull();
  });
});
