// @vitest-environment jsdom
// The Visual tab read from the SQL, its flow diagram, and keeping what a switch replaces (D197).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec, SqlBlockView, SqlParts } from "../api";
import { flowNodes, layoutFlow, whatItDoes } from "../components/SqlFlow";
import { ModelDesigner } from "./ModelDesigner";
import { bringBack, emptySpec, sameBuild, withSuggestion } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const SQL = "WITH a_c AS (SELECT a.*, TRIM(a.id) AS k FROM a) SELECT x.k AS id FROM a_c AS x LEFT JOIN b ON b.id = x.k WHERE x.k <> ''";

const BLOCKS: SqlBlockView[] = [
  {
    id: "a_c", name: "a_c", reads: [{ id: "input:a", role: "from" }], stacked_by: [], rest: [],
    parts: [{ id: "a_c@0", from: { id: "input:a", name: "a", alias: "a" }, joins: [], filters: [], rest: [],
      columns: [{ name: null, expr: "a.*", kind: "all" }, { name: "k", expr: "TRIM(a.id)", kind: "transform" }] }],
  },
  {
    id: "result", name: "result", reads: [{ id: "a_c", role: "from" }, { id: "input:b", role: "join" }], stacked_by: [], rest: [],
    parts: [{
      id: "result@0", from: { id: "a_c", name: "a_c", alias: "x" },
      joins: [{ id: "input:b", name: "b", alias: "b", how: "left", using: [], on: [{ text: "b.id = x.k", left: "b.id", right: "x.k" }] }],
      filters: [{ text: "x.k <> ''" }], rest: [], columns: [{ name: "id", expr: "x.k", kind: "copy" }],
    }],
  },
];
const PARTS: SqlParts = { sql: SQL, blocks: BLOCKS, problem: null, build_error: null };

function sqlModel(): ModelSpec {
  return {
    ...emptySpec("d"), model: "m1", key: ["id"], build: { mode: "sql", sql: SQL, mapping: null },
    inputs: [{ ref: "table_a", alias: "a", kind: "object" }, { ref: "table_b", alias: "b", kind: "object" }],
    tests: { generated: ["key_unique"], business: [{ name: "r", rule: "id <> ''", status: "active" }] },
  };
}

function suggestion(): ModelSpec {
  return {
    ...sqlModel(), key: ["other"], tests: { generated: ["key_unique"], business: [] },
    build: { mode: "mapping", mapping: { primary: "a", joins: [], filters: [], columns: [{ name: "other", expr: "a.other" }] } },
  };
}

type Answer = { status: number; body: unknown };
type Call = { url: string; method: string; body: Record<string, never> & { spec?: ModelSpec; earlier?: ModelSpec; edit?: unknown } };

function open(spec: ModelSpec, answerEdit: (edit: unknown) => Answer | Promise<Answer> = () => ({ status: 200, body: PARTS }), earlier: ModelSpec | null = null, parts: SqlParts = PARTS) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    calls.push({ url, method, body });
    const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
    const detail = { status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null };
    if (url.endsWith("/models/sql-parts")) {
      const got = body.edit ? await answerEdit(body.edit) : { status: 200, body: parts };
      return reply(got.body, got.status);
    }
    if (url.endsWith("/models/suggest")) return reply({ spec: suggestion(), notes: ["A note."] });
    if (url.endsWith("/models/m1")) return reply({ ...detail, spec: method === "PUT" ? body.spec : spec, earlier });
    if (url.endsWith("/model-inputs")) return reply({ objects: [], models: [] });
    if (url.endsWith("/model-skills") || url.endsWith("/engines")) return reply([]);
    return reply({}, 404);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
  return calls;
}

const tab = (name: RegExp) => fireEvent.mouseDown(screen.getByRole("tab", { name }));
const toBuild = async () => fireEvent.click(await screen.findByRole("button", { name: /Agent drafts, you review/ }));
const sqlBox = () => screen.getByLabelText("Model SQL") as HTMLTextAreaElement;
const leave = (box: HTMLElement, value: string) => {
  fireEvent.change(box, { target: { value } });
  fireEvent.blur(box);
};

