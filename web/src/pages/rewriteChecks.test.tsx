// @vitest-environment jsdom
// The agent rewrites checks whose columns are gone; the person compares, picks, and can undo (D202).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AiConfidence, CheckRewrite, CheckRewrites, ModelRule, ModelSpec, ModelTestResult } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { applyRewrites, emptySpec, removeChecks, stillOld, undoChecks, undoTitle } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const rule = (name: string, text: string): ModelRule => ({ name, rule: text, status: "active" });
const sure = (level: AiConfidence["level"], reason: string): AiConfidence => ({ level, reasons: [reason], needs_review: level === "low" });
const OLD_EXAMPLE = { name: "sale", expect: [{ net: 5 }] };
const SPEC: ModelSpec = {
  ...emptySpec("d"), model: "m1", key: ["id"], build: { mode: "sql", sql: "SELECT a.id, a.amount FROM a", mapping: null },
  inputs: [{ ref: "table_a", alias: "a", kind: "object" }],
  tests: { generated: [], business: [rule("good", "id > 0"), rule("net", "net > 0"), rule("fees", "fees > 0"), rule("batch", "batch = 9 AND net > 1")], examples: [OLD_EXAMPLE] },
};
const ITEMS: CheckRewrite[] = [
  { kind: "business", name: "net", before: SPEC.tests.business[1], after: { ...rule("net", "amount > 0"), description: "The amount is above zero." }, columns: { net: ["amount"] }, how: "The amount is now in amount.", confidence: sure("high", "It runs."), pick: true, result: { status: "passed", message: "every row meets the rule" } },
  { kind: "business", name: "fees", before: SPEC.tests.business[2], after: null, columns: { fees: [] }, how: "The table has no fees.", confidence: sure("low", "There is no new check."), pick: false },
  { kind: "business", name: "batch", before: SPEC.tests.business[3], after: rule("batch", "amount > 1"), columns: { batch: [], net: ["amount"] }, how: "The batch is gone.", confidence: sure("low", "No column takes the place of batch."), pick: false, result: { status: "failed", message: "2 rows break the rule" } },
  { kind: "example", name: "sale", before: OLD_EXAMPLE, after: { name: "sale", expect: [{ amount: 5 }] }, columns: { net: ["amount"] }, how: "New name.", confidence: sure("high", "It runs."), pick: true, result: { status: "passed", message: "ok" } },
];

const GONE: Record<string, string[]> = { "net > 0": ["net"], "fees > 0": ["fees"], "batch = 9 AND net > 1": ["batch", "net"] };
const results = (s: ModelSpec): ModelTestResult[] => [
  ...s.tests.business.map((r): ModelTestResult => ({ kind: "business", name: r.name, status: GONE[r.rule] ? "error" : "passed", failed_rows: 0, samples: [], message: "m", ...(GONE[r.rule] && { missing_columns: GONE[r.rule] }) })),
  ...(s.tests.examples ?? []).map((e): ModelTestResult => ({ kind: "example", name: e.name, status: e.expect?.[0].net ? "error" : "passed", failed_rows: 0, samples: [], message: "m", ...(e.expect?.[0].net ? { missing_inputs: ["a.old_kind"] } : {}) })),
];

