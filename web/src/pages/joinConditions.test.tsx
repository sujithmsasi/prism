// A join of a visual mapping with a fixed value or a range (D225).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import type { ModelSpec } from "../api";
import { asJoinValue, compileMapping, removeInput, renameInput, setPrimary } from "./modelEdit";
import { CARD, RATE, TXN, columnsOf, draft, keyOf, openVisual } from "./visualTestKit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function ranged(): ModelSpec {
  const s = draft([TXN, CARD, RATE]);
  s.build.mapping = {
    primary: "txn",
    joins: [
      { input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }, { value: "'visa'", op: "<>", right: "card_scheme" }] },
      { input: "rate", how: "inner", on: [{ left: "txn.psp_reference", right: "currency_code" }, { left: "txn.amount", op: ">=", right: "valid_from" }, { left: "txn.amount", op: "<", right: "valid_to" }] },
    ],
    filters: [],
    columns: [{ name: "transaction_id", expr: "txn.transaction_id" }, { name: "rate", expr: "rate.rate" }],
  };
  s.key = ["transaction_id"];
  return s;
}

describe("a join with a fixed value or a range", () => {
  it("compiles to the same SQL as core", () => {
    expect(compileMapping(ranged().build.mapping!)).toBe(
      "SELECT\n  txn.transaction_id AS transaction_id,\n  rate.rate AS rate\nFROM txn\n" +
        "LEFT JOIN card ON txn.pan_id = card.pan_id AND 'visa' <> card.card_scheme\n" +
        "JOIN rate ON txn.psp_reference = rate.currency_code AND txn.amount >= rate.valid_from AND txn.amount < rate.valid_to",
    );
  });

  it("turns the sign round with the join when another input becomes primary", () => {
    const m = setPrimary(ranged(), "rate", columnsOf, keyOf).build.mapping!;
    expect(m.joins[0]).toEqual({ input: "txn", how: "inner", on: [
      { left: "rate.currency_code", right: "psp_reference" }, { left: "rate.valid_from", op: "<=", right: "amount" }, { left: "rate.valid_to", op: ">", right: "amount" }] });
    expect(m.joins[1].input).toBe("card");
  });

  it("makes the fixed value of a turned join a filter, where the person sees it", () => {
    const m = setPrimary(ranged(), "card", columnsOf, keyOf).build.mapping!;
    expect(m.joins[0]).toEqual({ input: "txn", how: "left", on: [{ left: "card.pan_id", right: "pan_id" }] });
    expect(m.filters).toEqual(["'visa' <> card.card_scheme"]);
  });

  it("follows a new short name, and stays when another input goes", () => {
    const named = renameInput(ranged(), 0, "t").build.mapping!;
    expect(named.joins[0].on).toEqual([{ left: "t.pan_id", right: "pan_id" }, { value: "'visa'", op: "<>", right: "card_scheme" }]);
    expect(removeInput(ranged(), "rate").build.mapping!.joins).toEqual([ranged().build.mapping!.joins[0]]);
  });

  it("puts a typed text in quotes, and leaves a number, a date, a parameter and a quoted text as they are", () => {
    expect(asJoinValue(" visa ")).toBe("'visa'");
    expect(asJoinValue("it's")).toBe("'it''s'");
    for (const v of ["12", "-0.5", "'visa'", "DATE '2026-01-31'", ":business_date", "true"]) expect(asJoinValue(v)).toBe(v);
    expect(asJoinValue("")).toBe("");
  });
});

describe("a join on the Visual tab", () => {
  it("takes a fixed value and another sign", async () => {
    await openVisual();
    fireEvent.change(screen.getByLabelText("Add a join"), { target: { value: "card" } });
    fireEvent.click(screen.getByText("Key pair"));
    fireEvent.change(screen.getAllByLabelText("Column in the primary input")[1], { target: { value: "" } });
    fireEvent.change(screen.getAllByLabelText("Column in the joined input")[1], { target: { value: "card_scheme" } });
    const value = screen.getByLabelText("Fixed value") as HTMLInputElement;
    fireEvent.change(value, { target: { value: "visa" } });
    fireEvent.blur(value);
    expect(value.value).toBe("'visa'");
    fireEvent.change(screen.getAllByLabelText("How the two are compared")[1], { target: { value: "<>" } });
    fireEvent.click(screen.getByRole("button", { name: "Column" }));
    fireEvent.change(screen.getByLabelText("Column name"), { target: { value: "transaction_id" } });
    fireEvent.change(screen.getByLabelText("Column expression"), { target: { value: "txn.transaction_id" } });
    fireEvent.mouseDown(screen.getByRole("tab", { name: /SQL/ }));
    expect((screen.getByLabelText("Model SQL") as HTMLTextAreaElement).value).toContain("LEFT JOIN card ON txn.pan_id = card.pan_id AND 'visa' <> card.card_scheme");

    fireEvent.mouseDown(screen.getByRole("tab", { name: /Visual/ }));
    fireEvent.change(screen.getAllByLabelText("Column in the primary input")[1], { target: { value: "txn.amount" } });
    expect(screen.queryByLabelText("Fixed value")).toBeNull();
  });
});