describe("switching between SQL and Visual", () => {
  it("fills Visual from the SQL, and going back without a change leaves the SQL as it was", async () => {
    open(sqlModel());
    await toBuild();
    expect(sqlBox().value).toBe(SQL);
    tab(/Visual/);
    const flow = await screen.findByRole("group", { name: "Flow of the SQL" });
    expect(within(flow).getAllByRole("button").map((b) => b.title.split(":")[0])).toEqual(["a", "b", "a_c", "m1"]);
    expect((screen.getByLabelText("Expression of id") as HTMLTextAreaElement).value).toBe("x.k");
    expect((screen.getByLabelText("Filter 1") as HTMLTextAreaElement).value).toBe("x.k <> ''");
    expect((screen.getByLabelText("Join condition for b 1, left side") as HTMLTextAreaElement).value).toBe("b.id");
    fireEvent.click(within(flow).getByTitle(/^a_c/));
    expect((screen.getByLabelText("Expression of k") as HTMLTextAreaElement).value).toBe("TRIM(a.id)");
    tab(/SQL/);
    expect(sqlBox().value).toBe(SQL);
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("writes an edit in Visual into the SQL, and a new name follows into the key", async () => {
    const calls = open(sqlModel(), () => ({ status: 200, body: { ...PARTS, sql: "SELECT changed" } }));
    await toBuild();
    tab(/Visual/);
    leave(await screen.findByLabelText("Name of column 1"), "event_id");
    await screen.findByText("Unsaved changes");
    expect(calls.find((c) => c.body.edit)?.body.edit).toEqual({ part: "result@0", op: "set_column", index: 0, was: ["id"], name: "event_id" });
    tab(/SQL/);
    expect(sqlBox().value).toBe("SELECT changed");
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body.spec?.key).toEqual(["event_id"]));
  });

  it("shows why an edit is refused beside the box, and keeps the SQL", async () => {
    open(sqlModel(), () => ({ status: 409, body: { detail: "PRISM cannot read this expression: x.k +" } }));
    await toBuild();
    tab(/Visual/);
    const box = await screen.findByLabelText("Expression of id");
    leave(box, "x.k +");
    expect((await screen.findByRole("alert")).textContent).toContain("cannot read this expression");
    expect((box as HTMLTextAreaElement).value).toBe("x.k +");
    tab(/SQL/);
    expect(sqlBox().value).toBe(SQL);
  });

  it("keeps the SQL when a new mapping is suggested, saves the copy, and brings it back", async () => {
    const calls = open(sqlModel());
    await toBuild();
    tab(/Visual/);
    fireEvent.click(await screen.findByRole("button", { name: /Start again from the inputs/ }));
    expect(await screen.findByText("Your earlier SQL is kept")).toBeTruthy();
    tab(/SQL/);
    expect(sqlBox().value).toContain("a.other AS other"); // never blank: the SQL that the mapping makes
    expect(sqlBox().readOnly).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body.earlier?.build.sql).toBe(SQL));
    fireEvent.click(await screen.findByRole("button", { name: /Bring it back/ }));
    expect(sqlBox().value).toBe(SQL);
    expect(sqlBox().readOnly).toBe(false);
    expect(screen.getByText("Your earlier visual mapping is kept")).toBeTruthy();
  });

  it("offers the kept copy again after the page is opened again", async () => {
    open(suggestion(), undefined, sqlModel());
    await toBuild();
    expect(await screen.findByText("Your earlier SQL is kept")).toBeTruthy();
    tab(/SQL/);
    fireEvent.click(screen.getByRole("button", { name: /Edit this SQL/ }));
    expect(sqlBox().readOnly).toBe(false);
    expect(screen.getByText("Your earlier SQL is kept")).toBeTruthy(); // the first SQL, not the mapping that this SQL came from
  });

  it("keeps the first SQL when a second suggestion replaces the first one", async () => {
    open(sqlModel());
    await toBuild();
    tab(/Visual/);
    fireEvent.click(await screen.findByRole("button", { name: /Start again from the inputs/ }));
    await screen.findByText("Your earlier SQL is kept");
    tab(/SQL/);
    fireEvent.click(screen.getByRole("button", { name: /Edit this SQL/ }));
    tab(/Visual/);
    fireEvent.click(await screen.findByRole("button", { name: /Start again from the inputs/ }));
    await screen.findByText("A note.");
    fireEvent.click(screen.getByRole("button", { name: /Bring it back/ }));
    expect(sqlBox().value).toBe(SQL);
  });

  it("saves an edit that is still on its way", async () => {
    let answer = () => undefined as void;
    const calls = open(sqlModel(), () => new Promise((done) => { answer = () => done({ status: 200, body: { ...PARTS, sql: "SELECT changed" } }); }));
    await toBuild();
    tab(/Visual/);
    leave(await screen.findByLabelText("Expression of id"), "TRIM(x.k)");
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(calls.some((c) => c.body.edit)).toBe(true));
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect((screen.getByRole("button", { name: "Remove filter 1" }) as HTMLButtonElement).disabled).toBe(true);
    answer();
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body.spec?.build.sql).toBe("SELECT changed"));
  });

  it("does not put a late answer over SQL that was typed since", async () => {
    let answer = () => undefined as void;
    const calls = open(sqlModel(), () => new Promise((done) => { answer = () => done({ status: 200, body: { ...PARTS, sql: "SELECT changed" } }); }));
    await toBuild();
    tab(/Visual/);
    leave(await screen.findByLabelText("Expression of id"), "TRIM(x.k)");
    await waitFor(() => expect(calls.some((c) => c.body.edit)).toBe(true));
    tab(/SQL/);
    fireEvent.change(sqlBox(), { target: { value: "SELECT mine" } });
    answer();
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body.spec?.build.sql).toBe("SELECT mine"));
  });

  it("says when the SQL does not build yet", async () => {
    open(sqlModel(), undefined, null, { ...PARTS, build_error: 'No column named "nope"' });
    await toBuild();
    tab(/Visual/);
    expect(await screen.findByText("This SQL does not build yet")).toBeTruthy();
    expect(screen.getByText('No column named "nope"')).toBeTruthy();
  });

  it("shows a model in steps, and changes nothing there", async () => {
    open({ ...sqlModel(), build: { mode: "steps", steps: [], output: "a_c", mapping: null } });
    await toBuild();
    tab(/Visual/);
    expect(await screen.findByText(/Change them in the Steps tab/)).toBeTruthy();
    expect((screen.getByLabelText("Expression of id") as HTMLTextAreaElement).readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: /Add column|Remove|Filter|Condition|Start again/ })).toBeNull();
  });
});

