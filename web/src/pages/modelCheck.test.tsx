// @vitest-environment jsdom
// What is wrong with a model shows in Build, on the row that has it, before a person goes to Verify (D223).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelFieldError, ModelSpec, PickableInput } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { columnFaults } from "./ModelCheck";
import { addInput, emptySpec } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const LINE: PickableInput = {
  ref: "gl_journal_line", kind: "object", system: "erp_core", connector: "jdbc", key: ["journal_id"], data: "synthetic",
  columns: ["journal_id", "line_number", "account_id"].map((name) => ({ name, type: "string" })),
};

function model(names: string[]): ModelSpec {
  const s = addInput({ ...emptySpec("d"), model: "m1" }, LINE);
  s.build.mapping = { primary: "gjl", joins: [], filters: [], columns: names.map((name) => ({ name, expr: "gjl.journal_id" })) };
  s.key = ["journal_id"];
  return s;
}

/** The answer of core's check for a mapping: one line for each row whose name another row has too. */
function checked(spec: ModelSpec): { ok: boolean; errors: ModelFieldError[] } {
  const names = (spec.build.mapping?.columns ?? []).map((c) => c.name);
  const errors = names.flatMap((name, i) => {
    const others = names.flatMap((n, j) => (n === name && j !== i ? [j + 1] : []));
    return others.length ? [{ path: `build.mapping.columns.${i}.name`, message: `Column ${others[0]} has the same name. Give each column its own name.` }] : [];
  });
  if (!spec.key.every((k) => names.includes(k))) errors.push({ path: "spec", message: `key columns ['${spec.key[0]}'] are not target columns` });
  return { ok: !errors.length, errors };
}

function open(spec: ModelSpec) {
  const calls: ModelSpec[] = [];
  const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if (url.endsWith("/models/check")) {
      calls.push(body.spec);
      return reply(checked(body.spec));
    }
    if (url.endsWith("/models/preview")) {
      const got = checked(body.spec);
      return reply(got.ok ? { ok: true, errors: [], error: null, sql: "SELECT 1", tests: [] }
        : { ok: false, errors: [{ path: "build.mapping.columns", message: "Each target column needs its own name. Used more than once: journal_id (columns 1 and 3)" }], error: null });
    }
    if (url.endsWith("/api/domains/d/models/m1")) return reply({ spec, status: "draft", yaml: "", sql: "SELECT 1", runs: [], has_published: false, target_columns: [], build_error: null });
    if (url.endsWith("/model-inputs")) return reply({ objects: [LINE], models: [] });
    if (url.endsWith("/api/engines")) return reply([{ value: "local", label: "Local", available: true, reason: "", default: true }]);
    if (url.endsWith("/api/model-skills")) return reply([]);
    if (url.includes("/llm/status")) return reply({ state: "not_set_up" });
    return reply(url.includes("/requests") ? [] : {}, url.includes("/requests") ? 200 : 404);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
  return calls;
}

const step = (name: RegExp) => within(screen.getByRole("list", { name: "Wizard steps" })).getByRole("button", { name });
/** An existing model opens on its last step, once it is read. */
const opened = () => screen.findAllByRole("button", { name: /Save draft/ });
const nameBoxes = () => screen.getAllByLabelText("Column name") as HTMLInputElement[];

describe("the check of a model in Build", () => {
  it("reads the rows with a fault from the answer of the check", () => {
    expect(columnFaults([
      { path: "build.mapping.columns.3.name", message: "Column 9 has the same name." },
      { path: "spec", message: "key columns ['x'] are not target columns" },
      { path: "build.mapping.columns.12.expr", message: "is missing" },
    ])).toEqual({ 3: "Column 9 has the same name." });
  });

  it("marks a repeated name on its row while the person is still in Build", async () => {
    const calls = open(model(["journal_id", "line_number", "account_id"]));
    fireEvent.click(await opened().then(() => step(/Build/)));
    await waitFor(() => expect(nameBoxes().length).toBe(3));
    await waitFor(() => expect(calls.length).toBe(1)); // the model as it was opened is checked too
    expect(screen.queryByText("The model will not build like this")).toBeNull();
    expect(screen.getByText("3", { selector: "td" })).toBeTruthy(); // each row shows its number, as the messages use it

    fireEvent.change(nameBoxes()[2], { target: { value: "journal_id" } });
    expect(await screen.findByText("The model will not build like this")).toBeTruthy();
    expect(nameBoxes()[0].getAttribute("aria-invalid")).toBe("true");
    expect(nameBoxes()[2].getAttribute("aria-invalid")).toBe("true");
    expect(nameBoxes()[1].getAttribute("aria-invalid")).toBeNull();
    const row = nameBoxes()[2].closest("tr")!;
    expect(within(row).getByText("Column 1 has the same name. Give each column its own name.")).toBeTruthy();
    expect(screen.getByText("2 columns need another name")).toBeTruthy();

    fireEvent.change(nameBoxes()[2], { target: { value: "account_id" } });
    await waitFor(() => expect(screen.queryByText("The model will not build like this")).toBeNull());
    expect(nameBoxes()[0].getAttribute("aria-invalid")).toBeNull();
    expect(calls.map((c) => c.build.mapping?.columns[2].name)).toEqual(["account_id", "journal_id"]); // an answer is kept
  });

  it("takes the person to the row from the list of faults and from another tab", async () => {
    open(model(["journal_id", "line_number", "journal_id"]));
    fireEvent.click(await opened().then(() => step(/Build/)));
    expect(await screen.findByText("The model will not build like this")).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole("tab", { name: /SQL/ }));
    await waitFor(() => expect(screen.queryAllByLabelText("Column name").length).toBe(0));
    expect(screen.getByText("The model will not build like this")).toBeTruthy(); // the list stays, whatever tab is open
    fireEvent.click(screen.getByRole("button", { name: "Show column 3" }));
    await waitFor(() => expect(document.activeElement).toBe(nameBoxes()[2]));
    const next = screen.getByRole("button", { name: "Show the next one" });
    next.focus(); // a real click takes the cursor out of the table
    fireEvent.click(next);
    await waitFor(() => expect(document.activeElement).toBe(nameBoxes()[0]));
  });

  it("goes from the failed Verify to the first row with a fault", async () => {
    open(model(["journal_id", "line_number", "journal_id"]));
    fireEvent.click(await opened().then(() => step(/Verify/)));
    expect(await screen.findByText("The model does not build")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: /Show in Build/ }));
    await waitFor(() => expect(document.activeElement).toBe(nameBoxes()[0]));
    expect(nameBoxes()[0].getAttribute("aria-invalid")).toBe("true");
  });

  it("shows a fault of the whole model in Build too", async () => {
    const spec = model(["journal_id", "line_number"]);
    spec.key = ["gone"];
    open(spec);
    fireEvent.click(await opened().then(() => step(/Build/)));
    expect(await screen.findByText(/key columns \['gone'\] are not target columns/)).toBeTruthy();
    expect(screen.queryByText(/need another name/)).toBeNull();
  });
});
