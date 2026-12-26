// A large box to write the formula of a worked-out column (D227).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { PATTERNS, nextPlace, putIn, putPattern, startFormula, typed } from "./FormulaBox";
import { CARD, TXN, addColumn, openVisual } from "./visualTestKit";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const pattern = (label: string) => PATTERNS.find((p) => p.label === label)!;

describe("a piece put into a formula", () => {
  it("goes where the cursor is, and takes the place of the marked text", () => {
    const typed = { ...startFormula("txn.amount * "), sel: [13, 13] as [number, number] };
    expect(putIn(typed, "card.rate")).toMatchObject({ text: "txn.amount * card.rate", sel: [22, 22] });
    const marked = { ...startFormula("txn.amount * 2"), sel: [13, 14] as [number, number] };
    expect(putIn(marked, "card.rate").text).toBe("txn.amount * card.rate");
    expect(startFormula("abc").sel).toEqual([3, 3]); // a new piece goes at the end
  });

  it("a ready pattern marks its first open place, and each piece put in moves to the next one", () => {
    let f = putPattern(startFormula(""), pattern("First value that is not blank"));
    expect(f.text).toBe("COALESCE(value, other_value)");
    expect(f.text.slice(...f.sel)).toBe("value");
    f = putIn(f, "card.card_scheme");
    expect(f.text).toBe("COALESCE(card.card_scheme, other_value)");
    expect(f.text.slice(...f.sel)).toBe("other_value");
    f = putIn(f, "'unknown'");
    expect(f.text).toBe("COALESCE(card.card_scheme, 'unknown')");
    expect(f.sel).toEqual([f.text.length - 1, f.text.length - 1]); // no place is left: the cursor stays after the piece
  });

  it("a pattern goes round the marked text", () => {
    const marked = { ...startFormula("txn.amount / 3"), sel: [0, 14] as [number, number] };
    expect(putPattern(marked, pattern("Round")).text).toBe("ROUND(txn.amount / 3, 2)");
    const f = putPattern({ ...startFormula("txn.amount"), sel: [0, 10] as [number, number] }, pattern("If and else"));
    expect(f.text).toBe("CASE WHEN condition THEN txn.amount ELSE other_value END");
    expect(f.text.slice(...f.sel)).toBe("condition");
  });

  it("a pattern inside a formula keeps the rest, and the open places stay right", () => {
    let f = putPattern({ ...startFormula("txn.amount + "), sel: [13, 13] as [number, number] }, pattern("Round"));
    expect(f.text).toBe("txn.amount + ROUND(number, 2)");
    f = putIn(f, "txn.fee");
    expect(f.text).toBe("txn.amount + ROUND(txn.fee, 2)");
    f = putPattern(startFormula(""), pattern("Join text"));
    expect(f.text).toBe("text || ' ' || other_text");
    f = putIn(f, "txn.pan_id");
    expect(f.text.slice(...f.sel)).toBe("other_text");
  });

  it("typing keeps the open places that were not touched, and Tab goes to the next one", () => {
    let f = putPattern(startFormula(""), pattern("If and else"));
    expect(f.text.slice(...f.sel)).toBe("condition");
    f = typed(f, "CASE WHEN txn.amount > 0 THEN value ELSE other_value END"); // typed over the marked word
    expect(f.open.map((o) => f.text.slice(...o))).toEqual(["value", "other_value"]);
    expect(f.sel).toEqual([23, 23]); // the cursor is after what was typed
    f = { ...f, sel: nextPlace(f)! };
    expect(f.text.slice(...f.sel)).toBe("value");
    f = putIn(f, "txn.amount");
    expect(f.text.slice(...f.sel)).toBe("other_value");
    f = typed(f, f.text.replace("other_value", "other_valu")); // a letter of the word is taken out: it is no open place now
    expect(f.open).toEqual([]);
    expect(nextPlace(f)).toBeNull();
  });

  it("the next open place is the first one after the cursor, and then the first one of all", () => {
    const f = putPattern(startFormula(""), pattern("If and else"));
    expect(f.text.slice(...nextPlace({ ...f, sel: [0, 0] })!)).toBe("condition");
    expect(f.text.slice(...nextPlace(f)!)).toBe("value");
    expect(f.text.slice(...nextPlace({ ...f, sel: [f.text.length, f.text.length] })!)).toBe("condition");
  });

  it("there are the four usual patterns, each with a line that says what it does", () => {
    expect(PATTERNS.map((p) => p.label)).toEqual(["If and else", "First value that is not blank", "Round", "Join text"]);
    for (const p of PATTERNS) expect(p.help.length).toBeGreaterThan(20);
  });
});

