// The flow picture (D226): join columns in the boxes, names in full, boxes that move, and a join made with a line.
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ModelSpec, SqlBlockView } from "../api";
import { joinByLine, lineJoinNote, mappingNodes } from "../pages/modelEdit";
import { CARD, RATE, STL, TXN, columnsOf, draft, keyOf, openVisual } from "../pages/visualTestKit";
import { SqlFlow, flowNodes, layoutFlow, type FlowNode } from "./SqlFlow";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mapped(): ModelSpec {
  const s = draft([TXN, CARD, STL, RATE]);
  s.model = "merchant_card_settlement_totals";
  s.build.mapping = {
    primary: "txn",
    joins: [
      { input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }, { value: "'visa'", op: "<>", right: "card_scheme" }] },
      { input: "stl", how: "inner", on: [{ left: "txn.merchant_account", right: "merchant_account" }, { left: "txn.psp_reference", right: "psp_reference" }] },
    ],
    filters: ["txn.amount > 0"],
    columns: [{ name: "merchant_account", expr: "txn.merchant_account" }, { name: "amount", expr: "txn.amount", total: "sum" }],
  };
  return s;
}
const byId = (nodes: FlowNode[], id: string) => nodes.find((n) => n.id === id)!;

describe("the flow of a visual mapping", () => {
  it("is drawn from the mapping itself: each input, its join columns, and the result", () => {
    const nodes = mappingNodes(mapped());
    expect(nodes.map((n) => n.id)).toEqual(["input:txn", "input:card", "input:stl", "input:rate", "result"]);
    expect(byId(nodes, "input:txn")).toMatchObject({ detail: "txn · primary input", notes: [] });
    expect(byId(nodes, "input:card").notes).toEqual(["on txn.pan_id = card.pan_id", "and 'visa' <> card.card_scheme"]);
    expect(byId(nodes, "input:stl").notes).toEqual(["on txn.merchant_account = stl.merchant_account", "and txn.psp_reference = stl.psp_reference"]);
    expect(byId(nodes, "input:rate")).toMatchObject({ detail: "rate · not joined", notes: [] });
    expect(byId(nodes, "result")).toMatchObject({
      title: "merchant_card_settlement_totals", detail: "Joins 3 tables · 1 filter · groups rows · 2 columns",
      reads: [{ id: "input:txn", role: "from" }, { id: "input:card", role: "join" }, { id: "input:stl", role: "join" }],
    });
  });

  it("shows before there is any column, so the joins can be made in the picture first", () => {
    const nodes = mappingNodes(draft([TXN, CARD]));
    expect(nodes.map((n) => n.detail)).toEqual(["txn · primary input", "card · not joined", "No column yet"]);
  });
});

describe("a join made with a line", () => {
  it("joins the input that is not in the mapping yet to the other one, on the columns with the same name", () => {
    const m = (joinByLine(draft(), "txn", "card", columnsOf, keyOf) as ModelSpec).build.mapping!;
    expect(m.joins).toEqual([{ input: "card", how: "left", on: [{ left: "txn.pan_id", right: "pan_id" }] }]);
    const back = (joinByLine(draft(), "stl", "txn", columnsOf, keyOf) as ModelSpec).build.mapping!; // the other way round is the same join
    // every key column of the joined input that has the same name on the other side, so the join does not multiply rows
    expect(back.joins).toEqual([{ input: "stl", how: "left", on: [{ left: "txn.merchant_account", right: "merchant_account" }, { left: "txn.psp_reference", right: "psp_reference" }] }]);
  });

  it("joins to the input the line comes from, also when that one is joined itself", () => {
    const s = joinByLine(mapped(), "stl", "rate", columnsOf, keyOf) as ModelSpec;
    expect(s.build.mapping!.joins[2]).toEqual({ input: "rate", how: "left", on: [{ left: "stl.merchant_account", right: "currency_code" }] });
  });

  it("says why in plain words when the two are joined already, or neither is in the mapping", () => {
    expect(joinByLine(mapped(), "txn", "card", columnsOf, keyOf)).toBe("card is joined already. Change its join in the list of joins.");
    expect(joinByLine(draft([TXN, CARD, STL]), "card", "stl", columnsOf, keyOf)).toBe("Join card or stl to txn first. A join starts from an input that is in the mapping.");
  });
});

describe("what the page says about a join made with a line", () => {
  it("is nothing when the join has the whole key of the joined input", () => {
    expect(lineJoinNote(joinByLine(draft(), "txn", "card", columnsOf, keyOf) as ModelSpec, "card", keyOf)).toBeNull();
  });

  it("says so when only a part of the key has the same name, because such a join can give more rows", () => {
    const s = joinByLine(draft(), "txn", "stl", columnsOf, keyOf) as ModelSpec;
    expect(lineJoinNote(s, "stl", keyOf)).toBe("stl is joined on 2 of its 3 key columns. Check the join below: it can give more rows than it should.");
  });

  it("says so when no column has the same name, so the first columns were taken", () => {
    const s = joinByLine(mapped(), "stl", "rate", columnsOf, keyOf) as ModelSpec;
    expect(lineJoinNote(s, "rate", keyOf)).toBe("No key column of rate has the same name as a column of stl. Choose the right columns in the join below.");
  });
});

