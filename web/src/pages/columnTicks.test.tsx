// A tick list to choose the columns of a visual mapping (D224).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import type { ModelSpec } from "../api";
import { isTicked, tickAll, tickColumn } from "./modelEdit";
import { addColumn, columnsOf, draft, openVisual } from "./visualTestKit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function joined(): ModelSpec {
  const s = draft();
  s.build.mapping = {
    primary: "txn",
    joins: [{ input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }] }],
    filters: [],
    columns: [
      { name: "transaction_id", expr: "txn.transaction_id" },
      { name: "pan_id", expr: "txn.pan_id" },
      { name: "double", expr: "txn.amount * 2" },
      { name: "amount", expr: "txn.amount", total: "sum" },
    ],
  };
  s.key = ["transaction_id", "pan_id"];
  return s;
}
const names = (s: ModelSpec) => s.build.mapping!.columns.map((c) => c.name);

describe("a tick on a column of an input", () => {
  it("adds it as a target column, under the name of the input when the name is taken", () => {
    let s = tickColumn(joined(), "card", "card_scheme", true);
    expect(s.build.mapping!.columns[4]).toEqual({ name: "card_scheme", expr: "card.card_scheme" });
    s = tickColumn(s, "card", "pan_id", true);
    expect(s.build.mapping!.columns[5]).toEqual({ name: "card_pan_id", expr: "card.pan_id" });
    expect(tickColumn(s, "card", "pan_id", true)).toBe(s); // it is there already
    expect(isTicked(s.build.mapping!, "card", "pan_id")).toBe(true);
    expect(isTicked(s.build.mapping!, "txn", "merchant_account")).toBe(false);
  });

  it("taken away removes the column, also from the key, and leaves worked-out columns and totals", () => {
    const s = tickColumn(joined(), "txn", "pan_id", false);
    expect(names(s)).toEqual(["transaction_id", "double", "amount"]);
    expect(s.key).toEqual(["transaction_id"]);
    expect(isTicked(s.build.mapping!, "txn", "amount")).toBe(false); // a total and a worked-out column are not a plain copy
    expect(names(tickColumn(s, "txn", "amount", false))).toEqual(["transaction_id", "double", "amount"]);
  });

  it("taken away leaves a key column that is not a target column, such as one from a code list", () => {
    const s = tickColumn({ ...joined(), key: ["transaction_id", "pan_id", "country_code"] }, "txn", "pan_id", false);
    expect(s.key).toEqual(["transaction_id", "country_code"]);
  });

  it("for all columns of an input, or for none of them", () => {
    let s = tickAll(joined(), "txn", columnsOf("txn"), true);
    expect(names(s)).toEqual(["transaction_id", "pan_id", "double", "amount", "merchant_account", "psp_reference", "txn_amount"]);
    s = tickAll(s, "txn", columnsOf("txn"), false);
    expect(names(s)).toEqual(["double", "amount"]);
    expect(s.key).toEqual([]);
  });
});

describe("Choose columns on the Visual tab", () => {
  it("adds and removes target columns with ticks, for one column or a whole input", async () => {
    await openVisual();
    fireEvent.change(screen.getByLabelText("Add a join"), { target: { value: "card" } });
    const list = within(screen.getByRole("group", { name: "Choose columns" }));
    const box = (name: string) => list.getByLabelText(name) as HTMLInputElement;
    const targets = () => screen.queryAllByLabelText("Column name").map((i) => (i as HTMLInputElement).value);

    fireEvent.click(box("txn.transaction_id"));
    fireEvent.click(box("card.card_scheme"));
    expect(targets()).toEqual(["transaction_id", "card_scheme"]);
    expect(list.getByText("2 of 11 columns chosen")).toBeTruthy();

    fireEvent.click(list.getByRole("button", { name: "All columns of txn" }));
    expect(targets()).toEqual(["transaction_id", "card_scheme", "pan_id", "merchant_account", "psp_reference", "amount"]);
    addColumn("double", "txn.amount * 2");
    fireEvent.click(list.getByRole("button", { name: "No columns of txn" }));
    expect(targets()).toEqual(["card_scheme", "double"]);
    expect(box("txn.amount").checked).toBe(false);

    expect(box("stl.net_credit").disabled).toBe(true); // not joined yet, so its columns cannot be read
    expect(list.getByText(/Join stl first/)).toBeTruthy();

    // A join that is removed leaves the chosen columns of its input. They can still be taken out, one by one or all.
    fireEvent.click(screen.getByRole("button", { name: "Remove join card" }));
    expect(box("card.card_scheme").disabled).toBe(false);
    expect(box("card.pan_id").disabled).toBe(true);
    expect(list.getByText(/card is not joined/)).toBeTruthy();
    fireEvent.click(list.getByRole("button", { name: "No columns of card" }));
    expect(targets()).toEqual(["double"]);
    expect((list.getByRole("button", { name: "No columns of card" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Add a join"), { target: { value: "card" } });
    fireEvent.click(box("card.card_scheme"));

    fireEvent.change(list.getByLabelText("Search columns"), { target: { value: "scheme" } });
    expect(list.queryByLabelText("txn.amount")).toBeNull();
    expect(box("card.card_scheme").checked).toBe(true);
  });
});