describe("the large box of a target column (A10)", () => {
  const open = (name: string) => {
    fireEvent.click(screen.getByRole("button", { name: `Open the formula of ${name}` }));
    const dialog = screen.getByRole("dialog", { name: `Formula of ${name}` });
    return { dialog, box: within(dialog).getByLabelText("Formula") as HTMLTextAreaElement };
  };
  const expression = () => screen.getAllByLabelText<HTMLInputElement>("Column expression").at(-1)!;

  it("a pattern and a column are clicked, and the expression holds both", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "");
    const { dialog, box } = open("net");
    fireEvent.click(within(dialog).getByRole("button", { name: "Round" }));
    expect(box.value).toBe("ROUND(number, 2)");
    fireEvent.click(within(dialog).getByRole("button", { name: "Put in txn.amount" }));
    expect(box.value).toBe("ROUND(txn.amount, 2)");
    fireEvent.click(within(dialog).getByRole("button", { name: "Use this formula" }));
    expect(screen.queryByRole("dialog", { name: "Formula of net" })).toBeNull();
    expect(expression().value).toBe("ROUND(txn.amount, 2)");
  });

  it("starts with the expression of the column, and a pattern goes round the text a person marked", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "txn.amount");
    const { dialog, box } = open("net");
    expect(box.value).toBe("txn.amount");
    box.setSelectionRange(0, 10);
    fireEvent.select(box);
    fireEvent.click(within(dialog).getByRole("button", { name: "First value that is not blank" }));
    expect(box.value).toBe("COALESCE(txn.amount, other_value)");
    fireEvent.change(box, { target: { value: "COALESCE(txn.amount, 0)" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Use this formula" }));
    expect(expression().value).toBe("COALESCE(txn.amount, 0)");
  });

  it("does not take a formula that still has open places, and names them", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "");
    const { dialog, box } = open("net");
    const use = within(dialog).getByRole<HTMLButtonElement>("button", { name: "Use this formula" });
    fireEvent.click(within(dialog).getByRole("button", { name: "If and else" }));
    fireEvent.change(box, { target: { value: "CASE WHEN txn.amount > 0 THEN value ELSE other_value END" } });
    expect(use.disabled).toBe(true);
    expect(within(dialog).getByRole("status").textContent).toBe("Still to fill: value, other_value. Press Tab to go to the next one.");
    fireEvent.keyDown(box, { key: "Tab" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Put in txn.amount" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Put in txn.pan_id" }));
    expect(box.value).toBe("CASE WHEN txn.amount > 0 THEN txn.amount ELSE txn.pan_id END");
    expect(use.disabled).toBe(false);
    expect(within(dialog).queryByRole("status")).toBeNull();
  });

  it("closes when the columns change under it, so the formula cannot land in another column", async () => {
    await openVisual([TXN, CARD]);
    addColumn("gross", "txn.amount");
    addColumn("net", "txn.amount");
    open("net");
    fireEvent.click(screen.getByRole("button", { name: "Remove column gross" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Cancel and Esc leave the expression as it was", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "txn.amount");
    let { dialog, box } = open("net");
    fireEvent.change(box, { target: { value: "something else" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(expression().value).toBe("txn.amount");
    ({ dialog, box } = open("net"));
    expect(box.value).toBe("txn.amount");
    fireEvent.change(box, { target: { value: "again" } });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(expression().value).toBe("txn.amount");
  });

  it("lists the columns of each input, narrows them with the search, and keeps an input that is not joined closed", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "");
    const { dialog } = open("net");
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Put in txn.merchant_account" }).disabled).toBe(false);
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Put in card.card_scheme" }).disabled).toBe(true);
    expect(within(dialog).getByText("Join card first. Then its columns can be used.")).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText("Search the columns"), { target: { value: "merch" } });
    expect(within(dialog).queryByRole("button", { name: "Put in txn.amount" })).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Put in txn.merchant_account" })).toBeTruthy();
  });

  it("says that the total goes round the formula, and stays closed for a count of rows", async () => {
    await openVisual([TXN, CARD]);
    addColumn("net", "txn.amount");
    fireEvent.change(screen.getByLabelText("Total of net"), { target: { value: "sum" } });
    const { dialog } = open("net");
    expect(within(dialog).getByText(/The total \(Sum\) is taken of this formula/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    fireEvent.change(screen.getByLabelText("Total of net"), { target: { value: "rows" } });
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Open the formula of net" }).disabled).toBe(true);
  });
});