describe("the boxes of the flow", () => {
  const BLOCKS: SqlBlockView[] = [{
    id: "result", name: "result", reads: [{ id: "input:a", role: "from" }, { id: "input:b", role: "join" }], stacked_by: [], rest: [],
    parts: [{ id: "result@0", from: { id: "input:a", name: "a", alias: "a" }, filters: [], rest: [], columns: [{ name: "id", expr: "a.id", kind: "copy" }],
      joins: [{ id: "input:b", name: "b", alias: "b", how: "left", using: [], on: [{ text: "b.id = a.id" }, { text: "b.kind = 'x'" }] }] }],
  }];
  const inputs = [{ ref: "table_a", alias: "a", kind: "object" as const }, { ref: "table_b", alias: "b", kind: "object" as const }];

  it("name the join columns of a table that a SQL model joins", () => {
    expect(byId(flowNodes(inputs, BLOCKS, "m1"), "input:b").notes).toEqual(["on b.id = a.id", "and b.kind = 'x'"]);
  });

  it("are wide enough for the longest name, up to a limit, and tall enough for their join columns", () => {
    const nodes = mappingNodes(mapped());
    const { box, heights, spots } = layoutFlow(nodes);
    expect(box.width).toBeGreaterThan("merchant_card_settlement_totals".length * 7);
    expect(box.width).toBeLessThanOrEqual(340);
    expect(layoutFlow([{ ...nodes[0], title: "a" }]).box.width).toBe(178);
    expect(heights.get("input:card")!).toBeGreaterThan(heights.get("input:txn")!);
    const inputsAt = ["input:txn", "input:card", "input:stl", "input:rate"].map((id) => ({ y: spots.get(id)!.y, h: heights.get(id)! })).sort((a, b) => a.y - b.y);
    for (let i = 1; i < inputsAt.length; i++) expect(inputsAt[i].y).toBeGreaterThanOrEqual(inputsAt[i - 1].y + inputsAt[i - 1].h);
  });

  it("move with the mouse, keep their lines, and go back with one button", () => {
    render(<SqlFlow nodes={mappingNodes(mapped())} />);
    const box = screen.getByTitle(/^card:/);
    const at = { left: box.style.left, top: box.style.top };
    const line = () => document.querySelector('path[data-line="input:card>result"]')!.getAttribute("d");
    const before = line();
    fireEvent.mouseDown(box, { clientX: 100, clientY: 100, button: 0 });
    fireEvent.mouseMove(window, { clientX: 160, clientY: 130 });
    fireEvent.mouseUp(window);
    expect(box.style.left).toBe(`${parseFloat(at.left) + 60}px`);
    expect(box.style.top).toBe(`${parseFloat(at.top) + 30}px`);
    expect(line()).not.toBe(before);
    fireEvent.click(screen.getByRole("button", { name: "Put the boxes back" }));
    expect(box.style.left).toBe(at.left);
    expect(line()).toBe(before);
    expect(screen.queryByRole("button", { name: "Put the boxes back" })).toBeNull();
  });

  it("still open a part on a click, and not at the end of a move", () => {
    const onSelect = vi.fn();
    render(<SqlFlow nodes={flowNodes(inputs, BLOCKS, "m1")} onSelect={onSelect} />);
    const box = screen.getByTitle(/^b:/);
    fireEvent.mouseDown(box, { clientX: 10, clientY: 10, button: 0 });
    fireEvent.mouseMove(window, { clientX: 50, clientY: 10 });
    fireEvent.mouseUp(window);
    fireEvent.click(box);
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.mouseDown(box, { clientX: 10, clientY: 10, button: 0 });
    fireEvent.mouseUp(window);
    fireEvent.click(box);
    expect(onSelect).toHaveBeenCalledWith("input:b");
  });

  it("take a line from the dot of one input to another, by pulling or by two clicks", () => {
    const onLink = vi.fn();
    render(<SqlFlow nodes={mappingNodes(mapped())} onLink={onLink} />);
    fireEvent.mouseDown(screen.getByRole("button", { name: "Draw a line from stl" }), { clientX: 5, clientY: 5, button: 0 });
    fireEvent.mouseMove(window, { clientX: 40, clientY: 60 });
    fireEvent.mouseUp(screen.getByTitle(/^rate:/));
    expect(onLink).toHaveBeenLastCalledWith("stl", "rate");

    fireEvent.click(screen.getByRole("button", { name: "Draw a line from txn" }));
    expect(screen.getByText(/Now click the input to join with txn/)).toBeTruthy();
    fireEvent.click(screen.getByTitle(/^rate:/));
    expect(onLink).toHaveBeenLastCalledWith("txn", "rate");
    expect(screen.queryByText(/Now click the input/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Draw a line from merchant_card/ })).toBeNull(); // only inputs have a dot
  });
});

