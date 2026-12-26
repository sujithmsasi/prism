// What the tests of the Visual tab share: four small tables, the calls the designer makes, and the way to its Build step.
import { vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelSpec, PickableInput } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { addInput, emptySpec } from "./modelEdit";

export const pick = (ref: string, columns: string[], key: string[]): PickableInput => ({
  ref, kind: "object", system: "aps", connector: "jdbc", key, data: "synthetic",
  columns: columns.map((name) => ({ name, type: "string" })),
});

export const TXN = pick("txn", ["transaction_id", "pan_id", "merchant_account", "psp_reference", "amount"], ["transaction_id"]);
export const CARD = pick("card", ["pan_id", "card_scheme"], ["pan_id"]);
export const STL = pick("stl", ["merchant_account", "batch_number", "psp_reference", "net_credit"], ["merchant_account", "batch_number", "psp_reference"]);
export const RATE = pick("rate", ["currency_code", "valid_from", "valid_to", "rate"], ["currency_code", "valid_from"]);
export const PICKS = [TXN, CARD, STL, RATE];
export const columnsOf = (ref: string) => PICKS.find((p) => p.ref === ref)?.columns.map((c) => c.name) ?? [];
export const keyOf = (ref: string) => PICKS.find((p) => p.ref === ref)?.key ?? [];

/** A draft that reads these tables, each under its own name, with txn as the primary input and no join yet. */
export function draft(picks: PickableInput[] = [TXN, CARD, STL]): ModelSpec {
  let s = { ...emptySpec("d"), model: "m1" };
  for (const p of picks) s = addInput(s, p);
  return s;
}

export function mockFetch(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const hit = Object.entries(routes).find(([k]) => `${init?.method ?? "GET"} ${String(input)}`.includes(k));
    return new Response(JSON.stringify(hit ? hit[1] : {}), { status: hit ? 200 : 404 });
  });
}

/** A new model with these inputs, open on the Visual tab of its Build step. */
export async function openVisual(picks: PickableInput[] = [TXN, CARD, STL], routes: Record<string, unknown> = {}) {
  const fetched = mockFetch({
    "GET /api/domains/d/model-inputs": { objects: PICKS, models: [] },
    "GET /api/model-skills": [],
    "GET /api/settings/llm/status": { state: "not_set_up" },
    ...routes,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="new" /></QueryClientProvider>);
  const next = () => fireEvent.click(screen.getByRole("button", { name: /^Next/ }));
  fireEvent.change(screen.getByLabelText("Model name"), { target: { value: "m1" } });
  next();
  for (const p of picks) fireEvent.click(await screen.findByLabelText(`Add ${p.ref}`));
  next();
  fireEvent.mouseDown(screen.getByRole("tab", { name: /Visual/ }));
  return { next, fetched };
}

/** A target column added by hand, as a person types it. */
export function addColumn(name: string, expr: string) {
  fireEvent.click(screen.getByRole("button", { name: "Column" }));
  const last = <T,>(items: T[]) => items[items.length - 1];
  fireEvent.change(last(screen.getAllByLabelText("Column name")), { target: { value: name } });
  fireEvent.change(last(screen.getAllByLabelText("Column expression")), { target: { value: expr } });
}
