// Totals for each group on the Visual tab (D223).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import type { ModelSpec } from "../api";
import { compileMapping, groupColumns, setTotal, totalChoice } from "./modelEdit";
import { addColumn, draft, openVisual } from "./visualTestKit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function grouped(): ModelSpec {
  const s = draft();
  s.build.mapping = {
    primary: "txn",
    joins: [{ input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }] }],
    filters: ["txn.amount > 0"],
    columns: [
      { name: "merchant_account", expr: "txn.merchant_account" },
      { name: "card_scheme", expr: "card.card_scheme" },
      { name: "source", expr: "'aps'" },
      { name: "payments", expr: "*", total: "count" },
      { name: "cards", expr: "card.pan_id", total: "count_distinct" },
      { name: "amount", expr: "txn.amount", total: "sum" },
      { name: "share", expr: "SUM(txn.amount) / COUNT(*)", total: "own" },
    ],
  };
  s.key = ["merchant_account", "card_scheme"];
  return s;
}

describe("a mapping with totals", () => {
  it("compiles to the same SQL as core: each total in its function, grouped by the other columns", () => {
    expect(compileMapping(grouped().build.mapping!)).toBe(
      "SELECT\n  txn.merchant_account AS merchant_account,\n  card.card_scheme AS card_scheme,\n  'aps' AS source,\n" +
        "  COUNT(*) AS payments,\n  COUNT(DISTINCT card.pan_id) AS cards,\n  SUM(txn.amount) AS amount,\n  SUM(txn.amount) / COUNT(*) AS share\n" +
        "FROM txn\nLEFT JOIN card ON txn.pan_id = card.pan_id\nWHERE (txn.amount > 0)\nGROUP BY\n  txn.merchant_account,\n  card.card_scheme",
    );
  });

  it("has no GROUP BY without a total, and none when every column is a total or a fixed value", () => {
    const s = grouped();
    const m = s.build.mapping!;
    expect(compileMapping({ ...m, columns: m.columns.slice(0, 3) })).not.toContain("GROUP BY");
    expect(compileMapping({ ...m, columns: m.columns.slice(2) })).not.toContain("GROUP BY");
  });

  it("says which columns make one row", () => {
    const m = grouped().build.mapping!;
    expect(groupColumns(m)).toEqual(["merchant_account", "card_scheme"]);
    expect(groupColumns({ ...m, columns: m.columns.slice(0, 3) })).toBeNull();
    expect(groupColumns({ ...m, columns: m.columns.slice(3) })).toEqual([]);
    const more = [...m.columns, { name: "", expr: "txn.amount" }, { name: "business_date", expr: ":business_date" }];
    expect(groupColumns({ ...m, columns: more })).toEqual(["merchant_account", "card_scheme"]); // no name yet, and a parameter
    expect(compileMapping({ ...m, columns: [...m.columns, more[more.length - 1]] })).toMatch(/GROUP BY\n {2}txn.merchant_account,\n {2}card.card_scheme$/);
  });

  it("takes a column out of the key when it becomes a total, and counts rows with no expression to type", () => {
    let s = setTotal(grouped(), 1, "max");
    expect(s.key).toEqual(["merchant_account"]);
    expect(s.build.mapping!.columns[1]).toEqual({ name: "card_scheme", expr: "card.card_scheme", total: "max" });
    s = setTotal(s, 1, "rows");
    expect(s.build.mapping!.columns[1]).toEqual({ name: "card_scheme", expr: "*", total: "count" });
    expect(totalChoice(s.build.mapping!.columns[1])).toBe("rows");
    s = setTotal(s, 1, "");
    expect(s.build.mapping!.columns[1]).toEqual({ name: "card_scheme", expr: "" });
    expect(totalChoice(s.build.mapping!.columns[1])).toBe("");
  });
});

describe("the Visual tab with a total", () => {
  it("says what one row is, locks the key box of a total and makes the grouped columns the key", async () => {
    await openVisual();
    addColumn("merchant_account", "txn.merchant_account");
    addColumn("amount", "txn.amount");
    expect(screen.queryByText(/One row for each/)).toBeNull();
    fireEvent.click(screen.getByLabelText("amount is a key column"));

    fireEvent.change(screen.getByLabelText("Total of amount"), { target: { value: "sum" } });
    expect(screen.getByText(/One row for each different merchant_account/)).toBeTruthy();
    const keyBox = (name: string) => screen.getByLabelText(`${name} is a key column`) as HTMLInputElement;
    expect(keyBox("amount").disabled).toBe(true);
    expect(keyBox("amount").checked).toBe(false);
    expect(keyBox("merchant_account").checked).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Make merchant_account the key" }));
    expect(keyBox("merchant_account").checked).toBe(true);
    expect(screen.queryByRole("button", { name: /the key$/ })).toBeNull();

    addColumn("payments", "");
    fireEvent.change(screen.getByLabelText("Total of payments"), { target: { value: "rows" } });
    const expr = screen.getAllByLabelText("Column expression")[2] as HTMLInputElement;
    expect(expr.value).toBe("*");
    expect(expr.disabled).toBe(true);

    fireEvent.mouseDown(screen.getByRole("tab", { name: /SQL/ }));
    expect((screen.getByLabelText("Model SQL") as HTMLTextAreaElement).value).toContain("SUM(txn.amount) AS amount,\n  COUNT(*) AS payments\nFROM txn\nGROUP BY\n  txn.merchant_account");
  });
});