describe("a line that is being drawn", () => {
  it("can end on the dot of the other input, by pulling or by two clicks", () => {
    const onLink = vi.fn();
    render(<SqlFlow nodes={mappingNodes(mapped())} onLink={onLink} />);
    fireEvent.mouseDown(screen.getByRole("button", { name: "Draw a line from stl" }), { button: 0, clientX: 10, clientY: 10 });
    fireEvent.mouseMove(window, { clientX: 60, clientY: 80 });
    fireEvent.mouseUp(screen.getByRole("button", { name: "Draw a line from rate" }));
    expect(onLink).toHaveBeenLastCalledWith("stl", "rate");
    fireEvent.mouseUp(window);

    fireEvent.click(screen.getByRole("button", { name: "Draw a line from txn" }));
    fireEvent.click(screen.getByRole("button", { name: "Draw a line from rate" }));
    expect(onLink).toHaveBeenLastCalledWith("txn", "rate");
    expect(onLink).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/Now click the input/)).toBeNull();
  });

  it("shows as a straight line over the boxes, from the dot to the mouse", () => {
    render(<SqlFlow nodes={mappingNodes(mapped())} onLink={vi.fn()} />);
    expect(document.querySelector('path[data-line="pull"]')).toBeNull();
    fireEvent.mouseDown(screen.getByRole("button", { name: "Draw a line from stl" }), { button: 0, clientX: 10, clientY: 10 });
    fireEvent.mouseMove(window, { clientX: 60, clientY: 80 });
    const line = document.querySelector('path[data-line="pull"]')!;
    expect(line.getAttribute("d")).toMatch(/^M [\d.]+ [\d.]+ L 60 80$/);
    // drawn after the boxes, so a box does not hide it
    expect(line.compareDocumentPosition(screen.getByTitle(/^rate:/)) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    fireEvent.mouseUp(window);
    expect(document.querySelector('path[data-line="pull"]')).toBeNull();
  });

  it("can be finished from the keyboard", () => {
    const onLink = vi.fn();
    render(<SqlFlow nodes={mappingNodes(mapped())} onLink={onLink} />);
    expect(screen.queryByRole("button", { name: "Join rate with txn" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Draw a line from txn" }));
    fireEvent.keyDown(screen.getByRole("button", { name: "Join rate with txn" }), { key: "Enter" });
    expect(onLink).toHaveBeenCalledWith("txn", "rate");
  });

  it("is dropped when the boxes of the picture change", () => {
    const nodes = mappingNodes(mapped());
    const view = render(<SqlFlow nodes={nodes} onLink={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Draw a line from txn" }));
    expect(screen.getByText(/Now click the input to join with txn/)).toBeTruthy();
    view.rerender(<SqlFlow nodes={nodes.filter((n) => n.id !== "input:txn")} onLink={vi.fn()} />);
    fireEvent.mouseMove(window, { clientX: 60, clientY: 80 }); // this must not look for the box that is gone
    expect(screen.queryByText(/Now click the input/)).toBeNull();
  });
});

describe("the flow on the Visual tab", () => {
  it("joins two inputs with a line, and names the join columns in the box", async () => {
    await openVisual();
    const flow = within(screen.getByRole("group", { name: "Flow of the model" }));
    expect(flow.getByTitle(/^card:/).textContent).toContain("not joined");
    fireEvent.click(flow.getByRole("button", { name: "Draw a line from txn" }));
    fireEvent.click(flow.getByTitle(/^card:/));
    expect((screen.getByLabelText("Join type for card") as HTMLSelectElement).value).toBe("left");
    expect(flow.getByTitle(/^card:/).textContent).toContain("on txn.pan_id = card.pan_id");

    fireEvent.click(flow.getByRole("button", { name: "Draw a line from txn" }));
    fireEvent.click(flow.getByTitle(/^card:/));
    expect(screen.getByRole("alert").textContent).toBe("card is joined already. Change its join in the list of joins.");
    // the word goes away once the joins change
    fireEvent.change(screen.getByLabelText("Join type for card"), { target: { value: "inner" } });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says when a line could join on a part of the key only", async () => {
    await openVisual();
    const flow = within(screen.getByRole("group", { name: "Flow of the model" }));
    fireEvent.click(flow.getByRole("button", { name: "Draw a line from txn" }));
    fireEvent.click(flow.getByTitle(/^stl:/));
    expect(screen.getByRole("status").textContent).toBe("stl is joined on 2 of its 3 key columns. Check the join below: it can give more rows than it should.");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
