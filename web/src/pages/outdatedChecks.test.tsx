// @vitest-environment jsdom
// Checks that use columns the table no longer has: listed together, removed in one click, with Undo (D201).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec, ModelTestResult } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { emptySpec, outOfDate, putBackChecks, removeChecks } from "./modelEdit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const rule = (name: string) => ({ name, rule: `${name} > 0`, status: "active" as const });
const SPEC: ModelSpec = {
  ...emptySpec("d"), model: "m1", key: ["id"], build: { mode: "sql", sql: "SELECT a.id FROM a", mapping: null },
  inputs: [{ ref: "table_a", alias: "a", kind: "object" }],
  tests: { generated: ["key_unique"], business: [rule("old_net"), rule("id"), rule("low_warn")], examples: [{ name: "old_example" }, { name: "good_example" }] },
};

/** What core answers for a model with these checks. */
function results(spec: ModelSpec): ModelTestResult[] {
  const base = { failed_rows: 0, samples: [], message: "ok" };
  const missing: Record<string, string[]> = { old_net: ["net_amount"], old_example: ["a1", "a2", "a3", "a4", "a5", "a6", "a7"] };
  const one = (kind: "business" | "example", name: string): ModelTestResult =>
    missing[name]
      ? { ...base, kind, name, status: kind === "example" ? "failed" : "error", missing_columns: missing[name], message: `the table has no column ${missing[name].join(", ")}` }
      : { ...base, kind, name, status: name === "low_warn" ? "warned" : "passed" };
  return [
    { ...base, kind: "generated", name: "key_unique", status: "failed" },
    ...spec.tests.business.map((r) => one("business", r.name)),
    ...(spec.tests.examples ?? []).map((e) => one("example", e.name)),
  ];
}

async function openVerify() {
  const saved: ModelSpec[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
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
  await screen.findByText("2 checks use columns that this table does not have");
  return saved;
}

const names = (s: ModelSpec) => [s.tests.business.map((r) => r.name), (s.tests.examples ?? []).map((e) => e.name)];

describe("checks that no longer fit the table", () => {
  it("removes and puts back rules and examples, and keeps what changed in between", () => {
    const old = outOfDate(results(SPEC));
    expect(old.map((t) => t.name)).toEqual(["old_net", "old_example"]);
    const { spec: less, removed } = removeChecks(SPEC, old);
    expect(names(less)).toEqual([["id", "low_warn"], ["good_example"]]);
    // between the two, one rule was taken off by hand and one was added
    const edited = { ...less, tests: { ...less.tests, business: [rule("id"), rule("added")] } };
    expect(names(putBackChecks(edited, removed))).toEqual([["id", "added", "old_net"], ["good_example", "old_example"]]);
    // names stay unique, and no check is lost, when a name was used again
    const again = { ...less, tests: { ...less.tests, business: [{ ...rule("old_net"), rule: "id > 5" }] } };
    const twice = { business: [...removed.business, { ...rule("old_net"), rule: "id > 7" }], examples: [] };
    expect(putBackChecks(again, twice).tests.business.map((r) => [r.name, r.rule])).toEqual([["old_net", "id > 5"], ["old_net_2", "old_net > 0"], ["old_net_3", "id > 7"]]);
    // a rule and an example can have the same name
    const twins = { ...SPEC, tests: { ...SPEC.tests, examples: [{ name: "id" }] } };
    expect(names(removeChecks(twins, [{ kind: "example", name: "id" }]).spec)).toEqual([["old_net", "id", "low_warn"], []]);
  });

  it("lists them, removes them in one click, takes it back with Undo, and saves", async () => {
    const saved = await openVerify();
    expect(screen.getByText("net_amount")).toBeTruthy();
    expect(screen.getByText(/and 1 more/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "start a request" }).getAttribute("href")).toBe("#/requests/d?model=m1");

    fireEvent.click(screen.getByRole("button", { name: "Remove these 2 checks" }));
    expect(await screen.findByText("2 checks removed")).toBeTruthy();
    await waitFor(() => expect(screen.queryByText(/that this table does not have/)).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("2 checks use columns that this table does not have")).toBeTruthy();
    expect(screen.queryByText("2 checks removed")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove these 2 checks" }));
    fireEvent.click(screen.getByRole("button", { name: /Save draft/ }));
    await waitFor(() => expect(saved.length).toBe(1));
    expect(names(saved[0])).toEqual([["id", "low_warn"], ["good_example"]]);
    await waitFor(() => expect(screen.queryByText("2 checks removed")).toBeNull()); // saved, so nothing to undo
  });

  it("removes one check from the list, but not a check PRISM makes itself or one that passes", async () => {
    await openVerify();
    expect(screen.queryByLabelText("Remove check key_unique")).toBeNull();
    expect(screen.queryByLabelText("Remove check good_example")).toBeNull();
    expect(screen.getByLabelText("Remove check low_warn")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Remove check old_example"));
    expect(await screen.findByText("1 check removed")).toBeTruthy();
    const box = (await screen.findByText("1 check uses columns that this table does not have")).parentElement!.parentElement!;
    expect(within(box).getByRole("button", { name: "Remove this check" })).toBeTruthy();
    fireEvent.click(within(box).getByRole("button", { name: "Remove this check" }));
    expect(await screen.findByText("2 checks removed")).toBeTruthy(); // Undo brings back both
  });
});
