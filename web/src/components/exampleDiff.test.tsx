// @vitest-environment jsdom
// A failed worked example: expected and actual one below the other, only the tested columns, the wrong value marked (D203).
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ExampleCompare } from "../api";
import { ExampleDiff } from "./ExampleDiff";

afterEach(cleanup);

const rows = () => screen.getAllByRole("row").slice(1).map((r) => [...r.children].map((c) => c.textContent));
const headers = () => screen.getAllByRole("columnheader").map((h) => h.textContent);

const COMPARE: ExampleCompare[] = [
  { expected: { ref: "P1", type: "payment" }, closest: { batch: 9, ref: "P1", type: "Refunded" }, differs: [{ column: "type", expected: "payment", actual: "Refunded" }], same: 1 },
  { expected: { ref: "R1", type: "refund" }, closest: null, differs: [], same: 0 },
  { expected: null, closest: { batch: null, ref: "P1", type: "Authorised" }, differs: [], same: 0 },
];

describe("a failed worked example", () => {
  it("shows only the tested columns, marks the wrong value, and names missing and extra rows", () => {
    render(<ExampleDiff name="x" compare={COMPARE} tested={["ref", "type"]} />);
    expect(headers()).toEqual(["Row", "ref", "type"]);
    expect(rows()).toEqual([
      ["Expected", "P1", "payment"], ["Model gave", "P1", "Refunded (wrong)"],
      ["Missing row", "R1", "refund"], ["Extra row", "P1", "Authorised"],
    ]);
  });

  it("shows all columns when asked, and hides them again", () => {
    render(<ExampleDiff name="x" compare={COMPARE} tested={["ref", "type"]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show all 3 columns" }));
    expect(headers()).toEqual(["Row", "ref", "type", "batch"]);
    expect(rows()[0]).toEqual(["Expected", "P1", "payment", "not tested"]);
    expect(rows()[1]).toEqual(["Model gave", "P1", "Refunded (wrong)", "9"]);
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
});