describe("what a switch keeps", () => {
  it("a suggestion changes only the mapping and the key", () => {
    const spec = { ...sqlModel(), description: "Mine", params: [{ name: "p", type: "string" as const }] };
    const next = withSuggestion(spec, { ...suggestion(), description: "Theirs" });
    expect(next).toMatchObject({ description: "Mine", key: ["other"], params: spec.params, tests: spec.tests, inputs: spec.inputs });
    expect(next.build.mode).toBe("mapping");
  });

  it("bringing back keeps an input that was added since", () => {
    const now = { ...suggestion(), inputs: [...sqlModel().inputs, { ref: "table_c", alias: "c", kind: "object" as const }] };
    const back = bringBack(now, sqlModel());
    expect(sameBuild(back, sqlModel())).toBe(true);
    expect(back.key).toEqual(["id"]);
    expect(back.inputs.map((i) => i.alias)).toEqual(["a", "b", "c"]);
  });
});

describe("the flow diagram", () => {
  const nodes = flowNodes([...sqlModel().inputs, { ref: "table_c", alias: "c", kind: "object" }], BLOCKS, "m1");

  it("says in words what each part does", () => {
    expect(nodes.map((n) => n.detail)).toEqual([
      "table_a", "table_b", "table_c · not used", "All columns and 1 more", "Joins 2 tables · 1 filter · 1 column"]);
    const stack = { ...BLOCKS[0], parts: [BLOCKS[0].parts[0], BLOCKS[0].parts[0]] };
    expect(whatItDoes({ ...stack, stacked_by: ["UNION ALL"] })).toBe("Stacks 2 parts");
    expect(whatItDoes({ ...stack, stacked_by: ["UNION"] })).toBe("Stacks 2 parts · removes repeated rows");
    expect(whatItDoes({ ...stack, stacked_by: ["EXCEPT"] })).toBe("Compares 2 parts");
  });

  it("puts every part to the right of what it reads, with no two boxes on one place", () => {
    const { spots, lines } = layoutFlow(nodes);
    for (const l of lines) expect(spots.get(l.source)!.x).toBeLessThan(spots.get(l.target)!.x);
    expect(new Set([...spots.values()].map((s) => `${s.x},${s.y}`)).size).toBe(nodes.length);
    expect(spots.get("input:b")!.x).toBe(spots.get("a_c")!.x); // an input sits just before the part that reads it
  });

  it("takes a long line past the boxes between its ends, not behind them", () => {
    const mid = { id: "mid", title: "mid", detail: "", kind: "pick" as const, reads: [{ id: "a_c", role: "from" }] };
    const end = { id: "end", title: "end", detail: "", kind: "result" as const, reads: [{ id: "mid", role: "from" }, { id: "a_c", role: "join" }] };
    const { spots, lines } = layoutFlow([nodes[0], nodes[3], mid, end]);
    const long = lines.find((l) => l.source === "a_c" && l.target === "end")!;
    const box = spots.get("mid")!;
    expect(long.via).toHaveLength(1);
    expect(long.via[0].y < box.y || long.via[0].y > box.y + 52).toBe(true);
  });
});