async function openVerify(answer: CheckRewrites | Promise<CheckRewrites>) {
  const saved: ModelSpec[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
    if (url.endsWith("/models/rewrite-checks")) return answer instanceof Promise ? answer.then((a) => reply(a), (e: Error) => reply({ detail: e.message }, 500)) : reply(answer);
    if (url.endsWith("/models/preview")) return reply({ ok: true, errors: [], error: null, sql: "SELECT 1", row_count: 1, inputs: [], columns: [], rows: [], target_columns: [], warnings: [], tests: results(body.spec) });
    if (url.endsWith("/models/m1")) {
      if (init?.method === "PUT") saved.push(body.spec);
      return reply({ status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null, earlier: null, spec: body.spec ?? SPEC });
    }
    if (url.endsWith("/model-inputs")) return reply({ objects: [], models: [] });
    if (url.endsWith("/model-skills") || url.endsWith("/engines")) return reply([]);
    return reply({}, 404);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: /Verify/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Ask the agent to rewrite them" }));
  return saved;
}

const rules = (s: ModelSpec) => s.tests.business.map((r) => `${r.name}: ${r.rule}`);

describe("old checks the agent rewrites", () => {
  it("puts the picked ones in their place, and Undo keeps what was changed by hand since then", () => {
    const { spec, undo } = applyRewrites(SPEC, ITEMS);
    expect(rules(spec)).toEqual(["good: id > 0", "net: amount > 0", "batch: amount > 1"]);
    expect(spec.tests.examples).toEqual([{ name: "sale", expect: [{ amount: 5 }] }]);
    expect(stillOld(spec, ITEMS)).toEqual([]); // nothing is offered twice
    const edited = { ...spec, tests: { ...spec.tests, business: spec.tests.business.map((r) => (r.name === "net" ? { ...r, rule: "amount > 7" } : r)) } };
    const back = undoChecks(edited, [undo]);
    expect(rules(back)).toEqual(["good: id > 0", "net: amount > 7", "batch: batch = 9 AND net > 1", "fees: fees > 0"]);
    expect(back.tests.examples).toEqual([OLD_EXAMPLE]);
  });

  it("does not offer a check again once it is used or changed by hand", () => {
    const inputOnly: CheckRewrite = { ...ITEMS[3], kind: "example", before: { ...OLD_EXAMPLE, inputs: { a: [{ old_kind: 1 }] } }, after: { ...OLD_EXAMPLE, inputs: { a: [{ kind: 1 }] } } };
    const spec: ModelSpec = { ...SPEC, tests: { ...SPEC.tests, examples: [inputOnly.before] } };
    expect(stillOld(spec, [inputOnly])).toHaveLength(1);
    expect(stillOld(applyRewrites(spec, [inputOnly]).spec, [inputOnly])).toEqual([]);
    const softer = { ...SPEC, tests: { ...SPEC.tests, business: SPEC.tests.business.map((r) => ({ ...r, status: "to_confirm" as const })) } };
    expect(stillOld(softer, ITEMS).map((i) => i.name)).toEqual(["sale"]);
  });

  it("takes back changes on top of changes, the last one first", () => {
    const first = applyRewrites(SPEC, ITEMS);
    const less = removeChecks(first.spec, [{ kind: "business", name: "net" }]);
    const back = undoChecks(less.spec, [first.undo, { removed: less.removed, rewritten: [] }]);
    expect(rules(back).sort()).toEqual(rules(SPEC).sort());
    expect(undoTitle([first.undo, { removed: less.removed, rewritten: [] }])).toBe("3 checks rewritten, 2 checks removed");
  });

  it("shows old and new side by side, ticks only the safe ones, uses them and takes them back", async () => {
    const saved = await openVerify({ items: ITEMS, left: [], notice: null, model: "x" });
    const box = within(await screen.findByRole("region", { name: "What the agent suggests" }));
    expect(screen.getByText("a.old_kind")).toBeTruthy(); // an example whose input column is gone is an old check too
    expect(box.getByText("net > 0")).toBeTruthy();
    expect(box.getByText("amount > 0")).toBeTruthy();
    expect(box.getByText("New description: The amount is above zero.")).toBeTruthy();
    expect(box.getByText("fails on the test data")).toBeTruthy();
    expect(within(box.getByLabelText("Columns of batch")).getByText("no column")).toBeTruthy();
    const ticked = (name: string) => (box.getByLabelText(name) as HTMLInputElement).checked;
    expect([ticked("Use the new net"), ticked("Remove fees"), ticked("Use the new batch"), ticked("Use the new sale")]).toEqual([true, false, false, true]);

    fireEvent.click(box.getByLabelText("Remove fees"));
    fireEvent.click(box.getByRole("button", { name: "Use the ticked ones (3)" }));
    expect(await screen.findByText("2 checks rewritten, 1 check removed")).toBeTruthy();
    expect(await screen.findByText("1 check uses columns that do not exist")).toBeTruthy(); // the tests ran again
    expect(screen.queryByLabelText("Use the new net")).toBeNull();
    expect(screen.getByLabelText("Use the new batch")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("4 checks use columns that do not exist")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Use the ticked ones/ }));
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(saved.length).toBe(1));
    expect(rules(saved[0])).toEqual(["good: id > 0", "net: amount > 0", "batch: batch = 9 AND net > 1"]);
  });

  it.each(["answers", "fails"])("locks what can change the model until the agent %s", async (end) => {
    let answer!: (a: CheckRewrites) => void;
    let fail!: (e: Error) => void;
    await openVerify(new Promise((ok, no) => { answer = ok; fail = no; }));
    const names = ["Remove these 4 checks", "Remove check net", "Save draft", "Run tests again", "Business rule", /^Back/, /^Next/, /^1Target|^.?Target/];
    const off = () => names.map((name) => (screen.getByRole("button", { name }).closest("fieldset:disabled, button:disabled") !== null));
    await screen.findByText("You cannot change this model until the agent is done.");
    expect(off()).toEqual(names.map(() => true));
    expect(screen.getByLabelText("Key columns").closest("fieldset")!.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "View SQL" }) as HTMLButtonElement).disabled).toBe(false); // looking is fine
    if (end === "answers") answer({ items: ITEMS, left: [], notice: null, model: "x" });
    else fail(new Error("The AI gave no answer in time."));
    await waitFor(() => expect(off()).toEqual(names.map(() => false)));
    expect(screen.queryByText("You cannot change this model until the agent is done.")).toBeNull();
  });

  it("keeps the suggestions when another step is opened", async () => {
    await openVerify({ items: ITEMS, left: [], notice: null, model: "x" });
    fireEvent.click(await screen.findByLabelText("Remove fees"));
    fireEvent.click(screen.getByRole("button", { name: /^Next/ }));
    expect(screen.queryByLabelText("Remove fees")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Back/ }));
    expect(((await screen.findByLabelText("Remove fees")) as HTMLInputElement).checked).toBe(true);
  });

  it("says why when the AI cannot help, and changes nothing", async () => {
    await openVerify({ items: [], left: [{ kind: "business", name: "net", why: "there is no column nope" }], notice: "The AI is not available: No API key.", model: null });
    expect(await screen.findByText(/No API key/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "AI settings" })).toBeTruthy();
    expect(screen.getByText("The agent has no good answer for 1 check")).toBeTruthy();
    expect(screen.getByText("4 checks use columns that do not exist")).toBeTruthy();
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });
});
