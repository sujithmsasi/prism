// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { api, type ChangedCheck, type ChangedRowsOptions, type ModelSpec } from "../api";
import { BuiltBadge, ChangedRows } from "./ChangedRows";
import { LoadForm } from "./ModelSteps";
import { emptySpec } from "./modelEdit";

const SQL = "SELECT DISTINCT txn.transaction_id FROM txn JOIN pan ON pan.pan_id = txn.pan_id";
const MODEL: ModelSpec = {
  ...emptySpec("d"),
  model: "card_transaction",
  inputs: [{ ref: "onetimetransaction", alias: "txn", kind: "object" }, { ref: "paninfo", alias: "pan", kind: "object" }],
  key: ["transaction_id"],
};
const OPTIONS: ChangedRowsOptions = {
  possible: true, reason: null, full_every: "7 days", limit: 0.1,
  inputs: [
    { alias: "txn", ref: "onetimetransaction", kind: "object", touches: { transaction_id: "transaction_id" }, read_in_full: null, change_list: true },
    { alias: "pan", ref: "paninfo", kind: "object", touches: SQL, read_in_full: "None of its columns is always equal to a key column", change_list: false },
  ],
};

let spec: ModelSpec;
beforeEach(() => {
  vi.spyOn(api, "changedRows").mockResolvedValue(OPTIONS);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function Page({ start, check, onChecked }: { start: ModelSpec; check?: ChangedCheck | null; onChecked: () => void }) {
  const [s, set] = useState(start);
  spec = s;
  return <><LoadForm spec={s} setSpec={set} /><ChangedRows domain="d" spec={s} setSpec={set} saved check={check} onChecked={onChecked} /></>;
}

function open(start = MODEL, check?: ChangedCheck | null) {
  const onChecked = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><Page start={start} check={check} onChecked={onChecked} /></QueryClientProvider>);
  return onChecked;
}

const choose = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("turns the setting on with a merge, and fills in what a change touches", async () => {
  open();
  expect(screen.queryByText("Check changed rows")).toBeNull();
  choose("Rebuild", "changed");
  await screen.findByText("Check changed rows");
  expect(spec.load).toMatchObject({ pattern: "merge", delete_missing: true, rebuild: "changed" });
  expect(spec.inputs.map((i) => i.touches)).toEqual([{ transaction_id: "transaction_id" }, SQL]);
  expect((screen.getByLabelText("A change here touches") as HTMLTextAreaElement).value).toBe(SQL);
  expect(await screen.findByText(/Each run still reads all rows of this input/)).toBeTruthy();
  // The page offers to turn on the change list that is missing, and only that one
  expect(screen.getByText("Turn it on for paninfo").getAttribute("href")).toBe("#/objects/d/paninfo/edit");
  expect(screen.queryByText("Turn it on for onetimetransaction")).toBeNull();
});

it("follows an input model that keeps a change list, and says what to do for one that does not", async () => {
  const input = { ref: "card_transaction", alias: "t", kind: "model" as const, touches: { pan_token: "pan_token" } };
  const start: ModelSpec = { ...MODEL, model: "card_total", layer: "master", inputs: [input], key: ["pan_token"], load: { pattern: "merge", change_detection: "record_hash", when_no_rows: "fail", delete_missing: true, publish: "direct", rebuild: "changed" } };
  const option = { alias: "t", ref: "card_transaction", kind: "model" as const, touches: input.touches, read_in_full: null };
  vi.mocked(api.changedRows).mockResolvedValue({ ...OPTIONS, inputs: [{ ...option, change_list: false }] });
  open(start);
  const link = await screen.findByRole("link", { name: "Set Rebuild on card_transaction" });
  expect(link.getAttribute("href")).toContain("card_transaction");
  cleanup();
  vi.mocked(api.changedRows).mockResolvedValue({ ...OPTIONS, inputs: [{ ...option, change_list: true }] });
  open(start);
  await waitFor(() => expect(screen.getByText(/The rows with the same/)).toBeTruthy());
  await waitFor(() => expect(api.changedRows).toHaveBeenCalledTimes(2));
  expect(screen.queryByText(/keeps no change list/)).toBeNull();
});

it("says why a model has to build all rows, and leaves it as it was", async () => {
  vi.mocked(api.changedRows).mockResolvedValue({ ...OPTIONS, possible: false, reason: "A rank runs over rows of different keys" });
  open();
  choose("Rebuild", "changed");
  await screen.findByText("A rank runs over rows of different keys");
  expect(spec).toEqual(MODEL);
});

it("keeps what the person sets for each input and for the full build", async () => {
  open();
  choose("Rebuild", "changed");
  await screen.findByText("Check changed rows");
  choose("Build all rows again every", "1 day");
  expect(spec.load?.full_every).toBe("1 day");
  choose("When paninfo changes", "ignore");
  expect(spec.inputs[1]).toMatchObject({ on_change: "ignore", touches: null });
  choose("When paninfo changes", "all");
  expect(spec.inputs[1]).toMatchObject({ on_change: "build", touches: null });
  choose("When paninfo changes", "touched");
  expect(spec.inputs[1].touches).toBe(SQL);
  choose("A change here touches", "SELECT 1");
  expect(spec.inputs[1].touches).toBe("SELECT 1");
  fireEvent.click(screen.getByText("Use PRISM's proposal"));
  expect(spec.inputs[1].touches).toBe(SQL);
  fireEvent.click(screen.getByText("Write it as SQL"));
  expect(spec.inputs[0].touches).toBe("SELECT DISTINCT transaction_id FROM txn");
});

it("goes back to all rows, also when the load is no merge any more", async () => {
  for (const back of [() => choose("Rebuild", "all"), () => choose("Load pattern", "append")]) {
    open();
    choose("Rebuild", "changed");
    await screen.findByText("Check changed rows");
    back();
    expect(spec.load?.rebuild).toBe("all");
    expect(spec.inputs.every((i) => i.touches == null)).toBe(true);
    cleanup();
  }
});

const CHECK: ChangedCheck = {
  passed: false, current: true, at: "", rounds: 25, error: null,
  inputs: [
    { alias: "txn", ref: "onetimetransaction", status: "passed", message: "", rows: [], reached: 3 },
    { alias: "pan", ref: "paninfo", status: "failed", message: "2 rows are not the same", rows: [{ key: { transaction_id: 7 }, problem: "has old values" }] },
  ],
};
const ON: ModelSpec = { ...MODEL, load: { pattern: "merge", change_detection: "record_hash", when_no_rows: "skip", delete_missing: true, publish: "wap", rebuild: "changed" } };

it("runs the check, and names the input and the rows that were wrong", async () => {
  const run = vi.spyOn(api, "checkChangedRows").mockResolvedValue(CHECK);
  const onChecked = open(ON, CHECK);
  expect(screen.getByText("Check failed")).toBeTruthy();
  expect(screen.getByText(/paninfo: a change here touches more rows/)).toBeTruthy();
  expect(screen.getByText("transaction_id = 7")).toBeTruthy();
  fireEvent.click(screen.getByText("Check changed rows"));
  await waitFor(() => expect(onChecked).toHaveBeenCalled());
  expect(run).toHaveBeenCalledWith("d", "card_transaction");
});

it("does not show a result that an edit made old", () => {
  open(ON, { ...CHECK, current: false });
  expect(screen.queryByText("Check failed")).toBeNull();
  expect(screen.getByText(/Runs build all rows until this check passes/)).toBeTruthy();
});

it("shows on a run which rows were built", () => {
  render(<BuiltBadge built={{ mode: "changed", rows: 500, of: 10000000 }} />);
  expect(screen.getByText("500 of 1,00,00,000 rows built")).toBeTruthy();
  render(<BuiltBadge built={{ mode: "all", rows: 9, of: 9, reason: "You asked for it", corrected: 2 }} />);
  expect(screen.getByText("All rows built, 2 were wrong").getAttribute("title")).toBe("You asked for it");
});
