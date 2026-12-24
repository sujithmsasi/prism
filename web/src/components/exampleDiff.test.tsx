// @vitest-environment jsdom
// A failed worked example: expected and actual one below the other, only the tested columns, the wrong value marked (D203).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ExampleCompare, ModelSpec } from "../api";
import { ModelDesigner } from "../pages/ModelDesigner";
import { emptySpec } from "../pages/modelEdit";
import { ExampleDiff } from "./ExampleDiff";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const rows = () => screen.getAllByRole("row").slice(1).map((r) => [...r.children].map((c) => c.textContent));
const headers = () => screen.getAllByRole("columnheader").map((h) => h.textContent);

const COMPARE: ExampleCompare[] = [
  { expected: { ref: "P1", type: "payment" }, closest: { batch: 9, ref: "P1", type: "Refunded" }, differs: [{ column: "type", expected: "payment", actual: "Refunded" }], same: 1 },
  { expected: { ref: "R1", type: "refund" }, closest: null, differs: [], same: 0 },
  { expected: null, closest: { batch: null, ref: "P1", type: "Authorised" }, differs: [], same: 0 },
];

describe("a failed worked example", () => {
  it("shows only the tested columns, marks the wrong value, and names missing and extra rows", () => {
    render(<ExampleDiff name="x" compare={COMPARE} tested={["ref", "type"]} total={12} />);
    expect(headers()).toEqual(["Row", "ref", "type"]);
    expect(screen.getByText("3 of the 12 rows with a problem are shown.")).toBeTruthy();
    expect(rows()).toEqual([
      ["Test expects", "P1", "payment"], ["SQL gave", "P1", "Refunded (wrong)"],
      ["Missing row", "R1", "refund"], ["Extra row", "P1", "Authorised"],
    ]);
  });

  it("explains itself: what the rows are, what each word means, and what to do", () => {
    const { container, rerender } = render(<ExampleDiff name="x" compare={COMPARE} tested={["ref", "type"]} about="One row for each event." />);
    expect(container.textContent).toContain("What it tests: One row for each event.");
    expect(container.textContent).toContain("runs your SQL on a few input rows written for the test, not on your data");
    expect(container.textContent).toContain("Missing row: the test expects it, and the SQL did not give it.");
    expect(container.textContent).toContain("Extra row: the SQL gave it, and the test does not expect it.");
    expect(container.textContent).toContain("If the SQL is right, the test is out of date.");
    rerender(<ExampleDiff name="x" compare={COMPARE.slice(0, 1)} />); // only the words the table uses
    expect(container.textContent).not.toContain("Missing row:");
    expect(container.textContent).not.toContain("Extra row:");
  });

  it("shows all columns when asked, and hides them again", () => {
    render(<ExampleDiff name="x" compare={COMPARE} tested={["ref", "type"]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show all 3 columns" }));
    expect(headers()).toEqual(["Row", "ref", "type", "batch"]);
    expect(rows()[0]).toEqual(["Test expects", "P1", "payment", "not tested"]);
    expect(rows()[1]).toEqual(["SQL gave", "P1", "Refunded (wrong)", "9"]);
    fireEvent.click(screen.getByRole("button", { name: "Show only the tested columns" }));
    expect(headers()).toEqual(["Row", "ref", "type"]);
  });

  it("puts the wrong columns first when many are tested, and shows eight", () => {
    const row = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`c${i}`, i]));
    const compare: ExampleCompare[] = [{ expected: row, closest: { ...row, c11: 0 }, differs: [{ column: "c11", expected: 11, actual: 0 }], same: 11 }];
    render(<ExampleDiff name="x" compare={compare} />); // a result saved before D203 does not name the tested columns
    expect(headers()).toEqual(["Row", "c11", "c0", "c1", "c2", "c3", "c4", "c5", "c6"]);
    expect(screen.getByText("8 of the 12 tested columns are shown, the wrong ones first.")).toBeTruthy();
  });

  it("is what the model page shows, in place of the raw rows", async () => {
    const spec: ModelSpec = { ...emptySpec("d"), model: "m1", key: ["ref"], build: { mode: "sql", sql: "SELECT a.ref FROM a", mapping: null }, inputs: [{ ref: "table_a", alias: "a", kind: "object" }] };
    const failed = { kind: "example", name: "one_refund", status: "failed", failed_rows: 1, message: "1 expected row is missing", description: "One row for each event.", samples: [{ actual: { batch: 9 } }], compare: COMPARE, tested_columns: ["ref", "type"], compare_rows: 3 };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      const answer = url.endsWith("/models/preview")
        ? { ok: true, errors: [], error: null, sql: "SELECT 1", row_count: 1, inputs: [], columns: [], rows: [], target_columns: [], warnings: [], tests: [failed] }
        : url.endsWith("/models/m1")
          ? { status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null, earlier: null, spec }
          : url.endsWith("/model-inputs") ? { objects: [], models: [] } : [];
      return new Response(JSON.stringify(answer));
    });
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Verify/ }));
    const box = await screen.findByLabelText("What differs for one_refund");
    expect(box.textContent).toContain("Refunded (wrong)");
    expect(box.textContent).toContain("What it tests: One row for each event.");
    expect(screen.queryByText(/"actual"/)).toBeNull();
  });
});
